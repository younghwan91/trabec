// Pure helpers of the 실시간 view (no DOM, no three.js; tests/dashboard/test_live_js.py runs them
// under node): which grid cells to draw from a live frame's density. The density is one uint8 per
// cell, round(255 rho), C order (x slowest), as trabec.viz.live writes it; cell (i, j, k) is
// centred at origin + (i + 0.5, j + 0.5, k + 0.5) h.

// Cells at or above `threshold` (0-1) with at least one of their six neighbours below it or
// outside the grid: the visible surface of the thresholded shape (interior cells are hidden by
// it, so they are not drawn). Returns an Int32Array of flat cell indices, ascending (its own
// copy; the full-grid scratch buffer is kept between calls).
let SCRATCH = null;
export function surfaceCells(rho, shape, threshold) {
  const [nx, ny, nz] = shape, n = nx * ny * nz;
  if (!rho || rho.length !== n) throw new Error(`밀도 칸 수가 격자 ${nx}×${ny}×${nz} 와 맞지 않습니다.`);
  const cut = threshold * 255, sx = ny * nz, sy = nz;
  const on = idx => rho[idx] >= cut;
  if (!SCRATCH || SCRATCH.length < n) SCRATCH = new Int32Array(n);  // reused across frames
  const out = SCRATCH;
  let m = 0;
  for (let i = 0; i < nx; i++) for (let j = 0; j < ny; j++) for (let k = 0; k < nz; k++) {
    const idx = i * sx + j * sy + k;
    if (!on(idx)) continue;
    if (i === 0 || i === nx - 1 || j === 0 || j === ny - 1 || k === 0 || k === nz - 1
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
