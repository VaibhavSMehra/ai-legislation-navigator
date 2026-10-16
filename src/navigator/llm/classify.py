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

SYSTEM = ("You classify sections of U.S. federal bills against a taxonomy of AI legislation. "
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


def stage1_prompt(ctx: dict, clusters: list[dict], max_clusters: int) -> tuple[str, dict]:
    lines = "\n".join(f"{c['code']}: {c['title']}. {c['description']}" for c in clusters)
    user = (f"{QUALIFY_TEST}\n\n{_context(**ctx)}\n\nClusters:\n{lines}\n\n"
            f"Return qualifies (true or false); clusters: the 1 to {max_clusters} cluster codes the section "
            f"addresses, most important first (empty if it does not qualify); reason: one sentence.")
    schema = {
        "type": "object",
        "properties": {
            "qualifies": {"type": "boolean"},
            "clusters": {"type": "array", "items": {"type": "string", "enum": [c["code"] for c in clusters]},
                         "maxItems": max_clusters},
            "reason": {"type": "string"},
        },
        "required": ["qualifies", "clusters", "reason"],
    }
    return user, schema


def stage2_prompt(ctx: dict, cluster: dict, topics: list[dict], other: dict, watch: list[dict]) -> tuple[str, dict]:
    topic_lines = "\n".join(
        f"{t['code']} {t['title']}. {t['definition']} Includes: {t['includes']} Boundary: {t['boundary']}"
        for t in topics)
    watch_lines = "\n".join(f"{w['code']} {w['title']}: {w['definition']}" for w in watch)
    user = (
        f"{_context(**ctx)}\n\nCluster {cluster['code']}: {cluster['title']}.\nTopics:\n{topic_lines}\n"
        f"{other['code']} {other['title']}: use only if the section fits this cluster but no topic above.\n"
        + (f"\nWatchlist themes (flag only if the section itself directly addresses one):\n{watch_lines}\n"
           if watch else "")
        + "\nReturn labels: every topic code that applies (at least one). For each: evidence_quote, an exact "
          "quote of 5 to 40 words copied verbatim from the section text that supports the code; confidence "
          "(high, medium, low); legal_effect (requires, prohibits, permits, funds, studies, other). "
          "Also return watchlist: the watchlist codes that apply (usually none)."
    )
    codes = [t["code"] for t in topics] + [other["code"]]
    schema = {
        "type": "object",
        "properties": {
            "labels": {"type": "array", "minItems": 1, "maxItems": 4, "items": {
                "type": "object",
                "properties": {"code": {"type": "string", "enum": codes},
                               "evidence_quote": {"type": "string"},
                               "confidence": {"type": "string", "enum": CONFIDENCE},
                               "legal_effect": {"type": "string", "enum": LEGAL_EFFECTS}},
                "required": ["code", "evidence_quote", "confidence", "legal_effect"]}},
            "watchlist": {"type": "array", "items": {"type": "string", "enum": [w["code"] for w in watch] or ["none"]}},
        },
        "required": ["labels", "watchlist"],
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
    cl = data.get("clusters") or []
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
