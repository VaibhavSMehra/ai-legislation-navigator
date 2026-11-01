"""Semantic matching with a local sentence-transformers model (downloaded once, runs locally).

  question -> topics    each topic code is embedded as several short texts: its plain-language
                        label, each synonym (config/topic_labels.yaml), and its title + definition
                        (config/taxonomy.yaml). A code's score is its best text's cosine similarity.
  question -> sections  hybrid retrieval: BM25 over section words plus embedding similarity over
                        ~500-character chunks of section text, fused by reciprocal rank. The best
                        chunk is returned as the cited span.

Both indexes are built once (scripts/build_semantic_index.py) into data/semantic/ (gitignored: the
topic index embeds taxonomy definitions). Without them, or without the model, the app falls back
to the rule router and keyword lookup. No text leaves the machine; only the weights are downloaded.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
MODEL = "BAAI/bge-small-en-v1.5"  # 33M parameters, 384 dimensions, ~130 MB
MODELS_DIR = ROOT / "data" / "models"
# SEMANTIC_DIR overrides where the indexes live (the tests use a frozen copy built for their frozen graph).
INDEX_DIR = Path(os.environ.get("SEMANTIC_DIR") or ROOT / "data" / "semantic")


def default_index_dir() -> Path:
    return Path(os.environ.get("SEMANTIC_DIR") or ROOT / "data" / "semantic").resolve()
# bge models expect this instruction on short queries (not on the passages they're matched against).
QUERY_INSTRUCTION = "Represent this sentence for searching relevant passages: "
CHUNK_CHARS = 500

STOP = set("""a an and are as at be bills bill by can do does for from give how i in into is it its me of on or
show tell that the their them there these this to us was we what whats which who with about any all ai
artificial intelligence federal congress law laws legislation please summarize summary summarise landscape
overview happening going current currently state address addresses addressing deal deals dealing cover covers
mention mentions regarding concerning related relating relate say says talk about""".split())


def words(text: str, fold: bool = True) -> list[str]:
    """Lowercased content words; with `fold`, crude plural folding ("deepfakes" -> "deepfake")."""
    out = []
    for w in re.findall(r"[a-z][a-z0-9'-]+", text.lower()):
        w = w.strip("'-")
        if w in STOP or len(w) < 3:
            continue
        out.append(w[:-1] if fold and len(w) > 4 and w.endswith("s") and not w.endswith("ss") else w)
    return out


def chunks(text: str, size: int = CHUNK_CHARS) -> list[tuple[int, int]]:
    """(start, end) spans of about `size` characters, cut at sentence or clause ends where possible."""
    spans, start, n = [], 0, len(text)
    while start < n:
        end = min(n, start + size)
        if end < n:
            cut = max(text.rfind(". ", start + size // 2, end), text.rfind("; ", start + size // 2, end))
            end = cut + 1 if cut > 0 else end
        while start < end and text[start].isspace():
            start += 1
        if end > start:
            spans.append((start, end))
        start = end
    return spans


class Embedder:
    """The local model, loaded on first use from data/models/ (downloaded there once)."""

    def __init__(self, model: str = MODEL) -> None:
        self.name = model

    @cached_property
    def model(self):
        from sentence_transformers import SentenceTransformer
        try:  # once downloaded, load from disk without contacting Hugging Face
            return SentenceTransformer(self.name, cache_folder=str(MODELS_DIR), device="cpu", local_files_only=True)
        except OSError:
            return SentenceTransformer(self.name, cache_folder=str(MODELS_DIR), device="cpu")

    def encode(self, texts: list[str], query: bool = False) -> np.ndarray:
        if query:
            texts = [QUERY_INSTRUCTION + t for t in texts]
        v = self.model.encode(texts, batch_size=32, normalize_embeddings=True, show_progress_bar=False)
        return np.asarray(v, dtype=np.float32)


# Topics ----------------------------------------------------------------------------------------

@dataclass
class TopicIndex:
    codes: list[str]  # code of each embedded text
    kinds: list[str]  # "label" | "synonym" | "definition"
    vectors: np.ndarray

    @classmethod
    def build(cls, taxonomy: dict, labels: dict, emb: Embedder) -> TopicIndex:
        codes, kinds, texts = [], [], []
        for t in [*taxonomy["topics"], *taxonomy["other_codes"]]:
            code, lab = t["code"], labels.get(t["code"], {})
            items = ([("label", lab["label"])] if lab.get("label") else []) + \
                    [("synonym", s) for s in lab.get("synonyms", [])] + \
                    [("definition", f"{t['title']}. {t.get('definition', '')} {'; '.join(t.get('includes') or [])}")]
            for kind, text in items:
                codes.append(code)
                kinds.append(kind)
                texts.append(text.strip())
        return cls(codes, kinds, emb.encode(texts))

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(path, codes=np.array(self.codes), kinds=np.array(self.kinds), vectors=self.vectors)

    @classmethod
    def load(cls, path: Path) -> TopicIndex:
        d = np.load(path)
        return cls(list(d["codes"]), list(d["kinds"]), d["vectors"])

    def match(self, qvecs: np.ndarray, k: int = 3) -> list[tuple[str, float]]:
        """Top k codes by their best text's similarity to any of the query vectors."""
        sims = (qvecs @ self.vectors.T).max(axis=0)
        best: dict[str, float] = {}
        for code, s in zip(self.codes, sims):
            best[code] = max(best.get(code, -1.0), float(s))
        return sorted(best.items(), key=lambda kv: -kv[1])[:k]


# Sections --------------------------------------------------------------------------------------

@dataclass
class Hit:
    provision: str
    score: float  # fused (reciprocal rank) score
    dense: float  # best chunk's cosine similarity
    bm25: float
    start: int  # best chunk, as a span of the section text
    end: int


@dataclass
class SectionIndex:
    ids: list[str]
    texts: list[str]
    chunk_owner: np.ndarray  # section index of each chunk
    chunk_spans: np.ndarray  # (n, 2) start/end of each chunk in its section's text
    vectors: np.ndarray
    fingerprint: str = ""
    _bm25: object = field(default=None, repr=False)

    @staticmethod
    def fingerprint_of(ids: list[str], texts: list[str]) -> str:
        h = hashlib.sha256()
        for i, t in zip(ids, texts):
            h.update(i.encode())
            h.update(hashlib.sha256(t.encode()).digest())
        return h.hexdigest()[:16]

    @classmethod
    def build(cls, sections: list[tuple[str, str, str]], emb: Embedder) -> SectionIndex:
        """sections: (provision id, heading, text)."""
        owner, spans, texts = [], [], []
        for i, (_, heading, text) in enumerate(sections):
            for s, e in chunks(text):
                owner.append(i)
                spans.append((s, e))
                texts.append(f"{heading}. {text[s:e]}" if heading else text[s:e])
        ids, full = [s[0] for s in sections], [s[2] for s in sections]
        return cls(ids, full, np.array(owner), np.array(spans).reshape(-1, 2), emb.encode(texts),
                   cls.fingerprint_of(ids, full))

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(path, ids=np.array(self.ids), owner=self.chunk_owner, spans=self.chunk_spans,
                            vectors=self.vectors, fingerprint=np.array(self.fingerprint))

    @classmethod
    def load(cls, path: Path, texts_by_id: dict[str, str]) -> SectionIndex:
        d = np.load(path)
        ids = list(d["ids"])
        return cls(ids, [texts_by_id.get(i, "") for i in ids], d["owner"], d["spans"], d["vectors"],
                   str(d["fingerprint"]))

    @property
    def bm25(self):
        if self._bm25 is None:
            from rank_bm25 import BM25Okapi
            self._bm25 = BM25Okapi([words(t) or ["_"] for t in self.texts])
        return self._bm25

    def search(self, query: str, qvecs: np.ndarray, k: int = 12, rrf_k: int = 60) -> list[Hit]:
        """Top k sections by reciprocal-rank fusion of BM25 and dense (best chunk) similarity."""
        n = len(self.ids)
        sims = (qvecs @ self.vectors.T).max(axis=0)
        dense = np.full(n, -1.0, dtype=np.float32)
        best_chunk = np.zeros(n, dtype=int)
        for c, (i, s) in enumerate(zip(self.chunk_owner, sims)):
            if s > dense[i]:
                dense[i], best_chunk[i] = s, c
        q = words(query)
        bm = np.asarray(self.bm25.get_scores(q), dtype=np.float32) if q else np.zeros(n, dtype=np.float32)
        fused = np.zeros(n)
        for scores, use in ((dense, True), (bm, bool(q))):
            if not use:
                continue
            for rank, i in enumerate(np.argsort(-scores)):
                if scores[i] > 0:
                    fused[i] += 1.0 / (rrf_k + rank + 1)
        order = [i for i in np.argsort(-fused) if fused[i] > 0][:k]
        return [Hit(self.ids[i], float(fused[i]), float(dense[i]), float(bm[i]),
                    int(self.chunk_spans[best_chunk[i]][0]), int(self.chunk_spans[best_chunk[i]][1])) for i in order]


@dataclass
class Thresholds:
    """Calibrated on the test questions (scripts/build_semantic_index.py --calibrate)."""
    topic_strong: float = 0.64  # best topic score at or above this: use the topics without asking
    topic_margin: float = 0.03  # also use topics within this of the best one (up to 3)
    section_dense: float = 0.62  # a retrieved section counts if its best chunk is this similar...
    section_bm25: float = 3.5  # ...or its BM25 score is at least this


class Semantic:
    """What the app needs at run time: the model, both indexes, thresholds, and a query cache."""

    def __init__(self, emb: Embedder, topics: TopicIndex | None, sections: SectionIndex,
                 thresholds: Thresholds | None = None) -> None:
        self.emb, self.topics, self.sections = emb, topics, sections
        self.t = thresholds or Thresholds()
        self._q: dict[str, np.ndarray] = {}

    @classmethod
    def load(cls, texts_by_id: dict[str, str], index_dir: Path | None = None) -> Semantic | None:
        """None when the section index is missing or was built for different section texts."""
        index_dir = index_dir or default_index_dir()
        sec_path, top_path, meta_path = index_dir / "sections.npz", index_dir / "topics.npz", index_dir / "meta.json"
        if not sec_path.exists():
            return None
        sections = SectionIndex.load(sec_path, texts_by_id)
        if sections.fingerprint != SectionIndex.fingerprint_of(sections.ids, sections.texts) or \
                set(sections.ids) != set(texts_by_id):
            return None
        meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
        topics = TopicIndex.load(top_path) if top_path.exists() else None
        return cls(Embedder(meta.get("model", MODEL)), topics, sections, Thresholds(**meta.get("thresholds", {})))

    def qvecs(self, *texts: str) -> np.ndarray:
        out = []
        for t in texts:
            if t not in self._q:
                self._q[t] = self.emb.encode([t], query=True)[0]
            out.append(self._q[t])
        return np.stack(out)

    def topics_for(self, *texts: str, k: int = 3) -> list[tuple[str, float]]:
        texts = tuple(t for t in texts if t.strip())
        if self.topics is None or not texts:
            return []
        return self.topics.match(self.qvecs(*texts), k)

    def search(self, text: str, k: int = 12) -> list[Hit]:
        """Sections passing either threshold, best first."""
        if not text.strip():
            return []
        hits = self.sections.search(text, self.qvecs(text), k)
        return [h for h in hits if h.dense >= self.t.section_dense or h.bm25 >= self.t.section_bm25]

