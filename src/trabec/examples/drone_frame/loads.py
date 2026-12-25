"""Unit load basis and supports of the drone frame (mm, N; nodal arrays (3, nx+1, ny+1, nz+1)).

Problem v3: the frame is a free body. Every basis load is balanced by the
rigid-body inertia of lumped masses (`inertia_relief`), and the frame is held by a three-node
clamp on one post top, which then carries next to no reaction."""

from __future__ import annotations

from dataclasses import dataclass

import torch

from trabec.examples.drone_frame.geometry import Frame, frame_anchors
from trabec.problem.domain import cell_centres, node_coords
from trabec.problem.loads import (
    LoadBasis,
    inertia_relief,
    nodes_of,
    plane_nodes,
    require_nodes,
    three_node_clamp,
)


@dataclass(frozen=True)
class MassParams:
    """Lumped masses (g) whose inertia balances the loads; both assumed, no source. The frame's
    own mass is left out so the loads do not depend on the design."""

    motor: float = 32.0  # each of the four, on its pad's top face
    payload: float = 382.0  # battery, stack, camera, props, hardware: on the four post tops


NAMES: tuple[str, ...] = (
    *(f"thrust_{i}" for i in range(4)),
    *(f"foot_{i}" for i in range(4)),
    "yaw",
    *(f"crash_{i}_{a}" for i in range(4) for a in "xy"),
)


def _top_face(cells: torch.Tensor) -> torch.Tensor:
    k = int(torch.nonzero(cells.any(dim=(0, 1))).max())
    return plane_nodes(cells, k, "top")


def applied_loads(frame: Frame, anchors: dict[str, torch.Tensor] | None = None) -> torch.Tensor:
    """The 17 unit loads (NAMES order) as applied, before inertia relief, all taken from the
    anchor masks (`frame_anchors`), so they sit on the same solid cells the design keeps.
    Thrust uses the pads' top faces (the grid top), feet the feet's bottom faces (the grid
    bottom), crash the outer side surface of each corner bumper. `anchors` replaces the frame's
    own masks, e.g. those of a coarser grid split into finer cells (the same patches in mm)."""
    domain, p = frame.domain, frame.params
    nx, ny, nz = domain.design.shape
    _, _, Z = cell_centres((nx, ny, nz), domain.h_mm, domain.origin_mm)
    NX, NY, _ = node_coords((nx, ny, nz), domain.h_mm, domain.origin_mm)
    shape = (nx + 1, ny + 1, nz + 1)
    anchors = frame_anchors(frame) if anchors is None else anchors
    F = torch.zeros(len(NAMES), 3, *shape, dtype=torch.float64)
    idx = {n: i for i, n in enumerate(NAMES)}
    k_top, k_bot = nz - 1, 0

    pad_nodes = []
    for i in range(4):
        top = require_nodes(plane_nodes(anchors[f"pad_{i}"], k_top, "top"), f"thrust_{i}")
        F[idx[f"thrust_{i}"], 2][top] = 1.0 / top.sum()
        pad_nodes.append(top)
        bot = require_nodes(plane_nodes(anchors[f"foot_{i}"], k_bot, "bottom"), f"foot_{i}")
        F[idx[f"foot_{i}"], 2][bot] = 1.0 / bot.sum()

    # yaw: tangential forces around each pad centre, made force-free on any grid by removing
    # the mean force, then scaled so each pad carries exactly a 1 N mm couple about its centre
    for (mx, my), top in zip(frame.motors_mm.tolist(), pad_nodes, strict=True):
        dx, dy = NX - mx, NY - my
        r = torch.hypot(dx, dy)
        tang = top & (r > 0)
        fx, fy = (-dy / r)[tang], (dx / r)[tang]
        fx, fy = fx - fx.mean(), fy - fy.mean()
        moment = (dx[tang] * fy - dy[tang] * fx).sum()
        F[idx["yaw"], 0][tang] += fx / moment
        F[idx["yaw"], 1][tang] += fy / moment

    # crash: the bumper's outer side surface, i.e. its nodes that an outside cell of the slab
    # layers also touches. A surface load on every grid (no interior nodes), carried by solid.
    outside = nodes_of(domain.void & (Z > 0) & (Z < p.slab_t_mm))
    for i in range(4):
        side = require_nodes(nodes_of(anchors[f"bumper_{i}"]) & outside, f"crash_{i}_x")
        F[idx[f"crash_{i}_x"], 0][side] = 1.0 / side.sum()
        F[idx[f"crash_{i}_y"], 1][side] = 1.0 / side.sum()
    return F


def load_basis(
    frame: Frame,
    masses: MassParams | None = None,
    clamp_post: int = 0,
    anchors: dict[str, torch.Tensor] | None = None,
) -> LoadBasis:
    """The applied loads (`applied_loads`) made self-equilibrated by the inertia of the motors
    (on the pads' top faces) and the payload (spread over the four post tops), and the support:
    a three-node clamp on the top face of post `clamp_post`. With balanced loads the clamp's
    reaction is next to zero, so the compliance hardly depends on which post holds it.
    `masses` defaults to `MassParams()`, the problem file's values; `anchors` as in
    `applied_loads`."""
    masses = MassParams() if masses is None else masses
    domain = frame.domain
    anchors = frame_anchors(frame) if anchors is None else anchors
    F = applied_loads(frame, anchors)  # raises naming the load if a pad, foot or bumper is empty
    for i in range(4):
        if not anchors[f"post_{i}"].any():
            raise ValueError(f"load or support 'post_{i}' has no nodes on material")
    posts = torch.zeros(F.shape[2:], dtype=torch.bool)
    for i in range(4):
        posts |= _top_face(anchors[f"post_{i}"])
    mass_nodes = [*(_top_face(anchors[f"pad_{i}"]) for i in range(4)), posts]
    coords = node_coords(domain.design.shape, domain.h_mm, domain.origin_mm)
    F = inertia_relief(F, mass_nodes, [masses.motor] * 4 + [masses.payload], coords)
    return LoadBasis(F=F, names=NAMES, fixed=three_node_clamp(anchors[f"post_{clamp_post}"]))
