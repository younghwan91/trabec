"""Charged time: FEM evaluations priced by a fitted work model, the rest by stated rates.

Wall time on the shared host is too noisy (+-30 %) to compare runs, and parallel runs disturb
each other, so P0.5 charges every FEM evaluation by the work it reports: the solver statistics
in `Evaluation.info` (`iters_max`, iterations of the batched solver loop, which runs until the
slowest right-hand side converges; `iters_sum`, iterations summed over right-hand sides;
`true_res_evals_sum`, true-residual evaluations), priced by a `WorkModel` fitted to timed
evaluations and validated on held-out ones. The loop term carries the per-iteration fixed cost
of the batched solve (gathers, scatters, a host sync), paid once per loop iteration however
many right-hand sides are still live. Nothing here knows which physics the solver solves: any
evaluator that reports those three counts can be charged.

A surrogate call costs `q * t_ref` and a fine-tuning step `finetune_cost * t_ref`, where `t_ref`
is one FEM evaluation of the strongest baseline. `q` enters only `price`, after the run: the
run's decisions never depend on time, so its trajectory is the same for every q. The truth an
oracle computes is never charged (it is not in `RunCost`).
"""

from __future__ import annotations

import statistics
import time
from dataclasses import dataclass

import numpy as np
import torch
from scipy.optimize import nnls

from trabec import runtime
from trabec.problem.problem import Problem
from trabec.topopt.optimize import Evaluation, FemEvaluator, OptConfig, OptSession

MIN_FIT_SAMPLES = 6
MIN_HELDOUT_SAMPLES = 2
# (tol, warm start) cycled over the sampled densities: loose and tight, cold and warm
SAMPLE_CONDITIONS = ((1e-2, False), (1e-2, True), (1e-5, False), (1e-5, True))


@dataclass(frozen=True)
class WorkModel:
    problem_key: str
    precond: str
    threads: int
    setup_s: float  # per evaluation (e.g. a multigrid hierarchy; ~0 for jacobi)
    loop_iter_s: float  # one iteration of the batched solver loop (info "iters_max")
    rhs_iter_s: float  # one solver iteration of one right-hand side
    true_res_s: float  # one true-residual evaluation of one right-hand side
    sensitivity_s: float  # objective and sensitivity from the solved state
    overhead_s: float  # density + optimiser update per optimiser step (median, measured)
    heldout_rel_err_max: float


def fem_seconds(info: dict, model: WorkModel) -> float:
    """Charged seconds of one FEM evaluation from its `info` (KeyError if a count is missing)."""
    return (
        model.setup_s
        + info["iters_max"] * model.loop_iter_s
        + info["iters_sum"] * model.rhs_iter_s
        + info["true_res_evals_sum"] * model.true_res_s
        + model.sensitivity_s
    )


def fit_work_model(
    samples: list[dict],
    *,
    problem_key: str,
    precond: str,
    threads: int,
    overhead_s: float,
    heldout_every: int = 3,
) -> WorkModel:
    """Fit the work model to timed evaluations.

    `samples` are evaluation info dicts plus "wall_s" (the evaluation's wall time, median of
    repeats); "seconds"["sensitivity"] gives the sensitivity stage. Every `heldout_every`-th
    sample (indices heldout_every-1, 2*heldout_every-1, ...) is held out. On the rest:
    `sensitivity_s` is the median sensitivity stage, and the setup, per-loop-iteration,
    per-right-hand-side-iteration and per-check seconds are a non-negative least-squares fit of
    wall_s - sensitivity_s, with rows weighted by 1 / wall_s so the fit minimises relative error.
    `heldout_rel_err_max` is the largest |fem_seconds - wall_s| / wall_s over the held-out
    samples.
    """
    if heldout_every < 2:
        raise ValueError(f"heldout_every must be >= 2, got {heldout_every}")
    held = [s for i, s in enumerate(samples) if i % heldout_every == heldout_every - 1]
    fit = [s for i, s in enumerate(samples) if i % heldout_every != heldout_every - 1]
    if len(fit) < MIN_FIT_SAMPLES or len(held) < MIN_HELDOUT_SAMPLES:
        raise ValueError(
            f"fit_work_model needs at least {MIN_FIT_SAMPLES} fit and {MIN_HELDOUT_SAMPLES} "
            f"held-out samples, got {len(fit)} and {len(held)} of {len(samples)} samples"
        )
    for s in samples:
        if not s["wall_s"] > 0.0:
            raise ValueError(f"wall_s must be positive, got {s['wall_s']}")
    sens = float(statistics.median(float(s["seconds"]["sensitivity"]) for s in fit))
    A = np.array(
        [[1.0, s["iters_max"], s["iters_sum"], s["true_res_evals_sum"]] for s in fit],
        dtype=np.float64,
    )
    wall = np.array([s["wall_s"] for s in fit], dtype=np.float64)
    coef, _ = nnls(A / wall[:, None], (wall - sens) / wall)
    model = WorkModel(problem_key, precond, int(threads), *(float(v) for v in coef), sens,
                      float(overhead_s), 0.0)  # fmt: skip
    err = max(abs(fem_seconds(s, model) - s["wall_s"]) / s["wall_s"] for s in held)
    return WorkModel(**{**model.__dict__, "heldout_rel_err_max": float(err)})


class _Recorder:
    """Passes evaluations through and keeps every density it was asked to evaluate."""

    def __init__(self, inner: FemEvaluator):
        self.inner, self.settings, self.densities = inner, inner.settings, []

    def evaluate(self, rho: torch.Tensor, iteration: int) -> Evaluation:
        self.densities.append(rho.detach().clone())
        return self.inner.evaluate(rho, iteration)


def measure_samples(
    problem: Problem, precond: str, *, n: int = 30, repeats: int = 3, threads: int = 1
) -> tuple[list[dict], float]:
    """Timed FEM evaluations of `problem` for `fit_work_model`, and the per-step overhead.

    Calls `runtime.configure(threads=threads)` (the record goes into every sample as "runtime").
    The densities are the first `n` steps of a default FEM run (`OptConfig()`, the default
    `FemEvaluator` schedule, the problem's
    penalties); density i is evaluated with the (tol, warm start) of `SAMPLE_CONDITIONS[i % 4]`,
    where warm starts from the converged state of density i - 1 at the same tol, `repeats`
    times (wall and stage seconds are the medians; the solver statistics are the last
    repeat's). Per-case scales are computed once, outside every timing. overhead_s is the
    run's median of the density and update stages per step.
    """
    if n < 1 or repeats < 1:
        raise ValueError(f"n and repeats must be >= 1, got {n} and {repeats}")
    record = runtime.configure(threads=threads)
    p = problem

    def evaluator(tol: float, scales: torch.Tensor) -> FemEvaluator:
        return FemEvaluator(p.domain, p.basis, p.cases, p.settings, precond=precond,
                            warm_start=True, tol_schedule=((0, tol),), scales=scales)  # fmt: skip

    run = _Recorder(FemEvaluator(p.domain, p.basis, p.cases, p.settings, precond=precond))
    scales = run.inner.scales  # solved here, before the run, so no timing below includes it
    session = OptSession(p.domain, p.settings, run, OptConfig(), penalties=p.penalties)
    rows = [session.step() for _ in range(n)]
    overhead = float(
        statistics.median(r["seconds"]["density"] + r["seconds"]["update"] for r in rows)
    )
    samples = []
    for i, rho in enumerate(run.densities[:n]):
        tol, warm = SAMPLE_CONDITIONS[i % len(SAMPLE_CONDITIONS)]
        guess = None
        if warm and i > 0:
            prev = evaluator(tol, scales)
            prev.evaluate(run.densities[i - 1], 0)
            guess = prev.u
        ev = evaluator(tol, scales)
        walls, solve_s, sens_s = [], [], []
        for _ in range(repeats):
            ev.u = None if guess is None else guess.clone()
            t0 = time.perf_counter()
            out = ev.evaluate(rho, 0)
            walls.append(time.perf_counter() - t0)
            solve_s.append(out.info["seconds"]["solve"])
            sens_s.append(out.info["seconds"]["sensitivity"])
        if not out.info["converged"]:
            raise RuntimeError(f"measure_samples: density {i} did not converge at tol {tol}")
        info = dict(out.info)
        info["seconds"] = {
            "solve": float(statistics.median(solve_s)),
            "sensitivity": float(statistics.median(sens_s)),
        }
        info["wall_s"] = float(statistics.median(walls))
        info["runtime"] = record
        samples.append(info)
    return samples, overhead


@dataclass(frozen=True)
class RunCost:
    n_steps: int
    n_fem: int
    n_surrogate: int  # surrogate calls (also at FEM steps, for the check)
    n_finetune: int
    fem_seconds: float  # sum of fem_seconds over the FEM calls of this run
    overhead_seconds: float  # n_steps * overhead_s


def price(c: RunCost, *, q: float, t_ref: float, finetune_cost: float) -> float:
    """Charged seconds of a run at surrogate cost ratio q (applied after the run)."""
    for name, v in (("q", q), ("t_ref", t_ref), ("finetune_cost", finetune_cost)):
        if not v >= 0.0:
            raise ValueError(f"{name} must be >= 0, got {v}")
    surrogate = (c.n_surrogate * q + c.n_finetune * finetune_cost) * t_ref
    return c.fem_seconds + surrogate + c.overhead_seconds
