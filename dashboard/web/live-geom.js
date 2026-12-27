// Pure helpers of the 3D view (no DOM, no three.js; tests/dashboard/test_live_js.py runs them
// under node): whether this machine turns a shape quickly enough (Pace, at the end), and for the
// 실시간 view which grid cells to draw from a live frame's density. The density is one uint8 per
// cell, round(255 rho), C order (x slowest), as trabec.viz.live writes it; cell (i, j, k) is
// centred at origin + (i + 0.5, j + 0.5, k + 0.5) h.

import { W } from "./viewer-words.js";

// Cells at or above `threshold` (0-1) with at least one of their six neighbours below it or
// outside the grid: the visible surface of the thresholded shape (interior cells are hidden by
// it, so they are not drawn). Returns an Int32Array of flat cell indices, ascending (its own
// copy; the full-grid scratch buffer is kept between calls). `cut` = {axis, from, to} leaves only
// that slab of cells: the section's face is then the cells themselves, in the colour of their density.
let SCRATCH = null;
export function surfaceCells(rho, shape, threshold, cut = null) {
  const [nx, ny, nz] = shape, n = nx * ny * nz;
  if (!rho || rho.length !== n) throw new Error(W.gridMismatch(rho ? rho.length : 0, `${nx}×${ny}×${nz}`, n));
  const min = threshold * 255, sx = ny * nz, sy = nz;
  const on = idx => rho[idx] >= min;
  const lo = [0, 0, 0], hi = [nx, ny, nz];
  if (cut) { lo[cut.axis] = cut.from; hi[cut.axis] = cut.to; }
  if (!SCRATCH || SCRATCH.length < n) SCRATCH = new Int32Array(n);  // reused across frames
  const out = SCRATCH;
  let m = 0;
  for (let i = lo[0]; i < hi[0]; i++) for (let j = lo[1]; j < hi[1]; j++) for (let k = lo[2]; k < hi[2]; k++) {
    const idx = i * sx + j * sy + k;
    if (!on(idx)) continue;
    if (i === lo[0] || i === hi[0] - 1 || j === lo[1] || j === hi[1] - 1 || k === lo[2] || k === hi[2] - 1
      || !on(idx - sx) || !on(idx + sx) || !on(idx - sy) || !on(idx + sy) || !on(idx - 1) || !on(idx + 1)) out[m++] = idx;
  }
  return out.slice(0, m);
}

// Cells at or above `threshold`, all of them (the count the page shows next to the slider).
export function countAbove(rho, threshold) {
  const cut = threshold * 255;
  let c = 0;
  for (let q = 0; q < rho.length; q++) if (rho[q] >= cut) c++;
  return c;
}

// [x, y, z] in mm of the centre of flat cell `idx`.
export function cellCentre(idx, grid) {
  const [, ny, nz] = grid.shape, h = grid.h_mm, o = grid.origin_mm;
  const i = Math.floor(idx / (ny * nz)), j = Math.floor(idx / nz) % ny, k = idx % nz;
  return [o[0] + (i + 0.5) * h, o[1] + (j + 0.5) * h, o[2] + (k + 0.5) * h];
}

// [lo, hi] corners of the grid in mm.
export function gridBox(grid) {
  const o = grid.origin_mm, h = grid.h_mm;
  return [o.slice(), o.map((v, a) => v + grid.shape[a] * h)];
}

// Whether the view is turned with everything on, or without shadow and smoothing and with fewer pixels until it
// stands still. Judged by what the frames cost here, never by the name of the graphics: `level` 0 is everything, and
// each further one halves the pixels a side once more. It takes three frames in a row over SLOW_MS to give something
// up (over WORSE_MS to give up more: a coarse picture must be worth it), so that a hiccup on a quick machine changes
// nothing, and three pictures at rest, drawn with everything, under QUICK_MS to have it back at the next turn:
// between the two limits it stays as it is.
export const SLOW_MS = 60, WORSE_MS = 100, QUICK_MS = 35, IN_A_ROW = 3;
export class Pace {
  constructor(levels = 2) { this.levels = levels; this.level = 0; this.over = 0; this.under = 0; }
  turned(ms) {  // a frame while turning, drawn at this.level
    this.over = ms > (this.level ? WORSE_MS : SLOW_MS) ? this.over + 1 : 0;
    if (this.over < IN_A_ROW) return;
    this.over = 0;
    this.level = Math.min(this.levels, this.level + 1);
  }
  rested(ms) {  // the picture at rest after a turn that gave something up
    this.over = 0;
    this.under = ms < QUICK_MS ? this.under + 1 : 0;
    if (this.under < IN_A_ROW) return;
    this.under = 0;
    this.level = 0;
  }
}
