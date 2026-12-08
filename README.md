# AI Legislation Navigator

Student-team prototype (Northwestern, fall 2026) for a client in alternative dispute
resolution: find U.S. bills that substantively address AI, classify their provisions against
the client's taxonomy, and cite every answer to the exact bill text. See `docs/PROJECT_RULES.md` for the
data pipeline and project rules.

This README covers the **web app**: FastAPI with a Chainlit UI over a prebuilt knowledge graph
of every classified federal bill (96), plus a JSON API.

- **No model APIs.** All model use sits behind `app/llm.py`; the default `LLM_PROVIDER=none`
  routes questions with rules and local embeddings and writes answers from templates over
  computed results. `LLM_PROVIDER=ollama` uses the local model (local use only).
- **Every sentence is cited** to a provision. A numbered marker opens a source card with the
  exact section text and a link to the official bill text (congress.gov).
- **Plain language, locally.** Topics show plain-language labels (`config/topic_labels.yaml`,
  drafted by the local model) with the code as a small tag; questions are matched to topics and
  sections with a local sentence-transformers model. Labels, synonyms and the embedding indexes
  derive from the confidential taxonomy, so they are gitignored and stay on this machine.
- **Codes only when shared.** The Docker image holds `data/graph.public.ttl.gz` (bare codes,
  no titles or definitions) and no labels or embeddings; it falls back to keyword search.
- **Honest about scope.** Before the cited answer, findings say what the loaded bills don't
  contain: a state that isn't loaded (the closest federal bills are shown instead), words no
  section uses ("patentability"), a requirement no section meets (with the closest section and
  what it lacks), whether anything matching is law, and that no guidance or regulations are loaded.
  House-Senate companion bills are paired and counted once.
- **TORF, locally.** The tonal ontological recursive framework (`src/navigator/torf/`) scores each
  sentence's legal force on Stanza constituency trees and surfaces competing readings for a
  person to decide (Reviewer page). Its constant values are unfiled IP: they live only in the
  gitignored `config/torf_constants.yaml` (template: `config/torf_constants.example.yaml`), and
  results in gitignored `data/torf/`. Hosted builds have neither and show no tonal scores.

## Layout

```
app/               FastAPI app (main.py), Chainlit UI (chainlit_app.py), provider interface
                   (llm.py), router, answer templates, service layer, password gate
public/            UI theme (theme.json), style.css, app.js, custom elements (elements/*.jsx)
src/navigator/     pipeline and graph code (slice/ has the ontology, matcher, queries, answers,
                   semantic.py for embeddings + BM25, landscape.py for landscape answers)
ontology/          nav.ttl, vocab.ttl, shapes.ttl (aaa_codes.ttl is confidential, gitignored)
scripts/build_app_graph.py       builds data/graph.ttl and data/graph.public.ttl.gz
scripts/draft_topic_labels.py    drafts config/topic_labels.yaml with the local model
scripts/build_semantic_index.py  builds data/semantic/ (topic and section embeddings)
scripts/build_torf.py            TORF over every provision -> data/torf/ (local only)
src/navigator/torf/              TORF: constants, trees, Stanza parser, scoring, interpretations, overlay
src/navigator/slice/focus.py     key terms of a question checked against the loaded text
src/navigator/tagging/ghost_ai.py  Ghost AI language route (navigator-models/), relevance step 8
```

## Recipe 1: run locally

Needs Python 3.12 (and Ollama only for the build steps marked "local model").

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# Only when bills, labels or extractions change (need the gitignored inputs):
python scripts/slice_prep.py export-bills           # every classified bill -> data/bills/
python scripts/slice_llm.py extract                 # local model; cached, so re-runs are quick
python scripts/draft_topic_labels.py                # local model; then review the labels file
python scripts/build_app_graph.py                   # validates with SHACL and the leak check
python scripts/build_semantic_index.py              # downloads the embedding model once (~130 MB)
python scripts/build_torf.py                        # needs config/torf_constants.yaml; parses once (~20 min,
                                                    # cached), then seconds; Stanza models in data/models/stanza

uvicorn app.main:app --port 8000
```

Open http://localhost:8000. Locally the app loads `data/graph.ttl` and the labels, so it shows
plain-language topics; set `GRAPH_PATH=data/graph.public.ttl.gz` and `TOPIC_LABELS=off` to see
what a shared copy shows. The Reviewer page is the second chat profile (top left).

Tests: `pytest`. The browser tests (`tests/test_e2e_*.py`) drive an installed Edge or Chrome
through Playwright and are skipped if neither is found.

## JSON API

The same app serves a public JSON API at the root. Schema: `docs/openapi.json` (live at
`/api/docs`); one real response per endpoint: `docs/api_examples.json`.

| Endpoint | What it returns |
|---|---|
| `GET /health` | graph loaded, Ollama reachable (503 if a required part is down) |
| `GET /suggestions` | the suggested questions (`config/suggestions.yaml`) |
| `POST /ask {question}` | `{answer, citations, slots}`: cited sentences, their citations, what was read from the question |
| `POST /summarize {topic}` or `{bill_ids}` | the same shape, for a topic code/term or for named bills |
| `GET /bills/{id}` | one bill (e.g. `us-fed/119/hr/9715`): links and its AI provisions with topic codes |
| `GET /review/pending` | provisions with competing readings |
| `POST /review/decision {provision_id, choice, rationale}` | records a decision (`A`, `B` or `ambiguous`) |

CORS allows `http://localhost:5173` and `http://localhost:8080` (`CORS_ORIGINS`). Every request
is logged with its status and duration, and exceptions with their traceback; with
`LLM_PROVIDER=ollama` the raw model output and the number of sentences the citation verifier
rejected are logged too. If the verifier rejects every sentence, or the model call fails, the
answer is built from templates over the computed facts, still cited. Regenerate the docs after an
API change with `python scripts/export_api_docs.py` (a test fails if they're stale).

## Recipe 2: share from your laptop

Run the Docker image (codes only), with a password, and open a temporary tunnel:

```powershell
docker build -t ailn .
docker run --rm -p 8000:8000 -e APP_PASSWORD=<choose-one> -e SESSION_SECRET=<random-string> ailn
cloudflared tunnel --url http://localhost:8000
```

`cloudflared` prints a `https://<random>.trycloudflare.com` address; share it and the password.
The link stops working when you stop the tunnel. Don't tunnel to `uvicorn` run from the repo:
that serves the full graph with taxonomy titles.

## Recipe 3: deploy to Render

1. Push this repository to GitHub (the image is built from the repo, so only committed files
   are used: the public graph is committed, the taxonomy files are not).
2. In Render, choose **New > Blueprint** and select the repo; `render.yaml` defines one free
   Docker web service with health check `/api/health`.
3. Set `APP_PASSWORD` in the service's environment (it is not in `render.yaml`).
   `SESSION_SECRET` is generated by Render.
4. Deploy. To run the acceptance test against it:

   ```powershell
   $env:E2E_URL = "https://<service>.onrender.com"; $env:E2E_PASSWORD = "<password>"
   pytest tests/test_e2e_acceptance.py
   ```

Render's free disk resets on restart, so review decisions are lost then; the Review view says
so. Free services also sleep when idle, so the first request after a while takes longer.

## Self-updating pipeline

One command asks each source what changed since its last run, fetches only those bills (in memory;
nothing goes to `data/raw/`), screens them with the unit rules, classifies only the AI sections with
the local model, adds the AI summary and TORF scores, validates each bill, updates the graph one bill
at a time, and exports a new graph that the running app picks up without a restart.

Sources: `federal` (GovInfo + Congress.gov) and `legiscan` (all 50 states and DC through the LegiScan
API; data CC BY 4.0, credited in the app). The first state run uses LegiScan's bulk datasets; later
runs search for changes. States listed under `legiscan.priority` in `config/pipeline.yaml` (CA, NY,
IL, TX, CO) are classified first. LegiScan queries are counted against a monthly budget
(`legiscan.monthly_budget`, 8000 of the 30,000 allowed); a run stops fetching when it is reached.
Companion bills come from Congress.gov ("Identical bill") and LegiScan ("Same As"); official links
are built from each source's URL fields and are not checked.

**Setup (once).** Keys in `.env`: `GOVINFO_API_KEY` (and `CONGRESS_API_KEY`, or the same key) and
`LEGISCAN_API_KEY`. Ollama running with the model in `config/llm.yaml`; set `OLLAMA_NUM_PARALLEL=2`
to match `concurrency: 2` there.
```powershell
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
pip install -e .                                   # makes `python -m navigator.pipeline` importable
python -m navigator.pipeline.graph seed            # load the batch export (data/bills) into data/graph.oxigraph
python -m navigator.pipeline.graph export          # write data/graph.ttl, graph.public.ttl.gz, graph.version
```

**The command.**
```powershell
python -m navigator.pipeline run [--sources federal,legiscan] [--since 2026-10-31T00:00:00Z] [--limit N]
    [--max-llm-minutes M | --until-done [--checkpoint-minutes 120]] [--max-torf-minutes T] [--dry-run]
```
- Without `--since`, each source starts from where its last complete run started (first run: the
  last day for federal, the bulk datasets for states). A run cut short by `--limit` or a failure
  doesn't move that cursor, so the next run lists the same window again; bills already done are
  skipped on their change token.
- A section whose text hasn't changed keeps its labels (no model call); a changed one is re-queued
  and flagged. Sections not classified within `--max-llm-minutes` wait for the next run.
- `--until-done` drops the time cap: the run keeps classifying in rounds of `--checkpoint-minutes`,
  writing and exporting the graph after each round (so the app shows progress), and stops when the
  queue and the TORF backlog are empty. On Windows it keeps the computer awake while it runs.
- `--max-torf-minutes` caps TORF scoring for the run; unscored sections are scored by later runs.
  TORF is skipped when `config/torf_constants.yaml` is absent.
- `--dry-run` fetches and screens and reports what would be queued, and writes nothing (except the
  count of API queries it used).
- Each run writes a summary (changes seen, fetched, skipped, sections queued, model calls, bills
  updated, failures, API queries) to `data/pipeline/logs/run-<id>-<time>.json` and the `runs`
  table of `data/pipeline/state.db`. A lock file (`data/pipeline/run.lock`, holding the run's process
  ID) stops overlapping runs; if that process is gone (a crashed run), the next run takes the lock over.
- After an export it rebuilds the semantic index (`--no-semantic` to skip).

Start the app with `GRAPH_RELOAD=on` to have it reload when `data/graph.version` changes (checked at
most once a minute; `GRAPH_RELOAD_SECONDS` to change that). Without it the app behaves as before.

**The first load.** `scripts\first_load.ps1` starts the first full load (federal and all states,
`--until-done`) as a one-off Task Scheduler job, so it keeps going if the terminal closes. Output goes
to `data\pipeline\logs\first-load.log`. Stopping it keeps the work done; running the script again resumes.
```powershell
.\scripts\first_load.ps1            # register and start it
.\scripts\first_load.ps1 -Status    # state and the last lines of the log
.\scripts\first_load.ps1 -Stop      # stop it
```

**The scheduler.** `scripts\schedule_nightly.ps1` registers a Windows Task Scheduler job that runs
the command every day at 2:00 am with `--sources federal,legiscan --max-llm-minutes 240
--max-torf-minutes 60`, appending output to `data\pipeline\logs\nightly.log`. It runs as you, while
you're signed in (Ollama has to be up), and skips its run while the first load holds the lock.
```powershell
.\scripts\schedule_nightly.ps1 -Show          # print what would be registered
.\scripts\schedule_nightly.ps1                # register or update it
.\scripts\schedule_nightly.ps1 -Unregister    # remove it
```

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `LLM_PROVIDER` | `none` | `none` (rules and templates) or `ollama` (local model, local use only) |
| `GRAPH_PATH` | `data/graph.ttl` if present, else the public graph | Which graph to load |
| `APP_PASSWORD` | unset | If set, a login page gates the app (except `/api/health`) |
| `SESSION_SECRET` | random per process | Key for the signed session cookie |
| `DECISIONS_PATH` | `data/decisions.jsonl` | Where review decisions are appended |
| `DEMO_EPHEMERAL` | unset | `1` shows "review decisions reset on restart" |
| `PORT` | `8000` (Docker) | Port uvicorn listens on inside the container |
| `CORS_ORIGINS` | `http://localhost:5173,http://localhost:8080` | Origins allowed to call the API from a browser |
| `REQUEST_TIMEOUT_SECONDS` | `60`, or `300` with `ollama` | How long a client should wait for an answer (reported by `/health`) |
| `LOG_LEVEL` | `INFO` | Request and model-output logging |
| `TOPIC_LABELS` | on if `config/topic_labels.yaml` exists | `off` shows bare codes |
| `SEMANTIC` | on if `data/semantic/` matches the graph | `off` uses keyword search only |
| `NO_UI` | unset | `1` serves the JSON API without the Chainlit UI |
| `HF_HUB_OFFLINE` | unset | `1` never contacts Hugging Face (after the model is downloaded) |
| `GRAPH_RELOAD` | unset | `on` reloads the graph when `data/graph.version` changes (the pipeline's exports) |
| `GRAPH_RELOAD_SECONDS` | `60` | How often, at most, the app checks `data/graph.version` |
| `TORF` | on if TORF results and constants exist | `off` hides tonal readings |
