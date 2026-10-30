"""Tonal Ontological Recursive Framework (TORF), as specified in the TORF Methods manuscript
(competing interpretations, sections 2.3-2.9) and the provisional patent application (scoring,
saturation, zones, audit log). PRELIMINARY: constants are uncalibrated.

  constants.py  the constant dictionaries and thresholds (config/torf_constants.yaml, gitignored)
  trees.py      constituency trees (bracketed strings) and the words under them
  parser.py     Stanza constituency parser, with an on-disk cache keyed by text and parser version
  score.py      modal operators (iota), verbs (beta), TI per sentence, saturation, zones
  interpret.py  indeterminacy detection, interpretation sets, divergence D / materiality M / reach R
  overlay.py    results -> graph triples, added when the app loads (never in the committed graph)

TORF measures structural-linguistic signals and enumerates admissible readings. It does not
decide meaning: when readings diverge materially it surfaces them for a person and cannot
auto-select (Methods 2.9).
"""
