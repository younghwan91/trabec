"""One-way thermo-elasticity: the coupling element, patch tests under uniform heating, the
adjoint sensitivity against finite differences and the seam (materials, basis checks)."""

import pytest
import torch

from trabec.fem.element import hex8_thermal_coupling
from trabec.fem.operator import apply_K
from trabec.physics import Conduction, Elasticity, ThermoElastic, physics_of
from trabec.physics.thermoelastic import centre_stress, coupled_sensitivity, coupled_solve
from trabec.problem.loads import LoadBasis, ThermalLoads
from trabec.problem.spec import (
    Case,
    Material,
    ThermalMaterial,
    ThermoElasticMaterial,
    discrete_case,
)
from trabec.topopt.robust import gram, gram_weights, robust_objective

MAT = ThermoElasticMaterial(E0=1000.0, nu=0.3, alpha=2e-3, k0=0.2)


def nodes(shape):
    return tuple(n + 1 for n in shape)


def offset_basis(shape, dT: float, fixed) -> LoadBasis:
    """One basis load: no force, no heat input, a uniform temperature change dT."""
    N = nodes(shape)
    return LoadBasis(
        F=torch.zeros(1, 3, *N, dtype=torch.float64),
        names=("heat",),
        fixed=fixed,
        thermal=ThermalLoads(
            Q=torch.zeros(1, 1, *N, dtype=torch.float64),
            fixed=torch.zeros(N, dtype=torch.bool),
            offset=torch.tensor([dT], dtype=torch.float64),
        ),
    )


@pytest.mark.parametrize("nu", [0.0, 0.3, 0.45])
def test_coupling_matrix_of_a_uniform_temperature(nu):
    C = hex8_thermal_coupling(nu)
    assert C.shape == (24, 8)
    signs = torch.tensor([[ix, iy, iz] for iz in (0, 1) for iy in (0, 1) for ix in (0, 1)],
                         dtype=torch.float64) * 2 - 1  # fmt: skip
    want = (signs / (4 * (1 - 2 * nu))).reshape(24)  # outward, +-1/(4 (1 - 2 nu)) per axis
    assert torch.allclose(C @ torch.ones(8, dtype=torch.float64), want, rtol=0, atol=1e-14)
    # a rigid translation does no work against any temperature: C^T t = int N m^T D B t = 0
    for axis in range(3):
        t = torch.zeros(8, 3, dtype=torch.float64)
        t[:, axis] = 1.0
        assert float((C.T @ t.reshape(24)).abs().max()) < 1e-14


def test_free_expansion_is_exact_and_stress_free():
    """Uniform heating, one node fixed: u = alpha dT (x - x0) is in the discrete space and is in
    equilibrium with the consistent thermal load, at zero stress (the patch test)."""
    shape, h, dT = (4, 3, 2), 1.5, 7.0
    phys = ThermoElastic(MAT)
    fixed = torch.zeros(nodes(shape), dtype=torch.bool)
    fixed[0, 0, 0] = True
    fields = phys.fields(torch.full(shape, 0.6, dtype=torch.float64))
    T = torch.full((1, 1, *nodes(shape)), dT, dtype=torch.float64)
    f = phys.thermal_load(fields.beta, T, h)
    grid = torch.stack(torch.meshgrid(*[torch.arange(n, dtype=torch.float64) * h
                                        for n in nodes(shape)], indexing="ij"))  # fmt: skip
    u = (MAT.alpha * dT * grid).unsqueeze(0)  # (1, 3, N...), 0 at the fixed node
    r = apply_K(u, fields.E, phys.ke, h, fixed) - f
    r[:, :, fixed] = 0.0
    assert float(r.abs().max()) < 1e-12 * float(f.abs().max())
    s = centre_stress(phys, fields, u[0], T[0], h)
    assert float(s.abs().max()) < 1e-12 * float(fields.beta.max()) * dT


@pytest.mark.parametrize("precond", ["jacobi", "mg"])
def test_fully_clamped_block_has_the_hydrostatic_thermal_stress(precond):
    """Every boundary node fixed, uniform heating: no displacement, and the stress is
    sigma = -E alpha dT / (1 - 2 nu) on every normal and 0 in shear; the walls take it as the
    reaction sigma A on each face."""
    shape, h, dT = (4, 4, 4), 2.0, 3.0
    phys = ThermoElastic(MAT)
    N = nodes(shape)
    fixed = torch.ones(N, dtype=torch.bool)
    fixed[1:-1, 1:-1, 1:-1] = False
    basis = offset_basis(shape, dT, fixed)
    fields = phys.solid_fields(torch.ones(shape, dtype=torch.bool))
    sol = coupled_solve(phys, fields, basis, h, None, tol=1e-12, max_iter=2000, precond=precond)
    assert sol.converged and float(sol.u.abs().max()) < 1e-12 * MAT.alpha * dT * h
    sigma0 = MAT.E0 * MAT.alpha * dT / (1 - 2 * MAT.nu)
    s = centre_stress(phys, fields, sol.u[0], sol.dT[0], h)
    assert torch.allclose(s[:3], torch.full_like(s[:3], -sigma0), rtol=1e-12, atol=0)
    assert float(s[3:].abs().max()) < 1e-12 * sigma0
    A = (shape[1] * h) * (shape[2] * h)
    assert float(sol.F[0, 0, 0].sum()) == pytest.approx(-sigma0 * A, rel=1e-12)
    assert float(gram(sol.F, sol.u)[0, 0]) == pytest.approx(0.0, abs=1e-12 * sigma0 * A * h)


def test_heat_conducted_to_a_cooled_face_loads_the_structure():
    """The temperature comes from conduction: a bar cooled at x = 0 and heated at x = L has the
    linear profile, and its thermal load is that of the solved temperature."""
    shape, h, Qin = (8, 2, 2), 1.0, 0.3
    phys = ThermoElastic(MAT)
    N = nodes(shape)
    Q = torch.zeros(1, 1, *N, dtype=torch.float64)
    for dy in (0, 1):  # consistent loads of a uniform flux on the x = L face
        for dz in (0, 1):
            Q[0, 0, -1, dy : dy + shape[1], dz : dz + shape[2]] += Qin / (shape[1] * shape[2]) / 4
    cooled = torch.zeros(N, dtype=torch.bool)
    cooled[0] = True
    none = torch.zeros(1, dtype=torch.float64)
    basis = LoadBasis(torch.zeros(1, 3, *N, dtype=torch.float64), ("q",), cooled,
                      ThermalLoads(Q, cooled, none))  # fmt: skip
    fields = phys.solid_fields(torch.ones(shape, dtype=torch.bool))
    sol = coupled_solve(phys, fields, basis, h, None, tol=1e-12, max_iter=5000, precond="jacobi")
    assert sol.converged
    T_end = Qin * shape[0] * h / (MAT.k0 * shape[1] * shape[2] * h * h)
    x = torch.arange(N[0], dtype=torch.float64) * h
    exact = (T_end * x / x[-1]).view(-1, 1, 1).expand(N)
    assert float((sol.theta[0, 0] - exact).abs().max()) < 1e-9 * T_end
    assert torch.equal(sol.F, phys.thermal_load(fields.beta, sol.dT, h))


def tiny_problem():
    """5 x 4 x 3 cells, h 1.5: clamped at x = 0, cooled on a strip at x = L; a force, a heat
    input, a uniform offset and a mixed load; a Gaussian and a discrete case."""
    shape, h = (5, 4, 3), 1.5
    N = nodes(shape)
    F = torch.zeros(4, 3, *N, dtype=torch.float64)
    Q = torch.zeros(4, 1, *N, dtype=torch.float64)
    F[0, 2, 5, :, 3] = -4.0
    Q[1, 0, 2, 2, 3] = 1.0
    F[3, 1, 5, 4, 3] = 6.0
    Q[3, 0, 4, 1, 0] = 0.5
    offset = torch.tensor([0.0, 0.0, 1.0, -0.5], dtype=torch.float64)
    fixed = torch.zeros(N, dtype=torch.bool)
    fixed[0] = True
    cooled = torch.zeros(N, dtype=torch.bool)
    cooled[5, :, 0] = True
    basis = LoadBasis(F, ("push", "heat", "offset", "mixed"), fixed,
                      ThermalLoads(Q, cooled, offset))  # fmt: skip
    cov = torch.diag(torch.tensor([0.3, 0.2, 0.5, 0.1], dtype=torch.float64))
    cov[0, 1] = cov[1, 0] = 0.05
    cases = [
        Case("gauss", torch.tensor([1.0, 0.8, 2.0, 0.5], dtype=torch.float64), cov, 0.7),
        discrete_case(
            "power",
            torch.tensor([0.25, 0.75], dtype=torch.float64),
            torch.tensor([[1.0, 0.0, 1.0, 1.0], [1.0, 2.0, 1.0, 0.0]], dtype=torch.float64),
            1.3,
        ),
    ]
    g = torch.Generator().manual_seed(5)
    rho = 0.2 + 0.7 * torch.rand(shape, generator=g, dtype=torch.float64)
    return shape, h, basis, cases, rho


def test_sensitivity_matches_finite_differences():
    """All three terms (stiffness, thermal stress coefficient, conductivity through the
    temperature) are needed: their sum matches central differences, each alone does not."""
    shape, h, basis, cases, rho = tiny_problem()
    phys = ThermoElastic(MAT)
    k, scales = 1.5, [0.8, 2.0]
    opts = {"tol": 1e-13, "max_iter": 5000, "precond": "jacobi"}

    def J_of(r):
        sol = coupled_solve(phys, phys.fields(r), basis, h, None, **opts)
        assert sol.converged
        return sol, robust_objective(gram(sol.F, sol.u), cases, k, scales)

    sol, J = J_of(rho)
    J1, W = gram_weights(gram(sol.F, sol.u), cases, k, scales)
    assert float(J1) == float(J)
    sens = coupled_sensitivity(phys, rho, sol, W, basis, h, None, phys.fields(rho), **opts)
    assert sens.adjoint is not None and sens.adjoint.converged
    eps = 1e-6
    cells = [(0, 0, 0), (2, 1, 1), (4, 3, 2), (3, 2, 2), (1, 3, 0), (4, 1, 0), (2, 2, 2)]
    fd = []
    for cell in cells:
        up, dn = rho.clone(), rho.clone()
        up[cell] += eps
        dn[cell] -= eps
        fd.append((float(J_of(up)[1]) - float(J_of(dn)[1])) / (2 * eps))
    fd = torch.tensor(fd, dtype=torch.float64)
    got = torch.stack([sens.dJ[c] for c in cells])
    scale = float(fd.abs().max())
    assert float((got - fd).abs().max()) < 1e-6 * scale, (got, fd)
    for name, part in sens.parts.items():
        without = got - torch.stack([part[c] for c in cells])
        assert float((without - fd).abs().max()) > 1e-3 * scale, name


def test_beta_follows_E_by_default_and_has_its_own_exponent():
    phys = ThermoElastic(MAT)
    rho = torch.tensor([0.0, 0.3, 1.0], dtype=torch.float64)
    assert torch.allclose(phys.thermal_stress_coefficient(rho), MAT.alpha * phys.coefficient(rho),
                          rtol=1e-14, atol=0)  # fmt: skip
    from dataclasses import replace

    soft = ThermoElastic(replace(MAT, beta_penal=1.0))
    b = soft.thermal_stress_coefficient(rho)
    assert float(b[1]) == pytest.approx(soft.beta_min + 0.3 * (soft.beta0 - soft.beta_min))
    assert torch.allclose(soft.thermal_stress_coefficient_derivative(rho),
                          torch.full_like(rho, soft.beta0 - soft.beta_min))  # fmt: skip


def test_physics_of_and_material_views():
    phys = physics_of(MAT)
    assert isinstance(phys, ThermoElastic) and phys.coupled and phys.dofs == 3
    assert isinstance(phys.conduction, Conduction) and phys.conduction.c0 == MAT.k0
    assert MAT.elastic == Material(1000.0, 0.3) and MAT.thermal == ThermalMaterial(0.2)
    assert not physics_of(Material(1.0, 0.3)).coupled
    with pytest.raises(NotImplementedError):
        phys.residual()


def test_basis_checks():
    shape, h, basis, _, _ = tiny_problem()
    with pytest.raises(ValueError, match="thermal loads"):
        Elasticity(MAT.elastic).check_basis(basis, shape)
    phys = ThermoElastic(MAT)
    phys.check_basis(basis, shape)
    with pytest.raises(ValueError, match="needs thermal loads"):
        phys.check_basis(LoadBasis(basis.F, basis.names, basis.fixed), shape)
    bad = ThermalLoads(basis.thermal.Q[:2], basis.thermal.fixed, basis.thermal.offset)
    with pytest.raises(ValueError, match="heat inputs must be"):
        phys.check_basis(LoadBasis(basis.F, basis.names, basis.fixed, bad), shape)


def test_basis_only_and_loaded_nodes():
    _, _, basis, _, _ = tiny_problem()
    part = basis.only([1, 2])
    assert not part.F[[0, 3]].any() and not part.thermal.Q[[0, 3]].any()
    assert torch.equal(part.thermal.Q[1], basis.thermal.Q[1])
    assert part.thermal.offset.tolist() == [0.0, 0.0, 1.0, 0.0]
    assert basis.loaded_nodes(2) is None  # an offset acts on all material alike
    assert int(basis.loaded_nodes(1).sum()) == 1 and int(basis.loaded_nodes(3).sum()) == 2
