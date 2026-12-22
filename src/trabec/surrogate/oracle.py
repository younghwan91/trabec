"""A noisy oracle in place of a trained surrogate (P0.5 falsifier).

The oracle asks a truth evaluator for the exact sensitivity dJ/drho at every call and returns it
corrupted by a stated error model; the optimiser sees a surrogate of known accuracy. It is
favourable to the surrogate on purpose (errors of a few clean shapes, never out of range), so a
speedup that fails here fails for any trained network.

The truth's work is never charged. Its wall time is reported as `info["truth_seconds"]`, the
evaluator's own stages are 0 (`info["seconds"]`), `info["charge"]` is "surrogate", and the info
holds no solver statistics, so the FEM work model cannot price it. The truth evaluator keeps its
state (its last solution) to itself: the oracle exposes no `u`, so a charged FEM evaluator that
`warm_start_from`s the oracle gets no initial guess from the truth. Note that `OptSession` books
an evaluator's unattributed call time under "solve", so a session row of an oracle step shows the
truth's time there; charged time must come from `trabec.hybrid.cost`, never from row seconds.

Error model, on design cells only (elsewhere the truth's value is returned):

    g_tilde = g * (1 + m s bias Phi) + m s rms(g) (white xi + smooth S(zeta))

* xi: fresh iid N(0, 1) per call, scaled to unit rms over the design cells;
* S(zeta): fresh iid N(0, 1) on the whole grid, Gaussian-smoothed with sigma corr_len_mm / h
  cells (`scipy.ndimage.gaussian_filter`, reflecting edges), cut to the design cells and scaled
  to unit rms;
* Phi: drawn once per seed like S(zeta) (smooth, unit rms) and kept for the whole run: a
  systematic bias that no averaging over steps removes;
* m = 1 + drift d / d_ref, d = mean |rho - rho_anchor| over design cells, where the anchor is
  the density of the last `on_fem` call (the first density evaluated until then), so the error
  grows as the design moves away from the last FEM-checked one;
* s = finetune_gain ** n_anchor (n_anchor = number of `on_fem` calls): 1.0 by default.

Objective and Gram: a surrogate never knows the true J, so the oracle never returns it as J.
Its J is the first-order estimate from the anchor, J_anchor + sum(g_tilde * (rho - rho_anchor)),
with J_anchor the truth's J at the anchor density (a FEM-checked one, or the first density
evaluated until the first `on_fem`, which in the hybrid loop is a FEM warm-up step). The
optimiser's update uses only dJ/drho, so J never changes the trajectory; it reaches the session's
objective record f and its objective stop rule. Those, and the change rule, also fire on
surrogate steps, so `OptSession.converged` is not a stop decision in a hybrid run: the hybrid
driver stops only by `trabec.hybrid.finish.FemFinish`, which judges FEM-evaluated steps only. In
a preview (no `on_fem` at all) the anchor stays the first density and this J is a long-range
extrapolation (off by a factor ~6 at the end of a cantilever run), so the preview's stop rule
reads the truth's J instead (`info["J_true"]`, uncharged; `trabec.hybrid.loop`).
G is all NaN: the truth's Gram matrix is state-derived and must not be used on a
surrogate step (the session does not read it).

Randomness: the fresh fields come from `numpy.random.default_rng([seed, stream, call])`, with the
oracle's own call counter, so a run is reproducible; Phi from `[seed, BIAS_STREAM]`.

The cosine is reported in density space over the design cells (`info["cos_true"]`), the same
quantity a trained surrogate is judged by, with the constant-field floor and the centred cosine
next to it as diagnostics (`info["cos_constant"]`, `info["cos_centred"]`;
`trabec.surrogate.metrics`). The oracle works at the sensitivity level, which any
physics' evaluator returns; it does not perturb the solver's state field.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, fields

import numpy as np
import torch
from scipy import ndimage

from trabec.problem.domain import Domain
from trabec.problem.problem import Problem
from trabec.surrogate.metrics import cosine_report
from trabec.topopt.optimize import Evaluation, Evaluator, FemEvaluator

WHITE_STREAM, SMOOTH_STREAM, BIAS_STREAM = 1, 2, 3
TRUTH_TOL = 1e-6
_AMPLITUDES = ("white", "smooth", "bias", "drift")  # scaled by the level in `preset`


@dataclass(frozen=True)
class ErrorModel:
    white: float = 0.0  # fresh iid noise, rms relative to rms(g) over design cells
    smooth: float = 0.0  # fresh Gaussian-smoothed noise (unit rms after smoothing), relative
    corr_len_mm: float = 12.0  # sigma of the smoothing kernel (also used for the bias field)
    bias: float = 0.0  # persistent multiplicative field: g * (1 + bias * Phi), Phi once per seed
    drift: float = 0.0  # all three scale by m = 1 + drift * d / d_ref
    d_ref: float = 0.05  # d = mean |rho - rho_anchor| over design cells

    def __post_init__(self) -> None:
        for name in _AMPLITUDES:
            v = getattr(self, name)
            if not (math.isfinite(v) and v >= 0.0):
                raise ValueError(f"ErrorModel.{name} must be finite and >= 0, got {v}")
        for name in ("corr_len_mm", "d_ref"):
            v = getattr(self, name)
            if not (math.isfinite(v) and v > 0.0):
                raise ValueError(f"ErrorModel.{name} must be positive, got {v}")

    @property
    def is_perfect(self) -> bool:
        return self.white == 0.0 and self.smooth == 0.0 and self.bias == 0.0

    @classmethod
    def preset(
        cls, spec: dict, level: float, *, filter_radius_mm: float | None = None
    ) -> ErrorModel:
        """The model of a prereg preset at error level `level`.

        The amplitudes white, smooth, bias and drift are `level` times the spec's values;
        corr_len_mm and d_ref are taken as given. `corr_len_radii` gives the correlation length
        in filter radii instead (corr_len_mm = corr_len_radii * filter_radius_mm, which must then
        be given). Unknown keys raise ValueError.
        """
        allowed = {f.name for f in fields(cls)} | {"corr_len_radii"}
        unknown = set(spec) - allowed
        if unknown:
            raise ValueError(
                f"error preset: unknown keys {sorted(unknown)}; known {sorted(allowed)}"
            )
        if "corr_len_radii" in spec and "corr_len_mm" in spec:
            raise ValueError("error preset: give corr_len_radii or corr_len_mm, not both")
        if not (math.isfinite(level) and level >= 0.0):
            raise ValueError(f"error level must be finite and >= 0, got {level}")
        kw = {k: level * float(spec[k]) for k in _AMPLITUDES if k in spec}
        for k in ("corr_len_mm", "d_ref"):
            if k in spec:
                kw[k] = float(spec[k])
        if "corr_len_radii" in spec:
            if filter_radius_mm is None:
                raise ValueError("error preset: corr_len_radii needs filter_radius_mm")
            kw["corr_len_mm"] = float(spec["corr_len_radii"]) * float(filter_radius_mm)
        return cls(**kw)


def _unit_rms(v: np.ndarray) -> np.ndarray:
    rms = math.sqrt(float(np.mean(v * v)))
    if rms == 0.0:
        raise ValueError("cannot scale an all-zero noise field to unit rms")
    return v / rms


class OracleSurrogate:
    """Evaluator: the truth's dJ/drho, corrupted by `error` on the design cells (module docstring).

    J is the first-order estimate from the anchor and G is NaN (module docstring), never the
    truth's. `on_fem(rho, J)` marks a FEM-checked density: the new drift and J anchor, and one
    more fine-tuning step for `finetune_gain`.
    """

    def __init__(
        self,
        truth: Evaluator,
        error: ErrorModel,
        domain: Domain,
        *,
        seed: int,
        finetune_gain: float = 1.0,
    ):
        if not (math.isfinite(finetune_gain) and finetune_gain > 0.0):
            raise ValueError(f"finetune_gain must be positive, got {finetune_gain}")
        design = domain.design.detach().cpu()
        if not bool(design.any()):
            raise ValueError("the domain has no design cells")
        self._truth, self.error, self.domain = truth, error, domain
        self.settings = getattr(truth, "settings", None)
        self.seed, self.finetune_gain = int(seed), float(finetune_gain)
        self._design = design.numpy()
        self._sigma_cells = error.corr_len_mm / domain.h_mm
        self._phi = self._smooth_field(np.random.default_rng([self.seed, BIAS_STREAM]))
        self._anchor: torch.Tensor | None = None
        self._anchor_J: torch.Tensor | None = None
        self._last: tuple[torch.Tensor, torch.Tensor] | None = None  # (rho, truth J), last call
        self.n_anchor = 0
        self.calls = 0

    def _smooth_field(self, rng: np.random.Generator) -> np.ndarray:
        zeta = rng.standard_normal(self._design.shape)
        smooth = ndimage.gaussian_filter(zeta, sigma=self._sigma_cells, mode="reflect")
        return _unit_rms(smooth[self._design])

    def _distance(self, rho: torch.Tensor, truth_J: torch.Tensor) -> float:
        if self._anchor is None:
            self._anchor = rho.detach().clone()
            self._anchor_J = truth_J.detach().double()
        diff = (rho.detach() - self._anchor.to(rho.device)).abs()
        return float(diff[self.domain.design.to(rho.device)].double().mean())

    def evaluate(self, rho: torch.Tensor, iteration: int) -> Evaluation:
        t0 = time.perf_counter()
        truth = self._truth.evaluate(rho, iteration)
        truth_seconds = time.perf_counter() - t0
        e = self.error
        self._last = (rho.detach().clone(), truth.J.detach().double())
        d = self._distance(rho, truth.J)
        m = 1.0 + e.drift * d / e.d_ref
        s = self.finetune_gain**self.n_anchor
        call = self.calls
        self.calls += 1

        g_full = truth.dJ_drho.detach()
        design_t = torch.from_numpy(self._design).to(g_full.device)
        g = g_full[design_t].double().cpu().numpy()
        rms_g = math.sqrt(float(np.mean(g * g)))
        noise = np.zeros_like(g)
        if e.white:
            xi = np.random.default_rng([self.seed, WHITE_STREAM, call]).standard_normal(g.shape)
            noise += e.white * _unit_rms(xi)
        if e.smooth:
            noise += e.smooth * self._smooth_field(
                np.random.default_rng([self.seed, SMOOTH_STREAM, call])
            )
        g_tilde = g * (1.0 + m * s * e.bias * self._phi) + m * s * rms_g * noise

        out = g_full.clone()
        out[design_t] = torch.from_numpy(g_tilde).to(device=out.device, dtype=out.dtype)
        norm_g, norm_t = float(np.linalg.norm(g)), float(np.linalg.norm(g_tilde))
        if norm_g == 0.0 or norm_t == 0.0:
            cos = 1.0 if norm_g == norm_t else 0.0
        else:
            cos = float(np.dot(g, g_tilde)) / (norm_g * norm_t)
        rel_err = float(np.linalg.norm(g_tilde - g)) / norm_g if norm_g else 0.0
        report = cosine_report(g_tilde, g)  # the floor and centred cosine next to cos_true
        step = (rho.detach() - self._anchor.to(rho.device)).double()
        J_hat = self._anchor_J.to(rho.device) + (out.double() * step).sum()
        J_true = float(truth.J)
        J_rel_err = abs(float(J_hat) - J_true) / abs(J_true) if J_true else 0.0
        info = {
            "converged": bool(truth.info["converged"]),
            "seconds": {"solve": 0.0, "sensitivity": 0.0},
            "charge": "surrogate",
            "truth_seconds": truth_seconds,
            "cos_true": cos,
            "cos_constant": report["cos_constant"],
            "cos_centred": report["cos_centred"],
            "rel_err": rel_err,
            "m": m,
            "d": d,
            "n_anchor": self.n_anchor,
            "J_rel_err": J_rel_err,  # diagnostics only, like cos_true
            # the truth's J: never charged, read only by a preview's stop rule (the plan's
            # favourable assumption, trabec.hybrid.loop) and by diagnostics
            "J_true": J_true,
        }
        if "scales" in truth.info:  # the conditions' per-case scales, not a cost
            info["scales"] = truth.info["scales"]
        J = J_hat.to(dtype=truth.J.dtype, device=truth.J.device)
        return Evaluation(J=J, dJ_drho=out, G=torch.full_like(truth.G, math.nan), info=info)

    def on_fem(self, rho: torch.Tensor, J: float | torch.Tensor | None = None) -> None:
        """A FEM evaluation checked `rho`: it becomes the drift anchor (d = 0 there) and the J
        anchor. `J` is the FEM's J there; without it the truth's J at `rho` is used (from the
        last call if it evaluated the same density, else one uncharged truth evaluation)."""
        rho = rho.detach().clone()
        if J is None:
            if self._last is not None and torch.equal(self._last[0], rho):
                J = self._last[1]
            else:
                J = self._truth.evaluate(rho, 0).J
        self._anchor = rho
        self._anchor_J = torch.as_tensor(J, dtype=torch.float64).detach().clone()
        self.n_anchor += 1


def truth_evaluator(problem: Problem, precond: str) -> FemEvaluator:
    """A fresh FEM evaluator for the oracle's truth: tol 1e-6 throughout, warm-started from its
    own last solution. A new instance on every call: never share it with a charged evaluator."""
    p = problem
    return FemEvaluator(p.domain, p.basis, p.cases, p.settings, precond=precond,
                        warm_start=True, tol_schedule=((0, TRUTH_TOL),))  # fmt: skip


class OracleSignal:
    """Trust-signal stand-in, larger = less trusted: log(1 - cos_true + 1e-6) + noise N(0, 1).

    `noise` sets how well it ranks the true error; it is tuned on the calibration split to a target
    rank correlation and the achieved one is recorded."""

    def __init__(self, noise: float, seed: int):
        if not (math.isfinite(noise) and noise >= 0.0):
            raise ValueError(f"noise must be finite and >= 0, got {noise}")
        self.noise = float(noise)
        self._rng = np.random.default_rng([int(seed)])

    def __call__(self, ev: Evaluation) -> float:
        value = math.log(max(1.0 - float(ev.info["cos_true"]), 0.0) + 1e-6)
        return value + self.noise * float(self._rng.standard_normal())


class NoSignal:
    """No trust signal: always 0.0 (FEM is then called by cadence and checks only)."""

    def __call__(self, ev: Evaluation) -> float:
        return 0.0
