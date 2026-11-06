# AI Legislation Navigator

Student-team prototype (Northwestern, fall 2026) for a client in alternative dispute resolution.
Goal: collect US federal and state legislation, decide which bills substantively address AI
(versus mentioning it in passing), classify relevant provisions against the client's taxonomy,
and cite every output to the exact bill text and retrieval time.

The client cares most about identification, filtering, and cross-jurisdiction synthesis.
Basic bill tracking is NOT the goal; existing tools already do it.

## Current milestone: classification + knowledge graph (federal)
Final deliverable: knowledge graph (ontology by Don, config/graph_schema.yaml) with
hosted search and chat. The pipeline fills the graph:
widened AI units -> local two-stage classification (Ollama) -> automated verification
-> accepted labels become hasTopic edges; flagged labels go to review_queue.csv.
Accuracy is scored against AAA's benchmark data (or fallback hand labels).
Rules: the taxonomy text is not confidential (2026-11-05): external model calls are allowed,
and code titles and definitions may be read and shown. TORF constants stay local-only (unfiled
IP). Never read full bill files into context, use scripts and samples.

## Data sources and rules

- GovInfo API (api.govinfo.gov): public domain content. Auth via `GOVINFO_API_KEY`.
  `nextPage` URLs do NOT include the key; append it on every request.
  Prefer bulk data (govinfo.gov/bulkdata) for large historical pulls.
- Congress.gov API: status, actions, sponsors. Auth via api.data.gov key.
- LegiScan API (later): free key, 30,000 queries/month, data is CC BY 4.0 and must be credited.
  Never scrape legiscan.com pages; the website terms prohibit it. API only.
- Open States (Plural): through its API (v3.openstates.org) and bulk downloads only; never
  scrape openstates.org, open.pluralpolicy.com or legislature sites. Key in `.env` as
  `OPENSTATES_API_KEY`, sent as the X-API-KEY header; never print or log it. Bulk files need a
  logged-in download, so they are downloaded by hand into data/raw/openstates/.
- Never bypass logins, CAPTCHAs, or blocks on any site. Rate-limit all requests.

## Conventions

- Python 3.12, virtual environment in `.venv/`. Dependencies in `requirements.txt`.
- Secrets live only in `.env` (loaded with python-dotenv). Never hardcode, print, or log keys.
- HTTP: one shared client with timeouts, retries with exponential backoff, and polite delays.
- All fetch jobs are idempotent: re-running must not create duplicates.
  Key bills on (congress, bill_type, number); key text versions on content hash.
- Raw downloads are immutable. Write processed data to separate paths.
- Every stored record carries: source, source URL, retrieval timestamp (UTC), content hash.
- Add a `--limit N` flag to every fetch script for small test runs. Default test runs to 25 items.
- Write small, readable modules with docstrings. Explain non-obvious choices in comments.

## Repo layout

```
config/        term lists, settings
src/navigator/
  sources/     API clients (govinfo.py, congress.py, later legiscan.py)
  parse/       XML parsing and provision segmentation
  store/       database and file storage helpers
scripts/       runnable entry points (fetch_candidates.py, download_texts.py, ...)
data/raw/      immutable downloads (gitignored)
data/processed/ parsed outputs (gitignored)
tests/         pytest tests, including saved sample XML fixtures
```

## Commands

- Activate env (PowerShell): `.venv\Scripts\Activate.ps1`
- Install: `pip install -r requirements.txt`
- Tests: `pytest`

## Background the code should respect

- A "package" in GovInfo is one version of one bill, e.g. BILLS-119hr1234ih
  (119th Congress, House bill 1234, introduced in House). Version codes include
  ih, is, rh, rs, eh, es, enr.
- Relevance is decided per provision, then rolled up to the bill. Four bill tiers:
  core AI bill / bill with qualifying AI provisions / passing mention only / no AI.
- Keyword matching must be case-sensitive with word boundaries for short terms like "AI"
  (legislation uses "AI" for artificial insemination and avian influenza).
