"""How tools/direct_measure.py decides "faster" (fixed before the timed runs)."""

import importlib.util
from pathlib import Path

import pytest

PATH = Path(__file__).resolve().parents[2] / "tools" / "direct_measure.py"
spec = importlib.util.spec_from_file_location("direct_measure", PATH)
dm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dm)


def run(method, wall, J, converged=True):
    return {"method": method, "wall_s": wall, "J_fem_check": J, "converged": converged,
            "fem_solves": 9, "steps": 9}  # fmt: skip


def test_the_baseline_is_the_fastest_member_that_meets_the_quality():
    runs = [run("tuned-mg", 10, 1.0), run("loose", 6, 1.005), run("looser", 3, 1.05),
            run("coarse-to-fine", 1, 1.0, converged=False), run("hybrid", 4, 1.006)]  # fmt: skip
    r = dm.compare(runs, 0.01)
    assert r["baseline"] == "loose" and r["ratio"] == pytest.approx(1.5) and r["faster"]


@pytest.mark.parametrize("hybrid", [run("hybrid", 4, 1.02), run("hybrid", 4, None),
                                    run("hybrid", 4, 1.0, converged=False),
                                    run("hybrid", 11, 1.0)])  # fmt: skip
def test_a_worse_refused_unfinished_or_slower_hybrid_is_not_faster(hybrid):
    r = dm.compare([run("tuned-mg", 10, 1.0), hybrid], 0.01)
    assert not r["faster"]
    assert dm.payback(100.0, [r]) is None


def test_payback_counts_runs_until_the_training_is_repaid():
    r = dm.compare([run("tuned-mg", 10, 1.0), run("hybrid", 5, 1.0)], 0.01)
    assert dm.payback(100.0, [r]) == pytest.approx(20.0)


def test_calibration_prefers_quality_then_fewer_fem_solves():
    def hyb(warmup, J, fem):
        return {
            **run("hybrid", 1, J),
            "key": "a",
            "loop": {"warmup_fem": warmup},
            "fem_solves": fem,
        }

    runs = [{**run("loose", 9, 1.0), "key": "a"}, hyb(5, 1.07, 20), hyb(20, 1.0, 60),
            hyb(40, 1.005, 50)]  # fmt: skip
    assert [r["loop"]["warmup_fem"] for r in dm.choose(runs, 0.01)] == [40, 20, 5]
