"""Test-wide settings.

The tests read frozen inputs, so the nightly pipeline (which rewrites data/graph*.ttl* and
data/semantic/) never changes what they see:
  tests/fixtures/graph.public.ttl.gz  the codes-only graph of the 96 bills the tests were written for
  tests/fixtures/semantic/            a semantic index built for that graph (local, gitignored: the
                                      topic index embeds taxonomy text); rebuild it with
      SEMANTIC_DIR=tests/fixtures/semantic python scripts/build_semantic_index.py --graph tests/fixtures/graph.public.ttl.gz

TORF results and constants are local files too, so app tests run with TORF off; tests/test_torf.py
builds its own made-up constants.
"""

import os
from pathlib import Path

os.environ.setdefault("TORF", "off")
_frozen_index = Path(__file__).resolve().parent / "fixtures" / "semantic"
if (_frozen_index / "sections.npz").exists():
    os.environ.setdefault("SEMANTIC_DIR", str(_frozen_index))
