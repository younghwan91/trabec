"""Analytic robust compliance over load cases with uncertain basis coefficients.

All R basis loads F_i share one stiffness matrix K, so a case load f = sum_i a_i F_i has
compliance c = f^T u = a^T G a with the Gram matrix G_ij = <F_i, U_j>, U_j = K^-1 F_j. For
coefficients a ~ N(m, S) the mean and variance of c are closed-form in (G, m, S). A load of fixed
magnitude L and uncertain direction, a = L (cos t, sin t) with t ~ N(theta0, sigma^2), is not
Gaussian (its length is fixed), so such a case (`Case.direction`) uses the exact moments instead,
and so does a discrete set of scenarios (`Case.scenarios`, e.g. which support takes the load).
The robust objective sums weight_c * (mean_c + k * std_c) / scale_c over the cases; scale_c = 1
gives the raw sum, and `uniform_case_scales` gives each case's mean compliance on the uniform
design, so that the weights read as importance rather than load magnitude. Compliance has no 1/2.

Units: with loads in N, lengths in mm and moduli in MPa, U is in mm and compliance in N mm; the
scales are compliances too, so the normalised objective is dimensionless.

Any physics of `trabec.physics` fits: U are its state fields (displacements, or temperatures with
heat inputs as loads and the thermal compliance F^T T in W K), E its interpolated coefficient and
ke its element matrix; the settings' material type selects it. Nothing below depends on which.

The density sensitivity uses dG_ij / drho_e = -E'(rho_e) * h * u_i,e^T ke u_j,e (both indices,
since the std term gives W = dJ/dG with entries of either sign, so no single strain-energy field
carries it); both physics are self-adjoint, so this one form serves them. A coupled physics
(thermo-elasticity: the loads depend on rho) takes its loads and states from its own solve
(`trabec.physics.thermoelastic.coupled_solve`), and its sensitivity from W = dJ/dG
(`gram_weights`) plus its load terms.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

import torch

from trabec.fem.operator import cross_energy
from trabec.fem.solve import SolveResult, solve
from trabec.physics import physics_of
from trabec.physics.thermoelastic import coupled_solve
from trabec.problem.domain import Domain
from trabec.problem.loads import LoadBasis, direction_moments
from trabec.problem.spec import Case, Material, RunSettings, ThermalMaterial, ThermoElasticMaterial


def gram(F: torch.Tensor, U: torch.Tensor) -> torch.Tensor:
    """(R, R) Gram matrix G_ij = <F_i, U_j>, symmetrised, for F and U of shape (R, d, ...).

    U is zero on fixed dofs, so loads on fixed dofs drop out. The raw product is symmetric up to
    solver error (Betti); symmetrising keeps the moment formulas and their gradient exact.
    """
    if F.shape != U.shape:
        raise ValueError(
            f"F and U must have the same shape, got {tuple(F.shape)}, {tuple(U.shape)}"
        )
    raw = F.flatten(1) @ U.flatten(1).T
    return 0.5 * (raw + raw.T)


def _direction_moments(G: torch.Tensor, case: Case) -> tuple[torch.Tensor, torch.Tensor]:
    """Exact mean and variance of c = a^T G_b a, a = L (cos t, sin t), t ~ N(theta0, sigma^2).

    With P = (g11 - g22) / 2 and Q = g12, c = L^2 ((g11 + g22) / 2 + P cos 2t + Q sin 2t), and
    2t ~ N(2 theta0, 4 sigma^2), so mean and variance follow from the first two moments of
    (cos 2t, sin 2t), which `direction_moments(2 theta0, 2 sigma)` gives exactly.
    """
    d = case.direction
    R = G.shape[0]
    pair = [d.ix, d.iy]
    if d.ix == d.iy or not all(0 <= i < R for i in pair):
        raise ValueError(f"case {case.name!r}: direction indices {pair} invalid for R = {R}")
    others = torch.ones(R, dtype=torch.bool)
    others[pair] = False
    block = ~others[:, None] & ~others[None, :]
    if case.mean[others].any() or case.cov[~block].any():
        raise ValueError(
            f"case {case.name!r}: a direction case may only load basis {pair}, but mean or cov "
            "has other nonzero entries"
        )
    g11, g22 = G[d.ix, d.ix], G[d.iy, d.iy]
    g12 = 0.5 * (G[d.ix, d.iy] + G[d.iy, d.ix])  # same gradient on both off-diagonal entries
    pq = torch.stack([0.5 * (g11 - g22), g12])
    m2, c2 = direction_moments(2 * d.theta0, 2 * d.sigma)
    m2, c2 = m2.to(dtype=G.dtype, device=G.device), c2.to(dtype=G.dtype, device=G.device)
    L2 = d.magnitude**2
    mean = L2 * (0.5 * (g11 + g22) + pq @ m2)
    var = L2**2 * (pq @ (c2 @ pq))
    return mean, var


def _scenario_moments(G: torch.Tensor, case: Case) -> tuple[torch.Tensor, torch.Tensor]:
    """Exact mean and variance of c over discrete scenarios: c_s = a_s^T G a_s,
    mean = sum_s p_s c_s, var = sum_s p_s (c_s - mean)^2 (= sum_s p_s c_s^2 - mean^2, written
    centred so that equal c_s give exactly 0 rather than a rounding residue of either sign)."""
    s = case.scenarios
    p = s.probs.to(dtype=G.dtype, device=G.device)
    a = s.coeffs.to(dtype=G.dtype, device=G.device)
    m = p @ a
    second = a.T @ (p[:, None] * a)
    scale = float(second.abs().max()) or 1.0
    cov = second - torch.outer(m, m)
    if not (
        torch.allclose(case.mean.to(m), m, rtol=1e-9, atol=1e-12 * scale**0.5)
        and torch.allclose(case.cov.to(m), cov, rtol=1e-9, atol=1e-12 * scale)
    ):
        raise ValueError(
            f"case {case.name!r}: mean or cov do not match its scenarios; build it with "
            "discrete_case"
        )
    c = torch.einsum("si,ij,sj->s", a, G, a)
    mean = p @ c
    var = p @ (c - mean) ** 2
    return mean, var


def case_moments(G: torch.Tensor, case: Case) -> tuple[torch.Tensor, torch.Tensor]:
    """Mean and variance of c = a^T G a over the case's coefficient distribution.

    Gaussian a ~ N(case.mean, case.cov): mean = m^T G m + tr(G S),
    var = 2 tr((G S)^2) + 4 m^T G S G m. If `case.direction` is set, the exact moments of the
    direction distribution instead (see `_direction_moments`); this assumes only the two
    direction coefficients are nonzero, and raises ValueError if mean or cov loads any other basis
    load. If `case.scenarios` is set, the exact moments over the scenarios
    (`_scenario_moments`). Differentiable in G.
    """
    R = G.shape[0]
    if G.shape != (R, R) or case.mean.shape != (R,) or case.cov.shape != (R, R):
        raise ValueError(
            f"case {case.name!r}: mean {tuple(case.mean.shape)} and cov {tuple(case.cov.shape)} "
            f"do not match the Gram matrix {tuple(G.shape)} of R = {R} basis loads"
        )
    if case.direction is not None:
        return _direction_moments(G, case)
    if case.scenarios is not None:
        return _scenario_moments(G, case)
    m = case.mean.to(dtype=G.dtype, device=G.device)
    S = case.cov.to(dtype=G.dtype, device=G.device)
    Gm = G @ m
    GS = G @ S
    mean = m @ Gm + torch.trace(GS)
    var = 2 * torch.trace(GS @ GS) + 4 * Gm @ (S @ Gm)
    return mean, var


class NotConverged(RuntimeError):
    """A solve behind a reported number missed its tolerance (no other failure is this)."""


def check_scales(scales: Sequence[float] | torch.Tensor, cases: list[Case]) -> list[float]:
    values = [float(s) for s in scales]
    if len(values) != len(cases):
        raise ValueError(f"{len(values)} scales for {len(cases)} cases; give one per case")
    for case, s in zip(cases, values, strict=True):
        if not (math.isfinite(s) and s > 0.0):
            raise ValueError(f"case {case.name!r}: scale must be finite and positive, got {s}")
    return values


def robust_objective(
    G: torch.Tensor,
    cases: list[Case],
    k: float,
    scales: Sequence[float] | torch.Tensor | None = None,
) -> torch.Tensor:
    """J = sum_c weight_c * (mean_c + k * sqrt(var_c + eps_c)) / scale_c, eps_c = 1e-12 * mean_c^2.

    `scales` (one positive number per case, e.g. `uniform_case_scales`) defaults to 1 for every
    case, the raw sum. eps keeps the std gradient finite at zero variance (deterministic cases);
    it adds a relative bias of k * 1e-6 to such a case. A floor at the dtype's smallest normal
    number covers a load-free case (mean 0).
    """
    values = None if scales is None else check_scales(scales, cases)
    tiny = torch.finfo(G.dtype).tiny
    J = torch.zeros((), dtype=G.dtype, device=G.device)
    for i, case in enumerate(cases):
        mean, var = case_moments(G, case)
        eps = (1e-12 * mean**2).clamp(min=tiny)
        term = case.weight * (mean + k * torch.sqrt(var + eps))
        J = J + (term if values is None else term / values[i])
    return J


def case_scales(G: torch.Tensor, cases: list[Case]) -> torch.Tensor:
    """(C,) float64 mean compliance of each case at Gram matrix G, the per-case scales of
    `robust_objective` for the design G was computed on. ValueError if a case's mean is not
    positive (a load-free case cannot be normalised)."""
    out = torch.stack([case_moments(G, c)[0].detach() for c in cases]).to(torch.float64).cpu()
    check_scales(out, cases)
    return out


def uniform_density(domain: Domain, volume_fraction: float) -> torch.Tensor:
    """(nx, ny, nz) float64 density: `volume_fraction` on design cells, 1 on solid, 0 on void."""
    rho = torch.zeros(domain.design.shape, dtype=torch.float64)
    rho[domain.design] = float(volume_fraction)
    rho[domain.solid] = 1.0
    return rho


def uniform_gram(
    domain: Domain,
    basis: LoadBasis,
    settings: RunSettings,
    volume_fraction: float,
    *,
    precond: str = "mg",
    tol: float = 1e-8,
    max_iter: int = 20000,
) -> torch.Tensor:
    """Gram matrix G (R, R) float64 of the uniform design that `uniform_case_scales` takes its
    scales from (see there), from one batched solve of all basis loads. It depends on neither
    the cases nor their direction sigma, so several case sets can share one solve
    (`case_scales(G, cases)`). RuntimeError if the solve does not converge."""
    if not 0.0 < float(volume_fraction) < 1.0:
        raise ValueError(f"volume_fraction must be in (0, 1), got {volume_fraction}")
    physics = physics_of(settings.material)
    F = basis.F
    rho = uniform_density(domain, volume_fraction).to(F.device)
    active = domain.active.to(F.device)
    if physics.coupled:
        sol = coupled_solve(physics, physics.fields(rho, active), basis, domain.h_mm, active,
                            tol=tol, max_iter=max_iter, precond=precond)  # fmt: skip
        if not sol.converged:
            raise RuntimeError(
                "uniform-design coupled solve did not converge (max rel. residual "
                f"{float(torch.cat([sol.thermal.rel_res, sol.elastic.rel_res]).max()):.2e} > tol "
                f"{tol}); the case scales would be wrong"
            )
        return gram(sol.F, sol.u)
    E = physics.coefficient(rho, active)  # 0 on void, as in the optimisation
    conv = (
        physics.convection_of(rho, domain.h_mm, active)
        if getattr(physics, "has_convection", False)
        else None
    )
    r = solve(E, F, basis.fixed, physics.ke, domain.h_mm, tol=tol, max_iter=max_iter,
              precond=precond, active=active, conv=conv)  # fmt: skip
    if not r.converged:
        raise RuntimeError(
            f"uniform-design solve did not converge (max rel. residual {float(r.rel_res.max()):.2e}"
            f" > tol {tol}); the case scales would be wrong"
        )
    return gram(F.to(torch.float64), r.u)


def uniform_case_scales(
    domain: Domain,
    basis: LoadBasis,
    cases: list[Case],
    settings: RunSettings,
    volume_fraction: float,
    *,
    precond: str = "mg",
    tol: float = 1e-8,
    max_iter: int = 20000,
) -> torch.Tensor:
    """Per-case scales c_c0 for `robust_objective`: each case's mean compliance on the uniform
    design (`uniform_density` at `volume_fraction`, SIMP with settings.material in its physics
    on the design cells, c0 on solid cells and c = 0 on void cells, as in the optimisation)
    under the same cases, from one batched solve of all basis loads. Returns (C,) float64 on
    the CPU.

    `volume_fraction` is explicit because it must be the fraction the run optimises at: for an
    equal-mass comparison that is the reference's achieved fraction
    (`design_volume_fraction(reference, domain)`), not the problem file's. The other arguments
    are an evaluator's own, so wiring it in is one call at construction, passing the result as
    `scales`. Recompute it when the cases or the settings change (e.g. a new direction sigma):
    the scales belong to the conditions. The scales are shared constants on both sides of a
    comparison, so their Emin design cells cannot bias a gain. RuntimeError if the solve does not
    converge (a body without supports never does: void carries nothing to ground).
    """
    G = uniform_gram(
        domain, basis, settings, volume_fraction, precond=precond, tol=tol, max_iter=max_iter
    )
    return case_scales(G, cases)


def void_removed_solve(
    material: torch.Tensor,
    domain: Domain,
    basis: LoadBasis,
    props: Material | ThermalMaterial | ThermoElasticMaterial,
    *,
    precond: str = "mg",
    tol: float = 1e-8,
    max_iter: int = 20000,
) -> tuple[torch.Tensor, SolveResult]:
    """Gram matrix G (R, R) float64 of a 0/1 design evaluated with the void removed, and the
    solve's result (iterations, residuals) for the record.

    `material` (nx, ny, nz) bool marks the filled cells; every solid cell is added and every
    void cell taken out. Those cells get the solid coefficient c0 of `props`' physics (E0 or k0),
    all others c = 0 and are inactive, so the nodes only they touch are fixed and no Emin (kmin)
    cell carries load or heat. This is how reported numbers are computed: at a low volume
    fraction the Emin 1e-4 filling of the rest of the domain is stiffer than a thin plate
    can be, so a design evaluated with it is judged partly on Emin.
    The solve runs in float64 (c0 included). ValueError for a non-bool or misshaped mask,
    RuntimeError if the solve does not converge. `void_removed_gram` and
    `trabec.topopt.optimize.evaluate_binary` both solve through here, so every reported number
    comes from one solve path. A coupled physics solves its temperatures on the same cells (void
    is insulating) and returns the elastic solve's result.
    """
    if material.dtype != torch.bool:
        raise ValueError(f"material must be a bool cell mask, got {material.dtype}")
    if tuple(material.shape) != tuple(domain.design.shape):
        raise ValueError(
            f"material shape {tuple(material.shape)} != domain shape {tuple(domain.design.shape)}"
        )
    physics = physics_of(props)
    F = basis.F.to(torch.float64)
    filled = (material.to(F.device) | domain.solid.to(F.device)) & ~domain.void.to(F.device)
    if physics.coupled:
        sol = coupled_solve(physics, physics.solid_fields(filled), basis.to(F.device, F.dtype),
                            domain.h_mm, filled, tol=tol, max_iter=max_iter,
                            precond=precond)  # fmt: skip
        if not sol.converged:
            raise NotConverged(
                "void-removed coupled solve did not converge (max rel. residual thermal "
                f"{float(sol.thermal.rel_res.max()):.2e}, elastic "
                f"{float(sol.elastic.rel_res.max()):.2e} > tol {tol})"
            )
        return gram(sol.F, sol.u), sol.elastic
    # float64 from the start: torch.where on two Python scalars would round c0 through the
    # default dtype (float32; k0 0.167 by -2.6e-8, more than the solve tolerance)
    c0 = torch.tensor(physics.c0, dtype=torch.float64, device=F.device)
    E = torch.where(filled, c0, torch.zeros((), dtype=torch.float64, device=F.device))
    conv = (
        physics.convection_of(filled.to(torch.float64), domain.h_mm, filled)
        if getattr(physics, "has_convection", False)
        else None
    )
    r = solve(E, F, basis.fixed.to(F.device), physics.ke.to(F.device), domain.h_mm,
              tol=tol, max_iter=max_iter, precond=precond, active=filled, conv=conv)  # fmt: skip
    if not r.converged:
        raise NotConverged(
            f"void-removed solve did not converge (max rel. residual {float(r.rel_res.max()):.2e}"
            f" > tol {tol}, iters {int(r.iters.max())})"
        )
    return gram(F, r.u), r


def void_removed_gram(
    material: torch.Tensor,
    domain: Domain,
    basis: LoadBasis,
    props: Material | ThermalMaterial | ThermoElasticMaterial,
    *,
    precond: str = "mg",
    tol: float = 1e-8,
    max_iter: int = 20000,
) -> torch.Tensor:
    """Gram matrix G (R, R) float64 of a 0/1 design evaluated with the void removed: the G of
    `void_removed_solve` (see there)."""
    G, _ = void_removed_solve(
        material, domain, basis, props, precond=precond, tol=tol, max_iter=max_iter
    )
    return G


def gram_weights(
    G: torch.Tensor,
    cases: list[Case],
    k: float,
    scales: Sequence[float] | torch.Tensor | None = None,
) -> tuple[torch.Tensor, torch.Tensor]:
    """(J, W): the robust objective at G and W = dJ/dG symmetrised (autograd on the (R, R) matrix;
    only the symmetric part couples to the symmetric cross energies)."""
    Gv = G.detach().clone().requires_grad_(True)
    with torch.enable_grad():
        J = robust_objective(Gv, cases, k, scales)
        (W,) = torch.autograd.grad(J, Gv)
    return J.detach(), 0.5 * (W + W.T)


def objective_and_sensitivity(
    G: torch.Tensor,
    U: torch.Tensor,
    cases: list[Case],
    k: float,
    dE_drho: torch.Tensor,
    ke: torch.Tensor,
    h: float,
    scales: Sequence[float] | torch.Tensor | None = None,
    extra_sens=None,
) -> tuple[torch.Tensor, torch.Tensor]:
    """Robust objective J and dJ/drho (nx, ny, nz) for basis solutions U (R, d, nx+1, ny+1, nz+1).

    `scales` as in `robust_objective` (fixed numbers: they do not depend on rho). W = dJ/dG comes
    from autograd on the small (R, R) matrix. Then
    dJ/drho_e = -dE_drho_e * sum_ij W_ij * cross_energy(U_i, U_j)_e, evaluated by bilinearity as
    R energies of (U_i, V_i) with V_i = sum_j W_ij U_j, so no R^2 fields are formed. When
    `extra_sens` is provided, it receives `(U, V)` and returns an additive term for `dJ/drho_e`
    (e.g. `-convection_sensitivity` for design-dependent surface convection).
    """
    R = G.shape[0]
    if U.shape[0] != R or U.ndim != 5:
        raise ValueError(f"U must be ({R}, d, nx+1, ny+1, nz+1), got {tuple(U.shape)}")
    if tuple(dE_drho.shape) != tuple(s - 1 for s in U.shape[2:]):
        raise ValueError(
            f"dE_drho {tuple(dE_drho.shape)} does not match the element grid of U {tuple(U.shape)}"
        )
    J, W = gram_weights(G, cases, k, scales)
    V = torch.einsum("ij,j...->i...", W.to(U.dtype), U)
    energy = torch.zeros(dE_drho.shape, dtype=U.dtype, device=U.device)
    for i in range(R):
        energy = energy + cross_energy(U[i], V[i], ke, h)
    dJ = -dE_drho.to(U.dtype) * energy
    if extra_sens is not None:
        dJ = dJ + extra_sens(U, V)
    return J.detach(), dJ
