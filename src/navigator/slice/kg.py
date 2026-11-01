"""Build the in-memory knowledge graph (rdflib) from loaded bill records and the ontology files.

Every claim about a provision (topic assignment, legal-effect cue, vocabulary concept,
arbitration impact term, actor, regulated concept) is a node with nav:sourceSpan -> nav:Span (start/end offsets into the
provision's nav:text, plus the quoted text), so any answer can cite the exact words.
Shortcut edges (nav:hasTopic, nav:hasPendingTopic, nav:mentionsConcept) make queries simple.

Extra layers are merged in when present: model extractions (actors and concepts), candidate
readings for on-boundary provisions, and reviewer decisions (Turtle written by the review page).
"""

from __future__ import annotations

import json
from pathlib import Path

from rdflib import RDF, RDFS, XSD, Graph, Literal, URIRef

from navigator.llm.rollup import rollup
from navigator.slice.impact import ImpactMatcher
from navigator.slice.matcher import Matcher
from navigator.slice.ontology import AAA, NAV, VOCAB, iri

STATUS = {"accepted": "accepted", "review": "pending_review"}  # other label statuses aren't loaded


def _span(g: Graph, prov: URIRef, prov_id: str, text: str, start: int, end: int) -> URIRef:
    s = iri(f"{prov_id}/span/{start}-{end}")
    if (s, RDF.type, NAV.Span) not in g:
        g.add((s, RDF.type, NAV.Span))
        g.add((s, NAV.startOffset, Literal(start, datatype=XSD.integer)))
        g.add((s, NAV.endOffset, Literal(end, datatype=XSD.integer)))
        g.add((s, NAV.inProvision, prov))
        g.add((s, NAV.quote, Literal(text[start:end])))
    return s


def add_bill(g: Graph, b: dict, jur_cfg: dict, matcher: Matcher | None, ids_by_label: dict[str, str],
             impact: ImpactMatcher | None = None) -> None:
    bill = iri(b["id"])
    g.add((bill, RDF.type, NAV.Bill))
    g.add((bill, NAV.nodeId, Literal(b["id"])))
    g.add((bill, RDFS.label, Literal(b["bill"])))
    g.add((bill, NAV.title, Literal(b["title"])))
    g.add((bill, NAV.session, Literal(str(b["session"]))))
    g.add((bill, NAV.chamber, Literal(b["chamber"])))
    g.add((bill, NAV.billType, Literal(b["bill_type"])))
    g.add((bill, NAV.billNumber, Literal(str(b["number"]))))
    if b.get("introduced_date"):
        g.add((bill, NAV.introducedDate, Literal(b["introduced_date"], datatype=XSD.date)))
        g.add((bill, NAV.introducedMonth, Literal(b["introduced_date"][:7])))
    if b.get("latest_action", {}).get("text"):
        g.add((bill, NAV.latestAction, Literal(b["latest_action"]["text"])))
        if b["latest_action"].get("date"):
            g.add((bill, NAV.latestActionDate, Literal(b["latest_action"]["date"], datatype=XSD.date)))
    source_url = b["urls"].get("govinfo_html") or b["urls"].get("official") or b["urls"].get("state_link", "")
    g.add((bill, NAV.sourceURL, Literal(source_url)))
    g.add((bill, NAV.retrievedAt, Literal(b["source"]["retrieved_at"], datatype=XSD.dateTime)))
    g.add((bill, NAV.contentHash, Literal(b["source"]["content_hash"])))

    jur = iri(f"jur/{b['jurisdiction']}")
    g.add((bill, NAV.hasJurisdiction, jur))
    g.add((jur, RDF.type, NAV.Jurisdiction))
    g.add((jur, NAV.jurisdictionCode, Literal(b["jurisdiction"])))
    g.add((jur, RDFS.label, Literal(jur_cfg.get("label", b["jurisdiction"]))))
    if jur_cfg.get("level"):
        g.add((jur, NAV.jurisdictionLevel, Literal(jur_cfg["level"])))

    version = iri(b["version_id"])
    g.add((bill, NAV.hasVersion, version))
    g.add((version, RDF.type, NAV.BillVersion))
    g.add((version, NAV.versionCode, Literal(b["version"])))
    g.add((version, NAV.sourceURL, Literal(b["source"]["bill_text"])))
    # Version history (pipeline records): every text version the source lists, oldest first, each
    # its own BillVersion; the provisions below belong to the latest one (version_id).
    for v in b.get("versions", []):
        vn = iri(v["version_id"])
        g.add((bill, NAV.hasVersion, vn))
        g.add((vn, RDF.type, NAV.BillVersion))
        g.add((vn, NAV.versionCode, Literal(v["version"])))
        if v.get("date"):
            g.add((vn, NAV.versionDate, Literal(v["date"][:10], datatype=XSD.date)))
        if v.get("source_url") and vn != version:
            g.add((vn, NAV.sourceURL, Literal(v["source_url"])))
        if v.get("content_hash"):
            g.add((vn, NAV.contentHash, Literal(v["content_hash"])))
    for name in b.get("sponsors", []):
        p = iri(f"person/{b['jurisdiction']}/{_slug(name)}")
        g.add((bill, NAV.sponsoredBy, p))
        g.add((p, RDF.type, NAV.Legislator))
        g.add((p, RDFS.label, Literal(name)))
    for name in b.get("committees", []):
        c = iri(f"committee/{b['jurisdiction']}/{_slug(name)}")
        g.add((bill, NAV.referredTo, c))
        g.add((c, RDF.type, NAV.Committee))
        g.add((c, RDFS.label, Literal(name)))
    for comp in b.get("companions", []):
        if comp in ids_by_label:
            g.add((bill, NAV.companionOf, iri(ids_by_label[comp])))
            g.add((iri(ids_by_label[comp]), NAV.companionOf, bill))
    # Pipeline records name companions by bill ID (labels such as "SB 5" repeat across states).
    loaded = set(ids_by_label.values())
    for other in b.get("companion_ids", []):
        if other in loaded and other != b["id"]:
            g.add((bill, NAV.companionOf, iri(other)))
            g.add((iri(other), NAV.companionOf, bill))

    bill_text = " ".join(s["text"] for s in b["sections"])
    rows = []
    for s in b["sections"]:
        prov = iri(s["id"])
        text = s["text"]
        g.add((bill, NAV.hasProvision, prov))
        g.add((prov, NAV.partOf, bill))
        g.add((prov, RDF.type, NAV.Provision))
        g.add((prov, NAV.nodeId, Literal(s["id"])))
        g.add((prov, NAV.sectionLabel, Literal(s["label"])))
        g.add((prov, NAV.heading, Literal(s["heading"])))
        g.add((prov, NAV.text, Literal(text)))
        g.add((prov, NAV.inVersion, version))
        g.add((prov, NAV.sourceURL, Literal(source_url)))
        if s.get("change"):  # pipeline: new | unchanged | changed since the previous version (for alerts)
            g.add((prov, NAV.sectionChange, Literal(s["change"])))
            if s.get("previous_sha256"):
                g.add((prov, NAV.previousTextHash, Literal(s["previous_sha256"])))
        g.add((prov, NAV.sourceSpan, _span(g, prov, s["id"], text, 0, len(text))))
        g.add((prov, NAV.onBoundary, Literal(bool(s["on_boundary"]))))
        for r in s.get("on_boundary_reasons", []):
            g.add((prov, NAV.boundaryReason, Literal(r)))

        for lab in s["labels"]:
            status = STATUS.get(lab["status"])
            if not status or not lab.get("code"):
                continue
            a = iri(f"{s['id']}/topic/{lab['code']}")
            g.add((prov, NAV.assignment, a))
            g.add((a, RDF.type, NAV.TopicAssignment))
            g.add((a, NAV.topic, AAA[lab["code"]]))
            g.add((a, NAV.status, Literal(status)))
            g.add((a, NAV.confidence, Literal(lab.get("confidence") or "")))
            g.add((a, NAV.legalEffect, Literal(lab.get("legal_effect") or "")))
            g.add((a, NAV.model, Literal(lab.get("model") or "")))
            if lab.get("quote_start") is not None:
                span = _span(g, prov, s["id"], text, lab["quote_start"], lab["quote_end"])
            else:  # quote not found verbatim (why it's pending): cite the whole provision
                span = _span(g, prov, s["id"], text, 0, len(text))
                g.add((a, NAV.claimedQuote, Literal(lab.get("evidence_quote") or "")))
            g.add((a, NAV.sourceSpan, span))
            g.add((prov, NAV.hasTopic if status == "accepted" else NAV.hasPendingTopic, AAA[lab["code"]]))
            rows.append({"bill": b["id"], "unit_id": s["id"], **lab})

        for k, sent in enumerate(s["sentences"]):
            for j, cue in enumerate(sent["legal_effect"]):
                d = iri(f"{s['id']}/cue/{k}-{j}")
                g.add((prov, NAV.hasDeonticTag, d))
                g.add((d, RDF.type, NAV.DeonticTag))
                g.add((d, NAV.deonticForce, Literal(cue["category"])))
                g.add((d, NAV.cueWord, Literal(cue["word"])))
                g.add((d, NAV.sourceSpan, _span(g, prov, s["id"], text, cue["start"], cue["end"])))

        if matcher is not None:
            for k, m in enumerate(matcher.match(text, bill_text=bill_text).counted):
                cm = iri(f"{s['id']}/concept/{k}")
                concept = VOCAB[m.concept_id.split(":", 1)[1]]
                g.add((prov, NAV.mentionsConcept, concept))
                g.add((cm, RDF.type, NAV.ConceptMention))
                g.add((cm, NAV.concept, concept))
                g.add((cm, NAV.signal, Literal(m.signal)))
                g.add((cm, NAV.sourceSpan, _span(g, prov, s["id"], text, m.start, m.end)))
                g.add((prov, NAV.hasConceptMention, cm))

        if impact is not None:
            for k, m in enumerate(impact.match(text)):
                im = iri(f"{s['id']}/impact/{k}")
                g.add((im, RDF.type, NAV.ImpactMention))
                g.add((im, NAV.impactTerm, VOCAB[m.term_id]))
                g.add((im, NAV.sourceSpan, _span(g, prov, s["id"], text, m.start, m.end)))
                g.add((prov, NAV.hasImpactMention, im))

    # One final classification per bill, from accepted labels (same rule as rollup_bills.py).
    final = rollup([r for r in rows if r["status"] == "accepted"], {}).get(b["id"])
    if final:
        g.add((bill, NAV.headlineTopic, AAA[final["primary"]]))


def add_extractions(g: Graph, path: Path) -> None:
    """Actors and regulated concepts from slice/extract.py (each with a verified source span)."""
    if not path.exists():
        return
    add_extraction_records(g, json.loads(path.read_text(encoding="utf-8")))


def add_extraction_records(g: Graph, records: list[dict]) -> None:
    for rec in records:
        prov = iri(rec["provision"])
        for kind, items in (("actor", rec.get("actors", [])), ("concept", rec.get("concepts", []))):
            for k, it in enumerate(items):
                n = iri(f"{rec['provision']}/{kind}/{k}")
                g.add((n, RDF.type, NAV.Actor if kind == "actor" else NAV.RegulatedConcept))
                g.add((n, RDFS.label, Literal(it["name"])))
                g.add((n, NAV.sourceSpan, _span(g, prov, rec["provision"], rec["text"], it["start"], it["end"])))
                g.add((n, NAV.model, Literal(rec.get("model", ""))))
                g.add((n, NAV.method, Literal("model")))
                if kind == "actor":
                    g.add((prov, NAV.hasActor, n))
                    g.add((n, NAV.actorRole, Literal(it.get("role", "other"))))
                else:
                    g.add((prov, NAV.regulates, n))
                    for c in it.get("vocab", []):
                        g.add((n, NAV.sameConceptAs, VOCAB[c.split(":", 1)[1]]))


def add_bill_summaries(g: Graph, path: Path) -> int:
    """Plain-language summaries (scripts/slice_llm.py summarize). Sentences citing a provision not in
    the graph are skipped. Returns how many bills got a summary."""
    if not path.exists():
        return 0
    return add_summary_records(g, json.loads(path.read_text(encoding="utf-8")))


def add_summary_records(g: Graph, records: list[dict]) -> int:
    known = {str(o) for o in g.objects(None, NAV.nodeId)}
    n = 0
    for rec in records:
        sentences = [s for s in rec.get("sentences", []) if s["provisions"] and set(s["provisions"]) <= known]
        if rec["bill"] not in known or not sentences:
            continue
        node = iri(f"{rec['bill']}/summary")
        g.add((iri(rec["bill"]), NAV.hasSummary, node))
        g.add((node, RDF.type, NAV.BillSummary))
        g.add((node, NAV.method, Literal("model")))
        g.add((node, NAV.model, Literal(rec.get("model", ""))))
        if rec.get("tagline"):
            g.add((node, NAV.tagline, Literal(rec["tagline"])))
        for k, s in enumerate(sentences):
            x = iri(f"{rec['bill']}/summary/{k}")
            g.add((node, NAV.hasSentence, x))
            g.add((x, RDF.type, NAV.SummarySentence))
            g.add((x, NAV.text, Literal(s["text"])))
            g.add((x, NAV.order, Literal(k)))
            for p in s["provisions"]:
                g.add((x, NAV.citesProvision, iri(p)))
        n += 1
    return n


def add_rule_based_concepts(g: Graph, matcher: Matcher) -> int:
    """Fill regulated concepts for provisions the extraction run didn't cover, from counted
    vocabulary matches, marked nav:method "rule-based". Returns how many provisions were filled."""
    filled = 0
    for prov in sorted(set(g.subjects(RDF.type, NAV.Provision))):
        if (prov, NAV.regulates, None) in g or (prov, NAV.hasActor, None) in g:
            continue
        pid, text = str(g.value(prov, NAV.nodeId)), str(g.value(prov, NAV.text) or "")
        seen = set()
        for m in matcher.match(text).counted:
            if m.concept_id in seen:
                continue
            seen.add(m.concept_id)
            n = iri(f"{pid}/concept/rule-{len(seen) - 1}")
            g.add((n, RDF.type, NAV.RegulatedConcept))
            g.add((n, RDFS.label, Literal(m.label)))
            g.add((n, NAV.sourceSpan, _span(g, prov, pid, text, m.start, m.end)))
            g.add((n, NAV.method, Literal("rule-based")))
            g.add((n, NAV.sameConceptAs, VOCAB[m.concept_id.split(":", 1)[1]]))
            g.add((prov, NAV.regulates, n))
        filled += bool(seen)
    return filled


def add_readings(g: Graph, path: Path) -> None:
    """Two candidate readings per on-boundary provision (placeholder, not TORF)."""
    if path.exists():
        add_reading_records(g, json.loads(path.read_text(encoding="utf-8")))


def add_reading_records(g: Graph, records: list[dict], method: str = "model") -> None:
    for rec in records:
        prov = iri(rec["provision"])
        for r in rec["readings"]:
            n = iri(f"{rec['provision']}/reading/{r['label']}")
            g.add((prov, NAV.hasReading, n))
            g.add((n, RDF.type, NAV.Reading))
            g.add((n, NAV.readingLabel, Literal(r["label"])))
            g.add((n, NAV.readingText, Literal(r["text"])))
            g.add((n, NAV.model, Literal(rec.get("model", ""))))
            g.add((n, NAV.method, Literal(method)))
            g.add((n, RDFS.comment, Literal("placeholder - not TORF")))
            if r.get("start") is not None:
                g.add((n, NAV.sourceSpan, _span(g, prov, rec["provision"], rec["text"], r["start"], r["end"])))


def apply_decisions(g: Graph, path: Path) -> None:
    """Reviewer decisions (Turtle). Accepted topics become nav:hasTopic; rejected ones are dropped."""
    if not path.exists():
        return
    g.parse(path, format="turtle")
    for dec in g.subjects(RDF.type, NAV.ReviewDecision):
        prov, kind, topic = g.value(dec, NAV.decidesOn), str(g.value(dec, NAV.decision)), g.value(dec, NAV.decidedTopic)
        if topic is None or prov is None:
            continue
        a = iri(f"{g.value(prov, NAV.nodeId)}/topic/{str(topic).rsplit('/', 1)[1]}")
        if kind == "accept_topic":
            g.remove((prov, NAV.hasPendingTopic, topic))
            g.add((prov, NAV.hasTopic, topic))
            g.set((a, NAV.status, Literal("accepted")))
        elif kind == "reject_topic":
            g.remove((prov, NAV.hasPendingTopic, topic))
            g.set((a, NAV.status, Literal("rejected")))


def build(bills: list[dict], ontology_dir: Path, jurisdictions_cfg: dict, matcher: Matcher | None = None,
          extractions: Path | None = None, readings: Path | None = None, decisions: Path | None = None,
          impact: ImpactMatcher | None = None) -> Graph:
    g = Graph()
    for name in ("nav.ttl", "aaa_codes.ttl", "vocab.ttl"):
        if (ontology_dir / name).exists():
            g.parse(ontology_dir / name, format="turtle")
    ids_by_label = {b["bill"]: b["id"] for b in bills}
    for b in bills:
        add_bill(g, b, jurisdictions_cfg.get(b["jurisdiction"], {}), matcher, ids_by_label, impact)
    if extractions:
        add_extractions(g, extractions)
    if readings:
        add_readings(g, readings)
    if decisions:
        apply_decisions(g, decisions)
    return g


def _slug(s: str) -> str:
    import re
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")
