"""Stanza constituency parser with a disk cache (data/torf/parses.jsonl, gitignored).

The cache key is the text's SHA-256 plus the parser identity, so a parser upgrade re-parses and
the audit log's parser version always matches what produced the trees. Stanza is only needed by
scripts/build_torf.py; the web app reads stored results and never imports this module.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from navigator.torf.trees import Sentence, sentence_from_record

ROOT = Path(__file__).resolve().parents[3]
MODEL_DIR = ROOT / "data" / "models" / "stanza"
CACHE = ROOT / "data" / "torf" / "parses.jsonl"


class StanzaParser:
    def __init__(self, model_dir: Path = MODEL_DIR, cache: Path = CACHE) -> None:
        import stanza
        self._nlp = stanza.Pipeline("en", dir=str(model_dir), processors="tokenize,mwt,pos,lemma,constituency",
                                    download_method=None, logging_level="WARN", use_gpu=False)
        package = self._nlp.processors["constituency"].config.get("model_path", "constituency")
        self.identity = f"stanza {stanza.__version__} en constituency ({Path(package).name})"
        self.cache_path = cache
        self.cache: dict[str, list[dict]] = {}
        if cache.exists():
            for line in cache.open(encoding="utf-8"):
                r = json.loads(line)
                self.cache[r["key"]] = r["sentences"]

    def _key(self, text: str) -> str:
        return hashlib.sha256(f"{self.identity}\n{text}".encode()).hexdigest()

    def parse(self, text: str) -> list[Sentence]:
        return self.parse_many([text])[0]

    def parse_many(self, texts: list[str], batch: int = 20) -> list[list[Sentence]]:
        """Parse the texts not yet cached in batches (Stanza batches sentences across documents,
        about twice as fast as one call per text), appending each batch to the cache."""
        import stanza
        todo = list(dict.fromkeys(t for t in texts if t.strip() and self._key(t) not in self.cache))
        for i in range(0, len(todo), batch):
            chunk = todo[i:i + batch]
            docs = self._nlp.bulk_process([stanza.Document([], text=t) for t in chunk])
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            with self.cache_path.open("a", encoding="utf-8", newline="\n") as f:
                for t, d in zip(chunk, docs):
                    recs = [{"tree": str(s.constituency), "words": [_word(w) for w in s.words]} for s in d.sentences]
                    self.cache[self._key(t)] = recs
                    f.write(json.dumps({"key": self._key(t), "sentences": recs}, ensure_ascii=False) + "\n")
            print(f"  parsed {min(i + batch, len(todo))}/{len(todo)} new texts", flush=True)
        return [[sentence_from_record(r) for r in self.cache.get(self._key(t), [])] for t in texts]


def _word(w) -> list:
    tok = w.parent  # a multi-word token ("cannot" -> "can" "not") carries the character span
    return [w.text, (w.lemma or w.text).lower(), w.xpos or "",
            w.start_char if w.start_char is not None else tok.start_char,
            w.end_char if w.end_char is not None else tok.end_char]
