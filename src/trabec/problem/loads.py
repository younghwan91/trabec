"""Unit load basis and supports on a voxel grid (mm, N; nodal arrays (d, nx+1, ny+1, nz+1) with d
the physics' dofs per node: 3 forces for elasticity, 1 heat input in W for conduction)."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

import torch


@dataclass(frozen=True)
class ThermalLoads:
    """The thermal half of a thermo-elastic basis (`trabec.physics.ThermoElastic`).

    Basis load i heats the body with the nodal heat input Q[i] (W), solved by steady conduction
    with T = 0 on `fixed` (the cooled nodes), and adds the uniform `offset[i]` (K), e.g. the
    cooled boundary's temperature above the stress-free reference. Its temperature change
    theta_i + offset_i loads the elastic problem through the thermal strain.
    """

    Q: torch.Tensor  # (R, 1, nx+1, ny+1, nz+1)
    fixed: torch.Tensor  # (nx+1, ny+1, nz+1) bool, theta = 0
    offset: torch.Tensor  # (R,) K

    def to(self, device) -> ThermalLoads:
        return ThermalLoads(self.Q.to(device), self.fixed.to(device), self.offset.to(device))


@dataclass(frozen=True)
class LoadBasis:
    F: torch.Tensor  # (R, d, nx+1, ny+1, nz+1), one unit load per basis name
    names: tuple[str, ...]
    fixed: torch.Tensor  # (nx+1, ny+1, nz+1) bool, all its dofs fixed (u or T = 0)
    # thermo-elasticity only: heat inputs and temperature offsets per basis load; every other
    # physics refuses a basis that has them (`Physics.check_basis`)
    thermal: ThermalLoads | None = None

    def to(self, device, dtype: torch.dtype | None = None) -> LoadBasis:
        """The same basis on `device` (F also in `dtype` if given)."""
        F = self.F.to(device=device, dtype=dtype or self.F.dtype)
        thermal = None if self.thermal is None else self.thermal.to(device)
        return LoadBasis(F=F, names=self.names, fixed=self.fixed.to(device), thermal=thermal)

    def only(self, rows: Sequence[int]) -> LoadBasis:
        """The basis with every load outside `rows` set to zero (F in float64, as solved)."""
        keep = torch.zeros(self.F.shape[0], dtype=torch.bool, device=self.F.device)
        keep[list(rows)] = True
        F = torch.where(keep.view(-1, 1, 1, 1, 1), self.F.to(torch.float64), 0.0)
        thermal = self.thermal
        if thermal is not None:
            k = keep.to(thermal.Q.device)
            thermal = ThermalLoads(
                torch.where(k.view(-1, 1, 1, 1, 1), thermal.Q.to(torch.float64), 0.0),
                thermal.fixed,
                torch.where(k, thermal.offset.to(torch.float64), 0.0),
            )
        return LoadBasis(F=F, names=self.names, fixed=self.fixed, thermal=thermal)

    def loaded_nodes(self, i: int) -> torch.Tensor | None:
        """Nodes basis load i acts on (forces or heat inputs), or None if it only sets a uniform
        temperature offset, which acts on all material alike."""
        nodes = self.F[i].ne(0).any(dim=0)
        if self.thermal is not None:
            nodes = nodes | self.thermal.Q[i, 0].ne(0).to(nodes.device)
            if not bool(nodes.any()) and bool(self.thermal.offset[i] != 0):
                return None
        return nodes


def nodes_of(active: torch.Tensor) -> torch.Tensor:
    """Boolean node array marking the nodes touched by at least one active cell."""
    nx, ny, nz = active.shape
    out = torch.zeros(nx + 1, ny + 1, nz + 1, dtype=torch.bool)
    for dx in (0, 1):
        for dy in (0, 1):
            for dz in (0, 1):
                out[dx : dx + nx, dy : dy + ny, dz : dz + nz] |= active
    return out


def plane_nodes(cells: torch.Tensor, k_cell: int, face: Literal["top", "bottom"]) -> torch.Tensor:
    """Nodes on the top (+z) or bottom (-z) face of the selected cells of layer `k_cell`."""
    layer = cells[:, :, k_cell : k_cell + 1]
    nodes = nodes_of(layer)  # (nx+1, ny+1, 2)
    out = torch.zeros(nodes.shape[0], nodes.shape[1], cells.shape[2] + 1, dtype=torch.bool)
    k = k_cell + (1 if face == "top" else 0)
    out[:, :, k] = nodes[:, :, 1 if face == "top" else 0]
    return out


def require_nodes(mask: torch.Tensor, name: str) -> torch.Tensor:
    """`mask` unchanged; ValueError naming the load or support if it selects no node."""
    if not mask.any():
        raise ValueError(f"load or support '{name}' has no nodes on material")
    return mask


def _rigid_modes(r: torch.Tensor) -> torch.Tensor:
    """(n, 3, 6) map from a rigid acceleration q = (a, alpha) to the nodal accelerations
    a + alpha x r_i at the positions r (n, 3)."""
    R = torch.zeros(r.shape[0], 3, 6, dtype=r.dtype)
    R[:, 0, 0] = R[:, 1, 1] = R[:, 2, 2] = 1.0
    # alpha x r = (ay rz - az ry, az rx - ax rz, ax ry - ay rx)
    R[:, 0, 4], R[:, 0, 5] = r[:, 2], -r[:, 1]
    R[:, 1, 3], R[:, 1, 5] = -r[:, 2], r[:, 0]
    R[:, 2, 3], R[:, 2, 4] = r[:, 1], -r[:, 0]
    return R


def resultants(
    F: torch.Tensor, coords: tuple[torch.Tensor, torch.Tensor, torch.Tensor], about: torch.Tensor
) -> torch.Tensor:
    """(R, 6) force (3) and moment (3, about the point `about` (3,)) resultants of each nodal
    force field of F (R, 3, nx+1, ny+1, nz+1); `coords` are the node coordinates X, Y, Z."""
    X, Y, Z = (c - about[i] for i, c in enumerate(coords))
    fx, fy, fz = F[:, 0], F[:, 1], F[:, 2]
    dims = (1, 2, 3)
    return torch.stack(
        [fx.sum(dims), fy.sum(dims), fz.sum(dims), (Y * fz - Z * fy).sum(dims),
         (Z * fx - X * fz).sum(dims), (X * fy - Y * fx).sum(dims)], dim=1,
    )  # fmt: skip


def inertia_relief(
    F: torch.Tensor,
    mass_nodes: Sequence[torch.Tensor],
    masses: Sequence[float],
    coords: tuple[torch.Tensor, torch.Tensor, torch.Tensor],
) -> torch.Tensor:
    """F plus, for each basis load, the d'Alembert forces of lumped masses that make it
    self-equilibrated: total force and total moment both zero (elasticity only, 3 force dofs
    per node).

    A free body under a load accelerates as a rigid body (a, alpha) fixed by the load's force
    and moment resultant; in the body's accelerating frame each lumped mass m_i at r_i adds the
    inertial force -m_i (a + alpha x r_i), and the sum balances the load exactly. This is
    inertia relief: an unsupported structure (a vehicle in flight) is analysed with a minimal
    support (`three_node_clamp`) that then carries no reaction, so the compliance does not
    depend on where it sits.

    `mass_nodes[j]` is a bool node mask (nx+1, ny+1, nz+1) over which `masses[j]` is spread
    evenly (masses may overlap; any consistent unit, only ratios matter). `coords` are the node
    coordinates X, Y, Z (`node_coords`). Only the listed masses carry inertia: mass the design
    itself adds is left out on purpose, so the loads do not depend on the design. The masses
    must span three dimensions of rotation (not all on one line), else ValueError. Returns a
    new float64 tensor of F's shape."""
    if F.ndim != 5 or F.shape[1] != 3:
        raise ValueError(f"inertia_relief needs elastic loads (R, 3, nx+1, ny+1, nz+1), got "
                         f"{tuple(F.shape)}")  # fmt: skip
    if len(mass_nodes) != len(masses) or not masses:
        raise ValueError("give one mass per node mask, at least one")
    shape = tuple(F.shape[2:])
    m = torch.zeros(shape, dtype=torch.float64)
    for mask, value in zip(mass_nodes, masses, strict=True):
        if tuple(mask.shape) != shape or mask.dtype != torch.bool:
            raise ValueError(f"mass node masks must be bool {shape}, got {mask.dtype} "
                             f"{tuple(mask.shape)}")  # fmt: skip
        if not mask.any() or not value > 0.0:
            raise ValueError(f"every mass must be positive on at least one node, got {value} "
                             f"on {int(mask.sum())} nodes")  # fmt: skip
        m[mask] += float(value) / int(mask.sum())
    sel = m > 0
    mi = m[sel]
    pos = torch.stack([c.to(torch.float64)[sel] for c in coords], dim=1)  # (n, 3)
    centre = (mi[:, None] * pos).sum(0) / mi.sum()
    modes = _rigid_modes(pos - centre)
    M = torch.einsum("n,nik,nil->kl", mi, modes, modes)  # rigid-body mass matrix (6, 6)
    if torch.linalg.matrix_rank(M) < 6:
        raise ValueError("the lumped masses lie on one line: no unique rigid-body acceleration")
    F = F.to(torch.float64)
    q = torch.linalg.solve(M, resultants(F, coords, centre).T)  # (6, R)
    g = -mi[:, None, None] * torch.einsum("nik,kr->nir", modes, q)  # (n, 3, R)
    out = F.clone()
    for d in range(3):
        out[:, d, sel] += g[:, d, :].T
    return out


def couple_about_axis(
    nodes: torch.Tensor,
    coords: tuple[torch.Tensor, torch.Tensor, torch.Tensor],
    about: tuple[float, float, float],
    axis: int,
) -> torch.Tensor:
    """(3, nx+1, ny+1, nz+1) float64 nodal forces on `nodes` with zero resultant and exactly 1 N mm
    of moment about the line through `about` along `axis`: unit tangential forces on the nodes off
    that line, their mean removed, divided by their moment. ValueError if they carry no moment.

    In the plane across the axis, with coordinates (b, c) = (y, z), (z, x) or (x, y) for an axis
    x, y or z, each node at (db, dc) from the line takes (-dc, db) / r; removing the mean force
    makes the field force-free on any grid, and dividing by sum(db fc - dc fb) scales it to 1 N mm
    (right-handed about +axis). `about`'s own axis component is not used. `coords` are the node
    coordinates X, Y, Z (`node_coords`)."""
    b, c = ((1, 2), (2, 0), (0, 1))[axis]
    db, dc = coords[b] - about[b], coords[c] - about[c]
    r = torch.hypot(db, dc)
    tang = nodes & (r > 0)
    if not tang.any():
        raise ValueError("no moment: every node lies on the axis line")
    fb, fc = (-dc / r)[tang], (db / r)[tang]
    fb, fc = fb - fb.mean(), fc - fc.mean()
    m = (db[tang] * fc - dc[tang] * fb).sum()
    if not abs(float(m)) > 1e-12 * float(r[tang].sum()):
        raise ValueError(f"no moment: the force-free tangential forces carry {float(m):g} N mm")
    out = torch.zeros(3, *nodes.shape, dtype=torch.float64)
    out[b][tang] = fb / m
    out[c][tang] = fc / m
    return out


def three_node_clamp(cells: torch.Tensor) -> torch.Tensor:
    """Node mask (nx+1, ny+1, nz+1) of a minimal support on the cell mask `cells`: three
    corners, in an L, of the top (+z) face of one cell of its top layer (the cell nearest that
    layer's centroid, lowest index on ties).

    Three non-collinear fixed nodes stop every rigid motion of a body (9 fixed dofs, 3 more
    than the 3-2-1 minimum, all within one cell face, so the extra constraint is local). With
    self-equilibrated loads (`inertia_relief`) it carries next to no reaction."""
    if not cells.any():
        raise ValueError("load or support 'clamp' has no nodes on material")
    k = int(torch.nonzero(cells.any(dim=(0, 1))).max())
    ij = torch.nonzero(cells[:, :, k]).to(torch.float64)
    dist = (ij - ij.mean(0)).pow(2).sum(1)
    i, j = (int(v) for v in ij[int(torch.argmin(dist))])  # argmin returns the first minimum
    out = torch.zeros(tuple(s + 1 for s in cells.shape), dtype=torch.bool)
    out[i, j, k + 1] = out[i + 1, j, k + 1] = out[i, j + 1, k + 1] = True
    return out


def direction_moments(theta0: float, sigma: float) -> tuple[torch.Tensor, torch.Tensor]:
    """Exact mean (2,) and covariance (2, 2) of (cos t, sin t) for t ~ N(theta0, sigma^2)."""
    e1 = math.exp(-(sigma**2) / 2)
    e2 = math.exp(-2 * sigma**2)
    mean = torch.tensor([math.cos(theta0) * e1, math.sin(theta0) * e1], dtype=torch.float64)
    cc = 0.5 * (1 + math.cos(2 * theta0) * e2)
    ss = 0.5 * (1 - math.cos(2 * theta0) * e2)
    cs = 0.5 * math.sin(2 * theta0) * e2
    second = torch.tensor([[cc, cs], [cs, ss]], dtype=torch.float64)
    cov = second - torch.outer(mean, mean)
    if sigma == 0.0:
        cov = torch.zeros(2, 2, dtype=torch.float64)
    return mean, cov
