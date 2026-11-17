// Reviewer page: one card per open case. Candidate readings (A, B) or a TORF interpretation set
// (readings ranked, each with its zone; the system may not choose). Pick one or mark it ambiguous,
// give a rationale, save: the decision is written back to the graph. props: items, ephemeral
import { useState } from "react";

const ZONE = {
  "Strongly generative": "hsl(165 62% 46%)",
  "Mildly generative": "hsl(165 40% 64%)",
  "Neutral": "hsl(225 10% 46%)",
  "Mildly restrictive": "hsl(28 88% 58%)",
  "Strongly restrictive": "hsl(354 76% 60%)",
};
const fmt = (x) => (x > 0 ? "+" : x < 0 ? "−" : "") + Math.abs(x).toFixed(2);

function Item({ it, index }) {
  const [choice, setChoice] = useState("");
  const [why, setWhy] = useState("");
  const [who, setWho] = useState(() => { try { return localStorage.getItem("ln-reviewer") || ""; } catch { return ""; } });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [showText, setShowText] = useState(false);
  const torf = it.kind === "torf";

  async function save() {
    setErr("");
    if (!choice) return setErr(torf ? "Choose a reading, or mark it irreducible." : "Choose reading A, reading B, or ambiguous.");
    if (!why.trim()) return setErr("Add a rationale.");
    setBusy(true);
    try { localStorage.setItem("ln-reviewer", who); } catch { /* storage unavailable */ }
    try {
      await callAction({ name: "review_decide", payload: { id: it.id, choice, rationale: why, reviewer: who } });
    } catch (e) {
      setErr(String(e)); setBusy(false);
    }
  }

  const options = [
    ...it.readings.map((r) => ({
      key: r.label, body: r.text, anchor: r.anchor, zone: r.zone, ti: r.ti,
      title: torf ? `Reading ${r.rank}` : `Reading ${r.label} · placeholder - not TORF`,
    })),
    torf ? { key: "ambiguous", title: "Irreducible", body: "The text supports more than one of these readings." }
         : { key: "ambiguous", title: "Ambiguous", body: "Both readings are supportable from the text." },
  ];
  return (
    <article className="ln-card ln-review ln-in" style={{ animationDelay: `${index * 0.06}s` }} aria-label={`Review ${it.chip}`}>
      <div className="ln-sources-head">
        <div>
          <div className="ln-chip" style={{ fontSize: "1.05rem" }}>{it.chip}</div>
          <div className="ln-heading">{it.heading}</div>
        </div>
        {torf && <span className="ln-torf-flag" title="Tonal ontological recursive framework, preliminary constants">TORF</span>}
        {it.deep_link && <a className="ln-btn" href={it.deep_link} target="_blank" rel="noopener noreferrer">Official text ↗</a>}
      </div>
      {torf && it.sentence && <p className="ln-set-q" style={{ marginTop: 12 }}>“{it.sentence}”</p>}
      {torf && it.about && <div className="ln-set-about">Reads more than one way: {it.about}</div>}
      <div className="ln-foot" style={{ marginTop: 8 }}>Why it's here: {it.reasons.join("; ")}</div>
      <div className="ln-row"><button className="ln-btn" aria-expanded={showText} onClick={() => setShowText((s) => !s)}>{showText ? "Hide section text" : "Show section text"}</button></div>
      {showText && <div className="ln-full" tabIndex={0}>{it.text}</div>}
      <span className="ln-label" id={`d-${it.id}`}>Decision</span>
      <div role="radiogroup" aria-labelledby={`d-${it.id}`} className="ln-readings">
        {options.map((o) => (
          <button key={o.key} role="radio" aria-checked={choice === o.key} className="ln-choice" onClick={() => setChoice(o.key)}>
            <h5 style={{ margin: "0 0 6px", color: "hsl(38 92% 62%)", font: "600 .8rem/1 Inter, sans-serif" }}>{o.title}</h5>
            {o.body.charAt(0).toUpperCase() + o.body.slice(1)}
            {o.zone && <span className="ln-zone" style={{ "--z": ZONE[o.zone], marginTop: 8, display: "flex", width: "fit-content" }}>{o.zone} · {fmt(o.ti)}</span>}
            {o.anchor && <span className="ln-muted" style={{ display: "block", marginTop: 6, fontSize: ".8rem" }}>Anchored on: “{o.anchor}”</span>}
          </button>
        ))}
      </div>
      <label className="ln-label" htmlFor={`w-${it.id}`}>Rationale</label>
      <textarea id={`w-${it.id}`} rows={3} value={why} onChange={(e) => setWhy(e.target.value)} />
      <label className="ln-label" htmlFor={`r-${it.id}`}>Reviewer</label>
      <input id={`r-${it.id}`} type="text" value={who} onChange={(e) => setWho(e.target.value)} />
      {err && <div className="ln-error" role="alert">{err}</div>}
      <div className="ln-row" style={{ justifyContent: "flex-end" }}>
        <button className="ln-btn primary" disabled={busy} onClick={save}>{busy ? "Saving…" : "Save decision"}</button>
      </div>
    </article>
  );
}

export default function ReviewQueue() {
  const items = props.items || [];
  return (
    <div aria-label="Interpretation Notes">
      {items.length === 0 && <div className="ln-card ln-in" style={{ textAlign: "center" }}>Nothing waiting for review.</div>}
      {items.map((it, i) => <Item key={it.id} it={it} index={i} />)}
      {props.ephemeral && <div className="ln-foot" style={{ textAlign: "center" }}>Demo: review decisions reset on restart.</div>}
    </div>
  );
}
