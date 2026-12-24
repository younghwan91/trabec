// trabec research dashboard: the frame around every view: progress, freshness, the rail of views and the theme.
// A classic script of the page, loaded in index.html's order; it shares app.js's helpers and state.
"use strict";

// ---- header: progress + freshness --------------------------------------------------------------
function renderProgress() {
  const el = $("progress"), st = D.state && D.state.data;
  if (!st) {
    el.replaceChildren(h("span", { class: "quiet" }, FAILED.state ? "진행률을 불러오지 못했습니다." : "진행률 없음 (state.json)"));
    return;
  }
  const o = st.overall || {};
  el.replaceChildren(
    h("div", { class: "big num", title: o.note || null }, fmtPct(o.percent), h("small", null, " %"), est(o.estimate && isNum(o.percent))),
    h("div", { role: "img", "aria-label": `전체 ${fmtPct(o.percent)} %` }, bar(o.percent)),
    h("div", { class: "phases", style: "grid-column:1/-1" }, (st.phases || []).map(p =>
      h("div", { class: "phase", title: p.name + (p.note ? " — " + p.note : "") },
        h("div", { class: "lab" },
          h("span", null, h("b", null, p.id), " ", h("span", { class: "name" }, p.name)),
          h("span", { class: "num", style: "white-space:nowrap" }, fmtPct(p.percent), " %", est(p.estimate && isNum(p.percent)))),
        bar(p.percent, null, true)))));
}
function renderFresh() {
  const el = $("fresh"), box = $("fresh-box");
  if (!lastOk) {
    box.className = "fresh stale";
    el.replaceChildren(h("span", { class: "dot" }), h("b", null, "연결 안 됨"));
    return;
  }
  const s = Math.round((Date.now() - lastOk) / 1000), stale = s > STALE_S;
  box.className = "fresh" + (stale ? " stale" : "");
  // "화면 갱신" is this page's last answer; the progress, lanes and decisions are as old as
  // state.json's own updated_at, said on the next line (amber once it is STALE_H hours old)
  const at = D.state && D.state.data ? D.state.data.updated_at : null;
  fill(el, h("span", { class: "dot" }), h("b", { class: "num" }, `화면 갱신 ${s}초 전`), h("br"),
    at ? h("span", { class: isStale(at) ? null : "muted", style: isStale(at) ? "color:var(--warn-ink)" : null, title: "state.json 의 updated_at" }, "진행 기록 ", when(at), " · ") : null,
    h("span", { class: "muted" }, stale ? "서버 응답 없음" : "화면은 30초마다 자동 갱신"));
}

// ---- views ------------------------------------------------------------------------------------------
// One view at a time, each a tab of the rail: id -> title. Its address is "#/<id>" ("" for 개요);
// "#editor[=...]" is the editor's own and "#3d=" / "#live=" open a run's 3D view over 실행.
const VIEWS = { overview: "개요", inbox: "내가 정할 것", runs: "실행", gallery: "그림·영상", spend: "지출", research: "연구", editor: "문제 편집" };
let VIEW = "overview";
function viewOf(hash) {
  if (/^#editor(=|$)/.test(hash)) return "editor";
  if (/^#(3d|live)=/.test(hash)) return "runs";
  const m = /^#\/([a-z]+)/.exec(hash);
  return m && m[1] in VIEWS && m[1] !== "editor" ? m[1] : "overview";
}
function viewUrl(name = VIEW) {  // the address of a view, without a run's 3D view
  return location.pathname + location.search + (name === "editor" ? "#editor" : name === "overview" ? "" : "#/" + name);
}
// The editor view appears only when GET /api/editor/whoami answers 200 (the editor is on); its
// script (editor.js, which brings the 3D viewer) is loaded the first time the view opens.
let EDITOR = null, WHO = null;
function showTab(name) {
  if (name === "editor" && !WHO) name = "overview";
  VIEW = name;
  for (const v of Object.keys(VIEWS)) {
    const on = v === name, tab = $("tab-" + v);
    $(v === "editor" ? "editor" : "view-" + v).hidden = !on;
    tab.setAttribute("aria-selected", String(on));
    tab.tabIndex = on ? 0 : -1;  // one tab stop per tab list; arrows move within it
  }
  $("research").hidden = name === "editor";
  $("view-title").textContent = VIEWS[name];
  document.body.dataset.tab = name;
  if (name === "editor" && !EDITOR) {
    EDITOR = import("./editor.js").then(m => m.mount($("editor"), WHO)).catch(err => {
      console.error("editor", err);
      EDITOR = null;
      $("editor").dataset.state = "error";
      fill($("editor"), h("p", { class: "card err" }, "편집기를 불러오지 못했습니다 (" + ((err && err.message) || err) + ")."));
    });
  }
}
function goTo(name) {  // a reader's move to a view: a step of the browser's history
  if (name !== VIEW) try { history.pushState(null, "", viewUrl(name)); } catch (e) { /* file: or sandbox */ }
  showTab(name);
  scrollTo(0, 0);
}
// Arrow keys, Home and End within any tab list (the rail's views, the media library's project
// tabs): the next visible tab is selected (clicked) and focused. A list drawn again by the click
// keeps its tab ids, so the focus finds the new element.
const TAB_KEYS = new Set(["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End"]);
function tabKeys(e) {
  const tab = e.target && e.target.closest && e.target.closest('[role="tab"]');
  if (!tab || !TAB_KEYS.has(e.key) || e.altKey || e.ctrlKey || e.metaKey) return;
  const list = tab.closest('[role="tablist"]');
  const tabs = list ? [...list.querySelectorAll('[role="tab"]')].filter(t => !t.hidden && !t.disabled) : [];
  const i = tabs.indexOf(tab);
  if (i < 0 || tabs.length < 2) return;
  const j = e.key === "Home" ? 0 : e.key === "End" ? tabs.length - 1 : (i + (e.key === "ArrowRight" || e.key === "ArrowDown" ? 1 : -1) + tabs.length) % tabs.length;
  e.preventDefault();
  const next = tabs[j], id = next.id;
  next.click();
  const now = (id && document.getElementById(id)) || next;
  if (now.focus) now.focus();
}
document.addEventListener("keydown", tabKeys);
async function setupTabs() {
  for (const el of document.querySelectorAll("[data-glyph]")) fill(el, glyph(el.dataset.glyph));
  for (const v of Object.keys(VIEWS)) $("tab-" + v).addEventListener("click", () => goTo(v));
  addEventListener("popstate", () => showTab(viewOf(location.hash)));
  showTab(viewOf(location.hash));
  let r;
  try { r = await fetch("/api/editor/whoami", { cache: "no-store" }); } catch (e) { return; }
  if (r.status === 200) {
    WHO = {};
    try { WHO = await r.json() || {}; } catch (e) { /* the tab still opens; POSTs will say why they fail */ }
    $("tab-editor").hidden = false;
    if (viewOf(location.hash) === "editor") showTab("editor");
  }
}
// The numbers beside the rail's names: what waits for the reader, never a total.
function renderCounts() {
  const n = ((D.state && D.state.data && D.state.data.decisions_pending) || []).length + pendingScenes().length;
  const el = $("n-inbox");
  el.hidden = !n;
  el.textContent = String(n);
}

// ---- theme ---------------------------------------------------------------------------------------
const THEMES = ["auto", "light", "dark"], THEME_LAB = { auto: "테마 자동", light: "밝게", dark: "어둡게" };
function setupTheme() {
  const btn = $("theme");  // (shadows ui.js's btn)
  const show = t => { fill(btn, glyph({ auto: "auto", light: "sun", dark: "moon" }[t]), h("span", { class: "lab" }, THEME_LAB[t])); };
  let t = document.documentElement.dataset.theme || "auto";
  show(t);
  btn.addEventListener("click", () => {
    t = THEMES[(THEMES.indexOf(t) + 1) % THEMES.length];
    if (t === "auto") delete document.documentElement.dataset.theme; else document.documentElement.dataset.theme = t;
    try { t === "auto" ? localStorage.removeItem("trabec-theme") : localStorage.setItem("trabec-theme", t); } catch (e) { /* private mode */ }
    show(t);
  });
}
