"""How tools/looser_solves.py counts work and judges (fixed before the evaluation runs)."""

import importlib.util
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("looser_solves", ROOT / "tools" / "looser_solves.py")
ls = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ls)
RULE = yaml.safe_load((ROOT / "experiments" / "looser_solves" / "rule.yaml").read_text())["rule"]


def docs(changes, work=0.5):
    """One pair per entry: the candidate's J change, or None where its cut is refused. The
    baseline's J alternates between 1.98 and 2.02: a start sd of about 1.1 %."""

    def run(J, w):
        return {"J": J, "work": w, "wall_s": w, "steps": 9, "kept": [1, 2]}

    J0 = [1.98 if i % 2 else 2.02 for i in range(len(changes))]
    return [{"runs": {"a": run(J, 100), "b": run(None if c is None else J * (1 + c),
                                                100 * work)}}
            for J, c in zip(J0, changes, strict=True)]  # fmt: skip


def verdict(*args, **kw):
    r = ls.judge(docs(*args, **kw), "a", "b", RULE)
    return r["passes_option"], r["passes_default"]


def test_the_rule_needs_less_work_and_a_bounded_loss():
    assert verdict([0.0] * 6) == (True, True)
    assert verdict([0.0] * 6, work=0.71) == (False, False)
    assert verdict([0.02] * 6) == (False, False)
    # the bound counts, not the mean: a noisy zero mean does not pass
    assert verdict([0.05, -0.05] * 3) == (False, False)
    assert verdict([0.0] * 5 + [None]) == (True, False)  # an extra refusal: never the default
    assert verdict([0.0] * 4 + [None]) == (False, False)  # too few pairs left


def test_quality_is_judged_against_the_start_to_start_spread():
    r = ls.judge(docs([0.0] * 7 + [0.02, -0.02]), "a", "b", RULE)
    assert r["J_start_sd"] == pytest.approx(0.0105, abs=3e-4)
    assert r["basin_changes"] == 2 and not r["indicative_only"]
    assert r["passes_option"] and r["J_change_95"][1] < r["J_start_sd"]
    assert ls.judge(docs([0.0] * 8), "a", "b", RULE)["indicative_only"]


def test_the_interval_is_the_paired_t_interval():
    r = ls.judge(docs([0.01, 0.02, 0.03]), "a", "b", RULE)
    half = 4.302653 * 0.01 / 3**0.5  # t(0.975, 2) x sd / sqrt(n)
    assert r["J_change_mean"] == pytest.approx(0.02)
    assert r["J_change_95"] == pytest.approx([0.02 - half, 0.02 + half], rel=1e-5)


def test_work_counts_every_solve_with_its_own_unknowns():
    assert ls.solve_work({"iters_sum": 7}, cells=10, dofs=3) == 210
    coupled = {"iters_sum": 7, "coupled": {"elastic": {"iters_sum": 7}, "thermal": {"iters_sum": 2},
                                           "adjoint": {"iters_sum": 1}}}  # fmt: skip
    assert ls.solve_work(coupled, cells=10, dofs=3) == 240
