"""Surface convection (Robin BC) for steady heat conduction: quad4 mass matrix, operator
assembly, exact energy conservation, multigrid Galerkin exactness, Jacobi vs MG agreement,
residual check, and adjoint sensitivity against central finite differences."""

import pytest
import torch

from trabec.fem.element import hex8_conduction_ke
from trabec.fem.multigrid import _cell_apply, _prolong, _restrict, build_mg
from trabec.fem.operator import apply_K
from trabec.fem.solve import solve
from trabec.physics.conduction import Conduction
from trabec.physics.convection import (
    apply_convection,
    convection_cell_matrices,
    diag_convection,
    face_convection,
    quad4_mass,
)
from trabec.problem.domain import Domain
from trabec.problem.loads import LoadBasis
from trabec.problem.spec import Case, ThermalMaterial, discrete_case
from trabec.topopt.robust import (
    gram,
    objective_and_sensitivity,
    robust_objective,
    void_removed_gram,
)

K0 = 0.167  # W / (mm K)
H_CONV = 5e-4  # W / (mm^2 K)


def _sample_field(shape=(5, 4, 3), seed=0):
    g = torch.Generator().manual_seed(seed)
    rho = 0.15 + 0.75 * torch.rand(shape, generator=g, dtype=torch.float64)
    u = torch.randn(2, 1, *(n + 1 for n in shape), generator=g, dtype=torch.float64)
    v = torch.randn(2, 1, *(n + 1 for n in shape), generator=g, dtype=torch.float64)
    return rho, u, v


def test_quad4_mass_properties():
    M = quad4_mass()
    assert M.shape == (4, 4)
    assert torch.allclose(M, M.T, atol=1e-16)
    assert float(M.sum()) == pytest.approx(1.0, abs=1e-15)
    assert bool((torch.linalg.eigvalsh(M) > 0).all())


@pytest.mark.parametrize("exterior", [False, True])
def test_operator_symmetry_diag_and_cell_matrix_assembly(exterior):
    rho, u, v = _sample_field()
    conv = face_convection(rho, H_CONV, 2.0, exterior=exterior)
    Ku = apply_convection(u, conv)
    Kv = apply_convection(v, conv)
    lhs = (u * Kv).flatten(1).sum(dim=1)
    rhs = (v * Ku).flatten(1).sum(dim=1)
    assert torch.allclose(lhs, rhs, rtol=1e-13, atol=1e-15)
    assert bool(((u * Ku).flatten(1).sum(dim=1) > 0).all())

    # Cell matrix assembly equals apply_convection exactly
    Ke_conv = convection_cell_matrices(conv).reshape(-1, 8, 8)
    Ku_cells = _cell_apply(Ke_conv, u, rho.shape)
    assert torch.allclose(Ku, Ku_cells, rtol=1e-13, atol=1e-15)

    # Diagonal matches unit basis probes
    d = diag_convection(conv)
    assert d.shape == (1, *(n + 1 for n in rho.shape))
    for node in [(0, 0, 0), (2, 1, 1), (5, 4, 3), (3, 2, 0)]:
        e = torch.zeros(1, *d.shape, dtype=torch.float64)
        e[(0, 0, *node)] = 1.0
        assert float(apply_convection(e, conv)[(0, 0, *node)]) == pytest.approx(
            float(d[(0, *node)]), rel=1e-13, abs=1e-15
        )


def test_pure_convection_conserves_heat_and_mg_matches_jacobi():
    """No Dirichlet wall (`fixed = all False`): total convective heat leaving the exposed surface
    1^T K_conv T equals total heat input sum(F) to solver precision."""
    shape, h = (8, 8, 6), 2.0
    g = torch.Generator().manual_seed(7)
    rho = 0.2 + 0.7 * torch.rand(shape, generator=g, dtype=torch.float64)
    F = torch.zeros(1, 1, *(n + 1 for n in shape), dtype=torch.float64)
    F[0, 0, 3:6, 3:6, 0] = 10.0 / 9.0  # total 10 W
    fixed = torch.zeros(*(n + 1 for n in shape), dtype=torch.bool)
    phys = Conduction(ThermalMaterial(K0, h_conv=H_CONV, conv_exterior=False))
    k = phys.coefficient(rho)
    conv = phys.convection_of(rho, h)

    res = {}
    for pre in ("jacobi", "mg"):
        r = solve(k, F, fixed, phys.ke, h, tol=1e-12, max_iter=5000, precond=pre, conv=conv)
        assert r.converged and r.preconditioner == pre
        res[pre] = r

    diff = (res["mg"].u - res["jacobi"].u).abs().max() / res["jacobi"].u.abs().max()
    assert float(diff) < 1e-8

    # Conservation: total heat flux leaving via convection == total heat input (10 W)
    T = res["mg"].u
    ones = torch.ones_like(T)
    q_out = float((ones * apply_convection(T, conv)).sum())
    assert q_out == pytest.approx(10.0, rel=1e-9)

    # Residual check helper includes convection
    rel = phys.relative_residual(rho, T, F, fixed, h)
    assert torch.allclose(rel, res["mg"].rel_res, rtol=1e-5, atol=0.0)


def test_convection_galerkin_coarse_operators_equal_PtAP():
    shape, h = (6, 5, 4), 2.0
    g = torch.Generator().manual_seed(11)
    rho = 0.1 + 0.8 * torch.rand(shape, generator=g, dtype=torch.float64)
    active = torch.ones(shape, dtype=torch.bool)
    active[0, 0, -1] = False
    rho[~active] = 0.0
    fixed = torch.zeros(*(n + 1 for n in shape), dtype=torch.bool)
    phys = Conduction(ThermalMaterial(K0, h_conv=H_CONV, conv_exterior=False))
    k = phys.coefficient(rho, active)
    conv = phys.convection_of(rho, h, active)

    M = build_mg(k, fixed, phys.ke, h, active, levels=3, conv=conv)
    for fine, coarse in zip(M.levels[:-1], M.levels[1:], strict=True):
        xc = torch.randn(2, 1, *coarse.nodes, generator=g, dtype=torch.float64) * coarse.free
        Px = _prolong(xc, fine.nodes) * fine.free
        if fine.Ke is None:
            APx = apply_K(Px, fine.E, fine.ke, fine.h, ~fine.free, conv=fine.conv)
        else:
            APx = _cell_apply(fine.Ke, Px, fine.n) * fine.free
        PtAPx = _restrict(APx, coarse.nodes) * coarse.free
        Acx = _cell_apply(coarse.Ke, xc, coarse.n) * coarse.free
        assert (PtAPx - Acx).norm() <= 1e-12 * Acx.norm()


@pytest.mark.parametrize("exterior", [False, True])
def test_convection_sensitivity_matches_finite_differences(exterior):
    shape, h = (5, 4, 3), 1.5
    g = torch.Generator().manual_seed(3)
    F = torch.zeros(3, 1, 6, 5, 4, dtype=torch.float64)
    F[0, 0, 2:4, 1:3, 0] = 0.25
    F[1, 0, 1, 2, 0] = 1.0
    F[2, 0, 4, 2, 0] = 0.7
    fixed = torch.zeros(6, 5, 4, dtype=torch.bool)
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
    rho = 0.15 + 0.7 * torch.rand(shape, generator=g, dtype=torch.float64)
    phys = Conduction(ThermalMaterial(K0, h_conv=H_CONV, conv_exterior=exterior))
    k_std, scales = 1.2, [0.8, 2.0]

    def eval_J(r):
        conv = phys.convection_of(r, h)
        T = solve(phys.coefficient(r), F, fixed, phys.ke, h, tol=1e-13, max_iter=5000, conv=conv).u
        return T, robust_objective(gram(F, T), cases, k_std, scales)

    T, _ = eval_J(rho)
    _, dJ = objective_and_sensitivity(
        gram(F, T),
        T,
        cases,
        k_std,
        phys.coefficient_derivative(rho),
        phys.ke,
        h,
        scales=scales,
        extra_sens=lambda U, V: -phys.convection_sensitivity(U, V, rho, h),
    )
    eps = 1e-6
    for cell in [(0, 0, 0), (2, 1, 1), (4, 3, 2), (2, 2, 0), (1, 3, 2)]:
        up, dn = rho.clone(), rho.clone()
        up[cell] += eps
        dn[cell] -= eps
        fd = (float(eval_J(up)[1]) - float(eval_J(dn)[1])) / (2 * eps)
        assert float(dJ[cell]) == pytest.approx(fd, rel=1e-5, abs=1e-9 * float(dJ.abs().max()))


def test_void_removed_convection_matches_binary_face_mask():
    """On a 0/1 design, `void_removed_gram` keeps surface convection on every exposed solid-void
    face and matches direct solve with `convection_cell_matrices` to float64 precision."""
    shape, h = (6, 6, 4), 2.0
    filled = torch.zeros(shape, dtype=torch.bool)
    filled[:, :, 0] = True
    filled[1:3, 1:3, 1:4] = True
    filled[3:5, 3:5, 1:3] = True
    solid = torch.zeros(shape, dtype=torch.bool)
    solid[:, :, 0] = True
    domain = Domain(
        design=~solid,
        solid=solid,
        void=torch.zeros(shape, dtype=torch.bool),
        h_mm=h,
        origin_mm=(0.0, 0.0, 0.0),
    )
    F = torch.zeros(1, 1, 7, 7, 5, dtype=torch.float64)
    F[0, 0, 2:5, 2:5, 0] = 5.0 / 9.0
    fixed = torch.zeros(7, 7, 5, dtype=torch.bool)
    basis = LoadBasis(F=F, names=("base",), fixed=fixed)
    mat = ThermalMaterial(K0, h_conv=H_CONV, conv_exterior=False)

    G_mg = void_removed_gram(filled, domain, basis, mat, precond="mg", tol=1e-12)
    G_jac = void_removed_gram(filled, domain, basis, mat, precond="jacobi", tol=1e-12)
    assert torch.allclose(G_mg, G_jac, rtol=1e-9, atol=1e-12)
    # Energy conservation on the void-removed 0/1 solid!
    conv = face_convection(filled.to(torch.float64), H_CONV, h, exterior=False, active=filled)
    k = torch.where(
        filled, torch.tensor(K0, dtype=torch.float64), torch.zeros((), dtype=torch.float64)
    )
    T = solve(
        k,
        F,
        fixed,
        hex8_conduction_ke(),
        h,
        tol=1e-12,
        max_iter=10000,
        precond="mg",
        active=filled,
        conv=conv,
    ).u
    q_out = float(apply_convection(T, conv).sum())
    assert q_out == pytest.approx(5.0, rel=1e-9)
