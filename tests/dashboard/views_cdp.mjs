// Opens many dashboard pages at once in one headless Chromium over the DevTools protocol (Node's
// own WebSocket, no packages), photographs them and checks each. tools/dashboard_shots.py writes
// the plan and reads the answer. usage: node views_cdp.mjs <chromium> <plan.json>
//   plan: { base, out (folder for PNGs, or null), tabs, scenarios: {name: {bodies: {"/api/x":
//     {status, body}}, fail: ["part of a path answered 500"], late: {"/api/x": ms until it answers},
//     first: {"/api/x": ms until its first answer; the later ones come at once}}}, jobs: [{ key, hash, scenario,
//     width, height, scale, phone, dark, focus (check it),
//     wait (a dialog id whose data-state must settle),
//     open (js that opens a layer over the view before the checks),
//     insets ({top, right, bottom, left} px of a phone's notch and home bar),
//     steps (instead of the checks: [[what, js to do, js that must come true (STEP_MS)], ...];
//     the first that does not is a finding "step", and the rest are not tried; an act "key:PageDown"
//     or "key:Tab*3" presses real keys, "click:<selector>" the mouse in the middle of that element,
//     "mouse:move .5 .5 <selector>" (or down, up) the mouse at that part of the element's box, where it is,
//     "shoot:<name>" photographs the window once the step is true (into `film`, with the mouse's place), "serve" ends
//     the scenario's `fail`: the server is back, "again" writes
//     its files again: `then` {bodies, files: {path on disk: path of the new content}}),
//     downloads (a folder: files the page offers are saved there; window.__saved counts the finished ones),
//     stops (instead of the checks: Tab from the view's title to the end; every stop that a bar covers
//     or that is out of the window is a finding "covered"; `before`: js to run first),
//     probe (instead of the checks: js answered with findings of its own) }] }
//   prints { pages: [{ key, findings: [{check, element, text, detail, value, count}], ms, ... }] }
// Runs through tests/dashboard/cdp_run.py: CDP_PROFILE, CDP_STARTUP_MS and CDP_DEADLINE_MS as in
// editor_cdp.mjs; exit 4 when Chromium did not start, 3 past the deadline.
import { spawn } from "node:child_process";
import { copyFileSync, existsSync, readFileSync, renameSync, statSync, utimesSync, writeFileSync, writeSync } from "node:fs";
import { join } from "node:path";

const [chrome, planPath] = process.argv.slice(2);
const plan = JSON.parse(readFileSync(planPath, "utf8"));
const profile = process.env.CDP_PROFILE;
const STARTUP_MS = Number(process.env.CDP_STARTUP_MS) || 60000;
const DEADLINE_MS = Number(process.env.CDP_DEADLINE_MS) || 180000;
// These limits only end what has failed; none says how quick a page must be (a busy machine is no fault).
// A page still loading this long after its last step (an address asked for or answered for the first time, or
// something else to wait for) is reported, not waited for. Counted from the start of the load it was a speed limit:
// ten pages that open side by side on two busy cores took 58 s, never more than 9 s from one step to the next.
const SETTLE_MS = Number(process.env.CDP_SETTLE_MS) || 40000;
// A step of a flow that is not true by then has failed. A CI runner draws 3D on a CPU it shares with the solver
// tests: one frame took 20 s there, and the page answers nothing meanwhile.
const STEP_MS = process.env.CI ? 90000 : 20000;
const SLOWER = Number(process.env.CDP_SLOWER) || 1;  // the page's CPU this many times slower, to look for races
const QUIET_MS = 150;       // no request in flight for this long: the page is settled
const MAX_FULL_PX = 12000;  // a longer full-page picture is cut here (and says so)
const sleep = ms => new Promise(r => setTimeout(r, ms));
const out = { pages: [], error: null };
let log = "";
// No smooth scrolling: a key's scroll is then done when the key is answered. Smooth, it is an animation of 150 ms from
// the key on, and Chromium drops it when the page's next frame comes later than that and draws at once: the page gets
// the key and "scrollend", and stays where it was. Another tab's 3D view holds the frames of all tabs for that long.
const args = ["--no-sandbox", `--user-data-dir=${profile}`, "--use-angle=swiftshader", "--enable-unsafe-swiftshader",
  "--hide-scrollbars", "--disable-smooth-scrolling", "--mute-audio", "--remote-debugging-port=0", "about:blank"];
if (!chrome.includes("headless-shell")) args.unshift("--headless=new");
if (process.platform === "darwin") args.unshift("--use-mock-keychain", "--no-first-run");  // else macOS may ask for a password in a window
const proc = spawn(chrome, args, { stdio: ["ignore", "ignore", "pipe"] });  // same process group
proc.stderr.setEncoding("utf8");
proc.stderr.on("data", d => { log = (log + d).slice(-4000); });
let ended = false;
function end(code, why = null) {
  if (ended) return;
  ended = true;
  if (why) { out.error = why; out.chromeLog = log; }
  proc.kill("SIGKILL");
  const text = Buffer.from(JSON.stringify(out) + "\n");  // a pipe may take it in parts
  for (let at = 0; at < text.length;) {
    try { at += writeSync(1, text, at); } catch (e) { if (e.code !== "EAGAIN") break; }
  }
  process.exit(code);
}
const startup = setTimeout(() => end(4, `Chromium did not start within ${STARTUP_MS} ms`), STARTUP_MS);
proc.once("error", e => end(4, `Chromium did not start: ${e}`));
proc.once("exit", code => end(4, `Chromium exited (code ${code})`));

// ---- in the page ---------------------------------------------------------------------------------
// Installed before the page's scripts: the page's slow timers are kept, so a check can run its
// 30 s refresh at once, whatever the function behind it is called.
function hookTimers() {
  const real = window.setInterval, clear = window.clearInterval, held = new Map();  // id -> [its list, its call]
  window.__slow = [];
  window.__ticks = [];
  window.setInterval = (f, ms, ...a) => {
    const id = real(f, ms, ...a);
    if (typeof f === "function") {
      const list = ms >= 3000 ? window.__slow : window.__ticks, call = () => f(...a);
      list.push(call);
      held.set(id, [list, call]);
    }
    return id;
  };
  // a timer the page has stopped is not started by a check: it would say again what is over
  window.clearInterval = id => {
    const [list, call] = held.get(id) || [];
    if (list) list.splice(list.indexOf(call), 1);
    held.delete(id);
    clear(id);
  };
}
// Everything a check needs, as window.__t. A check that cannot be sure says nothing.
function install() {
  const root = () => [...document.querySelectorAll("dialog[open]")].pop() || document.body;
  const seen = el => el.checkVisibility({ opacityProperty: true, visibilityProperty: true, contentVisibilityAuto: true });
  const clip = (s, n) => { s = (s || "").replace(/\s+/g, " ").trim(); return s.length > n ? s.slice(0, n - 1) + "…" : s; };
  const own = el => [...el.classList].map(c => "." + c).join("");
  // "#runs button.way3d": the element, under the nearest ancestor with an id
  function name(el) {
    if (el.id) return `${el.localName}#${el.id}`;
    const up = el.parentElement && el.parentElement.closest("[id]");
    const parent = el.parentElement && el.parentElement !== up && !own(el) ? el.parentElement.localName + own(el.parentElement) + " > " : "";
    return (up ? "#" + up.id + " " : "") + parent + el.localName + own(el);
  }
  const words = el => clip(el.getAttribute("aria-label") || el.innerText || el.textContent || el.getAttribute("placeholder"), 60);
  // One finding per kind of element: the worst of them, and how many there are.
  function group() {
    const by = new Map();
    return {
      add(check, el, detail, value, text = words(el)) {
        const k = check + " " + name(el), old = by.get(k);
        if (!old) by.set(k, { check, element: name(el), text, detail, value, count: 1 });
        else { old.count++; if (value < old.value) Object.assign(old, { detail, value, text }); }
      },
      all: () => [...by.values()],
    };
  }
  const CONTROL = 'a[href],button,input:not([type="hidden"]),select,textarea,summary,[role="button"],[role="tab"],[role="radio"],[role="checkbox"],[role="switch"],[role="option"],[role="menuitem"],[role="slider"]';
  const off = el => el.matches(":disabled") || !!el.closest('[aria-disabled="true"],[inert]');
  const hiddenBox = (el, r) => r.width < 2 || r.height < 2 || r.bottom + scrollY <= 0 || r.right + scrollX <= 0;  // sr-only, or a skip link parked off the page
  const clips = v => v === "hidden" || v === "clip";

  // -- colours: [r, g, b, a], 0-255 and 0-1; null for a notation this does not know
  function rgba(s) {
    let m = /^rgba?\(([^)]+)\)$/.exec(s);
    if (m) { const v = m[1].split(/[\s,/]+/).filter(Boolean).map(Number); return v.length >= 3 && v.every(Number.isFinite) ? [v[0], v[1], v[2], v[3] ?? 1] : null; }
    m = /^color\(srgb ([^)]+)\)$/.exec(s);
    if (m) { const v = m[1].split(/[\s/]+/).filter(Boolean).map(Number); return v.length >= 3 && v.every(Number.isFinite) ? [v[0] * 255, v[1] * 255, v[2] * 255, v[3] ?? 1] : null; }
    return null;
  }
  const over = (top, under) => [0, 1, 2].map(i => top[i] * top[3] + under[i] * (1 - top[3]));
  const mix = (a, b, t) => a.map((x, i) => x * t + b[i] * (1 - t));
  const lum = c => { const [r, g, b] = c.map(v => { v = Math.min(255, Math.max(0, v)) / 255; return v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; }); return .2126 * r + .7152 * g + .0722 * b; };
  const ratio = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + .05) / (y + .05); };
  const hex = c => "#" + c.map(v => Math.round(Math.min(255, Math.max(0, v))).toString(16).padStart(2, "0")).join("");
  // [text, background] as painted, or null when a picture, a gradient, a filter or whatever lies
  // under a floating box decides the background.
  function painted(el, colour) {
    const fg = rgba(colour);
    if (!fg) return null;
    const chain = [];
    for (let e = el; e; e = e.parentElement) chain.push([e, getComputedStyle(e)]);
    for (const [e, s] of chain) {  // from the text outwards, up to the first solid colour
      if (s.filter !== "none" || s.mixBlendMode !== "normal" || (s.maskImage && s.maskImage !== "none")) return null;
      if (s.backgroundImage !== "none") return null;
      const c = rgba(s.backgroundColor);
      if (!c) return null;
      if (c[3] >= .999) break;
      if (["absolute", "fixed", "sticky"].includes(s.position) && e !== document.documentElement) return null;
    }
    const walk = (i, under) => {  // chain[i] painted on `under`; opacity blends a whole box
      const [, s] = chain[i], bg = over(rgba(s.backgroundColor) || [0, 0, 0, 0], under);
      const [t, b] = i ? walk(i - 1, bg) : [over(fg, bg), bg];
      const o = Number(s.opacity);
      return [mix(t, under, o), mix(b, under, o)];
    };
    const canvas = getComputedStyle(document.documentElement).colorScheme.includes("dark") && matchMedia("(prefers-color-scheme: dark)").matches ? [18, 18, 18] : [255, 255, 255];
    return walk(chain.length - 1, canvas);
  }

  function texts() {  // [element, text node, its rectangle]: the words a reader sees
    const list = [], w = document.createTreeWalker(root(), NodeFilter.SHOW_TEXT), range = document.createRange();
    for (let n = w.nextNode(); n; n = w.nextNode()) {
      const el = n.parentElement;
      if (!n.data.trim() || !el || /^(script|style|noscript|option|title|template)$/.test(el.localName) || !seen(el)) continue;
      range.selectNodeContents(n);
      const r = range.getBoundingClientRect();
      if (!hiddenBox(el, r) && !hiddenBox(el, el.getBoundingClientRect())) list.push([el, n, r]);
    }
    return list;
  }

  function contrast(g) {
    const check = (el, colour, text, size) => {
      if (off(el) || (el.closest("label") && el.closest("label").querySelector(":disabled"))) return;  // WCAG 1.4.3 leaves these out
      const p = painted(el, colour);
      if (!p) return;
      const v = ratio(p[0], p[1]);
      if (v < 4.495) g.add("contrast", el, `${v.toFixed(2)}:1, ${hex(p[0])} on ${hex(p[1])}, ${size}`, v, clip(text, 60));
    };
    for (const [el, n, r] of texts()) {
      const s = getComputedStyle(el), svg = el.closest("svg");
      if (svg) {  // a shape under the words could be their background
        const hit = [...svg.querySelectorAll("path,rect,circle,ellipse,polygon,line,polyline,image,use")].some(x => { const b = x.getBoundingClientRect(); return b.left < r.right && b.right > r.left && b.top < r.bottom && b.bottom > r.top; });
        if (hit) continue;
      }
      check(el, svg ? s.fill : s.color, n.data, s.fontSize);
    }
    for (const el of root().querySelectorAll("input[placeholder],textarea[placeholder]")) {
      if (seen(el) && !el.value) { const s = getComputedStyle(el, "::placeholder"); check(el, s.color, el.placeholder, s.fontSize); }
    }
  }

  function targets(g) {
    for (const el of root().querySelectorAll(CONTROL)) {
      if (!seen(el) || off(el)) continue;
      let r = el.getBoundingClientRect();
      if (hiddenBox(el, r)) continue;
      const s = getComputedStyle(el);
      // a link inside a sentence is as tall as its line (WCAG 2.5.8's exception)
      if (s.display === "inline" && el.localName === "a") {
        const rest = (el.parentElement.textContent || "").replace(el.textContent, "").trim();
        if (rest) continue;
      }
      let box = { l: r.left, t: r.top, r: r.right, b: r.bottom };
      const join = q => { box = { l: Math.min(box.l, q.l), t: Math.min(box.t, q.t), r: Math.max(box.r, q.r), b: Math.max(box.b, q.b) }; };
      for (const lab of el.labels || []) { const q = lab.getBoundingClientRect(); if (seen(lab) && lab.contains(el)) join({ l: q.left, t: q.top, r: q.right, b: q.bottom }); }
      for (const p of ["::before", "::after"]) {  // a larger, invisible target drawn around a small mark
        const q = getComputedStyle(el, p);
        if (q.content === "none" || q.position !== "absolute" || s.position === "static" || q.pointerEvents === "none") continue;
        const [t, l, w, ht] = [q.top, q.left, q.width, q.height].map(parseFloat);
        if ([t, l, w, ht].every(Number.isFinite)) join({ l: r.left + l, t: r.top + t, r: r.left + l + w, b: r.top + t + ht });
      }
      const w = box.r - box.l, ht = box.b - box.t;
      if (Math.min(w, ht) < 43.5) g.add("touch", el, `${Math.round(w)}x${Math.round(ht)} px`, Math.min(w, ht));
    }
  }

  // iOS zooms the page in when a field under 16 px takes the focus, and leaves it zoomed.
  function fields(g) {
    const text = 'input:not([type="hidden"],[type="checkbox"],[type="radio"],[type="range"],[type="button"],[type="submit"],[type="file"],[type="color"]),select,textarea';
    for (const el of root().querySelectorAll(text)) {
      if (!seen(el) || off(el) || hiddenBox(el, el.getBoundingClientRect())) continue;
      const px = parseFloat(getComputedStyle(el).fontSize);
      if (px < 16) g.add("field", el, `${px} px`, px);
    }
  }

  // What lies under the notch or the home bar. What scrolls up and down can be moved clear of the
  // bar, so only what is fixed must stay above it; nothing may stand under the sides.
  function insets(g, { top, right, bottom, left }) {
    const w = innerWidth, ht = innerHeight;
    for (const el of root().querySelectorAll(CONTROL + ",h1,h2,h3,p,output,.toast")) {
      const r = el.getBoundingClientRect();
      if (!seen(el) || hiddenBox(el, r)) continue;
      let fixed = false, up = false, side = false;
      for (let p = el; p && p !== document.body; p = p.parentElement) {
        const s = getComputedStyle(p);
        if (p !== el && /auto|scroll/.test(s.overflowY)) up = true;
        if (p !== el && /auto|scroll|hidden|clip/.test(s.overflowX) && p.scrollWidth > p.clientWidth + 1) side = true;
        if (s.position === "fixed") { fixed = true; break; }
      }
      const by = [side ? 0 : left - r.left, side ? 0 : r.right - (w - right), fixed && !up ? top - r.top : 0, fixed && !up ? r.bottom - (ht - bottom) : 0];
      const worst = Math.max(...by);
      if (worst > 1) g.add("inset", el, `${Math.round(worst)} px of it lie under the ${["left edge", "right edge", "notch", "home bar"][by.indexOf(worst)]}`, -worst);
    }
  }

  function cut(g) {
    const done = new Set();
    for (const [el, n, r] of texts()) {
      const line = getComputedStyle(el).lineHeight, lh = parseFloat(line) || parseFloat(getComputedStyle(el).fontSize) * 1.3;
      for (let e = el; e && e !== document.body; e = e.parentElement) {
        const s = getComputedStyle(e);
        if (s.display === "inline" || s.display === "contents") continue;
        const x = clips(s.overflowX), y = clips(s.overflowY);
        if (!x && !y) { if (s.overflowX !== "visible" || s.overflowY !== "visible") break; continue; }  // a scroller: nothing is lost
        const b = e.getBoundingClientRect();
        const wide = x ? Math.max(r.right - b.right, b.left - r.left, e === el || el.parentElement === e ? e.scrollWidth - e.clientWidth : 0) : 0;
        const tall = y ? r.bottom - b.bottom : 0;
        if (wide > 2 || tall > lh * .5) {
          if (!done.has(e) && !el.closest("[title]") && !e.closest("[title]")) {
            done.add(e);
            g.add("cut", e, wide > 2 ? `${Math.round(wide)} px of the text is hidden, no title` : `${Math.round(tall)} px below the box is hidden, no title`, -Math.max(wide, tall), clip(n.data, 60));
          }
        }
        break;
      }
    }
  }

  function sideways(g, width) {
    const d = document.documentElement, dlg = root() === document.body ? null : root();
    const extra = Math.max(d.scrollWidth, document.body.scrollWidth) - width;
    if (extra > 1) {
      const wide = [...document.body.querySelectorAll("*")].filter(el => {
        if (!seen(el) || el.getBoundingClientRect().right + scrollX <= width + 1) return false;
        for (let p = el; p && p !== document.body; p = p.parentElement) {
          const s = getComputedStyle(p);  // a fixed bar only follows the width the page already has
          if (s.position === "fixed" || (p !== el && s.overflowX !== "visible")) return false;
        }
        return true;
      });
      const right = el => el.getBoundingClientRect().right;  // the one that reaches furthest, the innermost of equals
      const leaf = wide.sort((a, b) => right(b) - right(a) || (a.contains(b) ? 1 : -1))[0] || document.body;
      g.add("sideways", leaf, `the page is ${extra} px wider than ${width} px`, -extra);
    }
    if (dlg && dlg.scrollWidth - dlg.clientWidth > 1 && !clips(getComputedStyle(dlg).overflowX)) g.add("sideways", dlg, `the dialog scrolls ${dlg.scrollWidth - dlg.clientWidth} px sideways`, dlg.clientWidth - dlg.scrollWidth, "");
  }

  // Words drawn over other words. Boxes that float on purpose (labels in the 3D view) are left out.
  function overlap(g) {
    const list = [];
    for (const [el, n] of texts()) {
      let box = { l: -1e9, t: -1e9, r: 1e9, b: 1e9 }, floats = false;
      for (let e = el; e && e !== root(); e = e.parentElement) {  // what the boxes around it let through
        const s = getComputedStyle(e);
        if (["absolute", "fixed", "sticky"].includes(s.position) || s.transform !== "none") { floats = true; break; }
        if (s.overflowX === "visible" && s.overflowY === "visible") continue;
        const q = e.getBoundingClientRect();
        box = { l: Math.max(box.l, q.left), t: Math.max(box.t, q.top), r: Math.min(box.r, q.right), b: Math.min(box.b, q.bottom) };
      }
      if (floats) continue;
      const range = document.createRange();
      range.selectNodeContents(n);
      for (const q of range.getClientRects()) {
        // a line's box is taller than its letters: only the middle of it counts
        const trim = q.height * .25, c = { l: Math.max(q.left, box.l), r: Math.min(q.right, box.r), t: Math.max(q.top + trim, box.t), b: Math.min(q.bottom - trim, box.b) };
        if (c.r - c.l > 3 && c.b - c.t > 3) list.push({ el, n, ...c });
      }
    }
    list.sort((a, b) => a.t - b.t);
    for (let i = 0; i < list.length; i++) {
      for (let j = i + 1; j < list.length && list[j].t < list[i].b; j++) {
        const a = list[i], b = list[j];
        if (a.n === b.n) continue;
        const x = Math.min(a.r, b.r) - Math.max(a.l, b.l), y = Math.min(a.b, b.b) - Math.max(a.t, b.t);
        if (x > 3 && y > 3) g.add("overlap", a.el, `${Math.round(x)} px of it lie on "${clip(b.n.data, 30)}" (${name(b.el)})`, -x, clip(a.n.data, 60));
      }
    }
  }

  // The title of a section looks the same in every view (.sec-title in app.css). A dialog's own title and a
  // label or a headline that is an <h2> only for its rank (.label, .headline) are something else.
  function titles(g) {
    if (root() !== document.body) return;
    for (const el of document.querySelectorAll("main h2, .editor h2")) {
      if (!seen(el) || el.matches(".sr, .label, .headline") || hiddenBox(el, el.getBoundingClientRect())) continue;
      const s = getComputedStyle(el), got = `${s.fontSize}/${s.fontWeight}, tracking ${s.letterSpacing}`;
      if (got !== "16px/600, tracking -0.16px") g.add("title", el, `${got}, not 16px/600, tracking -0.16px`, 0);
    }
  }
  // {word: form} of the state marks on the page: "solid <colour>", "tint" or "border". One state has one form
  // in every view; dashboard_shots.py compares the pages. A tint takes the ground's colour, so only its kind counts.
  function marks() {
    const by = {};
    for (const el of root().querySelectorAll(".st-mark, .ver, .vbadge, .vchip")) {
      if (!seen(el)) continue;
      const s = getComputedStyle(el), bg = rgba(s.backgroundColor), edge = rgba(s.borderTopColor);
      const same = bg && edge && (s.borderTopWidth === "0px" || hex(bg) === hex(edge));
      (by[clip(el.textContent, 40)] ||= {})[!bg || bg[3] < .1 ? "border" : same ? `solid ${hex(bg)}` : "tint"] = name(el);
    }
    return by;
  }

  function ids(g) {
    const by = new Map();
    for (const el of document.querySelectorAll("[id]")) by.set(el.id, [...(by.get(el.id) || []), el]);
    for (const [id, els] of by) if (els.length > 1) g.add("duplicate-id", els[1], `id "${id}" is on ${els.length} elements`, -els.length);
  }

  // Focus each kind of control as the keyboard would (the driver pressed Tab first, so
  // :focus-visible applies) and compare what is drawn before and after.
  async function focus(g) {
    const frame = () => new Promise(r => requestAnimationFrame(() => r()));
    const PROPS = ["outlineStyle", "outlineWidth", "outlineColor", "boxShadow", "borderTopColor", "borderBottomColor", "borderTopWidth", "borderBottomWidth", "backgroundColor", "color", "textDecorationLine", "transform", "opacity"];
    const look = el => {
      const v = [];
      for (let e = el, i = 0; e && i < 4; e = e.parentElement, i++) {
        const s = getComputedStyle(e), r = e.getBoundingClientRect();
        const ring = s.outlineStyle !== "none" && parseFloat(s.outlineWidth) > 0 && (rgba(s.outlineColor) || [0, 0, 0, 1])[3] > .05;
        // the ring counts only where no box around it cuts it off
        let sides = ring ? 4 : 0;
        if (ring) {
          const o = parseFloat(s.outlineOffset) + parseFloat(s.outlineWidth);
          for (let p = e.parentElement; p && p !== document.body; p = p.parentElement) {
            const q = getComputedStyle(p);
            if (q.overflowX === "visible" && q.overflowY === "visible") continue;
            const b = p.getBoundingClientRect();
            sides = Math.min(sides, [r.left - o >= b.left - 1, r.right + o <= b.right + 1, r.top - o >= b.top - 1, r.bottom + o <= b.bottom + 1].filter(Boolean).length);
          }
        }
        const a = getComputedStyle(e, "::after");  // a ring laid over a picture
        v.push((sides ? "ring" + PROPS.slice(0, 3).map(k => s[k]).join("|") : "") + (a.content === "none" ? "" : a.borderTopWidth + a.borderTopColor) + PROPS.slice(3).map(k => s[k]).join("|"));
      }
      return v.join("\n");
    };
    // The look once it stands still. Two frames: with reduced motion every change is a 0.01 ms transition, and the
    // first still shows the old look.
    const steady = async el => {
      let was = null, now = look(el);
      for (let i = 0; i < 30 && now !== was; i++) { was = now; await frame(); await frame(); now = look(el); }
      return now;
    };
    const FOCUS_MS = 1000, kinds = new Set(), had = document.activeElement;
    for (const el of root().querySelectorAll(CONTROL + ',[tabindex="0"]')) {
      if (el.tabIndex < 0 || off(el) || !seen(el) || kinds.has(name(el).replace(/#\S+$/, "") + own(el))) continue;
      kinds.add(name(el).replace(/#\S+$/, "") + own(el));
      // Asked twice before it counts: on a busy machine the look after blur() may still be the focused one, and
      // then focus() changes nothing.
      for (let left = 2, wait = 0; left > 0; left--, wait = 300) {
        if (document.activeElement && document.activeElement !== document.body) document.activeElement.blur();
        if (wait) await new Promise(r => setTimeout(r, wait));
        const before = await steady(el);
        el.focus();
        if (document.activeElement !== el) break;
        // a busy page may show the ring some frames late; one that is not there after FOCUS_MS never comes
        const t0 = performance.now();
        do { await frame(); await frame(); } while (look(el) === before && performance.now() - t0 < FOCUS_MS);
        if (!el.isConnected || !el.matches(":focus-visible") || look(el) !== before) break;
        if (left === 1) g.add("focus", el, "nothing changes when the keyboard reaches it", 0);
      }
    }
    if (document.activeElement) document.activeElement.blur();
    if (had && had !== document.body) had.focus({ preventScroll: true });
    scrollTo(0, 0);
  }

  // Where each element is, by its place in the tree: two of these tell whether a refresh with the
  // same data moved anything up or down.
  function places() {
    const map = new Map();
    const walk = (el, key) => {
      if (!seen(el)) return;
      const r = el.getBoundingClientRect();
      map.set(key, [Math.round(r.top + scrollY), Math.round(r.height), el]);
      let i = 0;
      for (const c of el.children) walk(c, `${key}/${c.localName}${i++}`);
    };
    walk(root(), "");
    return map;
  }
  function moved(g, a, b) {
    const by = new Map();
    for (const [k, [top, height]] of a) {
      const now = b.get(k), d = now ? Math.max(Math.abs(now[0] - top), Math.abs(now[1] - height)) : 0;
      if (d > 2) by.set(k, { now, top, height, by: d });
    }
    let worst = null;  // the highest on the page of the innermost: a box that only holds it is not named
    for (const [k, m] of by) if (![...by.keys()].some(o => o.startsWith(k + "/")) && (!worst || m.now[0] < worst.now[0])) worst = m;
    const n = by.size;
    if (worst) g.add("shift", worst.now[2], `top ${worst.top} -> ${worst.now[0]} px, height ${worst.height} -> ${worst.now[1]} px after a refresh with the same data; ${n} elements moved`, -worst.by);
  }

  // Live regions the refresh writes to, though nothing happened: a screen reader speaks every one of them.
  const LIVE = '[aria-live]:not([aria-live="off"]),[role="status"],[role="alert"],[role="log"]';
  function listen() {
    window.__spoken = [];
    const say = el => { if (el && seen(el) && el.textContent.trim()) window.__spoken.push(el); };
    window.__ears = new MutationObserver(list => { for (const m of list) {
      const at = m.target.nodeType === 1 ? m.target : m.target.parentElement;
      say(at && at.closest(LIVE));
      for (const n of m.addedNodes) if (n.nodeType === 1) { say(n.matches(LIVE) ? n : null); n.querySelectorAll(LIVE).forEach(say); }
    } });
    window.__ears.observe(document.body, { subtree: true, childList: true, characterData: true });
  }
  function spoken(g) {
    window.__ears.disconnect();
    for (const el of new Set(window.__spoken)) if (el.isConnected) g.add("spoken", el, "a live region is written again by a refresh with the same data", 0);
  }
  // Where the keyboard is, and whether something that stands still over the page hides it.
  function stop() {
    const el = document.activeElement, g = group();
    if (!el || el === document.body) return { end: true, findings: [] };
    const r = el.getBoundingClientRect(), x = Math.min(innerWidth - 1, Math.max(0, r.x + r.width / 2));
    if (r.width < 2 || r.height > innerHeight / 2) return { findings: [] };
    for (const y of [r.y + r.height / 2, r.y + 3, r.bottom - 3]) {
      if (y < 0 || y > innerHeight) { g.add("covered", el, `${Math.round(r.y)} to ${Math.round(r.bottom)} px, outside the window of ${innerHeight} px`, 0); break; }
      let over = document.elementFromPoint(x, y);
      if (!over || el.contains(over)) continue;
      while (over && !/fixed|sticky/.test(getComputedStyle(over).position)) over = over.parentElement;
      if (over && !over.contains(el)) { g.add("covered", el, `under ${name(over)}, at ${Math.round(r.y)} px`, 0); break; }
    }
    return { findings: g.all() };
  }

  window.__t = {
    listen, stop,
    spoken: () => { const g = group(); spoken(g); return g.all(); },
    tick: () => { for (const f of [...window.__ticks]) f(); },
    describe: el => ({ element: name(el), text: words(el) }),
    fixed: (width, phone) => { const g = group(); sideways(g, width); ids(g); contrast(g); cut(g); overlap(g); titles(g); if (phone) { targets(g); fields(g); } return g.all(); },
    marks,
    touch: () => { const g = group(); targets(g); fields(g); return g.all(); },
    insets: box => { const g = group(); insets(g, box); return g.all(); },
    focus: async () => { const g = group(); await focus(g); return g.all(); },
    mark: () => { window.__places = places(); },
    refresh: () => { const all = [...window.__slow]; for (const f of all) f(); return all.length; },
    shift: () => { const g = group(); moved(g, window.__places, places()); return g.all(); },
    // pictures below the fold load only when they are near it: load them for the full page
    eager: () => Promise.all([...document.querySelectorAll('img[loading="lazy"]')].filter(i => i.checkVisibility())
      .map(i => { i.loading = "eager"; return i.decode().catch(() => null); })),
    where: () => `${location.hash || "no hash"}, view ${document.body.dataset.tab}, open: ${[...document.querySelectorAll("dialog[open]")].map(d => d.id).join(" ") || "nothing"}, y ${Math.round(scrollY)}, focus ${name(document.activeElement)}`,
    // What the page itself still waits for, in words, or "": a source that has not answered its newest round (the
    // first load, or the refresh a check started), an answer not drawn yet, a part that says it is loading.
    // `late`: the sources a scenario holds back. A page of the tests' own has no sources.
    waits: late => {
      if (typeof ENDPOINTS === "undefined") return "";
      const asked = ENDPOINTS.filter(k => !late.includes(k) && (!loadRound || LOADED[k] !== loadRound));
      if (asked.length) return "answers of " + asked.join(", ");
      if (drawTimer) return "a drawing";
      if (typeof V3D_READING !== "undefined" && V3D_READING) return "the 3D view's files";  // or its new try of them
      if (typeof PART_WORK !== "undefined" && PART_WORK.asked.size) return "a picture that is being cut";  // its plate is empty until then
      const part = [...document.querySelectorAll("[data-wait],.skel")].find(el => seen(el) && !late.includes(el.dataset.wait));
      return part && !late.length ? "the part " + name(part) : "";
    },
    // What the page says of its server before a check, in words, or "": it is lost, or it came back a moment ago.
    // Only for the start of the refresh check: said during that refresh, it is a finding.
    offline: () => {
      if (typeof BAND === "undefined") return "";
      return serverLost() || BAND.key.startsWith("lost") ? "the server, which is lost" : BAND.key === "back" ? "the word that the server is back" : "";
    },
    drawn: () => document.fonts.status === "loaded" && [...document.images].every(i => i.complete || i.loading === "lazy"),
  };
}

// ---- the browser -----------------------------------------------------------------------------------
async function connect() {
  let port = null;
  while (!port) {
    await sleep(30);
    const f = join(profile, "DevToolsActivePort");
    if (existsSync(f)) port = readFileSync(f, "utf8").split("\n")[0] || null;
  }
  if (typeof WebSocket === "undefined") throw new Error(`node ${process.version} has no global WebSocket (needs 22 or later)`);
  const ws = new WebSocket((await (await fetch(`http://127.0.0.1:${port}/json/version`)).json()).webSocketDebuggerUrl);
  await new Promise((ok, bad) => { ws.onopen = ok; ws.onerror = bad; });
  const pending = new Map(), listeners = new Map();
  let id = 0;
  ws.onmessage = e => {
    const m = JSON.parse(e.data);
    if (m.id) { const p = pending.get(m.id); pending.delete(m.id); if (m.error) p.bad(new Error(`${p.method}: ${m.error.message}`)); else p.ok(m.result); }
    else if (listeners.has(m.sessionId)) listeners.get(m.sessionId)(m.method, m.params);
  };
  const send = (method, params = {}, sessionId = undefined) => new Promise((ok, bad) => {
    pending.set(++id, { ok, bad, method });
    ws.send(JSON.stringify({ id, method, params, sessionId }));
  });
  return { send, listeners };
}

const ROLES = new Set(["button", "link", "textbox", "searchbox", "combobox", "listbox", "checkbox", "radio", "switch", "slider", "spinbutton", "tab", "menuitem", "option", "DisclosureTriangle"]);

async function visit(browser, job) {
  const t0 = Date.now(), page = { key: job.key, findings: [], shots: {} };
  const { browserContextId } = await browser.send("Target.createBrowserContext");
  const { targetId } = await browser.send("Target.createTarget", { url: "about:blank", browserContextId });
  const { sessionId } = await browser.send("Target.attachToTarget", { targetId, flatten: true });
  const send = (m, p) => browser.send(m, p, sessionId);
  const evaluate = async expression => {
    const r = await send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
    if (r.exceptionDetails) throw new Error((r.exceptionDetails.exception || {}).description || r.exceptionDetails.text);
    return r.result.value;
  };
  const found = (check, element, detail, text = "") => {
    const same = page.findings.find(f => f.check === check && f.element === element && f.detail === detail);
    if (same) same.count++; else page.findings.push({ check, element, text, detail, value: 0, count: 1 });
  };
  const rules = { ...plan.scenarios[job.scenario] }, flying = new Set(), urls = new Map(), planned = new Set();
  const again = () => {  // the same names, sizes and seconds
    rules.bodies = rules.then.bodies;
    for (const [to, from] of Object.entries(rules.then.files)) {
      const s = Math.floor(statSync(to).mtimeMs / 1000);
      copyFileSync(from, to + ".part");
      utimesSync(to + ".part", s, s);
      renameSync(to + ".part", to);
    }
  };
  const answered = new Set();  // an address asked again is the page's own poll, not a page still loading
  let busy = Date.now();
  const first = { ...rules.first };
  const late = rules.late || {}, LATE_LOOK_MS = 4600;  // app.js says after 4 s that a source takes long
  const path = u => { const x = new URL(u); return x.pathname + x.search; };
  browser.listeners.set(sessionId, (method, p) => {
    if (method === "Fetch.requestPaused") {
      const at = path(p.request.url), answer = rules.bodies[at.split("?")[0]];
      const status = (rules.fail || []).some(f => at.includes(f)) ? 500 : answer ? answer.status : null;
      if (status == null) { send("Fetch.continueRequest", { requestId: p.requestId }).catch(() => {}); return; }
      if (status >= 400) planned.add(at);  // asked for by the scenario, or the page's own probe
      const wait = late[at] || first[at] || 0;
      delete first[at];
      const body = status === 500 ? "Internal Server Error" : JSON.stringify(answer.body);
      setTimeout(() => send("Fetch.fulfillRequest", { requestId: p.requestId, responseCode: status, body: Buffer.from(body).toString("base64"),
        responseHeaders: [{ name: "content-type", value: status === 500 ? "text/plain" : "application/json" }] }).catch(() => {}), wait);
    } else if (method === "Network.requestWillBeSent") {
      urls.set(p.requestId, p.request.url);
      if (p.type !== "Media" && /^https?:/.test(p.request.url) && !answered.has(path(p.request.url)) && !late[path(p.request.url)]) { flying.add(p.requestId); busy = Date.now(); }
      if (/^https?:/.test(p.request.url) && !p.request.url.startsWith(plan.base + "/")) found("request", p.request.url, "a request to another host");
    } else if (method === "Network.responseReceived") {
      const at = path(p.response.url);
      if (p.response.status >= 400 && !planned.has(at)) found("request", at, `HTTP ${p.response.status}`);
    } else if (method === "Network.loadingFinished" || method === "Network.loadingFailed") {
      if (flying.delete(p.requestId)) busy = Date.now();
      if (method === "Network.loadingFinished" && urls.has(p.requestId) && /^https?:/.test(urls.get(p.requestId))) answered.add(path(urls.get(p.requestId)));
      if (method === "Network.loadingFailed" && !p.canceled && p.errorText !== "net::ERR_ABORTED") found("request", path(urls.get(p.requestId) || plan.base), p.errorText);
    } else if (method === "Runtime.exceptionThrown") {
      const d = p.exceptionDetails, where = `${(d.url || "").replace(plan.base, "")}:${d.lineNumber + 1}`;
      found("console", where, ((d.exception || {}).description || d.text).split("\n")[0]);
    } else if (method === "Runtime.consoleAPICalled" && (p.type === "error" || p.type === "assert")) {
      const f = ((p.stackTrace || {}).callFrames || [])[0];
      found("console", f ? `${f.url.replace(plan.base, "")}:${f.lineNumber + 1}` : "console", p.args.map(a => a.value ?? a.description ?? "").join(" ").split("\n")[0]);
    } else if (method === "Log.entryAdded" && p.entry.level === "error" && p.entry.source !== "network") {
      found("console", (p.entry.url || "console").replace(plan.base, ""), p.entry.text);
    }
  });
  const frames = () => evaluate("new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => r())))");
  const VK = { Tab: 9, Enter: 13, Escape: 27, " ": 32, PageUp: 33, PageDown: 34, End: 35, Home: 36, ArrowLeft: 37, ArrowUp: 38, ArrowRight: 39, ArrowDown: 40, "/": 191, "?": 191 };
  // As a keyboard sends it: the browser's own answer (scroll, click, focus) included.
  const press = async (key, n = 1) => {
    const one = key.length === 1, text = one ? key : key === "Enter" ? "\r" : undefined, vk = VK[key] || key.toUpperCase().charCodeAt(0);
    const code = /^[a-z]$/i.test(key) ? "Key" + key.toUpperCase() : { " ": "Space", "/": "Slash", "?": "Slash" }[key] || key;
    for (let i = 0; i < n; i++) {
      await send("Input.dispatchKeyEvent", { type: text ? "keyDown" : "rawKeyDown", key, code, text, unmodifiedText: text, windowsVirtualKeyCode: vk });
      await send("Input.dispatchKeyEvent", { type: "keyUp", key, code, windowsVirtualKeyCode: vk });
    }
  };
  // As a mouse does it: whatever lies over the element gets the click instead.
  const click = async selector => {
    const [x, y] = await evaluate(`(() => { const e = document.querySelector(${JSON.stringify(selector)}); e.scrollIntoView({ block: "center" });
      const r = e.getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; })()`);
    for (const type of ["mousePressed", "mouseReleased"]) await send("Input.dispatchMouseEvent", { type, x, y, button: "left", clickCount: 1 });
  };
  // One movement of the mouse; the page is not scrolled for it.
  const mouse = { x: 0, y: 0, down: false, clicked: false };
  const TYPES = { move: "mouseMoved", down: "mousePressed", up: "mouseReleased" };
  const point = async (what, fx, fy, selector) => {
    [mouse.x, mouse.y] = await evaluate(`(() => { const r = document.querySelector(${JSON.stringify(selector)}).getBoundingClientRect();
      return [r.x + r.width * ${Number(fx)}, r.y + r.height * ${Number(fy)}]; })()`);
    if (what !== "move") mouse.down = what === "down";
    if (what === "down") mouse.clicked = true;
    await send("Input.dispatchMouseEvent", { type: TYPES[what], x: mouse.x, y: mouse.y, button: mouse.down || what === "up" ? "left" : "none",
      buttons: mouse.down ? 1 : 0, clickCount: what === "move" ? 0 : 1 });
  };
  let opened = !job.open;  // what job.wait names is there only once it is open
  const settle = async (what, connected = false) => {
    const held = JSON.stringify(Object.keys(late).map(u => u.split("/").pop()));
    const waited = new Set([""]);
    let waits = "", step = Date.now();
    const still = async () => !flying.size && Date.now() - busy >= QUIET_MS && await evaluate("document.readyState === 'complete' && __t.drawn()")
      && !(waits = await evaluate(`__t.waits(${held})${connected ? " || __t.offline()" : ""}`))
      && (!job.wait || !opened || await evaluate(`/^(ready|error|refused)$/.test((document.getElementById(${JSON.stringify(job.wait)}) || {dataset:{}}).dataset.state || "")`));
    for (;;) {
      // looked at again two frames later: what has just been drawn may ask for a typeface or a picture
      if (await still()) { await frames(); if (await still()) break; }
      if (!waited.has(waits)) { waited.add(waits); step = Date.now(); }
      if (Date.now() - Math.max(step, busy) > SETTLE_MS) { found("unsettled", what, `still loading, and nothing came for ${SETTLE_MS / 1000} s: ${[...flying].map(i => path(urls.get(i))).join(", ") || waits || "the view"}`); break; }
      await sleep(40);
    }
  };
  const shoot = async (kind, params) => {
    const name = `${job.key}${kind}.png`;
    writeFileSync(join(plan.out, name), Buffer.from((await send("Page.captureScreenshot", { format: "png", optimizeForSpeed: true, ...params })).data, "base64"));
    page.shots[kind ? "full" : "first"] = name;
  };
  const film = async name => {
    await frames();
    const file = `${job.key}-${name}.png`;
    writeFileSync(join(plan.out, file), Buffer.from((await send("Page.captureScreenshot", { format: "png", optimizeForSpeed: true })).data, "base64"));
    (page.film ||= []).push({ name, file, ...mouse });
    mouse.clicked = false;
  };
  try {
    await Promise.all([send("Page.enable"), send("Runtime.enable"), send("Log.enable"), send("Network.enable"), send("DOM.enable"),
      send("Fetch.enable", { patterns: [{ urlPattern: "*/api/*" }, { urlPattern: "*/files/*" }] }),
      send("Emulation.setDeviceMetricsOverride", { width: job.width, height: job.height, deviceScaleFactor: job.scale, mobile: job.phone }),
      send("Emulation.setTouchEmulationEnabled", { enabled: job.phone, maxTouchPoints: job.phone ? 5 : 1 }),
      send("Emulation.setFocusEmulationEnabled", { enabled: true }),
      send("Emulation.setEmulatedMedia", { features: [{ name: "prefers-color-scheme", value: job.dark ? "dark" : "light" }, { name: "prefers-reduced-motion", value: "reduce" }] }),
      send("Page.addScriptToEvaluateOnNewDocument", { source: `(${hookTimers})();(${install})();` })]);
    if (job.downloads) {  // these events belong to the browser, not to a page
      browser.listeners.set(undefined, (method, p) => {
        if (method === "Browser.downloadProgress" && p.state === "completed") evaluate("window.__saved = (window.__saved || 0) + 1").catch(() => {});
      });
      await browser.send("Browser.setDownloadBehavior", { behavior: "allow", browserContextId, downloadPath: job.downloads, eventsEnabled: true });
    }
    if (job.insets) await send("Emulation.setSafeAreaInsetsOverride", { insets: job.insets });
    if (SLOWER > 1) await send("Emulation.setCPUThrottlingRate", { rate: SLOWER });
    await send("Page.navigate", { url: plan.base + "/" + job.hash });
    await settle("load");
    if (rules.late) { await sleep(Math.max(0, LATE_LOOK_MS - (Date.now() - t0))); await frames(); }
    page.loaded_ms = Date.now() - t0;
    if (job.open) {
      await evaluate(`(async () => { ${job.open} })()`);
      opened = true;
      busy = Date.now();
      await settle("open");
      if (!await evaluate("!!document.querySelector('dialog[open],details[open]')")) throw new Error(`nothing opened: ${job.open}`);
    }
    if (job.probe) {
      page.findings.push(...await evaluate(job.probe));
      return page;
    }
    if (job.stops) {
      if (job.before) await evaluate(`(() => { ${job.before} })()`);
      await evaluate("document.getElementById('view-title').focus()");
      for (page.stops = 0; page.stops < job.stops; page.stops++) {
        await press("Tab");
        const at = await evaluate("__t.stop()");
        if (at.end) break;
        for (const f of at.findings) if (!page.findings.some(g => g.element === f.element && g.check === f.check)) page.findings.push(f);
      }
      return page;
    }
    if (job.steps) {
      for (const [what, act, want] of job.steps) {
        const key = /^key:(.+?)(?:\*(\d+))?$/.exec(act), move = /^mouse:(move|down|up) (\S+) (\S+) (.+)$/.exec(act), shot = /^shoot:([\w-]+)$/.exec(act);
        if (shot) { /* below, once it is true */ } else if (move) await point(...move.slice(1)); else if (key) await press(key[1], Number(key[2] || 1)); else if (act.startsWith("click:")) await click(act.slice(6)); else if (act === "serve") rules.fail = []; else if (act === "again") again(); else await evaluate(`(() => { ${act} })()`);
        const until = Date.now() + STEP_MS;
        let ok = false;
        // steady for two looks, 60 ms apart: an entry that is still on its way must not pass
        for (let seen = 0; !ok && Date.now() < until; await sleep(60)) { seen = await evaluate(`!!(${want})`).catch(() => false) ? seen + 1 : 0; ok = seen > 1; }
        if (!ok) { found("step", what, `not so after ${STEP_MS / 1000} s: ${want}`, await evaluate("__t.where() + (HIST.moving ? ', a step of the history is on its way' : '')")); break; }
        if (shot) await film(shot[1]);
      }
      page.steps = job.steps.length;
      return page;
    }
    if (plan.out) await shoot("", {});
    if (!job.wait && !job.open) {  // a dialog fills the screen: it has no longer page
      await evaluate("__t.eager()");  // answers once they are decoded
      if (plan.out) {
        const { cssContentSize: size } = await send("Page.getLayoutMetrics");
        page.height = Math.round(size.height);
        const height = Math.min(size.height, MAX_FULL_PX);
        if (size.height > MAX_FULL_PX) page.full_cut_at = MAX_FULL_PX;
        if (height > job.height) {  // a window as tall as the page: a bar at the bottom stays there
          const metrics = { width: job.width, height: Math.ceil(height), deviceScaleFactor: 1, mobile: job.phone };
          await send("Emulation.setDeviceMetricsOverride", metrics);
          await settle("whole page");
          await shoot("-full", {});
          await send("Emulation.setDeviceMetricsOverride", { ...metrics, height: job.height, deviceScaleFactor: job.scale });
          await frames();
        }
      }
    }
    page.findings.push(...await evaluate(`__t.fixed(${job.width}, ${job.phone})`));
    page.marks = await evaluate("__t.marks()");
    // names as a screen reader gets them: the browser's own accessibility tree
    const { nodes } = await send("Accessibility.getFullAXTree");
    for (const n of nodes) {
      if (n.ignored || !n.role || !ROLES.has(n.role.value) || (n.name && n.name.value.trim()) || !n.backendDOMNodeId) continue;
      const { object } = await send("DOM.resolveNode", { backendNodeId: n.backendDOMNodeId });
      const r = await send("Runtime.callFunctionOn", { objectId: object.objectId, functionDeclaration: "function () { return this.isConnected && !(this.getRootNode() instanceof ShadowRoot) ? __t.describe(this) : null; }", returnByValue: true });
      if (r.result.value) found("nameless", r.result.value.element, `role ${n.role.value}, no accessible name`);
    }
    // A page whose first requests passed its own limit has rightly said that the server is lost. It asks again by
    // itself; the check's refresh would bring the server back, and the page's word of that is not the refresh's.
    await settle("connection", true);
    // what the first load has to say comes after a pause: it is not the refresh's
    for (let i = 0; i < 40 && await evaluate("typeof SAID !== 'undefined' && !!SAID.timer"); i++) await sleep(50);
    await evaluate("__t.mark(); __t.listen()");
    page.timers = await evaluate("__t.refresh()");
    busy = Date.now();
    await settle("refresh");
    await evaluate("__t.tick()");  // and what is written every second
    page.findings.push(...await evaluate("__t.spoken()"));
    page.findings.push(...await evaluate("__t.shift()"));
    if (job.focus) {
      for (const type of ["keyDown", "keyUp"]) await send("Input.dispatchKeyEvent", { type, key: "Tab", code: "Tab", windowsVirtualKeyCode: 9 });
      page.findings.push(...await evaluate("__t.focus()"));
    }
  } catch (e) {
    if (!ended) page.broken = String((e && e.stack) || e);
  } finally {
    page.ms = Date.now() - t0;
    browser.listeners.delete(sessionId);
    await browser.send("Target.disposeBrowserContext", { browserContextId }).catch(() => {});
  }
  return page;
}

try {
  const browser = await connect();
  clearTimeout(startup);
  setTimeout(() => end(3, `the driver's deadline (${DEADLINE_MS} ms) passed`), DEADLINE_MS).unref();
  const queue = [...plan.jobs];
  await Promise.all(Array.from({ length: plan.tabs }, async () => {
    for (let job = queue.shift(); job; job = queue.shift()) out.pages.push(await visit(browser, job));
  }));
  end(0);
} catch (e) {
  end(1, String((e && e.stack) || e));
}
