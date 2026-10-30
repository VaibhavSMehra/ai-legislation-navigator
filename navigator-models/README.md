# AI Legislation Navigator: Ghost AI Language Model and Knowledge Graph V3.3.2

Built October 28, 2026. Companion to the AAA document of the same name.

## Files

| File | What it is |
| --- | --- |
| core.ttl | Knowledge graph model: the six foundation ontology models in OWL |
| aaa-codes.ttl | AAA's taxonomy codes as SKOS concepts (codes only, used unchanged) |
| ghost-ai.ttl | Ghost AI language model in OWL: AI functions, match records, what the reasoner concludes |
| ghost-ai-patterns.ttl | Functional patterns, context cues and the named-AI vocabulary (generated) |
| records.ttl | H.R. 9715 and California SB 574 provisions (verbatim excerpts, sources on each) |
| test-fixtures.ttl | Eight test sentences, not from any bill, each with its expected result |
| shapes.ttl | Validation rules (SHACL) |
| queries.rq | Named SPARQL queries, including the demo question |
| tools/make_patterns.py | Edit patterns and vocabulary here, then regenerate ghost-ai-patterns.ttl |
| tools/build.py | Matcher, OWL 2 RL reasoner, validation, queries and all checks |
| build/navigator-graph.ttl | The built knowledge graph (asserted plus derived) |
| build/test-report.md | Check results, matcher log, query results, validation report |

## Run it

    pip install rdflib owlrl pyshacl
    python3 tools/make_patterns.py ghost-ai-patterns.ttl
    python3 tools/build.py

The build exits non-zero if any check fails.

## Notes

- The namespace https://navigator.example.org/ is a placeholder until AAA sets one.
- Provision texts are excerpts. Ingestion replaces them with the official full text
  (govinfo.gov for H.R. 9715; the chaptered text for SB 574).
- The confidence rule and patterns are initial settings, tuned through accuracy
  testing and reviewer decisions.
- The tonal ontological recursive framework's constant values are not in these files.
  The model holds its outputs (tonal profiles, zones, readings) and the reviewer's decision.
