"""A whole run on a non-drone problem through the generic interface only.

Runs in a fresh interpreter so `sys.modules` shows what the run imported: the generic modules
(problem, topopt, fem, report) must not pull in the drone example.
"""

import subprocess
import sys
from pathlib import Path

import pytest

CANTILEVER = Path(__file__).resolve().parents[1] / "problems" / "cantilever.yaml"

SCRIPT = r"""
import math
import sys
from pathlib import Path

import pytest

from trabec.examples import load_problem
from trabec.report.export import check_printable, to_mesh
from trabec.topopt.optimize import (
    DesignRefused,
    FemEvaluator,
    OptConfig,
    binarize,
    evaluate_binary,
    optimize,
)

p = load_problem(Path(sys.argv[1]))
early = {}


def keep_step_10(session, row):
    if row["iteration"] == 9:
        early["rho"] = session.rho


ev = FemEvaluator(p.domain, p.basis, p.cases, p.settings)
cfg = OptConfig(max_iter=60)
r = optimize(p.domain, p.settings, ev, cfg, callback=keep_step_10, penalties=p.penalties)
assert len(r.history) == 60, len(r.history)
assert r.history[-1]["J"] < r.history[0]["J"], (r.history[0]["J"], r.history[-1]["J"])

# the run is deterministic: after 10 steps (beta 1, grey) the binarized design is split in two,
# and without the void a disconnected design has no compliance, so it is refused
design10 = binarize(early["rho"], p.domain, p.settings.volume_fraction)
with pytest.raises(DesignRefused, match="not connected"):
    evaluate_binary(design10, p.domain, p.basis, p.cases, p.settings)

# after 60 steps (the first connected design comes at step 41) it is one printable part
design = binarize(r.rho, p.domain, p.settings.volume_fraction)
check = check_printable(design, p.anchors, to_mesh(design.double(), p.domain))
assert check.ok, check
out = evaluate_binary(design, p.domain, p.basis, p.cases, p.settings)
assert math.isfinite(out["overall"]["J"]) and out["overall"]["J"] > 0.0, out["overall"]
assert out["void"] == "removed" and out["connectivity"]["connected"]
assert out["floating_cells_removed"] == 0
assert abs(out["volume_fraction"] - p.settings.volume_fraction) < 1e-3, out["volume_fraction"]

loaded = sorted(m for m in sys.modules if m.startswith("trabec.examples.drone_frame"))
assert "trabec.examples.drone_frame" not in sys.modules, loaded
print("ok", p.name, out["overall"]["J"])
"""


def test_a_generic_problem_runs_without_the_drone_example():
    if not CANTILEVER.exists():
        pytest.skip(f"{CANTILEVER.name} is not in problems/ yet (it lands with the second example)")
    out = subprocess.run(
        [sys.executable, "-c", SCRIPT, str(CANTILEVER)],
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert out.returncode == 0, out.stdout + out.stderr
    assert out.stdout.startswith("ok ")
