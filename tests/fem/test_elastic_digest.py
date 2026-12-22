"""Elasticity digests of the FEM path, captured on main 03ef1d0 before the physics seam.

The seam (dofs per node read from the element matrix, `trabec.physics`) must leave the elastic
operator, the multigrid preconditioner, the solve and the sensitivity unchanged. On one machine
they are bit-identical before and after (sha256 capture, task-19 report); here they are pinned by
fingerprints at tolerances that survive other CPUs: rtol 1e-12 for the operator, the diagonal and
one V-cycle (no iteration, only reduction order differs), 1e-8 for solves at tol 1e-10.
"""

from pathlib import Path

import pytest
import torch

from trabec.examples import load_problem
from trabec.fem.element import hex8_ke
from trabec.fem.multigrid import build_mg
from trabec.fem.operator import apply_K, cross_energy, diag_K
from trabec.fem.solve import solve
from trabec.topopt.density import physical_density, simp
from trabec.topopt.robust import gram, objective_and_sensitivity, uniform_case_scales

ROOT = Path(__file__).resolve().parents[2]


def fingerprint(t: torch.Tensor) -> tuple[float, float, float]:
    t = t.detach().cpu().double().flatten()
    w = torch.arange(1, t.numel() + 1, dtype=torch.float64) / t.numel()
    return float((t * t).sum()), float(t.abs().sum()), float((t * w).sum())


def digests() -> dict:
    p = load_problem(ROOT / "problems" / "cantilever.yaml")
    d, b, s, m = p.domain, p.basis, p.settings, p.settings.material
    g = torch.Generator().manual_seed(7)
    x = torch.rand(d.design.shape, generator=g, dtype=torch.float64)
    rho = physical_density(x, d, 2.0 * d.h_mm, 2.0)
    E = simp(rho, m.E0, m.Emin, m.penal)
    ke, h = hex8_ke(m.nu), d.h_mm
    v = torch.randn(b.F.shape, generator=g, dtype=torch.float64)
    out = {
        "apply": fingerprint(apply_K(v, E, ke, h, b.fixed)),
        "diag": fingerprint(diag_K(E, ke, h, b.fixed)),
        "cross": fingerprint(cross_energy(v[0], v[1], ke, h)),
        "vcycle": fingerprint(build_mg(E, b.fixed, ke, h, d.active)(v)),
    }
    for pre in ("jacobi", "mg"):
        r = solve(E, b.F, b.fixed, ke, h, tol=1e-10, max_iter=20000, precond=pre, active=d.active)
        assert r.converged
        out[f"u_{pre}"] = fingerprint(r.u)
    dE = m.penal * rho ** (m.penal - 1) * (m.E0 - m.Emin)
    G = gram(b.F, r.u)
    J, dJ = objective_and_sensitivity(G, r.u, p.cases, s.k, dE, ke, h)
    out["J"], out["dJ"] = float(J), fingerprint(dJ)
    out["scales"] = tuple(uniform_case_scales(d, b, p.cases, s, s.volume_fraction).tolist())
    return out


EXACT = {"apply", "diag", "cross", "vcycle"}  # rtol 1e-12; the rest (solves) 1e-8

# captured on main 03ef1d0, CPU float64, threads=1
GOLDEN: dict = {
    "J": 398.7300007042029,
    "apply": (50207167136.50882, 15201329.076265093, -30798.079250005307),
    "cross": (42133.264138961975, 5850.362762643622, 23.79494577837356),
    "dJ": (8786.690336259213, 2354.309800067902, -791.4966615734076),
    "diag": (19185635463.307255, 8006836.226512227, 3890140.7940008133),
    "scales": (968.8532774594809, 968.8532774594839),
    "u_jacobi": (0.4152062042795851, 38.73890053200856, 19.215584492443647),
    "u_mg": (0.4152062042795944, 38.73890053201046, 19.215584492445828),
    "vcycle": (916.1954114165014, 1943.408103045269, -886.39671819665),
}


@pytest.fixture(scope="module")
def got() -> dict:
    return digests()


@pytest.mark.parametrize("key", sorted(GOLDEN))
def test_elastic_fem_digest_unchanged(got, key):
    rtol = 1e-12 if key in EXACT else 1e-8
    assert got[key] == pytest.approx(GOLDEN[key], rel=rtol, abs=0.0)
