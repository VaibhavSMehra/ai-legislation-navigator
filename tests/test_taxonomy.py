"""Checks on config/taxonomy.yaml. Skipped where the confidential file isn't present."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

TAXONOMY = Path(__file__).resolve().parents[1] / "config" / "taxonomy.yaml"
pytestmark = pytest.mark.skipif(not TAXONOMY.exists(), reason="confidential taxonomy.yaml not present")


@pytest.fixture(scope="module")
def tax():
    return yaml.safe_load(TAXONOMY.read_text(encoding="utf-8"))


def test_counts(tax):
    assert len(tax["clusters"]) == 11
    assert len(tax["topics"]) == 69
    assert len(tax["watchlist"]) == 4
    assert len(tax["other_codes"]) == 11


def test_codes_are_well_formed_and_unique(tax):
    clusters = [c["code"] for c in tax["clusters"]]
    assert clusters == list("ABCDEFGHIJK")
    codes = [t["code"] for t in tax["topics"]] + [o["code"] for o in tax["other_codes"]]
    assert len(codes) == len(set(codes))
    assert all(re.fullmatch(r"[A-K]\d{2}", c) for c in codes)
    assert all(t["code"][0] == t["cluster"] for t in tax["topics"])
    assert [w["code"] for w in tax["watchlist"]] == ["W01", "W02", "W03", "W04"]


def test_every_entry_has_its_text(tax):
    assert all(c["description"] for c in tax["clusters"])
    assert all(t["definition"] and t["includes"] and t["boundary"] for t in tax["topics"])
    assert all(w["definition"] and w["boundary"] and w["promotion_trigger"] and w["related"] for w in tax["watchlist"])
