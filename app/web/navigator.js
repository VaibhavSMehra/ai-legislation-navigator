// Screens UI after the UI Mockup Handoff V3 layout: one page, a screen per address after #.
// Screens: What's Changed (the start page), Ask, Bills, Bill view, Compare, Review queue, Data. The other screens say which step brings them.
(() => {
  const SCREENS = [
    { id: "changed", label: "What's Changed" },
    { id: "ask", label: "Ask" },
    { id: "bills", label: "Bills" },
    { id: "bill", label: "Bill view" },
    { id: "compare", label: "Compare" },
    { id: "review", label: "Interpretation Notes" },  // labels only: the route, API and files keep "review"
    { id: "data", label: "Data" },
  ];
  // The reader roles; labels, order and the line under the toggle come from config/roles.yaml
  // (via /api/meta) once it loads. These ids are saved in browsers: keep them.
  let PROFILES = [
    { id: "aaa", label: "AAA staff" }, { id: "arbitrator", label: "Arbitrator" },
    { id: "lawyer", label: "Lawyer" }, { id: "aide", label: "Legal aid" },
  ];
  const ZONES = [
    ["sg", "Strongly generative"], ["mg", "Mildly generative"], ["n", "Neutral"],
    ["mr", "Mildly restrictive"], ["sr", "Strongly restrictive"],
  ];
  const PAGE = 50;
  const main = document.getElementById("main");
  const cache = {};
  const ui = { selected: new Set(load("selected", [])), lastBill: load("lastBill", "") };

  function load(k, d) { try { const v = localStorage.getItem("nav." + k); return v ? JSON.parse(v) : d; } catch { return d; } }
  function save(k, v) { try { localStorage.setItem("nav." + k, JSON.stringify(v)); } catch { /* private window */ } }
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const enc = encodeURIComponent;

  async function api(path) {
    if (cache[path]) return cache[path];
    const r = await fetch(path, { credentials: "same-origin" });
    if (r.status === 401) { location.href = "/login"; throw new Error("sign in"); }
    if (!r.ok) throw new Error(r.status === 404 ? "not found" : "server error " + r.status);
    return (cache[path] = await r.json());
  }

  function route() {
    const h = location.hash.replace(/^#\/?/, "") || "changed";
    const [id, qs] = h.split("?");
    return { id: SCREENS.some((s) => s.id === id) ? id : "changed", q: new URLSearchParams(qs || "") };
  }

  function nav(current) {
    document.getElementById("nav").innerHTML = SCREENS.map((s) => {
      const href = s.id === "bill" && ui.lastBill ? `#/bill?id=${enc(ui.lastBill)}` : `#/${s.id}`;
      return `<a href="${href}"${s.id === current ? ' aria-current="page"' : ""}>${esc(s.label)}${s.step ? '<span class="soon">soon</span>' : ""}</a>`;
    }).join("");
  }

  function profiles() {
    const sel = document.getElementById("profile"), desc = document.getElementById("profile-desc");
    const draw = () => {
      sel.innerHTML = PROFILES.map((p) => `<option value="${p.id}">${esc(p.label)}</option>`).join("");
      if (!PROFILES.some((p) => p.id === load("profile", "aaa"))) save("profile", "aaa");
      sel.value = load("profile", "aaa");
      desc.textContent = (PROFILES.find((p) => p.id === sel.value) || {}).description || "";
    };
    draw();
    sel.onchange = () => { save("profile", sel.value); draw(); render(); };
    api("/api/meta").then((m) => { if ((m.roles || []).length) { PROFILES = m.roles; draw(); } }).catch(() => {});
  }

  const reduce = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const SUN = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>';
  const MOON = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z"/></svg>';
  const DOWNLOAD = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5M12 12v6M9 15l3 3 3-3"/></svg>';

  // Dark unless the reader picks light; navigator.html applies the saved choice before first paint.
  function theme() {
    const btn = document.getElementById("theme");
    const draw = () => {
      const light = document.documentElement.dataset.theme === "light";
      btn.innerHTML = light ? MOON : SUN;
      btn.setAttribute("aria-label", light ? "Switch to dark theme" : "Switch to light theme");
    };
    btn.onclick = () => {
      const light = document.documentElement.dataset.theme !== "light";
      if (light) document.documentElement.dataset.theme = "light"; else delete document.documentElement.dataset.theme;
      save("theme", light ? "light" : "dark"); draw();
    };
    draw();
  }

  // Numbers marked data-count="N" count up from 0 (at once under reduced motion).
  function countUp(root) {
    (root || main).querySelectorAll("[data-count]").forEach((el) => {
      const to = +el.dataset.count;
      el.removeAttribute("data-count");
      if (reduce() || !to) { el.textContent = to.toLocaleString(); return; }
      const t0 = performance.now();
      const step = (t) => {
        const k = Math.min(1, (t - t0) / 1000);
        el.textContent = Math.round(to * (1 - Math.pow(1 - k, 3))).toLocaleString();
        if (k < 1) requestAnimationFrame(step);
      };
      requestAnimationFrame(step);
    });
  }
  const counter = (n) => `<span data-count="${+n || 0}">0</span>`;

  // Bars, months and the donut start empty and grow to size two frames later (CSS transitions).
  function grow(root) {
    const r = root || main;
    requestAnimationFrame(() => requestAnimationFrame(() => {
      r.querySelectorAll("[data-w]").forEach((el) => { el.style.width = el.dataset.w; });
      r.querySelectorAll("[data-h]").forEach((el) => { el.style.height = el.dataset.h; });
      r.querySelectorAll("[data-dash]").forEach((el) => { el.setAttribute("stroke-dasharray", el.dataset.dash); });
    }));
  }

  const loadingBox = (text) => `<div class="card loading" role="status"><span class="spin" aria-hidden="true"></span><span class="shimmer">${esc(text)}</span></div>`;

  // Pointer-following glow on the starter cards.
  document.addEventListener("pointermove", (e) => {
    const b = e.target.closest && e.target.closest(".starter");
    if (!b) return;
    const r = b.getBoundingClientRect();
    b.style.setProperty("--x", `${e.clientX - r.left}px`);
    b.style.setProperty("--y", `${e.clientY - r.top}px`);
  });

  const statusPill = (s) => `<span class="pill st-${esc(s.toLowerCase())}">${esc(s)}</span>`;
  const codeChip = (c, titles) => `<span class="code" title="${esc((titles || {})[c] || "")}">${esc(c)}</span>`;

  // Editable wording from config/ui_text.yaml (served by /api/meta); render() loads it before any screen.
  const uiText = (k) => ((cache["/api/meta"] || {}).ui_text || {})[k] || "";
  let tipN = 0;
  // A small (i) button whose tooltip shows on hover or keyboard focus; screen readers read it as the button's description.
  function infoTip(text, label) {
    if (!text) return "";
    const id = `tip${++tipN}`;
    return `<span class="info"><button type="button" class="info-btn" aria-label="${esc(label)}" aria-describedby="${id}">i</button><span role="tooltip" id="${id}" class="info-tip">${esc(text)}</span></span>`;
  }
  const stanceTip = () => infoTip(uiText("stance_scale_help"), "What the stance colors mean");

  async function render() {
    const r = route();
    nav(r.id);
    try { await api("/api/meta"); } catch { /* wording falls back to none; the screens still work */ }
    const screen = { bills: billsScreen, bill: billScreen, ask: askScreen, compare: compareScreen, review: reviewScreen, changed: changedScreen, data: dataScreen }[r.id] || soonScreen;
    try {
      await screen(r.q, SCREENS.find((s) => s.id === r.id));
    } catch (e) {
      main.innerHTML = `<div class="card empty">Couldn't load this screen: ${esc(e.message)}.</div>`;
    }
  }

  function soonScreen(_q, s) {
    main.innerHTML = `<h1>${esc(s.label)}</h1>
      <div class="card soonbox"><p>This screen comes in step ${s.step} of the screens plan.</p>
      <p class="muted">Until then, use <a href="/">the chat</a> for questions, comparisons and reviews.</p></div>`;
  }

  // Bills ---------------------------------------------------------------------------------------
  const filt = load("billFilters", { q: "", status: "", jur: "", code: "" });
  let shown = PAGE;

  async function billsScreen() {
    main.innerHTML = loadingBox("Loading bills…");
    const d = await api("/api/bills");
    const opt = (v, label, cur) => `<option value="${esc(v)}"${v === cur ? " selected" : ""}>${esc(label)}</option>`;
    main.innerHTML = `
      <div><h1>Bills</h1>
        <p class="muted" style="margin:4px 0 0">Every bill with AI provisions in the data set. Search, filter, open a bill, or tick bills to compare.</p></div>
      <div class="card pad filters" role="search">
        <div class="field wide"><label for="fq">Search bill, title, summary or code</label><input id="fq" type="search" value="${esc(filt.q)}" placeholder="e.g. arbitration, SB 574, H05"></div>
        <div class="field"><label for="fs">Status</label><select id="fs">${opt("", "All statuses", filt.status)}${d.statuses.map((s) => opt(s, s, filt.status)).join("")}</select></div>
        <div class="field"><label for="fj">Jurisdiction</label><select id="fj">${opt("", "All jurisdictions", filt.jur)}${d.jurisdictions.map((j) => opt(j.code, j.label, filt.jur)).join("")}</select></div>
        <div class="field"><label for="fc">AAA code</label><select id="fc">${opt("", "All codes", filt.code)}${Object.entries(d.codes).map(([c, t]) => opt(c, t ? `${c} · ${t}` : c, filt.code)).join("")}</select></div>
        <a class="btn" id="cmp" href="#/compare">Compare selected (<span id="nsel">0</span>)</a>
      </div>
      <p class="muted small" id="count" style="margin:0"></p>
      <div class="card tablewrap"><table style="min-width:900px">
        <thead><tr><th scope="col">Compare</th><th scope="col">Bill</th><th scope="col">Jurisdiction</th><th scope="col">Status</th>
          <th scope="col">AAA codes</th><th scope="col">AI sections</th><th scope="col">Flagged</th></tr></thead>
        <tbody id="rows"></tbody></table><div id="none"></div></div>
      <div id="more"></div>
      <p class="notice">Legal information, not legal advice. Status is read from each bill's latest official action.</p>`;
    const draw = () => {
      const q = filt.q.trim().toLowerCase();
      const hits = d.bills.filter((b) => (!filt.status || b.status === filt.status) && (!filt.jur || b.jurisdiction === filt.jur)
        && (!filt.code || b.codes.includes(filt.code))
        && (!q || [b.name, b.title, b.pitch, b.codes.join(" "), b.jurisdiction_label].join(" ").toLowerCase().includes(q)));
      document.getElementById("rows").innerHTML = hits.slice(0, shown).map((b) => `<tr>
        <td><input class="check" type="checkbox" data-id="${esc(b.id)}" aria-label="Compare ${esc(b.name)}"${ui.selected.has(b.id) ? " checked" : ""}></td>
        <td><a class="name" href="#/bill?id=${enc(b.id)}">${esc(b.name)}</a><div class="title">${esc(b.title)}</div>${b.pitch ? `<div class="pitch">${esc(b.pitch)}</div>` : ""}</td>
        <td>${esc(b.jurisdiction_label)}<div class="muted small">${esc(b.session)}</div></td>
        <td>${statusPill(b.status)}<div class="muted small nowrap">${esc(b.latest_date)}</div></td>
        <td>${b.codes.map((c) => codeChip(c, d.codes)).join("") || '<span class="muted small">none yet</span>'}</td>
        <td>${b.sections}</td>
        <td>${b.flagged ? `<span class="flagcount">${b.flagged}</span>` : '<span class="muted">0</span>'}</td></tr>`).join("");
      document.getElementById("none").innerHTML = hits.length ? "" : '<p class="empty">No bills match.</p>';
      document.getElementById("count").textContent = `Showing ${Math.min(shown, hits.length)} of ${hits.length} matching bills (${d.bills.length} in the data set).`;
      document.getElementById("more").innerHTML = hits.length > shown ? `<button class="ghost" id="morebtn">Show ${PAGE} more</button>` : "";
      const mb = document.getElementById("morebtn");
      if (mb) mb.onclick = () => { shown += PAGE; draw(); };
      selCount();
    };
    const selCount = () => {
      document.getElementById("nsel").textContent = ui.selected.size;
      const c = document.getElementById("cmp");
      c.href = `#/compare?ids=${[...ui.selected].map(enc).join(",")}`;
      c.setAttribute("aria-disabled", ui.selected.size < 2 ? "true" : "false");
    };
    const on = (id, key) => { document.getElementById(id).addEventListener(id === "fq" ? "input" : "change", (e) => {
      filt[key] = e.target.value; shown = PAGE; save("billFilters", filt); draw(); }); };
    on("fq", "q"); on("fs", "status"); on("fj", "jur"); on("fc", "code");
    document.getElementById("rows").addEventListener("change", (e) => {
      const id = e.target.dataset.id;
      if (!id) return;
      e.target.checked ? ui.selected.add(id) : ui.selected.delete(id);
      save("selected", [...ui.selected]);
      selCount();
    });
    draw();
  }

  // Bill view -----------------------------------------------------------------------------------
  async function billScreen(q) {
    const id = q.get("id") || ui.lastBill;
    if (!id) {
      main.innerHTML = `<h1>Bill view</h1><div class="card empty">No bill chosen. <a href="#/bills">Choose one from Bills.</a></div>`;
      return;
    }
    main.innerHTML = loadingBox("Loading the bill…");
    let b;
    try { b = await api(`/api/bill/${id.split("/").map(enc).join("/")}`); } catch (e) {
      main.innerHTML = `<h1>Bill view</h1><div class="card empty">No bill found. <a href="#/bills">Choose one from Bills.</a></div>`;
      return;
    }
    ui.lastBill = id; save("lastBill", id); nav("bill");
    const all = (await api("/api/bills")).bills;
    const sel = Math.max(0, b.provisions.findIndex((p) => p.id === q.get("p")));
    const official = b.official_url || b.official_text_url || b.source_url;
    main.innerHTML = `
      <div class="billhead"><div>
          <div class="meta">${esc(b.jurisdiction_label)} · ${statusPill(b.status)} · session ${esc(b.session)}</div>
          <h1 style="margin-top:4px">${esc(b.name)}: ${esc(b.title)}</h1>
          <div class="meta">${official ? `<a href="${esc(official)}" target="_blank" rel="noopener">Official text</a>` : "No official link"}${b.url_checked ? ` · link checked ${esc(b.url_checked)}` : ""}
            · <a href="#/ask?q=${enc("Tell me about " + b.name)}">Ask about it</a>
            · <button class="ghost xs" id="follow" aria-pressed="${watch().has(id)}">${watch().has(id) ? "Following" : "Follow"}</button></div>
        </div>
        <div class="field" style="flex-direction:row;align-items:center;gap:8px"><label for="pick">Bill</label>
          <select id="pick" style="max-width:320px">${all.map((o) => `<option value="${esc(o.id)}"${o.id === id ? " selected" : ""}>${esc(o.name)}</option>`).join("")}</select></div>
      </div>
      ${b.pitch ? `<p class="pitchline">${esc(b.pitch)}</p>` : ""}
      <ol class="card timeline" aria-label="Status"><li><span class="muted">Latest action</span> ${esc(b.latest_action || "not recorded")}${b.latest_action_date ? ` <span class="muted">· ${esc(b.latest_action_date)}</span>` : ""}</li>
        <li><span class="muted">AAA codes</span> ${b.codes.map((c) => codeChip(c, b.code_titles)).join("") || "none yet"}</li></ol>
      <div class="row">
        <section class="card pad grow" aria-label="AI provisions">
          <div style="display:flex;justify-content:space-between;flex-wrap:wrap;gap:8px;margin-bottom:6px">
            <h2>${b.tonal ? "AI provisions, shaded by tonal zone" : "AI provisions"}</h2>
            <span class="muted small">${b.provisions.length} section${b.provisions.length === 1 ? "" : "s"}${b.tonal ? " · preliminary constants" : ""}</span></div>
          <p class="muted small" style="margin:0 0 12px">Select a provision to inspect it.${b.tonal ? " The zone is TORF's reading of its tone and sentence structure, not a verdict on the bill." : ""}</p>
          <div id="provs">${b.provisions.map((p, i) => `<button class="prov z-${esc(p.zone_key)}" data-i="${i}" aria-pressed="${i === sel}">
              <span class="pcite">${esc(p.section)}</span>${p.heading ? `<span class="head">${esc(p.heading)}</span>` : ""}${b.tonal ? `<span class="zonetag">${esc(p.zone || "Not scored")}</span>` : ""}${p.flags.length ? '<span class="flagtag">Flagged reading</span>' : ""}
              <span class="snip">${esc(p.text.slice(0, 220))}${p.text.length > 220 ? "…" : ""}</span></button>`).join("") || '<p class="empty">No AI sections recorded for this bill.</p>'}</div>
          ${b.tonal ? `<div class="legend"><span class="legend-title">Stance toward AI ${stanceTip()}</span>${ZONES.map(([k, n]) => `<span><span class="sw z-${k}"></span>${n}</span>`).join("")}<span><span class="sw z-"></span>Not scored</span></div>` : ""}
        </section>
        <aside class="card pad side sticky" aria-label="Provision inspector" id="insp"></aside>
      </div>
      <p class="notice">Legal information, not legal advice. ${b.tonal ? "Tonal zones measure tone and sentence structure; they do not say a bill is biased or what the legislature intended." : ""}</p>`;
    document.getElementById("pick").onchange = (e) => { location.hash = `#/bill?id=${enc(e.target.value)}`; };
    document.getElementById("follow").onclick = (e) => {
      const w = watch();
      w.has(id) ? w.delete(id) : w.add(id);
      save("watch", [...w]);
      e.target.textContent = w.has(id) ? "Following" : "Follow";
      e.target.setAttribute("aria-pressed", String(w.has(id)));
    };
    const inspect = (i) => {
      const p = b.provisions[i];
      if (!p) { document.getElementById("insp").innerHTML = '<p class="muted">No provision to inspect.</p>'; return; }
      document.querySelectorAll("#provs .prov").forEach((el) => el.setAttribute("aria-pressed", String(+el.dataset.i === i)));
      const strip = p.sentences.length ? `<div class="strip" aria-hidden="true">${p.sentences.map((s) => `<span class="z-${esc(s.zone_key)}" title="${esc(s.zone || "Not scored")}" style="flex:${Math.max(1, s.chars)}"></span>`).join("")}</div>` : "";
      document.getElementById("insp").innerHTML = `
        <h2>Provision inspector · ${esc(p.section)}</h2>
        <dl>
          ${b.tonal ? `<dt>Tonal zone</dt><dd>${esc(p.zone || "Not scored")}${p.ti != null ? ` <span class="muted">· inference ${Number(p.ti).toFixed(2)}, preliminary</span>` : ""}${strip}</dd>` : ""}
          ${p.heading ? `<dt>Heading</dt><dd>${esc(p.heading)}</dd>` : ""}
          <dt>AAA codes</dt><dd>${p.topics.map((t) => `<div>${codeChip(t.code)} ${esc(t.title)}${t.status && t.status !== "accepted" ? ` <span class="muted small">(${esc(t.status.replace(/_/g, " "))})</span>` : ""}</div>`).join("") || "none"}</dd>
          ${p.on_boundary ? "<dt>Note</dt><dd>On the boundary of the taxonomy: a reviewer may relabel it.</dd>" : ""}
        </dl>
        ${p.flags.map((f) => `<div class="flagbox"><div style="font-weight:600">${esc(f.label)}</div>
          ${f.sentence ? `<div class="small" style="margin-top:4px;font-family:var(--serif)">“${esc(f.sentence)}”</div>` : ""}
          <div class="muted small" style="margin-top:4px">Readings to weigh. None is selected; a person decides.</div>
          ${f.readings.map((r) => `<div class="reading"><strong>Reading ${esc(r.id)}</strong> ${esc(r.text)}${r.zone ? ` <span class="muted small">· ${esc(r.zone)}</span>` : ""}</div>`).join("")}
          <a href="#/review?case=${enc(f.review_id)}" style="display:inline-block;margin-top:8px;font-weight:600">Open in Interpretation Notes</a></div>`).join("")}
        <dt style="margin-top:16px">Text</dt><div class="fulltext">${esc(p.text)}</div>`;
    };
    document.getElementById("provs").addEventListener("click", (e) => {
      const btn = e.target.closest(".prov");
      if (btn) inspect(+btn.dataset.i);
    });
    inspect(sel);
  }

  // Ask ----------------------------------------------------------------------------------------
  // The reader picked under "Viewing as" -> the answer profile the back end knows.
  const ANSWER_PROFILE = { aaa: "gr", lawyer: "legal", arbitrator: "legal", aide: "legal" };
  const conv = { turns: [], scope: "any", jur: "", code: "", busy: false };

  async function post(path, body) {
    const r = await fetch(path, { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    if (r.status === 401) { location.href = "/login"; throw new Error("sign in"); }
    if (!r.ok) {
      let msg = "server error " + r.status;
      try { const j = await r.json(); if (typeof j.detail === "string") msg = j.detail; } catch { /* not JSON */ }
      throw new Error(msg);
    }
    return r.json();
  }

  function withFilters(q, idx) {
    // Filters ride along in the question's own words, so the router reads them the same way.
    let out = q;
    const j = idx.jurisdictions.find((x) => x.code === conv.jur);
    if (j && !out.toLowerCase().includes(j.label.toLowerCase())) out += ` in ${j.label}`;
    if (conv.code && !new RegExp(`\\b${conv.code}\\b`, "i").test(out)) out += ` (${conv.code})`;
    return out;
  }

  async function askScreen(q) {
    const idx = await api("/api/bills");
    const meta = await api("/api/meta");
    const opt = (v, label, cur) => `<option value="${esc(v)}"${v === cur ? " selected" : ""}>${esc(label)}</option>`;
    const reader = PROFILES.find((p) => p.id === load("profile", "aaa")) || PROFILES[0];
    main.innerHTML = `
      <div class="row">
        <aside class="card pad side" style="flex-basis:280px;min-width:240px" aria-label="Filters">
          <h2>Filters</h2>
          <div class="field" style="margin-top:12px"><label for="aj">Jurisdiction</label><select id="aj">${opt("", "Any jurisdiction", conv.jur)}${idx.jurisdictions.map((j) => opt(j.code, j.label, conv.jur)).join("")}</select></div>
          <div class="field" style="margin-top:12px"><label for="ac">AAA code</label><select id="ac">${opt("", "Any code", conv.code)}${Object.entries(idx.codes).map(([c, t]) => opt(c, t ? `${c} · ${t}` : c, conv.code)).join("")}</select></div>
          <fieldset class="seg" style="margin-top:14px"><legend>Status</legend>
            ${[["any", "Enacted and pending"], ["enacted", "Enacted only"]].map(([v, l]) => `<button class="${conv.scope === v ? "btn" : "ghost"}" data-scope="${v}" aria-pressed="${conv.scope === v}">${l}</button>`).join("")}</fieldset>
          <p class="muted small" style="margin:14px 0 0">Ranked for ${esc(reader.label)} (change it under Viewing as). Filters are added to the question.</p>
          ${conv.turns.length ? '<button class="ghost" id="newconv" style="margin-top:14px">New conversation</button>' : ""}
        </aside>
        <section class="grow" style="display:flex;flex-direction:column;gap:18px">
          <div class="askhero"><h1>Ask the bills, <em>get the receipts.</em></h1>
            <p>Ask in plain language. Every sentence is cited to the exact section of the bill it comes from, with a link to the official text.</p></div>
          <form class="card pad" id="askform" style="display:flex;flex-direction:column;gap:10px">
            <label for="aq" style="font-weight:600">Ask a question in plain language${conv.turns.length ? " (follow-ups can refer to the answers below)" : ""}</label>
            <div style="display:flex;gap:10px;flex-wrap:wrap">
              <input id="aq" type="text" maxlength="500" style="flex:1 1 380px;font-size:16px" placeholder="e.g. Which AI-in-arbitration measures could affect AAA's AI Arbitrator?" value="${esc(q.get("q") || "")}">
              <button class="btn" type="submit" id="askbtn">Ask</button></div>
            ${conv.turns.length ? "" : `<div class="starters">${(meta.starters || []).map((s) => `<button type="button" class="starter" data-s="${esc(s.message)}">
              ${s.icon ? `<img src="/public/icons/${esc(s.icon)}.svg" alt="">` : ""}<span>${esc(s.label)}</span><span class="hint">“${esc(s.message)}”</span></button>`).join("")}</div>`}
          </form>
          <div id="turns" style="display:flex;flex-direction:column;gap:14px"></div>
          <p class="notice">Legal information, not legal advice. Every answer states what the text says and whom it binds; it does not tell you what to do.</p>
        </section>
      </div>`;
    const form = document.getElementById("askform"), input = document.getElementById("aq");
    document.getElementById("aj").onchange = (e) => { conv.jur = e.target.value; };
    document.getElementById("ac").onchange = (e) => { conv.code = e.target.value; };
    main.querySelectorAll("[data-scope]").forEach((b) => { b.onclick = () => { conv.scope = b.dataset.scope; askScreen(new URLSearchParams()); }; });
    const nc = document.getElementById("newconv");
    if (nc) nc.onclick = () => { conv.turns = []; askScreen(new URLSearchParams()); };
    main.querySelectorAll("[data-s]").forEach((b) => { b.onclick = () => { input.value = b.dataset.s; form.requestSubmit(); }; });
    form.onsubmit = async (e) => {
      e.preventDefault();
      const text = input.value.trim();
      if (!text || conv.busy) return;
      conv.busy = true;
      const btn = document.getElementById("askbtn");
      btn.textContent = "Reading the bills…"; btn.setAttribute("aria-disabled", "true");
      const asked = withFilters(text, idx);
      const pending = { question: asked, loading: true };
      conv.turns.push(pending); drawTurns(idx);
      const t0 = Date.now();
      const tick = setInterval(() => {
        const n = Math.floor((Date.now() - t0) / 1000), el = document.getElementById("asksecs");
        if (!el) return;
        if (n >= 2) el.textContent = `${n} s`;
        if (n >= 5) document.getElementById("askslow").hidden = false;
      }, 1000);
      try {
        const r = await post("/api/ask", { question: asked, profile: ANSWER_PROFILE[load("profile", "aaa")] || "legal", role: load("profile", "aaa"),
          overrides: { status: conv.scope }, history: conv.turns.filter((t) => t.r).slice(-3).map((t) => t.r.turn) });
        Object.assign(pending, { loading: false, r });
      } catch (err) {
        Object.assign(pending, { loading: false, error: err.message });
      }
      clearInterval(tick);
      conv.busy = false;
      if (route().id === "ask") askScreen(new URLSearchParams());
    };
    drawTurns(idx);
    if (q.get("q") && !conv.turns.length) form.requestSubmit();
  }

  function drawTurns(idx) {
    const el = document.getElementById("turns");
    if (!el) return;
    const n = conv.turns.length;
    el.innerHTML = conv.turns.map((t, i) => i === n - 1 ? answerCard(t, idx, i)
      : `<details class="card pad earlier"><summary><span class="muted small">Earlier question</span> ${esc(t.question)}</summary>${t.r ? answerBody(t.r, idx, i) : ""}</details>`).reverse().join("");
    el.querySelectorAll("[data-cite]").forEach((a) => { a.onclick = (e) => { e.preventDefault(); showCite(a); }; });
    el.querySelectorAll("[data-copy]").forEach((b) => { b.onclick = () => copyAnswer(conv.turns[+b.dataset.copy].r, b); });
    el.querySelectorAll("[data-report]").forEach((b) => { b.onclick = () => downloadReport(conv.turns[+b.dataset.report].r, b); });
    countUp(el); grow(el);
    el.querySelectorAll("[data-export]").forEach((b) => { b.onclick = () => exportAnswer(conv.turns[+b.dataset.export].r); });
    el.querySelectorAll("[data-choice]").forEach((b) => { b.onclick = () => {
      document.getElementById("aq").value = b.dataset.choice; document.getElementById("askform").requestSubmit(); }; });
  }

  function answerCard(t, idx, i) {
    if (t.loading) return `<article class="card loading" role="status" style="flex-direction:column;align-items:stretch;gap:10px">
        <div class="muted small">${esc(t.question)}</div>
        <div style="display:flex;align-items:center;gap:12px"><span class="spin" aria-hidden="true"></span><span class="shimmer">Reading the bills and checking every citation…</span><span class="secs" id="asksecs"></span></div>
        <div class="muted small" id="askslow" hidden>The local model is writing; a first answer can take a minute.</div></article>`;
    if (t.error) return `<article class="card pad"><div class="muted small">${esc(t.question)}</div><p class="empty">Couldn't answer: ${esc(t.error)}.</p></article>`;
    return `<article class="card pad answer">${answerBody(t.r, idx, i)}</article>`;
  }

  function citeNumbers(r) {
    const order = [...new Set(r.sentences.flatMap((s) => s.cites))];
    return Object.fromEntries(order.map((c, k) => [c, k + 1]));
  }

  function answerBody(r, idx, i) {
    const num = citeNumbers(r);
    const C = r.citations;
    const rows = Object.fromEntries(idx.bills.map((b) => [b.id, b]));
    const chip = (c) => C[c] ? `<a href="#" class="cite" data-cite="${esc(c)}" data-turn="${i}" title="${esc(C[c].chip)}">[${num[c] || "•"}]</a>` : "";
    // Bills in the order the answer first cites them, each with its cited sections.
    const byBill = {};
    for (const c of [...Object.keys(num), ...Object.keys(C)]) {
      const v = C[c];
      if (!v || !v.bill_id) continue;
      (byBill[v.bill_id] = byBill[v.bill_id] || new Set()).add(c);
    }
    const bills = Object.entries(byBill);
    const flagged = Object.entries(r.readings || {}).filter(([, rs]) => rs.length > 1);
    const rt = r.route || {};
    const scope = ((r.defaults && r.defaults.jurisdictions) || []).join(", ");
    return `
      <div style="display:flex;justify-content:space-between;flex-wrap:wrap;gap:8px">
        <h2 class="serifh">Cited answer</h2>
        <span class="muted small">${esc(rt.status === "enacted" ? "Enacted only" : "Enacted and pending")} · ${r.summary ? `${r.summary.bills} bill(s), ${r.summary.provisions} section(s)` : "no sections cited"}</span></div>
      <p class="muted small" style="margin:4px 0 10px">${esc(r.question)}</p>
      ${r.follow_up ? `<div class="router"><span class="code">Request router</span> <strong>${esc(r.follow_up)}</strong>
         ${r.choices && r.choices.length ? `<div style="display:flex;flex-wrap:wrap;gap:8px;margin-top:8px">${r.choices.slice(0, 8).map((c) => `<button class="ghost" data-choice="${esc(c.label)}">${esc(c.label)}</button>`).join("")}</div>` : ""}</div>` : ""}
      ${r.sentences.length ? `<div class="prose">${r.sentences.map((s) => `<p>${esc(s.text)} ${s.cites.map(chip).join("")}</p>`).join("")}</div>` : ""}
      ${(r.findings || []).map((f) => `<div class="finding">${esc(f)}</div>`).join("")}
      ${r.places ? placesTable(r.places) : ""}
      ${r.landscape ? landscapeCard(r.landscape) : ""}
      ${bills.length ? `<h3 class="sub">Bills in this answer${bills.length > 12 ? ` (first 12 of ${bills.length})` : ""}</h3>${bills.slice(0, 12).map(([bid, cs], k) => {
        const b = rows[bid] || {};
        const first = C[[...cs][0]];
        return `<div class="billcard">
          <div style="display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap"><a href="#/bill?id=${enc(bid)}" style="font-weight:600">${k + 1}. ${esc(first.bill)}</a>${b.status ? statusPill(b.status) : ""}</div>
          ${b.pitch ? `<p class="pitch" style="margin:6px 0 4px">${esc(b.pitch)}</p>` : ""}
          <ul class="claims">${[...cs].slice(0, 4).map((c) => `<li><span class="muted small">${esc(C[c].section)}</span> ${esc((C[c].quote || "").slice(0, 200))}${(C[c].quote || "").length > 200 ? "…" : ""} ${chip(c)}</li>`).join("")}</ul>
          <div class="small muted">${(b.codes || []).slice(0, 6).map((c) => codeChip(c, idx.codes)).join("")}${first.url_checked ? ` · link checked ${esc(first.url_checked)}` : ""}${first.official_url ? ` · <a href="${esc(first.official_url)}" target="_blank" rel="noopener">official text</a>` : ""}</div></div>`;
      }).join("")}` : ""}
      ${flagged.map(([pid, rs]) => `<div class="flagbox"><div style="font-weight:600">Flagged reading in ${esc((C[pid] || {}).chip || pid)}</div>
        <div class="muted small">Readings to weigh. None is selected; a person decides.</div>
        ${rs.map((x) => `<div class="reading"><strong>Reading ${esc(x.label || x.id)}</strong> ${esc(x.text || "")}</div>`).join("")}
        <a href="#/review?case=${enc(pid)}" style="display:inline-block;margin-top:8px;font-weight:600">Open in Interpretation Notes</a></div>`).join("")}
      ${(r.notes || []).length ? `<ul class="notes">${r.notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul>` : ""}
      <div class="actions" style="display:flex;gap:10px;flex-wrap:wrap;margin-top:14px;align-items:flex-start">
        <details class="how"><summary class="ghost">How we got this</summary><ol>
          <li><strong>Request router:</strong> read as a ${esc(rt.type || "lookup")}${rt.subject_shown ? ` about “${esc(rt.subject_shown)}”` : ""}${(rt.codes || []).length ? `, codes ${esc(rt.codes.join(", "))}` : ""}; searched ${esc(scope || "everything loaded")}.</li>
          <li><strong>Graph query:</strong> the same question always reads the same records from the knowledge graph.</li>
          <li><strong>Synthesis:</strong> ${r.narration === "provider" ? "the local model wrote the sentences from numbered facts" : "sentences built from fixed templates"}.</li>
          <li><strong>Verifier:</strong> ${r.sentences.length} sentence(s) kept, each tied to its source text${r.rejected && r.rejected.length ? `; ${r.rejected.length} dropped for failing a check` : ""}.</li></ol></details>
        ${r.report_key && (bills.length || r.sentences.length) ? `<button class="btn" data-report="${i}" title="This answer as a Word document, with every cited section quoted">${DOWNLOAD} Download report</button>` : ""}
        <button class="ghost" data-copy="${i}">Copy with citations</button>
        <button class="ghost" data-export="${i}">Export to matter file</button></div>
      <div class="citepanel" id="cp-${i}" hidden></div>`;
  }

  // The same Word file the chat's "Download report" builds (app/report.py), for this answer.
  async function downloadReport(r, btn) {
    const label = btn.innerHTML;
    btn.setAttribute("aria-disabled", "true");
    btn.innerHTML = '<span class="spin" aria-hidden="true" style="width:14px;height:14px;border-color:currentColor;border-top-color:transparent"></span> Building the report…';
    try {
      const res = await fetch(`/api/report/${enc(r.report_key)}`, { credentials: "same-origin" });
      if (!res.ok) {
        let msg = "server error " + res.status;
        try { const j = await res.json(); if (typeof j.detail === "string") msg = j.detail; } catch { /* not JSON */ }
        throw new Error(msg);
      }
      const name = ((res.headers.get("Content-Disposition") || "").match(/filename="([^"]+)"/) || [])[1] || "navigator-report.docx";
      const a = document.createElement("a");
      a.href = URL.createObjectURL(await res.blob()); a.download = name; a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 4000);
      btn.textContent = "Report downloaded";
    } catch (e) {
      btn.textContent = e.message;
    }
    setTimeout(() => { btn.innerHTML = label; btn.removeAttribute("aria-disabled"); }, 2600);
  }

  // Landscape card: the chat's chart card (public/elements/Landscape.jsx) without React.
  const EFFECT_NOTE = "Each AI section is counted once, in one of the three groups. These are sections, not bills: one bill can have sections in more than one group, so the counts don't add up to the bill count.";
  const SLICES = [
    { key: "restrictive", label: "Restrictive only", color: "hsl(38 92% 62%)", note: "prohibit, require, set conditions" },
    { key: "both", label: "Both", color: "hsl(280 45% 68%)", note: "restrict and enable" },
    { key: "enabling", label: "Enabling only", color: "hsl(195 70% 62%)", note: "create rights or powers" },
  ];

  function bars(rows, code) {
    const max = Math.max(1, ...rows.map((r) => r.count));
    return rows.map((r, i) => `<div class="bar"><span class="bar-label"><span>${esc(r.label)}</span>${code && r.code && r.code !== r.label ? `<span class="code">${esc(r.code)}</span>` : ""}</span>
      <span class="bar-n">${r.count}</span><div class="track" role="presentation"><div class="fill" data-w="${(100 * r.count) / max}%" style="transition-delay:${0.1 + i * 0.07}s"></div></div></div>`).join("");
  }

  function donut(e) {
    const total = Math.max(1, SLICES.reduce((n, s) => n + (e[s.key] || 0), 0));
    const R = 42, C = 2 * Math.PI * R, pct = Math.round((100 * ((e.restrictive || 0) + (e.both || 0))) / total);
    let at = 0;
    const segs = SLICES.map((s, i) => {
      const len = (C * (e[s.key] || 0)) / total, rot = -90 + (360 * at) / total;
      at += e[s.key] || 0;
      return `<circle class="seg" cx="58" cy="58" r="${R}" fill="none" stroke="${s.color}" stroke-width="12" stroke-linecap="round"
        stroke-dasharray="0 ${C}" data-dash="${Math.max(0, len - 3)} ${C}" transform="rotate(${rot} 58 58)" style="transition-delay:${i * 0.2}s"/>`;
    }).join("");
    return `<div class="donut"><svg width="116" height="116" viewBox="0 0 116 116" role="img" aria-label="${esc(SLICES.map((s) => `${e[s.key] || 0} ${s.label.toLowerCase()}`).join(", "))} sections">
        <circle cx="58" cy="58" r="${R}" fill="none" stroke="var(--line)" stroke-width="12"/>${segs}
        <text x="58" y="56" text-anchor="middle" fill="currentColor" style="font:500 22px Fraunces, Georgia, serif">${pct}%</text>
        <text x="58" y="74" text-anchor="middle" fill="var(--muted)" style="font:500 9px Inter, sans-serif;letter-spacing:.12em">RESTRICT</text></svg>
      <div class="lnd-legend">${SLICES.map((s) => `<span><i style="background:${s.color}"></i>${s.label} · ${e[s.key] || 0}<br><span class="muted" style="font-size:12px">${s.note}</span></span>`).join("")}</div></div>`;
  }

  function months(rows) {
    if (!rows.length) return '<p class="muted small">No dates recorded.</p>';
    const max = Math.max(1, ...rows.map((r) => r.count));
    return `<div class="months" role="img" aria-label="${esc(rows.map((r) => `${r.label}: ${r.count}`).join(", "))}">${rows.map((r, i) =>
      `<div class="month" title="${esc(r.label)}: ${r.count} bill${r.count === 1 ? "" : "s"}" data-h="${Math.max(6, (100 * r.count) / max)}%" style="transition-delay:${i * 0.04}s"></div>`).join("")}</div>
      <div class="axis"><span>${esc(rows[0].label)}</span><span>${esc(rows[rows.length - 1].label)}</span></div>`;
  }

  function landscapeCard(L) {
    const e = L.effect || {};
    const tiles = [["Bills", L.bills], ["Provisions", L.provisions], ["Restrictive only", e.restrictive, true], ["Enabling only", e.enabling], ["Both", e.both]];
    return `<section class="lnd" aria-label="Landscape"><h3 class="sub" style="margin-top:8px">Landscape</h3>
      <div class="lnd-tiles">${tiles.map(([l, v, acc], i) => `<div class="lnd-tile${acc ? " accent" : ""}" style="animation-delay:${i * 0.06}s"><b>${counter(v)}</b><span>${l}</span></div>`).join("")}</div>
      <div class="lnd-grid">
        <div class="lnd-panel"><h4>Bills by topic</h4>${bars(L.by_topic || [], true)}</div>
        <div class="lnd-panel" style="display:grid;gap:16px;align-content:start">
          <div><h4>Restrictive, enabling or both ${stanceTip()}</h4>${donut(e)}<p class="muted" style="font-size:12.5px;margin:8px 0 0">${EFFECT_NOTE}</p></div>
          ${(L.by_chamber || []).length ? `<div><h4>By chamber</h4>${bars(L.by_chamber)}</div>` : ""}</div></div>
      <div class="lnd-grid">
        <div class="lnd-panel"><h4>Bills introduced per month</h4>${months(L.by_month || [])}</div>
        <div class="lnd-panel"><h4>How far they got</h4>${bars(L.by_stage || [])}</div></div>
      ${(L.top_bills || []).length ? `<div class="lnd-panel" style="margin-top:14px"><h4>Top bills</h4>${L.top_bills.map((b, i) => `<div class="toprow" style="animation-delay:${0.2 + i * 0.06}s">
          <span class="num">${i + 1}</span><span style="min-width:0"><a href="#/bill?id=${enc(b.id)}" style="font-weight:600">${esc(b.bill)}</a> <span class="muted">${esc(b.title)}</span></span>
          <span class="muted" style="font-variant-numeric:tabular-nums">${b.matches} match${b.matches === 1 ? "" : "es"}</span></div>`).join("")}</div>` : ""}
    </section>`;
  }

  function placesTable(p) {
    return `<div class="tablewrap" style="margin:12px 0"><table><thead><tr><th></th>${p.columns.map((c) => `<th scope="col">${esc(c)}</th>`).join("")}</tr></thead>
      <tbody>${p.rows.map((row) => `<tr><th scope="row">${esc(row.label)}</th>${row.cells.map((c) => `<td>${esc(c.text)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
  }

  function showCite(a) {
    const r = conv.turns[+a.dataset.turn].r, c = r.citations[a.dataset.cite];
    const panel = document.getElementById("cp-" + a.dataset.turn);
    const ctx = c.context;
    panel.hidden = false;
    panel.innerHTML = `<div style="display:flex;justify-content:space-between;gap:8px"><strong>${esc(c.chip)}</strong><button class="ghost" data-close>Close</button></div>
      ${c.heading ? `<div class="muted small">${esc(c.heading)}</div>` : ""}
      <blockquote>${ctx ? `${esc(ctx.before || "")}<mark>${esc(ctx.match || c.quote)}</mark>${esc(ctx.after || "")}` : esc(c.quote)}</blockquote>
      <div class="small">${c.status ? `${esc(c.status)}${c.status_date ? ` (${esc(c.status_date)})` : ""} · ` : ""}<a href="#/bill?id=${enc(c.bill_id)}&p=${enc(c.id)}">Open in bill view</a>${c.deep_link || c.official_url ? ` · <a href="${esc(c.deep_link || c.official_url)}" target="_blank" rel="noopener">Official text</a>` : ""}</div>`;
    panel.querySelector("[data-close]").onclick = () => { panel.hidden = true; };
    panel.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }

  function answerText(r) {
    const num = citeNumbers(r);
    const body = r.sentences.map((s) => s.text + s.cites.map((c) => ` [${num[c]}]`).join("")).join(" ");
    const refs = Object.entries(num).map(([c, k]) => {
      const v = r.citations[c] || {};
      return `[${k}] ${v.chip || c}${v.official_url ? " " + v.official_url : ""}${v.url_checked ? ` (link checked ${v.url_checked})` : ""}`;
    });
    return `Q: ${r.question}\n\n${body}\n\n${refs.join("\n")}\n\nLegal information, not legal advice.`;
  }

  async function copyAnswer(r, btn) {
    try { await navigator.clipboard.writeText(answerText(r)); btn.textContent = "Copied"; } catch { btn.textContent = "Copy failed"; }
    setTimeout(() => { btn.textContent = "Copy with citations"; }, 1800);
  }

  function exportAnswer(r) {
    const num = citeNumbers(r);
    const out = { question: r.question, answered_at: new Date().toISOString(), answer: r.sentences,
      findings: r.findings, notes: r.notes, citations: Object.keys(num).map((c) => r.citations[c]),
      notice: "Legal information, not legal advice." };
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([JSON.stringify(out, null, 2)], { type: "application/json" }));
    a.download = "navigator-answer.json"; a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  }

  // Compare ------------------------------------------------------------------------------------
  const MAX_COMPARE = 6;

  async function compareScreen(q) {
    const idx = await api("/api/bills");
    const known = new Set(idx.bills.map((b) => b.id));
    let ids = (q.get("ids") ? q.get("ids").split(",").map(decodeURIComponent) : [...ui.selected]).filter((i) => known.has(i));
    ids = [...new Set(ids)].slice(0, MAX_COMPARE);
    const go = (next) => {
      ui.selected = new Set(next); save("selected", next);
      location.hash = `#/compare?ids=${next.map(enc).join(",")}`;
    };
    main.innerHTML = `
      <div class="billhead"><div><h1>Compare</h1>
          <p class="muted" style="margin:4px 0 0">Bills side by side. Each cell is computed in the knowledge graph and cited to the provision it comes from.</p></div>
        <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:flex-end">
          <div class="field"><label for="addb">Add a bill</label><input id="addb" list="allbills" type="search" placeholder="Type a bill, e.g. SB 574" style="min-width:240px"${ids.length >= MAX_COMPARE ? " disabled" : ""}>
            <datalist id="allbills">${idx.bills.filter((b) => !ids.includes(b.id)).map((b) => `<option value="${esc(b.name)}">${esc(b.title.slice(0, 80))}</option>`).join("")}</datalist></div>
          <button class="ghost" id="cexport"${ids.length ? "" : " disabled"}>Export table</button></div></div>
      <div id="cmpbody">${ids.length < 2 ? `<div class="card empty">Choose at least two bills to compare: add them here, or tick them on the <a href="#/bills">Bills</a> screen.${ids.length ? ` (${ids.length} chosen.)` : ""}</div>` : '<div class="empty">Comparing…</div>'}</div>
      <p class="notice">Legal information, not legal advice. Each cell rests on the provision it cites. Findings are computed from the table; they are not conclusions about what a bill means or why it was written.</p>`;
    const add = document.getElementById("addb");
    add.addEventListener("change", () => {
      const v = add.value.trim().toLowerCase();
      const hit = idx.bills.find((b) => b.name.toLowerCase() === v) || idx.bills.find((b) => b.name.toLowerCase().includes(v));
      if (hit && !ids.includes(hit.id)) go([...ids, hit.id]);
    });
    if (!ids.length) return;
    let d;
    try { d = await post("/api/compare", { ids }); } catch (e) {
      document.getElementById("cmpbody").innerHTML = `<div class="card empty">Couldn't compare: ${esc(e.message)}.</div>`; return;
    }
    document.getElementById("cexport").onclick = () => {
      const a = document.createElement("a");
      a.href = URL.createObjectURL(new Blob([JSON.stringify({ exported_at: new Date().toISOString(), ...d, notice: "Legal information, not legal advice." }, null, 2)], { type: "application/json" }));
      a.download = "navigator-compare.json"; a.click();
    };
    const cite = (pid) => pid ? ` <a class="cite" href="#/bill?id=${enc(pid.split("/").slice(0, 4).join("/"))}&p=${enc(pid)}" title="${esc((d.citations[pid] || {}).chip || pid)}">↗</a>` : "";
    const list = (items, f) => items.length ? items.map(f).join("") : '<span class="muted">none</span>';
    const rows = [
      ["Jurisdiction", (c) => `${esc(c.jurisdiction)}<div class="muted small">session ${esc(c.session)}</div>`],
      ["Status", (c) => `${statusPill(c.status)}<div class="small" style="margin-top:4px">${esc(c.latest_action)}</div><div class="muted small">${esc(c.latest_date)}</div>`],
      ["Headline AAA code", (c) => c.headline.code ? `${codeChip(c.headline.code)} ${esc(c.headline.title)}${cite(c.headline.cite)}` : '<span class="muted">none</span>'],
      ["AAA codes", (c) => list(c.codes, (k) => `<div>${codeChip(k.code)} <span class="small">${esc(k.title)}</span>${cite(k.cite)}</div>`)],
      ["Legal effect", (c) => list(c.legal_effect, (k) => `<div>${esc(k.label)} <span class="muted small">(${k.count})</span>${cite(k.cite)}</div>`)],
      ["Parties and terms it names", (c) => list(c.actors, (k) => `<div>${esc(k.label)}${cite(k.cite)}</div>`)],
      ["AI sections", (c) => `${c.sections}`],
    ];
    if (d.tonal) rows.push([["Tonal zones (preliminary)", stanceTip()], (c) => list(c.zones, (z) => `<div><span class="sw z-${esc(z.zone_key)}"></span>${esc(z.zone)} <span class="muted small">(${z.count})</span></div>`)]);
    rows.push(["Flagged readings", (c) => c.flagged ? `<a href="#/review?bill=${enc(c.id)}" class="flagcount">${c.flagged} to weigh</a>` : '<span class="muted">none</span>']);
    document.getElementById("cmpbody").innerHTML = `
      <div class="card tablewrap"><table class="cmp" style="min-width:${220 + 260 * d.columns.length}px">
        <thead><tr><th scope="col" style="width:180px">Element</th>${d.columns.map((c) => `<th scope="col"><a href="#/bill?id=${enc(c.id)}" class="name">${esc(c.name)}</a>
          <button class="ghost xs" data-rm="${esc(c.id)}" aria-label="Remove ${esc(c.name)}">Remove</button>
          <div class="cmptitle">${esc(c.title)}</div></th>`).join("")}</tr></thead>
        <tbody>${d.columns.some((c) => c.pitch) ? `<tr><th scope="row">In one line</th>${d.columns.map((c) => `<td class="pitch">${esc(c.pitch || "")}</td>`).join("")}</tr>` : ""}
          ${rows.map(([label, f]) => `<tr><th scope="row">${Array.isArray(label) ? `${esc(label[0])} ${label[1]}` : esc(label)}</th>${d.columns.map((c) => `<td>${f(c)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>
      ${d.findings.length ? `<div class="findings">${d.findings.map((f) => `<div class="fcard f-${esc(f.kind)}"><div class="fkind">${esc({ converge: "Converge", diverge: "Diverge", review: "For review" }[f.kind] || f.kind)}</div><div>${esc(f.text)}</div></div>`).join("")}</div>` : ""}
      <section class="card pad" id="writeup"><h2>Write-up</h2><p class="muted small" style="margin:6px 0 0">Writing a cited summary from the same facts…</p></section>`;
    document.querySelectorAll("[data-rm]").forEach((b) => { b.onclick = () => go(ids.filter((i) => i !== b.dataset.rm)); });
    try {
      const w = await post("/api/compare", { ids, narrate: true });
      if (route().id !== "compare") return;
      const num = {};
      w.sentences.forEach((s) => s.cites.forEach((c) => { num[c] = num[c] || Object.keys(num).length + 1; }));
      document.getElementById("writeup").innerHTML = `<h2>Write-up</h2>${w.sentences.length ? `<div class="prose" style="margin-top:8px">${w.sentences.map((s) => `<p>${esc(s.text)} ${s.cites.map((c) => `<a class="cite" href="#/bill?id=${enc(c.split("/").slice(0, 4).join("/"))}&p=${enc(c)}" title="${esc((w.citations[c] || {}).chip || c)}">[${num[c]}]</a>`).join("")}</p>`).join("")}</div>
        <p class="muted small" style="margin:0">${w.narration === "provider" ? "Written by the local model from the facts in the table; every sentence passed the citation check." : "Built from fixed templates over the facts in the table."}</p>` : '<p class="muted">No write-up for these bills.</p>'}`;
    } catch (e) {
      document.getElementById("writeup").innerHTML = `<h2>Write-up</h2><p class="muted">Couldn't write it: ${esc(e.message)}. The table above stands on its own.</p>`;
    }
  }

  // Review queue -------------------------------------------------------------------------------
  const ROLES = { aaa: "AAA staff", lawyer: "Lawyer", arbitrator: "Arbitrator", aide: "Legal aid" };
  const rq = { q: "", shown: 60, note: "" };

  async function reviewScreen(q) {
    main.innerHTML = loadingBox("Loading Interpretation Notes…");
    const [{ cases }, { decisions }] = await Promise.all([fresh("/api/review/cases"), fresh("/api/review/decisions")]);
    const onlyBill = q.get("bill") || "";
    const pool = onlyBill ? cases.filter((c) => c.bill_id === onlyBill) : cases;
    let cur = q.get("case") || (pool[0] && pool[0].id) || "";
    main.innerHTML = `
      <div class="billhead"><div><h1>Interpretation Notes</h1>
          <p class="notes-intro">${esc(uiText("notes_intro"))}</p>
          <p class="muted" style="margin:4px 0 0">Readings the system cannot settle. A person decides; the system never preselects one.</p></div>
        <button class="ghost" id="rexport"${decisions.length ? "" : " disabled"}>Export decisions (${decisions.length})</button></div>
      ${rq.note ? `<div class="okbox" role="status">${esc(rq.note)}</div>` : ""}
      ${cases.length ? `<div class="row">
        <nav class="card side rlist" aria-label="Open cases">
          <div class="rlisthead"><strong>Open cases (${pool.length}${onlyBill ? ` in ${esc((pool[0] || {}).bill || "this bill")}` : ""})</strong>
            ${onlyBill ? '<a href="#/review" class="small">Show all</a>' : ""}
            <input id="rq" type="search" placeholder="Filter by bill, state or words" value="${esc(rq.q)}" aria-label="Filter open cases"></div>
          <div id="rcases"></div></nav>
        <section class="card pad grow" id="rcase" aria-live="polite"></section></div>`
      : '<div class="card empty">No open cases. Every flagged reading has a recorded decision.</div>'}
      <p class="notice">A recorded decision is written back to the knowledge graph with the reviewer, time, rationale and cited sections, and kept in the decision log. The other readings stay visible.</p>`;
    rq.note = "";
    document.getElementById("rexport").onclick = () => {
      const a = document.createElement("a");
      a.href = URL.createObjectURL(new Blob([JSON.stringify({ exported_at: new Date().toISOString(), decisions }, null, 2)], { type: "application/json" }));
      a.download = "navigator-decisions.json"; a.click();
    };
    if (!cases.length) return;
    const drawList = () => {
      const t = rq.q.trim().toLowerCase();
      const hits = pool.filter((c) => !t || [c.bill, c.jurisdiction, c.section, c.heading, c.summary, c.question].join(" ").toLowerCase().includes(t));
      document.getElementById("rcases").innerHTML = hits.slice(0, rq.shown).map((c) => `<button class="rcase" data-id="${esc(c.id)}" aria-pressed="${c.id === cur}">
          <div style="font-weight:600">${esc(c.bill)} · ${esc(c.section)}</div>
          <div class="muted small">${esc(c.jurisdiction)} · ${c.readings} readings${c.kind === "torf" ? " · TORF" : ""}</div>
          <div class="small rsnip">${esc(c.summary.slice(0, 90))}${c.summary.length > 90 ? "…" : ""}</div></button>`).join("")
        + (hits.length > rq.shown ? `<button class="ghost" id="rmore" style="margin:10px">Show more (${hits.length - rq.shown})</button>` : "")
        + (hits.length ? "" : '<p class="empty">No cases match.</p>');
      const m = document.getElementById("rmore");
      if (m) m.onclick = () => { rq.shown += 60; drawList(); };
    };
    document.getElementById("rq").addEventListener("input", (e) => { rq.q = e.target.value; rq.shown = 60; drawList(); });
    document.getElementById("rcases").addEventListener("click", (e) => {
      const b = e.target.closest(".rcase");
      if (!b) return;
      cur = b.dataset.id;
      document.querySelectorAll(".rcase").forEach((x) => x.setAttribute("aria-pressed", String(x.dataset.id === cur)));
      drawCase(cur, decisions, pool);
    });
    drawList();
    drawCase(cur, decisions, pool);
  }

  async function fresh(path) {  // the queue changes as people decide: never served from the cache
    delete cache[path];
    const r = await api(path);
    delete cache[path];
    return r;
  }

  async function drawCase(id, decisions, pool) {
    const el = document.getElementById("rcase");
    if (!id) { el.innerHTML = '<p class="muted">Choose a case.</p>'; return; }
    el.innerHTML = '<p class="muted">Loading the case…</p>';
    let c;
    try { c = await fresh(`/api/review/case/${id.split("/").map(enc).join("/")}`); } catch (e) {
      el.innerHTML = `<p class="muted">This case is no longer open${e.message === "not found" ? " (it may have been decided)" : ""}.</p>`; return;
    }
    if (!el.isConnected) return;  // the reader left the screen while the case loaded
    const torfCase = c.kind === "torf";
    const opts = [...c.readings.map((r) => ({ key: r.label, title: torfCase ? `Reading ${r.rank}` : `Reading ${r.label}`, text: r.text, zone: r.zone, anchor: r.anchor })),
      { key: "ambiguous", title: "Challenges", text: torfCase ? "The text can't settle it: more than one reading stays open, and both stay visible." : "Both readings are supportable from the text; the challenge is recorded." }];
    const past = decisions.filter((d) => d.provision === c.provision);
    const role = ROLES[load("profile", "aaa")] || "AAA staff";
    el.innerHTML = `
      <div class="muted small">${esc(c.jurisdiction)} ${esc(c.bill)} · ${esc(c.citation.section)}${c.heading ? ` · ${esc(c.heading)}` : ""} · ${statusPill(c.status || "")}
        · <a href="#/bill?id=${enc(c.bill_id)}&p=${enc(c.provision)}">View in bill</a>${c.citation.official_url ? ` · <a href="${esc(c.citation.deep_link || c.citation.official_url)}" target="_blank" rel="noopener">Official text</a>` : ""}</div>
      <h2 style="font:600 21px/1.3 var(--display);margin:6px 0 0">${esc(torfCase && c.about ? `How should this read? It turns on ${c.about}.` : "Which reading does the text support?")}</h2>
      ${c.sentence ? `<blockquote class="rquote">“${esc(c.sentence)}”</blockquote>` : ""}
      <p class="muted small" style="margin:4px 0 0">Why it's here: ${esc(c.reasons.join("; "))}. ${torfCase ? "Readings ranked by TORF (preliminary constants); " : ""}none is selected.</p>
      <details style="margin-top:8px"><summary class="small" style="cursor:pointer">Show the section text</summary><div class="fulltext">${esc(c.text)}</div></details>
      <fieldset class="rdec"><legend>Your decision</legend>
        ${opts.map((o) => `<button type="button" class="ropt" data-k="${esc(o.key)}" aria-pressed="false"><div class="rt">${esc(o.title)}${o.zone ? ` <span class="muted small">· ${esc(o.zone)}</span>` : ""}</div>
          <div>${esc(o.text.charAt(0).toUpperCase() + o.text.slice(1))}</div>${o.anchor ? `<div class="muted small" style="margin-top:4px">Anchored on “${esc(o.anchor)}”</div>` : ""}</button>`).join("")}</fieldset>
      <div class="field"><label for="rwhy" style="font-weight:600">Rationale (required)</label>
        <textarea id="rwhy" rows="3" maxlength="4000" placeholder="Why this reading, with reference to the text"></textarea></div>
      <fieldset class="rdec"><legend>Sections that support it (at least one)</legend>
        <div class="rcites">${c.sections.map((s) => `<label><input type="checkbox" class="check" value="${esc(s.id)}"${s.id === c.provision ? " checked" : ""}> ${esc(s.section)}${s.heading ? ` <span class="muted small">${esc(s.heading.slice(0, 50))}</span>` : ""}</label>`).join("")}</div></fieldset>
      <div style="display:flex;flex-wrap:wrap;gap:12px;align-items:flex-end">
        <div class="field"><label for="rrole">Reviewer role</label><select id="rrole">${Object.values(ROLES).map((r) => `<option${r === role ? " selected" : ""}>${esc(r)}</option>`).join("")}</select></div>
        <div class="field" style="flex:1 1 200px"><label for="rname">Reviewer name</label><input id="rname" type="text" maxlength="80" value="${esc(load("reviewer", ""))}"></div>
        <button class="btn" id="rrec" aria-disabled="true">Record decision</button></div>
      <p class="muted small" id="rhint" style="margin:0">Choose a reading or Challenges, write a rationale, and tick at least one section.</p>
      <div class="rlog"><h3 class="sub" style="margin-top:6px">Audit log</h3>
        ${past.length ? `<ul>${past.map((d) => `<li>${esc(d.at)} · ${esc(d.reviewer || "unnamed")} chose ${esc(d.choice === "ambiguous" ? "Challenges" : d.choice)}: ${esc(d.rationale)}</li>`).join("")}</ul>` : '<p class="muted small">No decisions recorded on this section yet.</p>'}</div>`;
    let choice = "";
    const btn = document.getElementById("rrec"), why = document.getElementById("rwhy"), hint = document.getElementById("rhint");
    const cited = () => [...el.querySelectorAll(".rcites input:checked")].map((x) => x.value);
    const ready = () => {
      const ok = choice && why.value.trim() && cited().length;
      btn.setAttribute("aria-disabled", ok ? "false" : "true");
      hint.textContent = ok ? "Ready to record." : "Choose a reading or Challenges, write a rationale, and tick at least one section.";
      return ok;
    };
    el.querySelectorAll(".ropt").forEach((b) => { b.onclick = () => {
      choice = b.dataset.k; el.querySelectorAll(".ropt").forEach((x) => x.setAttribute("aria-pressed", String(x === b))); ready(); }; });
    why.addEventListener("input", ready);
    el.querySelector(".rcites").addEventListener("change", ready);
    btn.onclick = async () => {
      if (!ready() || btn.dataset.busy) return;
      btn.dataset.busy = "1"; btn.textContent = "Recording…";
      const name = document.getElementById("rname").value.trim();
      save("reviewer", name);
      const reviewer = `${name || "unnamed"} (${document.getElementById("rrole").value})`;
      try {
        await post(`/api/review/${id.split("/").map(enc).join("/")}`, { choice, rationale: why.value.trim(), cited: cited(), reviewer });
        delete cache["/api/bills"];
        Object.keys(cache).filter((k) => k.startsWith("/api/bill/")).forEach((k) => delete cache[k]);
        const next = pool[pool.findIndex((p) => p.id === id) + 1];
        rq.note = `Recorded for ${c.bill} ${c.citation.section}. It's in the decision log and the other readings stay visible.`;
        location.hash = `#/review${next ? `?case=${enc(next.id)}` : ""}`;
        if (!next) reviewScreen(new URLSearchParams());
      } catch (e) {
        btn.textContent = "Record decision"; delete btn.dataset.busy; hint.textContent = `Not recorded: ${e.message}.`;
      }
    };
  }

  // What's Changed -----------------------------------------------------------------------------
  const PERIODS = [[7, "Last 7 days"], [30, "Last 30 days"], [90, "Last 90 days"], [365, "Last 12 months"]];
  const watch = () => new Set(load("watch", []));

  async function changedScreen() {
    const days = load("period", 90);
    const reader = PROFILES.find((p) => p.id === load("profile", "aaa")) || PROFILES[0];
    main.innerHTML = loadingBox("Reading the latest movement…");
    const [d, idx] = await Promise.all([api(`/api/changes?days=${days}`), api("/api/bills")]);
    const w = watch();
    const onlyWatch = load("onlyWatch", false) && w.size > 0;
    let items = d.items.filter((it) => !onlyWatch || w.has(it.bill_id));
    items = items.slice().sort((a, b) => (b.rank[reader.id] - a.rank[reader.id]) || b.date.localeCompare(a.date));
    const shown = items.slice(0, 40);
    const typeCls = { "Became law": "st-law", "Status change": "st-pending", Introduced: "st-pending", Vetoed: "st-vetoed", Died: "st-failed" };
    const rows = Object.fromEntries(idx.bills.map((b) => [b.id, b]));
    main.innerHTML = `
      <div class="billhead"><div><h1>What's Changed</h1>
          <p class="audience">${esc(uiText("audience"))}</p>
          <p class="muted" style="margin:4px 0 0">Movement on the loaded bills since ${esc(d.since)}, ranked for ${esc(reader.label)}. Change the reader under Viewing as.</p></div>
        <div style="display:flex;gap:12px;align-items:flex-end;flex-wrap:wrap">
          <label class="small" style="display:flex;gap:8px;align-items:center;min-height:40px"><input type="checkbox" class="check" id="onlyw"${onlyWatch ? " checked" : ""}${w.size ? "" : " disabled"}> Only bills I follow</label>
          <div class="field"><label for="per">Period</label><select id="per">${PERIODS.map(([v, l]) => `<option value="${v}"${v === days ? " selected" : ""}>${l}</option>`).join("")}</select></div></div></div>
      <div class="tiles">${["Became law", "Status change", "Introduced", "Vetoed", "Died"].map((t) => `<div class="card tile"><div class="muted small">${esc(t)}</div><div class="tnum">${counter(d.counts[t])}</div></div>`).join("")}</div>
      <div class="row">
        <section class="card grow" aria-label="Movement" style="padding:4px 0">
          ${shown.length ? shown.map((it) => `<article class="chg">
              <div><span class="pill ${typeCls[it.type] || ""}">${esc(it.type)}</span><div class="muted small" style="margin-top:6px">${esc(it.date)}</div></div>
              <div><div style="font-weight:600;font-size:16px"><a href="#/bill?id=${enc(it.bill_id)}">${esc(it.bill)}</a> <span class="muted small" style="font-weight:400">${esc(it.jurisdiction)}</span>${w.has(it.bill_id) ? ' <span class="code">following</span>' : ""}</div>
                <div style="margin-top:2px">${esc(it.what)}</div>
                <div style="margin-top:6px">${it.codes.map((c) => codeChip(c, idx.codes)).join("")}</div></div>
              <div class="why"><div class="whyh">Why it matters to ${esc(reader.label)}</div><div>${esc(it.why[reader.id])}</div>
                ${it.cite ? `<a class="small" href="#/bill?id=${enc(it.bill_id)}&p=${enc(it.cite)}">See the section</a>` : ""}</div></article>`).join("")
            : `<p class="empty">No movement in this period${onlyWatch ? " on the bills you follow" : ""}.</p>`}
          ${items.length > shown.length ? `<p class="muted small" style="padding:12px 24px;margin:0">Showing the top ${shown.length} of ${items.length}. Narrow the period or use <a href="#/bills">Bills</a> to see the rest.</p>` : ""}
        </section>
        <aside class="side" style="display:flex;flex-direction:column;gap:16px">
          <div class="card pad"><h2>Open cases for review</h2><p class="muted small" style="margin:6px 0 10px">Flagged readings no one has decided yet.</p>
            <div class="tnum">${counter(d.open_cases)}</div><a class="btn" href="#/review" style="margin-top:10px">Open Interpretation Notes</a></div>
          <div class="card pad"><h2>Bills you follow</h2>
            ${w.size ? `<ul class="wl">${[...w].filter((id) => rows[id]).map((id) => `<li><a href="#/bill?id=${enc(id)}">${esc(rows[id].name)}</a> <span class="muted small">· ${esc(rows[id].status)}</span></li>`).join("")}</ul>`
              : '<p class="muted small" style="margin:6px 0 0">None yet. Press Follow on a bill to add it here.</p>'}
            <a href="#/bills" class="small" style="display:inline-block;margin-top:10px">All bills</a></div>
          <div class="card pad"><h2>Ask about these changes</h2>
            <a href="#/ask?q=${enc("Which AI-in-arbitration measures could affect AAA's AI Arbitrator?")}" style="display:block;margin-top:8px">Which AI-in-arbitration measures could affect AAA's AI Arbitrator?</a></div>
        </aside></div>
      <p class="notice">Legal information, not legal advice. Movement is read from each bill's latest official action. "Why it matters" is built from what the record shows (codes, status, the parties a bill names); it does not tell you what to do.</p>`;
    countUp();
    document.getElementById("per").onchange = (e) => { save("period", +e.target.value); changedScreen(); };
    document.getElementById("onlyw").onchange = (e) => { save("onlyWatch", e.target.checked); changedScreen(); };
  }

  // Data ---------------------------------------------------------------------------------------
  async function dataScreen() {
    main.innerHTML = loadingBox("Loading…");
    const d = await fresh("/api/data");
    const g = d.graph;
    const csv = async () => {
      const idx = await api("/api/bills");
      const q = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
      const lines = [["id", "bill", "title", "jurisdiction", "session", "status", "latest_action", "latest_date", "codes", "ai_sections", "flagged", "pitch"].join(",")]
        .concat(idx.bills.map((b) => [b.id, b.name, b.title, b.jurisdiction_label, b.session, b.status, b.latest_action, b.latest_date, b.codes.join(";"), b.sections, b.flagged, b.pitch].map(q).join(",")));
      const a = document.createElement("a");
      a.href = URL.createObjectURL(new Blob(["﻿" + lines.join("\r\n")], { type: "text/csv" }));
      a.download = "navigator-bills.csv"; a.click();
    };
    main.innerHTML = `
      <div class="billhead"><div><h1>Data</h1><p class="audience">${esc(uiText("audience"))}</p><p class="muted" style="margin:4px 0 0">What the screens are showing, where it came from, and when it was last updated.</p></div>
        <button class="ghost" id="dcsv">Download the bill list (CSV)</button></div>
      <div class="tiles">
        <div class="card tile"><div class="muted small">Bills</div><div class="tnum">${counter(g.bills)}</div></div>
        <div class="card tile"><div class="muted small">AI sections</div><div class="tnum">${counter(g.sections)}</div></div>
        <div class="card tile"><div class="muted small">Jurisdictions</div><div class="tnum">${counter(d.jurisdictions.length)}</div></div>
        <div class="card tile"><div class="muted small">Graph version</div><div class="tnum">${esc(g.version ?? "?")}</div><div class="muted small">${esc(g.exported_at || "")}</div></div></div>
      <div class="card pad"><h2>What's loaded</h2>
        <p class="muted small" style="margin:6px 0 10px">${esc(g.file)} · ${g.codes_only ? "codes only (hosted build)" : "with AAA code titles"} · tonal scores ${g.tonal ? "on (local, preliminary)" : "off"} · ${g.pitches} one-line pitches · ${g.decisions} interpretation note(s)</p>
        <div class="tablewrap"><table><thead><tr><th>Jurisdiction</th><th>Bills</th><th>AI sections</th><th>Law</th><th>Pending</th><th>Vetoed or died</th></tr></thead>
          <tbody>${d.jurisdictions.map((j) => `<tr><td>${esc(j.jurisdiction)}</td><td>${j.bills}</td><td>${j.sections}</td><td>${j.law}</td><td>${j.pending}</td><td>${j.other}</td></tr>`).join("")}</tbody></table></div></div>
      <div class="row">
        <div class="card pad grow"><h2>Recent pipeline runs</h2>
          ${d.runs.length ? `<div class="tablewrap"><table><thead><tr><th>Run</th><th>Finished</th><th>Sources</th><th>Fetched</th><th>Bills updated</th><th>Failures</th><th>Graph</th></tr></thead>
            <tbody>${d.runs.map((r) => `<tr><td>${esc(r.id)}${r.dry_run ? " (dry run)" : ""}</td><td class="nowrap">${esc((r.finished || "").replace("T", " ").replace("Z", " UTC"))}</td><td>${esc(r.sources.join(", "))}</td><td>${esc(r.fetched ?? "")}</td><td>${esc(r.bills_updated ?? "")}</td><td>${r.failures}</td><td>${esc(r.graph_version ?? "")}</td></tr>`).join("")}</tbody></table></div>`
            : '<p class="muted small">No pipeline runs recorded here (a hosted build carries only the graph).</p>'}</div>
        <div class="card pad side"><h2>API use this month</h2>
          ${d.api_usage.length ? `<ul class="wl">${d.api_usage.map((u) => `<li>${esc(u.source)}: ${u.queries} queries</li>`).join("")}</ul>` : '<p class="muted small">None recorded.</p>'}</div></div>
      <div class="card pad"><h2>Sources and credits</h2>
        <ul class="wl">${d.sources.map((s) => `<li><strong>${esc(s.name)}</strong>: ${esc(s.covers)}. <span class="muted">${esc(s.credit)}</span></li>`).join("")}</ul></div>
      <p class="notice">Legal information, not legal advice. Labels and tonal scores are preliminary.</p>`;
    document.getElementById("dcsv").onclick = csv;
    countUp();
  }

  theme();
  profiles();
  window.addEventListener("hashchange", () => { render(); main.focus({ preventScroll: true }); window.scrollTo(0, 0); });
  render();
})();
