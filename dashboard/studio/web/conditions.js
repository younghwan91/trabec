// The conditions of a part: the form on the right, the 3D view of what it says on the left.
//
// An edit goes into S.form at once and to the server REST_MS after the last one, as one revision; then the
// engine is asked whether it can run at the chosen cell size, and its answer is drawn. S.edits counts the
// edits, so an answer to an older one never takes the place of a newer one. Only when the form as it
// stands is saved and has passed can it be reviewed (confirm.js). A field the server or the engine
// refuses is found by placeOf(); a refusal without a field stands beside the button.

import { ask, PREVIEW_MS } from "./api.js";
import { assistantBar, isChanged } from "./assistant.js";
import * as bench from "./bench.js";
import { reviewAndRun } from "./confirm.js";
import { fill, h, reword } from "./dom.js";
import { AXES, axisOf, cools, DIRECTIONS, dropLoad, FACES, free, freeName, hasForces, hasHeat, isArea, materialNeeds, materialOf, MATERIALS, missing, percent, PHYSICS, placeOf, PLANES, sameConditions, share, swings, toSend, usesLoad, usesOf, vector } from "./fields.js";
import { bodyOf, enters, reach, skin } from "./picking.js";
import * as stage from "./stage.js";
import { listOf, nameOf, number, regionOf, say, t } from "./words.js";

const REST_MS = 600;
const FEW = 3, FEW_REGIONS = 6;  // more loads, supports or regions than this start folded
const NEW_FORCE = { magnitude_N: 100, azimuth_deg: 0, elevation_deg: -90 }, NEW_POWER_W = 10, NEW_SWING_DEG = 15, ROOM_K = 293.15;
const unsaved = new Map();  // draft -> { form, rev, unanswered } left behind before it was saved, for a way back
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const copy = v => JSON.parse(JSON.stringify(v));

// The cell size chosen for a draft. It is a setting of the run, not a condition, so no revision holds it.
const SIZES = "trabec-studio-cells", SIZES_KEPT = 50;
function sizes() { try { return JSON.parse(localStorage.getItem(SIZES)) || {}; } catch (e) { return {}; } }
export function keepSize(id, v) {
  const { [id]: _, ...rest } = sizes();
  try { localStorage.setItem(SIZES, JSON.stringify(Object.fromEntries([...Object.entries(rest), [id, v]].slice(-SIZES_KEPT)))); } catch (e) { /* for this page only */ }
}

// What a run computes on is chosen once for this browser; "cpu" where the chosen one is not found.
const DEVICE = "trabec-studio-device";
const deviceKept = () => { try { return localStorage.getItem(DEVICE) || "cpu"; } catch (e) { return "cpu"; } };
const keepDevice = v => { try { localStorage.setItem(DEVICE, v); } catch (e) { /* for this page only */ } };

export async function conditions(root, { id }, app) {
  const url = `/api/drafts/${encodeURIComponent(id)}`;
  fill(root, h("p", { class: "muted" }, () => t("page.loading")));
  const { signal } = app, got = await ask(url, undefined, { signal });
  if (signal.aborted) return null;
  if (got.status === 404) return app.nothing(root, "noDraft");
  if (!got.ok) return app.failed(root, got);
  const { form, start_form: start, locked, limits, design_list: canVoid, part, bounds_mm: bounds, own_h_mm: ownSize, start_h_mm: startSize, moments_Nmm: moments, title } = got.body;
  const name = () => nameOf(title);
  const sending = f => copy(toSend(f, start)), scaled = part === "mesh";
  const kept = sizes()[id];
  const S = { form, h: kept > 0 ? kept : startSize, rev: got.body.revisions.at(-1).rev, saved: sending(form), edits: 0, passed: null, saving: false, timer: null, phase: "checking", preview: null, drawn: false,
    device: "cpu", devices: null, factors: got.body.factors, unanswered: [], touched: new Set(), beforeAsk: null };  // unanswered: forms sent whose answer never came; one of them may have been saved;
  app.title(name);

  // ---- controls ----
  const places = new Map();  // place -> { box, input, err }
  let wrong = null;  // the place of the first message
  let ids = 0;
  // A labelled control at `place` with its unit, its help and room for what is wrong with it.
  function field(place, label, input, { unit = null, help = null, times = null, group = false } = {}) {
    const n = `f${++ids}`, notes = [];
    const lab = group ? h("span", { class: "lab", id: `${n}-l` }, () => t(label)) : h("label", { class: "lab", for: n }, () => t(label));
    if (group) input.setAttribute("aria-labelledby", `${n}-l`); else input.id = n;
    const unitText = unit && h("span", { class: "unit", id: `${n}-u` }, unit), helpText = help && h("p", { class: "help", id: `${n}-h` }, () => t(help));
    if (unitText) notes.push(unitText.id);
    if (helpText) notes.push(helpText.id);
    const timesText = times && h("p", { class: "help times", id: `${n}-t` }, times);
    if (timesText) notes.push(timesText.id);
    const err = h("p", { class: "ferr", id: `${n}-e`, role: "alert", hidden: true }), box = h("div", { class: "fld", "data-field": place }, lab, h("div", { class: "ctl" }, input, unitText), err, timesText, helpText);
    if (notes.length) input.setAttribute("aria-describedby", notes.join(" "));
    places.set(place, { box, input, err, notes });
    return box;
  }
  const change = f => e => { f(e.target); clear(e.target); edited(); };
  // `get` and `put` read and write the form; an empty or unreadable number is null there.
  // What the load cases make of a value: `field` as the server names it, `kind` a word "form.times.<kind>".
  function timesOf(field, kind, value = null, unit = "") {
    const factors = S.factors[field];
    if (!factors) return "";
    const sizes = value == null ? "" : listOf(factors.map(f => `${number(Number((f * value).toPrecision(6)))} ${unit}`));
    const each = sizes && kind === "couple" ? t("form.eachPart", { sizes }) : sizes;  // a moment acts on each of its parts
    return `${t(`form.times.${kind}`, { times: listOf(factors.map(f => t("form.factor", { n: number(f) }))) })}${each && `: ${each}`}.`;
  }
  const marks = field => (S.factors[field] || []).map(f => ` ×${number(f)}`).join(",");
  function numeric(get, put, { min = null, max = null } = {}) {
    const e = h("input", { type: "number", step: "any", min, max, autocomplete: "off", oninput: change(x => put(x.value === "" ? null : x.valueAsNumber)),
      onwheel: x => x.target.blur() });  // else the wheel that scrolls the page changes the number
    const v = get();
    e.value = v == null ? "" : String(v);
    return e;
  }
  function choice(options, value, put) {
    const e = h("select", { onchange: change(x => put(x.value)) }, options.map(([v, words]) => h("option", { value: v }, words)));
    e.value = value;
    return e;
  }
  const tick = (words, on, put) => h("label", { class: "tick" }, h("input", { type: "checkbox", ...(on ? { checked: true } : {}), onchange: change(x => put(x.checked)) }), h("span", {}, words));
  function regions() {
    const used = f => [...Object.values(f.loads), ...f.supports].map(x => x.region);
    // a whole side of an opened shape is a plate beside it: only a box has sides
    const names = [...Object.keys(S.form.areas), ...Object.keys(S.form.roles), ...used(start), ...used(S.form), ...(scaled ? [] : FACES)];
    return [...new Set(names)].filter(n => !isArea(n) || n in S.form.areas).map(n => [n, () => regionOf(n)]);
  }

  // ---- the form ----
  const body = h("div", { class: "groups" }), folds = new Map();
  const group = (place, title, ...inside) => {
    const err = h("p", { class: "ferr", role: "alert", hidden: true, tabindex: "-1" }), box = h("section", { class: "group", "data-field": place, "aria-label": () => t(title) }, h("h2", {}, () => t(title)), err, ...inside);
    places.set(place, { box, input: null, err, notes: [] });
    return box;
  };
  // One load, support or list of regions that folds; `sum` says what is in it while it is shut.
  function item(place, title, sum, open, ...inside) {
    const err = h("p", { class: "ferr", role: "alert", hidden: true, tabindex: "-1" });
    const box = h("details", { class: "item", "data-field": place, open: folds.get(place) ?? open, ontoggle: () => folds.set(place, box.open) },
      h("summary", {}, h("b", {}, title), h("span", { class: "sum" }, sum)), h("div", { class: "rows" }, err, ...inside));
    places.set(place, { box, input: null, err, notes: [] });
    return box;
  }
  const button = (words, act, cls = "", label = null) => h("button", { class: `btn ${cls}`, type: "button", "aria-label": label, onclick: act }, words);
  // A change that adds, removes or hides controls: the form is built again, the focus goes to `place`.
  function rebuild(act, place) {
    act();
    draw();
    const to = keyOf(places.get(place)?.box);
    if (to) choose(to, false);
    edited();
    (places.get(place)?.input || places.get(place)?.box.querySelector("select, input, button:not(.off)"))?.focus();
  }

  function direction(n, load) {
    const at = `loads.${n}`, { force } = load, axis = axisOf(force.azimuth_deg, force.elevation_deg);
    const turn = field(`${at}.az`, "form.az", numeric(() => force.azimuth_deg, v => { force.azimuth_deg = v; }, { min: -360, max: 360 }), { unit: "°", help: "form.azHelp" });
    const rise = field(`${at}.el`, "form.el", numeric(() => force.elevation_deg, v => { force.elevation_deg = v; }, { min: -90, max: 90 }), { unit: "°", help: "form.elHelp" });
    const angles = h("div", { class: "rows", hidden: !!axis }, turn, rise);
    const pick = choice([...Object.keys(DIRECTIONS).map(d => [d, () => t(`dir.${d}`)]), ["other", () => t("form.otherDirection")]], axis || "other", v => {
      angles.hidden = v !== "other";
      if (v === "other") return;
      [force.azimuth_deg, force.elevation_deg] = DIRECTIONS[v];
      turn.querySelector("input").value = force.azimuth_deg;
      rise.querySelector("input").value = force.elevation_deg;
    });
    return [field(`${at}.dir`, "form.direction", pick), angles];
  }
  const loadName = n => t("form.load", { name: n.replace(/^load(?=\d+$)/, "") });  // the ones made here are numbered
  function loadSum(n, l) {
    if (!l.force) return `${l.power_W ?? "?"} W${marks(`loads.${n}`)}`;
    const axis = axisOf(l.force.azimuth_deg, l.force.elevation_deg);
    return `${l.force.magnitude_N ?? "?"} N${marks(`loads.${n}`)}, ${(axis ? t(`dir.${axis}`) : t("form.otherDirection")).toLowerCase()}`;
  }
  const removal = (label, act, place) => h("div", { class: "end" }, button(() => t("form.remove"), () => rebuild(act, place), "small", () => t("form.removeNamed", { name: label() })));

  function loadItem(n, l, open, last) {
    const at = `loads.${n}`, title = () => loadName(n);
    const rows = [place3d(`${at}.region`, l)];
    if (l.force) {
      rows.push(field(`${at}.size`, "form.size", numeric(() => l.force.magnitude_N, v => { l.force.magnitude_N = v; }, { min: 0 }), { unit: "N", times: () => timesOf(at, "force", l.force.magnitude_N, "N") }), ...direction(n, l),
        field(`${at}.plane`, "form.plane", choice([["", () => t("form.planeNone")], ...PLANES.map(p => [p, () => t("form.planeIn", { plane: p.split("").join("-") })])], l.plane || "", v => {
          const had = swings(S.form);
          l.plane = v || null;
          if (v) S.form.sigma_deg ??= start.sigma_deg ?? NEW_SWING_DEG;
          if (had !== swings(S.form)) rebuild(() => {}, `${at}.plane`);
        }), { help: "form.planeHelp" }));
    } else rows.push(field(`${at}.power`, "form.power", numeric(() => l.power_W, v => { l.power_W = v; }, { min: 0 }), { unit: "W", times: () => timesOf(at, "heat", l.power_W, "W") }));
    if (!last) rows.push(removal(title, () => { dropLoad(S.form, n); leave(l.region); }, "loads"));
    return item(at, title, () => loadSum(n, l), open, ...rows);
  }
  // A new load, or a support, at the region that `where()` names (inside the change, since it may add an area).
  function newLoad(load, where) {
    const { form } = S, n = freeName(form, start, locked);
    rebuild(() => {
      form.loads[n] = { region: where(), force: null, power_W: null, plane: null, ...load };
      if (isArea(form.loads[n].region)) form.roles[form.loads[n].region] = "keep_solid";
      form.cases[free("case", Object.keys({ ...start.cases, ...form.cases }))] = { mean: { [n]: 1 }, weight: 1 };
      folds.set(`loads.${n}`, true);
    }, `loads.${n}.region`);
  }
  function newSupport(where) {
    const { form } = S, i = form.supports.length, cooled = !hasForces(form.physics);
    rebuild(() => {
      const region = where();
      if (isArea(region)) form.roles[region] = "keep_solid";
      folds.set(`supports[${i}]`, true);
      form.supports.push({ region, fix: cooled ? [] : [...AXES], cooled });
      if (cooled) form.temperature_K ??= start.temperature_K ?? ROOM_K;
    }, `supports[${i}].region`);
  }
  function loads() {
    const { form } = S, all = Object.entries(form.loads), used = all.filter(([, l]) => usesLoad(form.physics, l)), idle = all.filter(([, l]) => !usesLoad(form.physics, l)).map(([n]) => n);
    const only = used.length + locked.filter(x => x.field.startsWith("loads.")).length === 1;
    return group("loads", "form.loads", h("p", { class: "help" }, () => t("form.cases")), ...used.map(([n, l]) => loadItem(n, l, used.length <= FEW, only)),
      idle.length ? h("p", { class: "help" }, () => t("form.leftOut", { names: idle.join(", ") })) : null,
      swings(form) ? field("sigma", "form.sigma", numeric(() => form.sigma_deg, v => { form.sigma_deg = v; }, { min: 0, max: 60 }), { unit: "°", help: "form.sigmaHelp" }) : null,
      form.physics === "thermoelastic" && start.delta_T_K != null ? field("delta", "form.delta", numeric(() => form.delta_T_K, v => { form.delta_T_K = v; }), { unit: "K", help: "form.deltaHelp", times: () => timesOf("delta_T_K", "delta", form.delta_T_K, "K") }) : null,
      h("div", { class: "adds" }, hasForces(form.physics) ? button(() => t("form.addForce"), () => newLoad({ force: { ...NEW_FORCE } }, () => somewhere("+z")), "small") : null,
        hasHeat(form.physics) ? button(() => t("form.addHeat"), () => newLoad({ power_W: NEW_POWER_W }, () => somewhere("+z")), "small") : null));
  }

  const lockedSupport = i => locked.some(x => x.field === `supports[${i}]`);
  function supportItem(s, i, open, stays) {
    const at = `supports[${i}]`, title = () => t("form.support", { n: i + 1 }), { form } = S;
    const rows = [place3d(`${at}.region`, s)];
    if (hasForces(form.physics)) rows.push(field(`${at}.fix`, "form.fix", h("div", { class: "ticks", role: "group" },
      AXES.map(a => tick(a, s.fix.includes(a), on => { s.fix = AXES.filter(x => x === a ? on : s.fix.includes(x)); }))), { group: true }));
    if (hasHeat(form.physics)) rows.push(field(`${at}.cooled`, "form.cooledLabel", h("div", { class: "ticks", role: "group" }, tick(() => t("form.cooled"), s.cooled, on => {
      s.cooled = on;
      if (on) form.temperature_K ??= start.temperature_K ?? ROOM_K;
      rebuild(() => {}, `${at}.cooled`);
    })), { group: true }));
    if (!stays) rows.push(removal(title, () => { form.supports.splice(i, 1); leave(s.region); }, "supports"));
    const sum = () => [regionOf(s.region), hasForces(form.physics) && s.fix.length ? `${t("sum.fixed")} ${s.fix.join(" ")}` : null, hasHeat(form.physics) && s.cooled ? t("sum.cooled") : null].filter(Boolean).join(", ");
    return item(at, title, sum, open, ...rows);
  }
  function supports() {
    const { form } = S, stays = form.supports.length === 1 || locked.some(x => x.field.startsWith("supports["));  // removing one would move a locked one's place
    return group("supports", "form.supports", ...form.supports.map((s, i) => lockedSupport(i) ? null : supportItem(s, i, form.supports.length <= FEW, stays)),
      cools(form) ? field("temperature", "form.temperature", numeric(() => form.temperature_K, v => { form.temperature_K = v; }, { min: 0 }), { unit: "K", help: "form.temperatureHelp" }) : null,
      h("div", { class: "adds" }, button(() => t("form.addSupport"), () => newSupport(() => somewhere("-z")), "small")));
  }
  const KINDS = ["design", "keep_solid", "keep_out", ...(canVoid ? ["void"] : [])];
  const roleOf = n => choice(KINDS.map(k => [k, () => t(`role.${k}`)]), S.form.roles[n], v => { S.form.roles[n] = v; });

  // ---- places of the reader's own ----
  // Where a load or a support sits: a region by its name, or an area marked on the picture.
  function place3d(at, holder) {
    const row = field(at, "form.region", choice(regions(), holder.region, v => { rebuild(() => settle(holder, v), at); }));
    row.append(h("div", { class: "help onpart" }, button(() => t("place.pick"), () => pick(area => {
      const mine = holder.region in S.form.areas && usesOf(S.form, holder.region) === 1;
      if (mine) moveArea(holder.region, area); else settle(holder, addArea(area));
    }, at), "small pick")));
    return row;
  }
  function addArea(area) {
    const named = Object.keys({ ...start.areas, ...S.form.areas, ...start.roles, ...S.form.roles }), n = free("area", named.map(x => x.replace(/_box$/, "")));
    S.form.areas[n] = area;
    S.form.roles[n] = "design";
    folds.set(`areas.${n}`, true);
    return n;
  }
  const moveArea = (n, area) => { S.form.areas[n] = area; };
  // The part's own corners, which its cells only come near.
  const corners = () => scaled ? bounds.map(c => c.map(v => v * S.form.scale / start.scale)) : [bounds[0], S.form.size_mm?.map((v, k) => bounds[0][k] + v) ?? bounds[1]];
  // A load or a support takes the place `to`. What it leaves is free to shape again, if it was made for that.
  function settle(holder, to) {
    const from = holder.region, { roles } = S.form;
    holder.region = to;
    if (isArea(to)) roles[to] = "keep_solid";
    leave(from);
  }
  function leave(region) {
    if (!usesOf(S.form, region) && region in S.form.roles && (isArea(region) || FACES.includes(region))) S.form.roles[region] = "design";
  }
  // A whole side to start a new load or support on: of a box the side itself, of any other shape its cells there.
  function somewhere(side) {
    if (!scaled) return `face_${side}`;
    const [lo, hi] = copy(corners()), deep = Math.max(1.5 * S.h, Math.min((hi[2] - lo[2]) / 4, 2 * S.h));
    if (side === "+z") lo[2] = hi[2] - deep; else hi[2] = lo[2] + deep;
    const n = addArea({ face: null, min_mm: lo, max_mm: hi });
    S.form.roles[n] = "keep_solid";
    return n;
  }
  // The reader marks an area on the picture; `use(area)` puts it into the form.
  let picking = null;  // the area being marked
  async function pick(use, at, { tool = null, whole = false, through = false, how = "place.how" } = {}) {
    stopPicking();
    const mine = picking = new AbortController(), view = await stage.viewer();
    if (!view || nowhere() || picking !== mine || signal.aborted) { if (picking === mine) stopPicking(); return; }
    hint.hidden = false;
    fill(hint.firstChild, () => t(how));
    picked(tool);
    place.scrollIntoView({ block: "nearest" });
    stage.pickArea(view, S.body, { box: part === "box", whole, through, signal: mine.signal, done: area => {
      stopPicking();
      if (at) rebuild(() => use(area), at); else use(area);
    } });
  }
  function stopPicking() { picking?.abort(); picking = null; hint.hidden = true; picked(null); }
  // Nothing to mark an area on: no picture, or one of another size than the form says by now.
  const sized = () => JSON.stringify([S.form.size_mm, S.form.scale]);
  const nowhere = () => S.body?.sized !== sized() || S.canDraw === false;
  const offer = () => { for (const b of body.querySelectorAll(".pick")) b.disabled = nowhere(); picked(toolNow); };

  function areaItem(n, a, open) {
    const at = `areas.${n}`, title = () => regionOf(n), across = a.face ? AXES.indexOf(a.face[1]) : -1;
    const spans = AXES.map((x, k) => k === across ? null : field(`${at}.${x}`, `place.${x}`, h("div", { class: "span", role: "group" },
      ...[["min_mm", "place.from"], ["max_mm", "place.to"]].map(([end, words]) => {
        const e = numeric(() => a[end][k], v => { a[end][k] = v; });
        e.setAttribute("aria-label", t(words));
        return e;
      })), { unit: "mm", group: true }));
    const used = usesOf(S.form, n);
    const row = field(`roles.${n}`, "place.role", roleOf(n));
    if (used) { row.querySelector("select").disabled = true; row.append(h("p", { class: "help" }, () => t("form.madeSolid"))); }
    const again = button(() => t("place.again"), () => pick(area => { moveArea(n, area); }, at), "small pick");
    const sum = () => a.face ? t("place.onSide", { face: a.face.replace("-", "\u2212") }) : t("place.inside");
    return item(at, title, sum, open, ...spans, row, h("div", { class: "end" }, again, used ? null : button(() => t("form.remove"), () => rebuild(() => { delete S.form.areas[n]; delete S.form.roles[n]; }, "areas"), "small", () => t("form.removeNamed", { name: title() }))));
  }
  function areas() {
    const all = Object.entries(S.form.areas);
    return group("areas", "place.title", h("p", { class: "help" }, () => t("place.help")), ...all.map(([n, a]) => areaItem(n, a, all.length <= FEW)),
      h("div", { class: "adds" }, button(() => t("place.pickNew"), () => pick(area => { addArea(area); }, "areas"), "small pick"),
        button(() => t("place.typeNew"), () => rebuild(() => {
          addArea(middle());
        }, "areas"), "small")));
  }

  // ---- the size of the part ----
  function size() {
    const { size_mm: mm } = S.form;
    if (mm) return group("size", "size.title", ...AXES.map((x, k) => field(`size.${k}`, `size.${x}`, numeric(() => mm[k], v => { mm[k] = v; }, { min: 0 }), { unit: "mm" })));
    if (!scaled) return null;
    const now = () => S.form.scale > 0 ? t("size.now", { size: corners()[1].map(v => number(Number(v.toPrecision(4)))).join(" × ") }) : "";
    return group("size", "size.title", field("scale", "size.scale", numeric(() => S.form.scale, v => { S.form.scale = v; if (v > 0) grow(v); }, { min: 0 }), { help: "size.scaleHelp", times: now }));
  }

  // The places and the cells grow with an opened shape, so its conditions stay where they were on it.
  let grown = S.form.scale;
  function grow(scale) {
    const by = scale / grown, all = scale / start.scale;
    grown = scale;
    if (by === 1) return;
    for (const [n, a] of Object.entries(S.form.areas)) for (const end of ["min_mm", "max_mm"]) {
      a[end] = a[end].map(v => v == null ? v : Number((v * by).toPrecision(12)));
      AXES.forEach((x, k) => { const e = places.get(`areas.${n}.${x}`)?.input.children[end === "min_mm" ? 0 : 1]; if (e) e.value = a[end][k] ?? ""; });
    }
    S.h = Number((ownSize * (all < 1 ? all : Math.round(all))).toPrecision(12));  // a size a run may have
    places.get("h").input.value = String(S.h);
  }

  // ---- load cases ----
  function caseItem(n, c, open) {
    const at = `cases.${n}`, { form } = S, title = () => t("case.name", { name: n.replace(/^case(?=\d+$)/, "") });
    const acting = [...Object.keys(form.loads).filter(x => usesLoad(form.physics, form.loads[x])), ...Object.keys(c.mean).filter(x => !(x in form.loads))];
    const rows = [...new Set(acting)].map(x => {
      const row = field(`${at}.of.${x}`, "form.region", numeric(() => c.mean[x] ?? 0, v => { c.mean[x] = v ?? 0; }), { unit: "×" });
      fill(row.querySelector("label"), () => loadName(x));
      return row;
    });
    const sum = () => listOf(Object.entries(c.mean).filter(([, x]) => x).map(([x, f]) => f === 1 ? x : `${x} ×${number(f)}`));
    return item(at, title, sum, open, ...rows, field(`${at}.weight`, "case.weight", numeric(() => c.weight, v => { c.weight = v; }, { min: 0 }), { help: "case.weightHelp" }),
      removal(title, () => { delete form.cases[n]; }, "cases"));
  }
  function loadCases() {
    const { form } = S, all = Object.entries(form.cases);
    return group("cases", "case.title", h("p", { class: "help" }, () => t("case.help")), swings(form) ? h("p", { class: "help" }, () => t("case.swings")) : null,
      ...all.map(([n, c]) => caseItem(n, c, false)),
      h("div", { class: "adds" }, button(() => t("case.add"), () => {
        const n = free("case", Object.keys({ ...start.cases, ...form.cases }));
        folds.set(`cases.${n}`, true);
        rebuild(() => { form.cases[n] = { mean: Object.fromEntries(Object.entries(form.loads).filter(([, l]) => usesLoad(form.physics, l)).map(([x]) => [x, 1])), weight: 1 }; }, `cases.${n}`);
      }, "small")));
  }

  // ---- what it is made of ----
  const UNITS = { E0: "MPa", nu: null, k0: "W/(mm·K)", alpha: "1/K", density_g_cm3: "g/cm³" };
  function stuff() {
    const { form } = S, known = materialOf(form);
    const which = choice([...Object.keys(MATERIALS), "other"].map(m => [m, () => t(`stuff.${m}`)]), known ?? "other", m => rebuild(() => { if (m !== "other") form.material = { ...MATERIALS[m] }; }, "material.which"));
    return item("material", () => t("stuff.title"), () => t(`stuff.${materialOf(S.form) ?? "other"}`), false, field("material.which", "stuff.which", which, { help: "stuff.help" }),
      ...materialNeeds(form).map(k => field(`material.${k}`, `stuff.${k}`, numeric(() => form.material[k], v => { form.material[k] = v; }), { unit: UNITS[k] })));
  }
  function roles() {
    const names = Object.keys(S.form.roles).filter(n => !(n in S.form.areas));
    const rows = names.map(n => {
      const row = field(`roles.${n}`, "form.region", roleOf(n));
      fill(row.querySelector("label"), () => regionOf(n));
      row.append(h("p", { class: "help solid", hidden: true }, () => t("form.madeSolid")));
      return row;
    });
    if (!names.length) return null;
    return item("roles", () => t("form.roles"), () => number(names.length), names.length <= FEW_REGIONS, h("p", { class: "help" }, () => t("form.rolesHelp")), ...rows);
  }
  // CPU or one of the GPUs; without one it says why, and how to use a GPU that PyTorch cannot see yet.
  function device() {
    const { gpus = [], install = null } = S.devices ?? {};
    const e = h("select", { onchange: x => { S.device = x.target.value; keepDevice(S.device); outline(); } },
      [["cpu", () => t("device.cpu")], ...gpus.map(g => [g.id, g.name])].map(([v, words]) => h("option", { value: v }, words)));
    e.value = S.device;
    e.disabled = !gpus.length;
    const box = field("device", "device.label", e, { help: !S.devices ? "device.looking" : gpus.length ? "device.help" : install ? "device.install" : "device.none" });
    if (install) box.append(h("pre", { class: "cmd", tabindex: "0" }, install.join("\n")));
    return box;
  }
  function material() {
    const c = S.form.constraint, whole = "mass_g" in c;
    const amount = whole ? field("amount", "form.mass", numeric(() => c.mass_g, v => { c.mass_g = v; }, { min: 0 }), { unit: "g", help: "form.massHelp" })
      : field("amount", "form.share", numeric(() => percent(c.volume_fraction), v => { c.volume_fraction = share(v); }, { min: 5, max: 60 }), { unit: "%", help: "form.shareHelp" });
    const size = numeric(() => S.h, v => { S.h = v; }, { min: 0 });
    size.setAttribute("list", "sizes");
    const all = [...new Set([ownSize, ...limits.h_mm])].sort((a, b) => a - b);
    return group("amounts", "form.material", amount, field("h", "form.h", size, { unit: "mm", help: "form.hHelp" }), device(), h("datalist", { id: "sizes" }, all.map(v => h("option", { value: v }))));
  }
  function draw() {
    stopPicking();
    places.clear();
    wrong = null;
    const physics = choice(PHYSICS.map(p => [p, () => t(`physics.${p}`)]), S.form.physics, v => rebuild(() => { S.form.physics = v; }, "physics"));
    physics.disabled = !!locked.length;
    fill(body, field("physics", "form.physics", physics, { help: locked.length ? "form.physicsLocked" : null }), size(), loads(), supports(), areas(), loadCases(), roles(), stuff(), material(),
      locked.length ? h("section", { class: "group", id: "locked" }, h("h2", {}, () => t("form.locked")), h("p", { class: "help" }, () => t("form.lockedHelp")),
        h("ul", {}, locked.map(x => h("li", {}, () => [say(x), timesOf(x.field, "couple", moments[x.field], "N·mm")].filter(Boolean).join(". "))))) : null);
    offer();
    choose(S.at, false);
  }
  const reset = button(() => t("form.reset"), () => { S.touched = new Set(); S.beforeAsk = null; assistant?.clear(); rebuild(() => { S.form = copy(start); S.h = startSize; grown = start.scale; folds.clear(); }, "physics"); }, "small");
  reset.id = "reset";

  // ---- the frame: tools, the tree, the card of the chosen item, tags on the part ----
  // Every field is in the page; the card shows those of `S.at`, the place of a group or of an item in it.
  const GROUPS = ["physics", "size", "loads", "supports", "areas", "cases", "roles", "material", "amounts", "locked"];
  const heads = () => [...body.children].filter(e => !e.classList.contains("adds"));
  const boxOf = key => key === "locked" ? body.querySelector("#locked") : places.get(key)?.box;
  // The key that shows `box`: its item's when that has a node of its own, else its group's.
  function keyOf(box) {
    if (!box) return null;
    if (box.id === "locked") return "locked";
    const own = box.closest(".item[data-field]"), place = own?.dataset.field;
    if (own && !place.startsWith("cases.")) return place;
    return GROUPS.find(k => boxOf(k)?.contains(box)) ?? null;
  }
  function choose(key, focus = true) {
    if (key && !boxOf(key)) key = null;
    S.at = key;
    const target = key && boxOf(key), item = target?.matches(".group > .item");
    for (const g of heads()) {
      g.classList.toggle("off", !target || !g.contains(target));
      if (!g.contains(target) || !g.matches(".group")) continue;
      for (const e of g.children) {
        const kid = e.matches(".item"), cases = key === "cases";
        // an item shows itself and what it shares with the others (the swing, the temperature); its group the rest
        e.classList.toggle("off", item ? kid ? e !== target : !e.matches(".fld") : kid && !cases);
      }
    }
    if (target?.matches("details")) target.open = true;
    card.hidden = !target;
    outline();
    if (focus && target) (target.querySelector("select:not(:disabled), input:not(:disabled)") ?? card.querySelector("button"))?.focus({ preventScroll: true });
    if (S.drawn) stage.viewer().then(v => { if (!signal.aborted) v?.resize(); });
  }
  const close = h("button", { type: "button", class: "shut", "aria-label": () => t("page.close"), onclick: () => { const k = S.at; choose(null, false); nodes.box.querySelector(`[data-key="${CSS.escape(k)}"]`)?.focus(); } }, "×");
  const nodes = bench.tree(key => choose(key)), labels = bench.tags((key, focus) => choose(key, focus));
  const TONE = { keep_solid: "solid", keep_out: "empty", design: "free", void: "free" };
  function outline() {
    const { form } = S, bad = key => { const b = boxOf(key); return !!b && (b.hasAttribute("data-bad") || !!b.querySelector("[data-bad]")); };
    const node = (key, name, value = null, more = {}) => ({ key, name, value, bad: bad(key), touched: isChanged(S.touched, key), ...more });
    const used = Object.entries(form.loads).filter(([, l]) => usesLoad(form.physics, l)), own = Object.keys(form.areas);
    const out = [
      form.size_mm || scaled ? node("size", () => t("size.title"), () => form.size_mm ? form.size_mm.map(v => v ?? "?").join("×") : `×${form.scale ?? "?"}`) : null,
      node("physics", () => t("tree.physics"), () => t(`physics.${form.physics}`)),
      node("material", () => t("stuff.title"), () => t(`stuff.${materialOf(form) ?? "other"}`)),
      node("supports", () => t("form.supports"), () => number(form.supports.length)),
      ...form.supports.map((s, i) => lockedSupport(i) ? null : node(`supports[${i}]`, () => t("form.support", { n: i + 1 }), () => regionOf(s.region), { under: true, tone: s.cooled && !s.fix.length ? "cold" : "held" })),
      node("loads", () => t("form.loads"), () => number(used.length)),
      ...used.map(([n, l]) => node(`loads.${n}`, () => loadName(n), () => l.force ? `${l.force.magnitude_N ?? "?"} N` : `${l.power_W ?? "?"} W`, { under: true, tone: l.force ? "force" : "heat" })),
      node("cases", () => t("case.title"), () => number(Object.keys(form.cases).length)),
      node("areas", () => t("tree.areas"), () => own.length ? number(own.length) : ""),
      ...own.map(n => node(`areas.${n}`, () => regionOf(n), () => t(usesOf(form, n) ? "tree.used" : `tree.${form.roles[n]}`), { under: true, tone: TONE[form.roles[n]] })),
      boxOf("roles") ? node("roles", () => t("form.roles"), () => number(Object.keys(form.roles).length - own.length)) : null,
      node("amounts", () => t("form.material"), () => "mass_g" in form.constraint ? `${form.constraint.mass_g ?? "?"} g` : `${percent(form.constraint.volume_fraction) ?? "?"}%`),
      boxOf("locked") ? node("locked", () => t("form.locked"), () => number(locked.length)) : null,
    ].filter(Boolean);
    // a group whose item is wrong says so itself, so that the mark is seen at a glance
    nodes.draw(out, S.at);
    drawTags(used);
  }
  // The box of a region in mm, as far as the page knows it: areas of its own and whole sides.
  function boxAt(region) {
    const a = S.form.areas[region], [lo, hi] = corners(), side = a ? a.face : region.startsWith("face_") ? region.slice(5) : null;
    if (!a && !side) return null;
    const from = [...(a ? a.min_mm : lo)], to = [...(a ? a.max_mm : hi)];
    if (![...from, ...to].every(Number.isFinite)) return null;
    if (side) { const k = AXES.indexOf(side[1]); if (side[0] === "+") from[k] = to[k]; else to[k] = from[k]; }
    return { from, to, centre: from.map((v, k) => (v + to[k]) / 2) };
  }
  let view3d = null;
  function drawTags(used) {
    const forces = used.filter(([, l]) => l.force), known = forces.every(([, l]) => boxAt(l.region)) && !locked.length;
    stage.box.toggleAttribute("data-tagged", known);  // the page's tags stand for the view's own numbers
    labels.draw([
      ...S.form.supports.map((s, i) => lockedSupport(i) || !boxAt(s.region) ? null : { key: `supports[${i}]`, tone: "held", touched: isChanged(S.touched, `supports[${i}]`), name: () => t("form.support", { n: i + 1 }), at: () => boxAt(s.region)?.centre }),
      ...(known ? forces : []).map(([n, l]) => ({ key: `loads.${n}`, tone: "force", touched: isChanged(S.touched, `loads.${n}`), name: () => loadName(n), value: l.force.magnitude_N, unit: "N", at: () => { const b = boxAt(l.region); return b && view3d?.tail(b.centre, vector(l.force).slice(0, 3)); },
        put: v => { l.force.magnitude_N = v; const e = places.get(`loads.${n}.size`); if (e) { e.input.value = v ?? ""; clear(e.input); } edited(); } })),
    ].filter(Boolean), S.at);
    if (view3d) labels.place(p => S.drawn ? view3d.spot(p) : null);
  }
  // A press on the picture chooses what stands there.
  function pressedAt(from, dir) {
    if (!S.body) return;
    const near = reach(S.body, from, dir);
    const on = (key, region) => { const b = boxAt(region), d = b && enters(b.from.map(v => v - S.body.h), b.to.map(v => v + S.body.h), from, dir); return d == null || d > near + 0.1 * S.body.h ? null : { key, size: Math.hypot(...b.to.map((v, k) => v - b.from[k])) }; };
    const found = [...S.form.supports.map((s, i) => lockedSupport(i) ? null : on(`supports[${i}]`, s.region)), ...Object.entries(S.form.loads).map(([n, l]) => usesLoad(S.form.physics, l) ? on(`loads.${n}`, l.region) : null),
      ...Object.keys(S.form.areas).map(n => usesOf(S.form, n) ? null : on(`areas.${n}`, n))].filter(Boolean).sort((a, b) => a.size - b.size);  // the smallest that was met
    choose(found[0]?.key ?? null, false);
  }

  // The tools. One that places something asks for a press on the part; without a picture it takes a whole side.
  const PLACED = {
    support: { how: "how.support", whole: true, use: a => newSupport(() => a?.side ? `face_${a.side}` : a ? addArea(a) : somewhere("-z")) },
    force: { how: "how.force", use: a => newLoad({ force: { ...NEW_FORCE } }, () => a ? addArea(a) : somewhere("+z")) },
    heat: { how: "how.heat", use: a => newLoad({ power_W: NEW_POWER_W }, () => a ? addArea(a) : somewhere("+z")) },
    solid: { how: "how.solid", through: true, use: a => mark(a, "keep_solid") }, empty: { how: "how.empty", through: true, use: a => mark(a, "keep_out") },
  };
  function mark(area, role) {
    let n;
    rebuild(() => { n = addArea(area ? { ...area, face: null } : middle());  // through the part from a side, not its outermost cells
      S.form.roles[n] = role; }, "areas");
    choose(`areas.${n}`);
  }
  const middle = () => { const [lo, hi] = corners(), third = (x, k) => Number((lo[k] + x * (hi[k] - lo[k]) / 3).toFixed(3)); return { face: null, min_mm: AXES.map((_, k) => third(1, k)), max_mm: AXES.map((_, k) => third(2, k)) }; };
  function use(name) {
    const again = tools.box.querySelector('[aria-pressed="true"]')?.dataset.tool === name;
    stopPicking();
    if (again) return;
    if (!PLACED[name]) return choose(name === "size" && !boxOf("size") ? "physics" : name);
    const { use: place, how, whole = false, through = false } = PLACED[name];
    if (nowhere()) return place(null);
    pick(place, null, { tool: name, whole, through, how });
  }
  const useless = () => [S.form.size_mm || scaled ? null : "size", hasForces(S.form.physics) ? null : "force", hasHeat(S.form.physics) ? null : "heat"].filter(Boolean);
  let toolNow = null;
  // What places something waits for the picture, except in a browser that never draws one.
  function picked(tool) {
    toolNow = tool;
    tools?.set(tool, [...useless(), ...(nowhere() && S.canDraw !== false ? Object.keys(PLACED) : [])]);
  }

  // ---- what is wrong, at its field ----
  function clear(input) {  // the message of one control, or of all
    for (const p of places.values()) {
      if (p.err.hidden || (input && !p.box.contains(input))) continue;
      p.err.hidden = true;
      fill(p.err);
      delete p.box.dataset.bad;
      if (!p.input) continue;
      p.input.removeAttribute("aria-invalid");
      if (p.notes.length) p.input.setAttribute("aria-describedby", p.notes.join(" ")); else p.input.removeAttribute("aria-describedby");
    }
    if (!input) { wrong = null; fill(general); general.hidden = true; }
  }
  // `lines`: functions and elements. A field that is folded away or not on the form gives way to what holds it.
  function complain(place, ...lines) {
    let at = place && places.get(place);
    if (at && at.box.closest("[hidden]")) at = places.get(place.replace(/\.\w+$/, ".dir"));
    while (!at && place && /[.[]/.test(place)) { place = place.replace(/(?:\.[^.]*|\[\d+\])$/, ""); at = places.get(place); }
    const parts = lines.filter(Boolean).map(l => typeof l === "function" ? h("span", {}, l) : l);
    if (!at) { general.hidden = false; fill(general, ...parts); return; }
    for (let d = at.box.closest("details"); d; d = d.parentElement.closest("details")) d.open = true;
    at.err.hidden = false;
    fill(at.err, ...parts);
    at.box.dataset.bad = "";
    if (at.input) { if (!at.input.matches("[role=group]")) at.input.setAttribute("aria-invalid", "true"); at.input.setAttribute("aria-describedby", [at.err.id, ...at.notes].join(" ")); }
    wrong ??= at;
  }
  // A refusal of the server's, or of the engine's with its own English words under it.
  function refuse(error) {
    clear();
    const { fits_mm: fits, cells, limit } = error, size = S.h;
    complain(placeOf(error.field, S.form), fits ? () => t("form.tooMany", { cells: number(cells), limit: number(limit), h: number(size), fits: number(fits) }) : () => say(error), error.detail ? h("span", { class: "detail", lang: "en" }, error.detail) : null,
      fits ? button(() => t("form.useSize", { h: number(fits) }), () => {
        S.h = fits;
        const { input } = places.get("h");
        input.value = String(fits);
        clear(input);
        input.focus();
        edited(0);
      }, "small use") : null);
  }

  // ---- the foot: how it stands, and the button ----
  const status = h("p", { class: "status", role: "status" }), general = h("div", { class: "ferr", role: "alert", hidden: true }), acts = h("div", { class: "adds" });
  let devices = null;  // the question what a run can compute on, while it is asked
  const review = button(() => t("form.review"), async () => { await devices; if (signal.aborted || S.phase !== "ready") return; reviewAndRun({ draft: id, name, rev: S.rev, h_mm: S.h, max_iter: limits.max_iter, device: S.device, preview: S.preview }, app); }, "primary large");
  review.id = "review";
  // phase -> [data-state of the screen, its words, what the strip over the picture says]
  const PHASES = {
    saving: ["busy", "save.saving", "stage.drawing"], checking: ["busy", "save.checking", "stage.drawing"], ready: ["ready", "save.ready", null],
    missing: ["refused", "save.missing", "stage.old"], refused: ["refused", "save.refused", "stage.old"], cannotRun: ["refused", "save.cannotRun", "stage.old"],
    failed: ["error", "save.failed", "stage.old"], unchecked: ["error", "save.unchecked", "stage.old"], moved: ["error", "save.moved", "stage.old"], gone: ["error", "page.noDraft", "stage.old"],
  };
  function phase(to) {
    S.phase = to;
    if (signal.aborted) return;
    const [state, words, over] = PHASES[to];
    screen.dataset.state = state;
    screen.dataset.rev = S.rev;
    outline();
    review.disabled = to !== "ready";
    const text = () => t(words, { cells: S.preview ? number(S.preview.grid.cells) : "" });
    if (status.textContent !== text()) fill(status, text);
    strip.hidden = !over || S.canDraw === false;
    place.toggleAttribute("data-old", state !== "busy" && !!over && S.drawn);
    if (over) fill(strip, () => t(S.drawn || over === "stage.drawing" ? over : "stage.none"));
    fill(acts, state === "refused" && wrong ? button(() => t("save.show"), goToWrong, "small") : null,
      to === "failed" || to === "unchecked" ? button(() => t("page.again"), () => edited(0), "small") : null,
      to === "gone" ? h("a", { class: "btn small", href: "#/" }, () => t("page.back")) : null,
      ...(to === "moved" ? [button(() => t("save.theirs"), theirs, "small"), button(() => t("save.mine"), mine, "small")] : []));
  }
  function goToWrong() {
    choose(keyOf(wrong.box), false);
    const to = wrong.input && !wrong.input.matches("[role=group]") ? wrong.input : wrong.input?.querySelector("input") || wrong.err;
    to.focus();
    wrong.box.scrollIntoView({ block: "center" });
  }

  // ---- saving and checking ----
  const missingDraft = () => { clear(); complain(null, () => t("page.noDraftWhy")); phase("gone"); };  // no other try can help
  const dirty = () => !same(sending(S.form), S.saved);
  function edited(wait = REST_MS) {
    stopPicking();
    offer();
    S.edits++;
    S.passed = null;
    if (signal.aborted) return;
    for (const e of body.querySelectorAll("summary, .times")) reword(e);
    phase(dirty() ? "saving" : "checking");
    clearTimeout(S.timer);
    S.timer = setTimeout(save, wait);
  }
  async function save() {
    clearTimeout(S.timer);
    S.timer = null;
    if (S.saving) return;  // what comes back looks again
    const at = S.edits, holes = missing(S.form, S.h, scaled, start);
    if (holes.length) {
      if (signal.aborted) return;
      clear();
      for (const x of holes) complain(x.key, () => t(x.word, x.values));
      return phase("missing");
    }
    if (dirty()) {
      const sent = sending(S.form);
      S.saving = true;
      phase("saving");
      const got = await ask(`${url}/revisions`, { base_rev: S.rev, form: sent });
      const moved = !got.ok && got.status === 409 ? await ask(url) : null;
      S.saving = false;
      if (!got.ok && !(got.status >= 400 && got.status < 500)) S.unanswered.push(sent);
      // what stands there now may be this page's own, this change or an earlier one whose answer was lost
      const own = moved?.ok ? [sent, ...S.unanswered].find(f => sameConditions(moved.body.form, f)) : null;
      if (got.ok) [S.rev, S.saved, S.unanswered] = [got.body.rev, sent, []];
      else if (own) [S.rev, S.saved, S.unanswered] = [moved.body.revisions.at(-1).rev, own, []];
      else if (at === S.edits && !signal.aborted) {
        if (moved?.ok) { S.other = moved.body; clear(); return phase("moved"); }
        const why = moved || got;
        if (why.status === 404) return missingDraft();
        refuse(why.error);
        return phase(why.status === 422 ? "refused" : "failed");
      }
      if (!dirty()) unsaved.delete(id);
      if (at !== S.edits || (own && dirty())) { if (S.timer == null) save(); return; }
    }
    if (!signal.aborted) check(at);
  }
  async function check(at) {
    phase("checking");
    const size = S.h, rev = S.rev;
    const got = await ask(`${url}/revisions/${rev}/preview`, { h_mm: size }, { signal, limit: PREVIEW_MS });
    if (signal.aborted || at !== S.edits) return;
    if (got.status === 404) return missingDraft();
    if (!got.ok) { refuse(got.error); return phase(got.status === 422 ? "cannotRun" : "unchecked"); }
    clear();
    [S.passed, S.preview] = [at, got.body];
    keepSize(id, size);
    settled(at, rev);
    const doc = S.canDraw === false || !got.body.scene_url ? null : await ask(got.body.scene_url, undefined, { signal });
    const view = doc?.ok ? await stage.viewer() : null;
    if (signal.aborted || at !== S.edits) return;
    let ok = false;
    try { S.body = doc?.ok ? await bodyIn(doc.body) : null; } catch (e) { S.body = null; console.warn("the part cannot be drawn:", e); }
    if (signal.aborted || at !== S.edits) return;
    offer();
    try { if (view) { view.showScene(doc.body, !S.drawn || !view.moved); if (S.body) view.showBody(skin(S.body)); ok = S.drawn = true; if (balance) balance.hidden = false; } } catch (e) { console.warn("the conditions cannot be drawn:", e); }
    phase("ready");
    if (!ok && S.canDraw !== false) { strip.hidden = false; fill(strip, () => t("stage.noPicture")); }
  }
  // The cells of the part: what the view keeps empty is not the part's.
  async function bodyIn(doc) {
    const G = await import("/shared/scene-geom.js");
    return { ...bodyOf(doc.grid, G.hasLayers(doc).void ? G.maskCells(doc, "void") : []), bounds: corners(), sized: sized() };
  }
  // What the saved conditions say beyond the form: how the cases multiply the loads, and that a region which
  // carries a load or a support is kept solid whatever the form says.
  async function settled(at, rev) {
    const got = await ask(url, undefined, { signal });
    if (!got.ok || signal.aborted || at !== S.edits || got.body.revisions.at(-1).rev !== rev) return;
    S.factors = got.body.factors;
    reword(body);
    for (const [n, role] of Object.entries(S.form.roles)) {
      const note = places.get(`roles.${n}`)?.box.querySelector(".solid");
      if (note) note.hidden = role === "keep_solid" || got.body.form.roles[n] !== "keep_solid";
    }
  }
  // Another window saved these conditions, too: the reader says which stand.
  function theirs() {
    grown = S.other.form.scale;
    [S.form, S.rev, S.saved] = [copy(S.other.form), S.other.revisions.at(-1).rev, sending(S.other.form)];
    draw();
    edited(0);
  }
  function mine() {
    [S.rev, S.saved] = [S.other.revisions.at(-1).rev, sending(S.other.form)];
    edited(0);
  }

  // ---- the screen ----
  const hint = h("div", { class: "strip hint", role: "status", hidden: true }, h("span", {}, () => t("place.how")), button(() => t("place.cancel"), () => stopPicking(), "small"));
  const escape = e => { if (e.key === "Escape" && picking) stopPicking(); };
  addEventListener("keydown", escape);
  const strip = h("p", { class: "strip" }), noView = h("p", { class: "noview", hidden: true }, () => t("stage.noView"));
  const layer = (name, words) => {
    const on = h("input", { type: "checkbox", disabled: true, onchange: async () => { const v = await stage.viewer(); if (!signal.aborted) v?.setLayer(name, on.checked); } });
    return [h("label", { class: "tick" }, on, h("span", {}, () => t(words))), on, name];
  };
  const layers = stage.AREAS.map(name => layer(name, `stage.${name}`));
  const place = h("div", { class: "place" }, stage.box, labels.box, strip, hint);
  // a free body's arrows are its loads with its own inertia, not the numbers of the form
  const balance = locked.some(x => x.field === "inertia_relief") ? h("p", { id: "balance", class: "small panel", hidden: true }, () => t("stage.balance")) : null;
  const tools = bench.ribbon([["kit.part", ["size"]], ["kit.held", ["support"]], ["kit.acts", ["force", "heat"]], ["kit.areas", ["solid", "empty"]], ["kit.made", ["material", "amounts"]]], use, review);
  const side = h("aside", { class: "panel outline", "aria-label": () => t("bench.tree") }, h("h1", { tabindex: "-1" }, name), h("p", { class: "sr" }, () => t("form.lead")), balance, nodes.box, h("div", { class: "end" }, reset));
  const card = h("form", { class: "conditions panel", novalidate: true, hidden: true, "aria-label": () => t("form.label"), onsubmit: e => e.preventDefault() }, close, body);
  const looks = bench.views(async v => (await stage.viewer())?.fit(v));
  const assistant = assistantBar({
    url,
    signal,
    getForm: () => copy(sending(S.form)),
    apply(next, changed) {
      S.beforeAsk = { form: copy(S.form), h: S.h, grown };
      S.touched = changed;
      S.form = copy(next);
      grown = S.form.scale > 0 ? S.form.scale : start.scale;
      draw();
      edited(0);
    },
    undo() {
      if (!S.beforeAsk) return;
      [S.form, S.h, grown] = [copy(S.beforeAsk.form), S.beforeAsk.h, S.beforeAsk.grown];
      S.beforeAsk = null;
      S.touched = new Set();
      draw();
      edited(0);
    },
    clearMarks() { S.touched = new Set(); outline(); },
  });
  const screen = h("div", { id: "conditions", class: "bench", "data-state": "busy", "data-draft": id }, tools.box,
    h("div", { class: "desk" }, h("section", { class: "picture", "aria-label": () => t("stage.label") }, place, noView), side, looks, card),
    assistant.box,
    h("div", { class: "foot" }, status, general, acts, h("div", { class: "under" }, h("p", { class: "muted small" }, h("span", { class: "long" }, () => t("stage.tag")), h("span", { class: "short" }, () => t("stage.tagShort"))), h("div", { class: "ticks" }, layers.map(l => l[0])))));
  fill(root, screen);
  stage.cover(() => bench.covered(place, [side, card, looks]));

  const lost = unsaved.get(id);  // on the revision it was made on: another window's change since is not written over
  if (lost && !same(sending(lost.form), S.saved)) [S.form, S.rev, S.unanswered] = [copy(lost.form), lost.rev, lost.unanswered];
  grown = S.form.scale > 0 ? S.form.scale : start.scale;
  S.at = Object.keys(S.form.loads).filter(n => usesLoad(S.form.physics, S.form.loads[n])).map(n => `loads.${n}`)[0] ?? "supports";
  draw();
  stage.viewer().then(v => {
    S.canDraw = !!v;
    if (signal.aborted) return;
    if (v) {
      view3d = v;
      v.onframe = () => labels.place(p => S.drawn ? v.spot(p) : null);
      stage.onPress(v, pressedAt, signal);
      v.resize(); for (const [, on, name] of layers) { on.checked = v.layers[name]; on.disabled = false; } }
    else { place.hidden = looks.hidden = true; noView.hidden = false; screen.querySelector(".under").hidden = true; }
    phase(S.phase);
  });
  stage.call(() => t("stage.name", { name: name() }));
  edited(0);
  devices = ask("/api/devices", undefined, { signal, limit: PREVIEW_MS }).then(d => {
    if (signal.aborted) return;
    S.devices = d.ok ? d.body : { gpus: [], install: null };
    S.device = S.devices.gpus.some(g => g.id === deviceKept()) ? deviceKept() : "cpu";
    const old = places.get("device")?.box;
    if (old) { const held = old.contains(document.activeElement); old.replaceWith(device()); if (held) places.get("device").input.focus(); }
  });

  const stay = e => { if (dirty()) e.preventDefault(); };
  addEventListener("beforeunload", stay);
  return {
    back() { if (S.phase === "failed" || S.phase === "unchecked") edited(0); },
    leave() {
      removeEventListener("beforeunload", stay);
      removeEventListener("keydown", escape);
      stopPicking();
      if (view3d) view3d.onframe = null;
      delete stage.box.dataset.tagged;
      stage.cover(() => null);
      if (dirty()) { unsaved.set(id, { form: copy(S.form), rev: S.rev, unanswered: S.unanswered }); save(); } else clearTimeout(S.timer);
      stage.release(place);
    },
  };
}
