"""Steady heat conduction (scalar Poisson): 1 dof per node (temperature), SIMP on conductivity.

-div(k grad T) = q with T = 0 on the Dirichlet nodes (a cooled face or patch) and no flux
elsewhere. Units mm, W, K: k in W / (mm K), nodal loads F in W (a surface flux q in W / mm^2 gives
q h^2 / 4 to each corner of a loaded cell face, a volume source 1 / 8 of the cell's power to each
node), T in K above the cooled boundary. The thermal compliance c = F^T T (W K) is the mean
temperature weighted by the heat input; minimising it is the usual conduction design objective.
"""

from __future__ import annotations

from trabec.fem.element import hex8_conduction_ke
from trabec.physics.base import Physics
from trabec.problem.spec import ThermalMaterial


class Conduction(Physics):
    """K T = f with k(rho) = kmin + rho^p (k0 - kmin); thermal compliance f^T T in W K."""

    name = "conduction"
    dofs = 1
    state = "temperature above the cooled boundary (K)"
    load = "nodal heat input (W)"

    def __init__(self, material: ThermalMaterial):
        super().__init__(material.k0, material.kmin, material.penal, hex8_conduction_ke())
        self.material = material
