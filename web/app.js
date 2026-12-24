const gbp = (n) => (n === null || n === undefined || n === "") ? "—" : "£" + Number(n).toFixed(2);
const STAGE_LABEL = {
  bought:"Bought", awaiting_dispatch:"Awaiting dispatch", in_transit:"Shipped",
  ready_to_collect:"Ready to collect", collected:"Arrived", to_list:"To list",
  listed:"Listed", sold:"Sold", to_send:"To post", posted:"Posted",
  completed:"Completed", issue:"Issues", cancelled:"Cancelled", voided:"Cancelled"
};
const STAGES = ["awaiting_dispatch","in_transit","ready_to_collect","to_list","listed","sold","to_send","posted","completed","cancelled"];

let state = { pricer: null, offerOut: null, prOpen: {}, busy: null, lmBusy: null, tab: "tracker", auth: null, status: null, items: [], stats: null, todo: null, filter: "all", sku: null, tunnel: null, changelog: null };
const view = () => document.getElementById("view");

async function api(path, opts={}) {
  const r = await fetch(path, {
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", "ngrok-skip-browser-warning": "1", ...(opts.headers||{}) },
    ...opts,
    body: opts.body ? JSON.stringify(opts.body) : opts.raw,
  });
  if (r.status === 401) {
    // Only lock when a PIN is actually set. Never trap a first-run / desktop session.
    if (state.auth && state.auth.pin_set) showLock("Enter your PIN");
    throw new Error("auth");
  }
  const d = await r.json().catch(() => ({}));
  if (!r.ok && d.message) toast(d.message);
  return d;
}

function toast(msg, kind) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.classList.remove("hidden", "ok", "err", "pending");
  if (kind) el.classList.add(kind);
  clearTimeout(toast._t);
  const ms = kind === "err" ? 5200 : kind === "pending" ? 8000 : 3600;
  toast._t = setTimeout(() => el.classList.add("hidden"), ms);
}

const BUSY_TEXT = { start: "Starting…", stop: "Stopping…", restart: "Restarting…", pause: "Pausing…", resume: "Resuming…" };
const FINDER_ACT = {
  start: { label: "Starting…", want: "running", done: "Finder is running.", timeout: "Start was sent, but the finder has not come up yet. Check again in a moment." },
  stop: { label: "Stopping…", want: "off", done: "Finder is stopped.", timeout: "Stop was sent, but the finder still looks like it is running." },
  restart: { label: "Restarting…", want: "running", done: "Finder is running.", timeout: "Restart was sent, but the finder has not come up yet. Check again in a moment." },
  pause: { label: "Pausing…", want: "paused", done: "Finder is paused.", timeout: "Pause was sent, but the status has not changed yet." },
  resume: { label: "Resuming…", want: "running", done: "Finder is running.", timeout: "Resume was sent, but the finder has not come up yet. Check again in a moment." }
};

function setFinderStatusLive(st) {
  if (!st) return;
  document.querySelectorAll("#view .v.status, #view b.status").forEach((el) => {
    el.textContent = st;
    el.className = (el.className || "").replace(/\b(running|off|paused|on)\b/g, "").trim() + " status " + st;
  });
  paintFinderChip(st);
}

/* Header chip: shows the finder state on every tab. */
function paintFinderChip(st) {
  const chip = document.getElementById("fstat");
  if (!chip) return;
  const cur = st || (state.status && state.status.status) || "off";
  const busy = !!state.busy;
  const label = busy ? (BUSY_TEXT[state.busy] || "Working…")
    : cur === "running" ? "Finder running" : cur === "paused" ? "Finder paused" : "Finder stopped";
  chip.className = "fstat " + (busy ? "busy" : cur);
  const t = document.getElementById("fstat-txt");
  if (t) t.textContent = label;
}

/* One toggle button: green Start when stopped, red Stop when running, amber while starting/stopping.
   Reused by the finder and by Laptop mode. opts: {act, id, state: off|on|busy, busyText, offText, onText, offSub, onSub, small} */
const ICON_PLAY = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 5.2v13.6a1 1 0 0 0 1.5.86l11-6.8a1 1 0 0 0 0-1.72l-11-6.8A1 1 0 0 0 8 5.2z"/></svg>';
const ICON_STOP = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="6" y="6" width="12" height="12" rx="2.5"/></svg>';
function toggleBtn(o) {
  const busy = o.state === "busy";
  const on = o.state === "on";
  const cls = "tg " + (busy ? "busy" : on ? "stop" : "start") + (o.small ? " small" : "");
  const big = busy ? (o.busyText || "Working…") : on ? (o.onText || "Stop") : (o.offText || "Start");
  const sub = busy ? (o.busySub || "Please wait") : on ? (o.onSub || "") : (o.offSub || "");
  const subHtml = on && !busy ? `<i class="dot-live pulse"></i>${esc(sub)}` : esc(sub);
  return `<button type="button" class="${cls}" ${o.id ? `id="${esc(o.id)}"` : ""} data-act="${esc(o.act)}" ${busy ? "disabled" : ""} aria-pressed="${on ? "true" : "false"}">
    <span class="ico">${on ? ICON_STOP : ICON_PLAY}</span>
    <span class="tx"><span class="big">${esc(big)}</span><span class="sub">${subHtml}</span></span>
  </button>`;
}

async function waitForFinderStatus(want, timeoutMs) {
  const t0 = Date.now();
  let last = (state.status && state.status.status) || "";
  while (Date.now() - t0 < (timeoutMs || 25000)) {
    const d = await api("/api/status");
    if (d && d.status) {
      state.status = d;
      last = d.status;
      setFinderStatusLive(d.status);
      if (d.status === want) return d;
    }
    await new Promise((res) => setTimeout(res, 700));
  }
  return { status: last, timeout: true };
}

function showLock(msg) {
  document.getElementById("app").classList.add("hidden");
  document.getElementById("lock").classList.remove("hidden");
  document.getElementById("lock-msg").textContent = msg || "Enter your PIN";
  document.getElementById("lock-err").textContent = "";
  const skip = document.getElementById("lock-skip");
  if (skip) skip.classList.toggle("hidden", !(state.auth && state.auth.is_local && !state.auth.pin_set));
}
function showApp() {
  document.getElementById("lock").classList.add("hidden");
  document.getElementById("app").classList.remove("hidden");
}

function setTab(tab) {
  state.tab = tab;
  state.sku = null;
  document.querySelectorAll(".tabs button").forEach(b => b.classList.toggle("on", b.dataset.tab === tab));
  const titles = {tracker:"Tracker", dashboard:"Dashboard", pricer:"Pricer", finder:"Finder", settings:"Settings"};
  document.getElementById("top-title").textContent = titles[tab] || "Reselling";
  document.getElementById("btn-add").hidden = tab !== "tracker";
  render();
  refreshTab();
}

async function boot() {
  document.getElementById("lock-form").addEventListener("submit", onUnlock);
  const skip = document.getElementById("lock-skip");
  if (skip) skip.addEventListener("click", () => { showApp(); setTab(location.hash.replace("#","") || "finder"); });
  document.getElementById("btn-add").addEventListener("click", () => { state.sku = "new"; render(); });
  document.querySelectorAll(".tabs button").forEach(b => b.addEventListener("click", () => {
    history.replaceState(null, "", "#" + b.dataset.tab);
    setTab(b.dataset.tab);
  }));
  window.addEventListener("hashchange", () => setTab(location.hash.replace("#","") || "tracker"));
  if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js");
  const verBtn = document.getElementById("btn-version");
  if (verBtn) verBtn.addEventListener("click", () => {
    history.replaceState(null, "", "#settings");
    setTab("settings");
    setTimeout(() => { const el = document.getElementById("updates"); if (el) el.scrollIntoView({behavior:"smooth", block:"start"}); }, 50);
  });
  try {
    const auth = await api("/api/auth/status");
    state.auth = auth;
    try { state.status = await api("/api/status"); paintVersion(); } catch (e) { if (e.message === "auth") throw e; }
    // Local and no PIN: open the app. Remote never gets a free pass — if no PIN
    // is set the tunnel should be off, but still show a lock (no skip) if it isn't.
    const local = !!(auth && auth.is_local);
    if (auth && auth.ok) {
      showApp();
      setTab(location.hash.replace("#","") || "tracker");
    } else if (auth && !auth.pin_set && local) {
      showApp();
      setTab(location.hash.replace("#","") || "tracker");
    } else if (auth && !auth.pin_set && !local) {
      showLock("Set a PIN on the laptop before using the phone link");
    } else {
      showLock(auth && auth.pin_set ? "Enter your PIN" : "Choose a PIN to protect the phone link");
    }
  } catch (e) {
    showApp();
    setTab(location.hash.replace("#","") || "finder");
    if (e.message !== "auth") toast("Could not reach the app server.");
  }
}

async function onUnlock(ev) {
  ev.preventDefault();
  const pin = document.getElementById("lock-pin").value;
  const err = document.getElementById("lock-err");
  err.textContent = "";
  try {
    const path = (state.auth && state.auth.pin_set) ? "/api/auth/login" : "/api/auth/setup";
    const d = await api(path, { method:"POST", body:{ pin } });
    if (!d.ok) { err.textContent = d.message || "Could not continue."; return; }
    document.getElementById("lock-pin").value = "";
    state.auth = await api("/api/auth/status");
    showApp();
    setTab("tracker");
  } catch (e) {
    if (e.message !== "auth") err.textContent = "Could not reach the app.";
  }
}

async function refreshTab() {
  try {
    if (state.tab === "tracker") {
      const [d, todo, st, stats] = await Promise.all([api("/api/tracker/items"), api("/api/tracker/todo"), api("/api/status").catch(() => null), api("/api/tracker/stats").catch(() => null)]);
      state.items = d.items || [];
      state.todo = todo;
      if (st && st.status) state.status = st;
      if (stats && stats.counts) state.stats = stats;
      render();
    } else if (state.tab === "dashboard") {
      const [st, stats, d, todo] = await Promise.all([api("/api/status"), api("/api/tracker/stats"), api("/api/tracker/items"), api("/api/tracker/todo")]);
      state.status = st; state.stats = stats; state.items = d.items || []; state.todo = todo;
      render();
    } else if (state.tab === "pricer") {
      const [rep, d] = await Promise.all([api("/api/pricer/report"), api("/api/tracker/items").catch(() => ({}))]);
      state.pricer = rep; if (d && d.items) state.items = d.items;
      const ae = document.activeElement;
      if (!(ae && ae.closest && ae.closest(".pr-offer"))) render();   // don't wipe a half-typed offer
    } else if (state.tab === "finder") {
      state.status = await api("/api/status");
      render();
    } else if (state.tab === "settings") {
      const [auth, tun, log] = await Promise.all([
        api("/api/auth/status"), api("/api/tunnel/status"), api("/api/changelog")
      ]);
      state.auth = auth; state.tunnel = tun; state.changelog = log;
      if (log && log.version) markChangelogSeen(log.version);
      render();
    }
    paintVersion();
  } catch (e) { if (e.message !== "auth") toast("Could not refresh."); }
}

function laptopModeState() {
  return (state.status && state.status.laptop_mode) || {enabled:false, toasts:true, quiet:false, max_open:4};
}
function laptopModeToggleHtml(opts) {
  const lm = laptopModeState();
  const on = !!lm.enabled;
  return toggleBtn(Object.assign({
    act: "laptop-mode",
    state: state.lmBusy ? "busy" : on ? "on" : "off",
    busyText: state.lmBusy === "stop" ? "Stopping…" : "Starting…",
    busySub: "One moment",
    offText: "Start",
    onText: "Stop",
    offSub: "Off — listings stay closed",
    onSub: "On — listings open in tiled windows"
  }, opts || {}));
}
function paintLaptopMode() {
  const lm = laptopModeState();
  const on = !!lm.enabled;
  const slot = document.getElementById("lm-slot");
  const slotKey = String(on) + (state.lmBusy || "");
  if (slot && slot.dataset.on !== slotKey) {
    slot.innerHTML = laptopModeToggleHtml({
      id: "lm-toggle-top",
      offText: "Laptop: Start",
      onText: "Laptop: Stop",
      offSub: "Laptop mode",
      onSub: "Laptop mode",
      small: true
    });
    slot.dataset.on = slotKey;
    const b = document.getElementById("lm-toggle-top");
    if (b) b.addEventListener("click", (ev) => { ev.preventDefault(); ev.stopPropagation(); toggleLaptopMode(); });
  }
  const t = document.getElementById("lm-toasts");
  const q = document.getElementById("lm-quiet");
  if (t) t.checked = lm.toasts !== false;
  if (q) q.checked = !!lm.quiet;
}
async function toggleLaptopMode() {
  if (state.lmBusy) return;
  state.lmBusy = laptopModeState().enabled ? "stop" : "start";   // amber Starting… / Stopping… while we wait
  paintLaptopMode();
  if (state.tab === "finder") render();
  try {
    const d = await api("/api/laptop-mode", {method:"POST", body:{toggle:true}});
    const lm = d.laptop_mode || d;
    if (!state.status) state.status = {};
    state.status.laptop_mode = lm;
    const slot = document.getElementById("lm-slot");
    if (slot) slot.dataset.on = "";
    paintLaptopMode();
    if (state.tab === "finder") render();
    toast(d.message || (lm.enabled ? "Laptop mode is on." : "Laptop mode is off."));
  } catch (e) {
    if (e.message !== "auth") toast("Could not update Laptop mode.");
  } finally {
    state.lmBusy = null;
    paintLaptopMode();
    if (state.tab === "finder") render();
  }
}
async function patchLaptopMode(patch) {
  try {
    const d = await api("/api/laptop-mode", {method:"POST", body:patch});
    const lm = d.laptop_mode || d;
    if (!state.status) state.status = {};
    state.status.laptop_mode = lm;
    paintLaptopMode();
  } catch (e) {
    if (e.message !== "auth") toast("Could not save the setting.");
  }
}

function render() {
  const el = view();
  if (state.tab === "tracker") el.innerHTML = renderTracker();
  else if (state.tab === "dashboard") el.innerHTML = renderDashboard();
  else if (state.tab === "finder") el.innerHTML = renderFinder();
  else if (state.tab === "pricer") el.innerHTML = renderPricer();
  else el.innerHTML = renderSettings();
  bindView();
  paintVersion();
  paintFinderChip();
  paintLaptopMode();
}

const SEEN_KEY = "rs_changelog_seen";
function seenVersion() { try { return localStorage.getItem(SEEN_KEY) || ""; } catch { return ""; } }
function markChangelogSeen(ver) {
  if (!ver) return;
  try { localStorage.setItem(SEEN_KEY, ver); } catch {}
  paintVersion();
}
function currentVersion() {
  return (state.changelog && state.changelog.version) || (state.status && state.status.version) || "";
}
function paintVersion() {
  const btn = document.getElementById("btn-version");
  if (!btn) return;
  const ver = currentVersion();
  if (!ver) { btn.hidden = true; btn.innerHTML = ""; return; }
  btn.hidden = false;
  const fresh = seenVersion() !== ver;
  btn.innerHTML = '<span class="vtxt">v' + esc(ver) + "</span>" + (fresh ? '<span class="dot" title="New update"></span>' : "");
}

function money(n){ return `<span class="money">${gbp(n)}</span>`; }
function esc(s){ return String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"}[c])); }

function renderTracker() {
  if (state.sku === "new" || (state.sku && state.sku !== "list")) {
    const it = state.sku === "new" ? {stage:"awaiting_dispatch"} : (state.items.find(x => x.sku === state.sku) || {});
    return itemForm(it, state.sku === "new");
  }
  const q = (document.getElementById("q") && document.getElementById("q").value || state.q || "").toLowerCase();
  const filt = state.filter || "all";
  let rows = state.items || [];
  if (filt !== "all") rows = rows.filter(x => sameStage(x.stage, filt));
  if (q) rows = rows.filter(x => (x.title+" "+x.model+" "+x.sku+" "+x.size+" "+(x.listing_id||"")).toLowerCase().includes(q));
  const counts = {all: (state.items||[]).length};
  STAGES.forEach(s => counts[s] = (state.items||[]).filter(x => sameStage(x.stage, s)).length);
  return `
    ${renderKeyStats()}
    ${renderTodo()}
    <input class="search" id="q" placeholder="Search title, SKU, size" value="${esc(state.q||"")}">
    <div class="filters" id="filters">
      ${[["all","All"], ...STAGES.map(s => [s, STAGE_LABEL[s]])].map(([id,lab]) =>
        `<button type="button" data-filter="${id}" class="${filt===id?"on":""}">${lab} <b>${counts[id]||0}</b></button>`).join("")}
    </div>
    <div class="list">
      ${rows.length ? rows.map(itemCard).join("") : `<p class="hint">Nothing here yet. Bought finds land here automatically, or tap + Add.</p>`}
    </div>`;
}
function sameStage(stage, filt) {
  if (filt === "cancelled") return stage === "cancelled" || stage === "voided";
  return stage === filt;
}


/* ---- key stats: live listings, to collect (with deadlines), profit ---- */
const SOLD_STAGES = ["sold","to_send","posted","completed"];
function _num(v) { const n = parseFloat(v); return isNaN(n) ? null : n; }
function parseDeadline(txt) {
  // Best-effort: "6 Dec 10:26", "06/12 10:26", "2026-12-06". Returns a Date or null.
  const t = String(txt || "").trim(); if (!t) return null;
  const now = new Date();
  let m = t.match(/(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{1,2}):(\d{2}))?/);
  if (m) return new Date(+m[1], +m[2]-1, +m[3], +(m[4]||23), +(m[5]||59));
  const MON = {jan:0,feb:1,mar:2,apr:3,may:4,jun:5,jul:6,aug:7,sep:8,oct:9,nov:10,dec:11};
  m = t.match(/(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3})[a-z]*\.?(?:\s+(\d{4}))?(?:[,\s]+(?:at\s+)?(\d{1,2})[:.](\d{2}))?/);
  if (m && MON[m[2].toLowerCase()] !== undefined) return new Date(+(m[3]||now.getFullYear()), MON[m[2].toLowerCase()], +m[1], +(m[4]||23), +(m[5]||59));
  m = t.match(/(\d{1,2})\/(\d{1,2})(?:\/(\d{2,4}))?(?:\D+(\d{1,2}):(\d{2}))?/);
  if (m) { let y = m[3] ? +m[3] : now.getFullYear(); if (y < 100) y += 2000; return new Date(y, +m[2]-1, +m[1], +(m[4]||23), +(m[5]||59)); }
  return null;
}
function collectDeadlines(items) {
  const rows = (items || []).filter(x => x.stage === "ready_to_collect");
  const withBy = rows.filter(x => (x.collect_by || "").trim());
  withBy.forEach(x => { x._dl = parseDeadline(x.collect_by); });
  withBy.sort((a, b) => (a._dl && b._dl) ? (a._dl - b._dl) : (a._dl ? -1 : b._dl ? 1 : 0));
  return { count: rows.length, withBy };
}
function renderKeyStats() {
  const items = state.items || [];
  const todo = state.todo || {};
  const live = items.filter(x => x.stage === "listed");
  const liveValue = live.reduce((a, x) => a + (_num(x.list_price) || 0), 0);
  const ready = (todo.ready_to_collect && todo.ready_to_collect.count != null) ? todo.ready_to_collect.count : collectDeadlines(items).count;
  const dl = collectDeadlines(items.length ? items : ((todo.ready_to_collect || {}).items || []));
  const first = dl.withBy[0];
  const now = new Date();
  let dlLine = ready ? "no deadline set" : "nothing waiting";
  if (first) {
    const left = first._dl ? Math.ceil((first._dl - now) / 86400000) : null;
    dlLine = "first by " + first.collect_by + (left != null ? (left < 0 ? " · overdue" : left === 0 ? " · today" : " · " + left + "d left") : "");
  }
  const sold = items.filter(x => SOLD_STAGES.includes(x.stage));
  const realised = sold.reduce((a, x) => { const sp = _num(x.sold_price), pd = _num(x.paid_all_in); return (sp != null && pd != null) ? a + sp - pd : a; }, 0);
  const expected = (state.stats && state.stats.open_expected_profit != null) ? state.stats.open_expected_profit
    : items.filter(x => !SOLD_STAGES.includes(x.stage) && x.stage !== "cancelled" && x.stage !== "voided").reduce((a, x) => a + (_num(x.expected_profit) || 0), 0);
  const neg = realised < 0;
  return `<div class="kstats">
    <div class="kstat live"><div class="k">Live listings</div><div class="n">${live.length}</div><div class="s">${liveValue ? "asking " + gbp(liveValue) : "on sale now"}</div></div>
    <div class="kstat collect ${ready ? "has" : ""}"><div class="k">To collect</div><div class="n">${ready}</div><div class="s">${esc(dlLine)}</div></div>
    <div class="kstat profit"><div class="k">Profit</div><div class="n ${neg ? "neg" : ""}">${neg ? "−" : ""}${gbp(Math.abs(realised))}</div><div class="s">${sold.length} sold · est. ${gbp(expected)} to come</div></div>
  </div>`;
}

function daysLabel(n) {
  if (n == null || n === "") return "";
  if (n === 0) return "today";
  if (n === 1) return "1 day";
  return n + " days";
}

function collectCodeBtn(it) {
  const code = (it.collect_code || "").trim();
  if (!code || (it.stage && it.stage !== "ready_to_collect")) return "";
  const until = it.collect_by ? ` · by ${it.collect_by}` : "";
  return `<button type="button" class="collect-code" data-copy="${esc(code)}" title="Tap to copy${esc(until)}">${esc(code)}</button>`;
}
function todoRow(it, detail) {
  const img = it.photo
    ? `<img class="thumb sm" src="${esc(it.photo)}" alt="" loading="lazy" referrerpolicy="no-referrer">`
    : `<div class="thumb sm ph">👟</div>`;
  const adv = it.advance || {};
  const btn = adv.action
    ? `<button type="button" class="primary todo-adv" data-sku="${esc(it.sku)}" data-action="${esc(adv.action)}">${esc(adv.label||"Update")}</button>`
    : "";
  const code = collectCodeBtn(it);
  // Row 1: thumbnail + item name / RT id / size. Row 2: code box (takes the width) with the button beside it
  // (it wraps underneath on very narrow screens).
  return `<div class="todo-row">
    <div class="todo-main">
      ${img}
      <button type="button" class="todo-open" data-sku="${esc(it.sku)}">
        <b>${esc(it.title || it.sku)}</b>
        <span class="muted">${esc([it.sku, it.size, detail].filter(Boolean).join(" · "))}</span>
      </button>
    </div>
    ${(code || btn) ? `<div class="todo-actions ${code ? "has-code" : ""}">${code}${btn}</div>` : ""}
  </div>`;
}
function renderTodo() {
  const t = state.todo || {};
  const ready = t.ready_to_collect || {count:0, oldest_wait_days:0, by_location:[], items:[]};
  const n = ready.count || 0;
  const oldest = ready.oldest_wait_days || 0;
  const locBlocks = (ready.by_location || []).map(g => `
    <div class="todo-loc">
      <div class="todo-loc-head"><b>${esc(g.location)}</b> <span>${g.count} · oldest ${esc(daysLabel(g.oldest_wait_days))}</span></div>
      ${(g.items||[]).map(it => todoRow(it, (it.wait_days!=null ? "waiting "+daysLabel(it.wait_days) : ""))).join("")}
    </div>`).join("");
  const groups = [
    {key:"not_sent", title:"Not sent yet", hint:"Seller hasn't shipped. Flagged after 3 days so you can chase or cancel on Vinted.",
     line: it => `${it.flag ? "Flag · " : ""}waiting ${daysLabel(it.wait_days)}${it.flag ? " — chase or cancel" : ""}`},
    {key:"arriving", title:"Arriving soon", hint:"On the way, with the expected date.",
     line: it => `${it.expected ? "expected "+it.expected : "date TBC"}${it.overdue ? " · overdue" : ""}`},
    {key:"to_list", title:"To list", hint:"Collected but not listed yet.",
     line: it => it.wait_days!=null ? "here "+daysLabel(it.wait_days) : ""},
    {key:"to_post", title:"Sold, needs posting", hint:"Sold — pack and post it.",
     line: it => it.sold_price!=null ? ("sold "+gbp(it.sold_price)) : (it.wait_days!=null ? daysLabel(it.wait_days) : "")},
    {key:"price_drop", title:"Listed over 14 days", hint:"Consider a price drop.",
     line: it => `listed ${daysLabel(it.wait_days)}${it.list_price!=null && it.list_price!=="" ? " · "+gbp(it.list_price) : ""}`},
  ];
  const rest = groups.map(g => {
    const block = t[g.key] || {count:0, items:[]};
    const items = block.items || [];
    return `<section class="card todo-group ${block.count?"":"is-empty"}">
      <h2>${esc(g.title)} <span class="todo-n">${block.count||0}</span></h2>
      <p class="hint">${esc(g.hint)}</p>
      ${items.length ? items.map(it => todoRow(it, g.line(it))).join("") : `<p class="muted">None.</p>`}
    </section>`;
  }).join("");
  return `<section class="todo">
    <div class="collect-hero ${n?"has":""}">
      <p class="collect-kicker">Ready to collect</p>
      <p class="collect-count">${n}</p>
      <p class="collect-sub">${n
        ? ("Oldest waiting " + daysLabel(oldest) + (ready.by_location && ready.by_location.length ? " · " + ready.by_location.length + (ready.by_location.length===1?" location":" locations") : ""))
        : "Nothing to collect right now"}</p>
      ${locBlocks}
    </div>
    ${rest}
  </section>`;
}

function itemCard(it) {
  const img = it.photo
    ? `<img class="thumb" src="${esc(it.photo)}" alt="" loading="lazy" referrerpolicy="no-referrer">`
    : `<div class="thumb ph">👟</div>`;
  const bits = [it.sku, it.size, it.colour, it.condition].filter(Boolean);
  const code = collectCodeBtn(it);
  const loc = (it.stage === "ready_to_collect" && (it.collect_location || it.pickup_location))
    ? `<span class="muted collect-loc">${esc(it.collect_location || it.pickup_location)}</span>` : "";
  return `<div class="item-wrap">
    <button type="button" class="item" data-sku="${esc(it.sku)}">
      ${img}
      <div class="meta">
        <b>${esc(it.title || it.model || it.sku)}</b>
        <span class="muted">${esc(bits.join(" · ") || it.sku)} · ${money(it.paid_all_in)}</span>
        <span class="pill st-${esc(it.stage||"")}">${esc(STAGE_LABEL[it.stage] || it.stage)}</span>
        ${loc}
      </div>
    </button>
    ${code}
  </div>`;
}

function itemForm(it, isNew) {
  const opt = STAGES.map(s => `<option value="${s}" ${it.stage===s?"selected":""}>${STAGE_LABEL[s]}</option>`).join("");
  const codeBanner = (it.stage === "ready_to_collect" && (it.collect_code || "").trim())
    ? `<div class="collect-banner">
         <p class="collect-kicker">Collection code</p>
         ${collectCodeBtn(it)}
         <p class="muted">${esc([it.collect_location || it.pickup_location, it.collect_by ? "collect by "+it.collect_by : ""].filter(Boolean).join(" · "))}</p>
       </div>` : "";
  return `<div class="card detail">
    <p class="muted">${isNew ? "New item" : esc(it.sku)}</p>
    ${codeBanner}
    ${it.photo ? `<img class="detail-photo" src="${esc(it.photo)}" alt="" referrerpolicy="no-referrer">` : ""}
    <label>Title</label><input id="f-title" value="${esc(it.title||"")}">
    <label>Model</label><input id="f-model" value="${esc(it.model||"")}">
    <label>Size</label><input id="f-size" value="${esc(it.size||"")}">
    <label>Style code <span class="muted">(tongue label / box, e.g. BD7632 — the Pricer needs it to match the exact colourway)</span></label><input id="f-style" value="${esc(it.style_code||"")}" autocapitalize="characters">
    <label>Colour</label><input id="f-colour" value="${esc(it.colour||"")}">
    <label>Condition</label><input id="f-cond" value="${esc(it.condition||"")}" placeholder="New / Very good / Good / Satisfactory">
    <label>Stage</label><select id="f-stage">${opt}</select>
    <label>Paid (all-in)</label><input id="f-paid" inputmode="decimal" value="${it.paid_all_in ?? ""}">
    <label>Expected profit</label><input id="f-profit" inputmode="decimal" value="${it.expected_profit ?? ""}">
    <label>List price</label><input id="f-list" inputmode="decimal" value="${it.list_price ?? ""}">
    <label>Shelf</label><input id="f-shelf" value="${esc(it.shelf||"")}">
    <label>Listing URL</label><input id="f-url" value="${esc(it.url||"")}">
    <label>Notes</label><textarea id="f-notes">${esc(it.notes||"")}</textarea>
    ${it.url ? `<p class="hint"><a href="${esc(it.url)}" target="_blank" rel="noopener">Open listing</a></p>` : ""}
    <div class="actions" style="margin-top:14px">
      <button type="button" class="primary" id="f-save">Save</button>
      <button type="button" class="ghost" id="f-back">Back</button>
    </div>
  </div>`;
}

function renderDashboard() {
  const s = state.stats || {};
  const c = s.counts || {};
  const st = state.status || {};
  return `
    ${renderKeyStats()}
    <div class="grid">
      <div class="card stat"><div class="k">Open items</div><div class="v">${s.total_open ?? "—"}</div></div>
      <div class="card stat"><div class="k">Open cost</div><div class="v">${gbp(s.open_cost)}</div></div>
      <div class="card stat"><div class="k">Expected profit</div><div class="v">${gbp(s.open_expected_profit)}</div></div>
      <div class="card stat"><div class="k">This week's buys</div><div class="v">${s.week_buys ?? "—"}</div></div>
      <div class="card stat"><div class="k">This week's spend</div><div class="v">${gbp(s.week_spend)}</div></div>
      <div class="card stat"><div class="k">Week expected</div><div class="v">${gbp(s.week_expected_profit)}</div></div>
    </div>
    <div class="card">
      <h2>By stage</h2>
      <p class="muted">${STAGES.map(x => `${STAGE_LABEL[x]} ${c[x]||0}`).join(" · ")}</p>
    </div>
    <div class="card">
      <h2>Finder</h2>
      <p>Status: <b class="status ${esc(st.status||"")}">${esc((st.status||"off"))}</b>
         · last check ${esc(st.last_check||"—")}</p>
    </div>`;
}

function renderFinder() {
  const d = state.status || {};
  const st = d.status || "off";
  const finds = d.recent_finds || [];
  const buys = d.week_buys || [];
  return `
    <div class="card fhero">
      <div class="fhero-top">
        <h2>Vinted finder</h2>
        <span class="fstat ${state.busy ? "busy" : esc(st)}"><i class="dot-live"></i>${state.busy ? (BUSY_TEXT[state.busy] || "Working…") : st === "running" ? "Running" : st === "paused" ? "Paused" : "Stopped"}</span>
      </div>
      ${toggleBtn({
        act: st === "off" ? "start" : "stop",
        id: "finder-toggle",
        state: state.busy ? "busy" : st === "off" ? "off" : "on",
        offText: "Start", onText: "Stop",
        busyText: BUSY_TEXT[state.busy] || "Working…",
        offSub: "Finder is stopped",
        onSub: st === "paused" ? "Paused — checks are skipped" : "Running — checking Vinted",
        busySub: "This can take a few seconds"
      })}
      <div class="fsec">
        ${st === "paused" ? `<button type="button" class="resume" data-act="resume" ${state.busy ? "disabled" : ""}>Resume checks</button>`
          : st === "running" ? `<button type="button" data-act="pause" ${state.busy ? "disabled" : ""}>Pause</button>` : ""}
        <button type="button" data-act="restart" ${state.busy ? "disabled" : ""}>Update / Restart</button>
      </div>
      <div class="grid">
        <div class="stat"><div class="k">Status</div><div class="v status ${esc(st)}">${esc(st)}</div></div>
        <div class="stat"><div class="k">Last check</div><div class="v" style="font-size:1rem">${esc(d.last_check||"—")}</div></div>
        <div class="stat"><div class="k">Next check</div><div class="v" style="font-size:1rem">${esc(d.next_check||"—")}</div></div>
        <div class="stat"><div class="k">CPU / RAM</div><div class="v" style="font-size:1rem">${d.cpu_pct==null?"—":d.cpu_pct.toFixed(1)+"%" } · ${d.ram_mb==null?"—":d.ram_mb.toFixed(0)+" MB"}</div></div>
      </div>
      <p class="hint" id="finder-msg">Pause skips checks. Stop leaves this app running so you can still use the tracker.</p>
      <div class="lm">
        <h2>Laptop mode</h2>
        <p class="hint">When this is on, a find pops up a Windows notification and opens the Vinted listing in a tiled window (up to four). Older windows close to make room, unless you are using one. It never clicks Buy or messages sellers.</p>
        ${laptopModeToggleHtml({ id: "lm-toggle" })}
        <div class="lm-opts">
          <label><input type="checkbox" id="lm-toasts"> Pop-up notifications</label>
          <label><input type="checkbox" id="lm-quiet"> Quiet (no sound)</label>
        </div>
      </div>
    </div>
    <div class="card">
      <h2>This week's buys</h2>
      <div class="find">
        ${buys.length ? buys.map(b => `<div class="buy-row">${b.photo ? `<img class="thumb sm" src="${esc(b.photo)}" alt="" loading="lazy" referrerpolicy="no-referrer">` : `<div class="thumb sm"></div>`}<div>${b.sku ? `<a href="#tracker" data-open-sku="${esc(b.sku)}">${esc(b.sku)}</a> · ` : ""}${linkOrText(b.url, b.title)} · ${money(b.paid_all_in)}</div></div>`).join("") : "<p class='hint'>No buys logged this week.</p>"}
      </div>
    </div>
    <div class="card">
      <h2>Recent finds</h2>
      <div class="find">
        ${finds.length ? finds.map(findRow).join("") : "<p class='hint'>No finds yet.</p>"}
      </div>
    </div>`;
}

function linkOrText(url, text) {
  if (!url) return esc(text || "");
  return `<a class="title" href="${esc(url)}" target="_blank" rel="noopener">${esc(text || "Open")}</a>`;
}
function badgeHtml(badges) {
  return (badges || []).map(b => `<span class="badge ${esc(b.id)}">${esc(b.label)}</span>`).join("");
}
function dealPrices(x) {
  const allIn = x.all_in ?? x.paid_all_in;
  const profit = x.profit ?? x.expected_profit;
  const roi = (x.roi == null || x.roi === "") ? "" : ` (${Math.round(Number(x.roi) * 100)}% ROI)`;
  const profitBit = (profit == null || profit === "") ? "" : `${Number(profit) >= 0 ? "+" : "−"}${gbp(Math.abs(Number(profit)))}${roi}`;
  const parts = [];
  if (x.price != null && x.price !== "") parts.push(money(x.price));
  if (allIn != null && allIn !== "") parts.push(`all-in ${money(allIn)}`);
  if (x.resale != null && x.resale !== "") parts.push(`resale ${money(x.resale)}`);
  if (profitBit) parts.push(profitBit);
  return parts.join(" · ");
}
function findRow(x) {
  const sku = x.sku ? `<a href="#tracker" data-open-sku="${esc(x.sku)}">${esc(x.sku)}</a>` : "";
  const co = (x.id || x.url)
    ? `<button type="button" class="co" data-co-id="${esc(x.id||"")}" data-co-url="${esc(x.url||"")}">Checkout on laptop</button>`
    : "";
  const add = (!x.sku && (x.id || x.url))
    ? `<button type="button" class="add-tr" data-id="${esc(x.id||"")}" data-url="${esc(x.url||"")}" data-title="${esc(x.title||"")}" data-price="${esc(x.all_in ?? x.price ?? "")}" data-profit="${esc(x.profit??"")}" data-model="${esc(x.model||"")}" data-photo="${esc(x.photo||"")}" data-size="${esc(x.size||"")}" data-colour="${esc(x.colour||"")}" data-condition="${esc(x.condition||"")}">Add to tracker</button>`
    : "";
  const img = x.photo
    ? `<img class="thumb" src="${esc(x.photo)}" alt="" loading="lazy" referrerpolicy="no-referrer">`
    : `<div class="thumb"></div>`;
  const facts = [x.size, x.colour, x.condition].filter(Boolean).join(" · ");
  const badges = badgeHtml(x.badges);
  return `<article class="find-card">
    ${img}
    <div class="meta">
      <div>${linkOrText(x.url, x.title)}</div>
      <div class="model">${esc(x.model || "")}</div>
      <div class="muted facts">${esc(facts)}</div>
      <div class="prices">${dealPrices(x)}</div>
      <div class="badges">${badges}${sku ? " "+sku : ""} <span class="muted posted">${esc(x.posted||"")}</span></div>
      <div class="row-actions">${co}${add}</div>
    </div>
  </article>`;
}

function renderSettings() {
  const pinSet = !!(state.auth && state.auth.pin_set);
  const t = state.tunnel || {};
  const log = state.changelog || {};
  const entries = (log.entries || []).map(e => {
    const bullets = (e.bullets || []).map(b => `<li>${esc(b)}</li>`).join("");
    const rb = e.rollback ? `<p class="rb">Undo: ${esc(e.rollback)}</p>` : "";
    return `<article class="log-entry">
      <h3>${esc(e.version)}</h3>
      <p class="muted">${esc(e.when || "")}</p>
      <ul>${bullets}</ul>
      ${rb}
    </article>`;
  }).join("") || `<p class="hint">No updates listed yet.</p>`;
  return `
    <div class="card" id="updates">
      <h2>Updates</h2>
      <p class="hint">What changed on the finder and tracker, newest first. Times are Europe/London.</p>
      ${entries}
    </div>
    <div class="card">
      <h2>PIN</h2>
      <p class="hint">${pinSet ? "A PIN is set. It is required on this laptop and on the phone link." : "Set a PIN before starting the phone link."}</p>
      <label style="display:block;margin-top:10px">${pinSet?"Current PIN":"New PIN"}</label>
      <input id="s-pin-cur" type="password" inputmode="numeric" maxlength="32">
      ${pinSet ? `<label style="display:block;margin-top:10px">New PIN</label><input id="s-pin-new" type="password" inputmode="numeric" maxlength="32">` : ""}
      <div class="actions" style="margin-top:12px">
        <button type="button" class="primary" id="s-pin-save">${pinSet?"Change PIN":"Set PIN"}</button>
      </div>
    </div>
    <div class="card">
      <h2>Phone link</h2>
      <p class="hint">${t.stable
        ? "Set a PIN first, then tap Start link. Anyone with the link still needs your PIN. This address stays the same after a restart. The first time you open it in a browser (and maybe once a week) you may see an ngrok warning — tap Visit, then continue. The home-screen app should keep working after that."
        : "Set a PIN first, then tap Start link — that installs the helper if needed and turns the phone link on. Anyone with the link still needs your PIN. If the laptop sleeps, the address can change; the app will restart the link, show the new one here, and post it to your Discord log channel."}</p>
      <p>${t.running ? (t.url ? `<a href="${esc(t.url)}" target="_blank" rel="noopener">${esc(t.url)}</a>` : "Starting…") : "Off"}</p>
      <div class="actions" style="margin-top:12px">
        ${t.installed ? "" : `<button type="button" id="s-tun-install">Install tunnel helper</button>`}
        <button type="button" class="primary" id="s-tun-start" ${t.running?"disabled":""}>Start link</button>
        <button type="button" id="s-tun-stop" ${t.running?"":"disabled"}>Stop link</button>
        <button type="button" id="s-tun-copy" ${t.url?"":"disabled"}>Copy link</button>
      </div>
    </div>
    <div class="card">
      <h2>Add to Home Screen</h2>
      <p class="hint">On your phone, open the phone link${t.stable ? ", tap Visit if you see a warning page," : ""} enter your PIN, then use the browser menu: <b>Add to Home Screen</b> (Safari) or <b>Install app</b> (Chrome). That is this same app — not a second server.</p>
    </div>
    <div class="card">
      <h2>Sign out</h2>
      <button type="button" id="s-logout">Sign out on this device</button>
    </div>`;
}


/* ---------------- Pricer (advice only: never lists, messages or buys) ---------------- */
const PR_LABEL = { PRICED:"Priced", CHECK:"Check", INSUFFICIENT:"Insufficient data", NO_DATA:"No data yet" };
function prMoney(n){ return (n === null || n === undefined) ? "—" : "£" + Number(n).toFixed(2); }
function renderPricer() {
  const rep = state.pricer || {};
  const items = rep.items || [];
  const run = rep.run || {};
  const c = rep.counts || {};
  const bo = rep.backoff || {};
  const order = {PRICED:0, INSUFFICIENT:1, NO_DATA:2, CHECK:3};
  const rows = items.slice().sort((a,b) => (order[a.status]??9) - (order[b.status]??9));
  const opts = items.map(x => `<option value="${esc(x.sku)}">${esc(x.sku)} · ${esc((x.title||"").slice(0,40))}</option>`).join("");
  const off = state.offerOut;
  return `
    <div class="card">
      <h2>Shoe pricer</h2>
      <p class="muted">Real eBay UK <b>sold</b> prices for the exact model, colourway (style code) and size. Vinted doesn't publish sold prices, so it is never used as sold data. Pairs without a style code or size are marked <b>Check</b> instead of guessed.</p>
      <p class="muted">Last run: ${esc(rep.generated_at || "never")} · Priced ${c.PRICED||0} · Check ${c.CHECK||0} · Insufficient ${c.INSUFFICIENT||0} · No data ${c.NO_DATA||0}${rep.blocked ? " · " + esc(rep.blocked) : ""}${bo.active ? " · eBay back-off until " + esc(bo.until||"") : ""}</p>
      <div class="actions" style="margin-top:10px">
        <button type="button" class="primary" id="pr-run" ${run.running ? "disabled" : ""}>${run.running ? "Pricing… (about 10 s per search)" : "Price all stock"}</button>
      </div>
    </div>
    <div class="card" style="margin-top:10px">
      <h2>Got an offer?</h2>
      <div class="pr-offer">
        <select id="pr-sku"><option value="">Pick the pair…</option>${opts}</select>
        <input id="pr-amt" inputmode="decimal" placeholder="Offer £">
        <input id="pr-list" inputmode="decimal" placeholder="Your list price £ (optional)">
        <button type="button" class="primary" id="pr-offer-go">Check offer</button>
      </div>
      ${off ? `<p class="pr-verdict"><span class="vbadge ${esc(off.verdict)}">${esc(off.verdict)}${off.verdict==="COUNTER" ? " £"+Number(off.counter).toFixed(2) : ""}</span> ${esc(off.reason||"")}</p>` : ""}
      <p class="hint">Advice only — the app never replies to buyers.</p>
    </div>
    ${rows.length ? rows.map(prCard).join("") : `<p class="hint">No pricing run yet. Tap “Price all stock”.</p>`}`;
}
function prCard(r) {
  const st = r.stats || {}, rec = r.rec || {}, id = r.identity || {};
  const open = !!state.prOpen[r.sku];
  let body = "";
  if (r.status === "PRICED") {
    const rows = (rec.profit_rows||[]).map(x => `<tr><td>${esc(x.label)}</td><td>${prMoney(x.price)}</td><td>${prMoney(x.net)}</td><td>${prMoney(x.profit)}</td></tr>`).join("");
    const used = (r.comps||[]).filter(x => x.use).sort((a,b) => (b.sold_date||"").localeCompare(a.sold_date||""));
    const comps = used.map(x => `<div>${prMoney(x.price)} · ${esc(x.sold_date || "date n/a")} · ${x.url ? `<a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.title)}</a>` : esc(x.title)} <span class="muted">${esc(x.match||"")}</span></div>`).join("");
    const exc = Object.entries(r.excluded||{}).map(([k,v]) => `${esc(k)} ${v}`).join(" · ");
    body = `
      <div class="pr-prices">
        <div><div class="k">List on Vinted</div><div class="v">${prMoney(rec.vinted_list)}</div><div class="s">room for offers</div></div>
        <div><div class="k">Target sale</div><div class="v">${prMoney(rec.target)}</div><div class="s">sold median ${prMoney(st.median)}</div></div>
        <div><div class="k">Min accept</div><div class="v">${prMoney(rec.min_accept)}</div><div class="s">quick sale ${prMoney(rec.quick_sale)}</div></div>
      </div>
      <p class="muted">${st.n_exact} exact comps (${st.n} used, effective ${st.effective_n}) · sold ${esc(st.date_from||"?")} → ${esc(st.date_to||"?")} · IQR ${prMoney(st.p25)}–${prMoney(st.p75)} · trend ${esc((st.trend||{}).label||"")}</p>
      ${(rec.staleness||{}).action ? `<p><b>${esc(rec.staleness.action)}</b></p>` : ""}
      ${(rec.notes||[]).map(n => `<p class="muted">${esc(n)}</p>`).join("")}
      ${(r.warnings||[]).map(n => `<p class="muted">⚠ ${esc(n)}</p>`).join("")}
      <details class="pr-more" ${open ? "open" : ""} data-sku="${esc(r.sku)}"><summary>Profit at each price, eBay, comps</summary>
        <table class="pr-tbl"><tr><th>Price point</th><th>Price</th><th>You get</th><th>Profit</th></tr>${rows}</table>
        <p class="muted">${esc(rec.condition_note||"")}. Cost ${prMoney(rec.cost)}. eBay assumes ${esc(((state.pricer||{}).config||{}).ebay ? state.pricer.config.ebay.seller_type : "business")} seller fees and estimated postage.</p>
        <div class="pr-comps">${comps}</div>
        ${exc ? `<p class="muted">Excluded: ${exc}</p>` : ""}
      </details>`;
  } else if (r.status === "CHECK") {
    body = `<p class="muted">${esc((id.reasons||[]).join("; "))}</p>
      ${r.ask ? `<p><b>${esc(r.ask)}</b></p>` : ""}
      ${(id.candidates||[]).length ? `<p class="muted">Candidates: ${esc(id.candidates.join(", "))}</p>` : ""}`;
  } else {
    const src = (r.sources||[]).map(s => `${esc(s.query)}: ${s.raw_results} results${s.reason ? " — " + esc(s.reason) : ""}${s.url ? ` · <a href="${esc(s.url)}" target="_blank" rel="noopener">eBay sold</a>` : ""}`).join("<br>");
    body = `<p class="muted">${esc(r.headline||"")}</p><p class="muted">${src}</p>`;
  }
  return `<div class="card pr-item">
    <div class="pr-head"><div><b>${esc(r.title||r.sku)}</b><p class="muted">${esc([r.sku, r.size ? "UK " + r.size : "", r.style_code, r.list_price ? "listed " + prMoney(r.list_price) : "", "cost " + prMoney(r.cost)].filter(Boolean).join(" · "))}</p></div>
    <span class="vbadge ${esc(r.status)}">${esc(PR_LABEL[r.status]||r.status)}</span></div>
    ${body}
  </div>`;
}
function bindPricer() {
  const run = document.getElementById("pr-run");
  if (run) run.addEventListener("click", async () => {
    run.disabled = true;
    const d = await api("/api/pricer/run", {method:"POST", body:{fetch:true}});
    toast(d.message || "Pricing started.");
    const poll = async () => {
      const rep = await api("/api/pricer/report").catch(() => null);
      if (rep) state.pricer = rep;
      if (rep && rep.run && rep.run.running && state.tab === "pricer") { setTimeout(poll, 5000); return; }
      if (state.tab === "pricer") render();
    };
    setTimeout(poll, 3000);
  });
  const go = document.getElementById("pr-offer-go");
  if (go) go.addEventListener("click", async () => {
    const sku = val("pr-sku"), amt = parseFloat(val("pr-amt")), lp = val("pr-list");
    if (!sku || isNaN(amt)) { toast("Pick the pair and enter the offer."); return; }
    const d = await api("/api/pricer/offer", {method:"POST", body:{sku, amount:amt, list_price: lp ? parseFloat(lp) : null}});
    if (d.verdict) { state.offerOut = d; render(); } else toast(d.message || "Could not check the offer.");
  });
  document.querySelectorAll("details.pr-more").forEach(el => el.addEventListener("toggle", () => { state.prOpen[el.dataset.sku] = el.open; }));
}

function formPayload() {
  return {
    title: val("f-title"), model: val("f-model"), size: val("f-size"),
    style_code: val("f-style").trim().toUpperCase(), colour: val("f-colour"), condition: val("f-cond"),
    stage: val("f-stage"), paid_all_in: val("f-paid"), expected_profit: val("f-profit"),
    list_price: val("f-list"), shelf: val("f-shelf"), url: val("f-url"), notes: val("f-notes"),
  };
}
function val(id){ const e = document.getElementById(id); return e ? e.value : ""; }

function bindView() {
  const root = view();
  if (state.tab === "pricer") bindPricer();
  root.querySelectorAll("[data-filter]").forEach(b => b.addEventListener("click", () => {
    state.filter = b.dataset.filter; render();
  }));
  const q = document.getElementById("q");
  if (q) q.addEventListener("input", () => { state.q = q.value; });
  if (q) q.addEventListener("change", () => { state.q = q.value; render(); });
  root.querySelectorAll(".item[data-sku], .todo-open[data-sku]").forEach(b => b.addEventListener("click", () => { state.sku = b.dataset.sku; render(); }));
  root.querySelectorAll(".collect-code").forEach(b => b.addEventListener("click", async (ev) => {
    ev.preventDefault(); ev.stopPropagation();
    const code = b.dataset.copy || b.textContent.trim();
    if (!code) return;
    try { await navigator.clipboard.writeText(code); toast("Code copied."); }
    catch { toast(code); }
  }));
  root.querySelectorAll(".todo-adv").forEach(b => b.addEventListener("click", async (ev) => {
    ev.preventDefault(); ev.stopPropagation();
    b.disabled = true;
    const d = await api("/api/tracker/item/" + encodeURIComponent(b.dataset.sku) + "/advance", {
      method:"POST", body:{ action: b.dataset.action }
    });
    if (d.ok) {
      toast(d.item && d.item.sku ? (STAGE_LABEL[d.item.stage] || "Updated") + " · " + d.item.sku : "Updated");
      if (d.todo) state.todo = d.todo;
      await refreshTab();
    } else {
      toast(d.message || "Could not update.");
      b.disabled = false;
    }
  }));
  const back = document.getElementById("f-back");
  if (back) back.addEventListener("click", () => { state.sku = null; render(); });
  const save = document.getElementById("f-save");
  if (save) save.addEventListener("click", async () => {
    const body = formPayload();
    const isNew = state.sku === "new";
    const d = await api(isNew ? "/api/tracker/items" : "/api/tracker/item/" + encodeURIComponent(state.sku), {
      method: isNew ? "POST" : "PATCH", body
    });
    if (d.ok || d.sku) { toast("Saved " + (d.item && d.item.sku || d.sku || "")); state.sku = null; refreshTab(); }
    else toast(d.message || "Could not save.");
  });
  const tbox = document.getElementById("lm-toasts");
  const qbox = document.getElementById("lm-quiet");
  if (tbox) tbox.addEventListener("change", () => patchLaptopMode({toasts: tbox.checked}));
  if (qbox) qbox.addEventListener("change", () => patchLaptopMode({quiet: qbox.checked}));
  root.querySelectorAll("[data-act]").forEach(b => b.addEventListener("click", async () => {
    const act = b.dataset.act;
    if (act === "laptop-mode") { await toggleLaptopMode(); return; }
    if (state.busy) return;
    const spec = FINDER_ACT[act] || { label: "Working…", want: null, done: "Done.", timeout: "That action timed out." };
    // Amber "Starting… / Stopping…" state on the one toggle and the header chip while we wait.
    state.busy = act;
    render();
    const msg = () => document.getElementById("finder-msg");
    const say = (t) => { const m = msg(); if (m) m.textContent = t; };
    say(spec.label);
    toast(spec.label, "pending");
    try {
      const d = await api("/api/" + act, { method:"POST" });
      if (!d.ok) {
        const text = d.message || ("Could not " + act + " the finder.");
        say(text);
        toast(text, "err");
        return;
      }
      if (d.status) setFinderStatusLive(d.status);
      if (spec.want && d.status !== spec.want) {
        const st = await waitForFinderStatus(spec.want, 25000);
        if (st.timeout) {
          say(spec.timeout);
          toast(spec.timeout, "err");
          return;
        }
      }
      const text = d.message || spec.done;
      say(text);
      toast(text, "ok");
    } catch (err) {
      const text = (err && err.message === "auth")
        ? "Enter your PIN to start or stop the finder."
        : "Could not reach the app on the laptop. If this machine was asleep, wait for it to wake and try Start again.";
      say(text);
      toast(text, "err");
    } finally {
      state.busy = null;
      await refreshTab();
    }
  }));
  root.querySelectorAll("button.co").forEach(b => b.addEventListener("click", async () => {
    b.disabled = true;
    const d = await api("/api/checkout", { method:"POST", body:{ id: b.dataset.coId||"", url: b.dataset.coUrl||"" } });
    toast(d.message || "Checkout");
    b.disabled = false;
  }));
  root.querySelectorAll("button.add-tr").forEach(b => b.addEventListener("click", async () => {
    b.disabled = true;
    const d = await api("/api/tracker/from-find", { method:"POST", body:{
      listing_id: b.dataset.id, url: b.dataset.url, title: b.dataset.title,
      paid_all_in: b.dataset.price, expected_profit: b.dataset.profit, model: b.dataset.model,
      photo: b.dataset.photo, size: b.dataset.size, colour: b.dataset.colour, condition: b.dataset.condition
    }});
    toast(d.sku ? ("Added " + d.sku) : (d.message || "Added."));
    await refreshTab();
  }));
  root.querySelectorAll("[data-open-sku]").forEach(a => a.addEventListener("click", (ev) => {
    ev.preventDefault();
    state.sku = a.dataset.openSku;
    history.replaceState(null,"","#tracker");
    setTab("tracker");
    state.sku = a.dataset.openSku;
    render();
  }));
  const pinSave = document.getElementById("s-pin-save");
  if (pinSave) pinSave.addEventListener("click", async () => {
    const cur = val("s-pin-cur"), neu = val("s-pin-new");
    const path = (state.auth && state.auth.pin_set) ? "/api/auth/change" : "/api/auth/setup";
    const body = (state.auth && state.auth.pin_set) ? { pin: cur, new_pin: neu } : { pin: cur };
    const d = await api(path, { method:"POST", body });
    toast(d.message || (d.ok ? "PIN saved." : "Could not save PIN."));
    refreshTab();
  });
  const tunI = document.getElementById("s-tun-install");
  if (tunI) tunI.addEventListener("click", async () => { tunI.disabled = true; toast((await api("/api/tunnel/install", {method:"POST"})).message); refreshTab(); });
  const tunS = document.getElementById("s-tun-start");
  if (tunS) tunS.addEventListener("click", async () => { tunS.disabled = true; toast((await api("/api/tunnel/start", {method:"POST"})).message); refreshTab(); });
  const tunT = document.getElementById("s-tun-stop");
  if (tunT) tunT.addEventListener("click", async () => { toast((await api("/api/tunnel/stop", {method:"POST"})).message); refreshTab(); });
  const tunC = document.getElementById("s-tun-copy");
  if (tunC) tunC.addEventListener("click", async () => {
    const url = state.tunnel && state.tunnel.url;
    if (url) { try { await navigator.clipboard.writeText(url); toast("Link copied."); } catch { toast(url); } }
  });
  const lo = document.getElementById("s-logout");
  if (lo) lo.addEventListener("click", async () => { await api("/api/auth/logout", {method:"POST"}); showLock("Enter your PIN"); });
}

boot();
setInterval(() => { if (!document.getElementById("app").classList.contains("hidden")) refreshTab(); }, 15000);


// A thumbnail that fails to load (expired Vinted CDN link) becomes a neutral placeholder instead of a black box.
document.addEventListener("error", (ev) => {
  const el = ev.target;
  if (el && el.tagName === "IMG" && el.classList.contains("thumb")) {
    const ph = document.createElement("div");
    ph.className = el.className + " ph";
    ph.textContent = "👟";
    el.replaceWith(ph);
  }
}, true);
