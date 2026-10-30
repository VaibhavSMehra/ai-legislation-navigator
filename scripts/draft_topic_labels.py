"""Draft plain-language labels for every topic code with the local model (Ollama; cached).

For each code in config/taxonomy.yaml (topics and "other" codes) the model writes a short
user-facing name and 5-10 everyday synonyms. Output:
  config/topic_labels.yaml                 (gitignored: derived from the confidential taxonomy)
  data/processed/topic_labels_review.md    the first --review codes side by side with their titles

The taxonomy is read only here and sent only to the local model. The console shows counts and
codes, never titles, definitions or the drafted labels. Re-running keeps entries whose
`reviewed: true` was set by hand and redrafts the rest.

    python scripts/draft_topic_labels.py [--limit N] [--review 10]
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from navigator.llm.cache import DiskCache  # noqa: E402
from navigator.llm.ollama_client import OllamaClient  # noqa: E402

OUT = ROOT / "config" / "topic_labels.yaml"
REVIEW = ROOT / "data" / "processed" / "topic_labels_review.md"
VERSION = "l1"  # bump when the prompt changes
SYSTEM = ("You name legal-research topics for non-lawyers. Use plain, everyday English. Answer with JSON that "
          "matches the schema.")
SCHEMA = {"type": "object", "required": ["label", "synonyms"], "properties": {
    "label": {"type": "string"},
    "synonyms": {"type": "array", "minItems": 5, "maxItems": 10, "items": {"type": "string"}}}}
CODE = re.compile(r"\b[A-K]\d{2}\b|\bW0[1-4]\b")


def prompt(t: dict) -> str:
    includes = "; ".join(t.get("includes") or [])
    return (f"Topic title: {t['title']}\nDefinition: {t.get('definition', '')}\n"
            + (f"Includes: {includes}\n" if includes else "")
            + "\nWrite:\n- label: a short name a non-lawyer would understand, 2 to 4 words, no jargon, no codes.\n"
              "- synonyms: 5 to 10 everyday words or short phrases people might type when asking about this topic "
              "(for example in a search box). No codes, no repeats of the label.")


def clean(data: dict) -> tuple[dict | None, str]:
    label = re.sub(r"\s+", " ", str(data.get("label", ""))).strip().strip(".")
    syns, seen = [], {label.lower()}
    for s in data.get("synonyms") or []:
        s = re.sub(r"\s+", " ", str(s)).strip().strip(".")
        if s and s.lower() not in seen and not CODE.search(s) and len(s) <= 60:
            seen.add(s.lower())
            syns.append(s)
    if not label or CODE.search(label) or len(label.split()) > 6:
        return None, "bad label"
    if len(syns) < 5:
        return None, f"only {len(syns)} usable synonyms"
    return {"label": label, "synonyms": syns[:10]}, ""


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--limit", type=int, default=None, help="first N codes (test runs)")
    ap.add_argument("--review", type=int, default=10, help="codes to put in the review file")
    args = ap.parse_args()

    cfg = yaml.safe_load((ROOT / "config" / "llm.yaml").read_text(encoding="utf-8"))
    client = OllamaClient(cfg["ollama"], cfg["refuse_model_substrings"])
    print(f"Ollama {client.check()['server_version']}: {client.model}")
    cache = DiskCache(ROOT / "data" / "cache" / "llm")
    tax = yaml.safe_load((ROOT / "config" / "taxonomy.yaml").read_text(encoding="utf-8"))
    entries = [*tax["topics"], *tax["other_codes"]][: args.limit]
    old = yaml.safe_load(OUT.read_text(encoding="utf-8"))["labels"] if OUT.exists() else {}

    labels, failed, t0 = {}, [], time.perf_counter()
    for k, t in enumerate(entries, 1):
        code = t["code"]
        if old.get(code, {}).get("reviewed"):
            labels[code] = old[code]
            continue
        key = DiskCache.key(task="topic_label", task_version=VERSION, model=client.model, code=code,
                            text=prompt(t))
        hit = cache.get(key)
        data = hit["data"] if hit and hit.get("data") else None
        for _ in range(0 if data else 2):
            r = client.chat_json(SYSTEM, prompt(t), SCHEMA, 300)
            if r.data and clean(r.data)[0]:
                data = r.data
                cache.put(key, {"data": data, "task": "topic_label", "code": code})
                break
        entry, why = clean(data or {})
        if entry is None:
            failed.append(f"{code} ({why or 'no reply'})")
            continue
        labels[code] = {**entry, "reviewed": False}
        if k % 10 == 0:
            print(f"  {k}/{len(entries)} ({time.perf_counter() - t0:.0f}s)", flush=True)

    out = {"_note": "Drafted by the local model from config/taxonomy.yaml; confidential (gitignored). Set "
                    "reviewed: true on an entry after checking it; re-runs keep reviewed entries.",
           "model": client.model, "version": VERSION,
           "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "labels": labels}
    OUT.write_text(yaml.safe_dump(out, sort_keys=False, allow_unicode=True, width=110), encoding="utf-8")

    titles = {t["code"]: t["title"] for t in entries}
    lines = ["# Topic labels: review sample", "",
             f"First {args.review} codes. Edit config/topic_labels.yaml directly and set `reviewed: true` on "
             "entries you accept.", ""]
    for code in list(labels)[: args.review]:
        e = labels[code]
        lines += [f"## {code}: {e['label']}", f"- taxonomy title: {titles.get(code, '')}",
                  f"- synonyms: {', '.join(e['synonyms'])}", ""]
    REVIEW.parent.mkdir(parents=True, exist_ok=True)
    REVIEW.write_text("\n".join(lines), encoding="utf-8")
    print(f"{len(labels)}/{len(entries)} codes labeled in {time.perf_counter() - t0:.0f}s; "
          f"failed: {', '.join(failed) or 'none'}")
    print(f"wrote {OUT.relative_to(ROOT)} and {REVIEW.relative_to(ROOT)} (both gitignored)")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
