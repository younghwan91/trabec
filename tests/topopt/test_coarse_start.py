"""Coarse-to-fine start: same problem on both grids or a refusal, and the cold run's objective."""

import json
from dataclasses import replace
from pathlib import Path

import pytest
import torch

from trabec.examples import build_problem, load_problem
from trabec.problem.spec import load_run
from trabec.topopt.coarse_start import (
    DEFAULT_STEPS,
    CoarseStartRefused,
    check_coarse,
    coarse_problem,
    pcg_work,
    run_coarse,
    stage_beta,
    thin_share,
)
from trabec.topopt.optimize import FemEvaluator, OptConfig, OptSession

PROBLEMS = Path(__file__).resolve().parents[2] / "problems"


def at(name):
    return lambda h: load_problem(PROBLEMS / f"{name}.yaml", h_mm=h)


def evaluator(p):
    return FemEvaluator(p.domain, p.basis, p.cases, p.settings)


@pytest.fixture(scope="module")
def pair():
    problem_at = at("cantilever")
    fine = problem_at(2.5)
    return fine, coarse_problem(problem_at, fine)


def test_the_fine_run_enters_at_the_stage_the_coarse_steps_reached():
    opt = OptConfig()
    assert [stage_beta(opt, n) for n in (1, 39, 40, DEFAULT_STEPS, 300)] == [1, 1, 2, 4, 8]


@pytest.mark.parametrize(
    "name, h",
    [
        ("cantilever", 2.5),
        ("wall_bracket", 2.5),
        ("bridge_deck", 2.5),
        ("heat_sink", 2.0),
        ("heated_bracket", 1.5),
        ("drone_frame", 3.0),
    ],
)
def test_problems_that_halve_are_accepted(name, h):
    coarse = coarse_problem(at(name), at(name)(h))
    assert coarse.domain.h_mm == 2 * h


@pytest.mark.parametrize("name, h", [("cantilever", 2.5), ("heat_sink", 2.0),
                                     ("heated_bracket", 3.0)])  # fmt: skip
def test_the_fine_run_optimises_the_cold_runs_objective(name, h):
    """Every physics: J0 and the case scales of the fine run are a cold run's, bit for bit."""
    fine, opt = at(name)(h), OptConfig()
    coarse = coarse_problem(at(name), fine)
    start = run_coarse(fine, coarse, evaluator, opt, steps=2)
    ev, cold_ev = evaluator(fine), evaluator(fine)
    session = OptSession(fine.domain, fine.settings, ev, opt, penalties=fine.penalties,
                         **start.session_args(fine, ev, opt))  # fmt: skip
    row = session.step()
    cold = OptSession(fine.domain, fine.settings, cold_ev, opt, penalties=fine.penalties).step()
    assert row["J0"] == cold["J0"] and row["scales"] == cold["scales"]
    assert not row["J0_evaluated"]
    r = start.record
    assert r["steps"] == 2 == len(r["rows"]) and r["seconds"] > 0
    assert r["pcg_work"] == sum(pcg_work(s["info"], coarse) for s in r["rows"]) > 0
    assert r["J0_evaluation"]["J0"] == cold["J0"]
    assert r["J0_evaluation"]["pcg_work"] == pcg_work(cold["info"], fine)
    json.dumps(r, allow_nan=False)


def test_the_volume_and_stage_carry_over(pair):
    fine, coarse = pair
    opt = OptConfig(beta_schedule=((0, 1.0), (3, 4.0)), max_iter=1)
    start = run_coarse(fine, coarse, evaluator, opt, steps=4)  # max_iter bounds the fine run only
    assert start.record["steps"] == 4 and start.beta_start == 4.0
    assert start.record["fine_schedule_step"] == 3
    ev = evaluator(fine)
    session = OptSession(fine.domain, fine.settings, ev, opt, **start.session_args(fine, ev, opt))
    # the settings own fraction on both grids: the first fine steps pull the volume to it
    rows = [session.step() for _ in range(3)]
    assert rows[-1]["volume"] == pytest.approx(0.3, rel=0.1)
    assert start.x.shape == fine.domain.design.shape
    assert not start.x[~fine.domain.design].any()
    with pytest.raises(ValueError, match="steps"):
        run_coarse(fine, coarse, evaluator, opt, steps=0)


def test_a_coupled_evaluation_counts_every_solve():
    p = at("heated_bracket")(3.0)
    info = {"iters_sum": 7, "coupled": {"elastic": {"iters_sum": 7}, "thermal": {"iters_sum": 2},
                                        "adjoint": {"iters_sum": 1}}}  # fmt: skip
    assert pcg_work(info, p) == (7 * 3 + 2 + 1) * 20 * 6 * 6


# refusals


def test_an_odd_grid_is_refused_before_the_coarse_problem_is_built():
    def never(h):
        raise AssertionError("built")

    with pytest.raises(CoarseStartRefused, match="15 x 5 x 5 cells.*does not halve"):
        coarse_problem(never, at("cantilever")(4.0))


def test_a_problem_that_does_not_build_is_refused():
    with pytest.raises(CoarseStartRefused, match="does not build at h = 10 mm.*lug"):
        coarse_problem(at("wall_bracket"), at("wall_bracket")(5.0))


@pytest.mark.parametrize("kind, word", [("solid", "solid"), ("void", "keep-out")])
def test_a_region_that_vanishes_is_refused(pair, kind, word):
    fine, coarse = pair
    d = fine.domain
    extra = torch.zeros_like(d.design)
    extra[10, 4, 4] = True  # one cell inside the design
    changed = replace(d, design=d.design & ~extra, **{kind: getattr(d, kind) | extra})
    with pytest.raises(CoarseStartRefused, match=f"a {word} region of 1 fine cells vanishes"):
        check_coarse(replace(fine, domain=changed), coarse)


def test_a_load_or_support_patch_that_vanishes_is_refused(pair):
    fine, coarse = pair
    fixed = fine.basis.fixed.clone()
    fixed[-1, 0, 0] = True  # a second support, far from the root
    more = replace(fine, basis=replace(fine.basis, fixed=fixed))
    with pytest.raises(CoarseStartRefused, match="1 nodes of the supports vanishes"):
        check_coarse(more, coarse)
    F = coarse.basis.F.clone()
    F[0] = 0.0
    none = replace(coarse, basis=replace(coarse.basis, F=F))
    with pytest.raises(CoarseStartRefused, match=f"load '{fine.basis.names[0]}' vanishes"):
        check_coarse(fine, none)


def test_a_wall_that_becomes_one_cell_thick_is_refused():
    name, params, settings = load_run(PROBLEMS / "cantilever.yaml")
    params = {**params, "box_mm": [60.0, 30.0, 10.0]}

    def built(h):
        return build_problem(name, params, replace(settings, h_mm=h), PROBLEMS)

    fine, coarse = built(2.5), built(5.0)
    assert thin_share(fine, coarse) == 0.0
    check_coarse(fine, coarse)
    lower = coarse.domain.design.clone()
    lower[:, :, 1] = False  # leave one of the two coarse layers
    d = replace(coarse.domain, design=lower, void=~(lower | coarse.domain.solid))
    with pytest.raises(CoarseStartRefused, match="one cell thick"):
        check_coarse(fine, replace(coarse, domain=d))


def test_a_thin_skin_beside_a_hole_is_accepted_and_recorded():
    """The bracket's 5 mm skin beside its bolt holes is one 5 mm cell thick."""
    share = thin_share(at("wall_bracket")(2.5), at("wall_bracket")(5.0))
    assert 0.0 < share < 0.05
