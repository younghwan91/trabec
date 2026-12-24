// The 문제 편집 tab: pick a start, change its conditions in a form, see them in the 3D view.
// Loaded by shell.js (dynamic import) only when GET /api/editor/whoami answers 200. A form change
// waits DEBOUNCE_MS, then becomes a new revision (POST revisions, always applied to the start) and
// a condition preview at the run's h (POST preview, the engine's `trabec scene preview`); the 3D
// view dims and says "갱신 중" meanwhile. Every preview is "조건 미리보기 — 계산 전": conditions,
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
import * as F from "./editor-form.js";
import { Viewer, LAYERS } from "./viewer3d.js";

const PREVIEW_LABEL = "조건 미리보기 — 계산 전";
const PREVIEW_FOOT = "미리보기는 어느 영역에 무엇을 걸었는지만 그립니다. 형상도, 계산 결과도 아닙니다.";
const PHYSICS = [["elasticity", "탄성"], ["conduction", "열전도"], ["thermoelastic", "열-탄성"]];
const PHYSICS_KO = Object.fromEntries(PHYSICS);
const ROLE_KO = { design: "설계", keep_solid: "고체", keep_out: "비움", void: "설계 밖" };
const LAYER_KO = { loads: "하중", supports: "지지", uncertainty: "불확실성", solid: "고체", void: "비움", heat: "열" };
const AXES = ["x", "y", "z"];
const DRAFT_ID = /^d\d{8}T\d{6}-[0-9a-f]{6}$/;
const BUDGET_MS = 30000;
const DEFAULT_ITER = 150;
const JOBS_MS = 5000, LIVE_FRAME_MS = 500;
const LIVE_LABEL = "진행 중 — 결과 아님";
const NOT_EVIDENCE = "편집기 실행은 연구 판정의 근거가 아닙니다";
const JOB_ID = /^\d{4,}$/;
const LAST_DRAFT = "trabec-editor-draft";  // localStorage: the draft shown last, reopened by a bare #editor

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
const regionLabel = n => n.startsWith("face_") ? `격자 면 ${n.slice(5)}` : n;

// ---- state -------------------------------------------------------------------------------------
const S = {
  root: null, who: null, viewer: null, templates: [], maxCells: 200000, budget: null, budgetError: null,
  draft: null, rev: null, form: null, startForm: null, designList: false, changes: [],
  locked: [],  // the draft's read-only conditions (form.locked_conditions): shown, never sent
  run: { h_mm: null, max_iter: DEFAULT_ITER, max_usd: null },
  bounds: null, preview: null, previewKey: null, sentForms: {}, shown: null,
  version: 0, committed: 0, gen: 0, offline: null, commitRetry: null, startRetry: null, startError: null, local: new Map(), busy: false, again: false, refit: true, stage: null,
  // the preview drawn last (its scene.json) and its `<draft id>:<rev>@<h>`, the request's own;
  // cleared whenever the draft is left, so the confirm window never shows another draft's
  sceneDoc: null, sceneKey: null,
  passkey: null,  // GET passkey: {devices, banner}
  // the confirm window: one challenge at a time; cfGen makes every older answer stale
  cf: null, cfGen: 0, cfRetry: null, cfExpiry: null, cfViewer: null,
  // the job list and the job shown in the 3D view (null: the draft's preview)
  jobs: [], jobsSeq: 0, jobsError: null, curves: new Map(), curveSeq: new Map(), templateOf: new Map(), templateAsk: new Set(),
  job: null, viewToken: 0, liveTimer: null, liveRho: null, rowMsg: new Map(), cancelling: new Set(),
};

function setState(state) { S.root.dataset.state = state; }

// ---- requests ----------------------------------------------------------------------------------
// editor-form.js's: never rejects; a request that does not reach the dashboard answers
// {status: 0, offline: true}, which every caller shows as an error, and the screen tries again
// after RETRY_MS.
const RETRY_MS = 3000;
const { getJson, postJson, refusal } = F;
// A failed request: its message beside `field` (else at the top), state error, and (noted in
// S.offline with the draft generation it failed for) a retry later when the dashboard could not
// be reached.
function failed(res, field) {
  errorAt(field, refusal(res));
  setState("error");
  if (res.offline) S.offline = S.gen;
}
// Two retry slots: the draft's next commit, and getting a draft at all (the template list, a
// new start). A new start cancels the commit retry (that draft is left); an edit cancels the
// commit retry only when it schedules a commit itself.
function retryCommit() {
  clearTimeout(S.commitRetry);
  S.commitRetry = setTimeout(() => commit(), RETRY_MS);
}
function retryStart(fn) {
  clearTimeout(S.startRetry);
  S.startRetry = setTimeout(fn, RETRY_MS);
}
const draftUrl = (...parts) => ["/api/editor/drafts", encodeURIComponent(S.draft.id), ...parts].join("/");

// ---- errors beside their fields ------------------------------------------------------------------
function clearErrors() {
  for (const el of S.root.querySelectorAll(".ferr")) { el.textContent = ""; el.hidden = true; }
  for (const el of S.root.querySelectorAll("[aria-invalid]")) el.removeAttribute("aria-invalid");
}
function errorAt(field, message) {
  const target = F.fieldErrorTarget(field);
  const box = $(target + "-err") || $("f-general-err");
  const where = box === $(target + "-err") || !field ? "" : `${field}: `;
  box.textContent = where + message;
  box.hidden = false;
  const input = $(target);
  if (input && (input.tagName === "INPUT" || input.tagName === "SELECT")) input.setAttribute("aria-invalid", "true");
}
const errBox = id => h("span", { class: "ferr", id: id + "-err", role: "alert", hidden: true });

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
function numberInput(id, value, set, { nullable = false, step = "any", integer = false, size = 7, kind = "form", min = null, max = null } = {}) {
  const input = h("input", { type: "number", id, step, inputmode: "decimal", class: "num", style: `width:${size}em`, min, max });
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
const field = (label, input, id, unit) => h("label", { class: "fld" }, h("span", { class: "lab" }, label), input,
  unit ? h("span", { class: "unit" }, unit) : null, id ? errBox(id) : null);
const button = (text, onclick, props = {}) => h("button", { type: "button", class: "ed-btn", onclick, ...props }, text);

// The regions a load or support may sit on: the start's named regions, then the grid's faces.
function regionOptions(current) {
  const names = [...Object.keys(S.startForm.roles), ...F.FACE_REGIONS.filter(n => !(n in S.startForm.roles))];
  if (current && !names.includes(current)) names.push(current);
  return names.map(n => [n, regionLabel(n)]);
}

// ---- the form ------------------------------------------------------------------------------------
const usesForce = p => p !== "conduction";
const usesHeat = p => p !== "elasticity";

function loadRow(name, load) {
  const p = S.form.physics, id = `f-load-${name}`, force = load.force;
  const unused = force ? !usesForce(p) : !usesHeat(p);
  const note = name in S.startForm.loads ? ` · ${PHYSICS_KO[p]}에서는 쓰지 않아 빠집니다` : ` · ${PHYSICS_KO[p]}에는 둘 수 없습니다. 지워 주세요`;
  const remove = button("지우기", () => { delete S.form.loads[name]; renderForm(); changed("form"); }, { "aria-label": `${name} 지우기` });
  const parts = [
    h("div", { class: "rowhead" }, h("b", null, name), unused ? h("span", { class: "muted" }, note) : null, remove),
    errBox(id),
    field("영역", select(`${id}-region`, regionOptions(load.region), load.region, v => { load.region = v; }), `${id}-region`),
  ];
  if (force) {
    const vec = h("span", { class: "vec muted num", id: `${id}-vec` });
    const showVec = () => { vec.textContent = `= (${F.forceFromAngles(force.magnitude_N, force.azimuth_deg, force.elevation_deg).map(g).join(", ")}) N`; };
    const withVec = fn => v => { fn(v); try { showVec(); } catch (e) { vec.textContent = ""; } };
    showVec();
    parts.push(
      field("크기", numberInput(`${id}-mag`, force.magnitude_N, withVec(v => { force.magnitude_N = v; })), `${id}-mag`, "N"),
      h("div", { class: "pair" },
        field("방위", numberInput(`${id}-az`, force.azimuth_deg, withVec(v => { force.azimuth_deg = v; }), { size: 5 }), `${id}-az`, "°"),
        field("고도", numberInput(`${id}-el`, force.elevation_deg, withVec(v => { force.elevation_deg = v; }), { size: 5 }), `${id}-el`, "°")),
      vec,
      field("불확실성 평면", select(`${id}-plane`, [["", "없음"], ...F.PLANES.map(x => [x, x])], load.plane || "",
        v => { load.plane = v || null; }), `${id}-plane`));
  } else {
    parts.push(field("열원", numberInput(`${id}-power`, load.power_W, v => { load.power_W = v; }), `${id}-power`, "W"));
  }
  return h("div", { class: "item" + (unused ? " unused" : ""), id }, parts);
}

const newLoadName = () => F.newLoadName(S.form.loads, S.startForm.loads, S.locked);
function addLoad(heat) {
  const region = regionOptions()[0][0];
  S.form.loads[newLoadName()] = heat
    ? { region, force: null, power_W: 1, plane: null }
    : { region, force: { magnitude_N: 100, azimuth_deg: 0, elevation_deg: -90 }, power_W: null, plane: null };
  renderForm();
  changed("form");
}

function supportRow(s, i) {
  const id = `f-sup-${i}`, p = S.form.physics, n = S.form.supports.length;
  const fixed = S.locked.some(x => x.field === `supports[${i}]`);  // read-only: shown, not edited
  const axes = h("span", { class: "axes", id: `${id}-fix` }, AXES.map(a => {
    const box = h("input", { type: "checkbox", id: `${id}-fix-${a}` });
    box.checked = s.fix.includes(a);
    box.disabled = !usesForce(p) || fixed;
    box.addEventListener("change", () => {
      const on = new Set(s.fix);
      box.checked ? on.add(a) : on.delete(a);
      s.fix = AXES.filter(x => on.has(x));  // x, y, z order, as the server writes it
      changed("form");
    });
    return h("label", { class: "ax" }, box, a);
  }));
  const cooled = h("input", { type: "checkbox", id: `${id}-cooled` });
  cooled.checked = !!s.cooled;
  cooled.disabled = fixed;
  cooled.addEventListener("change", () => { s.cooled = cooled.checked; changed("form"); });
  // Supports are matched by their place in the list (they have no ids), so only the last one is
  // removed and none is ever reordered.
  const last = i === n - 1 && n > 1 && !fixed
    ? button("지우기", () => { S.form.supports.pop(); renderForm(); changed("form"); }, { "aria-label": `지지 ${i + 1} 지우기` }) : null;
  return h("div", { class: "item", id }, h("div", { class: "rowhead" }, h("b", null, `지지 ${i + 1}`), last), errBox(id),
    field("영역", lockable(select(`${id}-region`, regionOptions(s.region), s.region, v => { s.region = v; }), fixed), `${id}-region`),
    h("div", { class: "fld" }, h("span", { class: "lab" }, "고정"), axes, errBox(`${id}-fix`)),
    usesHeat(p) ? h("label", { class: "fld" }, h("span", { class: "lab" }, "냉각"), cooled, errBox(`${id}-cooled`)) : errBox(`${id}-cooled`));
}

const lockable = (el, off) => { el.disabled = off; return el; };

function section(title, id, ...body) {
  return h("fieldset", { class: "sec", id }, h("legend", null, title), errBox(id), body);
}

function renderForm() {
  const form = S.form, p = form.physics, el = $("ed-form");
  S.local.clear();
  const loads = Object.entries(form.loads);
  const forces = loads.filter(([, l]) => l.force), heats = loads.filter(([, l]) => !l.force);
  const physics = h("fieldset", { class: "sec", id: "f-physics" }, h("legend", null, "물리"), errBox("f-physics"),
    h("div", { class: "radios", role: "radiogroup" }, PHYSICS.map(([v, label]) => {
      const r = h("input", { type: "radio", name: "ed-physics", value: v, id: `f-physics-${v}` });
      r.checked = p === v;
      r.disabled = S.locked.length > 0 && p !== v;  // the server refuses a switch under read-only conditions
      r.addEventListener("change", () => { if (r.checked) { form.physics = v; renderForm(); changed("form"); } });
      return h("label", { class: "radio" }, r, label);
    })));
  const addSupport = select("ed-add-support", regionOptions(), regionOptions()[0][0], () => {}, "none");
  const roleOpts = Object.entries(ROLE_KO).filter(([k]) => k !== "void" || S.designList);
  const constraintKey = Object.keys(form.constraint)[0];
  const showHeat = usesHeat(p) || heats.length || form.delta_T_K != null || S.startForm.delta_T_K != null;
  el.replaceChildren(...[
    physics,
    F.lockedSection(h, S.locked),
    section("하중", "f-loads", forces.map(([n, l]) => loadRow(n, l)),
      usesForce(p) ? button("+ 하중 추가", () => addLoad(false), { id: "ed-add-load" }) : null),
    section("지지", "f-supports", form.supports.map(supportRow),
      h("div", { class: "fld" }, h("span", { class: "lab" }, "+ 지지 추가"), addSupport,
        button("추가", () => {
          form.supports.push({ region: addSupport.value, fix: usesForce(p) ? [...AXES] : [], cooled: p === "conduction" });
          renderForm(); changed("form");
        }, { id: "ed-add-support-go" }))),
    section("영역 역할", "f-roles", Object.entries(form.roles).map(([name, role]) =>
      field(name, select(`f-role-${name}`, roleOpts, role, v => { form.roles[name] = v; }), `f-role-${name}`))),
    showHeat ? section("열", "f-heat",
      usesHeat(p) ? null : h("p", { class: "muted note" }, "탄성에서는 열 조건을 쓰지 않습니다."),
      heats.map(([n, l]) => loadRow(n, l)),
      usesHeat(p) ? button("+ 열원 추가", () => addLoad(true), { id: "ed-add-heat" }) : null,
      field("냉각면 온도", numberInput("f-temp", form.temperature_K, v => { form.temperature_K = v; }, { nullable: true }), "f-temp", "K"),
      S.startForm.delta_T_K != null
        ? field("ΔT", numberInput("f-delta", form.delta_T_K, v => { form.delta_T_K = v; }, { nullable: true, size: 5 }), "f-delta", "K")
        : errBox("f-delta")) : [errBox("f-temp"), errBox("f-delta")],
    section("설정", "f-settings",
      field("방향 σ", numberInput("f-sigma", form.sigma_deg, v => { form.sigma_deg = v; }, { nullable: true, size: 5, min: 0, max: F.MAX_SIGMA_DEG }), "f-sigma", `° (0–${g(F.MAX_SIGMA_DEG)})`),
      h("div", { id: "f-constraint" }, errBox("f-constraint"),
        constraintKey === "volume_fraction"
          ? field("부피 분율", numberInput("f-vf", form.constraint.volume_fraction, v => { form.constraint.volume_fraction = v; }, { step: "0.01", size: 5, min: F.VF_RANGE[0], max: F.VF_RANGE[1] }), "f-vf", `${g(F.VF_RANGE[0])}–${g(F.VF_RANGE[1])}`)
          : field("질량", numberInput("f-mass", form.constraint[constraintKey], v => { form.constraint[constraintKey] = v; }), "f-mass", "g")),
      field("h", hSelect(), "f-h", "mm"),
      field("최대 단계", numberInput("f-iter", S.run.max_iter, v => { S.run.max_iter = v; }, { integer: true, size: 5, kind: "run", step: "1", min: 1, max: F.MAX_ITER }), "f-iter", `1–${F.MAX_ITER}`),
      field("비용 상한", numberInput("f-usd", S.run.max_usd, v => { S.run.max_usd = v; }, { step: "0.005", size: 6, kind: "run" }), "f-usd", "USD")),
  ].flat(Infinity).filter(Boolean));  // replaceChildren would print an array or null as text
  updateCost();
}

function hChoices() {
  const opts = S.bounds ? F.hOptions(S.bounds, S.maxCells) : [];
  if (isNum(S.run.h_mm) && !opts.includes(S.run.h_mm) && !S.bounds) opts.push(S.run.h_mm);
  return opts;
}
function hSelect() {
  const opts = hChoices();
  const el = select("f-h", opts.map(x => [String(x), String(x)]), String(S.run.h_mm), v => { S.run.h_mm = Number(v); }, "h");
  el.disabled = !S.bounds;  // the grid's bounds come with the first preview
  return el;
}
function refreshH() {
  const old = $("f-h");
  if (!old) return;
  const opts = hChoices();
  if (!opts.includes(S.run.h_mm) && opts.length) {  // the start's h is over the cell cap: the closest allowed
    S.run.h_mm = opts.reduce((a, b) => Math.abs(b - S.run.h_mm) < Math.abs(a - S.run.h_mm) ? b : a);
  }
  old.replaceWith(hSelect());
}

// ---- head: start, revision, changes, revert ----------------------------------------------------
// Without a draft on screen (none made yet, or the start being switched) there is nothing to
// list or revert: both buttons are off.
function renderHead() {
  const n = S.draft ? S.changes.length : 0;
  $("ed-rev").textContent = S.rev == null ? "—" : `r${S.rev}`;
  $("ed-changes").textContent = S.draft ? `출발점과 다른 곳 ${n}개` : "";
  $("ed-show-changes").disabled = !n;
  $("ed-revert").disabled = !n;
  const list = $("ed-change-list");
  list.replaceChildren(...S.changes.map(c => h("li", null, h("span", { class: "mono" }, c.field), " ", c.what)));
  if (!n) list.hidden = true;
  $("ed-show-changes").setAttribute("aria-expanded", String(!list.hidden));
}
function revert() {  // the start's form as a new revision (revisions are never rewritten)
  if (!S.draft || !S.startForm) return;
  S.form = clone(S.startForm);
  renderForm();
  changed("form");
}

// ---- the 3D view ---------------------------------------------------------------------------------
function setLayerButtons(info) {
  for (const k of LAYERS) {
    const b = $("ed-l-" + k);
    const refused = info && info.refused && info.refused[k];
    b.disabled = !info || !info.has[k] || !!refused;
    b.setAttribute("aria-pressed", String(!!S.viewer && S.viewer.drawn(k)));
    b.title = refused ? `셀이 ${refused.toLocaleString("ko-KR")}칸으로 많아 그리지 않았습니다.` : info && !info.has[k] ? "이 조건에는 없습니다." : "";
  }
}
function arrowDirection() {
  const a = S.viewer && S.viewer.items && S.viewer.items.arrows[0];
  if (!a) return "";
  const d = [0, 1, 2].map(i => a.end[i] - a.start[i]), m = Math.hypot(...d);
  return m > 0 ? JSON.stringify(d.map(c => Number((c / m).toFixed(3)) || 0)) : "";
}
async function drawPreview(body, gen, key) {
  if (!S.viewer) return;
  const url = typeof body.scene_url === "string" && body.scene_url.startsWith("/files/") && !body.scene_url.includes("..") ? body.scene_url : null;
  if (!url) { S.viewer.message("조건 그림(scene.json)을 만들지 못했습니다.", "note"); return; }
  const res = await getJson(url);
  if (gen !== S.gen || S.again) return;  // a newer preview or draft owns the view
  if (!res.ok || !res.body) throw Object.assign(new Error(refusal(res)), { offline: !!res.offline });
  S.sceneDoc = res.body;
  S.sceneKey = key;
  delete S.root.dataset.stale;
  if (S.job) return;  // a job is on the view: the preview waits for [편집 중인 판 보기]
  const info = S.viewer.showScene(res.body, S.refit);
  S.refit = false;
  setLayerButtons(info);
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
    lines.push(h("div", { class: "num", id: "ed-grid" }, `격자 ${grid.shape.join("×")} = ${Number(grid.cells).toLocaleString("ko-KR")} 셀 · h ${g(grid.h_mm)} mm`,
      loads.length ? ` · 하중 절점 ${loads.join(" · ")}` : "", sups.length ? ` · 지지 절점 ${sups.join(" · ")}` : ""));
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
  el.replaceChildren(...lines);
}

// ---- money: the cost line and the stop line --------------------------------------------------
function stopReasons() {
  const out = [];
  if (!S.draft) out.push("편집 중인 초안이 없습니다.");
  // the 3D view shows a job, the form the draft: run only what the view shows (UX-11)
  if (S.job) out.push(`지금 3D 보기는 작업 #${Number(S.job.id)}입니다. [편집 중인 판 보기]를 누른 뒤 실행할 수 있습니다.`);
  if (S.who && S.who.allowed === false) out.push("이 로그인은 편집기로 실행할 수 없습니다.");
  if (S.passkey && Array.isArray(S.passkey.devices) && !S.passkey.devices.length) out.push("등록된 패스키가 없습니다.");
  if (S.local.size) out.push("고칠 칸이 있습니다.");
  else if (S.version !== S.committed) out.push("화면의 조건이 아직 판으로 쓰이지 않았습니다.");
  if (!isNum(S.run.max_usd)) out.push("비용 상한을 적어 주세요.");
  else {
    let worst = null;
    try { worst = F.worstCaseUsd(F.timeoutForCap(S.run.max_usd)); } catch (e) { out.push(e.message); }
    if (worst != null) {
      const why = S.budget ? F.stopReason(S.budget, worst, S.run.max_usd)
        : `예산을 확인할 수 없어 실행하지 않습니다: ${S.budgetError || "예산을 받지 못했습니다"}`;
      if (why) out.push(why);
    }
  }
  if (!(Number.isInteger(S.run.max_iter) && S.run.max_iter >= 1 && S.run.max_iter <= F.MAX_ITER)) out.push(`최대 단계는 1–${F.MAX_ITER}여야 합니다.`);
  const key = `${S.rev}@${S.run.h_mm}`;
  if (S.root.dataset.state === "updating") out.push("미리보기를 갱신하는 중입니다.");
  else if (!(S.preview && S.preview.ok && S.previewKey === key)) out.push(`판 r${S.rev ?? "—"}, h ${g(S.run.h_mm)} mm에서 통과한 미리보기가 없습니다.`);
  return out;
}
function updateCost() {
  const cost = $("ed-cost"), stop = $("ed-stop"), run = $("ed-run");
  if (!cost) return;
  cost.textContent = isNum(S.run.max_usd) ? F.costLine(S.run.max_usd, S.budget) : "최대 비용 — · 비용 상한을 적어 주세요";
  const why = stopReasons();
  run.disabled = why.length > 0;
  stop.hidden = !why.length;
  stop.textContent = why.length ? "실행할 수 없습니다: " + why.join(" · ") : "";
}
async function loadBudget() {
  try {
    const res = await getJson("/api/editor/budget");
    if (res.ok && res.body) { S.budget = res.body; S.budgetError = null; }
    else { S.budget = null; S.budgetError = refusal(res); }
  } catch (e) { S.budget = null; S.budgetError = (e && e.message) || String(e); }
  if (S.run.max_usd == null && S.budget && isNum(S.budget.job_default_usd)) {
    S.run.max_usd = S.budget.job_default_usd;
    const usd = $("f-usd");
    if (usd && usd.value === "") usd.value = String(S.run.max_usd);
  }
  updateCost();
}
function confirmRun() {
  // The confirm window (summary, digest typed by hand, passkey) takes the event (openConfirm);
  // without it the button says so and stays here.
  const detail = { draft: S.draft && S.draft.id, rev: S.rev, run: { ...S.run }, preview: S.preview };
  const taken = !S.root.dispatchEvent(new CustomEvent("editor-confirm", { detail, cancelable: true }));
  if (taken) return;
  $("ed-stop").hidden = false;
  $("ed-stop").textContent = "확인 창이 아직 연결되지 않았습니다.";
}

// ---- revision and preview ----------------------------------------------------------------------
const schedule = F.debounce(() => commit(), F.DEBOUNCE_MS);

// kind "form": a new revision then a preview; "h": a preview at another h; "run": money only.
function changed(kind) {
  if (!S.draft) return;  // between starts: there is no form to save
  if (kind === "form") S.version++;
  if (kind === "form" || kind === "h") {
    clearTimeout(S.commitRetry);  // the commit this schedules is the retry
    setState("updating");
    schedule();
  }
  updateCost();
}

async function commit() {
  if (S.busy) { S.again = true; return; }  // one at a time: a revision's base is the last one written
  S.busy = true;
  S.offline = null;
  try {
    do { S.again = false; await commitOnce(); } while (S.again);
  } catch (e) {  // a bug, never a silent "갱신 중"
    console.error("editor", e);
    errorAt(null, "편집기 오류: " + ((e && e.message) || e));
    setState("error");
  } finally {
    S.busy = false;
    // only for the draft still on screen: a start chosen meanwhile has left the old one
    if (S.offline !== null && S.offline === S.gen && S.draft) retryCommit();
    updateCost();
  }
}

async function commitOnce() {
  if (!S.draft) return;  // a new start is on its way; nothing is saved to the one left
  const gen = S.gen;  // a new draft (another start) makes every answer of the old one stale
  clearErrors();
  for (const [id, message] of S.local) localError(id, message);
  if (S.local.size) { setState("error"); return; }
  if (S.version !== S.committed) {
    const version = S.version, sent = clone(S.form);
    let res = await postJson(draftUrl("revisions"), { base_rev: S.rev, form: sent });
    if (gen !== S.gen) return;
    if (res.status === 409 && res.body && Number.isInteger(res.body.latest)) {  // another tab wrote one: ours applies to the start too
      S.rev = res.body.latest;
      res = await postJson(draftUrl("revisions"), { base_rev: S.rev, form: sent });
      if (gen !== S.gen) return;
    }
    if (res.status !== 201 || !res.body) {
      failed(res, res.body && res.body.field);
      return;
    }
    S.rev = res.body.rev;
    S.changes = Array.isArray(res.body.changes) ? res.body.changes : [];
    S.sentForms[S.rev] = sent;
    S.committed = version;
    renderHead();
    if (S.again) return;  // the form moved on meanwhile: preview the next revision instead
  }
  await previewOnce(gen);
}

async function previewOnce(gen) {
  const rev = S.rev, hmm = S.run.h_mm, key = `${rev}@${hmm}`;
  const res = await postJson(draftUrl("revisions", String(rev), "preview"), isNum(hmm) ? { h_mm: hmm } : {});
  if (S.again || gen !== S.gen) return;
  if (!res.ok || !res.body) {
    failed(res, res.body && res.body.field);
    return;
  }
  const body = res.body;
  S.preview = body;
  S.previewKey = key;
  if (body.grid && Array.isArray(body.grid.bounds_mm)) {
    S.bounds = body.grid.bounds_mm;
    if (!isNum(S.run.h_mm)) S.run.h_mm = body.grid.h_mm;
    refreshH();
  }
  renderSummary(body, S.sentForms[rev] || S.form);
  if (!body.ok) {
    const e = body.error || {};
    errorAt(e.field, F.previewErrorText(e));
    setState("error");
    return;
  }
  try {
    await drawPreview(body, gen, sceneKey(S.draft.id, rev, hmm));
    if (gen !== S.gen) return;
  } catch (e) {
    if (gen !== S.gen) return;
    if (S.viewer) S.viewer.message("조건을 그리지 못했습니다: " + ((e && e.message) || e), "err");
    if (e && e.offline) failed({ offline: true }, null);
    else setState("error");
    return;
  }
  if (S.again) return;
  S.root.dataset.rev = String(rev);
  S.root.dataset.arrow = arrowDirection();
  setState("ready");
}

// ---- a draft -----------------------------------------------------------------------------------
function useDraft(d) {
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
  S.version = S.committed = 0;
  S.preview = null; S.previewKey = null; S.bounds = null; S.refit = true;
  dropScene();
  const t = S.templates.find(x => x.id === d.template);
  S.run.h_mm = t && isNum(t.h_mm) ? t.h_mm : null;
  $("f-template").value = d.template;
  try { history.replaceState(null, "", "#editor=" + encodeURIComponent(d.id)); } catch (e) { /* file: or sandbox */ }
  try { localStorage.setItem(LAST_DRAFT, d.id); } catch (e) { /* private mode */ }
  renderHead();
  renderForm();
  renderSummary(null);
  setState("updating");
  commit();  // r<n> is already written: just its preview
}

// A new draft from `template`. The draft on screen is left at once: its pending edit and commit
// retry are dropped and its form is taken away, so nothing more is saved to it, even while the
// new draft cannot be made yet.
async function startFrom(template) {
  S.gen++;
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
    renderHead();
    // what the view and the summary show is the start left: marked stale until the new preview
    S.root.dataset.stale = "true";
    dropScene();
    if (S.viewer && !S.job) S.viewer.message(`이전 출발점의 조건입니다. 새 출발점(${template})을 불러오는 중입니다.`, "note");
  }
  $("ed-form").replaceChildren(h("p", { class: "muted note", id: "ed-switching" }, `출발점(${template})을 불러오는 중입니다.`));
  setState("updating");
  clearErrors();
  const res = await postJson("/api/editor/drafts", { template });
  if (gen !== S.gen) return;
  if (res.status !== 201 || !res.body) {
    failed(res, res.body && res.body.field || "template");
    // never "불러오는 중" for good, in the form or the 3D view: the reason, and (unless a retry is
    // coming) a way to try again; replaceChildren would print a null as text, so only nodes are passed
    const why = res.offline ? `출발점(${template})을 불러오지 못했습니다. 대시보드에 닿으면 다시 불러옵니다.`
      : `출발점(${template})을 불러오지 못했습니다: ${refusal(res)}`;
    $("ed-form").replaceChildren(...[h("p", { class: "muted note", id: "ed-switching" }, why),
      res.offline ? null : button("다시 시도", () => startFrom(template), { id: "ed-start-again" })].filter(Boolean));
    S.startError = { text: (S.root.dataset.stale ? "이전 출발점의 조건입니다. 새 " : "") + why, kind: res.offline ? "note" : "err" };
    if (S.viewer && !S.job) S.viewer.message(S.startError.text, S.startError.kind);
    if (res.offline) retryStart(() => { if (gen === S.gen) startFrom(template); });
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
    el.textContent = "패스키 상태를 읽지 못했습니다: " + refusal(res);
    if (res.offline) setTimeout(loadPasskey, RETRY_MS);
    return;
  }
  S.passkey = res.body;
  const devs = res.body.devices;
  el.textContent = devs.length
    ? "패스키: " + devs.map(d => `${d.name} (${when(d.created_at)} 등록)`).join(", ")
    : "등록된 패스키 없음 — 터미널에서 uv run --extra dashboard python -m dashboard enroll 뒤 [패스키 등록]";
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
function cfMsg(text, kind) {
  const m = $("cf-msg");
  m.textContent = text || "";
  m.className = "cf-msg" + (kind ? " " + kind : "");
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
  const step = st === "error" || (c && c.expired) ? "again" : !live ? "wait" : !read ? "read"
    : F.typedOk($("cf-typed").value, c.body.digest) ? "key" : "type";
  dlg.dataset.step = step;
  const order = ["read", "type", "key"], at = order.indexOf(step);
  for (const li of dlg.querySelectorAll(".cf-steps li")) {
    const i = order.indexOf(li.dataset.s);
    li.dataset.now = i === at ? "true" : i < at ? "done" : "false";
    i === at ? li.setAttribute("aria-current", "step") : li.removeAttribute("aria-current");
  }
}
// the server's words as a sentence, then what to do about them
const cfRefusal = res => {
  const why = refusal(res), then = R.adviceFor(res.body && res.body.field);
  return then ? `${why}${/[.!?]$/.test(why) ? "" : "."} ${then}` : why;
};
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
    if (v && !/^[0-9a-f]*$/i.test(v)) cfMsg("16진 숫자(0–9, a–f)만 적어 주세요.", "warn");
    else if (v.length === 8 && S.cf && S.cf.body && !F.typedOk(v, S.cf.body.digest)) cfMsg(`digest와 다릅니다. ${R.firstWrong(v, S.cf.body.digest.slice(7, 15))}번째 글자부터 다시 보세요.`, "warn");
    else if (cfEl().dataset.state === "ready") cfMsg("");
    cfGoOk();
  });
  $("cf-scroll").addEventListener("scroll", () => { cfUnlock(); cfPaint(); });
  new ResizeObserver(() => { cfUnlock(); cfPaint(); }).observe($("cf-scroll"));
  $("cf-close").addEventListener("click", () => dlg.close());
  $("cf-go").addEventListener("click", () => signAndSubmit());
  $("cf-again").addEventListener("click", () => { if (S.cf) requestChallenge(S.cf); });
  dlg.addEventListener("close", () => {
    S.cfGen++;  // every answer still on its way is stale
    clearTimeout(S.cfRetry);
    clearTimeout(S.cfExpiry);
    S.cf = null;
    cfState("idle");
    dlg.dataset.unlocked = "false";
    typed.value = "";
    typed.disabled = true;
    cfPaint();
  });
}

function openConfirm(detail) {
  const dlg = cfEl();
  if (!dlg || !detail || !detail.draft || !Number.isInteger(detail.rev)) return;
  if (dlg.open) dlg.close();
  const c = { gen: ++S.cfGen, draft: detail.draft, rev: detail.rev,
    run: { h_mm: detail.run.h_mm, max_iter: detail.run.max_iter, max_usd: detail.run.max_usd },
    sceneDoc: S.sceneKey === sceneKey(detail.draft, detail.rev, detail.run.h_mm) ? S.sceneDoc : null, body: null };
  S.cf = c;
  // the start's name and the revision; the draft's machine id only as the tooltip
  const tpl = S.draft && S.draft.id === c.draft ? S.templates.find(t => t.id === S.draft.template) : null;
  $("cf-what").textContent = `${tpl ? tpl.name : "출발점"} · 판 r${c.rev}`;
  $("cf-what").title = `초안 ${c.draft}`;
  dlg.showModal();
  requestChallenge(c);
}

function cfClear() {
  for (const id of ["cf-run", "cf-changes", "cf-summary", "cf-digest", "cf-sum"]) $(id).replaceChildren();
}

async function requestChallenge(c) {
  if (S.cf !== c) return;
  const gen = c.gen = ++S.cfGen;
  clearTimeout(S.cfRetry);
  clearTimeout(S.cfExpiry);
  c.body = null; c.expired = false; c.spent = false; c.seen = 0;
  cfState("loading");
  cfEl().dataset.unlocked = "false";
  $("cf-typed").disabled = true;
  $("cf-again").hidden = true;
  cfClear();
  cfMsg("확인 요청을 받는 중입니다…");
  cfGoOk();
  const url = `/api/editor/drafts/${encodeURIComponent(c.draft)}/revisions/${c.rev}/challenge`;
  const res = await postJson(url, { run: c.run });
  if (gen !== S.cfGen || S.cf !== c) return;  // closed, reopened or asked again meanwhile
  if (!res.ok || !res.body || !res.body.publicKey || typeof res.body.digest !== "string") {
    cfState("error");
    cfMsg(cfRefusal(res), "err");
    $("cf-again").hidden = false;
    cfGoOk();
    // asking for a challenge spends nothing: while unreachable, ask again by itself
    if (res.offline) S.cfRetry = setTimeout(() => { if (S.cf === c && gen === S.cfGen) requestChallenge(c); }, RETRY_MS);
    return;
  }
  c.body = res.body;
  renderConfirm(c);
  const ttl = Number.isFinite(res.body.publicKey.timeout) ? res.body.publicKey.timeout : 120000;
  S.cfExpiry = setTimeout(() => {
    if (S.cf !== c || gen !== S.cfGen) return;
    c.expired = true;
    cfMsg("확인 요청의 2분이 지났습니다. 다시 받아 조건을 끝까지 읽으면 이어서 확인할 수 있습니다.", "warn");
    $("cf-again").hidden = false;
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
  $("cf-run").replaceChildren(...[row("h", `${g(run.h_mm)} mm`), row("최대 단계", String(run.max_iter))].flat());
  const changes = Array.isArray(b.changes) ? b.changes : [];
  $("cf-changes").replaceChildren(...(changes.length
    ? changes.map(x => h("li", null, h("span", { class: "mono" }, String(x.field)), " ", changeText(String(x.what))))
    : [h("li", { class: "muted" }, "없습니다. 출발점 그대로 실행합니다.")]));
  const usd = (v, d) => isNum(v) ? [v.toFixed(d), h("small", null, " USD")] : "—";
  $("cf-sum").replaceChildren(...[["최대 비용", usd(b.worst_usd, 4)], ["비용 상한", usd(run.max_usd, 3)],
    ["시간 제한", isNum(b.timeout_s) ? F.elapsedText(b.timeout_s) : "—"]].map(([k, v]) => h("div", null, h("dt", null, k), " ", h("dd", null, v))));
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
  cfMsg("패스키로 확인해 주세요(지문·PIN)…");
  let cred;
  try {
    if (!navigator.credentials || !navigator.credentials.get) throw Object.assign(new Error("이 브라우저·주소에서는 패스키를 쓸 수 없습니다."), { name: "NotSupportedError" });
    const pk = window.PublicKeyCredential && typeof PublicKeyCredential.parseRequestOptionsFromJSON === "function"
      ? PublicKeyCredential.parseRequestOptionsFromJSON(c.body.publicKey) : F.requestOptions(c.body.publicKey);
    cred = await navigator.credentials.get({ publicKey: pk });
    if (!cred) throw new Error("패스키가 답하지 않았습니다.");
  } catch (e) {
    if (gen !== S.cfGen || S.cf !== c) return;
    cfState("ready");  // the challenge is not spent: the reader may try the passkey again
    cfMsg(e && e.name === "NotAllowedError" ? "패스키 확인이 취소되었거나 시간이 지났습니다. [패스키로 실행]을 누르면 다시 묻습니다."
      : `패스키를 쓰지 못했습니다: ${(e && e.message) || e}`, "err");
    cfGoOk();
    return;
  }
  if (gen !== S.cfGen || S.cf !== c) return;
  let assertion;
  try { assertion = F.credentialToJSON(cred); }
  catch (e) { cfState("ready"); cfMsg(`패스키 답을 읽지 못했습니다: ${(e && e.message) || e}`, "err"); cfGoOk(); return; }
  cfState("sending");
  c.spent = true;  // the server spends the challenge first, whatever follows
  cfMsg("작업을 보내는 중입니다…");
  const res = await postJson("/api/editor/jobs", { draft: c.draft, rev: c.rev, file_sha256: c.body.file_sha256,
    digest: c.body.digest, typed, run: c.body.run || c.run, assertion });
  loadJobs();  // whatever the window does now, the list shows what the server has
  if (gen !== S.cfGen || S.cf !== c) return;
  if (res.status === 201 && res.body && res.body.job) {
    S.rowMsg.set(res.body.job.id, { text: "대기열에 넣었습니다.", state: res.body.job.state });
    cfEl().close();
    return;
  }
  cfState("error");
  cfMsg(res.offline ? "대시보드에 닿지 못했습니다. 작업이 들어갔는지 작업 목록에서 확인하고, 아니면 확인 요청을 다시 받으세요."
    : cfRefusal(res), "err");
  $("cf-again").hidden = false;
  cfGoOk();
}

// ---- the job list ----------------------------------------------------------------------------
const labelWord = k => window.trabecVer ? window.trabecVer.word(k) : String(k);
const labelTip = k => window.trabecVer ? window.trabecVer.tip(k) : "";
const liveQuery = id => "?run=" + encodeURIComponent(id);
const fileUrl = u => typeof u === "string" && u.startsWith("/files/") && !u.includes("..") ? u : null;

const PAST_CURVES = 8;  // the newest ended jobs whose curve the list shows
const curveAsked = new Set();
const openWhy = new Set();  // jobs whose raw reason the reader opened, kept across redraws
const drawnRows = new Map();  // job id -> {key, el}: a row is redrawn only when what it shows changed

async function loadJobs() {
  const seq = ++S.jobsSeq;
  const res = await getJson("/api/editor/jobs");
  if (seq !== S.jobsSeq) return;  // a newer poll was sent: its answer is the one shown
  const box = $("ed-jobs-err");
  if (!res.ok || !res.body || !Array.isArray(res.body.jobs)) {
    box.textContent = res.status === 404 ? "이 대시보드에는 작업 대기열이 없습니다."
      : `작업 목록을 받지 못했습니다: ${refusal(res)}${S.jobs.length ? " 아래는 마지막으로 받은 목록입니다." : ""}`;
    box.hidden = false;
    if (!S.jobs.length) {  // never "불러오는 중" for good
      box.hidden = true;
      $("ed-job-list").replaceChildren(h("div", { class: "empty" }, h("b", null, "작업 목록을 받지 못했습니다"),
        h("p", null, res.status === 404 ? "이 대시보드에는 작업 대기열이 없습니다." : `${refusal(res)} ${JOBS_MS / 1000}초마다 다시 확인합니다.`)));
    }
    return;  // the next poll (JOBS_MS) tries again
  }
  box.hidden = true;
  S.jobs = res.body.jobs.filter(j => j && typeof j.id === "string" && JOB_ID.test(j.id));
  const errs = Array.isArray(res.body.errors) ? res.body.errors : [];
  if (errs.length) { box.textContent = "대기열 기록: " + errs[errs.length - 1]; box.hidden = false; }
  for (const j of S.jobs.filter(x => x.live && !F.ACTIVE_JOB.has(x.state)).slice(0, PAST_CURVES)) {
    if (S.curves.has(j.id) || curveAsked.has(j.id)) continue;
    curveAsked.add(j.id);  // an ended job's curve no longer changes: read once
    loadCurve(j);
  }
  for (const j of S.jobs) {
    if (j.draft && DRAFT_ID.test(j.draft)) askTemplate(j.draft);
    if (j.live && (F.ACTIVE_JOB.has(j.state) || (S.job && S.job.id === j.id && !S.curves.has(j.id)))) loadCurve(j);
  }
  renderJobs();
  followShownJob();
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
  const res = await getJson("/api/live/steps" + liveQuery(j.live));
  if (S.curveSeq.get(j.id) !== seq) return;  // a newer read of this job's curve was sent
  if (!res.ok || !res.body || !Array.isArray(res.body.steps)) return;  // kept: the next poll reads it again
  S.curves.set(j.id, res.body);
  renderJobs();
  if (S.job && S.job.id === j.id) drawCurve(res.body);
}

function renderJobs() {
  const list = $("ed-job-list");
  if (!list) return;
  const active = S.jobs.filter(j => F.ACTIVE_JOB.has(j.state)).length, queued = S.jobs.filter(j => j.state === "queued").length;
  $("ed-jobs-sum").textContent = S.jobs.length ? `${S.jobs.length}개 · 진행 ${active} · 대기 ${queued}` : "";
  if (!S.jobs.length) {
    drawnRows.clear();
    list.replaceChildren(h("div", { class: "empty" }, h("b", null, "아직 실행한 작업이 없습니다"),
      h("p", null, "조건을 정하고 [확인하고 실행]을 누르면 진행과 비용이 여기에 나타납니다.")));
    return;
  }
  // the control in use keeps the keyboard when its row is redrawn
  const at = document.activeElement, held = at && list.contains(at) && at.dataset.act
    ? { id: at.closest(".job").dataset.job, act: at.dataset.act } : null;
  const ids = new Set(S.jobs.map(j => j.id));
  for (const id of drawnRows.keys()) if (!ids.has(id)) drawnRows.delete(id);
  const rows = S.jobs.map(j => {
    const note = rowNote(j), now = Date.now();
    const st = F.jobStatus(j, labelWord, S.curves.get(j.id) || null, now), curve = S.curves.get(j.id);
    const key = JSON.stringify([j, st, S.templateOf.get(j.draft) || null, curve ? [curve.last_step, curve.rows] : null,
      !!(S.job && S.job.id === j.id), S.cancelling.has(j.id), note]);
    const old = drawnRows.get(j.id);
    if (old && old.key === key) return old.el;
    const el = jobRow(j, st, note);
    drawnRows.set(j.id, { key, el });
    return el;
  });
  if (rows.length !== list.children.length || rows.some((el, i) => list.children[i] !== el)) list.replaceChildren(...rows);
  if (held && !list.contains(document.activeElement)) {
    const row = rows.find(el => el.dataset.job === held.id), el = row && row.querySelector(`[data-act="${held.act}"]`);
    if (el && !el.disabled) el.focus({ preventScroll: true });
  }
}

// 대기, 준비, 실행, 끝 as cells; while it runs, the third fills with its steps of the most allowed.
function jobTimeline(j) {
  const curve = S.curves.get(j.id), most = j.run && j.run.max_iter;
  const share = j.state === "running" && curve && Number.isInteger(curve.last_step) && most > 0 ? Math.min(100, curve.last_step / most * 100) : null;
  const word = { done: "지남", now: "지금", end: "끝남", skip: "거치지 않음" };
  return h("ol", { class: "job-steps", "aria-label": "진행" }, R.jobStages(j).map((s, i) => {
    const fill = h("i");
    if (s === "now" && i === 2) fill.style.width = (share ?? 0) + "%";
    return h("li", { "data-s": s, "aria-current": s === "now" ? "step" : null, title: share !== null && i === 2 ? `최대 ${most}단계 가운데 ${curve.last_step}단계` : word[s] },
      h("span", { class: "cell" }, fill), R.STAGES[i]);
  }));
}
function jobSpark(j) {
  const c = R.curveShape(S.curves.get(j.id), 120, 28);
  if (!c) return null;
  const pic = svgEl("svg", { viewBox: "0 0 120 28", class: "job-spark", role: "img", "aria-label": `수렴 곡선 J/J0, ${c.last}단계에서 ${c.now.toFixed(3)}` });
  pic.append(svgEl("path", { d: c.d }), svgEl("rect", { x: Math.min(115, c.x - 2.5), y: c.y - 2.5, width: 5, height: 5 }));
  return h("span", { class: "job-curve num", title: `J/J0 · 단계 ${c.first}–${c.last}` }, pic, F.ACTIVE_JOB.has(j.state) ? null : `J/J0 ${c.now.toFixed(3)}`);
}
function jobWhy(j, why) {
  const w = R.jobReason(why);
  if (!w.raw) return h("p", { class: "job-why" }, w.text);
  const raw = h("details", { ontoggle: e => { e.target.open ? openWhy.add(j.id) : openWhy.delete(j.id); } },
    h("summary", { "data-act": "why" }, "원문"), h("code", { class: "mono" }, w.raw));
  raw.open = openWhy.has(j.id);
  return h("div", { class: "job-why" }, h("p", null, w.text), raw);
}

function jobRow(j, st, note) {
  const tpl = S.templateOf.get(j.draft);
  const design = j.files && fileUrl(j.files["design.stl"]);
  const canLive = !!j.live && st.active, canShow = canLive || !!design;
  const title = `#${Number(j.id)} ${tpl || j.draft || "—"} r${j.rev ?? "—"}`;
  const actions = [];
  const asking = S.cancelling.has(j.id);  // one stop/cancel request at a time per job
  if (st.active) actions.push(button(j.stopping ? "중지하는 중" : "중지", () => cancelJob(j), { class: "btn", "data-act": "stop", disabled: !!j.stopping || asking, "aria-label": `작업 ${title} 중지` }));
  else if (j.state === "queued") actions.push(button("취소", () => cancelJob(j), { class: "btn", "data-act": "stop", disabled: asking, "aria-label": `작업 ${title} 취소` }));
  if (canShow) actions.push(button(canLive ? "실시간 보기" : "3D 보기", () => showJob(j.id), { class: "btn v3d-btn", "data-act": "show", "aria-label": `작업 ${title} ${canLive ? "실시간 보기" : "3D 보기"}` }));
  const shown = S.job && S.job.id === j.id;
  const cost = R.jobCost(j), took = st.active || j.state === "queued" ? null : R.jobSeconds(j);
  const row = h("div", { class: "job" + (shown ? " shown" : ""), "data-job": j.id, "aria-current": shown ? "true" : null },
    h("div", { class: "job-head" },
      h("button", { type: "button", class: "job-title mono", "data-act": "title", disabled: !canShow, onclick: () => showJob(j.id),
        title: canShow ? "3D 창에서 봅니다" : "보여 줄 프레임이나 결과가 아직 없습니다" }, title),
      st.active ? null : h("span", { class: "job-when num" },  // an active job's line says how long it has run
        h("time", { class: "ago", "data-iso": j.created_at, title: `${when(j.created_at)} 요청` }, window.ago ? window.ago(j.created_at) : when(j.created_at)),
        took === null ? null : h("span", { title: "요청부터 끝까지, 기다린 시간을 포함합니다" }, ` · ${F.elapsedText(took)} 걸림`))),
    // one line of text ("상태 · … · … USD"), its parts placed in the row's columns by css; a done
    // job's tooltip explains its label, any other job's reason is the text under the row
    h("span", { class: "job-status num" }, R.statusSlots(st.parts).map(([slot, texts], i) => [i ? h("span", { class: "sep" }, " · ") : null,
      h("span", { class: "job-" + slot, title: i === 0 && j.state === "done" ? labelTip(j.label || "unknown") : null }, slot === "cost" ? costText(texts.join(" · ")) : texts.join(" · "))])),
    jobTimeline(j),
    cost ? h("span", { class: "job-cap num" }, meter(cost), `상한 ${cost.cap.toFixed(3)}`) : null,
    jobSpark(j),
    h("span", { class: "job-actions" }, actions),
    st.why ? jobWhy(j, st.why) : null,
    note ? h("p", { class: "job-msg", role: "status" }, note) : null);
  row.dataset.state = j.state;
  row.dataset.label = j.label || "";
  return row;
}
// "0.050 USD (추정: 최대 비용)": the amount, its caveat under it in quieter type.
function costText(text) {
  const i = text.indexOf(" (");
  return i < 0 ? text : [text.slice(0, i), " ", h("small", null, text.slice(i + 1))];
}
function meter(cost) {
  const i = h("i", { class: cost.over ? "bad" : cost.held ? "held" : null });  // held: reserved, not spent
  i.style.width = cost.percent + "%";
  return h("span", { class: "bar thin", title: `상한의 ${Math.round(cost.percent)}%` }, i);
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
  renderJobs();
  loadJobs();
}

// ---- a job in the 3D view ---------------------------------------------------------------------
function viewHead(job, badge) {
  const lab = $("ed-label");
  // a job that ended otherwise than done says how it ended first, as its row does
  const ended = badge === "result" && job.state !== "done";
  // a result is coloured as the gallery colours its label (media.js's .ver chip); an ended job
  // that is not done is never a result
  const shown = job && /^[a-z_]+$/.test(job.label || "") && job.label !== "running" ? job.label : "unknown";
  lab.className = badge === "live" ? "vbadge live" : badge === "pre" ? "vbadge pre"
    : "ver " + (ended ? "not_a_result" : shown);
  lab.textContent = badge === "live" ? LIVE_LABEL : badge === "pre" ? PREVIEW_LABEL
    : ended ? job.state_text || job.state : labelWord(job.label && job.label !== "running" ? job.label : "unknown");
  lab.title = badge === "result" && !ended ? labelTip(job.label || "unknown") : ended ? job.reason || "" : "";
  $("ed-job-title").textContent = job ? `작업 #${Number(job.id)}` : "";
  $("ed-back").hidden = !job;
  $("ed-thr-box").hidden = badge !== "live";  // a live view's density threshold, as 실시간 has
  $("ed-view-foot").textContent = !job ? PREVIEW_FOOT : badge === "live" ? liveFoot()
    : `작업 #${Number(job.id)}의 design.stl과 조건. ${NOT_EVIDENCE}.`;
}
const thrValue = () => Number($("ed-thr").value);
const liveFoot = () => `실시간 (${LIVE_FRAME_MS / 1000}초마다 확인) · 밀도 ${thrValue().toFixed(2)} 이상인 칸의 겉면만 그립니다. ` +
  `최적화 중인 모양이며 결과가 아닙니다. ${NOT_EVIDENCE}.`;
function setThreshold() {
  const t = thrValue();
  $("ed-thr-v").textContent = t.toFixed(2);
  if (S.viewer) S.viewer.setThreshold(t);
  if (S.job && S.job.mode === "live") $("ed-view-foot").textContent = liveFoot();
}
function stopLiveView() {
  clearTimeout(S.liveTimer);
  S.liveTimer = null;
  S.liveRho = null;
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
  delete S.root.dataset.step;
  viewHead(j, mode);
  renderJobs();
  updateCost();
  const curve = S.curves.get(id);
  if (curve) drawCurve(curve); else { $("ed-curve").hidden = false; $("ed-curve").replaceChildren(h("p", { class: "muted" }, "수렴 기록을 읽는 중입니다.")); }
  if (j.live) loadCurve(j);
  const mine = () => S.job && S.job.token === token;
  try {
    if (mode === "result") {
      const scene = j.files && fileUrl(j.files["scene.json"]);
      const info = await S.viewer.load({ design: { url: design }, scene: scene ? { url: scene } : null });
      if (!mine() || !info) return;
      setLayerButtons(info);
    } else {
      const res = await getJson("/api/live/frame" + liveQuery(j.live));
      if (!mine()) return;
      const scene = res.ok && res.body && res.body.scene && fileUrl(res.body.scene.url) ? { url: res.body.scene.url } : null;
      const info = await S.viewer.loadLive({ scene });
      if (!mine() || !info) return;
      S.viewer.setThreshold(thrValue());  // the viewer starts every live view at 0.5: the slider's value wins
      setLayerButtons(info);
      liveTick(j, token);
    }
  } catch (e) {
    if (mine()) S.viewer.message("작업을 그리지 못했습니다: " + ((e && e.message) || e), "err");
  }
}

// One live frame: the density only when the frame names a new one (a short poll, like 실시간).
async function liveTick(j, token) {
  const mine = () => S.job && S.job.token === token;
  if (!mine()) return;
  const next = () => { if (mine()) S.liveTimer = setTimeout(() => liveTick(j, token), LIVE_FRAME_MS); };
  if (S.root.hidden) return next();
  const res = await getJson("/api/live/frame" + liveQuery(j.live));
  if (!mine()) return;
  const f = res.body;
  if (!res.ok || !f || !f.grid) {
    S.viewer.message("실시간 기록을 읽지 못했습니다: " + refusal(res) + " 다시 시도합니다.", "note");
    return next();
  }
  if (f.rho_file !== S.liveRho && typeof f.rho_url === "string" && f.rho_url.startsWith("/api/live/rho?")) {
    let bytes = null;
    try {
      const r = await fetch(f.rho_url, { cache: "no-store" });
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
    viewHead(j, "result");
    $("ed-thr-box").hidden = false;  // the last frame's density can still be thresholded
    S.root.dataset.mode = "last-frame";  // no longer following, and not a result either
    S.viewer.message(`${j.state_text}: 마지막 프레임입니다. 결과 파일(design.stl)이 없습니다.`, "note");
  }
}

function showDraft() {
  stopLiveView();
  S.viewToken++;
  S.job = null;
  S.root.dataset.view = "draft";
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
function drawCurve(curve) {
  const box = $("ed-curve");
  box.hidden = false;
  const c = R.curveShape(curve, 600, 90, 4);
  if (!c) {
    const n = (curve.steps || []).filter(p => Array.isArray(p) && isNum(p[0]) && isNum(p[1])).length;
    box.replaceChildren(h("p", { class: "muted" }, n ? "수렴 곡선은 두 번째 단계부터 그립니다." : "수렴 곡선: 아직 기록된 단계가 없습니다."));
    return;
  }
  const pic = svgEl("svg", { viewBox: "0 0 600 90", preserveAspectRatio: "none", class: "curve", role: "img",
    "aria-label": `J/J0 ${c.now.toFixed(3)}, 단계 ${c.last}` });
  pic.append(svgEl("path", { d: c.d, fill: "none", stroke: "var(--accent)", "stroke-width": 1.5, "vector-effect": "non-scaling-stroke" }));
  const dot = h("i", { class: "now" });  // outside the stretched drawing, so it stays square
  dot.style.left = c.x / 6 + "%";
  dot.style.top = c.y / 0.9 + "%";
  box.replaceChildren(
    h("div", { class: "ed-curve-head num" }, h("span", null, "수렴 곡선 J/J0"), " ", h("b", null, `지금 ${c.now.toFixed(3)}`)),
    h("div", { class: "ed-curve-plot num" }, h("span", { class: "hi" }, c.hi.toFixed(3)), h("span", { class: "lo" }, c.lo.toFixed(3)),
      h("div", { class: "area" }, pic, dot)),
    h("div", { class: "ed-curve-axis num" }, h("span", null, `단계 ${c.first}`), h("span", null, String(c.last))));
}

// ---- mounting ----------------------------------------------------------------------------------
function skeleton() {
  const tools = LAYERS.map(k => h("button", { type: "button", class: "tog", id: "ed-l-" + k, "data-layer": k, "aria-pressed": "false", disabled: true,
    onclick: e => {
      if (!S.viewer) return;
      const b = e.currentTarget, on = b.getAttribute("aria-pressed") !== "true";
      b.setAttribute("aria-pressed", String(on));
      S.viewer.setLayer(k, on);
    } }, LAYER_KO[k]));
  const list = h("ul", { class: "changes", id: "ed-change-list", hidden: true });
  const show = button("바뀐 곳 보기", () => { list.hidden = !list.hidden; renderHead(); }, { id: "ed-show-changes", "aria-controls": "ed-change-list" });
  S.stage = h("div", { class: "v3d-stage ed-stage", id: "ed-stage" });
  return [
    h("p", { class: "ed-banner", id: "ed-banner", role: "status", hidden: true }),
    h("div", { class: "card ed-head" },
      h("label", { class: "fld" }, h("span", { class: "lab" }, "출발점"), h("select", { id: "f-template" }), errBox("f-template")),
      h("span", null, "판 ", h("b", { id: "ed-rev", class: "num" }, "—"), errBox("f-rev")),
      h("span", { id: "ed-changes" }), show,
      button("되돌리기", revert, { id: "ed-revert", title: "출발점의 조건을 새 판으로 씁니다" }),
      h("span", { class: "ed-passkey muted", id: "ed-passkey" }, "패스키 확인 중…"),
      h("a", { class: "ed-btn", id: "ed-enroll", href: "/editor/enroll" }, "패스키 등록"),
      list, errBox("f-general")),
    // the form, the 3D view, then the money and the run button: in this order in the page (the
    // keyboard's order and a phone's), while on a desktop the grid puts the run bar under the form,
    // in sight as the form scrolls
    h("div", { class: "ed-body" },
      h("form", { class: "card ed-form", id: "ed-form", novalidate: true, onsubmit: e => e.preventDefault() }),
      h("div", { class: "card ed-view" },
        h("div", { class: "ed-view-head" },
          h("span", { class: "vbadge pre", id: "ed-label" }, PREVIEW_LABEL),
          h("span", { class: "ed-job-title", id: "ed-job-title" }),
          h("span", { class: "ed-updating", "aria-live": "polite" }, "갱신 중"),
          h("span", { class: "ed-stale-note" }, "이전 출발점"),
          button("편집 중인 판 보기", () => showDraft(), { id: "ed-back", hidden: true }),
          h("label", { class: "v3d-thr", id: "ed-thr-box", hidden: true }, "밀도 기준 ",
            h("input", { type: "range", id: "ed-thr", min: "0.05", max: "0.95", step: "0.05", value: "0.5", oninput: setThreshold }),
            " ", h("output", { class: "num", id: "ed-thr-v", for: "ed-thr" }, "0.50")),
          h("div", { class: "v3d-tools", role: "toolbar", "aria-label": "표시" }, tools,
            button("시점 초기화", () => S.viewer && S.viewer.reset(), { id: "ed-reset" }))),
        S.stage,
        h("div", { class: "ed-curve", id: "ed-curve", hidden: true }),
        h("div", { class: "ed-summary", id: "ed-summary", "aria-live": "polite" }),
        h("p", { class: "foot", id: "ed-view-foot" }, PREVIEW_FOOT)),
      h("div", { class: "card ed-runbar", id: "ed-runbar" },
        h("p", { class: "cost num", id: "ed-cost" }),
        h("p", { class: "stop", id: "ed-stop", hidden: true }),
        h("button", { type: "button", class: "ed-run", id: "ed-run", disabled: true, onclick: confirmRun }, "확인하고 실행"))),
    h("section", { class: "card ed-jobs", id: "ed-jobs", "aria-label": "작업" },
      h("h2", null, "작업 ", h("span", { class: "muted", id: "ed-jobs-sum" })),
      h("p", { class: "ferr", id: "ed-jobs-err", role: "alert", hidden: true }),
      h("div", { class: "ed-job-list", id: "ed-job-list" }, h("p", { class: "muted note" }, "작업 목록을 불러오는 중입니다."))),
    h("p", { class: "ed-note", id: "ed-note" }, NOT_EVIDENCE),
  ];
}

export async function mount(root, who) {
  S.root = root;
  S.who = who || {};
  root.dataset.state = "idle";
  root.replaceChildren(...skeleton());
  renderHead();  // no draft yet: nothing to list or revert
  try { S.viewer = new Viewer(S.stage); }
  catch (e) { S.stage.replaceChildren(h("div", { class: "v3d-msg err" }, "3D 화면을 만들지 못했습니다. 이 브라우저에서 WebGL을 쓸 수 없습니다.")); }
  const retheme = () => { if (S.viewer) S.viewer.theme(); };
  const theme = $("theme");
  if (theme) theme.addEventListener("click", retheme);
  if (window.matchMedia) window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", retheme);

  setInterval(() => { if (!root.hidden) loadBudget(); }, BUDGET_MS);
  setInterval(() => { if (!root.hidden) loadJobs(); }, JOBS_MS);
  // the confirm window takes the button's event (without the dialog the button says it is missing)
  root.addEventListener("editor-confirm", e => { if (cfEl()) { e.preventDefault(); openConfirm(e.detail); } });
  wireConfirm();
  const sel = $("f-template");
  sel.addEventListener("change", () => startFrom(sel.value));
  await Promise.all([begin(), loadBudget(), loadPasskey(), loadJobs()]);
}

// The templates, then the draft the address names (or a new one). A bare #editor (the tab opened
// again) reopens the draft shown last in this browser, so a visit never adds a draft by itself;
// #editor=<template> asks for a new start. Retried while the dashboard cannot be reached.
async function begin() {
  const tpl = await getJson("/api/editor/templates");
  const sel = $("f-template");
  if (!tpl.ok || !tpl.body || !Array.isArray(tpl.body.templates) || !tpl.body.templates.length) {
    if (tpl.ok) { errorAt("template", "출발점(problems/scenes)이 없습니다."); setState("error"); }
    else failed(tpl, "template");
    if (tpl.offline) retryStart(begin);
    return;
  }
  clearErrors();
  S.templates = tpl.body.templates;
  if (Number.isInteger(tpl.body.max_cells)) S.maxCells = tpl.body.max_cells;
  // a start an agent wrote says so: its conditions are an agent's until a person confirms a run
  sel.replaceChildren(...S.templates.map(t => h("option", { value: t.id, "data-author": t.author || null },
    `${t.name} (${PHYSICS_KO[t.physics] || t.physics}${isNum(t.cells) ? ` · ${t.cells.toLocaleString("ko-KR")} 셀` : ""}` +
    `${t.author === "agent" ? " · 에이전트 작성" : ""})`)));
  if (S.who.allowed === false) {
    errorAt(null, `이 로그인(${S.who.login || "없음"})은 편집기를 쓸 수 없습니다. 설정 [editor] allowed_logins를 확인하세요.`);
    sel.disabled = true;
    setState("error");
    return;
  }
  // #editor=<draft id> reopens that draft; #editor=<template id> starts from that template
  const m = /^#editor=(.+)$/.exec(location.hash);
  let want = null;
  try { want = m ? decodeURIComponent(m[1]) : null; } catch (e) { want = null; }
  let last = null;
  try { last = want ? null : localStorage.getItem(LAST_DRAFT); } catch (e) { last = null; }
  const reopen = want && DRAFT_ID.test(want) ? want : last && DRAFT_ID.test(last) ? last : null;
  if (reopen) {
    const res = await getJson("/api/editor/drafts/" + encodeURIComponent(reopen));
    if (res.ok && res.body && res.body.form) { useDraft(res.body); return; }
    if (res.offline) { failed(res, null); retryStart(begin); return; }  // not gone: unreachable
  }
  const start = S.templates.find(t => t.id === want) || S.templates.find(t => t.id === "cantilever") || S.templates[0];
  sel.value = start.id;
  await startFrom(start.id);
}
