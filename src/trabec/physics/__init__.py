"""Physics on the hex8 voxel grid (`trabec.physics.base`): elasticity, heat conduction and
one-way thermo-elasticity (`trabec.physics.thermoelastic`).

The material type of a problem's `RunSettings` selects the physics (`physics_of`), so the
solver, the robust objective and the evaluators stay the same for every physics.
"""

from __future__ import annotations

from trabec.physics.base import Physics
from trabec.physics.conduction import Conduction
from trabec.physics.elasticity import Elasticity
from trabec.physics.thermoelastic import ThermoElastic
from trabec.problem.spec import Material, ThermalMaterial, ThermoElasticMaterial

__all__ = ["Conduction", "Elasticity", "Physics", "ThermoElastic", "physics_of"]


def physics_of(material: Material | ThermalMaterial | ThermoElasticMaterial) -> Physics:
    """The physics a material belongs to; TypeError for anything else."""
    if isinstance(material, Material):
        return Elasticity(material)
    if isinstance(material, ThermalMaterial):
        return Conduction(material)
    if isinstance(material, ThermoElasticMaterial):
        return ThermoElastic(material)
    raise TypeError(f"no physics for material {type(material).__name__}")
