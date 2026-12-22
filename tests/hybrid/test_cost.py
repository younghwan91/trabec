"""Charged time: the FEM work model and the post-hoc price of a run (P0.5 plan, Task 2)."""

from pathlib import Path

import numpy as np
import pytest

from trabec.examples import load_problem
from trabec.hybrid.cost import (
    RunCost,
    WorkModel,
    fem_seconds,
    fit_work_model,
    measure_samples,
    price,
)

CANTILEVER = Path(__file__).resolve().parents[2] / "problems" / "cantilever.yaml"


def model(setup=0.5, loop=0.005, rhs=0.01, check=0.02, sens=0.1):
    return WorkModel("p", "mg", 1, setup, loop, rhs, check, sens, 0.03, 0.0)


def test_fem_seconds_formula():
    info = {"iters_max": 40, "iters_sum": 100, "true_res_evals_sum": 10}
    assert fem_seconds(info, model()) == pytest.approx(0.5 + 0.2 + 1 + 0.2 + 0.1)


def test_fem_seconds_needs_the_solver_statistics():
    with pytest.raises(KeyError, match="iters_sum"):
        fem_seconds({"iters_max": 4, "true_res_evals_sum": 10}, model())
    with pytest.raises(KeyError, match="iters_max"):
        fem_seconds({"iters_sum": 4, "true_res_evals_sum": 10}, model())


def _synthetic(n=30, noise=0.02, seed=0):
    rng = np.random.default_rng(seed)
    setup, loop, it, tr, sens = 0.4, 0.01, 0.003, 0.008, 0.12
    samples = []
    for _ in range(n):
        loops = int(rng.integers(20, 500))
        iters = loops * int(rng.integers(1, 18))  # 1..17 right-hand sides live on average
        checks = int(rng.integers(5, 200))
        s = float(sens * (1 + noise * rng.standard_normal()))
        solve = setup + loops * loop + iters * it + checks * tr
        wall = solve * (1 + noise * rng.standard_normal()) + s
        counts = {"iters_max": loops, "iters_sum": iters, "true_res_evals_sum": checks}
        seconds = {"solve": wall - s, "sensitivity": s}
        samples.append({**counts, "seconds": seconds, "wall_s": wall})
    return samples, (setup, loop, it, tr, sens)


def test_fit_recovers_synthetic_coefficients():
    samples, (setup, loop, it, tr, sens) = _synthetic()
    m = fit_work_model(samples, problem_key="p", precond="mg", threads=1, overhead_s=0.03)
    for got, want in ((m.setup_s, setup), (m.loop_iter_s, loop), (m.rhs_iter_s, it),
                      (m.true_res_s, tr), (m.sensitivity_s, sens)):  # fmt: skip
        assert got == pytest.approx(want, rel=0.05)
    assert m.heldout_rel_err_max < 0.05
    assert (m.problem_key, m.precond, m.threads, m.overhead_s) == ("p", "mg", 1, 0.03)


def test_fit_reports_the_heldout_error_of_a_wrong_model():
    # wall time quadratic in iterations: a linear model cannot hold it out within 15 %
    counts = [
        {"iters_max": i, "iters_sum": 2 * i, "true_res_evals_sum": 10} for i in range(10, 3000, 100)
    ]
    samples = [{**c, "seconds": {"sensitivity": 0.0}, "wall_s": 1e-6 * c["iters_max"] ** 2 + 0.01}
               for c in counts]  # fmt: skip
    m = fit_work_model(samples, problem_key="p", precond="jacobi", threads=1, overhead_s=0.0)
    assert m.heldout_rel_err_max > 0.15


def test_fit_needs_enough_samples():
    samples, _ = _synthetic(n=5)
    with pytest.raises(ValueError, match="samples"):
        fit_work_model(samples, problem_key="p", precond="mg", threads=1, overhead_s=0.0)


def test_price_is_linear_in_q_and_zero_q_is_fem_plus_overhead():
    c = RunCost(100, 20, 100, 20, 40.0, 3.0)
    assert price(c, q=0.0, t_ref=2.0, finetune_cost=0.0) == pytest.approx(43.0)
    assert price(c, q=0.1, t_ref=2.0, finetune_cost=0.0) == pytest.approx(43.0 + 20.0)
    assert price(c, q=0.1, t_ref=2.0, finetune_cost=0.1) == pytest.approx(43.0 + 20.0 + 4.0)


def test_price_refuses_negative_terms():
    with pytest.raises(ValueError, match="q"):
        price(RunCost(1, 1, 1, 1, 1.0, 0.0), q=-0.1, t_ref=1.0, finetune_cost=0.0)


@pytest.mark.slow
def test_model_predicts_heldout_solves_on_the_cantilever():
    samples, o = measure_samples(load_problem(CANTILEVER), "jacobi", n=12, repeats=3)
    assert len(samples) == 12 and o > 0.0
    assert {s["tol"] for s in samples} == {1e-2, 1e-5}
    assert {s["warm_start"] for s in samples} == {True, False}
    m = fit_work_model(samples, problem_key="c", precond="jacobi", threads=1, overhead_s=o)
    print(f"work model held-out relative error {m.heldout_rel_err_max:.4f}: {m}")  # the record
    assert m.heldout_rel_err_max < 0.15
