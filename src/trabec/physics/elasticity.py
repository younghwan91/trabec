"""Linear elasticity: 3 dofs per node (displacement), SIMP on Young's modulus."""

from __future__ import annotations

from trabec.fem.element import hex8_ke
from trabec.physics.base import Physics
from trabec.problem.spec import Material


class Elasticity(Physics):
    """K u = f with E(rho) = Emin + rho^p (E0 - Emin); compliance f^T u in N mm."""

    name = "elasticity"
    dofs = 3
    state = "displacement (mm)"
    load = "nodal force (N)"

    def __init__(self, material: Material):
        super().__init__(material.E0, material.Emin, material.penal, hex8_ke(material.nu))
        self.material = material
