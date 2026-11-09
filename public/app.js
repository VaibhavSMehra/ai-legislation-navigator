// Navigator UI enhancements on top of Chainlit: prototype banner, landing hero with live counts,
// starter-card hints and pointer glow, and citation markers ([1]) that open their source card.
(() => {
  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)");
  let meta = null;
  fetch("/api/meta", { credentials: "same-origin" })
    .then((r) => (r.ok ? r.json() : null))
    .then((m) => { meta = m; enhance(); })
    .catch(() => {});

  // What's loaded comes from the data (/api/meta), never a fixed list.
  function stateCount() {
    return ((meta && meta.jurisdictions) || []).filter((j) => j.code !== "US-federal").length;
  }

  function banner() {
    const states = stateCount();
    const scope = !meta ? "AI legislation." : states === 0 ? "Federal bills only."
      : `Federal bills and ${states} state${states === 1 ? "" : "s"}.`;
    const html = `<span class="ln-dot" aria-hidden="true"></span><span><b>Prototype.</b> ${scope} Labels preliminary.</span>`;
    let b = document.querySelector(".ln-banner");
    if (!b) {
      b = document.createElement("div");
      b.className = "ln-banner";
      b.setAttribute("role", "note");
      document.body.prepend(b);
      document.body.classList.add("ln-has-banner");
    }
    if (b.innerHTML !== html) b.innerHTML = html;
  }

  function countUp(el, to) {
    if (reduce.matches || !to) { el.textContent = to.toLocaleString(); return; }
    const t0 = performance.now(), dur = 1100;
    const step = (t) => {
      const k = Math.min(1, (t - t0) / dur), e = 1 - Math.pow(1 - k, 3);
      el.textContent = Math.round(to * e).toLocaleString();
      if (k < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }

  function hero() {
    const starters = document.getElementById("starters");
    if (!starters || starters.parentElement.querySelector(".ln-hero")) return;
    const h = document.createElement("section");
    h.className = "ln-hero";
    h.setAttribute("aria-labelledby", "ln-title");
    h.innerHTML = `
      <span class="ln-eyebrow ln-rise">AI Legislation Navigator</span>
      <h1 id="ln-title" class="ln-rise" style="animation-delay:.05s">Read the AI bills in Congress and the states, <em>with the receipts.</em></h1>
      <p class="ln-rise" style="animation-delay:.1s">Ask in plain language. Every sentence is cited to the exact section of the bill it comes from, with a link to the official text.</p>
      <div class="ln-stats ln-rise" style="animation-delay:.15s">
        <div class="ln-stat"><b data-n="bills">0</b><span>Bills</span></div>
        <div class="ln-stat"><b data-n="provisions">0</b><span>AI provisions</span></div>
        <div class="ln-stat"><b data-n="topics">0</b><span>Topics</span></div>
      </div>`;
    starters.parentElement.insertBefore(h, starters);
    // Chainlit keeps the chat scrolled to the bottom; on a short screen that hides the hero.
    let el = h.parentElement;
    while (el && el !== document.body) {
      if (el.scrollHeight > el.clientHeight + 4 && getComputedStyle(el).overflowY !== "visible") el.scrollTop = 0;
      el = el.parentElement;
    }
  }

  function heroCounts() {
    const h = document.querySelector(".ln-hero:not([data-counted])");
    if (!h || !meta) return;
    h.dataset.counted = "1";
    h.querySelectorAll("[data-n]").forEach((el) => countUp(el, meta.counts?.[el.dataset.n] || 0));
  }

  function starterHints() {
    const hints = Object.fromEntries((meta?.starters || []).map((s) => [s.label, s.message]));
    document.querySelectorAll("#starters button").forEach((btn) => {
      if (btn.dataset.lnHint) return;
      const label = btn.textContent.trim();
      if (hints[label]) btn.dataset.lnHint = `“${hints[label]}”`;
    });
  }

  function placeholder() {
    const input = document.getElementById("chat-input");
    const text = `Ask about AI bills in Congress${stateCount() ? " and the states" : ""}… e.g. “What’s happening with deepfakes?”`;
    if (input && input.getAttribute("placeholder") !== text) input.setAttribute("placeholder", text);
  }

  function enhance() {
    placeholder();
    banner();
    hero();
    heroCounts();
    starterHints();
  }

  // Pointer-following glow on starter cards.
  document.addEventListener("pointermove", (e) => {
    const btn = e.target.closest && e.target.closest("#starters button");
    if (!btn) return;
    const r = btn.getBoundingClientRect();
    btn.style.setProperty("--ln-x", `${e.clientX - r.left}px`);
    btn.style.setProperty("--ln-y", `${e.clientY - r.top}px`);
  });

  // Citation markers: [n](#src-n) opens source card n in the same answer.
  document.addEventListener("click", (e) => {
    const a = e.target.closest && e.target.closest('a[href^="#src-"]');
    if (!a) return;
    e.preventDefault();
    e.stopPropagation();
    const n = Number(a.getAttribute("href").slice(5));
    const scope = a.closest('[id^="step-"]') || document;
    window.dispatchEvent(new CustomEvent("ln-open-source", { detail: { n, scope } }));
  }, true);

  // Markers come from markdown links; make them read as citations for screen readers.
  function labelMarkers() {
    document.querySelectorAll('a[href^="#src-"]:not([data-ln])').forEach((a) => {
      a.dataset.ln = "1";
      a.removeAttribute("target");
      a.setAttribute("aria-label", `Source ${a.textContent.trim()}`);
    });
  }

  new MutationObserver(() => { enhance(); labelMarkers(); }).observe(document.documentElement, { childList: true, subtree: true });
  if (document.readyState !== "loading") enhance();
  else document.addEventListener("DOMContentLoaded", enhance);
})();
