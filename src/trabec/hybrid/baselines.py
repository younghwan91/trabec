"""The strongest FEM baseline: a family of tuned and inexact FEM runs, each charged by the work
model, and the fastest of them to the quality bar set by the cold-start members (J_ref below).

A speedup claimed against one tuned FEM run could be a straw man: a looser solver tolerance, a
warm start or a coarse-grid start may already buy most of what a surrogate promises. Every
problem variant therefore runs the whole family (`BASELINE_FAMILY`, plus Jacobi versions of the
inexact entries when Jacobi wins the tuned pair there, `with_jacobi`), and the hybrid loop is
compared with the one that reaches the quality target first (`strongest`).

Every family member uses the caller's `OptConfig` (the same optimiser, beta schedule and stop
rules as the hybrid loop), so optimiser-side tricks help both sides alike and only the evaluator
differs. A member differs in its preconditioner, its tolerance schedule (by the session's
schedule step) and, with `coarse_factor` > 1, a coarse stage:

* coarse stage: the problem at `coarse_factor * h` runs at most `coarse_max_steps` steps (or until
  it converges), its design variables are carried to the fine grid by `prolong_design`, and the
  fine stage starts with `beta_start` at the beta of schedule step `coarse_steps` (with the
  default 80 steps: beta 4 at step 80, so the coarse stage did the beta 1 and 2 stages). The fine
  stage gets the J0 a cold fine run uses: the fine evaluator's J of the uniform design at the
  schedule's first beta, solved cold at schedule step 0 (one charged FEM call, booked on the first
  fine step; it runs outside the session, so no history row's "seconds" holds its wall time),
  passed to the session as `J0`; a warm session would otherwise take J0 at its start beta (4), a
  several times larger scale, i.e. a different objective. Both grids must cover the same box
  and the problem must build at the coarse h; otherwise
  `BaselineInfeasible` ("불가" for that variant), raised before any FEM work;
* the fine stage runs at most `opt.max_iter` steps of its own.

Charged time (`trabec.hybrid.cost`): every FEM evaluation the sessions make, the J0 evaluation
included, is priced by `fem_seconds` with the work model of its preconditioner and h
(`work[work_key(precond, h)]`), and every step pays that model's `overhead_s`; the coarse stage is
charged with its own model. Not charged, on every side alike: each evaluator's one-off per-case
scales solve (it is not in the solver statistics), and the quality checks.

`BaselineResult.t_ref` is the unit surrogate and fine-tuning work is priced in: the charged
seconds of one fine-stage FEM evaluation of the design (mean over the fine steps; no coarse call,
no J0 call), to pass as `t_ref` to `price` and `speedup.decompose`. For a member without a coarse
stage it equals `cost.fem_seconds / cost.n_fem`.

Quality: at every `checkpoint_every`-th fine step before the stop and at the stop, the design is
cut to 0/1
(`binarize` at the problem's volume fraction) and evaluated by `evaluate_binary` (void removed,
tol 1e-8) at the fine evaluator's case scales; a cut that `evaluate_binary` refuses (disconnected)
has J_bin None and never counts as reaching quality; so does an intermediate checkpoint whose
solve raises RuntimeError (a mechanism once the void is removed, or a missed tol), recorded in
`checkpoint_errors`. A checkpoint may count before the run's own stop (`time_to_quality`): an
early arrival is credited to the baseline only, never to the hybrid loop, which is the
conservative side (at the default cadence it is credited up to 4 steps late). The end of a run
that did not converge (max_iter ran out) never counts as reaching quality; its final cut is still
reported as `final_J_bin` and, for a cold-start member, can set the family's J_ref.

J_ref (controller ruling, 2026-12-22): the quality bar is set by the cold-start members only,
those that start from the uniform design as the hybrid loop does (`cold_start`: no coarse stage).
A coarse start can reach a different, better local optimum (on one problem a 15 % better basin,
about 7x the 2 % bar); a bar set there would
measure the start strategy, not the surrogate, and fail every cold-start run, the hybrid loop
with a perfect oracle included. Coarse-to-fine stays in the family and competes on charged time
to the same cold bar; its own final J_bin is reported beside it (`best_final`), never used as the
bar. Thresholds are unchanged.

Generic: it sees a problem only through `Problem` and a loader `problem_at(h_mm)`, never an
example.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace

import torch

from trabec import runtime
from trabec.hybrid.cost import RunCost, WorkModel, fem_seconds
from trabec.problem.problem import Problem
from trabec.topopt.density import physical_density
from trabec.topopt.optimize import (
    TOL_SCHEDULES,
    DesignRefused,
    Evaluation,
    FemEvaluator,
    OptConfig,
    OptSession,
    binarize,
    evaluate_binary,
    prolong_design,
)

ProblemAt = Callable[[float], Problem]  # h_mm -> the problem at that voxel edge


@dataclass(frozen=True)
class BaselineSpec:
    name: str
    precond: str
    tol_schedule: tuple[tuple[int, float], ...]
    coarse_factor: int = 1  # 2: run at 2h first, prolong_design, continue at h
    coarse_max_steps: int = 80


BASELINE_FAMILY: tuple[BaselineSpec, ...] = (
    BaselineSpec("tuned-mg", "mg", TOL_SCHEDULES["default"].steps),  # P0 default
    BaselineSpec("tuned-jacobi", "jacobi", TOL_SCHEDULES["default"].steps),
    BaselineSpec("loose", "mg", TOL_SCHEDULES["loose"].steps),  # loose until the final beta stage
    BaselineSpec("looser", "mg", TOL_SCHEDULES["looser"].steps),
    BaselineSpec("coarse-to-fine", "mg", TOL_SCHEDULES["default"].steps, coarse_factor=2),
)


def with_jacobi(family: Sequence[BaselineSpec] = BASELINE_FAMILY) -> tuple[BaselineSpec, ...]:
    """Jacobi versions ("<name>-jacobi") of the inexact multigrid entries (every mg entry but
    "tuned-mg", whose Jacobi twin is already "tuned-jacobi"), to run when Jacobi wins the tuned
    pair on a problem."""
    return tuple(
        replace(b, name=f"{b.name}-jacobi", precond="jacobi")
        for b in family
        if b.precond == "mg" and b.name != "tuned-mg"
    )


class BaselineInfeasible(ValueError):
    """This family member cannot run on this problem variant (e.g. the coarse grid covers a
    different box, or the problem does not build at the coarse h); recorded as "불가"."""


def work_key(precond: str, h_mm: float) -> str:
    """Key of the work model for one preconditioner at one voxel edge, e.g. "mg@h=2.5"."""
    return f"{precond}@h={h_mm:g}"


@dataclass
class BaselineResult:
    spec: BaselineSpec
    rows: list[dict]  # the fine stage's history rows, each with its "charge"
    converged_at: int | None  # fine-stage iteration of the stop rule; None if max_iter ran out
    coarse_steps: int
    cost: RunCost  # coarse stage included
    checkpoints: list[tuple[int, float, float | None]]  # (step, charged s so far, J_bin | None)
    final_design: torch.Tensor  # bool 0/1 cut of the last design
    final_J_bin: float | None  # None if the cut is refused (disconnected)
    t_ref: float  # charged seconds of one fine-stage FEM evaluation (module docstring)
    coarse_rows: list[dict] = field(default_factory=list)
    runtime: dict = field(default_factory=dict)  # trabec.runtime.configure record of the run
    checkpoint_errors: list[tuple[int, str]] = field(default_factory=list)  # (step, error)


def charged_seconds(cost: RunCost) -> float:
    """Charged seconds of a FEM-only run (no surrogate term)."""
    if cost.n_surrogate or cost.n_finetune:
        raise ValueError("charged_seconds is for FEM-only runs")
    return cost.fem_seconds + cost.overhead_seconds


class _Charged:
    """Passes `evaluate` to a `FemEvaluator` and keeps the info of every call, so each FEM
    evaluation a session makes (also its aside J0 evaluation) is charged. The warm-start guess
    `u` is the inner evaluator's (the session clears and restores it around J0)."""

    def __init__(self, inner: FemEvaluator):
        self.inner, self.settings = inner, inner.settings
        self.infos: list[dict] = []

    @property
    def u(self):
        return self.inner.u

    @u.setter
    def u(self, value) -> None:
        self.inner.u = value

    def warm_start_from(self, other: object) -> None:
        self.inner.warm_start_from(getattr(other, "inner", other))

    def evaluate(self, rho: torch.Tensor, iteration: int) -> Evaluation:
        ev = self.inner.evaluate(rho, iteration)
        self.infos.append(ev.info)
        return ev


def _model(work: dict[str, WorkModel], precond: str, h_mm: float) -> WorkModel:
    key = work_key(precond, h_mm)
    if key not in work:
        raise KeyError(f"no work model {key!r}; have {sorted(work)}")
    m = work[key]
    if m.precond != precond:
        raise ValueError(f"work model {key!r} is for precond {m.precond!r}")
    return m


def _quality(
    rho: torch.Tensor, p: Problem, scales: torch.Tensor, errors: list[str] | None = None
) -> tuple[torch.Tensor, float | None]:
    """0/1 cut and its J_bin (None if refused). With `errors` given (intermediate checkpoints),
    a RuntimeError of the solve is appended there and gives None instead of stopping the run."""
    design = binarize(rho, p.domain, p.settings.volume_fraction)
    try:
        out = evaluate_binary(design, p.domain, p.basis, p.cases, p.settings, scales=scales)
    except DesignRefused:
        return design, None
    except RuntimeError as e:
        if errors is None:
            raise
        errors.append(f"{type(e).__name__}: {e}")
        return design, None
    return design, float(out["overall"]["J"])


class _Stage:
    """One session on one grid, charging every step as it goes."""

    def __init__(self, p: Problem, b: BaselineSpec, opt: OptConfig, model: WorkModel,
                 x_init: torch.Tensor | None = None, beta_start: float | None = None):  # fmt: skip
        self.p, self.model = p, model
        inner = FemEvaluator(p.domain, p.basis, p.cases, p.settings, precond=b.precond,
                             warm_start=True, tol_schedule=b.tol_schedule)  # fmt: skip
        self.ev = _Charged(inner)
        J0 = None
        if x_init is not None:  # the cold run's J0 (module docstring); charged on the first step
            design = p.domain.design
            uniform = torch.where(design, p.settings.volume_fraction, 0.0).to(torch.float64)
            radius = max(opt.radius_mm, 2.0 * p.domain.h_mm)  # as OptSession
            with torch.no_grad():
                rho = physical_density(uniform, p.domain, radius, opt.beta_schedule[0][1])
            J0 = float(self.ev.evaluate(rho, 0).J)
            inner.u = None  # the first step solves cold, as after the session's own J0
        self.session = OptSession(p.domain, p.settings, self.ev, opt, x_init,
                                  penalties=p.penalties, beta_start=beta_start, J0=J0)  # fmt: skip
        self.fem_s, self.n_fem, self.overhead_s = 0.0, 0, 0.0
        self.design_fem_s = 0.0  # the steps' own evaluations only (no J0 call)
        self._seen = 0  # infos already charged

    def step(self) -> dict:
        row = self.session.step()
        calls = self.ev.infos[self._seen :]
        self._seen = len(self.ev.infos)
        self.design_fem_s += fem_seconds(calls[-1], self.model)  # the step's main evaluation
        fem = sum(fem_seconds(info, self.model) for info in calls)
        self.fem_s += fem
        self.n_fem += len(calls)
        self.overhead_s += self.model.overhead_s
        row["charge"] = {"fem_s": fem, "n_fem": len(calls), "overhead_s": self.model.overhead_s}
        return row


def run_baseline(
    problem_at: ProblemAt,
    h_mm: float,
    b: BaselineSpec,
    opt: OptConfig,
    work: dict[str, WorkModel],
    *,
    checkpoint_every: int = 5,
) -> BaselineResult:
    """Run one family member on the problem at `h_mm` (module docstring); BaselineInfeasible if
    it cannot run there. Calls `runtime.configure(threads=...)` with the fine work model's thread
    count and keeps the record."""
    if checkpoint_every < 1:
        raise ValueError(f"checkpoint_every must be >= 1, got {checkpoint_every}")
    if b.coarse_factor < 1 or b.coarse_max_steps < 1:
        raise ValueError(f"coarse_factor and coarse_max_steps must be >= 1 in {b}")
    fine_model = _model(work, b.precond, h_mm)
    p = problem_at(h_mm)
    coarse_p, coarse_model = None, None
    if b.coarse_factor > 1:
        coarse_h = b.coarse_factor * h_mm
        coarse_model = _model(work, b.precond, coarse_h)
        try:
            coarse_p = problem_at(coarse_h)
            prolong_design(coarse_p.domain.design.to(torch.float64), coarse_p.domain, p.domain)
        except ValueError as e:
            raise BaselineInfeasible(f"{b.name} at h={h_mm:g}: {e}") from e
    record = runtime.configure(threads=fine_model.threads)

    coarse_rows: list[dict] = []
    coarse_fem, coarse_n_fem, coarse_overhead = 0.0, 0, 0.0
    fine_session: dict = {}
    if coarse_p is not None:
        stage = _Stage(coarse_p, b, opt, coarse_model)
        while len(coarse_rows) < b.coarse_max_steps and not stage.session.converged:
            coarse_rows.append(stage.step())
        coarse_fem, coarse_n_fem = stage.fem_s, stage.n_fem
        coarse_overhead = stage.overhead_s
        x = prolong_design(stage.session.x, coarse_p.domain, p.domain)
        beta = [v for start, v in opt.beta_schedule if start <= len(coarse_rows)][-1]
        fine_session = {"x_init": x, "beta_start": beta}

    fine = _Stage(p, b, opt, fine_model, **fine_session)
    scales = fine.ev.inner.scales  # the quality checks' case scales (solved here, not charged)
    n0 = len(coarse_rows)
    rows: list[dict] = []
    checkpoints: list[tuple[int, float, float | None]] = []
    errors: list[tuple[int, str]] = []

    def charged() -> float:
        return coarse_fem + coarse_overhead + fine.fem_s + fine.overhead_s

    while len(rows) < opt.max_iter and not fine.session.converged:
        rows.append(fine.step())
        stopped = fine.session.converged or len(rows) == opt.max_iter
        if len(rows) % checkpoint_every == 0 and not stopped:  # an end is never a checkpoint
            failed: list[str] = []
            _, J = _quality(fine.session.rho, p, scales, failed)
            checkpoints.append((n0 + len(rows), charged(), J))
            errors.extend((n0 + len(rows), msg) for msg in failed)
    design, final_J = _quality(fine.session.rho, p, scales)
    cost = RunCost(
        n_steps=n0 + len(rows),
        n_fem=coarse_n_fem + fine.n_fem,
        n_surrogate=0,
        n_finetune=0,
        fem_seconds=coarse_fem + fine.fem_s,
        overhead_seconds=coarse_overhead + fine.overhead_s,
    )
    return BaselineResult(
        spec=b,
        rows=rows,
        converged_at=fine.session.converged_at,
        coarse_steps=n0,
        cost=cost,
        checkpoints=checkpoints,
        final_design=design,
        final_J_bin=final_J,
        t_ref=fine.design_fem_s / len(rows) if rows else math.nan,
        coarse_rows=coarse_rows,
        runtime=record,
        checkpoint_errors=errors,
    )


def _quality_point(r: BaselineResult, J_target: float) -> tuple[int, float] | None:
    """(step, charged seconds) where the run first holds a design with J_bin <= J_target."""
    for step, t, J in r.checkpoints:  # every checkpoint lies before the stop
        if J is not None and J <= J_target:
            return step, t
    if r.converged_at is not None and r.final_J_bin is not None and r.final_J_bin <= J_target:
        return r.cost.n_steps, charged_seconds(r.cost)
    return None


def time_to_quality(r: BaselineResult, J_target: float) -> float:
    """Charged seconds until the run first holds a design with J_bin <= J_target: the earlier of
    its stop (only if it converged and its final cut meets the target) and the first checkpoint
    that meets it; inf if neither does. Refused cuts (J_bin None) never count, nor does the end
    of a run that did not converge."""
    point = _quality_point(r, J_target)
    return math.inf if point is None else point[1]


def cost_until(r: BaselineResult, step: int) -> RunCost:
    """`RunCost` of the run's first `step` steps (coarse steps first, as in `checkpoints`)."""
    rows = r.coarse_rows + r.rows
    if not 1 <= step <= len(rows):
        raise ValueError(f"step must be in [1, {len(rows)}], got {step}")
    charges = [row["charge"] for row in rows[:step]]
    return RunCost(
        n_steps=step,
        n_fem=sum(c["n_fem"] for c in charges),
        n_surrogate=0,
        n_finetune=0,
        fem_seconds=sum(c["fem_s"] for c in charges),
        overhead_seconds=sum(c["overhead_s"] for c in charges),
    )


def cost_to_quality(r: BaselineResult, J_target: float) -> RunCost | None:
    """The baseline `RunCost` up to its time-to-quality point (what `speedup.decompose` takes as
    `base`), None if the run never reaches J_target. Its charged seconds equal
    `time_to_quality(r, J_target)`."""
    point = _quality_point(r, J_target)
    return None if point is None else cost_until(r, point[0])


def cold_start(r: BaselineResult) -> bool:
    """True for a member that starts from the uniform design, as the hybrid loop does."""
    return r.spec.coarse_factor == 1


def J_ref_cold(results: Sequence[BaselineResult]) -> float:
    """The family's quality reference: the lowest final J_bin over the cold-start members
    (refused cuts excluded; module docstring). ValueError if none has one."""
    finals = [r.final_J_bin for r in results if cold_start(r) and r.final_J_bin is not None]
    if not finals:
        raise ValueError("J_ref: no cold-start family member has a final J_bin")
    return min(finals)


def best_final(results: Sequence[BaselineResult]) -> tuple[str, float] | None:
    """(name, final J_bin) of the best final cut over every member, any start: the supplementary
    fact reported next to J_ref (a coarse start may beat the cold bar); None if every cut is
    refused."""
    finals = [(r.final_J_bin, i) for i, r in enumerate(results) if r.final_J_bin is not None]
    if not finals:
        return None
    J, i = min(finals)
    return results[i].spec.name, J


def strongest(results: Sequence[BaselineResult], quality_tol: float) -> tuple[str, float, float]:
    """(name, time to quality, J_ref) of the fastest member, any start, to J_bin <= (1 +
    quality_tol) J_ref, where J_ref = `J_ref_cold` (cold-start members only). Ties go to the
    earlier member; the time is inf when none reaches it. ValueError if no cold-start member has
    a final J_bin."""
    if not quality_tol >= 0.0:
        raise ValueError(f"quality_tol must be >= 0, got {quality_tol}")
    J_ref = J_ref_cold(results)
    target = (1.0 + quality_tol) * J_ref
    times = [time_to_quality(r, target) for r in results]
    i = min(range(len(results)), key=lambda k: times[k])
    return results[i].spec.name, times[i], J_ref
