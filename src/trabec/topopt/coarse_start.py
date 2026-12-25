"""Coarse-to-fine start: the first steps on a grid of twice the voxel edge, the rest at full size.

`run_coarse` optimises the same problem, built at `FACTOR * h`, for a fixed number of steps and
carries its design variables to the fine grid (`prolong_design`); `CoarseStart.session_args` then
gives the `OptSession` arguments of the fine run. Any physics: it sees a problem only through
`Problem` and an evaluator factory. The rules:

* continuation: the fine run enters the beta schedule at the start of the stage the coarse steps
  had reached (`stage_beta`). With `OptConfig`'s schedule the default 80 coarse steps cover beta 1
  and 2, so the fine run starts at schedule step 80, beta 4, with the tight FEM tolerance of that
  step. Fewer than 40 steps repeat beta 1 on the fine grid;
* volume fraction: the settings' own on both grids. Interpolation moves the volume a little; the
  fine run's volume constraint takes it back in its first steps;
* filter radius: `OptConfig.radius_mm` in mm on both grids, raised on each to two of its own cells
  (`OptSession`), so the coarse stage may use a larger one; the fine run's equals a cold run's;
* objective: the fine run gets the J0 and the per-case scales of a cold fine run, never the coarse
  grid's. J0 (`cold_J0`) is the fine evaluator's J of the uniform design at the first beta, solved
  cold at schedule step 0, one extra evaluation. Left to itself a warm session would take J0 at
  its start beta, several times larger: another objective.

`check_coarse` refuses (`CoarseStartRefused`) before any solve when the coarse problem is not the
same problem: a grid that does not halve or covers another box, a problem that does not build,
a solid part, keep-out, load, support or cooled patch that vanishes, or walls that become
one cell thick over more than `MAX_THIN_SHARE` of the material and design cells (one hex8 cell
through the thickness is far too stiff in bending). Below that share, e.g. the skin beside a bolt
hole, it is accepted and recorded as "thin_share". So is a solid plate already one cell thick on
the fine grid, which only thickens. The coarse design is a start: every reported number comes from
the fine grid.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

import torch
from scipy import ndimage

from trabec.physics import physics_of
from trabec.problem.domain import Domain
from trabec.problem.problem import Problem
from trabec.problem.spec import RunSettings
from trabec.topopt.density import physical_density
from trabec.topopt.optimize import Evaluation, Evaluator, OptConfig, OptSession, prolong_design

FACTOR = 2
DEFAULT_STEPS = 80
MAX_THIN_SHARE = 0.1  # a judgement, not measured
WORK_UNIT = (
    "PCG iterations summed over right-hand sides x dofs per node x grid cells; without the "
    "per-case scales solve of each grid, which the solver statistics do not hold (its time is in "
    "the seconds)"
)
_CUBE = torch.ones(3, 3, 3, dtype=torch.bool).numpy()


class CoarseStartRefused(ValueError):
    """The problem at twice the voxel edge is not the same problem; the message says why."""


def stage_beta(opt: OptConfig, steps: int) -> float:
    """Beta of the schedule stage that `steps` finished steps have reached: the fine run's
    `beta_start`."""
    return [beta for start, beta in opt.beta_schedule if start <= steps][-1]


def cold_J0(
    domain: Domain, settings: RunSettings, evaluator: Evaluator, opt: OptConfig
) -> Evaluation:
    """The evaluation whose J is a cold run's J0: the uniform design at the schedule's first beta
    and schedule step 0. The evaluator's warm-start guess is cleared afterwards, so the first step
    solves cold."""
    uniform = torch.where(domain.design, settings.volume_fraction, 0.0).to(torch.float64)
    radius = max(opt.radius_mm, 2.0 * domain.h_mm)  # as OptSession
    with torch.no_grad():
        rho = physical_density(uniform, domain, radius, opt.beta_schedule[0][1])
    out = evaluator.evaluate(rho, 0)
    if not out.info["converged"]:
        raise RuntimeError("the evaluation of the uniform design (J0) did not converge")
    for guess in ("u", "theta", "lam"):
        if hasattr(evaluator, guess):
            setattr(evaluator, guess, None)
    return out


def pcg_work(info: dict, problem: Problem) -> float:
    """Solver work of one evaluation in `WORK_UNIT`, from its `info`; a coupled evaluation counts
    each of its solves with its own dofs per node."""
    cells = problem.domain.design.numel()
    dofs = problem.basis.F.shape[1]
    if "coupled" not in info:
        return float(info["iters_sum"] * dofs * cells)
    return float(
        sum(
            s["iters_sum"] * (dofs if name == "elastic" else 1) * cells
            for name, s in info["coupled"].items()
        )
    )


# ---------------------------------------------------------------- is it the same problem?


def _parts(mask: torch.Tensor):
    """The connected parts (26 neighbours) of a bool grid, as numpy masks."""
    labels, n = ndimage.label(mask.cpu().numpy(), structure=_CUBE)
    return (labels == i for i in range(1, n + 1))


def _cells_up(mask: torch.Tensor) -> torch.Tensor:
    for axis in range(3):
        mask = mask.repeat_interleave(FACTOR, dim=axis)
    return mask


def _nodes_up(mask: torch.Tensor) -> torch.Tensor:
    """Coarse nodes on the fine node grid, each reaching one coarse cell around it."""
    shape = [FACTOR * (n - 1) + 1 for n in mask.shape]
    out = torch.zeros(shape, dtype=torch.bool)
    out[::FACTOR, ::FACTOR, ::FACTOR] = mask.cpu()
    return torch.from_numpy(ndimage.binary_dilation(out.numpy(), _CUBE, iterations=FACTOR))


def _thin(mask: torch.Tensor) -> torch.Tensor:
    """Cells of walls one cell thick: in no 2 x 2 x 2 block of the mask, nor beside one (the
    steps of a voxelised curved surface are beside one)."""
    m = mask.cpu().numpy()
    thick = ndimage.binary_opening(m, torch.ones(2, 2, 2, dtype=torch.bool).numpy())
    return torch.from_numpy(m & ~ndimage.binary_dilation(thick, _CUBE))


def _node_groups(p: Problem) -> dict[str, torch.Tensor]:
    groups = {}
    for i, name in enumerate(p.basis.names):
        nodes = p.basis.loaded_nodes(i)
        if nodes is not None:
            groups[f"load {name!r}"] = nodes
    groups["the supports"] = p.basis.fixed
    if p.basis.thermal is not None:
        groups["the cooled nodes"] = p.basis.thermal.fixed
    return groups


def check_halves(fine: Problem) -> None:
    """CoarseStartRefused unless every edge of the grid has an even number of cells."""
    shape = tuple(fine.domain.design.shape)
    if any(n % FACTOR for n in shape):
        raise CoarseStartRefused(
            f"the grid of {' x '.join(map(str, shape))} cells at h = {fine.domain.h_mm:g} mm "
            "does not halve (every edge needs an even number of cells); choose another h"
        )


def check_coarse(fine: Problem, coarse: Problem) -> None:
    """CoarseStartRefused (naming the first thing lost) unless `coarse` is `fine` at twice the
    voxel edge (module docstring). Solves nothing."""
    check_halves(fine)
    at = f"at h = {coarse.domain.h_mm:g} mm"
    try:
        prolong_design(coarse.domain.design.to(torch.float64), coarse.domain, fine.domain)
    except ValueError as err:
        raise CoarseStartRefused(f"{at}: {err}") from err
    if tuple(FACTOR * n for n in coarse.domain.design.shape) != tuple(fine.domain.design.shape):
        raise CoarseStartRefused(f"{at} the grid is not half of the fine grid")
    if not bool(coarse.domain.design.any()):
        raise CoarseStartRefused(f"{at} no design cell is left")
    names = [(list(p.basis.names), [c.name for c in p.cases]) for p in (fine, coarse)]
    if names[0] != names[1]:
        raise CoarseStartRefused(f"{at} the problem has other loads or cases: {names[1]}")

    for what, a, b in (
        ("solid", fine.domain.solid, coarse.domain.solid),
        ("keep-out", fine.domain.void, coarse.domain.void),
    ):
        kept = _cells_up(b).cpu().numpy()
        for part in _parts(a):
            if not (part & kept).any():
                raise CoarseStartRefused(
                    f"{at} a {what} region of {int(part.sum())} fine cells vanishes"
                )
    coarse_nodes = _node_groups(coarse)
    for what, nodes in _node_groups(fine).items():
        found = coarse_nodes.get(what)
        near = None if found is None else _nodes_up(found).numpy()
        for part in _parts(nodes):
            if near is None or not (part & near).any():
                raise CoarseStartRefused(
                    f"{at} a patch of {int(part.sum())} nodes of {what} vanishes"
                )
    share = thin_share(fine, coarse)
    if share > MAX_THIN_SHARE:
        raise CoarseStartRefused(
            f"{at} walls holding {share:.0%} of the cells become one cell thick, too stiff in "
            f"bending to lay out a design (limit {MAX_THIN_SHARE:.0%})"
        )


def thin_share(fine: Problem, coarse: Problem) -> float:
    """Share of the fine grid's material and design cells in walls that are one cell thick on the
    coarse grid only."""
    active = fine.domain.active.cpu()
    thin = _cells_up(_thin(coarse.domain.active)) & active & ~_thin(fine.domain.active)
    return float(thin.sum()) / float(active.sum())


def coarse_problem(problem_at: Callable[[float], Problem], fine: Problem) -> Problem:
    """`problem_at(FACTOR * h)`, checked; CoarseStartRefused when it does not build or is not the
    same problem."""
    check_halves(fine)
    h = FACTOR * fine.domain.h_mm
    try:
        coarse = problem_at(h)
    except ValueError as err:
        raise CoarseStartRefused(f"the problem does not build at h = {h:g} mm: {err}") from err
    check_coarse(fine, coarse)
    return coarse


# ---------------------------------------------------------------- the two stages


@dataclass
class CoarseStart:
    x: torch.Tensor  # the coarse design variables on the fine grid
    beta_start: float
    # JSON-ready: settings, grid, steps, seconds, work and the coarse history rows; session_args
    # adds the J0 evaluation
    record: dict

    def session_args(self, fine: Problem, evaluator: Evaluator, opt: OptConfig) -> dict:
        """x_init, beta_start and J0 of the fine `OptSession`. Makes the J0 evaluation."""
        t0 = time.perf_counter()
        J0 = cold_J0(fine.domain, fine.settings, evaluator, opt)
        value = float(J0.J)
        self.record["J0_evaluation"] = {
            "J0": value,
            "iters_sum": J0.info["iters_sum"],
            "pcg_work": pcg_work(J0.info, fine),
            "seconds": time.perf_counter() - t0,
        }
        return {"x_init": self.x, "beta_start": self.beta_start, "J0": value}


def run_coarse(
    fine: Problem,
    coarse: Problem,
    make_evaluator: Callable[[Problem], Evaluator],
    opt: OptConfig,
    steps: int = DEFAULT_STEPS,
    *,
    x_init: torch.Tensor | None = None,
    on_step: Callable[[OptSession, dict], None] | None = None,
) -> CoarseStart:
    """At most `steps` steps (fewer only if it converges) of `opt` on the coarse grid, from the
    uniform design or `x_init` (coarse design variables), carried to the fine grid.
    `opt.max_iter` bounds the fine run only."""
    if steps < 1:
        raise ValueError(f"coarse steps must be >= 1, got {steps}")
    t0 = time.perf_counter()
    session = OptSession(coarse.domain, coarse.settings, make_evaluator(coarse), opt, x_init,
                         penalties=coarse.penalties)  # fmt: skip
    while session.iteration < steps and not session.converged:
        row = session.step()
        if on_step is not None:
            on_step(session, row)
    x = prolong_design(session.x, coarse.domain, fine.domain)
    beta = stage_beta(opt, session.iteration)
    record = {
        "factor": FACTOR,
        "h_mm": coarse.domain.h_mm,
        "grid": list(coarse.domain.design.shape),
        "radius_mm": session.radius_mm,
        "steps_requested": steps,
        "steps": session.iteration,
        "converged": session.converged,
        "physics": physics_of(coarse.settings.material).name,
        "fine_beta_start": beta,
        "fine_schedule_step": next(s for s, b in opt.beta_schedule if b >= beta),
        "thin_share": thin_share(fine, coarse),
        "pcg_work": sum(pcg_work(row["info"], coarse) for row in session.history),
        "pcg_work_unit": WORK_UNIT,
        "seconds": time.perf_counter() - t0,
        "rows": list(session.history),
    }
    return CoarseStart(x, beta, record)
