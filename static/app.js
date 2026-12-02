// Folio — the page. Reads /api/library once, then /api/status, and draws
// the hero, the shelf tabs, the shelves and a detail dialog. Every launch
// goes through POST /api/open, which only knows project ids, never commands.

const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const ICON = {
  play: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 4.5v15l13-7.5z" fill="currentColor"/></svg>',
  repo: '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M12 2a10 10 0 0 0-3.16 19.49c.5.09.68-.22.68-.48v-1.7c-2.78.6-3.37-1.34-3.37-1.34-.45-1.16-1.11-1.47-1.11-1.47-.91-.62.07-.6.07-.6 1 .07 1.53 1.03 1.53 1.03.9 1.52 2.34 1.08 2.91.83.09-.65.35-1.08.63-1.33-2.22-.25-4.55-1.11-4.55-4.94 0-1.09.39-1.98 1.03-2.68-.1-.25-.45-1.27.1-2.65 0 0 .84-.27 2.75 1.02a9.6 9.6 0 0 1 5 0c1.91-1.3 2.75-1.02 2.75-1.02.55 1.38.2 2.4.1 2.65.64.7 1.03 1.59 1.03 2.68 0 3.84-2.34 4.68-4.57 4.93.36.31.68.92.68 1.85v2.74c0 .27.18.58.69.48A10 10 0 0 0 12 2z"/></svg>',
  term: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="2.5" y="4" width="19" height="16" rx="2.5" fill="none" stroke="currentColor" stroke-width="2"/><path d="m6.5 9 3 3-3 3M12 15h5" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  agent: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3l1.9 4.6L18.5 9.5l-4.6 1.9L12 16l-1.9-4.6L5.5 9.5l4.6-1.9z" fill="currentColor"/><path d="M18.5 15l.9 2.1 2.1.9-2.1.9-.9 2.1-.9-2.1-2.1-.9 2.1-.9z" fill="currentColor"/></svg>',
  files: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 6.5A1.5 1.5 0 0 1 4.5 5H9l2 2h8.5A1.5 1.5 0 0 1 21 8.5v9a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 17.5z" fill="none" stroke="currentColor" stroke-width="2"/></svg>',
  more: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="5" cy="12" r="2" fill="currentColor"/><circle cx="12" cy="12" r="2" fill="currentColor"/><circle cx="19" cy="12" r="2" fill="currentColor"/></svg>',
  install: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="3" width="7" height="7" rx="1.5" fill="none" stroke="currentColor" stroke-width="2"/><rect x="14" y="3" width="7" height="7" rx="1.5" fill="none" stroke="currentColor" stroke-width="2"/><rect x="3" y="14" width="7" height="7" rx="1.5" fill="none" stroke="currentColor" stroke-width="2"/><path d="M17.5 14v7M14 17.5h7" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>',
  link: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>',
};

const state = { lib: null, status: {}, shelf: localStorage.getItem("folio.shelf") || "all", q: "", hero: 0, lastFocus: null };

// ── theme ───────────────────────────────────────────────────────────────
function applyTheme(theme) {
  const c = theme?.colors || {};
  const r = document.documentElement.style;
  const set = (v, k) => c[k] && r.setProperty(v, c[k]);
  set("--bg", "background"); set("--bg2", "lighter_background"); set("--fg", "foreground");
  set("--fg-dim", "dark_foreground"); set("--muted", "muted"); set("--accent", "accent");
  set("--flame", "bright_yellow"); set("--ok", "green"); set("--warn", "yellow"); set("--bad", "red");
  if (c.mode) document.documentElement.dataset.mode = c.mode;
  $(".ground-img").style.backgroundImage = "url('/bg')";
  const chip = $("#theme-chip");
  chip.textContent = theme?.name || "theme unknown";
}

// ── words ───────────────────────────────────────────────────────────────
function ago(iso) {
  if (!iso) return null;
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (!isFinite(s)) return null;
  const f = (n, u) => `${Math.floor(n)} ${u}${Math.floor(n) === 1 ? "" : "s"} ago`;
  if (s < 3600) return s < 120 ? "just now" : f(s / 60, "minute");
  if (s < 86400) return f(s / 3600, "hour");
  if (s < 86400 * 45) return f(s / 86400, "day");
  if (s < 86400 * 400) return f(s / (86400 * 30), "month");
  return f(s / (86400 * 365), "year");
}

function touched(p) {
  // Unknown is not zero: say which kind of not-knowing it is.
  if (!p.path) return { text: "no checkout listed", unknown: true };
  if (!p.git) return { text: "not on this machine", unknown: true };
  if (p.git.git === false) return { text: "not a git checkout", unknown: true };
  const a = ago(p.git.last_commit_at);
  return a ? { text: `touched ${a}` } : { text: "no commit read", unknown: true };
}

function statusOf(p) {
  if (!p.site) return { state: "nosite", label: "No site" };
  const s = state.status[p.id];
  if (s === undefined) return { state: "unknown", label: "Checking" };
  if (s === null) return { state: "unknown", label: "Not checked" };
  const code = s.code ? ` · ${s.code}` : "";
  return {
    up: { state: "up", label: "Live" },
    redirect: { state: "redirect", label: `Redirects${code}` },
    gated: { state: "gated", label: "Behind login" },
    down: { state: "down", label: `Down${code}` },
    unreachable: { state: "unreachable", label: "Unreachable" },
    local: { state: "local", label: "On this machine" },
    missing: { state: "missing", label: "File missing" },
  }[s.state] || { state: "unknown", label: s.state };
}

const statusHTML = (p) => { const s = statusOf(p); return `<span class="status" data-status-for="${esc(p.id)}" data-state="${s.state}"><i></i>${esc(s.label)}</span>`; };

function monogram(name) {
  const words = name.replace(/[^\p{L}\p{N} ]/gu, " ").split(/\s+/).filter(Boolean);
  return (words.length > 1 ? words[0][0] + words[1][0] : (words[0] || "?").slice(0, 2)).toUpperCase();
}
const logoHTML = (p) => `<span class="logo-box">${p.logo ? `<img src="${esc(p.logo)}" alt="" loading="lazy">` : `<span class="mono">${esc(monogram(p.name))}</span>`}</span>`;
const artHTML = (p, eager) => p.art ? `<img class="art" src="${esc(p.art)}" alt="" ${eager ? "" : 'loading="lazy"'} decoding="async">` : "";
const cap = (s) => s ? s[0].toUpperCase() + s.slice(1) : s;
const agentName = () => state.lib?.launch?.agent || null;
const accentOf = (p) => p.colors?.accent || "var(--accent)";
function onAccent(hex) {
  // Dark text on a pale accent, white on a deep one (WCAG relative luminance).
  const m = /^#?([0-9a-f]{6})$/i.exec(hex || "");
  if (!m) return "#fff";
  const [r, g, b] = [0, 2, 4].map((i) => { const c = parseInt(m[1].slice(i, i + 2), 16) / 255; return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4; });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.32 ? "#15130f" : "#fff";
}
const accentStyle = (p) => `--ca:${esc(accentOf(p))};--on-ca:${onAccent(p.colors?.accent)}`;

function buttonsHTML(p, { compact } = {}) {
  // The primary button is the best way in: the site, else the repo, else the
  // checkout. A greyed-out Play on a project with no site reads as broken.
  const primary = p.site ? "play" : p.repo ? "repo" : p.path_exists ? "terminal" : null;
  const spec = {
    play: { icon: ICON.play, label: "Play", ok: !!p.site, title: p.site ? `Open ${p.site} as an app window` : "No site" },
    repo: { icon: ICON.repo, label: "Repo", ok: !!p.repo, title: p.repo ? `Open ${p.repo} on GitHub` : "No GitHub repository known" },
    terminal: { icon: ICON.term, label: "Terminal", ok: !!p.path_exists, title: p.path_exists ? `Terminal Delight in ${p.path}` : "No checkout on this machine" },
  };
  const agent = agentName();
  spec.agent = { icon: ICON.agent, label: agent ? cap(agent) : "Agent", ok: !!p.path_exists && !!agent,
    title: !p.path_exists ? "No checkout on this machine" : agent ? `Start ${agent} in ${p.path}` : "No default agent: omarchy default agent <name>" };
  const b = [];
  for (const act of ["play", "repo", "terminal", "agent"]) {
    const s = spec[act];
    if (act === primary) { b.unshift(`<button class="btn play" data-act="${act}" title="${esc(s.title)}">${s.icon}${s.label}</button>`); continue; }
    if (act === "play") continue; // no site: no Play button at all
    b.push(`<button class="btn ${compact ? "icon" : ""}" data-act="${act}" ${s.ok ? "" : "disabled"} title="${esc(s.title)}" aria-label="${esc(s.title)}">${s.icon}${compact ? "" : s.label}</button>`);
  }
  if (compact) b.push(`<button class="btn icon" data-act="detail" title="Everything about ${esc(p.name)}" aria-label="Everything about ${esc(p.name)}">${ICON.more}</button>`);
  return `<div class="actions">${b.join("")}</div>`;
}

// ── filtering ───────────────────────────────────────────────────────────
function matches(p) {
  if (state.shelf !== "all" && p.shelf !== state.shelf) return false;
  if (!state.q) return true;
  const hay = [p.name, p.tagline, p.site, p.repo, p.theme, p.shelf, ...(p.tags || []), ...(p.links || []).map((l) => l.label)].join(" ").toLowerCase();
  return state.q.toLowerCase().split(/\s+/).filter(Boolean).every((w) => hay.includes(w));
}

// ── render ──────────────────────────────────────────────────────────────
function renderTabs() {
  const { shelves, projects } = state.lib;
  const n = (id) => projects.filter((p) => id === "all" || p.shelf === id).length;
  const tabs = [{ id: "all", name: "All" }, ...shelves];
  $("#tabs").innerHTML = tabs.map((s) => `<button class="tab" data-shelf="${esc(s.id)}" aria-pressed="${state.shelf === s.id}">${esc(s.name)}<span class="n">${n(s.id)}</span></button>`).join("");
}

function featured() { return state.lib.projects.filter((p) => p.featured); }

function renderHero() {
  const list = featured();
  const el = $("#hero");
  if (!list.length || state.q || state.shelf !== "all") { el.hidden = true; return; }
  el.hidden = false;
  state.hero = (state.hero + list.length) % list.length;
  const p = list[state.hero];
  const t = touched(p);
  const shelf = state.lib.shelves.find((s) => s.id === p.shelf);
  el.style.setProperty("--ca", accentOf(p));
  el.style.setProperty("--on-ca", onAccent(p.colors?.accent));
  el.innerHTML = `
    <div class="hero-stage" data-id="${esc(p.id)}">
      <div class="hero-art">${artHTML(p, true)}<div class="shade"></div>
        <div class="badge">${logoHTML(p)}<strong>${esc(p.name)}</strong></div></div>
      <div class="hero-info">
        <span class="kicker">Featured · ${esc(shelf?.name || p.shelf)}</span>
        <h2>${esc(p.name)}</h2>
        <p class="tag">${esc(p.tagline || "")}</p>
        <div>${statusHTML(p)}</div>
        <dl class="facts">
          <dt>Site</dt><dd>${p.site ? esc(p.site.replace(/^https?:\/\//, "")) : '<span class="unknown">none</span>'}</dd>
          <dt>Repo</dt><dd>${p.repo ? esc(p.repo) : '<span class="unknown">none known</span>'}</dd>
          <dt>Checkout</dt><dd${t.unknown ? ' class="unknown"' : ""}>${esc(t.text)}</dd>
          <dt>Wears</dt><dd>${p.theme ? esc(p.theme) : '<span class="unknown">no theme</span>'}</dd>
        </dl>
        ${(p.links || []).length ? `<div class="hero-links">${p.links.map((l, i) => `<button class="btn" data-act="link" data-index="${i}">${ICON.link}${esc(l.label)}</button>`).join("")}</div>` : ""}
        ${p.shot ? `<button class="hero-shot" data-act="play" title="Open ${esc(p.site)}"><img src="${esc(p.shot)}" alt="What ${esc(p.site)} showed when Folio last photographed it" loading="lazy"><span>The site, as last photographed</span></button>` : ""}
        ${buttonsHTML(p)}
      </div>
    </div>
    <div class="hero-strip">
      <button class="arrow" data-hero="-1" aria-label="Previous featured">‹</button>
      <div class="thumbs">${list.map((q, i) => `<button class="thumb" data-hero-to="${i}" aria-current="${i === state.hero}" aria-label="${esc(q.name)}" style="--ca:${esc(accentOf(q))}">${artHTML(q)}<span>${esc(q.name)}</span></button>`).join("")}</div>
      <button class="arrow" data-hero="1" aria-label="Next featured">›</button>
    </div>`;
}

function cardHTML(p) {
  const t = touched(p);
  return `<article class="card" tabindex="0" data-id="${esc(p.id)}" style="${accentStyle(p)}" aria-label="${esc(p.name)}">
    <div class="art">${artHTML(p)}<div class="shade"></div>${statusHTML(p)}
      <div class="title">${logoHTML(p)}<strong>${esc(p.name)}</strong></div></div>
    <div class="body">
      <p>${esc(p.tagline || "")}</p>
      <div class="meta"><span class="when"${t.unknown ? " data-unknown" : ""}>${esc(t.text)}</span>${(p.tags || []).slice(0, 3).map((g) => `<span class="chip">${esc(g)}</span>`).join("")}</div>
      ${buttonsHTML(p, { compact: true })}
    </div></article>`;
}

function renderShelves() {
  const { shelves, projects } = state.lib;
  const shown = projects.filter(matches);
  $("#count").textContent = `${shown.length} of ${projects.length} projects`;
  $("#shelves").innerHTML = shelves.map((s) => {
    const cards = shown.filter((p) => p.shelf === s.id);
    if (!cards.length) return "";
    return `<section class="shelf" aria-labelledby="shelf-${esc(s.id)}">
      <div class="shelf-head"><h2 id="shelf-${esc(s.id)}">${esc(s.name)}</h2><p>${esc(s.blurb || "")}</p></div>
      <div class="grid">${cards.map(cardHTML).join("")}</div></section>`;
  }).join("");
  const empty = $("#empty");
  empty.hidden = shown.length > 0;
  if (!shown.length) empty.textContent = state.q ? `No project matches “${state.q}”.` : "This shelf is empty.";
}

function render() { renderTabs(); renderHero(); renderShelves(); }

function paintStatuses() {
  for (const el of document.querySelectorAll("[data-status-for]")) {
    const p = byId(el.dataset.statusFor);
    if (!p) continue;
    const s = statusOf(p);
    el.dataset.state = s.state;
    el.innerHTML = `<i></i>${esc(s.label)}`;
  }
  if ($("#detail").open) paintDetailStatus();
}

const byId = (id) => state.lib.projects.find((p) => p.id === id);

// ── detail dialog ───────────────────────────────────────────────────────
function openDetail(p, from) {
  state.lastFocus = from || document.activeElement;
  history.replaceState(null, "", `#p=${p.id}`);
  const d = $("#detail");
  const g = p.git;
  const t = touched(p);
  const row = (k, v) => `<dt>${esc(k)}</dt><dd>${v}</dd>`;
  const unk = (s) => `<span class="unknown">${esc(s)}</span>`;
  d.style.setProperty("--ca", accentOf(p));
  d.style.setProperty("--on-ca", onAccent(p.colors?.accent));
  d.dataset.id = p.id;
  d.innerHTML = `
    <div class="d-art">${artHTML(p, true)}<div class="shade"></div>
      <div class="badge">${logoHTML(p)}<h2 id="detail-name">${esc(p.name)}</h2></div>
      <button class="close" data-act="close" aria-label="Close">✕</button></div>
    <div class="d-body" style="${accentStyle(p)}">
      <div>
        <p class="lede">${esc(p.tagline || "")}</p>
        ${buttonsHTML(p)}
        <h3>Facts</h3>
        <dl>
          ${row("Site", p.site ? `<code>${esc(p.site)}</code>` : unk("none listed"))}
          ${row("Status", `<span id="d-status"></span>`)}
          ${row("Expected", p.access ? esc(p.access) : unk("not stated"))}
          ${row("Repo", p.repo ? `<code>${esc(p.repo)}</code>` : unk("none known"))}
          ${row("Checkout", p.path ? `<code>${esc(p.path)}</code>${p.path_exists === false ? " " + unk("(missing)") : ""}` : unk("none listed"))}
          ${row("Branch", g?.branch ? `<code>${esc(g.branch)}</code>` : unk(g ? "detached or unread" : "no checkout"))}
          ${row("Last commit", g?.last_commit ? `${esc(g.last_commit)} <span class="unknown">· ${esc(ago(g.last_commit_at) || "")}</span>` : unk(t.text))}
          ${row("Changed files", g?.changed_files == null ? unk("unread") : String(g.changed_files))}
          ${row("Theme", p.theme ? esc(p.theme) + (p.theme_found === false ? " " + unk("(not installed)") : "") : unk("none"))}
        </dl>
      </div>
      <div>
        <h3>Open</h3>
        <div class="links">
          ${p.site ? `<button class="btn" data-act="play">${ICON.play}Site<small>${esc(p.site.replace(/^https?:\/\//, ""))}</small></button>` : ""}
          ${(p.links || []).map((l, i) => `<button class="btn" data-act="link" data-index="${i}">${ICON.link}${esc(l.label)}<small>${esc(l.url.replace(/^https?:\/\//, ""))}</small></button>`).join("")}
          ${p.repo ? `<button class="btn" data-act="repo">${ICON.repo}GitHub<small>${esc(p.repo)}</small></button>` : ""}
          ${p.path_exists ? `<button class="btn" data-act="terminal">${ICON.term}Terminal Delight<small>${esc(p.path.replace(/^\/home\/[^/]+/, "~"))}</small></button>
          ${agentName() ? `<button class="btn" data-act="agent">${ICON.agent}${esc(cap(agentName()))}<small>${esc(state.lib.launch.terminal === "terminal-delight" ? "UNFILED tab, Terminal Delight" : "default terminal")}</small></button>` : ""}
          <button class="btn" data-act="files">${ICON.files}Files</button>` : ""}
        </div>
        ${p.shot ? `<h3>The site</h3><button class="d-shot" data-act="play" title="Open ${esc(p.site)}"><img src="${esc(p.shot)}" alt="What ${esc(p.site)} showed when Folio last photographed it" loading="lazy"></button>` : ""}
        <h3>Omarchy</h3>
        <div class="links">
          <button class="btn" data-act="install" ${p.site ? "" : "disabled"} title="Adds ${esc(p.name)} to the Omarchy app launcher as a web app">${ICON.install}Add to the app launcher</button>
        </div>
      </div>
    </div>`;
  paintDetailStatus();
  d.showModal();
  $(".close", d).focus();
}

function paintDetailStatus() {
  const d = $("#detail");
  const p = byId(d.dataset.id);
  const el = $("#d-status", d);
  if (!p || !el) return;
  const s = state.status[p.id];
  el.innerHTML = statusHTML(p) + (s?.ms != null ? ` <span class="unknown">${s.ms} ms</span>` : "");
}

$("#detail").addEventListener("close", () => { history.replaceState(null, "", location.pathname); state.lastFocus?.focus?.(); });
$("#detail").addEventListener("click", (e) => { if (e.target === e.currentTarget) e.currentTarget.close(); });

// ── actions ─────────────────────────────────────────────────────────────
function toast(html, err) {
  const t = document.createElement("div");
  if (err) t.className = "err";
  t.innerHTML = html;
  $("#toast").append(t);
  setTimeout(() => t.remove(), err ? 7000 : 3500);
}

const VERB = { play: "Opening", link: "Opening", repo: "Opening the repo for", terminal: "Terminal for", agent: "Starting the agent for", files: "Files for", install: "Adding to the launcher:" };

async function act(p, action, index) {
  if (action === "detail") return openDetail(p);
  if (action === "close") return $("#detail").close();
  try {
    const r = await fetch("/api/open", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id: p.id, action, index }) });
    const res = await r.json();
    if (!res.ok) return toast(`Could not do that for <b>${esc(p.name)}</b>: ${esc(res.error || res.detail || r.status)}`, true);
    const what = action === "link" ? `${esc(p.links[index].label)}` : `<b>${esc(p.name)}</b>`;
    const where = res.where && (action === "terminal" || action === "agent") ? ` — ${esc(res.where)}` : "";
    const verb = action === "agent" && res.agent ? `Starting ${esc(res.agent)} for` : (VERB[action] || action);
    toast(`${verb} ${what}${where}${res.dry_run ? `<code>${esc(res.command.join(" "))}</code>` : ""}${action === "install" && !res.dry_run ? " — find it in the app launcher." : ""}`);
  } catch (e) {
    toast(`Folio's server did not answer: ${esc(e.message)}`, true);
  }
}

document.addEventListener("click", (e) => {
  const heroStep = e.target.closest("[data-hero]");
  if (heroStep) { state.hero += Number(heroStep.dataset.hero); renderHero(); paintStatuses(); $(`[data-hero="${heroStep.dataset.hero}"]`)?.focus(); return; }
  const heroTo = e.target.closest("[data-hero-to]");
  if (heroTo) { state.hero = Number(heroTo.dataset.heroTo); renderHero(); paintStatuses(); $(`[data-hero-to="${state.hero}"]`)?.focus(); return; }
  const tab = e.target.closest("[data-shelf]");
  if (tab) { state.shelf = tab.dataset.shelf; localStorage.setItem("folio.shelf", state.shelf); render(); paintStatuses(); $(`[data-shelf="${state.shelf}"]`)?.focus(); return; }
  const btn = e.target.closest("[data-act]");
  const host = e.target.closest("[data-id]");
  if (btn && !btn.disabled && host) { e.stopPropagation(); return act(byId(host.dataset.id), btn.dataset.act, btn.dataset.index != null ? Number(btn.dataset.index) : undefined); }
  const card = e.target.closest(".card");
  if (card && !btn) openDetail(byId(card.dataset.id), card);
});

// ── keyboard ────────────────────────────────────────────────────────────
function moveFocus(card, dir) {
  const cards = [...document.querySelectorAll(".card")];
  const r0 = card.getBoundingClientRect();
  const cx = r0.left + r0.width / 2, cy = r0.top + r0.height / 2;
  let best = null, bestD = Infinity;
  for (const c of cards) {
    if (c === card) continue;
    const r = c.getBoundingClientRect();
    const x = r.left + r.width / 2, y = r.top + r.height / 2;
    const dx = x - cx, dy = y - cy;
    const ok = { ArrowRight: dx > 10 && Math.abs(dy) < r0.height / 2, ArrowLeft: dx < -10 && Math.abs(dy) < r0.height / 2, ArrowDown: dy > 10, ArrowUp: dy < -10 }[dir];
    if (!ok) continue;
    const d = Math.abs(dx) + Math.abs(dy) * (dir === "ArrowUp" || dir === "ArrowDown" ? 1 : 3);
    if (d < bestD) { bestD = d; best = c; }
  }
  if (best) { best.focus(); best.scrollIntoView({ block: "nearest" }); }
}

document.addEventListener("keydown", (e) => {
  const q = $("#q");
  if ($("#detail").open) return; // the dialog owns its keys; Esc closes it natively
  if (e.key === "/" && document.activeElement !== q) { e.preventDefault(); q.focus(); q.select(); return; }
  if (e.key === "Escape" && document.activeElement === q) { if (q.value) { q.value = ""; state.q = ""; render(); paintStatuses(); } else q.blur(); return; }
  if (document.activeElement === q && e.key === "ArrowDown") { e.preventDefault(); $(".card")?.focus(); return; }
  const card = document.activeElement?.closest?.(".card");
  if (card && document.activeElement === card) {
    if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openDetail(byId(card.dataset.id), card); }
    else if (e.key.startsWith("Arrow")) { e.preventDefault(); moveFocus(card, e.key); }
    else if (e.key === "p") { const p = byId(card.dataset.id); if (p.site) act(p, "play"); else toast(`${esc(p.name)} has no site.`, true); }
    else if (e.key === "t") { const p = byId(card.dataset.id); if (p.path_exists) act(p, "terminal"); }
    else if (e.key === "a") { const p = byId(card.dataset.id); if (p.path_exists && agentName()) act(p, "agent"); }
    else if (e.key === "g") { const p = byId(card.dataset.id); if (p.repo) act(p, "repo"); }
  }
  if (!card && document.activeElement !== q && (e.key === "[" || e.key === "]")) { state.hero += e.key === "]" ? 1 : -1; renderHero(); paintStatuses(); }
});

$("#q").addEventListener("input", (e) => { state.q = e.target.value.trim(); renderHero(); renderShelves(); paintStatuses(); });

// ── status ──────────────────────────────────────────────────────────────
async function loadStatus(force) {
  const b = $("#recheck");
  b.setAttribute("aria-busy", "true");
  try {
    const r = await fetch(`/api/status${force ? "?force=1" : ""}`);
    state.status = await r.json();
  } catch {
    for (const p of state.lib.projects) if (p.site) state.status[p.id] = null;
  }
  b.removeAttribute("aria-busy");
  paintStatuses();
}
$("#recheck").addEventListener("click", () => loadStatus(true));

// ── boot ────────────────────────────────────────────────────────────────
(async () => {
  const r = await fetch("/api/library");
  state.lib = await r.json();
  if (!["all", ...state.lib.shelves.map((s) => s.id)].includes(state.shelf)) state.shelf = "all";
  applyTheme(state.lib.theme);
  $("#dry").hidden = !state.lib.dry_run;
  $("#example").hidden = state.lib.manifest?.whose !== "example";
  render();
  loadStatus(false);
  const deep = /^#p=([\w-]+)/.exec(location.hash);  // #p=<id> opens that project's page
  if (deep && byId(deep[1])) openDetail(byId(deep[1]));
  const search = /^#q=(.+)$/.exec(location.hash);  // #q=<words> opens with that search
  if (search) { state.q = decodeURIComponent(search[1]).trim(); $("#q").value = state.q; renderHero(); renderShelves(); paintStatuses(); }
})();
