// trabec research dashboard: the parts every view shares (their look is in app.css).
// A classic script of the page, loaded right after app.js; it shares app.js's helpers and state.
"use strict";

// ---- drawing -------------------------------------------------------------------------------------
const SVG = "http://www.w3.org/2000/svg";
function svg(tag, attrs) {
  const el = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, String(v));
  return el;
}
// One 24 px line-icon set (square caps, like the cells). glyph("close") is decorative: the control
// around it carries the words. glyph("reset", true) is the small one, beside 12 px words.
const GLYPHS = {
  overview: "M4 4h7v7H4zM13 4h7v4h-7zM13 11h7v9h-7zM4 14h7v6H4z", inbox: "M4 5h16v14H4zM4 13h5l1.5 3h3L15 13h5",
  runs: "M4 6h2M9 6h11M4 12h2M9 12h11M4 18h2M9 18h11", gallery: "M4 5h16v14H4zM4 16l5-5 4 4 3-3 4 4M15 9h.01",
  spend: "M4 20V10M10 20V4M16 20v-7M21 20H3", research: "M9 4h6M10 4v6l-5 9h14l-5-9V4M8 15h8",
  editor: "M5 19l1-4L16 5l3 3L9 18zM14 7l3 3", cube: "M12 3l8 4.5v9L12 21l-8-4.5v-9zM4 7.5l8 4.5 8-4.5M12 12v9",
  search: "M10.5 5a5.5 5.5 0 1 0 0 11 5.5 5.5 0 0 0 0-11zM15 15l5 5", filter: "M4 6h16M7 12h10M10 18h4",
  compare: "M4 5h7v14H4zM13 5h7v14h-7z", info: "M4 5h16v14H4zM15 5v14",
  close: "M6 6l12 12M18 6L6 18", check: "M5 12.5l4.5 4.5L19 7.5", alert: "M12 4l9 16H3zM12 10v4M12 17h.01",
  left: "M14 6l-6 6 6 6", right: "M10 6l6 6-6 6", down: "M6 10l6 6 6-6", up: "M6 14l6-6 6 6", more: "M6 12h.01M12 12h.01M18 12h.01",
  copy: "M9 9h11v11H9zM15 9V4H4v11h5", download: "M12 4v11M7 11l5 5 5-5M5 20h14", expand: "M4 9V4h5M20 15v5h-5M15 4h5v5M9 20H4v-5",
  play: "M8 5l11 7-11 7z", pause: "M8 5v14M16 5v14", reset: "M5 12a7 7 0 1 0 2-5M5 4v4h4", camera: "M4 8h4l2-3h4l2 3h4v11H4zM12 10.5a3 3 0 1 0 0 6 3 3 0 0 0 0-6z",
  sun: "M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM12 3v2M12 19v2M3 12h2M19 12h2M5.6 5.6L7 7M17 17l1.4 1.4M18.4 5.6L17 7M7 17l-1.4 1.4",
  moon: "M19 14.5A7.5 7.5 0 0 1 9.5 5 7.5 7.5 0 1 0 19 14.5z", auto: "M12 4a8 8 0 1 0 0 16zM12 4a8 8 0 0 1 0 16",
  keyboard: "M3 7h18v10H3zM7 10.5h.01M11 10.5h.01M15 10.5h.01M8 14h8", link: "M10 14l4-4M8 11l-3 3a3.5 3.5 0 0 0 5 5l3-3M16 13l3-3a3.5 3.5 0 0 0-5-5l-3 3",
};
function glyph(name, small = false) {
  const s = svg("svg", { class: "glyph" + (small ? " small" : ""), viewBox: "0 0 24 24", "aria-hidden": "true" });
  s.append(svg("path", { d: GLYPHS[name] || GLYPHS.more }));
  return s;
}

// ---- controls ------------------------------------------------------------------------------------
// btn("복사", fn, { icon: "copy", primary: true, quiet: true, ...attributes }); with `iconOnly` the
// words become its accessible name and tooltip.
function btn(label, onclick, { icon = null, iconOnly = false, primary = false, quiet: soft = false, ...attrs } = {}) {
  const cls = ["btn", primary && "primary", soft && "quiet-btn", iconOnly && "icon", attrs.class].filter(Boolean).join(" ");
  const name = iconOnly ? label : attrs["aria-label"], title = attrs.title || (iconOnly ? label : null);
  return h("button", { type: "button", ...attrs, class: cls, onclick, "aria-label": name, title, ...onceSaid(name, title) },
    icon ? glyph(icon) : null, iconOnly ? null : label);
}
// A tooltip that only repeats the name ("닫기 (Esc)") is for the eye: an empty description keeps a screen
// reader from saying the words twice.
const onceSaid = (name, title) => name && title && title.startsWith(name) ? { "aria-description": "" } : {};
for (const el of document.querySelectorAll("[aria-label][title]"))
  for (const [k, v] of Object.entries(onceSaid(el.getAttribute("aria-label"), el.title))) el.setAttribute(k, v);
// The one way to close a dialog, a drawer or a sheet: an X, last in its head, so at the top right.
function closeButton(onclose, attrs = {}) {
  return btn("닫기", onclose, { icon: "close", iconOnly: true, quiet: true, title: "닫기 (Esc)", ...attrs });
}
// One choice of a few, all in sight: options [[value, label]]. Arrow keys move the choice.
function segmented(label, options, value, onchange) {
  const box = h("div", { class: "seg", role: "radiogroup", "aria-label": label });
  const pick = (v, focus) => {
    for (const b of box.children) {
      const on = b.dataset.v === String(v);
      b.setAttribute("aria-checked", String(on));
      b.tabIndex = on ? 0 : -1;
      if (on && focus) b.focus();
    }
  };
  add(box, options.map(([v, t]) => h("button", { type: "button", role: "radio", "data-v": v, onclick: () => { pick(v); onchange(v); } }, t)));
  box.addEventListener("keydown", e => {
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
    if (!step) return;
    e.preventDefault();
    const i = [...box.children].indexOf(e.target), n = options.length, v = options[(i + step + n) % n][0];
    pick(v, true);
    onchange(v);
  });
  pick(value);
  return box;
}
// How far a slider stands, for the track's colour (--at, parts.css). The reader's own move needs nothing; whoever
// sets the value, min or max from a script calls slideTo(input, value).
function slideTo(input, value = input.value) {
  if (String(value) !== input.value) input.value = value;
  const min = Number(input.min || 0), max = Number(input.max || 100);
  input.style.setProperty("--at", (max > min ? (Number(input.value) - min) / (max - min) * 100 : 0) + "%");
}
document.addEventListener("input", e => { if (e.target.type === "range") slideTo(e.target); }, true);
for (const el of document.querySelectorAll('input[type="range"]')) slideTo(el);
// A search box; oninput(text) runs 120 ms after the last key. Build it once and redraw only the
// list under it: a box rebuilt by the 30 s refresh loses the reader's focus.
// `hits()` names the list it rules: the controls that open its rows, first to last. Down goes to the first,
// Enter opens the only one. Esc clears the box and stays in it; in an empty box it is the layer's.
function searchBox(label, value, oninput, hits = null) {
  let t = 0;
  const input = h("input", { type: "search", placeholder: label, "aria-label": label, value, autocomplete: "off", spellcheck: "false" });
  const now = () => { clearTimeout(t); t = 0; oninput(input.value.trim()); };
  input.addEventListener("input", () => { clearTimeout(t); t = setTimeout(now, 120); });
  input.addEventListener("keydown", e => {
    if (e.isComposing || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;  // the key belongs to the Hangul being typed
    if (e.key === "Escape" && input.value) { e.preventDefault(); e.stopPropagation(); input.value = ""; now(); return; }
    if (!hits || (e.key !== "ArrowDown" && e.key !== "Enter")) return;
    if (t) now();  // the list as typed, not as it was 120 ms ago
    const found = [...hits()];
    if (!found.length || (e.key === "Enter" && found.length > 1)) return;
    e.preventDefault();
    if (e.key === "Enter") found[0].click(); else found[0].focus();
  });
  return h("label", { class: "search" }, glyph("search"), input);
}
// ---- the keyboard --------------------------------------------------------------------------------------
// The key as a shortcut names it. A Hangul layout or Caps Lock types another character: the letter on the
// key counts. Every letter shortcut reads this, never e.key.
function keyName(e) {
  const m = /^Key([A-Z])$/.exec(e.code || "");
  if (m && (e.key === "Process" || /^[^\x00-\x7f]$/.test(e.key))) return e.shiftKey ? m[1] : m[1].toLowerCase();
  return /^[A-Z]$/.test(e.key) && !e.shiftKey ? e.key.toLowerCase() : e.key;
}
const STOPS = 'a[href],button,input,select,textarea,summary,[tabindex]';
const stopsIn = root => [...root.querySelectorAll(STOPS)].filter(el => el.tabIndex >= 0 && !el.matches(":disabled") && el.getClientRects().length > 0);
const focusGone = el => !el.isConnected || !el.getClientRects().length || el.matches(":disabled");
// `draw()` with the keyboard's place kept. The focus was on a control inside `root`: afterwards it is on the
// same one (same data-f or id), else where next(neighbour) says, else on the neighbour: what stands in its
// place now, so after "more rows" the first new row. next() gets null when nothing is left in `root`.
function keepFocus(root, draw, next = near => near) {
  const el = document.activeElement;
  if (!el || el === document.body || !root.contains(el)) { draw(); return; }
  const { id } = el, f = el.dataset.f, at = stopsIn(root).indexOf(el), box = el.getBoundingClientRect(), seen = box.bottom > 0 && box.top < innerHeight;
  draw();
  if (document.activeElement === el && !focusGone(el)) return;
  const same = !focusGone(el) ? el : f ? root.querySelector(`[data-f="${CSS.escape(f)}"]`) : id ? $(id) : null;
  if (same && !focusGone(same)) { same.focus({ preventScroll: true }); return; }
  const to = next(nearStop(root, at));
  if (to) to.focus({ preventScroll: !seen });  // a refresh never moves a page whose focus was out of sight
}
function nearStop(root, at) { const left = stopsIn(root); return left[Math.min(Math.max(0, at), left.length - 1)] || null; }
// The net under every view: a control pressed by key that is gone afterwards, with the focus on nothing, hands it
// to what stands in its place, in the smallest box around it that is still there; after a change of view to
// the view's title. A view that knows a better place says so with keepFocus().
document.addEventListener("click", e => {
  const el = document.activeElement;
  if (e.detail || !el || el === document.body || !el.contains(e.target)) return;
  const view = VIEW, boxes = [];
  for (let b = el.parentElement; b && b !== document.body && b.localName !== "dialog"; b = b.parentElement) boxes.push([b, stopsIn(b).indexOf(el)]);
  setTimeout(() => {
    if (document.activeElement && document.activeElement !== document.body) return;
    if (VIEW !== view) { $("view-title").focus({ preventScroll: true }); return; }
    for (const [b, at] of boxes) {
      const to = !focusGone(b) && nearStop(b, at);
      if (to) { to.focus(); return; }
    }
  });
}, true);
// ---- the page's edges and the keys that scroll ----
// What stands over the page's top and foot while it scrolls (sticky bars; the bar of views is --views-foot).
// app.css keeps a control that gets the focus clear of them: scroll-padding from --over-head and --over-foot,
// measured before the key acts, since a bar comes and goes and takes two lines when it must.
const OVER = { head: [".inbox-asks > .inbox-lead", ".runs-table thead th:first-child", ".ed-stage"], foot: [".compare-bar", ".ed-note", ".ed-runbar"] };
function overEdges() {
  const tall = (list, side) => Math.max(0, ...[...document.querySelectorAll(list.join())].map(el => {
    const s = getComputedStyle(el);
    return s.position === "sticky" && el.getClientRects().length ? el.offsetHeight + (parseFloat(s[side]) || 0) : 0;
  }));
  const foot = tall(OVER.foot, "bottom"), room = Math.max(0, innerHeight - Math.max(foot, document.querySelector(".rail").getBoundingClientRect().top > 0 ? document.querySelector(".rail").offsetHeight : 0) - 96), root = document.documentElement.style;  // room for two lines at the least
  for (const [k, v] of [["--over-head", Math.min(Math.max(bandTall(), tall(OVER.head, "top")), room)], ["--over-foot", foot]])
    if (root.getPropertyValue(k) !== v + "px") root.setProperty(k, v + "px");
}
// With a layer open these keys scroll that layer, wherever in it the focus is: the browser would scroll the box
// around the focus, and the X that has it first stands outside the text. The page behind stands still (app.css).
const SCROLLS = { PageDown: b => b.clientHeight * .875, PageUp: b => -b.clientHeight * .875, " ": b => b.clientHeight * .875, ArrowDown: () => 40, ArrowUp: () => -40, End: () => 1e7, Home: () => -1e7 };
const scrollsDown = el => el.scrollHeight > el.clientHeight + 1 && /auto|scroll/.test(getComputedStyle(el).overflowY);
function layerScroll(e) {  // on the window, so after everyone who has another use for the key
  const d = topDialog(), el = e.target;
  if (e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey || !d || !SCROLLS[e.key] || !(el instanceof Element)) return;
  if (el.closest('input:not([type="checkbox"]), select, textarea, video, audio, canvas, [contenteditable="true"]')) return;
  if (e.key === " " && el.closest("button, summary, a, input")) return;
  for (let b = el; b && d.contains(b); b = b.parentElement) if (scrollsDown(b)) return;  // the browser does it
  const box = [d, ...d.querySelectorAll("*")].filter(b => b.getClientRects().length && scrollsDown(b)).sort((a, b) => b.clientWidth * b.clientHeight - a.clientWidth * a.clientHeight)[0];
  if (!box) return;
  e.preventDefault();
  box.scrollBy({ top: SCROLLS[e.key](box) * (e.key === " " && e.shiftKey ? -1 : 1), behavior: "instant" });
}
// The band over the page's top line (renderBand in shell.js): once the page scrolls, what sticks to the top sticks
// under it (--band). 0 where it does not stick (400 % zoom) or is only heard.
function bandTall() {
  const el = $("offline");
  return !el.hidden && !el.classList.contains("sr") && getComputedStyle(el.parentElement).position === "sticky" ? el.offsetHeight + 6 : 0;  // 6: over it (shell.css)
}
const overBand = () => document.documentElement.style.setProperty("--band", bandTall() + "px");
new ResizeObserver(overBand).observe($("offline"));
addEventListener("resize", overBand);
addEventListener("keydown", e => { if (e.key.length > 1) overEdges(); }, true);
addEventListener("keydown", layerScroll);
// The title of a section of a view: its words, then how many, quiet, always at the same distance (.sec-title).
// `count` is text or a node, or null.
function secTitle(words, count = null, attrs = {}) {
  return h("h2", { ...attrs, class: ["sec-title", attrs.class].filter(Boolean).join(" ") }, words, count ? " " : null, count ? h("span", { class: "muted num" }, count) : null);
}
// An empty list says why it is empty and what fills it. It stands where the first row would be.
function emptyState(title, body, ...actions) {
  return h("div", { class: "empty" }, h("b", null, title), body ? h("p", null, body) : null, actions);
}
// The same for a small part of a view: one quiet sentence.
const emptySmall = text => h("p", { class: "empty small" }, text);
// A state in a word, everywhere the same box: tone "good" (verified by FEM only), "warn", "bad" or "" for
// a neutral one. A tone is a tint; { solid: true } is the full mark of the states app.css lists. The words of a run's states live in runs.js (runState), of a file's in media.js (VER).
function mark(word, tone = "", { small = false, solid = false, ...attrs } = {}) {
  return h("span", { ...attrs, class: ["st-mark", tone, solid && "solid", small && "sm", attrs.class].filter(Boolean).join(" ") }, word);
}
// The sign of what a press does. chevron(): goes to a view or a thing, at the end of a row or a title.
// chevron("down"): unfolds or drops; it turns by itself while the <details> or the [aria-expanded] control
// around it is open. A <summary> without an icon has one from parts.css.
const chevron = (way = "right") => h("span", { class: "chev" + (way === "down" ? " down" : "") }, glyph(way));
// The way into 3D: the cube and "3D". sign3d() where the whole row or tile is pressed; way3d(r) is the button
// that opens a run's shape: quiet, or solid ({ main: true }) where it is the main act of its place. null for a run
// without a shape; a file too large for the page says so. `attrs`: data-f, title, aria-label or onclick of the place.
const sign3d = () => h("span", { class: "way3d" }, glyph("cube"), "3D");
function way3d(r, { main = false, onclick = () => open3d(r), ...attrs } = {}) {
  if (!r.design || !mediaUrl(r.design.url)) return null;
  if (r.design.too_large) return main ? btn("3D 보기 (50 MB 초과)", null, { icon: "cube", primary: true, disabled: true })
    : h("span", { class: "way3d", title: "STL 파일이 상한 50 MB를 넘습니다." }, "3D · 50 MB 초과");
  const named = { "aria-label": main ? "3D 보기" : `${runHeard(r)}, 3D 보기`, ...attrs };
  return main ? btn("3D", onclick, { icon: "cube", primary: true, ...named }) : h("button", { type: "button", class: "way3d", onclick, ...named }, glyph("cube"), "3D");
}

// ---- a run's name and the run of a file --------------------------------------------------------------
// The run in one line: problem and h, then its folder, quiet. When space is short the problem's name is
// cut, not the h or the folder (.run-id in app.css). runTitle and runName (runs.js) are its words.
// Its volume is no part of the name: a view says it beside the J/J0 it belongs to, where runVolumeTold (runs.js) has one.
function runHeight(r) {
  const h_mm = runTitle(r).slice(r.example.length);
  return h_mm ? h("b", { class: "h" }, h_mm) : null;
}
function runLabel(r) {
  const dir = runName(r);
  return h("span", { class: "run-id", title: `${runTitle(r)}\n${r.root}/${r.out_dir || ""}` },
    h("b", null, r.example || runTitle(r)), r.example ? runHeight(r) : null, dir ? h("span", { class: "dir" }, dir) : null);
}
// Which file an address of the server's (/files/<root>/<path>?v=<version>) names. The version changes when the file is
// written again: it belongs to what is asked for and to what was seen in it. Whatever means the file itself (is it
// the same place, the same tile, the picture that was lost) compares fileOf(url).
const fileOf = url => String(url || "").split("?")[0];
const dirOf = p => String(p || "").split("/").slice(0, -1).join("/");
// The run a file or a folder belongs to, or null: of /api/runs (or `runs`). A Modal case owns all of its
// folder, and its batch's folder when the batch has one case; a local run owns its folder and the files
// right in it, never a folder below, which may be another run's. A copy in another worktree counts.
function runOf(root, path, runs = (D.runs && D.runs.runs) || []) {
  const p = String(path || "").replace(/\/+$/, "");
  if (!p) return null;
  for (const r of runs) {
    const id = `${r.out_dir}/${r.case}`, twin = (r.copies || []).filter(c => c.endsWith("/history.json") && c.startsWith(root + "/")).map(c => dirOf(c.slice(root.length + 1)));
    if (twin.length && (twin.includes(p) || twin.includes(dirOf(p)))) return r;  // a folder that holds a copy of its history
    if (r.root !== root && !(r.copies || []).includes(`${root}/${id}`)) continue;
    if (r.source === "modal") {
      const batch = `build/modal/${r.out_dir}`, own = `${batch}/${r.case}`;
      if (p === own || p === own + ".json" || p.startsWith(own + "/") || (r.batch_cases === 1 && (p === batch || dirOf(p) === batch))) return r;
    } else {
      const own = [r.history, r.design && r.design.path, r.scene && r.scene.path].filter(Boolean).map(dirOf);
      if (own.includes(p) || own.includes(dirOf(p))) return r;
    }
  }
  return null;
}
function skeletonLines(n = 3) {
  return h("div", { "aria-hidden": "true", style: "display:grid;gap:10px" }, Array.from({ length: n }, (_, i) =>
    h("span", { class: "skel", style: `width:${[92, 74, 84, 58][i % 4]}%` })));
}
// ---- why something failed ------------------------------------------------------------------------------
// The advice for a run over its time limit: only a job of the editor whose command bounds the iterations has a
// 최대 반복 to lower. `run` is null for a job of the queue, which always does.
const limitAdvice = run => !run || (run.editor && (run.args || []).some(a => /^--max-iter(=|$)/.test(a)))
  ? "최대 반복을 줄이거나 h를 키워 다시 실행하세요." : "제한 시간을 늘리거나 계산을 줄여 다시 실행하세요.";
// What to do about a refused 0/1 design: the same conditions give the same answer, unless the run had not converged.
const refusedAdvice = run => run && run.converged === false ? "수렴하기 전의 설계라, 더 오래 계산하면 달라질 수 있습니다." : "설계를 보고 조건을 고치세요.";
// A Q4 study that could not judge some of its direction errors, as the FEM check refused a design (exit code 3):
// {bad, good} in degrees, or null for any other run.
function q4Refused(run) {
  const bad = (run && run.refused_sigmas) || [];
  return bad.length ? { bad, good: (run.sigmas || []).filter(s => !bad.includes(s)) } : null;
}
const q4Where = ({ bad, good }) => good.length ? `방향 오차 ${bad.map(s => s + "°").join(", ")}` : "모든 방향 오차";
function q4Words(q4) {
  return `${q4Where(q4)}에서 0/1 설계가 거부되어 답을 재지 못했습니다.` + (q4.good.length ? ` ${q4.good.map(s => s + "°").join(", ")}에서는 쟀습니다.` : "");
}
const FAILURE_REFUSED = /* old words */ /0\/1 (?:형상이|설계가) 거부|design is not connected/;
// The exception a program ended with: the last line of `text` that names one, or null. Not one quoted within a line.
const failureError = text => [...text.matchAll(/(?:^|· )([\w.]*(?:Error|Exception))(?:: (.*))?$/gm)].pop() || null;
// Where that line says that memory ran out: [the line, "GPU " when it names the GPU]; null anywhere else.
function failureMemory(text) {
  const e = failureError(text);
  return e && (/MemoryError$/.test(e[1]) || /out of memory|(?:can't|cannot|unable to) allocate/i.test(e[2] || "")) ? [e[0], /CUDA|GPU/i.test(e[0]) ? "GPU " : ""] : null;
}
// Both as patterns of the table below.
const FAILURE_ERROR = { exec: failureError, test: text => !!failureError(text) };
const FAILURE_MEMORY = { exec: failureMemory, test: text => !!failureMemory(text) };
const memoryAdvice = run => `${!run || isNum(run.h_mm) ? "h를 키우거나" : "계산을 줄이거나"} 메모리가 더 큰 장치에서 다시 실행하세요.`;
// The reasons the records hold, in plain words: [pattern, what happened, what to do next, the same in a few words]. The first
// match wins; the words may use what it matched, an advice may depend on the run, and "다시 실행하세요" stands only
// where another run can help. The job queue writes most of them (editor/jobs.py, budget.py); a run's own output has the rest. One table for the job list and the run drawer: the same failure reads the same in both. A record on
// disk keeps the sentence of its day, so a pattern knows the old words, too (test_words.py: "old words").
const FAILURES = [
  [/^편집기 상한/, "편집기 예산이 모자라 시작하지 않았습니다.", "비용 상한을 낮추거나 앞선 작업이 끝난 뒤 다시 실행하세요."],
  [/^총 정지선/, "프로젝트의 총 정지선을 넘게 되어 시작하지 않았습니다.", "비용 상한을 낮춰 다시 실행하세요."],
  [/^예산을 확인할 수 없어/, "예산을 읽지 못해 시작하지 않았습니다.", "지출 화면의 오류를 먼저 해결하세요."],
  [/^실행기가 거(?:절|부)했습니다/, "시작 전 검사에서 막혀 실행하지 않았습니다.", "[원문]의 이유를 확인하세요."],  // old words
  [/^얼린 장면 파일/, "확인한 조건의 사본이 없어 시작하지 않았습니다.", "다시 확인하고 실행하세요."],
  [/커밋하지 않은 변경/, "엔진 코드에 커밋하지 않은 변경이 있어 시작하지 않았습니다.", "커밋한 뒤 다시 실행하세요."],
  [/^(?:editor\.repo|git)/, "저장소 상태를 읽지 못해 시작하지 않았습니다.", "그 저장소에서 git이 되는지 확인한 뒤 다시 실행하세요."],
  [/^실행기를 띄우지 못했습니다/, "실행을 시작하지 못했습니다.", "[원문]의 오류를 확인하세요."],
  [/^끝을 기록하지 못했습니다/, "작업이 어떻게 끝났는지 기록하지 못했습니다.", "결과로 쓰지 말고 디스크에 남은 공간을 확인하세요."],
  [/^제한 시간 (\d+)초를 넘겨 멈췄습니다/, m => `제한 시간 ${m[1]}초를 넘겨 멈췄습니다.`, limitAdvice],
  [/^시간 초과|^제한 시간 .*멈췄습니다|^timed out after [\d.]+ s$/m, "제한 시간을 넘겨 멈췄습니다.", limitAdvice],  // old words
  [/^대시보드 재시작/, "대시보드가 다시 시작되는 사이 실행이 끊겨 어떻게 끝났는지 알 수 없습니다.", "필요하면 다시 실행하세요."],
  [FAILURE_MEMORY, m => `${m[1]}메모리가 모자라 멈췄습니다.`, memoryAdvice, m => `${m[1]}메모리 부족`],
  [FAILURE_REFUSED, "FEM 확인에서 0/1 설계가 거부되었습니다.", refusedAdvice],
  [/^케이스별 종료 코드/, "계산이 오류로 멈췄습니다.", "[원문]의 오류를 확인하세요."],
  [/^실행기가 종료 코드/, "결과를 남기지 못하고 끝났습니다.", "[원문]의 오류를 확인하세요."],
  [FAILURE_ERROR, "계산이 오류로 멈췄습니다.", "[원문]의 오류를 확인하세요."],
];
// {text, short, next, raw}: what happened, the same for a row of a list, what to do, and the record's own words, which
// the view keeps within reach. A reason the table does not know is its own text, with next "" and raw null. `run`: the run of
// /api/runs whose record says so; without it, a job of the editor's queue.
function failureWords(raw, run = null) {
  // a refusal in the log of a run that ended otherwise is of a design on its way, not its end
  const said = String(raw ?? ""), q4 = q4Refused(run), other = run && !run.refused && run.returncode !== 3, of = v => typeof v === "function" ? v(run) : v;
  if (q4) return { text: q4Words(q4), next: "h를 줄이거나 조건을 고쳐 보세요.", raw: said };
  const hit = FAILURES.find(([re]) => run && run.refused && raw === run.refused ? re === FAILURE_REFUSED : re.test(said) && !(other && re === FAILURE_REFUSED));
  const word = v => typeof v === "function" ? v(hit[0].exec(said)) : v;
  return hit ? { text: word(hit[1]), short: word(hit[3]) || word(hit[1]).replace(/\.$/, ""), next: of(hit[2]), raw: said } : { text: said, next: "", raw: null };
}

// ---- what is said ------------------------------------------------------------------------------------------
// said("85건 중 1건"): one short sentence for a screen reader, once the typing pauses; the same words are not
// said twice. Call it where a search or a filter is drawn: what the 30 s refresh draws says nothing (load()).
// The one region is there from the start, since many readers miss one that comes with its text, and lives in
// the topmost dialog, as everything outside it is inert.
const SAID = { ms: 700, last: "", timer: 0, mute: false };
function said(text) {
  if (SAID.mute) return;
  clearTimeout(SAID.timer);
  SAID.timer = setTimeout(() => {
    SAID.timer = 0;
    if (text === SAID.last) return;
    SAID.last = text;
    $("said").textContent = text;
  }, SAID.ms);
}
function saidForget() {  // another view: what was to be said is over
  clearTimeout(SAID.timer);
  SAID.timer = 0;
  SAID.last = "";
  $("said").textContent = "";
}
// The dialog on top, or null. Not only of layer(): whatever is modal makes the rest inert.
function topDialog() {
  const top = HIST.open.at(-1);
  return top && top.dialog.open ? top.dialog : [...document.querySelectorAll("dialog:modal")].pop() || null;
}

// ---- toasts ----------------------------------------------------------------------------------------------
// Over every open layer: the box is a popover, which the browser draws above the dialogs, and it lives in
// the topmost one, because everything outside an open dialog is inert and no screen reader speaks it.
function toast(text) {
  const el = h("div", { class: "toast", role: "status" }, text);
  $("toasts").append(el);
  toastsUp();
  setTimeout(() => { el.remove(); toastsUp(); }, 2600);
}
function toastsUp() {  // after a toast, and after a dialog opened or closed
  const box = $("toasts"), shown = box.matches(":popover-open"), home = topDialog() || document.body, say = $("said");
  if (say.parentNode !== home) { say.textContent = ""; home.append(say); }
  if (!box.children.length) { if (shown) box.hidePopover(); return; }
  if (box.parentNode !== home) home.append(box); else if (shown) box.hidePopover();
  if (box.showPopover) box.showPopover();
}
document.addEventListener("close", toastsUp, true);

// ---- layers and the browser's history ----------------------------------------------------------------------
// Whatever opens over a view (drawer, comparison, picture, 3D and live view, palette, shortcuts, 더보기, the
// confirm window) is a layer: a <dialog> opened by layer(), and one entry of the browser's history. Back,
// Esc, X and a click outside are the same act: they close the top layer and leave what lies under it alone.
//
// The screen is the truth. HIST.page (the view and its address) and HIST.open (the layers, lowest first)
// say what is on it, and histSync() brings the entries in line. So a layer closed by anything takes its
// entry away, and one that opens in its place (the palette, then what was chosen in it) takes the entry
// over. Only this block writes history, for the views too (goTo in shell.js, viewAddress, viewKeep).
// An entry's state is {trabec: {page: {v, view, base, keep}, stack: [{k, hash}]}}.
const HIST = { page: { v: "", view: "overview", base: "", keep: {} }, open: [], at: null,
  wait: [], adopt: null, redraw: false, moving: 0, broken: false, past: new Map(), routes: [], n: 0 };
const histKey = () => Date.now().toString(36) + "-" + ++HIST.n;

// Opens `dialog` as a layer, or changes the layer it already is. Returns it, with close() and address(hash).
//   address  the "#..." that opens the same thing again (layerAddress says how); null: none
//   again    draws this layer once more: on Forward, and on Back from a layer that took over its dialog
//   over     a step inside the same dialog (a comparison, then one of its runs): an entry of its own
//   onclose  called once, however it was closed
//   focus    () => the element that takes the focus back; by default the one that had it, or the one
//            drawn in its place since (same id or data-f)
const layerFocus = () => { const el = document.activeElement; return el && el !== document.body ? { el, id: el.id, f: el.dataset && el.dataset.f } : null; };
function layer({ dialog, address = null, again = null, over = false, onclose = null, focus = null, from = layerFocus() }) {
  if (!HIST.adopt) HIST.wait = [];  // the reader's own act wins over an address still waiting for its data
  layersReap();
  const i = HIST.open.findLastIndex(l => l.dialog === dialog);
  if (i >= 0) layersDown(i + 1);  // it lies under others: they make way
  // an entry being drawn again after a reload is a step of its own, whoever opens it
  let l = i >= 0 && !((over || HIST.adopt) && address !== HIST.open[i].hash) ? HIST.open[i] : null;
  if (l) Object.assign(l, { hash: address, again, onclose, focus: focus || l.focus });
  else {
    l = { k: HIST.adopt && HIST.adopt.k || histKey(), dialog, hash: address, again, onclose, focus, had: from };
    l.close = () => layerClose(l);
    l.address = hash => { l.hash = hash; histSync(); };
    HIST.open.push(l);
    pageBar();
    if (!dialog.open) dialog.showModal();
    layerWire(dialog);
    toastsUp();
  }
  histSync();
  return l;
}
const layerWired = new WeakSet();
function layerWire(dialog) {
  if (layerWired.has(dialog)) return;
  layerWired.add(dialog);
  dialog.addEventListener("close", () => { layersReap(); histSync(); });  // Esc
  dialog.addEventListener("cancel", e => {  // Esc: one step back, here and now and not with the late "close" event
    const top = HIST.open.at(-1);
    if (e.defaultPrevented || e.target !== dialog || !top || top.dialog !== dialog) return;
    e.preventDefault();
    layerClose(top);
  });
}
function layerClose(l) {  // this layer and whatever lies over it
  const i = HIST.open.indexOf(l);
  if (i < 0) return;
  layersDown(i);
  queueMicrotask(histSync);  // what opens in the same breath takes the entry over
}
// Closes a dialog that a view opened with layer(). Never dialog.close(): its "close" event comes when the
// browser finds the time, and until then the next Back would only take the closed layer's entry away.
function layerShut(dialog) {
  layersReap();
  const l = HIST.open.findLast(x => x.dialog === dialog);
  if (l) l.close();
}
function layerEnd(l) {
  HIST.past.set(l.k, l);
  if (HIST.past.size > 20) HIST.past.delete(HIST.past.keys().next().value);
  const f = l.onclose;
  l.onclose = null;
  if (f) f();
}
function layerRefocus(l) {
  const now = document.activeElement, top = topDialog();
  // the dialog gave it back; until the next frame it may still stand on what was closed with it
  if (now && now !== document.body && !focusGone(now) && (!top || top.contains(now))) return;
  const had = l.had, find = q => document.querySelector(q);
  const el = l.focus ? l.focus() : !had ? null : !focusGone(had.el) ? had.el
    : had.id ? $(had.id) : had.f ? find(`[data-f="${CSS.escape(had.f)}"]`) : null;
  const to = el && !focusGone(el) ? el : top ? nearStop(top, 0) : had ? $("view-title") : null;
  if (to) to.focus({ preventScroll: true });
}
function layersReap() {  // the layers whose dialog was closed directly
  const gone = HIST.open.filter(l => !l.dialog.open);
  if (!gone.length) return;
  HIST.open = HIST.open.filter(l => l.dialog.open);
  gone.reverse().forEach(layerEnd);
  layerRefocus(gone.at(-1));
}
function layersDown(n) {  // closes on the screen all but the lowest n; the entries are the caller's business
  const gone = HIST.open.splice(n).reverse(), top = HIST.open.at(-1);
  for (const l of gone) {
    if (!HIST.open.some(x => x.dialog === l.dialog) && l.dialog.open) l.dialog.close();
    layerEnd(l);
  }
  if (gone.length) toastsUp();
  if (top && top.again && gone.some(l => l.dialog === top.dialog)) {
    HIST.redraw = true;
    try { top.again(); } finally { HIST.redraw = false; }
  }
  if (gone.length) layerRefocus(gone.at(-1));  // the lowest one's: where the reader was before all of them
}

// How wide the page's scroll bar is, for app.css: while a layer is open the bar is gone and its place is kept as
// padding, so the page behind does not jump and the scrim reaches the window's edge. With a layer open there is
// nothing to measure; the last width holds. The box of <html> is measured: clientWidth leaves out a gutter that shows no bar.
function pageBar() {
  const root = document.documentElement;
  if (!document.querySelector("dialog[open]")) root.style.setProperty("--bar-w", Math.max(0, innerWidth - root.getBoundingClientRect().width) + "px");
}
addEventListener("resize", pageBar);
pageBar();

// How an address opens its layer: open(hash) calls layer() before it returns. null: the data is not here
// yet, asked again after every load (layerFollow). false: it cannot be followed; open() has said so, and
// the address is already the view's.
function layerAddress(pattern, open) { HIST.routes.push({ pattern, open }); }
const layerRoute = hash => HIST.routes.find(r => r.pattern.test(hash)) || null;
function layerFollow() {
  while (HIST.wait.length) {
    const want = HIST.wait[0], past = HIST.past.get(want.k), route = want.hash && layerRoute(want.hash), n = HIST.open.length;
    let got = false;
    HIST.adopt = want;
    try { got = past && past.again ? past.again() : route ? route.open(want.hash) : false; } catch (e) { console.error("layer", e); } finally { HIST.adopt = null; }
    if (HIST.open.length > n) { HIST.wait.shift(); continue; }
    if (got === null) return;
    HIST.wait = [];  // nothing opens it any more: histSync passes the entry over
  }
  histSync();
}

// ---- the entries ----
function histWrite(how, page, stack) {
  HIST.at = { page: { ...page }, stack };
  const top = stack.findLast(x => x.hash);
  try { history[how]({ trabec: HIST.at }, "", location.pathname + location.search + (top ? top.hash : page.base)); } catch (e) { HIST.broken = true; }  // file: or sandbox
}
function histGo(n) {
  if (HIST.broken) { HIST.at = { page: { ...HIST.page }, stack: [] }; return; }
  HIST.moving = setTimeout(() => { HIST.moving = 0; HIST.at = { page: { ...HIST.page }, stack: HIST.open.map(l => ({ k: l.k, hash: l.hash })) }; }, 2000);
  history.go(n);  // popstate goes on from there
}
function histSync() {
  if (!HIST.at || HIST.moving || HIST.wait.length) return;
  const { at, page } = HIST, want = HIST.open.map(l => ({ k: l.k, hash: l.hash })), turned = at.page.v !== page.v;
  let same = 0;
  if (!turned) while (same < want.length && same < at.stack.length && want[same].k === at.stack[same].k) same++;
  const drop = at.stack.length - same;  // entries of layers that are gone
  const add = want.slice(same).map((_, i) => want.slice(0, same + i + 1));
  if (turned) add.unshift([]);
  const back = add.length ? drop - 1 : drop;  // the first new one takes the last of them over
  if (back > 0) { histGo(-back); return; }
  add.forEach((stack, i) => histWrite(i === 0 && drop > 0 ? "replaceState" : "pushState", page, stack));
  if (!add.length && JSON.stringify([at.page, at.stack]) !== JSON.stringify([page, want])) histWrite("replaceState", page, want);
}
// The browser moved to an entry, or the page was just loaded on one: the screen follows it.
function histEnter(state, first = false) {
  const hash = location.hash, view = viewOf(hash), route = state ? null : layerRoute(hash);
  layersReap();
  HIST.wait = [];
  if (state) HIST.at = state;
  else {  // a link, or an address typed over this one: its view first, the layer over it
    HIST.at = { page: { v: histKey(), view, base: view === "editor" ? hash : viewBase(view), keep: {} }, stack: [] };
    if (route || hash === HIST.at.page.base) histWrite("replaceState", HIST.at.page, []);
  }
  const { page, stack } = HIST.at, stayed = page.v === HIST.page.v;
  let same = 0;
  if (stayed) while (same < HIST.open.length && same < stack.length && HIST.open[same].k === stack[same].k) same++;
  else HIST.page = { ...page, keep: { ...page.keep } };
  layersDown(same);
  if (!stayed) saidForget();
  if (first || VIEW !== HIST.page.view) showTab(HIST.page.view);
  if (!stayed) dispatchEvent(new CustomEvent("viewentry", { detail: { view: HIST.page.view, keep: HIST.page.keep } }));
  HIST.wait = route ? [{ k: null, hash }] : stack.slice(same);
  layerFollow();
}
function histTurn(view) {  // the reader goes to a view: a new entry. A layer still open stays in the one before
  if (view === HIST.page.view) { layersReap(); layersDown(0); histSync(); return; }
  HIST.wait = [];
  layersReap();
  histSync();
  const left = HIST.open.length > 0 && !HIST.moving;
  layersDown(0);
  saidForget();
  HIST.page = { v: histKey(), view, base: viewBase(view), keep: {} };
  if (left) histWrite("pushState", HIST.page, []); else histSync();
}
function histStart() {
  addEventListener("popstate", e => {
    const state = e.state && e.state.trabec || null;
    if (!HIST.moving) { histEnter(state); return; }
    clearTimeout(HIST.moving);
    HIST.moving = 0;
    HIST.at = state || { page: { ...HIST.page }, stack: [] };
    histSync();
  });
  histEnter(history.state && history.state.trabec || null, true);
}
// The shown view's own address ("#editor=<draft>"), without a new entry.
function viewAddress(hash) { HIST.page.base = hash; histSync(); }
// What the shown view keeps in its entry (search, filters): reload and Back bring it back. viewKept(name) is
// null when there is none; the window's "viewentry" event ({view, keep}) tells of Back to another entry.
function viewKeep(name, value) { HIST.page.keep = { ...HIST.page.keep, [name]: value }; histSync(); }
const viewKept = name => HIST.page.keep[name] ?? null;

// The side drawer. `at` is layer()'s address, again and over.
function openDrawer(title, body, onclose = null, at = {}) {
  const d = $("drawer"), box = $("drawer-body"), from = layerFocus();  // the new content takes the focus away
  layersReap();
  const under = HIST.open.at(-1);
  if (under && under.dialog === d && !HIST.redraw) under.top = box.scrollTop;
  fill($("drawer-title"), title);
  fill(box, body);
  const l = layer({ ...at, from, dialog: d, onclose: () => { if (!d.open) fill(box); if (onclose) onclose(); } });
  box.scrollTop = HIST.redraw && l.top || 0;
}
const closeDrawer = () => layerShut($("drawer"));
function setupDrawer() {
  const d = $("drawer");
  $("drawer-close").addEventListener("click", closeDrawer);
  d.addEventListener("click", e => { if (e.target === d) closeDrawer(); });
}

// ---- remembered choices and commands ---------------------------------------------------------------
// A reader's choice (a filter, a sort order), per browser. Keys are "<view>.<name>".
function pref(key, fallback) {
  try { const v = JSON.parse(localStorage.getItem("trabec-ui." + key)); return v ?? fallback; } catch (e) { return fallback; }
}
function setPref(key, value) {
  try { localStorage.setItem("trabec-ui." + key, JSON.stringify(value)); } catch (e) { /* private mode */ }
}
// What the command palette lists, the shortcut sheet lists and the key handler runs: registered once, at load.
//   command({ id: "runs.search", label: "실행 찾기", view: "runs", key: "/", run: () => ... })
//   command({ id: "lb.step", label: "앞뒤 그림", layer: "lb", key: ["ArrowLeft", "ArrowRight"], run: key => ... })
// `view`: works while that view is shown; `layer` (a dialog's id): while that dialog is on top, and not in the
// palette; neither: in every view. `key` is what keyName() gives, or several; run() gets the one pressed. Never
// while typing. Without `run` it is only listed: the control that has the focus handles it (the 3D canvas).
const COMMANDS = [];
function command(c) { COMMANDS.push(c); }
