"""The 실시간 view's cell selection (dashboard/web/live-geom.js, run under node) matches the
writer's layout (trabec.viz.live: uint8, C order, cell centres at origin + (i + 0.5) h): the
surface cells of the thresholded density, their count and their centres. Skipped without node."""

import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
from scipy import ndimage

from trabec.viz.grid import GridMeta
from trabec.viz.live import quantise

ROOT = Path(__file__).resolve().parents[2]
GEOM = ROOT / "dashboard" / "web" / "live-geom.js"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="needs node")

RUNNER = """
const L = await import(process.argv[2]);
const a = JSON.parse(require("fs").readFileSync(process.argv[3], "utf8"));
const rho = Uint8Array.from(a.rho);
const idx = Array.from(L.surfaceCells(rho, a.grid.shape, a.t));
let bad = null;
try { L.surfaceCells(rho.slice(1), a.grid.shape, a.t); } catch (e) { bad = e.message; }
const centres = idx.slice(0, 5).map(q => L.cellCentre(q, a.grid));
console.log(JSON.stringify({ idx, count: L.countAbove(rho, a.t), centres, box: L.gridBox(a.grid),
  bad }));
"""


def run_js(rho: bytes, grid: dict, t: float, tmp_path: Path) -> dict:
    data = tmp_path / "a.json"
    data.write_text(json.dumps({"rho": list(rho), "grid": grid, "t": t}))
    script = tmp_path / "run.cjs"
    script.write_text(f"(async () => {{ {RUNNER} }})();")
    out = subprocess.run([NODE, str(script), GEOM.as_uri(), str(data)], capture_output=True,
                         text=True, timeout=60)  # fmt: skip
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@pytest.mark.parametrize("t", [0.5, 0.2, 0.9])
def test_surface_cells_match_numpy(tmp_path, t):
    g = GridMeta((7, 5, 6), 2.5, (1.0, -3.0, 0.5))
    x, y, z = np.meshgrid(*(np.arange(n) for n in g.shape), indexing="ij")
    rho = np.clip(1.2 - 0.25 * np.sqrt((x - 3) ** 2 + (y - 2) ** 2 + (z - 2.5) ** 2), 0, 1)
    data = quantise(rho)
    q = np.frombuffer(data, np.uint8).reshape(g.shape)
    on = q >= t * 255
    inner = ndimage.binary_erosion(on, ndimage.generate_binary_structure(3, 1), border_value=0)
    want = np.flatnonzero((on & ~inner).ravel())
    grid = {"shape": list(g.shape), "h_mm": g.h, "origin_mm": list(g.origin)}
    got = run_js(data, grid, t, tmp_path)
    assert got["idx"] == want.tolist() and got["count"] == int(on.sum())
    assert len(want) < on.sum() or t == 0.9  # interior cells are skipped
    for k, c in zip(want[:5], got["centres"], strict=True):
        i, j, kk = np.unravel_index(k, g.shape)
        np.testing.assert_allclose(c, np.asarray(g.origin) + (np.array([i, j, kk]) + 0.5) * g.h)
    np.testing.assert_allclose(got["box"], g.extent)
    assert "격자" in got["bad"]
