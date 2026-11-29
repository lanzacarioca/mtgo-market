// MTGO Market - browser app. Market data is static JSON (data/market.json, data/names.json) built daily
// by the pipeline; the user's data comes from the API, which requires a Cognito login (code flow + PKCE).
"use strict";

let CFG, MARKET, NAMES, ME = null;
const $ = (s, el = document) => el.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const f2 = v => v == null ? "–" : Number(v).toLocaleString("en-US", {minimumFractionDigits: 2, maximumFractionDigits: 2});
const FORMATS = {modern: "Modern", standard: "Standard", pauper: "Pauper", legacy: "Legacy", pioneer: "Pioneer", vintage: "Vintage"};
const MIN_PRICE = 0.25;

// ---------------------------------------------------------------- auth (Cognito hosted login, PKCE)
const b64url = buf => btoa(String.fromCharCode(...new Uint8Array(buf))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const redirectUri = () => location.origin + "/";

async function login() {
  const verifier = b64url(crypto.getRandomValues(new Uint8Array(32)));
  const challenge = b64url(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier)));
  const state = b64url(crypto.getRandomValues(new Uint8Array(16)));
  sessionStorage.setItem("pkce", JSON.stringify({verifier, state, hash: location.hash}));
  location.href = `${CFG.authDomain}/oauth2/authorize?` + new URLSearchParams({
    response_type: "code", client_id: CFG.clientId, redirect_uri: redirectUri(), scope: "openid email",
    code_challenge_method: "S256", code_challenge: challenge, state});
}

function logout() {
  localStorage.removeItem("tokens");
  location.href = `${CFG.authDomain}/logout?` + new URLSearchParams({client_id: CFG.clientId, logout_uri: redirectUri()});
}

async function tokenRequest(params) {
  const r = await fetch(`${CFG.authDomain}/oauth2/token`, {method: "POST",
    headers: {"Content-Type": "application/x-www-form-urlencoded"},
    body: new URLSearchParams({client_id: CFG.clientId, ...params})});
  if (!r.ok) throw new Error("login failed");
  const t = await r.json();
  const old = JSON.parse(localStorage.getItem("tokens") || "{}");
  const tokens = {access: t.access_token, refresh: t.refresh_token || old.refresh, exp: Date.now() + t.expires_in * 1000};
  localStorage.setItem("tokens", JSON.stringify(tokens));
  return tokens;
}

async function finishLogin() {
  const p = new URLSearchParams(location.search);
  if (!p.get("code")) return;
  const saved = JSON.parse(sessionStorage.getItem("pkce") || "{}");
  sessionStorage.removeItem("pkce");
  history.replaceState(null, "", "/" + (saved.hash || ""));
  if (p.get("state") !== saved.state) return;
  await tokenRequest({grant_type: "authorization_code", code: p.get("code"), redirect_uri: redirectUri(), code_verifier: saved.verifier});
}

async function accessToken() {
  let t = JSON.parse(localStorage.getItem("tokens") || "null");
  if (!t) return null;
  if (Date.now() > t.exp - 60000) {
    if (!t.refresh) return null;
    try { t = await tokenRequest({grant_type: "refresh_token", refresh_token: t.refresh}); }
    catch { localStorage.removeItem("tokens"); return null; }
  }
  return t.access;
}

async function api(method, path, body) {
  const token = await accessToken();
  if (!token) throw new Error("not signed in");
  const r = await fetch(CFG.apiUrl + path, {method, headers: {Authorization: `Bearer ${token}`,
    ...(body ? {"Content-Type": "application/json"} : {})}, body: body ? JSON.stringify(body) : undefined});
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || `API ${r.status}`);
  return r;
}

// ---------------------------------------------------------------- price signals (same rules as the local app)
function signal(s) {
  if (!s || s.tix == null) return null;
  if (s.tix < MIN_PRICE) return "cheap";
  const dropping = s.sma30 != null && ((s.tix < s.sma30 && s.sma30_prev != null && s.sma30 < s.sma30_prev) || s.tix < 0.85 * s.sma30);
  if (dropping) return "dropping";
  if (s.pct >= 75) return "expensive";
  if (s.pct <= 25) return "great";
  if (s.pct <= 45) return "good";
  return "fair";
}
const SIGNAL = {great: ["▼▼ Great price", "Among the 25% cheapest days of the year"],
  good: ["▼ Good price", "Cheaper than most of the year"], fair: ["● Fair price", "Middle of the year's range"],
  expensive: ["▲ Expensive", "Among the 25% most expensive days of the year"],
  dropping: ["↘ Still dropping", "Below its 30-day average with the average falling: wait"],
  cheap: ["under 0.25", "Too cheap to monitor: just buy it"]};
const SIGNAL_ORDER = ["great", "good", "fair", "dropping", "expensive", "cheap"];
const badge = k => k ? `<span class="badge b-${k}" title="${SIGNAL[k][1]}">${SIGNAL[k][0]}</span>` : "";
const pct = (v, buyer) => {
  if (v == null) return '<span class="muted">–</span>';
  let cls = v > 0.05 ? "up" : v < -0.05 ? "down" : "muted";
  if (buyer && cls !== "muted") cls = cls === "up" ? "down" : "up";
  return `<span class="${cls}">${v > 0 ? "▲" : v < 0 ? "▼" : ""} ${Math.abs(v).toFixed(1)}%</span>`;
};
const rangeBar = s => s.range_pct == null ? "" :
  `<div class="rng" title="12m low ${f2(s.low_12m)} · median ${f2(s.median_12m)} · high ${f2(s.high_12m)}"><i style="left:${s.range_pct}%"></i></div>`;
function spark(pts) {
  if (!pts || pts.length < 2) return "";
  const v = pts.map(p => p[1]), lo = Math.min(...v), hi = Math.max(...v), W = 80, H = 22;
  const d = v.map((y, i) => `${i ? "L" : "M"}${(i / (v.length - 1) * W).toFixed(1)},${(H - 2 - (hi > lo ? (y - lo) / (hi - lo) : .5) * (H - 4)).toFixed(1)}`).join("");
  const cls = v.at(-1) > v[0] * 1.02 ? "up" : v.at(-1) < v[0] * 0.98 ? "down" : "flat";
  return `<svg class="spark ${cls}" viewBox="0 0 ${W} ${H}"><path d="${d}"/></svg>`;
}
// bigger 90-day chart for the opportunity cards: price line, 12-month median (dashed), low/high labels
function chart(pts, median) {
  if (!pts || pts.length < 2) return '<div class="muted" style="font-size:12px">no history yet</div>';
  const v = pts.map(p => p[1]), lo = Math.min(...v, median ?? Infinity), hi = Math.max(...v, median ?? -Infinity);
  const W = 300, H = 86, pad = 4, y = t => (H - pad - (hi > lo ? (t - lo) / (hi - lo) : .5) * (H - 2 * pad)).toFixed(1);
  const d = v.map((t, i) => `${i ? "L" : "M"}${(i / (v.length - 1) * W).toFixed(1)},${y(t)}`).join("");
  const cls = v.at(-1) > v[0] * 1.02 ? "up" : v.at(-1) < v[0] * 0.98 ? "down" : "flat";
  return `<svg class="chart ${cls}" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">
    ${median != null ? `<line x1="0" x2="${W}" y1="${y(median)}" y2="${y(median)}" class="med"/>` : ""}
    <path d="${d}" vector-effect="non-scaling-stroke"/></svg>
    <div class="chart-legend"><span>${esc(pts[0][0].slice(5))}</span><span>low ${f2(Math.min(...v))} · high ${f2(Math.max(...v))}${median != null ? ` · <i class="dash"></i> 12m median ${f2(median)}` : ""}</span><span>${esc(pts.at(-1)[0].slice(5))}</span></div>`;
}
const printing = s => s.set_code ? `${esc(s.set_code)}${s.set_name && s.set_name !== s.set_code ? " · " + esc(s.set_name) : ""}` : "";

// ---------------------------------------------------------------- small UI helpers
function toast(msg) { const t = $("#toast"); t.textContent = msg; t.hidden = false; clearTimeout(t._h); t._h = setTimeout(() => t.hidden = true, 3500); }

function sortable(table) {
  table.querySelectorAll("th").forEach((th, i) => th.addEventListener("click", () => {
    const asc = th.dataset.dir !== "asc"; table.querySelectorAll("th").forEach(h => delete h.dataset.dir); th.dataset.dir = asc ? "asc" : "desc";
    const val = tr => { const td = tr.cells[i]; const v = td?.dataset.v ?? td?.textContent ?? ""; const n = parseFloat(v);
      return v === "" ? (asc ? Infinity : -Infinity) : isNaN(n) ? v.toLowerCase() : n; };
    [...table.tBodies[0].rows].sort((a, b) => { const x = val(a), y = val(b); return (x > y ? 1 : x < y ? -1 : 0) * (asc ? 1 : -1); })
      .forEach(r => table.tBodies[0].appendChild(r));
  }));
}

// rich hover panel for table rows: card image + price, signal, formats and the 90-day chart (like the opportunity cards).
// A row registers its data with pop(...) and gets a data-pop key; plain data-img elements only show the image.
const POP = new Map();
const pop = (c, series) => { const k = String(POP.size); POP.set(k, {c, series}); return `data-pop="${k}"`; };
function popHtml({c, series}) {
  const img = c.image_url ? `<img src="${esc(c.image_url.replace("/normal/", "/large/"))}" alt="">` : "";
  return `${img}<div class="pop-info"><h4>${esc(c.card_name || c.name || c.card)}</h4><div class="muted">${printing(c)}</div>
    <div class="px">${f2(c.tix)} <small>Tix</small></div><div>${pct(c.vs_median_pct, true)} <span class="muted">vs median</span>
    · ${pct(c.change_30d_pct)} <span class="muted">30d</span></div>
    <div style="margin-top:6px">${badge(signal(c))}</div>
    ${c.formats ? `<div class="chips">${c.formats}</div>` : ""}
    <div class="chartbox">${chart(series, c.median_12m)}</div></div>`;
}
function cardPopup(root) {
  const box = $("#cardpop");
  root.querySelectorAll("[data-pop], [data-img]").forEach(el => {
    const item = POP.get(el.dataset.pop), url = el.dataset.img;
    if (!item && !url) return;
    el.addEventListener("mouseenter", () => {
      box.innerHTML = item ? popHtml(item) : `<img src="${esc(url.replace("/normal/", "/large/"))}" alt="">`;
      box.classList.toggle("rich", !!item); box.style.display = "flex"; });
    el.addEventListener("mouseleave", () => box.style.display = "none");
    el.addEventListener("mousemove", e => { const w = box.offsetWidth, h = box.offsetHeight, x = e.clientX + 28;
      box.style.left = Math.max(8, x + w > innerWidth ? e.clientX - w - 28 : x) + "px";
      box.style.top = Math.max(8, Math.min(e.clientY - h / 2, innerHeight - h - 8)) + "px"; });
  });
}

const wanted = name => ME && ME.wishlist.some(w => w.card === name);
const starBtn = name => `<button class="star${wanted(name) ? " on" : ""}" data-want="${esc(name)}" title="${wanted(name) ? "In your wishlist" : "Add to wishlist"}">${wanted(name) ? "★" : "☆"}</button>`;
function bindStars(root) {
  root.querySelectorAll("[data-want]").forEach(b => b.addEventListener("click", async () => {
    if (!ME) return login();
    const name = b.dataset.want, on = wanted(name);
    try { await api("PUT", "/wishlist", {card: name, qty: on ? 0 : 1}); toast(on ? `${name} removed` : `${name} added to the wishlist`); await loadMe(); render(); }
    catch (e) { toast(e.message); }
  }));
}

// ---------------------------------------------------------------- Trader tab (public)
function renderTrader() {
  POP.clear();
  const el = $("#tab-trader"), fmt = el.dataset.fmt || "";
  const all = MARKET.staples.filter(s => !fmt || s.format === fmt);
  // one row per card: the format where it is played the most
  const byCard = new Map();
  for (const s of all) { const p = byCard.get(s.card_name); if (!p || s.play_pct > p.play_pct) byCard.set(s.card_name, s); }
  // a staple worth cents is practically free: not a trading opportunity, so it is left out of the whole tab
  const cards = [...byCard.values()].filter(s => s.tix != null && s.tix >= MIN_PRICE)
    .map(s => ({...s, sig: signal(s), formats: all.filter(x => x.card_name === s.card_name)}));
  const live = cards;
  const decks = Object.entries(MARKET.formats).filter(([f]) => !fmt || f === fmt);
  const goods = live.filter(c => c.sig === "great" || c.sig === "good");
  const top = goods.sort((a, b) => a.pct - b.pct || a.vs_median_pct - b.vs_median_pct).slice(0, 6);
  const rising = cards.filter(c => c.play_change_pts >= 3 && c.sig !== "expensive").sort((a, b) => b.play_change_pts - a.play_change_pts).slice(0, 10);
  const movers = live.filter(c => c.change_30d_pct != null);
  const ups = [...movers].sort((a, b) => b.change_30d_pct - a.change_30d_pct).slice(0, 8).filter(c => c.change_30d_pct > 0);
  const chips = c => c.formats.filter((f, i, a) => a.findIndex(x => x.format === f.format) === i).sort((a, b) => b.play_pct - a.play_pct).map(f => `<span class="chip" title="${f.play_pct}% of ${FORMATS[f.format]} decks, ${f.avg_copies} copies on average">${FORMATS[f.format]} ${Math.round(f.play_pct)}%</span>`).join("");
  const dPts = v => v == null ? '<span class="muted">–</span>' : `<span class="${v >= 1 ? "up" : v <= -1 ? "down" : "muted"}">${v > 0 ? "+" : ""}${v.toFixed(1)} pts</span>`;
  const tpop = c => pop({...c, formats: chips(c)}, MARKET.series[c.catid]);
  const moverRows = list => list.map(c => `<tr><td class="nm" ${tpop(c)}>${starBtn(c.card_name)} ${esc(c.card_name)}<small>${printing(c)}</small></td>
    <td class="n">${f2(c.tix)}</td><td class="n">${pct(c.change_7d_pct)}</td><td class="n">${pct(c.change_30d_pct)}</td><td>${badge(c.sig)}</td></tr>`).join("") || '<tr><td colspan="5" class="muted">none</td></tr>';
  const mhead = '<thead><tr><th>Card</th><th class="n">Price</th><th class="n">7d</th><th class="n">30d</th><th>Signal</th></tr></thead>';

  el.innerHTML = `
  <div class="tiles">
    <div class="tile"><div class="tl">Decks analyzed (30 days)</div><div class="tv">${decks.reduce((a, [, d]) => a + d.decks, 0).toLocaleString()}</div>
      <div class="tsub">${decks.reduce((a, [, d]) => a + d.events, 0)} Challenges · ${decks.length} format${decks.length > 1 ? "s" : ""}</div></div>
    <div class="tile"><div class="tl">Staples</div><div class="tv">${cards.length}</div><div class="tsub">in 5%+ of a format's decks · from ${f2(MIN_PRICE)} Tix</div></div>
    <div class="tile"><div class="tl">Good prices</div><div class="tv">${goods.length} <small>/ ${live.length}</small></div><div class="tsub">great or good signal today</div></div>
    <div class="tile"><div class="tl">Format</div><div class="tv"><select class="q" id="fmt"><option value="">All formats</option>
      ${Object.entries(FORMATS).map(([k, v]) => `<option value="${k}"${k === fmt ? " selected" : ""}>${v}</option>`).join("")}</select></div></div>
  </div>
  <h2 class="sec">Buy opportunities</h2>
  <div class="opps">${top.map(c => `<article class="opp"><div class="opp-head"><img src="${esc(c.image_url)}" alt="" loading="lazy" data-img="${esc(c.image_url)}">
    <div><h4>${esc(c.card_name)} ${starBtn(c.card_name)}</h4><div class="muted">${printing(c)}</div>
    <div class="px">${f2(c.tix)} <small>Tix</small></div><div>${pct(c.vs_median_pct, true)} <span class="muted">vs median</span></div>
    <div style="margin-top:6px">${badge(c.sig)}</div></div></div>
    <div class="chips">${chips(c)}</div>
    <div class="chartbox">${chart(MARKET.series[c.catid], c.median_12m)}</div></article>`).join("") || '<p class="muted">No staple has a good price today.</p>'}</div>
  ${rising.length ? `<h2 class="sec">Rising demand</h2><section class="panel"><p class="notes" style="padding:0 16px">Played more than in the 30 days before (at least +3 points) and not expensive yet: demand tends to move the price next.</p>
  <div class="tw"><table><thead><tr><th>Card</th><th>Format</th><th class="n">Play rate</th><th class="n">Change</th><th class="n">Price</th><th class="n">vs median</th><th>Signal</th></tr></thead><tbody>
  ${rising.map(c => `<tr><td class="nm" ${tpop(c)}>${starBtn(c.card_name)} ${esc(c.card_name)}<small>${printing(c)}</small></td><td>${FORMATS[c.format]}</td>
    <td class="n">${c.play_pct_prev}% → ${c.play_pct}%</td><td class="n">${dPts(c.play_change_pts)}</td><td class="n">${f2(c.tix)}</td><td class="n">${pct(c.vs_median_pct, true)}</td><td>${badge(c.sig)}</td></tr>`).join("")}
  </tbody></table></div></section>` : ""}
  <h2 class="sec">Rising prices (30 days)</h2>
  <section class="panel"><div class="tw"><table>${mhead}<tbody>${moverRows(ups)}</tbody></table></div></section>
  <h2 class="sec">All staples</h2>
  <section class="panel"><div class="ph"><h3>${cards.length} cards</h3><input class="q" id="st-q" type="search" placeholder="Search"></div>
  <div class="tw"><table id="st" class="wide"><thead><tr><th>Card</th><th>Played in</th><th class="n">Play trend</th><th class="n">Price</th><th class="n">vs median</th><th>Signal</th><th>90d</th></tr></thead><tbody>
  ${cards.sort((a, b) => b.play_pct - a.play_pct).map(c => `<tr title="12 months: low ${f2(c.low_12m)} · median ${f2(c.median_12m)} · high ${f2(c.high_12m)}"><td class="nm" data-v="${esc(c.card_name)}" ${tpop(c)}><div class="nmrow">${starBtn(c.card_name)}<span>${esc(c.card_name)}<small>${printing(c)}</small></span></div></td>
    <td data-v="${c.play_pct}"><div class="chips">${chips(c)}</div></td><td class="n" data-v="${c.play_change_pts ?? ""}">${dPts(c.play_change_pts)}</td>
    <td class="n" data-v="${c.tix ?? ""}">${f2(c.tix)}</td><td class="n" data-v="${c.vs_median_pct ?? ""}">${pct(c.vs_median_pct, true)}</td>
    <td data-v="${SIGNAL_ORDER.indexOf(c.sig)}">${badge(c.sig)}</td><td>${spark(MARKET.series[c.catid])}</td></tr>`).join("")}
  </tbody></table></div></section>
  <p class="notes">Staples: cards in at least 5% of a format's decks (main or sideboard) in the MTGO Challenges of the last 30 days,
  priced from ${f2(MIN_PRICE)} Tix (cheaper cards are practically free, so they are left out).
  Prices: the cheapest tradeable printing (Cardhoarder sell price). Signal: where today's price sits in the last 12 months, unless the price is still falling.</p>`;
  $("#fmt").addEventListener("change", e => { el.dataset.fmt = e.target.value; renderTrader(); });
  $("#st-q").addEventListener("input", e => { const q = e.target.value.toLowerCase();
    [...$("#st").tBodies[0].rows].forEach(r => r.hidden = !r.cells[0].textContent.toLowerCase().includes(q)); });
  sortable($("#st")); cardPopup(el); bindStars(el);
}

// ---------------------------------------------------------------- Wishlist tab
const signInPanel = what => `<div class="panel empty">Sign in to see ${what}.<br><br><button class="btn primary" onclick="login()">Sign in</button></div>`;

function renderWishlist() {
  POP.clear();
  const el = $("#tab-wishlist");
  if (!ME) { el.innerHTML = signInPanel("and edit your wishlist"); return; }
  const rows = ME.wishlist.map(w => ({...w, sig: signal(w)}));
  const total = rows.reduce((a, w) => a + (w.tix || 0) * w.qty, 0);
  const totalMed = rows.reduce((a, w) => a + (w.median_12m || w.tix || 0) * w.qty, 0);
  el.innerHTML = `
  <div class="tiles">
    <div class="tile"><div class="tl">Wishlist cost</div><div class="tv">${f2(total)} <small>Tix</small></div><div class="tsub">${rows.reduce((a, w) => a + w.qty, 0)} cards</div></div>
    <div class="tile"><div class="tl">vs 12-month median</div><div class="tv">${pct(totalMed ? (total / totalMed - 1) * 100 : null, true)}</div><div class="tsub">at the median: ${f2(totalMed)} Tix</div></div>
    <div class="tile"><div class="tl">Good prices now</div><div class="tv">${rows.filter(w => w.sig === "great" || w.sig === "good").length} <small>/ ${rows.length}</small></div></div>
    <div class="tile"><div class="tl">MTGO deck file</div><div style="margin-top:8px"><button class="btn" id="dek">Download wishlist.dek</button></div>
      <div class="tsub" title="Generated by the site from your wishlist: import it in MTGO as a deck. Each card already points to its cheapest tradeable printing.">ready to import in MTGO · each card on its cheapest printing</div></div>
  </div>
  <h2 class="sec">Add a card</h2>
  <section class="panel open"><div class="form"><div class="suggest" style="flex:1;max-width:420px"><input class="q" id="add-q" style="width:100%" placeholder="Card name" autocomplete="off"><ul hidden></ul></div>
    <input class="q" id="add-n" type="number" min="1" value="1" style="width:70px"><button class="btn primary" id="add">Add</button>
    <span class="muted">or click ☆ on any card in the Trader tab</span></div></section>
  <h2 class="sec">Wishlist</h2>
  <section class="panel">${rows.length ? `<div class="tw"><table id="wl"><thead><tr><th>Card</th><th class="n">Qty</th><th class="n">Price</th><th class="n">30d</th><th class="n">vs median</th><th>12m range</th><th>Signal</th><th>90d</th><th class="n">Total</th></tr></thead><tbody>
  ${rows.sort((a, b) => (a.vs_median_pct ?? 99) - (b.vs_median_pct ?? 99)).map(w => `<tr><td class="nm" data-v="${esc(w.card)}" ${pop(w, ME.series[w.catid])}>${esc(w.card)}<small>${printing(w)}</small></td>
    <td class="n" data-v="${w.qty}"><span class="qty"><button class="btn sm" data-q="${esc(w.card)}" data-d="-1">−</button>${w.qty}<button class="btn sm" data-q="${esc(w.card)}" data-d="1">+</button></span></td>
    <td class="n" data-v="${w.tix ?? ""}">${f2(w.tix)}</td><td class="n" data-v="${w.change_30d_pct ?? ""}">${pct(w.change_30d_pct)}</td>
    <td class="n" data-v="${w.vs_median_pct ?? ""}">${pct(w.vs_median_pct, true)}</td><td data-v="${w.range_pct ?? ""}">${rangeBar(w)}</td>
    <td data-v="${SIGNAL_ORDER.indexOf(w.sig)}">${badge(w.sig)}</td><td>${spark(ME.series[w.catid])}</td><td class="n" data-v="${(w.tix || 0) * w.qty}">${f2((w.tix || 0) * w.qty)}</td></tr>`).join("")}
  </tbody></table></div>` : '<div class="empty">Your wishlist is empty: add cards above or with ☆ in the Trader tab.</div>'}</section>`;

  const input = $("#add-q"), list = $(".suggest ul", el);
  input.addEventListener("input", () => { const q = input.value.toLowerCase().trim();
    if (q.length < 2) { list.hidden = true; return; }
    const hits = NAMES.filter(n => n.toLowerCase().includes(q)).sort((a, b) => a.toLowerCase().indexOf(q) - b.toLowerCase().indexOf(q) || a.length - b.length).slice(0, 12);
    list.innerHTML = hits.map(n => `<li>${esc(n)}</li>`).join(""); list.hidden = !hits.length; });
  list.addEventListener("click", e => { if (e.target.tagName === "LI") { input.value = e.target.textContent; list.hidden = true; } });
  $("#add").addEventListener("click", async () => {
    const card = NAMES.find(n => n.toLowerCase() === input.value.trim().toLowerCase());
    if (!card) return toast("Pick a card from the list");
    const qty = (ME.wishlist.find(w => w.card === card)?.qty || 0) + Math.max(1, +$("#add-n").value || 1);
    try { await api("PUT", "/wishlist", {card, qty}); toast(`${card} × ${qty}`); await loadMe(); render(); } catch (e) { toast(e.message); }
  });
  el.querySelectorAll("[data-q]").forEach(b => b.addEventListener("click", async () => {
    const w = ME.wishlist.find(x => x.card === b.dataset.q);
    try { await api("PUT", "/wishlist", {card: w.card, qty: w.qty + +b.dataset.d}); await loadMe(); render(); } catch (e) { toast(e.message); }
  }));
  $("#dek").addEventListener("click", async () => {
    try { const blob = await (await api("GET", "/wishlist.dek")).blob();
      const a = Object.assign(document.createElement("a"), {href: URL.createObjectURL(blob), download: "wishlist.dek"}); a.click(); }
    catch (e) { toast(e.message); }
  });
  if ($("#wl")) sortable($("#wl"));
  cardPopup(el);
}

// ---------------------------------------------------------------- Portfolio tab
// value history: today's holdings priced on each past day; range buttons cut the series (12M = all there is)
const RANGES = [["1M", 30], ["3M", 91], ["6M", 182], ["12M", 365]];
let pfRange = "12M";
const rangeDays = () => RANGES.find(r => r[0] === pfRange)[1];
function inRange(all) {
  const cut = new Date(Date.parse(all.at(-1)[0]) - rangeDays() * 864e5).toISOString().slice(0, 10);
  return all.filter(p => p[0] > cut);
}
function historyChart(all) {
  if (!all || all.length < 2) return '<div class="empty">The value history appears after the next daily run.</div>';
  const days = rangeDays(), pts = inRange(all), v = pts.map(p => p[1]);
  if (pts.length < 2) return '<div class="empty">Not enough days in this range yet.</div>';
  const lo = Math.min(...v), hi = Math.max(...v), W = 1000, H = 220, pad = 10;
  const x = i => i / (v.length - 1) * W, y = t => H - pad - (hi > lo ? (t - lo) / (hi - lo) : .5) * (H - 2 * pad);
  const line = v.map((t, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(t).toFixed(1)}`).join("");
  const chg = v.at(-1) - v[0], cls = chg > v[0] * 0.02 ? "up" : chg < -v[0] * 0.02 ? "down" : "flat";
  const short = all.length < days * 0.9;   // less history than the range asks for
  return `<div class="hist-head"><div><span class="hv">${f2(v.at(-1))} <small>Tix</small></span>
      <span class="${cls === "flat" ? "muted" : cls}">${chg >= 0 ? "+" : "−"}${f2(Math.abs(chg))} (${pct(v[0] ? chg / v[0] * 100 : null)})</span>
      <span class="muted">since ${esc(pts[0][0])}</span></div>
      <div class="seg">${RANGES.map(([k]) => `<button class="btn sm${k === pfRange ? " on" : ""}" data-range="${k}">${k}</button>`).join("")}</div></div>
    <div class="hist" data-n="${pts.length}">
      <svg class="chart big ${cls}" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">
        <path class="area" d="${line}L${W},${H}L0,${H}Z"/><path d="${line}" vector-effect="non-scaling-stroke"/>
        <line class="cross" y1="0" y2="${H}" vector-effect="non-scaling-stroke" hidden/></svg>
      <div class="hist-tip" hidden></div></div>
    <div class="chart-legend"><span>${esc(pts[0][0])}</span><span>low ${f2(lo)} · high ${f2(hi)}${short ? ` · history starts ${esc(all[0][0])} (${all.length} days so far)` : ""}</span><span>${esc(pts.at(-1)[0])}</span></div>`;
}
function bindHistory(el, all) {
  el.querySelectorAll("[data-range]").forEach(b => b.addEventListener("click", () => {
    pfRange = b.dataset.range; $("#pf-hist").innerHTML = historyChart(all); bindHistory(el, all); }));
  const box = $(".hist", el); if (!box) return;
  const pts = inRange(all), cross = $(".cross", box), tip = $(".hist-tip", box);
  box.addEventListener("mousemove", e => {
    const r = box.getBoundingClientRect(), i = Math.round(Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)) * (pts.length - 1));
    const px = i / (pts.length - 1) * 1000;
    cross.setAttribute("x1", px); cross.setAttribute("x2", px); cross.hidden = false;
    tip.innerHTML = `<b>${f2(pts[i][1])}</b> Tix<br><span class="muted">${esc(pts[i][0])}</span>`; tip.hidden = false;
    const left = i / (pts.length - 1) * r.width;
    tip.style.left = Math.min(r.width - tip.offsetWidth, Math.max(0, left - tip.offsetWidth / 2)) + "px";
  });
  box.addEventListener("mouseleave", () => { cross.hidden = true; tip.hidden = true; });
}

function renderPortfolio() {
  POP.clear();
  const el = $("#tab-portfolio");
  if (!ME) { el.innerHTML = signInPanel("your collection and profit"); return; }
  const rows = ME.collection.map(c => {
    const price = c.catid === 1 ? 1 : c.tix, p = ME.positions[c.catid];
    const pnl = p && p.avg != null && price != null ? (price - p.avg) * p.known_qty : null;
    return {...c, price, total: price != null ? price * c.qty : null, p, pnl,
            pnlPct: p && p.avg ? (price / p.avg - 1) * 100 : null};
  });
  const priced = rows.filter(r => r.total != null), value = priced.reduce((a, r) => a + r.total, 0);
  const pos = Object.values(ME.positions), cost = pos.reduce((a, p) => a + p.cost, 0);
  const known = rows.filter(r => r.p && r.p.avg != null && r.price != null).reduce((a, r) => a + r.price * r.p.known_qty, 0);
  const open = ME.lots.filter(l => l.status === "estimated" || l.status === "pending").sort((a, b) => b.sk.localeCompare(a.sk));
  const signed = v => `<span class="${v > 0.005 ? "up" : v < -0.005 ? "down" : "muted"}">${v > 0.005 ? "+" : v < -0.005 ? "−" : ""}${f2(Math.abs(v))}</span>`;
  el.innerHTML = `
  <div class="tiles">
    <div class="tile" title="Cardhoarder sell price of each exact printing: what it would cost to buy it again. Bots pay less.">
      <div class="tl">Portfolio value</div><div class="tv">${f2(value)} <small>Tix</small></div><div class="tsub">${priced.reduce((a, r) => a + r.qty, 0)} cards · ${rows.length - priced.length} unpriced</div></div>
    <div class="tile"><div class="tl">Profit / loss</div><div class="tv">${signed(known - cost)} <small>Tix</small></div>
      <div class="tsub">${pct(cost ? (known / cost - 1) * 100 : null)} on ${f2(cost)} cost</div></div>
    <div class="tile"><div class="tl">Realized</div><div class="tv">${signed(ME.realized)} <small>Tix</small></div><div class="tsub">from cards sold or traded away</div></div>
    <div class="tile"><div class="tl">Collection</div><div style="margin-top:8px"><button class="btn primary" id="up">Upload Full Trade List.dek</button>
      <input type="file" id="up-f" accept=".dek" hidden></div><div class="tsub">last upload: ${esc(ME.collection_uploaded_at || "never")}</div></div>
  </div>
  <h2 class="sec">Value history</h2>
  <section class="panel"><div id="pf-hist" class="hist-box">${historyChart(ME.portfolio_history)}</div></section>
  <h2 class="sec">Record a purchase</h2>
  <section class="panel"><div class="form"><input class="q" id="pd-card" placeholder="Card name" style="width:260px">
    <input class="q" id="pd-qty" type="number" min="1" value="1" style="width:70px"><input class="q" id="pd-price" type="number" step="0.001" min="0" placeholder="Tix each" style="width:110px">
    <button class="btn primary" id="pd">Save</button><span class="muted">confirms the newest estimated copies, or records the buy before your next upload</span></div>
  ${open.length ? `<div class="tw"><table><thead><tr><th>Waiting for a price</th><th>Date</th><th class="n">Qty</th><th class="n">Price</th><th>Status</th><th></th></tr></thead><tbody>
    ${open.map(l => `<tr><td class="nm">${esc(l.card)}</td><td>${esc(l.sk.slice(0, 10))}</td><td class="n">${l.qty}</td>
    <td class="n"><input class="q" type="number" step="0.001" min="0" value="${l.price ?? ""}" data-lot="${esc(l.sk)}" style="width:90px"></td>
    <td><span class="badge b-${l.status === "pending" ? "fair" : "dropping"}">${l.status}</span></td><td><button class="btn sm" data-save="${esc(l.sk)}">Save</button></td></tr>`).join("")}
  </tbody></table></div>` : ""}</section>
  <h2 class="sec">Holdings</h2>
  <section class="panel"><div class="ph"><h3>${rows.length} printings</h3><input class="q" id="pf-q" type="search" placeholder="Search"></div>
  <div class="tw"><table id="pf"><thead><tr><th>Card</th><th class="n">Qty</th><th class="n">Price</th><th class="n">30d</th><th>90d</th><th class="n">Total</th><th class="n">Avg cost</th><th class="n">P/L</th></tr></thead><tbody>
  ${rows.sort((a, b) => (b.total ?? -1) - (a.total ?? -1)).map(r => `<tr><td class="nm" data-v="${esc(r.name)}" ${pop(r, ME.series[r.catid])}>${esc(r.name)}<small>${printing(r)}</small></td>
    <td class="n" data-v="${r.qty}">${r.qty}</td><td class="n" data-v="${r.price ?? ""}">${f2(r.price)}</td><td class="n" data-v="${r.change_30d_pct ?? ""}">${pct(r.change_30d_pct)}</td>
    <td>${spark(ME.series[r.catid])}</td><td class="n" data-v="${r.total ?? ""}">${f2(r.total)}</td>
    <td class="n" data-v="${r.p?.avg ?? ""}">${f2(r.p?.avg)}${r.p && (r.p.estimated || r.p.unknown) ? ' <small class="muted" title="Includes an estimated price">est.</small>' : ""}</td>
    <td class="n" data-v="${r.pnl ?? ""}">${r.pnl == null ? '<span class="muted">–</span>' : signed(r.pnl) + " " + pct(r.pnlPct)}</td></tr>`).join("")}
  </tbody></table></div></section>
  <p class="notes">Value = today's Cardhoarder sell price of each exact printing. Profit = today's price minus what the copies still held cost
  (oldest copies leave first when you sell or trade). Event Tickets count 1 Tix each.
  Value history: what the cards you hold today were worth on each past day (not what you held then).</p>`;

  $("#up").addEventListener("click", () => $("#up-f").click());
  $("#up-f").addEventListener("change", async e => {
    const file = e.target.files[0]; if (!file) return;
    try { const {url} = await (await api("POST", "/collection/upload-url")).json();
      const r = await fetch(url, {method: "PUT", body: file}); if (!r.ok) throw new Error("upload failed");
      toast("Uploaded: processing… the page refreshes in a few seconds");
      setTimeout(async () => { await loadMe(); render(); toast("Collection updated"); }, 8000);
    } catch (err) { toast(err.message); }
  });
  $("#pd").addEventListener("click", async () => {
    const card = $("#pd-card").value.trim(), qty = +$("#pd-qty").value, price = parseFloat($("#pd-price").value);
    if (!card || !(qty > 0) || isNaN(price)) return toast("Card, quantity and price, please");
    try { const r = await (await api("POST", "/lots/paid", {card, qty, price})).json();
      toast(`${r.confirmed} confirmed, ${r.pending} recorded as pending${r.not_recorded ? `, ${r.not_recorded} not recorded (unknown card?)` : ""}`);
      await loadMe(); render(); } catch (err) { toast(err.message); }
  });
  el.querySelectorAll("[data-save]").forEach(b => b.addEventListener("click", async () => {
    const v = parseFloat(el.querySelector(`[data-lot="${CSS.escape(b.dataset.save)}"]`).value);
    if (isNaN(v)) return toast("Type the price");
    try { await api("PUT", "/lots", {sk: b.dataset.save, price: v}); toast("Saved"); await loadMe(); render(); } catch (err) { toast(err.message); }
  }));
  $("#pf-q").addEventListener("input", e => { const q = e.target.value.toLowerCase();
    [...$("#pf").tBodies[0].rows].forEach(r => r.hidden = !r.cells[0].textContent.toLowerCase().includes(q)); });
  sortable($("#pf")); cardPopup(el); bindHistory(el, ME.portfolio_history || []);
}

// ---------------------------------------------------------------- boot
async function loadMe() {
  try { ME = await (await api("GET", "/me")).json(); } catch { ME = null; }
}

function render() {
  const id = (location.hash.slice(1) || "trader"), ok = $(`#tab-${id}`) ? id : "trader";
  document.querySelectorAll(".tab").forEach(t => t.hidden = t.id !== `tab-${ok}`);
  document.querySelectorAll(".tabs a").forEach(a => a.setAttribute("aria-current", a.hash === `#${ok}` ? "page" : "false"));
  ({trader: renderTrader, wishlist: renderWishlist, portfolio: renderPortfolio})[ok]();
  const b = $("#auth"); b.textContent = ME ? "Sign out" : "Sign in"; b.onclick = ME ? logout : login;
}

(async () => {
  CFG = await (await fetch("config.json")).json();
  await finishLogin();
  [MARKET, NAMES] = await Promise.all([fetch("data/market.json").then(r => r.json()), fetch("data/names.json").then(r => r.json())]);
  $("#updated").textContent = `Market data ${MARKET.generated.replace("T", " ").slice(0, 16)} UTC`;
  await loadMe();
  addEventListener("hashchange", render);
  render();
})();
