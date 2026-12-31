"""Batched preconditioned conjugate gradients for K u = f on a voxel grid.

Each right-hand side is an independent CG run; all unconverged ones share one `apply_K` call per
iteration, and a right-hand side stops once its *true* residual meets ||f - K u|| <= tol * ||f||
(norms over free dofs). Nodal fields and dof conventions follow `trabec.fem.operator`.

Precision ("reliable updates", as in mixed-precision lattice QCD solvers): the CG recursion runs in
F's dtype (float32 on the GPU) on a correction d, while the solution x and the residual that
decides convergence are kept in float64. A *check* folds d into x and recomputes the residual with
a float64 `apply_K`. It happens when the recursive residual has dropped tenfold since the last
check, reaches the current target (tol at first), or turns non-finite.

Stagnation (float32 work only): a row whose recursive residual has set no new minimum for
`_STAGNANT` = 1500 iterations since its last check gets a forced check and a CG restart, counted
in `stagnant_restarts`. Float32 CG can lose conjugacy for good, and its recursive residual then
wanders a decade above the last check without ever triggering one: without this rule the
soft-zone beam spun to max_iter at contrast 3e-5 on one thread and 2e-5 on four (20000
iterations, rel_res 2.7e-4 and 2.5e-4). Float64 work never needed it (longest stretch without a
new minimum: 229 iterations on the beam, 69 and 81 on late-SIMP frames at h = 3 and 6), so it
is not applied there. The window was chosen and checked on the same eight beam cases (contrasts
1e-4, 5e-5, 3e-5 and 2e-5, each at 1 and 4 threads), so they are not independent evidence: 1500
converged all eight and never fired at 1e-4 (the SIMP contrast Emin / E0, measured at 1 and 4
threads only). The margin there is thin: beam float32 at 1e-4 already has a 790-iteration plateau
(1 thread), only about 1.9x below the window. What makes the rule safe in production is the
frames: their longest float32 stretch at 1e-4 is 83 (late SIMP, h = 3 and 6), about 18x below it.
The window is fixed, not scaled, because measurement ruled out both scalings: windows of max(m, k
* the iteration of the last minimum) either missed 2e-5 on four threads (m = 500..1500 with k =
0.5..2) or fired at 1e-4 too (m = 500, k = 0.5: 2345 -> 3732 iterations). Stretch length depends
on the problem's geometry and contrast, not its dof count: up to 2254 iterations on the 12k-dof
beam but at most 83 on the frames (28k and 200k dofs), so a dof-scaled window would grow in the
wrong direction. One stagnation episode costs at most 1500 iterations.
The fold is x += a d with a minimising the energy error along d (K d comes from the two residuals,
no extra apply), so an inaccurate float32 correction never makes the energy error worse; the
residual can still jump (1 to 25 at contrast 1e-4, recovered within 3 checks). Measured on the
previous loop, the line search cut contrast 1e-4 from 6196 to 4320 iterations and made 3e-5
converge (5694, none within 20000 with a = 1). CG restarts where the true residual exceeds the
recursive one twofold, since the old direction is then no longer conjugate.

Why: a float32 *displacement field* cannot carry a small residual at all. Rounding the exact
float64 solution of the 48x8x8 cantilever to float32 already leaves ||f - K u|| / ||f|| = 1.3e-3,
and 0.15 with a 1000x softer middle zone. The float32 operator adds almost nothing on top (it
works in nodal-difference form, so translations cancel before ke): the limit is storing u, not
applying K. A plain float32 CG on the soft-zone beam reported 9e-6 while its true residual was 2.7
and its compliance was off by 0.7 %. So u is returned in float64.

Invariants (each has a test in tests/fem/test_solve.py):
(a) Convergence is never cut short by the stall rule on a solve that makes progress: it stops
    a right-hand side only after `_STALL_STRIKES` = 6 checks in a row that do not halve its best
    true residual. Single checks are no evidence: after a float32 divergence the truth jumps above
    the best and recovers within ~3 checks, and at the float64 floor the line search is noise.
    The soft-zone beam converges at tol 1e-5 for contrast 1e-4 and 3e-5, at 1 and at 4 threads
    (the thread count changes float32 reduction order, so the iteration path differs).
(b) A tol below the attainable floor (that of the float64 residual: ~2e-12 on the uniform beam,
    2.3e-10 on the soft-zone one) stops well before max_iter with converged=False. A check that
    reached the target but missed tol lowers the target by the miss ratio (target *= tol / true),
    so the run neither re-checks every time the recursion touches tol nor waits for a full decade.
(c) The returned u is the best iterate seen at a check (or x0 / 0), and rel_res is its residual
    recomputed directly in float64, so rel_res never exceeds the starting residual.

Measured (float32 work, tol 1e-5 unless noted): uniform beam 390 iterations (float64: 214),
soft-zone beam 1277 (float64: 251), at 1e-7 645 and 1952; just below the floor the uniform beam at
tol 1e-12 stops after ~1280 iterations, the soft-zone beam at 1e-10 after ~3400.
Pass `E` and `ke` in float64: they are cast to the work dtype here, while float32 values would
change the operator itself (a float32 `ke` puts compliance ~7e-5 off on the uniform beam).

Cost: `iters` counts CG iterations, each one work-precision `apply_K`. `work` counts the
work-precision arithmetic in fine `apply_K` units: one per iteration plus the preconditioner's
`cost` per application (one application per iteration and one at the start; Jacobi costs 0, a
V-cycle about 4.6 on a 66x66x14 grid, see `trabec.fem.multigrid`), without the one-off multigrid
build (time that). `true_res_evals` counts the float64 applies on top (one per check, one for a warm
start's initial residual, one final recompute of the returned u); they are a few percent of `iters`
(6 per 390 at tol 1e-5 on the uniform beam, 18 per ~1280 just below the floor), but a float64 apply
is far slower than a float32 one on consumer GPUs, so they stay a separate count. The rule is the
same for float64 F, where both kinds of apply cost the same; a converged solve with a nonzero load
always has true_res_evals >= 1, because convergence is only declared on a recomputed residual. Speed
claims use `work`, `true_res_evals` and wall time.

Baseline: which preconditioner is the strongest FEM baseline depends on device and resolution
(CPU h = 3 float32: Jacobi ties or wins; T4 GPU h = 3: multigrid 1.44x faster; CPU h = 1.5:
multigrid 1.7x), so it is chosen by benchmark, per device and resolution, and passed explicitly:
`solve` never picks one by itself. Every result records `precond`, `dtype`, `device` and `work`,
so a benchmark row can name what it used.

Stops (`stop_reason` per right-hand side): "converged"; "max_iter"; "stall" (invariant (a));
"breakdown" (pAp <= 0 or r.z <= 0, or either not finite: the operator or the preconditioner is not
definite, so CG cannot continue; the pending correction is checked first); "non_finite" (the
residual turned inf / nan, e.g. from a non-finite load); "final_check_missed" (a check met tol on
its line-search residual, but the direct float64 recompute of the returned u did not: only near
the float64 floor).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import torch

from trabec.fem.multigrid import MultigridBuildError, build_mg, jacobi_fallback
from trabec.fem.operator import (
    apply_K_prepared,
    diag_K,
    dofs_per_node,
    refuse_dropped_loads,
    solver_fixed_nodes,
)

_HI = torch.float64
_DROP = 0.1  # recompute the true residual each time the recursive one falls by this factor
_RESTART_GAP = 2.0  # restart CG when the true residual exceeds the recursive one by this factor
_STALL_GAIN = 0.5  # a check gains if it at least halves the best true residual so far ...
_STALL_STRIKES = 6  # ... this many checks in a row without a gain: stop, unconverged
_STAGNANT = 1500  # float32 work: this long without a new recursive minimum forces a check + restart


@dataclass
class SolveResult:
    """Per-right-hand-side tensors are (R,) on the solve's device; see the module docstring."""

    u: torch.Tensor  # (R, d, nx+1, ny+1, nz+1), always float64
    iters: torch.Tensor  # (R,) CG iterations (work-precision apply_K) each right-hand side took
    rel_res: torch.Tensor  # (R,) true ||f - K u|| / ||f||, recomputed in float64 from u
    converged: bool  # every right-hand side's true residual reached tol
    preconditioner: str  # the one actually used: "jacobi", "mg" or "jacobi-fallback"
    true_res_evals: torch.Tensor  # (R,) float64 apply_K calls (checks) on top of `iters`
    work: torch.Tensor  # (R,) float64, work-precision fine apply_K units incl. the preconditioner
    iters_mg: torch.Tensor  # (R,) the part of `iters` run with multigrid ...
    iters_jacobi: torch.Tensor  # (R,) ... and with Jacobi; iters = iters_mg + iters_jacobi
    fell_back: torch.Tensor  # (R,) bool, solved (again) by the Jacobi fallback
    stagnant_restarts: torch.Tensor  # (R,) checks + restarts forced by the stagnation rule
    stop_reason: tuple[str, ...]  # (R,) why each right-hand side stopped (module docstring)
    precond: str  # the preconditioner asked for (the `precond` argument)
    dtype: torch.dtype  # work precision (F's dtype)
    device: torch.device  # F's device
    fallback_reason: str | None = None  # why the Jacobi fallback ran (or could not run)


class Preconditioner(Protocol):
    cost: float  # fine apply_K units per right-hand side and application

    def __call__(self, r: torch.Tensor) -> torch.Tensor: ...


class Jacobi:
    """z = r / diag(K); fixed dofs map to themselves (diag_K is 1 there)."""

    cost = 0.0  # a diagonal scaling, no operator apply

    def __init__(self, E: torch.Tensor, fixed: torch.Tensor, ke: torch.Tensor, h: float, conv=None):
        self.inv_diag = 1.0 / diag_K(E, ke, h, fixed, conv=conv)

    def __call__(self, r: torch.Tensor) -> torch.Tensor:
        return r * self.inv_diag


def _make_preconditioner(
    name: str,
    E: torch.Tensor,
    fixed: torch.Tensor,
    ke: torch.Tensor,
    h: float,
    active: torch.Tensor | None,
    work: torch.dtype,
    conv=None,
) -> Preconditioner:
    """E and ke are float64; `work` is the dtype the preconditioner is applied in."""
    if name == "jacobi":
        cw = None if conv is None else conv.to(device=E.device, dtype=work)
        return Jacobi(E.to(work), fixed, ke.to(work), h, conv=cw)
    if name == "mg":  # geometric multigrid; `jacobi_fallback` handles build failures and rows
        # it does not converge. Built from float64 E and ke: a float32-rounded ke loses its exact
        # rigid-body null space, which makes a singular Galerkin coarse matrix look merely
        # ill-conditioned (Cholesky passes, B gains a huge spurious mode; float32 PCG stalled at
        # 5e-2 on such a case).
        try:
            if conv is None:
                return build_mg(E, fixed, ke, h, active)
            return build_mg(E, fixed, ke, h, active, conv=conv)
        except Exception as err:  # out of memory, a failed factorisation, ...
            raise MultigridBuildError(f"{type(err).__name__}: {err}") from err
    raise ValueError(f"unknown preconditioner {name!r}; expected 'jacobi' or 'mg'")


def _dot(a: torch.Tensor, b: torch.Tensor) -> torch.Tensor:
    """Per-right-hand-side dot product, accumulated in float64."""
    return (a * b).flatten(1).sum(dim=1, dtype=_HI)


def _norm(a: torch.Tensor) -> torch.Tensor:
    return a.flatten(1).to(_HI).norm(dim=1)


def _bcast(s: torch.Tensor) -> torch.Tensor:
    return s.view(-1, 1, 1, 1, 1)


def _stop_reasons(
    rel_best: torch.Tensor,
    tol: float,
    done: torch.Tensor,
    halted: torch.Tensor,
    rel_last: torch.Tensor,
    strikes: torch.Tensor,
) -> tuple[str, ...]:
    """Why each right-hand side stopped (see "Stops" in the module docstring)."""

    def reason(conv: bool, met: bool, broke: bool, finite: bool, stalled: bool) -> str:
        if conv:
            return "converged"
        if met:
            return "final_check_missed"
        if broke:
            return "breakdown"
        if not finite:
            return "non_finite"
        return "stall" if stalled else "max_iter"

    rows = zip(
        (rel_best <= tol).tolist(),
        done.tolist(),
        halted.tolist(),
        torch.isfinite(rel_last).tolist(),
        (strikes >= _STALL_STRIKES).tolist(),
        strict=True,
    )
    return tuple(reason(*row) for row in rows)


@jacobi_fallback
@torch.no_grad()
def solve(
    E: torch.Tensor,
    F: torch.Tensor,
    fixed: torch.Tensor,
    ke: torch.Tensor,
    h: float,
    *,
    x0: torch.Tensor | None = None,
    tol: float = 1e-5,
    max_iter: int = 2000,
    precond: str = "jacobi",
    active: torch.BoolTensor | None = None,
    mg_max_iter: int | None = None,
    conv=None,
) -> SolveResult:
    """Solve K(E) u_i = F_i for a batch F (R, d, nx+1, ny+1, nz+1); u is 0 on fixed dofs.

    The CG iteration runs in F's dtype on F's device; u, rel_res and the convergence test are
    float64 (see the module docstring for why). d is the dofs per node of the element matrix ke
    (8 d, 8 d): 3 for elasticity, 1 for heat conduction (`trabec.physics`). The iteration, the
    preconditioners and the stop rules are the same for both; their constants were measured on
    elasticity. `fixed` is a node mask (all its dofs). Nodes
    touched by no active cell (`active`, cell mask nx x ny x nz) are fixed too, as are nodes whose
    stiffness diagonal is not positive (only cells with E <= 0 around them), so K stays definite.
    With `active` given, E must be 0 outside it (ValueError otherwise): an inactive cell with
    E > 0 would tie its free nodes to the nodes fixed here, a support nobody asked for.
    `x0` (same shape as F) warm-starts the iteration. A load on a caller-fixed dof goes into the
    support reaction (u is 0 there either way); a load on a node the solver fixes for the caller
    (inactive-only or stiffless) raises ValueError naming the rows, since it would be lost. E must
    be finite and >= 0 (ValueError otherwise). Runs without autograd: grad-carrying E, F or x0
    give a graph-free result (sensitivities come from the adjoint, not from differentiating CG).

    `precond` is "jacobi" or "mg" and is never chosen automatically: the strongest baseline
    depends on device and resolution and is picked by benchmark (module docstring). With "mg",
    multigrid gets `mg_max_iter` iterations (default max_iter // 4, at least 1) and the Jacobi
    fallback the rest of `max_iter` (`trabec.fem.multigrid.jacobi_fallback`); `iters` never
    exceeds `max_iter`. `mg_max_iter` is ignored for "jacobi".

    Never raises on non-convergence: check `converged`, `rel_res`, `iters` and `stop_reason`; a
    non-finite residual or a CG breakdown stops that right-hand side and leaves it unconverged.
    u is the best checked iterate (invariant (c) in the module docstring). A zero load (over the
    free dofs) returns u = 0, rel_res = 0, converged, without any operator apply, x0 or not.
    """
    d = dofs_per_node(ke)
    if F.ndim != 5 or F.shape[1] != d or tuple(F.shape[2:]) != tuple(s + 1 for s in E.shape):
        raise ValueError(
            f"F must be (R, {d}, nx+1, ny+1, nz+1) for E {tuple(E.shape)} and a "
            f"{tuple(ke.shape)} ke, got {tuple(F.shape)}"
        )
    if precond not in ("jacobi", "mg"):
        raise ValueError(f"unknown preconditioner {precond!r}; expected 'jacobi' or 'mg'")
    if not bool(torch.isfinite(E).all()) or bool((E < 0).any()):
        raise ValueError("E must be finite and >= 0 (E < 0 makes K indefinite)")
    work, device = F.dtype, F.device
    E_hi = E.to(dtype=_HI, device=device)
    ke_hi = ke.to(dtype=_HI, device=device)
    conv_hi = None if conv is None else conv.to(device=device, dtype=_HI)
    conv_w = None if conv is None else conv.to(device=device, dtype=work)
    fixed, added = solver_fixed_nodes(E_hi, ke_hi, h, fixed, active, conv=conv_hi)
    refuse_dropped_loads(F, added)
    # The operator's conversions are done once here instead of in every apply (same values).
    op_w = (E_hi.to(work) * h, ke_hi.to(work), (~fixed).to(work), fixed, conv_w)
    op_hi = (E_hi * h, ke_hi, (~fixed).to(_HI), fixed, conv_hi)

    def A_work(v: torch.Tensor) -> torch.Tensor:
        return apply_K_prepared(v, *op_w)

    def A_hi(v: torch.Tensor) -> torch.Tensor:
        return apply_K_prepared(v, *op_hi)

    zero = torch.zeros((), dtype=_HI, device=device)
    one = torch.ones((), dtype=_HI, device=device)
    b = torch.where(fixed, zero, F.to(_HI))
    R = b.shape[0]
    bnorm = _norm(b)
    unloaded = bnorm == 0  # u = 0 exactly: nothing to iterate, even from an x0
    scale = torch.where(unloaded, torch.ones_like(bnorm), bnorm)
    evals = torch.zeros(R, dtype=torch.long, device=device)
    if x0 is None:
        x = torch.zeros_like(b)
        r_hi = b.clone()
    else:
        x0 = x0.to(dtype=_HI, device=device).expand_as(b)
        x = torch.where(fixed | _bcast(unloaded), zero, x0)
        warm = (~unloaded).nonzero().squeeze(1)
        if warm.numel() == R:
            r_hi = b - A_hi(x)
        else:
            r_hi = b.clone()
            if warm.numel():
                r_hi[warm] = b[warm] - A_hi(x[warm])
        evals[warm] = 1
    rel_last = _norm(r_hi) / scale  # true residual at the last check
    x_best, rel_best = x.clone(), rel_last.clone()  # best checked iterate (invariant c)
    done = rel_last <= tol
    target = torch.full((R,), tol, dtype=_HI, device=device)  # recursive level for a check
    iters = torch.zeros(R, dtype=torch.long, device=device)
    strikes = torch.zeros(R, dtype=torch.long, device=device)
    dirty = torch.zeros(R, dtype=torch.bool, device=device)  # d holds an unchecked correction
    halted = torch.zeros(R, dtype=torch.bool, device=device)  # CG broke down (pAp or r.z <= 0)
    inf = torch.tensor(float("inf"), dtype=_HI, device=device)
    rec_min = torch.full((R,), float("inf"), dtype=_HI, device=device)  # since the last check
    idle = torch.zeros(R, dtype=torch.long, device=device)  # iterations since rec_min fell
    stagnant_restarts = torch.zeros(R, dtype=torch.long, device=device)
    watch_stagnation = work != _HI  # float64 work never needed it (module docstring)

    d = torch.zeros_like(b, dtype=work)  # correction since the last check
    r = r_hi.to(work, copy=True)  # never an alias of r_hi (float64 work)
    # The preconditioner is built (and applied) only if some right-hand side has to iterate.
    start = ~done & torch.isfinite(rel_last)
    papps = start.long()  # preconditioner applications per right-hand side
    rows = start.nonzero().squeeze(1)
    M, cost = None, 0.0

    def _build_pre(E_p, fixed_p, ke_p, h_p, active_p, work_p):
        if conv_hi is None:
            return _make_preconditioner(precond, E_p, fixed_p, ke_p, h_p, active_p, work_p)
        return _make_preconditioner(
            precond, E_p, fixed_p, ke_p, h_p, active_p, work_p, conv=conv_hi
        )

    if rows.numel() == R:
        M = _build_pre(E_hi, fixed, ke_hi, h, active, work)
        z = M(r)
    else:
        z = torch.zeros_like(r)
        if rows.numel():
            M = _build_pre(E_hi, fixed, ke_hi, h, active, work)
            z[rows] = M(r[rows])
    if M is not None:
        cost = float(M.cost)
    p = z.clone()
    rz = _dot(r, z)

    def check(U: torch.Tensor, rel_rec: torch.Tensor) -> torch.Tensor:
        """Fold d into x for rows U with an energy line search; update the bookkeeping.

        Returns, per row of U, whether CG should restart there.
        """
        dU = d[U].to(_HI)
        d[U] = 0
        dirty[U] = False
        rec_min[U] = inf
        idle[U] = 0
        r0 = r_hi[U]
        r1 = b[U] - A_hi(x[U] + dU)  # the true residual of x + d
        evals[U] += 1
        # x + a d with a minimising the energy error along d (K d = r0 - r1, no extra apply).
        # A float32 correction can be far off on high-contrast moduli; this step never makes the
        # energy error worse, where a = 1 can (true residual 1 -> 26.7 at contrast 1e-4).
        Kd = r0 - r1
        dKd = _dot(dU, Kd)
        a = _dot(dU, r0) / dKd
        a = torch.where(torch.isfinite(a) & (dKd > 0), a, one).clamp(0.0, 2.0)
        x[U] = x[U] + _bcast(a) * dU
        rU = r0 - _bcast(a) * Kd
        r_hi[U] = rU
        new = _norm(rU) / scale[U]

        best = rel_best[U]
        # Stall: `_STALL_STRIKES` checks in a row, each after the recursion claimed a gain, none
        # of which halves the best true residual - the correction is no longer representable.
        # Single checks say little: after a float32 divergence the truth jumps above the best and
        # recovers within ~3 checks (contrast 1e-4 / 3e-5 beams), and at the float64 floor the
        # line search is noise, so the residual oscillates instead of staying level.
        gained = new <= _STALL_GAIN * best
        strikes[U] = torch.where(gained, 0, strikes[U] + 1)
        # A check that reached `target` but missed tol asks the recursion for that much more next
        # time, instead of checking each time it touches tol again (spins near the floor).
        missed = (rel_rec <= target[U]) & (new > tol)
        target[U] = torch.where(missed, target[U] * tol / new, target[U])

        improved = new < best
        x_best[U[improved]] = x[U[improved]]
        rel_best[U] = torch.minimum(best, new)
        rel_last[U] = new
        done[U] = new <= tol
        r[U] = rU.to(work)
        # Restart where the truth is far from the recursion: the old direction is then no longer
        # conjugate (keeping it stalls float32 CG on high-contrast moduli).
        return new > _RESTART_GAP * rel_rec

    # The live set S changes only in a check (done, strikes and rel_last; a breakdown always
    # checks), so it is recomputed after an iteration that checked, not every iteration; while all
    # rows are live (`full`) the loop works on whole tensors, without gathers and scatters. One
    # host sync per iteration remains (`need.any()`), plus one per check.
    S, full, refresh = None, False, True

    def take(t: torch.Tensor) -> torch.Tensor:
        return t if full else t[S]

    def put(t: torch.Tensor, v: torch.Tensor) -> None:
        if full:
            t.copy_(v)
        else:
            t[S] = v

    for _ in range(max_iter):
        if refresh:
            live = ~done & ~halted & torch.isfinite(rel_last) & (strikes < _STALL_STRIKES)
            S = live.nonzero().squeeze(1)
            if S.numel() == 0:
                break
            full, refresh = S.numel() == R, False
        pS = take(p)
        Ap = A_work(pS)
        pAp = _dot(pS, Ap)
        rz_S = take(rz)
        # A breakdown: pAp <= 0 (K not definite on p) or r.z <= 0 (M not definite on r; r is
        # not 0 here, or a check would have stopped the row), or either nan.
        ok = (pAp > 0) & (rz_S > 0)
        alpha = _bcast(torch.where(ok, rz_S / pAp, zero).to(work))
        if full:
            d.add_(alpha * pS)
            r.sub_(alpha * Ap)
            rS = r
        else:
            d[S] = d[S] + alpha * pS
            rS = r[S] - alpha * Ap
            r[S] = rS
        rel_rec = _norm(rS) / take(scale)
        put(iters, take(iters) + 1)
        put(dirty, torch.ones_like(ok))
        # A breakdown cannot continue (alpha = 0 would leave r unchanged until max_iter): check
        # the pending correction, then stop the row.
        put(halted, ~ok)

        # Stagnation: float32 CG can lose conjugacy for good and leave the recursive residual
        # wandering a decade above the last check (soft-zone beam at contrast 3e-5 on one thread:
        # 16700 iterations between 1e-4 and 1e-2, no check, so no stall strike either). No new
        # recursive minimum for `_STAGNANT` iterations forces a check and a restart; such checks
        # count toward the stall rule like any other. Float32 work only (module docstring).
        if watch_stagnation:
            rec_min_S, idle_S = take(rec_min), take(idle)
            lower = rel_rec < rec_min_S
            put(rec_min, torch.where(lower, rel_rec, rec_min_S))
            idle_S = torch.where(lower, 0, idle_S + 1)
            put(idle, idle_S)
            stagnant = idle_S >= _STAGNANT
            put(stagnant_restarts, take(stagnant_restarts) + stagnant)
        else:
            stagnant = torch.zeros_like(ok)

        need = (rel_rec <= take(target)) | (rel_rec <= _DROP * take(rel_last))
        need |= ~torch.isfinite(rel_rec) | ~ok | stagnant
        restart = torch.zeros_like(need)
        if bool(need.any()):
            restart[need] = check(S[need], rel_rec[need])
            restart |= stagnant
            rS = take(r)
            refresh = True

        zS = M(rS)
        put(papps, take(papps) + 1)
        rz_new = _dot(rS, zS)
        beta = torch.where(rz_S > 0, rz_new / rz_S, zero)  # rz_S: rz before this update
        beta = torch.where(restart, zero, beta)
        p_new = zS + _bcast(beta.to(work)) * pS
        if full:
            p = p_new
        else:
            p[S] = p_new
        put(rz, rz_new)

    # Out of iterations: check pending corrections, then report the best iterate's residual
    # recomputed directly (the line-search residual can differ from it near the float64 floor).
    pending = dirty.nonzero().squeeze(1)
    if pending.numel():
        check(pending, _norm(r[pending]) / scale[pending])
    touched = (iters > 0).nonzero().squeeze(1)
    if touched.numel():
        rel_best[touched] = _norm(b[touched] - A_hi(x_best[touched])) / scale[touched]
        evals[touched] += 1

    mg = precond == "mg"
    return SolveResult(
        u=x_best,
        iters=iters,
        rel_res=rel_best,
        converged=bool((rel_best <= tol).all()),
        preconditioner=precond,
        true_res_evals=evals,
        work=iters.to(_HI) + papps.to(_HI) * cost,
        iters_mg=iters.clone() if mg else torch.zeros_like(iters),
        iters_jacobi=torch.zeros_like(iters) if mg else iters.clone(),
        fell_back=torch.zeros(R, dtype=torch.bool, device=device),
        stagnant_restarts=stagnant_restarts,
        stop_reason=_stop_reasons(rel_best, tol, done, halted, rel_last, strikes),
        precond=precond,
        dtype=work,
        device=device,
    )
