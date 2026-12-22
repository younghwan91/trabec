"""Steady heat conduction through the shared FEM path: element, analytic bars, multigrid vs
Jacobi, the adjoint sensitivity against finite differences, and the residual check."""

from dataclasses import replace
from pathlib import Path

import pytest
import torch

from tests.fem.test_multigrid import energy_spectrum, hard_small_problem, irregular_problem
from trabec.examples import load_problem
from trabec.fem.element import hex8_conduction_ke, hex8_ke
from trabec.fem.multigrid import _cell_apply, _prolong, _restrict, build_mg
from trabec.fem.operator import apply_K
from trabec.fem.solve import solve
from trabec.physics import Conduction, Elasticity, physics_of
from trabec.problem.spec import Case, Material, ThermalMaterial, discrete_case
from trabec.topopt.density import physical_density, simp
from trabec.topopt.optimize import DesignRefused, FemEvaluator, evaluate_binary
from trabec.topopt.robust import (
    gram,
    objective_and_sensitivity,
    robust_objective,
    void_removed_gram,
)

ROOT = Path(__file__).resolve().parents[2]
K0 = 0.167  # W / (mm K)


def test_element_matrix_known_values():
    ke = hex8_conduction_ke()
    assert ke.shape == (8, 8) and torch.allclose(ke, ke.T, rtol=0, atol=1e-15)
    assert torch.allclose(ke.sum(dim=1), torch.zeros(8, dtype=torch.float64), atol=1e-15)
    # unit cube: 1/3 on the diagonal, 0 along an edge, -1/12 across a face or the body
    for a in range(8):
        for b in range(8):
            want = {0: 1 / 3, 1: 0.0, 2: -1 / 12, 3: -1 / 12}[bin(a ^ b).count("1")]
            assert float(ke[a, b]) == pytest.approx(want, abs=1e-15)
    assert bool((torch.linalg.eigvalsh(ke)[1:] > 1e-12).all())  # only the constant is null


def test_physics_follows_the_material_type():
    assert isinstance(physics_of(ThermalMaterial(K0)), Conduction)
    assert isinstance(physics_of(Material(1900.0, 0.35)), Elasticity)
    c = physics_of(ThermalMaterial(K0))
    assert c.dofs == 1 and c.c0 == K0 and c.cmin == pytest.approx(1e-3 * K0)
    rho = torch.tensor([0.0, 0.5, 1.0], dtype=torch.float64)
    assert torch.equal(c.coefficient(rho), simp(rho, K0, c.cmin, 3.0))
    with pytest.raises(TypeError):
        physics_of(object())


def end_flux(shape: tuple[int, int, int], h: float, Q: float) -> torch.Tensor:
    """(1, 1, N...) consistent nodal loads of a total heat Q as a uniform flux on the x = L face."""
    nx, ny, nz = shape
    F = torch.zeros(1, 1, nx + 1, ny + 1, nz + 1, dtype=torch.float64)
    per_corner = Q / (ny * nz) / 4  # q h^2 / 4 with q = Q / (ny nz h^2)
    for dy in (0, 1):
        for dz in (0, 1):
            F[0, 0, nx, dy : dy + ny, dz : dz + nz] += per_corner
    return F


@pytest.mark.parametrize("precond", ["jacobi", "mg"])
@pytest.mark.parametrize(
    ("shape", "h"), [((12, 1, 1), 1.0), ((10, 3, 4), 0.5), ((16, 4, 2), 2.5)], ids=["1d", "3d", "h"]
)
def test_bar_with_a_fixed_end_and_an_end_flux_is_linear(shape, h, precond):
    """T = 0 on the x = 0 face, heat Q in through the x = L face, insulated elsewhere: the exact
    T(x) = Q x / (k0 A) is linear, so trilinear elements reproduce it to solver precision."""
    nx, ny, nz = shape
    Q, A = 2.0, ny * nz * h * h
    F = end_flux(shape, h, Q)
    fixed = torch.zeros(nx + 1, ny + 1, nz + 1, dtype=torch.bool)
    fixed[0] = True
    k = torch.full(shape, K0, dtype=torch.float64)
    r = solve(k, F, fixed, hex8_conduction_ke(), h, tol=1e-13, max_iter=5000, precond=precond)
    assert r.converged
    x = torch.arange(nx + 1, dtype=torch.float64) * h
    exact = (Q * x / (K0 * A)).view(-1, 1, 1).expand(nx + 1, ny + 1, nz + 1)
    assert float((r.u[0, 0] - exact).abs().max() / exact.max()) < 1e-8
    # thermal compliance F^T T = Q times the end temperature
    assert float(gram(F, r.u)[0, 0]) == pytest.approx(Q * Q * nx * h / (K0 * A), rel=1e-8)


@pytest.fixture(scope="module")
def heat_sink():
    return load_problem(ROOT / "problems" / "heat_sink.yaml")


def grey_density(p, seed=0):
    g = torch.Generator().manual_seed(seed)
    x = torch.rand(p.domain.design.shape, generator=g, dtype=torch.float64)
    return physical_density(x, p.domain, 2.0 * p.domain.h_mm, 2.0)


def test_multigrid_and_jacobi_agree(heat_sink):
    p = heat_sink
    phys = physics_of(p.settings.material)
    k = phys.coefficient(grey_density(p))
    out = {}
    for pre in ("jacobi", "mg"):
        r = solve(k, p.basis.F, p.basis.fixed, phys.ke, p.domain.h_mm, tol=1e-10,
                  max_iter=20000, precond=pre, active=p.domain.active)  # fmt: skip
        assert r.converged and r.preconditioner == pre
        out[pre] = r
    diff = (out["mg"].u - out["jacobi"].u).abs().max() / out["jacobi"].u.abs().max()
    assert float(diff) < 1e-8
    assert int(out["mg"].iters.max()) < int(out["jacobi"].iters.max())


def tiny_problem():
    """5 x 4 x 3 cells, h 1.5, T = 0 on the x = 0 face, three heat inputs, two cases."""
    shape, h = (5, 4, 3), 1.5
    g = torch.Generator().manual_seed(3)
    F = torch.zeros(3, 1, 6, 5, 4, dtype=torch.float64)
    F[0, 0, 5, :, :] = 0.05
    F[1, 0, 3, 2, 3] = 1.0
    F[2, 0, 5, 4, 0] = 0.7
    fixed = torch.zeros(6, 5, 4, dtype=torch.bool)
    fixed[0] = True
    cov = torch.tensor([[0.2, 0.05, 0.0], [0.05, 0.3, 0.0], [0.0, 0.0, 0.0]], dtype=torch.float64)
    cases = [
        Case("gauss", torch.tensor([1.0, 0.5, 0.0], dtype=torch.float64), cov, 0.7),
        discrete_case(
            "spots",
            torch.tensor([0.25, 0.75], dtype=torch.float64),
            torch.tensor([[1.0, 2.0, 0.0], [1.0, 0.0, 2.0]], dtype=torch.float64),
            1.3,
        ),
    ]
    rho = 0.2 + 0.7 * torch.rand(shape, generator=g, dtype=torch.float64)
    return shape, h, F, fixed, cases, rho


def test_sensitivity_matches_finite_differences():
    shape, h, F, fixed, cases, rho = tiny_problem()
    phys = Conduction(ThermalMaterial(K0))
    k, scales = 1.5, [0.8, 2.0]

    def J_of(r):
        T = solve(phys.coefficient(r), F, fixed, phys.ke, h, tol=1e-13, max_iter=5000).u
        return T, robust_objective(gram(F, T), cases, k, scales)

    T, _ = J_of(rho)
    J, dJ = objective_and_sensitivity(
        gram(F, T), T, cases, k, phys.coefficient_derivative(rho), phys.ke, h, scales=scales
    )
    eps = 1e-5
    for cell in [(0, 0, 0), (2, 1, 1), (4, 3, 2), (3, 2, 2), (1, 3, 0)]:
        up, dn = rho.clone(), rho.clone()
        up[cell] += eps
        dn[cell] -= eps
        fd = (float(J_of(up)[1]) - float(J_of(dn)[1])) / (2 * eps)
        assert float(dJ[cell]) == pytest.approx(fd, rel=1e-6, abs=1e-9 * float(dJ.abs().max()))
    assert bool((dJ < 0).all())  # more conductor never heats the inputs up


def test_residual_checks_a_state_field(heat_sink):
    p = heat_sink
    phys, b, d = physics_of(p.settings.material), p.basis, p.domain
    rho = grey_density(p, seed=1)
    r = solve(phys.coefficient(rho), b.F, b.fixed, phys.ke, d.h_mm, tol=1e-9, max_iter=20000,
              precond="mg", active=d.active)  # fmt: skip
    rel = phys.relative_residual(rho, r.u, b.F, b.fixed, d.h_mm, d.active)
    assert torch.allclose(rel, r.rel_res, rtol=1e-6, atol=0.0)
    noisy = r.u * (1 + 0.01 * torch.randn(r.u.shape, generator=torch.Generator().manual_seed(0)))
    assert bool((phys.relative_residual(rho, noisy, b.F, b.fixed, d.h_mm, d.active) > 1e-4).all())
    hot_cold = r.u.clone()
    hot_cold[:, :, b.fixed] = 1.0  # breaks T = 0 on the cooled bars
    res = phys.residual(rho, hot_cold, b.F, b.fixed, d.h_mm, d.active)
    assert torch.equal(res[:, :, b.fixed], -hot_cold[:, :, b.fixed])


def test_residual_is_physics_agnostic():
    p = load_problem(ROOT / "problems" / "cantilever.yaml")
    phys, b, d = physics_of(p.settings.material), p.basis, p.domain
    rho = grey_density(p)
    r = solve(phys.coefficient(rho), b.F, b.fixed, phys.ke, d.h_mm, tol=1e-9, max_iter=20000,
              precond="mg", active=d.active)  # fmt: skip
    rel = phys.relative_residual(rho, r.u, b.F, b.fixed, d.h_mm, d.active)
    assert torch.allclose(rel, r.rel_res, rtol=1e-6, atol=0.0)


def test_solve_refuses_loads_of_the_other_physics():
    F = torch.zeros(1, 3, 3, 3, 3, dtype=torch.float64)
    with pytest.raises(ValueError, match=r"F must be \(R, 1"):
        solve(torch.ones(2, 2, 2), F, torch.zeros(3, 3, 3, dtype=torch.bool),
              hex8_conduction_ke(), 1.0)  # fmt: skip


def test_evaluator_gives_the_elastic_numbers_unchanged():
    """On an elastic problem the physics-generic evaluator runs the elastic FEM path bit for bit:
    SIMP on E, hex8_ke(nu), the same solve and the same robust objective."""
    p = load_problem(ROOT / "problems" / "cantilever.yaml")
    d, b, s, m = p.domain, p.basis, p.settings, p.settings.material
    rho = grey_density(p)
    ev = FemEvaluator(d, b, p.cases, s, scales=[1.0, 1.0])
    e = ev.evaluate(rho, 0)
    E = simp(rho, m.E0, m.Emin, m.penal)
    r = solve(E, b.F, b.fixed, hex8_ke(m.nu), d.h_mm, tol=1e-2, max_iter=20000, precond="mg",
              active=d.active)  # fmt: skip
    dE = m.penal * rho ** (m.penal - 1) * (m.E0 - m.Emin)
    J, dJ = objective_and_sensitivity(
        gram(b.F, r.u), r.u, p.cases, s.k, dE, hex8_ke(m.nu), d.h_mm, scales=[1.0, 1.0]
    )
    assert torch.equal(e.J, J) and torch.equal(e.dJ_drho, dJ)
    assert e.info["converged"] and e.info["physics"] == "elasticity"
    assert set(e.info["seconds"]) == {"solve", "sensitivity"}


# the scalar multigrid: 1-dof transfers and 8 x 8 Galerkin cell matrices


def test_scalar_galerkin_coarse_operators_equal_PtAP():
    E, _, fixed, active = irregular_problem(seed=4)
    ke = hex8_conduction_ke()
    M = build_mg(E, fixed, ke, 3.0, active, levels=3)
    g = torch.Generator().manual_seed(0)
    for fine, coarse in zip(M.levels[:-1], M.levels[1:], strict=True):
        assert coarse.Ke.shape[1:] == (8, 8) and fine.dofs == 1
        xc = torch.randn(2, 1, *coarse.nodes, generator=g, dtype=torch.float64) * coarse.free
        Px = _prolong(xc, fine.nodes) * fine.free
        if fine.Ke is None:
            APx = apply_K(Px, fine.E, fine.ke, fine.h, ~fine.free)
        else:
            APx = _cell_apply(fine.Ke, Px, fine.n) * fine.free
        PtAPx = _restrict(APx, coarse.nodes) * coarse.free
        Acx = _cell_apply(coarse.Ke, xc, coarse.n) * coarse.free
        assert (PtAPx - Acx).norm() <= 1e-12 * Acx.norm()


@pytest.mark.parametrize("dtype", [torch.float64, torch.float32])
def test_scalar_vcycle_is_symmetric_and_contracts(dtype):
    """B and A as dense matrices over the free dofs: B symmetric, eig(B A) in (0, 1]."""
    E, fixed, active = hard_small_problem()
    ke = hex8_conduction_ke()
    M = build_mg(E.to(dtype), fixed, ke, 3.0, active, levels=3)
    assert len(M.levels) == 3 and M.cost > 0
    free = M.levels[0].free
    idx = free.reshape(-1).nonzero().squeeze(1)
    cols = torch.zeros(idx.numel(), free.numel(), dtype=torch.float64)
    cols[torch.arange(idx.numel()), idx] = 1.0
    cols = cols.reshape(-1, 1, *free.shape)
    B = M(cols.to(dtype)).reshape(idx.numel(), -1)[:, idx].double()
    A = apply_K(cols, E, ke, 3.0, ~free).reshape(idx.numel(), -1)[:, idx]
    tol = 1e-12 if dtype == torch.float64 else 1e-5
    ev = energy_spectrum(B, A, tol)
    assert ev.max() <= 1 + 10 * tol and ev.min() > 1e-3


def test_scalar_one_level_is_the_exact_inverse():
    E, _, fixed, active = irregular_problem(seed=5, shape=(5, 3, 3))
    ke = hex8_conduction_ke()
    M = build_mg(E, fixed, ke, 3.0, active, levels=1)
    x = torch.randn(2, 1, 6, 4, 4, generator=torch.Generator().manual_seed(0), dtype=torch.float64)
    x = x * M.levels[0].free
    Ax = apply_K(x, E, ke, 3.0, ~M.levels[0].free)
    assert torch.allclose(M(Ax), x, rtol=0, atol=1e-8 * x.abs().max())


def test_void_removal_is_generic_over_the_physics():
    """Reported numbers for a conductor also solve the material alone (Ruling E): a conductive
    near-void (kmin_ratio 0.1) leaves the void-removed G and `evaluate_binary`'s J unchanged,
    while keeping it as kmin cells makes the same part look visibly cooler."""
    p = load_problem(ROOT / "problems" / "heat_sink.yaml")
    d, b, m = p.domain, p.basis, p.settings.material
    wall = torch.zeros(d.design.shape, dtype=torch.bool)
    wall[:, 8:12, :] = True  # y 16-24 mm, every x and z: joins the base plate to both cold bars
    material = (wall | d.solid) & ~d.void
    G = void_removed_gram(material, d, b, m)
    F = b.F.double()
    k = material.to(torch.float64) * m.k0  # float64 throughout (k0 0.167 is not float32-exact)
    U = solve(k, F, b.fixed, hex8_conduction_ke(), d.h_mm, tol=1e-10, max_iter=20000,
              active=material).u  # fmt: skip
    assert G.dtype == torch.float64
    assert torch.allclose(G, gram(F, U), rtol=1e-6, atol=1e-9 * float(G.max()))
    hot_void = replace(m, kmin_ratio=0.1)
    assert torch.equal(G, void_removed_gram(material, d, b, hot_void))
    k_void = torch.where(material, torch.tensor(m.k0, dtype=torch.float64),
                         torch.tensor(hot_void.kmin, dtype=torch.float64))  # fmt: skip
    U_void = solve(k_void, F, b.fixed, hex8_conduction_ke(), d.h_mm, tol=1e-10, max_iter=20000,
                   active=d.active).u  # fmt: skip
    assert (gram(F, U_void).diagonal() < 0.95 * G.diagonal()).all()

    design = (wall & d.design).double()
    ev = evaluate_binary(design, d, b, p.cases, p.settings)
    hot = replace(p.settings, material=hot_void)
    ev_hot = evaluate_binary(design, d, b, p.cases, hot, scales=ev["scales"])
    assert ev["void"] == "removed" and ev["floating_cells_removed"] == 0
    assert ev["overall"]["J"] == ev_hot["overall"]["J"]


def _wall(d, x_cells=None):
    """Design cells y 16-24 mm over every z (and the first `x_cells` x cells, default all)."""
    wall = torch.zeros(d.design.shape, dtype=torch.bool)
    wall[:x_cells, 8:12, :] = True
    return wall & d.design


def test_void_removed_floating_island_is_dropped_for_a_conductor():
    """An 8-cell island touching neither the wall nor a solid cell is removed as floating (it has
    a constant-temperature null mode without the void), and the reported J is bitwise that of
    the wall alone."""
    p = load_problem(ROOT / "problems" / "heat_sink.yaml")
    d, b = p.domain, p.basis
    wall = _wall(d)
    island = torch.zeros_like(wall)
    island[8:10, 2:4, 4:6] = True
    assert not (island & (wall | d.solid)).any()
    ev = evaluate_binary(wall.double(), d, b, p.cases, p.settings)
    ev_island = evaluate_binary((wall | island).double(), d, b, p.cases, p.settings)
    assert ev["floating_cells_removed"] == 0
    assert ev_island["floating_cells_removed"] == 8
    assert ev_island["floating_components_removed"] == 1
    assert ev_island["overall"]["J"] == ev["overall"]["J"]


def test_half_wall_reaching_one_cold_bar_is_refused():
    """Every support must lie in the loaded part (`evaluate_binary`): a wall from the base plate to
    the cold bar at x = 0 only leaves the other bar in its own component, so it is refused, though
    its void-removed solve is well posed (that bar has its own T = 0 nodes and no load)."""
    p = load_problem(ROOT / "problems" / "heat_sink.yaml")
    d = p.domain
    half = _wall(d, x_cells=10)  # x 0-20 mm: the base plate (x 12-28 mm) and the bar at x < 6 mm
    with pytest.raises(DesignRefused, match="different components"):
        evaluate_binary(half.double(), d, p.basis, p.cases, p.settings)


@pytest.mark.parametrize("physics", ["conduction", "elasticity"])
def test_void_removed_coefficient_is_exact_in_float64(physics):
    """G scales exactly as 1 / c0: a c0 that is not exact in float32 (k0 0.167, E0 1684.3) must not
    be rounded through the default dtype (which would bias G by ~1e-8, above the solve's tol)."""
    if physics == "conduction":
        p = load_problem(ROOT / "problems" / "heat_sink.yaml")
        material = _wall(p.domain) | p.domain.solid
        odd, unit = replace(p.settings.material, k0=0.167), replace(p.settings.material, k0=1.0)
        c0 = 0.167
    else:
        p = load_problem(ROOT / "problems" / "cantilever.yaml", h_mm=5.0)
        material = (p.domain.design | p.domain.solid) & ~p.domain.void
        odd, unit = replace(p.settings.material, E0=1684.3), replace(p.settings.material, E0=1.0)
        c0 = 1684.3
    assert float(torch.tensor(c0)) != c0  # not exact in float32
    d, b = p.domain, p.basis
    G_odd = void_removed_gram(material, d, b, odd, tol=1e-12)
    G_unit = void_removed_gram(material, d, b, unit, tol=1e-12)
    assert torch.allclose(G_odd * c0, G_unit, rtol=1e-12, atol=1e-12 * float(G_unit.abs().max()))


def test_fem_evaluator_runs_a_conductor_and_warm_starts_from_its_peer():
    """One `FemEvaluator` for every physics: on the heat sink it solves temperatures (1 dof), and
    a second evaluator for the same conditions takes the first's state as its guess and its
    scales (as `OptSession` does when it swaps evaluators)."""
    p = load_problem(ROOT / "problems" / "heat_sink.yaml")
    d, b, s = p.domain, p.basis, p.settings
    rho = grey_density(p)
    first = FemEvaluator(d, b, p.cases, s)
    e = first.evaluate(rho, 0)
    assert e.info["physics"] == "conduction" and e.info["converged"]
    assert first.u.shape == (len(b.names), 1, *(n + 1 for n in d.design.shape))
    assert e.dJ_drho.shape == d.design.shape and float(e.J) > 0
    second = FemEvaluator(d, b, p.cases, s)
    second.warm_start_from(first)
    assert second.u is first.u and second._scales is first._scales
    e2 = second.evaluate(rho, 0)
    assert e2.info["warm_start"] and e2.info["iters_max"] <= e.info["iters_max"]
    assert float(e2.J) == pytest.approx(float(e.J), rel=1e-2)
