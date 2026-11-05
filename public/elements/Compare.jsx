// Place comparison: the places side by side, one column each (bills on the subject, in force,
// pending, vetoed or failed, main topics, closest match). Every cell's [n] markers open the cited
// section in the bill cards below. props: subject, columns, rows [{label, cells [{text, marks}]}].
// On a narrow screen the table scrolls sideways inside its card; the row names stay pinned.
// A cell with items (the laws in force) lists the first few and expands to every one.
import { useState } from "react";

const SHOWN = 5;

function Marks({ marks }) {
  return (marks || []).map((m) => (
    <a key={m} href={`#src-${m}`} className="ln-mark" aria-label={`Source ${m}`}>{m}</a>
  ));
}

function Cell({ c }) {
  const [all, setAll] = useState(false);
  if (!c.items) return <td>{c.text || <span className="ln-muted">—</span>} <Marks marks={c.marks} /></td>;
  const items = all ? c.items : c.items.slice(0, SHOWN);
  return (
    <td>
      <b>{c.items.length}</b>{": "}
      {items.map((it, i) => <span key={i}>{i ? ", " : ""}{it.text} <Marks marks={it.marks} /></span>)}
      {c.items.length > SHOWN && (
        <button className="ln-more-btn" aria-expanded={all} onClick={() => setAll((v) => !v)}>
          {all ? "Show fewer" : `+${c.items.length - SHOWN} more`}
        </button>
      )}
    </td>
  );
}

export default function Compare() {
  const columns = props.columns || [];
  const rows = props.rows || [];
  return (
    <section className="ln-compare ln-in" aria-label={`Side by side: ${columns.join(", ")}`}>
      <div className="ln-kicker">Side by side · {props.subject}</div>
      <div className="ln-compare-scroll">
        <table>
          <thead>
            <tr><th scope="col"><span className="ln-sr">Row</span></th>{columns.map((c) => <th key={c} scope="col">{c}</th>)}</tr>
          </thead>
          <tbody>
            {rows.map((row, i) => (
              <tr key={row.label} className={`ln-in ${row.label.startsWith("In force") ? "law" : ""}`}
                style={{ animationDelay: `${0.04 + i * 0.05}s` }}>
                <th scope="row">{row.label}</th>
                {row.cells.map((c, k) => <Cell key={k} c={c} />)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
