"""python -m navigator.pipeline run [--sources federal] [--since ISO] [--limit N] [--max-llm-minutes M] [--dry-run]"""

from navigator.pipeline.run import main

raise SystemExit(main())
