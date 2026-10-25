import { AnimatePresence, motion } from "motion/react";
import { useId, useState } from "react";
import { useMotion } from "../motion";
import type { Reading } from "../types";

export function ReadingCard({ r }: { r: Reading }) {
  return (
    <div className="rounded-lg border border-amber-line/50 bg-surface p-3">
      <div className="flex items-baseline justify-between gap-2">
        <span className="text-sm font-semibold">Reading {r.label}</span>
        <span className="text-[0.7rem] font-medium uppercase tracking-wide text-amber-fg">{r.note}</span>
      </div>
      <p className="mt-1.5 text-sm leading-relaxed">{r.text}</p>
      {r.anchor && (
        <p className="mt-2 border-l-2 border-amber-line pl-2 font-serif text-[0.85rem] italic text-muted">“{r.anchor}”</p>
      )}
    </div>
  );
}

/** Amber boundary badge; expanding it shows the two readings side by side. The panel's size
 * change animates through layout (transform), not height. */
export function BoundaryBadge({ readings }: { readings: Reading[] }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const m = useMotion();
  const has = readings.length > 0;
  return (
    <motion.div layout transition={m.layout} className="mt-3">
      <motion.button
        layout="position"
        transition={m.layout}
        type="button"
        aria-expanded={has ? open : undefined}
        aria-controls={has ? id : undefined}
        disabled={!has}
        onClick={() => setOpen((o) => !o)}
        className="inline-flex items-center gap-1.5 rounded-full border border-amber-line bg-amber-bg px-2.5 py-0.5 text-xs font-semibold text-amber-fg enabled:cursor-pointer disabled:opacity-80"
      >
        <svg aria-hidden="true" viewBox="0 0 16 16" className="h-3.5 w-3.5">
          <path fill="currentColor" d="M8 1.5 15 14H1zm-.75 4.5v4h1.5V6zm0 5v1.5h1.5V11z" />
        </svg>
        Boundary
        {has ? ` · ${readings.length} readings` : " · no readings yet"}
        {has && (
          <motion.svg
            aria-hidden="true"
            viewBox="0 0 16 16"
            className="h-3 w-3"
            animate={{ rotate: open ? 180 : 0 }}
            transition={m.t(0, 0.18)}
          >
            <path fill="currentColor" d="M3.5 6 8 10.5 12.5 6z" />
          </motion.svg>
        )}
      </motion.button>
      <AnimatePresence initial={false}>
        {open && has && (
          <motion.div
            id={id}
            key="readings"
            initial={{ opacity: 0, y: m.reduce ? 0 : -4 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0 }}
            transition={m.t(0.03)}
            className="mt-2 grid gap-2 sm:grid-cols-2"
          >
            {readings.map((r) => (
              <ReadingCard key={r.id} r={r} />
            ))}
          </motion.div>
        )}
      </AnimatePresence>
    </motion.div>
  );
}
