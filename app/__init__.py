"""AI Legislation Navigator web app: FastAPI backend over the prebuilt knowledge graph."""

import sys
from pathlib import Path

# The pipeline package lives in src/ (like the scripts, put it on the path ourselves).
_SRC = str(Path(__file__).resolve().parents[1] / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)
