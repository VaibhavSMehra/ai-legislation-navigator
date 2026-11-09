// Landscape chart card: count-up tiles, animated topic bars, restrict-vs-enable donut, status and
// chamber bars, bills per month, top bills. props: bills, provisions, by_topic, by_stage,
// by_chamber, by_month, effect {restrict, enable}, top_bills. Numbers appear at once under
// reduced motion; the answer text never waits for this card.
import { useEffect, useState } from "react";

const reduce = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;

function useCount(to, delay = 0) {
  const [n, setN] = useState(reduce() ? to : 0);
  useEffect(() => {
    if (reduce()) { setN(to); return; }
    let raf, start;
    const t = setTimeout(() => {
      const step = (now) => {
        start = start || now;
        const k = Math.min(1, (now - start) / 1000);
        setN(Math.round(to * (1 - Math.pow(1 - k, 3))));
        if (k < 1) raf = requestAnimationFrame(step);
      };
      raf = requestAnimationFrame(step);
    }, delay);
    return () => { clearTimeout(t); cancelAnimationFrame(raf); };
  }, [to, delay]);
  return n;
}

function useGrow() {  // false on the first frame, then true: lets CSS transitions animate widths in
  const [on, setOn] = useState(reduce());
  useEffect(() => { const id = requestAnimationFrame(() => setOn(true)); return () => cancelAnimationFrame(id); }, []);
  return on;
}

function Tile({ label, value, accent, delay }) {
  const n = useCount(value, delay);
  return (
    <div className={`ln-tile ln-in ${accent ? "accent" : ""}`} style={{ animationDelay: `${delay / 1000}s` }}>
      <b>{n.toLocaleString()}</b><span>{label}</span>
    </div>
  );
}

function Bars({ rows, grow, code }) {
  const max = Math.max(1, ...rows.map((r) => r.count));
  return rows.map((r, i) => (
    <div className="ln-bar" key={r.label + i}>
      <span className="ln-bar-label">
        <span>{r.label}</span>{code && r.code !== r.label && <span className="ln-code">{r.code}</span>}
      </span>
      <span className="ln-bar-n">{r.count}</span>
      <div className="ln-track" role="presentation">
        <div className="ln-fill" style={{ width: grow ? `${(100 * r.count) / max}%` : 0, transitionDelay: `${0.1 + i * 0.07}s` }} />
      </div>
    </div>
  ));
}

// Restrictive only, both, enabling only: each provision counts once.
const EFFECT_NOTE = "Each AI section is counted once, in one of the three groups. These are sections, not bills: one bill can have sections in more than one group, so the counts don't add up to the bill count.";
const SLICES = [
  { key: "restrictive", label: "Restrictive only", color: "hsl(38 92% 62%)", note: "prohibit, require, set conditions" },
  { key: "both", label: "Both", color: "hsl(280 45% 68%)", note: "restrict and enable" },
  { key: "enabling", label: "Enabling only", color: "hsl(195 70% 62%)", note: "create rights or powers" },
];

function Donut({ e, grow }) {
  const total = Math.max(1, SLICES.reduce((n, s) => n + (e[s.key] || 0), 0));
  const R = 42, C = 2 * Math.PI * R;
  const pct = Math.round((100 * ((e.restrictive || 0) + (e.both || 0))) / total);
  let at = 0;
  return (
    <div className="ln-donut">
      <svg width="116" height="116" viewBox="0 0 116 116" role="img"
        aria-label={SLICES.map((s) => `${e[s.key] || 0} ${s.label.toLowerCase()}`).join(", ") + " provisions"}>
        <circle cx="58" cy="58" r={R} fill="none" stroke="hsl(226 16% 18%)" strokeWidth="12" />
        {SLICES.map((s, i) => {
          const len = grow ? (C * (e[s.key] || 0)) / total : 0;
          const rot = -90 + (360 * at) / total;
          at += e[s.key] || 0;
          return (
            <circle key={s.key} cx="58" cy="58" r={R} fill="none" stroke={s.color} strokeWidth="12" strokeLinecap="round"
              strokeDasharray={`${Math.max(0, len - 3)} ${C}`} transform={`rotate(${rot} 58 58)`}
              style={{ transitionDelay: `${i * 0.2}s` }} />
          );
        })}
        <text x="58" y="56" textAnchor="middle" fill="currentColor" style={{ font: "500 22px Fraunces, Georgia, serif" }}>{pct}%</text>
        <text x="58" y="74" textAnchor="middle" fill="hsl(225 10% 66%)" style={{ font: "500 9px Inter, sans-serif", letterSpacing: ".12em" }}>RESTRICT</text>
      </svg>
      <div className="ln-legend">
        {SLICES.map((s) => (
          <span key={s.key}><i style={{ background: s.color }} />{s.label} · {e[s.key] || 0}<br /><span className="ln-muted" style={{ fontSize: ".78rem" }}>{s.note}</span></span>
        ))}
      </div>
    </div>
  );
}

function Months({ rows, grow }) {
  const max = Math.max(1, ...rows.map((r) => r.count));
  if (!rows.length) return null;
  return (
    <>
      <div className="ln-months" role="img" aria-label={rows.map((r) => `${r.label}: ${r.count}`).join(", ")}>
        {rows.map((r, i) => (
          <div key={r.label} className="ln-month" title={`${r.label}: ${r.count} bill${r.count === 1 ? "" : "s"}`}
            style={{ height: grow ? `${Math.max(6, (100 * r.count) / max)}%` : 0, transitionDelay: `${i * 0.04}s` }} />
        ))}
      </div>
      <div className="ln-axis"><span>{rows[0].label}</span><span>{rows[rows.length - 1].label}</span></div>
    </>
  );
}

export default function Landscape() {
  const grow = useGrow();
  const e = props.effect || {};
  return (
    <div className="ln-card ln-in" aria-label="Landscape">
      <div className="ln-kicker">Landscape</div>
      <div className="ln-tiles">
        <Tile label="Bills" value={props.bills} delay={0} />
        <Tile label="Provisions" value={props.provisions} delay={80} />
        <Tile label="Restrictive only" value={e.restrictive || 0} accent delay={160} />
        <Tile label="Enabling only" value={e.enabling || 0} delay={240} />
        <Tile label="Both" value={e.both || 0} delay={320} />
      </div>
      <div className="ln-grid2">
        <div className="ln-panel">
          <h4>Bills by topic</h4>
          <Bars rows={(props.by_topic || []).map((r) => ({ ...r, label: r.label }))} grow={grow} code />
        </div>
        <div className="ln-panel" style={{ display: "grid", gap: 16, alignContent: "start" }}>
          <div><h4>Restrictive, enabling or both</h4><Donut e={e} grow={grow} />
            <p className="ln-muted" style={{ fontSize: ".8rem", margin: "8px 0 0" }}>{EFFECT_NOTE}</p></div>
          <div><h4>By chamber</h4><Bars rows={props.by_chamber || []} grow={grow} /></div>
        </div>
      </div>
      <div className="ln-grid2">
        <div className="ln-panel"><h4>Bills introduced per month</h4><Months rows={props.by_month || []} grow={grow} /></div>
        <div className="ln-panel"><h4>How far they got</h4><div className="ln-stages"><Bars rows={props.by_stage || []} grow={grow} /></div></div>
      </div>
      {(props.top_bills || []).length > 0 && (
        <div className="ln-panel" style={{ marginTop: 14 }}>
          <h4>Top bills</h4>
          <div className="ln-top">
            {props.top_bills.map((b, i) => (
              <div className="ln-top-row ln-in" key={b.id} style={{ animationDelay: `${0.2 + i * 0.06}s` }}>
                <span className="ln-num">{i + 1}</span>
                <span style={{ minWidth: 0 }}><b>{b.bill}</b> <span className="ln-muted">{b.title}</span></span>
                <span className="ln-muted" style={{ fontVariantNumeric: "tabular-nums" }}>{b.matches} match{b.matches === 1 ? "" : "es"}</span>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
