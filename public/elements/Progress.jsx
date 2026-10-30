// Live status while an answer is computed. props: steps (labels), active (index), local (bool)
import { useEffect, useState } from "react";

export default function Progress() {
  const [secs, setSecs] = useState(0);
  useEffect(() => {
    const t0 = Date.now();
    const id = setInterval(() => setSecs(Math.floor((Date.now() - t0) / 1000)), 1000);
    return () => clearInterval(id);
  }, []);
  const steps = props.steps || [];
  const active = props.active || 0;
  return (
    <div className="ln-progress" role="status" aria-live="polite" aria-label={`${steps[active]}…`}>
      {steps.map((s, i) => {
        const state = i < active ? "done" : i === active ? "active" : "";
        return (
          <div key={s} className={`ln-step ${state}`}>
            <span className="ln-ic" aria-hidden="true">
              {i < active && (
                <svg width="10" height="10" viewBox="0 0 12 12">
                  <path d="M2.5 6.2l2.3 2.3L9.5 3.8" fill="none" stroke="hsl(38 92% 62%)" strokeWidth="1.8" strokeLinecap="round" />
                </svg>
              )}
            </span>
            <span className={state === "active" ? "ln-shimmer" : ""}>{s}…</span>
            {state === "active" && secs >= 2 && (
              <span className="ln-muted" style={{ marginLeft: "auto", fontVariantNumeric: "tabular-nums", fontSize: ".8rem" }}>
                {secs} s
              </span>
            )}
          </div>
        );
      })}
      {props.local && secs >= 4 && (
        <div className="ln-muted" style={{ fontSize: ".78rem" }}>The local model is writing; this usually takes under a minute.</div>
      )}
    </div>
  );
}
