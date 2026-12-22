"""One-way thermo-elasticity: steady conduction for the temperature, then elasticity with the
thermal strain alpha (T - T_ref) as an extra, design-dependent load.

For basis load i (`LoadBasis` with `ThermalLoads`): K_t(rho) theta_i = Q_i with theta = 0 on the
cooled nodes, dT_i = theta_i + offset_i, and K(rho) u_i = f_i = F_i + L(beta) dT_i, where
L(beta) dT assembles beta_e h^2 C dT_e (`hex8_thermal_coupling`). Three SIMP fields of rho: the
modulus E, the conductivity k and the thermal stress coefficient beta = E alpha (exponent
`beta_penal`; the default equals E's, i.e. alpha independent of rho). Units mm, N, MPa, W, K.

Everything is linear in the basis coefficients, so a case's load is sum_i a_i f_i and the Gram
matrix G_ij = f_i^T u_j (symmetric) carries the robust objective as for the uncoupled physics.
Its sensitivity has, besides the stiffness term -E' h u^T ke v, a beta term and a conductivity
term through the temperature, the latter by one batched adjoint conduction solve
(`coupled_sensitivity`). Units of the compliance: N mm.
"""

from __future__ import annotations

from dataclasses import dataclass

import torch

from trabec.fem.element import (
    LOCAL_OFFSETS,
    hex8_centre_strain,
    hex8_ke,
    hex8_thermal_coupling,
    unit_elasticity_matrix,
)
from trabec.fem.operator import cross_energy
from trabec.fem.solve import SolveResult, solve
from trabec.physics.base import Physics
from trabec.physics.conduction import Conduction
from trabec.problem.spec import ThermoElasticMaterial
from trabec.topopt.density import simp


@dataclass(frozen=True)
class Fields:
    """Per-cell coefficients (nx, ny, nz) float64: modulus E, conductivity k, beta = E alpha."""

    E: torch.Tensor
    k: torch.Tensor
    beta: torch.Tensor


def _corners(x: torch.Tensor) -> torch.Tensor:
    """(..., 8, d, nx, ny, nz) absolute nodal values of each element's 8 nodes (local order)."""
    n = tuple(s - 1 for s in x.shape[-3:])
    return torch.stack(
        [x[..., i : i + n[0], j : j + n[1], k : k + n[2]] for i, j, k in LOCAL_OFFSETS], dim=-5
    )


def _scatter(fe: torch.Tensor) -> torch.Tensor:
    """Nodal sums (..., d, nx+1, ny+1, nz+1) of element values fe (..., 8, d, nx, ny, nz)."""
    n = fe.shape[-3:]
    out = fe.new_zeros(*fe.shape[:-5], fe.shape[-4], *(s + 1 for s in n))
    for a, (i, j, k) in enumerate(LOCAL_OFFSETS):
        out[..., i : i + n[0], j : j + n[1], k : k + n[2]] += fe[..., a, :, :, :, :]
    return out


class ThermoElastic(Physics):
    """Elasticity (3 dofs, SIMP on E) loaded by the thermal strain of a conduction solve."""

    name = "thermoelastic"
    dofs = 3
    state = "displacement (mm)"
    load = "nodal force (N)"
    coupled = True

    def __init__(self, material: ThermoElasticMaterial):
        super().__init__(material.E0, material.Emin, material.penal, hex8_ke(material.nu))
        self.material = material
        self.conduction = Conduction(material.thermal)
        self.beta0 = material.E0 * material.alpha  # MPa / K
        self.beta_min = material.emin_ratio * self.beta0
        self.beta_penal = float(material.beta_penal)
        self.C = hex8_thermal_coupling(material.nu)  # (24, 8) float64

    # interpolation

    def thermal_stress_coefficient(
        self, rho: torch.Tensor, active: torch.Tensor | None = None
    ) -> torch.Tensor:
        """beta(rho) = beta_min + rho^q (beta0 - beta_min), 0 outside `active` if given."""
        b = simp(rho, self.beta0, self.beta_min, self.beta_penal)
        if active is None:
            return b
        return torch.where(active.to(b.device), b, torch.zeros((), dtype=b.dtype, device=b.device))

    def thermal_stress_coefficient_derivative(self, rho: torch.Tensor) -> torch.Tensor:
        return self.beta_penal * rho ** (self.beta_penal - 1) * (self.beta0 - self.beta_min)

    def fields(self, rho: torch.Tensor, active: torch.Tensor | None = None) -> Fields:
        """The optimisation's SIMP fields of rho (float64), 0 outside `active`."""
        rho = rho.to(torch.float64)
        return Fields(
            self.coefficient(rho, active),
            self.conduction.coefficient(rho, active),
            self.thermal_stress_coefficient(rho, active),
        )

    def solid_fields(self, filled: torch.Tensor) -> Fields:
        """Exactly E0, k0 and beta0 on the `filled` cells and 0 elsewhere (void removed), built in
        float64 so that no coefficient is rounded through the default dtype."""

        def on(c0: float) -> torch.Tensor:
            v = torch.tensor(c0, dtype=torch.float64, device=filled.device)
            return torch.where(filled, v, torch.zeros((), dtype=torch.float64, device=v.device))

        return Fields(on(self.c0), on(self.conduction.c0), on(self.beta0))

    # loads

    def check_basis(self, basis, cells: tuple[int, ...]) -> None:
        """ValueError unless the basis has 3-dof forces and matching `ThermalLoads`."""
        self.check_loads(basis.F, cells)
        th = basis.thermal
        if th is None:
            raise ValueError("thermoelastic: the basis needs thermal loads (LoadBasis.thermal)")
        R = basis.F.shape[0]
        if tuple(th.Q.shape) != self.conduction.field_shape(R, tuple(cells)):
            raise ValueError(
                f"thermoelastic: heat inputs must be {self.conduction.field_shape(R, tuple(cells))}"
                f", got {tuple(th.Q.shape)}"
            )
        if tuple(th.fixed.shape) != tuple(basis.fixed.shape) or th.fixed.dtype != torch.bool:
            raise ValueError("thermoelastic: thermal.fixed must be a bool node mask like fixed")
        if tuple(th.offset.shape) != (R,):
            raise ValueError(f"thermoelastic: offset must be ({R},), got {tuple(th.offset.shape)}")
        if not (torch.isfinite(th.Q).all() and torch.isfinite(th.offset).all()):
            raise ValueError("thermoelastic: heat inputs and offsets must be finite")

    def thermal_load(self, beta: torch.Tensor, dT: torch.Tensor, h: float) -> torch.Tensor:
        """(R, 3, N...) consistent nodal forces of the temperature changes dT (R, 1, N...)."""
        Te = _corners(dT)[..., 0, :, :, :]  # (R, 8, nx, ny, nz)
        C = self.C.to(dtype=dT.dtype, device=dT.device)
        fe = torch.einsum("pa,ra...->rp...", C, Te) * (beta.to(dT) * h * h)
        return _scatter(fe.reshape(fe.shape[0], 8, 3, *fe.shape[2:]))

    def thermal_adjoint_load(self, beta: torch.Tensor, V: torch.Tensor, h: float) -> torch.Tensor:
        """(R, 1, N...) L(beta)^T V for displacement-like fields V (R, 3, N...)."""
        Ve = _corners(V)  # (R, 8, 3, nx, ny, nz)
        Ve = Ve.reshape(Ve.shape[0], 24, *Ve.shape[3:])
        C = self.C.to(dtype=V.dtype, device=V.device)
        pe = torch.einsum("pa,rp...->ra...", C, Ve) * (beta.to(V) * h * h)
        return _scatter(pe.unsqueeze(2))

    def residual(self, *args, **kwargs):
        raise NotImplementedError("thermoelastic: a coupled state residual is out of scope")

    relative_residual = residual


@dataclass
class CoupledSolution:
    """Loads and states of every basis load, all float64 on the solve's device."""

    F: torch.Tensor  # (R, 3, N...) f_i = F_i + L(beta) dT_i
    u: torch.Tensor  # (R, 3, N...)
    theta: torch.Tensor  # (R, 1, N...) solved temperature rise above the cooled nodes
    dT: torch.Tensor  # (R, 1, N...) theta + offset
    elastic: SolveResult
    thermal: SolveResult

    @property
    def converged(self) -> bool:
        return self.elastic.converged and self.thermal.converged


def coupled_solve(
    physics: ThermoElastic,
    fields: Fields,
    basis,
    h: float,
    active: torch.Tensor | None,
    *,
    tol: float,
    max_iter: int,
    precond: str,
    dtype: torch.dtype = torch.float64,
    x0: torch.Tensor | None = None,
    theta0: torch.Tensor | None = None,
) -> CoupledSolution:
    """Conduction for every basis load's heat input, then elasticity under F + thermal load.

    Both solves are `trabec.fem.solve.solve` in `dtype` work precision with the same tol,
    max_iter, precond and active cells; x0 and theta0 warm-start them. Check `converged`.
    """
    th = basis.thermal
    dev = basis.F.device
    Q = th.Q.to(device=dev, dtype=dtype)
    t = solve(fields.k, Q, th.fixed, physics.conduction.ke, h, x0=theta0, tol=tol,
              max_iter=max_iter, precond=precond, active=active)  # fmt: skip
    dT = t.u + th.offset.to(device=dev, dtype=torch.float64).view(-1, 1, 1, 1, 1)
    F = basis.F.to(torch.float64) + physics.thermal_load(fields.beta.to(dev), dT, h)
    r = solve(fields.E, F.to(dtype), basis.fixed, physics.ke, h, x0=x0, tol=tol,
              max_iter=max_iter, precond=precond, active=active)  # fmt: skip
    return CoupledSolution(F=F, u=r.u, theta=t.u, dT=dT, elastic=r, thermal=t)


@dataclass
class CoupledSensitivity:
    dJ: torch.Tensor  # (nx, ny, nz) float64
    parts: dict[str, torch.Tensor]  # "stiffness", "beta", "conductivity", summing to dJ
    adjoint: SolveResult | None  # the adjoint conduction solve (None: no heat input)


def coupled_sensitivity(
    physics: ThermoElastic,
    rho: torch.Tensor,
    sol: CoupledSolution,
    W: torch.Tensor,
    basis,
    h: float,
    active: torch.Tensor | None,
    fields: Fields,
    *,
    tol: float,
    max_iter: int,
    precond: str,
    dtype: torch.dtype = torch.float64,
    lam0: torch.Tensor | None = None,
) -> CoupledSensitivity:
    """dJ/drho for J(G), G_ij = f_i^T u_j, given W = dJ/dG (R, R) symmetric.

    With V_i = sum_j W_ij u_j and the adjoint temperatures K_t lambda_i = L(beta)^T V_i
    (lambda = 0 on the cooled nodes):
    dJ/drho_e = -E'_e h sum_i u_ie^T ke V_ie + 2 beta'_e h^2 sum_i V_ie^T C dT_ie
                - 2 k'_e h sum_i lambda_ie^T ke_t theta_ie.
    The adjoint solve runs only for basis loads with a heat input (theta = 0 for the others);
    lam0 warm-starts it.
    """
    rho = rho.to(torch.float64)
    U = sol.u
    R = U.shape[0]
    V = torch.einsum("ij,j...->i...", W.to(U), U)
    n = tuple(rho.shape)
    stiff = torch.zeros(n, dtype=torch.float64, device=U.device)
    for i in range(R):
        stiff = stiff + cross_energy(U[i], V[i], physics.ke, h)
    stiff = -physics.coefficient_derivative(rho).to(U) * stiff
    Te = _corners(sol.dT)[..., 0, :, :, :]  # (R, 8, n)
    Ve = _corners(V).reshape(R, 24, *n)
    C = physics.C.to(U)
    beta_energy = torch.einsum("rp...,pa,ra...->...", Ve, C, Te)
    beta_term = 2 * h * h * physics.thermal_stress_coefficient_derivative(rho).to(U) * beta_energy
    heated = basis.thermal.Q.to(U.device).flatten(1).ne(0).any(dim=1)  # (R,)
    cond = torch.zeros(n, dtype=torch.float64, device=U.device)
    adjoint = None
    if bool(heated.any()):
        P = physics.thermal_adjoint_load(fields.beta.to(U.device), V, h)
        P = torch.where(heated.view(-1, 1, 1, 1, 1), P, torch.zeros((), dtype=P.dtype))
        adjoint = solve(fields.k, P.to(dtype), basis.thermal.fixed, physics.conduction.ke, h,
                        x0=lam0, tol=tol, max_iter=max_iter, precond=precond,
                        active=active)  # fmt: skip
        for i in heated.nonzero().squeeze(1).tolist():
            cond = cond + cross_energy(adjoint.u[i], sol.theta[i], physics.conduction.ke, h)
        cond = -2 * physics.conduction.coefficient_derivative(rho).to(U) * cond
    parts = {"stiffness": stiff, "beta": beta_term, "conductivity": cond}
    return CoupledSensitivity(stiff + beta_term + cond, parts, adjoint)


def centre_stress(
    physics: ThermoElastic, fields: Fields, u: torch.Tensor, dT: torch.Tensor, h: float
) -> torch.Tensor:
    """(6, nx, ny, nz) stress (MPa; xx, yy, zz, xy, yz, xz) at each cell centre for one
    displacement field u (3, N...) and temperature change dT (1, N...):
    sigma = D (E B u_e / h - beta dT_centre m), with D for unit modulus."""
    n = tuple(s - 1 for s in u.shape[-3:])
    D = unit_elasticity_matrix(physics.material.nu).to(u)
    B = hex8_centre_strain().to(u)
    ue = _corners(u).reshape(24, *n)
    strain = torch.einsum("sp,p...->s...", B, ue) / h * fields.E.to(u)
    T_centre = _corners(dT)[:, 0].mean(dim=0)  # trilinear value at the centre
    m = torch.tensor([1.0, 1, 1, 0, 0, 0], dtype=u.dtype, device=u.device).view(6, 1, 1, 1)
    return torch.einsum("st,t...->s...", D, strain - m * (fields.beta.to(u) * T_centre))
