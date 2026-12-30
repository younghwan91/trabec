// The part as cells, and which of them a line of sight meets: what a press on the 3D view means. No DOM;
// tests/dashboard/studio/test_page_js.py runs it in node. A cell is [i, j, k]; a body is
// {shape, h, origin, full}, `full` one byte per cell (z fastest), 1 where the part is.

const PATCH = 0.2;  // a press without a drag marks this share of the part's shorter side

// The body of a scene view: every cell that is not among `empty` (indexes).
export function bodyOf(grid, empty) {
  const [nx, ny, nz] = grid.shape, full = new Uint8Array(nx * ny * nz).fill(1);
  for (const i of empty) full[i] = 0;
  return { shape: grid.shape, h: grid.h, origin: grid.origin, full };
}
const inside = ({ shape }, c) => c.every((v, a) => v >= 0 && v < shape[a]);
const isFull = (b, c) => inside(b, c) && b.full[(c[0] * b.shape[1] + c[1]) * b.shape[2] + c[2]] === 1;

// The first cell of the part on the line from `from` along `dir`: {cell, axis, sign}, the last two being the
// side it is met on (axis 2 and sign 1: from above); null when the line misses.
export function hit(body, from, dir) {
  const { shape, h, origin } = body;
  let near = 0, far = Infinity, axis = -1;
  for (let a = 0; a < 3; a++) {
    const lo = origin[a], hi = lo + shape[a] * h;
    if (Math.abs(dir[a]) < 1e-12) { if (from[a] < lo || from[a] > hi) return null; continue; }
    const s = (lo - from[a]) / dir[a], e = (hi - from[a]) / dir[a];
    if (Math.min(s, e) > near) { near = Math.min(s, e); axis = a; }
    far = Math.min(far, Math.max(s, e));
  }
  if (near > far || axis < 0) return null;  // beside the grid, or seen from inside it
  const step = dir.map(Math.sign), cell = [0, 1, 2].map(a => Math.min(shape[a] - 1, Math.max(0, Math.floor((from[a] + near * dir[a] - origin[a]) / h + (a === axis ? 0.5 * step[a] : 0)))));
  const next = cell.map((c, a) => step[a] ? (origin[a] + (c + (step[a] > 0 ? 1 : 0)) * h - from[a]) / dir[a] : Infinity);
  while (inside(body, cell)) {
    if (isFull(body, cell)) return { cell, axis, sign: -step[axis] };
    axis = next.indexOf(Math.min(...next));
    cell[axis] += step[axis];
    next[axis] += h / Math.abs(dir[axis]);
  }
  return null;
}

// Where the line meets the side that `start` was met on, as a cell of the same layer, kept inside the grid.
export function onLayer(body, start, from, dir) {
  const { shape, h, origin } = body, { cell, axis, sign } = start;
  const t = (origin[axis] + (cell[axis] + (sign > 0 ? 1 : 0)) * h - from[axis]) / dir[axis];
  if (!(t > 0) || !Number.isFinite(t)) return null;
  return cell.map((c, a) => a === axis ? c : Math.min(shape[a] - 1, Math.max(0, Math.floor((from[a] + t * dir[a] - origin[a]) / h))));
}

const tidy = v => Number(v.toFixed(4));
// The area from cell `a` to cell `b` of the layer that `start` was met on. `bounds`: the part's own corners,
// which the last cells may pass. On an outer side of a box it is a patch of that side; elsewhere two cells deep.
export function areaOf(body, start, a, b, bounds, box) {
  const { shape, h, origin } = body, { axis, sign, cell } = start;
  const low = a.map((v, k) => Math.min(v, b[k])), high = a.map((v, k) => Math.max(v, b[k]));
  const face = box && cell[axis] === (sign > 0 ? shape[axis] - 1 : 0);
  if (!face) { if (sign > 0) low[axis] = Math.max(0, cell[axis] - 1); else high[axis] = Math.min(shape[axis] - 1, cell[axis] + 1); }
  else [low[axis], high[axis]] = [0, shape[axis] - 1];
  return { face: face ? (sign > 0 ? "+" : "-") + "xyz"[axis] : null,
    min_mm: low.map((v, k) => tidy(v === 0 ? bounds[0][k] : origin[k] + v * h)), max_mm: high.map((v, k) => tidy(v === shape[k] - 1 ? bounds[1][k] : origin[k] + (v + 1) * h)) };
}
// The two cells a press without a drag marks: a patch round the cell that was met.
export function patch(body, start) {
  const sides = body.shape.filter((_, a) => a !== start.axis), r = Math.max(0, Math.round((PATCH * Math.min(...sides) - 1) / 2));
  const to = d => start.cell.map((c, a) => a === start.axis ? c : Math.min(body.shape[a] - 1, Math.max(0, c + d)));
  return [to(-r), to(r)];
}

// How far along the line it enters the box `lo` to `hi`, null when it misses it.
export function enters(lo, hi, from, dir) {
  let near = -Infinity, far = Infinity;
  for (let a = 0; a < 3; a++) {
    if (Math.abs(dir[a]) < 1e-12) { if (from[a] < lo[a] || from[a] > hi[a]) return null; continue; }
    const s = (lo[a] - from[a]) / dir[a], e = (hi[a] - from[a]) / dir[a];
    [near, far] = [Math.max(near, Math.min(s, e)), Math.min(far, Math.max(s, e))];
  }
  return near <= far && far > 0 ? Math.max(0, near) : null;
}
// How far along the line the part begins; Infinity when it is missed.
export function reach(body, from, dir) {
  const met = hit(body, from, dir);
  return met ? (body.origin[met.axis] + (met.cell[met.axis] + (met.sign > 0 ? 1 : 0)) * body.h - from[met.axis]) / dir[met.axis] : Infinity;
}

// The part's surface as quads: {position, normal}, 18 numbers for each side of a cell that nothing covers.
export function skin(body) {
  const { shape: [nx, ny, nz], h, origin } = body, position = [], normal = [];
  const cell = [0, 0, 0];
  for (cell[0] = 0; cell[0] < nx; cell[0]++) for (cell[1] = 0; cell[1] < ny; cell[1]++) for (cell[2] = 0; cell[2] < nz; cell[2]++) {
    if (!isFull(body, cell)) continue;
    for (let a = 0; a < 3; a++) for (const s of [1, -1]) {
      cell[a] += s;
      const covered = isFull(body, cell);
      cell[a] -= s;
      if (covered) continue;
      const u = (a + 1) % 3, v = (a + 2) % 3;
      for (const [p, q] of s > 0 ? [[0, 0], [1, 0], [1, 1], [0, 0], [1, 1], [0, 1]] : [[0, 0], [1, 1], [1, 0], [0, 0], [0, 1], [1, 1]]) {
        const at = [0, 0, 0], n = [0, 0, 0];
        at[a] = origin[a] + (cell[a] + (s > 0 ? 1 : 0)) * h;
        at[u] = origin[u] + (cell[u] + p) * h;
        at[v] = origin[v] + (cell[v] + q) * h;
        n[a] = s;
        position.push(...at);
        normal.push(...n);
      }
    }
  }
  return { position, normal };
}
