import { AnimatePresence, LayoutGroup, motion } from "motion/react";
import { useRef, useState } from "react";
import { api } from "../api";
import { useMotion } from "../motion";
import type { AskResponse, Citation, GridRow, Meta, ProfileId } from "../types";
import { CitationChip } from "./CitationChip";
import { BoundaryBadge } from "./Readings";

const EXAMPLES = [
  "Which federal bills address AI in arbitration or dispute resolution?",
  "Which states restrict AI in arbitral decision-making?",
  "Compare H.R. 6266 and S. 3193",
  "How have H05 and A04 bills trended over time?",
];

type Overrides = { status?: "any" | "enacted"; labels?: "all" | "accepted" };

export function AskView({ meta }: { meta: Meta | null }) {
  const [question, setQuestion] = useState("");
  const [asked, setAsked] = useState("");
  const [profile, setProfile] = useState<ProfileId>("legal");
  const [overrides, setOverrides] = useState<Overrides>({});
  const [result, setResult] = useState<AskResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [reply, setReply] = useState("");
  const runId = useRef(0);
  const m = useMotion();

  async function run(q: string, p: ProfileId = profile, o: Overrides = overrides) {
    const text = q.trim();
    if (!text) return;
    const id = ++runId.current;
    setLoading(true);
    setError("");
    setAsked(text);
    try {
      const r = await api.ask(text, p, o as Record<string, string>);
      if (id === runId.current) setResult(r);
    } catch (e) {
      if (id === runId.current) setError(e instanceof Error ? e.message : String(e));
    } finally {
      if (id === runId.current) setLoading(false);
    }
  }

  function submit(q = question) {
    setOverrides({});
    setReply("");
    setResult(null);
    void run(q, profile, {});
  }

  function toggle(next: Overrides) {
    const o = { ...overrides, ...next };
    setOverrides(o);
    void run(asked, profile, o);
  }

  const profiles = meta?.profiles ?? [
    { id: "gr" as const, label: "Government relations" },
    { id: "legal" as const, label: "Legal" },
    { id: "tl" as const, label: "Thought leadership" },
  ];
  const firstLoad = loading && !result;

  return (
    <section aria-labelledby="ask-heading" className="mx-auto w-full max-w-4xl">
      <h1 id="ask-heading" className="sr-only">
        Ask
      </h1>
      <form
        className="rounded-2xl border border-line bg-surface p-3 shadow-sm focus-within:border-accent"
        onSubmit={(e) => {
          e.preventDefault();
          submit();
        }}
      >
        <label htmlFor="q" className="sr-only">
          Your question about AI legislation
        </label>
        <textarea
          id="q"
          rows={2}
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              submit();
            }
          }}
          placeholder="Ask about AI legislation, e.g. Which federal bills address AI in arbitration?"
          className="block w-full resize-none bg-transparent px-2 py-2 text-lg leading-relaxed text-fg placeholder:text-muted focus:outline-none sm:text-xl"
        />
        <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
          <div role="radiogroup" aria-label="Profile" className="flex flex-wrap gap-1 rounded-full bg-surface-2 p-1">
            {profiles.map((p) => (
              <button
                key={p.id}
                type="button"
                role="radio"
                aria-checked={profile === p.id}
                onClick={() => {
                  setProfile(p.id);
                  if (asked) void run(asked, p.id, overrides);
                }}
                className={`relative rounded-full px-3 py-1 text-sm ${profile === p.id ? "text-accent-fg" : "text-muted hover:text-fg"}`}
              >
                {profile === p.id && (
                  <motion.span
                    layoutId="profile-pill"
                    transition={m.layout}
                    className="absolute inset-0 rounded-full bg-accent"
                    aria-hidden="true"
                  />
                )}
                <span className="relative">{p.label}</span>
              </button>
            ))}
          </div>
          <button
            type="submit"
            disabled={!question.trim() || loading}
            className="rounded-full bg-accent px-5 py-2 text-sm font-semibold text-accent-fg disabled:opacity-50"
          >
            {loading ? "Asking…" : "Ask"}
          </button>
        </div>
      </form>

      {!result && !loading && (
        <div className="mt-4 flex flex-wrap gap-2" aria-label="Example questions">
          {EXAMPLES.map((ex) => (
            <button
              key={ex}
              type="button"
              onClick={() => {
                setQuestion(ex);
                submit(ex);
              }}
              className="rounded-full border border-line bg-surface px-3 py-1.5 text-left text-sm text-muted hover:border-accent hover:text-fg"
            >
              {ex}
            </button>
          ))}
        </div>
      )}

      <div aria-live="polite">
        <AnimatePresence>
          {result?.follow_up && !loading && (
            <motion.form
              key="follow"
              {...m.rise(0)}
              onSubmit={(e) => {
                e.preventDefault();
                if (!reply.trim()) return;
                const q = `${asked} ${reply.trim()}`;
                setQuestion(q);
                setReply("");
                submit(q);
              }}
              className="mt-3 rounded-xl border border-accent/40 bg-accent-soft p-3"
            >
              <label htmlFor="reply" className="block text-sm font-medium">
                {result.follow_up}
              </label>
              <div className="mt-2 flex gap-2">
                <input
                  id="reply"
                  value={reply}
                  onChange={(e) => setReply(e.target.value)}
                  className="min-w-0 flex-1 rounded-lg border border-line bg-surface px-3 py-1.5 text-sm"
                  placeholder="Your answer"
                />
                <button type="submit" className="rounded-lg bg-accent px-3 py-1.5 text-sm font-semibold text-accent-fg">
                  Continue
                </button>
              </div>
            </motion.form>
          )}
        </AnimatePresence>
      </div>

      {error && (
        <p role="alert" className="mt-4 rounded-lg border border-red-400/50 bg-red-500/10 p-3 text-sm">
          Something went wrong: {error}
        </p>
      )}

      {firstLoad && <Skeletons />}
      {result && <Result result={result} loading={loading} onToggle={toggle} />}
    </section>
  );
}

function Skeletons() {
  return (
    <div className="mt-6 space-y-3" aria-label="Loading results" role="status">
      <div className="skeleton h-5 w-2/3" />
      <div className="skeleton h-4 w-full" />
      <div className="skeleton h-4 w-5/6" />
      {[0, 1, 2].map((i) => (
        <div key={i} className="rounded-xl border border-line bg-surface p-4">
          <div className="skeleton h-4 w-1/3" />
          <div className="skeleton mt-3 h-3 w-full" />
          <div className="skeleton mt-2 h-3 w-4/5" />
        </div>
      ))}
    </div>
  );
}

function ToggleChip({ on, label, action, onClick }: { on: boolean; label: string; action: string; onClick: () => void }) {
  const m = useMotion();
  return (
    <motion.button
      layout
      transition={m.layout}
      type="button"
      aria-pressed={on}
      onClick={onClick}
      className="rounded-full border border-line bg-surface px-3 py-1 text-xs text-fg hover:border-accent"
    >
      <span className="font-semibold">{label}</span>
      <span className="text-muted"> · {action}</span>
    </motion.button>
  );
}

function Result({ result, loading, onToggle }: { result: AskResponse; loading: boolean; onToggle: (o: Overrides) => void }) {
  const m = useMotion();
  const c = result.citations;
  const d = result.defaults;
  const order = [...new Set(result.sentences.flatMap((s) => s.cites))].filter((id) => c[id]);
  const cards = result.type === "lookup" ? order : [];
  const hasAnswer = result.sentences.length > 0;

  return (
    <LayoutGroup>
      <motion.div layout transition={m.layout} className={`mt-6 transition-opacity ${loading ? "opacity-60" : ""}`} aria-busy={loading}>
        {(hasAnswer || result.notes.length > 0) && (
          <motion.div layout transition={m.layout} className="flex flex-wrap items-center gap-2">
            {result.summary && (
              <span className="mr-1 text-sm text-muted">
                {result.summary.provisions} provision{result.summary.provisions === 1 ? "" : "s"} in {result.summary.bills} bill
                {result.summary.bills === 1 ? "" : "s"}
              </span>
            )}
            {d.jurisdictions.length > 0 && (
              <span className="rounded-full bg-surface-2 px-3 py-1 text-xs text-muted">Searched: {d.jurisdictions.join(", ")}</span>
            )}
            {!result.follow_up && d.jurisdictions.length > 0 && (
              <>
                <ToggleChip
                  on={d.status === "enacted"}
                  label={d.status === "enacted" ? "Enacted only" : "All statuses"}
                  action={d.status === "enacted" ? "switch to pending too" : "switch to enacted only"}
                  onClick={() => onToggle({ status: d.status === "enacted" ? "any" : "enacted" })}
                />
                <ToggleChip
                  on={d.labels === "accepted"}
                  label={d.labels === "accepted" ? "Accepted labels only" : "Pending-review labels included"}
                  action={d.labels === "accepted" ? "switch to include pending" : "switch to accepted only"}
                  onClick={() => onToggle({ labels: d.labels === "accepted" ? "all" : "accepted" })}
                />
              </>
            )}
          </motion.div>
        )}

        {result.notes.length > 0 && (
          <motion.ul layout transition={m.layout} className="mt-3 space-y-1">
            {result.notes.map((n) => (
              <li key={n} className="text-sm text-muted">
                {n}
              </li>
            ))}
          </motion.ul>
        )}

        {hasAnswer && (
          <motion.div layout transition={m.layout} className="mt-4 rounded-2xl border border-line bg-surface p-5">
            <h2 className="text-xs font-semibold uppercase tracking-wide text-muted">Answer</h2>
            <div className="mt-2 space-y-2 leading-relaxed">
              {result.sentences.map((s, i) => (
                <motion.p key={`${result.question}-${i}-${s.text}`} {...m.rise(i * 2.5, 6)}>
                  {s.text} {s.cites.map((id) => <CitationChip key={id} c={c[id]} />)}
                </motion.p>
              ))}
            </div>
            {result.codes_only && (
              <p className="mt-3 text-xs text-muted">Taxonomy codes are shown without titles in this demo.</p>
            )}
          </motion.div>
        )}

        {result.grid.length > 0 && <ComparisonTable rows={result.grid} citations={c} />}

        <motion.ul layout transition={m.layout} className="mt-4 space-y-3">
          <AnimatePresence mode="popLayout">
            {cards.map((id, i) => (
              <ResultCard key={id} index={i} c={c[id]} result={result} />
            ))}
          </AnimatePresence>
        </motion.ul>

        {!hasAnswer && !result.follow_up && result.notes.length > 0 && !loading && (
          <p className="mt-4 text-sm">No matching provisions in the loaded bills.</p>
        )}
      </motion.div>
    </LayoutGroup>
  );
}

function ResultCard({ c, result, index }: { c: Citation; result: AskResponse; index: number }) {
  const m = useMotion();
  const labels = result.labels[c.id] ?? [];
  const readings = result.readings[c.id];
  const excerpt = c.quote.length > 280 ? c.quote.slice(0, 280).trimEnd() + "…" : c.quote;
  return (
    <motion.li layout {...m.rise(index)} transition={{ ...m.t(index * 0.04), layout: m.layout }}
      className="rounded-xl border border-line bg-surface p-4">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h3 className="font-semibold">
          {c.bill} · {c.section}
          {c.heading && <span className="font-normal text-muted"> — {c.heading}</span>}
        </h3>
        <CitationChip c={c} />
      </div>
      {labels.length > 0 && (
        <div className="mt-2 flex flex-wrap gap-1.5">
          {labels.map((l) => (
            <span
              key={l.code}
              className={`rounded-md px-2 py-0.5 text-xs font-medium ${
                l.status === "pending_review" ? "border border-dashed border-muted text-muted" : "bg-accent-soft text-accent"
              }`}
            >
              {l.code}
              {l.title ? ` ${l.title}` : ""}
              {l.status === "pending_review" ? " · pending review" : ""}
            </span>
          ))}
        </div>
      )}
      <p className="mt-2 font-serif text-[0.95rem] leading-relaxed text-muted">
        {c.context ? (
          <>
            “{c.context.before}
            <mark className="text-fg">{c.context.match}</mark>
            {c.context.after}”
          </>
        ) : (
          <>“{excerpt}”</>
        )}
      </p>
      {c.on_boundary && readings && <BoundaryBadge readings={readings} />}
    </motion.li>
  );
}

const COLUMNS: { key: keyof GridRow["cells"]; label: string }[] = [
  { key: "final_topic", label: "Final topic" },
  { key: "topics", label: "Topics" },
  { key: "legal_effect", label: "Legal-effect cues" },
  { key: "actors", label: "Actors" },
];

function ComparisonTable({ rows, citations }: { rows: GridRow[]; citations: Record<string, Citation> }) {
  const m = useMotion();
  return (
    <motion.div layout transition={m.layout} className="mt-4 overflow-x-auto rounded-2xl border border-line bg-surface">
      <table className="w-full min-w-[640px] text-left text-sm">
        <caption className="sr-only">Comparison of the named bills; every cell cites its source section</caption>
        <thead className="bg-surface-2 text-xs uppercase tracking-wide text-muted">
          <tr>
            <th scope="col" className="px-4 py-2.5 font-semibold">Bill</th>
            {COLUMNS.map((col) => (
              <th key={col.key} scope="col" className="px-4 py-2.5 font-semibold">
                {col.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <motion.tr key={r.bill_id} {...m.slide(i * 2)} className="border-t border-line align-top">
              <th scope="row" className="px-4 py-3 font-semibold">
                {r.bill}
                <span className="block text-xs font-normal text-muted">{r.title}</span>
              </th>
              {COLUMNS.map((col) => {
                const cells = r.cells[col.key];
                const cites = [...new Set(cells.map((x) => x.cite))];
                return (
                  <td key={col.key} className="px-4 py-3">
                    <span className="block">{cells.map((x) => x.value).join(", ") || "none"}</span>
                    <span className="mt-1 flex flex-wrap gap-y-1">
                      {cites.map((id) => (
                        <CitationChip key={id} c={citations[id]} />
                      ))}
                    </span>
                  </td>
                );
              })}
            </motion.tr>
          ))}
        </tbody>
      </table>
    </motion.div>
  );
}
