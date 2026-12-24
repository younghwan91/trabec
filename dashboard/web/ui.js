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
// around it carries the words.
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
function glyph(name) {
  const s = svg("svg", { class: "glyph", viewBox: "0 0 24 24", "aria-hidden": "true" });
  s.append(svg("path", { d: GLYPHS[name] || GLYPHS.more }));
  return s;
}

// ---- controls ------------------------------------------------------------------------------------
// btn("복사", fn, { icon: "copy", primary: true, quiet: true, ...attributes }); with `iconOnly` the
// words become its accessible name and tooltip.
function btn(label, onclick, { icon = null, iconOnly = false, primary = false, quiet: soft = false, ...attrs } = {}) {
  const cls = ["btn", primary && "primary", soft && "quiet-btn", iconOnly && "icon", attrs.class].filter(Boolean).join(" ");
  return h("button", { type: "button", ...attrs, class: cls, onclick, "aria-label": iconOnly ? label : attrs["aria-label"], title: attrs.title || (iconOnly ? label : null) },
    icon ? glyph(icon) : null, iconOnly ? null : label);
}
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
// A search box; oninput(text) runs 120 ms after the last key. Build it once and redraw only the
// list under it: a box rebuilt by the 30 s refresh loses the reader's focus.
function searchBox(label, value, oninput) {
  let t = null;
  const input = h("input", { type: "search", placeholder: label, "aria-label": label, value, autocomplete: "off", spellcheck: "false" });
  input.addEventListener("input", () => { clearTimeout(t); t = setTimeout(() => oninput(input.value.trim()), 120); });
  return h("label", { class: "search" }, glyph("search"), input);
}
// An empty list says why it is empty and what fills it.
function emptyState(title, body, ...actions) {
  return h("div", { class: "empty" }, h("b", null, title), body ? h("p", null, body) : null, actions);
}
// A state in a word, everywhere the same box: tone "good" (verified by FEM only), "warn", "bad" or "" for
// a neutral one. The words of a run's states live in runs.js (runState), of a file's in media.js (VER).
function mark(word, tone = "", { small = false, ...attrs } = {}) {
  return h("span", { ...attrs, class: ["st-mark", tone, small && "sm", attrs.class].filter(Boolean).join(" ") }, word);
}
// The end of a row that opens something.
const chevron = () => h("span", { class: "chev" }, glyph("right"));

// ---- a run's name and the run of a file --------------------------------------------------------------
// The run in one line: problem and h, then its folder, quiet. When space is short the problem's name is
// cut, not the h or the folder (.run-id in app.css). runTitle and runName (runs.js) are its words.
function runLabel(r) {
  const h_mm = r.example && r.h_mm != null ? ` · h ${r.h_mm} mm` : "", dir = runName(r);
  return h("span", { class: "run-id", title: `${runTitle(r)}\n${r.root}/${r.out_dir || ""}` },
    h("b", null, r.example || runTitle(r)), h_mm ? h("b", { class: "h" }, h_mm) : null, dir ? h("span", { class: "dir" }, dir) : null);
}
const dirOf = p => String(p || "").split("/").slice(0, -1).join("/");
// The run a file or a folder belongs to, or null: of /api/runs (or `runs`). A Modal case owns all of its
// folder, and its batch's folder when the batch has one case; a local run owns its folder and the files
// right in it, never a folder below, which may be another run's. A copy in another worktree counts.
function runOf(root, path, runs = (D.runs && D.runs.runs) || []) {
  const p = String(path || "").replace(/\/+$/, "");
  if (!p) return null;
  for (const r of runs) {
    const id = `${r.out_dir}/${r.case}`;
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
function toast(text) {
  const el = h("div", { class: "toast", role: "status" }, text);
  $("toasts").append(el);
  setTimeout(() => el.remove(), 2600);
}
// The side drawer: one at a time, closed by Esc, its button or a click outside.
let drawerClosed = null;
function openDrawer(title, body, onclose = null) {
  const d = $("drawer");
  fill($("drawer-title"), title);
  fill($("drawer-body"), body);
  drawerClosed = onclose;
  if (!d.open) d.showModal();
  $("drawer-body").scrollTop = 0;
}
function closeDrawer() { if ($("drawer").open) $("drawer").close(); }
function setupDrawer() {
  const d = $("drawer");
  $("drawer-close").addEventListener("click", closeDrawer);
  d.addEventListener("click", e => { if (e.target === d) d.close(); });
  d.addEventListener("close", () => { const f = drawerClosed; drawerClosed = null; fill($("drawer-body")); if (f) f(); });
}

// ---- remembered choices and commands ---------------------------------------------------------------
// A reader's choice (a filter, a sort order), per browser. Keys are "<view>.<name>".
function pref(key, fallback) {
  try { const v = JSON.parse(localStorage.getItem("trabec-ui." + key)); return v ?? fallback; } catch (e) { return fallback; }
}
function setPref(key, value) {
  try { localStorage.setItem("trabec-ui." + key, JSON.stringify(value)); } catch (e) { /* private mode */ }
}
// What the command palette and the shortcut sheet list. A view registers its own at load:
// command({ id: "runs.search", label: "실행 검색", view: "runs", key: "/", run: () => ... }).
// `key` works only while its `view` is shown (every view without one), never while typing.
const COMMANDS = [];
function command(c) { COMMANDS.push(c); }
