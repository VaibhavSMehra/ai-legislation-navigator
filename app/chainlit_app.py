"""Chainlit UI, mounted at / by app/main.py (the JSON API keeps its routes).

Research (default chat profile): starter questions, a live status line while the answer is
computed ("Finding relevant bills...", "Reading sections...", "Writing answer..."), then the
cited opening paragraph streamed sentence by sentence, a chart card for landscape answers, and
bill cards (app/presentation.py: summary, record, topics, cited sections that expand into the
exact text and the official link). A weak topic match or a bare "Summarize" comes back as one question with
the choices as buttons. Every answer has a "Download report" button: the same answer as a Word file
(app/report.py), built when it is clicked.

Reviewer (second chat profile): the review queue, one card per provision with competing
readings; a decision is written back to the graph (service.decide).

Look and motion: public/theme.json (colors, fonts), public/style.css, public/app.js and the
custom elements in public/elements/. Everything honors prefers-reduced-motion.
"""

from __future__ import annotations

import os
import time
import uuid
from datetime import datetime, timezone

import chainlit as cl

from app import llm, presentation, report, service

AUTHOR = "Navigator"
STEPS = ["Finding relevant bills", "Reading sections", "Writing answer"]
STAGE_INDEX = {"search": 1, "narrate": 2}
KEEP_REPORTS = 10  # answers in a chat session whose report can still be downloaded


def state() -> service.AppState:
    from app import main  # the app's single loaded graph (main.state() loads it once)
    return main.state()


@cl.set_chat_profiles
async def profiles(_user=None):
    return [
        cl.ChatProfile(name="Research", default=True, icon="/public/icons/compass.svg",
                       markdown_description="Ask about AI bills in Congress. Every sentence is cited to bill text.",
                       starters=[cl.Starter(label=x["label"], message=x["message"], icon=f"/public/icons/{x['icon']}.svg")
                                 for x in service.starters()]),
        cl.ChatProfile(name="Interpretation Notes", icon="/public/icons/check.svg",
                       markdown_description="Decide between competing readings of provisions on the boundary."),
    ]


@cl.on_chat_start
async def start():
    if cl.user_session.get("chat_profile") == "Interpretation Notes":
        await show_review_queue()


@cl.on_message
async def on_message(message: cl.Message):
    if cl.user_session.get("chat_profile") == "Interpretation Notes":
        await cl.Message(author=AUTHOR, content="This is the reviewer page. Switch to **Research** to ask "
                                                "questions.").send()
        return
    await answer(message.content.strip())


@cl.action_callback("choose")
async def on_choose(action: cl.Action):
    """A follow-up choice: a topic code, or "*" for the overall landscape."""
    q, code = action.payload["q"], action.payload["code"]
    await action.remove()
    await answer(f"{q} overall" if code == "*" else f"{q} {code}", shown=action.payload["label"])


async def answer(question: str, shown: str | None = None) -> None:
    if shown:
        await cl.Message(author="You", type="user_message", content=shown).send()
    progress = cl.CustomElement(name="Progress", display="inline",
                                props={"steps": STEPS, "active": 0, "local": llm.provider_name() == "ollama"})
    status = cl.Message(author=AUTHOR, content="", elements=[progress])
    await status.send()

    def report(stage: str) -> None:  # called from the worker thread as answer.ask moves on
        progress.props = {**progress.props, "active": STAGE_INDEX.get(stage, 0)}
        cl.run_sync(progress.update())

    t0 = time.perf_counter()
    try:
        history = cl.user_session.get("history") or []  # earlier turns, for follow-ups (conversational mode)
        r = await cl.make_async(service.ask)(state(), question, "legal", {}, report, history[-3:])
        cl.user_session.set("history", (history + [service.turn(state(), r)])[-3:])
        await status.remove()
        await render(question, r, time.perf_counter() - t0)
    except Exception as exc:  # noqa: BLE001 - say so instead of leaving a spinner or nothing
        await status.remove()
        await cl.Message(author=AUTHOR, content=f"Something went wrong while answering ({type(exc).__name__}). "
                                                "The server log has the details.").send()
        raise


async def render(question: str, r: dict, seconds: float) -> None:
    msg = cl.Message(author=AUTHOR, content="")
    if r["follow_up"]:
        msg.content = r["follow_up"]
        msg.actions = [cl.Action(name="choose", label=c["label"], payload={"q": question, **c},
                                 tooltip="Everything loaded" if c["code"] == "*" else f"Topic {c['code']}")
                       for c in r.get("choices", [])]
        await msg.send()
        return

    view = presentation.build(state(), r, seconds)
    for f in view["findings"]:  # what the loaded bills don't contain comes first, set apart
        await msg.stream_token(f"> {f}\n\n")
    # The lede streams sentence by sentence; each has passed the citation verifier already, and
    # nothing waits on an animation.
    for k, s in enumerate(view["lede"]):
        marks = "".join(f" [{m}](#src-{m})" for m in s["marks"])
        # A long narrative reads better in two paragraphs: the situation, then the dynamics.
        gap = "\n\n" if k == 2 and len(view["lede"]) > 4 else " "
        if r["type"] == "companions":  # one paragraph per House-Senate pair
            gap = "\n\n" if k % 2 == 1 else " "
        await msg.stream_token(f"{s['text']}{marks}{gap}")
    if not view["lede"] and not view["findings"]:
        await msg.stream_token("\n\n".join(r["notes"]) or "No matching provisions in the loaded bills.")

    elements = []
    if r.get("landscape"):
        elements.append(cl.CustomElement(name="Landscape", display="inline", props=r["landscape"]))
    if view["compare"]:  # a place comparison: the places side by side, above the bill cards
        elements.append(cl.CustomElement(name="Compare", display="inline", props=view["compare"]))
    if view["cards"]:
        elements.append(cl.CustomElement(name="Findings", display="inline", props={
            k: view[k] for k in ("cards", "topics", "notes", "meta")}))
    msg.elements = elements
    if view["cards"] or view["lede"]:
        key = uuid.uuid4().hex
        reports = cl.user_session.get("reports") or {}
        reports = {**dict(list(reports.items())[-(KEEP_REPORTS - 1):]), key: (r, view)}
        cl.user_session.set("reports", reports)
        msg.actions = [cl.Action(name="report", label="Download report", icon="file-down", payload={"key": key},
                                 tooltip="This answer as a Word document, with every cited section quoted")]
    await msg.send()


@cl.action_callback("report")
async def on_report(action: cl.Action):
    """Build the Word report for one answer and hand it to the browser."""
    r, view = (cl.user_session.get("reports") or {}).get(action.payload["key"], (None, None))
    if r is None:
        await cl.Message(author=AUTHOR, content="That answer is too old to export; ask it again for a report.").send()
        return
    when = datetime.now(timezone.utc)
    data = await cl.make_async(report.build)(state(), r, view, when)
    name = report.filename(r["question"], when)
    await cl.Message(author=AUTHOR, content=f"Report ready: **{name}**", elements=[
        cl.File(name=name, content=data, display="inline",
                mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document")]).send()


# Reviewer --------------------------------------------------------------------------------------

async def show_review_queue() -> None:
    items = review_props()
    el = cl.CustomElement(name="ReviewQueue", display="inline",
                          props={"items": items, "ephemeral": os.environ.get("DEMO_EPHEMERAL") == "1"})
    cl.user_session.set("queue", el)
    await cl.Message(author=AUTHOR, content=f"**Interpretation Notes**: {len(items)} provision"
                                            f"{'s' if len(items) != 1 else ''} waiting for a decision.",
                     elements=[el]).send()


def review_props() -> list[dict]:
    out = []
    for it in service.review_items(state()):
        c = it["citation"]
        out.append({"id": it["id"], "kind": it.get("kind", "placeholder"), "chip": c["chip"], "heading": it["heading"],
                    "text": it["text"], "sentence": it.get("sentence", ""), "about": it.get("about", ""),
                    "reasons": it["reasons"], "deep_link": c["deep_link"],
                    "readings": [{"label": x["label"], "text": x["text"], "anchor": x.get("anchor", ""),
                                  "note": x.get("note", ""), "rank": x.get("rank"), "zone": x.get("zone", ""),
                                  "ti": x.get("ti")} for x in it["readings"]]})
    return out


@cl.action_callback("review_decide")
async def review_decide(action: cl.Action):
    p = action.payload
    try:
        service.decide(state(), p["id"], p["choice"], p["rationale"], p.get("cited") or [p["id"]], p.get("reviewer", ""))
    except (KeyError, ValueError) as exc:
        await cl.context.emitter.send_toast(f"Not saved: {exc}", "error")
        return
    el = cl.user_session.get("queue")
    if el is not None:
        el.props = {**el.props, "items": review_props()}
        await el.update()
    await cl.context.emitter.send_toast("Decision saved to the graph", "success")
