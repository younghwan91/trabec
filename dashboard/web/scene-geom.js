// What the 3D viewer draws besides the shape, from a run's scene.json (schema trabec-scene-view/1).
// A JavaScript port of the overlay geometry of src/trabec/viz/overlays.py (Task 17), so the
// viewer and the videos speak one visual language: colour by case, arrow length proportional to
// force against the scene's largest, an arrow below ARROW_MIN of the longest drawn at that length
// with a dashed shaft and a smaller detached head, a flat translucent fan for a planar direction
// band (a cone otherwise), thin arrows per scenario, a ring for a couple, hatched support pads.
// Heat inputs (boxes) and cooled faces (pads) of a conduction or thermo-elastic problem, and the
// keep-in / keep-out cell masks, are the viewer's own layers (the videos do not draw them).
// Pure functions only (no three.js, no DOM), so tests run it under node and compare it with the
// Python. Keep the constants in step with overlays.py; tests/dashboard/test_viewer_js.py checks.

export const SCHEMA = "trabec-scene-view/1";
export const CASE_COLOURS = [
  [0.93, 0.36, 0.05], [0.80, 0.11, 0.38], [0.52, 0.26, 0.78], [0.05, 0.60, 0.42], [0.83, 0.62, 0.02],
  [0.55, 0.34, 0.18], [0.94, 0.42, 0.68], [0.08, 0.66, 0.78], [0.55, 0.66, 0.08], [0.36, 0.20, 0.55],
];
export const SUPPORT = [0.26, 0.28, 0.33];
export const HEAT = [0.90, 0.22, 0.10];
export const COOLED = [0.10, 0.45, 0.85];
export const KEEP_IN = [0.60, 0.61, 0.64];   // overlays.KEEP_IN
export const KEEP_OUT = [0.86, 0.24, 0.24];  // overlays.KEEP_OUT
export const MATERIAL = [0.13, 0.42, 0.80];  // render.Style.material
// The palette above is the videos'; on the page a few of its colours fade into the ground of one theme. There
// they are drawn darker (light theme) or lighter (dark theme), the hue kept, so that a load stays the same load
// and every one stands out at least 3:1 from the stage and from the plates over it (test_viewer_js.py).
const CLEAR = {
  light: [[CASE_COLOURS[0], [0.90, 0.35, 0.05]], [CASE_COLOURS[4], [0.65, 0.49, 0.02]], [CASE_COLOURS[6], [0.92, 0.24, 0.58]], [CASE_COLOURS[7], [0.07, 0.56, 0.66]],
    [CASE_COLOURS[8], [0.46, 0.55, 0.07]], [KEEP_IN, [0.49, 0.51, 0.55]]],
  dark: [[CASE_COLOURS[1], [0.89, 0.21, 0.48]], [CASE_COLOURS[2], [0.66, 0.48, 0.84]], [CASE_COLOURS[5], [0.75, 0.47, 0.25]], [CASE_COLOURS[9], [0.84, 0.73, 0.96]],
    [COOLED, [0.19, 0.53, 0.91]], [KEEP_OUT, [0.88, 0.32, 0.32]]],
};
export function onTheme(colour, dark) {
  const at = CLEAR[dark ? "dark" : "light"].find(([c]) => c.every((v, i) => v === colour[i]));
  return at ? at[1] : colour;
}
export const ARROW_SPAN = 0.30;  // longest arrow, as a share of the grid's largest side
export const ARROW_MIN = 0.32;   // shortest arrow, as a share of the longest (drawn dashed)
export const DASHES = 2, HEAD_LEN = 0.275, HEAD_R = 0.129, SHAFT_R = 0.7, HEAD_GAP = 1.5;
export const FAN_OPACITY = 0.25, CONE_OPACITY = 0.22, EDGE_OPACITY = 0.9;

// ---- vectors ------------------------------------------------------------------------------------
const add = (a, b) => [a[0] + b[0], a[1] + b[1], a[2] + b[2]];
const sub = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
const mul = (a, s) => [a[0] * s, a[1] * s, a[2] * s];
const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
export const norm = a => Math.hypot(a[0], a[1], a[2]);
const unit = a => mul(a, 1 / norm(a));
const roundEven = x => {  // numpy's round: half to even
  const r = Math.round(x);
  return Math.abs(x % 1) === 0.5 && r % 2 !== 0 ? r - 1 : r;
};
const clip = (x, lo, hi) => Math.min(hi, Math.max(lo, x));

// ---- validation (the backend checks the same; this keeps a bad file from crashing the page) -----
const finite = v => typeof v === "number" && Number.isFinite(v);
function vec(v, where) {
  if (!Array.isArray(v) || v.length !== 3 || !v.every(finite)) throw new Error(`${where}: 유한한 숫자 3개여야 합니다`);
}
function list(v, where) {
  if (!Array.isArray(v)) throw new Error(`${where}: 목록이어야 합니다`);
  return v;
}
// Strict twins of dashboard/scene.py's _num, _vec, _list and _obj, with its field names, for the
// support, heat and cooled entries (tests/dashboard/test_viewer_js.py runs one table of bad
// records through both validators). A key that is present must be valid: null is not "absent".
export const MAX_ITEMS = 10000;  // dashboard/scene.py MAX_ITEMS
function num(v, where) {
  if (!finite(v)) throw new Error(`${where}: 유한한 숫자여야 합니다`);
  return v;
}
function vec3(v, where) {
  if (!Array.isArray(v) || v.length !== 3) throw new Error(`${where}: 숫자 3개 목록이어야 합니다`);
  v.forEach((x, i) => num(x, `${where}[${i}]`));
}
function capped(v, where) {
  if (!Array.isArray(v)) throw new Error(`${where}: 목록이어야 합니다`);
  if (v.length > MAX_ITEMS) throw new Error(`${where}: 항목이 ${v.length}개로 상한 ${MAX_ITEMS}개를 넘습니다`);
  return v;
}
function obj(v, where) {
  if (!v || typeof v !== "object" || Array.isArray(v)) throw new Error(`${where}: 객체여야 합니다`);
  return v;
}
const opt = (o, key) => (key in o ? o[key] : []);  // Python's d.get(key, [])
export function validateScene(doc) {
  if (!doc || typeof doc !== "object" || Array.isArray(doc)) throw new Error("scene.json: 객체가 아닙니다");
  if (doc.schema !== SCHEMA) throw new Error(`schema: ${SCHEMA}이어야 합니다 (${doc.schema})`);
  const u = doc.units || {};
  if (u.length !== "mm" || u.force !== "N") throw new Error("units: mm와 N이어야 합니다");
  const g = doc.grid || {};
  if (!Array.isArray(g.shape) || g.shape.length !== 3 || !g.shape.every(n => Number.isInteger(n) && n > 0)) throw new Error("grid.shape: 양의 정수 3개가 아닙니다");
  if (!finite(g.h) || g.h <= 0) throw new Error("grid.h: 양수가 아닙니다");
  vec(g.origin, "grid.origin");
  list(doc.loads, "loads").forEach((l, i) => {
    const w = `loads[${i}]`;
    if (!l || typeof l.case !== "string") throw new Error(`${w}.case: 문자열이 아닙니다`);
    vec(l.centroid, w + ".centroid"); vec(l.force, w + ".force");
    if (l.band_deg != null) {
      if (!finite(l.band_deg) || l.band_deg < 0 || l.band_deg > 180) throw new Error(`${w}.band_deg: 0–180 밖입니다`);
      if (!Array.isArray(l.band_edges) || l.band_edges.length !== 2) throw new Error(`${w}.band_edges: 벡터 2개가 아닙니다`);
      l.band_edges.forEach((e, j) => vec(e, `${w}.band_edges[${j}]`));
      if (!finite(l.band_k)) throw new Error(`${w}.band_k: 숫자가 아닙니다`);
      if (l.band_normal != null) vec(l.band_normal, w + ".band_normal");
    }
    const sc = list(l.scenarios || [], w + ".scenarios");
    sc.forEach((s, j) => vec(s, `${w}.scenarios[${j}]`));
    if (list(l.probs || [], w + ".probs").length !== sc.length) throw new Error(`${w}.probs: 시나리오 수와 다릅니다`);
    if (l.moment != null) vec(l.moment, w + ".moment");
  });
  const patch = name => (s, i) => {
    const w = `${name}[${i}]`;
    obj(s, w);
    for (const key of ["centroid", "lo", "hi"]) vec3(s[key], `${w}.${key}`);
    if (![0, 1, 2].includes(s.normal_axis)) throw new Error(`${w}.normal_axis: 0, 1, 2 중 하나여야 합니다`);
    if (![-1, 1].includes(s.side)) throw new Error(`${w}.side: -1 또는 1이어야 합니다`);
  };
  capped(doc.supports, "supports").forEach(patch("supports"));
  capped(opt(doc, "heat"), "heat").forEach((q, i) => {
    const w = `heat[${i}]`;
    obj(q, w);
    if (typeof q.case !== "string") throw new Error(`${w}.case: 문자열이어야 합니다`);
    for (const key of ["centroid", "lo", "hi"]) vec3(q[key], `${w}.${key}`);
    num(q.power_W, `${w}.power_W`);
    if (q.area_mm2 != null) num(q.area_mm2, `${w}.area_mm2`);
    const sc = capped(opt(q, "scenarios_W"), `${w}.scenarios_W`);
    sc.forEach((x, j) => num(x, `${w}.scenarios_W[${j}]`));
    const probs = capped(opt(q, "probs"), `${w}.probs`);
    if (probs.length !== sc.length) throw new Error(`${w}.probs: 시나리오마다 하나씩 있어야 합니다`);
    probs.forEach((x, j) => num(x, `${w}.probs[${j}]`));
  });
  capped(opt(doc, "cooled"), "cooled").forEach(patch("cooled"));
  if (doc.cases != null && !list(doc.cases, "cases").every(c => typeof c === "string")) throw new Error("cases: 문자열이 아닌 값이 있습니다");
  if (doc.credits != null && !list(doc.credits, "credits").every(c => typeof c === "string")) throw new Error("credits: 문자열이 아닌 값이 있습니다");
  return doc;
}

// ---- sizes (overlays._sizes, _length, is_enlarged) ----------------------------------------------
export function cases(scene) {
  if (scene.cases && scene.cases.length) return scene.cases;
  return [...new Set(scene.loads.map(l => l.case))];
}
export function caseColour(scene, name) {
  const names = cases(scene), i = names.indexOf(name);
  return CASE_COLOURS[(i < 0 ? names.length : i) % CASE_COLOURS.length];
}
export function extent(scene) {
  const g = scene.grid, lo = g.origin.slice();
  return [lo, add(lo, mul(g.shape, g.h))];
}
export function maxForce(scene) {
  let m = 0;
  for (const l of scene.loads) {
    m = Math.max(m, norm(l.force));
    for (const s of l.scenarios || []) m = Math.max(m, norm(s));
  }
  return m;
}
export function sizes(scene) {
  const [lo, hi] = extent(scene), d = sub(hi, lo);
  const span = ARROW_SPAN * Math.max(...d), tipLen = 0.22 * span;
  return { span, tipLen, tipR: 0.075 * span, shaftR: 0.028 * span, fmax: maxForce(scene),
           gap: Math.max(0.5 * scene.grid.h, 0.25 * tipLen) };
}
export const isEnlarged = (f, fmax) => fmax > 0 && norm(f) / fmax < ARROW_MIN;

function arrow(p, f, push, sz, colour, thin, layer, name) {
  const m = norm(f), frac = sz.fmax > 0 ? m / sz.fmax : 1;
  const length = sz.span * clip(frac, ARROW_MIN, 1), d = unit(f);
  const q = push ? sub(p, mul(d, sz.gap)) : add(p, mul(d, sz.gap));
  const [start, end] = push ? [sub(q, mul(d, length)), q] : [q, add(q, mul(d, length))];
  return { start, end, tipLen: sz.tipLen * Math.min(thin * 1.25, 1), tipR: sz.tipR * thin, shaftR: sz.shaftR * thin,
           colour, enlarged: isEnlarged(f, sz.fmax), push, layer, force: m, case: name };
}

// An enlarged arrow's parts (overlays.dashed): DASHES dashes from the tail with gaps as long as a
// dash, then a gap of HEAD_GAP head radii, then a head of HEAD_LEN, HEAD_R of the arrow's length.
export function dashed(a, n = DASHES) {
  const vecA = sub(a.end, a.start), length = norm(vecA), d = mul(vecA, 1 / length);
  const headLen = HEAD_LEN * length, headR = HEAD_R * length;
  const shaft = length - headLen - HEAD_GAP * headR, u = shaft / (2 * n - 1);
  const dashes = [];
  for (let k = 0; k < n; k++) dashes.push([add(a.start, mul(d, 2 * k * u)), add(a.start, mul(d, (2 * k + 1) * u))]);
  return { dashes, base: sub(a.end, mul(d, headLen)), headLen, headR, shaftR: SHAFT_R * a.shaftR };
}

export function perpendicular(d) {
  const a = d.map(Math.abs), i = a.indexOf(Math.min(...a));
  const axis = [0, 0, 0]; axis[i] = 1;
  return unit(cross(d, axis));
}

// overlays._fan_dirs: n unit directions from edge lo through the mean to edge hi in their plane.
export function fanDirs(mean, lo, hi, halfDeg, n = 33, normal = null) {
  const d = unit(mean), eLo = unit(lo), eHi = unit(hi);
  let nn = normal ? sub(normal, mul(d, dot(normal, d))) : cross(d, eHi);
  if (norm(nn) < 1e-9) nn = cross(d, eHi);
  if (norm(nn) < 1e-9) nn = cross(eLo, d);
  if (norm(nn) < 1e-9) nn = perpendicular(d);
  nn = unit(nn);
  const side = cross(nn, d);
  const angle = v => Math.atan2(dot(cross(d, v), nn), dot(d, v));
  let a0 = angle(eLo), a1 = angle(eHi);
  if (halfDeg >= 180) { a0 = -Math.PI; a1 = Math.PI; }
  a0 = Math.min(a0, 0); a1 = Math.max(a1, 0);
  const out = [];
  for (let k = 0; k < n; k++) {
    const t = a0 + (a1 - a0) * k / (n - 1);
    out.push(add(mul(d, Math.cos(t)), mul(side, Math.sin(t))));
  }
  return out;
}

// overlays._offsets: arrows of several cases on one region in about one direction sit side by side.
function offsets(loads, h, sz) {
  const groups = new Map();
  loads.forEach((g, i) => {
    if (g.moment != null || (g.scenarios || []).length || !norm(g.force)) return;
    const d = unit(g.force);
    const key = [...g.centroid.map(c => roundEven(c / (0.25 * h))), ...d.map(x => roundEven(x * 4))].join(",");
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(i);
  });
  const out = new Map();
  for (const members of groups.values()) {
    if (members.length < 2) continue;
    const n = perpendicular(unit(loads[members[0]].force)), step = 2.6 * sz.tipR;
    members.forEach((i, k) => out.set(i, mul(n, step * (k - (members.length - 1) / 2))));
  }
  return out;
}

// overlays._support_box: the patch's node box grown by half a cell, flattened to a pad of
// thickness max(0.6 h, 0.02 size) on its side with less material.
export function supportBox(s, h, size) {
  const lo = s.lo.map(x => x - 0.5 * h), hi = s.hi.map(x => x + 0.5 * h);
  const a = s.normal_axis, t = Math.max(0.6 * h, 0.02 * size), face = s.lo[a];
  const ends = [face, face + s.side * t].sort((x, y) => x - y);
  lo[a] = ends[0]; hi[a] = ends[1];
  return { lo, hi, colour: SUPPORT, layer: "supports" };
}

// Everything to draw, each item tagged with its layer: "loads" (arrows, scenario arrows, rings),
// "uncertainty" (fans, cones and their edge rays), "supports" (pads) or "heat" (heat input boxes:
// the node box grown by half a cell; cooled faces: pads like the supports').
export function sceneItems(scene) {
  const sz = sizes(scene), h = scene.grid.h, [lo, hi] = extent(scene), size = Math.max(...sub(hi, lo));
  const items = { arrows: [], fans: [], cones: [], lines: [], rings: [], boxes: [], sizes: sz };
  const offs = offsets(scene.loads, h, sz);
  scene.loads.forEach((g, i) => {
    const colour = caseColour(scene, g.case), p = add(g.centroid, offs.get(i) || [0, 0, 0]);
    const push = g.push !== false;
    if (g.moment != null) {
      items.rings.push({ centre: add(p, mul(unit(g.moment), 2 * sz.shaftR)), axis: unit(g.moment), radius: 0.22 * sz.span,
                         tubeR: 0.8 * sz.shaftR, colour, layer: "loads", moment: norm(g.moment), case: g.case });
      return;
    }
    if ((g.scenarios || []).length) {
      for (const s of g.scenarios) if (norm(s) > 0) items.arrows.push(arrow(p, s, push, sz, colour, 0.55, "loads", g.case));
      return;
    }
    const a = arrow(p, g.force, push, sz, colour, 1, "loads", g.case);
    items.arrows.push(a);
    const length = norm(sub(a.end, a.start));
    if (g.band_deg != null) {
      const sign = push ? -1 : 1;
      if (g.band_planar !== false) {
        const dirs = fanDirs(g.force, g.band_edges[0], g.band_edges[1], g.band_deg, 33, g.band_normal || null);
        items.fans.push({ apex: p, dirs: dirs.map(v => mul(v, sign)), length, colour, opacity: FAN_OPACITY, layer: "uncertainty", case: g.case });
      } else {
        items.cones.push({ apex: p, opening: mul(unit(g.force), sign), height: length, halfDeg: g.band_deg, colour,
                           opacity: CONE_OPACITY, layer: "uncertainty", case: g.case });
      }
      for (const e of g.band_edges) {
        const de = unit(e), oe = push ? mul(de, -1) : de;
        items.lines.push({ a: p, b: add(p, mul(oe, length)), radius: 0.35 * sz.shaftR, colour, opacity: EDGE_OPACITY, layer: "uncertainty", case: g.case });
      }
    }
  });
  for (const s of scene.supports) items.boxes.push(supportBox(s, h, size));
  items.heat = (scene.heat || []).map(q => ({
    lo: q.lo.map(x => x - 0.5 * h), hi: q.hi.map(x => x + 0.5 * h), colour: HEAT, layer: "heat",
    power_W: q.power_W, area_mm2: q.area_mm2 ?? null, case: q.case }));
  items.cooled = (scene.cooled || []).map(s => ({ ...supportBox(s, h, size), colour: COOLED, layer: "heat" }));
  return items;
}

// ---- masks (SceneSpec.to_json: np.packbits of the C-order flat mask, base64) -----------------
const cellCount = scene => scene.grid.shape[0] * scene.grid.shape[1] * scene.grid.shape[2];
function maskBytes(scene, name) {
  const m = scene.masks;
  if (!m || m.encoding !== "packbits-base64" || typeof m[name] !== "string") throw new Error(`masks.${name}: packbits-base64가 아닙니다`);
  const raw = atob(m[name]), need = (cellCount(scene) + 7) >> 3;
  // a short mask would silently lose cells (SceneSpec.from_json refuses it too)
  if (raw.length !== need) throw new Error(`masks.${name}: ${raw.length}바이트로 격자에 필요한 ${need}바이트와 다릅니다`);
  const bytes = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
  return bytes;
}
// The bits of byte b that are cells (the last byte's low bits past the grid are padding).
const cellBits = (b, n) => (8 * b + 8 <= n ? 0xff : (0xff00 >> (n - 8 * b)) & 0xff);
const popcount = v => { let c = 0; for (; v; v &= v - 1) c++; return c; };

// The flat C-order indices (x slowest, z fastest) of the cells in mask "solid" or "void".
export function maskCells(scene, name) {
  const bytes = maskBytes(scene, name), n = cellCount(scene);
  let count = 0;
  for (let b = 0; b < bytes.length; b++) if (bytes[b]) count += popcount(bytes[b] & cellBits(b, n));
  const out = new Int32Array(count);
  let j = 0;
  for (let b = 0; b < bytes.length && j < count; b++) {
    const v = bytes[b] & cellBits(b, n);
    if (!v) continue;
    for (let k = 0; k < 8; k++) if (v & (0x80 >> k)) out[j++] = 8 * b + k;  // packbits: MSB first
  }
  return out;
}
// How many cells the mask has, without building the index array (the viewer refuses to draw a
// mask past its cap before allocating one).
export function maskCount(scene, name) {
  const bytes = maskBytes(scene, name), n = cellCount(scene);
  let count = 0;
  for (let b = 0; b < bytes.length; b++) if (bytes[b]) count += popcount(bytes[b] & cellBits(b, n));
  return count;
}
// Whether the mask has any cell: stops at the first set cell bit, builds no index array.
function maskAny(scene, name) {
  let bytes;
  try { bytes = maskBytes(scene, name); } catch { return false; }
  const n = cellCount(scene);
  for (let b = 0; b < bytes.length; b++) if (bytes[b] & cellBits(b, n)) return true;
  return false;
}

// ---- legend (overlays.legend_rows / legend_notes, in Korean, rows only for visible layers) ------
// Python's "{:.3g}"
export function g3(v) {
  if (!finite(v)) return "—";
  if (v === 0) return "0";
  const r = Number(v.toPrecision(3)), e = Math.floor(Math.log10(Math.abs(r)));
  const strip = s => s.includes(".") ? s.replace(/\.?0+$/, "") : s;
  if (e < -4 || e >= 3) {
    const [m, x] = r.toExponential(2).split("e"), xn = parseInt(x, 10);
    return strip(m) + "e" + (xn < 0 ? "-" : "+") + String(Math.abs(xn)).padStart(2, "0");
  }
  return strip(r.toFixed(Math.max(0, 2 - e)));
}
const gShort = v => String(Number(v.toPrecision(6)));  // Python's "{:g}"
export function amount(values, unitName) {
  const vals = [...new Set(values.map(v => Number(g3(v))))].sort((a, b) => a - b);
  if (!vals.length) return "—";
  return vals.length === 1 ? `${g3(vals[0])} ${unitName}` : `${g3(vals[0])}–${g3(vals[vals.length - 1])} ${unitName}`;
}

// rows: {kind: "arrow" | "dashed" | "ring" | "support", text, colour, case?}; notes: strings. `has`
// (hasLayers of the same scene, when the caller kept it) spares decoding the masks again.
export function legend(scene, layers, has = null) {
  const rows = [], fmax = maxForce(scene);
  if (layers.loads || layers.uncertainty) {
    for (const name of cases(scene)) {
      const groups = scene.loads.filter(l => l.case === name);
      if (!groups.length) continue;
      const g = groups[0], colour = caseColour(scene, name);
      if (g.moment != null) {
        if (layers.loads) rows.push({ kind: "ring", text: `${name}  짝힘 ${amount(groups.filter(x => x.moment != null).map(x => norm(x.moment)), "N·mm")}`, colour, case: name });
        continue;
      }
      const forces = (g.scenarios || []).length
        ? groups.flatMap(x => (x.scenarios || []).filter(s => norm(s) > 0))
        : groups.filter(x => x.moment == null).map(x => x.force);
      // a case may have many loads that turn: the largest force is the one the spread was assumed for, the
      // small reactions to it turn by more
      const turning = groups.filter(x => x.moment == null && x.band_deg != null);
      const b = turning.length ? turning.reduce((a, x) => norm(x.force) > norm(a.force) * (1 + 1e-9) ? x : a) : null;
      const enlarged = forces.map(f => isEnlarged(f, fmax));
      const band = b && layers.uncertainty
        ? `  ±${b.band_deg.toFixed(0)}° ${b.band_planar !== false ? "부채꼴" : "원뿔"} (${gShort(b.band_k)}σ${b.sigma_deg != null ? `, σ=${b.sigma_deg.toFixed(0)}°` : ""})`
        : "";
      if (!layers.loads) {  // only the band is drawn
        if (band) rows.push({ kind: "band", text: `${name}${band}`, colour, case: name });
        continue;
      }
      let text = `${name}  ${amount(forces.map(norm), "N")}${band}`;
      if (!b && (g.scenarios || []).length) text +=`  시나리오 ${(g.probs || []).filter(q => q > 0).length}개`;
      if (enlarged.some(Boolean) && !enlarged.every(Boolean)) text += "  (일부 점선)";
      rows.push({ kind: enlarged.some(Boolean) ? "dashed" : "arrow", text, colour, case: name });
    }
  }
  if (layers.supports && scene.supports.length) rows.push({ kind: "support", text: "고정 지지", colour: SUPPORT });
  const heat = scene.heat || [];
  if (layers.heat) {
    for (const name of [...new Set(heat.map(q => q.case))]) {
      const groups = heat.filter(q => q.case === name);
      const scen = groups.some(q => (q.scenarios_W || []).length);
      const powers = scen ? groups.flatMap(q => (q.scenarios_W || []).filter(w => w !== 0)) : groups.map(q => q.power_W);
      let text = `${name}  열원 ${amount(powers, "W")}`;
      if (scen) text += `  시나리오 ${(groups[0].probs || []).filter(q => q > 0).length}개`;
      rows.push({ kind: "heat", text, colour: HEAT, case: name });
    }
    if ((scene.cooled || []).length) rows.push({ kind: "cooled", text: "냉각면", colour: COOLED });
  }
  const present = k => has ? !!has[k] : maskAny(scene, k);
  if (layers.solid && present("solid")) rows.push({ kind: "solid", text: "고체", colour: KEEP_IN });
  if (layers.void && present("void")) rows.push({ kind: "void", text: "비움", colour: KEEP_OUT });
  const notes = [];
  if (layers.loads && fmax > 0) {
    notes.push(rows.some(r => r.kind === "dashed") ? "길이 ∝ 힘, 점선 = 보이도록 늘림" : "길이 ∝ 힘");
    notes.push(`가장 긴 화살표 = ${g3(fmax)} N`);
  }
  return { rows, notes };
}

// The force labels that fit on screen: `boxes` are {x, y, w, h} (centre and size in px, null for
// a label not shown at all), taken in order; a label is kept only when its box clears every box
// kept before it by `pad` px, so dozens of arrows never stack their numbers into one blot.
// Returns one flag per box.
export function declutter(boxes, pad = 2) {
  const kept = [];
  return boxes.map(b => {
    if (!b) return false;
    const hit = kept.some(k => Math.abs(k.x - b.x) * 2 < k.w + b.w + 2 * pad && Math.abs(k.y - b.y) * 2 < k.h + b.h + 2 * pad);
    if (!hit) kept.push(b);
    return !hit;
  });
}

// The labels moved clear of what lies over the stage: `boxes` as for declutter, `covers` the rects
// {left, top, right, bottom} of the legend and the tools, w x h the stage. A label under a cover takes
// the shortest way out that stays on the stage and under no other cover. One that would have to go
// farther than `reach` px from its arrow is null: left out (and counted), never hidden under a button.
export function clearLabels(boxes, covers, w, h, reach = 90, gap = 4) {
  const under = (b, c) => b.x + b.w / 2 + gap > c.left && b.x - b.w / 2 - gap < c.right && b.y + b.h / 2 + gap > c.top && b.y - b.h / 2 - gap < c.bottom;
  const inside = b => ({ ...b, x: clip(b.x, b.w / 2, Math.max(b.w / 2, w - b.w / 2)), y: clip(b.y, b.h / 2, Math.max(b.h / 2, h - b.h / 2)) });
  return boxes.map(b => {
    if (!b) return null;
    const at = inside(b);
    if (!covers.some(c => under(at, c))) return at;
    // every edge of every cover is a way out: two covers side by side are passed together
    const xs = [at.x, ...covers.flatMap(c => [c.left - gap - b.w / 2, c.right + gap + b.w / 2])];
    const ys = [at.y, ...covers.flatMap(c => [c.top - gap - b.h / 2, c.bottom + gap + b.h / 2])];
    let best = null, near = reach;
    for (const x of xs) for (const y of ys) {
      const d = Math.hypot(x - b.x, y - b.y);
      if (d > near || x < b.w / 2 || x > w - b.w / 2 || y < b.h / 2 || y > h - b.h / 2) continue;
      const to = { ...b, x, y };
      if (!covers.some(c => under(to, c))) { best = to; near = d; }
    }
    return best;
  });
}

// Labels that all want to be seen (one per load case, or all of a chosen case): each takes the free place nearest to
// its arrow, no farther than `reach` px: clear of the covers, of the stage's edge and of the labels placed before it.
// null: there is none.
export function spread(boxes, covers, w, h, reach = 90, gap = 4, kept = []) {
  return boxes.map(b => {
    if (!b) return null;
    const at = nearestFree(b, covers, kept, w, h, reach, gap);
    if (at) kept.push(at);
    return at;
  });
}
function nearestFree(b, covers, kept, w, h, reach, gap) {
  const hw = b.w / 2 + gap, hh = b.h / 2 + gap;
  const walls = [...covers, ...kept.map(k => ({ left: k.x - k.w / 2, right: k.x + k.w / 2, top: k.y - k.h / 2, bottom: k.y + k.h / 2 }))];
  const free = (x, y) => x >= b.w / 2 && x <= w - b.w / 2 && y >= b.h / 2 && y <= h - b.h / 2
    && !walls.some(c => x + hw > c.left + 1e-6 && x - hw < c.right - 1e-6 && y + hh > c.top + 1e-6 && y - hh < c.bottom - 1e-6);
  if (free(b.x, b.y)) return b;
  // the nearest place touches a wall or the edge: its x and y are among these
  const near = (v, all) => [v, ...all].filter(u => Math.abs(u - v) <= reach);
  const xs = near(b.x, [b.w / 2, w - b.w / 2, ...walls.flatMap(c => [c.left - hw, c.right + hw])]), ys = near(b.y, [b.h / 2, h - b.h / 2, ...walls.flatMap(c => [c.top - hh, c.bottom + hh])]);
  let best = null, least = reach;
  for (const x of xs) for (const y of ys) {
    const d = Math.hypot(x - b.x, y - b.y);
    if (d <= least && free(x, y)) { best = { ...b, x, y }; least = d; }
  }
  return best;
}
// One label per load case: its largest force (`labels` {case, force, text}; for a case of couples alone, its largest one).
// Where several say the same number, the one that has room at its arrow, and the one of the frame before (`last`: case ->
// index) while it has, so that numbers do not jump as the part is turned. A smaller one never stands in for it.
export function onePerCase(labels, boxes, covers, w, h, last = {}) {
  const out = boxes.map(() => null), kept = [], late = [];
  const worth = l => [l.force > 0 ? 1 : 0, l.force || l.moment || 0], more = (a, b) => a[0] - b[0] || a[1] - b[1];
  const byCase = new Map();
  labels.forEach((l, i) => { if (!byCase.has(l.case)) byCase.set(l.case, []); byCase.get(l.case).push(i); });
  for (const [name, all] of byCase) {
    const top = labels[all.reduce((a, i) => more(worth(labels[i]), worth(labels[a])) > 0 ? i : a)].text;
    const same = all.filter(i => labels[i].text === top && boxes[i]).sort((a, b) => (b === last[name]) - (a === last[name]));
    const i = same.find(k => nearestFree(boxes[k], covers, kept, w, h, 0, 4));
    if (i != null) { out[i] = boxes[i]; kept.push(boxes[i]); } else if (same.length) late.push(same);
  }
  for (const same of late) for (const i of same) if ((out[i] = nearestFree(boxes[i], covers, kept, w, h, 90, 4))) { kept.push(out[i]); break; }
  return out;
}

// Which layers the scene has at all (a toggle without anything to show is disabled).
export function hasLayers(scene) {
  return { loads: scene.loads.length > 0, supports: scene.supports.length > 0,
           uncertainty: scene.loads.some(l => l.band_deg != null),
           heat: (scene.heat || []).length > 0 || (scene.cooled || []).length > 0,
           solid: maskAny(scene, "solid"), void: maskAny(scene, "void") };
}

// ---- the camera, the ground and the section (pure, tests/dashboard/test_viewer_view_js.py) --------
// The view presets: [azimuth, elevation] in degrees, z up; "iso" is the videos' camera.
export const PRESETS = { iso: [-60, 28], front: [-90, 0], side: [0, 0], top: [-90, 89.99] };
export function direction(azimuth, elevation) {  // unit vector from the target to the camera
  const a = azimuth * Math.PI / 180, e = elevation * Math.PI / 180;
  return [Math.cos(e) * Math.cos(a), Math.cos(e) * Math.sin(a), Math.sin(e)];
}
// Never nearer than this: an arrow aimed at the reader must not touch the lens.
function clearance(points, target, dir) {
  const z = points.map(p => dot(sub(p, target), dir)), front = Math.max(...z);
  return front + 0.25 * (front - Math.min(...z));
}
// The smallest camera distance from `target` along `dir` at which every point is inside a frustum
// with half-angle tangents tanX, tanY (the part of the window that no panel covers).
export function fitDistance(points, target, dir, tanX, tanY) {
  const right = Math.hypot(dir[0], dir[1]) < 1e-9 ? [1, 0, 0] : unit(cross([0, 0, 1], dir)), up = cross(dir, right);
  let d = clearance(points, target, dir);
  for (const p of points) {
    const q = sub(p, target);
    d = Math.max(d, dot(q, dir) + Math.max(Math.abs(dot(q, right)) / tanX, Math.abs(dot(q, up)) / tanY));
  }
  return d;
}
// The first view: the nearest distance at which the points' outline fits the window when it may
// slide sideways, and the slide {x, y} (tangents, to the outline's middle). The camera still turns
// about `target`: only the picture moves, so a long arrow on one side does not shrink the part.
export function fitFrame(points, target, dir, tanX, tanY) {
  const right = Math.hypot(dir[0], dir[1]) < 1e-9 ? [1, 0, 0] : unit(cross([0, 0, 1], dir)), up = cross(dir, right);
  const q = points.map(p => { const v = sub(p, target); return [dot(v, right), dot(v, up), dot(v, dir)]; });
  const outline = d => {
    let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
    for (const [x, y, z] of q) {
      const w = d - z;
      x0 = Math.min(x0, x / w); x1 = Math.max(x1, x / w); y0 = Math.min(y0, y / w); y1 = Math.max(y1, y / w);
    }
    return { x: (x0 + x1) / 2, y: (y0 + y1) / 2, fits: x1 - x0 <= 2 * tanX && y1 - y0 <= 2 * tanY };
  };
  let hi = fitDistance(points, target, dir, tanX, tanY), lo = clearance(points, target, dir);
  if (outline(lo).fits) hi = lo;
  for (let k = 0; k < 40; k++) { const mid = (lo + hi) / 2; if (outline(mid).fits) hi = mid; else lo = mid; }
  const o = outline(hi);
  return { dist: hi, x: o.x, y: o.y };
}
// The largest of 1, 2, 5 x 10^n that is no more than x: a length worth writing on a scale mark.
export function niceLength(x) {
  if (!(x > 0) || !Number.isFinite(x)) return 0;
  const p = 10 ** Math.floor(Math.log10(x)), m = x / p;
  return Number(((m >= 5 ? 5 : m >= 2 ? 2 : 1) * p).toPrecision(1));
}
// Which cells [from, to) along the axis a section at `at` mm leaves; keep: +1 the high side, -1 the low.
export function cutCells(n, origin, h, at, keep) {
  const i = clip(Math.round((at - origin) / h), 0, n);
  return keep > 0 ? [Math.min(i, n - 1), n] : [0, Math.max(i, 1)];
}
