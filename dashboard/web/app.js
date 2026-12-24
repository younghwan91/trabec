// trabec research dashboard: the helpers and the live API's data, shared by every classic script of
// the page (index.html lists them in order: ui.js the shared parts, shell.js the frame, one script
// per view, main.js the start). The research views are read-only; the 문제 편집 tab (editor.js)
// exists only when the editor is on. Every value from the API reaches the page as a text node or a checked attribute; nothing
// is parsed as HTML (tests/dashboard/test_web.py fails on innerHTML and friends).
"use strict";

const ENDPOINTS = ["state", "runs", "spend", "verdicts", "media", "prs", "scenes"];
const REFRESH_MS = 30000;
const STALE_S = 90;  // no successful answer for this long: the freshness dot turns red
const MAX = 5;       // items shown per group before "N개 더"
const DAY = 86400e3;

const D = {};        // last good body per endpoint (kept when a later request fails)
const FAILED = {};   // endpoint -> error text of the latest failed request
const FAILED_AT = {};  // endpoint -> when the failure that still lasts began (ms)
const GOT_AT = {};     // endpoint -> when its last good body came (ms)
let lastOk = null;
const OPEN = new Set();  // keys of <details> the reader opened, kept across re-renders

// ---- DOM helpers: text only --------------------------------------------------------------------
const $ = id => document.getElementById(id);

function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : String(v));
  }
  add(el, kids);
  return el;
}
function add(el, kids) {
  for (const k of kids.flat(Infinity)) {
    if (k == null || k === false || k === "") continue;
    el.append(k instanceof Node ? k : String(k));  // a string becomes a text node
  }
  return el;
}
// The element's children replaced by `kids`; null and false draw nothing (replaceChildren(null)
// would write the word "null").
function fill(el, ...kids) {
  el.replaceChildren();
  return add(el, kids);
}
const safeHref = u => typeof u === "string" && /^https?:\/\//i.test(u) ? u : null;
const mediaUrl = u => typeof u === "string" && u.startsWith("/files/") && !u.includes("..") ? u : null;

function bar(percent, extraClass, thin) {
  const i = h("i", { class: extraClass || null });
  i.style.width = (percent == null ? 0 : Math.max(0, Math.min(100, percent))) + "%";
  return h("div", { class: "bar" + (thin ? " thin" : "") }, i);
}

// ---- formatting --------------------------------------------------------------------------------
const isNum = v => typeof v === "number" && Number.isFinite(v);
const fmtUsd = (v, d = 2) => isNum(v) ? v.toFixed(d) : "—";
const fmtPct = v => isNum(v) ? String(Math.round(v)) : "—";
// Money without its unit: one run or job to 3 decimals, a total ({ total: true }) to 2. An amount that
// would round to zero says it is under the last digit, never "0.000".
function fmtMoney(v, { total = false } = {}) {
  if (!isNum(v)) return "—";
  const d = total ? 2 : 3, least = 10 ** -d, a = Math.abs(v), sign = v < 0 ? "\u2212" : "";
  return a > 0 && a < least / 2 ? `${sign}<${least.toFixed(d)}` : (Number(a.toFixed(d)) ? sign : "") + a.toFixed(d);
}
// "80%", "\u22121.1%"; { signed: true } writes the plus of a change, too.
function fmtPercent(v, { digits = 0, signed = false } = {}) {
  if (!isNum(v)) return "—";
  const t = Math.abs(v).toFixed(digits), sign = !Number(t) ? "" : v < 0 ? "\u2212" : signed ? "+" : "";
  return `${sign}${t}%`;
}
const ratio = (a, b) => isNum(a) && isNum(b) && b > 0 ? Math.max(0, a / b * 100) : null;
const KST = new Intl.DateTimeFormat("ko-KR", { timeZone: "Asia/Seoul", month: "long", day: "numeric",
  hour: "2-digit", minute: "2-digit", hourCycle: "h23" });

// state.json not rewritten for this long: the controller may have stalled (주의, not 고장)
const STALE_H = 6;
const isStale = iso => !!iso && !Number.isNaN(Date.parse(iso)) && Date.now() - Date.parse(iso) > STALE_H * 3600 * 1000;
const FUTURE_S = 120;  // a time further ahead than this is wrong at the source (e.g. KST written as UTC)
const isFuture = iso => Date.parse(iso) - Date.now() > FUTURE_S * 1000;
function ago(iso) {
  const t = Date.parse(iso);
  if (!iso || Number.isNaN(t)) return "—";
  if (isFuture(iso)) return KST.format(new Date(t)) + " (미래 시각)";
  const s = Math.max(0, Math.round((Date.now() - t) / 1000));
  if (s < 60) return s + "초 전";
  if (s < 3600) return Math.round(s / 60) + "분 전";
  if (s < 86400) return Math.round(s / 3600) + "시간 전";
  return Math.round(s / 86400) + "일 전";
}
// The full time, for a detail line and a tooltip: "12월 22일 10:55". A list says when(iso) instead.
const fullTime = iso => !iso || Number.isNaN(Date.parse(iso)) ? "—" : KST.format(new Date(iso));
function when(iso) {  // relative time; the ticker keeps it current without a re-render
  const t = Date.parse(iso);
  if (!iso || Number.isNaN(t)) return "—";
  return h("span", { class: "ago", "data-iso": iso, title: KST.format(new Date(t)) + " KST" }, ago(iso));
}
function tickAges() {  // an age that did not change is not written again: a live region around it would speak
  for (const el of document.querySelectorAll(".ago[data-iso]")) { const t = ago(el.dataset.iso); if (el.textContent !== t) el.textContent = t; }
}
const est = on => on ? [" ", h("span", { class: "est" }, "추정")] : null;

function more(key, items, fn, label) {
  const head = items.slice(0, MAX).map(fn);
  if (items.length <= MAX) return head;
  const d = h("details", { class: "more", "data-k": key }, h("summary", null, `${items.length - MAX}${label}`),
    items.slice(MAX).map((x, j) => fn(x, j + MAX)));
  if (OPEN.has(key)) d.open = true;
  return [...head, d];
}
document.addEventListener("toggle", e => {
  const k = e.target.dataset && e.target.dataset.k;
  if (k) e.target.open ? OPEN.add(k) : OPEN.delete(k);
}, true);

// ---- loading -----------------------------------------------------------------------------------
async function fetchJson(k) {
  // a request that hangs fails before the next refresh, so none pile up or answer late
  const r = await fetch("/api/" + k, { cache: "no-store", signal: AbortSignal.timeout(20000) });
  if (!r.ok) throw new Error("HTTP " + r.status);
  return r.json();
}
async function load() {
  const got = await Promise.allSettled(ENDPOINTS.map(fetchJson)), had = new Set(Object.keys(FAILED));
  got.forEach((g, i) => {
    const k = ENDPOINTS[i];
    if (g.status === "fulfilled" && g.value && typeof g.value === "object") { D[k] = g.value; GOT_AT[k] = Date.now(); delete FAILED[k]; delete FAILED_AT[k]; return; }
    FAILED_AT[k] = FAILED_AT[k] || Date.now();
    FAILED[k] = g.status === "rejected" ? (g.reason && g.reason.message) || String(g.reason) : "빈 응답";
  });
  if (got.some(g => g.status === "fulfilled")) lastOk = Date.now();
  SAID.mute = true;  // the refresh is nobody's act (ui.js)
  try { render(); } finally { SAID.mute = false; }
  const lost = Object.keys(FAILED).filter(k => !had.has(k));
  if (lost.length && lost.length < ENDPOINTS.length) said(`${lost.map((k, i) => i < lost.length - 1 ? SOURCE_KO[k].slice(0, -1) : SOURCE_KO[k]).join(", ")} 불러오지 못했습니다.`);  // all of them: the band says it
  layerFollow();
}

// A section shows its own quiet error; one broken section never stops the others.
function section(id, title, sub, body) {
  const el = $(id);
  el.replaceChildren(secTitle(title, sub));
  add(el, [body]);
  return el;
}
// What each endpoint holds, in the reader's words; its address and the raw error are in the tooltip.
const SOURCE_KO = { state: "진행 기록을", runs: "실행 기록을", spend: "지출 기록을", verdicts: "판정 기록을", media: "그림 목록을", prs: "PR 목록을", scenes: "장면 목록을" };
const RETRY_KO = `${REFRESH_MS / 1000}초마다 다시 시도합니다.`;
// Whether the server is lost, when no endpoint gave data at the last load: null while one does, else {silent, code,
// text}. An HTTP error is an answer, so one is enough to say that the server is there; 502 and 504 are not its
// own: `tailscale serve` in front of it gives them for a server that does not answer.
function serverLost() {
  if (!ENDPOINTS.every(k => FAILED[k])) return null;
  const codes = ENDPOINTS.map(k => /^HTTP (\d{3})$/.exec(FAILED[k])).filter(Boolean).map(m => Number(m[1])).filter(c => c !== 502 && c !== 504);
  if (!codes.length) return { silent: true, code: null, text: "서버가 응답하지 않습니다." };
  const code = codes.find(c => c >= 500) || codes[0];
  return { silent: false, code, text: `서버가 오류로 답했습니다(HTTP ${code}).` };
}
const clockOf = ms => ms ? KST.format(new Date(ms)) : null;
// One line inside a section, behind a "!": amber for a caution, red ({ lost: true }) for whatever could not be
// loaded or read. A lost load is red wherever it is named.
const quietNote = (text, { lost = false, ...attrs } = {}) => h("p", { ...attrs, class: lost ? "quiet lost" : "quiet" }, text);
// What a view shows above its data when `k` failed, or null: one line that dates the older data still
// on the page, or lostData(k) when there is none.
function quiet(k) {
  if (!FAILED[k]) return null;
  if (!D[k]) return lostData(k);
  return quietNote(`${SOURCE_KO[k]} 새로 불러오지 못해 ${GOT_AT[k] ? clockOf(GOT_AT[k]) + "에" : "앞서"} 받은 내용을 보여 줍니다. ${RETRY_KO}`,
    { lost: true, title: `/api/${k}: ${FAILED[k]}` });
}
// A view whose main data never came, at the size of an empty state: what failed, since when, what
// happens next, and the raw error. No live region: every refresh draws it again. load() says a new failure once.
function lostData(k) {
  const since = clockOf(FAILED_AT[k]);
  return h("div", { class: "empty lost" }, h("b", null, `${SOURCE_KO[k]} 불러오지 못했습니다`),
    h("p", null, since ? `${since}부터 받지 못했습니다. ` : null, RETRY_KO),
    FAILED[k] ? h("p", { class: "why" }, `받은 오류: ${FAILED[k]}`) : null);
}
function guarded(id, title, fn) {
  try { fn(); } catch (err) {
    console.error(id, err);
    const msg = quietNote("이 부분을 그리지 못했습니다 (" + (err && err.message || err) + ").", { lost: true });
    if (title) section(id, title, null, msg); else $(id).replaceChildren(msg);
  }
}
