"""The engine's check of the heat an agent wrote into a scene.

A heat input of the wrong size passes every rule of the format: 2 W into a small plastic bracket
looks plain and heats it by hundreds of kelvin. `temperature_rise` estimates the finished part by a
conduction solve with the material the constraint allows spread evenly over the free cells. A full
block would hide the problem: the wall bracket at 20 % volume, heated at its lug, rises 30 K as a
full block, 108 K by this estimate and 95 K as an optimised shape. A large rise goes back to the
agent once with the number (`HeatCheck`); if the agent keeps it, it stays in the file as a warning
for the person confirming.
"""

from __future__ import annotations

import torch

from trabec.fem.solve import solve
from trabec.problem.scene import SceneBuild, SceneError

RISE_K = 50.0  # from here on the agent is asked again; ordinary printed plastics soften near it


def temperature_rise(build: SceneBuild) -> dict[str, float]:
    """{case: K}: the estimated largest temperature change of the part against its cooled supports
    (or, thermo-elastic, its stress-free state), over the case's mean and scenarios. Empty for a
    scene without heat."""
    p = build.problem
    basis, material, domain = p.basis, p.settings.material, p.domain
    if build.physics == "conduction":
        from trabec.physics.conduction import Conduction

        conduction, Q, fixed, offset = Conduction(material), basis.F, basis.fixed, None
    elif basis.thermal is not None:
        from trabec.physics.thermoelastic import ThermoElastic

        th = basis.thermal
        conduction, Q, fixed, offset = (
            ThermoElastic(material).conduction, th.Q, th.fixed, th.offset.to(torch.float64)
        )  # fmt: skip
    else:
        return {}
    spread = p.settings.volume_fraction * conduction.c0
    k = torch.where(domain.solid, conduction.c0, torch.where(domain.design, spread, 0.0))
    k = k.to(torch.float64)
    heated = Q.flatten(1).ne(0).any(1)
    T = torch.zeros_like(Q, dtype=torch.float64)
    if heated.any():
        r = solve(k, Q[heated].to(torch.float64), fixed, conduction.ke, domain.h_mm, tol=1e-4,
                  max_iter=20000, precond="mg", active=domain.active)  # fmt: skip
        if not r.converged:
            raise ArithmeticError("the temperature check did not converge")
        T[heated] = r.u.to(torch.float64)
    if offset is not None:
        T = T + offset.view(-1, 1, 1, 1, 1)
    out = {}
    for case in p.cases:
        rows = [case.mean] if case.scenarios is None else list(case.scenarios.coeffs)
        worst = max(float(torch.einsum("r,r...->...", a, T).abs().max()) for a in rows)
        if worst > 0:
            out[case.name] = worst
    return out


class HeatCheck:
    """`lines(build)`: the temperature lines for the file. The first scene that heats a case by
    more than RISE_K, and more than the scene being edited does (`before`), is refused once."""

    def __init__(self, before: SceneBuild | None = None):
        self.before = {} if before is None else temperature_rise(before)
        self.asked = False

    def lines(self, build: SceneBuild) -> tuple[list[str], list[str]]:
        """(facts, warnings)"""
        rise = temperature_rise(build)
        facts = [f"temperature of case {c}: about {v:.0f} K of change (estimate)" for c, v in
                 rise.items()]  # fmt: skip
        hot = {c: v for c, v in rise.items() if v > RISE_K}
        new = {c: v for c, v in hot.items() if v > 1.01 * self.before.get(c, 0.0)}
        if new and not self.asked:
            self.asked = True
            found = ", ".join(f"case {c} by about {v:.0f} K" for c, v in new.items())
            raise SceneError(
                "loads",
                "with the material the constraint allows, the heat changes the temperature of "
                f"{found} (estimate). "
                "Compare that with what this material withstands (where it softens or melts) and "
                "with what the instruction describes. If you chose the heat, the conductivity or "
                "what is cooled, correct it. If the instruction itself gives these values, keep "
                "them and say in `assumed` how hot the part gets and whether the material can "
                "take it",
            )
        return facts, [
            f"case {c} changes the part's temperature by about {v:.0f} K (estimate); check that "
            "the material withstands it"
            for c, v in hot.items()
        ]
