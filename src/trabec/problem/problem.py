"""A complete optimisation problem: domain, loads, cases, anchors and optional extras."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import torch

from trabec.physics import physics_of
from trabec.problem.domain import Domain
from trabec.problem.loads import LoadBasis, nodes_of
from trabec.problem.spec import Case, RunSettings, SettingsRefused


@dataclass(frozen=True)
class Penalty:
    """An extra objective term, weighted by `RunSettings.penalties[name]`."""

    name: str
    # rho (nx, ny, nz) -> 0-d tensor, differentiable, in rho's dtype and on its device
    fn: Callable[[torch.Tensor], torch.Tensor]


@dataclass(frozen=True, eq=False)
class Problem:
    name: str
    settings: RunSettings
    domain: Domain
    basis: LoadBasis
    cases: list[Case]
    # named cell masks (nx, ny, nz) clipped to domain.solid that a printable design must keep
    # attached to its main body
    anchors: dict[str, torch.Tensor]
    penalties: tuple[Penalty, ...] = ()
    # volume_fraction -> bool material layout (nx, ny, nz) of a conventional design to compare
    # against, including every solid cell and no void cell
    reference: Callable[[float], torch.Tensor] | None = None
    # attribution lines that must accompany every figure, video or report showing this problem's
    # data (e.g. a licensed reference design)
    credits: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        names = [p.name for p in self.penalties]
        if len(set(names)) != len(names) or set(names) != set(self.settings.penalties):
            raise SettingsRefused(
                f"problem {self.name!r} has penalties {names} but the settings weight "
                f"{sorted(self.settings.penalties)}; give one weight per penalty"
            )
        # the material's physics fixes the dofs per node the loads must have
        try:
            physics_of(self.settings.material).check_basis(self.basis, self.domain.design.shape)
        except ValueError as err:  # the settings' material picked another physics
            raise SettingsRefused(str(err)) from err
        require_loads_on_solid(self.name, self.domain, self.basis)


def require_loads_on_solid(name: str, domain: Domain, basis: LoadBasis) -> None:
    """ValueError naming the first basis load with a loaded node that no solid cell touches.

    A load that only design cells carry is carried by Emin cells in any design that leaves them
    empty, so that design's compliance measures Emin, not the design (a reference that misses a
    load point would look orders of magnitude softer). Loads must sit on solid cells."""
    solid_nodes = nodes_of(domain.solid)
    loaded = basis.F.abs().sum(dim=1) != 0  # (R, nx+1, ny+1, nz+1)
    if basis.thermal is not None:  # heat inputs too: only material can conduct them
        loaded = loaded | (basis.thermal.Q[:, 0] != 0)
    off = loaded & ~solid_nodes
    counts = off.flatten(1).sum(dim=1)
    for load, n in zip(basis.names, counts.tolist(), strict=True):
        if n:
            raise ValueError(
                f"problem {name!r}: basis load {load!r} has {n} loaded node(s) that no solid "
                "cell touches; put every load on solid (non-design) cells so that each design "
                "carries it through material"
            )
