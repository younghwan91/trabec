// The 문제 편집 tab: pick a start, change its conditions in a form, see them in the 3D view.
// Loaded by shell.js (dynamic import) only when GET /api/editor/whoami answers 200. A form change
// waits DEBOUNCE_MS, then becomes a new revision (POST revisions, always applied to the start) and
// a condition preview at the run's h (POST preview, the engine's `trabec scene preview`); the 3D
// view says "갱신 중" on itself meanwhile. Every preview is "조건 미리보기 — 계산 전": conditions,
// never a result. A refusal's `field` (the form's or the engine's) is shown beside that field.
// The client sends template ids, form fields and h only: never a path, a CLI argument or YAML.
// Every text reaches the page as textContent or a text node; nothing is parsed as HTML.
// <section id="editor"> carries data-state (idle | updating | ready | error), data-rev (the
// revision shown), data-arrow (the first drawn arrow's direction, JSON), data-view (draft |
// job: what the 3D view shows) and, for a job, data-mode (live | result | last-frame: its frames
// followed, its design.stl, or the last frame of a job that ended without one), read by the tests.
// Running: [확인하고 실행] opens <dialog id="confirm"> (the engine's summary as is, the changes, a
// small preview, the full digest, the run settings); its typing box opens only once it was read
// to its end, the digest's first 8 hex digits are typed by hand (paste and drop refused), then
// the passkey signs the server's challenge and POST jobs queues the run. The job list below polls
// GET jobs every JOBS_MS; a row opens that job in the 3D view: its live frames while it runs
// (/api/live/*, "진행 중 — 결과 아님"), its design.stl and scene.json once it ended, and its J/J0
// curve from steps.jsonl. A finished job's label is media.js's word (window.trabecVer): this
// file holds no verdict word of its own. Nothing here ever retries a challenge's signature or a
// POST jobs by itself; only reads (and asking for a new challenge while unreachable) retry.
// The form: five steps (STEPS), folded to their values, one open at a time. Every edit goes through changed(); undo, redo and [모두 되돌리기]
// too, so each of them is a new revision on the start. S.live redraws what follows an edit in place.
import * as F from "./editor-form.js";
import { Viewer, LAYERS } from "./viewer3d.js";
import * as G from "./scene-geom.js";

const PREVIEW_LABEL = "조건 미리보기 — 계산 전";
const PREVIEW_FOOT = "미리보기는 어느 영역에 무엇을 걸었는지만 그립니다. 형상도, 계산 결과도 아닙니다.";
const { PHYSICS_KO, ROLE_KO, regionLabel, RETRY_MS, everyText } = F;
const PHYSICS = Object.entries(PHYSICS_KO);
const LAYER_KO = { loads: "하중", supports: "지지", uncertainty: "불확실성", solid: "고체", void: "비움", heat: "열" };
const AXES = ["x", "y", "z"];
const DRAFT_ID = /^d\d{8}T\d{6}-[0-9a-f]{6}$/;
const BUDGET_MS = 30000;
const LATE_MS = 4000;  // a wait longer than this names what it waits for
const SLOW_RETRY_MS = 30000, MOST_STARTS = 5;  // retries that cost the server a run or a folder (startFrom, previewOnce)
const DEFAULT_ITER = 150;
const JOBS_MS = 5000, LIVE_FRAME_MS = 500;
// Every request ends by ask.js's limit (ASK_LIMIT_MS, said in the confirm window) and then reads like a server that
// does not answer; what the job list and the stage ask over and over ends sooner.
const LIST_LIMIT_MS = 10000, SLOW_MS = 4000;
const LIVE_LABEL = "진행 중 — 결과 아님";
const NOT_EVIDENCE = "편집기 실행은 연구 판정의 근거가 아닙니다";
const JOB_ID = /^\d{4,}$/;
const LAST_DRAFT = "trabec-editor-draft";  // localStorage: the draft shown last, reopened by a bare #editor
const RUN_KEPT = "trabec-editor-run.";  // localStorage, + a draft's id: its run settings that are not the defaults (keepRun)
const KEPT = "trabec-editor-kept.";  // localStorage, + a draft's id: its edit that is not saved yet (keepEdit)

// ---- DOM helpers: text only ------------------------------------------------------------------
const $ = id => document.getElementById(id);
function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : String(v));
  }
  for (const k of kids.flat(Infinity)) {
    if (k == null || k === false || k === "") continue;
    el.append(k instanceof Node ? k : String(k));
  }
  return el;
}
const clone = v => JSON.parse(JSON.stringify(v));
const isNum = v => typeof v === "number" && Number.isFinite(v);
const g = v => isNum(v) ? String(Number(v.toPrecision(6))) : "—";
const sentence = t => /[.!?]$/.test(t) ? t : t + ".";

// ---- state -------------------------------------------------------------------------------------
const S = {
  root: null, who: null, viewer: null, templates: [], maxCells: 200000, budget: null, budgetError: null,
  draft: null, rev: null, form: null, startForm: null, designList: false, changes: [],
  owed: "", lead: "", leadUntil: 0, names: new Map(), waitRun: false,  // tell(), field(), updateCost()
  live: [], open: new Map(), hist: null, startH: null,  // the form's own: redrawn parts, folds, undo, the start's h
  hover: null, point: null, spots: null,  // the row the view frames
  clash: null, unsure: [], adopted: false,  // two windows on one draft (catchUp)
  tries: null, retryMs: RETRY_MS, heldLocal: false, wait: null, starts: 0, startAgain: null, lookedAt: 0, budgetSeq: 0, budgetRetry: null, passRetry: null,  // failed(), awaiting()
  locked: [],  // the draft's read-only conditions (form.locked_conditions): shown, never sent
  run: { h_mm: null, max_iter: DEFAULT_ITER, max_usd: null },
  bounds: null, preview: null, previewKey: null, sentForms: {}, shown: null,
  asking: 0, old: null, version: 0, committed: 0, cfLayer: null, writing: null, writingForm: null, kept: null, asked: null, gen: 0, offline: null, commitRetry: null, startRetry: null, startError: null, local: new Map(), busy: false, again: false, refit: true, stage: null,
  // the preview drawn last (its scene.json) and its `<draft id>:<rev>@<h>`, the request's own;
  // cleared whenever the draft is left, so the confirm window never shows another draft's
  sceneDoc: null, sceneKey: null,
  passkey: null,  // GET passkey: {devices, banner}
  // the confirm window: one challenge at a time; cfGen makes every older answer stale
  cf: null, cfGen: 0, cfRetry: null, cfExpiry: null, cfSlow: null, cfViewer: null,
  // the job list and the job shown in the 3D view (null: the draft's preview)
  jobs: [], jobsSeq: 0, jobsBusy: 0, jobsAt: null, jobsLost: null, curves: new Map(), curveSeq: new Map(), templateOf: new Map(), templateAsk: new Set(),
  job: null, viewToken: 0, liveTimer: null, liveRho: null, rowMsg: new Map(), cancelling: new Set(),
};

function setState(state) { S.root.dataset.state = state; paintOld(); }
// A line on the picture whenever it is not that of the conditions in the form; the picture itself stays
// opaque. A start being switched is said by the view's own message.
function paintOld() {
  const st = S.root.dataset.state, box = S.old;
  if (!box) return;
  const text = S.job || S.root.dataset.stale ? "" : st === "updating" ? (S.sceneDoc ? "바뀐 조건으로 갱신 중입니다" + (S.wait && S.wait.late ? ". 평소보다 오래 걸립니다." : "") : "")
    : st === "error" && S.sceneDoc ? "지금 조건의 그림이 아닙니다" : "";
  box.hidden = !text;
  if (box.textContent !== text) box.textContent = text;
  box.classList.toggle("bad", st === "error");
}

// ---- requests ----------------------------------------------------------------------------------
// editor-form.js's: never rejects; a request that does not reach the dashboard answers
// {status: 0, offline: true}, which every caller shows as an error, and the screen tries again
// after RETRY_MS.
const { getJson, postJson, refusal } = F;
// A failed request: its message beside `field` (else at the top) and state error. Any failure but a
// judgement of the form itself (F.triesAgain) is tried again after `ms`, by itself and by the button in
// the message; S.offline notes the draft generation it failed for, S.tries that it stands.
function failed(res, field, ms = RETRY_MS) {
  const again = F.triesAgain(res);
  errorAt(field, again ? F.failureText(res, everyText(ms)) : refusal(res), again);
  setState("error");
  if (again) retryLater(ms, res);
}
function retryLater(ms, res = {}) {
  S.offline = S.gen;
  S.retryMs = ms;
  S.tries = { offline: !!res.offline };
}
// The button of a failed step: what waits for its retry goes now. It says that it is at it, long
// enough to be seen, also where the answer comes at once.
const retryButton = (run = retryNow) => h("button", { type: "button", class: "undo", "data-f": "again", onclick: async e => {
  const b = e.currentTarget;
  if (b.getAttribute("aria-disabled") === "true") return;
  b.setAttribute("aria-disabled", "true");
  b.textContent = "시도하는 중…";
  await Promise.all([run(), new Promise(done => setTimeout(done, 600))]);
  b.removeAttribute("aria-disabled");
  b.textContent = "다시 시도";
} }, "다시 시도");
function retryNow() {
  clearTimeout(S.commitRetry);
  S.owed = "";
  return commit();
}
// What the screen waits for, named once it takes longer than usual: in the run box, and on the view
// (or in the form's place) as long as there is nothing else to see. Returns what ends the wait.
function awaiting(what) {
  const w = S.wait = { text: `${what} 중입니다.`, late: false };
  const timer = setTimeout(() => { w.late = true; if (S.wait === w) paintLate(); }, LATE_MS);
  return () => { clearTimeout(timer); if (S.wait === w) S.wait = null; };
}
const waitText = fallback => S.wait && S.wait.late ? `${S.wait.text} 평소보다 오래 걸립니다.` : fallback;
function paintLate() {
  const text = waitText("");
  if (!S.form && !$("ed-switching") && !S.root.querySelector("#ed-form .lost")) drawInForm(h("p", { class: "muted note", id: "ed-switching" }, text), skeletonLines(6));
  if (S.viewer && !S.job && !S.sceneDoc && !S.root.dataset.stale && S.root.dataset.state !== "error") S.viewer.message(text, "note");
  paintOld();
  updateCost();
}
// Two retry slots: the draft's next commit, and getting a draft at all (the template list, a
// new start). A new start cancels the commit retry (that draft is left); an edit cancels the
// commit retry only when it schedules a commit itself.
function retryCommit() {
  clearTimeout(S.commitRetry);
  S.commitRetry = setTimeout(() => { S.owed = S.owed ?? ""; commit(); }, S.retryMs);  // said again only when the answer is another
}
function retryStart(fn, ms = RETRY_MS) {
  clearTimeout(S.startRetry);
  S.startAgain = fn;
  S.startRetry = setTimeout(fn, ms);
}
const draftUrl = (...parts) => ["/api/editor/drafts", encodeURIComponent(S.draft.id), ...parts].join("/");

// ---- errors beside their fields ------------------------------------------------------------------
function clearErrors() {  // the cost cap's own error is no answer of the server: showCapError keeps it
  for (const el of S.root.querySelectorAll(".ferr:not(#f-usd-err)")) { el.textContent = ""; el.hidden = true; el.classList.remove("clash"); }
  for (const el of S.root.querySelectorAll("[aria-invalid]:not(#f-usd)")) el.removeAttribute("aria-invalid");
}
function showCapError() {
  const box = $("f-usd-err"), input = $("f-usd");
  if (!box || S.local.has("f-usd")) return;  // what was typed is no number: numberInput says so
  const text = S.run.max_usd == null ? "" : F.capError(S.run.max_usd) || "";
  if (box.textContent !== text) box.textContent = text;
  box.hidden = !text;
  text ? input.setAttribute("aria-invalid", "true") : input.removeAttribute("aria-invalid");
}
function errorAt(field, message, again = false) {
  const target = F.fieldErrorTarget(field);
  const box = $(target + "-err") || $("f-general-err");
  const where = box === $(target + "-err") || !field ? "" : `${field}: `;
  // the same failure once more: its button keeps the focus
  if (box.hidden || errorLine(box) !== (where + message).split("\n")[0]) box.replaceChildren(where + message, ...(again ? [" ", retryButton()] : []));
  box.hidden = false;
  if (again) return;  // no fault of the field
  const input = $(target);
  openFolds(box);  // an error is never hidden in a folded row
  if (input && (input.tagName === "INPUT" || input.tagName === "SELECT")) input.setAttribute("aria-invalid", "true");
}
// What an error box says in its first line, without its buttons and the engine's words under it.
const errorLine = box => [...box.childNodes].filter(n => n.nodeType === 3).map(n => n.data).join("").split("\n")[0].trim();
function openFolds(el) { for (let d = el.closest("details"); d; d = d.parentElement.closest("details")) d.open = true; }
const errBox = id => h("span", { class: "ferr", id: id + "-err", hidden: true });  // tell() says it, once

// ---- what is said ----------------------------------------------------------------------------------
// One change, one sentence, once the preview has answered: ready, or what is wrong and where. S.owed is
// what the reader still waits to hear about, with its lead ("" for an edit; the draft just opened); a
// change that follows meanwhile replaces it. What an undo brought back does not wait for the preview:
// changed() says it at once. The steps on the way are seen and not said.
function tell() {
  if (S.owed == null || (!S.budget && !S.budgetError)) return;
  if (S.root.hidden) { S.owed = null; return; }
  const why = stopReasons();
  if (S.busy || why.some(r => r.wait)) return;
  // the lead was said as it happened; an answer that comes before the voice does takes it along
  const lead = performance.now() < S.leadUntil ? S.lead : "", owed = S.owed;
  S.owed = null;
  S.leadUntil = 0;
  said([lead, owed, outcome(why)].filter(Boolean).join(" "));  // ui.js
}
function outcome(why) {
  const wrong = [...S.root.querySelectorAll(".ed-form .ferr:not([hidden]), .ed-head .ferr:not([hidden])")];
  const more = n => n > 1 ? ` 고칠 곳이 ${n}곳입니다.` : "";
  if (wrong.length) {
    const name = nameOf(wrong[0].id.replace(/-err$/, ""));
    return (name ? name + ": " : "") + sentence(errorLine(wrong[0])) + more(wrong.length);
  }
  if (why.length) return `지금은 실행할 수 없습니다. ${why[0].text}`;
  const same = sameJob();
  return (same ? R.sameRunText(same) + " " : "") + $("ed-ready").textContent;
}
// A field, a row or a step by its id, in the words it is announced with.
const nameOf = id => S.names.get(id) || (STEPS.find(s => s[0] === id) || [])[1] || (id === "f-constraint" ? STEPS[0][1] : "");

// A field the browser cannot even read as a number: kept here, never sent.
function localError(id, message) {
  S.local.set(id, message);
  const box = $(id + "-err");
  if (box) { box.textContent = message; box.hidden = false; }
  const el = $(id);
  if (el) el.setAttribute("aria-invalid", "true");
}
function localOk(id) {
  if (!S.local.delete(id)) return;
  const box = $(id + "-err");
  if (box) { box.textContent = ""; box.hidden = true; }
  const el = $(id);
  if (el) el.removeAttribute("aria-invalid");
}

// ---- inputs ----------------------------------------------------------------------------------
// A number field: `set(value)` on every readable change; empty is null when `nullable`. `min`
// and `max` (the server's bounds) are the input's own and a value outside them stays here.
const LIMITS = new WeakMap();
function numberInput(id, value, set, { nullable = false, step = "any", integer = false, signed = false, kind = "form", min = null, max = null, limits = null } = {}) {
  // an iPhone's decimal pad has no minus key: a field that takes one asks for the full keyboard
  const lim = limits || (min == null || max == null ? null : [min, max]);
  const input = h("input", { type: "number", id, step, inputmode: signed ? "text" : "decimal", class: "num", min, max, "aria-describedby": (lim ? `${id}-lim ` : "") + id + "-err" });
  if (lim) LIMITS.set(input, h("span", { id: id + "-lim", hidden: true }, `${F.signText(g(lim[0]))}에서 ${F.signText(g(lim[1]))}까지`));  // withUnit places it
  input.value = value == null ? "" : String(value);
  input.addEventListener("input", () => {
    const text = input.value.trim();
    if (text === "" && nullable) { localOk(id); set(null); changed(kind); return; }
    const v = Number(text);
    if (text === "" || !Number.isFinite(v)) { localError(id, "숫자를 적어 주세요"); changed(kind); return; }
    if (integer && !Number.isInteger(v)) { localError(id, "정수를 적어 주세요"); changed(kind); return; }
    if ((min != null && v < min) || (max != null && v > max)) { localError(id, `${g(min)}–${g(max)} 사이로 적어 주세요`); changed(kind); return; }
    localOk(id);
    set(v);
    changed(kind);
  });
  return input;
}
function select(id, options, value, set, kind = "form") {  // options: [[value, label]]
  const el = h("select", { id }, options.map(([v, label]) => h("option", { value: v }, label)));
  el.value = value;
  el.addEventListener("change", () => { set(el.value); changed(kind); });
  return el;
}
// A value put into a control as if the reader had typed or picked it: the control's own checks run.
function put(id, value) {
  const el = $(id);
  if (!el) return;
  el.value = value == null ? "" : String(value);
  el.dispatchEvent(new Event(el.tagName === "SELECT" ? "change" : "input", { bubbles: true }));
}
const withUnit = (input, unit) => h("span", { class: "search ed-num" }, input, unit ? h("span", { class: "unit" }, unit) : null, LIMITS.get(input) || null);
// What a control is called when it is heard alone: what it belongs to, then its unit.
function named(el, id, name, unit = "") {
  S.names.set(id, name);
  el.setAttribute("aria-label", unit ? `${name}, ${unit}` : name);
  return el;
}
// ---- under a finger ------------------------------------------------------------------------------
// Moving the page never changes a value. What a finger turns (a dial, the 3D view) lets the scroll
// through until a tap takes hold of it, and is let go by a touch anywhere else. The mouse needs none
// of this. One thing is held at a time; tell(on) words it.
let HELD = null;
const holds = el => !!HELD && HELD.el === el;
function takeHold(el, tell) {
  letGo();
  HELD = { el, tell };
  el.classList.add("held");
  tell(true);
}
function letGo() {
  const x = HELD;
  HELD = null;
  if (x) { x.el.classList.remove("held"); x.tell(false); }
}
// A slider under a finger: its knob, dragged sideways, and nothing else. The browser's own touch would
// set it at the first contact, before a scroll can be told from a drag, so what it sets is taken back:
// the answer says whether an "input" event was that. now(): what a scroll puts back; set(v): a new value.
function fingerSlide(r, now, set) {
  const KNOB = 22, min = Number(r.min), max = Number(r.max), step = Number(r.step);  // editor.css draws the knob this wide
  let t = null, kept = r.value, until = 0;
  r.addEventListener("pointerdown", e => {
    if (e.pointerType === "mouse") { until = 0; return; }
    const b = r.getBoundingClientRect(), span = b.width - KNOB, v = Number(r.value);
    kept = r.value;
    until = Infinity;
    t = { id: e.pointerId, x: e.clientX, y: e.clientY, v, span, was: now(), off: e.clientX - (b.x + KNOB / 2 + (v - min) / (max - min) * span), on: false };
  });
  const put1 = v => { set(v); kept = r.value; };
  r.addEventListener("pointermove", e => {
    if (!t || e.pointerId !== t.id) return;
    const dx = e.clientX - t.x;
    if (!t.on && !(t.on = F.slidesKnob(t.off, dx, e.clientY - t.y))) return;
    put1(F.slideValue(t.v, dx, t.span, min, max, step));
  });
  const end = e => {
    if (!t || e.pointerId !== t.id) return;
    if (e.type === "pointercancel" && t.on) put1(t.was);  // it became a scroll after all
    t = null;
    until = performance.now() + 500;  // the click a tap ends in comes a moment later
  };
  r.addEventListener("pointerup", end);
  r.addEventListener("pointercancel", end);
  return () => {
    if (performance.now() > until) return false;
    slideTo(r, kept);
    return true;
  };
}
// A slider beside a number whose range is known; the number keeps the exact value.
function slider(id, label, input, min, max, step) {
  const r = h("input", { type: "range", "data-f": id + "-rng", min, max, step, "aria-label": `${label} 조절` });
  const follow = () => slideTo(r, input.value === "" ? String(min) : input.value);  // ui.js
  input.addEventListener("input", follow);
  const finger = fingerSlide(r, () => input.value, v => put(id, v));
  r.addEventListener("input", () => { if (!finger()) put(id, r.value); });
  follow();
  return r;
}
// One field: its label, the control, and under it what it was at the start (`was`) and its error. `name`:
// the label with what the field belongs to, for when it is heard and not seen.
const field = (label, control, id, was = null, extra = null, { name = label, unit = "" } = {}) => {
  named(control.id === id ? control : control.querySelector("[id]"), id, name, unit);
  const row = h("div", { class: "fld" }, h("label", { class: "lab", for: id }, label), h("div", { class: "ctl" }, control, extra), was, errBox(id));
  if (was) was.row = row;
  return row;
};
// A small act in words, beside what it acts on.
const act = (text, onclick, props = {}) => h("button", { type: "button", class: "undo", onclick, ...props }, text);

// ---- what changed, beside each field -------------------------------------------------------------
// S.live: what is redrawn on every edit without building the form again (a rebuilt field would lose
// the reader's focus): the "출발점 …" lines, the folded rows' summaries, the dials.
function live(fn) { S.live.push(fn); fn(); }
function was(id, name, now, start, text, undo) {
  const old = h("span", { class: "num" });
  const el = h("div", { class: "was", hidden: true }, old,
    h("button", { type: "button", class: "undo", "data-f": id + "-was", "aria-label": `${name}: 출발점 값으로 되돌리기`, onclick: () => {
      undo();
      const to = $(id);
      if (to && to.focus) to.focus({ preventScroll: true });
    } }, glyph("reset", true), "되돌리기"));
  live(() => {
    const a = now(), b = start(), on = !F.sameValue(a, b);
    el.hidden = !on;
    if (on) old.textContent = `${id === "f-iter" || id === "f-usd" ? "기본값" : "출발점"} ${text(b)}`;
    if (el.row) el.row.classList.toggle("diff", on);
  });
  return el;
}
// The common case: a control whose value is the form's own.
const wasValue = (id, name, now, start, text = v => v == null ? "없음" : F.signText(g(v))) => was(id, name, now, start, text, () => put(id, start()));
// A row of the start that the form no longer has, and the way back.
const goneRow = (id, name, back) => h("p", { class: "gone" }, h("span", null, h("s", null, name), " 지움"),
  h("button", { type: "button", class: "undo", "data-f": id + "-back", "aria-label": `${name} 되살리기`, onclick: () => { back(); renderForm(); changed("form"); } }, glyph("reset", true), "되살리기"));
function refreshLive() {
  for (const fn of S.live) fn();
  showCapError();
  // a changed field marks its folded row and its step, so a change is never hidden in a fold
  for (const row of S.root.querySelectorAll("#ed-form details")) row.classList.toggle("diff", !!row.querySelector('.fld.diff, .gone, [data-added="true"]') || row.dataset.added === "true");
  for (const sec of S.root.querySelectorAll("#ed-form details.sec")) {
    const fix = sec.querySelector(".fix"), wrong = sec.querySelector(".ferr:not([hidden]):not(.clash)");
    fix.hidden = !sec.querySelector(".ferr:not([hidden])");
    fix.textContent = wrong ? "고칠 칸 있음" : "정할 칸 있음";
    fix.classList.toggle("clash", !wrong);
  }
}

// The regions a load or support may sit on: the start's named regions, then the grid's faces.
function regionOptions(current) {
  const names = [...Object.keys(S.startForm.roles), ...F.FACE_REGIONS.filter(n => !(n in S.startForm.roles))];
  if (current && !names.includes(current)) names.push(current);
  return names.map(n => [n, regionLabel(n)]);
}

// ---- the direction picker ------------------------------------------------------------------------
// Two dials (the azimuth seen from above, the elevation from the side) and the six axes. The dials
// are for the pointer; the number under each is the same value for the keyboard.
function dial(kind, load, tell) {
  const top = kind === "az", R = 40;
  const s = svg("svg", { class: "dial", viewBox: "-60 -60 120 120", "aria-hidden": "true" });
  const ring = top ? `M ${R} 0 A ${R} ${R} 0 1 1 ${-R} 0 A ${R} ${R} 0 1 1 ${R} 0` : `M 0 ${-R} A ${R} ${R} 0 0 1 0 ${R} Z`;
  s.append(svg("rect", { class: "hit", x: -60, y: -60, width: 120, height: 120 }), svg("path", { class: "ring", d: ring }));
  const text = (x, y, t) => { const e = svg("text", { x, y }); e.textContent = t; s.append(e); };
  if (top) { text(51, 4, "+x"); text(0, -47, "+y"); s.append(svg("path", { class: "ring", d: `M ${-R} 0 H ${R} M 0 ${-R} V ${R}` })); }
  else { text(-14, -36, "+z"); text(-14, 44, "\u2212z"); s.append(svg("path", { class: "ring", d: `M 0 0 H ${R}` })); }
  const needle = svg("path", { class: "needle" }), knob = svg("rect", { class: "knob", x: -5, y: -5, width: 10, height: 10 });
  s.append(needle, knob);
  live(() => {
    const f = load.force, e = f.elevation_deg * Math.PI / 180, a = f.azimuth_deg * Math.PI / 180;
    // from above, a force along z is a point: the needle's length is its share in the x-y plane
    const x = R * Math.cos(e) * (top ? Math.cos(a) : 1), y = -R * (top ? Math.cos(e) * Math.sin(a) : Math.sin(e));
    needle.setAttribute("d", `M 0 0 L ${x.toFixed(2)} ${y.toFixed(2)}`);
    knob.setAttribute("transform", `translate(${x.toFixed(2)} ${y.toFixed(2)})`);
  });
  const pick = e => {
    const b = s.getBoundingClientRect(), dx = e.clientX - b.x - b.width / 2, dy = b.y + b.height / 2 - e.clientY;
    if (Math.hypot(dx, dy) < 4) return;
    const step = e.shiftKey ? 1 : 5, f = load.force;
    // turned from above, a force along z has to leave it to have an azimuth at all
    if (top) setDirection(load, F.dialAzimuth(dx, dy, step), Math.abs(f.elevation_deg) === 90 ? 0 : f.elevation_deg);
    else setDirection(load, f.azimuth_deg, F.dialElevation(dx, dy, step));
  };
  let finger = false;
  s.addEventListener("pointerdown", e => {
    finger = e.pointerType !== "mouse";
    if (e.button || (finger && !holds(s))) return;  // not held: the page may scroll from here
    e.preventDefault();
    s.setPointerCapture(e.pointerId);
    pick(e);
  });
  s.addEventListener("click", () => { if (finger && !holds(s)) takeHold(s, tell); });
  s.addEventListener("pointermove", e => { if (s.hasPointerCapture(e.pointerId)) pick(e); });
  return s;
}
function setDirection(load, az, el) {
  const f = load.force, name = Object.keys(S.form.loads).find(n => S.form.loads[n] === load);
  if (!name || (f.azimuth_deg === az && f.elevation_deg === el && !S.local.size)) return;
  f.azimuth_deg = az;
  f.elevation_deg = el;
  for (const [part, v] of [["az", az], ["el", el]]) { const id = `f-load-${name}-${part}`; $(id).value = String(v); localOk(id); }
  changed("form");
}
function directionPicker(id, name, load, first) {
  const f = load.force, was0 = first && first.force;
  const hold = h("p", { class: "hold muted" });
  const tell = label => on => {
    hold.textContent = on ? `${label} 잡았습니다. 끌어서 돌리고 밖을 누르면 놓습니다.` : "원을 눌러 잡으면 돌릴 수 있습니다.";
    hold.classList.toggle("on", on);
    if (on) said(hold.textContent);
  };
  tell("")(false);
  const angle = (part, key, label, min, max) => h("div", { class: "turn" }, dial(part, load, tell(part === "az" ? "방위를" : "고도를")),
    h("label", { class: "lab", for: `${id}-${part}` }, label),
    withUnit(named(numberInput(`${id}-${part}`, f[key], v => { f[key] = v; }, { min, max, signed: true }), `${id}-${part}`, `${name} ${label}`, "°"), "°"), errBox(`${id}-${part}`));
  const axes = h("div", { class: "seg six", role: "group", "aria-label": `${name} 방향을 축에 맞추기` }, Object.entries(F.AXIS_DIRS).map(([axis, [az, el]]) => {
    const b = h("button", { type: "button", "data-f": `${id}-to${axis}`, "aria-label": `${name} 방향 ${F.signText(axis)}`, onclick: () => setDirection(load, az, el) }, F.signText(axis));
    live(() => b.setAttribute("aria-pressed", String(F.axisOf(f.azimuth_deg, f.elevation_deg) === axis)));
    return b;
  }));
  const vec = h("p", { class: "vec muted num", id: `${id}-vec` });
  live(() => { vec.textContent = F.forceFromAngles(f.magnitude_N, f.azimuth_deg, f.elevation_deg).map((c, i) => `${AXES[i]} ${F.signText(g(c))}`).join("  ") + " N"; });
  const dirs = x => [x.azimuth_deg, x.elevation_deg];
  const back = was0 ? was(`${id}-az`, `${name} 방향`, () => dirs(f), () => dirs(was0), v => F.dirText(...v), () => setDirection(load, ...dirs(was0))) : null;
  const row = h("div", { class: "fld dir" }, h("span", { class: "lab" }, "방향"), h("div", { class: "ctl" }, axes,
    h("div", { class: "turns" }, angle("az", "azimuth_deg", "방위", -360, 360), angle("el", "elevation_deg", "고도", -90, 90)), hold, vec), back);
  if (back) back.row = row;
  return row;
}

// ---- the form ------------------------------------------------------------------------------------
const usesForce = p => p !== "conduction";
const usesHeat = p => p !== "elasticity";

// A load or support: its one-line summary, folded or open (S.open keeps the reader's choice while
// the form is built again).
function foldRow(id, attrs, title, summary, body, alone, kind = "") {
  S.names.set(id, kind + title);
  const sum = h("span", { class: "sum num" });
  live(() => sum.replaceChildren(...[summary()].flat().filter(Boolean).map(x => x instanceof Node ? x : h("span", null, x))));
  const row = h("details", { class: "item", id, ...attrs }, h("summary", { "data-f": id + "-head" }, kind ? h("span", { class: "sr" }, kind) : null, h("b", null, title), " ", sum, chevron("down")), errBox(id), h("div", { class: "rows" }, body));
  row.open = S.open.has(id) ? S.open.get(id) : alone;
  return row;
}

function loadRow(name, load, alone) {
  const p = S.form.physics, id = `f-load-${name}`, full = `하중 ${name}`, force = load.force, first = S.startForm.loads[name] || null;
  const unused = force ? !usesForce(p) : !usesHeat(p);
  const note = first ? `${PHYSICS_KO[p]}에서는 쓰지 않아 빠집니다.` : `${PHYSICS_KO[p]}에는 둘 수 없습니다. 지워 주세요.`;
  const at = (part, label, key, fmt) => first ? wasValue(`${id}-${part}`, `${full} ${label}`, () => key(load), () => key(first), fmt) : null;
  const body = [
    unused ? h("p", { class: "note" }, note) : null,
    field("영역", select(`${id}-region`, regionOptions(load.region), load.region, v => { load.region = v; }), `${id}-region`, at("region", "영역", l => l.region, regionLabel), null, { name: `${full} 영역` }),
    force
      ? [field("크기", withUnit(numberInput(`${id}-mag`, force.magnitude_N, v => { force.magnitude_N = v; }), "N"), `${id}-mag`,
          first && first.force ? at("mag", "크기", l => l.force.magnitude_N, v => `${g(v)} N`) : null, null, { name: `${full} 크기`, unit: "N" }),
        directionPicker(id, full, load, first)]
      : field("열량", withUnit(numberInput(`${id}-power`, load.power_W, v => { load.power_W = v; }), "W"), `${id}-power`, at("power", "열량", l => l.power_W, v => `${g(v)} W`), null, { name: `${full} 열량`, unit: "W" }),
    h("div", { class: "rowfoot" }, act("하중 지우기", () => { delete S.form.loads[name]; renderForm(); changed("form"); }, { "data-f": id + "-del", "aria-label": `${name} 하중 지우기` })),
  ];
  const summary = () => [
    loadText(load),
    load.region !== name ? h("span", { class: "muted" }, regionLabel(load.region)) : null,
    first ? null : h("span", { class: "tag" }, "추가함")];
  return foldRow(id, { "data-load": name, "data-added": first ? null : "true", "data-unused": unused ? "true" : null }, name, summary, body, alone, "하중 ");
}
function restoreLoad(name) {  // back in the start's order, so the form reads as it did
  const now = S.form.loads, start = S.startForm.loads, out = {};
  for (const k of Object.keys(start)) if (k === name) out[k] = clone(start[k]); else if (k in now) out[k] = now[k];
  S.form.loads = { ...out, ...now };
}

const newLoadName = () => F.newLoadName(S.form.loads, S.startForm.loads, S.locked);
function addLoad(heat) {
  const region = regionOptions()[0][0], name = newLoadName();
  S.form.loads[name] = heat
    ? { region, force: null, power_W: 1, plane: null }
    : { region, force: { magnitude_N: 100, azimuth_deg: 0, elevation_deg: -90 }, power_W: null, plane: null };
  S.open.set(`f-load-${name}`, true);
  renderForm();
  changed("form");
  $(`f-load-${name}-region`).focus();
}

const fixCells = fix => h("span", { class: "cells", role: "img", "aria-label": fix.length ? `${fix.join(", ")} 고정` : "고정 없음" },
  AXES.map(a => h("span", { class: fix.includes(a) ? "on" : null, "aria-hidden": "true" }, a)));
function supportRow(s, i) {
  const id = `f-sup-${i}`, p = S.form.physics, n = S.form.supports.length, first = S.startForm.supports[i] || null;
  const fixed = S.locked.some(x => x.field === `supports[${i}]`);  // read-only: shown, not edited
  const title = `지지 ${i + 1}`;
  const axes = h("span", { class: "seg", id: `${id}-fix`, role: "group", "aria-label": `${title} 고정 축` }, AXES.map(a => {
    const box = h("input", { type: "checkbox", id: `${id}-fix-${a}`, "aria-label": `${title} ${a}축 고정` });
    box.checked = s.fix.includes(a);
    box.disabled = !usesForce(p) || fixed;
    box.addEventListener("change", () => {
      const on = new Set(s.fix);
      box.checked ? on.add(a) : on.delete(a);
      s.fix = AXES.filter(x => on.has(x));  // x, y, z order, as the server writes it
      changed("form");
    });
    return h("label", null, box, a);
  }));
  const cooled = h("input", { type: "checkbox", id: `${id}-cooled` });
  cooled.checked = !!s.cooled;
  cooled.disabled = fixed;
  cooled.addEventListener("change", () => { s.cooled = cooled.checked; changed("form"); });
  const setFix = fix => { s.fix = [...fix]; for (const a of AXES) $(`${id}-fix-${a}`).checked = fix.includes(a); changed("form"); };
  S.names.set(`${id}-fix`, `${title} 고정 축`);
  const fixWas = first ? was(`${id}-fix-x`, `${title} 고정 축`, () => s.fix, () => first.fix, v => v.join(" ") || "없음", () => setFix(first.fix)) : null;
  const fixRow = h("div", { class: "fld" }, h("span", { class: "lab" }, "고정 축"), h("div", { class: "ctl" }, axes), fixWas, errBox(`${id}-fix`));
  if (fixWas) fixWas.row = fixRow;
  // Supports are matched by their place in the list (they have no ids), so only the last one is
  // removed and none is ever reordered.
  const last = i === n - 1 && n > 1 && !fixed
    ? h("div", { class: "rowfoot" }, act("지지 지우기", () => { S.form.supports.pop(); renderForm(); changed("form"); }, { "data-f": id + "-del", "aria-label": `${title} 지우기` })) : null;
  const body = [
    field("영역", lockable(select(`${id}-region`, regionOptions(s.region), s.region, v => { s.region = v; }), fixed), `${id}-region`,
      first ? wasValue(`${id}-region`, `${title} 영역`, () => s.region, () => first.region, regionLabel) : null, null, { name: `${title} 영역` }),
    fixRow,
    usesHeat(p) ? field("냉각", h("span", { class: "tick" }, cooled), `${id}-cooled`, first ? was(`${id}-cooled`, `${title} 냉각`, () => !!s.cooled, () => !!first.cooled, v => v ? "켬" : "끔",
      () => { s.cooled = cooled.checked = !!first.cooled; changed("form"); }) : null, null, { name: `${title} 냉각` }) : errBox(`${id}-cooled`),
    last,
  ];
  const summary = () => [regionLabel(s.region), usesForce(p) ? fixCells(s.fix) : null, usesHeat(p) && s.cooled ? "냉각" : null, first ? null : h("span", { class: "tag" }, "추가함")];
  return foldRow(id, { "data-support": i, "data-added": first ? null : "true" }, title, summary, body, n === 1);
}

const lockable = (el, off) => { el.disabled = off; return el; };

// The five steps, in the order a problem is set up: each a fold whose head says the values in force,
// so the whole problem reads in five lines. A press opens one and closes the others; an error or a
// jump to a field (openFolds) only opens, so the step being typed in never closes under the reader.
const STEPS = [["f-shape", "모양과 격자"], ["f-supports", "지지"], ["f-loads", "하중"], ["f-uncertainty", "불확실성"], ["f-settings", "실행 설정"]];
function section(id, summary, ...body) {
  const i = STEPS.findIndex(s => s[0] === id), sum = h("span", { class: "sum num" });
  live(() => { sum.textContent = summary(); });
  const head = h("summary", { "data-f": id + "-head", onclick: e => { e.preventDefault(); pressStep(el); } }, h("span", { class: "n num" }, String(i + 1)), " ", h("b", null, STEPS[i][1]), " ",
    h("span", { class: "fix", hidden: true }, "고칠 칸 있음"), " ", sum, chevron("down"));
  const el = h("details", { class: "sec", id }, head, h("div", { class: "rows" }, errBox(id), body));
  el.open = S.open.has(id) ? S.open.get(id) : i === 0;
  return el;
}
function pressStep(el) {
  const head = el.firstElementChild, top = head.getBoundingClientRect().top, open = !el.open;
  if (open) for (const x of S.root.querySelectorAll("#ed-form details.sec")) x.open = false;
  el.open = open;
  scrollBy(0, head.getBoundingClientRect().top - top);  // the head stays under the pointer as others fold
  if (open) el.scrollIntoView({ block: "nearest" });
}
const loadText = l => l.force ? `${g(l.force.magnitude_N)} N, ${F.dirText(l.force.azimuth_deg, l.force.elevation_deg)}` : `${g(l.power_W)} W`;

function rolesFold(form) {
  const roleOpts = Object.entries(ROLE_KO).filter(([k]) => k !== "void" || S.designList), names = Object.entries(form.roles);
  if (!names.length) return errBox("f-roles");
  return foldRow("f-roles", {}, "영역 역할", () => {
    const n = {};
    for (const r of Object.values(form.roles)) n[r] = (n[r] || 0) + 1;
    return Object.keys(ROLE_KO).filter(k => n[k]).map(k => `${ROLE_KO[k]} ${n[k]}`).join(" · ");
  }, names.map(([name, role]) => field(name, select(`f-role-${name}`, roleOpts, role, v => { form.roles[name] = v; }), `f-role-${name}`,
    wasValue(`f-role-${name}`, `${name} 역할`, () => form.roles[name], () => S.startForm.roles[name], v => ROLE_KO[v] || "없음"), null, { name: `${name} 역할` })), false);
}

// The form drawn anew, the keyboard where it was: every control has an id or a data-f of its own, and one
// that went away with its load or support leads to [되살리기], else to the row next to it.
function renderForm() {
  if (!S.open) S.open = new Map();  // another draft: folds of its own
  else for (const d of $("ed-form").querySelectorAll("details[id]")) S.open.set(d.id, d.open);
  const el = $("ed-form"), at = document.activeElement, row = at && el.contains(at) ? at.closest("[data-load], [data-support]") : null;
  const back = at && at.dataset ? /^(f-.+)-back$/.exec(at.dataset.f || "") : null;
  const rows = row ? [...el.querySelectorAll(row.dataset.load != null ? "details[data-load]" : "details[data-support]")] : [], i = rows.findIndex(r => r.id === (row.id || `f-load-${row.dataset.load}`));
  const seen = q => { const to = el.querySelector(q); return to && to.getClientRects().length ? to : null; };
  const head = id => seen(`[data-f="${CSS.escape(id)}-head"]`);
  keepFocus(el, drawForm, near => {  // ui.js
    if (back) return head(back[1]) || near;
    if (i < 0) return near;
    const others = [...rows.slice(i + 1), ...rows.slice(0, i).reverse()].map(r => head(r.id));
    return seen(`[data-f="${CSS.escape(rows[i].id)}-back"]`) || others.find(Boolean) || seen(row.dataset.load != null ? "#ed-add-load, #ed-add-heat" : "#ed-add-support") || near;
  });
  refreshLive();
  updateCost();
}
function drawForm() {
  const form = S.form, start = S.startForm, p = form.physics, el = $("ed-form");
  S.local.clear();
  S.live = [];
  S.names.clear();
  S.names.set("f-physics", "물리");
  const loads = Object.entries(form.loads);
  const forces = loads.filter(([, l]) => l.force), heats = loads.filter(([, l]) => !l.force);
  const setPhysics = v => { form.physics = v; renderForm(); changed("form"); };
  const physicsWas = was(`f-physics-${start.physics}`, "물리", () => form.physics, () => start.physics, v => PHYSICS_KO[v], () => setPhysics(start.physics));
  const physics = h("div", { class: "fld", id: "f-physics" }, h("span", { class: "lab" }, "물리"),
    h("div", { class: "ctl" }, h("div", { class: "seg", role: "radiogroup", "aria-label": "물리" }, PHYSICS.map(([v, label]) => {
      const r = h("input", { type: "radio", name: "ed-physics", value: v, id: `f-physics-${v}` });
      r.checked = p === v;
      r.disabled = S.locked.length > 0 && p !== v;  // the server refuses a switch under read-only conditions
      r.addEventListener("change", () => { if (r.checked) setPhysics(v); });
      return h("label", null, r, label);
    }))), physicsWas, errBox("f-physics"));
  physicsWas.row = physics;
  const key = Object.keys(form.constraint)[0], amount = () => form.constraint[key], amount0 = () => start.constraint[key];
  const vf = key === "volume_fraction" ? numberInput("f-vf", amount(), v => { form.constraint.volume_fraction = v; }, { step: "0.01", min: F.VF_RANGE[0], max: F.VF_RANGE[1] }) : null;
  const showHeat = usesHeat(p) || heats.length || form.delta_T_K != null || start.delta_T_K != null;
  const sigma = numberInput("f-sigma", form.sigma_deg, v => { form.sigma_deg = v; }, { nullable: true, min: 0, max: F.MAX_SIGMA_DEG });
  const iter = numberInput("f-iter", S.run.max_iter, v => { S.run.max_iter = v; }, { integer: true, kind: "run", step: "1", min: 1, max: F.MAX_ITER });
  const usd = numberInput("f-usd", S.run.max_usd, v => { S.run.max_usd = v; }, { step: "0.005", kind: "run", limits: [F.MIN_CAP_USD, F.MAX_USD] });
  const limit = h("p", { class: "note num" });
  live(() => {
    let s = null;
    try { s = F.timeoutForCap(S.run.max_usd); } catch (e) { /* the run bar says why */ }
    limit.textContent = s == null ? "" : `이 상한이면 계산은 길어도 ${F.elapsedText(s)}에 멈춥니다.`;
  });
  const planes = forces.map(([n, load]) => {
    const id = `f-load-${n}-plane`, first = start.loads[n];
    const row = field(`${n} 흔들림 평면`, select(id, [["", "고정 방향"], ...F.PLANES.map(x => [x, `${x} 평면`])], load.plane || "", v => { load.plane = v || null; }), id,
      first ? was(id, `${n} 흔들림 평면`, () => load.plane, () => first.plane, v => v || "고정 방향", () => put(id, first.plane || "")) : null, null, { name: `하중 ${n} 흔들림 평면` });
    row.dataset.load = n;
    return row;
  });
  const single = forces.length + heats.length === 1;
  const goneLoads = Object.keys(start.loads).filter(n => !(n in form.loads)).map(n => goneRow(`f-load-${n}`, `하중 ${n}`, () => restoreLoad(n)));
  const goneSupports = start.supports.length > form.supports.length
    ? goneRow(`f-sup-${form.supports.length}`, `지지 ${form.supports.length + 1}`, () => form.supports.push(clone(start.supports[form.supports.length]))) : null;
  el.replaceChildren(...[
    section("f-shape", () => [PHYSICS_KO[p], vf ? `부피 ${g(amount())}` : `${g(amount())} g`, `h\u00a0${g(S.run.h_mm)}\u00a0mm`].join(" · "),
      physics,
      h("div", { id: "f-constraint" }, errBox("f-constraint"), vf
        ? field("부피 분율", withUnit(vf, `${g(F.VF_RANGE[0])}–${g(F.VF_RANGE[1])}`), "f-vf", wasValue("f-vf", "부피 분율", amount, amount0), slider("f-vf", "부피 분율", vf, F.VF_RANGE[0], F.VF_RANGE[1], 0.01))
        : field("질량", withUnit(numberInput("f-mass", amount(), v => { form.constraint[key] = v; }), "g"), "f-mass", wasValue("f-mass", "질량", amount, amount0, v => `${g(v)} g`), null, { name: "질량", unit: "g" })),
      field("셀 크기 h", hSelect(), "f-h", wasValue("f-h", "셀 크기", () => S.run.h_mm, () => S.startH, v => `${g(v)} mm`)),
      rolesFold(form)),
    section("f-supports", () => form.supports.length === 1 ? [regionLabel(form.supports[0].region), usesForce(p) ? `${form.supports[0].fix.join(" ") || "고정 없음"}` : null].filter(Boolean).join(" · ") : `${form.supports.length}곳`,
      form.supports.map(supportRow), goneSupports,
      usesHeat(p) || form.temperature_K != null
        ? field("냉각면 온도", withUnit(numberInput("f-temp", form.temperature_K, v => { form.temperature_K = v; }, { nullable: true }), "K"), "f-temp",
          wasValue("f-temp", "냉각면 온도", () => form.temperature_K, () => start.temperature_K, v => v == null ? "없음" : `${g(v)} K`), null, { name: "냉각면 온도", unit: "K" }) : errBox("f-temp"),
      h("div", { class: "addrow" },
        btn("지지 추가", () => {
          const id = `f-sup-${form.supports.length}`;
          S.open.set(id, true);
          form.supports.push({ region: regionOptions()[0][0], fix: usesForce(p) ? [...AXES] : [], cooled: p === "conduction" });
          renderForm(); changed("form");
          $(`${id}-region`).focus();
        }, { id: "ed-add-support" }))),
    section("f-loads", () => loads.length === 1 ? `${loads[0][0]} ${loadText(loads[0][1])}` : [forces.length ? `하중 ${forces.length}개` : null, heats.length ? `열원 ${heats.length}개` : null].filter(Boolean).join(" · ") || "없음",
      forces.map(([n, l]) => loadRow(n, l, single)), heats.map(([n, l]) => loadRow(n, l, single)), goneLoads,
      showHeat && start.delta_T_K != null
        ? field("균일 온도 차", withUnit(numberInput("f-delta", form.delta_T_K, v => { form.delta_T_K = v; }, { nullable: true, signed: true }), "K"), "f-delta",
          wasValue("f-delta", "균일 온도 차", () => form.delta_T_K, () => start.delta_T_K, v => v == null ? "없음" : `${F.signText(g(v))} K`), null, { name: "균일 온도 차", unit: "K" }) : errBox("f-delta"),
      h("div", { class: "addrow" },
        usesForce(p) ? btn("하중 추가", () => addLoad(false), { id: "ed-add-load" }) : null,
        usesHeat(p) ? btn("열원 추가", () => addLoad(true), { id: "ed-add-heat" }) : null)),
    F.lockedSection(h, S.locked),
    section("f-uncertainty", () => {
      const n = forces.filter(([, l]) => l.plane).length;
      return n && form.sigma_deg != null ? `σ ${g(form.sigma_deg)}° · 흔들리는 하중 ${n}개` : "고정 방향";
    },
      field("방향 σ", withUnit(sigma, `°, 0–${g(F.MAX_SIGMA_DEG)}`), "f-sigma", wasValue("f-sigma", "방향 σ", () => form.sigma_deg, () => start.sigma_deg, v => v == null ? "없음" : `${g(v)}°`),
        slider("f-sigma", "방향 σ", sigma, 0, F.MAX_SIGMA_DEG, 1), { name: "방향 σ", unit: "°" }),
      planes.length > 4 ? foldRow("f-planes", {}, "하중별 흔들림", () => {
        const all = Object.values(form.loads).filter(l => l.force), n = all.filter(l => l.plane).length;
        return `흔들림 ${n} · 고정 방향 ${all.length - n}`;
      }, planes, false) : planes),
    section("f-settings", () => `최대 반복 ${S.run.max_iter ?? "—"} · 상한 ${g(S.run.max_usd)} USD`,
      field("최대 반복", withUnit(iter, `1–${F.MAX_ITER}`), "f-iter", wasValue("f-iter", "최대 반복", () => S.run.max_iter, () => DEFAULT_ITER), slider("f-iter", "최대 반복", iter, 1, F.MAX_ITER, 1), { name: "최대 반복", unit: "회" }),
      field("비용 상한", withUnit(usd, "USD"), "f-usd", wasValue("f-usd", "비용 상한", () => S.run.max_usd, () => S.budget && isNum(S.budget.job_default_usd) ? S.budget.job_default_usd : S.run.max_usd, v => `${g(v)} USD`),
        slider("f-usd", "비용 상한", usd, F.MIN_CAP_USD, F.MAX_USD, 0.001), { name: "비용 상한", unit: "USD" }),
      limit),
  ].flat(Infinity).filter(Boolean));  // replaceChildren would print an array or null as text
}

function hChoices() {
  const opts = S.bounds ? F.hOptions(S.bounds, S.maxCells) : [];
  if (isNum(S.run.h_mm) && !opts.includes(S.run.h_mm) && !S.bounds) opts.push(S.run.h_mm);
  return opts;
}
// The h list in place: the control itself stays, so a new preview never takes the reader's focus.
function fillH(el) {
  const label = x => S.bounds ? `${x} mm · ${F.cellCount(S.bounds, x).toLocaleString("ko-KR")}셀` : `${x} mm`;
  el.replaceChildren(...hChoices().map(x => h("option", { value: String(x) }, label(x))));
  el.value = String(S.run.h_mm);
  el.disabled = !S.bounds;  // the grid's bounds come with the first preview
  return el;
}
const hSelect = () => fillH(select("f-h", [], "", v => { S.run.h_mm = Number(v); }, "h"));
function refreshH() {
  const el = $("f-h");
  if (!el) return;
  const opts = hChoices();
  if (!opts.includes(S.run.h_mm) && opts.length) {  // the start's h is over the cell cap: the closest allowed
    S.run.h_mm = opts.reduce((a, b) => Math.abs(b - S.run.h_mm) < Math.abs(a - S.run.h_mm) ? b : a);
  }
  fillH(el);
  refreshLive();
}

// ---- head: start, revision, changes, undo ------------------------------------------------------
// Without a draft on screen (none made yet, or the start being switched) there is nothing to
// list, undo or revert: the buttons are off.
function renderHead() {
  // a list that went away with its last change leaves the keyboard on [변경 되돌리기]
  keepFocus(S.root.querySelector(".ed-head"), drawHead, near => $("ed-change-box").hidden ? $("ed-undo") : near);
}
function drawHead() {
  const n = S.draft ? S.changes.length : 0;
  $("ed-rev").textContent = S.rev == null ? "—" : `r${S.rev}`;
  $("ed-changes").textContent = !S.draft ? "" : n ? `출발점과 다른 곳 ${n}개` : "출발점 그대로";
  $("ed-changes").classList.toggle("diff", n > 0);
  for (const id of ["ed-show-changes", "ed-revert"]) $(id).disabled = !n;
  const box = $("ed-change-box"), list = $("ed-change-list");
  list.replaceChildren(...S.changes.map(c => h("li", null,
    h("button", { type: "button", "data-f": "to-" + c.field, onclick: () => goField(F.fieldErrorTarget(c.field)) }, F.changeName(c.field)),
    h("span", { class: "num" }, changeWords(String(c.what))), h("span", { class: "mono" }, c.field))));
  if (!n) box.hidden = true;
  $("ed-show-changes").setAttribute("aria-expanded", String(!box.hidden));
  renderUndo();
}
function renderUndo() {
  // off, yet still there for the keyboard: the last step back must not throw the reader out of the button
  const on = (id, yes) => $(id).setAttribute("aria-disabled", String(!yes));
  on("ed-undo", S.draft && S.hist && (S.local.size || S.hist.canUndo(S.form)));
  on("ed-redo", S.draft && S.hist && !S.local.size && S.hist.canRedo(S.form));
}
// To a field of the form, its fold opened first; f-general is the head's own line.
function goField(id) {
  const at = $(id) || $(id.replace(/-(fix|az)$/, "")) || $("ed-form");
  openFolds(at);
  at.scrollIntoView({ block: "center" });
  const to = at.matches("input, select, summary, button") ? at : (id === "f-uncertainty" && at.querySelector("select")) || at.querySelector("input:not([type=range]), select, summary, button");
  if (to) to.focus({ preventScroll: true });
}
function revert() {  // the start's form as a new revision (revisions are never rewritten)
  if (!S.draft || !S.startForm) return;
  S.form = clone(S.startForm);
  renderForm();
  changed("form", "모든 조건을 출발점으로 되돌렸습니다.");
}
// One step back or forward through this draft's forms, written as a new revision like any edit.
// A number the browser cannot read is no form yet: undo takes that entry away first.
function undoStep(back) {
  if (!S.draft || !S.hist) return;
  if (S.local.size) { if (back) { renderForm(); changed("form", "잘못 적은 값을 지우고 앞의 값으로 되돌렸습니다."); } return; }
  S.hist.record(S.form);
  const now = S.form, form = back ? S.hist.undo() : S.hist.redo();
  if (!form) return;
  S.form = form;
  renderForm();
  changed("form", F.stepText(now, form, back));
}
function turnButton(id, label, keys, d, onclick) {
  const icon = svg("svg", { class: "glyph", viewBox: "0 0 24 24", "aria-hidden": "true" });
  icon.append(svg("path", { d }));
  return h("button", { type: "button", class: "btn quiet-btn icon", id, "aria-disabled": "true", "aria-label": label, title: `${label} (${keys})`, onclick }, icon);
}
function undoKeys(e) {
  if (S.root.hidden || !(e.ctrlKey || e.metaKey) || e.altKey || document.querySelector("dialog[open]")) return;
  const k = keyName(e).toLowerCase(), back = k === "z" && !e.shiftKey;
  if (!back && !(k === "z" && e.shiftKey) && !(k === "y" && !e.shiftKey)) return;
  e.preventDefault();  // the form's own undo, not the text field's: a field is written as it is typed
  undoStep(back);
}

// ---- the start -----------------------------------------------------------------------------------
// The select (f-template) stays the control: the cards press it and show what it holds.
// What each sample start is, by its file name; a start this list does not know shows its facts only.
const START_KO = {
  cantilever: "한쪽 벽에 고정한 보의 끝을 누릅니다.", bridge_deck: "양 끝을 받친 다리에 차량과 바람이 걸립니다.",
  chip_cooler: "칩의 열을 냉각면으로 보냅니다.", heat_sink: "위치가 바뀌는 열원의 열을 양쪽으로 뺍니다.",
  heated_bracket: "무게와 열을 함께 받는 받침입니다.", drone_frame: "추력과 착지 하중을 받는 드론 프레임입니다.",
  shelf_bracket: "벽에 나사로 고정한 선반 받침입니다.", wall_bracket: "벽에 붙인 고리에 물건을 겁니다.",
};
const startFacts = t => [PHYSICS_KO[t.physics] || t.physics, isNum(t.cells) ? `${t.cells.toLocaleString("ko-KR")}셀` : null, t.author === "agent" ? "에이전트 작성" : null].filter(Boolean).join(" · ");
function renderStart() {
  const sel = $("f-template"), t = S.templates.find(x => x.id === sel.value);
  $("ed-start-name").textContent = t ? t.name : "—";
  $("ed-start-facts").textContent = t ? startFacts(t) : "";
  $("ed-pick").disabled = sel.disabled || !S.templates.length;
  for (const c of $("ed-cards").children) c.setAttribute("aria-pressed", String(c.dataset.start === sel.value));
}
function showCards(on) {
  $("ed-cards").hidden = !on;
  $("ed-pick").setAttribute("aria-expanded", String(on));
  // the cards stand under the whole head, so the keyboard goes to them with the reader's eye
  const card = on && ($("ed-cards").querySelector('[aria-pressed="true"]') || $("ed-cards").firstElementChild);
  if (card) card.focus({ preventScroll: true });
}
// Escape closes what the head opened, and the keyboard is back on its button.
function closeOpened(e) {
  if (e.key !== "Escape") return;
  const cards = !$("ed-cards").hidden, list = !$("ed-change-box").hidden;
  const inList = list && (e.target.closest("#ed-change-box") || e.target.id === "ed-show-changes");
  if (cards && !inList) { showCards(false); $("ed-pick").focus(); }
  else if (list) { $("ed-change-box").hidden = true; renderHead(); $("ed-show-changes").focus(); }
  else return;
  e.preventDefault();
}
function buildCards() {
  $("ed-cards").replaceChildren(...S.templates.map(t => h("button", { type: "button", class: "ed-card", "data-start": t.id, "aria-pressed": "false", onclick: () => {
    showCards(false);
    $("ed-pick").focus();
    if (t.id !== $("f-template").value) put("f-template", t.id);
  } }, h("b", null, t.name), START_KO[t.id] ? h("span", null, START_KO[t.id]) : null, h("span", { class: "muted num" }, startFacts(t)))));
}

// ---- the form and the view point at each other ----------------------------------------------------
// The row under the pointer or holding the focus is framed in the view; a press on a framed place
// opens its row. {load: name} or {support: index}.
const pointed = el => {
  const row = el && el.closest && el.closest("[data-load], [data-support]");
  return !row ? null : row.dataset.load != null ? { load: row.dataset.load } : { support: Number(row.dataset.support) };
};
function placesOf(t) {
  const seen = S.preview, sent = S.sentForms[S.rev];
  if (!seen || !sent || !S.sceneDoc) return [];
  if (t.load != null) return F.loadPlaces(sent.loads[t.load], (seen.loads || {})[t.load], S.sceneDoc);
  return F.supportPlaces((seen.supports || [])[t.support], (seen.supports || []).length, S.sceneDoc);
}
// A place's frame on the stage in px: a load's arrow, or a support's patch.
function frameOf(place) {
  const cam = S.viewer.camera, W = S.stage.clientWidth, H = S.stage.clientHeight, pts = [];
  if (place.force) {
    const z = G.sizes(S.sceneDoc), m = Math.hypot(...place.force);
    const far = (place.push === false ? 1 : -1) * (z.gap + z.span * Math.min(1, Math.max(G.ARROW_MIN, z.fmax ? m / z.fmax : 1)));
    pts.push(place.centroid, place.centroid.map((c, i) => c + place.force[i] / m * far));
  } else for (let i = 0; i < 8; i++) pts.push([0, 1, 2].map(k => (i >> k & 1 ? place.hi : place.lo)[k]));
  const at = pts.map(p => cam.position.clone().set(...p).project(cam));
  if (at.some(v => v.z > 1)) return null;  // behind the camera
  const xs = at.map(v => (v.x + 1) / 2 * W), ys = at.map(v => (1 - v.y) / 2 * H), pad = 12;
  const x = Math.min(...xs) - pad, y = Math.min(...ys) - pad;
  return { x, y, w: Math.max(...xs) + pad - x, h: Math.max(...ys) + pad - y };
}
function drawPointed() {
  const box = S.spots, t = S.hover || S.point;
  if (!box) return;
  const frames = t && !S.job && S.viewer && !S.root.dataset.stale ? placesOf(t).map(frameOf).filter(Boolean) : [];
  const name = t && (t.load != null ? t.load : `지지 ${t.support + 1}`);
  box.replaceChildren(...frames.map((f, i) => {
    const el = h("div", { class: "ed-spot" }, i ? null : h("span", null, frames.length > 1 ? `${name}: 조건이 같은 ${frames.length}곳` : name));
    Object.assign(el.style, { transform: `translate(${f.x.toFixed(1)}px, ${f.y.toFixed(1)}px)`, width: `${f.w.toFixed(1)}px`, height: `${f.h.toFixed(1)}px` });
    return el;
  }));
}
function hitAt(e) {  // the smallest frame under the pointer; a place several rows share picks none
  if (S.job || !S.form || !S.viewer || !S.preview) return null;
  const b = S.stage.getBoundingClientRect(), x = e.clientX - b.x, y = e.clientY - b.y;
  let best = null, area = Infinity;
  for (const t of [...Object.keys(S.form.loads).map(load => ({ load })), ...S.form.supports.map((_, support) => ({ support }))]) {
    const places = placesOf(t), f = places.length === 1 ? frameOf(places[0]) : null;
    if (f && x >= f.x && x <= f.x + f.w && y >= f.y && y <= f.y + f.h && f.w * f.h < area) { best = t; area = f.w * f.h; }
  }
  return best;
}
function wirePointing() {
  const form = $("ed-form"), stage = S.stage;
  const set = (key, t) => { if (!F.sameValue(S[key], t)) { S[key] = t; drawPointed(); } };
  form.addEventListener("focusin", e => set("point", pointed(e.target)));
  form.addEventListener("pointerover", e => { if (e.pointerType === "mouse") set("hover", pointed(e.target)); });
  form.addEventListener("pointerleave", () => set("hover", null));
  if (!S.viewer) return;
  S.spots = h("div", { class: "ed-spots", "aria-hidden": "true" });
  stage.append(S.spots);
  S.viewer.controls.addEventListener("change", drawPointed);
  new ResizeObserver(() => requestAnimationFrame(drawPointed)).observe(stage);
  const tell = holdStage();
  let down = null, finger = false;
  stage.addEventListener("pointerdown", e => { down = [e.clientX, e.clientY]; finger = e.pointerType !== "mouse"; }, true);
  stage.addEventListener("pointermove", e => {
    if (e.pointerType !== "mouse" || e.buttons) return;
    const t = hitAt(e);
    stage.classList.toggle("over", !!t);
    set("hover", t);
  });
  stage.addEventListener("pointerleave", () => { stage.classList.remove("over"); set("hover", null); });
  stage.addEventListener("click", e => {  // a press, not the end of a turn
    if (!down || Math.hypot(e.clientX - down[0], e.clientY - down[1]) > 4 || (e.target.closest && e.target.closest("button"))) return;
    if (finger && !holds(stage)) { takeHold(stage, tell); return; }
    const t = hitAt(e);
    if (t) goField(t.load != null ? `f-load-${t.load}` : `f-sup-${t.support}`);
  });
}

// The 3D view under fingers: one scrolls the page, two turn and enlarge; held, one turns and two move
// and enlarge, as in the full window. What to do is said until the reader has done it once.
const HELD_ONCE = "editor.held";
function holdStage() {
  const c = S.viewer.controls, canvas = () => S.viewer.renderer.domElement, { ONE, TWO } = c.touches, DOLLY_ROTATE = 3;  // three.js TOUCH
  const line = h("p", { class: "ed-hold", role: "status" });
  S.stage.append(line);
  const tell = on => {
    canvas().style.touchAction = on ? "none" : "pan-y";
    c.touches = on ? { ONE, TWO } : { ONE: null, TWO: DOLLY_ROTATE };
    if (on) setPref(HELD_ONCE, true);
    line.textContent = on ? "잡았습니다. 밖을 누르면 놓습니다." : pref(HELD_ONCE, false) ? "" : "눌러서 잡거나 두 손가락으로 돌리세요.";
    line.classList.toggle("on", on);
  };
  // two fingers never scroll the page: the browser may take them for its own until told otherwise
  for (const ev of ["touchstart", "touchmove"]) S.stage.addEventListener(ev, e => { if (e.target === canvas() && e.touches.length > 1 && e.cancelable) e.preventDefault(); }, { passive: false });
  tell(false);
  return tell;
}

// ---- the 3D view ---------------------------------------------------------------------------------
const setLayerButtons = info => keepFocus(S.root.querySelector(".v3d-tools"), () => drawLayerButtons(info));
const toStage = () => { if (S.viewer) S.viewer.renderer.domElement.focus({ preventScroll: true }); };
function drawLayerButtons(info) {
  for (const k of LAYERS) {
    const b = $("ed-l-" + k);
    const refused = info && info.refused && info.refused[k];
    b.disabled = !info || !info.has[k] || !!refused;
    b.hidden = !info || !info.has[k];  // nothing of it to show: no dead switch
    b.setAttribute("aria-pressed", String(!!S.viewer && S.viewer.drawn(k)));
    b.title = refused ? `셀이 ${refused.toLocaleString("ko-KR")}개로 너무 많아 그리지 않았습니다.` : "";
  }
}
function arrowDirection() {
  const a = S.viewer && S.viewer.items && S.viewer.items.arrows[0];
  if (!a) return "";
  const d = [0, 1, 2].map(i => a.end[i] - a.start[i]), m = Math.hypot(...d);
  return m > 0 ? JSON.stringify(d.map(c => Number((c / m).toFixed(3)) || 0)) : "";
}
// A picture that failed, said on the stage with its button; `raw`: the browser's own words, behind it.
function stageError(text, raw = "") {
  if (!S.viewer || S.job) return;
  S.viewer.message(text, "err", [retryButton()], raw);
}
async function drawPreview(body, gen, key) {
  if (!S.viewer) return;
  const url = typeof body.scene_url === "string" && body.scene_url.startsWith("/files/") && !body.scene_url.includes("..") ? body.scene_url : null;
  if (!url) { stageError("조건의 그림을 만들지 못했습니다."); return; }
  const done = awaiting("조건의 그림을 불러오는"), res = await getJson(url);
  done();
  if (gen !== S.gen || S.again) return;  // a newer preview or draft owns the view
  if (!res.ok || !res.body) throw Object.assign(new Error(refusal(res)), { res });
  S.sceneDoc = res.body;
  S.sceneKey = key;
  delete S.root.dataset.stale;
  if (S.job) return;  // a job is on the view: the preview waits for [편집 중인 판 보기]
  const info = S.viewer.showScene(res.body, S.refit);
  S.refit = false;
  setLayerButtons(info);
  drawPointed();
}

const sceneKey = (draft, rev, hmm) => `${draft}:${rev}@${hmm}`;
function dropScene() { S.sceneDoc = null; S.sceneKey = null; }

// ---- summary under the view --------------------------------------------------------------------
function renderSummary(body, sent) {
  const el = $("ed-summary");
  if (!body) { el.replaceChildren(); return; }
  const lines = [];
  const grid = body.grid;
  if (grid && Array.isArray(grid.shape)) {
    const loads = Object.entries(body.loads || {}).filter(([, l]) => l && l.kind !== "uniform").map(([n, l]) => F.previewLoadText(n, l));
    const sups = (body.supports || []).map(s => `${s.region} ${s.nodes}`);
    lines.push(h("div", { class: "facts num", id: "ed-grid" }, h("span", null, `격자 ${grid.shape.join("×")} = ${Number(grid.cells).toLocaleString("ko-KR")}셀`),
      h("span", null, `h\u00a0${g(grid.h_mm)}\u00a0mm`), loads.length ? h("span", null, `하중 절점 ${loads.join(" · ")}`) : null, sups.length ? h("span", null, `지지 절점 ${sups.join(" · ")}`) : null));
  }
  const err = body.ok ? null : body.error || {};
  lines.push(h("div", { id: "ed-check", class: body.ok ? "ok" : "bad" },
    "검사: ", body.ok ? "통과" : `${err.field ? err.field + ": " : ""}${F.previewErrorText(err)}`));
  const heat = [];
  for (const [n, l] of Object.entries(body.loads || {})) {
    if (!l) continue;
    if (l.kind === "power" && sent && sent.loads[n] && isNum(sent.loads[n].power_W) && isNum(l.area_mm2) && l.area_mm2 > 0) {
      const w = sent.loads[n].power_W;
      heat.push(`열원 ${n} ${g(w)} W / ${g(l.area_mm2)} mm² = ${(w / l.area_mm2).toPrecision(3)} W/mm²`);
    } else if (l.kind === "uniform" && sent && isNum(sent.delta_T_K)) heat.push(`균일 온도 차 ${g(sent.delta_T_K)} K`);
  }
  if (heat.length) lines.push(h("div", { class: "num", id: "ed-heat" }, heat.join(" · ")));
  if (typeof body.summary === "string" && body.summary) {
    lines.push(h("details", { class: "more" }, h("summary", null, "엔진 요약"), h("pre", { class: "mono" }, body.summary)));
  }
  const open = !!el.querySelector("details[open]");  // the reader's fold survives a new preview
  el.replaceChildren(...lines);
  if (open && el.querySelector("details")) el.querySelector("details").open = true;
}

// ---- money: the cost line and the stop line --------------------------------------------------
// Why the job may not run now: [{text, go?: [label, fn], wait?: true}]. `wait` is only the screen
// catching up with the last edit; it is said in the quiet line, so typing never flashes a warning.
function stopReasons() {
  const out = [], stop = (text, go = null) => out.push({ text, go }), wait = text => out.push({ text, wait: true }), clash = clashes();
  if (!S.draft) stop("편집 중인 초안이 없습니다.");
  // the 3D view shows a job, the form the draft: run only what the view shows (UX-11)
  if (S.job) stop(`지금 3D 보기는 작업 #${Number(S.job.id)}입니다.`, ["편집 중인 판 보기", () => showDraft()]);
  if (S.who && S.who.allowed === false) stop("이 로그인은 편집기로 실행할 수 없습니다.");
  if (S.passkey && Array.isArray(S.passkey.devices) && !S.passkey.devices.length) stop("등록된 패스키가 없습니다.");  // the link to add one is under it
  if (S.local.size) for (const [id, message] of S.local) {
    const name = S.root.querySelector(`label[for="${CSS.escape(id)}"]`);
    stop(sentence((name ? name.textContent + ": " : "") + message), ["그 칸으로", () => goField(id)]);
  } else if (clash.length) stop(`다른 창에서도 바꾼 칸이 있어 저장하지 않았습니다: ${clash.map(c => c.name).join(", ")}.`, ["고르기", () => goField(F.fieldErrorTarget(clash[0].field))]);
  else if (S.version !== S.committed && S.root.dataset.state === "error") stop("화면의 조건이 아직 저장되지 않았습니다." + errorText(), errorGo());
  else if (S.version !== S.committed) wait(waitText("조건을 저장하는 중입니다."));
  const cap = F.capError(S.run.max_usd);
  // without the budget its default cap is missing too: that is no field the reader forgot
  if (!S.budget && !S.budgetError) wait("예산을 확인하는 중입니다.");
  else if (!S.budget) { if (!(S.budgetLost && S.tries && S.tries.offline)) stop(`예산을 확인할 수 없어 실행하지 않습니다: ${sentence(S.budgetError)}`, ["다시 시도", loadBudget]); }
  else if (S.budget.ok === false) stop(sentence(F.stopReason(S.budget, 0, 1)));  // said before the cap: the reader cannot mend it there
  else if (cap) stop(sentence(cap), ["그 칸으로", () => goField("f-usd")]);
  else {
    const why = F.stopReason(S.budget, F.worstCaseUsd(F.timeoutForCap(S.run.max_usd)), S.run.max_usd);
    if (why) stop(sentence(why));
  }
  if (!(Number.isInteger(S.run.max_iter) && S.run.max_iter >= 1 && S.run.max_iter <= F.MAX_ITER)) stop(`최대 반복은 1–${F.MAX_ITER}이어야 합니다.`, ["그 칸으로", () => goField("f-iter")]);
  const key = `${S.rev}@${S.run.h_mm}`;
  if (S.root.dataset.state === "updating") wait(waitText("미리보기를 갱신하는 중입니다."));
  else if (S.draft && !S.clash && !(S.preview && S.preview.ok && S.previewKey === key)) stop(`판 r${S.rev ?? "—"}, h ${g(S.run.h_mm)} mm에서 통과한 미리보기가 없습니다.` + (S.version === S.committed && !S.local.size ? errorText() : ""), S.version === S.committed ? errorGo() : null);
  return out;
}
const errorShown = () => S.root.querySelector(".ed-form .ferr:not([hidden]):not(#f-usd-err), .ed-head .ferr:not([hidden])");
// (With the whole server lost the band over the view has said it: app.js serverLost.)
// The reason shown at a field, once more as a sentence: its Korean line, not the engine's under it.
const errorText = () => { const e = errorShown(); return e && !(S.tries && S.tries.offline && serverLost()) ? " " + sentence(errorLine(e)) : ""; };
const errorGo = () => S.tries ? ["다시 시도", retryNow] : errorShown() ? ["이유 보기", goError] : null;
function goError() { const e = errorShown(); if (e) goField(e.id.replace(/-err$/, "")); }
// The job these very conditions already are, or null: an edit, saved or not, makes them others.
const sameJob = () => S.draft && S.version === S.committed && !S.local.size ? R.sameRun(S.jobs, S.draft.id, S.rev, S.run) : null;
// Said in the run box: what was just paid for is the first thing there, and the button, still there,
// is another run and no longer the loudest thing.
function drawSameJob(j) {
  const box = $("ed-queued"), run = $("ed-run"), key = j ? j.id + j.state : "";
  if ((box.dataset.key || "") === key) return;  // the link in it keeps the focus
  box.dataset.key = key;
  box.hidden = !j;
  box.replaceChildren(...(j ? [h("b", null, R.sameRunText(j)), " ", h("button", { type: "button", class: "undo", "data-f": "see-job", onclick: () => focusJob(j.id) }, "작업 보기")] : []));
  run.textContent = j ? "확인하고 한 번 더 실행" : "확인하고 실행";
  run.classList.toggle("primary", !j);  // these conditions are a job already
}
function updateCost() {
  const bar = $("ed-runbar"), run = $("ed-run");
  if (!bar) return;
  // a run button that goes off under the keyboard leaves it on its box and takes it back when it is on again
  if (document.activeElement === run) S.waitRun = true;
  keepFocus(bar, drawRunBar, () => run.disabled ? bar : run);
  if (S.waitRun && !run.disabled) { if (document.activeElement === bar) run.focus({ preventScroll: true }); S.waitRun = false; }
  tell();
}
function drawRunBar() {
  const cost = $("ed-cost"), stop = $("ed-stop"), run = $("ed-run"), ready = $("ed-ready");
  const same = sameJob();
  drawSameJob(same);
  cost.textContent = isNum(S.run.max_usd) ? F.costLine(S.run.max_usd, S.budget) : S.budget ? "최대 비용 — · 비용 상한을 적어 주세요" : "최대 비용 — · 남은 예산 —";
  drawMoney();
  const why = stopReasons(), stops = why.filter(r => !r.wait);
  run.disabled = why.length > 0;
  stop.hidden = !stops.length;
  ready.hidden = stops.length > 0;
  ready.textContent = why.length ? why[0].text : same ? "한 번 더 실행하면 같은 조건을 다시 계산하고 비용도 따로 듭니다." : `판 r${S.rev}의 조건으로 실행할 수 있습니다.`;
  const text = JSON.stringify(stops.map(r => [r.text, r.go && r.go[0]]));
  if (stop.dataset.key === text) return;  // the same reasons: a button in the list keeps the focus
  stop.dataset.key = text;
  stop.replaceChildren(...(stops.length ? [h("b", null, "지금은 실행할 수 없습니다"), h("ul", null, stops.map(r => h("li", null, r.text, " ",
    !r.go ? null : r.go[0] === "다시 시도" ? retryButton(r.go[1]) : h("button", { type: "button", class: "undo", "data-f": "go-" + r.go[0], onclick: r.go[1] }, r.go[0]))))] : []));
}
// The editor's cap as cells: what is spent or held, then what this job could take at most.
function drawMoney() {
  const box = $("ed-money"), b = S.budget;
  let worst = null;
  try { worst = F.worstCaseUsd(F.timeoutForCap(S.run.max_usd)); } catch (e) { /* the reasons say it */ }
  const on = !!(b && b.ok && isNum(b.editor_cap_usd) && b.editor_cap_usd > 0 && worst != null);
  box.hidden = !on;
  if (!on) return;
  const share = v => Math.max(0, Math.min(100, v / b.editor_cap_usd * 100)), used = share(b.editor_used_usd + b.editor_reserved_usd);
  box.children[0].style.width = `${used}%`;
  box.children[1].style.width = `${Math.min(100 - used, share(worst))}%`;
  box.setAttribute("aria-label", `편집기 상한 ${b.editor_cap_usd.toFixed(2)} USD 중 ${(b.editor_used_usd + b.editor_reserved_usd).toFixed(3)} USD 사용·예약, 이번 실행 최대 ${worst.toFixed(3)} USD`);
}
async function loadBudget() {
  const seq = ++S.budgetSeq, res = await getJson("/api/editor/budget");
  if (seq !== S.budgetSeq) return;  // asked again meanwhile
  clearTimeout(S.budgetRetry);
  const got = res.ok && res.body;
  S.budget = got ? res.body : null;
  S.budgetLost = !!res.offline;
  S.budgetError = got ? null : F.failureText(res, everyText(JOBS_MS));
  if (!got) S.budgetRetry = setTimeout(loadBudget, JOBS_MS);  // the run waits for it: sooner than BUDGET_MS
  if (S.run.max_usd == null && S.budget && isNum(S.budget.job_default_usd)) {
    S.run.max_usd = S.budget.job_default_usd;
    const usd = $("f-usd");
    if (usd && usd.value === "") put("f-usd", S.run.max_usd);
  }
  refreshLive();
  updateCost();
}
function confirmRun() {
  // The confirm window (summary, digest typed by hand, passkey) takes the event (openConfirm);
  // without it the button says so and stays here.
  const detail = { draft: S.draft && S.draft.id, rev: S.rev, run: { ...S.run }, preview: S.preview };
  const taken = !S.root.dispatchEvent(new CustomEvent("editor-confirm", { detail, cancelable: true }));
  if (taken) return;
  $("ed-stop").hidden = false;
  delete $("ed-stop").dataset.key;
  $("ed-stop").textContent = "확인 창을 열 수 없습니다. 페이지를 새로 고친 뒤 다시 눌러 주세요.";
}

// ---- revision and preview ----------------------------------------------------------------------
const schedule = F.debounce(() => commit(), F.DEBOUNCE_MS);

// kind "form": a new revision then a preview; "h": a preview at another h; "run": money only.
// `lead`: what an undo brought back, said at once; the outcome follows (tell).
function changed(kind, lead = "") {
  if (!S.draft) return;  // between starts: there is no form to save
  const late = !!(kind === "form" && S.kept && S.kept.ok);
  if (kind === "form") { S.version++; outdateKept(); keepEdit(); } else keepRun();
  if (kind !== "run") S.tries = null;  // an edit is its own try
  if (kind === "run" && S.heldLocal && !S.local.size) kind = "h";  // what a number in the run settings held up goes on
  if (kind === "form" && S.asked) renderKept();  // the reader went on with this draft
  S.owed = "";
  S.lead = [lead, late ? "보내지 못했던 변경은 이제 되살릴 수 없습니다." : ""].filter(Boolean).join(" ");
  S.leadUntil = S.lead ? performance.now() + SAID.ms : 0;
  if (S.lead) said(S.lead);
  if (kind === "form" || kind === "h") {
    clearTimeout(S.commitRetry);  // the commit this schedules is the retry
    setState("updating");
    schedule();
  }
  refreshLive();
  renderUndo();
  updateCost();
}

async function commit() {
  if (S.busy) { S.again = true; return; }  // one at a time: a revision's base is the last one written
  S.busy = true;
  S.offline = null;
  clearTimeout(S.commitRetry);
  try {
    do { S.again = false; await commitOnce(); } while (S.again);
  } catch (e) {  // a bug, never a silent "갱신 중"
    console.error("editor", e);
    errorAt(null, "편집기 오류: " + ((e && e.message) || e));
    setState("error");
  } finally {
    S.busy = false;
    refreshLive();  // an error's mark on its step
    // only for the draft still on screen: a start chosen meanwhile has left the old one
    if (S.offline !== null && S.offline === S.gen && S.draft) retryCommit();
    updateCost();
  }
}

// One form as a new revision; true when it was written. `keepalive`: the request outlives the page
// (a tab closed, a reload). One at a time, whoever asks: S.writing is the one on its way.
function writeRevision(gen) {
  return S.writing || (S.writing = sendRevision(gen).finally(() => { S.writing = S.writingForm = null; }));
}
// Nothing to lose any more: the start asked for meanwhile, if any, opens.
function stays() {
  if (S.asked) openStart(S.asked);
  return !S.asked;
}
async function sendRevision(gen) {
  for (let turn = 0; turn < 5; turn++) {
    if (S.clash && holdClash()) return false;
    const version = S.version, sent = S.writingForm = clone(S.form);
    S.hist.record(sent);
    // the other window's revision taken as it is needs no revision of its own
    if (S.adopted && !F.formDiff(S.sentForms[S.rev], sent).length) { saved(version); return stays(); }
    const done = awaiting("조건을 저장하는");
    const res = await postJson(draftUrl("revisions"), { base_rev: S.rev, form: sent }, { keepalive: true });
    done();
    if (gen !== S.gen) return false;
    if (res.status === 409 && res.body && Number.isInteger(res.body.latest)) {
      if (!(await catchUp(gen))) return false;
      continue;
    }
    if (res.status !== 201 || !res.body) {
      if (F.maybeDone(res)) S.unsure = [...S.unsure, sent].slice(-5);  // it may have arrived all the same
      keepEdit();
      failed(res, res.body && res.body.field);
      return false;
    }
    S.rev = res.body.rev;
    S.changes = Array.isArray(res.body.changes) ? res.body.changes : [];
    S.sentForms[S.rev] = sent;
    saved(version);
    return stays();
  }
  failed({ status: 409, body: { error: "다른 창이 이 초안을 계속 바꾸고 있어 저장하지 못했습니다." } });
  return false;
}
function saved(version) {
  S.committed = version;
  S.writingForm = null;
  S.unsure = [];
  S.adopted = false;
  S.tries = null;
  clearErrors();
  setState("updating");  // the preview follows
  keepEdit();
  renderHead();
}

// ---- one draft in two windows --------------------------------------------------------------------
// The draft went on without this window (its revision is refused with 409, or the page came back): the
// newer revision is fetched and compared with the form both began with and the one here (F.mergeForms).
// What only the other window changed comes into the form, and one sentence says it; what both changed is
// the reader's to decide, at its field, and nothing is saved until then. True when saving may go on.
async function catchUp(gen) {
  const res = await getJson(draftUrl());
  if (gen !== S.gen) return false;
  if (!res.ok || !res.body || !res.body.form) { failed(res, null); return false; }
  if (S.local.size) { S.heldLocal = true; setState("error"); return false; }  // a number half typed is never drawn over
  return takeRevision(res.body);
}
function takeRevision(d) {
  const latest = Math.max(...d.revisions.map(r => r.rev)), base = S.sentForms[S.rev], theirs = d.form, sent = S.unsure;
  const got = F.mergeForms(base, theirs, S.form, sent), moved = F.formDiff(S.form, got.form);
  S.hist.record(S.form);
  // a step back takes this window's own change away, never the other's
  S.hist.rebase(f => {
    const step = F.mergeForms(base, theirs, f, sent);
    return step.clashes.reduce((x, c) => F.takeTheirs(x, theirs, c.key), step.form);
  });
  const keys = [...new Set([...(S.clash ? S.clash.keys : []), ...got.clashes.map(c => c.key)])];
  S.rev = latest;
  S.sentForms[latest] = clone(theirs);
  S.changes = d.changes || [];
  S.unsure = [];
  S.adopted = true;
  S.clash = keys.length ? { form: clone(theirs), keys } : null;
  if (!S.clash) { S.tries = null; setState("updating"); }  // the server is there, and saving goes on
  if (moved.length) {
    const at = document.activeElement, typed = at && at.type === "number" ? at.value : null;
    S.form = got.form;
    renderForm();
    const now = typed && $(at.id);
    if (now && now !== at && Number(now.value) === Number(typed)) now.value = typed;  // "0.40" under the reader's fingers stays "0.40"
    note(F.movedText(moved));
  }
  keepEdit();
  renderHead();
  return !(S.clash && holdClash());
}
// The page was away (asleep, behind another window, without its server): did the draft go on elsewhere?
async function lookAgain() {
  if (!S.draft || S.busy || S.clash || S.version !== S.committed) return;  // an edit on its way finds out by itself
  S.lookedAt = Date.now();
  const gen = S.gen, res = await getJson(draftUrl());
  if (gen !== S.gen || S.busy || S.version !== S.committed || !(res.ok && res.body && res.body.form)) return;
  if (Math.max(...res.body.revisions.map(r => r.rev)) <= S.rev) return;
  takeRevision(res.body);
  setState("updating");
  await commit();  // nothing to write: the preview of the revision taken over
}
// The server is back, or the reader asked for everything anew: whatever the editor shows is asked for
// at once, and what waited for its retry goes. Resolves when all of it has answered.
function renew() {
  const work = [loadBudget(), loadPasskey(), loadJobs()];
  if (!S.draft && S.startAgain) { clearTimeout(S.startRetry); work.push(S.startAgain()); }
  else if (S.tries) work.push(retryNow());
  else work.push(lookAgain());
  return Promise.all(work);
}
const clashes = () => S.clash ? F.openClashes(S.clash.keys, S.clash.form, S.form) : [];
// The fields both windows changed, each with both values and the two ways on; false when none is left.
function holdClash() {
  const open = clashes();
  S.clash = open.length ? { ...S.clash, keys: open.map(c => c.key) } : null;
  if (!S.clash) return false;
  clearErrors();
  for (const c of open) {
    const id = F.fieldErrorTarget(c.field), box = $(id + "-err") || $((c.key.startsWith("supports") ? "f-supports" : "f-loads") + "-err");
    const settle = theirs => () => {
      if (theirs) S.form = F.takeTheirs(S.form, S.clash.form, c.key);
      S.clash.keys = S.clash.keys.filter(k => k !== c.key);
      if (theirs) renderForm();
      if (!holdClash()) clearErrors();
      changed("form", `${F.withObject(c.name)} ${F.withTo(theirs ? c.theirs : c.mine)} 정했습니다.`);
      goField(id);
    };
    const pick = (text, value, theirs) => h("button", { type: "button", class: "undo", "data-f": `clash-${c.key}-${theirs ? "theirs" : "mine"}`, "aria-label": `${c.name}: ${text}, ${value}`, onclick: settle(theirs) }, text);
    box.append(`${c.name}: 다른 창에서는 ${c.theirs}, 이 창에서는 ${c.mine}입니다. 고르면 저장합니다.\n`, pick("이 창의 값으로", c.mine, false), " ", pick("다른 창의 값으로", c.theirs, true), "\n");
    box.classList.add("clash");
    box.hidden = false;
    openFolds(box);
  }
  setState("error");
  return true;
}
// One sentence about what happened to the draft, in its head until it is closed or the draft is left;
// `again`: what the button after it tries once more.
function note(text, again = null) {
  const box = $("ed-moved");
  box.hidden = !text;
  box.replaceChildren(...(text ? [h("span", null, text, again ? [" ", retryButton(again)] : null), closeButton(() => { note(""); $("ed-pick").focus({ preventScroll: true }); }, { title: "닫기" })] : []));
  if (!text) return;
  S.lead = text;
  S.leadUntil = performance.now() + SAID.ms;
  said(text);
  const at = box.getBoundingClientRect();
  if (at.bottom < 0 || at.top > innerHeight) toast(text);  // the head is out of sight
}

// ---- an edit that is not saved yet ---------------------------------------------------------------
// Kept in this browser, under its draft, from the key press to the server's 201: whatever ends the
// page in between, the edit is offered when the draft is opened again (F.keptEdit), never applied
// by itself. {base: the revision it was made on, from: that revision's form, form, via: the form of a
// request whose answer is not here, by: the page that keeps it}.
const PAGE = Math.random().toString(36).slice(2);
function keepEdit() {
  try {
    let own = null;
    try { own = JSON.parse(localStorage.getItem(KEPT + S.draft.id)); } catch (e) { /* no record */ }
    if (S.version !== S.committed) localStorage.setItem(KEPT + S.draft.id, JSON.stringify({ base: S.rev, from: S.sentForms[S.rev], form: S.form, via: S.writingForm || S.unsure.at(-1) || null, by: PAGE }));
    else if (!own || !own.by || own.by === PAGE) localStorage.removeItem(KEPT + S.draft.id);  // another window's edit is not ours to drop
  } catch (e) { /* private mode */ }
}
function dropKept(draft) {
  try { localStorage.removeItem(KEPT + draft); } catch (e) { /* private mode */ }
}
function readKept(d) {
  let kept = null;
  try { kept = F.keptEdit(JSON.parse(localStorage.getItem(KEPT + d.id)), d); } catch (e) { kept = null; }
  if (!kept) dropKept(d.id);
  return kept;
}
// The run settings of a draft are no part of its revisions: kept in this browser, what differs from the defaults.
const defaultUsd = () => S.budget && isNum(S.budget.job_default_usd) ? S.budget.job_default_usd : null;
function keepRun() {
  const r = S.run, own = {};
  if (r.h_mm !== S.startH) own.h_mm = r.h_mm;
  if (r.max_iter !== DEFAULT_ITER) own.max_iter = r.max_iter;
  if (r.max_usd !== defaultUsd()) own.max_usd = r.max_usd;
  try {
    if (Object.keys(own).length) localStorage.setItem(RUN_KEPT + S.draft.id, JSON.stringify(own));
    else localStorage.removeItem(RUN_KEPT + S.draft.id);
  } catch (e) { /* private mode */ }
}
function readRun(draft) {
  let r = null;
  try { r = JSON.parse(localStorage.getItem(RUN_KEPT + draft)); } catch (e) { r = null; }
  return F.keptRun(r, S.budget ? S.budget.job_max_usd : undefined);
}
// Leaving, or the tab put away: what waits for the debounce, the retry or a preview goes out now.
function sendNow() {
  if (!S.draft || S.version === S.committed || S.local.size || S.writing) return;
  schedule.cancel();
  if (!S.busy) { commit(); return; }
  S.again = true;  // a preview is on its way: the loop previews the new revision after it
  writeRevision(S.gen);
}
// The conditions moved on without the kept edit: it would overwrite what was typed since.
function outdateKept() {
  if (!S.kept || !S.kept.ok) return;
  S.kept.ok = false;
  renderKept();
}
// A value as a list of changes shows it: a number stays with its unit (shell.js unparted) and with its axis.
const changeWords = text => unparted(text).replace(/\b([xyz]) (?=[\u2212\d])/g, "$1\u00a0");
const changeList = changes => h("ul", { class: "changes" }, changes.map(c => h("li", null, h("span", null, c.name), h("span", { class: "num" }, changeWords(`${c.from} → ${c.to}`)))));
function renderKept() {
  S.asked = null;
  const box = $("ed-kept"), k = S.kept;
  box.hidden = !k;
  if (!k) { box.replaceChildren(); return; }
  const done = () => { S.kept = null; renderKept(); $("ed-pick").focus({ preventScroll: true }); };
  box.replaceChildren(
    h("p", null, h("b", null, `보내지 못한 변경 ${k.changes.length}개가 있습니다`), " ", k.ok && k.moved ? "그 뒤에 이 초안이 다른 창에서도 바뀌었습니다. 되살리면 지금의 초안에서 아래 값만 바뀝니다."
      : k.ok ? "지난번에 저장되기 전에 화면이 닫혔거나 연결이 끊겼습니다."
      : "그 뒤에 이 초안의 조건이 바뀌어 되살릴 수 없습니다. 필요하면 아래 값을 보고 직접 고쳐 주세요."),
    changeList(k.changes),
    h("div", { class: "acts" },
      k.ok ? btn("되살리기", () => { S.form = clone(k.form); S.kept = null; renderForm(); changed("form"); done(); }) : null,
      btn("버리기", () => { if (k.ok) dropKept(S.draft.id); done(); }, { quiet: true })));
}

async function commitOnce() {
  if (!S.draft) return;  // a new start is on its way; nothing is saved to the one left
  const gen = S.gen;  // a new draft (another start) makes every answer of the old one stale
  if (!S.tries) clearErrors();  // what is being tried again stands until the answer
  for (const [id, message] of S.local) localError(id, message);
  S.heldLocal = S.local.size > 0;
  if (S.local.size) { setState("error"); return; }
  if (S.writing) await S.writing;  // sent by sendNow meanwhile
  if (gen !== S.gen) return;
  if (S.version !== S.committed) {
    if (!(await writeRevision(gen))) return;
    if (S.again) return;  // the form moved on meanwhile: preview the next revision instead
  }
  await previewOnce(gen);
}

async function previewOnce(gen) {
  const rev = S.rev, hmm = S.run.h_mm, key = `${rev}@${hmm}`;
  const done = awaiting("조건 미리보기를 만드는");
  const res = await postJson(draftUrl("revisions", String(rev), "preview"), isNum(hmm) ? { h_mm: hmm } : {}, { limit: F.PREVIEW_LIMIT_MS });
  done();
  if (S.again || gen !== S.gen) return;
  if (!res.ok || !res.body) {
    failed(res, res.body && res.body.field);
    return;
  }
  const body = res.body;
  S.tries = null;
  clearErrors();
  S.preview = body;
  S.previewKey = key;
  if (body.grid && Array.isArray(body.grid.bounds_mm)) {
    S.bounds = body.grid.bounds_mm;
    if (!isNum(S.run.h_mm)) S.run.h_mm = body.grid.h_mm;
    if (!isNum(S.startH)) S.startH = S.run.h_mm;
    refreshH();
  }
  renderSummary(body, S.sentForms[rev] || S.form);
  if (!body.ok) {
    const e = body.error || {};
    // no word of the engine about the scene: the preview itself broke off or took too long
    if (!body.schema && !e.field) { failed({ status: 500, body: { error: F.previewErrorText(e) } }, null, SLOW_RETRY_MS); return; }
    errorAt(e.field, F.previewErrorText(e));
    setState("error");
    return;
  }
  try {
    await drawPreview(body, gen, sceneKey(S.draft.id, rev, hmm));
    if (gen !== S.gen) return;
  } catch (e) {
    if (gen !== S.gen) return;
    const lost = e && e.res;
    setState("error");
    if (lost) retryLater(RETRY_MS, lost);
    stageError(lost ? `조건의 그림을 불러오지 못했습니다. ${F.failureText(lost, everyText(RETRY_MS))}` : "조건을 그리지 못했습니다.", lost ? "" : (e && e.message) || String(e));
    return;
  }
  if (S.again) return;
  S.root.dataset.rev = String(rev);
  S.root.dataset.arrow = arrowDirection();
  setState("ready");
}

// ---- a draft -----------------------------------------------------------------------------------
// The address names the draft on screen. Only while the editor is shown: a draft may arrive after the
// reader went on to another view.
function showAddress() {
  if (S.draft && VIEW === "editor") viewAddress("#editor=" + encodeURIComponent(S.draft.id));
}
// `opened`: a draft made before, with settings of its own; a new start goes on with those in the form.
function useDraft(d, opened = false) {
  S.gen++;
  S.draft = d;
  const revs = (d.revisions || []).map(r => r.rev);
  S.rev = revs.length ? Math.max(...revs) : 1;
  S.form = clone(d.form);
  S.startForm = clone(d.start_form || d.form);
  S.designList = !!d.design_list;
  S.locked = Array.isArray(d.locked) ? d.locked : [];  // read-only conditions: shown, never sent
  S.changes = d.changes || [];
  S.sentForms = { [S.rev]: clone(d.form) };
  S.version = S.committed = S.starts = 0;
  S.startAgain = null;
  S.clash = S.tries = null; S.unsure = []; S.adopted = false;
  note("");
  S.kept = readKept(d);
  S.hist = F.formHistory(S.form);
  S.open = null;
  S.hover = S.point = null;
  S.preview = null; S.previewKey = null; S.bounds = null; S.refit = true;
  dropScene();
  const t = S.templates.find(x => x.id === d.template);
  S.run.h_mm = S.startH = t && isNum(t.h_mm) ? t.h_mm : null;
  const own = readRun(d.id);
  if (own.h_mm != null && S.startH != null) S.run.h_mm = own.h_mm;
  S.run.max_iter = own.max_iter ?? (opened ? DEFAULT_ITER : S.run.max_iter);
  S.run.max_usd = own.max_usd ?? (opened ? defaultUsd() : S.run.max_usd);
  keepRun();
  $("f-template").value = d.template;
  renderStart();
  showAddress();
  try { localStorage.setItem(LAST_DRAFT, d.id); } catch (e) { /* private mode */ }
  renderHead();
  renderKept();
  renderForm();
  renderSummary(null);
  const at = S.templates.find(x => x.id === d.template);
  S.owed = `${F.withObject(at ? at.name : "초안")} 열었습니다.` + (S.kept ? ` 보내지 못한 변경 ${S.kept.changes.length}개가 있습니다.` : "");
  setState("updating");
  commit();  // r<n> is already written: just its preview
}

// An address of a draft, typed or followed while the editor is open (or Back to one): that draft. The one
// on screen stays until the other is here; its unsaved edit goes out and is kept, as on leaving the page.
// An address of a template starts from it, as its card does.
function followAddress() {
  if (VIEW !== "editor" || !S.templates.length) return;  // begin() reads the address itself
  let id = "";
  try { id = decodeURIComponent(location.hash.replace(/^#editor=?/, "")); } catch (e) { /* no address */ }
  const start = S.templates.find(t => t.id === id);
  if (S.who.allowed === false) showAddress();
  else if (start) followStart(start);
  else if (DRAFT_ID.test(id) && !(S.draft && S.draft.id === id)) openDraft(id);
  else showAddress();
}
async function followStart(start) {
  showAddress();  // the draft on screen until the start is there: a reload asks for no second one
  if (S.draft && S.draft.template === start.id && !S.changes.length && S.version === S.committed) return;  // it is this start
  const ask = ++S.asking;
  sendNow();
  if (S.writing) await S.writing;
  if (ask !== S.asking || VIEW !== "editor") return;
  // what the draft on screen holds and the server still does not have
  const lost = S.draft && S.version !== S.committed ? F.formDiff(S.sentForms[S.rev], S.form) : [];
  if (lost.length) askStart(start, lost); else openStart(start);
}
function openStart(start) {
  $("f-template").value = start.id;
  startFrom(start.id);
}
// Asked in the place of the edits kept from an earlier visit, which come back when the answer is no.
function askStart(start, changes) {
  const box = $("ed-kept"), no = btn("취소", () => { renderKept(); $("ed-pick").focus({ preventScroll: true }); }, { quiet: true });
  S.asked = start;
  box.hidden = false;
  box.replaceChildren(h("p", null, h("b", null, `보내지 못한 변경 ${changes.length}개가 있습니다`), ` ${F.withObject(start.name)} 열면 이 변경은 저장되지 않습니다.`),
    changeList(changes), h("div", { class: "acts" }, btn("출발점 바꾸기", () => openStart(start)), no));
  box.scrollIntoView({ block: "center" });
  no.focus({ preventScroll: true });
}
async function openDraft(id) {
  const ask = ++S.asking, res = await getJson("/api/editor/drafts/" + encodeURIComponent(id));
  if (ask !== S.asking) return;
  if (!(res.ok && res.body && res.body.form)) {
    if (res.status === 404) note("주소의 초안을 찾지 못해 열지 않았습니다.");
    else note(`주소의 초안을 열지 못했습니다. ${refusal(res, "")}`, () => openDraft(id));
    showAddress();
    return;
  }
  sendNow();
  schedule.cancel();
  clearTimeout(S.commitRetry);
  clearTimeout(S.startRetry);
  S.startError = null;
  delete S.root.dataset.stale;
  useDraft(res.body, true);
  showDraft();  // the picture and the job of the draft left go with it
}

// Something in the form's place: the keyboard leaves what stood there for the start's button.
const drawInForm = (...what) => keepFocus($("ed-form"), () => $("ed-form").replaceChildren(...what.filter(Boolean)), () => $("ed-pick").disabled ? $("ed-form") : $("ed-pick"));
// A new draft from `template`. The draft on screen is left at once: its pending edit and commit
// retry are dropped and its form is taken away, so nothing more is saved to it, even while the
// new draft cannot be made yet.
async function startFrom(template) {
  S.gen++;
  S.asking++;
  S.startError = null;
  const gen = S.gen;
  schedule.cancel();
  clearTimeout(S.commitRetry);
  clearTimeout(S.startRetry);
  if (S.draft) {
    S.draft = null;
    S.form = null;
    S.rev = null;
    S.changes = [];
    S.preview = null;
    S.local.clear();
    S.live = [];
    S.hover = S.point = null;
    S.kept = S.clash = null;  // still in the browser, for when that draft is opened again
    note("");
    renderKept();
    renderHead();
    drawPointed();
    // what the view and the summary show is the start left: marked stale until the new preview
    S.root.dataset.stale = "true";
    dropScene();
    if (S.viewer && !S.job) S.viewer.message(`이전 출발점의 조건입니다. 새 출발점(${template})을 불러오는 중입니다.`, "note");
  }
  renderStart();
  S.owed = "";
  drawInForm(h("p", { class: "muted note", id: "ed-switching" }, `출발점(${template})을 불러오는 중입니다.`), skeletonLines(6));
  setState("updating");
  S.tries = null;
  clearErrors();
  const done = awaiting(`출발점(${template})을 불러오는`), res = await postJson("/api/editor/drafts", { template });
  done();
  if (gen !== S.gen) return;
  if (res.status !== 201 || !res.body) {
    // A start that never reached the server is asked for again soon. After an error or no answer in time
    // the draft may be there all the same, and each one more pushes an old draft out (max_drafts): seldom,
    // and only MOST_STARTS times.
    const refused = !F.triesAgain(res), soon = res.offline && !F.gaveUp(res), more = !refused && (soon || ++S.starts < MOST_STARTS);
    const ms = soon ? RETRY_MS : SLOW_RETRY_MS, text = refused || !more ? refusal(res, "") : F.failureText(res, everyText(ms));
    errorAt(res.body && res.body.field || "template", text);
    setState("error");
    // never "불러오는 중" for good, in the form or the 3D view: the reason and a way to try again
    const why = `출발점(${template})을 불러오지 못했습니다${refused ? ":" : "."} ${text}`;
    drawInForm(h("p", { class: "muted note", id: "ed-switching" }, why), btn("다시 시도", () => startFrom(template), { id: "ed-start-again" }));
    updateCost();
    S.startError = { text: (S.root.dataset.stale ? "이전 출발점의 조건입니다. 새 " : "") + why, kind: res.offline ? "note" : "err" };
    if (S.viewer && !S.job) S.viewer.message(S.startError.text, S.startError.kind);
    if (more) retryStart(() => { if (gen === S.gen) startFrom(template); }, ms);
    return;
  }
  useDraft(res.body);
}


// ---- passkey: the enrolled devices in the head, a band for 7 days after a new one -----------------
const when = F.localTime;
async function loadPasskey() {
  const res = await getJson("/api/editor/passkey");
  const el = $("ed-passkey"), band = $("ed-banner");
  if (!res.ok || !res.body || !Array.isArray(res.body.devices)) {
    el.textContent = `등록된 패스키를 불러오지 못했습니다. ${F.failureText(res, everyText(JOBS_MS))}`;
    clearTimeout(S.passRetry);
    S.passRetry = setTimeout(loadPasskey, JOBS_MS);
    return;
  }
  S.passkey = res.body;
  const devs = res.body.devices;
  el.textContent = devs.length
    ? "패스키 " + devs.map(d => d.name).join(", ") : "등록된 패스키 없음";
  $("ed-enroll").textContent = devs.length ? "다른 기기 등록" : "패스키 등록";
  el.title = devs.map(d => `${d.name}: ${when(d.created_at)} 등록`).join("\n");
  const text = F.newDeviceBand(devs, res.body.banner);
  band.hidden = !text;
  band.textContent = text || "";
  updateCost();
}

// ---- the confirm window --------------------------------------------------------------------------
// What the window and the job list word and measure (no check of the run path): editor-run.js.
import * as R from "./editor-run.js";
const cfEl = () => $("confirm");
function cfState(state) { cfEl().dataset.state = state; }
function cfMsg(text, kind, raw = "") {  // raw: the browser's own words, folded behind the sentence
  clearTimeout(S.cfSlow);
  const m = $("cf-msg"), key = JSON.stringify([text || "", raw]);
  m.className = "cf-msg" + (kind ? " " + kind : "");
  if (m.dataset.key === key) return;  // tried again with the same answer: not said twice
  m.dataset.key = key;
  m.replaceChildren(text || "", ...(raw ? [" ", h("details", null, h("summary", null, "원문"), h("code", { class: "mono" }, raw))] : []));
}
// A wait says what it waits for, and after SLOW_MS until when.
function cfWait(text, slow) {
  cfMsg(text);
  S.cfSlow = setTimeout(() => cfMsg(slow), SLOW_MS);
}
// The look of the window: the reader's one next step (data-step) and how far they have read. It
// follows the state the checks below set and decides nothing itself.
function cfPaint() {
  const dlg = cfEl(), c = S.cf, st = dlg.dataset.state, box = $("cf-scroll");
  const live = !!(c && c.body), read = live && dlg.dataset.unlocked === "true";
  if (live) c.seen = Math.max(c.seen || 0, box.scrollTop + box.clientHeight);
  const pct = live ? R.readPercent(c.seen, box.scrollHeight, read) : 0;
  $("cf-read-bar").firstElementChild.style.width = pct + "%";
  $("cf-read-bar").setAttribute("aria-valuenow", String(pct));
  $("cf-read").textContent = pct + "%";
  const step = st === "error" || st === "looking" || (c && c.expired) ? "again" : !live ? "wait" : !read ? "read"
    : F.typedOk($("cf-typed").value, c.body.digest) ? "key" : "type";
  dlg.dataset.step = step;
  const order = ["read", "type", "key"], at = order.indexOf(step);
  for (const li of dlg.querySelectorAll(".cf-steps li")) {
    const i = order.indexOf(li.dataset.s);
    li.dataset.now = i === at ? "true" : i < at ? "done" : "false";
    i === at ? li.setAttribute("aria-current", "step") : li.removeAttribute("aria-current");
  }
}
// The one button under a message does what the message says (R.ACTS). After a refusal the focus stands on it;
// `quiet`: the reader is still at work in the window, or it is only tried again.
function cfNext(act, quiet = false) {
  const b = $("cf-again");
  b.dataset.act = act;
  b.textContent = R.ACTS[act];
  b.hidden = false;
  if (!quiet) b.focus({ preventScroll: true });
}
// The server's words as a sentence, what to do about them, and the button that does it.
function cfRefused(res, quiet = false) {
  const { text, act } = R.nextStep(res), again = everyText(RETRY_MS);
  cfState("error");
  cfMsg([sentence(refusal(res, again)), text, res.status >= 500 ? again : ""].filter(Boolean).join(" "), "err");
  cfNext(act, quiet);
  cfGoOk();
}
function cfAct() {
  const act = $("cf-again").dataset.act;
  if (act === "close") cfClose();
  else if (act === "jobs") cfLeave(focusJobs);
  else if (act === "enroll") location.assign($("ed-enroll").href);
  else if (act === "spend") { cfClose(); goTo("spend"); $("view-title").focus({ preventScroll: true }); }
  else if (S.cf) requestChallenge(S.cf);
}
// Closes the window and stands on a place of the page. The window's history entry goes a moment later, and
// the browser scrolls back to where it was made: once more then.
function cfLeave(to) {
  cfClose();
  to();
  addEventListener("popstate", () => requestAnimationFrame(to), { once: true, signal: AbortSignal.timeout(2000) });
}
function cfGoOk() {
  cfPaint();
  const c = S.cf;
  $("cf-go").disabled = !(c && c.body && !c.expired && !c.spent && cfEl().dataset.state === "ready"
    && cfEl().dataset.unlocked === "true" && F.typedOk($("cf-typed").value, c.body.digest));
}
function cfUnlock() {
  const box = $("cf-scroll"), dlg = cfEl();
  if (!S.cf || !S.cf.body || dlg.dataset.unlocked === "true") return;
  if (!F.confirmUnlocked(box.scrollTop, box.clientHeight, box.scrollHeight)) return;
  dlg.dataset.unlocked = "true";
  $("cf-typed").disabled = false;
  cfGoOk();
}
function wireConfirm() {
  const dlg = cfEl();
  if (!dlg) return;
  const typed = $("cf-typed");
  // the digits are read and typed, never carried over: paste and drop are refused
  for (const ev of ["paste", "drop"]) typed.addEventListener(ev, e => {
    e.preventDefault();
    cfMsg("붙여넣기와 끌어 놓기는 막혀 있습니다. 위의 큰 글자 8개를 보고 직접 적어 주세요.", "warn");
  });
  typed.addEventListener("beforeinput", e => {
    if (typeof e.inputType === "string" && /^insertFrom(Paste|Drop)/.test(e.inputType)) e.preventDefault();
  });
  typed.addEventListener("input", () => {
    const v = typed.value;
    if (v && !/^[0-9a-f]*$/i.test(v)) cfMsg("0–9와 a–f만 적어 주세요.", "warn");
    else if (v.length === 8 && S.cf && S.cf.body && !F.typedOk(v, S.cf.body.digest)) cfMsg(`digest와 다릅니다. ${R.firstWrong(v, S.cf.body.digest.slice(7, 15))}번째 글자부터 다시 보세요.`, "warn");
    else if (cfEl().dataset.state === "ready") cfMsg("");
    cfGoOk();
  });
  // at 400 % zoom the total scrolls with the conditions, still over them, so that they get the height
  const tiny = matchMedia("(max-width: 560px) and (max-height: 420px)"), money = $("cf-sum"), box = $("cf-scroll");
  const place = () => tiny.matches ? box.prepend(money) : box.before(money);
  place();
  tiny.addEventListener("change", place);
  $("cf-scroll").addEventListener("scroll", () => { cfUnlock(); cfPaint(); });
  new ResizeObserver(() => { cfUnlock(); cfPaint(); }).observe($("cf-scroll"));
  $("cf-close").addEventListener("click", cfClose);
  $("cf-go").addEventListener("click", () => signAndSubmit());
  $("cf-again").addEventListener("click", cfAct);
}
// 닫기, Back and Esc all end in cfClosed. The first two at once, not with the dialog's "close" event,
// which comes a moment later: a passkey that answers in between must find the window gone.
const cfClose = () => { if (S.cfLayer) S.cfLayer.close(); };
function cfClosed() {
  S.cfGen++;  // every answer still on its way is stale
  clearTimeout(S.cfRetry);
  clearTimeout(S.cfExpiry);
  clearTimeout(S.cfSlow);
  S.cf = S.cfLayer = null;
  cfState("idle");
  cfEl().dataset.unlocked = "false";
  $("cf-typed").value = "";
  $("cf-typed").disabled = true;
  cfPaint();
}

function openConfirm(detail) {
  const dlg = cfEl();
  if (!dlg || !detail || !detail.draft || !Number.isInteger(detail.rev)) return;
  cfClose();
  const c = { gen: ++S.cfGen, draft: detail.draft, rev: detail.rev,
    run: { h_mm: detail.run.h_mm, max_iter: detail.run.max_iter, max_usd: detail.run.max_usd },
    sceneDoc: S.sceneKey === sceneKey(detail.draft, detail.rev, detail.run.h_mm) ? S.sceneDoc : null, body: null };
  S.cf = c;
  // the start's name and the revision; the draft's machine id only as the tooltip
  const tpl = S.draft && S.draft.id === c.draft ? S.templates.find(t => t.id === S.draft.template) : null;
  $("cf-what").textContent = `${tpl ? tpl.name : "출발점"} · 판 r${c.rev}`;
  $("cf-what").title = `초안 ${c.draft}`;
  S.cfLayer = layer({ dialog: dlg, onclose: cfClosed });  // Back is its 닫기, in every state; no address, so Forward never opens it again
  requestChallenge(c);
}

function cfClear() {
  for (const id of ["cf-run", "cf-changes", "cf-summary", "cf-digest", "cf-sum"]) $(id).replaceChildren();
}

// `quiet`: asked again by itself. What the window says stands until the answer is another.
async function requestChallenge(c, quiet = false) {
  if (S.cf !== c) return;
  const gen = c.gen = ++S.cfGen;
  clearTimeout(S.cfRetry);
  clearTimeout(S.cfExpiry);
  c.body = null; c.look = null; c.expired = false; c.spent = false; c.seen = 0;
  cfEl().dataset.unlocked = "false";
  $("cf-typed").disabled = true;
  if (!quiet) {
    cfState("loading");
    const pressed = document.activeElement === $("cf-again");
    $("cf-again").hidden = true;
    cfClear();
    if (pressed) $("cf-scroll").focus({ preventScroll: true });
    cfWait("확인 요청을 받는 중입니다…", `확인 요청을 기다리고 있습니다. ${ASK_LIMIT_MS / 1000}초 안에 답이 없으면 다시 요청합니다.`);
  }
  cfGoOk();
  const url = `/api/editor/drafts/${encodeURIComponent(c.draft)}/revisions/${c.rev}/challenge`;
  const res = await postJson(url, { run: c.run });
  if (gen !== S.cfGen || S.cf !== c) return;  // closed, reopened or asked again meanwhile
  if (!res.ok || !res.body || !res.body.publicKey || typeof res.body.digest !== "string") {
    cfRefused(res, quiet);
    // asking for a challenge spends nothing: while the server cannot answer, ask again by itself
    if (res.offline || res.status >= 500) S.cfRetry = setTimeout(() => { if (S.cf === c && gen === S.cfGen) requestChallenge(c, true); }, RETRY_MS);
    return;
  }
  c.body = res.body;
  const waiting = document.activeElement === $("cf-again");
  $("cf-again").hidden = true;
  renderConfirm(c);
  if (waiting) $("cf-scroll").focus({ preventScroll: true });
  const ttl = Number.isFinite(res.body.publicKey.timeout) ? res.body.publicKey.timeout : 120000;
  S.cfExpiry = setTimeout(() => {
    if (S.cf !== c || gen !== S.cfGen) return;
    c.expired = true;
    cfMsg("2분이 지나 확인 요청이 만료되었습니다. 다시 받은 뒤 조건을 끝까지 읽으면 확인할 수 있습니다.", "warn");
    cfNext("again", true);
    cfGoOk();
  }, Math.max(0, ttl - 3000));
}

// "a → b" with the new value in front of the eye; any other text as it is.
function changeText(what) {
  const i = what.indexOf(" → ");
  return i < 0 ? what : [h("span", { class: "was" }, what.slice(0, i)), " → ", h("b", null, what.slice(i + 3))];
}
// The digest as sent, its 8 digits to type in cells of the typing box's width, the rest quiet.
function drawDigest(digest) {
  const p = R.digestParts(digest);
  $("cf-digest").replaceChildren(h("span", { class: "pre" }, p.prefix),
    h("b", { class: "cells" }, [...p.digits].map(x => h("i", null, x))), h("span", { class: "rest" }, p.rest));
}

function renderConfirm(c) {
  const b = c.body, run = b.run || c.run;
  const row = (k, v) => [h("dt", null, k), h("dd", null, v)];
  $("cf-run").replaceChildren(...[row("셀 크기 h", `${g(run.h_mm)} mm`), row("최대 반복", String(run.max_iter))].flat());
  const changes = Array.isArray(b.changes) ? b.changes : [];
  $("cf-changes").replaceChildren(...(changes.length
    ? changes.map(x => h("li", null, h("span", { class: "name" }, F.changeName(x.field)), " ", h("span", { class: "what num" }, changeText(changeWords(String(x.what)))), " ", h("span", { class: "mono" }, String(x.field))))
    : [h("li", { class: "muted" }, "없습니다. 출발점 그대로 실행합니다.")]));
  // both to the same decimals: the worst this run can cost, then the limit the owner set for it
  const usd = v => isNum(v) ? [v.toFixed(3), h("small", null, " USD")] : "—";
  $("cf-sum").replaceChildren(...[["최대 비용 · 가장 많이 들 때", usd(b.worst_usd)], ["비용 상한 · 내가 정한 값", usd(run.max_usd)],
    ["제한 시간", isNum(b.timeout_s) ? F.elapsedText(b.timeout_s) : "—"]].map(([k, v]) => h("div", null, h("dt", null, k), " ", h("dd", null, v))));
  $("cf-summary").textContent = typeof b.summary === "string" ? b.summary : "(엔진 요약이 없습니다)";
  drawDigest(b.digest);
  cfState("ready");
  cfMsg(navigator.credentials && window.PublicKeyCredential ? "" :
    "이 주소에서는 패스키를 쓸 수 없습니다. 창을 닫고 tailnet의 HTTPS 주소로 다시 여세요.", "warn");
  drawConfirmPreview(c);
  $("cf-scroll").scrollTop = 0;
  requestAnimationFrame(cfUnlock);  // a window that needs no scrolling is read already
  cfGoOk();
}

function drawConfirmPreview(c) {
  const stage = $("cf-stage");
  if (!c.sceneDoc) {  // the viewer (and its WebGL context) is kept for the next opening
    if (S.cfViewer) { S.cfViewer.clear(); S.cfViewer.message("미리보기 그림이 없습니다.", "note"); S.cfViewer.render(); }
    else stage.replaceChildren(h("div", { class: "v3d-msg" }, "미리보기 그림이 없습니다."));
    return;
  }
  try {
    if (!S.cfViewer) { stage.replaceChildren(); S.cfViewer = new Viewer(stage); }
    S.cfViewer.showScene(c.sceneDoc, true);
  } catch (e) {
    S.cfViewer = null;
    stage.replaceChildren(h("div", { class: "v3d-msg err" }, "미리보기를 그리지 못했습니다: " + ((e && e.message) || e)));
  }
}

async function signAndSubmit() {
  const c = S.cf;
  if (!c || !c.body || c.expired || c.spent) return;
  const gen = c.gen, typed = $("cf-typed").value;
  if (!F.typedOk(typed, c.body.digest)) { cfGoOk(); return; }
  cfState("signing");
  cfGoOk();
  cfMsg("패스키로 확인해 주세요(지문·얼굴·PIN)…");
  let cred;
  try {
    if (!navigator.credentials || !navigator.credentials.get) throw Object.assign(new Error("이 브라우저나 주소에서는 패스키를 쓸 수 없습니다."), { name: "NotSupportedError" });
    const pk = window.PublicKeyCredential && typeof PublicKeyCredential.parseRequestOptionsFromJSON === "function"
      ? PublicKeyCredential.parseRequestOptionsFromJSON(c.body.publicKey) : F.requestOptions(c.body.publicKey);
    cred = await navigator.credentials.get({ publicKey: pk });
    if (!cred) throw new Error("패스키가 응답하지 않았습니다.");
  } catch (e) {
    if (gen !== S.cfGen || S.cf !== c) return;
    const { text, raw, act } = R.deviceWords(e);
    cfState(act ? "error" : "ready");  // the challenge is not spent: the reader may try the passkey again
    if (!c.expired) cfMsg(text, "err", raw);  // expired meanwhile: that is said, with its button
    cfGoOk();
    if (act) cfNext(act); else if (!$("cf-go").disabled) $("cf-go").focus({ preventScroll: true });
    return;
  }
  if (gen !== S.cfGen || S.cf !== c) return;
  let assertion;
  try { assertion = F.credentialToJSON(cred); }
  catch (e) { cfState("ready"); cfMsg("패스키의 응답을 읽지 못했습니다. [패스키로 실행]을 다시 누르세요.", "err", String((e && e.message) || e)); cfGoOk(); return; }
  cfState("sending");
  c.spent = true;  // the server spends the challenge first, whatever follows
  clearTimeout(S.cfExpiry);  // it can no longer run out: what became of the job is what counts
  cfWait("작업을 보내는 중입니다…", `작업을 보냈고 서버의 답을 기다리고 있습니다. ${ASK_LIMIT_MS / 1000}초 안에 답이 없으면 작업 목록에서 찾아봅니다.`);
  $("cf-scroll").focus({ preventScroll: true });
  // what tells this job from the ones before it, should no answer come (R.jobAfterPress)
  c.asked = { draft: c.draft, rev: c.rev, digest: c.body.digest, run: c.body.run || c.run,
    known: S.jobsAt && !S.jobsLost ? S.jobs.map(j => j.id) : null };
  const res = await postJson("/api/editor/jobs", { draft: c.draft, rev: c.rev, file_sha256: c.body.file_sha256,
    digest: c.body.digest, typed, run: c.body.run || c.run, assertion });
  const open = R.outcomeUnknown(res) && !(res.status === 201 && res.body && res.body.job);
  if (open) { cfLook(c, gen, res); return; }
  loadJobs();  // whatever the window does now, the list shows what the server has
  const job = res.status === 201 && res.body && res.body.job;
  if (job) {  // also when the window was closed meanwhile: the run is paid for
    S.rowMsg.set(job.id, { text: "대기열에 넣었습니다. 차례가 되면 시작합니다.", state: job.state });
    S.jobs = [job, ...S.jobs.filter(j => j.id !== job.id)];
    renderJobs();
    updateCost();
    said(`작업 #${Number(job.id)}: 대기열에 넣었습니다. 차례가 되면 시작합니다.`);
  }
  if (gen !== S.cfGen || S.cf !== c) return;
  if (job) cfLeave(() => focusJob(job.id));  // after the window gave the focus back to the run button
  else { c.asked = null; cfRefused(res); }  // clearly refused: there is no job to look for
}

// No clear answer to a job that was sent: it may be in the queue. The window looks for it in the job list, now
// and after R.LOOK_MS, before it offers anything; every later poll of the list (loadJobs) looks again.
function cfLook(c, gen, res) {
  if (gen !== S.cfGen || S.cf !== c) {  // closed meanwhile: the list below is where it shows
    toast("작업이 들어갔는지 알 수 없습니다. 작업 목록을 확인하세요.");
    loadJobs();
    return;
  }
  c.look = { why: res.ok ? "서버의 답을 읽지 못했습니다." : sentence(refusal(res, "").trim()), since: performance.now(), state: null };
  cfState("looking");
  cfMsg(`${c.look.why} 작업이 대기열에 들어갔을 수 있어 작업 목록에서 찾고 있습니다.`, "warn");
  cfGoOk();
  loadJobs();
  setTimeout(() => { if (S.cf === c && c.look) loadJobs(); }, R.LOOK_MS);
}
function cfLooked(jobs) {  // the list as just read; null: it could not be
  const c = S.cf;
  if (!c || !c.asked || !["looking", "error", "loading", "ready", "signing"].includes(cfEl().dataset.state)) return;
  const { state, job } = R.jobAfterPress(jobs, c.asked, c.look ? performance.now() - c.look.since : 0);
  if (state === "found") {  // also while the reader is already confirming the same conditions once more
    const text = "대기열에 들어간 것을 확인했습니다." + (job.state === "queued" ? " 차례가 되면 시작합니다." : "");
    S.rowMsg.set(job.id, { text, state: job.state });
    renderJobs();
    said(`작업 #${Number(job.id)}: ${text}`);
    cfLeave(() => focusJob(job.id));
    return;
  }
  // "none" stands: a list lost later takes nothing back
  if (!c.look || state === "looking" || state === c.look.state || c.look.state === "none") return;
  c.look.state = state;
  cfState("error");
  if (state === "none") cfMsg(`${c.look.why} 작업 목록에도 이 작업이 없습니다. 실행하려면 확인 요청을 다시 받으세요.`, "err");
  else cfMsg("작업이 대기열에 들어갔는지 알 수 없습니다. " + (state === "maybe" ? `같은 조건의 작업 #${Number(job.id)}번이 있으니 방금 보낸 것인지 작업 목록에서 확인하세요.`
    : `작업 목록도 불러오지 못했습니다. ${everyText(JOBS_MS)}`), "warn");
  cfNext(state === "none" ? "again" : "jobs");
  cfGoOk();
}

// ---- the job list ----------------------------------------------------------------------------
const labelWord = k => window.trabecVer ? window.trabecVer.word(k) : String(k);
const labelTip = k => window.trabecVer ? window.trabecVer.tip(k) : "";
const liveQuery = id => "?run=" + encodeURIComponent(id);
const fileUrl = u => typeof u === "string" && u.startsWith("/files/") && !u.includes("..") ? u : null;

const openWhy = new Set();  // jobs whose raw reason the reader opened, kept across redraws
const drawnRows = new Map();  // job id -> {key, el}: a row is redrawn only when what it shows changed

// Data that never came, in the form every view gives it (app.js's lostData): what failed, what
// happens next, and the raw error; the editor's own requests are not among the page's sources.
const lost = (title, next, res, ...actions) => h("div", { class: "empty lost" }, h("b", null, title), h("p", null, next),
  res && !res.offline ? h("p", { class: "why" }, `받은 오류: ${refusal(res)}`) : null, actions);
async function loadJobs() {
  const seq = ++S.jobsSeq;
  S.jobsBusy++;
  const res = await F.request("/api/editor/jobs", { limit: LIST_LIMIT_MS }).finally(() => { S.jobsBusy--; });
  if (seq !== S.jobsSeq) return;  // a newer poll was sent: its answer is the one shown
  const box = $("ed-jobs-err");
  if (!res.ok || !res.body || !Array.isArray(res.body.jobs)) {
    S.jobsLost = S.jobsLost || Date.now();
    const again = everyText(JOBS_MS), at = ms => when(new Date(ms).toISOString());
    box.textContent = `작업 목록을 새로 불러오지 못해 ${S.jobsAt ? at(S.jobsAt) + "에" : "앞서"} 받은 내용을 보여 줍니다. ${again}`;
    box.hidden = !S.jobs.length;
    if (!S.jobs.length) $("ed-job-list").replaceChildren(res.status === 404  // never "불러오는 중" for good
      ? emptyState("작업 대기열이 없습니다", "이 대시보드에서는 편집기로 실행할 수 없습니다.") : lost("작업 목록을 불러오지 못했습니다", `${at(S.jobsLost)}부터 받지 못했습니다. ${again}`, res));
    cfLooked(null);
    return;  // the next poll (JOBS_MS) tries again
  }
  box.hidden = true;
  S.jobsAt = Date.now();
  S.jobsLost = null;
  S.jobs = res.body.jobs.filter(j => j && typeof j.id === "string" && JOB_ID.test(j.id));
  const errs = Array.isArray(res.body.errors) ? res.body.errors : [];
  if (errs.length) { box.textContent = "대기열 기록: " + errs[errs.length - 1]; box.hidden = false; }
  for (const j of S.jobs) {
    if (j.draft && DRAFT_ID.test(j.draft)) askTemplate(j.draft);
    if (j.live && (F.ACTIVE_JOB.has(j.state) || (S.job && S.job.id === j.id && !S.curves.has(j.id)))) loadCurve(j);
  }
  renderJobs();
  updateCost();
  askRuns();
  followShownJob();
  cfLooked(S.jobs);
}
// A job's row in the middle of the window, with the focus: where its state is read.
function focusJob(id) {
  const row = drawnRows.get(id);
  if (!row) return;
  row.el.scrollIntoView({ block: "center" });
  row.el.focus({ preventScroll: true });
}
function focusJobs() {  // the list itself, whatever stands in it
  const box = $("ed-jobs");
  box.tabIndex = -1;
  box.scrollIntoView({ block: "start" });
  box.focus({ preventScroll: true });
}

// ---- a job's run in 실행 ---------------------------------------------------------------------------
// The run of a job that ended with a result folder, from the page's own list (/api/runs), or null.
const pageRuns = () => (D.runs && Array.isArray(D.runs.runs) ? D.runs.runs : []);
const runOfJob = j => j.out_dir && !F.ACTIVE_JOB.has(j.state) ? pageRuns().find(r => r.editor === true && r.out_dir === j.out_dir) || null : null;
const ranHere = new Set();  // jobs seen running: once ended, the page's list is asked for their run
function askRuns() {
  let ask = false;
  for (const j of S.jobs) {
    if (F.ACTIVE_JOB.has(j.state)) ranHere.add(j.id);
    else if (ranHere.delete(j.id) && j.out_dir && !runOfJob(j)) ask = true;
  }
  if (ask) refreshNow();  // shell.js; else the run comes with the next REFRESH_MS
}

function askTemplate(draft) {
  if (S.draft && S.draft.id === draft) S.templateOf.set(draft, S.draft.template);
  if (S.templateOf.has(draft) || S.templateAsk.has(draft)) return;
  S.templateAsk.add(draft);
  getJson("/api/editor/drafts/" + encodeURIComponent(draft)).then(res => {
    S.templateAsk.delete(draft);
    if (res.offline) return;  // asked again at the next poll
    S.templateOf.set(draft, res.ok && res.body && typeof res.body.template === "string" ? res.body.template : null);
    renderJobs();
  });
}

async function loadCurve(j) {
  const seq = (S.curveSeq.get(j.id) || 0) + 1;
  S.curveSeq.set(j.id, seq);
  const res = await F.request("/api/live/steps" + liveQuery(j.live), { limit: LIST_LIMIT_MS });
  if (S.curveSeq.get(j.id) !== seq) return;  // a newer read of this job's curve was sent
  if (!res.ok || !res.body || !Array.isArray(res.body.steps)) {  // what is drawn is kept: the next poll reads it again
    if (S.job && S.job.id === j.id && !S.curves.has(j.id)) curveSays(res.status === 404 ? NO_CURVE : `수렴 기록을 불러오지 못했습니다. ${everyText(JOBS_MS)}`);
    return;
  }
  S.curves.set(j.id, res.body);
  renderJobs();
  if (S.job && S.job.id === j.id) drawCurve(res.body);
}

function renderJobs() {
  const list = $("ed-job-list");
  if (!list) return;
  const active = S.jobs.filter(j => F.ACTIVE_JOB.has(j.state)).length, queued = S.jobs.filter(j => j.state === "queued").length;
  $("ed-jobs-sum").textContent = S.jobs.length ? [`${S.jobs.length}개`, `진행 ${active}`, `대기 ${queued}`, F.spentHead(S.jobs)].filter(Boolean).join(" · ") : "";
  if (!S.jobs.length) {
    drawnRows.clear();
    list.replaceChildren(emptyState("아직 실행한 작업이 없습니다", "조건을 정하고 [확인하고 실행]을 누르면 진행과 비용이 여기에 나타납니다."));
    return;
  }
  // the control in use keeps the keyboard when its row is redrawn
  const at = document.activeElement, held = at && at !== list && list.contains(at) && at.closest(".job")
    ? { id: at.closest(".job").dataset.job, act: at.dataset.act } : null;
  const ids = new Set(S.jobs.map(j => j.id));
  for (const id of drawnRows.keys()) if (!ids.has(id)) drawnRows.delete(id);
  const rows = R.jobOrder(S.jobs).map(j => {
    const note = rowNote(j), now = Date.now();
    const st = F.jobStatus(j, labelWord, S.curves.get(j.id) || null, now), curve = S.curves.get(j.id);
    const key = JSON.stringify([j, st, S.templateOf.get(j.draft) || null, curve ? [curve.last_step, curve.rows] : null,
      !!(S.job && S.job.id === j.id), S.cancelling.has(j.id), note, (runOfJob(j) || {}).id]);
    const old = drawnRows.get(j.id);
    if (old && old.key === key) return old.el;
    const el = jobRow(j, st, note);
    drawnRows.set(j.id, { key, el });
    return el;
  });
  if (rows.length !== list.children.length || rows.some((el, i) => list.children[i] !== el)) list.replaceChildren(...rows);
  if (held && !list.contains(document.activeElement)) {
    const row = rows.find(el => el.dataset.job === held.id), el = row && held.act && row.querySelector(`[data-act="${held.act}"]`);
    if (row) (el && !el.disabled ? el : row).focus({ preventScroll: true });  // a button that did its work leaves the row
  }
}

// 대기, 준비, 실행, 끝 as cells while a job waits or runs; the third fills with its steps of the most allowed.
function jobTimeline(j) {
  const curve = S.curves.get(j.id), most = j.run && j.run.max_iter, word = { done: "지남", now: "지금" };
  const share = j.state === "running" && curve && Number.isInteger(curve.last_step) && most > 0 ? Math.min(100, curve.last_step / most * 100) : null;
  return h("ol", { class: "job-steps", "aria-label": "진행" }, R.jobStages(j).map((s, i) => {
    const fill = h("i");
    if (s === "now" && i === 2) fill.style.width = (share ?? 0) + "%";
    return h("li", { "data-s": s, "aria-current": s === "now" ? "step" : null, title: share !== null && i === 2 ? `최대 ${most}회 가운데 반복 ${curve.last_step}회` : word[s] },
      h("span", { class: "cell" }, fill), R.STAGES[i]);
  }));
}
function jobSpark(j) {
  const c = R.curveShape(S.curves.get(j.id), 96, 28);
  if (!c) return null;
  const pic = svgEl("svg", { viewBox: "0 0 96 28", class: "job-spark", role: "img", "aria-label": `수렴 곡선 ${c.name}, 반복 ${c.last}회에서 ${c.now.toFixed(3)}` });
  pic.append(svgEl("path", { d: c.d }), svgEl("rect", { x: Math.min(91, c.x - 2.5), y: c.y - 2.5, width: 5, height: 5 }));
  return h("span", { class: "job-curve", title: `${c.name} · 반복 ${c.first}–${c.last}` }, pic);
}
function jobWhy(j, why) {
  const { limit, bare } = R.whyEnded(j), w = { ...failureWords(limit ? `제한 시간 ${limit}초를 넘겨 멈췄습니다` : why) };  // ui.js: the run drawer says the same
  if (limit) w.raw = why;
  if (bare) w.next = "오류 내용은 기록되지 않았습니다. 이 작업의 로그에서 이유를 확인하세요.";
  if (!w.raw) return h("p", { class: "job-why" }, w.text);
  const raw = h("details", { ontoggle: e => { e.target.open ? openWhy.add(j.id) : openWhy.delete(j.id); } },
    h("summary", { "data-act": "why" }, "원문"), h("code", { class: "mono" }, w.raw));
  raw.open = openWhy.has(j.id);
  return h("div", { class: "job-why" }, h("p", null, `${w.text} ${w.next}`), raw);
}

// A row reads like one of 실행: the mark, the name over its second line, what is under way or why it
// ended, one figure for the cost, what to do. Pressed anywhere it opens what its name opens.
function jobRow(j, st, note) {
  const tpl = S.templateOf.get(j.draft), going = R.jobGoing(j);
  const design = j.files && fileUrl(j.files["design.stl"]);
  const canLive = !!j.live && st.active, canShow = canLive || !!design;
  const run = runOfJob(j), no = `작업 #${Number(j.id)}`;
  // the name 실행 gives the run (runs.js), of the run itself once its record names a problem
  const title = runTitle(run && run.example ? run : { example: tpl || j.draft || "—", h_mm: j.run && isNum(j.run.h_mm) ? j.run.h_mm : null });
  const [name, hmm] = title.split(/ · (?=h )/);
  const actions = [], asking = S.cancelling.has(j.id);  // one stop/cancel request at a time per job
  if (going) {
    const word = j.state === "queued" ? "취소" : "중지";
    actions.push(btn(j.stopping ? "중지하는 중" : word, () => cancelJob(j), { "data-act": "stop", disabled: !!j.stopping || asking, "aria-label": `${no}, ${title} ${word}` }));
  }
  if (canLive) actions.push(btn("실시간 보기", () => openJob(j.id), { "data-act": "show", "aria-label": `${no}, ${title} 실시간 보기` }));
  else if (canShow) actions.push(way3d({ design: { url: design } }, { onclick: () => openJob(j.id), "data-act": "show", "aria-label": `${no}, ${title} 3D 보기` }));
  const open = run ? () => openRun(run) : canShow ? () => openJob(j.id) : null;
  const shown = S.job && S.job.id === j.id, cap = j.run && j.run.max_usd;
  const spent = going ? null : R.jobSpent(j), took = going ? null : R.jobSeconds(j);
  const titles = { state: j.state === "done" ? labelTip(j.label || "unknown") : null, cost: spent ? `상한 ${cap.toFixed(3)} USD의 ${spent.percent}%` : null };
  const row = h("div", { class: "job" + (open ? " opens" : ""), "data-job": j.id, tabindex: "-1", role: "group", "aria-label": `${no}, ${title}, ${st.parts[0]}`, "aria-current": shown ? "true" : null,
    onclick: e => { if (open && !e.target.closest("button, details") && getSelection().isCollapsed) open(); } },
    h("div", { class: "job-head" },
      h("button", { type: "button", class: "job-title", "data-act": "title", disabled: !open, onclick: open,
        title: run ? "실행 기록을 봅니다" : canShow ? "3D 창에서 봅니다" : "보여 줄 프레임이나 결과가 없습니다" }, name, hmm ? [" · ", h("span", { class: "h" }, hmm)] : null),
      h("span", { class: "job-when num" }, `${no} · 판 r${j.rev ?? "—"}`, st.active ? null : " · ",  // an active job's line says how long it has run
        st.active ? null : h("time", { class: "ago", "data-iso": j.created_at, title: `${when(j.created_at)} 요청` }, window.ago ? window.ago(j.created_at) : when(j.created_at)),
        took === null ? null : h("span", { title: "요청부터 끝까지, 기다린 시간을 포함합니다" }, ` · ${F.elapsedText(took)}`))),
    // one line of text ("상태 · … · … USD"), its parts placed in the row's columns by css; a done
    // job's tooltip explains its label, any other job's reason is the text in the row
    h("span", { class: "job-status num" }, R.statusSlots(st.parts).map(([slot, texts], i) => [i ? h("span", { class: "sep" }, " · ") : null,
      h("span", { class: "job-" + slot + (slot === "cost" && spent && spent.over ? " over" : ""), title: titles[slot] }, i === 0 ? h("span", { class: R.jobMark(j) + " sm" }, texts.join(" · ")) : slot === "cost" ? costText(texts.join(" · ")) : texts.join(" · "))])),
    going ? jobTimeline(j) : null,
    going && isNum(cap) ? h("span", { class: "job-cap num" }, `상한 ${cap.toFixed(3)}`) : null,  // the money it holds; an ended job has its cost
    going ? jobSpark(j) : null,
    st.why ? jobWhy(j, st.why) : null,
    actions.length ? h("span", { class: "job-actions" }, actions) : null,
    open ? chevron() : null,
    note ? h("p", { class: "job-msg" }, note) : null);
  row.dataset.state = j.state;
  row.dataset.label = j.label || "";
  return row;
}
// "0.050 USD (최대 비용)": the amount, its caveat under it in quieter type.
function costText(text) {
  const i = text.indexOf(" (");
  return i < 0 ? text : [text.slice(0, i), " ", h("small", null, text.slice(i + 1))];
}

// A row's note (a request just made, or its refusal) lasts while the job stays in the state it
// was written for.
function rowNote(j) {
  const m = S.rowMsg.get(j.id);
  if (m && m.state !== j.state) S.rowMsg.delete(j.id);
  return m && m.state === j.state ? m.text : null;
}
async function cancelJob(j) {
  if (S.cancelling.has(j.id)) return;
  S.cancelling.add(j.id);
  S.rowMsg.set(j.id, { text: j.state === "queued" ? "취소를 요청하는 중…" : "중지를 요청하는 중…", state: j.state });
  renderJobs();
  let res;
  try { res = await postJson(`/api/editor/jobs/${encodeURIComponent(j.id)}/cancel`, {}); }
  finally { S.cancelling.delete(j.id); }
  const job = res.ok && res.body && res.body.job && typeof res.body.job.state === "string" ? res.body.job : null;
  S.rowMsg.set(j.id, job ? { text: F.cancelNote(job), state: job.state } : { text: refusal(res), state: j.state });
  if (job) S.jobs = S.jobs.map(x => x.id === job.id ? { ...x, ...job } : x);
  said(`작업 #${Number(j.id)}: ${job ? F.cancelNote(job) : refusal(res)}`);
  renderJobs();
  updateCost();
  loadJobs();
}

// ---- a job in the 3D view ---------------------------------------------------------------------
// `badge`: pre (the draft's conditions) | live | last (a job's last frame, no design.stl) | result.
function viewHead(job, badge) {
  const lab = $("ed-label"), over = badge === "result" || badge === "last";
  // a job that ended otherwise than done says how it ended first, as its row does
  const ended = over && job.state !== "done";
  lab.className = badge === "live" ? "vbadge live" : badge === "pre" ? "vbadge pre" : R.jobMark(job);  // the row's own mark
  lab.textContent = badge === "live" ? LIVE_LABEL : badge === "pre" ? PREVIEW_LABEL : ended ? job.state_text || job.state : labelWord(R.jobLabel(job));
  lab.title = over && !ended ? labelTip(job.label || "unknown") : ended ? job.reason || "" : "";
  $("ed-job-title").textContent = job ? `작업 #${Number(job.id)}` : "";
  $("ed-back").hidden = !job;
  // a live view's density threshold, as 실시간 has; the last frame's can still be moved
  $("ed-thr-box").hidden = badge !== "live" && badge !== "last";
  $("ed-view-foot").textContent = !job ? PREVIEW_FOOT : badge === "live" ? liveFoot() : badge === "last" ? lastFoot()
    : `작업 #${Number(job.id)}의 design.stl과 조건입니다.`;
}
const thrValue = () => Number($("ed-thr").value);
const cellsFoot = () => `밀도 ${thrValue().toFixed(2)} 이상인 셀의 겉면만 그립니다.`;
const liveFoot = () => `실시간 (${LIVE_FRAME_MS / 1000}초마다 확인) · ${cellsFoot()} 최적화 중인 모양이며 결과가 아닙니다.`;
const lastFoot = () => `최적화의 마지막 프레임이며 결과가 아닙니다. ${cellsFoot()}`;
function setThreshold() {
  const t = thrValue();
  $("ed-thr-v").textContent = t.toFixed(2);
  if (S.viewer) S.viewer.setThreshold(t);
  if (S.job && S.job.mode === "live") $("ed-view-foot").textContent = S.root.dataset.mode === "last-frame" ? lastFoot() : liveFoot();
}
function stopLiveView() {
  clearTimeout(S.liveTimer);
  S.liveTimer = null;
  S.liveRho = null;
}

// Pressed in the list, which lies below the form: the stage comes into sight with the job in it.
function openJob(id) {
  showJob(id);
  S.root.querySelector(".ed-body").scrollIntoView({ block: "start" });
  if (S.job && S.job.id === id) toStage();  // the keyboard goes where the reader looks
}
async function showJob(id) {
  const j = S.jobs.find(x => x.id === id);
  if (!j || !S.viewer) return;
  stopLiveView();
  const token = ++S.viewToken;
  const design = j.files && fileUrl(j.files["design.stl"]);
  const mode = j.live && F.ACTIVE_JOB.has(j.state) ? "live" : design ? "result" : null;
  if (!mode) return;
  S.job = { id, token, mode };
  S.root.dataset.view = "job";
  S.root.dataset.mode = mode;  // what the view draws: "live" frames or the "result"
  paintOld();
  delete S.root.dataset.step;
  viewHead(j, mode);
  renderJobs();
  updateCost();
  const curve = S.curves.get(id);
  if (curve) drawCurve(curve); else curveSays(j.live ? "수렴 기록을 불러오는 중입니다." : NO_CURVE);
  if (j.live) loadCurve(j);
  const mine = () => S.job && S.job.token === token;
  emptyStage(mode === "live" ? "실시간 기록을 불러오는 중입니다…" : "설계 형상을 불러오는 중입니다…");
  try {
    if (mode === "result") {
      const scene = j.files && fileUrl(j.files["scene.json"]);
      const info = await S.viewer.load({ design: { url: design }, scene: scene ? { url: scene } : null });
      if (!mine() || !info) return;
      setLayerButtons(info);
    } else {
      const res = await F.request("/api/live/frame" + liveQuery(j.live), { limit: LIST_LIMIT_MS });
      if (!mine()) return;
      const scene = res.ok && res.body && res.body.scene && fileUrl(res.body.scene.url) ? { url: res.body.scene.url } : null;
      const info = await S.viewer.loadLive({ scene });
      if (!mine() || !info) return;
      S.viewer.setThreshold(thrValue());  // the viewer starts every live view at 0.5: the slider's value wins
      setLayerButtons(info);
      liveTick(j, token);
    }
  } catch (e) {
    if (mine()) stageLost(j, token, design, e);
  }
}
// Nothing of what was shown before stays under a job's name: no shape, label or layer button.
function emptyStage(text, kind) {
  S.viewer.clear();
  S.viewer.message(text, kind);
  S.viewer.render();
  setLayerButtons(null);
}
function stageLost(j, token, design, err) {
  const { text, retry } = R.stageWords(err), again = retry && S.job.mode === "result";
  emptyStage(`${text} ${again ? everyText(JOBS_MS) + " " : ""}[편집 중인 판 보기]를 누르면 초안으로 돌아갑니다.`, "err");
  $("ed-view-foot").textContent = "";  // it names what the stage holds
  if (!again) return;
  const probe = async () => {  // the file is asked for by its head: the stage stands still until it is there
    let r = null;
    try { r = await fetch(design, { method: "HEAD", cache: "no-store", signal: AbortSignal.timeout(LIST_LIMIT_MS) }); } catch (e) { /* no answer yet */ }
    if (!S.job || S.job.token !== token) return;
    if (r && (r.ok || r.status === 404)) showJob(j.id); else S.liveTimer = setTimeout(probe, JOBS_MS);
  };
  S.liveTimer = setTimeout(probe, JOBS_MS);
}

// One live frame: the density only when the frame names a new one (a short poll, like 실시간).
async function liveTick(j, token) {
  const mine = () => S.job && S.job.token === token;
  if (!mine()) return;
  const next = () => { if (mine()) S.liveTimer = setTimeout(() => liveTick(j, token), LIVE_FRAME_MS); };
  if (S.root.hidden || document.hidden) return next();
  const res = await F.request("/api/live/frame" + liveQuery(j.live), { limit: LIST_LIMIT_MS });
  if (!mine()) return;
  const f = res.body;
  if (!res.ok || !f || !f.grid) {
    S.viewer.message("실시간 기록을 불러오지 못했습니다: " + refusal(res, everyText(LIVE_FRAME_MS)), "note");
    return next();
  }
  if (f.rho_file !== S.liveRho && typeof f.rho_url === "string" && f.rho_url.startsWith("/api/live/rho?")) {
    let bytes = null;
    try {
      const r = await fetch(f.rho_url, { cache: "no-store", signal: AbortSignal.timeout(LIST_LIMIT_MS) });
      if (r.ok) bytes = new Uint8Array(await r.arrayBuffer());
    } catch (e) { bytes = null; }  // unreachable: the next tick tries again
    if (!mine()) return;
    if (bytes) {  // a density replaced meanwhile (404) is skipped; the next frame names its own
      try { S.viewer.updateLive(f, bytes); S.liveRho = f.rho_file; S.root.dataset.step = String(f.step); }
      catch (e) { S.viewer.message("프레임을 그리지 못했습니다: " + ((e && e.message) || e), "err"); }
    }
  }
  next();
}

// After each poll: a shown live job that ended turns into its result (or stays on its last frame).
function followShownJob() {
  if (!S.job) return;
  const j = S.jobs.find(x => x.id === S.job.id);
  if (!j) return;
  if (S.job.mode === "live" && !F.ACTIVE_JOB.has(j.state)) {
    stopLiveView();
    if (j.files && fileUrl(j.files["design.stl"])) { showJob(j.id); return; }
    viewHead(j, "last");
    S.root.dataset.mode = "last-frame";  // no longer following, and not a result either
    S.viewer.message(`${j.state_text}: 마지막 프레임입니다. 결과 파일(design.stl)이 없습니다.`, "note");
  }
}

function showDraft() {
  stopLiveView();
  S.viewToken++;
  S.job = null;
  S.root.dataset.view = "draft";
  paintOld();
  delete S.root.dataset.mode;
  delete S.root.dataset.step;
  viewHead(null, "pre");
  $("ed-curve").hidden = true;
  renderJobs();
  updateCost();
  if (!S.viewer) return;
  S.viewer.clear();
  if (S.sceneDoc) {
    try { setLayerButtons(S.viewer.showScene(S.sceneDoc, true)); }
    catch (e) { S.viewer.message("조건을 그리지 못했습니다: " + ((e && e.message) || e), "err"); }
  } else {
    setLayerButtons(null);
    if (S.startError && !S.draft) S.viewer.message(S.startError.text, S.startError.kind);  // a start that failed: no waiting
    else S.viewer.message(S.root.dataset.stale ? "새 출발점의 미리보기를 기다리는 중입니다…" : "미리보기를 기다리는 중입니다…", "note");
  }
}

// ---- the convergence curve (J/J0 from steps.jsonl) ----------------------------------------------
const SVGNS = "http://www.w3.org/2000/svg";
function svgEl(tag, attrs) {
  const el = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, String(v));
  return el;
}
const NO_CURVE = "이 작업에는 수렴 기록이 없습니다.";
function curveSays(text) {
  $("ed-curve").hidden = false;
  $("ed-curve").replaceChildren(h("p", { class: "muted" }, text));
}
function drawCurve(curve) {
  const box = $("ed-curve");
  box.hidden = false;
  const c = R.curveShape(curve, 600, 90, 4);
  if (!c) {
    const n = (curve.steps || []).filter(p => Array.isArray(p) && isNum(p[0]) && isNum(p[1])).length;
    box.replaceChildren(h("p", { class: "muted" }, n ? "수렴 곡선은 두 번째 반복부터 그립니다." : "수렴 곡선: 아직 기록된 반복이 없습니다."));
    return;
  }
  const pic = svgEl("svg", { viewBox: "0 0 600 90", preserveAspectRatio: "none", class: "curve", role: "img",
    "aria-label": `${c.name}: ${c.now.toFixed(3)}, 반복 ${c.last}` });
  pic.append(svgEl("path", { d: c.d, fill: "none", stroke: "var(--accent)", "stroke-width": 1.5, "vector-effect": "non-scaling-stroke" }));
  const dot = h("i", { class: "now" });  // outside the stretched drawing, so it stays square
  dot.style.left = c.x / 6 + "%";
  dot.style.top = c.y / 0.9 + "%";
  box.replaceChildren(
    h("div", { class: "ed-curve-head num" }, h("span", null, `수렴 곡선 ${c.name}`), " ", h("b", null, `지금 ${c.now.toFixed(3)}`)),
    h("div", { class: "ed-curve-plot num" }, h("span", { class: "hi" }, c.hi.toFixed(3)), h("span", { class: "lo" }, c.lo.toFixed(3)),
      h("div", { class: "area" }, pic, dot)),
    h("div", { class: "ed-curve-axis num" }, h("span", null, `반복 ${c.first}`), h("span", null, String(c.last))));
}

// ---- mounting ----------------------------------------------------------------------------------
// One column (a phone, a narrow window, a zoomed page): the view's parts stand in the page where they are
// seen, the picture over the fields and what the check says under them; its own box is left empty. The
// form and the run bar never move, so a field in use keeps the keyboard, and the canvas keeps its context.
const ONE_COLUMN = "(max-width: 900px)";  // editor.css
function arrange() {
  const c = S.viewer && S.viewer.controls;
  if (c && c._pointers && c._pointers.length) {  // a finger is turning the picture: moved once it lets go
    addEventListener("pointerup", () => setTimeout(arrange), { once: true });
    return;
  }
  const form = $("ed-form"), view = S.root.querySelector(".ed-view"), at = document.activeElement;
  const over = [S.root.querySelector(".ed-view-head"), S.stage, $("ed-curve")], under = [$("ed-summary"), $("ed-view-foot")];
  if (matchMedia(ONE_COLUMN).matches) { form.before(...over); form.after(...under); }
  else view.append(...over, ...under);
  if (at && at !== document.activeElement && S.root.contains(at)) at.focus({ preventScroll: true });
}
function skeleton() {
  const tools = LAYERS.map(k => h("button", { type: "button", class: "tog", id: "ed-l-" + k, "data-layer": k, "aria-pressed": "false", disabled: true, hidden: true,
    onclick: e => {
      if (!S.viewer) return;
      const b = e.currentTarget, on = b.getAttribute("aria-pressed") !== "true";
      b.setAttribute("aria-pressed", String(on));
      S.viewer.setLayer(k, on);
    } }, LAYER_KO[k]));
  const box = h("div", { class: "ed-change-box", id: "ed-change-box", hidden: true }, h("ul", { class: "changes", id: "ed-change-list" }),
    btn("모두 되돌리기", revert, { id: "ed-revert", title: "출발점의 조건을 새 판으로 씁니다" }));
  const show = h("button", { type: "button", class: "ed-diffs", id: "ed-show-changes", "aria-controls": "ed-change-box", onclick: () => { box.hidden = !box.hidden; renderHead(); } },
    h("span", { id: "ed-changes", class: "num" }), chevron("down"));
  S.old = h("p", { class: "ed-old", id: "ed-old", hidden: true });
  S.stage = h("div", { class: "v3d-stage ed-stage", id: "ed-stage" }, S.old);
  return [
    h("p", { class: "ed-banner", id: "ed-banner", role: "status", hidden: true }),
    h("div", { class: "ed-head" },
      h("div", { class: "ed-start" },
        // the control the cards press; the reader's own is the button beside the name
        h("select", { id: "f-template", class: "sr", tabindex: "-1", "aria-hidden": "true" }),
        h("b", { id: "ed-start-name" }, "—"), h("span", { class: "muted num", id: "ed-start-facts" }),
        btn("출발점 바꾸기", () => showCards($("ed-cards").hidden), { id: "ed-pick", "aria-expanded": "false", "aria-controls": "ed-cards", disabled: true })),
      h("div", { class: "ed-revs" },
        h("span", { class: "muted" }, "판 ", h("b", { id: "ed-rev", class: "num" }, "—")),
        show,
        h("span", { class: "ed-turns" },
          turnButton("ed-undo", "변경 되돌리기", "Ctrl+Z", "M9 6L4 11l5 5M4 11h10a5 5 0 0 1 0 10h-3", () => undoStep(true)),
          turnButton("ed-redo", "되돌린 변경 다시 하기", "Ctrl+Shift+Z", "M15 6l5 5-5 5M20 11H10a5 5 0 0 0 0 10h3", () => undoStep(false)))),
      h("div", { class: "ed-cards", id: "ed-cards", role: "group", "aria-label": "출발점", hidden: true }),
      h("p", { class: "ed-moved", id: "ed-moved", hidden: true }), h("div", { class: "ed-kept", id: "ed-kept", hidden: true }), box, errBox("f-template"), errBox("f-rev"), errBox("f-general")),
    // the page's order is the order seen (the keyboard's and a screen reader's too): the form, the run
    // bar under it, then the 3D view beside them; arrange() makes it one column
    h("div", { class: "ed-body" },
      h("form", { class: "card ed-form", id: "ed-form", novalidate: true, tabindex: "-1", "aria-label": "조건", onsubmit: e => e.preventDefault() }, skeletonLines(8)),
      h("div", { class: "card ed-runbar", id: "ed-runbar", tabindex: "-1", role: "group", "aria-label": "비용과 실행" },
        h("p", { class: "cost num", id: "ed-cost" }),
        h("div", { class: "bar thin", id: "ed-money", role: "img", hidden: true }, h("i", { class: "used" }), h("i")),
        h("p", { class: "queued", id: "ed-queued", hidden: true }),
        h("div", { class: "stop", id: "ed-stop", hidden: true }),
        h("div", { class: "ed-go" },
          h("button", { type: "button", class: "btn primary large", id: "ed-run", disabled: true, onclick: confirmRun }, "확인하고 실행"),
          h("div", { class: "ed-go-note" }, h("p", { id: "ed-ready" }),
            h("p", null, h("span", { class: "ed-passkey", id: "ed-passkey" }, "패스키 확인 중…"), " · ",
              h("a", { class: "ed-link", id: "ed-enroll", href: "/editor/enroll" }, "패스키 등록"))))),
      h("div", { class: "card ed-view" },
        h("div", { class: "ed-view-head" },
          h("span", { class: "vbadge pre", id: "ed-label" }, PREVIEW_LABEL),
          h("span", { class: "ed-job-title", id: "ed-job-title" }),
          btn("편집 중인 판 보기", () => { showDraft(); toStage(); }, { id: "ed-back", hidden: true }),
          h("label", { class: "v3d-thr", id: "ed-thr-box", hidden: true }, "밀도 기준 ",
            h("input", { type: "range", id: "ed-thr", min: "0.05", max: "0.95", step: "0.05", value: "0.5" }),
            " ", h("output", { class: "num", id: "ed-thr-v", for: "ed-thr" }, "0.50")),
          h("div", { class: "v3d-tools", role: "toolbar", "aria-label": "표시" }, tools,
            btn("처음 시점으로", () => S.viewer && S.viewer.reset(), { icon: "reset", iconOnly: true, quiet: true, id: "ed-reset" }))),
        S.stage,
        h("div", { class: "ed-curve", id: "ed-curve", hidden: true }),
        h("div", { class: "ed-summary", id: "ed-summary" }),
        h("p", { class: "foot", id: "ed-view-foot" }, PREVIEW_FOOT))),
    h("section", { class: "ed-jobs", id: "ed-jobs", "aria-label": "작업" },
      h("h2", { class: "sec-title" }, "작업 ", h("span", { class: "muted num", id: "ed-jobs-sum" })),
      h("p", { class: "ferr", id: "ed-jobs-err", hidden: true }),
      h("div", { class: "card ed-job-list", id: "ed-job-list" }, h("p", { class: "muted note" }, "작업 목록을 불러오는 중입니다."))),
    h("p", { class: "ed-note", id: "ed-note" }, NOT_EVIDENCE),
  ];
}

// Every stage this file made reads the new colours, the confirm window's too, open or not.
function rethemeStages() { for (const v of [S.viewer, S.cfViewer]) if (v) v.theme(); }

export async function mount(root, who) {
  S.root = root;
  S.who = who || {};
  root.dataset.state = "idle";
  root.replaceChildren(...skeleton());
  renderHead();  // no draft yet: nothing to list or revert
  try { S.viewer = new Viewer(S.stage); }
  catch (e) { S.stage.replaceChildren(h("div", { class: "v3d-msg err" }, "3D 화면을 만들지 못했습니다. 이 브라우저에서 WebGL을 쓸 수 없습니다.")); }
  const theme = $("theme");
  if (theme) theme.addEventListener("click", rethemeStages);
  if (window.matchMedia) window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", rethemeStages);

  // nobody looks: nothing is asked for (the confirm window may still be looking for its job, cfLook)
  const unseen = () => root.hidden || (document.hidden && !S.cf);
  setInterval(() => { if (!unseen()) loadBudget(); }, BUDGET_MS);
  setInterval(() => { if (!unseen() && !S.jobsBusy) loadJobs(); }, JOBS_MS);  // a slow list is waited for, not asked twice
  // the confirm window takes the button's event (without the dialog the button says it is missing)
  root.addEventListener("editor-confirm", e => { if (cfEl()) { e.preventDefault(); openConfirm(e.detail); } });
  wireConfirm();
  arrange();
  matchMedia(ONE_COLUMN).addEventListener("change", arrange);
  root.querySelector(".ed-head").addEventListener("keydown", closeOpened);
  const sel = $("f-template");
  sel.addEventListener("change", () => startFrom(sel.value));
  wirePointing();
  const thr = $("ed-thr"), finger = fingerSlide(thr, () => thr.value, v => { slideTo(thr, String(v)); setThreshold(); });
  thr.addEventListener("input", () => { if (!finger()) setThreshold(); });
  document.addEventListener("pointerdown", e => { if (HELD && !HELD.el.contains(e.target)) letGo(); }, true);
  document.addEventListener("keydown", undoKeys);
  addEventListener("viewentry", followAddress);
  addEventListener("pagehide", sendNow);
  // the page calls itself up to date once this has answered; a view that is not on screen holds nothing up
  onServerBack(() => { const all = renew(); return root.hidden ? null : all; });
  document.addEventListener("visibilitychange", () => { if (document.hidden) sendNow(); else if (!root.hidden) { lookAgain(); loadBudget(); loadJobs(); } });
  addEventListener("focus", () => { if (!root.hidden && Date.now() - S.lookedAt > JOBS_MS) lookAgain(); });
  command({ id: "editor.undo", label: "변경 되돌리기", view: "editor", key: "Ctrl+Z", run: () => undoStep(true) });
  command({ id: "editor.redo", label: "되돌린 변경 다시 하기", view: "editor", key: "Ctrl+Shift+Z", run: () => undoStep(false) });
  command({ id: "editor.start", label: "출발점 바꾸기", view: "editor", run: () => { if (!$("ed-pick").disabled) showCards(true); } });
  await Promise.all([begin(), loadBudget(), loadPasskey(), loadJobs()]);
}

// What the form needs never came: said in its place, asked for again by itself and by the button.
function lostInForm(title, res) {
  const again = () => { clearTimeout(S.startRetry); return begin(); };
  if (!$("ed-form").querySelector(`[data-lost="${title}${res.status}"]`)) {  // else the button keeps the focus
    const box = lost(title, everyText(RETRY_MS), res, btn("다시 시도", again, { id: "ed-begin-again" }));
    box.dataset.lost = title + res.status;
    drawInForm(box);
    said(`${title}. ${everyText(RETRY_MS)}`);
  }
  updateCost();
  retryStart(begin);
}
// The templates, then the draft the address names (or a new one). A bare #editor (the tab opened
// again) reopens the draft shown last in this browser, so a visit never adds a draft by itself;
// #editor=<template> asks for a new start. Retried while the dashboard cannot be reached.
async function begin() {
  const done = awaiting("출발점 목록을 불러오는"), tpl = await getJson("/api/editor/templates");
  done();
  const sel = $("f-template"), list = tpl.ok && tpl.body && Array.isArray(tpl.body.templates) ? tpl.body.templates : null;
  if (!list || !list.length) {
    setState("error");  // the form's place says why, once
    $("ed-start-name").textContent = list ? "출발점 없음" : "출발점 알 수 없음";
    if (list) drawInForm(emptyState("출발점이 없습니다", "problems/scenes에 장면 파일을 두고 이 화면을 다시 열어 주세요."));
    else lostInForm("출발점을 불러오지 못했습니다", tpl);
    if (list) said("출발점이 없습니다.");
    if (S.viewer) S.viewer.message("출발점이 있어야 조건을 그립니다.", "note");
    return;
  }
  clearErrors();
  S.templates = tpl.body.templates;
  if (Number.isInteger(tpl.body.max_cells)) S.maxCells = tpl.body.max_cells;
  // a start an agent wrote says so: its conditions are an agent's until a person confirms a run
  sel.replaceChildren(...S.templates.map(t => h("option", { value: t.id, "data-author": t.author || null },
    `${t.name} (${PHYSICS_KO[t.physics] || t.physics}${isNum(t.cells) ? ` · ${t.cells.toLocaleString("ko-KR")}셀` : ""}` +
    `${t.author === "agent" ? " · 에이전트 작성" : ""})`)));
  buildCards();
  renderStart();
  if (S.who.allowed === false) {
    errorAt(null, `이 로그인(${S.who.login || "없음"})은 편집기를 쓸 수 없습니다. 설정 [editor] allowed_logins를 확인하세요.`);
    sel.disabled = true;
    renderStart();
    setState("error");
    return;
  }
  // #editor=<draft id> reopens that draft; #editor=<template id> starts from that template
  const m = /^#editor=(.+)$/.exec(location.hash);
  let want = null;
  try { want = m ? decodeURIComponent(m[1]) : null; } catch (e) { want = null; }
  let last = null, gone = false;
  try { last = want ? null : localStorage.getItem(LAST_DRAFT); } catch (e) { last = null; }
  const reopen = want && DRAFT_ID.test(want) ? want : last && DRAFT_ID.test(last) ? last : null;
  if (reopen) {
    const done = awaiting("초안을 불러오는"), ask = ++S.asking, res = await getJson("/api/editor/drafts/" + encodeURIComponent(reopen));
    done();
    if (ask !== S.asking) return;  // another address was followed meanwhile
    if (res.ok && res.body && res.body.form) { useDraft(res.body, true); return; }
    if (res.status !== 404) {  // not gone: a new draft in its place would hide it
      setState("error");
      lostInForm("초안을 불러오지 못했습니다", res);
      if (S.viewer) S.viewer.message("초안이 있어야 조건을 그립니다.", "note");
      return;
    }
    dropKept(reopen);
    gone = !!want;
  }
  const start = S.templates.find(t => t.id === want) || S.templates.find(t => t.id === "cantilever") || S.templates[0];
  sel.value = start.id;
  await startFrom(start.id);
  if (gone && S.draft) note("주소의 초안이 서버에 없어 출발점에서 새로 시작했습니다.");
}
