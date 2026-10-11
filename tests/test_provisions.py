"""Tests for provision segmentation."""

from __future__ import annotations

from navigator.parse.provisions import provisions
from navigator.parse.text import parse

BILL = b"""<bill><legis-body>
<section><enum>1.</enum><header>Short title</header><text>This Act may be cited as the AI Act.</text></section>
<section><enum>2.</enum><header>Definitions</header><text>In this Act, the term AI system means a system.</text></section>
<section><enum>3.</enum><header>Requirements</header>
  <subsection><enum>(a)</enum><header>In general</header><text>A developer shall not deploy an AI system.</text></subsection>
  <subsection><enum>(b)</enum><header>Amendment</header><text>Section 5 of title 15 is amended by adding:</text>
    <quoted-block><section><enum>6.</enum><header>Inserted</header><text>The Commission shall act.</text></section></quoted-block>
  </subsection>
</section>
</legis-body></bill>"""


def test_sections_and_subsections():
    provs = provisions(parse(BILL))
    assert [p.label for p in provs] == ["Sec. 1", "Sec. 2", "Sec. 3(a)", "Sec. 3(b)"]
    assert [p.definitions for p in provs] == [False, True, False, False]
    assert provs[2].heading == "Requirements" and provs[2].subheading == "In general"


def test_quoted_block_stays_with_amending_provision():
    provs = provisions(parse(BILL))
    amend = provs[3]
    assert "is amended by adding" in amend.text and "The Commission shall act." in amend.text
    assert not any(p.label.endswith("Sec. 6") for p in provs)  # inserted section not split out


def test_whereas_and_sectionless_resolution():
    xml = b"""<resolution><preamble><whereas><text>Whereas AI is growing;</text></whereas>
    <whereas><text>Whereas risks exist: Now, therefore, be it</text></whereas></preamble>
    <resolution-body><text>That the Senate supports AI safety.</text></resolution-body></resolution>"""
    provs = provisions(parse(xml))
    assert [(p.label, p.kind) for p in provs] == [("Preamble ¶1", "whereas"), ("Preamble ¶2", "whereas"), ("Text", "body")]


def test_appropriations_leaves_with_heading_path():
    xml = b"""<bill><legis-body><appropriations-major><header>Department of Commerce</header>
    <appropriations-intermediate><header>NIST</header>
      <appropriations-small><header>AI research</header><text>$5,000,000 is appropriated for AI.</text></appropriations-small>
    </appropriations-intermediate></appropriations-major></legis-body></bill>"""
    (p,) = provisions(parse(xml))
    assert p.kind == "appropriations"
    assert p.heading == "Department of Commerce / NIST / AI research"
