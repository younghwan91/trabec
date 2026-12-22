"""Void cells must not ground the body during optimisation (docs/ledger.md, Void-grounding fix).

`solve` fixes every node no active (design or solid) cell touches. If the optimisation gave void
cells the SIMP floor (Emin, kmin) as well, each void cell between such a node and a free node
would be a soft spring to ground: a support the problem does not have. These tests pin the
invariants that exclude it, for elasticity and conduction alike:

(a) a body with no supports has no solution: nothing may come back finite;
(b) wrapping the domain in non-design void changes nothing the optimisation sees;
(c) the nodes the solver fixes on its own carry exactly zero reaction;

and the guard in the solver that keeps the contract (no coefficient outside `active`).
"""

from dataclasses import replace
from pathlib import Path

import pytest
import torch

import trabec.topopt.optimize as optimize
from trabec.examples import load_problem
from trabec.fem.operator import apply_K, solver_fixed_nodes
from trabec.fem.solve import solve
from trabec.physics import physics_of
from trabec.problem.domain import Domain
from trabec.problem.loads import LoadBasis
from trabec.problem.spec import Case, Material, ThermalMaterial
from trabec.topopt.density import simp
from trabec.topopt.optimize import FemEvaluator
from trabec.topopt.robust import uniform_case_scales, uniform_density

ROOT = Path(__file__).resolve().parents[2]
TIGHT = ((0, 1e-12),)  # a tolerance schedule tight enough to compare two grids to ~1e-10

# (problem file, h, the ratio field of its material): one per physics, both without void
PHYSICS = {
    "elasticity": ("cantilever.yaml", 5.0, "emin_ratio"),
    "conduction": ("heat_sink.yaml", 4.0, "kmin_ratio"),
}


def _problem(physics: str, ratio: float | None = None):
    name, h, field = PHYSICS[physics]
    p = load_problem(ROOT / "problems" / name, h_mm=h)
    if ratio is not None:
        settings = replace(p.settings, material=replace(p.settings.material, **{field: ratio}))
        p = replace(p, settings=settings)
    return p


def _pad(domain: Domain, basis: LoadBasis, n: int) -> tuple[Domain, LoadBasis]:
    """The same problem inside `n` layers of non-design void on every side."""

    def cells(m: torch.Tensor, value: bool) -> torch.Tensor:
        out = torch.full(tuple(s + 2 * n for s in m.shape), value, dtype=torch.bool)
        out[n:-n, n:-n, n:-n] = m
        return out

    h = domain.h_mm
    padded = Domain(
        design=cells(domain.design, False),
        solid=cells(domain.solid, False),
        void=cells(domain.void, True),
        h_mm=h,
        origin_mm=tuple(o - n * h for o in domain.origin_mm),
    )
    F = torch.zeros(*basis.F.shape[:2], *(s + 2 * n for s in basis.F.shape[2:]),
                    dtype=basis.F.dtype)  # fmt: skip
    F[..., n:-n, n:-n, n:-n] = basis.F
    fixed = torch.zeros(tuple(s + 2 * n for s in basis.fixed.shape), dtype=torch.bool)
    fixed[n:-n, n:-n, n:-n] = basis.fixed
    return padded, LoadBasis(F=F, names=basis.names, fixed=fixed)


def _uniform_J(domain, basis, cases, settings, scales):
    """J and G of one evaluation of the uniform design, at a tight tolerance."""
    ev = FemEvaluator(domain, basis, cases, settings, tol_schedule=TIGHT, scales=scales)
    e = ev.evaluate(uniform_density(domain, settings.volume_fraction), 0)
    assert e.info["converged"]
    return float(e.J), e.G


# --- (a) no supports: nothing finite ---------------------------------------------------------


def _free_body(physics: str):
    """A 6 x 3 x 3 beam in a 2-cell void box, solid pad at one end, loaded there; no support."""
    shape = (10, 7, 7)
    env = torch.zeros(shape, dtype=torch.bool)
    env[2:8, 2:5, 2:5] = True
    solid = torch.zeros(shape, dtype=torch.bool)
    solid[7, 2:5, 2:5] = True
    domain = Domain(design=env & ~solid, solid=solid, void=~env, h_mm=1.0,
                    origin_mm=(0.0, 0.0, 0.0))  # fmt: skip
    if physics == "elasticity":
        material = Material(E0=1.0, nu=0.3)
    else:
        material = ThermalMaterial(k0=1.0)
    d = physics_of(material).dofs
    F = torch.zeros(1, d, *(s + 1 for s in shape), dtype=torch.float64)
    F[0, -1, 8, 2:6, 2:6] = -1.0 / 16  # the pad's outer face: a net force (or heat input)
    basis = LoadBasis(F=F, names=("tip",), fixed=torch.zeros(*(s + 1 for s in shape),
                                                              dtype=torch.bool))  # fmt: skip
    case = Case("tip", torch.ones(1, dtype=torch.float64), torch.zeros(1, 1, dtype=torch.float64),
                1.0)  # fmt: skip
    settings = _problem(physics).settings
    return domain, basis, [case], replace(settings, material=material, volume_fraction=0.3)


@pytest.mark.parametrize("physics", sorted(PHYSICS))
def test_unsupported_body_has_no_uniform_scales(physics):
    domain, basis, cases, settings = _free_body(physics)
    with pytest.raises(RuntimeError, match="did not converge"):
        uniform_case_scales(domain, basis, cases, settings, 0.3, max_iter=2000)


@pytest.mark.parametrize("physics", sorted(PHYSICS))
def test_unsupported_body_does_not_converge_in_the_optimisation(physics):
    domain, basis, cases, settings = _free_body(physics)
    ev = FemEvaluator(domain, basis, cases, settings, tol_schedule=((0, 1e-8),), scales=[1.0],
                      max_iter=2000)  # fmt: skip
    e = ev.evaluate(uniform_density(domain, 0.3), 0)
    assert not e.info["converged"], f"a free body returned a finite J = {float(e.J):.4g}"


# --- (b) a void wrapping changes nothing --------------------------------------------------------


@pytest.mark.parametrize("ratio", [1e-4, 1e-3, 1e-2])
@pytest.mark.parametrize("physics", sorted(PHYSICS))
def test_void_padding_leaves_uniform_scales_unchanged(physics, ratio):
    p = _problem(physics, ratio)
    vf = p.settings.volume_fraction
    domain, basis = _pad(p.domain, p.basis, 2)
    plain = uniform_case_scales(p.domain, p.basis, p.cases, p.settings, vf, tol=1e-12)
    padded = uniform_case_scales(domain, basis, p.cases, p.settings, vf, tol=1e-12)
    assert torch.allclose(padded, plain, rtol=1e-10, atol=0.0), (padded / plain - 1).tolist()


@pytest.mark.parametrize("ratio", [1e-4, 1e-3, 1e-2])
@pytest.mark.parametrize("physics", sorted(PHYSICS))
def test_void_padding_leaves_the_optimisation_J_unchanged(physics, ratio):
    p = _problem(physics, ratio)
    ones = [1.0] * len(p.cases)  # raw J: scales of their own would hide a common bias
    domain, basis = _pad(p.domain, p.basis, 2)
    J0, G0 = _uniform_J(p.domain, p.basis, p.cases, p.settings, ones)
    J1, G1 = _uniform_J(domain, basis, p.cases, p.settings, ones)
    assert J1 == pytest.approx(J0, rel=1e-10, abs=0.0)
    assert torch.allclose(G1, G0, rtol=1e-10, atol=1e-12 * float(G0.abs().max()))


# --- (c) no reaction at the nodes the solver adds ---------------------------------------------


def _captured_solve(monkeypatch) -> list[dict]:
    """Record the arguments of every solve the optimisation makes."""
    calls: list[dict] = []
    real = optimize.solve

    def spy(E, F, fixed, ke, h, **kw):
        calls.append({"E": E, "F": F, "fixed": fixed, "ke": ke, "h": h, "active": kw["active"]})
        return real(E, F, fixed, ke, h, **kw)

    monkeypatch.setattr(optimize, "solve", spy)
    return calls


def _added_reaction(problem, monkeypatch) -> tuple[int, float]:
    """(added nodes, max |reaction| at them) of the optimisation's first solve, uniform design."""
    p = problem
    calls = _captured_solve(monkeypatch)
    ev = FemEvaluator(p.domain, p.basis, p.cases, p.settings, tol_schedule=((0, 1e-10),),
                      scales=[1.0] * len(p.cases))  # fmt: skip
    e = ev.evaluate(uniform_density(p.domain, p.settings.volume_fraction), 0)
    assert e.info["converged"] and len(calls) == 1
    c = calls[0]
    E, ke, h = c["E"].to(torch.float64), c["ke"].to(torch.float64), c["h"]
    _, added = solver_fixed_nodes(E, ke, h, c["fixed"], c["active"])
    free = torch.zeros_like(c["fixed"])
    reaction = apply_K(ev.u, E, ke, h, free) - c["F"].to(torch.float64)  # K_full u - F
    return int(added.sum()), float(reaction[..., added].abs().max())


@pytest.mark.parametrize("physics", sorted(PHYSICS))
def test_solver_added_nodes_carry_no_reaction_padded(physics, monkeypatch):
    p = _problem(physics)
    domain, basis = _pad(p.domain, p.basis, 2)
    n, worst = _added_reaction(replace(p, domain=domain, basis=basis), monkeypatch)
    assert n > 0  # the padding does give the solver nodes to fix
    assert worst == 0.0


def test_solver_added_nodes_carry_no_reaction_wall_bracket(monkeypatch):
    p = load_problem(ROOT / "problems" / "wall_bracket.yaml", h_mm=5.0)
    n, worst = _added_reaction(p, monkeypatch)
    assert n > 0
    assert worst == 0.0


# --- the solver's contract ----------------------------------------------------------------------


@pytest.mark.parametrize("physics", sorted(PHYSICS))
def test_solve_refuses_a_coefficient_outside_active(physics):
    domain, basis, _, settings = _free_body(physics)
    basis = replace(basis, fixed=basis.fixed.clone())
    basis.fixed[2] = True  # supported, so only the coefficient is wrong
    phys = physics_of(settings.material)
    rho = uniform_density(domain, 0.3)
    c = simp(rho, phys.c0, phys.cmin, phys.penal)  # cmin on the void too
    with pytest.raises(ValueError, match="active"):
        solve(c, basis.F, basis.fixed, phys.ke, domain.h_mm, active=domain.active)
    # without `active` the same field is ordinary soft-void SIMP, and allowed
    assert solve(c, basis.F, basis.fixed, phys.ke, domain.h_mm, tol=1e-8,
                 max_iter=5000, active=None).converged  # fmt: skip
