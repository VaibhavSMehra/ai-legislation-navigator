"""Conversational narration (CHAT_MODE=conversational): the local model writes the answer from the
facts the code computed, and code checks every sentence before it is shown.

  facts      the cited facts answer.ask built (bill, section, heading, label, quoted text), at most
             MAX_FACTS of them, numbered, each with its bill's status (law, pending, vetoed, failed):
             without it the model writes that a pending bill "prohibits" something.
  the model  qwen3:8b (local, via Ollama, the chat settings in config/llm.yaml) writes 2 to 4 plain
             sentences that answer the question first, each ending in the numbers of the facts it
             uses ("[2][5]"), at temperature 0 with a fixed seed. Code turns the numbers into
             [cite:<node-id>] tags: the model never writes an ID, and short markers keep the call
             within the time budget (a 40-character tag costs ~15 output tokens). Answers are cached
             on disk (data/cache/chat), keyed on the question, the facts and the version.
  checks     a sentence that answers yes or no, or says something is legal, allowed or prohibited, is
             dropped: the facts say what bills provide, never what is lawful; so is "the only bill
             ...", since the model sees a few facts, not everything loaded; so is one comparing
             places in words ("Nevada has more
             bills"), which no number check can catch: the side-by-side table gives those counts.
             A sentence with no fact number, or a number that isn't a fact, is dropped; grounded()
             drops one stating a number found neither in the facts it cites nor in the question,
             unless it counts the bills or facts it cites ("Three bills ..." citing three);
             answer.verify() then drops one that names a bill without citing it. If nothing
             survives, or the model can't be reached, the templated sentences are used instead.

Findings (what the loaded text doesn't contain, the in-force / pending split) are computed and shown
above the answer; the model doesn't restate them.
"""

from __future__ import annotations

import logging
import re
from functools import lru_cache
from pathlib import Path

import yaml

from navigator.slice.answer import CITE

ROOT = Path(__file__).resolve().parents[1]
log = logging.getLogger(__name__)
MAX_FACTS = 8  # the rest are named by answer.ask's closing line; more would slow the call
FACT_CHARS = 320  # per fact line: the quoted text is cut, never the bill or section
NUMBER = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?(?!\w)")
MARK = re.compile(r"\s*\[(\d{1,2})\]")
# A sentence ends at markers followed by a capital or the end: "TN HB 2052 [5] and TN SB 1998 [6] do X
# [7]." is one sentence with markers inside it.
PIECE = re.compile(r".+?(?:\s*\[\d{1,2}\])+\.?(?=\s+[A-Z]|\s*$)")
WORDS = {w: str(n) for n, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve".split())}
WORD = re.compile(r"\b(" + "|".join(WORDS) + r")\b", re.I)
VERDICT = re.compile(r"^\s*(?:yes|no)\b|\bthe only\b|\b(?:can|may|cannot|can't)\s+(?:not\s+)?be\s+used\b|"
                     r"\b(?:is|are)\s+(?:not\s+)?(?:legal|illegal|lawful|unlawful|allowed|permitted|prohibited|banned)\b", re.I)
RANKS_PLACES = re.compile(r"\b(?:more|fewer|less|most|least|larger|smaller|greater|similar|different|same)\b", re.I)

SYSTEM = """You write short answers about U.S. AI legislation for a legal research team, using only the numbered facts given.

Rules:
- Answer the question in the first sentence, in plain English, then add what matters most.
- Write 2 to 4 sentences, at most 40 words each. End each sentence with the numbers of the facts it uses, like [2][5].
- A sentence that names a bill uses a fact about that bill. Name at most 3 bills in one sentence.
- Use only what the facts say. Do not add numbers, dates, places, bills or outcomes that are not in them.
- Never answer yes or no, and never say whether something is legal or allowed: say what the bills provide.
- When comparing places, state each place's facts; do not say which has more or that they are similar.
- Each fact gives its bill's status. Only a bill with status law is in force: say what it provides. For any other status say what the bill would do; never say it bans, prohibits, requires or allows anything.
- Call a label "pending review" when its fact does.
- Do not mention facts, citations or these rules in the text."""

# The reader's angle (config/roles.yaml): order and framing only, never new facts. The checks below
# apply unchanged, so a sentence claiming an effect no fact states is still dropped.
ROLE_RULES = """

The reader is {angle}
- Your first sentence gives the fact that matters most to this reader, framed for them.
- Choose and order the facts for this reader; leave out facts that don't bear on their angle when others do.
- State only what the facts say. If no fact touches the reader's angle, say plainly what the bill does; never infer an effect on them.
- Never name an agency, court, office, law or enforcer the facts don't name, and never say who benefits or why: that is commentary, not the bill."""

# A run of capitalised words ("Business and Professions Commission"): with a reader's angle the model
# reaches for names to sound specific, so each must appear in the facts the sentence cites.
NAME = re.compile(r"\b[A-Z][a-z]+(?:\s+(?:of|and|for|the|on|in)\s+|\s+)[A-Z][a-z]+(?:(?:\s+(?:of|and|for|the|on|in))?\s+[A-Z][a-z]+)*")


# With a reader's angle the model also adds commentary on what the bill means for that reader
# ("..., which affects AAA's services"), or claims what a bill lacks: neither is in the facts.
COMMENTARY = re.compile(r"\bwhich (?:may |could |can |would |will )?(?:affect|impact|benefit|help|influence|shape|align|support|matter)"
                        r"|\b(?:does|do) not (?:establish|specify|include|provide|create|address|mention|set)", re.I)
READER = re.compile(r"\b(?:AAA|legal aid|legal services|arbitrators?|lawyers?|attorneys?|clients?)\b", re.I)


def no_commentary(sentence: str, cited_text: str) -> bool:
    """No "which affects ..." clause, no claim about what a bill lacks, and no mention of the reader
    (AAA, arbitrators, clients ...) unless the cited facts themselves say it."""
    plain, known = CITE.sub("", sentence), cited_text.lower()
    return not COMMENTARY.search(plain) and all(m.group(0).lower() in known for m in READER.finditer(plain))


def names_grounded(sentence: str, cited_text: str) -> bool:
    """Every multi-word proper name in the sentence appears in the text of the facts it cites."""
    plain, known = CITE.sub("", sentence), " ".join(cited_text.lower().split())
    names = [m.group(0) for m in NAME.finditer(plain)]
    names = [re.sub(r"^(?:The|It|This|Its|A|An)\s+", "", n) for n in names]  # a sentence's first word isn't a name
    return all(n.lower() in known for n in names if " " in n)


def role_system(role: str | None) -> str:
    """SYSTEM plus the reader's angle, or SYSTEM alone for no role (or an unknown one)."""
    from app import service
    angle = (service.roles().get(role or "") or {}).get("angle", "").strip()
    return SYSTEM + ROLE_RULES.format(angle=angle.rstrip(".") + ".") if angle else SYSTEM


SCHEMA = {"type": "object", "required": ["sentences"], "properties": {
    "sentences": {"type": "array", "minItems": 1, "maxItems": 4, "items": {"type": "string"}}}}


@lru_cache(maxsize=None)
def settings() -> dict:
    from app import planner
    s = planner.settings()  # the plan's model, context and seed: one loaded model serves both calls
    chat = yaml.safe_load((ROOT / "config" / "llm.yaml").read_text(encoding="utf-8")).get("chat") or {}
    return {**s, "max_tokens": (chat.get("max_output_tokens") or {}).get("narrate", 220),
            "version": chat.get("narrate_version", "cn1")}


def _clip(text: str, n: int) -> str:
    text = " ".join(str(text).split())
    if len(text) <= n:
        return text
    cut = text[:n].rsplit(" ", 1)[0].rstrip(",;:") + "…"
    return cut + '"' if cut.count('"') % 2 else cut  # close a quote the cut left open


def fact_lines(facts: list[dict]) -> str:
    return "\n".join(f"[{n}] {_clip(f['fact'], FACT_CHARS)}" + (f" (bill status: {f['status']})" if f.get("status") else "")
                     for n, f in enumerate(facts[:MAX_FACTS], 1))


def user_prompt(question: str, facts: list[dict], role: str | None = None) -> str:
    """With a reader role, the question names the reader again (the model weighs the user turn more
    than the system rules) and says the facts come in that reader's order (answer._bill_summary)."""
    from app import service
    r = service.roles().get(role or "") or {}
    ask = question.strip()
    if r.get("angle"):
        ask += (f"\nReader: {r.get('label', role)}. The facts are in this reader's order: begin with fact 1, "
                "and say only what the facts say.")
    return f"Question: {ask}\n\nFacts:\n{fact_lines(facts)}\n\nAnswer:"


def pieces(text: str) -> list[str]:
    """One string may hold several sentences ("... [1]. S. 2117 ... [2]."): each, with its markers."""
    found = PIECE.findall(text.strip())
    return [p.strip() for p in found] or [text.strip()]


def tagged(sentence: str, facts: list[dict]) -> str:
    """"... [2][5]." -> "... . [cite:<id of fact 2>] [cite:<id of fact 5>]"; "" when a marker is
    missing or names no fact."""
    nums = [int(n) for n in MARK.findall(sentence)]
    if not nums or not all(1 <= n <= min(len(facts), MAX_FACTS) for n in nums):
        return ""
    text = MARK.sub("", sentence).strip().rstrip(",;:").rstrip()  # "the Commission, [1]" ends "Commission."
    text = text[:1].upper() + text[1:]  # a piece split after "...," starts lower-case
    text = text if text[-1:] in ".?!" else text + "."
    tags: list[str] = []
    for n in dict.fromkeys(nums):
        f = facts[n - 1]
        tags += [f["cite"]] + list(f.get("also", []))  # a fact naming several bills cites each
    return text + " " + " ".join(f"[cite:{c}]" for c in dict.fromkeys(tags))


def grounded(sentence: str, facts: dict[str, str], question: str, bill=lambda c: c) -> bool:
    """Every number the sentence states (in digits or words) appears in a fact it cites or in the
    question, or counts the bills or facts it cites. `bill(cite)` names a cite's bill."""
    cites = CITE.findall(sentence)
    cited = " ".join(facts.get(c, "") for c in cites) + " " + question
    known = {n.replace(",", "") for n in NUMBER.findall(cited)}
    known |= {str(len(set(cites))), str(len({bill(c) for c in cites}))}
    text = CITE.sub(" ", sentence)
    stated = NUMBER.findall(text) + [WORDS[w.lower()] for w in WORD.findall(text)
                                     if w.lower() != "one"]  # "one of the bills" isn't a count
    return all(n.replace(",", "") in known for n in stated)


def allowed(sentence: str, places: bool = False) -> bool:
    """False for a yes/no verdict, and, in a place comparison, for a comparison made in words."""
    text = CITE.sub(" ", sentence)
    return not VERDICT.search(text) and not (places and RANKS_PLACES.search(text))


def _bill(cite: str) -> str:
    """"us-fed/119/hr/9715/sec-2" -> "us-fed/119/hr/9715"."""
    return "/".join(cite.split("/")[:4])


class Narrator:
    """The local model, its cache and its settings (one per process)."""

    def __init__(self) -> None:
        from navigator.llm.cache import DiskCache
        from navigator.llm.ollama_client import OllamaClient
        s = settings()
        self.client = OllamaClient(s["ollama"], s["refuse"])
        self.cache = DiskCache(ROOT / "data" / "cache" / "chat")
        self.max_tokens, self.version = s["max_tokens"], s["version"]
        self.last_seconds = 0.0

    def write(self, question: str, facts: list[dict], role: str | None = None) -> list[str]:
        """Model sentences, tagged and passing grounded(); [] if the model gives nothing usable.
        `role` (config/roles.yaml) sets the reader's angle; the cache keys on it through the prompt."""
        from navigator.llm.cache import DiskCache
        user, system = user_prompt(question, facts, role), role_system(role)
        k = DiskCache.key(task="narrate", version=self.version, model=self.client.model, system=system, user=user)
        if (hit := self.cache.get(k)) is not None:
            self.last_seconds = 0.0
            data = hit["data"]
        else:
            r = self.client.chat_json(system, user, SCHEMA, self.max_tokens, retries=1)
            self.last_seconds = r.seconds
            log.info("narrate: %.1fs, %d prompt + %d output tokens: %s", r.seconds, r.prompt_tokens,
                     r.output_tokens, r.raw[:800])
            data = r.data if isinstance(r.data, dict) else None
            if data is not None:  # a failure isn't cached: the next ask tries again
                self.cache.put(k, {"data": data, "user": user})
        texts = {f["cite"]: f["fact"] for f in facts}
        texts.update({a: f["fact"] for f in facts for a in f.get("also", [])})
        every: dict[str, str] = {}  # several facts can share a cite (a summary sentence and its section)
        for f in facts:
            for c in [f["cite"], *f.get("also", [])]:
                every[c] = every.get(c, "") + " " + f["fact"]
        places = any(f.get("kind") == "place" for f in facts)
        out = []
        for raw in (p for x in (data or {}).get("sentences", []) for p in pieces(str(x))):
            s = tagged(raw, facts)
            if s and grounded(s, texts, question, _bill) and allowed(s, places) and (
                    not role or (names_grounded(s, cited := " ".join(every.get(c, "") for c in CITE.findall(s)))
                                 and no_commentary(s, cited))):
                out.append(s)
            elif str(raw).strip():
                log.info("narrate: dropped (no valid fact number, an unsupported number, or a verdict): %s", str(raw)[:200])
        return out


_narrator: Narrator | None = None


def narrator() -> Narrator:
    global _narrator
    if _narrator is None:
        _narrator = Narrator()
    return _narrator
