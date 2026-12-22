"""Speedup of a hybrid run over a baseline as an identity in six terms, the P0 ceiling, and the
statistics the P0.5 verdict reports.

    S = 1 / (kappa * ((1 - s) + s * phi * (w + f) + s * q))

`decompose` defines the terms from the two runs' `RunCost`s so that `S` equals the ratio of their
charged times exactly, `price(base) / price(hybrid)` (both with the baseline's `t_ref`):

* `u = price(base, q=0) / base.n_steps`: charged seconds per baseline step;
* `s = 1 - o / u` with `o = hybrid.overhead_seconds / hybrid.n_steps`, and the unit
  `t = s * u = u - o`: the part of a baseline step that is not the fixed per-step cost;
* `kappa = hybrid.n_steps / base.n_steps`, `phi = hybrid.n_fem / hybrid.n_steps`;
* `w = (hybrid.fem_seconds / hybrid.n_fem) / t`;
* `f = (hybrid.n_finetune * finetune_cost * t_ref / hybrid.n_fem) / t`;
* `q = (hybrid.n_surrogate * q * t_ref / hybrid.n_steps) / t`,

with `t_ref` the unit `price` charges surrogate and fine-tuning work in: one FEM evaluation of
the design on the fine grid by the baseline, `BaselineResult.t_ref` (the mean over the whole fine
stage). It is required: a coarse-to-fine baseline's mean FEM call blends cheap coarse calls, the
fine calls and a J0 call and would price the surrogate too low, so `decompose` never derives it.
The identity holds for any `t_ref`; pricing is right only with the right one.

`Decomposition.simple` is decided from the runs' structure, never by comparing FEM costs: the
baseline makes exactly one FEM call per step (`base.n_fem == base.n_steps`), each a fine evaluation
of the design. A coarse-to-fine member fails it from its first fine step on (its cold J0 call makes
`n_fem = n_steps + 1`), and its quality points are fine steps, so no `cost_to_quality` prefix of it
passes. Then `s = 1 - o / u` is the solve share of a baseline step, as a profile measures it (over
the baseline prefix passed in), and `transfer` may replace it. This reads `o`, the hybrid's overhead
per step, as the baseline's, so `simple` also requires the two to be equal (`math.isclose`, rel
1e-9). That is no cost comparison between windows: each side's overhead is `n_steps` times one work
model's `overhead_s`, a constant, so the check only asks whether both runs were charged with the
same model's constant. With unequal overheads `transfer` would charge the target profile's baseline
overhead share as the hybrid's and overstate S (about +29 % at twice the overhead), so it refuses
instead. `t` is then the prefix's mean FEM call, which differs from `t_ref` when the prefix stops at
an early checkpoint (the early, loose-tolerance steps are cheaper); `w`, `f`, `q` are in units of
`t`, and surrogate and fine-tuning work are still priced at the full-run `t_ref`, the larger unit
and so the conservative side for the hybrid. Otherwise (a coarse-to-fine baseline) the same formulas
keep the identity exact, but `s` is not a solve share and `transfer` refuses. `kappa` compares step
counts, so the baseline cost passed in is the one up to the step the comparison stops at (its
time-to-quality point, `baselines.cost_to_quality`).

`kappa = w = 1, q = f = 0` gives the P0 ceiling `1 / (1 - s (1 - phi))` (`ceiling`).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, replace

import numpy as np
from scipy import stats

from trabec.hybrid.cost import RunCost, price


@dataclass(frozen=True)
class Decomposition:
    s: float  # solve share of a baseline step
    kappa: float  # hybrid steps / baseline steps
    phi: float  # FEM calls / hybrid steps
    w: float  # charged seconds per hybrid FEM call, in units of a baseline FEM call
    q: float  # surrogate cost per hybrid step, same unit
    f: float  # fine-tuning cost per hybrid FEM call, same unit
    simple: bool = True  # s is the baseline's solve share (structure; module docstring)

    @property
    def speedup(self) -> float:
        den = self.kappa * (
            (1.0 - self.s) + self.s * self.phi * (self.w + self.f) + self.s * self.q
        )
        return 1.0 / den if den > 0.0 else math.inf


def decompose(
    hybrid: RunCost,
    base: RunCost,
    *,
    q: float,
    finetune_cost: float,
    t_ref: float,
) -> Decomposition:
    """The six terms of `hybrid` against `base` (see the module docstring), with surrogate and
    fine-tuning work priced at `t_ref` seconds per unit (required, `BaselineResult.t_ref`);
    ValueError when the baseline used a surrogate or made no FEM call, the hybrid made no FEM call
    or no step, or t_ref is not positive."""
    if base.n_surrogate or base.n_finetune:
        raise ValueError("the baseline must be FEM only (no surrogate or fine-tuning calls)")
    if base.n_steps < 1 or base.n_fem < 1:
        raise ValueError("the baseline needs at least one step and one FEM call")
    if hybrid.n_steps < 1 or hybrid.n_fem < 1:
        raise ValueError("the hybrid run needs at least one step and one FEM call (its finish)")
    if not (math.isfinite(t_ref) and t_ref > 0.0):
        raise ValueError(f"t_ref must be positive and finite, got {t_ref}")
    u = price(base, q=0.0, t_ref=t_ref, finetune_cost=0.0) / base.n_steps
    price(hybrid, q=q, t_ref=t_ref, finetune_cost=finetune_cost)  # checks q and finetune_cost
    o = hybrid.overhead_seconds / hybrid.n_steps
    t = u - o
    if not t > 0.0:
        raise ValueError(
            f"the hybrid's overhead per step ({o} s) is not below a baseline step ({u} s)"
        )
    return Decomposition(
        s=t / u,
        kappa=hybrid.n_steps / base.n_steps,
        phi=hybrid.n_fem / hybrid.n_steps,
        w=hybrid.fem_seconds / hybrid.n_fem / t,
        q=hybrid.n_surrogate * q * t_ref / hybrid.n_steps / t,
        f=hybrid.n_finetune * finetune_cost * t_ref / hybrid.n_fem / t,
        simple=base.n_fem == base.n_steps  # structure, and the same per-step constant
        and math.isclose(base.overhead_seconds / base.n_steps, o, rel_tol=1e-9),
    )


def ceiling(solve_share: float, fem_fraction: float) -> float:
    """P0 ceiling 1 / (1 - s (1 - phi)): only the FEM steps' solves are paid; inf if nothing is."""
    return Decomposition(solve_share, 1.0, fem_fraction, 1.0, 0.0, 0.0).speedup


def max_fem_fraction(d: Decomposition, target: float = 2.0) -> float:
    """Largest phi with speedup >= target at d's other terms; <= 0 means unreachable (inf when
    phi does not matter and the target is met)."""
    if not target > 0.0:
        raise ValueError(f"target must be positive, got {target}")
    room = 1.0 / (target * d.kappa) - (1.0 - d.s) - d.s * d.q
    slope = d.s * (d.w + d.f)
    if slope <= 0.0:
        return math.inf if room >= 0.0 else -math.inf
    return room / slope


def transfer(d: Decomposition, s_target: float) -> float:
    """Speedup with the solve share replaced (e.g. measured at h = 6, carried to h = 3).

    Only in the simple case, where s is the baseline's solve share (`Decomposition.simple`);
    ValueError otherwise, since s is then a blend that no profile measures."""
    if not d.simple:
        raise ValueError(
            "transfer needs the simple case (one fine FEM call per baseline step, the same "
            "overhead per step on both sides): with these runs s is not the baseline's solve share"
        )
    return replace(d, s=s_target).speedup


def preview_q_max(n_preview: int, n_base: int, s: float, ratio: float = 0.1) -> float:
    """Largest q with n_preview (q s + (1 - s)) / n_base <= ratio: a preview of n_preview
    surrogate-only steps against a baseline of n_base steps; negative means unreachable."""
    if n_preview < 1 or n_base < 1 or not 0.0 < s <= 1.0:
        raise ValueError(
            f"need n_preview, n_base >= 1 and 0 < s <= 1, got {n_preview}, {n_base}, {s}"
        )
    return (ratio * n_base / n_preview - (1.0 - s)) / s


def summarize(
    values: Sequence[float], *, level: float = 0.8, n_boot: int = 2000, seed: int = 0
) -> dict:
    """{"median", "lo", "hi", "mean", "std", "n"}: lo and hi bound the percentile bootstrap
    interval of the median at `level` (resampling with replacement, numpy generator `seed`);
    std is the sample standard deviation (ddof 1; 0 for one value)."""
    v = np.asarray(values, dtype=np.float64)
    if v.size == 0:
        raise ValueError("summarize: no values")
    if not 0.0 < level < 1.0:
        raise ValueError(f"level must be in (0, 1), got {level}")
    med = float(np.median(v))
    if v.size == 1:
        lo = hi = med
    else:
        rng = np.random.default_rng(seed)
        boot = np.median(rng.choice(v, size=(n_boot, v.size), replace=True), axis=1)
        lo, hi = (float(x) for x in np.quantile(boot, [(1 - level) / 2, (1 + level) / 2]))
    std = float(v.std(ddof=1)) if v.size > 1 else 0.0
    return {"median": med, "lo": lo, "hi": hi, "mean": float(v.mean()), "std": std,
            "n": int(v.size)}  # fmt: skip


def spearman(a: Sequence[float], b: Sequence[float]) -> float:
    """Spearman rank correlation (ties get average ranks)."""
    if len(a) != len(b):
        raise ValueError(f"spearman: length {len(a)} != {len(b)}")
    return float(stats.spearmanr(a, b).statistic)
