// trabec research dashboard: the frame around every view: freshness, the rail of views and the theme.
// A classic script of the page, loaded in index.html's order; it shares app.js's helpers and state.
"use strict";

// ---- the top line: freshness --------------------------------------------------------------
const SHELL_T0 = Date.now();
const SHELL_WAKE_S = 10;
const SHELL_CLOCK = new Intl.DateTimeFormat("ko-KR", { timeZone: "Asia/Seoul", hour: "2-digit", minute: "2-digit", hour12: false });
let shellTick = SHELL_T0, shellWoke = SHELL_T0, shellBackUntil = 0;
// A page nobody looks at asks only for what its tab's title shows, and seldom; looked at again, it asks for all.
// whole: when everything was last asked for while the page was looked at; since: how old the rest is by now, while only
// those few have been asked for (0: nothing is older than lastOk)
const QUIET_MS = 5 * 60e3, QUIET_ASKS = ["state", "scenes"];
const QUIET = { whole: SHELL_T0, asked: SHELL_T0, since: 0 };
function quietTurn(now = Date.now()) {  // every REFRESH_MS: the round that is due, or null
  if (!document.hidden) { QUIET.whole = QUIET.asked = now; return load(); }
  if (now - QUIET.asked < QUIET_MS - 1000) return null;
  QUIET.asked = now;
  QUIET.since = QUIET.since || lastOk || 0;
  return load({ only: QUIET_ASKS });
}
// How current the page is. {now, lastOk, since: the page's start, woke: when the computer or the
// tab last woke, failed: the latest request of every endpoint failed} -> {key: "wait" | "ok" |
// "lost", band: tell it across the view}. every: how long the page may go without asking (ms). A page that just woke gets SHELL_WAKE_S to ask again
// before its old age counts as a lost server; until then it is connecting, never connected.
function freshState({ now, lastOk, since, woke, failed, every = 0 }) {
  const old = now - (lastOk || since) > every + STALE_S * 1000, late = old && now - woke > SHELL_WAKE_S * 1000;
  if (late || (failed && !lastOk)) return { key: "lost", band: true };
  return { key: failed ? "lost" : lastOk && !old ? "ok" : "wait", band: false };
}
function shellNow() {
  return freshState({ now: Date.now(), lastOk: shellSeen(), since: SHELL_T0, woke: shellWoke, failed: ENDPOINTS.every(k => FAILED[k]), every: document.hidden ? QUIET_MS : 0 });
}
// How old what the page shows is: after a quiet time that of the parts that were not asked for, until an answer comes.
function shellSeen() {
  if (document.hidden || !QUIET.since) return lastOk;
  if (lastOk > shellWoke) QUIET.since = 0;
  return QUIET.since || lastOk;
}
const shellTime = ms => (Date.now() - ms < DAY ? SHELL_CLOCK : KST).format(new Date(ms));
// In steps of ten seconds: a number that ticks every second draws the eye for nothing.
const shellAge = ms => ms < 10000 ? "방금" : ms < 60000 ? Math.floor(ms / 10000) * 10 + "초 전" : Math.round(ms / 60000) + "분 전";
// Called every second and after every load: only words that changed are written.
function renderFresh() {
  const now = Date.now();
  if (now - shellTick > SHELL_WAKE_S * 1000 && !document.hidden) { shellWoke = now; refreshNow(false); }
  shellTick = now;
  const el = $("fresh"), box = $("fresh-box"), s = shellNow(), seen = shellSeen();
  if (!el.firstChild) {
    box.title = "화면을 30초마다 자동으로 새로 고칩니다.";
    fill(el, h("span", { class: "rec", id: "fresh-rec" }), h("span", { class: "dot" }), h("b", { id: "fresh-word" }), h("span", { class: "num", id: "fresh-age" }));
  }
  box.dataset.state = s.key;
  shellText($("fresh-word"), { wait: "연결 중", ok: "연결됨", lost: shellLost() }[s.key]);
  shellText($("fresh-age"), !seen ? "" : s.key === "lost" ? shellTime(seen) + "부터" : s.key === "wait" || QUIET.since ? shellAge(now - seen) + " 내용" : shellAge(now - seen));
  // the page may be current while the record it shows (state.json's updated_at) is not
  const at = D.state && D.state.data ? D.state.data.updated_at : null, rec = $("fresh-rec");
  rec.hidden = !at;
  rec.classList.toggle("old", isStale(at));
  if (rec.dataset.at !== String(at)) { rec.dataset.at = String(at); fill(rec, "진행 기록 ", when(at)); }
  renderBand(s);
  renderTitle(s);
  if (VIEW === "editor" && !WHO) openEditor();
  againTell();
}
function shellText(el, text) { if (el.textContent !== text) el.textContent = text; }
// The server gives no data: the word for the top line and the browser tab, and what the reader can do about it.
const shellLost = (lost = serverLost()) => lost && !lost.silent ? "오류" : "끊김";
// The code stays on the line of its word.
const lostText = lost => lost.text.replace("HTTP ", "HTTP\u00a0");
const serverAdvice = lost => lost && !lost.silent ? "대시보드 서버의 로그에서 원인을 확인해 주세요." : "대시보드 서버가 켜져 있는지, 사설망에 연결되어 있는지 확인해 주세요.";
// One band for whatever is wrong between this page and its server. It lies over the top line, beside the view's name,
// and stays in sight while the page scrolls; it never moves what is under it. Three things, the first that holds:
//   lost   the server gives no data. 개요 says it in its headline (renderHealth): there the band is only heard
//   old    the server's page is a newer one: this page may misread its answers
//   part   one source of the shown view failed and its older data is still shown. 개요 lists that under 고장
//   back   for a moment, once everything is here again
const VIEW_SOURCES = { inbox: ["state", "scenes"], runs: ["runs"], gallery: ["media"], spend: ["spend"], research: ["verdicts", "state"] };
const BAND = { key: "", heard: false, el: null };
const pageOld = () => !!PAGE_ID.first && PAGE_ID.now !== PAGE_ID.first;
const bandWide = t => h("span", { class: "wide" }, t);
// {key, bad, title, rest, act} of the band, or null. `rest` gives way to what a press of [다시 연결] came to.
function bandNow(s, view) {
  const lost = serverLost();
  if (s.band || (lost && !lastOk)) {
    const title = lost ? lostText(lost) : "서버가 응답하지 않습니다.";
    return { key: "lost " + title + (lastOk || 0), tone: "lost", title, rest: () => lastOk ? [bandWide("화면은 "), `${shellTime(lastOk)}에 받은 내용입니다.`] : serverAdvice(lost), again: "다시 연결", source: null };
  }
  if (pageOld() && !lost) return { key: "old", tone: "old", title: "대시보드가 새로 바뀌었습니다.", rest: () => [bandWide("저장하지 않은 "), "편집은 새로 고쳐도 남습니다."], act: () => btn("새로고침", () => location.reload(), { primary: true }) };
  const parts = lost ? [] : (VIEW_SOURCES[view] || []).filter(k => FAILED[k] && D[k]);
  if (parts.length) {
    const what = parts.map((k, i) => i < parts.length - 1 ? SOURCE_KO[k].slice(0, -1) : SOURCE_KO[k]).join(", "), at = Math.min(...parts.map(k => GOT_AT[k] || 0));
    return { key: "part " + parts.join() + at, tone: "lost", title: [what, bandWide(" 새로"), " 불러오지 못했습니다."], rest: () => [bandWide("화면은 "), `${shellTime(at)}에 받은 내용입니다.`], again: "다시 시도", source: parts[0], raw: parts.map(k => `/api/${k}: ${FAILED[k]}`).join("\n") };
  }
  return null;
}
function renderBand(s) {
  const now = Date.now(), was = BAND.key, whole = !ENDPOINTS.some(waiting) && !BACK.work;
  let b = bandNow(s, VIEW);
  // back: said when it is true of everything, the editor's own data too; until then the loss is over but not the wait
  if (!b && was.startsWith("lost")) b = whole ? null : { key: "lost over", tone: "wait", title: "다시 연결됐습니다.", rest: () => "나머지를 받는 중입니다." };
  if (!b && was.startsWith("lost")) shellBackUntil = now + 5000;
  if (!b && now < shellBackUntil) b = { key: "back", tone: "back", title: "다시 연결됐습니다.", rest: () => ENDPOINTS.some(k => FAILED[k]) ? "아직 받지 못한 기록이 있습니다." : "화면은 최신 내용입니다." };
  const heard = VIEW === "overview" && !!b && b.key !== "old", el = $("offline");
  if ((b ? b.key : "") === was && heard === BAND.heard) return;
  const held = el.contains(document.activeElement);  // its button goes away with the band
  BAND.key = b ? b.key : "";
  BAND.heard = heard;
  el.hidden = !b;
  el.className = heard ? "sr" : "shell-band";
  el.dataset.state = b ? b.tone : "";
  el.title = b && b.raw || "";
  if (b) {
    const more = h("span", { class: "again-rest" }, b.rest()), act = heard ? null : b.act ? b.act() : b.again ? againButton(b.again, b.source) : null;
    fill(el, glyph(b.tone === "back" ? "check" : b.tone === "wait" || b.tone === "old" ? "reset" : "alert"),
      h("p", null, h("b", null, b.title), " ", more, b.again ? h("span", { class: "again-say" }) : null), act);
    if (b.again) againTell();
    if (held && act) act.focus({ preventScroll: true });
  }
  if (held && el.contains(document.activeElement) === false) $("refresh").focus({ preventScroll: true });
}

// ---- asking again by hand -------------------------------------------------------------------------
// [다시 연결], [다시 시도] and the refresh button are one act: ask for everything now. While it runs every such button
// says so, for AGAIN_MS at most; then it says what came of it and when, until the loss is over.
const AGAIN_MS = 10000, AGAIN_SEEN_MS = 400;  // the second: a refusal takes no time, and a press must be seen
const AGAIN = { busy: false, at: 0 }, AGAIN_TRIED = " 다시 시도했지만";  // a phone's band leaves these words out
// The button and, beside it, what came of the last press. In the band its words take the place of the second sentence.
const againButton = (label = "다시 연결", source = null, attrs = {}) => btn(label, refreshByHand, { ...attrs, class: "again-go", "data-again": source || "all", "data-say": label, "aria-live": "off" });
const againBox = (label, source = null, attrs = {}) => h("div", { class: "again" }, againButton(label, source, attrs), h("span", { class: "again-say" }));
// What the last press came to for `source` ("all": the server), or "" when there was none or it is over.
function againWords(source, now = Date.now()) {
  if (AGAIN.busy || !AGAIN.at) return "";
  const lost = serverLost(), none = lastOk && now - lastOk > STALE_S * 1000;
  if (source === "all" ? !lost && !none : !FAILED[source]) return "";
  const silent = source === "all" ? !lost || lost.silent : FAILED[source] === NO_ANSWER;
  return `${shellTime(AGAIN.at)}에${AGAIN_TRIED} ${silent ? "응답이 없습니다" : "받지 못했습니다"}.`;
}
function againTell() {
  for (const b of document.querySelectorAll("[data-again]")) {
    const say = b.parentElement.querySelector(".again-say"), text = againWords(b.dataset.again);
    if (b.textContent !== (AGAIN.busy ? "연결 중…" : b.dataset.say)) b.textContent = AGAIN.busy ? "연결 중…" : b.dataset.say;
    AGAIN.busy ? b.setAttribute("aria-disabled", "true") : b.removeAttribute("aria-disabled");
    if (say && say.textContent !== text) { const [at, came] = text.split(AGAIN_TRIED); fill(say, at, came ? [bandWide(AGAIN_TRIED), came] : null); const rest = b.parentElement.querySelector(".again-rest"); if (rest) rest.hidden = !!text; }
  }
}
// `hand`: the reader pressed. Resolves when all have answered, or after AGAIN_MS: a request that hangs goes on.
async function refreshNow(hand = true) {
  if (hand) AGAIN.at = 0;
  if (AGAIN.busy) return;
  const b = $("refresh"), rest = ms => new Promise(r => setTimeout(r, ms)), had = lastOk;
  AGAIN.busy = true;
  b.setAttribute("aria-busy", "true");
  againTell();
  try { await Promise.race([Promise.all([load({ renew: true }), rest(AGAIN_SEEN_MS)]), rest(AGAIN_MS)]); } finally {
    AGAIN.busy = false;
    AGAIN.at = hand ? Date.now() : 0;
    b.removeAttribute("aria-busy");
    renderFresh();
  }
  return lastOk !== had;
}
async function refreshByHand() {
  if (AGAIN.busy) return;
  await refreshNow();
  const s = shellNow();
  said(s.key === "ok" ? `${shellTime(lastOk)}에 새로 고쳤습니다.` : againWords("all"));
}
document.addEventListener("visibilitychange", () => {
  const now = Date.now();
  if (document.hidden || (lastOk && now - lastOk < REFRESH_MS && now - QUIET.whole < REFRESH_MS)) return;
  shellTick = shellWoke = QUIET.whole = QUIET.asked = now;
  renderFresh();  // how old it is, before the first answer
  refreshNow(false);
});

// ---- views ------------------------------------------------------------------------------------------
// One view at a time, each a button of the rail (a nav: every view has an address): id -> title. Its address is "#/<id>" ("" for 개요);
// "#editor[=...]" is the editor's own and "#3d=" / "#live=" open a run's 3D view over 실행.
const VIEWS = { overview: "개요", inbox: "내가 정할 것", runs: "실행", gallery: "그림·영상", spend: "지출", research: "연구", editor: "문제 편집" };
let VIEW = "overview";
// g, then the letter, goes to the view (palette.js). A phone holds five views at its edge, below or, on
// its side, at the left; SHELL_REST are in its 더보기 sheet. The widths are shell.css's.
const VIEW_KEYS = { overview: "o", inbox: "i", runs: "r", gallery: "m", spend: "s", research: "v", editor: "e" };
const SHELL_REST = ["research", "editor"], SHELL_PHONE = matchMedia("(max-width: 700px), (max-width: 1180px) and (max-height: 480px)");
// A number and its unit on one line: the space between them does not break. For words that come as data.
const unparted = text => String(text ?? "").replace(/(\d) (?=(?:[mcµ]?m[²³]?|k?g|k?N(?:·m+)?|[kMG]?Pa|m?W|K|°C?|%|USD|회|건)(?![A-Za-z]))/g, "$1\u00a0").replace(/N·m/g, "N\u2060·\u2060m");
function viewOf(hash) {
  if (/^#editor(=|$)/.test(hash)) return "editor";
  if (/^#(3d|live|run|compare)=/.test(hash)) return "runs";
  const m = /^#\/([a-z]+)/.exec(hash);
  return m && m[1] in VIEWS && m[1] !== "editor" ? m[1] : "overview";
}
const viewBase = name => name === "editor" ? "#editor" : name === "overview" ? "" : "#/" + name;
const viewUrl = (name = VIEW) => location.pathname + location.search + viewBase(name);  // without a layer's own
// The editor is on when GET /api/editor/whoami answers 200 and off when it answers 404; anything else is no
// answer, and is asked again with every refresh. WHO is its answer; its script (editor.js, which brings the 3D
// viewer) is loaded the first time the view opens. A browser that has seen the editor keeps its name in the rail
// until the server says that it is off, so one lost request does not take it away.
const ED = { state: "ask", status: 0, at: 0, busy: null, hand: false, failed: null };  // state: "ask" | "on" | "off" | "lost"; hand: the reader asked
let EDITOR = null, WHO = null;
// The state after an answer: its HTTP status, or 0 for none.
const editorState = status => status === 200 ? "on" : status === 404 ? "off" : "lost";
function askEditor() {
  if (WHO) { if (ED.failed && VIEW === "editor") openEditor(); return null; }
  if (ED.busy) return ED.busy;
  ED.busy = (async () => {
    const res = await askServer("/api/editor/whoami"), status = res.offline ? 0 : res.status;
    ED.busy = null;
    ED.hand = false;
    ED.status = status;
    ED.at = Date.now();
    ED.state = editorState(status);
    if (ED.state === "on") WHO = res.body || {};  // unread: the tab still opens; POSTs will say why they fail
    if (ED.state !== "lost") setPref("editor.on", ED.state === "on");
    showEditorTab();
    if (HIST.page.view !== "editor") return;
    if (ED.state !== "off") { openEditor(); return; }
    Object.assign(HIST.page, { view: "overview", base: "" });  // no step of the history leads to what is not there
    histSync();
    showTab("overview");
    toast("이 서버에서는 문제 편집이 꺼져 있습니다.");
  })();
  if (VIEW === "editor") openEditor();
  return ED.busy;
}
const showEditorTab = () => { $("tab-editor").hidden = !WHO && (ED.state === "off" || !(pref("editor.on", false) || VIEW === "editor")); };
const editorLost = (text, again, busy, why) => h("div", { class: "empty lost" }, h("b", null, "편집기를 불러오지 못했습니다"), h("p", null, text),
  btn(busy ? "다시 묻는 중입니다" : "다시 시도", again, { "data-f": "again", "aria-busy": busy ? "true" : null }), why ? h("p", { class: "why" }, `받은 오류: ${why}`) : null);
// The editor's own view: the editor, or one sentence on why it is not there yet.
function openEditor() {
  const el = $("editor");
  if (!WHO) {
    const say = serverLost() ? "server" : ED.state === "lost" ? `lost ${ED.at} ${ED.hand}` : "ask";
    if (el.dataset.say === say) return;
    el.dataset.say = say;
    const why = ED.status ? `오류로 답했습니다(HTTP\u00a0${ED.status})` : "답하지 않았습니다";
    keepFocus(el, () => fill(el, say === "ask" ? emptySmall("편집기를 불러오는 중입니다.")
      : say === "server" ? emptySmall("서버가 다시 답하면 편집기가 여기에 열립니다.")  // the band says what is wrong
        : editorLost(`${shellTime(ED.at)}에 물었지만 서버가 ${why}. ${RETRY_KO}`, () => { ED.hand = true; askEditor(); }, ED.hand)), near => near || $("view-title"));
    return;
  }
  if (EDITOR) return;
  delete el.dataset.say;
  if (el.contains(document.activeElement)) $("view-title").focus({ preventScroll: true });  // [다시 시도] goes with its message
  // a module that failed is asked for under a new address: a browser may keep the failure of the old one
  EDITOR = (ED.failed ? import(`./editor.js?again=${ED.failed}`) : import("./editor.js")).then(m => { ED.failed = null; return m.mount(el, WHO); }).catch(err => {
    console.error("editor", err);
    EDITOR = null;
    ED.failed = Date.now();
    el.dataset.state = "error";
    keepFocus(el, () => fill(el, editorLost(RETRY_KO, openEditor, false, (err && err.message) || String(err))), near => near || $("view-title"));
  });
}
function showTab(name) {
  if (name === "editor" && !WHO && ED.state === "off") name = "overview";
  const at = document.activeElement, left = at && at.closest(".view, #editor");
  VIEW = name;
  for (const v of Object.keys(VIEWS)) {
    const on = v === name, tab = $("tab-" + v);
    $(v === "editor" ? "editor" : "view-" + v).hidden = !on;
    on ? tab.setAttribute("aria-current", "page") : tab.removeAttribute("aria-current");
  }
  $("research").hidden = name === "editor";
  $("view-title").textContent = VIEWS[name];
  const rest = SHELL_REST.includes(name), more = $("more-open");
  more.toggleAttribute("data-on", rest);  // a phone's bar has the rest behind 더보기
  rest ? more.setAttribute("aria-current", "true") : more.removeAttribute("aria-current");
  navStop();
  renderBand(shellNow());
  renderTitle(shellNow());
  if (left && left.hidden) $("view-title").focus({ preventScroll: true });  // the pressed control went with its view
  document.body.dataset.tab = name;
  if (!WHO) showEditorTab();
  if (name === "editor") openEditor();
}
function goTo(name) {  // a reader's move to a view: a step of the browser's history
  histTurn(name);  // ui.js
  showTab(name);
  scrollTo(0, 0);
}
// The skip link: the first control of the shown view's content, else the content itself.
function skipToView() {
  const view = $(VIEW === "editor" ? "editor" : "view-" + VIEW), first = stopsIn(view)[0];
  if (!first) view.tabIndex = -1;
  (first || view).focus();
}
// The rail is one tab stop: the shown view's button (or 더보기, which holds it), and while the focus is in the
// rail the one that has it. Arrow keys, Home and End only move the focus; Enter or a click opens, so one Back
// undoes one opened view.
const navItems = () => [...document.querySelectorAll("#tabs > button, #more-open")];
function navStop(el = navItems().find(b => b === document.activeElement)) {
  const shown = SHELL_PHONE.matches && SHELL_REST.includes(VIEW) ? $("more-open") : $("tab-" + VIEW);
  for (const b of navItems()) b.tabIndex = b === (el || shown) ? 0 : -1;
}
function navKeys(e) {
  const next = keyStep(navItems(), e.target.closest("button"), e);
  if (next) next.focus();
}
// The control of `all` that an arrow key, Home or End leads to from `el`, or null.
const STEP_KEYS = new Set(["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End"]);
function keyStep(all, el, e) {
  if (!STEP_KEYS.has(e.key) || e.altKey || e.ctrlKey || e.metaKey) return null;
  const seen = all.filter(t => t.getClientRects().length && !t.disabled), i = seen.indexOf(el), n = seen.length;
  if (i < 0 || n < 2) return null;
  e.preventDefault();
  return seen[e.key === "Home" ? 0 : e.key === "End" ? n - 1 : (i + (e.key === "ArrowRight" || e.key === "ArrowDown" ? 1 : -1) + n) % n];
}
// The same keys within a tab list (the media library's project tabs): the next visible tab is selected (clicked) and focused. A list drawn again by the click
// keeps its tab ids, so the focus finds the new element.
function tabKeys(e) {
  const tab = e.target && e.target.closest && e.target.closest('[role="tab"]'), list = tab && tab.closest('[role="tablist"]');
  const next = list && keyStep([...list.querySelectorAll('[role="tab"]')], tab, e);
  if (!next) return;
  const id = next.id;
  next.click();
  const now = (id && document.getElementById(id)) || next;
  if (now.focus) now.focus();
}
document.addEventListener("keydown", tabKeys);
function setupTabs() {
  for (const el of document.querySelectorAll("[data-glyph]")) fill(el, glyph(el.dataset.glyph));
  for (const v of Object.keys(VIEWS)) {
    $("tab-" + v).addEventListener("click", () => goTo(v));
    $("tab-" + v).append(h("kbd", { class: "go", "aria-hidden": "true" }, VIEW_KEYS[v]));
  }
  const nav = $("tabs").parentElement;
  nav.addEventListener("keydown", navKeys);
  nav.addEventListener("focusin", e => navStop(e.target.closest("button")));
  nav.addEventListener("focusout", e => { if (!nav.contains(e.relatedTarget)) navStop(); });
  SHELL_PHONE.addEventListener("change", () => { layerShut($("more")); showTab(VIEW); });
  $("refresh").addEventListener("click", refreshByHand);
  $("more-open").addEventListener("click", openMore);
  $("more").addEventListener("click", e => { if (e.target === $("more")) layerShut($("more")); });
  // its "#view-title" is no address of a view: following it would open 개요
  document.querySelector(".skip").addEventListener("click", e => { e.preventDefault(); skipToView(); });
  showEditorTab();
  histStart();
  askEditor();
  onServerBack(askEditor);
  setInterval(() => { if (ED.state !== "off" && !document.hidden) askEditor(); }, REFRESH_MS);
}
// The numbers beside the rail's names: what is broken and what waits for the reader, never a total.
// The questions are the number; the scenes to confirm, dozens at any time, stand quietly beside it and
// stay out of the browser tab, so a new question changes both.
const SHELL_N = { bad: 0, wait: 0 };
function renderCounts() {
  SHELL_N.wait = ((D.state && D.state.data && D.state.data.decisions_pending) || []).length;
  const scenes = pendingScenes().length, sure = serverLost() ? { asks: "ok", scenes: "ok" } : waitsKnown();  // a lost server is said once, not here
  try { SHELL_N.bad = problems().filter(p => p.level === "bad").length; } catch (e) { SHELL_N.bad = 0; }
  // seen as a number whose tooltip says what it counts ("39+": at least, "?": unknown, quiet in both cases);
  // heard once, in words, at the end of the tab's name
  const put = (id, n, what, how = "ok") => {
    const el = $(id), words = countWords(n, how), none = !n && (how === "ok" || how === "yet" || how === "wait"), unknown = words === "알 수 없음";
    el.hidden = none;
    el.title = `${what} ${words}`;
    if (id === "n-inbox") el.className = unknown ? "q num" : "n ask num";
    shellText(el, unknown ? "?" : n + (how === "least" ? "+" : ""));
    return none ? null : el.title;
  };
  shellText($("say-overview"), put("n-overview", SHELL_N.bad, "고장") || "");
  shellText($("say-inbox"), [put("n-inbox", SHELL_N.wait, "질문", sure.asks), put("n-scenes", scenes, "확인할 장면", sure.scenes)].filter(Boolean).join(", "));
  if ($("n-inbox").textContent === "?" && $("n-scenes").textContent === "?") { $("n-inbox").hidden = true; $("n-scenes").title = $("say-inbox").textContent; }  // one "?" for both
  palNews();
  renderTitle(shellNow());
}
// The browser tab: what waits or is broken, then where the reader is.
function pageTitle(view, n, lost) {  // lost: the word for it, or null
  return (lost ? lost + " · " : n ? `(${n}) ` : "") + view + " · trabec";
}
function renderTitle(s) {
  const t = pageTitle(VIEWS[VIEW], SHELL_N.bad + SHELL_N.wait, s.key === "lost" ? shellLost() : null);
  if (document.title !== t) document.title = t;
}
// The phone's sheet: the views its bar has no place for, the theme, and the record's age.
function openMore() {
  const d = $("more"), at = D.state && D.state.data ? D.state.data.updated_at : null;
  fill($("more-body"), h("div", { class: "sheet-head" }, h("h2", { class: "sec-title" }, "더보기"), closeButton(() => layerShut(d))),
    h("div", { class: "sheet-views" }, SHELL_REST.filter(v => !$("tab-" + v).hidden).map(v =>
      h("button", { type: "button", "aria-current": v === VIEW ? "page" : null, onclick: () => { layerShut(d); goTo(v); $("view-title").focus({ preventScroll: true }); } }, glyph(v), VIEWS[v]))),
    h("div", { class: "sheet-row" }, h("span", null, "테마"), segmented("테마", THEMES.map(t => [t, THEME_LAB[t]]), themeNow(), setTheme)),
    at ? h("div", { class: "sheet-row" }, h("span", null, "진행 기록"), h("span", { class: "num" + (isStale(at) ? " old" : "") }, when(at))) : null);
  layer({ dialog: d, again: openMore });
  d.focus();
}

// ---- theme ---------------------------------------------------------------------------------------
const THEMES = ["auto", "light", "dark"], THEME_LAB = { auto: "시스템", light: "밝게", dark: "어둡게" };
const THEME_GLYPH = { auto: "auto", light: "sun", dark: "moon" };
const themeNow = () => document.documentElement.dataset.theme || "auto";
function setTheme(t) {
  if (t === "auto") delete document.documentElement.dataset.theme; else document.documentElement.dataset.theme = t;
  try { t === "auto" ? localStorage.removeItem("trabec-theme") : localStorage.setItem("trabec-theme", t); } catch (e) { /* private mode */ }
  headTheme(t);  // the browser's own bar (index.html)
  showTheme();
  $("theme").dispatchEvent(new Event("click"));  // the 3D views read the new colours (view3d.js, editor.js)
}
function showTheme() {
  const t = themeNow(), b = $("theme-open");
  fill(b, glyph(THEME_GLYPH[t]));
  b.title = "테마: " + THEME_LAB[t];
  b.setAttribute("aria-label", b.title);
  for (const x of $("theme-menu").children) x.setAttribute("aria-checked", String(x.dataset.v === t));
}
function setupTheme() {
  const box = $("theme"), b = $("theme-open"), menu = $("theme-menu");
  const show = (on, focus) => {
    menu.hidden = !on;
    b.setAttribute("aria-expanded", String(on));
    if (on) menu.querySelector('[aria-checked="true"]').focus(); else if (focus) b.focus();
  };
  fill(menu, THEMES.map(t => h("button", { type: "button", role: "menuitemradio", tabindex: "-1", "data-v": t,
    onclick: () => { setTheme(t); show(false, true); } }, glyph(THEME_GLYPH[t]), THEME_LAB[t], h("span", { class: "on" }, glyph("check")))));
  showTheme();
  b.addEventListener("click", () => show(menu.hidden));
  b.addEventListener("keydown", e => { if (e.key === "ArrowDown") { e.preventDefault(); show(true); } });
  menu.addEventListener("keydown", e => {
    if (e.key === "Escape") { e.preventDefault(); show(false, true); return; }
    const all = [...menu.children], i = all.indexOf(document.activeElement);
    const j = { ArrowDown: i + 1, ArrowUp: i - 1, Home: 0, End: all.length - 1 }[e.key];
    if (j == null) return;
    e.preventDefault();
    all[(j + all.length) % all.length].focus();
  });
  box.addEventListener("focusout", e => { if (!menu.hidden && !box.contains(e.relatedTarget)) show(false); });
}
