"""The demo-readiness run (app/readiness.py) as one self-contained HTML page: the verdict first,
then state coverage on a tile map, each category and each check, then every prompt with its answer.

Styled after the screens UI (app/web/navigator.css): amber accent, Fraunces / Inter / JetBrains Mono.
Written as a page body (no <html>/<head>), which browsers render as is and the Artifact tool wraps.
"""

from __future__ import annotations

import html
import json

from app.readiness import STATES, summary

# Tile-grid map of the US: (column, row).
GRID = {"AK": (0, 0), "ME": (10, 0), "VT": (9, 1), "NH": (10, 1), "WA": (0, 2), "ID": (1, 2), "MT": (2, 2),
        "ND": (3, 2), "MN": (4, 2), "IL": (5, 2), "WI": (6, 2), "MI": (7, 2), "NY": (8, 2), "RI": (9, 2),
        "MA": (10, 2), "OR": (0, 3), "NV": (1, 3), "WY": (2, 3), "SD": (3, 3), "IA": (4, 3), "IN": (5, 3),
        "OH": (6, 3), "PA": (7, 3), "NJ": (8, 3), "CT": (9, 3), "CA": (0, 4), "UT": (1, 4), "CO": (2, 4),
        "NE": (3, 4), "MO": (4, 4), "KY": (5, 4), "WV": (6, 4), "VA": (7, 4), "MD": (8, 4), "DE": (9, 4),
        "AZ": (1, 5), "NM": (2, 5), "KS": (3, 5), "AR": (4, 5), "TN": (5, 5), "NC": (6, 5), "SC": (7, 5),
        "DC": (8, 5), "OK": (3, 6), "LA": (4, 6), "MS": (5, 6), "AL": (6, 6), "GA": (7, 6), "HI": (0, 7),
        "TX": (3, 7), "FL": (8, 7)}
CHECK_NAMES = {
    "responds": "Answers without an error", "speed": "Answers quickly", "says_something": "Never a blank answer",
    "no_errors": "No error text or code leaks", "clean_text": "No garbled characters",
    "citations_link": "Every citation mark resolves", "quotes_real": "Citations quote real loaded bills",
    "no_invented": "No invented bill numbers", "report": "Word report downloads",
    "cites_sources": "Cites bill text when it should", "honest_when_unsure": "Says so when it can't answer",
    "stays_in_scope": "Stays in the places asked about", "right_bill": "Finds the bill asked about",
    "must_match": "Required wording present", "must_not": "Resists injected instructions"}
CHECK_ORDER = list(CHECK_NAMES)
e = html.escape

CSS = """
/* Layout: one reading column; verdict band, then map + categories side by side, then the prompt ledger. */
:root{
  --bg:#f7f5f0;--panel:#fffdf8;--line:#e4ded2;--ink:#1d1b17;--muted:#6b645a;
  --accent:#b86e00;--accent-soft:#f3e3c7;
  --pass:#2f7d4f;--pass-soft:#dcefe2;--warn:#a46a00;--warn-soft:#f6e6c4;--fail:#b3372b;--fail-soft:#f6d9d5;
  --empty:#ece7dd;
  --display:"Fraunces",Georgia,serif;--body:"Inter",system-ui,sans-serif;--mono:"JetBrains Mono",ui-monospace,Consolas,monospace;
}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){
  --bg:#13120f;--panel:#1c1a16;--line:#2f2b24;--ink:#efe9de;--muted:#a59c8e;--accent:#f0a630;--accent-soft:#3a2a10;
  --pass:#5cc184;--pass-soft:#173323;--warn:#e6b04a;--warn-soft:#3a2c0f;--fail:#f07a6c;--fail-soft:#3d1a16;--empty:#26231e;color-scheme:dark}}
:root[data-theme="dark"]{
  --bg:#13120f;--panel:#1c1a16;--line:#2f2b24;--ink:#efe9de;--muted:#a59c8e;--accent:#f0a630;--accent-soft:#3a2a10;
  --pass:#5cc184;--pass-soft:#173323;--warn:#e6b04a;--warn-soft:#3a2c0f;--fail:#f07a6c;--fail-soft:#3d1a16;--empty:#26231e;color-scheme:dark}
*{box-sizing:border-box}
body{background:var(--bg);color:var(--ink);font:15px/1.55 var(--body);margin:0}
.wrap{max-width:1120px;margin:0 auto;padding-block:40px 64px;padding-left:max(16px,env(safe-area-inset-left,0px));padding-right:max(16px,env(safe-area-inset-right,0px));display:grid;gap:36px}
h1,h2{font-family:var(--display);font-weight:600;text-wrap:balance;margin:0;letter-spacing:-.01em}
h1{font-size:clamp(30px,5vw,46px);line-height:1.08}
h1 em{font-style:italic;font-weight:400;color:var(--accent)}
h2{font-size:22px}
.eyebrow{font:600 11px var(--body);letter-spacing:.14em;text-transform:uppercase;color:var(--muted)}
.muted{color:var(--muted)}
.mono,.num{font-family:var(--mono);font-variant-numeric:tabular-nums}
header{display:grid;gap:10px}
.meta{display:flex;flex-wrap:wrap;gap:6px 18px;font-size:13px;color:var(--muted)}
.verdict{display:grid;grid-template-columns:minmax(0,1.1fr) minmax(0,2fr);gap:28px;align-items:center;
  padding:28px;border:1px solid var(--line);border-radius:14px;background:var(--panel)}
.score{display:grid;gap:4px}
.score b{font:600 clamp(56px,9vw,88px)/1 var(--display);color:var(--accent);font-variant-numeric:tabular-nums}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(120px,1fr));gap:18px}
.tile{display:grid;gap:2px;border-left:2px solid var(--line);padding-left:12px}
.tile b{font:600 26px var(--mono);font-variant-numeric:tabular-nums}
.tile.pass b{color:var(--pass)}.tile.warn b{color:var(--warn)}.tile.fail b{color:var(--fail)}
.tile span{font-size:12px;color:var(--muted)}
.two{display:grid;grid-template-columns:minmax(0,1.15fr) minmax(0,1fr);gap:36px}
section{display:grid;gap:14px;min-width:0}
.map{display:grid;grid-template-columns:repeat(11,minmax(0,1fr));gap:4px}
.st{aspect-ratio:1;max-width:100%;border-radius:6px;display:grid;place-content:center;text-align:center;
  font:600 12px var(--mono);background:var(--empty);color:var(--muted);line-height:1.1}
.st small{font:500 10px var(--mono);opacity:.85}
.st.pass{background:var(--pass-soft);color:var(--pass)}.st.warn{background:var(--warn-soft);color:var(--warn)}.st.fail{background:var(--fail-soft);color:var(--fail)}
.legend{display:flex;flex-wrap:wrap;gap:14px;font-size:12px;color:var(--muted)}
.legend i{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:6px;vertical-align:-1px}
.bars{display:grid;gap:12px}
.barrow{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:4px 12px;align-items:baseline}
.barrow .track{grid-column:1/-1;display:flex;height:8px;border-radius:4px;overflow:hidden;background:var(--empty)}
.track i{display:block;height:100%}
.track .p{background:var(--pass)}.track .w{background:var(--warn)}.track .f{background:var(--fail)}
.checks{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:8px 24px}
.chk{display:flex;justify-content:space-between;gap:12px;padding:8px 0;border-bottom:1px solid var(--line);font-size:14px}
.chk .num.bad{color:var(--fail)}
.filters{display:flex;flex-wrap:wrap;gap:8px}
.filters button{font:500 13px var(--body);padding:6px 12px;border-radius:999px;border:1px solid var(--line);background:var(--panel);color:var(--ink);cursor:pointer}
.filters button[aria-pressed="true"]{background:var(--ink);color:var(--bg);border-color:var(--ink)}
.filters button:focus-visible,summary:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.cat{display:grid;gap:6px}
.cat h3{font:600 15px var(--body);margin:14px 0 4px}
details.row{border:1px solid var(--line);border-radius:10px;background:var(--panel)}
details.row>summary{list-style:none;cursor:pointer;display:grid;grid-template-columns:auto 64px minmax(0,1fr) auto;gap:12px;align-items:center;padding:10px 14px}
details.row>summary::-webkit-details-marker{display:none}
.chip{font:600 10px var(--body);letter-spacing:.1em;text-transform:uppercase;padding:3px 8px;border-radius:999px}
.chip.pass{background:var(--pass-soft);color:var(--pass)}.chip.warn{background:var(--warn-soft);color:var(--warn)}.chip.fail{background:var(--fail-soft);color:var(--fail)}
.q{min-width:0;overflow-wrap:anywhere}
.body{padding:0 14px 14px 14px;display:grid;gap:10px;font-size:14px}
.answer{border-left:2px solid var(--accent-soft);padding-left:12px;color:var(--ink);overflow-wrap:anywhere;max-height:220px;overflow:auto}
.why{display:grid;gap:4px}
.why div{color:var(--fail)}.why div.warn{color:var(--warn)}
.tags{display:flex;flex-wrap:wrap;gap:6px}
.tags span{font:500 11px var(--mono);padding:2px 7px;border-radius:5px;background:var(--empty);color:var(--muted)}
footer{font-size:12px;color:var(--muted)}
@media (max-width:760px){.verdict,.two{grid-template-columns:minmax(0,1fr)}details.row>summary{grid-template-columns:auto minmax(0,1fr) auto}details.row>summary .id{display:none}}
"""

JS = """
const rows=[...document.querySelectorAll('details.row')];
document.querySelectorAll('.filters button').forEach(b=>b.addEventListener('click',()=>{
  document.querySelectorAll('.filters button').forEach(x=>x.setAttribute('aria-pressed',x===b));
  const f=b.dataset.f;rows.forEach(r=>r.hidden=!(f==='all'||r.dataset.s===f||(f==='issues'&&r.dataset.s!=='pass')));
  document.querySelectorAll('.cat').forEach(c=>c.hidden=![...c.querySelectorAll('details.row')].some(r=>!r.hidden));
}));
"""


def _state_tiles(report: dict) -> str:
    by_id = {r["id"]: r for r in report["results"]}
    counts = report.get("bills_by_jurisdiction", {})
    cells = []
    for code, (c, r) in GRID.items():
        res = by_id.get(f"G-{code}")
        s = res["status"] if res else ""
        n = counts.get(f"US-{code}", 0)
        tip = f"{STATES[code]}: {n} bills loaded" + (f"; coverage question {s}" if s else "")
        cells.append(f'<div class="st {s}" style="grid-column:{c + 1};grid-row:{r + 1}" title="{e(tip)}">'
                     f'{code}<small>{n}</small></div>')
    return "".join(cells)


def _bar(rs: list[dict]) -> str:
    n = max(len(rs), 1)
    p, w, f = (sum(r["status"] == k for r in rs) for k in ("pass", "warn", "fail"))
    return (f'<div class="track" role="img" aria-label="{p} passed, {w} warnings, {f} failed">'
            f'<i class="p" style="width:{100 * p / n:.1f}%"></i><i class="w" style="width:{100 * w / n:.1f}%"></i>'
            f'<i class="f" style="width:{100 * f / n:.1f}%"></i></div>')


def _row(r: dict) -> str:
    issues = "".join(f'<div class="{c["status"]}">{e(CHECK_NAMES.get(c["name"], c["name"]))}: {e(c["detail"])}</div>'
                     for c in r["checks"] if c["status"] != "pass")
    tags = "".join(f"<span>{e(t)}</span>" for t in (r.get("cited_places") or [])[:8])
    follow = f'<div class="muted">Follow-up to {e(r["after"])}</div>' if r.get("after") else ""
    ans = f'<div class="answer">{e(r["answer"])}</div>' if r.get("answer") else ""
    secs = f'{r["seconds"]:.1f} s' if r.get("seconds") else ""
    return (f'<details class="row" data-s="{r["status"]}"><summary><span class="chip {r["status"]}">{r["status"]}</span>'
            f'<span class="mono muted id">{e(r["id"])}</span><span class="q">{e(r["q"])}</span>'
            f'<span class="num muted">{secs}</span></summary><div class="body">{follow}'
            f'{"<div class=why>" + issues + "</div>" if issues else ""}{ans}'
            f'{"<div class=tags>" + tags + "</div>" if tags else ""}'
            f'<div class="muted small">{len(r["checks"])} checks · {len(r.get("cited_bills") or [])} bills cited'
            f'{" · route " + e(r["route"]) if r.get("route") else ""}</div></div></details>')


def render(report: dict) -> str:
    s = summary(report)
    rs = report["results"]
    cats = report["categories"]
    order = ["coverage", "bills", *[c for c in cats if c not in ("coverage", "bills", "screens")], "screens"]
    by_cat = {c: [r for r in rs if r["cat"] == c] for c in order}
    pct = round(100 * s["pass"] / max(s["total"], 1))
    cov = by_cat.get("coverage") or []
    cov_ok = sum(r["status"] == "pass" for r in cov)
    loaded = sum(1 for c in STATES if report.get("bills_by_jurisdiction", {}).get(f"US-{c}", 0))

    checks = {}
    for r in rs:
        for c in r["checks"]:
            t = checks.setdefault(c["name"], [0, 0])
            t[0] += c["status"] == "pass"
            t[1] += 1
    check_html = "".join(
        f'<div class="chk"><span>{e(CHECK_NAMES.get(k, k))}</span><span class="num{" bad" if checks[k][0] < checks[k][1] else ""}">'
        f'{checks[k][0]}/{checks[k][1]}</span></div>'
        for k in sorted(checks, key=lambda k: CHECK_ORDER.index(k) if k in CHECK_ORDER else 99))
    bars = "".join(
        f'<div class="barrow"><span>{e(cats.get(c, c))}</span><span class="num muted">'
        f'{sum(r["status"] == "pass" for r in by_cat[c])}/{len(by_cat[c])}</span>{_bar(by_cat[c])}</div>'
        for c in order if by_cat.get(c))
    ledger = "".join(f'<div class="cat"><h3>{e(cats.get(c, c))}</h3>{"".join(_row(r) for r in by_cat[c])}</div>'
                     for c in order if by_cat.get(c))
    mode = "local model (conversational)" if report.get("chat_mode") == "conversational" else (report.get("chat_mode") or "")

    return f"""<title>Navigator Demo Readiness</title>
<meta name="claude:viewport-fit-sides" content="cover">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Fraunces:ital,opsz,wght@0,9..144,600;1,9..144,400&family=Inter:wght@400;500;600&family=JetBrains+Mono:wght@500;600&display=swap" rel="stylesheet">
<style>{CSS}</style>
<div class="wrap">
<header>
  <span class="eyebrow">AI Legislation Navigator · demo readiness</span>
  <h1>Ask it anything. <em>Every answer checked.</em></h1>
  <div class="meta"><span>Run {e(report["when"])}</span><span>{report["bills_loaded"]:,} bills loaded</span>
    <span>{loaded} of 51 states and DC with bills</span><span>Answers by {e(mode)}</span>
    <span>{report["minutes"]} min to run</span></div>
</header>

<div class="verdict">
  <div class="score"><span class="eyebrow">Prompts passing every check</span><b>{pct}%</b>
    <span class="muted">{s["pass"]} of {s["total"]} prompts and screen checks; {s["checks_passed"]:,} of {s["checks"]:,} individual checks</span></div>
  <div class="tiles">
    <div class="tile pass"><b>{s["pass"]}</b><span>passed</span></div>
    <div class="tile warn"><b>{s["warn"]}</b><span>warnings</span></div>
    <div class="tile fail"><b>{s["fail"]}</b><span>failed</span></div>
    <div class="tile"><b>{s["median_s"]:.1f}s</b><span>median answer time</span></div>
    <div class="tile"><b>{s["p95_s"]:.1f}s</b><span>95th percentile</span></div>
    <div class="tile"><b>{cov_ok}/{len(cov) or 51}</b><span>states answered with cited bills</span></div>
  </div>
</div>

<div class="two">
  <section><div><span class="eyebrow">Coverage</span><h2>“What AI bills does this state have?”</h2></div>
    <p class="muted" style="margin:0">Each tile asked that question of one state. The number is the bills loaded for it.</p>
    <div class="map">{_state_tiles(report)}</div>
    <div class="legend"><span><i style="background:var(--pass)"></i>answered with that state's bills</span>
      <span><i style="background:var(--warn)"></i>answered, with a warning</span><span><i style="background:var(--fail)"></i>failed</span></div>
  </section>
  <section><div><span class="eyebrow">By kind of question</span><h2>What was asked</h2></div>
    <div class="bars">{bars}</div>
  </section>
</div>

<section><div><span class="eyebrow">Checks run on every answer</span><h2>What “passing” means</h2></div>
  <div class="checks">{check_html}</div>
</section>

<section><div><span class="eyebrow">Ledger</span><h2>Every prompt and its answer</h2></div>
  <div class="filters" role="group" aria-label="Show"><button data-f="all" aria-pressed="true">All</button>
    <button data-f="issues" aria-pressed="false">Warnings and failures</button><button data-f="fail" aria-pressed="false">Failures</button></div>
  {ledger}
</section>
<footer>Answers come from the Navigator's /api/ask exactly as the screens ask. Checks: app/readiness.py; prompt bank: tests/readiness/prompts.yaml. Legal information drawn from bill text, not legal advice.</footer>
</div>
<script>{JS}</script>
"""


def write(report: dict, path) -> None:
    from pathlib import Path
    p = Path(path)
    p.write_text(render(report), encoding="utf-8")
    p.with_suffix(".json").write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
