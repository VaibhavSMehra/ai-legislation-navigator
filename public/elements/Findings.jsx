// Bills in an answer: featured cards (what the bill does, its record, topics, cited sections that
// expand into the exact text and the official link), then the rest under "More bills".
// Conversational mode: each card leads with its one-line pitch and folds the rest into "Details"
// (the first card starts open).
// [n] markers in the answer text open row n here. props: cards, topics, notes, meta
import { useEffect, useRef, useState } from "react";

const STAGE = {
  early: { color: "hsl(215 30% 68%)", note: "In committee" },
  moving: { color: "hsl(38 92% 62%)", note: "Moving" },
  advanced: { color: "hsl(170 55% 55%)", note: "Passed Congress" },
  law: { color: "hsl(145 55% 55%)", note: "Law" },
  stopped: { color: "hsl(0 60% 66%)", note: "Vetoed or failed" },
};

// TORF heat-map zones (patent Table 3 names), generative to restrictive.
const ZONE = {
  "Strongly generative": "hsl(165 62% 46%)",
  "Mildly generative": "hsl(165 40% 64%)",
  "Neutral": "hsl(225 10% 46%)",
  "Mildly restrictive": "hsl(28 88% 58%)",
  "Strongly restrictive": "hsl(354 76% 60%)",
};
const fmt = (x) => (x > 0 ? "+" : x < 0 ? "−" : "") + Math.abs(x).toFixed(2);

function Heat({ t, big }) {
  return (
    <span className={`ln-heat ${big ? "big" : ""}`} role="img"
      aria-label={`Tonal heat map: ${t.sentences.length} sentence${t.sentences.length === 1 ? "" : "s"}, strongest ${t.headline ? t.headline.zone.toLowerCase() : "neutral"}`}>
      {t.sentences.map((s) => (
        <i key={s.k} style={{ flexGrow: Math.max(s.chars, 40), background: ZONE[s.zone] }}
          title={`Sentence ${s.k + 1}: ${s.zone} (TI ${fmt(s.ti)}, saturation ${fmt(s.saturation)})`} />
      ))}
    </span>
  );
}

function Tonal({ t }) {
  const surfaced = t.sets.filter((s) => s.surfaced);
  const minor = t.sets.length - surfaced.length;
  const head = t.headline && t.sentences.find((s) => s.k === t.headline.sentence);
  return (
    <div className="ln-torf" aria-label="Tonal reading (TORF)">
      <div className="ln-torf-head">
        <span className="ln-torf-kicker">Tonal reading</span>
        {t.headline && <span className="ln-zone" style={{ "--z": ZONE[t.headline.zone] }}>{t.headline.zone} · TI {fmt(t.headline.ti)}</span>}
        <span className="ln-muted ln-torf-note" title="Tonal ontological recursive framework. Constants are preliminary until calibrated; it measures the wording's legal force and never decides meaning.">TORF · preliminary</span>
      </div>
      <Heat t={t} big />
      {head && head.nodes.length > 0 && (
        <div className="ln-chips" aria-label="Strongest wording">
          {head.nodes.map((n, i) => (
            <span key={i} className="ln-node" style={{ "--z": n.value >= 0 ? ZONE["Mildly generative"] : ZONE["Mildly restrictive"] }}>
              “{n.text}” <span className="ln-muted">{n.type}</span> <b>{fmt(n.value)}</b>
            </span>
          ))}
        </div>
      )}
      {surfaced.map((s) => (
        <div className="ln-set" key={s.id}>
          <p className="ln-set-q">“{s.text.length > 320 ? s.text.slice(0, 320).replace(/\s+\S*$/, "") + " …" : s.text}”</p>
          <div className="ln-set-about">Reads more than one way: {s.about}</div>
          <ol className="ln-ranked">
            {s.readings.map((r) => (
              <li key={r.label}>
                <span className="ln-rank" aria-label={`Reading ${r.rank}`}>{r.rank}</span>
                <span>{r.text.charAt(0).toUpperCase() + r.text.slice(1)}</span>
                <span className="ln-zone" style={{ "--z": ZONE[r.zone] }}>{r.zone} · {fmt(r.ti)}</span>
              </li>
            ))}
          </ol>
          <div className="ln-set-meta">
            Spread {s.D.toFixed(2)}{s.M ? " · on opposite sides of the generative/restrictive line" : ""}
            {s.R ? ` · still matters ${s.R} sentence${s.R === 1 ? "" : "s"} later` : ""}
            {" · "}<b>Not decided</b>: a reviewer chooses on the Reviewer page.
          </div>
        </div>
      ))}
      {minor > 0 && (
        <div className="ln-foot">{minor} more sentence{minor === 1 ? "" : "s"} can be read more than one way, but the readings land close together, so {minor === 1 ? "it is" : "they are"} read the most likely way.</div>
      )}
    </div>
  );
}

function Marks({ marks }) {
  return (marks || []).map((m) => (
    <a key={m} href={`#src-${m}`} className="ln-mark" aria-label={`Source ${m}`}>{m}</a>
  ));
}

// What's folded isn't built until it is first opened (then kept, so closing still animates): an
// answer can have dozens of cards, and building every hidden section body made the page lag.
// A [n] marker opens its card and row first, then scrolls to it, so it still finds the row.
function useMounted(open) {
  const [mounted, setMounted] = useState(open);
  useEffect(() => { if (open) setMounted(true); }, [open]);
  return mounted || open;
}

const STAGGER = 6; // only the first few items fade in one after another; the rest appear with them

function Row({ row, open, onToggle, index }) {
  const [full, setFull] = useState(false);
  const body = useMounted(open);
  const c = row.context;
  return (
    <div className={`ln-src ln-in ${open ? "open" : ""}`} data-n={row.n} style={{ animationDelay: `${0.04 + Math.min(index, STAGGER) * 0.04}s` }}>
      <button className="ln-src-btn" aria-expanded={open} onClick={onToggle}>
        <span className="ln-num">{row.n}</span>
        <span style={{ minWidth: 0 }}>
          <span className="ln-row-title"><b>{row.section}</b>{row.heading ? <span className="ln-muted"> · {row.heading}</span> : null}
            {row.change === "changed" && <span className="ln-changed" title="This section's text changed in the bill's latest version">Changed</span>}
            {row.change === "new" && <span className="ln-changed new" title="This section is new in the bill's latest version">New</span>}
          </span>
          {row.why && <span className="ln-why">{row.why}</span>}
          {row.torf && (
            <span className="ln-heat-line">
              <Heat t={row.torf} />
              {row.torf.surfaced > 0 && (
                <span className="ln-torf-flag">{row.torf.surfaced === 1 ? "Reads two ways" : `${row.torf.surfaced} passages read two ways`}</span>
              )}
            </span>
          )}
          {(row.effects.length > 0 || row.topics.length > 0) && (
            <span className="ln-chips">
              {row.effects.map((e) => <span key={e} className="ln-effect">{e}</span>)}
              {row.topics.map((t) => (
                <span key={t.code} className={`ln-pill ${t.pending ? "pending" : ""}`} title={t.pending ? "Pending review" : "Accepted"}>
                  {t.label}{t.label !== t.code && <span className="ln-code">{t.code}</span>}
                </span>
              ))}
            </span>
          )}
        </span>
        <svg className="ln-chev" width="18" height="18" viewBox="0 0 24 24" aria-hidden="true">
          <path d="M6 9l6 6 6-6" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
        </svg>
      </button>
      <div className="ln-expand" {...(open ? {} : { inert: "" })}>
        <div>
          {body && <div className="ln-body">
            <p className="ln-quote">
              {c ? <>“{c.before}<mark>{c.match}</mark>{c.after}”</> : <>“{row.quote}”</>}
            </p>
            {full && <div className="ln-full" tabIndex={0} aria-label={`Full text of ${row.chip}`}>{row.text}{row.truncated ? "\n…" : ""}</div>}
            <div className="ln-row">
              {row.deep_link ? (
                <a className="ln-btn primary" href={row.deep_link} target="_blank" rel="noopener noreferrer">
                  Open official text
                  <svg width="14" height="14" viewBox="0 0 24 24" aria-hidden="true"><path d="M14 4h6v6M20 4l-9 9M18 14v6H4V6h6" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" /></svg>
                  <span className="ln-sr">(opens in a new tab)</span>
                </a>
              ) : <span className="ln-muted">No official link</span>}
              <button className="ln-btn" onClick={() => setFull((f) => !f)} aria-expanded={full}>
                {full ? "Hide full section" : "Show full section"}
              </button>
            </div>
            {row.url_status && row.url_status !== "200" && (
              <div className="ln-foot">Automated link check got HTTP {row.url_status}; the page opens normally in a browser.</div>
            )}
            {row.torf && <Tonal t={row.torf} />}
            {row.readings.length > 0 && (
              <div className="ln-readings">
                {row.readings.map((x) => (
                  <div className="ln-reading" key={x.label}><h5>Reading {x.label} · placeholder - not TORF</h5>{x.text}</div>
                ))}
              </div>
            )}
          </div>}
        </div>
      </div>
    </div>
  );
}

function Card({ card, openRows, toggleRow, expanded, setExpanded, showBlurb, index, fold }) {
  const st = STAGE[card.tone] || STAGE.early;
  const compact = (fold || !card.featured) && !expanded;
  const details = useMounted(!compact);
  return (
    <article className={`ln-bill ln-in ${compact ? "compact" : ""}`} data-bill={card.id}
      style={{ animationDelay: `${0.06 + Math.min(index, STAGGER) * 0.07}s`, "--ln-stage": st.color }} aria-label={`${card.bill}: ${card.title}`}>
      <div className="ln-bill-head">
        <span className="ln-bill-no">{card.bill}</span>
        <span className="ln-stage"><i aria-hidden="true" />{card.stage}</span>
        {(card.companions || []).length > 0 && (
          <span className="ln-companion" title="House and Senate versions of the same bill (near-identical text): one policy development">
            Companion of {card.companions.join(", ")}
          </span>
        )}
        {card.official_url && (
          <a className="ln-link" href={card.official_url} target="_blank" rel="noopener noreferrer">
            Congress.gov <span aria-hidden="true">↗</span><span className="ln-sr">(opens in a new tab)</span>
          </a>
        )}
      </div>
      <h3 className="ln-bill-title">{card.title}</h3>
      {card.pitch ? (
        <p className="ln-tagline ln-pitch">
          {card.pitch.text} <Marks marks={card.pitch.marks} />
          <span className="ln-ai" title={`Drafted by the local model (${card.pitch.model}) from the bill's AI sections; tied to the sections it cites.`}>AI-drafted</span>
        </p>
      ) : card.tagline && <p className="ln-tagline">{card.tagline}</p>}
      {(fold || !card.featured) && (
        <button className="ln-more-btn" aria-expanded={!compact} onClick={() => setExpanded(compact)}>
          {card.rows.length} cited section{card.rows.length === 1 ? "" : "s"} · {compact ? "Show details" : "Hide details"}
        </button>
      )}
      {/* Details are built when first opened (useMounted); a [n] marker opens the card before it looks for its row. */}
      <div className={`ln-expand ${compact ? "" : "is-open"}`} {...(compact ? { inert: "" } : {})}><div>{details && <>
          {showBlurb && card.summary.length > 0 && (
            <p className="ln-summary">
              {card.summary.map((s, i) => <span key={i}>{s.text} <Marks marks={s.marks} />{" "}</span>)}
              <span className="ln-ai" title={`Drafted by the local model (${card.model}) from the bill's AI sections; each sentence is tied to the sections it cites.`}>AI-drafted summary</span>
            </p>
          )}
          {(card.versions || []).length > 1 && (
            <ol className="ln-versions" aria-label="Text versions">
              {card.versions.map((v, i) => (
                <li key={i} className={i === card.versions.length - 1 ? "latest" : ""}><span>{v.name}</span><time>{v.date}</time></li>
              ))}
            </ol>
          )}
          <div className="ln-facts">
            {card.sponsor && <span><b>Sponsor</b> {card.sponsor}</span>}
            {card.introduced && <span><b>Introduced</b> {card.introduced}{card.chamber ? ` · ${card.chamber}` : ""}</span>}
            {card.committee && <span><b>Committee</b> {card.committee}</span>}
            <span><b>AI sections</b> {card.sections}</span>
            {Object.keys(card.effect || {}).length > 0 && (
              <span title="Restrictive: prohibits, requires or sets conditions. Enabling: creates rights or powers. Both: does each.">
                <b>Legal effect</b> {Object.entries(card.effect).map(([k, v]) => `${v} ${k}`).join(" · ")}
              </span>
            )}
          </div>
          {card.topics.length > 0 && (
            <div className="ln-chips" style={{ marginTop: 10 }}>
              {card.topics.map((t) => (
                <span key={t.code} className="ln-pill">{t.label}{t.label !== t.code && <span className="ln-code">{t.code}</span>}</span>
              ))}
            </div>
          )}
          {card.rows.length > 0 && (
            <div className="ln-rows">
              <div className="ln-rows-head">Cited sections</div>
              {card.rows.map((row, i) => (
                <Row key={row.id} row={row} index={i} open={openRows.has(row.n)} onToggle={() => toggleRow(row.n)} />
              ))}
            </div>
          )}
      </>}</div></div>
    </article>
  );
}

export default function Findings() {
  const cards = props.cards || [];
  const [openRows, setOpenRows] = useState(() => new Set());
  const fold = (props.meta || {}).chat_mode === "conversational";
  const [expanded, setExpanded] = useState(() => new Set(fold && cards.length ? [cards[0].id] : []));
  const [more, setMore] = useState(false);
  const moreMounted = useMounted(more);
  const root = useRef(null);
  const featured = cards.filter((c) => c.featured);
  const rest = cards.filter((c) => !c.featured);
  const showBlurb = (props.meta || {}).type !== "bill"; // a bill answer's text already is its summary

  const toggleRow = (n) => setOpenRows((o) => { const x = new Set(o); x.has(n) ? x.delete(n) : x.add(n); return x; });

  useEffect(() => {
    const onOpen = (e) => {
      const { n, scope } = e.detail || {};
      if (!root.current || (scope && scope !== document && !scope.contains(root.current))) return;
      const card = cards.find((c) => c.rows.some((r) => r.n === n));
      if (!card) return;
      if (!card.featured) setMore(true);
      if (fold || !card.featured) setExpanded((s) => new Set(s).add(card.id));
      setOpenRows((o) => new Set(o).add(n));
      requestAnimationFrame(() => requestAnimationFrame(() => {
        const el = root.current.querySelector(`.ln-src[data-n="${n}"]`);
        if (!el) return;
        el.classList.remove("flash"); void el.offsetWidth; el.classList.add("flash");
        const smooth = !window.matchMedia("(prefers-reduced-motion: reduce)").matches;
        el.scrollIntoView({ behavior: smooth ? "smooth" : "auto", block: "nearest" });
        el.querySelector("button")?.focus({ preventScroll: true });
      }));
    };
    window.addEventListener("ln-open-source", onOpen);
    return () => window.removeEventListener("ln-open-source", onOpen);
  }, [cards, fold]);

  const m = props.meta || {};
  const card = (c, i) => (
    <Card key={c.id} card={c} index={i} openRows={openRows} toggleRow={toggleRow} showBlurb={showBlurb} fold={fold}
      expanded={expanded.has(c.id)} setExpanded={(v) => setExpanded((s) => { const x = new Set(s); v ? x.add(c.id) : x.delete(c.id); return x; })} />
  );
  return (
    // data-rows: every source number in the answer, built or still folded (what the [n] markers point to).
    <section className="ln-findings ln-in" ref={root} aria-label="Bills in this answer"
      data-rows={cards.flatMap((c) => c.rows.map((r) => r.n)).join(" ")}>
      <div className="ln-sources-head">
        <div className="ln-kicker" style={{ flex: 1 }}>{m.type === "bill" ? "The bill" : "Bills in this answer"}</div>
        <span className="ln-muted" style={{ fontSize: ".8rem" }}>
          {m.bills} bill{m.bills === 1 ? "" : "s"} · {m.sections} section{m.sections === 1 ? "" : "s"} shown · {m.seconds} s
        </span>
      </div>
      {(props.topics || []).length > 0 && (
        <div className="ln-topics" aria-label="Matched topics">
          {props.topics.map((t, i) => (
            <span className="ln-topic ln-in" key={t.code} style={{ animationDelay: `${i * 0.05}s` }}>
              <svg width="14" height="14" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="8" fill="none" stroke="hsl(38 92% 62%)" strokeWidth="2" /><circle cx="12" cy="12" r="2.5" fill="hsl(38 92% 62%)" /></svg>
              {t.label}{t.label !== t.code && <span className="ln-code">{t.code}</span>}
            </span>
          ))}
        </div>
      )}
      {featured.map(card)}
      {rest.length > 0 && (
        <div className="ln-morebills">
          <button className="ln-btn" aria-expanded={more} onClick={() => setMore((v) => !v)}>
            {more ? "Hide" : "Show"} {rest.length} more bill{rest.length === 1 ? "" : "s"}
          </button>
          <div className={`ln-expand ${more ? "is-open" : ""}`} {...(more ? {} : { inert: "" })}><div>{moreMounted && rest.map((c, i) => card(c, i))}</div></div>
        </div>
      )}
      {(props.notes || []).length > 0 && <div className="ln-foot">{props.notes.join(" ")}</div>}
    </section>
  );
}
