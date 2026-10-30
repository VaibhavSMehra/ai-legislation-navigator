"""Test-wide settings.

TORF results and constants are local files (gitignored), so whether they exist depends on the
machine. App tests run with TORF off so they behave the same everywhere; tests/test_torf.py
builds its own made-up constants and needs neither file.
"""

import os

os.environ.setdefault("TORF", "off")
