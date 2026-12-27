// What the form of the conditions knows without the page: which loads a kind of physics has, where a
// refusal belongs, what is missing. No DOM; tests/dashboard/studio/test_page_js.py runs it in node.
// The form's shape is the server's (dashboard/editor/form.py). A place is the name of one control:
// "physics", "loads.<name>.size", "supports[0].fix", "roles.<region>", "sigma", "amount", "h", ...

export const PHYSICS = ["elasticity", "conduction", "thermoelastic"];
export const FACES = ["face_-x", "face_+x", "face_-y", "face_+y", "face_-z", "face_+z"];
export const PLANES = ["xy", "yz", "xz"];
export const AXES = ["x", "y", "z"];
// a direction as [angle in the x-y plane from +x, angle up from that plane], in degrees
export const DIRECTIONS = { "-z": [0, -90], "+z": [0, 90], "+x": [0, 0], "-x": [180, 0], "+y": [90, 0], "-y": [-90, 0] };
export const SHARE = [5, 60];  // percent of the design space (form.py VF_RANGE)

export const hasForces = physics => physics !== "conduction";
export const hasHeat = physics => physics !== "elasticity";
export const usesLoad = (physics, load) => load.force ? hasForces(physics) : hasHeat(physics);
export const swings = form => Object.values(form.loads).some(l => l.force && usesLoad(form.physics, l) && l.plane);
export const cools = form => hasHeat(form.physics) && form.supports.some(s => s.cooled);

// The axis a direction lies exactly on, or null.
export function axisOf(az, el) {
  if (az == null || el == null) return null;
  if (Math.abs(el) === 90) return el > 0 ? "+z" : "-z";
  return el === 0 ? { 0: "+x", 90: "+y", 180: "-x", 270: "-y" }[(az % 360 + 360) % 360] ?? null : null;
}

const tidy = v => Number(v.toPrecision(12));
export const percent = v => v == null ? null : tidy(100 * v);
export const share = v => v == null ? null : tidy(v / 100);

// The form as the server takes it. It drops by itself what a change of physics leaves without a use,
// but only from the start; what was added here is left out here.
export function toSend(form, start) {
  const loads = Object.fromEntries(Object.entries(form.loads).filter(([n, l]) => n in start.loads || usesLoad(form.physics, l)));
  return { ...form, loads };
}

const LOAD_PART = { region: "region", force: "size", force_N: "size", "force.magnitude_N": "size", "force.azimuth_deg": "az",
  "force.elevation_deg": "el", power_W: "power", plane: "plane", delta_T_K: "delta" };
const SUPPORT_PART = { region: "region", fix: "fix", cooled: "cooled", temperature_K: "cooled" };
const FIXED = { physics: "physics", h_mm: "h", "geometry.h_mm": "h", delta_T_K: "delta", temperature_K: "temperature", sigma_deg: "sigma" };

// The place in the form of the field a refusal names, the server's or the engine's; null: none.
export function placeOf(field, form) {
  if (!field) return null;
  if (Object.hasOwn(FIXED, field)) return FIXED[field];
  const [head] = /^[a-z_]+/i.exec(field) || [""], rest = field.slice(head.length);
  const names = list => list.filter(n => rest === `.${n}` || rest.startsWith(`.${n}.`)).sort((a, b) => b.length - a.length);
  if (head === "physics") return "physics";
  if (head === "constraint") return "amount";
  if (head === "loads") {
    const [name] = names(Object.keys(form.loads));
    if (name == null) return rest.endsWith(".delta_T_K") ? "delta" : "loads";
    const part = LOAD_PART[rest.slice(name.length + 2)];
    return `loads.${name}${part ? "." + part : ""}`;
  }
  if (head === "supports") {
    const m = /^\[(\d+)\](?:\.(\w+))?/.exec(rest);
    if (!m || !form.supports[m[1]]) return "supports";
    return `supports[${m[1]}]${SUPPORT_PART[m[2]] ? "." + SUPPORT_PART[m[2]] : ""}`;
  }
  if (head === "roles" || head === "regions") {
    const [name] = names(Object.keys(form.roles));
    return name == null ? "roles" : `roles.${name}`;
  }
  if (head === "cases") {
    if (rest.endsWith(".sigma_deg")) return "sigma";
    const swinging = Object.keys(form.loads).filter(n => form.loads[n].plane);
    return rest.endsWith(".plane") && swinging.length === 1 ? `loads.${swinging[0]}.plane` : "loads";
  }
  return null;
}

// The numbers that cannot be sent as they stand: [{key: the place, word: what to say there, values}].
export function missing(form, h) {
  const out = [], need = (key, v) => { if (v == null) out.push({ key, word: "form.needNumber", values: {} }); };
  for (const [n, l] of Object.entries(form.loads)) {
    if (!usesLoad(form.physics, l)) continue;
    if (!l.force) { need(`loads.${n}.power`, l.power_W); continue; }
    need(`loads.${n}.size`, l.force.magnitude_N);
    need(`loads.${n}.az`, l.force.azimuth_deg);
    need(`loads.${n}.el`, l.force.elevation_deg);
  }
  if (swings(form)) need("sigma", form.sigma_deg);
  if (cools(form)) need("temperature", form.temperature_K);
  const { volume_fraction: part, mass_g: mass } = form.constraint, [lo, hi] = SHARE;
  if ("mass_g" in form.constraint) need("amount", mass);
  else if (part == null || percent(part) < lo || percent(part) > hi) out.push({ key: "amount", word: "form.shareRange", values: { lo, hi } });
  need("h", h);
  return out;
}

// Whether two forms ask for the same conditions, though one has been through a scene file: the order of the
// loads, a force made anew from its vector and the regions that a load or a support keeps solid tell nothing.
export function sameConditions(a, b) {
  const plain = form => {
    const held = new Set([...Object.values(form.loads), ...form.supports].map(x => x.region)), out = structuredClone(form);
    for (const l of Object.values(out.loads)) if (l.force) l.force = vector(l.force);
    for (const n of held) if (n in out.roles) out.roles[n] = "keep_solid";
    return out;
  };
  return alike(plain(a), plain(b));
}
const RAD = Math.PI / 180;
const vector = ({ magnitude_N: n, azimuth_deg: az, elevation_deg: el }) =>
  [n * Math.cos(el * RAD) * Math.cos(az * RAD), n * Math.cos(el * RAD) * Math.sin(az * RAD), n * Math.sin(el * RAD), n];
function alike(a, b, size = 1) {
  if (typeof a === "number" && typeof b === "number") return Math.abs(a - b) <= 1e-9 * Math.max(size, Math.abs(a), Math.abs(b));
  if (a === null || b === null || typeof a !== "object" || typeof b !== "object") return a === b;
  const keys = Object.keys(a), within = Array.isArray(a) && typeof a.at(-1) === "number" ? Math.abs(a.at(-1)) : 1;
  return keys.length === Object.keys(b).length && keys.every(k => k in b && alike(a[k], b[k], within));
}

// The first free "load<i>", which neither the form, the start nor a condition that cannot be changed uses.
export function freeName(form, start, locked) {
  const taken = new Set([...Object.keys(form.loads), ...Object.keys(start.loads), ...locked.map(x => x.field.replace(/^loads\./, ""))]);
  let i = 1;
  while (taken.has(`load${i}`)) i++;
  return `load${i}`;
}
