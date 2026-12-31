"""Topology-optimisation loop (voxel SIMP + MMA) and the tuned FEM evaluator.

The loop sees the structure only through an `Evaluator`: given the physical density it returns the
robust compliance term J, dJ/drho and the Gram matrix G. `FemEvaluator` is the FEM baseline; a
surrogate implements the same protocol and can be swapped in mid-run (`OptSession.set_evaluator`,
or `OptSession.update_conditions` when the loads, supports or weights change too).

One iteration (`OptSession.step`):

* density: rho = physical_density(x) (filter + Heaviside projection at the scheduled beta), the
  problem's penalties and the volume fraction, and later the chain rule back from rho to x;
* solve and sensitivity: inside the evaluator (FEM: the batched PCG over all basis loads, then G,
  J and dJ/drho);
* update: one MMA step on the design cells.

The objective is f = J / J0 + sum_p w_p * p(rho) over the problem's penalties p, with
w_p = settings.penalties[p.name], and the constraint is volume_fraction(rho) / target - 1 <= 0,
both of order one as MMA needs. J0 is the J of the uniform design (see `OptSession`).

Stage seconds are mutually exclusive and cover the step: the session times every evaluate() call
itself and books any time the evaluator did not attribute to its own stages under "solve", so an
evaluator cannot under-report its cost (`seconds_total` is the wall time of the whole step).
On CUDA every stage boundary synchronises first. A step whose evaluation is not converged or not
finite raises RuntimeError: the loop never continues on numbers it cannot trust.

Convergence, only while beta is at the final value of its schedule (a design converged at
beta = 1 is grey and the later stages would still change it); whichever rule fires first stops:

* change: max |x_new - x| over design cells below `change_tol` for 3 iterations in a row;
* objective: |f_k - f_{k-w}| / |f_k| < `obj_tol` with w = `obj_window`, both steps at the final
  beta under the current conditions and the current evaluator (the f window restarts on
  `update_conditions` and `set_evaluator`), and the step's max change below `obj_change_cap`, so a
  stop cannot land in the middle of a change spike. f is the full objective MMA minimises (J / J0
  plus the penalty terms). At beta 8 the projection keeps a few cells moving ~0.03 per step while
  f is flat, so the change rule alone may never fire; speed claims are measured as time to a
  target quality, so the stop rule only bounds the run. With the defaults (obj_tol 1e-3, window
  10, cap 0.05, max_iter 300) the h = 6 example run stops on the objective rule: at step 187 under
  problem v1 (J 0.13 % above the J reached at step 200), at step 189 under problem v2.

Known limit: the MMA state (asymptotes, previous iterates) is not saved, so a run resumed from a
converged x (`x_init`) starts a fresh MMA, whose first steps can move the design noticeably before
it settles again.

The first step that meets a rule is recorded as `converged_at` and the rule as `converged_by`
("change" or "objective"; "change" if both fire on the same step) in every history row and in
`OptResult`, so time-to-quality never depends on `max_iter`.

Schedules: the beta schedule and the FEM tolerance schedule (the `iteration` argument of
`Evaluator.evaluate`) run on a schedule step that starts at 0 (or at the `beta_start` stage) and
restarts there on `update_conditions`, not on `set_evaluator`. The tolerance restart is not in
the plan; it makes the first steps under new conditions cheap again, like the beta restart.
"""

from __future__ import annotations

import json
import math
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Protocol

import torch
import torch.nn.functional as Fn
from scipy import ndimage

from trabec.fem.element import LOCAL_OFFSETS
from trabec.fem.solve import solve
from trabec.physics import physics_of
from trabec.physics.thermoelastic import coupled_sensitivity, coupled_solve
from trabec.problem.domain import Domain
from trabec.problem.loads import LoadBasis
from trabec.problem.problem import Penalty
from trabec.problem.reference import design_volume_fraction
from trabec.problem.spec import Case, RunSettings, ThermalMaterial
from trabec.topopt.density import physical_density, volume_fraction
from trabec.topopt.mma import MMAState, mma_update
from trabec.topopt.robust import (
    NotConverged,
    case_moments,
    check_scales,
    gram,
    gram_weights,
    objective_and_sensitivity,
    uniform_case_scales,
    void_removed_solve,
)
from trabec.topopt.stress import not_computed, stress_report

CONVERGED_STREAK = 3
BINARY_TOL = 1e-8
EVALUATOR_STAGES = {"solve", "sensitivity"}  # the only keys an evaluator may put in info["seconds"]
_OVER_REPORT_SLACK = 1e-3  # seconds an evaluator's stages may exceed the timed call (clock noise)


@dataclass
class Evaluation:
    J: torch.Tensor  # robust compliance term only (0-d)
    dJ_drho: torch.Tensor  # (nx, ny, nz)
    G: torch.Tensor  # (R, R) Gram matrix of the basis loads
    # Must hold "converged" (bool: J and dJ_drho can be trusted; FEM: every solve met its tol) and
    # "seconds" ({"solve": s, "sensitivity": s}); FemEvaluator adds the solver statistics.
    info: dict


class Evaluator(Protocol):
    def evaluate(self, rho: torch.Tensor, iteration: int) -> Evaluation: ...


def _sync(device: torch.device) -> None:
    if device.type == "cuda":
        torch.cuda.synchronize(device)


def _clock(device: torch.device) -> float:
    _sync(device)
    return time.perf_counter()


@dataclass(frozen=True)
class TolSchedule:
    """Solver tolerances of a run: (start, tol) by schedule step, as `FemEvaluator.tol_schedule`,
    and `stop_tol`, the tolerance at which the stop rule must be met (None: the scheduled one)."""

    steps: tuple[tuple[int, float], ...]
    stop_tol: float | None = None


# The one definition of every named schedule: runs and the research baselines read it here.
# "relaxed" is `p0 run --tol-schedule relaxed` (measured: docs/results/README.md).
# 120 is the start of the default final beta stage.
TOL_SCHEDULES = {
    "default": TolSchedule(((0, 1e-2), (20, 1e-5))),
    "loose": TolSchedule(((0, 1e-2), (120, 1e-4))),
    "looser": TolSchedule(((0, 3e-2), (80, 1e-2), (120, 1e-3))),
    "relaxed": TolSchedule(((0, 1e-2), (120, 1e-3)), stop_tol=1e-5),
}


def _scheduled(schedule: tuple[tuple[int, float], ...], iteration: int) -> float:
    """Value of the last (start, value) entry with start <= iteration."""
    value = schedule[0][1]
    for start, v in schedule:
        if start <= iteration:
            value = v
    return value


def _check_schedule(schedule: tuple[tuple[int, float], ...], name: str) -> None:
    starts = [s for s, _ in schedule]
    if not starts or starts[0] != 0 or starts != sorted(starts):
        raise ValueError(f"{name} must start at iteration 0 and be sorted, got {schedule}")


def as_scales(scales: Sequence[float] | torch.Tensor | dict, cases: list[Case]) -> torch.Tensor:
    """(C,) float64 CPU tensor of per-case scales, from one number per case (in case order) or
    {case name: scale} (e.g. a history row's or an `evaluate_binary` result's "scales")."""
    if isinstance(scales, dict):
        names = [c.name for c in cases]
        if set(scales) != set(names):
            raise ValueError(f"scales name cases {sorted(scales)}, the cases are {sorted(names)}")
        scales = [scales[n] for n in names]
    return torch.tensor(check_scales(scales, cases), dtype=torch.float64)


def scales_by_name(scales: torch.Tensor, cases: list[Case]) -> dict[str, float]:
    return {c.name: float(v) for c, v in zip(cases, scales, strict=True)}


def _solve_record(r) -> dict:
    """The per-solve numbers a coupled evaluation records for each of its solves."""
    return {
        "iters_max": int(r.iters.max()),
        "iters_sum": int(r.iters.sum()),
        "rel_res_max": float(r.rel_res.max()),
        "converged": r.converged,
    }


class FemEvaluator:
    """Robust compliance by FEM: one batched PCG over all basis loads, then G, J and dJ/drho.

    Any physics of `trabec.physics`: the settings' material type selects it (`physics_of`), which
    supplies the SIMP coefficient (E or k), its derivative and the element matrix, so an elastic
    and a conduction problem (heat inputs as loads, T = 0 nodes as supports, thermal compliance
    in W K) run through the same solve and the same robust objective. A coupled physics
    (thermo-elasticity) solves its temperatures first and gets its loads from them
    (`trabec.physics.thermoelastic`); its adjoint conduction solve is booked under "sensitivity".

    The evaluator carries the physics: basis loads and supports, the cases and `settings` (k and
    the material). A settings change therefore needs a new evaluator built for it; `OptSession`
    checks that the evaluator's `settings` match its own.

    Tuning: a loose tolerance early (`tol_schedule`, by the schedule step the loop passes, which
    restarts at 0 after a condition change) and the previous displacements as the initial guess
    (`warm_start`). Correctness never depends on the guess: every solve stops on its own true
    residual, and an unconverged solve is reported in `info["converged"]`. `precond` goes to
    `solve` unchanged. With `stop_tol` the session never stops on scheduled solves: once its stop
    rule fires it sets `confirming`, every later solve meets `stop_tol`, and the rule must be met
    again on those alone (`OptSession`). Void cells are not part of the mesh (`active =
    domain.active`) and carry no coefficient (c = 0); only design cells take the SIMP floor cmin,
    solid cells c0. A void cell with cmin would tie the body to the nodes the solver fixes because
    only void touches them: false supports.

    Per-case scales: J = sum_c w_c (mean_c + k std_c) / scale_c (`robust_objective`), so the
    case weights read as importance, not load magnitude. By default the scales are
    `uniform_case_scales` at the run's volume fraction (`settings.volume_fraction`, or
    `scales_volume_fraction`, e.g. a reference's achieved fraction for an equal-mass
    comparison): one tol-1e-8 solve of the uniform design, made on the first `evaluate` (booked
    under "solve") or the first read of `scales`. They belong to the conditions: an evaluator
    built for new conditions computes its own, and `warm_start_from` takes them over only from
    an evaluator for the same domain, basis, cases, settings and fraction. `scales` (one positive
    number per case, or {case name: scale}) fixes them instead. Every `info` holds them as
    {case name: scale}.
    """

    def __init__(
        self,
        domain: Domain,
        basis: LoadBasis,
        cases: list[Case],
        settings: RunSettings,
        *,
        precond: str = "mg",
        warm_start: bool = True,
        tol_schedule: tuple[tuple[int, float], ...] = TOL_SCHEDULES["default"].steps,
        stop_tol: float | None = None,
        device="cpu",
        dtype: torch.dtype = torch.float64,
        max_iter: int = 20000,
        scales: Sequence[float] | torch.Tensor | dict | None = None,
        scales_volume_fraction: float | None = None,
    ):
        _check_schedule(tol_schedule, "tol_schedule")
        self.domain, self.cases, self.settings = domain, cases, settings
        self.basis = basis
        self.scales_volume_fraction = float(
            settings.volume_fraction if scales_volume_fraction is None else scales_volume_fraction
        )
        self._scales = None if scales is None else as_scales(scales, cases)
        self.precond, self.warm_start, self.tol_schedule = precond, warm_start, tol_schedule
        self.stop_tol = stop_tol
        self.confirming = False  # set by the session: every solve meets stop_tol
        self.device, self.dtype, self.max_iter = torch.device(device), dtype, max_iter
        self.physics = physics_of(settings.material)
        self.physics.check_basis(basis, tuple(domain.design.shape))
        self.h = domain.h_mm
        self.ke = self.physics.ke.to(self.device)  # float64; solve casts it to the work dtype
        self.F = basis.F.to(device=self.device, dtype=dtype)
        self.F64 = basis.F.to(device=self.device, dtype=torch.float64)
        self.fixed = basis.fixed.to(self.device)
        self.active = domain.active.to(self.device)
        self.u: torch.Tensor | None = None  # last solution, float64 (R, d, nx+1, ny+1, nz+1)
        # coupled physics only: last temperatures and adjoint temperatures (R, 1, N...)
        self.theta: torch.Tensor | None = None
        self.lam: torch.Tensor | None = None

    def warm_start_from(self, other: object) -> None:
        """Take `other`'s last state fields as this evaluator's first initial guess.

        Used when the session swaps evaluators. With the same basis loads (weights, sigma or k
        changed) they solve the previous step's density, which the last MMA move changed only a
        little: as good a guess as inside a run. With changed loads or supports they are only a
        guess, which may cost more iterations than zero if a load changed a lot but never accuracy
        (PCG accepts any start, convergence is decided on the true residual, newly fixed dofs are
        zeroed by `solve`). Dropped when the shapes do not match.
        """
        u = getattr(other, "u", None)
        if self.warm_start and isinstance(u, torch.Tensor) and u.shape == self.F.shape:
            self.u = u.to(self.device)
            for name in ("theta", "lam"):
                t = getattr(other, name, None)
                if self.physics.coupled and isinstance(t, torch.Tensor):
                    setattr(self, name, t.to(self.device))
        same_conditions = (
            isinstance(other, FemEvaluator)
            and other.domain is self.domain
            and other.basis is self.basis
            and other.cases is self.cases
            and other.settings == self.settings
            and other.scales_volume_fraction == self.scales_volume_fraction
        )
        if self._scales is None and same_conditions and other._scales is not None:
            self._scales = other._scales

    @property
    def scales(self) -> torch.Tensor:
        """(C,) float64 per-case scales, computed once (see the class docstring)."""
        if self._scales is None:
            on_device = self.basis.to(self.device, torch.float64)
            self._scales = uniform_case_scales(
                self.domain,
                on_device,
                self.cases,
                self.settings,
                self.scales_volume_fraction,
                precond=self.precond,
                max_iter=self.max_iter,
            )
        return self._scales

    def evaluate(self, rho: torch.Tensor, iteration: int) -> Evaluation:
        dev = self.device
        t0 = _clock(dev)
        scales = self.scales  # the first call solves the uniform design (booked under "solve")
        rho64 = rho.detach().to(device=dev, dtype=torch.float64)
        tol = _scheduled(self.tol_schedule, iteration)
        if self.stop_tol is not None and self.confirming:
            tol = min(tol, self.stop_tol)
        if self.physics.coupled:
            return self._evaluate_coupled(rho, rho64, tol, scales, t0)
        E = self.physics.coefficient(rho64, self.active)  # 0 on void: no ground springs
        has_conv = getattr(self.physics, "has_convection", False)
        conv = self.physics.convection_of(rho64, self.h, self.active) if has_conv else None
        x0 = self.u if self.warm_start else None
        r = solve(
            E,
            self.F,
            self.fixed,
            self.ke,
            self.h,
            x0=x0,
            tol=tol,
            max_iter=self.max_iter,
            precond=self.precond,
            active=self.active,
            conv=conv,
        )
        t1 = _clock(dev)
        dE = self.physics.coefficient_derivative(rho64)
        G = gram(self.F64, r.u)
        extra = (
            (lambda U, V: -self.physics.convection_sensitivity(U, V, rho64, self.h, self.active))
            if has_conv
            else None
        )
        J, dJ = objective_and_sensitivity(
            G,
            r.u,
            self.cases,
            self.settings.k,
            dE,
            self.ke,
            self.h,
            scales=scales,
            extra_sens=extra,
        )
        t2 = _clock(dev)
        if r.converged:  # never warm-start from a solution that did not meet its tolerance
            self.u = r.u
        info = {
            "converged": r.converged,
            "physics": self.physics.name,
            "preconditioner": r.preconditioner,
            "tol": tol,
            "warm_start": x0 is not None,
            "iters": r.iters.tolist(),
            "iters_max": int(r.iters.max()),
            "iters_sum": int(r.iters.sum()),
            "true_res_evals": r.true_res_evals.tolist(),
            "true_res_evals_sum": int(r.true_res_evals.sum()),
            "rel_res_max": float(r.rel_res.max()),
            "scales": scales_by_name(scales, self.cases),
            "seconds": {"solve": t1 - t0, "sensitivity": t2 - t1},
        }
        dJ = dJ.to(device=rho.device, dtype=rho.dtype)
        return Evaluation(J=J, dJ_drho=dJ, G=G, info=info)

    def _evaluate_coupled(self, rho, rho64, tol: float, scales, t0: float) -> Evaluation:
        """`evaluate` for a coupled physics: temperatures, loads, displacements, then the adjoint
        conduction solve inside the sensitivity (`trabec.physics.thermoelastic`)."""
        dev, warm = self.device, self.warm_start
        basis = self.basis.to(dev, torch.float64)
        fields = self.physics.fields(rho64, self.active)
        opts = {"tol": tol, "max_iter": self.max_iter, "precond": self.precond, "dtype": self.dtype}
        x0, theta0 = (self.u, self.theta) if warm else (None, None)
        sol = coupled_solve(self.physics, fields, basis, self.h, self.active, x0=x0,
                            theta0=theta0, **opts)  # fmt: skip
        t1 = _clock(dev)
        G = gram(sol.F, sol.u)
        J, W = gram_weights(G, self.cases, self.settings.k, scales)
        sens = coupled_sensitivity(self.physics, rho64, sol, W, basis, self.h, self.active,
                                   fields, lam0=self.lam if warm else None, **opts)  # fmt: skip
        t2 = _clock(dev)
        solves = {"elastic": sol.elastic, "thermal": sol.thermal, "adjoint": sens.adjoint}
        converged = all(r.converged for r in solves.values() if r is not None)
        if converged:  # never warm-start from solutions that did not meet their tolerance
            self.u, self.theta = sol.u, sol.theta
            self.lam = None if sens.adjoint is None else sens.adjoint.u
        r = sol.elastic
        info = {
            "converged": converged,
            "physics": self.physics.name,
            "preconditioner": r.preconditioner,
            "tol": tol,
            "warm_start": x0 is not None,
            "iters": r.iters.tolist(),
            "iters_max": int(r.iters.max()),
            "iters_sum": int(r.iters.sum()),
            "true_res_evals": r.true_res_evals.tolist(),
            "true_res_evals_sum": int(r.true_res_evals.sum()),
            "rel_res_max": float(r.rel_res.max()),
            "coupled": {name: _solve_record(s) for name, s in solves.items() if s is not None},
            "scales": scales_by_name(scales, self.cases),
            "seconds": {"solve": t1 - t0, "sensitivity": t2 - t1},
        }
        dJ = sens.dJ.to(device=rho.device, dtype=rho.dtype)
        return Evaluation(J=J, dJ_drho=dJ, G=G, info=info)


@dataclass
class OptConfig:
    max_iter: int = 300  # a bound only: the default h = 6 example run stops by its rules at ~190
    radius_mm: float = 6.0  # at least 2 cells; raised to 2*h if smaller
    beta_schedule: tuple[tuple[int, float], ...] = ((0, 1.0), (40, 2.0), (80, 4.0), (120, 8.0))
    change_tol: float = 0.01  # max |x_new - x| below this for 3 iterations in a row
    move: float = 0.2
    obj_window: int = 10  # objective rule: compare f with f obj_window steps earlier ...
    obj_tol: float = 1e-3  # ... and stop when the relative difference is below this
    obj_change_cap: float = 0.05  # ... and the step's max change is below this


@dataclass
class OptResult:
    x: torch.Tensor
    rho: torch.Tensor
    history: list[dict] = field(default_factory=list)
    converged: bool = False
    converged_at: int | None = None  # first iteration that met a convergence rule
    converged_by: str | None = None  # "change" or "objective"
    J0: float | None = None  # the objective scale used (pass it on to continue the same objective)
    # per-case scales of the last step ({case name: scale}, None if the evaluator reports none);
    # pass them to `evaluate_binary` so its J uses the same scales as the optimisation
    scales: dict | None = None


def _check_settings_matches(settings: RunSettings, evaluator: object) -> None:
    ev_settings = getattr(evaluator, "settings", None)
    if ev_settings is not None and ev_settings != settings:
        raise ValueError(
            "the evaluator was built for different RunSettings than the session's; build a new "
            "evaluator for the new settings (it carries the cases, the basis and k)"
        )


def _check_penalties(settings: RunSettings, penalties: tuple[Penalty, ...]) -> None:
    names = [p.name for p in penalties]
    if len(set(names)) != len(names) or set(names) != set(settings.penalties):
        raise ValueError(
            f"the session has penalties {names} but the settings weight "
            f"{sorted(settings.penalties)}; give one weight per penalty (a penalty to switch off "
            "keeps its name with weight 0)"
        )


@dataclass
class _Timed:
    ev: Evaluation
    J: float
    seconds: dict  # the evaluator's own stages
    unattributed: float  # evaluate() wall time the stages do not cover, >= 0
    elapsed: float  # evaluate() wall time


class OptSession:
    """The optimisation one step at a time, so a live view can redraw after each step.

    `iteration` counts all steps. The beta and tolerance schedules, J0, the MMA history, the
    convergence state and `converged_at` restart on `update_conditions`; `set_evaluator` keeps
    them all.

    `penalties` are the problem's extra objective terms (`Problem.penalties`), weighted by
    `settings.penalties[name]`; the names must match the settings' weights exactly (ValueError
    otherwise). Every penalty is evaluated each step, also at weight 0, and recorded unweighted in
    the history row under "penalties".

    Start of the schedules: by default at step 0 (beta 1), with or without `x_init`; that is what
    trabecing from a reference design uses. `beta_start` starts at the first stage whose beta is
    >= beta_start and offsets the schedule step to that stage's start, so a design already
    optimised at that beta is not undone by a soft projection (the tolerance schedule follows the
    same step, i.e. a late start also gets the late, tight tolerance). `update_conditions` restarts
    at the same stage. Q4 scatter runs all start cold from the same init (no `beta_start`).

    Stop rule: an evaluator with a `stop_tol` (looser scheduled solves) cannot end the run on them.
    When a rule fires, its counts restart and every later solve is made at `stop_tol`; the run has
    converged when a rule is met again on those steps alone.

    J0, the objective scale, is the J of the uniform design: design variables equal to the volume
    fraction on every design cell, through the same filter and projection at the start stage's
    beta, under the current conditions and the current evaluator. Without `x_init` that is the
    first step's own design, so it costs nothing; with `x_init` (or after `update_conditions`,
    where it is recomputed) the first step makes one extra evaluation of the uniform design, booked
    in that step's stage seconds and flagged by the row's "J0_evaluated". The uniform design keeps
    J0, and with it the balance between compliance and the penalties, the same for every start, so
    a warm start optimises the same objective as a cold one. An explicit `J0` overrides it (until
    `update_conditions`).
    """

    def __init__(
        self,
        domain: Domain,
        settings: RunSettings,
        evaluator: Evaluator,
        cfg: OptConfig | None = None,
        x_init: torch.Tensor | None = None,
        *,
        penalties: Sequence[Penalty] = (),
        beta_start: float | None = None,
        J0: float | None = None,
    ):
        self.cfg = cfg if cfg is not None else OptConfig()
        if J0 is not None and not (math.isfinite(J0) and J0 > 0.0):
            raise ValueError(f"J0 must be positive and finite, got {J0}")
        _check_schedule(self.cfg.beta_schedule, "beta_schedule")
        if self.cfg.obj_window < 1:
            raise ValueError(f"obj_window must be >= 1, got {self.cfg.obj_window}")
        self._sched_start = 0
        if beta_start is not None:
            later = [s for s, b in self.cfg.beta_schedule if b >= beta_start]
            if not later:
                raise ValueError(
                    f"beta_start {beta_start} exceeds every beta of {self.cfg.beta_schedule}"
                )
            self._sched_start = later[0]
        self.domain = domain
        self.radius_mm = max(self.cfg.radius_mm, 2.0 * domain.h_mm)
        design = domain.design
        uniform = torch.where(design, settings.volume_fraction, 0.0).to(torch.float64)
        if x_init is None:
            x = uniform
        else:
            if x_init.shape != design.shape:
                raise ValueError(f"x_init must be {tuple(design.shape)}, got {tuple(x_init.shape)}")
            x = x_init.detach().clone()
        self.x = x
        # x is the uniform design until the first MMA update (then J0 needs its own evaluation)
        self._x_uniform = x_init is None
        self.iteration = 0
        self.history: list[dict] = []
        self.evaluator: Evaluator | None = None
        self.penalties: tuple[Penalty, ...] = tuple(penalties)
        self._set_conditions(settings, evaluator, J0)

    def _set_conditions(
        self, settings: RunSettings, evaluator: Evaluator, J0: float | None = None
    ) -> None:
        _check_settings_matches(settings, evaluator)
        _check_penalties(settings, self.penalties)
        self.settings, self.evaluator = settings, evaluator
        self._sched = self._sched_start  # schedule step: beta and tolerance
        self._J0: float | None = J0
        self._mma: MMAState | None = None
        self._streak = 0
        self._f_final: list[float] = []  # f of the steps at the final beta, current conditions
        self._beta = _scheduled(self.cfg.beta_schedule, self._sched_start)
        self._confirming = False  # the stop rule fired on scheduled solves: solve at stop_tol
        self.converged = False
        self.converged_at: int | None = None
        self.converged_by: str | None = None

    def _adopt(self, evaluator: Evaluator) -> None:
        adopt = getattr(evaluator, "warm_start_from", None)
        if callable(adopt) and evaluator is not self.evaluator:
            adopt(self.evaluator)

    def update_conditions(
        self,
        settings: RunSettings,
        evaluator: Evaluator,
        *,
        penalties: Sequence[Penalty] | None = None,
    ) -> None:
        """Loads, supports or weights changed while running.

        Keeps x; recomputes J0 (the uniform design under the new conditions), resets the MMA
        state, both convergence rules and `converged_at`, and restarts the beta and tolerance
        schedules (at the start stage, see `beta_start`); the next step uses the new conditions.
        `evaluator` must be built for `settings` (ValueError if its `settings` attribute
        disagrees): the session itself only uses the settings' volume fraction and penalty
        weights. `penalties` replaces the session's penalties (None keeps them); their names must
        match the new weights. If the evaluator offers `warm_start_from`, it receives the old
        evaluator to reuse what it holds as a first guess.
        """
        _check_settings_matches(settings, evaluator)
        new = self.penalties if penalties is None else tuple(penalties)
        _check_penalties(settings, new)
        self._adopt(evaluator)
        self.penalties = new
        self._set_conditions(settings, evaluator)

    def set_evaluator(self, evaluator: Evaluator, reset_convergence: bool = False) -> None:
        """Swap the evaluator (e.g. FEM <-> surrogate) under the same conditions.

        Keeps x, the beta stage, the MMA state and J0 (J0 only scales the objective, so keeping it
        keeps the scale MMA has been seeing; it is not a quality target). The objective rule's f
        window restarts, so it never compares f from two evaluators. The change streak,
        `converged`, `converged_at` and `converged_by` are kept, so a run that converged under the
        old evaluator stays converged (`optimize` would stop); pass `reset_convergence=True` to
        clear them, e.g. to let FEM confirm a surrogate's converged design. The evaluator must be
        built for the session's settings.
        """
        _check_settings_matches(self.settings, evaluator)
        self._adopt(evaluator)
        self.evaluator = evaluator
        self._f_final = []
        if reset_convergence:
            self._streak = 0
            self.converged, self.converged_at, self.converged_by = False, None, None

    @property
    def rho(self) -> torch.Tensor:
        """Physical density of the current x at the current beta stage.

        That is the beta of the last step, or the first beta of the schedule before the first step
        and right after `update_conditions`.
        """
        with torch.no_grad():
            return physical_density(self.x, self.domain, self.radius_mm, self._beta)

    def _evaluate(self, rho: torch.Tensor, what: str) -> _Timed:
        """Timed `evaluate` at the current schedule step, with every check on its result."""
        dev = self.x.device
        if getattr(self.evaluator, "stop_tol", None) is not None:
            self.evaluator.confirming = self._confirming
        t0 = _clock(dev)
        ev = self.evaluator.evaluate(rho, self._sched)
        t1 = _clock(dev)
        it = self.iteration
        if "converged" not in ev.info or "seconds" not in ev.info:
            raise ValueError(f"iteration {it}: Evaluation.info must hold 'converged' and 'seconds'")
        if not ev.info["converged"]:
            raise RuntimeError(
                f"iteration {it}: the evaluation of {what} did not converge "
                f"(info: { {k: v for k, v in ev.info.items() if k != 'seconds'} }); stopping"
            )
        extra = set(ev.info["seconds"]) - EVALUATOR_STAGES
        if extra:
            raise ValueError(
                f"iteration {it}: evaluator stage seconds may only be {sorted(EVALUATOR_STAGES)}, "
                f"got {sorted(extra)}"
            )
        seconds = {k: float(v) for k, v in ev.info["seconds"].items()}
        unattributed = (t1 - t0) - sum(seconds.values())
        if unattributed < -_OVER_REPORT_SLACK:
            raise ValueError(
                f"iteration {it}: the evaluator reports {sum(seconds.values()):.4f} s of stages "
                f"but evaluate() took {t1 - t0:.4f} s"
            )
        J = float(ev.J.detach())
        if not math.isfinite(J) or not bool(torch.isfinite(ev.dJ_drho).all()):
            raise RuntimeError(
                f"iteration {it}: J or dJ_drho of {what} is not finite (J = {J}); stopping"
            )
        return _Timed(ev, J, seconds, max(unattributed, 0.0), t1 - t0)

    def _uniform_J0(self, beta: float) -> _Timed:
        """Evaluation of the uniform design for J0, aside from the step.

        Built in float64 like the cold start's x, and solved from a cold start: an evaluator
        that keeps a warm-start guess (`u`) has it cleared for this call, so J0 depends only on
        the conditions and the evaluator's configuration and equals a fresh session's first J bit
        for bit (a warm guess would move it by up to the solver tolerance, 1e-2 at schedule step
        0). The guess is restored afterwards, so the step's own solve still starts from the
        solution of the design it is about to solve.
        """
        design = self.domain.design.to(self.x.device)
        uniform = torch.where(design, self.settings.volume_fraction, 0.0).to(torch.float64)
        with torch.no_grad():
            rho = physical_density(uniform, self.domain, self.radius_mm, beta)
        keeps_guess = hasattr(self.evaluator, "u")
        guess = getattr(self.evaluator, "u", None)
        if keeps_guess:
            self.evaluator.u = None
        try:
            timed = self._evaluate(rho, "the uniform design (J0)")
        finally:
            if keeps_guess:
                self.evaluator.u = guess
        return timed

    def step(self) -> dict:
        cfg, domain, settings = self.cfg, self.domain, self.settings
        dev = self.x.device
        beta = _scheduled(cfg.beta_schedule, self._sched)
        it = self.iteration
        start = _clock(dev)

        aside: _Timed | None = None
        if self._J0 is None and not self._x_uniform:
            aside = self._uniform_J0(beta)
            if aside.J <= 0.0:
                raise RuntimeError(f"iteration {it}: J0 = {aside.J} must be positive to scale J")
            self._J0 = aside.J
        t_aside = _clock(dev)

        x = self.x.detach().clone().requires_grad_(True)
        with torch.enable_grad():
            rho = physical_density(x, domain, self.radius_mm, beta)
        t0 = _clock(dev)
        main = self._evaluate(rho.detach(), "the design")
        t1 = _clock(dev)
        ev, J = main.ev, main.J
        if self._J0 is None:  # x is the uniform design: its J is J0
            if J <= 0.0:
                raise RuntimeError(f"iteration {it}: J0 = {J} must be positive to scale J")
            self._J0 = J
        with torch.enable_grad():
            pen = [p.fn(rho) for p in self.penalties]
            vol = volume_fraction(rho, domain)
            surrogate = (rho * (ev.dJ_drho / self._J0).detach()).sum()
            for p, v in zip(self.penalties, pen, strict=True):
                surrogate = surrogate + settings.penalties[p.name] * v
            (df_dx,) = torch.autograd.grad(surrogate, x, retain_graph=True)
            (dv_dx,) = torch.autograd.grad(vol, x)
        pen, vol = [v.detach() for v in pen], vol.detach()
        f = J / self._J0
        for p, v in zip(self.penalties, pen, strict=True):
            f = f + settings.penalties[p.name] * float(v)
        g = (vol / settings.volume_fraction - 1.0).reshape(1)
        g_grad = (dv_dx / settings.volume_fraction)[None]
        t2 = _clock(dev)

        x_new, self._mma = mma_update(
            self.x, df_dx, g, g_grad, self._mma, move=cfg.move, mask=domain.design
        )
        change = float((x_new - self.x).abs()[domain.design].max())
        self.x = x_new
        self._x_uniform = False
        self._beta = beta
        end = _clock(dev)

        final_beta = beta == cfg.beta_schedule[-1][1]
        self._streak = self._streak + 1 if (final_beta and change < cfg.change_tol) else 0
        flat = False
        if final_beta:
            self._f_final.append(f)
            w = cfg.obj_window
            if len(self._f_final) > w:
                stalled = abs(f - self._f_final[-1 - w]) < cfg.obj_tol * abs(f)
                flat = stalled and change < cfg.obj_change_cap
        met = self._streak >= CONVERGED_STREAK or flat
        confirm = getattr(self.evaluator, "stop_tol", None) is not None and not self._confirming
        if met and confirm and not self.converged:
            # a scheduled solve never declares convergence: count again, on tight solves only
            self._confirming, self._streak, self._f_final = True, 0, []
        elif met and not self.converged:
            self.converged, self.converged_at = True, it
            self.converged_by = "change" if self._streak >= CONVERGED_STREAK else "objective"

        # stages tile the step: each evaluation's own stages, its unattributed time under
        # "solve", and the rest (density pipelines, penalties, chain rule) under "density"
        seconds = dict(main.seconds)
        evaluated, unattributed = main.elapsed, main.unattributed
        if aside is not None:
            for k, v in aside.seconds.items():
                seconds[k] = seconds.get(k, 0.0) + v
            evaluated += aside.elapsed
            unattributed += aside.unattributed
        seconds["solve"] = seconds.get("solve", 0.0) + unattributed
        aside_rest = 0.0 if aside is None else (t_aside - start) - aside.elapsed
        seconds["density"] = aside_rest + (t0 - t_aside) + (t2 - t1)
        seconds["update"] = end - t2
        row = {
            "iteration": it,
            "schedule_step": self._sched,
            "J": J,
            "J0": self._J0,
            "J0_evaluated": aside is not None,
            "f": f,
            "penalties": {p.name: float(v) for p, v in zip(self.penalties, pen, strict=True)},
            "volume": float(vol),
            "change": change,
            "beta": beta,
            "seconds": seconds,
            "seconds_evaluate": evaluated,
            "seconds_unattributed": unattributed,  # booked under "solve"
            "seconds_total": end - start,
            "converged": self.converged,
            "converged_at": self.converged_at,
            "converged_by": self.converged_by,
            "scales": ev.info.get("scales"),
            "info": {k: v for k, v in ev.info.items() if k not in ("seconds", "scales")},
        }
        self.history.append(row)
        self.iteration += 1
        self._sched += 1
        return row

    def state(self) -> dict:
        """Everything the next step depends on besides the evaluator: x, the step and schedule
        counters, J0, the MMA history, the convergence state and the history rows, so a run can
        be continued in another process (`restore`). Tensors and plain values only (the MMA
        history as tensors, the rows JSON-normalised), so `torch.load(weights_only=True)` reads
        it. The evaluator is rebuilt there for the same conditions; its warm-start guess is not
        kept, so the first resumed solve starts cold: the same result to the solver tolerance,
        bit for bit only without warm start (pass the evaluator's scales back too, or they are
        solved again)."""
        mma = None
        if self._mma is not None:
            m = self._mma
            mma = {
                "iteration": m.iteration,
                **{
                    k: None if getattr(m, k) is None else torch.from_numpy(getattr(m, k).copy())
                    for k in ("sel", "x_prev1", "x_prev2", "low", "upp")
                },
            }
        return {
            "x": self.x.detach().cpu().clone(),
            "iteration": self.iteration,
            "sched": self._sched,
            "sched_start": self._sched_start,
            "J0": self._J0,
            "mma": mma,
            "streak": self._streak,
            "f_final": [float(f) for f in self._f_final],
            "beta": float(self._beta),
            "x_uniform": self._x_uniform,
            "confirming": self._confirming,
            "converged": self.converged,
            "converged_at": self.converged_at,
            "converged_by": self.converged_by,
            "history": json.loads(json.dumps(self.history)),
        }

    def restore(self, state: dict) -> None:
        """Continue from `state()` of a session built for the same domain, settings and config
        (the caller checks the conditions; the design shape is checked here)."""
        x = state["x"]
        if x.shape != self.domain.design.shape:
            raise ValueError(f"state x must be {tuple(self.domain.design.shape)}, got {x.shape}")
        self.x = x.to(self.x.device, self.x.dtype).clone()
        self.iteration = state["iteration"]
        self._sched, self._sched_start = state["sched"], state["sched_start"]
        self._J0, self._mma = state["J0"], None
        if state["mma"] is not None:
            m = state["mma"]
            arrays = {
                k: None if m[k] is None else m[k].numpy()
                for k in ("sel", "x_prev1", "x_prev2", "low", "upp")
            }
            self._mma = MMAState(iteration=m["iteration"], **arrays)
        self._streak, self._f_final = state["streak"], list(state["f_final"])
        self._beta, self._x_uniform = state["beta"], state["x_uniform"]
        self._confirming = state.get("confirming", False)
        self.converged = state["converged"]
        self.converged_at, self.converged_by = state["converged_at"], state["converged_by"]
        self.history = list(state["history"])

    def result(self) -> OptResult:
        return OptResult(
            x=self.x.clone(),
            rho=self.rho,
            history=list(self.history),
            converged=self.converged,
            converged_at=self.converged_at,
            converged_by=self.converged_by,
            J0=self._J0,
            scales=self.history[-1]["scales"] if self.history else None,
        )


def optimize(
    domain: Domain,
    settings: RunSettings,
    evaluator: Evaluator,
    cfg: OptConfig | None = None,
    x_init: torch.Tensor | None = None,
    callback=None,
    *,
    penalties: Sequence[Penalty] = (),
    beta_start: float | None = None,
    J0: float | None = None,
) -> OptResult:
    """Run `OptSession.step` until converged or `cfg.max_iter` steps; callback(session, row).

    `penalties`, `beta_start` and `J0` as in `OptSession`; for an example problem pass
    `penalties=problem.penalties`.
    """
    session = OptSession(
        domain, settings, evaluator, cfg, x_init, penalties=penalties, beta_start=beta_start, J0=J0
    )
    while session.iteration < session.cfg.max_iter and not session.converged:
        row = session.step()
        if callback is not None:
            callback(session, row)
    return session.result()


def prolong_design(x: torch.Tensor, src: Domain, dst: Domain) -> torch.Tensor:
    """Design variables of `src` on the grid of `dst` (coarse-to-fine start).

    Trilinear interpolation between cell centres, using design cells of `src` only (weights
    renormalised), so solid and void cells do not leak in. A `dst` design cell with no `src`
    design cell around it gets the `src` design mean. Non-design cells of `dst` are 0. Both grids
    must cover the same box (same origin and extent; ValueError otherwise).
    """
    extent = [[n * d.h_mm for n in d.design.shape] for d in (src, dst)]
    for name, a, b in (("origin", src.origin_mm, dst.origin_mm), ("extent", *extent)):
        if any(abs(u - v) > 1e-9 * max(1.0, abs(u)) for u, v in zip(a, b, strict=True)):
            raise ValueError(f"src and dst grids differ in {name}: {tuple(a)} vs {tuple(b)}")
    w = src.design.to(x.dtype)
    size = tuple(dst.design.shape)

    def up(field: torch.Tensor) -> torch.Tensor:
        return Fn.interpolate(field[None, None], size=size, mode="trilinear", align_corners=False)[
            0, 0
        ]

    num, den = up(x.detach() * w), up(w)
    mean = x.detach()[src.design].mean()
    out = torch.where(den > 1e-12, num / den.clamp(min=1e-12), mean)
    return torch.where(dst.design.to(out.device), out.clamp(0.0, 1.0), torch.zeros_like(out))


def binarize(rho: torch.Tensor, domain: Domain, volume_fraction: float) -> torch.Tensor:
    """0/1 design: solid cells plus the round(volume_fraction * n) densest design cells.

    Choosing a count is the threshold that hits the volume to one cell. Ties are broken by a
    stable sort over the design cells in flat (x, y, z) index order: of equal densities the cell
    with the lower flat index is taken first, so the result is deterministic.
    """
    design = domain.design.to(rho.device)
    values = rho.detach()[design]
    k = round(volume_fraction * values.numel())
    order = torch.sort(values, descending=True, stable=True).indices
    chosen = torch.zeros_like(values, dtype=torch.bool)
    chosen[order[:k]] = True
    out = domain.solid.to(rho.device).clone()
    out[design] = chosen
    return out


def _cells_touching(nodes: torch.Tensor) -> torch.Tensor:
    """Cells (nx, ny, nz) with at least one of their 8 corner nodes in the node mask."""
    nx, ny, nz = (s - 1 for s in nodes.shape)
    out = torch.zeros(nx, ny, nz, dtype=torch.bool, device=nodes.device)
    for ix, iy, iz in LOCAL_OFFSETS:
        out |= nodes[ix : ix + nx, iy : iy + ny, iz : iz + nz]
    return out


def connectivity(
    material: torch.Tensor, basis: LoadBasis, used: list[int], *, require_supports: bool = True
) -> dict:
    """Face-connected components of `material` and whether loads and supports share one.

    Components use the 6 face neighbours. That is stricter than the FEM, where hex8 cells that
    share only an edge or a corner are still coupled, so designs held together only by edges or
    corners are refused although FEM would solve them; for a printed part that is intended.

    Every basis load in `used` must have material cells touching its loaded nodes (forces or heat
    inputs, `LoadBasis.loaded_nodes`; a load that only sets a uniform temperature offset has none),
    the supports (fixed nodes) must too, and the cooled nodes if a used load has a heat input,
    and all those cells must lie in one face-connected component.
    Returns {"components": int, "connected": bool, "reason": str}.
    """
    mat = material.detach().cpu().numpy()
    labels, n = ndimage.label(mat, structure=ndimage.generate_binary_structure(3, 1))
    labels = torch.from_numpy(labels)
    material = material.detach().cpu()
    groups = {f"load {basis.names[i]!r}": basis.loaded_nodes(i) for i in used}
    groups = {what: nodes for what, nodes in groups.items() if nodes is not None}
    if require_supports or bool(basis.fixed.any()):
        groups["supports"] = basis.fixed
    if basis.thermal is not None and any(bool(basis.thermal.Q[i].ne(0).any()) for i in used):
        groups["cooled nodes"] = basis.thermal.fixed  # heat must reach the cooled boundary
    found: set[int] = set()
    for what, nodes in groups.items():
        cells = _cells_touching(nodes.cpu()) & material
        if not bool(cells.any()):
            return {"components": n, "connected": False, "reason": f"{what} has no material cell"}
        found |= set(labels[cells].unique().tolist())
    if len(found) > 1:
        reason = f"loads and supports lie in {len(found)} different components"
        return {"components": n, "connected": False, "reason": reason}
    return {"components": n, "connected": True, "reason": ""}


def used_loads(basis: LoadBasis, cases: list[Case]) -> list[int]:
    """Indices of the basis loads some case of nonzero weight uses (in its mean, covariance or
    scenarios): the loads `evaluate_binary` solves and requires to be connected."""

    def uses(c: Case, i: int) -> bool:
        if bool(c.mean[i] != 0) or bool(c.cov[i].any()):
            return True
        return c.scenarios is not None and bool(c.scenarios.coeffs[:, i].any())

    weighted = [c for c in cases if c.weight != 0]
    return [i for i in range(len(basis.names)) if any(uses(c, i) for c in weighted)]


class DesignRefused(ValueError):
    """`evaluate_binary` refuses the design itself: it cannot be evaluated as a part (loads and
    supports disconnected, or solid cells floating). Bad arguments, shapes and solver failures
    are plain ValueError or RuntimeError, never this."""


def _stress(u, kept, domain, basis, cases, settings, used: list[int]) -> dict:
    """`stress_report` of a void-removed solution u, or why its physics has no stress."""
    m = settings.material
    if isinstance(m, ThermalMaterial):
        return not_computed("not applicable: heat conduction has no stress")
    loaded = {basis.names[i]: basis.loaded_nodes(i) for i in used}
    touching = {n: _cells_touching(x.cpu()) for n, x in loaded.items() if x is not None}
    touching["supports"] = _cells_touching(basis.fixed.cpu())
    return stress_report(u, kept.to(u.device), domain, basis.names, touching, cases, m.E0, m.nu)


def evaluate_binary(
    design: torch.Tensor,
    domain: Domain,
    basis: LoadBasis,
    cases: list[Case],
    settings: RunSettings,
    *,
    scales: Sequence[float] | torch.Tensor | dict | None = None,
    precond: str = "mg",
    device="cpu",
) -> dict:
    """FEM of a 0/1 design with the void removed, in float64 at tol 1e-8.

    Any physics of `trabec.physics` (the settings' material selects it). Material is
    `design | solid`; material cells have the physics' solid coefficient c0 (E0 or k0) and every
    other cell is removed from the mesh (c = 0, outside the solver's active-cell mask), so the
    numbers measure the material alone. The optimisation keeps Emin (kmin) on empty design cells;
    here it would make a thin design look stiffer (or cooler) than it is (at volume fraction ~0.1
    the soft void can carry more than the material).
    The solve is `robust.void_removed_solve`, the one path behind every reported number.

    Before solving, the material cells carrying each basis load of a weighted case and the
    supported cells must lie in one face-connected (6-neighbour, not edge or corner) component
    (`connectivity`); otherwise `DesignRefused`, since without the void a disconnected loaded
    part has no finite compliance. Every support must lie in that loaded part: a component that
    holds supports but no load is refused too, although its solve would be well posed (e.g. a
    heat sink design that reaches only one of its two cold bars; accepting such components is a
    possible later change). Material in any other component floats: its design
    cells are removed, as a print would lose them, and never silently: "volume_fraction" is the
    delivered part's (after removal), next to "volume_fraction_before_removal",
    "floating_components_removed" and "floating_cells_removed". A floating component with solid
    cells raises `DesignRefused`, because solid cells are part of every design and cannot be
    dropped. Basis loads that no weighted case uses are not solved: "solved_loads" names the ones
    that are, and the other rows and columns of "gram" are 0, which does not mean stiff; cases of
    weight 0 are left out of "cases" (their nodes may have no material left around them).

    `scales` are the per-case scales of the run being evaluated (`OptResult.scales`, a history
    row's "scales", or one number per case), so the reported J is the objective the run
    optimised; None computes them as `FemEvaluator` does by default (`uniform_case_scales` at
    `settings.volume_fraction`). For an equal-mass comparison pass the same scales to both sides
    (e.g. `uniform_case_scales` at the reference's fraction). They are recorded as "scales".

    Removing the void can leave a mechanism that Emin used to hide, e.g. an elastic component held
    by a support at a single node or edge (heat still passes a shared node or edge, so conduction
    has no such mechanism); its solve then misses the tolerance and raises
    RuntimeError, which does not name that cause. Face supports (whole planes of nodes) cannot do
    this. A solve that misses tol 1e-8 raises RuntimeError: never numbers from an unconverged
    solve. `precond` defaults to the baseline's ("mg"), passed to `solve` unchanged.

    Returns plain numbers (JSON-ready), the schema `compare_to_reference` reads:
    {"cases": {name: {"mean", "std", "weight", "scale"}} (raw compliances in the physics' unit,
     N mm or W K),
     "overall": {"mean": sum w mean / scale, "std": sum w std / scale, "J": mean + k std},
     "volume_fraction": design_volume_fraction(kept material, domain)}
    so overall.J is the robust objective sum w (mean + k std) / scale (as `robust_objective`
    without its 1e-12 std regulariser). Also "void": "removed", the three removal fields above,
    "scales", "k", "gram" (R x R), "names", "solved_loads", "connectivity", "solver" and "stress":
    the von Mises stress under the same loads (`trabec.topopt.stress.stress_report`, from the same
    solution; it enters no objective), or the reason there is none.
    """
    if design.shape != domain.design.shape:
        raise ValueError(
            f"design shape {tuple(design.shape)} != domain shape {tuple(domain.design.shape)}"
        )
    material = design.to(torch.bool).cpu() | domain.solid
    used = used_loads(basis, cases)
    values = None if scales is None else as_scales(scales, cases)
    has_conv = isinstance(settings.material, ThermalMaterial) and settings.material.h_conv > 0.0
    conn = connectivity(material, basis, used, require_supports=not has_conv)
    if not conn["connected"]:
        raise DesignRefused(f"evaluate_binary: design is not connected: {conn['reason']}")
    labels, n = ndimage.label(material.numpy(), structure=ndimage.generate_binary_structure(3, 1))
    labels = torch.from_numpy(labels)
    if bool(basis.fixed.any()):
        anchor_nodes = basis.fixed.cpu()
    else:
        anchor_nodes = basis.loaded_nodes(used[0]).cpu()
    supported = _cells_touching(anchor_nodes) & material
    main = int(labels[supported][0])  # one component holds every load and support (checked)
    floating = material & (labels != main)
    if bool((floating & domain.solid).any()):
        raise DesignRefused(
            "evaluate_binary: solid cells float, unattached to the supported component; "
            "solid cells cannot be removed"
        )
    kept = material & ~floating
    if values is None:
        values = uniform_case_scales(
            domain, basis, cases, settings, settings.volume_fraction, precond=precond
        )
    dev = torch.device(device)
    solved = basis.only(used).to(dev)
    t0 = time.perf_counter()
    try:
        G, r = void_removed_solve(kept.to(dev), domain, solved, settings.material,
                                  precond=precond, tol=BINARY_TOL, max_iter=50000)  # fmt: skip
    except NotConverged as e:
        raise RuntimeError(f"evaluate_binary: solve did not reach tol {BINARY_TOL}: {e}") from e
    seconds = time.perf_counter() - t0
    G = G.cpu()
    per_case, total_mean, total_std = {}, 0.0, 0.0
    for i, case in enumerate(cases):
        if case.weight == 0:
            continue
        mean, var = case_moments(G, case)
        mean, std = float(mean), float(var.clamp(min=0.0).sqrt())
        s = float(values[i])
        per_case[case.name] = {"mean": mean, "std": std, "weight": case.weight, "scale": s}
        total_mean += case.weight * mean / s
        total_std += case.weight * std / s
    if not (math.isfinite(total_mean + total_std) and bool(torch.isfinite(G).all())):
        raise RuntimeError("evaluate_binary: non-finite compliance")
    return {
        "cases": per_case,
        "overall": {
            "mean": total_mean,
            "std": total_std,
            "J": total_mean + settings.k * total_std,
        },
        "volume_fraction": design_volume_fraction(kept, domain),
        "volume_fraction_before_removal": design_volume_fraction(material, domain),
        "floating_components_removed": len(set(labels[floating].tolist())),
        "floating_cells_removed": int(floating.sum()),
        "void": "removed",
        "scales": scales_by_name(values, cases),
        "k": settings.k,
        "gram": G.tolist(),
        "names": list(basis.names),
        "solved_loads": [basis.names[i] for i in used],
        "connectivity": conn,
        "solver": {
            "tol": BINARY_TOL,
            "preconditioner": r.preconditioner,
            "iters_max": int(r.iters.max()),
            "iters_sum": int(r.iters.sum()),
            "true_res_evals_sum": int(r.true_res_evals.sum()),
            "rel_res_max": float(r.rel_res.max()),
            "seconds": seconds,
        },
        "stress": _stress(r.u, kept, domain, basis, cases, settings, used),
    }
