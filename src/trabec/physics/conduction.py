"""Steady heat conduction (scalar Poisson): 1 dof per node (temperature), SIMP on conductivity.

-div(k grad T) = q with T = 0 on the Dirichlet nodes (a cooled face or patch) and no flux
elsewhere. Units mm, W, K: k in W / (mm K), nodal loads F in W (a surface flux q in W / mm^2 gives
q h^2 / 4 to each corner of a loaded cell face, a volume source 1 / 8 of the cell's power to each
node), T in K above the cooled boundary. The thermal compliance c = F^T T (W K) is the mean
temperature weighted by the heat input; minimising it is the usual conduction design objective.
"""

from __future__ import annotations

import torch

from trabec.fem.element import hex8_conduction_ke
from trabec.fem.operator import apply_K, solver_fixed_nodes
from trabec.physics.base import Physics
from trabec.physics.convection import FaceConvection, convection_sensitivity, face_convection
from trabec.problem.spec import ThermalMaterial


class Conduction(Physics):
    """K T = f with k(rho) = kmin + rho^p (k0 - kmin); thermal compliance f^T T in W K.

    When `material.h_conv > 0`, adds design-dependent surface convection (Robin BC) on exposed
    solid-void faces (`trabec.physics.convection`).
    """

    name = "conduction"
    dofs = 1
    state = "temperature above the cooled boundary (K)"
    load = "nodal heat input (W)"

    def __init__(self, material: ThermalMaterial):
        super().__init__(material.k0, material.kmin, material.penal, hex8_conduction_ke())
        self.material = material

    @property
    def has_convection(self) -> bool:
        return self.material.h_conv > 0.0

    def convection_of(
        self, rho: torch.Tensor, h: float, active: torch.Tensor | None = None
    ) -> FaceConvection | None:
        """Surface convection weights for `rho`, or None when `h_conv == 0`."""
        if not self.has_convection:
            return None
        return face_convection(
            rho,
            self.material.h_conv,
            h,
            exterior=self.material.conv_exterior,
            active=active,
        )

    def convection_sensitivity(
        self,
        U: torch.Tensor,
        V: torch.Tensor,
        rho: torch.Tensor,
        h: float,
        active: torch.Tensor | None = None,
    ) -> torch.Tensor | None:
        """Per-cell d(sum_i U_i^T K_conv(rho) V_i) / drho_e, or None when `h_conv == 0`."""
        if not self.has_convection:
            return None
        return convection_sensitivity(
            U,
            V,
            rho,
            self.material.h_conv,
            h,
            exterior=self.material.conv_exterior,
            active=active,
        )

    def _system_conv(self, rho, F, fixed, h, active):
        c = self.coefficient(rho.to(torch.float64), active)
        conv = self.convection_of(rho.to(torch.float64), h, active)
        all_fixed, _ = solver_fixed_nodes(c, self.ke, h, fixed, active, conv=conv)
        F64 = F.to(device=c.device, dtype=torch.float64)
        return c, conv, all_fixed, torch.where(all_fixed, torch.zeros((), dtype=torch.float64), F64)

    def residual(
        self,
        rho: torch.Tensor,
        u: torch.Tensor,
        F: torch.Tensor,
        fixed: torch.Tensor,
        h: float,
        active: torch.Tensor | None = None,
    ) -> torch.Tensor:
        if not self.has_convection:
            return super().residual(rho, u, F, fixed, h, active)
        c, conv, all_fixed, b = self._system_conv(rho, F, fixed, h, active)
        return b - apply_K(u.to(torch.float64), c, self.ke, h, all_fixed, conv=conv)

    def relative_residual(
        self,
        rho: torch.Tensor,
        u: torch.Tensor,
        F: torch.Tensor,
        fixed: torch.Tensor,
        h: float,
        active: torch.Tensor | None = None,
    ) -> torch.Tensor:
        if not self.has_convection:
            return super().relative_residual(rho, u, F, fixed, h, active)
        c, conv, all_fixed, b = self._system_conv(rho, F, fixed, h, active)
        r = b - apply_K(u.to(torch.float64), c, self.ke, h, all_fixed, conv=conv)
        rn, bn = r.flatten(1).norm(dim=1), b.flatten(1).norm(dim=1)
        return rn / torch.where(bn > 0, bn, torch.ones_like(bn))
