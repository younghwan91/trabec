"""The physics seam: what a linear, self-adjoint field problem on the hex8 voxel grid supplies.

Every physics here solves K(rho) u = f on the voxel grid with K = sum_e c(rho_e) * h * ke: a
per-cell coefficient c (a modulus, a conductivity) interpolated from the density by SIMP, one
unit element matrix ke of size (8 d, 8 d) for d dofs per node, right-hand sides F of shape
(R, d, nx+1, ny+1, nz+1) and Dirichlet nodes `fixed` where u = 0 (both from the problem's
`LoadBasis`). The solver, the multigrid and the robust objective only ever see (c, ke, F,
fixed), so they are shared; a physics is a subclass that fixes d, ke and the interpolation.

Self-adjoint: the compliance c = f^T u is its own adjoint (the adjoint field is u), so for every
physics here dc/drho_e = -c'(rho_e) * h * u_e^T ke u_e, and `trabec.topopt.robust` builds the
robust objective's sensitivity from that one form.

A coupled physics (`coupled = True`, `trabec.physics.thermoelastic`) has design-dependent loads:
the evaluators then get the loads and states from its own solve and add its load terms to the
sensitivity; everything downstream of the Gram matrix is shared all the same.
"""

from __future__ import annotations

from typing import ClassVar

import torch

from trabec.fem.operator import apply_K, dofs_per_node, solver_fixed_nodes
from trabec.topopt.density import simp


class Physics:
    """One physics: dofs per node, element matrix, SIMP interpolation, shapes and residual."""

    name: ClassVar[str]
    dofs: ClassVar[int]  # per node
    state: ClassVar[str]  # what u is, with its unit
    load: ClassVar[str]  # what F is, with its unit
    coupled: ClassVar[bool] = False  # loads depend on the design (see the module docstring)

    def __init__(self, c0: float, cmin: float, penal: float, ke: torch.Tensor):
        if dofs_per_node(ke) != self.dofs:
            raise ValueError(f"{self.name}: ke {tuple(ke.shape)} is not for {self.dofs} dof(s)")
        self.c0, self.cmin, self.penal = float(c0), float(cmin), float(penal)
        self._ke = ke.to(torch.float64)

    @property
    def ke(self) -> torch.Tensor:
        """(8 d, 8 d) float64 element matrix for unit coefficient and unit edge; K_e = c h ke."""
        return self._ke

    def coefficient(self, rho: torch.Tensor, active: torch.Tensor | None = None) -> torch.Tensor:
        """SIMP c(rho) = cmin + rho^p (c0 - cmin) per cell, and 0 outside `active` if given.

        Pass the cell mask `active` that goes to `solve` (a domain's design | solid): its cells
        take SIMP (cmin keeps an empty design cell well-posed; a solid cell, rho = 1, gets c0),
        every other cell 0. The solver fixes the nodes only inactive cells touch, so cmin on an
        inactive cell would tie its free neighbours to ground; `solve` refuses that field.
        """
        c = simp(rho, self.c0, self.cmin, self.penal)
        if active is None:
            return c
        return torch.where(active.to(c.device), c, torch.zeros((), dtype=c.dtype, device=c.device))

    def coefficient_derivative(self, rho: torch.Tensor) -> torch.Tensor:
        """dc / drho = p rho^(p-1) (c0 - cmin) per cell."""
        return self.penal * rho ** (self.penal - 1) * (self.c0 - self.cmin)

    def field_shape(self, R: int, cells: tuple[int, ...]) -> tuple[int, ...]:
        """Shape of R nodal fields (loads or states) on a grid of `cells`."""
        return (R, self.dofs, *(n + 1 for n in cells))

    def check_loads(self, F: torch.Tensor, cells: tuple[int, ...]) -> None:
        """ValueError unless F has this physics' nodal shape (R, d, nx+1, ny+1, nz+1)."""
        if F.ndim != 5 or tuple(F.shape) != self.field_shape(F.shape[0], tuple(cells)):
            raise ValueError(
                f"{self.name}: loads must be {self.field_shape(F.shape[0], tuple(cells))} "
                f"({self.load}), got {tuple(F.shape)}"
            )

    def check_basis(self, basis, cells: tuple[int, ...]) -> None:
        """ValueError unless `basis` (a `LoadBasis`) fits this physics: its loads' shape, and no
        thermal loads (only a coupled physics uses them; ignoring them would drop a load)."""
        self.check_loads(basis.F, cells)
        if getattr(basis, "thermal", None) is not None:
            raise ValueError(f"{self.name}: the basis has thermal loads, which it would ignore")

    def _system(self, rho, F, fixed, h, active):
        """(c, all fixed nodes, b) of K(rho) u = b as `solve` sets it up, in float64."""
        c = self.coefficient(rho.to(torch.float64), active)
        all_fixed, _ = solver_fixed_nodes(c, self.ke, h, fixed, active)
        F64 = F.to(device=c.device, dtype=torch.float64)
        return c, all_fixed, torch.where(all_fixed, torch.zeros((), dtype=torch.float64), F64)

    def residual(
        self,
        rho: torch.Tensor,
        u: torch.Tensor,
        F: torch.Tensor,
        fixed: torch.Tensor,
        h: float,
        active: torch.Tensor | None = None,
    ) -> torch.Tensor:
        """Discrete residual b - K(rho) u (R, d, N...) in float64, the one `solve` iterates on.

        b is F with the fixed dofs zeroed, and K is the identity on fixed dofs, so the residual
        there is -u: a state that breaks a Dirichlet condition counts against it. The fixed dofs
        are those `solve` uses (`solver_fixed_nodes`: the caller's, plus nodes no `active` cell
        or no stiffness touches). This is the check for a predicted state field (a surrogate's
        u) against this physics.
        """
        c, all_fixed, b = self._system(rho, F, fixed, h, active)
        return b - apply_K(u.to(torch.float64), c, self.ke, h, all_fixed)

    def relative_residual(
        self,
        rho: torch.Tensor,
        u: torch.Tensor,
        F: torch.Tensor,
        fixed: torch.Tensor,
        h: float,
        active: torch.Tensor | None = None,
    ) -> torch.Tensor:
        """(R,) ||b - K u|| / ||b||, as `SolveResult.rel_res` defines it, so a solve's own u
        gives back its rel_res; a row with b = 0 gives the absolute ||K u|| instead."""
        c, all_fixed, b = self._system(rho, F, fixed, h, active)
        r = b - apply_K(u.to(torch.float64), c, self.ke, h, all_fixed)
        rn, bn = r.flatten(1).norm(dim=1), b.flatten(1).norm(dim=1)
        return rn / torch.where(bn > 0, bn, torch.ones_like(bn))
