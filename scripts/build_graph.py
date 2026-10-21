"""Build the base knowledge graph (networkx) and export nodes.csv / edges.csv.

Scope: every AI candidate bill (783) as a Bill node, with its text versions, sponsors,
cosponsors, and committee referrals; the 499 relevant bills (data/processed/units/bill_set.csv)
also get Section nodes for their classification version, defined terms, and AI mentions.
Companion House/Senate pairs are found by near-identical text. Topic and Cluster nodes carry
code and title only. Node and edge types and validation rules come from config/graph_schema.yaml.

Outputs in data/processed/graph/:
  nodes.csv, edges.csv      id/type/label + JSON properties; loadable into a graph database
  sections_text.jsonl       section text keyed by node id (kept out of nodes.csv)
  graph.pkl                 the networkx graph, for scripts/graph_queries.py
  companions.csv            scored House/Senate pairs, with CRS "Identical bill" flags
  validation.json           results of the schema's validation rules

Usage:
    python scripts/build_graph.py [--workers N]
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import pickle
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

import networkx as nx
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import build_units  # noqa: E402
from export_candidates import BILL_TYPES, parse_package_id  # noqa: E402
from export_share_index import read_csv  # noqa: E402
from fetch_candidates import utc_now  # noqa: E402
from navigator.graph import companions as comp  # noqa: E402
from navigator.graph import schema as gschema  # noqa: E402
from navigator.parallel import default_workers, pmap  # noqa: E402
from navigator.parse import definitions as defs  # noqa: E402
from navigator.parse import text as bill_text  # noqa: E402
from navigator.parse.provisions import provisions  # noqa: E402
from navigator.sources.bulk import RawStore  # noqa: E402
from navigator.tagging.mentions import group_sections  # noqa: E402

OUT = ROOT / "data" / "processed" / "graph"
SCHEMA = ROOT / "config" / "graph_schema.yaml"


def bill_id(bt: str, number) -> str:
    return f"bill:119-{bt}-{number}"


def _init_worker() -> None:
    build_units._init_worker()
    s = gschema.load(SCHEMA)
    build_units._W.update(roles=gschema.role_matchers(s), shingle_k=s["companions"]["shingle_words"])


def bill_parts(job: dict) -> dict:
    """Parse one bill's chosen version: shingles for all bills; sections, terms, mentions for relevant ones."""
    w = build_units._W
    rec = w["store"].records[job["package_id"]]
    root = bill_text.parse((ROOT / "data" / "raw" / "bills" / rec["path"]).read_bytes())
    provs = provisions(root)
    sections = group_sections(provs)
    body = " ".join(s.text for s in sections)
    out = {"bill": job["bill"], "shingles": comp.shingles(body, w["shingle_k"])}
    if not job["relevant"]:
        return out

    defined = defs.extract(provs, w["ai"], w["unit"]["defined_terms"], tech=w["f_final"].tech,
                           is_name_only=w["f_final"].is_name_only)
    mentions = w["f_final"].find(provs)  # keyword AI terms only; defined terms become usesTerm edges
    by_sec = defaultdict(list)
    for m in mentions:
        if m["classification"] != "name_only":
            by_sec[m["section_index"]].append(m)
    label_to_sec = {p.label: k for k, s in enumerate(sections) for _, _, p in s.provisions}
    term_re = {d.name.lower(): re.compile(r"(?<!\w)" + r"\s+".join(map(re.escape, d.name.split()))
                                          + r"(?:s|es)?(?!\w)", re.IGNORECASE) for d in defined}
    sec_rows = []
    for k, s in enumerate(sections):
        ms = by_sec.get(k, [])
        ai_counts = Counter(t for m in ms for _, _, t in m["spans"])
        sec_rows.append({
            "index": k, "label": s.label, "heading": s.heading, "chars": len(s.text),
            "text_sha256": hashlib.sha256(s.text.encode()).hexdigest(), "text": s.text,
            "roles": sorted(r for r, rx in w["roles"].items() if rx.search(s.heading)),
            "ai_terms": dict(ai_counts),
            "classes": dict(Counter(m["classification"] for m in ms)),
            "uses": sorted(name for name, rx in term_re.items() if rx.search(s.text)),
        })
    terms = [{"name": d.name, "key": d.name.lower(), "ai_defined": d.ai_defined,
              "defined_in_section": label_to_sec.get(d.provision), "definition_excerpt": d.definition[:300]}
             for d in defined]
    out.update(sections=sec_rows, terms=terms)
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--workers", type=int, default=default_workers(), help="processes (1 = serial)")
    args = parser.parse_args()

    schema = gschema.load(SCHEMA)
    ccfg = schema["companions"]
    relevant = {b["bill"]: b for b in csv.DictReader((build_units.UNITS / "bill_set.csv").open(encoding="utf-8"))}
    demo = read_csv(ROOT / "data" / "processed" / "demo" / "bills.csv")  # all 783, with chosen versions
    units = {}
    for line in (build_units.UNITS / "units.jsonl").open(encoding="utf-8"):
        u = json.loads(line)
        units[(u["package_id"], u["section_index"])] = u
    status = {}
    for line in (ROOT / "data" / "processed" / "billstatus" / "billstatus.jsonl").open(encoding="utf-8"):
        r = json.loads(line)
        status[(r["type"], r["number"])] = r
    versions_by_bill = defaultdict(list)
    for rec in RawStore(ROOT / "data" / "raw" / "bills").iter_records():
        _, bt, num, code = parse_package_id(rec["package_id"])
        versions_by_bill[(bt, str(num))].append((code, rec))

    jobs = [{"bill": b["bill"], "package_id": b["package_id"], "relevant": b["bill"] in relevant} for b in demo]
    parts = {p["bill"]: p for p in pmap(bill_parts, jobs, workers=args.workers, initializer=_init_worker)}

    g = nx.MultiDiGraph()

    def node(nid: str, ntype: str, **props) -> str:
        if nid not in g:
            g.add_node(nid, type=ntype, **props)
        return nid

    def edge(u: str, v: str, etype: str, **props) -> None:
        g.add_edge(u, v, key=etype, type=etype, **props)

    # Taxonomy (code and title only)
    tax_path = ROOT / "config" / "taxonomy.yaml"
    if tax_path.exists():
        tax = yaml.safe_load(tax_path.read_text(encoding="utf-8"))
        for c in tax["clusters"]:
            node(f"cluster:{c['code']}", "Cluster", label=c["code"], code=c["code"], title=c["title"])
        for t in tax["topics"] + tax["other_codes"]:
            node(f"topic:{t['code']}", "Topic", label=t["code"], code=t["code"], title=t["title"], cluster=t["cluster"])
            edge(f"topic:{t['code']}", f"cluster:{t['cluster']}", "topicInCluster")
    else:
        print("config/taxonomy.yaml not found: Topic and Cluster nodes skipped")

    for term in sorted({t["term"] for t in yaml.safe_load((ROOT / "config" / "terms.yaml").read_text())["terms"]}):
        node(f"aiterm:{term}", "AITerm", label=term, name=term)

    section_text = []
    for b in demo:
        _, bt, num, code = parse_package_id(b["package_id"])
        bid = bill_id(bt, num)
        st = status.get((bt, str(num)), {})
        is_rel = b["bill"] in relevant
        node(bid, "Bill", label=b["bill"], congress=119, bill_type=BILL_TYPES[bt][1], type_code=bt, number=num,
             title=b["title"], relevant=is_rel, tier=b["tier"], policy_area=st.get("policy_area", ""),
             introduced_date=st.get("introduced_date", ""), origin_chamber=st.get("origin_chamber", ""),
             latest_action_date=st.get("latest_action", {}).get("date", ""),
             latest_action=st.get("latest_action", {}).get("text", ""),
             billstatus_source=st.get("source_url", ""), billstatus_retrieved_at=st.get("retrieved_at", ""))
        for vcode, rec in sorted(versions_by_bill[(bt, str(num))]):
            vid = node(f"version:{rec['package_id']}", "Version", label=rec["package_id"], package_id=rec["package_id"],
                       version_code=vcode, content_hash="sha256:" + rec["sha256"], source_url=rec["source_url"],
                       retrieved_at=rec["retrieved_at"], chosen=rec["package_id"] == b["package_id"])
            edge(bid, vid, "hasVersion")
        for m in st.get("sponsors", []) + st.get("cosponsors", []):
            if not m["bioguide_id"]:
                continue
            mid = node(f"member:{m['bioguide_id']}", "Sponsor", label=m["name"], name=m["name"], party=m["party"],
                       state=m["state"], district=m["district"], bioguide_id=m["bioguide_id"])
            edge(bid, mid, "sponsoredBy", role=m["role"], date=m["date"], original=m["original"])
        for c in st.get("committees", []):
            cid = node(f"committee:{c['system_code']}", "Committee", label=c["name"], name=c["name"],
                       chamber=c["chamber"], system_code=c["system_code"])
            edge(bid, cid, "referredTo", activities=c["activities"])

        p = parts[b["bill"]]
        if not is_rel:
            continue
        vid = f"version:{b['package_id']}"
        term_ids = {}
        for t in p["terms"]:
            tid = node(f"term:{b['bill']}#{t['key']}", "DefinedTerm", label=t["name"], name=t["name"],
                       ai_defined=t["ai_defined"], bill=b["bill"], definition_excerpt=t["definition_excerpt"])
            term_ids[t["key"]] = (tid, t["defined_in_section"])
        for s in p["sections"]:
            sid = f"section:{b['package_id']}#{s['index']}"
            unit = units.get((b["package_id"], s["index"]))
            node(sid, "Section", label=s["label"], heading=s["heading"], section_index=s["index"], chars=s["chars"],
                 text_sha256=s["text_sha256"], roles=s["roles"], is_unit=unit is not None,
                 unit_rule=unit["rule"] if unit else "", unit_id=unit["unit_id"] if unit else "",
                 assigned_clusters=[], bill=b["bill"])
            edge(vid, sid, "hasSection")
            section_text.append({"id": sid, "bill": b["bill"], "package_id": b["package_id"], "text": s["text"]})
            for term, n in sorted(s["ai_terms"].items()):
                edge(sid, f"aiterm:{term}", "mentionsAI", count=n, classes=s["classes"])
            for key in s["uses"]:
                tid, defined_in = term_ids[key]
                if defined_in != s["index"]:
                    edge(sid, tid, "usesTerm")
        for tid, defined_in in term_ids.values():  # where each term is defined
            if defined_in is not None:
                edge(f"section:{b['package_id']}#{defined_in}", tid, "definesTerm")

    # Taxonomy labels from scripts/classify_units.py: stage-1 clusters on sections, accepted
    # stage-2 labels as hasTopic edges (Section -> Topic) with their evidence.
    tax_out = ROOT / "data" / "processed" / "taxonomy"
    if (tax_out / "stage1.jsonl").exists():
        for line in (tax_out / "stage1.jsonl").open(encoding="utf-8"):
            r = json.loads(line)
            sid = f"section:{r['package_id']}#{r['section_index']}"
            if sid in g:
                # p3 runs record final_clusters (stage 1, retry, and cross-cutting clusters that produced labels).
                g.nodes[sid]["assigned_clusters"] = r.get("final_clusters", r["clusters"] if r["qualifies"] else [])
    if (tax_out / "accepted_labels.jsonl").exists():
        for line in (tax_out / "accepted_labels.jsonl").open(encoding="utf-8"):
            lab = json.loads(line)
            sid, tid = f"section:{lab['package_id']}#{lab['section_index']}", f"topic:{lab['code']}"
            if sid in g and tid in g:
                edge(sid, tid, "hasTopic", evidence_quote=lab["evidence_quote"], confidence=lab["confidence"],
                     legal_effect=lab["legal_effect"], model=lab["model"], timestamp=lab["timestamp"],
                     prompt_version=lab["prompt_version"], taxonomy_version=lab["taxonomy_version"],
                     unit_id=lab["unit_id"])

    # Companions: House/Senate pairs with near-identical text.
    shingle_sets = {p["bill"]: p["shingles"] for p in parts.values()}
    label_to_id = {g.nodes[n]["label"]: n for n, d in g.nodes(data=True) if d["type"] == "Bill"}
    chamber = {lbl: g.nodes[label_to_id[lbl]]["type_code"][0] for lbl in shingle_sets}
    pairs = comp.candidate_pairs(shingle_sets, lambda a, b: chamber[a] != chamber[b],
                                 ccfg["rare_shingle_max_bills"], ccfg["candidate_min_shared"])
    crs = set()
    for (bt, num), st in status.items():
        for rb in st["related_bills"]:
            if any(d["type"] == "Identical bill" for d in rb["relationships"]) and rb["congress"] == "119":
                crs.add(frozenset({bill_id(bt, num), bill_id(rb["type"], rb["number"])}))
    scored = []
    for a, b in pairs:
        jac, con = comp.similarity(shingle_sets[a], shingle_sets[b])
        ida, idb = label_to_id[a], label_to_id[b]
        scored.append({"a": a, "b": b, "jaccard": round(jac, 4), "containment": round(con, 4),
                       "crs_identical": frozenset({ida, idb}) in crs,
                       "both_relevant": g.nodes[ida]["relevant"] and g.nodes[idb]["relevant"]})
        if jac >= ccfg["threshold"]:
            edge(ida, idb, "companionOf", jaccard=round(jac, 4), containment=round(con, 4),
                 crs_identical=frozenset({ida, idb}) in crs)
    crs_in_scope = [p for p in crs if all(x in g for x in p)
                    and {g.nodes[x]["type_code"][0] for x in p} == {"h", "s"}]

    # Validation and export
    results = gschema.validate(g, schema)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "validation.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    with (OUT / "companions.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, ["a", "b", "jaccard", "containment", "crs_identical", "both_relevant"])
        w.writeheader()
        w.writerows(sorted(scored, key=lambda r: -r["jaccard"]))
    with (OUT / "nodes.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "type", "label", "properties"])
        for n, d in sorted(g.nodes(data=True)):
            props = {k: v for k, v in d.items() if k not in ("type", "label")}
            w.writerow([n, d["type"], d.get("label", ""), json.dumps(props, ensure_ascii=False, sort_keys=True)])
    with (OUT / "edges.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["source", "target", "type", "properties"])
        for u, v, k, d in sorted(g.edges(keys=True, data=True), key=lambda e: (e[0], e[1], e[2])):
            props = {x: y for x, y in d.items() if x != "type"}
            w.writerow([u, v, d["type"], json.dumps(props, ensure_ascii=False, sort_keys=True)])
    with (OUT / "sections_text.jsonl").open("w", encoding="utf-8", newline="\n") as f:
        for r in section_text:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    with (OUT / "graph.pkl").open("wb") as f:
        pickle.dump({"graph": g, "built_at": utc_now(), "schema_version": schema["version"]}, f)

    print(f"Nodes: {g.number_of_nodes()}  {dict(Counter(d['type'] for _, d in g.nodes(data=True)))}")
    print(f"Edges: {g.number_of_edges()}  {dict(Counter(d['type'] for *_, d in g.edges(data=True)))}")
    print(f"Companion candidates scored: {len(scored)}; companionOf edges (Jaccard >= {ccfg['threshold']}): "
          f"{sum(1 for *_, d in g.edges(data=True) if d['type'] == 'companionOf')}; "
          f"CRS identical House/Senate pairs among candidate bills: {len(crs_in_scope)}")
    print("Validation:")
    for r in results:
        print(f"  {r['severity']:<7} {r['id']:<26} violations={r['violations']}  {r['examples'][:2]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
