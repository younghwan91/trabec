"""The noisy-oracle evaluator (P0.5 plan, Task 3): cantilever h=2.5, truth by Jacobi tol 1e-8 on a
fixed density field."""

import math
from pathlib import Path
from statistics import mean

import numpy as np
import pytest
import torch
from scipy.stats import spearmanr

from trabec.examples import load_problem
from trabec.hybrid.cost import WorkModel, fem_seconds
from trabec.surrogate.oracle import (
    ErrorModel,
    NoSignal,
    OracleSignal,
    OracleSurrogate,
    truth_evaluator,
)
from trabec.topopt.density import physical_density
from trabec.topopt.optimize import Evaluation, FemEvaluator, OptConfig, OptSession

CANTILEVER = Path(__file__).resolve().parents[2] / "problems" / "cantilever.yaml"
TIGHT = ((0, 1e-8),)


@pytest.fixture(scope="module")
def problem():
    return load_problem(CANTILEVER)


@pytest.fixture(scope="module")
def dom(problem):
    return problem.domain


@pytest.fixture(scope="module")
def rho(dom):
    """Smooth fixed density in [0.2, 0.8] on design cells, 1 on solid, 0 on void."""
    g = torch.Generator().manual_seed(0)
    x = torch.rand(dom.design.shape, generator=g, dtype=torch.float64)
    xf = physical_density(x, dom, 6.0, 1e-12)
    lo, hi = xf[dom.design].min(), xf[dom.design].max()
    r = torch.where(dom.design, 0.2 + 0.6 * (xf - lo) / (hi - lo), xf)
    return torch.where(dom.solid, torch.ones_like(r), torch.where(dom.void, 0.0 * r, r))


def shift(rho, dom, mean_abs):
    """rho moved by +-mean_abs on every design cell (checkerboard signs): mean |change| is
    exactly mean_abs, and no design cell leaves [0, 1] for mean_abs <= 0.2."""
    i, j, k = torch.meshgrid(*(torch.arange(n) for n in rho.shape), indexing="ij")
    sign = 1.0 - 2.0 * ((i + j + k) % 2).to(rho.dtype)
    return torch.where(dom.design, rho + mean_abs * sign, rho)


@pytest.fixture(scope="module")
def truth(problem):
    p = problem
    return FemEvaluator(p.domain, p.basis, p.cases, p.settings, precond="jacobi",
                        tol_schedule=TIGHT)  # fmt: skip


@pytest.fixture(scope="module")
def truth_ev(truth, rho):
    return truth.evaluate(rho, 0)


class FixedTruth:
    """A cheap truth: the same Evaluation for every density."""

    def __init__(self, ev: Evaluation, settings):
        self.ev, self.settings = ev, settings

    def evaluate(self, rho, iteration):
        info = {"converged": True, "seconds": {"solve": 0.0, "sensitivity": 0.0}}
        return Evaluation(self.ev.J, self.ev.dJ_drho.clone(), self.ev.G, info)


def design_vals(t, dom):
    return t[dom.design].double()


def test_zero_error_returns_the_truth(truth_ev, problem, dom, rho):
    # a fixed truth, so exact equality does not depend on the shared solver's warm start
    t = FixedTruth(truth_ev, problem.settings)
    ev = OracleSurrogate(t, ErrorModel(), dom, seed=0).evaluate(rho, 0)
    assert torch.equal(ev.dJ_drho, truth_ev.dJ_drho) and ev.info["cos_true"] == pytest.approx(1.0)
    # at the anchor (the first density) the J estimate is the truth's; G is never passed on
    assert torch.equal(ev.J, truth_ev.J) and bool(ev.G.isnan().all())


def test_j_off_the_anchor_is_the_first_order_estimate_not_the_truth(problem, dom, rho):
    p = problem
    truth = FemEvaluator(p.domain, p.basis, p.cases, p.settings, precond="jacobi",
                         tol_schedule=TIGHT)  # fmt: skip
    o = OracleSurrogate(truth, ErrorModel(white=0.3), dom, seed=4)
    anchor = o.evaluate(rho, 0)
    moved_rho = shift(rho, dom, 0.05)
    moved = o.evaluate(moved_rho, 1)
    want = anchor.J + (moved.dJ_drho * (moved_rho - rho)).sum()
    assert float(moved.J) == pytest.approx(float(want), rel=1e-12)
    J_true = float(truth.evaluate(moved_rho, 2).J)
    assert float(moved.J) != J_true
    assert moved.info["J_rel_err"] == pytest.approx(abs(float(moved.J) - J_true) / J_true)
    # a FEM check re-anchors J at the FEM's value
    o.on_fem(moved_rho, J=1.25)
    assert float(o.evaluate(moved_rho, 3).J) == 1.25


@pytest.mark.parametrize("e", [0.2, 0.5, 1.0])
def test_white_noise_hits_the_expected_cosine(truth, dom, rho, e):
    cos = mean(
        OracleSurrogate(truth, ErrorModel(white=e), dom, seed=s).evaluate(rho, 0).info["cos_true"]
        for s in range(8)
    )
    assert abs(cos - 1 / math.sqrt(1 + e * e)) < 0.02


def _lag1_along_x(diff: torch.Tensor, design: torch.Tensor) -> float:
    both = design[:-1] & design[1:]
    a, b = diff[:-1][both].numpy(), diff[1:][both].numpy()
    return float(np.corrcoef(a, b)[0, 1])


def test_smooth_noise_is_spatially_correlated(truth, truth_ev, dom, rho):
    g = truth_ev.dJ_drho
    smooth = OracleSurrogate(truth, ErrorModel(smooth=0.5), dom, seed=3).evaluate(rho, 0)
    white = OracleSurrogate(truth, ErrorModel(white=0.5), dom, seed=3).evaluate(rho, 0)
    assert _lag1_along_x(smooth.dJ_drho - g, dom.design) > 0.5
    assert abs(_lag1_along_x(white.dJ_drho - g, dom.design)) < 0.1
    # unit rms after smoothing: the error norm is the requested share of the truth's
    assert smooth.info["rel_err"] == pytest.approx(0.5, rel=1e-9)


def test_bias_is_persistent_and_noise_is_fresh(truth, dom, rho):
    b = OracleSurrogate(truth, ErrorModel(bias=0.5), dom, seed=1)
    first = b.evaluate(rho, 0)
    assert torch.equal(first.dJ_drho, b.evaluate(rho, 1).dJ_drho)
    assert first.info["cos_true"] < 0.999  # the bias is there
    w = OracleSurrogate(truth, ErrorModel(white=0.3), dom, seed=1)
    assert not torch.equal(w.evaluate(rho, 0).dJ_drho, w.evaluate(rho, 1).dJ_drho)


def test_same_seed_reproduces_and_other_seeds_differ(truth, dom, rho):
    model = ErrorModel(white=0.2, smooth=0.2, bias=0.2)
    a = [OracleSurrogate(truth, model, dom, seed=5).evaluate(rho, i).dJ_drho for i in range(2)]
    b = [OracleSurrogate(truth, model, dom, seed=5).evaluate(rho, i).dJ_drho for i in range(2)]
    c = OracleSurrogate(truth, model, dom, seed=6).evaluate(rho, 0).dJ_drho
    assert all(torch.equal(x, y) for x, y in zip(a, b, strict=True))
    assert not torch.equal(a[0], c)


def test_error_stays_on_design_cells(truth_ev, problem, dom, rho):
    t = FixedTruth(truth_ev, problem.settings)
    ev = OracleSurrogate(t, ErrorModel(white=0.5, smooth=0.5, bias=0.5), dom, seed=0)
    out = ev.evaluate(rho, 0).dJ_drho
    assert torch.equal(out[~dom.design], truth_ev.dJ_drho[~dom.design])


def test_drift_doubles_the_error_at_d_ref_and_resets_on_fem(truth, dom, rho):
    o = OracleSurrogate(truth, ErrorModel(white=0.3, drift=1.0, d_ref=0.05), dom, seed=2)
    o.on_fem(rho)
    e0 = o.evaluate(rho, 0).info["rel_err"]
    moved = o.evaluate(shift(rho, dom, 0.05), 1)  # truth re-solved at the new rho
    assert moved.info["d"] == pytest.approx(0.05) and moved.info["m"] == pytest.approx(2.0)
    assert moved.info["rel_err"] / e0 == pytest.approx(2.0, rel=0.15)
    o.on_fem(shift(rho, dom, 0.05))
    assert o.evaluate(shift(rho, dom, 0.05), 2).info["m"] == 1.0


def test_the_first_density_anchors_drift_before_any_fem(truth, dom, rho):
    o = OracleSurrogate(truth, ErrorModel(white=0.1, drift=1.0, d_ref=0.05), dom, seed=0)
    assert o.evaluate(rho, 0).info["m"] == 1.0
    assert o.evaluate(shift(rho, dom, 0.05), 1).info["m"] == pytest.approx(2.0)


def test_finetune_gain_shrinks_the_error_per_fem_anchor(truth_ev, problem, dom, rho):
    t = FixedTruth(truth_ev, problem.settings)
    o = OracleSurrogate(t, ErrorModel(white=0.4), dom, seed=0, finetune_gain=0.5)
    e0 = o.evaluate(rho, 0).info["rel_err"]
    o.on_fem(rho)
    o.on_fem(rho)
    assert o.evaluate(rho, 1).info["rel_err"] == pytest.approx(e0 / 4, rel=1e-9)


def test_info_marks_the_charge_and_never_reports_truth_time_as_solve(truth, dom, rho):
    i = OracleSurrogate(truth, ErrorModel(white=0.1), dom, seed=0).evaluate(rho, 0).info
    assert i["charge"] == "surrogate" and i["seconds"] == {"solve": 0.0, "sensitivity": 0.0}
    assert i["truth_seconds"] > 0 and i["converged"] is True
    # no solver statistics: the truth's work can never be priced as a FEM call
    with pytest.raises(KeyError):
        fem_seconds(i, WorkModel("c", "jacobi", 1, 0.0, 1.0, 1.0, 1.0, 0.0, 0.0, 0.0))


def test_the_truths_state_never_reaches_a_charged_evaluator(problem, truth, dom, rho):
    o = OracleSurrogate(truth, ErrorModel(white=0.1), dom, seed=0)
    o.evaluate(rho, 0)
    assert truth.u is not None and not hasattr(o, "u")  # the truth keeps its state private
    p = problem
    charged = FemEvaluator(p.domain, p.basis, p.cases, p.settings, precond="jacobi")
    charged.warm_start_from(o)  # what OptSession.set_evaluator does on a swap
    assert charged.u is None


def test_truth_evaluator_is_tight_warm_and_never_shared(problem):
    a, b = truth_evaluator(problem, "jacobi"), truth_evaluator(problem, "jacobi")
    assert a is not b and a.warm_start and a.tol_schedule == ((0, 1e-6),)
    assert a.precond == "jacobi" and a.settings == problem.settings


def test_preset_scales_amplitudes_by_the_level():
    spec = {"white": 0.3, "smooth": 0.7, "bias": 0.5, "drift": 1.0, "corr_len_radii": 2.0}
    m = ErrorModel.preset(spec, 0.5, filter_radius_mm=6.0)
    assert (m.white, m.smooth, m.bias, m.drift) == pytest.approx((0.15, 0.35, 0.25, 0.5))
    assert m.corr_len_mm == 12.0 and m.d_ref == 0.05
    assert ErrorModel.preset({"smooth": 1.0, "corr_len_mm": 9.0, "d_ref": 0.1}, 0.2) == ErrorModel(
        smooth=0.2, corr_len_mm=9.0, d_ref=0.1
    )
    assert ErrorModel.preset(spec, 0.0, filter_radius_mm=6.0).is_perfect
    with pytest.raises(ValueError, match="filter_radius_mm"):
        ErrorModel.preset(spec, 0.5)
    with pytest.raises(ValueError, match="noise"):
        ErrorModel.preset({"noise": 1.0}, 0.5)


def test_error_model_refuses_bad_values():
    for kw in ({"white": -0.1}, {"corr_len_mm": 0.0}, {"d_ref": 0.0}, {"drift": -1.0}):
        with pytest.raises(ValueError):
            ErrorModel(**kw)


def test_signal_rank_correlation_follows_noise(truth_ev, problem, dom, rho):
    t = FixedTruth(truth_ev, problem.settings)
    rng = np.random.default_rng(0)
    evs = []
    for i in range(200):
        e = float(rng.choice([0.1, 0.2, 0.35, 0.5, 0.75, 1.0]))
        evs.append(OracleSurrogate(t, ErrorModel(white=e), dom, seed=i).evaluate(rho, 0))
    err = [1 - ev.info["cos_true"] for ev in evs]

    def rank_corr(noise):
        sig = OracleSignal(noise, seed=0)
        return spearmanr([sig(ev) for ev in evs], err).statistic

    assert rank_corr(0.0) > 0.9 and rank_corr(2.0) < 0.7
    assert NoSignal()(evs[0]) == 0.0


def test_oracle_drives_a_short_session(problem):
    """Smoke: the oracle is an Evaluator the optimiser accepts, for a few steps."""
    p = problem
    o = OracleSurrogate(truth_evaluator(p, "jacobi"), ErrorModel(white=0.2), p.domain, seed=0)
    s = OptSession(p.domain, p.settings, o, OptConfig(max_iter=4), penalties=p.penalties)
    rows = [s.step() for _ in range(4)]
    assert all(r["info"]["charge"] == "surrogate" for r in rows)
    assert all(0.9 < r["info"]["cos_true"] < 1.0 for r in rows)
    assert rows[-1]["J"] < rows[0]["J"]
