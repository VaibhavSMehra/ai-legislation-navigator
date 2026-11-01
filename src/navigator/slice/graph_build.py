"""Build the app's graph once: bills + ontology + extractions + hand-written readings + links.

Steps (scripts/build_app_graph.py runs them and saves the result):
1. kg.build over data/bills/ with the matcher and arbitration impact terms.
2. Model extractions (actors, regulated concepts, nav:method "model"); provisions the run
   didn't cover get regulated concepts from the matcher (nav:method "rule-based").
   Bill summaries drafted by the local model (nav:BillSummary, nav:method "model"), if present.
3. Hand-written readings from data/fixtures/readings.json (nav:method "hand-written"); each
   anchor must be found verbatim in its provision or the build fails.
4. Official links: nav:officialUrl from the bill record, else the per-jurisdiction resolver
   (sources/urls.py). Never invented: an unresolved bill gets no link. Each URL is requested once
   (results cached in data/processed/url_checks.json) and stored as nav:urlStatus / nav:urlChecked.
"""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

from rdflib import XSD, Graph, Literal

from navigator.slice import kg
from navigator.slice.impact import ImpactMatcher
from navigator.slice.matcher import Matcher
from navigator.slice.ontology import NAV, iri
from navigator.sources.urls import official_urls

USER_AGENT = "AI-Legislation-Navigator/0.1 (Northwestern student project; link check)"


def bill_links(b: dict) -> dict | None:
    """{"page", "text"} official URLs: from the record when present, else the resolver."""
    resolved = official_urls(b["jurisdiction"], str(b["session"]), b["bill_type"], b["number"])
    urls = b.get("urls") or {}
    page = urls.get("congress_gov") or urls.get("official")
    if page:
        text = resolved["text"] if resolved and resolved["page"] == page else None
        # State records carry the legislature's link to the text itself (LegiScan's state_link).
        return {"page": page, "text": text or urls.get("official_text") or None}
    return resolved


def reading_records(fixture: Path, bills: list[dict], only_loaded: bool = False) -> list[dict]:
    """Fixture readings with offsets found in the provision text (fails on a missing anchor, and on a
    provision that isn't loaded unless `only_loaded`, which skips readings of other bills)."""
    texts = {s["id"]: s["text"] for b in bills for s in b["sections"]}
    out = []
    for rec in json.loads(fixture.read_text(encoding="utf-8"))["records"]:
        text = texts.get(rec["provision"])
        if text is None and only_loaded:
            continue
        if text is None:
            raise ValueError(f"readings fixture: provision {rec['provision']} isn't loaded")
        readings = []
        for r in rec["readings"]:
            start = text.find(r["anchor"])
            if start < 0:
                raise ValueError(f"readings fixture: anchor for {rec['provision']} reading {r['label']} not in text")
            readings.append({**r, "start": start, "end": start + len(r["anchor"])})
        out.append({"provision": rec["provision"], "text": text, "model": rec.get("author", "hand-written"),
                    "readings": readings})
    return out


def check_urls(urls: list[str], cache_path: Path, http=None, recheck: bool = False) -> dict[str, dict]:
    """{url: {"status", "checked"}}, requesting each URL at most once (cached between builds)."""
    cache = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}
    todo = [u for u in dict.fromkeys(urls) if recheck or u not in cache]
    if todo:
        from navigator.sources.http import HttpClient, HttpError
        http = http or HttpClient(max_retries=1, delay=1.0)
        for u in todo:
            try:
                status = str(http.get(u, headers={"User-Agent": USER_AGENT}).status_code)
            except HttpError as e:
                m = re.search(r"HTTP (\d{3})", str(e))
                status = m.group(1) if m else "error"
            cache[u] = {"status": status, "checked": date.today().isoformat()}
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(cache, indent=1, sort_keys=True), encoding="utf-8")
    return {u: cache[u] for u in urls}


def add_links(g: Graph, bills: list[dict], checks: dict[str, dict] | None) -> None:
    for b in bills:
        links = bill_links(b)
        if not links:
            continue  # no official link: the app shows "No official link"
        bill = iri(b["id"])
        g.add((bill, NAV.officialUrl, Literal(links["page"])))
        if links.get("text"):
            g.add((bill, NAV.officialTextUrl, Literal(links["text"])))
        if checks and links["page"] in checks:
            c = checks[links["page"]]
            g.add((bill, NAV.urlStatus, Literal(c["status"])))
            g.add((bill, NAV.urlChecked, Literal(c["checked"], datatype=XSD.date)))


def static_graph(paths: dict) -> Graph:
    """What every bill shares: the ontology, AAA's codes (local file) and the search vocabulary."""
    g = Graph()
    for name in ("nav.ttl", "aaa_codes.ttl", "vocab.ttl"):
        if (paths["ontology"] / name).exists():
            g.parse(paths["ontology"] / name, format="turtle")
    return g


class BillContext:
    """What building one bill's triples needs besides the bill: matchers, the other bills' labels
    (for companion links), link checks, and the per-provision side files (extractions, summaries,
    hand-written readings), loaded once."""

    def __init__(self, paths: dict, jurisdictions_cfg: dict, checks: dict[str, dict] | None,
                 ids_by_label: dict[str, str] | None = None) -> None:
        self.paths, self.jurisdictions_cfg, self.checks = paths, jurisdictions_cfg, checks
        self.ids_by_label = ids_by_label or {}
        self.matcher = Matcher.from_markdown(paths["vocabulary"])
        self.impact = ImpactMatcher.from_markdown(paths["vocabulary"])
        ex = paths.get("extractions")
        self.extractions = json.loads(ex.read_text(encoding="utf-8")) if ex and ex.exists() else []
        su = paths.get("summaries")
        self.summaries = json.loads(su.read_text(encoding="utf-8")) if su and su.exists() else []


def bill_graph(b: dict, ctx: BillContext) -> Graph:
    """One bill's triples: the bill, its provisions and their labels, cues and mentions, its
    extractions (from the record's sections, else the extractions file), rule-based concepts for
    the rest, its summary, hand-written readings and official links. The static graph is not
    included. Building every bill this way and adding the static graph gives build()."""
    g = Graph()
    kg.add_bill(g, b, ctx.jurisdictions_cfg.get(b["jurisdiction"], {}), ctx.matcher,
                {**ctx.ids_by_label, b["bill"]: b["id"]}, ctx.impact)
    own = {s["id"] for s in b["sections"]}
    from_record = [s["extraction"] for s in b["sections"] if s.get("extraction")]
    kg.add_extraction_records(g, from_record or [r for r in ctx.extractions if r["provision"] in own])
    kg.add_rule_based_concepts(g, ctx.matcher)
    kg.add_summary_records(g, [b["summary"]] if b.get("summary") else [r for r in ctx.summaries if r["bill"] == b["id"]])
    kg.add_reading_records(g, reading_records(ctx.paths["readings_fixture"], [b], only_loaded=True), method="hand-written")
    add_links(g, [b], ctx.checks)
    return g


def build(bills: list[dict], paths: dict, jurisdictions_cfg: dict, checks: dict[str, dict] | None) -> Graph:
    g = static_graph(paths)
    ctx = BillContext(paths, jurisdictions_cfg, checks, {b["bill"]: b["id"] for b in bills})
    for b in bills:
        g += bill_graph(b, ctx)
    return g
