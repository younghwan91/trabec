// The problem editor's pure functions: directions, grid sizes, the worst-case cost and the stop
// line, and where an error goes in the form. Twins of the server's numbers, so the screen shows
// what the server will write and refuse: dashboard/editor/form.py (force_from_angles,
// angles_from_force, grid_cells, H_CHOICES), cost.py (worst_case_usd, timeout_for_cap) and
// budget.py (Budget.refusal, TOTAL_STOP_USD), passkey.py (the enrolment code). Also what the
// editor and the enrolment page (enroll.js) share: the request helper and the WebAuthn JSON.
// tests/dashboard/test_editor_js.py runs this file under node and compares every function with
// the Python. No DOM, no three.js.
// Directions, z up: the azimuth is the angle in the x-y plane from +x towards +y, the elevation
// the angle from the x-y plane towards +z.

import "./ask.js";  // the request helper: askServer(), the page's own when it is there

export const H_CHOICES = [1.0, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0];  // form.H_CHOICES
// form.FACE_REGIONS: the grid's six faces as regions a load or support may pick
export const FACE_REGIONS = ["face_-x", "face_+x", "face_-y", "face_+y", "face_-z", "face_+z"];
export const PLANES = ["xy", "yz", "xz"];  // form.PLANES
export const MAX_ITER = 300;  // form.MAX_ITER
export const VF_RANGE = [0.05, 0.6];  // form.VF_RANGE: the volume fraction the server accepts
export const MAX_SIGMA_DEG = 60.0;  // form.MAX_SIGMA_DEG
export const MAX_USD = 0.25;  // form.MAX_USD: the largest cap the server takes for one job
export const TOTAL_STOP = 10.0;  // budget.TOTAL_STOP_USD: the project's Modal stop line
export const DEBOUNCE_MS = 600;  // a form change waits this long before it is written

// Python's round(x, d): the decimal nearest to x's exact value (no tie can occur for a double at
// 9 or 3 decimals), read back as the nearest double; -0 becomes 0 (Python's `+ 0.0`).
function round(x, d) {
  const r = Number(x.toFixed(d));
  return r === 0 ? 0 : r;
}
const DEG = Math.PI / 180, RAD = 180 / Math.PI;  // math.radians / math.degrees factors

// form.force_from_angles: [x, y, z] rounded to 9 decimals, a component below 1e-9 |F| set to 0,
// so an axis direction is exactly that axis.
export function forceFromAngles(magnitude, azimuthDeg, elevationDeg) {
  const a = azimuthDeg * DEG, e = elevationDeg * DEG;
  const raw = [magnitude * Math.cos(e) * Math.cos(a), magnitude * Math.cos(e) * Math.sin(a), magnitude * Math.sin(e)];
  const tiny = 1e-9 * Math.abs(magnitude);
  return raw.map(c => Math.abs(c) < tiny ? 0 : round(c, 9));
}

// form.angles_from_force: [magnitude, azimuth, elevation], angles to 0.001 deg, the azimuth in
// (-180, 180] and 0 when the force is vertical.
export function anglesFromForce(v) {
  const [x, y, z] = v.map(Number);
  const m = Math.sqrt(x * x + y * y + z * z);
  if (m === 0) throw new Error("a zero force has no direction");
  const el = round(Math.atan2(z, Math.hypot(x, y)) * RAD, 3);
  let az = round(Math.atan2(y, x) * RAD, 3);
  if (Math.abs(el) === 90) az = 0;
  if (az === -180) az = 180;
  return [round(m, 9), az, el];
}

// ---- the direction picker ----------------------------------------------------------------------
// The six axis directions as [azimuth, elevation].
export const AXIS_DIRS = { "+x": [0, 0], "-x": [180, 0], "+y": [90, 0], "-y": [-90, 0], "+z": [0, 90], "-z": [0, -90] };
// The axis a direction lies exactly on ("-z"), or null: read from the vector the server will write,
// so azimuth 270 and -90 are the same axis.
export function axisOf(azimuthDeg, elevationDeg) {
  if (!Number.isFinite(azimuthDeg) || !Number.isFinite(elevationDeg)) return null;
  const v = forceFromAngles(1, azimuthDeg, elevationDeg), i = v.findIndex(c => Math.abs(c) === 1);
  return i < 0 ? null : (v[i] > 0 ? "+" : "-") + "xyz"[i];
}
export const signText = s => String(s).replace("-", "\u2212");  // a minus sign as wide as the plus
export function dirText(azimuthDeg, elevationDeg) {
  const axis = axisOf(azimuthDeg, elevationDeg);
  return axis ? `${signText(axis)} 방향` : `방위 ${signText(azimuthDeg)}° 고도 ${signText(elevationDeg)}°`;
}
// The angle a dial's pointer at (dx, dy) from its centre picks (dy up), to `step` degrees: the
// azimuth in (-180, 180] seen from +z, or the elevation in [-90, 90] seen from the side (both
// halves of that dial read alike).
export function dialAzimuth(dx, dy, step) {
  const a = round(Math.round(Math.atan2(dy, dx) * RAD / step) * step, 3);
  return a <= -180 ? a + 360 : a;
}
export function dialElevation(dx, dy, step) {
  return round(Math.round(Math.atan2(dy, Math.abs(dx)) * RAD / step) * step, 3);
}

// Python's round(x) for a float: half to even.
function roundHalfEven(x) {
  const f = Math.floor(x), d = x - f;
  if (d > 0.5) return f + 1;
  if (d < 0.5) return f;
  return f % 2 === 0 ? f : f + 1;
}

// form.grid_cells: cells of the grid over [[x0, y0, z0], [x1, y1, z1]] at h, as the engine
// counts them (max(1, round(extent / h)) per axis).
export function cellCount(boundsMm, h) {
  const [lo, hi] = boundsMm;
  let n = 1;
  for (let i = 0; i < 3; i++) n *= Math.max(1, roundHalfEven((Number(hi[i]) - Number(lo[i])) / h));
  return n;
}

// The h choices whose grid stays within maxCells (the server refuses any other).
export function hOptions(boundsMm, maxCells) {
  return H_CHOICES.filter(h => cellCount(boundsMm, h) <= maxCells);
}

// ---- cost: cost.py, itself a twin of cloud/modal_p0.py --------------------------------------
const CPU_USD_PER_CORE_H = 0.0473, MEMORY_USD_PER_GIB_H = 0.008, EGRESS_USD_PER_GIB = 0.04;
const MAX_OUT_BYTES = 200 * 10 ** 6, SCALEDOWN_S = 2, BOOT_ALLOWANCE_S = 15.0, IMAGE_BUILD_ALLOWANCE_USD = 0.01;
const CORES = 8.0, MEMORY_GIB = 16.0, MAX_TIMEOUT_S = 540, MIN_TIMEOUT_S = 120;
const RATE_USD_PER_S = (CORES * CPU_USD_PER_CORE_H + MEMORY_GIB * MEMORY_USD_PER_GIB_H) / 3600;

export function worstCaseUsd(timeoutS) {
  const perCase = (timeoutS + SCALEDOWN_S + BOOT_ALLOWANCE_S) * RATE_USD_PER_S;
  const egress = MAX_OUT_BYTES / 2 ** 30 * EGRESS_USD_PER_GIB;
  return perCase + egress + IMAGE_BUILD_ALLOWANCE_USD;
}
export const MIN_CAP_USD = Math.ceil(worstCaseUsd(MIN_TIMEOUT_S) * 1000) / 1000;
export const TOO_SMALL = `비용 상한이 너무 작습니다(최소 ${MIN_CAP_USD.toFixed(3)} USD)`;

// cost.timeout_for_cap: the largest whole T <= 540 s whose worst case stays within the cap;
// throws TOO_SMALL when that T is below 120 s.
export function timeoutForCap(maxUsd) {
  if (typeof maxUsd !== "number" || !Number.isFinite(maxUsd) || maxUsd <= 0)
    throw new Error(`비용 상한은 0보다 큰 유한한 수여야 합니다: ${maxUsd}`);
  if (worstCaseUsd(MAX_TIMEOUT_S) <= maxUsd) return MAX_TIMEOUT_S;
  let t = Math.floor((maxUsd - worstCaseUsd(0)) / RATE_USD_PER_S);
  t = Math.max(Math.min(t, MAX_TIMEOUT_S), MIN_TIMEOUT_S - 1);
  while (t >= MIN_TIMEOUT_S && worstCaseUsd(t) > maxUsd) t -= 1;
  while (t + 1 <= MAX_TIMEOUT_S && worstCaseUsd(t + 1) <= maxUsd) t += 1;
  if (t < MIN_TIMEOUT_S) throw new Error(TOO_SMALL);
  return t;
}

const finite = v => typeof v === "number" && Number.isFinite(v);
// What is wrong with a cap, as its field and the run bar say it, or null: any amount under the least,
// zero and less included, is told what the least is.
export function capError(maxUsd) {
  if (!finite(maxUsd)) return "비용 상한을 적어 주세요";
  if (maxUsd <= 0) return TOO_SMALL;
  try { timeoutForCap(maxUsd); return null; } catch (e) { return e.message; }
}

// Budget.refusal over a `GET budget` snapshot: why a job of worst case `worst` and cap `maxUsd`
// may not run now (the server's words), or null.
export function stopReason(s, worst, maxUsd) {
  if (!(finite(worst) && worst >= 0 && finite(maxUsd) && maxUsd > 0))
    return `비용 값이 올바르지 않습니다 (최대 ${worst}, 상한 ${maxUsd} USD)`;
  if (!s || !s.ok) return `예산을 확인할 수 없어 실행하지 않습니다: ${(s && s.errors && s.errors[0]) || "예산을 불러오지 못했습니다"}`;
  if (worst > maxUsd) return `최대 비용 ${worst.toFixed(4)} USD가 비용 상한 ${maxUsd.toFixed(4)} USD를 넘습니다`;
  if (s.floor_usd + s.reserved_usd + worst > TOTAL_STOP)
    return `총 정지선 ${TOTAL_STOP.toFixed(2)} USD를 넘습니다: 지출 ${s.floor_usd.toFixed(4)} + ` +
      `예약 ${s.reserved_usd.toFixed(4)} + 최대 ${worst.toFixed(4)} USD`;
  if (s.editor_used_usd + s.editor_reserved_usd + worst > s.editor_cap_usd)
    return `편집기 상한 ${s.editor_cap_usd.toFixed(2)} USD를 넘습니다: 사용 ` +
      `${s.editor_used_usd.toFixed(4)} + 예약 ${s.editor_reserved_usd.toFixed(4)} + 최대 ${worst.toFixed(4)} USD`;
  return null;
}

// "최대 비용 0.050 USD · 남은 예산 0.450 USD": the job's worst case at its cap and the smaller of
// what the editor cap and the 10 USD stop leave.
export function costLine(maxUsd, s) {
  let worst;
  try { worst = worstCaseUsd(timeoutForCap(maxUsd)).toFixed(3) + " USD"; } catch (e) { worst = "—"; }  // capError says why
  const left = s && s.ok && finite(s.remaining_editor_usd) && finite(s.remaining_total_usd)
    ? Math.min(s.remaining_editor_usd, s.remaining_total_usd).toFixed(3) + " USD" : "—";
  const cap = s && finite(s.editor_cap_usd) ? ` (편집기 상한 ${s.editor_cap_usd.toFixed(2)} USD)` : "";
  return `최대 비용 ${worst} · 남은 예산 ${left}${cap}`;
}

// ---- where an error goes ----------------------------------------------------------------------
// A refusal's `field` (the form's or the engine's field name) to the id of the form field it is
// shown beside; "f-general" (the form's top line) when the form has no such field.
const FIXED = {
  physics: "f-physics", loads: "f-loads", delta_T_K: "f-delta", supports: "f-supports",
  temperature_K: "f-temp", roles: "f-roles", sigma_deg: "f-sigma", cases: "f-loads",
  constraint: "f-constraint", "constraint.volume_fraction": "f-vf", "overrides.volume_fraction": "f-vf",
  "constraint.mass_g": "f-mass", h_mm: "f-h", max_iter: "f-iter", max_usd: "f-usd", base_rev: "f-rev",
  template: "f-template",
};
const LOAD_PART = { region: "region", force: "mag", force_N: "mag", "force.magnitude_N": "mag",
  "force.azimuth_deg": "az", "force.elevation_deg": "el", power_W: "power", plane: "plane" };
const SUPPORT_PART = { region: "region", fix: "fix", cooled: "cooled", temperature_K: "cooled" };
const ROLE_LISTS = new Set(["design", "keep_solid", "keep_out"]);

export function fieldErrorTarget(field) {
  if (typeof field !== "string" || !field) return "f-general";
  if (Object.hasOwn(FIXED, field)) return FIXED[field];
  if (/^physics\[\d+\]$/.test(field)) return "f-physics";
  let m = /^loads\.([^.]+)(?:\.(.+))?$/.exec(field);
  if (m) return m[2] && LOAD_PART[m[2]] ? `f-load-${m[1]}-${LOAD_PART[m[2]]}` : `f-load-${m[1]}`;
  m = /^supports\[(\d+)\](?:\.(.+))?$/.exec(field);
  if (m) return m[2] && SUPPORT_PART[m[2]] ? `f-sup-${m[1]}-${SUPPORT_PART[m[2]]}` : `f-sup-${m[1]}`;
  m = /^(?:roles|regions)\.([^.[\]]+)$/.exec(field);
  if (m) return ROLE_LISTS.has(m[1]) ? "f-roles" : `f-role-${m[1]}`;
  if (/^roles[.[]/.test(field)) return "f-roles";
  if (/^cases\..*\.sigma_deg$/.test(field)) return "f-sigma";
  if (/^cases\..*\.plane$/.test(field)) return "f-uncertainty";  // the step that holds every load's plane
  if (/^cases[.[]/.test(field)) return "f-loads";
  if (/^constraint\./.test(field)) return "f-constraint";
  return "f-general";
}

// ---- what changed ------------------------------------------------------------------------------
// A change's field (form.py `_changes`) in the form's own words; an unknown one stays as it is.
const LOAD_KO = { region: "영역", force_N: "힘", power_W: "열량", spread: "분포", delta_T_K: "온도 차" };
const SUPPORT_KO = { region: "영역", fix: "고정 축", temperature_K: "냉각" };
export function changeName(field) {
  const f = String(field);
  let m;
  if (f === "physics") return "물리";
  if (f === "constraint.volume_fraction") return "부피 분율";
  if (f === "constraint.mass_g") return "질량";
  if ((m = /^roles\.(.+)$/.exec(f))) return `${m[1]} 역할`;
  if ((m = /^regions\.(.+)$/.exec(f))) return `${m[1]} 영역`;
  if ((m = /^supports\[(\d+)\](?:\.(.+))?$/.exec(f))) return `지지 ${Number(m[1]) + 1}${m[2] ? " " + (SUPPORT_KO[m[2]] || m[2]) : ""}`;
  if ((m = /^loads\.([^.]+)(?:\.(.+))?$/.exec(f))) return `하중 ${m[1]}${m[2] ? " " + (LOAD_KO[m[2]] || m[2]) : ""}`;
  if ((m = /^cases\.([^.]+)\.direction\.(plane|sigma_deg)$/.exec(f))) return `하중 경우 ${m[1]} ${m[2] === "plane" ? "흔들림 평면" : "방향 σ"}`;
  if ((m = /^cases\.([^.]+)/.exec(f))) return `하중 경우 ${m[1]}`;
  return f;
}
// ---- particles -------------------------------------------------------------------------------------
// The last sound of what comes before a particle: "" (a vowel), "l" (ㄹ) or "c" (another consonant), of
// Hangul, a digit, a unit after a number, or a name in Latin letters (as it is read, a guess).
function lastSound(text) {
  const t = String(text).trim(), c = t.slice(-1), code = c.charCodeAt(0) - 0xac00;
  if (code >= 0 && code < 11172) return code % 28 === 0 ? "" : code % 28 === 8 ? "l" : "c";
  if (/\d/.test(c)) return /[178]/.test(c) ? "l" : /[036]/.test(c) ? "c" : "";
  if (/(?:^|[\d ])(?:N|g|K)$/.test(t)) return "c";  // 뉴턴, 그램, 켈빈
  return /[a-z]l$/i.test(t) ? "l" : /[a-z](?:m|n|ng|ck|et|p|b)$/i.test(t) ? "c" : "";
}
export const withObject = t => t + (lastSound(t) ? "을" : "를");
export const withTo = t => t + (lastSound(t) === "c" ? "으로" : "로");
// What an undo (or a redo) brought back, in one sentence: from the form `now` to `form`.
export function stepText(now, form, back = true) {
  const did = back ? "되돌렸습니다." : "다시 바꿨습니다.";
  // a support that lost its last axis is still a row of the form, though no condition any more
  const n = now.supports.length === form.supports.length ? form.supports.findIndex((s, i) => s.fix.join() !== now.supports[i].fix.join()) : -1;
  if (n >= 0 && JSON.stringify({ ...now, supports: now.supports.map((s, i) => i === n ? { ...s, fix: form.supports[n].fix } : s) }) === JSON.stringify(form))
    return `지지 ${n + 1} 고정 축을 ${withTo(form.supports[n].fix.join(" ") || "없음")} ${did}`;
  const list = formDiff(now, form);
  // a switch of physics takes others along, and so does the last load that swings or support that cools
  const own = list.filter(x => !["방향 σ", "냉각면 온도"].includes(x.name));
  const one = list.find(x => x.name === "물리") || (list.length === 1 ? list[0] : own.length === 1 && /^(추가|지움)$/.test(own[0].to) ? own[0] : null);
  if (!list.length) return back ? "앞의 값으로 되돌렸습니다." : did;
  if (!one) return `${list[0].name} 등 ${list.length}곳을 ${did}`;
  if (one.to === "추가") return `${withObject(one.name)} ${back ? "되살렸습니다." : "다시 추가했습니다."}`;
  if (one.to === "지움") return back ? `${one.name} 추가를 되돌렸습니다.` : `${withObject(one.name)} 다시 지웠습니다.`;
  let { name, to } = one;
  const m = /^하중 (.+) 힘$/.exec(name), a = m && now.loads[m[1]].force, b = m && form.loads[m[1]].force;
  if (b) {  // a force is one value to the server; the reader changed its size or its direction
    const words = f => dirText(f.azimuth_deg, f.elevation_deg), axis = axisOf(b.azimuth_deg, b.elevation_deg);
    if (words(a) === words(b)) [name, to] = [`하중 ${m[1]} 크기`, `${short(b.magnitude_N)} N`];
    else if (closeTo(a.magnitude_N, b.magnitude_N)) [name, to] = [`하중 ${m[1]} 방향`, axis ? signText(axis) : words(b)];
  }
  return `${withObject(name)} ${withTo(to)} ${did}`;
}
export const sameValue = (a, b) => JSON.stringify(a) === JSON.stringify(b);

// ---- an edit that was not saved --------------------------------------------------------------------
export const PHYSICS_KO = { elasticity: "탄성", conduction: "열전도", thermoelastic: "열-탄성" };
export const ROLE_KO = { design: "설계", keep_solid: "고체", keep_out: "비움", void: "설계 밖" };
export const regionLabel = n => String(n).startsWith("face_") ? `격자 면 ${n.slice(5)}` : String(n);
const short = v => finite(v) ? signText(Number(v.toPrecision(6))) : "없음";
const closeTo = (a, b) => a === b || (finite(a) && finite(b) && Math.abs(a - b) <= 1e-9 * Math.max(Math.abs(a), Math.abs(b)));
// The server writes a force as a vector, so an angle comes back rounded and turned (270 as -90).
function sameForce(a, b) {
  const u = forceFromAngles(a.magnitude_N, a.azimuth_deg, a.elevation_deg), v = forceFromAngles(b.magnitude_N, b.azimuth_deg, b.elevation_deg);
  return Math.hypot(...u.map((c, i) => c - v[i])) <= 1e-5 * Math.max(Math.hypot(...u), Math.hypot(...v));
}
// form._plain: a number's digits written out: no exponent, no minus zero, a real minus sign.
function plain(v) {
  const s = String(v), [m, e] = s.split("e-"), out = e ? v.toFixed(Number(e) + (m.split(".")[1] || "").length) : s;
  return out === "-0" ? "0" : signText(out);
}
// form._force_words: `100 N, −z`; on no axis `150 N, x 106.1 y 0 z −106.1`, which always shows two parts.
function forceWords(v, more) {
  const size = Math.hypot(...v), text = `${plain(Number(size.toPrecision(6 + more)))} N`, on = [0, 1, 2].filter(i => v[i] !== 0);
  if (on.length < 2) return text + on.map(i => `, ${v[i] > 0 ? "+" : "\u2212"}${"xyz"[i]}`).join("");
  let places = Math.max(0, 3 - Math.floor(Math.log10(size)) + more), said;
  do said = v.map(c => plain(Number(c.toFixed(Math.min(100, places))))); while (said.filter(c => c !== "0").length < 2 && ++places <= 100);
  return `${text}, ${said.map((c, i) => `${"xyz"[i]} ${c}`).join(" ")}`;
}
// form._force_change: [was, now] of two force vectors, with as many digits as it takes to tell them apart.
export function forceChange(a, b) {
  let said;
  for (let more = 0; more < 13; more++) if ((said = [a, b].map(v => forceWords(v, more)))[0] !== said[1]) break;
  return said;
}
const vectorOf = f => forceFromAngles(f.magnitude_N, f.azimuth_deg, f.elevation_deg);
// The conditions of a form as [key, name, value, words, same?], only those its physics has: the
// server leaves the others out of the revision (form.py `_Apply`).
function conditions(f) {
  const out = [], put = (key, name, value, words, same = closeTo) => out.push([key, name, value, words, same]);
  const force = f.physics !== "conduction", heat = f.physics !== "elasticity";
  put("physics", "물리", f.physics, PHYSICS_KO[f.physics] || f.physics);
  for (const [k, v] of Object.entries(f.constraint)) put(`constraint.${k}`, changeName(`constraint.${k}`), v, short(v) + (k === "mass_g" ? " g" : ""));
  const loads = Object.entries(f.loads).filter(([, l]) => l.force ? force : heat);
  for (const [n, l] of loads) {
    put(`loads.${n}.region`, `하중 ${n} 영역`, l.region, regionLabel(l.region));
    if (l.force) {
      put(`loads.${n}.force_N`, `하중 ${n} 힘`, l.force, forceWords(vectorOf(l.force), 0), sameForce);
      put(`loads.${n}.plane`, `하중 ${n} 흔들림 평면`, l.plane || null, l.plane || "고정 방향");
    } else put(`loads.${n}.power_W`, `하중 ${n} 열량`, l.power_W, `${short(l.power_W)} W`);
  }
  if (loads.some(([, l]) => l.force && l.plane)) put("sigma_deg", "방향 σ", f.sigma_deg, `${short(f.sigma_deg)}°`);
  if (f.physics === "thermoelastic") put("delta_T_K", "균일 온도 차", f.delta_T_K, `${short(f.delta_T_K)} K`);
  const supports = f.supports.map(s => ({ region: s.region, fix: force ? s.fix : [], cooled: heat && !!s.cooled })).filter(s => s.fix.length || s.cooled);
  supports.forEach((s, i) => {
    put(`supports[${i}].region`, `지지 ${i + 1} 영역`, s.region, regionLabel(s.region));
    put(`supports[${i}].fix`, `지지 ${i + 1} 고정 축`, s.fix.join(" "), s.fix.join(" ") || "없음");
    put(`supports[${i}].cooled`, `지지 ${i + 1} 냉각`, s.cooled, s.cooled ? "켬" : "끔");
  });
  if (supports.some(s => s.cooled)) put("temperature_K", "냉각면 온도", f.temperature_K, `${short(f.temperature_K)} K`);
  return new Map(out.map(x => [x[0], x]));
}
// What `form` would change in `now`, the draft's form as the server gives it: [{name, from, to}].
// Empty when the two are the same conditions, however the server wrote them.
export function formDiff(now, form) {
  const a = conditions(now), b = conditions(form), out = [], whole = new Set();
  const row = k => /^(?:loads\.[^.]+|supports\[\d+\])/.exec(k);
  for (const [k, x] of new Map([...a, ...b])) {
    const was = a.get(k), to = b.get(k), part = row(k), id = part && part[0];
    if (was && to) {
      const [from, now] = x[4] === sameForce ? forceChange(vectorOf(was[2]), vectorOf(to[2])) : [was[3], to[3]];
      if (!x[4](was[2], to[2])) out.push({ name: x[1], from, to: now });
      continue;
    }
    // a load or a support only one of them has is one change, not one per field
    const one = id && ![...(was ? b : a).keys()].some(q => q.startsWith(id + "."));
    if (one && whole.has(id)) continue;
    if (one) whole.add(id);
    out.push(one ? { name: changeName(id), from: was ? "있음" : "없음", to: to ? "추가" : "지움" } : { name: x[1], from: was ? was[3] : "없음", to: to ? to[3] : "없음" });
  }
  const sited = new Set([...Object.values(form.loads), ...form.supports].map(x => x.region));
  for (const [n, to] of Object.entries(form.roles)) {
    const was = now.roles[n];
    // the server keeps the cells under a load or a support solid, whatever the form asked for
    if (was === undefined || was === to || (was === "keep_solid" && sited.has(n))) continue;
    out.push({ name: `${n} 역할`, from: ROLE_KO[was] || was, to: ROLE_KO[to] || to });
  }
  return out;
}
// ---- one draft in two windows ----------------------------------------------------------------------
// A form as the server gives it back once it was a revision: without what its physics or its loads and
// supports have no use for. The three forms of a comparison are brought to it first, so that what the
// server leaves out is never taken for a change somebody made.
function asServed(f) {
  const force = f.physics !== "conduction", heat = f.physics !== "elasticity";
  const loads = Object.fromEntries(Object.entries(f.loads).filter(([, l]) => l.force ? force : heat));
  const supports = f.supports.map(s => ({ ...s, fix: force ? s.fix : [], cooled: heat && !!s.cooled })).filter(s => s.fix.length || s.cooled);
  return JSON.parse(JSON.stringify({ ...f, loads, supports, delta_T_K: f.physics === "thermoelastic" ? f.delta_T_K : null,
    sigma_deg: Object.values(loads).some(l => l.force && l.plane) ? f.sigma_deg : null, temperature_K: supports.some(s => s.cooled) ? f.temperature_K : null }));
}
const loadWords = l => (l.force ? `${short(l.force.magnitude_N)} N, ${dirText(l.force.azimuth_deg, l.force.elevation_deg)}` : `${short(l.power_W)} W`) + ` (${regionLabel(l.region)})`;
const supportWords = s => [regionLabel(s.region), s.fix.length ? `${s.fix.join(" ")} 고정` : null, s.cooled ? "냉각" : null].filter(Boolean).join(", ");
const LOAD_PARTS = {
  region: ["영역", l => l.region, (l, v) => { l.region = v; }, regionLabel],
  size: ["크기", l => l.force.magnitude_N, (l, v) => { l.force.magnitude_N = v; }, v => `${short(v)} N`],
  dir: ["방향", l => [l.force.azimuth_deg, l.force.elevation_deg], (l, v) => { [l.force.azimuth_deg, l.force.elevation_deg] = v; }, v => dirText(...v),
    (a, b) => { const f = v => ({ magnitude_N: 1, azimuth_deg: v[0], elevation_deg: v[1] }); return sameForce(f(a), f(b)); }],
  plane: ["흔들림 평면", l => l.plane || null, (l, v) => { l.plane = v; }, v => v || "고정 방향"],
  power: ["열량", l => l.power_W, (l, v) => { l.power_W = v; }, v => `${short(v)} W`],
};
const SUPPORT_PARTS = {
  region: ["영역", s => s.region, (s, v) => { s.region = v; }, regionLabel],
  fix: ["고정 축", s => s.fix, (s, v) => { s.fix = v; }, v => v.join(" ") || "없음", sameValue],
  cooled: ["냉각", s => !!s.cooled, (s, v) => { s.cooled = v; }, v => v ? "켬" : "끔"],
};
const loadKeys = l => l.force ? ["region", "size", "dir", "plane"] : ["region", "power"];
const allSame = (parts, keys) => (a, b) => keys(a).join() === keys(b).join() && keys(a).every(k => (parts[k][4] || closeTo)(parts[k][1](a), parts[k][1](b)));
// One thing two windows may both change, by its key: how to read it in a form (undefined: not there),
// write it, compare it, name it and say its value. `field`: where the form shows it (fieldErrorTarget).
function partOf(key) {
  let m = /^loads\.([^.]+)(?:\.(\w+))?$/.exec(key);
  if (m && !m[2]) return { name: `하중 ${m[1]}`, field: key, get: f => f.loads[m[1]], same: allSame(LOAD_PARTS, loadKeys), words: loadWords,
    set: (f, v) => { if (v === undefined) delete f.loads[m[1]]; else f.loads[m[1]] = v; } };
  if (m) { const [n, get, set, words, same = closeTo] = LOAD_PARTS[m[2]], at = { size: ".force.magnitude_N", dir: "", power: ".power_W" }[m[2]];
    return { name: `하중 ${m[1]} ${n}`, field: `loads.${m[1]}${at ?? "." + m[2]}`, get: f => get(f.loads[m[1]]), set: (f, v) => set(f.loads[m[1]], v), same, words }; }
  m = /^supports\[(\d+)\](?:\.(\w+))?$/.exec(key);
  if (m && !m[2]) return { name: `지지 ${Number(m[1]) + 1}`, field: key, get: f => f.supports[m[1]] ?? undefined, same: allSame(SUPPORT_PARTS, () => Object.keys(SUPPORT_PARTS)), words: supportWords,
    set: (f, v) => { f.supports[m[1]] = v === undefined ? null : v; } };  // a hole until the comparison is through (noHoles)
  if (m) { const [n, get, set, words, same = closeTo] = SUPPORT_PARTS[m[2]];
    return { name: `지지 ${Number(m[1]) + 1} ${n}`, field: key, get: f => get(f.supports[m[1]]), set: (f, v) => set(f.supports[m[1]], v), same, words }; }
  m = /^(constraint|roles)\.(.+)$/.exec(key);
  if (m) return { name: changeName(key), field: key, get: f => f[m[1]][m[2]], set: (f, v) => { f[m[1]][m[2]] = v; }, same: closeTo,
    words: v => m[1] === "roles" ? ROLE_KO[v] || String(v) : short(v) + (m[2] === "mass_g" ? " g" : "") };
  const [name, words] = { physics: ["물리", v => PHYSICS_KO[v] || v], sigma_deg: ["방향 σ", v => v == null ? "없음" : `${short(v)}°`],
    temperature_K: ["냉각면 온도", v => v == null ? "없음" : `${short(v)} K`], delta_T_K: ["균일 온도 차", v => v == null ? "없음" : `${short(v)} K`] }[key];
  return { name, field: key, get: f => f[key], set: (f, v) => { f[key] = v; }, same: closeTo, words };
}
const samePart = (p, a, b) => a === undefined || b === undefined ? a === b : p.same(a, b);
const noHoles = f => { f.supports = Array.from(f.supports, s => s ?? null).filter(Boolean); return f; };
// What two windows made of one draft: `base`, the form both began with; `theirs`, the draft's latest
// revision; `ours`, the form of this window; `sent`, forms this window sent without learning whether they
// arrived, so that its own revision is not taken for another window's. -> {form, clashes}: `form` holds
// both windows' changes, and ours wherever both changed one thing differently; each such thing is a
// clash {key, field, name, theirs, mine}, for the reader to decide. A load or a support that one of the
// three does not have is compared as a whole; two different ones added under one name clash, too.
export function mergeForms(base, theirs, ours, sent = []) {
  const [b, t, m, ...past] = [base, theirs, ours, ...sent].map(asServed), out = JSON.parse(JSON.stringify(t)), clashes = [], keys = ["physics"];
  const union = pick => [...new Set([t, m, b].flatMap(f => Object.keys(pick(f))))];
  for (const k of union(f => f.constraint)) keys.push(`constraint.${k}`);
  const rows = (id, row, parts) => {
    const all = [b, t, m].map(row);
    keys.push(...(all.every(Boolean) && new Set(all.map(x => parts(x).join())).size === 1 ? parts(all[0]).map(p => `${id}.${p}`) : [id]));
  };
  for (const n of union(f => f.loads)) rows(`loads.${n}`, f => f.loads[n], loadKeys);
  for (let i = 0; i < Math.max(b.supports.length, t.supports.length, m.supports.length); i++) rows(`supports[${i}]`, f => f.supports[i], () => Object.keys(SUPPORT_PARTS));
  keys.push("sigma_deg", "temperature_K", "delta_T_K");
  const at = f => new Set([...Object.values(f.loads), ...f.supports].filter(Boolean).map(x => x.region)), sited = at(t);
  const solid = Object.keys(t.roles).filter(n => t.roles[n] === "keep_solid" && sited.has(n));  // the server's own doing, no window's
  for (const n of Object.keys(t.roles)) if (!solid.includes(n)) keys.push(`roles.${n}`);
  for (const key of keys) {
    const p = partOf(key), read = f => { try { return p.get(f); } catch (e) { return undefined; } };
    const [was, their, our] = [b, t, m].map(read);
    const moved = !samePart(p, was, their) && !past.some(f => samePart(p, read(f), their));
    if (moved && samePart(p, was, our)) continue;
    if (samePart(p, their, our)) continue;
    p.set(out, our);
    if (moved) clashes.push(key);
  }
  for (const n of solid) if (!at(out).has(n) && n in m.roles) out.roles[n] = m.roles[n];
  const open = openClashes(clashes, t, out);  // before the holes go: a key counts the supports of all three
  noHoles(out);
  // what one window's change made idle and the other's needs again
  if (out.sigma_deg == null && Object.values(out.loads).some(l => l.force && l.plane)) out.sigma_deg = m.sigma_deg ?? b.sigma_deg;
  if (out.temperature_K == null && out.supports.some(s => s.cooled)) out.temperature_K = m.temperature_K ?? b.temperature_K;
  return { form: out, clashes: open };
}
// The clashes of `keys` that still stand between the form and the other window's: a value made equal by
// hand, or by an undo, needs no decision any more.
export function openClashes(keys, theirs, form) {
  return keys.flatMap(key => {
    const p = partOf(key), read = f => { try { return p.get(f); } catch (e) { return undefined; } }, a = read(theirs), b = read(form);
    const say = v => v === undefined ? "없음" : p.words(v);
    return samePart(p, a, b) ? [] : [{ key, field: p.field, name: p.name, theirs: say(a), mine: say(b) }];
  });
}
// The form with the other window's value at `key`.
export function takeTheirs(form, theirs, key) {
  const out = JSON.parse(JSON.stringify(form)), p = partOf(key);
  try { p.set(out, JSON.parse(JSON.stringify({ v: p.get(theirs) })).v); }
  catch (e) { const row = partOf(key.replace(/\.\w+$/, "")); row.set(out, JSON.parse(JSON.stringify(row.get(theirs)))); }  // its row is gone from ours
  return noHoles(out);
}
// The other window's changes in one sentence; `list` as formDiff gives it.
export function movedText(list, most = 4) {
  const one = x => x.to === "추가" || x.to === "지움" ? `${x.name} ${x.to}` : `${x.name} ${x.from} → ${x.to}`;
  return `다른 창에서 바꾼 조건을 가져왔습니다: ${list.slice(0, most).map(one).join(", ")}${list.length > most ? ` 외 ${list.length - most}곳` : ""}.`;
}

// An edit this browser kept because it could not send it, against the draft as it is now: null when
// there is nothing left to do (it arrived after all, or cannot be read), else {changes, ok, moved, form}.
// record: {base: the revision it was made on, from: that revision's form, form, via}. `via` is the form of
// a request whose answer never came: when that one arrived, the revision it made is the edit's own.
// moved: the draft went on in another window; `form` then holds that window's changes and the edit's, and
// `changes` is all the edit would do to the draft, so nothing is written over unseen. A record without
// `from` (an older page's) may be offered only on the revision it was made on (ok).
export function keptEdit(record, draft) {
  try {
    const latest = Math.max(...draft.revisions.map(r => r.rev)), here = form => ({ changes: formDiff(draft.form, form), form });
    let got = here(record.form);
    if (!got.changes.length) return null;
    const ok = record.base === latest || (record.base + 1 === latest && !!record.via && !formDiff(draft.form, record.via).length);
    if (ok || !record.from) return { ...got, ok, moved: !ok };
    got = here(mergeForms(record.from, draft.form, record.form, record.via ? [record.via] : []).form);
    return got.changes.length ? { ...got, ok: true, moved: true } : null;
  } catch (e) { return null; }
}

// The run settings kept with a draft, as this browser stored them: each one only while it still reads
// as a setting, and the cap never above what one job may have now.
export function keptRun(record, maxUsd = MAX_USD) {
  const r = record && typeof record === "object" ? record : {}, ok = v => finite(v) && v > 0;
  return { h_mm: ok(r.h_mm) ? r.h_mm : null, max_iter: Number.isInteger(r.max_iter) && r.max_iter >= 1 && r.max_iter <= MAX_ITER ? r.max_iter : null,
    max_usd: ok(r.max_usd) ? Math.min(r.max_usd, finite(maxUsd) ? maxUsd : MAX_USD, MAX_USD) : null };
}

// ---- a slider's knob under a finger ----------------------------------------------------------------
// The value after the knob went dx px along a track of `span` px from `from`, on the slider's steps.
export function slideValue(from, dx, span, min, max, step) {
  const v = Math.min(max, Math.max(min, from + dx / span * (max - min)));
  return Math.min(max, round(min + Math.round((v - min) / step) * step, 6));
}
// Whether a finger moves the knob or the page: only a move that began on the knob and goes sideways.
export const slidesKnob = (off, dx, dy) => Math.abs(off) <= 24 && Math.abs(dx) >= 6 && Math.abs(dx) > Math.abs(dy);

// The forms of one draft since it was opened, for undo and redo. A step back is written as a new
// revision like any edit (revisions are never rewritten). `record` drops what was undone; the
// oldest of HISTORY_MAX steps falls off.
export const HISTORY_MAX = 100;
export function formHistory(first) {
  let states = [JSON.stringify(first)], i = 0;
  const at = n => { i = n; return JSON.parse(states[i]); };
  return {
    record(form) {
      const s = JSON.stringify(form);
      if (s === states[i]) return;
      states = [...states.slice(0, i + 1), s].slice(-HISTORY_MAX);
      i = states.length - 1;
    },
    undo: () => i > 0 ? at(i - 1) : null,
    redo: () => i < states.length - 1 ? at(i + 1) : null,
    canUndo: form => i > 0 || JSON.stringify(form) !== states[i],  // an edit not recorded yet counts
    canRedo: form => i < states.length - 1 && JSON.stringify(form) === states[i],
    // every step seen again through `fn` (another window's changes put into each), so that no step back
    // takes away what this window did not do; steps that became alike are one
    rebase(fn) {
      const next = [];
      let at = 0;
      states.forEach((s, n) => {
        const to = JSON.stringify(fn(JSON.parse(s)));
        if (next.at(-1) !== to) next.push(to);
        if (n === i) at = next.length - 1;
      });
      states = next;
      i = at;
    },
  };
}

// ---- the form's rows in the 3D view --------------------------------------------------------------
// scene.json names no load and no support, so a row is found by what the preview says of it: the
// number of nodes of its region, and for a force its direction. Several places may answer alike
// (four equal feet); all of them come back and the caller says so, never one picked by guess.
const place = rows => [...new Map(rows.map(r => [r.centroid.map(c => c.toFixed(3)).join(), r])).values()];
export function loadPlaces(load, seen, doc) {
  if (!load || !seen || !doc) return [];
  if (!load.force) return place((doc.heat || []).filter(q => q.nodes === seen.nodes));
  const { azimuth_deg: az, elevation_deg: el } = load.force, d = forceFromAngles(1, az, el);
  return place((doc.loads || []).filter(l => {
    const m = Math.hypot(...l.force);
    return l.nodes === seen.nodes && l.moment == null && m > 0
      && l.force.reduce((sum, c, i) => sum + c * d[i], 0) / m > 0.999;
  }));
}
export function supportPlaces(seen, count, doc) {
  if (!seen || !doc) return [];
  const all = [...(doc.supports || []), ...(doc.cooled || [])], same = all.filter(s => s.nodes === seen.nodes);
  return place(same.length ? same : count === 1 ? all : []);  // one support in several patches
}

// fn called once, `ms` after the last call, with that call's arguments; .cancel() drops a
// pending call.
export function debounce(fn, ms = 600) {
  let timer = null;
  const d = (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => { timer = null; fn(...args); }, ms);
  };
  d.cancel = () => { clearTimeout(timer); timer = null; };
  d.pending = () => timer !== null;
  return d;
}

// ---- read-only conditions ----------------------------------------------------------------------
// The preview's load kinds (cli.LOAD_KIND_NAMES) in Korean.
export const LOAD_KIND_KO = { force: "힘", power: "열원", uniform: "균일 온도 차", moment: "짝힘" };
export const loadKindName = kind => Object.hasOwn(LOAD_KIND_KO, kind) ? LOAD_KIND_KO[kind] : String(kind);

// One load of the preview's summary line, "tip 25": its name and nodes; a couple, which has no
// row in the form, also says what it is ("twist 짝힘 81").
export function previewLoadText(name, load) {
  return load && load.kind === "moment" ? `${name} ${LOAD_KIND_KO.moment} ${load.nodes}` : `${name} ${load.nodes}`;
}

// The draft's `locked` list (form.locked_conditions: a couple, a support that fixes some of its
// region's nodes, a free body) as a form section of text only, built with editor.js's `h`; null
// when the start has none. Nothing here is an input: the server carries these into every
// revision unchanged.
export function lockedSection(h, locked) {
  if (!Array.isArray(locked) || !locked.length) return null;
  return h("fieldset", { class: "sec", id: "f-locked" }, h("legend", null, "여기서 바꿀 수 없는 조건"),
    h("p", { class: "muted note" }, "출발점의 조건이 모든 판에 그대로 들어갑니다."),
    h("ul", { class: "locked" }, locked.map(x => h("li", { "data-field": String(x.field) }, String(x.text)))));
}

// The name of a load the form adds: the first free `load<i>`, never one the draft's or the start's
// loads use, nor a couple's (a read-only `loads.<name>`, which has no form row).
export function newLoadName(formLoads, startLoads, locked) {
  const couples = (Array.isArray(locked) ? locked : [])
    .map(x => /^loads\.(.+)$/.exec(String(x && x.field))).filter(Boolean).map(m => m[1]);
  const taken = new Set([...Object.keys(formLoads || {}), ...Object.keys(startLoads || {}), ...couples]);
  let i = 1;
  while (taken.has(`load${i}`)) i++;
  return `load${i}`;
}

// ---- the confirm window ------------------------------------------------------------------------
// The typing box opens once the window was read to its end (a 2 px slack for fractional zoom).
export function confirmUnlocked(scrollTop, clientHeight, scrollHeight) {
  return scrollTop + clientHeight >= scrollHeight - 2;
}

// The digits typed by hand: exactly the 8 hex digits after "sha256:" of the digest, case ignored
// (the server's check, confirm.py: typed.lower() == digest[7:15]).
export function typedOk(typed, digest) {
  return typeof typed === "string" && /^[0-9a-f]{8}$/i.test(typed)
    && typeof digest === "string" && /^sha256:[0-9a-f]{8}/.test(digest)
    && typed.toLowerCase() === digest.slice(7, 15);
}

// base64url without padding, the WebAuthn JSON encoding of every buffer.
export function b64url(buf) {
  const bytes = buf instanceof ArrayBuffer ? new Uint8Array(buf) : new Uint8Array(buf.buffer, buf.byteOffset, buf.byteLength);
  let s = "";
  for (const b of bytes) s += String.fromCharCode(b);
  return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}
export function fromB64url(text) {
  const s = atob(String(text).replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - text.length % 4) % 4));
  const out = new Uint8Array(s.length);
  for (let i = 0; i < s.length; i++) out[i] = s.charCodeAt(i);
  return out.buffer;
}

// The server's `publicKey` request options (JSON) as navigator.credentials.get wants them: the
// challenge and every allowed credential id as buffers, everything else as sent.
export function requestOptions(pk) {
  return {
    ...pk,
    challenge: fromB64url(pk.challenge),
    allowCredentials: (pk.allowCredentials || []).map(c => ({ ...c, id: fromB64url(c.id) })),
  };
}

// The server's `publicKey` creation options (JSON) as navigator.credentials.create wants them:
// the challenge, the user id and every excluded credential id as buffers.
export function creationOptions(pk) {
  return {
    ...pk,
    challenge: fromB64url(pk.challenge),
    user: { ...pk.user, id: fromB64url(pk.user.id) },
    excludeCredentials: (pk.excludeCredentials || []).map(c => ({ ...c, id: fromB64url(c.id) })),
  };
}

// A PublicKeyCredential as JSON: the browser's own toJSON() when it has one, else the same shape
// by hand (every buffer base64url), which the server's `webauthn` parses. An assertion (get())
// carries authenticatorData, signature and userHandle; a registration (create()) its
// attestationObject and transports.
export function credentialToJSON(cred) {
  if (cred && typeof cred.toJSON === "function") return cred.toJSON();
  const r = cred.response, buf = v => v == null ? null : b64url(v);
  const response = r.attestationObject
    ? { clientDataJSON: buf(r.clientDataJSON), attestationObject: buf(r.attestationObject),
        transports: typeof r.getTransports === "function" ? r.getTransports() : [] }
    : { clientDataJSON: buf(r.clientDataJSON), authenticatorData: buf(r.authenticatorData),
        signature: buf(r.signature), userHandle: buf(r.userHandle) };
  const out = {
    id: cred.id, rawId: b64url(cred.rawId), type: cred.type, response,
    clientExtensionResults: typeof cred.getClientExtensionResults === "function" ? cred.getClientExtensionResults() : {},
  };
  if (cred.authenticatorAttachment) out.authenticatorAttachment = cred.authenticatorAttachment;
  return out;
}

// ---- enrolment ---------------------------------------------------------------------------------
// When a device was enrolled, in the reader's local time ("—" when the server's time is not one).
// "12월 22일 10:55", as the other views say a full time.
const TIME = new Intl.DateTimeFormat("ko-KR", { month: "long", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
export const localTime = iso => { const t = Date.parse(iso); return Number.isFinite(t) ? TIME.format(t) : "—"; };
// The band the editor and the enrolment page show for BANNER_DAYS after a new enrolment.
export function newDeviceBand(devices, banner) {
  if (!banner || !Array.isArray(devices) || !devices.length) return null;
  const last = devices.reduce((a, d) => Date.parse(d.created_at) > Date.parse(a.created_at) ? d : a);
  return `새 패스키(${last.name})가 ${localTime(last.created_at)}에 등록되었습니다(7일 동안 알립니다). 직접 등록한 기기가 아니면 실행하지 말고 등록 파일을 확인하세요.`;
}
// What the device in the reader's hand confirms with, as it calls it, and a name to suggest for it.
// An iPad's browser says it is a Mac; a Mac has no touch screen.
export function thisDevice(ua, touchPoints = 0) {
  if (/Windows/.test(ua)) return { windows: true, unlock: "Windows Hello", name: "집 Windows PC" };
  const name = /iPhone/.test(ua) ? "내 iPhone" : /iPad/.test(ua) || (/Macintosh/.test(ua) && touchPoints > 1) ? "내 iPad"
    : /Android/.test(ua) ? (/Mobile/.test(ua) ? "내 Android 폰" : "내 Android 태블릿") : /Macintosh/.test(ua) ? "내 Mac" : "내 기기";
  return { windows: false, unlock: "이 기기의 잠금 해제(지문·얼굴·PIN)", name };
}
export const CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789";  // passkey.CODE_ALPHABET
// The code `python -m dashboard enroll` printed, read as the server reads it (passkey._normal:
// case, dashes and spaces ignored) and shown as XXXX-XXXX; null when it cannot be one.
export function enrollCode(text) {
  const s = String(text == null ? "" : text).trim().toUpperCase().replace(/[-\s]/g, "");
  if (s.length !== 8 || [...s].some(c => !CODE_ALPHABET.includes(c))) return null;
  return `${s.slice(0, 4)}-${s.slice(4)}`;
}

// ---- requests ----------------------------------------------------------------------------------
// askServer() (ask.js) for the editor and the enrolment page: never rejects, always ends ({limit: ms} in
// `init`, 20 s by default); a request that does not reach the dashboard (a restart, the tailnet dropping)
// answers {status: 0, offline: true}, which every caller shows as an error.
export const OFFLINE = "서버가 응답하지 않습니다.";
export const RETRY_MS = 3000;  // the editor and the enrolment page ask again after this long
export const everyText = ms => `${ms / 1000}초마다 다시 시도합니다.`;
export const PREVIEW_LIMIT_MS = 90000;  // preview.py stops a preview after 60 s; it may have waited for another's
export const request = (url, init) => globalThis.askServer(url, init);
export const getJson = url => request(url);
export const postJson = (url, data, init = {}) => request(url, { method: "POST", credentials: "same-origin",
  headers: { "content-type": "application/json" }, body: JSON.stringify(data), ...init });
// What the reader sees of a failed request: the server's Korean `error`, else the status. One that
// did not reach the dashboard says what follows: `next`, the caller's interval when it asks again by
// itself (everyText), else the reader's own turn.
export const refusal = (res, next = "연결을 확인하고 다시 눌러 주세요.") => res.offline ? `${OFFLINE} ${next}`
  : (res.body && typeof res.body.error === "string" ? res.body.error : null) || res.text || `서버가 오류로 답했습니다(HTTP ${res.status}).`;

// Whether the same request may succeed later as it is: anything but the server's judgement of what was
// sent (400, 422).
export const triesAgain = res => res.status !== 400 && res.status !== 422;
// No clear answer: what was asked for may have been done all the same.
export const maybeDone = res => !(res.status >= 400 && res.status < 500);
// The wait ended by its limit, not because nobody was there (ask.js, `raw`).
export const gaveUp = res => /^no answer in /.test(res.raw || "");
// A failure that is tried again: what happened, then when (`next`).
export const failureText = (res, next) => {
  const why = res.ok ? "서버의 답을 이해하지 못했습니다." : refusal(res, "").trim();
  return `${why}${/[.!?]$/.test(why) ? "" : "."} ${next}`;
};

// A failed preview's text: its Korean line, then (an engine refusal) the engine's own words.
export const previewErrorText = err => {
  const msg = err && typeof err.message === "string" && err.message ? err.message : "미리보기가 실패했습니다.";
  return err && typeof err.detail === "string" && err.detail ? `${msg}\n${err.detail}` : msg;
};

// ---- the job list ------------------------------------------------------------------------------
export const ACTIVE_JOB = new Set(["submitting", "running"]);

// "1분 12초": whole seconds, minutes and hours.
export function elapsedText(seconds) {
  const s = Math.max(0, Math.floor(Number(seconds) || 0));
  if (s < 60) return `${s}초`;
  if (s < 3600) return `${Math.floor(s / 60)}분` + (s % 60 ? ` ${s % 60}초` : "");
  const m = Math.floor(s % 3600 / 60);
  return `${Math.floor(s / 3600)}시간` + (m ? ` ${m}분` : "");
}

// What a job's amount is (`usd_from`, jobs.py), where it is not the runner's estimate.
const SPENT_WORD = { worst: "최대 비용", bill: "청구" };
// "비용은 추정" for the list's head while an amount in it is the runner's estimate, else "".
export const spentHead = jobs => jobs.some(j => j.usd_from === "runner") ? "비용은 추정" : "";

const usdText = v => `${Number(v).toFixed(3)} USD`;

// The status of a job row (GET jobs): {active, parts}. `word(label)` is media.js's word for a
// label, so this module holds no verdict word; `curve` is the run's /api/live/steps answer (or
// null), `nowMs` the clock. An active job: its state text (the server's, "진행 중 — 결과 아님"
// while running), step, J/J0, elapsed time and reserved money. A done job: its label ("unknown" when
// it has none), then its spend. Any other end (refused, failed, stopped, ...; `refused` ran to its
// end but its 0/1 design was refused, "0/1 거부 — 결과 아님"): its state text first, so
// no ended job but a done one opens with a label word, then the label (except a
// checkpoint-only folder's "running", which an ended job's state text already contradicts, and
// "unknown", which adds nothing to a state text that says 결과 아님), the spend (a worst case, a bill
// and the runner's incomplete line after a stop say so; the runner's own estimate is what the list's
// head says of all of them, spentHead); its reason, the server's (a failed job's
// names the exception its log ends with), comes as `why`, shown as text under the row.
export function jobStatus(job, word, curve, nowMs) {
  const parts = [], active = ACTIVE_JOB.has(job.state);
  const spend = () => {
    if (!finite(job.usd)) return;
    const what = [SPENT_WORD[job.usd_from], job.usd_from !== "worst" && job.complete === false && job.usd > 0 ? "일부만 기록됨" : null].filter(Boolean);
    parts.push(usdText(job.usd) + (what.length ? ` (${what.join(", ")})` : ""));
  };
  if (active) {
    parts.push(job.state_text || job.state);
    if (curve && Number.isInteger(curve.last_step)) parts.push(`반복 ${curve.last_step}`);
    const last = curve && curve.steps && curve.steps.length ? curve.steps[curve.steps.length - 1][1] : null;
    if (finite(last) && finite(curve.j0) && curve.j0 !== 0) parts.push(`J/J0 ${(last / curve.j0).toFixed(3)}`);
    const t0 = Date.parse(job.created_at);
    if (Number.isFinite(t0)) parts.push(`경과 ${elapsedText((nowMs - t0) / 1000)}`);
    if (finite(job.reserved_usd)) parts.push(`예약 ${usdText(job.reserved_usd)}`);
  } else if (job.state === "done") {
    parts.push(word(job.label && job.label !== "running" ? job.label : "unknown"));
    spend();
  } else {
    parts.push(job.state_text || job.state);
    const w = job.label && job.label !== "running" && job.label !== "unknown" ? word(job.label) : "";
    if (w && w !== parts[0]) parts.push(w);  // a refused design's label is its state
    spend();
    if (typeof job.reason === "string" && job.reason) return { active, parts, why: job.reason };
  }
  return { active, parts };
}

// A row's note after [중지] / [취소]: what the server answered (the job as it is now), never
// what was asked, so a queued job that started meanwhile reads stopped, not cancelled.
export function cancelNote(job) {
  if (job.state === "cancelled") return "취소했습니다.";
  if (job.stopping) return "중지를 요청했습니다. 30초 안에 멈추지 않으면 강제로 끝냅니다.";
  return `지금 상태: ${job.state_text || job.state}`;
}
