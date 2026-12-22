import warnings

import pytest
import torch

import trabec.fem.solve as solve_module
from trabec.fem.element import hex8_ke
from trabec.fem.operator import apply_K, apply_K_prepared
from trabec.fem.solve import SolveResult, solve

NU = 0.35
E0 = 1900.0


def cantilever(shape=(48, 8, 8), h=1.0, P=1.0):
    """Beam along x, clamped at x = 0, total shear P in -z spread over the tip face.

    The tip load uses consistent nodal weights for a uniform traction (product of 1D trapezoid
    weights), so the resultant is exactly P.
    """
    nx, ny, nz = shape
    fixed = torch.zeros(nx + 1, ny + 1, nz + 1, dtype=torch.bool)
    fixed[0] = True
    wy = torch.ones(ny + 1, dtype=torch.float64)
    wy[[0, -1]] = 0.5
    wz = torch.ones(nz + 1, dtype=torch.float64)
    wz[[0, -1]] = 0.5
    w = torch.outer(wy, wz)
    F = torch.zeros(1, 3, nx + 1, ny + 1, nz + 1, dtype=torch.float64)
    F[0, 2, -1] = -P * w / w.sum()
    return fixed, F


def test_cantilever_tip_deflection():
    shape, h, P = (48, 8, 8), 1.0, 1.0
    fixed, F = cantilever(shape, h, P)
    E = torch.full(shape, E0, dtype=torch.float64)
    r = solve(E, F, fixed, hex8_ke(NU), h, tol=1e-8, max_iter=5000)
    assert r.converged

    L, b, d = (n * h for n in shape)
    inertia = b * d**3 / 12
    G = E0 / (2 * (1 + NU))
    kappa = 10 * (1 + NU) / (12 + 11 * NU)  # rectangular section
    delta = P * L**3 / (3 * E0 * inertia) + P * L / (kappa * G * b * d)
    tip = -r.u[0, 2, -1].mean()
    assert abs(tip - delta) <= 0.05 * delta


class ZeroPreconditioner:
    """A preconditioner that returns 0: p = 0, so CG breaks down at the first iteration."""

    cost = 0.0  # `Preconditioner` requires it; `solve` reads it without a default

    def __call__(self, r):
        return torch.zeros_like(r)


class NegatedPreconditioner:
    """z = -r: negative definite, so rz < 0 (pAp > 0 still), the other breakdown."""

    cost = 0.0

    def __call__(self, r):
        return -r


def random_problem(seed=0, shape=(10, 6, 5), R=3, h=3.0):
    g = torch.Generator().manual_seed(seed)
    E = E0 * (0.05 + torch.rand(shape, generator=g, dtype=torch.float64))
    fixed = torch.zeros(*(s + 1 for s in shape), dtype=torch.bool)
    fixed[0] = True
    F = torch.randn(R, 3, *(s + 1 for s in shape), generator=g, dtype=torch.float64)
    return E, F, fixed, h


def test_result_shapes_and_residual():
    E, F, fixed, h = random_problem()
    ke = hex8_ke(NU)
    r = solve(E, F, fixed, ke, h, tol=1e-9)
    assert isinstance(r, SolveResult)
    assert r.u.shape == F.shape
    assert r.iters.shape == (3,) and r.rel_res.shape == (3,)
    assert r.converged and r.preconditioner == "jacobi"
    assert (r.rel_res <= 1e-9).all()
    assert (r.u[:, :, fixed] == 0).all()
    b = torch.where(fixed, 0.0, F)
    res = apply_K(r.u, E, ke, h, fixed) - b
    for i in range(3):
        assert res[i].norm() <= 1e-8 * b[i].norm()


def test_batch_equals_individual():
    E, F, fixed, h = random_problem(seed=1)
    F[1] *= 1e3  # different scales converge at different iterations
    ke = hex8_ke(NU)
    rb = solve(E, F, fixed, ke, h, tol=1e-8)
    assert rb.converged
    for i in range(3):
        ri = solve(E, F[i : i + 1], fixed, ke, h, tol=1e-8)
        assert ri.converged
        assert (rb.u[i] - ri.u[0]).norm() <= 1e-6 * ri.u[0].norm()
        assert rb.iters[i] == ri.iters[0]


def test_converged_right_hand_sides_stop_updating():
    E, F, fixed, h = random_problem(seed=2)
    F[0] = 0.0
    r = solve(E, F, fixed, hex8_ke(NU), h, tol=1e-8)
    assert r.converged
    assert r.iters[0] == 0 and (r.u[0] == 0).all()
    assert (r.iters[1:] > 0).all()


def test_warm_start_needs_fewer_iterations():
    # "E changed by 2 %" is taken per cell (up to +-2 %, like an optimizer step): a uniform 2 %
    # scaling makes the warm start exact up to scale, so its Krylov space equals the cold one and
    # it saves nothing. The halving holds at the optimizer's early tolerance (1e-2): measured
    # 10 vs 209 iterations. At 1e-5 a linearly convergent solver only drops the needed reduction
    # from 1e-5 to about 1e-5 / 2e-2 (measured 227 vs 307), so there it must merely be fewer.
    shape, h = (24, 8, 8), 1.0
    fixed, F = cantilever(shape, h)
    g = torch.Generator().manual_seed(3)
    E = E0 * (0.5 + torch.rand(shape, generator=g, dtype=torch.float64))
    ke = hex8_ke(NU)
    prev = solve(E, F, fixed, ke, h, tol=1e-8, max_iter=5000)
    assert prev.converged
    E2 = E * (1 + 0.02 * (2 * torch.rand(shape, generator=g, dtype=torch.float64) - 1))
    for tol, factor in ((1e-2, 0.5), (1e-5, 1.0)):
        cold = solve(E2, F, fixed, ke, h, tol=tol, max_iter=5000)
        warm = solve(E2, F, fixed, ke, h, x0=prev.u, tol=tol, max_iter=5000)
        assert cold.converged and warm.converged
        assert warm.iters[0] < factor * cold.iters[0]


def test_unconverged_is_reported():
    E, F, fixed, h = random_problem(seed=4)
    r = solve(E, F, fixed, hex8_ke(NU), h, tol=1e-5, max_iter=3)
    assert not r.converged and (r.rel_res > 1e-5).any()
    assert (r.iters <= 3).all()


def test_active_fixes_nodes_off_material():
    shape, h = (8, 6, 4), 3.0
    E, F, fixed, _ = random_problem(seed=5, shape=shape)
    active = torch.zeros(shape, dtype=torch.bool)
    active[:5, :4] = True
    touched = torch.zeros(*(s + 1 for s in shape), dtype=torch.bool)
    touched[:6, :5] = True
    F[..., ~touched] = 0.0  # a load off the material would be lost: solve refuses it (H3)
    ke = hex8_ke(NU)
    # an inactive cell with E > 0 would tie the free nodes to the fixed ones: refused
    with pytest.raises(ValueError, match="outside `active`"):
        solve(torch.where(active, E, 1e-4 * E0), F, fixed, ke, h, tol=1e-9, active=active)
    E = torch.where(active, E, 0.0)
    r = solve(E, F, fixed, ke, h, tol=1e-9, active=active)
    assert r.converged

    assert (r.u[:, :, ~touched] == 0).all()
    ref = solve(E, F, fixed | ~touched, ke, h, tol=1e-9)
    assert torch.allclose(r.u, ref.u, rtol=0, atol=1e-12 * ref.u.abs().max())


def test_unknown_preconditioner_is_rejected():
    E, F, fixed, h = random_problem()
    with pytest.raises(ValueError, match="preconditioner"):
        solve(E, F, fixed, hex8_ke(NU), h, precond="ilu")


def test_zero_modulus_cells_without_active_are_fixed():
    shape, h = (8, 6, 4), 3.0
    E, F, fixed, _ = random_problem(seed=6, shape=shape)
    material = torch.zeros(shape, dtype=torch.bool)
    material[:5, :4] = True
    E = torch.where(material, E, 0.0)
    touched = torch.zeros(*(s + 1 for s in shape), dtype=torch.bool)
    touched[:6, :5] = True
    F[..., ~touched] = 0.0
    ke = hex8_ke(NU)
    r = solve(E, F, fixed, ke, h, tol=1e-9)
    assert r.converged and torch.isfinite(r.u).all()
    ref = solve(E, F, fixed, ke, h, tol=1e-9, active=material)
    assert torch.allclose(r.u, ref.u, rtol=0, atol=1e-12 * ref.u.abs().max())


def test_non_finite_load_stops_without_iterating():
    E, F, fixed, h = random_problem(seed=7)
    F[1, 2, -1, -1, -1] = float("inf")
    r = solve(E, F, fixed, hex8_ke(NU), h, tol=1e-8, max_iter=500)
    assert not r.converged
    assert r.iters[1] == 0 and not torch.isfinite(r.rel_res[1])
    assert (r.rel_res[[0, 2]] <= 1e-8).all()


# --- float32 work precision ---------------------------------------------------------------------


def soft_zone_beam(shape=(48, 8, 8), contrast=1e-3):
    """The cantilever with a softer middle sixth of its length (a hinge), E x `contrast` there."""
    fixed, F = cantilever(shape)
    x = torch.arange(shape[0]).view(-1, 1, 1).expand(shape)
    n = shape[0]
    soft = (x >= 5 * n // 12) & (x < 7 * n // 12)
    return torch.where(soft, contrast * E0, E0).to(torch.float64), F, fixed


def beams():
    fixed, F = cantilever()
    return {
        "uniform": (torch.full((48, 8, 8), E0, dtype=torch.float64), F, fixed),
        "soft_zone": soft_zone_beam(),
    }


def true_rel_res(u, E, F, fixed, h=1.0):
    b = torch.where(fixed, 0.0, F.double())
    res = b - apply_K(u.double(), E.double(), hex8_ke(NU), h, fixed)
    return res.flatten(1).norm(dim=1) / b.flatten(1).norm(dim=1)


@pytest.mark.parametrize("case", ["uniform", "soft_zone"])
def test_float32_reports_its_true_residual_and_compliance(case):
    # Plain float32 CG reported 8e-6 here while the true residual was 1.2e-2 (uniform) and 2.7
    # (soft zone), with the soft-zone compliance 0.7 % off; see trabec.fem.solve.
    E, F, fixed = beams()[case]
    ke = hex8_ke(NU)  # float64, cast to the work dtype inside
    r32 = solve(E.float(), F.float(), fixed, ke, 1.0, tol=1e-5, max_iter=5000)
    assert r32.u.dtype == torch.float64
    true = true_rel_res(r32.u, E.float(), F, fixed)  # the operator it was given
    assert torch.allclose(r32.rel_res, true, rtol=1e-6, atol=0)
    assert r32.converged and (true <= 1e-5).all()

    r64 = solve(E, F, fixed, ke, 1.0, tol=1e-8, max_iter=5000)
    c32, c64 = (F * r32.u).sum(), (F * r64.u).sum()
    assert abs(c32 - c64) <= 1e-4 * abs(c64)


def test_float32_below_the_floor_is_unconverged_and_stops_early():
    # The attainable floor is that of the float64 residual (2.3e-13 on this beam); asking for less
    # must report converged=False with the floor it reached, and stall detection must stop the run
    # long before max_iter.
    shape = (24, 8, 8)
    fixed, F = cantilever(shape)
    E = torch.full(shape, E0, dtype=torch.float64)
    r = solve(E.float(), F.float(), fixed, hex8_ke(NU), 1.0, tol=1e-14, max_iter=8000)
    assert not r.converged
    assert r.iters[0] < 2000
    assert 1e-14 < r.rel_res[0] <= 1e-11
    assert torch.allclose(r.rel_res, true_rel_res(r.u, E, F, fixed), rtol=1e-6, atol=0)


def test_load_on_nodes_without_stiffness_is_rejected():
    shape, h = (8, 6, 4), 3.0
    E, F, fixed, _ = random_problem(seed=8, shape=shape)
    E[5:] = 0.0  # nodes with x index >= 6 touch only E = 0 cells
    with pytest.raises(ValueError, match="only E <= 0 cells touch"):
        solve(E, F, fixed, hex8_ke(NU), h)
    F[..., 6:, :, :] = 0.0
    assert solve(E, F, fixed, hex8_ke(NU), h, tol=1e-8).converged  # loads on `fixed` stay legal


# Invariant (b): a tol below the attainable floor stops well before max_iter, unconverged.
@pytest.mark.parametrize(
    "case,tol",
    [("uniform", 1e-12), ("soft_zone", 1e-10), ("uniform_24", 8e-14)],
)
def test_tol_just_below_the_floor_stops_early(case, tol):
    # Floors: ~2e-12 (uniform 48x8x8), 2.3e-10 (soft zone), 2.3e-13 (uniform 24x8x8). A tol within
    # a decade below them is reached by the recursion before any tenfold drop; without the early
    # stop the loop spun to max_iter (uniform at 1e-12: 6000 iterations + 2397 float64 applies).
    if case == "uniform_24":
        fixed, F = cantilever((24, 8, 8))
        E = torch.full((24, 8, 8), E0, dtype=torch.float64)
    else:
        E, F, fixed = beams()[case]
    r = solve(E.float(), F.float(), fixed, hex8_ke(NU), 1.0, tol=tol, max_iter=6000)
    assert not r.converged
    assert r.iters[0] <= 4500 and r.true_res_evals[0] <= 40
    assert r.rel_res[0] <= 10 * tol
    assert torch.allclose(r.rel_res, true_rel_res(r.u, E.float(), F, fixed), rtol=1e-6, atol=0)


# Invariant (a): what the round-1 solver converged must still converge (it took 5201 and 17379
# iterations; a stall rule scored on single checks stopped both early, at a true residual of 1.6
# and 0.87, after float32 divergence jumps that the run would have recovered from).
# The thread count changes float32 reduction order, so it must hold at 1, 4 and 8 threads: at 3e-5
# on one thread the recursion lost conjugacy after a check and wandered between 1e-4 and 1e-2 for
# 16700 iterations without triggering another, ending at max_iter with rel_res 2.7e-4 (task 14
# addendum; fixed by the `_STAGNANT` check). Before that check, 8 threads on Modal's CPU also
# ended at max_iter (rel_res 1.2e-3, task 16).
@pytest.mark.parametrize("threads", [1, 4, 8])
@pytest.mark.parametrize(
    "contrast", [1e-4, pytest.param(3e-5, marks=pytest.mark.slow)], ids=["1e-4", "3e-5"]
)
def test_float32_converges_on_high_contrast(contrast, threads):
    E, F, fixed = soft_zone_beam(contrast=contrast)
    before = torch.get_num_threads()
    torch.set_num_threads(threads)
    try:
        r = solve(E.float(), F.float(), fixed, hex8_ke(NU), 1.0, tol=1e-5, max_iter=20000)
    finally:
        torch.set_num_threads(before)
    assert r.converged and r.stop_reason == ("converged",)
    assert torch.allclose(r.rel_res, true_rel_res(r.u, E.float(), F, fixed), rtol=1e-6, atol=0)


# Invariant (c): the returned u is the best iterate seen at a true-residual check, so rel_res is
# never above the starting residual even where float32 makes no headway at all (contrast 1e-7:
# the round-1 solver returned residuals of 5e6 on such beams).
def test_never_returns_worse_than_the_start():
    shape = (12, 4, 4)
    E, F, fixed = soft_zone_beam(shape, contrast=1e-7)
    ke = hex8_ke(NU)
    r = solve(E.float(), F.float(), fixed, ke, 1.0, tol=1e-5, max_iter=2000)
    assert not r.converged
    assert r.rel_res[0] <= 1.0
    assert torch.allclose(r.rel_res, true_rel_res(r.u, E.float(), F, fixed), rtol=1e-6, atol=0)

    start = solve(E.float().double(), F, fixed, ke, 1.0, tol=1e-2, max_iter=6000)
    assert start.converged
    w = solve(E.float(), F.float(), fixed, ke, 1.0, x0=start.u, tol=1e-5, max_iter=2000)
    assert w.rel_res[0] <= true_rel_res(start.u, E.float(), F, fixed)[0]


@pytest.mark.parametrize("dtype", [torch.float32, torch.float64])
def test_true_res_evals_counts_the_float64_applies(dtype, monkeypatch):
    E, F, fixed, h = random_problem(seed=9)
    F[2] = 0.0
    rows = {"hi": 0, "all": 0}

    def counting(v, *args):
        rows["all"] += v.shape[0]
        rows["hi"] += v.shape[0] if v.dtype == torch.float64 else 0
        return apply_K_prepared(v, *args)

    # solve applies K through apply_K_prepared (task 14 / M5: it used to call apply_K)
    monkeypatch.setattr(solve_module, "apply_K_prepared", counting)
    r = solve(E.to(dtype), F.to(dtype), fixed, hex8_ke(NU), h, tol=1e-6)
    assert r.converged and r.true_res_evals.shape == (3,)
    assert (r.true_res_evals[:2] >= 1).all() and r.true_res_evals[2] == 0  # zero load: no check
    if dtype == torch.float32:
        assert int(r.true_res_evals.sum()) == rows["hi"]
    else:  # every apply is float64: iterations plus checks
        assert int(r.iters.sum() + r.true_res_evals.sum()) == rows["all"]

    rw = solve(E.to(dtype), F.to(dtype), fixed, hex8_ke(NU), h, tol=1e-6, x0=r.u)
    assert (rw.iters == 0).all()
    # x0 is checked once; a zero load returns 0 without one (task 14 / L1: it used to be checked)
    assert rw.true_res_evals.tolist() == [1, 1, 0]


# --- review-main-fem findings (task 14) --------------------------------------------------------


def saved_for_backward(fn):
    """Run fn and count the tensors autograd saved for a backward pass meanwhile."""
    saved = []

    def pack(t):
        saved.append(t.shape)
        return t

    with torch.autograd.graph.saved_tensors_hooks(pack, lambda t: t):
        out = fn()
    return out, len(saved)


@pytest.mark.parametrize("precond", ["jacobi", "mg"])
def test_grad_carrying_inputs_are_not_tracked(precond):
    # H1: an optimizer's E = Emin + rho^3 (E0 - Emin) with rho.requires_grad used to drag a graph
    # through every CG iteration (5.5 MB per iteration on 12k cells) and to warn in build_mg.
    E, F, fixed, h = random_problem(seed=10)
    rho = torch.rand(E.shape, dtype=torch.float64, generator=torch.Generator().manual_seed(0))
    rho.requires_grad_(True)
    Eg = 1e-4 * E0 + rho**3 * (E - 1e-4 * E0)
    Fg = F.clone().requires_grad_(True)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        r, n_saved = saved_for_backward(
            lambda: solve(Eg, Fg, fixed, hex8_ke(NU), h, tol=1e-8, precond=precond)
        )
    assert r.converged
    assert n_saved == 0
    assert not r.u.requires_grad and r.u.grad_fn is None
    assert not r.rel_res.requires_grad


def tip_cantilever_with_inactive_tip(cells):
    """12x4x4 cantilever whose last cell layer is inactive at `cells` (y index slice)."""
    shape = (12, 4, 4)
    fixed, F = cantilever(shape)
    active = torch.ones(shape, dtype=torch.bool)
    active[-1, cells] = False
    E = torch.where(active, torch.full(shape, E0, dtype=torch.float64), 0.0)
    return E, F, fixed, active


@pytest.mark.parametrize("precond", ["jacobi", "mg"])
@pytest.mark.parametrize("cells,dropped", [(slice(None), 25), (slice(0, 2), 10)])
def test_load_on_inactive_only_nodes_is_rejected(cells, dropped, precond):
    # H3: the tip load sat on nodes only inactive cells touch; the solver fixed them, dropped the
    # load (all of it, or 37.5 % with half the tip inactive) and reported converged=True.
    E, F, fixed, active = tip_cantilever_with_inactive_tip(cells)
    F = torch.cat([torch.zeros_like(F), F])  # the offending load is row 1
    with pytest.raises(ValueError, match=rf"row 1: {dropped} node\(s\)"):
        solve(E, F, fixed, hex8_ke(NU), 1.0, active=active, precond=precond)


def test_negative_or_non_finite_modulus_is_rejected():
    # M2: E < 0 made K indefinite (CG broke down and spun to max_iter); NaN / Inf E only showed
    # up as rel_res nan. Both are caller errors and now fail loudly.
    E, F, fixed, h = random_problem(seed=11)
    for bad in (-50.0, float("nan"), float("inf")):
        Eb = E.clone()
        Eb[3, 2, 1] = bad
        with pytest.raises(ValueError, match="E must be finite and >= 0"):
            solve(Eb, F, fixed, hex8_ke(NU), h)


@pytest.mark.parametrize("dtype", [torch.float32, torch.float64])
def test_breakdown_stops_the_row_and_says_why(dtype, monkeypatch):
    # M2: with pAp <= 0 alpha was set to 0, the recursive residual never moved, no check fired
    # and the row spent every remaining iteration (2000 here). A preconditioner that returns 0
    # makes p = 0, so pAp = 0 at the first iteration.
    E, F, fixed, h = random_problem(seed=12)
    F[1] = 0.0
    monkeypatch.setattr(solve_module, "_make_preconditioner", lambda *a: ZeroPreconditioner())
    r = solve(E.to(dtype), F.to(dtype), fixed, hex8_ke(NU), h, tol=1e-8, max_iter=2000)
    assert not r.converged
    assert r.iters.tolist() == [1, 0, 1]
    assert r.stop_reason == ("breakdown", "converged", "breakdown")
    assert torch.equal(r.rel_res[[0, 2]], torch.ones(2, dtype=torch.float64))  # u stays 0


@pytest.mark.parametrize("dtype", [torch.float32, torch.float64])
def test_indefinite_preconditioner_is_a_breakdown(dtype, monkeypatch):
    # Review minor 6: z = -r gives rz < 0 while pAp > 0, so alpha < 0 and the old loop kept
    # iterating (moving away from the solution) until a stall or max_iter.
    E, F, fixed, h = random_problem(seed=12)
    monkeypatch.setattr(solve_module, "_make_preconditioner", lambda *a: NegatedPreconditioner())
    r = solve(E.to(dtype), F.to(dtype), fixed, hex8_ke(NU), h, tol=1e-8, max_iter=2000)
    assert not r.converged
    assert r.iters.tolist() == [1, 1, 1] and r.stop_reason == ("breakdown",) * 3
    assert (r.rel_res <= 1).all()  # never worse than the start


def test_stop_reason_names_a_missed_final_check():
    # Review minor 7: a row stopped on its line-search residual whose direct recompute is above
    # tol (L2, near the float64 floor) was labelled "max_iter" with iterations left.
    t = torch.tensor
    reasons = solve_module._stop_reasons(
        rel_best=t([2e-8, 5e-9, 2e-8], dtype=torch.float64),
        tol=1e-8,
        done=t([True, True, False]),
        halted=t([False, False, False]),
        rel_last=t([9e-9, 5e-9, 2e-8], dtype=torch.float64),
        strikes=t([0, 0, 0]),
    )
    assert reasons == ("final_check_missed", "converged", "max_iter")


def test_stagnation_rule_is_float32_only_and_counted(monkeypatch):
    # Review Important 2: the forced check and restart applies to float32 work only (float64
    # rows idled at most ~230 iterations in every measured solve) and is counted per row, so a
    # benchmark row can tell a clean run from a restarted one.
    E, F, fixed, h = random_problem(seed=16)
    monkeypatch.setattr(solve_module, "_STAGNANT", 1)  # fire at every idle iteration
    r32 = solve(E.float(), F.float(), fixed, hex8_ke(NU), h, tol=1e-6, max_iter=5000)
    r64 = solve(E, F, fixed, hex8_ke(NU), h, tol=1e-6, max_iter=5000)
    assert (r32.stagnant_restarts > 0).all() and (r64.stagnant_restarts == 0).all()
    assert r64.converged
    assert torch.allclose(r32.rel_res, true_rel_res(r32.u, E.float(), F, fixed, h), rtol=1e-6)


def test_zero_load_returns_zero_even_with_x0():
    # L1: a zero load with x0 iterated (117 iterations here) to drive an absolute residual
    # ||K x|| in N below tol, for an exact answer of u = 0.
    E, F, fixed, h = random_problem(seed=13)
    F[0] = 0.0
    x0 = 1e-3 * torch.randn(F.shape, dtype=torch.float64, generator=torch.Generator())
    r = solve(E, F, fixed, hex8_ke(NU), h, x0=x0, tol=1e-8)
    assert r.converged and r.stop_reason[0] == "converged"
    assert (r.u[0] == 0).all() and r.rel_res[0] == 0
    assert r.iters[0] == 0 and r.true_res_evals[0] == 0 and r.work[0] == 0
    assert (r.iters[1:] > 0).all()


def test_result_names_what_it_used():
    # H2 ruling: the baseline is chosen by benchmark per device and resolution, so every result
    # records the preconditioner, dtype and device it ran with, and its work counter.
    E, F, fixed, h = random_problem(seed=14)
    for dtype in (torch.float32, torch.float64):
        r = solve(E.to(dtype), F.to(dtype), fixed, hex8_ke(NU), h, tol=1e-6)
        assert r.precond == "jacobi" and r.preconditioner == "jacobi"
        assert r.dtype == dtype and r.device == F.device
        assert r.stop_reason == ("converged",) * 3
        # Jacobi costs no operator applies: one work unit (fine apply_K) per iteration.
        assert r.work.dtype == torch.float64 and torch.equal(r.work, r.iters.double())
        assert torch.equal(r.iters_jacobi, r.iters) and (r.iters_mg == 0).all()
        assert not r.fell_back.any() and r.fallback_reason is None


def test_stop_reasons_for_max_iter_and_stall():
    E, F, fixed, h = random_problem(seed=15)
    r = solve(E, F, fixed, hex8_ke(NU), h, tol=1e-8, max_iter=3)
    assert r.stop_reason == ("max_iter",) * 3
    shape = (24, 8, 8)
    fixed, F = cantilever(shape)
    E = torch.full(shape, E0, dtype=torch.float64)
    r = solve(E.float(), F.float(), fixed, hex8_ke(NU), 1.0, tol=1e-14, max_iter=8000)
    assert r.stop_reason == ("stall",)


def test_tip_deflection_error_falls_with_refinement():
    # Test gap 5: one mesh at 5 % cannot catch a wrong shear term or a locking trend; the same
    # beam on two meshes must get closer to Timoshenko theory as the mesh is refined.
    L, b, d, P = 48.0, 8.0, 8.0, 1.0
    inertia = b * d**3 / 12
    G = E0 / (2 * (1 + NU))
    kappa = 10 * (1 + NU) / (12 + 11 * NU)
    delta = P * L**3 / (3 * E0 * inertia) + P * L / (kappa * G * b * d)
    errors = []
    for cells_per_mm in (0.25, 0.5, 1.0):
        h = 1.0 / cells_per_mm
        shape = tuple(int(n * cells_per_mm) for n in (L, b, d))
        fixed, F = cantilever(shape, h, P)
        E = torch.full(shape, E0, dtype=torch.float64)
        r = solve(E, F, fixed, hex8_ke(NU), h, tol=1e-8, max_iter=5000, precond="mg")
        assert r.converged
        errors.append(abs(float(-r.u[0, 2, -1].mean()) - delta) / delta)
    assert errors[0] > errors[1] > errors[2]
    assert errors[2] <= 0.05
