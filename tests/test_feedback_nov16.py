"""AAA's Nov 16 check-in fixes: labels, explanations and prompts only (no classification,
filter or unit-rule changes). One section per step."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "tests" / "fixtures" / "graph.public.ttl.gz"
JS = (ROOT / "app" / "web" / "navigator.js").read_text(encoding="utf-8")
CSS = (ROOT / "app" / "web" / "navigator.css").read_text(encoding="utf-8")
UI_TEXT = yaml.safe_load((ROOT / "config" / "ui_text.yaml").read_text(encoding="utf-8"))

STANCE_HELP = ("This scale shows a section's stance toward AI. Generative = permits or encourages AI use. "
               "Restrictive = limits or constrains AI use. Some sections are both.")


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    if not PUBLIC.exists():
        pytest.skip("public graph not built")
    from fastapi.testclient import TestClient

    from app import main, service
    main._state = service.load(PUBLIC, decisions=tmp_path_factory.mktemp("d") / "decisions.jsonl")
    with TestClient(main.app) as c:
        yield c


@pytest.fixture(autouse=True)
def no_password(monkeypatch):
    monkeypatch.delenv("APP_PASSWORD", raising=False)


# Step 1: explain the color scale ---------------------------------------------------------------

def test_stance_wording_lives_in_one_config_string():
    assert UI_TEXT["stance_scale_help"] == STANCE_HELP
    assert "Generative = permits" not in JS  # the page reads it from config, never hard-codes it


def test_meta_serves_the_stance_wording(client):
    assert client.get("/api/meta").json()["ui_text"]["stance_scale_help"] == STANCE_HELP


def test_every_color_scale_gets_the_tooltip():
    # bill view legend, landscape donut, compare tonal-zone row
    assert "Stance toward AI ${stanceTip()}" in JS
    assert "<h4>Restrictive, enabling or both ${stanceTip()}</h4>" in JS
    assert '["Tonal zones (preliminary)", stanceTip()]' in JS
    assert 'role="tooltip"' in JS and "aria-describedby" in JS
    assert ".info:focus-within .info-tip" in CSS  # keyboard users see it too, not only hover


def test_color_bands_are_named_in_words():
    for name in ("Strongly generative", "Mildly generative", "Neutral", "Mildly restrictive", "Strongly restrictive"):
        assert f'"{name}"' in JS
    assert re.search(r'class="zonetag">\$\{esc\(p\.zone \|\| "Not scored"\)\}', JS)  # each provision says its band
    assert 'title="${esc(s.zone || "Not scored")}"' in JS  # each sentence band in the strip
    assert all(label in JS for label in ('"Restrictive only"', '"Enabling only"', 'label: "Both"'))
