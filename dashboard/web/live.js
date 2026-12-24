// trabec research dashboard: 실시간: running optimisations and their live 3D view.
// A classic script of the page, loaded in index.html's order; it shares app.js's helpers and state.
"use strict";

// ---- 실시간: running optimisations (trabec p0 run --live), shown while they run ------------------
// A short poll: /api/live every LIVE_LIST_MS for the list, and while a live view is open its frame
// every LIVE_FRAME_MS; the density is fetched only when the frame names a new one. Every live
// frame carries a "결과 아님" badge from liveBadge: an unfinished shape is never shown as a result,
// and a run that ended or stopped is never called 진행 중.
const LIVE_LIST_MS = 5000, LIVE_FRAME_MS = 500;
// a run that stopped writing frames: read again slowly (it may go on)
const LIVE_IDLE_MS = 10000;
const LIVE_LABEL = "진행 중 — 결과 아님";
const LIVE_LIMIT_MS = 10000;  // a request without an answer for this long has failed
const LIVE_UNHEARD_S = 60;    // a run nobody has heard of for this long is no longer called 진행 중
let LIVE_AT = 0, LIVE_ASKED = 0, LIVE_ASKED_AT = 0;  // when the list was last answered (ms); which question was the last, and when
let LIVE = null, LIVE_RUN = null, LIVE_TIMER = null, LIVE_RHO = null, LIVE_LAST = null;
let LIVE_CURVE_STEP = null, LIVE_CURVE_AT = 0;  // the step the curve was read at, and when
const LIVE_CURVE_MS = 2000;  // the curve is read at most this often while steps come in
let LIVE_KEY = "wait";  // what was last said of the open run (liveNews)
let LIVE_TOKEN = 0;  // one tick chain per opened view: a tick of an earlier open stops itself
const liveUrl = u => typeof u === "string" && u.startsWith("/api/live/") && !u.includes("..") ? u : null;
const threshold = () => Math.min(0.95, Math.max(0.05, Number($("v3d-thr").value) || 0.5));
const g4 = (v, d = 4) => isNum(v) ? String(Number(v.toPrecision(d))) : "—";
function liveStat(f) {
  return [`반복 ${f.step}회`, `J ${g4(f.J)}`, `β ${g4(f.beta, 3)}`, isNum(f.change) ? `변화 ${f.change.toFixed(3)}` : null]
    .filter(Boolean).join(" · ");
}
// The live view's badge, from the frame: 진행 중 only while the run writes frames; a final frame
// says the optimisation ended, a silent run that it stopped. None of them is a result.
function liveBadge(f, unheard = false) {  // unheard: no answer of the server for so long that the frame's word is old
  if (f && !f.final && unheard) return { key: "unheard", short: "소식 없음", text: "소식 없음 — 결과 아님", tip: "서버의 답이 없어 지금도 진행 중인지 알 수 없습니다. 마지막으로 받은 모양이며 결과가 아닙니다." };
  if (!f) return { key: "wait", short: "결과 아님", text: "결과 아님", tip: "아직 첫 프레임을 받지 못했습니다. 실시간 모양은 결과가 아닙니다." };
  if (f.final) return { key: "ended", short: "최적화 끝", text: "최적화 끝 — 결과 아님",
    tip: "최적화가 끝난 마지막 밀도입니다. 0/1 설계와 그 평가는 실행이 끝나면 [3D 보기]에서 봅니다." };
  if (!f.live) return { key: "stopped", short: "멈춤", text: "멈춤 — 결과 아님", tip: "실행이 한동안 새 프레임을 쓰지 않았습니다. 마지막 밀도이며 결과가 아닙니다." };
  return { key: "live", short: "진행 중", text: LIVE_LABEL, tip: "최적화 중인 모양입니다. 0/1 설계도, 평가된 결과도 아닙니다." };
}
// The wait before the next frame read in ms, or null: none after the final frame.
function liveDelay(f) {
  if (f && f.final) return null;
  return f && !f.live ? LIVE_IDLE_MS : LIVE_FRAME_MS;
}
// The wait after the n-th failed read in a row: doubling from LIVE_FRAME_MS up to LIVE_IDLE_MS.
function liveRetry(n) {
  return Math.min(LIVE_IDLE_MS, LIVE_FRAME_MS * 2 ** Math.max(1, n));
}
// The footer's words for the wait in use (null: the final frame, no more reads).
function liveEvery(ms) {
  return ms == null ? "마지막 프레임 · 더 읽지 않음" : `${ms / 1000}초마다 확인`;
}
// What a listener hears of a running shape: that it ended, stopped, is gone or cannot be read, once each, and that it
// goes on after that; never the frames. was, now: the badge's key (liveBadge) or "lost" or "gone"; null: nothing to say.
function liveNews(was, now) {
  if (was === now) return null;
  return { ended: "최적화가 끝났습니다. 마지막 밀도이며 결과가 아닙니다.", stopped: "실행이 멈췄습니다. 마지막 밀도이며 결과가 아닙니다.",
    lost: "실시간 기록을 불러오지 못했습니다. 계속 다시 시도합니다.", gone: "실시간 기록이 지워졌습니다. 마지막 밀도이며 결과가 아닙니다.", live: was === "wait" ? null : "다시 진행 중입니다." }[now] || null;
}
function liveSay(now) {
  const words = liveNews(LIVE_KEY, now);
  LIVE_KEY = now;
  if (words) said(words);
}
// How old a frame's news is by now, in s: its own age when it came, and the time since (ms).
const liveAge = (f, at, now = Date.now()) => (f.age_seconds || 0) + Math.max(0, now - at) / 1000;
const liveUnheard = (f, at, now = Date.now()) => now - at > 1.5 * LIVE_LIST_MS && liveAge(f, at, now) >= LIVE_UNHEARD_S;
// The age in words. While answers come, the frame's own; without one it goes on counting, and says so after a minute.
function liveAgeWords(f, at, now = Date.now()) {
  const s = Math.round(liveAge(f, at, now)), min = Math.floor(s / 60);
  if (liveUnheard(f, at, now)) return min < 60 ? `${min}분째 소식이 없습니다` : `${Math.floor(min / 60)}시간째 소식이 없습니다`;
  return `${s}초 전 갱신`;
}
const liveTime = (f, at) => `${clockOf(at - 1000 * (f.age_seconds || 0))} 기록`;  // when the step and J were written
function liveBadgeEl(f, small, unheard = false) {
  const b = liveBadge(f, unheard);
  return h("span", { class: "vbadge " + (b.key === "live" ? "live" : b.key === "wait" ? "wait" : "ended"), title: b.tip }, small ? b.short : b.text);
}
// What the badge beside it does not say; null: nothing.
function liveState(f) {
  if (f.final) return "0/1 설계와 평가는 실행이 끝나면 [3D 보기]에서";
  if (!f.live) return `마지막 기록 ${Math.round(f.age_seconds)}초 전`;
  return null;
}
async function loadLive() {
  const asked = ++LIVE_ASKED;
  LIVE_ASKED_AT = Date.now();
  const got = await askServer("/api/live", { limit: LIVE_LIMIT_MS });
  if (got.ok && got.body && Array.isArray(got.body.live)) {  // else the last list stays, and its age goes on
    if (asked < LIVE_ASKED && LIVE_AT > Date.now() - LIVE_LIST_MS) return;  // a newer one was answered already
    LIVE = got.body;
    LIVE_AT = Date.now();
  }
  // a row that ends with the focus on its button leaves it to the next one, else to what follows the strip
  keepFocus($("live"), () => guarded("live", "실시간", renderLive), near => near || $("home").querySelector("button") || $("view-title"));
  layerFollow();
}
// The strip on 개요. It is asked every 5 s, so a run's row is built once and only words that changed are
// written: the button keeps the reader's focus.
const LIVE_ROWS = new Map();  // run id -> {el, badge, name, meta, path, r}
let LIVE_HEAD = null;
function liveRow(r) {
  const row = { r, badge: h("span"), name: h("b"), meta: h("span", { class: "num" }), path: h("span", { class: "muted" }) };
  row.el = h("li", { class: "liverun" }, row.badge, h("div", { class: "what" }, row.name, " ", row.path, h("div", { class: "meta" }, row.meta)),
    row.open = btn("실시간 보기", () => openLive(row.r), { icon: "cube", title: "최적화 중인 모양을 3D로 봅니다 (결과 아님)" }));
  return row;
}
function renderLive() {
  const list = LIVE && Array.isArray(LIVE.live) ? LIVE.live : [], box = $("live");
  $("live-row").hidden = !list.length;
  if (!LIVE_HEAD || !box.contains(LIVE_HEAD.ul)) {  // the first time, or after guarded() wrote its message
    LIVE_ROWS.clear();
    LIVE_HEAD = { n: h("span", { class: "muted num" }), ul: h("ul") };
    fill(box, secTitle("실시간", LIVE_HEAD.n), LIVE_HEAD.ul);
  }
  shellText(LIVE_HEAD.n, `${list.length}건 · 결과 아님`);
  for (const id of LIVE_ROWS.keys()) if (!list.some(r => r.id === id)) { LIVE_ROWS.get(id).el.remove(); LIVE_ROWS.delete(id); }
  list.forEach((r, i) => {
    if (!LIVE_ROWS.has(r.id)) LIVE_ROWS.set(r.id, liveRow(r));
    const row = LIVE_ROWS.get(r.id), lost = liveUnheard(r, LIVE_AT), b = liveBadge(r, lost).key;
    row.r = r;
    if (row.key !== b) { row.key = b; fill(row.badge, liveBadgeEl(r, true, lost)); }
    if (row.name.textContent !== (r.run || r.path)) { shellText(row.name, r.run || r.path); row.open.setAttribute("aria-label", `실시간 보기: ${r.run || r.path}`); }
    shellText(row.path, `${r.root}/${r.path}`);
    shellText(row.meta, `${liveStat(r)} · ${lost ? `${liveTime(r, LIVE_AT)} · ` : ""}${r.live && !r.final ? liveAgeWords(r, LIVE_AT) : liveState(r)}`);
    if (LIVE_HEAD.ul.children[i] !== row.el) LIVE_HEAD.ul.insertBefore(row.el, LIVE_HEAD.ul.children[i] || null);
  });
}
function stopLive() {
  LIVE_TOKEN++;
  LIVE_RUN = null;
  LIVE_RHO = null;
  LIVE_LAST = null;
  LIVE_FAIL = null;
  LIVE_NEXT = null;
  clearTimeout(LIVE_TIMER);
  $("v3d-live").hidden = true;
  $("v3d-curve").hidden = true;
  LIVE_CURVE_STEP = null;
  LIVE_CURVE_AT = 0;
  delete $("v3d").dataset.mode;
  delete $("v3d").dataset.step;
}
function showLive(f) {
  const shown = VIEWER && VIEWER.live ? VIEWER.live.shown : null;
  $("v3d-live-stat").title = "";
  fill($("v3d-live-stat"), h("b", null, `반복 ${f.step}회`),
    h("span", null, `J ${g4(f.J)}`, isNum(f.change) ? h("span", { class: "muted", title: "마지막 반복에서 밀도가 가장 많이 바뀐 셀의 변화량" }, ` 변화 ${f.change.toFixed(3)}`) : null),
    h("span", { class: "muted" }, [f.final ? null : liveState(f), shown != null ? `셀 ${shown.toLocaleString("ko-KR")}개 표시` : null].filter(Boolean).join(" · ")));
}
// J against the first step of the file, step by step: is the run still getting better? `steps` = [[step, J]].
function liveCurvePath(steps, w, hgt) {
  const pts = (steps || []).filter(p => Array.isArray(p) && isNum(p[0]) && isNum(p[1])), base = pts.length ? pts[0][1] : 0;
  if (pts.length < 2 || !base) return null;
  const ys = pts.map(p => p[1] / base), lo = Math.min(...ys), hi = Math.max(...ys), s0 = pts[0][0], span = pts[pts.length - 1][0] - s0 || 1;
  const xy = pts.map((p, i) => [(p[0] - s0) / span * w, hi > lo ? (hi - ys[i]) / (hi - lo) * hgt : hgt / 2]);
  return { d: xy.map((p, i) => (i ? "L" : "M") + p[0].toFixed(1) + " " + p[1].toFixed(1)).join(""), end: xy[xy.length - 1], now: ys[ys.length - 1], J: pts[pts.length - 1][1], from: s0, to: pts[pts.length - 1][0] };
}
// Where the curve stands: J/J0 as in the run list, where the file holds J0, and the share of the first step,
// which is another base: the run may have begun from a reference, or go on from an earlier one.
function liveCurveWords(c, j0) {
  const part = `${(100 * c.now).toFixed(c.now < 0.1 ? 1 : 0)}%`, of = c.from > 0 ? `반복 ${c.from}회 때의 ${part}` : `첫 반복의 ${part}`;
  return isNum(j0) && j0 > 0 ? `J/J0 ${(c.J / j0).toFixed(3)} · ${of}` : `J가 ${of}`;
}
function drawLiveCurve(body) {
  const W = 200, H = 40, c = liveCurvePath(body.steps, W, H), box = $("v3d-curve");
  box.hidden = !c;
  if (!c) return;
  const s = svg("svg", { viewBox: `-1 -4 ${W + 8} ${H + 8}`, role: "img", "aria-label": `J 곡선, 반복 ${c.to}회까지` });
  s.append(svg("path", { d: c.d }), svg("rect", { x: c.end[0] - 3, y: c.end[1] - 3, width: 6, height: 6 }));
  fill(box, s, h("span", { class: "num" }, liveCurveWords(c, body.j0)));
}
async function readLiveCurve(f, mine) {  // a bonus: a failed read keeps the curve drawn before
  const url = liveUrl(f.steps_url);
  if (!url || f.step === LIVE_CURVE_STEP || (!f.final && Date.now() - LIVE_CURVE_AT < LIVE_CURVE_MS)) return;
  LIVE_CURVE_STEP = f.step;
  LIVE_CURVE_AT = Date.now();
  try {
    const r = await fetch(url, { cache: "no-store" });
    if (r.ok) { const body = await r.json(); if (mine()) drawLiveCurve(body); }
  } catch (e) { LIVE_CURVE_STEP = null; }
}
// The last step and J stay when no answer comes, with their time; under them what is wrong and what comes next.
// LIVE_FAIL: {why: "down" | "gone", text, wait} of the reads that fail now, or null.
let LIVE_FAIL = null, LIVE_HEARD = 0;  // LIVE_HEARD: when the open run's last frame came (ms)
function showLiveLost() {
  const f = LIVE_LAST, box = $("v3d-live-stat"), { why, text, wait, raw } = LIVE_FAIL, next = wait ? `${wait / 1000}초마다 다시 시도합니다.` : "";
  if (!f) { fill(box, h("span", null, [text, next].filter(Boolean).join(" "))); box.title = raw || ""; return; }
  const lost = why === "gone" || liveUnheard(f, LIVE_HEARD);
  showLive(f);
  box.lastElementChild.remove();  // how many cells are drawn gives way to what is wrong
  add(box, [h("span", { class: "muted" }, why === "gone" ? liveTime(f, LIVE_HEARD) : lost ? `${liveTime(f, LIVE_HEARD)} · ${liveAgeWords(f, LIVE_HEARD)}` : liveAgeWords(f, LIVE_HEARD)), h("span", null, [text, next].filter(Boolean).join(" "))]);
  box.title = raw || "";
  liveMark(f, why === "gone" ? "gone" : lost);
}
function liveMark(f, lost = false) {  // the badge of the open run, drawn when it changes
  const b = lost === "gone" ? "gone" : liveBadge(f, lost).key, box = $("v3d-live-badge");
  if (b === box.dataset.key) return;
  box.dataset.key = b;
  const el = () => lost === "gone" ? h("span", { class: "vbadge ended", title: "실시간 기록이 없어졌습니다. 마지막으로 받은 모양이며 결과가 아닙니다." }, "기록 없음 — 결과 아님") : liveBadgeEl(f, false, lost);
  v3dWho(V3D_WHO.title, V3D_WHO.dir, [el()]);
  box.replaceChildren(el());
}
async function openLive(r) {
  const dlg = $("v3d");
  stopLive();
  V3D_RUN = r;
  LIVE_RUN = r;
  LIVE_KEY = "wait";
  LIVE_FAIL = null;
  dlg.dataset.mode = "live";
  v3dBlank(r.run || r.path || "실시간", r.run ? r.path : null, [liveBadgeEl(r.step != null ? r : null)]);
  $("v3d-live-badge").dataset.key = "";
  $("v3d-live-badge").replaceChildren(liveBadgeEl(r.step != null ? r : null));
  $("v3d-live").hidden = false;
  $("v3d-live-stat").textContent = "첫 프레임을 기다리는 중입니다…";
  v3dFacts([["기록", h("span", { class: "mono" }, `${r.root || ""}/${r.path || ""}`)], ["갱신", h("span", { id: "v3d-every" }, liveEvery(LIVE_FRAME_MS))]]);
  v3dShow("#live=" + encodeURIComponent(r.id), () => openLive(r));
  await liveStart(r, LIVE_TOKEN);
}
async function liveStart(r, token) {
  const dlg = $("v3d"), mine = () => LIVE_RUN === r && token === LIVE_TOKEN;
  let info;
  try {
    await ensureViewer();
    if (!mine()) return;
    info = await VIEWER.loadLive(r);
    if (info) VIEWER.setThreshold(threshold());
  } catch (e) {
    if (mine()) v3dFailed(e, () => liveStart(r, token));
    return;
  }
  if (!mine() || !info) return;
  v3dFine();
  setLayerButtons(info);
  dlg.dataset.scene = info.scene ? "drawn" : info.sceneError ? "error" : "none";
  liveTick(r, token);
}
function liveFirstFrame(f) {  // the grid is known: its size, and the tools that need something drawn
  const g = f.grid;
  if (LIVE_RUN.unlisted && f.run) Object.assign(V3D_WHO, { title: f.run, dir: LIVE_RUN.path });  // a link knew only the folder
  if (!/\bh [\d.]+ mm/.test(V3D_WHO.title)) V3D_WHO.title += ` ·\u00a0h\u00a0${g4(g.h_mm)}\u00a0mm`;  // most runs name it themselves
  v3dSized("설계 공간 " + v3dSize(g.shape.map(n => n * g.h_mm)));
  v3dTools(true);
}
// Why a read failed, in words, and what the server said (0: no answer).
function liveTrouble(status, said = "") {
  const silent = !status || status === 502 || status === 504;
  return Object.assign(new Error(silent ? "서버가 응답하지 않습니다." : `서버가 오류로 답했습니다(HTTP ${status}).`), { status: silent ? 0 : status, raw: said });
}
// The server is back: the read that waits for its turn after a loss is made now.
let LIVE_NEXT = null;
onServerBack(() => {
  if (!LIVE_RUN || !LIVE_FAIL || !LIVE_NEXT) return;
  clearTimeout(LIVE_TIMER);
  LIVE_NEXT();
});
// Nobody looks at a hidden page: no list and no frame is read (main.js, liveTick). Looked at again, both are at once.
document.addEventListener("visibilitychange", () => {
  if (document.hidden) return;
  if (LIVE && Date.now() - LIVE_AT > LIVE_LIST_MS) { guarded("live", "실시간", renderLive); loadLive(); }  // first how old the list is
  if (LIVE_RUN && LIVE_NEXT) { clearTimeout(LIVE_TIMER); LIVE_NEXT(); }
});
const LIVE_GONE = 3;  // 404 this often in a row: the folder is gone, not just written anew
async function liveTick(r, token, fails = 0, gone = 0) {  // fails: failed reads in a row before this one; gone: how many of them a 404
  const mine = () => LIVE_RUN === r && token === LIVE_TOKEN;
  // the last read sets the wait: slower once silent or failing, none after the final frame
  let wait = LIVE_FRAME_MS, misses = 0, lost = 0;
  const schedule = () => {
    if (!mine()) return;
    const every = $("v3d-every");
    if (every) every.textContent = LIVE_FAIL && wait == null ? "더 읽지 않음" : liveEvery(wait);
    if (wait != null) LIVE_TIMER = setTimeout(LIVE_NEXT = () => { if (document.hidden) return; LIVE_NEXT = null; liveTick(r, token, misses, lost); }, wait);
  };
  if (!mine()) return;
  const read = async (url, as) => {
    const got = await askServer(url, { limit: LIVE_LIMIT_MS, as });
    if (got.offline) throw liveTrouble(0, got.raw);
    return got;
  };
  try {
    const url = liveUrl(r.frame_url);
    if (!url) throw new Error("실시간 주소가 올바르지 않습니다.");
    const fr = await read(url, "json"), f = fr.body;
    if (!mine()) return;
    if (fr.status === 404 && r.unlisted && LIVE_RHO == null) { V3D_LAYER.close(); v3dGone(r.id); return; }  // an old link
    if (!fr.ok || !f) throw liveTrouble(fr.status, (f && f.error) || "");
    if (f.rho_file !== LIVE_RHO) {
      const ru = liveUrl(f.rho_url);
      const rr = ru ? await read(ru, "bytes") : null;
      if (rr && rr.ok) {  // a density replaced meanwhile (404) is skipped; the next frame names its own
        const bytes = new Uint8Array(rr.body);
        if (!mine()) return;
        if (LIVE_RHO == null) liveFirstFrame(f);
        VIEWER.updateLive(f, bytes);
        LIVE_RHO = f.rho_file;
        $("v3d").dataset.step = String(f.step);
        v3dState("live");
      } else {  // replaced meanwhile, an error status or a bad URL: back off as after a failed frame
        misses = fails + 1;
        wait = liveRetry(misses);
        if (rr && rr.status !== 404 && misses > 1) throw liveTrouble(rr.status);
        return schedule();
      }
    }
    LIVE_LAST = f;
    LIVE_HEARD = Date.now();
    LIVE_FAIL = null;
    showLive(f);  // only a frame whose density is the one drawn
    liveMark(f);
    liveSay(liveBadge(f).key);
    wait = liveDelay(f);
    readLiveCurve(f, mine);
  } catch (e) {
    if (!mine()) return;
    misses = fails + 1;
    wait = liveRetry(misses);
    lost = e.status === 404 ? gone + 1 : 0;
    if (lost >= LIVE_GONE) {
      wait = null;
      LIVE_FAIL = { why: "gone", text: "실시간 기록이 지워져 더 읽지 않습니다.", wait: 0 };
      if (LIVE_RHO == null && VIEWER) VIEWER.message("실시간 기록이 지워져 그릴 모양이 없습니다.", "note");
    } else LIVE_FAIL = { why: "down", text: e.status === undefined || e.status === 404 ? "실시간 기록을 읽지 못했습니다." : e.message, wait, raw: e.raw || (e.status === undefined ? e.message : "") };
    if (misses > 1) {  // one failed read is not worth a word
      showLiveLost();
      liveSay(lost >= LIVE_GONE ? "gone" : "lost");
    }
  }
  schedule();
}
function liveFromAddress(hash) {  // "#live=<run id>", for ui.js layerAddress: null until the first list is here
  if (!LIVE) return null;
  let id;
  try { id = decodeURIComponent(hash.slice("#live=".length)); } catch (e) { v3dGone(null); return false; }
  const found = (LIVE.live || []).find(x => x.id === id), [root, ...rest] = id.split("/");
  openLive(found || { id, root, path: rest.join("/"), run: null, scene: null, unlisted: true,
    frame_url: "/api/live/frame?run=" + encodeURIComponent(id) });  // a stopped run: its last frame
  return true;
}
