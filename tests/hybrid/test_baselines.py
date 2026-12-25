"""The strongest FEM baseline family (P0.5 plan, Task 5)."""

import math
from dataclasses import replace
from functools import cache
from pathlib import Path

import pytest
import torch

from trabec.examples import load_problem
from trabec.hybrid import baselines
from trabec.hybrid.baselines import (
    BASELINE_FAMILY,
    BaselineInfeasible,
    BaselineResult,
    BaselineSpec,
    J_ref_cold,
    best_final,
    charged_seconds,
    cold_start,
    cost_to_quality,
    cost_until,
    run_baseline,
    strongest,
    time_to_quality,
    with_jacobi,
    work_key,
)
from trabec.hybrid.cost import RunCost, WorkModel, fem_seconds, price
from trabec.hybrid.speedup import decompose, transfer
from trabec.topopt.optimize import OptConfig

CANTILEVER = Path(__file__).resolve().parents[2] / "problems" / "cantilever.yaml"


@cache
def cantilever_at(h_mm: float):
    return load_problem(CANTILEVER, h_mm=h_mm)


def model(precond: str, scale: float = 1.0) -> WorkModel:
    # synthetic coefficients: charged seconds follow the solver counts, not this host's clock
    return WorkModel("cantilever", precond, 1, 0.01 * scale, 1e-3 * scale, 5e-4 * scale,
                     1e-3 * scale, 2e-3 * scale, 3e-3 * scale, 0.0)  # fmt: skip


WORK = {work_key(pc, h): model(pc, s) for pc in ("mg", "jacobi")
        for h, s in ((2.5, 1.0), (5.0, 0.125), (3.0, 0.6), (6.0, 0.08))}  # fmt: skip


def fake_result(checkpoints, converged_time, final_J_bin, *, converged=True, name="b",
                coarse_factor=1):  # fmt: skip
    spec = BaselineSpec(name, "mg", ((0, 1e-2),), coarse_factor=coarse_factor)
    cost = RunCost(20, 20, 0, 0, converged_time - 2.0, 2.0)
    return BaselineResult(spec, [], 19 if converged else None, 0, cost, checkpoints,
                          torch.zeros(1, dtype=torch.bool), final_J_bin, 1.0)  # fmt: skip


def test_time_to_quality_takes_the_earlier_of_stop_and_checkpoint():
    r = fake_result(checkpoints=[(5, 10.0, 130.0), (10, 20.0, 101.0), (15, 30.0, 100.5)],
                    converged_time=40.0, final_J_bin=100.0)  # fmt: skip
    assert time_to_quality(r, 102.0) == 20.0 and time_to_quality(r, 99.0) == math.inf
    assert time_to_quality(r, 100.2) == 40.0  # only the stop meets it


def test_an_unconverged_stop_never_counts():
    r = fake_result([(5, 10.0, 130.0)], 40.0, 100.0, converged=False)
    assert time_to_quality(r, 102.0) == math.inf


def test_disconnected_checkpoints_never_count():
    r = fake_result([(5, 10.0, None), (10, 20.0, 101.0)], 40.0, None)
    assert time_to_quality(r, 1e9) == 20.0


def test_strongest_uses_the_lowest_final_quality_as_reference():
    fast_but_worse = fake_result([(5, 10.0, 101.5)], 30.0, 101.5, name="fast_but_worse")
    slow_but_best = fake_result([(5, 50.0, 120.0)], 60.0, 100.0, name="slow_but_best")
    name, t, J_ref = strongest([fast_but_worse, slow_but_best], 0.02)
    assert J_ref == slow_but_best.final_J_bin and name == "fast_but_worse"  # it meets 1.02 J_ref
    assert t == 10.0
    name, t, _ = strongest([fast_but_worse, slow_but_best], 0.01)  # 101.5 misses 101.0
    assert (name, t) == ("slow_but_best", 60.0)


def test_strongest_needs_a_final_quality():
    with pytest.raises(ValueError, match="final J_bin"):
        strongest([fake_result([], 30.0, None)], 0.02)


def test_J_ref_comes_from_the_cold_start_members_only():
    # controller ruling 2026-12-22: a coarse start's better basin (cantilever h 2.5: 0.1705 vs
    # 0.1996) is reported, never the bar; coarse-to-fine still competes on time to the cold bar
    tuned = fake_result([(5, 10.0, 130.0)], 40.0, 100.0, name="tuned-mg")
    c2f = fake_result([(5, 5.0, 101.0)], 30.0, 85.0, name="coarse-to-fine", coarse_factor=2)
    assert cold_start(tuned) and not cold_start(c2f)
    assert J_ref_cold([tuned, c2f]) == 100.0
    name, t, J_ref = strongest([tuned, c2f], 0.02)
    assert (name, t, J_ref) == ("coarse-to-fine", 5.0, 100.0)  # fastest to 1.02 x the cold bar
    assert best_final([tuned, c2f]) == ("coarse-to-fine", 85.0)  # the supplementary fact
    slow_c2f = fake_result([], 60.0, 85.0, name="coarse-to-fine", coarse_factor=2)
    assert strongest([tuned, slow_c2f], 0.02) == ("tuned-mg", 40.0, 100.0)
    with pytest.raises(ValueError, match="cold-start"):  # a coarse start alone sets no bar
        strongest([c2f], 0.02)
    assert best_final([fake_result([], 30.0, None)]) is None


def test_family_and_jacobi_versions():
    names = [b.name for b in BASELINE_FAMILY]
    assert names == ["tuned-mg", "tuned-jacobi", "loose", "looser", "coarse-to-fine"]
    jac = with_jacobi()
    assert [b.name for b in jac] == ["loose-jacobi", "looser-jacobi", "coarse-to-fine-jacobi"]
    assert all(b.precond == "jacobi" for b in jac) and jac[-1].coarse_factor == 2
    by = {b.name: b for b in BASELINE_FAMILY}
    assert jac[0].tol_schedule == by["loose"].tol_schedule
    # frozen: recorded experiments ran with these schedules
    assert by["tuned-mg"].tol_schedule == ((0, 1e-2), (20, 1e-5))
    assert by["loose"].tol_schedule == ((0, 1e-2), (120, 1e-4))
    assert by["looser"].tol_schedule == ((0, 3e-2), (80, 1e-2), (120, 1e-3))


def test_missing_work_model_is_refused_before_any_work():
    with pytest.raises(KeyError, match="mg@h=2.5"):
        run_baseline(cantilever_at, 2.5, BASELINE_FAMILY[0], OptConfig(max_iter=1), {})
    wrong = {work_key("mg", 2.5): model("jacobi")}
    with pytest.raises(ValueError, match="precond"):
        run_baseline(cantilever_at, 2.5, BASELINE_FAMILY[0], OptConfig(max_iter=1), wrong)


def test_coarse_grid_over_a_different_box_is_infeasible():
    # h 3: 20 x 7 x 7 cells (60 x 21 x 21 mm); h 6: 10 x 3 x 3 (60 x 18 x 18 mm)
    with pytest.raises(BaselineInfeasible, match="extent"):
        run_baseline(cantilever_at, 3.0, BASELINE_FAMILY[-1], OptConfig(max_iter=1), WORK)


def test_every_fem_call_and_step_is_charged():
    opt = OptConfig(max_iter=6)
    r = run_baseline(cantilever_at, 5.0, BASELINE_FAMILY[0], opt, WORK, checkpoint_every=2)
    m = WORK[work_key("mg", 5.0)]
    assert r.coarse_steps == 0 and len(r.rows) == 6 and r.converged_at is None
    assert r.cost == RunCost(
        6,
        6,
        0,
        0,
        pytest.approx(sum(fem_seconds(row["info"], m) for row in r.rows)),
        pytest.approx(6 * m.overhead_s),
    )
    # checkpoints at fine steps 2 and 4 before the stop, never at the unconverged end 6
    assert [c[0] for c in r.checkpoints] == [2, 4]
    for step, t, _ in r.checkpoints:
        assert t == pytest.approx(charged_seconds(cost_until(r, step)))
    whole = cost_until(r, 6)
    assert whole.n_fem == r.cost.n_fem and whole.fem_seconds == pytest.approx(r.cost.fem_seconds)
    assert whole.overhead_seconds == pytest.approx(r.cost.overhead_seconds)
    assert r.final_design.dtype == torch.bool
    assert r.runtime["threads"] == m.threads and r.checkpoint_errors == []
    # every FEM call of this member is a fine evaluation of the design
    assert r.t_ref == pytest.approx(r.cost.fem_seconds / r.cost.n_fem)
    # unconverged: only checkpoints count, and the early cuts here are still disconnected (None)
    first = next((t for _, t, J in r.checkpoints if J is not None), math.inf)
    assert time_to_quality(r, math.inf) == first


def test_coarse_stage_is_charged_with_its_own_model():
    b = replace(BASELINE_FAMILY[-1], coarse_max_steps=4)
    r = run_baseline(cantilever_at, 2.5, b, OptConfig(max_iter=3), WORK)
    assert r.coarse_steps == 4 and len(r.coarse_rows) == 4 and len(r.rows) == 3
    assert r.cost.n_steps == r.coarse_steps + len(r.rows)
    coarse = WORK[work_key("mg", 5.0)]
    assert all(row["charge"]["overhead_s"] == coarse.overhead_s for row in r.coarse_rows)
    fine_fem = sum(row["charge"]["fem_s"] for row in r.rows)
    coarse_fem = sum(row["charge"]["fem_s"] for row in r.coarse_rows)
    assert coarse_fem > 0.0 and r.cost.fem_seconds == pytest.approx(fine_fem + coarse_fem)
    # the cold J0 evaluation is charged on the first fine step; the session makes no other
    assert not r.rows[0]["J0_evaluated"] and r.rows[0]["charge"]["n_fem"] == 2
    assert r.cost.n_fem == 4 + 3 + 1
    # t_ref: one fine evaluation of the design, neither the coarse calls nor the J0 call
    fine = WORK[work_key("mg", 2.5)]
    assert r.t_ref == pytest.approx(sum(fem_seconds(row["info"], fine) for row in r.rows) / 3)
    assert r.t_ref != pytest.approx(r.cost.fem_seconds / r.cost.n_fem, rel=0.05)


def test_coarse_to_fine_optimises_the_cold_runs_objective():
    # J0 is the uniform design's J at the schedule's first beta, as in a cold run, not at the
    # fine stage's start beta (4), which would scale the objective several times differently
    cold = run_baseline(cantilever_at, 2.5, BASELINE_FAMILY[0], OptConfig(max_iter=1), WORK)
    b = replace(BASELINE_FAMILY[-1], coarse_max_steps=4)
    c2f = run_baseline(cantilever_at, 2.5, b, OptConfig(max_iter=2), WORK)
    assert c2f.rows[0]["J0"] == pytest.approx(cold.rows[0]["J0"], rel=1e-12)
    assert c2f.rows[0]["J0"] == pytest.approx(cold.rows[0]["J"], rel=1e-12)


def test_a_failed_checkpoint_solve_is_recorded_and_skipped(monkeypatch):
    real, calls = baselines.evaluate_binary, []

    def flaky(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("solve missed tol 1e-08")
        return real(*args, **kwargs)

    monkeypatch.setattr(baselines, "evaluate_binary", flaky)
    r = run_baseline(cantilever_at, 5.0, BASELINE_FAMILY[0], OptConfig(max_iter=5), WORK,
                     checkpoint_every=2)  # fmt: skip
    assert r.checkpoint_errors == [(2, "RuntimeError: solve missed tol 1e-08")]
    assert r.checkpoints[0][0] == 2 and r.checkpoints[0][2] is None and len(r.checkpoints) == 2


def test_cost_to_quality_stops_at_the_time_to_quality_point():
    def row(fem, n_fem, overhead):
        return {"charge": {"fem_s": fem, "n_fem": n_fem, "overhead_s": overhead}}

    coarse = [row(0.1, 1, 0.01)] * 4  # 0.44 s
    fine = [row(1.0, 2, 0.05)] + [row(1.0, 1, 0.05)] * 5  # 1.05 s each
    r = fake_result([(6, 0.44 + 2 * 1.05, 101.0), (8, 0.44 + 4 * 1.05, 99.0)], 0.0, 98.0)
    r = replace(r, coarse_rows=coarse, rows=fine, cost=cost_until(replace(r, coarse_rows=coarse,
                rows=fine), 10), converged_at=5)  # fmt: skip
    assert cost_until(r, 6) == RunCost(6, 4 + 3, 0, 0, pytest.approx(2.4), pytest.approx(0.14))
    for J, step in ((102.0, 6), (100.0, 8), (98.5, 10)):
        c = cost_to_quality(r, J)
        assert c.n_steps == step and charged_seconds(c) == pytest.approx(time_to_quality(r, J))
    assert cost_to_quality(r, 90.0) is None
    with pytest.raises(ValueError, match="step"):
        cost_until(r, 11)


def test_transfer_works_on_a_real_plain_run_cut_at_an_early_checkpoint():
    # the documented pipeline: base = cost_to_quality(r, J), t_ref = r.t_ref. The prefix's mean
    # FEM call (loose-tolerance steps) is below the full-run t_ref, and simple stays True
    r = run_baseline(cantilever_at, 3.0, BASELINE_FAMILY[0], OptConfig(max_iter=26), WORK)
    step, _, J = next(c for c in r.checkpoints if c[2] is not None)
    base = cost_to_quality(r, J)
    assert base.n_steps == step < len(r.rows) and base.n_fem == base.n_steps
    assert base.fem_seconds / base.n_fem < 0.95 * r.t_ref  # a cost comparison would refuse
    m = WORK[work_key("mg", 3.0)]
    hyb = RunCost(step, 4, step, 0, 4 * r.t_ref, step * m.overhead_s)
    d = decompose(hyb, base, q=0.05, finetune_cost=0.0, t_ref=r.t_ref)
    assert d.simple
    assert transfer(d, 0.99) == pytest.approx(replace(d, s=0.99).speedup, rel=1e-12)
    want = price(base, q=0.0, t_ref=r.t_ref, finetune_cost=0.0) / price(
        hyb, q=0.05, t_ref=r.t_ref, finetune_cost=0.0
    )
    assert d.speedup == pytest.approx(want, rel=1e-12)
    # a coarse-to-fine member: every fine-stage prefix carries the J0 call, so it refuses
    b = replace(BASELINE_FAMILY[-1], coarse_max_steps=4)
    c2f = run_baseline(cantilever_at, 2.5, b, OptConfig(max_iter=3), WORK)
    for k in range(c2f.coarse_steps + 1, c2f.cost.n_steps + 1):
        c = cost_until(c2f, k)
        assert c.n_fem == c.n_steps + 1
        assert not decompose(hyb, c, q=0.05, finetune_cost=0.0, t_ref=c2f.t_ref).simple


def fine_only_seconds(r: BaselineResult) -> float:
    return sum(row["charge"]["fem_s"] for row in r.rows)


@pytest.mark.slow
def test_coarse_to_fine_charges_the_coarse_stage():
    r = run_baseline(cantilever_at, 2.5, BASELINE_FAMILY[-1], OptConfig(max_iter=20), WORK)
    assert r.coarse_steps == BASELINE_FAMILY[-1].coarse_max_steps
    assert r.rows[0]["beta"] == 4.0  # the coarse stage did the beta 1 and 2 stages
    assert r.cost.n_steps == r.coarse_steps + len(r.rows)
    assert r.cost.fem_seconds > fine_only_seconds(r)


@pytest.mark.slow
def test_loose_and_coarse_baselines_reach_quality_on_the_cantilever():
    by = {b.name: b for b in BASELINE_FAMILY}
    tuned = run_baseline(cantilever_at, 2.5, by["tuned-mg"], OptConfig(), WORK)
    loose = run_baseline(cantilever_at, 2.5, by["loose"], OptConfig(), WORK)
    c2f = run_baseline(cantilever_at, 2.5, by["coarse-to-fine"], OptConfig(), WORK)
    for r in (tuned, loose, c2f):  # the record (no order asserted between the charged times)
        print(f"{r.spec.name}: steps {r.cost.n_steps}, converged_at {r.converged_at}, "
              f"charged {r.cost.fem_seconds + r.cost.overhead_seconds:.3f} s, "
              f"J_bin {r.final_J_bin}")  # fmt: skip
    for r in (tuned, loose, c2f):
        assert r.converged_at is not None and r.final_J_bin is not None
    assert loose.final_J_bin <= 1.02 * tuned.final_J_bin
    # J_ref ruling: the bar comes from the cold starts; coarse-to-fine's better basin (0.1705 vs
    # 0.1996 when measured, 15 %) is the supplementary fact, pinned here so a change is seen
    _, _, J_ref = strongest([tuned, loose, c2f], 0.02)
    assert J_ref == min(tuned.final_J_bin, loose.final_J_bin)
    assert best_final([tuned, loose, c2f]) == ("coarse-to-fine", c2f.final_J_bin)
    assert c2f.final_J_bin < 0.9 * J_ref
