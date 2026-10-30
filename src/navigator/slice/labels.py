"""Plain-language topic labels (config/topic_labels.yaml, gitignored; drafted locally by
scripts/draft_topic_labels.py). The UI shows a label and keeps the code as a small tag.

Without the file (hosted builds), or with TOPIC_LABELS=off, label(code) is the code itself.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[3]
PATH = ROOT / "config" / "topic_labels.yaml"


@lru_cache(maxsize=1)
def load() -> dict[str, dict]:
    if os.environ.get("TOPIC_LABELS", "").lower() == "off" or not PATH.exists():
        return {}
    return (yaml.safe_load(PATH.read_text(encoding="utf-8")) or {}).get("labels", {})


def label(code: str) -> str:
    return load().get(code, {}).get("label") or code


def enabled() -> bool:
    return bool(load())
