"""Streamlit app for the vertical slice: query portal and review page. LOCAL ONLY.

It shows confidential taxonomy text, so it binds to localhost (.streamlit/config.toml) and must
not be deployed.

Run:
    .venv\\Scripts\\streamlit run scripts/slice_app.py
"""

from __future__ import annotations

import html
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import streamlit as st  # noqa: E402

from navigator.slice import answer as A  # noqa: E402
from navigator.slice import context, review  # noqa: E402
from navigator.slice import ontology as onto  # noqa: E402
from navigator.slice.llm_tasks import Tasks  # noqa: E402

BANNER = ("Local prototype. Contains confidential AAA taxonomy text: do not share or deploy. "
          "Labels are preliminary; readings are placeholders, not TORF.")
EXAMPLES = [
    "Which federal bills address AI in arbitration or dispute resolution?",
    "Which states restrict AI in arbitral decision-making?",
    "Compare H.R. 6266 and S. 3193",
    "How has legislation on AI in government services trended this Congress?",
]


@st.cache_resource
def load_context():
    return context.load()


@st.cache_resource
def load_tasks():
    return Tasks()


def highlight(text: str, start: int, end: int, pad: int = 260) -> str:
    lo, hi = max(0, start - pad), min(len(text), end + pad)
    return (("…" if lo else "") + html.escape(text[lo:start]) + "<mark>" + html.escape(text[start:end]) + "</mark>"
            + html.escape(text[end:hi]) + ("…" if hi < len(text) else ""))


def cite_links(sentence: str) -> str:
    return A.CITE.sub(lambda m: f"<sup><a href='#{re.sub(r'[^a-z0-9]', '-', m.group(1))}'>[{m.group(1)}]</a></sup>",
                      html.escape(sentence))


def page_ask(ctx, tasks) -> None:
    st.subheader("Ask")
    q = st.text_input("Question", value=st.session_state.get("q", EXAMPLES[0]), key="question")
    cols = st.columns(len(EXAMPLES))
    for c, ex in zip(cols, EXAMPLES):
        if c.button(ex[:38] + "…", help=ex):
            st.session_state["q"] = ex
            st.rerun()
    if not st.button("Ask", type="primary"):
        return
    with st.spinner("Routing, querying, and writing the answer with the local model…"):
        ans = A.ask(q, ctx, tasks)
    for n in ans.notes:
        st.info(n)
    if ans.follow_up:
        st.warning(f"To answer, I need one more thing: {ans.follow_up}")
        return
    if not ans.sentences and not ans.citations:
        st.write("No matching provisions in the loaded bills.")
    for s in ans.sentences:
        st.markdown(cite_links(s), unsafe_allow_html=True)
    if ans.rejected:
        with st.expander(f"{len(ans.rejected)} sentence(s) dropped by the verifier (no valid citation)"):
            for s in ans.rejected:
                st.write(s)
    st.markdown("#### Citations")
    for cid, c in ans.citations.items():
        anchor = re.sub(r"[^a-z0-9]", "-", cid)
        st.markdown(f"<a id='{anchor}'></a>**{html.escape(c.get('bill', ''))} {html.escape(c.get('section', ''))}** "
                    f"`{cid}`" + (f" · [GovInfo text]({c['url']})" if c.get("url") else ""), unsafe_allow_html=True)
        if "quote" in c:
            text = ctx.graph.value(onto.iri(cid), onto.NAV.text)
            st.markdown(f"<div style='font-family:Georgia,serif'>{highlight(str(text), c['start'], c['end'])}</div>"
                        if text is not None else html.escape(c["quote"]), unsafe_allow_html=True)
        for r in ans.readings.get(cid, []):
            st.markdown(f"**Reading {r['label']}** <span style='color:#9a6700'>(placeholder - not TORF)</span>: "
                        f"{html.escape(r['text'])}", unsafe_allow_html=True)
    with st.expander("Details: route, query results"):
        st.json(ans.route)
        st.write(f"Jurisdictions searched: {ans.jurisdictions_searched}")
        if ans.table is not None:
            st.dataframe(ans.table, use_container_width=True)


def page_review(ctx) -> None:
    st.subheader("Review")
    st.caption("Pick a reading or mark it ambiguous, and accept or reject pending topic labels. "
               "Each decision needs a rationale and is saved as triples to data/review/decisions.ttl.")
    items = review.pending(ctx.graph)
    st.write(f"{len(items)} provision(s) waiting")
    reviewer = st.text_input("Your name", key="reviewer")
    path = context.PATHS["decisions"]
    titles = A.code_titles(ctx.graph)
    for it in items:
        with st.expander(f"{it['bill_label']} {it['section']}: {it['heading'][:80]}"):
            st.caption("Why it's here: " + "; ".join(it["reasons"]))
            st.markdown(f"<div style='font-family:Georgia,serif;max-height:16em;overflow:auto'>"
                        f"{html.escape(it['text'])}</div>", unsafe_allow_html=True)
            key = it["provision"]
            if it["readings"]:
                st.markdown("**Candidate readings** (placeholder - not TORF)")
                for r in it["readings"]:
                    st.write(f"{r['label']}: {r['text']}")
                choice = st.radio("Decision", ["A", "B", "Ambiguous"], key=f"r-{key}", horizontal=True)
                why = st.text_area("Rationale", key=f"w-{key}")
                if st.button("Save reading decision", key=f"s-{key}"):
                    try:
                        review.decide(ctx.graph, path, key, "ambiguous" if choice == "Ambiguous" else "chosen", why,
                                      reviewer, reading=None if choice == "Ambiguous" else choice)
                        st.success("Saved.")
                    except ValueError as e:
                        st.error(str(e))
            for code in it["pending_topics"]:
                st.markdown(f"**Pending topic {code}** {html.escape(titles.get(code, ''))}")
                why = st.text_input("Rationale", key=f"tw-{key}-{code}")
                c1, c2 = st.columns(2)
                for col, dec, lab in ((c1, "accept_topic", "Accept"), (c2, "reject_topic", "Reject")):
                    if col.button(lab, key=f"{dec}-{key}-{code}"):
                        try:
                            review.decide(ctx.graph, path, key, dec, why, reviewer, topic=code)
                            st.success(f"{lab}ed {code}.")
                        except ValueError as e:
                            st.error(str(e))


def main() -> None:
    st.set_page_config(page_title="AI Legislation Navigator (local)", layout="wide")
    st.warning(BANNER)
    ctx, tasks = load_context(), load_tasks()
    with st.sidebar:
        st.title("AI Legislation Navigator")
        page = st.radio("Page", ["Ask", "Review"])
        st.markdown("**Loaded jurisdictions** (from data)")
        for j in ctx.jurisdictions:
            st.write(f"- {ctx.config['jurisdictions'].get(j, {}).get('label', j)}: "
                     f"{sum(b['jurisdiction'] == j for b in ctx.bills)} bills")
        st.caption(" · ".join(onto.version_of(ROOT / "ontology" / f) for f in ("nav.ttl", "vocab.ttl", "shapes.ttl")))
        if st.button("Reload data"):
            st.cache_resource.clear()
            st.rerun()
    page_ask(ctx, tasks) if page == "Ask" else page_review(ctx)


main()
