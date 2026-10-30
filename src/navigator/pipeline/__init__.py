"""Self-updating ingestion pipeline: ask each source what changed, fetch only those bills (in
memory), screen and classify their AI sections, validate, and update the graph one bill at a time.

  state.py          SQLite bookkeeping (data/pipeline/state.db): cursors, bills seen, the
                    classification queue, runs, API usage
  sources/base.py   the Source interface every connector implements
"""
