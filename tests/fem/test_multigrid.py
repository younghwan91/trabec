import pytest
import torch
import torch.nn.functional as Fn

import trabec.fem.multigrid as multigrid_module
import trabec.fem.solve as solve_module
from tests.fem.test_solve import ZeroPreconditioner, cantilever, soft_zone_beam
from trabec.examples.drone_frame.geometry import FrameParams, build_frame
from trabec.examples.drone_frame.loads import load_basis
from trabec.fem.element import hex8_ke
from trabec.fem.multigrid import _cell_apply, _prolong, _restrict, build_mg, jacobi_fallback
from trabec.fem.operator import apply_K, solver_fixed_nodes, touched_nodes
from trabec.fem.solve import SolveResult

NU = 0.35
E0 = 1900.0
EMIN = 1e-4 * E0  # constraints: SIMP Emin = 1e-4 E0


def simp_frame(h, seed=0, names=("thrust_0", "foot_1", "yaw", "crash_2_x")):
    """Frame domain with a blurred random 0/1 density, SIMP moduli (p = 3) and 4 load cases."""
    frame = build_frame(FrameParams(), h)
    d, basis = frame.domain, load_basis(frame)
    g = torch.Generator().manual_seed(seed)
    rho = (torch.rand(d.active.shape, generator=g, dtype=torch.float64) < 0.5).double()
    rho = Fn.avg_pool3d(rho[None, None], 3, stride=1, padding=1, count_include_pad=False)[0, 0]
    rho = torch.where(d.solid, 1.0, rho)
    E = torch.where(d.active, EMIN + rho**3 * (E0 - EMIN), 0.0)  # void carries nothing (solve)
    F = basis.F[[basis.names.index(n) for n in names]]
    return E, F, basis.fixed, d.active


def irregular_problem(seed=0, shape=(13, 9, 7)):
    """Odd sizes, an inactive corner, scattered supports and moduli spanning 1e-4."""
    g = torch.Generator().manual_seed(seed)
    active = torch.ones(shape, dtype=torch.bool)
    active[(2 * shape[0]) // 3 :, shape[1] // 2 :] = False
    rho = torch.rand(shape, generator=g, dtype=torch.float64)
    E = torch.where(active, EMIN + (rho > 0.4).double() * (E0 - EMIN), 0.0)
    fixed = torch.zeros(*(s + 1 for s in shape), dtype=torch.bool)
    fixed[0, :, :4] = True
    fixed[5, 2, 3] = True
    F = torch.randn(3, 3, *(s + 1 for s in shape), generator=g, dtype=torch.float64)
    F[..., ~touched_nodes(active)] = 0.0  # a load there would be lost: solve refuses it (H3)
    return E, F, fixed, active


def free_random(M, R, dtype, seed):
    g = torch.Generator().manual_seed(seed)
    free = M.levels[0].free
    x = torch.randn(R, 3, *free.shape, generator=g, dtype=torch.float64)
    return (x * free).to(dtype)


def test_mg_beats_jacobi_on_uniform_block():
    shape = (32, 32, 16)
    fixed, F = cantilever(shape)
    E = torch.full(shape, E0, dtype=torch.float64)
    ke = hex8_ke(NU)
    mg = solve_module.solve(E, F, fixed, ke, 1.0, tol=1e-5, max_iter=2000, precond="mg")
    jac = solve_module.solve(E, F, fixed, ke, 1.0, tol=1e-5, max_iter=2000, precond="jacobi")
    assert mg.converged and jac.converged and mg.preconditioner == "mg"
    assert mg.iters.max() <= 30
    assert mg.iters.max() < jac.iters.max() / 5


@pytest.mark.slow
def test_mg_on_the_frame_with_high_contrast():
    E, F, fixed, active = simp_frame(3.0)
    ke = hex8_ke(NU)
    for dtype in (torch.float64, torch.float32):
        r = solve_module.solve(
            E.to(dtype), F.to(dtype), fixed, ke, 3.0, tol=1e-5, precond="mg", active=active
        )
        assert r.converged and r.preconditioner == "mg"  # no Jacobi fallback hiding a failure
        assert r.iters.max() <= 60


def test_mg_solution_equals_jacobi_solution():
    E, F, fixed, active = irregular_problem()
    ke = hex8_ke(NU)
    kw = dict(tol=1e-8, max_iter=20000, active=active)
    mg = solve_module.solve(E, F, fixed, ke, 3.0, precond="mg", **kw)
    jac = solve_module.solve(E, F, fixed, ke, 3.0, precond="jacobi", **kw)
    assert mg.converged and jac.converged and mg.preconditioner == "mg"
    rel = (mg.u - jac.u).flatten(1).norm(dim=1) / jac.u.flatten(1).norm(dim=1)
    assert (rel <= 1e-5).all()


def test_fallback_is_reported(monkeypatch):
    E, F, fixed, active = irregular_problem(seed=1)
    ke = hex8_ke(NU)
    monkeypatch.setattr(solve_module, "build_mg", lambda *a, **k: ZeroPreconditioner())
    r = solve_module.solve(
        E, F, fixed, ke, 3.0, tol=1e-8, max_iter=800, precond="mg", active=active
    )
    assert r.preconditioner == "jacobi-fallback"
    assert r.converged and (r.rel_res <= 1e-8).all()
    ref = solve_module.solve(E, F, fixed, ke, 3.0, tol=1e-8, max_iter=800, active=active)
    assert (r.iters > ref.iters).all()  # the wasted multigrid quarter is counted, not hidden
    assert (r.true_res_evals >= ref.true_res_evals).all()
    assert torch.allclose(r.u, ref.u, rtol=0, atol=1e-6 * ref.u.abs().max())


def test_fallback_redoes_only_the_unconverged_right_hand_sides(monkeypatch):
    E, F, fixed, active = irregular_problem(seed=2)
    F[1] = 0.0  # converges at once, so only cases 0 and 2 need Jacobi
    ke = hex8_ke(NU)
    monkeypatch.setattr(solve_module, "build_mg", lambda *a, **k: ZeroPreconditioner())
    r = solve_module.solve(
        E, F, fixed, ke, 3.0, tol=1e-8, max_iter=800, precond="mg", active=active
    )
    assert r.preconditioner == "jacobi-fallback" and r.converged
    assert r.iters[1] == 0 and (r.u[1] == 0).all()


def test_hierarchy_is_built_once_per_batched_solve(monkeypatch):
    E, F, fixed, active = irregular_problem(seed=8)
    calls = []

    def counting(*a, **k):
        calls.append(1)
        return build_mg(*a, **k)

    monkeypatch.setattr(solve_module, "build_mg", counting)
    r = solve_module.solve(E, F, fixed, hex8_ke(NU), 3.0, precond="mg", active=active)
    assert r.converged and r.preconditioner == "mg" and F.shape[0] == 3
    assert len(calls) == 1


def fake_result(u, iters, rel, converged, used, evals, work, reasons):
    iters = torch.tensor(iters)
    mg = used == "mg"
    return SolveResult(
        u=u,
        iters=iters,
        rel_res=torch.tensor(rel, dtype=torch.float64),
        converged=converged,
        preconditioner=used,
        true_res_evals=torch.tensor(evals),
        work=torch.tensor(work, dtype=torch.float64),
        iters_mg=iters if mg else torch.zeros_like(iters),
        iters_jacobi=torch.zeros_like(iters) if mg else iters,
        fell_back=torch.zeros(iters.shape, dtype=torch.bool),
        stagnant_restarts=torch.zeros_like(iters),
        stop_reason=reasons,
        precond=used,
        dtype=torch.float64,
        device=torch.device("cpu"),
    )


def test_fallback_sums_both_attempts_and_passes_x0_through():
    # Contract check against a stand-in solve: the multigrid attempt gets the caller's x0 and a
    # quarter of max_iter; the Jacobi attempt gets only the unconverged right-hand sides, what
    # multigrid left of max_iter (task 14 / M3: it used to get all of it, up to 1.25 x max_iter in
    # total) and the multigrid result as x0; iters, true_res_evals and work are summed, and the
    # two attempts' iterations are also reported apart.
    calls = []
    shape = (2, 3, 4, 2, 2)

    def fake(E, F, fixed, ke, h, *, x0=None, tol=1e-5, max_iter=2000, precond="jacobi"):
        calls.append(dict(F=F, x0=x0, max_iter=max_iter, precond=precond))
        R = F.shape[0]
        if precond == "mg":
            u = torch.full(shape, 7.0, dtype=torch.float64)
            reasons = ("converged", "stall")
            return fake_result(u, [5, 9], [1e-6, 1e-2], False, "mg", [2, 3], [30.0, 50.0], reasons)
        u = torch.full((R, *shape[1:]), 1.0, dtype=torch.float64)
        return fake_result(u, [40], [1e-6], True, "jacobi", [4], [40.0], ("converged",))

    wrapped = jacobi_fallback(fake)
    F = torch.ones(shape, dtype=torch.float64)
    x0 = torch.full(shape, 3.0, dtype=torch.float64)
    r = wrapped(None, F, None, None, 1.0, x0=x0, tol=1e-5, max_iter=400, precond="mg")
    assert [c["precond"] for c in calls] == ["mg", "jacobi"]
    assert calls[0]["max_iter"] == 100 and calls[0]["x0"] is x0
    assert calls[1]["max_iter"] == 391 and calls[1]["F"].shape[0] == 1
    assert (calls[1]["x0"] == 7.0).all()  # the multigrid result, not a cold start
    assert r.preconditioner == "jacobi-fallback" and r.converged and r.precond == "mg"
    assert r.iters.tolist() == [5, 49] and r.true_res_evals.tolist() == [2, 7]
    assert r.iters_mg.tolist() == [5, 9] and r.iters_jacobi.tolist() == [0, 40]
    assert r.work.tolist() == [30.0, 90.0] and r.fell_back.tolist() == [False, True]
    assert r.stop_reason == ("converged", "converged")
    assert "1 of 2" in r.fallback_reason and "stall" in r.fallback_reason
    assert (r.u[0] == 7.0).all() and (r.u[1] == 1.0).all()
    assert r.rel_res.tolist() == [1e-6, 1e-6]


def test_fallback_with_x0_costs_the_multigrid_attempt_plus_a_warm_jacobi(monkeypatch):
    E, F, fixed, active = irregular_problem(seed=7)
    ke = hex8_ke(NU)
    kw = dict(tol=1e-8, active=active)
    ref = solve_module.solve(E, F, fixed, ke, 3.0, max_iter=800, **kw)
    x0 = 0.9 * ref.u
    monkeypatch.setattr(solve_module, "build_mg", lambda *a, **k: ZeroPreconditioner())
    r = solve_module.solve(E, F, fixed, ke, 3.0, max_iter=800, precond="mg", x0=x0, **kw)
    first = solve_module.solve.__wrapped__(
        E, F, fixed, ke, 3.0, max_iter=200, precond="mg", x0=x0, **kw
    )
    warm = solve_module.solve(E, F, fixed, ke, 3.0, max_iter=800, x0=first.u, **kw)
    assert r.preconditioner == "jacobi-fallback" and r.converged
    assert torch.equal(r.iters, first.iters + warm.iters)
    assert torch.equal(r.true_res_evals, first.true_res_evals + warm.true_res_evals)


@pytest.mark.parametrize(
    "contrast,dtype",
    [(1e-3, torch.float64), (1e-5, torch.float64), (1e-3, torch.float32)],
)
def test_mg_converges_on_the_soft_zone_beam(contrast, dtype):
    # float32 at 1e-5 is left out: there float32 solves stall unconverged whatever the
    # preconditioner (Jacobi at rel_res 1.0 after 20000 iterations, multigrid then its Jacobi
    # fallback at 1.4e-2 after 2500); see the task 5 report.
    E, F, fixed = soft_zone_beam()
    E = torch.where(E < E0, contrast * E0, E0).to(torch.float64)
    r = solve_module.solve(E.to(dtype), F.to(dtype), fixed, hex8_ke(NU), 1.0, precond="mg")
    assert r.converged and r.preconditioner == "mg"
    assert r.iters.max() <= 30


@pytest.mark.parametrize("dtype,tol", [(torch.float64, 1e-12), (torch.float32, 1e-5)])
@pytest.mark.parametrize("problem", ["irregular", "frame_h6"])
def test_vcycle_is_symmetric_positive_definite(problem, dtype, tol):
    ke = hex8_ke(NU)
    if problem == "irregular":
        E, _, fixed, active = irregular_problem(seed=3)
        h = 3.0
    else:
        E, _, fixed, active = simp_frame(6.0, seed=3)
        h = 6.0
    M = build_mg(E.to(dtype), fixed, ke, h, active)
    assert len(M.levels) >= 2
    x, y = free_random(M, 6, dtype, 0), free_random(M, 6, dtype, 1)
    Mx, My = M(x), M(y)
    assert Mx.dtype == dtype
    xMy = (x * My).flatten(1).sum(1, dtype=torch.float64)
    yMx = (y * Mx).flatten(1).sum(1, dtype=torch.float64)
    xMx = (x * Mx).flatten(1).sum(1, dtype=torch.float64)
    scale = (x.double().flatten(1).norm(dim=1) * Mx.double().flatten(1).norm(dim=1)).max()
    assert ((xMy - yMx).abs() <= tol * scale).all()
    assert (xMx > 0).all()


def hard_small_problem():
    """11x9x5 (~2000 dofs): an interior inactive pocket, a near-void slab at 1e-6 E0 across the
    whole section, 0/1 moduli at contrast 1e-4 elsewhere, a clamped face and scattered supports."""
    shape = (11, 9, 5)
    g = torch.Generator().manual_seed(11)
    active = torch.ones(shape, dtype=torch.bool)
    active[4:8, 3:7, 1:4] = False  # pocket fully enclosed by material
    E = EMIN + (torch.rand(shape, generator=g, dtype=torch.float64) > 0.4).double() * (E0 - EMIN)
    E[8] = 1e-6 * E0  # near-void slab: the tip hangs on it
    E[~active] = 0.0  # inactive cells carry nothing (solve refuses E > 0 there)
    fixed = torch.zeros(*(s + 1 for s in shape), dtype=torch.bool)
    fixed[0] = True
    fixed |= torch.rand(fixed.shape, generator=g) < 0.02
    return E, fixed, active


def dense_B_and_A(M, E, ke, h, dtype, chunk=512):
    """The preconditioner and operator as dense matrices over the free dofs of the finest grid."""
    free = M.levels[0].free
    idx = free.expand(3, *free.shape).reshape(-1).nonzero().squeeze(1)
    B, A = [], []
    for start in range(0, idx.numel(), chunk):
        sel = idx[start : start + chunk]
        cols = torch.zeros(sel.numel(), 3 * free.numel(), dtype=torch.float64)
        cols[torch.arange(sel.numel()), sel] = 1.0
        cols = cols.reshape(-1, 3, *free.shape)
        B.append(M(cols.to(dtype)).reshape(sel.numel(), -1)[:, idx].double())
        A.append(apply_K(cols, E, ke, h, ~free).reshape(sel.numel(), -1)[:, idx])
    return torch.cat(B), torch.cat(A)


def energy_spectrum(B, A, tol):
    """eig(B A) via L^T B L (A = L L^T), after checking B is symmetric to `tol`."""
    assert (B - B.T).abs().max() <= tol * B.abs().max()
    L = torch.linalg.cholesky(A)
    return torch.linalg.eigvalsh(L.T @ ((B + B.T) / 2) @ L)


@pytest.mark.parametrize("dtype", [torch.float64, torch.float32])
def test_vcycle_matrix_is_symmetric_and_contracts(dtype):
    # Random vectors cannot find a bad eigenvalue, so B and A are formed column by column. A
    # symmetric V-cycle with a convergent smoother and an exact coarse solve has eig(B A) in
    # (0, 1]: positive means B is definite, the smallest is 1 - (energy-norm contraction).
    E, fixed, active = hard_small_problem()
    ke = hex8_ke(NU)
    M = build_mg(E.to(dtype), fixed, ke, 3.0, active, levels=3)
    assert len(M.levels) == 3 and not bool(M.levels[0].free[5, 4, 2])  # the pocket is fixed
    tol = 1e-12 if dtype == torch.float64 else 1e-5
    ev = energy_spectrum(*dense_B_and_A(M, E, ke, 3.0, dtype), tol)
    assert ev.max() <= 1 + 10 * tol
    # Measured 0.0029 (energy-norm contraction 0.997 per V-cycle): the 1e-6 slab is the weak
    # spot of geometric coarsening, and PCG, not the V-cycle alone, has to absorb it.
    assert ev.min() > 1e-3


@pytest.mark.parametrize("dtype", [torch.float64, torch.float32])
def test_singular_coarse_grid_keeps_the_vcycle_definite(dtype, monkeypatch):
    # Fixing every node that coincides with a coarse node makes the masked interpolation columns
    # dependent (a checkerboard of coarse values interpolates to zero on all free fine nodes), so
    # A_c = P^T A P is singular and the coarsest solve takes the pseudo-inverse path.
    shape = (6, 4, 4)
    E = torch.full(shape, E0, dtype=torch.float64)
    fixed = torch.zeros(*(s + 1 for s in shape), dtype=torch.bool)
    fixed[::2, ::2, ::2] = True
    ke = hex8_ke(NU)
    M = build_mg(E.to(dtype), fixed, ke, 1.0, None, levels=2)
    assert M.coarse.pinv is not None
    # A float32-rounded ke leaves A_c barely positive (Cholesky passes, pivot ratio^2 2e-16);
    # the pivot test must still send it to the pseudo-inverse.
    assert build_mg(E.float(), fixed, ke.float(), 1.0, None, levels=2).coarse.pinv is not None
    tol = 1e-12 if dtype == torch.float64 else 1e-5
    ev = energy_spectrum(*dense_B_and_A(M, E, ke, 1.0, dtype), tol)
    assert ev.max() <= 1 + 10 * tol and ev.min() > 0.05

    g = torch.Generator().manual_seed(0)
    F = torch.randn(2, 3, *fixed.shape, generator=g, dtype=torch.float64).to(dtype)
    monkeypatch.setattr(solve_module, "build_mg", lambda *a, **k: build_mg(*a, levels=2))
    r = solve_module.solve(E.to(dtype), F, fixed, ke, 1.0, tol=1e-6, precond="mg")
    assert r.converged and r.preconditioner == "mg" and r.iters.max() <= 40


def test_multigrid_and_solve_fix_the_same_nodes(monkeypatch):
    E, F, fixed, active = irregular_problem(seed=9)
    E[:, :, -2:] = 0.0  # nodes on the top face touch only E = 0 cells
    F[..., -2:] = 0.0  # loads on stiffless nodes are refused
    seen = {}

    def capture(E_w, fixed_s, ke, h, active_s):
        seen["solve"] = fixed_s.clone()
        return build_mg(E_w, fixed_s, ke, h, active_s)

    monkeypatch.setattr(solve_module, "build_mg", capture)
    r = solve_module.solve(E, F, fixed, hex8_ke(NU), 3.0, precond="mg", active=active)
    assert r.converged
    own = build_mg(E, fixed, hex8_ke(NU), 3.0, active)  # from the caller's mask alone
    assert torch.equal(~own.levels[0].free, seen["solve"])
    assert bool(seen["solve"][..., -1].all()) and not bool(seen["solve"].all())
    assert bool((~active).any()) and bool(seen["solve"][-1, -1, 2])  # an inactive-only node


def test_galerkin_coarse_operators_equal_PtAP():
    E, _, fixed, active = irregular_problem(seed=4)
    ke = hex8_ke(NU)
    M = build_mg(E, fixed, ke, 3.0, active, levels=3)
    g = torch.Generator().manual_seed(0)
    for fine, coarse in zip(M.levels[:-1], M.levels[1:], strict=True):
        xc = torch.randn(2, 3, *coarse.nodes, generator=g, dtype=torch.float64) * coarse.free
        Px = _prolong(xc, fine.nodes) * fine.free
        if fine.Ke is None:
            APx = apply_K(Px, fine.E, fine.ke, fine.h, ~fine.free)
        else:
            APx = _cell_apply(fine.Ke, Px, fine.n) * fine.free
        PtAPx = _restrict(APx, coarse.nodes) * coarse.free
        Acx = _cell_apply(coarse.Ke, xc, coarse.n) * coarse.free
        assert (PtAPx - Acx).norm() <= 1e-12 * Acx.norm()


def test_restrict_is_the_transpose_of_prolong():
    g = torch.Generator().manual_seed(0)
    fine, coarse = (14, 9, 8), (8, 6, 5)  # odd and even fine sizes
    xc = torch.randn(1, 3, *coarse, generator=g, dtype=torch.float64)
    yf = torch.randn(1, 3, *fine, generator=g, dtype=torch.float64)
    a = (_prolong(xc, fine) * yf).sum()
    b = (xc * _restrict(yf, coarse)).sum()
    assert abs(a - b) <= 1e-12 * abs(a)


def test_one_level_is_the_exact_inverse():
    E, _, fixed, active = irregular_problem(seed=5, shape=(5, 3, 3))
    ke = hex8_ke(NU)
    M = build_mg(E, fixed, ke, 3.0, active, levels=1)
    x = free_random(M, 2, torch.float64, 0)
    Ax = apply_K(x, E, ke, 3.0, ~M.levels[0].free)
    assert torch.allclose(M(Ax), x, rtol=0, atol=1e-8 * x.abs().max())


def test_too_large_a_coarsest_grid_is_refused():
    shape = (24, 16, 16)
    fixed, _ = cantilever(shape)
    E = torch.full(shape, E0, dtype=torch.float64)
    with pytest.raises(ValueError, match="MAX_DENSE_DOFS"):
        build_mg(E, fixed, hex8_ke(NU), 1.0, None, levels=1)


# --- review-main-fem findings (task 14) --------------------------------------------------------


def test_mg_with_no_free_dof_returns_the_trivial_solution():
    # M1: `pivots.min()` on an empty coarsest grid raised RuntimeError where Jacobi returned.
    shape = (4, 3, 3)
    E = torch.full(shape, E0, dtype=torch.float64)
    every = torch.ones(*(s + 1 for s in shape), dtype=torch.bool)
    none_active = torch.zeros(shape, dtype=torch.bool)
    ke = hex8_ke(NU)
    for fixed, active in ((every, None), (~every, none_active)):
        M = build_mg(E if active is None else torch.zeros_like(E), fixed, ke, 1.0, active)
        r = torch.randn(2, 3, *every.shape, dtype=torch.float64)
        assert torch.equal(M(r), r)  # identity on fixed dofs, and every dof is fixed
    F = torch.randn(2, 3, *every.shape, dtype=torch.float64)  # loads on supports are legal
    for precond in ("jacobi", "mg"):
        r = solve_module.solve(E, F, every, ke, 1.0, precond=precond)
        assert r.converged and r.preconditioner == precond
        assert (r.u == 0).all() and (r.iters == 0).all()


def test_build_failure_falls_back_with_the_reason(monkeypatch):
    # M1: an exception while building the hierarchy (OOM, eigh failure) used to propagate,
    # although the comment said the fallback handled multigrid failures.
    E, F, fixed, active = irregular_problem(seed=12)

    def broken(*a, **k):
        raise RuntimeError("CUDA out of memory (simulated)")

    monkeypatch.setattr(solve_module, "build_mg", broken)
    kw = dict(tol=1e-8, max_iter=800, active=active)
    r = solve_module.solve(E, F, fixed, hex8_ke(NU), 3.0, precond="mg", **kw)
    ref = solve_module.solve(E, F, fixed, hex8_ke(NU), 3.0, **kw)
    assert r.converged and r.preconditioner == "jacobi-fallback" and r.precond == "mg"
    assert "build failed" in r.fallback_reason and "out of memory" in r.fallback_reason
    assert r.fell_back.all() and (r.iters_mg == 0).all()
    assert torch.equal(r.iters, ref.iters) and torch.equal(r.u, ref.u)  # all of max_iter


def test_mg_using_all_of_max_iter_says_why_there_is_no_fallback():
    # Review minor 7: with mg_max_iter = max_iter nothing is left for Jacobi; the unconverged
    # result carried no reason.
    E, F, fixed = soft_zone_beam()
    kw = dict(tol=1e-5, max_iter=5, mg_max_iter=5, precond="mg")
    r = solve_module.solve(E, F, fixed, hex8_ke(NU), 1.0, **kw)
    assert not r.converged and r.preconditioner == "mg" and not r.fell_back.any()
    assert "no iterations left for Jacobi" in r.fallback_reason


def test_mg_budget_is_explicit(monkeypatch):
    # M3: max_iter silently meant "a quarter for multigrid": max_iter=40 gave the soft-zone beam
    # 10 multigrid iterations where it needs 12, and the result was labelled a fallback.
    E, F, fixed = soft_zone_beam()
    ke = hex8_ke(NU)
    r = solve_module.solve(E, F, fixed, ke, 1.0, tol=1e-5, max_iter=40, precond="mg")
    assert r.preconditioner == "jacobi-fallback" and r.fell_back.all()
    assert "after 10 multigrid iteration" in r.fallback_reason
    r = solve_module.solve(
        E, F, fixed, ke, 1.0, tol=1e-5, max_iter=40, mg_max_iter=40, precond="mg"
    )
    assert r.converged and r.preconditioner == "mg" and r.iters.max() <= 30
    for bad in (0, 41):
        with pytest.raises(ValueError, match="mg_max_iter"):
            solve_module.solve(E, F, fixed, ke, 1.0, max_iter=40, mg_max_iter=bad, precond="mg")


def test_iters_never_exceed_max_iter_after_a_fallback(monkeypatch):
    # M3: the Jacobi attempt got the full max_iter on top of the multigrid quarter (up to
    # 1.25 x max_iter), so a caller could not tell "hit the cap" from iters.
    E, F, fixed, active = irregular_problem(seed=13)
    ke = hex8_ke(NU)
    ref = solve_module.solve(E, F, fixed, ke, 3.0, tol=1e-8, max_iter=5000, active=active)
    cap = int(ref.iters.max())  # Jacobi alone needs all of it
    monkeypatch.setattr(solve_module, "build_mg", lambda *a, **k: ZeroPreconditioner())
    r = solve_module.solve(
        E, F, fixed, ke, 3.0, tol=1e-8, max_iter=cap, precond="mg", active=active
    )
    assert (r.iters <= cap).all()
    assert torch.equal(r.iters, r.iters_mg + r.iters_jacobi)


def test_fallback_reports_both_attempts_separately(monkeypatch):
    # M4: iters summed multigrid and Jacobi iterations (different costs) with no way to split
    # them, and the whole batch was labelled a fallback even when one row fell back.
    E, F, fixed, active = irregular_problem(seed=14)
    F[1] = 0.0
    ke = hex8_ke(NU)
    monkeypatch.setattr(solve_module, "build_mg", lambda *a, **k: ZeroPreconditioner())
    r = solve_module.solve(
        E, F, fixed, ke, 3.0, tol=1e-8, max_iter=800, precond="mg", active=active
    )
    assert r.converged and r.preconditioner == "jacobi-fallback"
    assert r.fell_back.tolist() == [True, False, True]
    assert r.iters_mg.tolist() == [1, 0, 1]  # the zero preconditioner breaks down at once
    assert torch.equal(r.iters, r.iters_mg + r.iters_jacobi)
    assert "2 of 3" in r.fallback_reason and "breakdown" in r.fallback_reason
    # A zero preconditioner costs no operator applies, so work is one unit per iteration.
    assert torch.equal(r.work, r.iters.double())


def test_work_counts_the_vcycle_in_fine_applies(monkeypatch):
    # M4: one fine apply_K is one unit; an operator apply on a grid of C cells is C / C_0 units
    # and the dense coarsest solve 2 n^2 / (1152 C_0). The applies are counted on a real V-cycle
    # (review minor 4: re-deriving the formula from the code checked nothing).
    E, F, fixed, active = irregular_problem(seed=15)
    ke = hex8_ke(NU)
    M = build_mg(E, fixed, ke, 3.0, active, levels=3)  # an intermediate grid is counted too
    cells0 = M.levels[0].n[0] * M.levels[0].n[1] * M.levels[0].n[2]
    units = []
    real_apply, real_dense = multigrid_module._level_apply, type(M.coarse).__call__

    def counting_apply(level, u, d):
        units.append(level.n[0] * level.n[1] * level.n[2] / cells0)
        return real_apply(level, u, d)

    def counting_dense(self, r):
        units.append(2 * self.idx.numel() ** 2 / (1152 * cells0))
        return real_dense(self, r)

    monkeypatch.setattr(multigrid_module, "_level_apply", counting_apply)
    monkeypatch.setattr(type(M.coarse), "__call__", counting_dense)
    M(free_random(M, 1, torch.float64, 0))
    monkeypatch.undo()
    assert len(M.levels) == 3 and len(units) == 4 * (len(M.levels) - 1) + 1
    assert M.cost == pytest.approx(sum(units), rel=1e-12)
    monkeypatch.setattr(solve_module, "build_mg", lambda *a, **k: build_mg(*a, levels=3))
    r = solve_module.solve(E, F, fixed, ke, 3.0, tol=1e-8, precond="mg", active=active)
    assert r.converged and r.preconditioner == "mg"
    # one preconditioner application per iteration plus the initial one
    expect_work = r.iters.double() + (r.iters + 1).double() * M.cost
    assert torch.allclose(r.work, expect_work, rtol=1e-12, atol=0)
    assert torch.equal(r.iters_mg, r.iters) and (r.iters_jacobi == 0).all()


@pytest.mark.parametrize("precond", ["jacobi", "mg"])
def test_superposition_and_reciprocity(precond):
    # Test gap 4: linearity across the batch, and Maxwell-Betti f_a . u_b = f_b . u_a.
    E, F, fixed, active = irregular_problem(seed=16)
    F = torch.cat([F[:2], (F[0] + 2 * F[1])[None]])
    r = solve_module.solve(
        E, F, fixed, hex8_ke(NU), 3.0, tol=1e-10, max_iter=20000, precond=precond, active=active
    )
    assert r.converged and r.preconditioner == precond
    sup = (r.u[2] - r.u[0] - 2 * r.u[1]).norm() / r.u[2].norm()
    assert sup <= 1e-8
    b = torch.where(solver_fixed_nodes(E, hex8_ke(NU), 3.0, fixed, active)[0], 0.0, F)
    rec = abs((b[0] * r.u[1]).sum() - (b[1] * r.u[0]).sum()) / abs((b[0] * r.u[0]).sum())
    assert rec <= 1e-8


@pytest.mark.parametrize("dtype", [torch.float64, torch.float32])
def test_mg_on_the_coarse_frame(dtype):
    # Test gap 3: the frame-level multigrid test is `slow`, so CI never ran multigrid on the
    # frame. h = 6 (33 x 33 x 7) runs in about a second.
    E, F, fixed, active = simp_frame(6.0)
    ke = hex8_ke(NU)
    kw = dict(tol=1e-5, max_iter=5000, active=active)
    r = solve_module.solve(E.to(dtype), F.to(dtype), fixed, ke, 6.0, precond="mg", **kw)
    assert r.converged and r.preconditioner == "mg"
    jac = solve_module.solve(E.to(dtype), F.to(dtype), fixed, ke, 6.0, **kw)
    assert jac.converged and r.iters.max() < jac.iters.min()
    c_mg, c_jac = (F * r.u).flatten(1).sum(1), (F * jac.u).flatten(1).sum(1)
    assert torch.allclose(c_mg, c_jac, rtol=1e-4, atol=0)
