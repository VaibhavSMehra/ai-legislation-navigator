"""Review queue: candidate readings and pending topic labels, and decisions written back as triples.

A decision is a nav:ReviewDecision appended to data/review/decisions.ttl (and applied to the
in-memory graph right away): pick reading A or B, mark the readings ambiguous, or accept or
reject a pending topic, always with a rationale. kg.apply_decisions replays the file on load.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from rdflib import RDF, RDFS, XSD, Graph, Literal

from navigator.slice.ontology import AAA, NAV, iri

DECISIONS = {"chosen", "ambiguous", "accept_topic", "reject_topic"}


def _decided(g: Graph) -> set[tuple[str, str]]:
    """(provision id, item) pairs already decided: item is 'readings', a topic code, or a TORF
    interpretation set ('torf/s3')."""
    out = set()
    for d in g.subjects(RDF.type, NAV.ReviewDecision):
        prov = g.value(g.value(d, NAV.decidesOn), NAV.nodeId)
        topic = g.value(d, NAV.decidedTopic)
        item = g.value(d, NAV.decidedItem)
        out.add((str(prov), str(topic).rsplit("/", 1)[1] if topic is not None else str(item or "readings")))
    return out


def decided_items(g: Graph) -> set[tuple[str, str]]:
    return _decided(g)


def pending(g: Graph) -> list[dict]:
    """Provisions with undecided readings or pending topics, with what's needed to decide."""
    done, out = _decided(g), []
    for prov in sorted(set(g.subjects(NAV.hasReading, None)) | set(g.subjects(NAV.hasPendingTopic, None))):
        pid = str(g.value(prov, NAV.nodeId))
        bill = next(g.subjects(NAV.hasProvision, prov))
        readings = sorted(({"id": str(r).split("/id/", 1)[1], "label": str(g.value(r, NAV.readingLabel)),
                            "text": str(g.value(r, NAV.readingText))} for r in g.objects(prov, NAV.hasReading)),
                          key=lambda r: r["label"])
        topics = sorted(str(t).rsplit("/", 1)[1] for t in g.objects(prov, NAV.hasPendingTopic)
                        if (pid, str(t).rsplit("/", 1)[1]) not in done)
        if (pid, "readings") in done:
            readings = []
        if not readings and not topics:
            continue
        out.append({"provision": pid, "bill": str(g.value(bill, NAV.title)), "bill_label": str(g.value(bill, RDFS.label)),
                    "bill_id": str(g.value(bill, NAV.nodeId)), "section": str(g.value(prov, NAV.sectionLabel)),
                    "heading": str(g.value(prov, NAV.heading)), "text": str(g.value(prov, NAV.text)),
                    "reasons": [str(r) for r in g.objects(prov, NAV.boundaryReason)],
                    "readings": readings, "pending_topics": topics})
    return out


def decide(g: Graph, path: Path | None, provision: str, decision: str, rationale: str, reviewer: str,
           reading: str | None = None, topic: str | None = None, cited: list[str] | None = None,
           at: str | None = None, item: str = "readings") -> str:
    """Record one decision in the graph and, if `path` is given, append it to that Turtle file.
    `cited` are provision IDs the reviewer relied on; `at` replays a saved decision's timestamp.
    `item` names what is decided: "readings" (candidate readings) or a TORF set ("torf/s3", with
    `reading` "torf/s3/I2"); a TORF reading is the set's nav:Interpretation node.
    Returns the decision's node ID."""
    if decision not in DECISIONS:
        raise ValueError(f"decision must be one of {sorted(DECISIONS)}")
    if not rationale.strip():
        raise ValueError("a rationale is required")
    if decision == "chosen" and not reading:
        raise ValueError("choose reading A or B")
    if decision in ("accept_topic", "reject_topic") and not topic:
        raise ValueError("name the topic code")
    now = at or datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    node_id = f"{provision}/decision/{now.replace(':', '')}"
    d, prov = iri(node_id), iri(provision)
    new = Graph()
    new.add((d, RDF.type, NAV.ReviewDecision))
    new.add((d, NAV.decidesOn, prov))
    new.add((d, NAV.decision, Literal(decision)))
    new.add((d, NAV.rationale, Literal(rationale.strip())))
    new.add((d, NAV.reviewer, Literal(reviewer.strip() or "unnamed")))
    new.add((d, NAV.decidedAt, Literal(now, datatype=XSD.dateTime)))
    if item != "readings":
        new.add((d, NAV.decidedItem, Literal(item)))
    if reading:
        node = f"{provision}/{reading}" if reading.startswith("torf/") else f"{provision}/reading/{reading}"
        new.add((d, NAV.chosenReading, iri(node)))
        if reading.startswith("torf/"):
            new.add((iri(node), NAV.selectedBy, d))
    if topic:
        new.add((d, NAV.decidedTopic, AAA[topic]))
    for c in cited or []:
        new.add((d, NAV.citesProvision, iri(c)))
    if path is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8", newline="\n") as f:
            f.write(new.serialize(format="nt"))  # N-Triples append cleanly and are valid Turtle
    for t in new:
        g.add(t)
    if topic:
        a = iri(f"{provision}/topic/{topic}")
        g.remove((prov, NAV.hasPendingTopic, AAA[topic]))
        if decision == "accept_topic":
            g.add((prov, NAV.hasTopic, AAA[topic]))
            g.set((a, NAV.status, Literal("accepted")))
        else:
            g.set((a, NAV.status, Literal("rejected")))
    return node_id
