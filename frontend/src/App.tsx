import { AnimatePresence, MotionConfig, motion } from "motion/react";
import { useCallback, useEffect, useState } from "react";
import { api } from "./api";
import { AskView } from "./components/AskView";
import { ReviewView } from "./components/ReviewView";
import { useMotion } from "./motion";
import type { Meta } from "./types";

type View = "ask" | "review";
const viewFromHash = (): View => (window.location.hash === "#/review" ? "review" : "ask");

export default function App() {
  const [view, setView] = useState<View>(viewFromHash);
  const [meta, setMeta] = useState<Meta | null>(null);
  const [pending, setPending] = useState<number | null>(null);
  const [toast, setToast] = useState("");
  const m = useMotion();

  useEffect(() => {
    api.meta().then(setMeta).catch(() => setMeta(null));
    api.review().then((r) => setPending(r.items.length)).catch(() => undefined);
    const onHash = () => setView(viewFromHash());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  useEffect(() => {
    if (!toast) return;
    const t = window.setTimeout(() => setToast(""), 3200);
    return () => window.clearTimeout(t);
  }, [toast]);

  const onCount = useCallback((n: number) => setPending(n), []);

  return (
    <MotionConfig reducedMotion="user">
      <a href="#main" className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-3 focus:z-50 focus:rounded focus:bg-surface focus:px-3 focus:py-2">
        Skip to content
      </a>
      <header className="border-b border-line bg-surface/80 backdrop-blur">
        <div className="mx-auto flex max-w-5xl flex-wrap items-center justify-between gap-3 px-4 py-3">
          <div className="flex items-center gap-2">
            <span aria-hidden="true" className="grid h-8 w-8 place-items-center rounded-lg bg-accent text-sm font-bold text-accent-fg">
              N
            </span>
            <div>
              <div className="text-sm font-semibold leading-tight">AI Legislation Navigator</div>
              <div className="text-xs leading-tight text-muted">
                {meta ? meta.jurisdictions.map((j) => `${j.label}: ${j.bills} bills`).join(" · ") : "Demo"}
              </div>
            </div>
          </div>
          <nav aria-label="Views" className="flex items-center gap-1 rounded-full bg-surface-2 p-1">
            {(["ask", "review"] as const).map((v) => (
              <a
                key={v}
                href={v === "ask" ? "#/" : "#/review"}
                aria-current={view === v ? "page" : undefined}
                className={`relative rounded-full px-4 py-1.5 text-sm ${view === v ? "text-accent-fg" : "text-muted hover:text-fg"}`}
              >
                {view === v && (
                  <motion.span layoutId="view-pill" transition={m.layout} className="absolute inset-0 rounded-full bg-accent" aria-hidden="true" />
                )}
                <span className="relative">
                  {v === "ask" ? "Ask" : "Review"}
                  {v === "review" && pending ? <span className="ml-1.5 rounded-full bg-amber-bg px-1.5 text-xs text-amber-fg">{pending}</span> : null}
                </span>
              </a>
            ))}
          </nav>
          <ThemeToggle />
        </div>
      </header>

      <main id="main" className="px-4 py-8 sm:py-12">
        <AnimatePresence mode="wait">
          <motion.div key={view} {...m.rise(0, 6)}>
            {view === "ask" ? <AskView meta={meta} /> : <ReviewView meta={meta} onToast={setToast} onCount={onCount} />}
          </motion.div>
        </AnimatePresence>
      </main>

      <footer className="mx-auto max-w-5xl px-4 pb-8 text-center text-xs text-muted">
        Student prototype · labels are preliminary · readings are placeholders, not TORF
        {meta?.versions?.length ? ` · ${meta.versions.join(" · ")}` : ""}
      </footer>

      <div aria-live="polite" className="pointer-events-none fixed inset-x-0 bottom-6 z-50 flex justify-center px-4">
        <AnimatePresence>
          {toast && (
            <motion.div
              key={toast}
              role="status"
              {...m.rise(0, 12)}
              className="pointer-events-auto flex items-center gap-2 rounded-full bg-fg px-4 py-2 text-sm font-medium text-bg shadow-lg"
            >
              <svg aria-hidden="true" viewBox="0 0 16 16" className="h-4 w-4 text-ok">
                <path fill="currentColor" d="M6.2 11.3 2.9 8l-1 1 4.3 4.3L14.1 5.4l-1-1z" />
              </svg>
              {toast}
            </motion.div>
          )}
        </AnimatePresence>
      </div>
    </MotionConfig>
  );
}

function ThemeToggle() {
  const [dark, setDark] = useState(() => document.documentElement.classList.contains("dark"));
  return (
    <button
      type="button"
      aria-label={dark ? "Switch to light theme" : "Switch to dark theme"}
      aria-pressed={dark}
      onClick={() => {
        const next = !dark;
        document.documentElement.classList.toggle("dark", next);
        try {
          localStorage.setItem("theme", next ? "dark" : "light");
        } catch {
          /* storage unavailable */
        }
        setDark(next);
      }}
      className="grid h-9 w-9 place-items-center rounded-full border border-line bg-surface text-muted hover:text-fg"
    >
      {dark ? (
        <svg aria-hidden="true" viewBox="0 0 20 20" className="h-4 w-4">
          <path fill="currentColor" d="M10 4a1 1 0 0 1-1-1V1h2v2a1 1 0 0 1-1 1m0 12a1 1 0 0 1 1 1v2H9v-2a1 1 0 0 1 1-1m6-6a1 1 0 0 1 1-1h2v2h-2a1 1 0 0 1-1-1M4 10a1 1 0 0 1-1 1H1V9h2a1 1 0 0 1 1 1m10.2-4.2 1.4-1.4 1.4 1.4-1.4 1.4zM3 15.6l1.4-1.4 1.4 1.4L4.4 17zm12.6 1.4-1.4-1.4 1.4-1.4 1.4 1.4zM4.4 3 5.8 4.4 4.4 5.8 3 4.4zM10 6a4 4 0 1 1 0 8 4 4 0 0 1 0-8" />
        </svg>
      ) : (
        <svg aria-hidden="true" viewBox="0 0 20 20" className="h-4 w-4">
          <path fill="currentColor" d="M8.5 2.2A7.5 7.5 0 1 0 17.8 11.5 6 6 0 0 1 8.5 2.2" />
        </svg>
      )}
    </button>
  );
}
