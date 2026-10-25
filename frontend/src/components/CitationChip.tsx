import { AnimatePresence, motion } from "motion/react";
import { useId, useLayoutEffect, useRef, useState } from "react";
import { useMotion } from "../motion";
import type { Citation } from "../types";

const POPOVER_W = 384; // px, before clamping to the viewport

/** "CA SB 574 · Sec. 2(b)" chip. Hover or keyboard focus shows the quoted source span,
 * jurisdiction, status, and the official link (or "No official link"). Escape closes it. */
export function CitationChip({ c }: { c?: Citation }) {
  const [open, setOpen] = useState(false);
  const [alignRight, setAlignRight] = useState(false);
  const id = useId();
  const wrap = useRef<HTMLSpanElement>(null);
  const timer = useRef<number | undefined>(undefined);
  const m = useMotion();

  useLayoutEffect(() => {
    if (!open || !wrap.current) return;
    const r = wrap.current.getBoundingClientRect();
    setAlignRight(r.left + Math.min(POPOVER_W, window.innerWidth - 32) > window.innerWidth - 16);
  }, [open]);

  if (!c) return null;
  const show = () => {
    window.clearTimeout(timer.current);
    setOpen(true);
  };
  const hide = () => {
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setOpen(false), 140);
  };
  const quote = c.quote.length > 420 ? c.quote.slice(0, 420).trimEnd() + "…" : c.quote;
  const ctx = c.context;

  return (
    <span
      ref={wrap}
      className="relative inline-block align-baseline"
      onMouseEnter={show}
      onMouseLeave={hide}
      onFocus={show}
      onBlur={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) hide();
      }}
      onKeyDown={(e) => {
        if (e.key === "Escape" && open) {
          e.stopPropagation();
          setOpen(false);
          e.currentTarget.querySelector("button")?.focus();
        }
      }}
    >
      <button
        type="button"
        aria-expanded={open}
        aria-controls={id}
        onClick={() => setOpen((o) => !o)}
        className="mx-0.5 inline-flex items-center gap-1 rounded-full border border-line bg-surface-2 px-2 py-0.5 text-[0.78rem] font-medium leading-5 text-fg whitespace-nowrap hover:border-accent hover:text-accent"
      >
        <svg aria-hidden="true" viewBox="0 0 16 16" className="h-3 w-3 opacity-70">
          <path fill="currentColor" d="M3 2h7l3 3v9H3zM9.5 2.8V5.5h2.7z" />
        </svg>
        {c.chip}
      </button>
      <AnimatePresence>
        {open && (
          <motion.span
            id={id}
            role="dialog"
            aria-label={`Source: ${c.chip}`}
            initial={{ opacity: 0, y: m.reduce ? 0 : 4, scale: m.reduce ? 1 : 0.98 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: m.reduce ? 0 : 2 }}
            transition={m.t(0, 0.16)}
            style={{ width: `min(${POPOVER_W}px, calc(100vw - 2rem))` }}
            className={`absolute top-full z-40 mt-2 block rounded-xl border border-line bg-surface p-4 text-left text-sm font-normal shadow-xl shadow-black/10 ${
              alignRight ? "right-0 origin-top-right" : "left-0 origin-top-left"
            }`}
          >
            <span className="block text-xs font-semibold uppercase tracking-wide text-muted">
              {c.bill} · {c.section}
              {c.heading ? ` · ${c.heading}` : ""}
            </span>
            <span className="mt-2 block border-l-2 border-accent pl-3 font-serif text-[0.95rem] leading-relaxed text-fg">
              {ctx ? (
                <>
                  “{ctx.before}
                  <mark>{ctx.match}</mark>
                  {ctx.after}”
                </>
              ) : (
                <>“{quote}”</>
              )}
            </span>
            <span className="mt-3 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs text-muted">
              <span className="font-medium text-fg">Jurisdiction</span>
              <span>{c.jurisdiction_label}</span>
              <span className="font-medium text-fg">Status</span>
              <span>
                {c.status || "Unknown"}
                {c.status_date ? ` (${c.status_date})` : ""}
              </span>
            </span>
            <span className="mt-3 block">
              {c.deep_link ? (
                <a
                  href={c.deep_link}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 font-medium text-accent underline-offset-2 hover:underline"
                >
                  Open official text
                  <svg aria-hidden="true" viewBox="0 0 16 16" className="h-3.5 w-3.5">
                    <path fill="currentColor" d="M9 2h5v5h-1.5V4.6L7 10.1 5.9 9l5.5-5.5H9zM3 4h4v1.5H4.5v6h6V9H12v4H3z" />
                  </svg>
                  <span className="sr-only">(opens in a new tab)</span>
                </a>
              ) : (
                <span className="text-muted">No official link</span>
              )}
              {c.url_status && c.url_status !== "200" && (
                <span className="mt-1 block text-[0.7rem] text-muted">
                  Automated link check {c.url_checked ? `on ${c.url_checked}` : ""} got HTTP {c.url_status}; the page
                  opens normally in a browser.
                </span>
              )}
            </span>
          </motion.span>
        )}
      </AnimatePresence>
    </span>
  );
}
