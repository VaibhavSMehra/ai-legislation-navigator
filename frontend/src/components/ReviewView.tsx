import { AnimatePresence, motion } from "motion/react";
import { useEffect, useId, useState } from "react";
import { api } from "../api";
import { useMotion } from "../motion";
import type { Meta, ReviewItem } from "../types";
import { CitationChip } from "./CitationChip";
import { ReadingCard } from "./Readings";

export function ReviewView({ meta, onToast, onCount }: { meta: Meta | null; onToast: (msg: string) => void; onCount: (n: number) => void }) {
  const [items, setItems] = useState<ReviewItem[] | null>(null);
  const [error, setError] = useState("");
  const m = useMotion();

  useEffect(() => {
    api
      .review()
      .then((r) => {
        setItems(r.items);
        onCount(r.items.length);
      })
      .catch((e) => setError(String(e.message ?? e)));
  }, [onCount]);

  function done(id: string) {
    setItems((xs) => {
      const next = (xs ?? []).filter((x) => x.id !== id);
      onCount(next.length);
      return next;
    });
    onToast("Decision saved to the graph");
  }

  return (
    <section aria-labelledby="review-heading" className="mx-auto w-full max-w-4xl">
      <div className="flex items-baseline justify-between gap-3">
        <h1 id="review-heading" className="text-xl font-semibold">
          Review queue
        </h1>
        {items && <span className="text-sm text-muted">{items.length} pending</span>}
      </div>
      <p className="mt-1 text-sm text-muted">
        Pick the reading that fits the text, or mark the provision ambiguous. Give a rationale and the sections you relied
        on; the decision is written back to the knowledge graph.
      </p>
      {error && (
        <p role="alert" className="mt-4 text-sm">
          Couldn't load the queue: {error}
        </p>
      )}
      {!items && !error && (
        <div className="mt-6 space-y-3" role="status" aria-label="Loading review queue">
          <div className="skeleton h-40 w-full" />
        </div>
      )}
      <ul className="mt-6 space-y-4">
        <AnimatePresence mode="popLayout">
          {items?.map((it, i) => (
            <motion.li key={it.id} layout {...m.slide(i)} transition={{ ...m.t(i * 0.04), layout: m.layout }}>
              <ReviewCard item={it} onDone={() => done(it.id)} />
            </motion.li>
          ))}
        </AnimatePresence>
      </ul>
      {items && items.length === 0 && (
        <motion.p {...m.rise(0)} className="mt-6 rounded-xl border border-line bg-surface p-6 text-center text-sm text-muted">
          Nothing waiting for review.
        </motion.p>
      )}
      {meta?.decisions_reset_on_restart && (
        <footer className="mt-10 border-t border-line pt-4 text-center text-xs text-muted">
          Demo: review decisions reset on restart.
        </footer>
      )}
    </section>
  );
}

function ReviewCard({ item, onDone }: { item: ReviewItem; onDone: () => void }) {
  const [choice, setChoice] = useState<string>("");
  const [rationale, setRationale] = useState("");
  const [cited, setCited] = useState<string[]>([item.id]);
  const [extra, setExtra] = useState("");
  const [reviewer, setReviewer] = useState(() => {
    try {
      return localStorage.getItem("reviewer") ?? "";
    } catch {
      return "";
    }
  });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const uid = useId();

  async function save() {
    setError("");
    if (!choice) return setError("Choose reading A, reading B, or ambiguous.");
    if (!rationale.trim()) return setError("Add a rationale.");
    const all = [...new Set([...cited, ...extra.split(/[\s,]+/).filter(Boolean)])];
    if (all.length === 0) return setError("Cite at least one section.");
    setSaving(true);
    try {
      try {
        localStorage.setItem("reviewer", reviewer);
      } catch {
        /* storage unavailable */
      }
      await api.decide(item.id, { choice, rationale, cited: all, reviewer });
      onDone();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setSaving(false);
    }
  }

  return (
    <article className="rounded-2xl border border-line bg-surface p-5" aria-labelledby={`${uid}-h`}>
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 id={`${uid}-h`} className="font-semibold">
          {item.citation.bill} · {item.citation.section}
          <span className="font-normal text-muted"> — {item.heading}</span>
        </h2>
        <CitationChip c={item.citation} />
      </div>
      <p className="mt-1 text-xs text-muted">Why it's here: {item.reasons.join("; ")}</p>
      <details className="mt-3 rounded-lg bg-surface-2 p-3 text-sm">
        <summary className="cursor-pointer font-medium">Section text</summary>
        <p className="mt-2 max-h-60 overflow-auto font-serif leading-relaxed">{item.text}</p>
      </details>

      <fieldset className="mt-4">
        <legend className="text-sm font-semibold">Decision</legend>
        <div className="mt-2 grid gap-2 sm:grid-cols-2">
          {item.readings.map((r) => (
            <label
              key={r.id}
              className={`block cursor-pointer rounded-xl border-2 p-0.5 has-[input:focus-visible]:outline-2 has-[input:focus-visible]:outline-offset-2 has-[input:focus-visible]:outline-accent ${
                choice === r.label ? "border-accent" : "border-transparent"
              }`}
            >
              <input
                type="radio"
                name={`${uid}-choice`}
                value={r.label}
                checked={choice === r.label}
                onChange={() => setChoice(r.label)}
                className="sr-only"
              />
              <ReadingCard r={r} />
            </label>
          ))}
        </div>
        <label className="mt-2 inline-flex cursor-pointer items-center gap-2 text-sm">
          <input type="radio" name={`${uid}-choice`} value="ambiguous" checked={choice === "ambiguous"} onChange={() => setChoice("ambiguous")} />
          Ambiguous: both readings are supportable
        </label>
      </fieldset>

      <div className="mt-4 grid gap-3 sm:grid-cols-[2fr_1fr]">
        <div>
          <label htmlFor={`${uid}-why`} className="text-sm font-semibold">
            Rationale
          </label>
          <textarea
            id={`${uid}-why`}
            rows={3}
            value={rationale}
            onChange={(e) => setRationale(e.target.value)}
            className="mt-1 block w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm"
          />
        </div>
        <div>
          <label htmlFor={`${uid}-who`} className="text-sm font-semibold">
            Reviewer
          </label>
          <input
            id={`${uid}-who`}
            value={reviewer}
            onChange={(e) => setReviewer(e.target.value)}
            className="mt-1 block w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm"
          />
        </div>
      </div>

      <fieldset className="mt-3">
        <legend className="text-sm font-semibold">Cited sections</legend>
        <label className="mt-1 inline-flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={cited.includes(item.id)}
            onChange={(e) => setCited(e.target.checked ? [item.id] : [])}
          />
          {item.citation.chip}
        </label>
        <label htmlFor={`${uid}-extra`} className="mt-2 block text-xs text-muted">
          Other section IDs (optional, comma-separated, e.g. us-fed/119/hr/4640/sec-2)
        </label>
        <input
          id={`${uid}-extra`}
          value={extra}
          onChange={(e) => setExtra(e.target.value)}
          className="mt-1 block w-full rounded-lg border border-line bg-surface px-3 py-1.5 text-sm"
        />
      </fieldset>

      {error && (
        <p role="alert" className="mt-3 text-sm text-red-600 dark:text-red-400">
          {error}
        </p>
      )}
      <div className="mt-4 flex justify-end">
        <button
          type="button"
          onClick={save}
          disabled={saving}
          className="rounded-full bg-accent px-5 py-2 text-sm font-semibold text-accent-fg disabled:opacity-50"
        >
          {saving ? "Saving…" : "Save decision"}
        </button>
      </div>
    </article>
  );
}
