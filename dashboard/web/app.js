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
const FAILED = {};   // endpoint -> what its latest request ended with: "HTTP 500", NO_ANSWER or NOT_READ
const FAILED_AT = {};  // endpoint -> when the failure that still lasts began (ms)
const GOT_AT = {};     // endpoint -> when its last good body came (ms)
const HELD = {};       // endpoint -> the tag (ETag) of the answer D holds
const ASKED_AT = {};   // endpoint -> since when an answer is awaited (ms); none while nothing is under way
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
// Every source is drawn when it answers, and a part waits only for its own (PARTS in main.js says which part
// needs which source). Whoever needs what a source holds reads D[k]; quiet(k) is what to show without it.
const NO_ANSWER = "응답 없음", NOT_READ = "알 수 없는 형식";
// What a body must have to be the one this page knows. Anything else counts as lost, for everybody: a page
// older than its server never reads "none" or "no fault" out of an answer it does not understand.
const SHAPE = {
  state: b => typeof b.ok === "boolean", runs: b => Array.isArray(b.runs), spend: b => !!b.total && Array.isArray(b.entries), verdicts: b => Array.isArray(b.verdicts),
  media: b => b.shape === 2 && Array.isArray(b.projects), prs: b => Array.isArray(b.prs), scenes: b => Array.isArray(b.scenes),
};
const CLOCK_MS = 5 * 60e3;  // what only the time changes (a record that stands still, the last day) is looked at this often
const LOADED = {};  // endpoint -> the number of the newest round it has answered
let loadRound = 0, drawnAll = Date.now();
// Since when `k` is awaited (ms), or null: nothing is under way.
const waiting = k => ASKED_AT[k] || null;
function loadTake(k, n, res) {  // -> whether it was a good answer
  if (n < (LOADED[k] || 0)) return false;  // an older answer never replaces a newer one
  if (res.same && res.tag !== HELD[k]) return false;  // the same as what another round has replaced meanwhile
  LOADED[k] = n;
  delete ASKED_AT[k];
  if (res.same) {  // an answer like any other, but nothing to read or to draw, except a loss that is over
    GOT_AT[k] = lastOk = Date.now();
    if (FAILED[k] || FAILED_AT[k]) { delete FAILED[k]; delete FAILED_AT[k]; drawSoon(k); }
    return true;
  }
  const good = res.ok && !!res.body && typeof res.body === "object" && SHAPE[k](res.body);
  if (good) { D[k] = res.body; HELD[k] = res.tag; GOT_AT[k] = lastOk = Date.now(); delete FAILED[k]; delete FAILED_AT[k]; }
  else {
    FAILED_AT[k] = FAILED_AT[k] || Date.now();
    FAILED[k] = res.offline ? NO_ANSWER : res.why === "http" ? "HTTP " + res.status : NOT_READ;
  }
  drawSoon(k);
  return good;
}
// One round: every source asked at once. Resolves when all have answered or failed and the page shows it.
// `renew`: the reader's own refresh, or the first look after waking: the first answer tells serverBack.
// `only`: the sources to ask, when not all (a hidden page, shell.js); such a round wakes nothing else.
async function load({ renew = false, only = null } = {}) {
  const n = ++loadRound, had = new Set(Object.keys(FAILED));
  let told = false;
  await Promise.all((only || ENDPOINTS).map(async k => {
    ASKED_AT[k] = ASKED_AT[k] || Date.now();
    const res = await askEarly("/api/" + k, { have: HELD[k] }), lost = serverLost();
    if (!loadTake(k, n, res) || told || !(lost || renew)) return;
    told = true;
    if (only) return;  // back after a loss, and nobody looks: the rest is asked for once more, below
    // the server is there again: what the others failed with was its loss, and they are being asked
    if (lost) for (const x of ENDPOINTS) if (waiting(x)) delete FAILED[x];
    serverBack(lost ? "back" : "renew");
  }));
  drawNow(Date.now() - drawnAll > CLOCK_MS);
  if (only && told) return load();
  const gone = Object.keys(FAILED).filter(k => !had.has(k));
  if (gone.length && gone.length < ENDPOINTS.length) said(`${gone.map((k, i) => i < gone.length - 1 ? SOURCE_KO[k].slice(0, -1) : SOURCE_KO[k]).join(", ")} 불러오지 못했습니다.`);  // all of them: the band says it
}
// Answers that arrive together are drawn together. A timer, not a frame: a page in the background gets no
// frames, and its tab still counts what waits.
const CHANGED = new Set();
let drawTimer = 0;
function drawSoon(k) {
  CHANGED.add(k);
  drawTimer = drawTimer || setTimeout(() => drawNow(), 16);
}
function drawNow(all = false) {
  clearTimeout(drawTimer);
  drawTimer = 0;
  if (!CHANGED.size && !all) return;
  if (all) drawnAll = Date.now();
  const changed = all ? null : new Set(CHANGED);
  CHANGED.clear();
  SAID.mute = true;  // the refresh is nobody's act (ui.js)
  try { render(changed); } finally { SAID.mute = false; }
  layerFollow();
}

// The server is back: the first good answer after a loss ("back"), after [다시 연결], [다시 시도] or the refresh
// button, and after waking ("renew"). onServerBack(fn): fn(why) asks again at once for what its view holds
// beside the sources above (pictures, 3D, live, the editor). When it returns a promise, the page says that it is
// up to date only once that is settled.
const BACK = { fns: [], work: null };
const onServerBack = fn => { BACK.fns.push(fn); };
function serverBack(why) {
  const work = BACK.work = Promise.allSettled(BACK.fns.map(async fn => fn(why))).then(got => {
    for (const g of got) if (g.status === "rejected") console.error("onServerBack", g.reason);
    if (BACK.work === work) BACK.work = null;
  });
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
  if (!codes.length) return ENDPOINTS.some(k => FAILED[k] === NOT_READ) ? { silent: false, code: null, text: "서버의 답을 이해하지 못했습니다." }
    : { silent: true, code: null, text: "서버가 응답하지 않습니다." };
  const code = codes.find(c => c >= 500) || codes[0];
  return { silent: false, code, text: `서버가 오류로 답했습니다(HTTP ${code}).` };
}
const clockOf = ms => ms ? KST.format(new Date(ms)) : null;
// One line inside a section, behind a "!": amber for a caution, red ({ lost: true }) for whatever could not be
// loaded or read. A lost load is red wherever it is named.
const quietNote = (text, { lost = false, ...attrs } = {}) => h("p", { ...attrs, class: lost ? "quiet lost" : "quiet" }, text);
// What stands in place of the data of `k`, or null when it is here. Not here yet: the line that waits. Lost:
// lostData(k); with the whole server lost only what would stand here, since the band and the headline say the loss.
// Older data that is still shown is dated by the band over the view (renderBand in shell.js), which pushes nothing.
function quiet(k) {
  if (D[k]) return null;
  if (!FAILED[k]) return waitLine(k);
  return serverLost() ? h("p", { class: "empty small" }, `서버와 연결되면 ${SOURCE_KO[k]} 보여 줍니다.`) : lostData(k);
}
// What quiet(k) depends on, for a view that draws only when something changed.
const quietKey = k => D[k] ? "here" : !FAILED[k] ? "wait" : serverLost() ? "server" : FAILED[k] + (FAILED_AT[k] || "");
// The line of a part whose source has not answered yet. After WAIT_LONG_MS it says that this takes longer than
// usual. tickWaits() keeps every element with data-wait current, also those that stand in index.html.
const WAIT_LONG_MS = 4000;
const waitText = (k, ms) => `${SOURCE_KO[k]} ${ms < WAIT_LONG_MS ? "불러오는 중입니다." : "기다리는 중입니다. 평소보다 오래 걸립니다."}`;
const waitLine = k => h("p", { class: "empty small", "data-wait": k }, waitText(k, Date.now() - (waiting(k) || Date.now())));
function tickWaits() {
  for (const el of document.querySelectorAll("[data-wait]")) {
    const k = el.dataset.wait, t = waitText(k, Date.now() - (waiting(k) || Date.now()));
    if (el.textContent !== t) el.textContent = t;
  }
}
// A view whose main data never came, at the size of an empty state: what failed, since when, what
// happens next, and the raw error. No live region: every refresh draws it again. load() says a new failure once.
function lostData(k) {
  const since = clockOf(FAILED_AT[k]);
  return h("div", { class: "empty lost" }, h("b", null, `${SOURCE_KO[k]} 불러오지 못했습니다`),
    h("p", null, since ? `${since}부터 받지 못했습니다. ` : null, RETRY_KO),
    FAILED[k] && FAILED[k] !== NO_ANSWER ? h("p", { class: "why" }, `받은 오류: ${FAILED[k]}`) : null, againBox("다시 시도", k));
}
// ---- what a list left out ----
// The server names each record it could not read: "<root>/<file>: <why>", in `errors` or `warnings` of the source.
const LEFT = {  // source -> [what it could not read, where the lines are, whether each is missing from the list]
  runs: ["실행 기록 파일", b => [...(b.errors || []), ...(b.warnings || [])], false], scenes: ["장면 파일", b => [...(b.errors || []), ...(b.warnings || [])], true],
  media: ["그림 파일", b => b.errors || [], true], verdicts: ["판정 기록", b => b.errors || [], true],
  spend: ["지출 기록", b => [...(b.errors || []), ...(b.unlisted_errors || [])], true], state: ["진행 기록의 항목", b => b.warnings || [], true],
};
const LEFT_EMPTIED = /비워 두었습니다$/;  // the record is in the list, only a value of it is not (records.not_numbers)
const LEFT_WHY = [  // the reader's words for the parser's; its own stand in the tooltip
  [/YAML/, "YAML 형식이 맞지 않습니다"], [/JSON|Expecting|line \d+ column|Extra data|Unterminated|Invalid control/, "JSON 형식이 맞지 않습니다"], [/read cap|too large/i, "파일이 너무 큽니다"],
  [/^(bad|negative) usd/, "금액이 0 이상의 숫자가 아닙니다"], [/outside/, "읽을 수 있는 폴더 밖에 있습니다"], [/secret/, "비밀 파일이라 읽지 않습니다"], [/Permission/i, "읽을 권한이 없습니다"], [/No such file|not found/i, "파일이 없습니다"],
];
function leftWhy(line) {
  const at = line.indexOf(": "), file = at > 0 ? line.slice(0, at) : line, raw = at > 0 ? line.slice(at + 2) : line, hit = LEFT_WHY.find(([re]) => re.test(raw));
  return { file, why: hit ? hit[1] : /[가-힣]/.test(raw) ? raw : "내용의 형식이 맞지 않습니다", raw: line };
}
// The line of a list that left something out: how many, and behind it which file and why; null when it holds all.
// A record that only lost a value is counted apart: it is in the list, and in the sums as far as it has numbers.
//   only  line => boolean: the lines this list is about (as the server wrote them); default all
//   says  the sentence after "<what> N건을 읽지 못": default "해 이 목록에서 뺐습니다."
function leftOut(k, { only = null, says = null } = {}) {
  const [what, from, missing] = LEFT[k], rows = D[k] ? from(D[k]).filter(only || (() => true)).map(leftWhy) : [], key = "left:" + k;
  if (!rows.length) return null;
  const emptied = rows.filter(r => LEFT_EMPTIED.test(r.raw)).length, lost = rows.length - emptied;
  const told = [lost ? `${what} ${lost}건을 읽지 못${says || (missing ? "해 이 목록에서 뺐습니다." : "했습니다. 이 목록에서 빠졌거나 일부가 비어 있을 수 있습니다.")}` : null,
    emptied ? `${lost ? "다른" : what} ${emptied}건은 숫자가 아닌 값을 비워 두었습니다.` : null].filter(Boolean).join(" ");
  const d = h("details", { class: "left-out", "data-k": key },
    h("summary", { class: "quiet lost", "data-f": key }, h("span", null, told)),
    h("ul", null, rows.map(r => h("li", { title: r.raw }, h("span", { class: "mono" }, r.file), " ", r.why))));
  d.open = OPEN.has(key);
  return d;
}
function guarded(id, title, fn) {
  try { fn(); } catch (err) {
    console.error(id, err);
    const msg = quietNote("이 부분을 그리지 못했습니다 (" + (err && err.message || err) + ").", { lost: true });
    if (title) section(id, title, null, msg); else $(id).replaceChildren(msg);
  }
}
