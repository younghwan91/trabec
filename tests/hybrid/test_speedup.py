"""Speedup decomposition, the P0 ceiling and the statistics (P0.5 plan, Task 6)."""

import math
import statistics
from dataclasses import replace

import pytest

from trabec.hybrid.cost import RunCost, price
from trabec.hybrid.speedup import (
    Decomposition,
    ceiling,
    decompose,
    max_fem_fraction,
    preview_q_max,
    spearman,
    summarize,
    transfer,
)


def _measured(hyb: RunCost, base: RunCost, q: float, finetune_cost: float) -> float:
    t_ref = base.fem_seconds / base.n_fem
    hybrid = price(hyb, q=q, t_ref=t_ref, finetune_cost=finetune_cost)
    return price(base, q=0.0, t_ref=t_ref, finetune_cost=0.0) / hybrid


def test_decomposition_is_an_identity():
    base = RunCost(150, 150, 0, 0, 300.0, 4.5)
    hyb = RunCost(170, 40, 170, 40, 104.0, 5.1)
    d = decompose(hyb, base, q=0.05, finetune_cost=0.1, t_ref=2.0)
    t_ref = 2.0
    assert d.speedup == pytest.approx(
        price(base, q=0, t_ref=t_ref, finetune_cost=0)
        / price(hyb, q=0.05, t_ref=t_ref, finetune_cost=0.1),
        rel=1e-12,
    )
    # with equal per-step overhead and one FEM call per baseline step the terms are the plan's
    assert d.s == pytest.approx(2.0 / 2.03)
    assert (d.kappa, d.phi) == pytest.approx((170 / 150, 40 / 170))
    assert (d.w, d.q, d.f) == pytest.approx((1.3, 0.05, 0.1))


@pytest.mark.parametrize(
    "base, hyb",
    [
        # coarse-to-fine baseline: one extra FEM call (J0) and cheaper coarse steps
        (RunCost(160, 161, 0, 0, 280.0, 4.1), RunCost(170, 40, 170, 40, 104.0, 5.1)),
        # hybrid with a different overhead per step and fewer surrogate calls than steps
        (RunCost(150, 150, 0, 0, 300.0, 4.5), RunCost(90, 30, 60, 5, 70.0, 9.0)),
    ],
)
def test_decomposition_stays_an_identity_off_the_simple_case(base, hyb):
    for q, ft in ((0.0, 0.0), (0.05, 0.1), (0.3, 1.0)):
        d = decompose(hyb, base, q=q, finetune_cost=ft, t_ref=base.fem_seconds / base.n_fem)
        assert d.speedup == pytest.approx(_measured(hyb, base, q, ft), rel=1e-12)


def test_decompose_refuses_runs_it_cannot_decompose():
    base = RunCost(150, 150, 0, 0, 300.0, 4.5)
    with pytest.raises(ValueError, match="FEM call"):
        decompose(RunCost(10, 0, 10, 0, 0.0, 0.3), base, q=0.05, finetune_cost=0.0, t_ref=2.0)
    with pytest.raises(ValueError, match="surrogate"):
        decompose(base, RunCost(150, 150, 3, 0, 300.0, 4.5), q=0.05, finetune_cost=0.0, t_ref=2.0)
    with pytest.raises(ValueError, match="q"):
        decompose(base, base, q=-0.1, finetune_cost=0.0, t_ref=2.0)
    with pytest.raises(TypeError, match="t_ref"):  # no default unit: it is required
        decompose(base, base, q=0.05, finetune_cost=0.0)


def test_ceiling_is_the_special_case():
    d = Decomposition(s=0.996, kappa=1, phi=0.2, w=1, q=0, f=0)
    assert d.speedup == pytest.approx(ceiling(0.996, 0.2)) == pytest.approx(1 / (1 - 0.996 * 0.8))


def test_ceiling_is_infinite_when_everything_is_solve_and_nothing_needs_fem():
    assert ceiling(1.0, 0.0) == math.inf
    assert ceiling(0.0, 0.5) == pytest.approx(1.0)


def test_max_fem_fraction_inverts_the_speedup():
    d = Decomposition(0.996, 1.2, 0.2, 1.3, 0.05, 0.1)
    assert replace(d, phi=max_fem_fraction(d)).speedup == pytest.approx(2.0)
    assert replace(d, phi=max_fem_fraction(d, 3.0)).speedup == pytest.approx(3.0)


def test_max_fem_fraction_is_not_positive_when_the_target_is_unreachable():
    d = Decomposition(0.9, 1.0, 0.2, 1.0, 0.05, 0.0)  # 1 / (0.1 + 0.045) < 10 even at phi = 0
    assert max_fem_fraction(d, 10.0) <= 0.0
    flat = Decomposition(0.0, 1.0, 0.2, 1.0, 0.0, 0.0)  # no solve share: phi does not matter
    assert max_fem_fraction(flat, 2.0) <= 0.0 and max_fem_fraction(flat, 0.5) == math.inf


def test_transfer_replaces_only_the_solve_share():
    d = Decomposition(0.9, 1.2, 0.2, 1.3, 0.05, 0.1)
    assert transfer(d, 0.996) == pytest.approx(replace(d, s=0.996).speedup)
    assert transfer(d, d.s) == pytest.approx(d.speedup)


def test_preview_q_max():
    assert preview_q_max(100, 100, 0.996) == pytest.approx((0.1 - 0.004) / 0.996)
    q = preview_q_max(60, 150, 0.98, ratio=0.1)
    assert 60 * (q * 0.98 + 0.02) / 150 == pytest.approx(0.1)
    assert preview_q_max(100, 100, 0.8) < 0.0  # the overhead alone is above a tenth


def test_bootstrap_interval_contains_the_median_and_is_reproducible():
    values = [2.1, 1.8, 2.6, 0.0, 2.3, 1.9, 2.0, 3.1, 2.2]
    a = summarize(values)
    assert a == summarize(values)  # same seed, same interval
    assert a["lo"] <= a["median"] <= a["hi"]
    assert a["median"] == pytest.approx(2.1) and a["n"] == 9
    assert a["mean"] == pytest.approx(sum(values) / 9)
    assert a["std"] == pytest.approx(statistics.stdev(values))  # sample std (ddof 1)
    assert summarize(values, level=0.95)["lo"] <= a["lo"]


def test_summarize_one_value_and_none():
    assert summarize([1.5]) == {"median": 1.5, "lo": 1.5, "hi": 1.5, "mean": 1.5, "std": 0.0,
                                "n": 1}  # fmt: skip
    with pytest.raises(ValueError, match="no values"):
        summarize([])
    with pytest.raises(ValueError, match="level"):
        summarize([1.0, 2.0], level=1.0)


def test_spearman():
    assert spearman([1, 2, 3, 4], [10, 20, 30, 40]) == pytest.approx(1.0)
    assert spearman([1, 2, 3, 4], [4, 3, 2, 1]) == pytest.approx(-1.0)
    assert spearman([1, 2, 3, 4, 5], [1, 3, 2, 5, 4]) == pytest.approx(0.8)
    with pytest.raises(ValueError, match="length"):
        spearman([1, 2], [1, 2, 3])


def test_ceiling_matches_the_p0_profile():
    from trabec.cli import _ceiling  # what `trabec p0 profile` reports

    for s, r in ((0.94, 0.2), (0.996, 0.25), (0.5, 0.0)):
        assert ceiling(s, r) == pytest.approx(_ceiling(s, r), rel=1e-15)


# a coarse-to-fine baseline: 80 coarse calls at 0.25 s, 100 fine calls at 2 s and one J0 call
# at 2 s (182 calls for 180 steps); one fine FEM evaluation costs 2 s
C2F = RunCost(180, 181, 0, 0, 80 * 0.25 + 101 * 2.0, 180 * 0.03)
HYB = RunCost(150, 40, 150, 0, 90.0, 150 * 0.03)


def test_surrogate_is_priced_at_the_fine_evaluation_given_as_t_ref():
    d = decompose(HYB, C2F, q=0.05, finetune_cost=0.0, t_ref=2.0)
    want = price(C2F, q=0.0, t_ref=2.0, finetune_cost=0.0) / price(
        HYB, q=0.05, t_ref=2.0, finetune_cost=0.0
    )
    assert d.speedup == pytest.approx(want, rel=1e-12)
    # the default unit is the blended mean call (1.227 s), which prices the surrogate too low
    blended = decompose(HYB, C2F, q=0.05, finetune_cost=0.0, t_ref=C2F.fem_seconds / C2F.n_fem)
    assert blended.speedup > d.speedup * 1.05
    # the surrogate's charged seconds per hybrid step: q at the fine evaluation's 2 s
    u = price(C2F, q=0.0, t_ref=2.0, finetune_cost=0.0) / C2F.n_steps
    assert d.q * d.s * u == pytest.approx(0.05 * 2.0)


def test_transfer_refuses_outside_the_simple_case():
    d = decompose(HYB, C2F, q=0.05, finetune_cost=0.0, t_ref=2.0)
    assert not d.simple
    with pytest.raises(ValueError, match="simple case"):
        transfer(d, 0.99)
    base = RunCost(150, 150, 0, 0, 300.0, 4.5)
    simple = decompose(HYB, base, q=0.05, finetune_cost=0.0, t_ref=2.0)
    assert simple.simple and transfer(simple, simple.s) == pytest.approx(simple.speedup)
    # simple is structural, never a cost comparison: a t_ref apart from the base's mean call
    # keeps it; one extra FEM call (a coarse-to-fine member's J0) loses it at any t_ref,
    # its own mean call included
    assert decompose(HYB, base, q=0.05, finetune_cost=0.0, t_ref=2.3).simple
    extra = RunCost(150, 151, 0, 0, 302.0, 4.5)
    for t_ref in (2.0, extra.fem_seconds / extra.n_fem):
        assert not decompose(HYB, extra, q=0.05, finetune_cost=0.0, t_ref=t_ref).simple


def test_transfer_refuses_unequal_overhead_per_step():
    # an otherwise simple base (one FEM call per step, 0.03 s overhead per step) against a hybrid
    # charged twice that overhead: transfer would overstate S (+29 % at s' 0.9), so it refuses
    base = RunCost(150, 150, 0, 0, 300.0, 4.5)
    same = RunCost(150, 30, 150, 0, 60.0, 150 * 0.03)
    double = replace(same, overhead_seconds=150 * 0.06)
    assert decompose(same, base, q=0.05, finetune_cost=0.0, t_ref=2.0).simple
    d = decompose(double, base, q=0.05, finetune_cost=0.0, t_ref=2.0)
    assert not d.simple
    with pytest.raises(ValueError, match="simple case"):
        transfer(d, 0.9)
    # the identity at the source grid still holds
    want = price(base, q=0.0, t_ref=2.0, finetune_cost=0.0) / price(
        double, q=0.05, t_ref=2.0, finetune_cost=0.0
    )
    assert d.speedup == pytest.approx(want, rel=1e-12)


def test_t_ref_must_be_positive():
    with pytest.raises(ValueError, match="t_ref"):
        decompose(HYB, C2F, q=0.05, finetune_cost=0.0, t_ref=0.0)
