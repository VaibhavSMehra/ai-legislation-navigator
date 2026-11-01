"""Two-stage taxonomy classification: prompts, JSON schemas, section trimming, quote checks.

Stage 1 sees the section and the 11 cluster descriptions and decides whether the section
qualifies (creates, changes, restricts, permits, funds, studies, or directs action on AI)
and which 1-3 clusters it addresses. Stage 2 runs once per chosen cluster and sees only that
cluster's topics (definition, Includes, Boundary) plus the cluster's "other" code; it returns
codes with a verbatim evidence quote, confidence, and legal effect, and flags watchlist themes
whose related families include the cluster.

The taxonomy text is confidential: it goes only to the local model, never into shared outputs.
"""

from __future__ import annotations

import re
import unicodedata

LEGAL_EFFECTS = ["requires", "prohibits", "permits", "funds", "studies", "other"]
CONFIDENCE = ["high", "medium", "low"]

SYSTEM = ("You classify sections of U.S. federal and state bills against a taxonomy of AI legislation. "
          "Use only the section text given. Answer with JSON that matches the schema.")

QUALIFY_TEST = ("A section qualifies when it creates, changes, restricts, permits, funds, studies, or directs "
                "action on AI. A passing mention of AI (a name, a list item, background) does not qualify.")


def trim_section(text: str, spans: list, max_chars: int, window: int) -> str:
    """Keep the whole section if short; otherwise the text around AI mentions, joined with ' … '."""
    if len(text) <= max_chars:
        return text
    if not spans:
        return text[:max_chars] + " …"
    ranges = []
    for s, e, _ in sorted(spans):
        lo, hi = max(0, s - window), min(len(text), e + window)
        if ranges and lo <= ranges[-1][1]:
            ranges[-1][1] = max(ranges[-1][1], hi)
        else:
            ranges.append([lo, hi])
    out, used = [], 0
    for lo, hi in ranges:
        piece = text[lo:hi]
        if used + len(piece) > max_chars:
            piece = piece[: max(0, max_chars - used)]
        if piece:
            out.append(piece)
            used += len(piece)
        if used >= max_chars:
            break
    return ("… " if ranges[0][0] > 0 else "") + " … ".join(out) + " …"


def _context(bill_title: str, label: str, heading: str, definitions: str, text: str) -> str:
    parts = [f"Bill: {bill_title}"]
    if definitions:
        parts.append(f"Definitions from this bill (excerpts):\n{definitions}")
    parts.append(f"Section {label}{' — ' + heading if heading else ''}:\n<<<\n{text}\n>>>")
    return "\n\n".join(parts)


def stage1_prompt(ctx: dict, clusters: list[dict], max_clusters: int,
                  excluded: list[str] | None = None) -> tuple[str, dict]:
    # p2: one cluster by default; extra clusters only with their own quote from the section.
    # p3: a retry passes `excluded`, the clusters stage 2 already found no topic in.
    if excluded:
        clusters = [c for c in clusters if c["code"] not in excluded]
    lines = "\n".join(f"{c['code']}: {c['title']}. {c['description']}" for c in clusters)
    retry_note = (f"\nClusters {', '.join(excluded)} were checked and have no topic that fits this section; "
                  "choose among the clusters below, or answer that the section does not qualify.\n"
                  if excluded else "")
    user = (f"{QUALIFY_TEST}\n{retry_note}\n{_context(**ctx)}\n\nClusters:\n{lines}\n\n"
            "Return qualifies (true or false) and reason (one sentence).\n"
            "main_cluster: the ONE cluster whose subject the section mainly acts on, with main_quote: 5 to 30 "
            "words copied verbatim from the section that show it.\n"
            f"extra_clusters: usually empty. Add a cluster (at most {max_clusters - 1}) only if the section ALSO "
            "contains a separate provision that itself acts on that cluster's subject; a topic mentioned in "
            "passing, a research area, or a list item is not enough. Each needs its own verbatim quote.\n"
            "If the section does not qualify, still name the closest main_cluster; it will be ignored.")
    codes = [c["code"] for c in clusters]
    schema = {
        "type": "object",
        "properties": {
            "qualifies": {"type": "boolean"},
            "reason": {"type": "string"},
            "main_cluster": {"type": "string", "enum": codes},
            "main_quote": {"type": "string"},
            "extra_clusters": {"type": "array", "maxItems": max_clusters - 1, "items": {
                "type": "object",
                "properties": {"code": {"type": "string", "enum": codes}, "quote": {"type": "string"}},
                "required": ["code", "quote"]}},
        },
        "required": ["qualifies", "reason", "main_cluster", "main_quote", "extra_clusters"],
    }
    return user, schema


def stage1_clusters(data: dict | None) -> list[dict]:
    """[{code, quote}] from a stage-1 answer, main cluster first (p2 shape or p1's flat list)."""
    if not data:
        return []
    if "main_cluster" in data:
        return [{"code": data["main_cluster"], "quote": data.get("main_quote", "")}] + list(data.get("extra_clusters") or [])
    return [c if isinstance(c, dict) else {"code": c, "quote": ""} for c in data.get("clusters") or []]


def stage2_prompt(ctx: dict, cluster: dict, topics: list[dict], other: dict | None,
                  watch: list[dict]) -> tuple[str, dict]:
    """Stage-2 prompt for one cluster. `other` is the cluster's X99 code, or None for a narrowed
    cross-cutting check that offers only some topics (p4)."""
    topic_lines = "\n".join(
        f"{t['code']} {t['title']}. {t['definition']} Includes: {t['includes']} Boundary: {t['boundary']}"
        for t in topics)
    watch_lines = "\n".join(f"{w['code']} {w['title']}: {w['definition']}" for w in watch)
    other_line = (f"{other['code']} {other['title']}: use only if the section fits this cluster but no topic above.\n"
                  if other else "Only these topics are offered; answer fits_cluster false if none of them applies.\n")
    user = (
        f"{_context(**ctx)}\n\nCluster {cluster['code']}: {cluster['title']}.\nTopics:\n{topic_lines}\n"
        f"{other_line}"
        + (f"\nWatchlist themes (flag only if the section itself directly addresses one):\n{watch_lines}\n"
           if watch else "")
        + "\nfits_cluster: false if, read closely, the section does not act on this cluster's subject at all; "
          "then return no labels.\n"
          "labels: each topic code the section acts on (usually one; add another only if a different part of "
          "the section acts on that topic). Respect each topic's Boundary. "
          "For each: evidence_quote, 5 to 40 words copied verbatim from the section text that support the code "
          "(each code needs its own quote; do not reuse one quote for several codes); "
          "confidence: high if the quoted text directly does what the topic describes, medium if it is related "
          "but partial or indirect, low if it is a stretch; legal_effect of the quoted text: requires (a duty), "
          "prohibits (shall not / may not / unlawful), permits (an authority or option), funds (money), "
          "studies (a study, report, or assessment), or other.\n"
          "watchlist: the watchlist codes the section itself directly addresses (usually none)."
    )
    codes = [t["code"] for t in topics] + ([other["code"]] if other else [])
    schema = {
        "type": "object",
        "properties": {
            "fits_cluster": {"type": "boolean"},
            "labels": {"type": "array", "minItems": 0, "maxItems": 3, "items": {
                "type": "object",
                "properties": {"code": {"type": "string", "enum": codes},
                               "evidence_quote": {"type": "string"},
                               "confidence": {"type": "string", "enum": CONFIDENCE},
                               "legal_effect": {"type": "string", "enum": LEGAL_EFFECTS}},
                "required": ["code", "evidence_quote", "confidence", "legal_effect"]}},
            "watchlist": {"type": "array", "items": {"type": "string", "enum": [w["code"] for w in watch] or ["none"]}},
        },
        "required": ["fits_cluster", "labels", "watchlist"],
    }
    return user, schema


def watch_for_cluster(watchlist: list[dict], cluster: str) -> list[dict]:
    """Watchlist themes whose related families include this cluster (e.g. "C" or "B02")."""
    return [w for w in watchlist if any(r.strip()[:1] == cluster for r in w["related"])]


_PUNCT = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "—": "-", "–": "-", " ": " "})


def normalize(s: str) -> str:
    s = unicodedata.normalize("NFKC", s).translate(_PUNCT)
    return " ".join(s.split()).lower()


def quote_ok(quote: str, text: str) -> bool:
    """True if the quote is a verbatim substring of the section (whitespace and quote marks normalized)."""
    q = normalize(quote).strip(" .\"'")
    return len(q) >= 10 and q in normalize(text)


def check_stage1(data: dict | None, cluster_codes: set[str], max_clusters: int) -> list[str]:
    if data is None:
        return ["invalid JSON"]
    problems = []
    if not isinstance(data.get("qualifies"), bool):
        problems.append("qualifies missing")
    cl = [c["code"] for c in stage1_clusters(data)] if data.get("qualifies") else []
    if any(c not in cluster_codes for c in cl):
        problems.append(f"unknown cluster in {cl}")
    if len(cl) > max_clusters:
        problems.append("too many clusters")
    if data.get("qualifies") and not cl:
        problems.append("qualifies with no cluster")
    return problems


def strip_dupes(labels: list[dict]) -> list[dict]:
    seen, out = set(), []
    for lab in labels:
        if lab.get("code") not in seen:
            seen.add(lab.get("code"))
            out.append(lab)
    return out


_WORDS = re.compile(r"\w+")


def quote_words(quote: str) -> int:
    return len(_WORDS.findall(quote))
