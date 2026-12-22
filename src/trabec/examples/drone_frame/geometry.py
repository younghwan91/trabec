"""Drone-frame design domain on a voxel grid (mm, axis order x, y, z)."""

from __future__ import annotations

import math
from dataclasses import dataclass

import torch

from trabec.problem.domain import Domain, cell_centres
from trabec.problem.spec import SettingsRefused


@dataclass(frozen=True)
class FrameParams:
    slab_xy_mm: float = 198.0  # outer size of the rounded-square slab
    slab_t_mm: float = 24.0  # slab occupies 0 < z < slab_t
    corner_r_mm: float = 24.0
    motor_offset_mm: float = 78.0  # motor centre from the slab centre along x and y
    leg_r_mm: float = 10.5
    leg_depth_mm: float = 18.0  # legs occupy -leg_depth < z < 0 under each motor
    foot_t_mm: float = 6.0  # solid tip of each leg
    pad_r_mm: float = 13.5
    pad_t_mm: float = 6.0  # solid motor pad at the top of the slab
    bay_half_mm: float = 24.0  # void bay half-width
    bay_floor_mm: float = 12.0  # bay is void above this z
    post_r_mm: float = 5.0
    post_pitch_mm: float = 30.5
    post_z_mm: tuple[float, float] = (6.0, 12.0)  # payload on the tops; post 0's holds the clamp
    prop_r_mm: float = 63.5
    bumper_r_mm: float = 6.0  # solid crash bumper: cells within this of the corner point ...
    bumper_t_mm: float = 12.0  # ... in a band of this height centred on the slab mid-plane
    boss_r_mm: float = 5.0  # solid motor boss: a column of this radius from the foot to the pad
    strut_r_mm: float = 4.5  # solid bumper strut: cells this near the corner-to-pad segment ...
    strut_t_mm: float = 6.0  # ... in a band of this height directly under the pad


MOTOR_SIGNS: tuple[tuple[int, int], ...] = ((-1, -1), (-1, 1), (1, -1), (1, 1))

PETG_G_PER_CM3 = 1.27  # PETG filament density, the usual datasheet value


def part_mass_g(material: torch.Tensor, domain: Domain) -> float:
    """Mass (g) of a bool material layout (nx, ny, nz) printed in PETG: filled cells x h^3."""
    return float(material.sum()) * domain.h_mm**3 * 1e-3 * PETG_G_PER_CM3


@dataclass(frozen=True)
class Frame:
    domain: Domain
    motors_mm: torch.Tensor  # (4, 2) xy of motor centres, order (-,-), (-,+), (+,-), (+,+)
    params: FrameParams


def corner_points_mm(params: FrameParams) -> torch.Tensor:
    """(4, 2) xy of the outermost point of each rounded slab corner (on the diagonal), in
    MOTOR_SIGNS order: where a side impact hits the frame."""
    p = params
    c = p.slab_xy_mm / 2
    reach = c - p.corner_r_mm + p.corner_r_mm / math.sqrt(2.0)
    return torch.tensor([[c + sx * reach, c + sy * reach] for sx, sy in MOTOR_SIGNS],
                        dtype=torch.float64)  # fmt: skip


def anchor_masks(
    params: FrameParams, X: torch.Tensor, Y: torch.Tensor, Z: torch.Tensor
) -> dict[str, torch.Tensor]:
    """Pads, feet, posts, crash bumpers, motor bosses and bumper struts as masks on cell-centre
    coordinates X, Y, Z (mm), not yet clipped to the envelope. Keys: pad_0..3, foot_0..3,
    bumper_0..3, boss_0..3 and strut_0..3 (motor order), post_0..3 (same sign order). This is
    the single source of the anchor geometry: the loads and supports in `loads.py` are taken
    from these masks.

    Every z bound is a multiple of 6 mm, so on grids whose h divides 6 mm (6, 3, 1.5, ...) the
    masks span the same heights; their plan shapes are voxelised by cell centre and converge
    with h. A bumper is a half-disc of radius bumper_r_mm around the corner point (the slab
    clips the outer half), bumper_t_mm high about the slab mid-plane; it stays clear of the pad
    above it in plan (19.8 mm between the corner point and the motor centre > 6 + 13.5 mm).

    Problem v3 ties each corner's solids into one body by construction, so no
    grey cell next to an anchor can be the only link: the boss is a boss_r_mm column under the
    motor from the leg's bottom to the slab top (through foot and pad), and the strut a capsule
    of radius strut_r_mm around the segment from the corner point to the pad rim (the point on
    the corner-to-motor line pad_r_mm from the motor centre), in the strut_t_mm band directly
    under the pad, so it shares faces with both the bumper and the pad (checked at h = 6, 3,
    1.5)."""
    p = params
    c = p.slab_xy_mm / 2
    out: dict[str, torch.Tensor] = {}
    for k, (sx, sy) in enumerate(MOTOR_SIGNS):
        d = torch.hypot(X - (c + sx * p.motor_offset_mm), Y - (c + sy * p.motor_offset_mm))
        out[f"pad_{k}"] = (d < p.pad_r_mm) & (Z > p.slab_t_mm - p.pad_t_mm)
        out[f"foot_{k}"] = (d < p.leg_r_mm) & (Z < -p.leg_depth_mm + p.foot_t_mm)
    half = p.post_pitch_mm / 2
    for k, (sx, sy) in enumerate(MOTOR_SIGNS):
        out[f"post_{k}"] = (
            (torch.hypot(X - c - sx * half, Y - c - sy * half) < p.post_r_mm)
            & (Z >= p.post_z_mm[0])
            & (Z <= p.post_z_mm[1])
        )
    under_pad = (Z > p.slab_t_mm - p.pad_t_mm - p.strut_t_mm) & (Z < p.slab_t_mm - p.pad_t_mm)
    for k, ((px, py), (sx, sy)) in enumerate(zip(corner_points_mm(p).tolist(), MOTOR_SIGNS,
                                                 strict=True)):  # fmt: skip
        out[f"bumper_{k}"] = (torch.hypot(X - px, Y - py) < p.bumper_r_mm) & (
            (Z - p.slab_t_mm / 2).abs() < p.bumper_t_mm / 2
        )
        mx, my = c + sx * p.motor_offset_mm, c + sy * p.motor_offset_mm
        out[f"boss_{k}"] = (torch.hypot(X - mx, Y - my) < p.boss_r_mm) & (Z < p.slab_t_mm)
        length = math.hypot(mx - px, my - py)
        ux, uy = (mx - px) / length, (my - py) / length
        t = ((X - px) * ux + (Y - py) * uy).clamp(0.0, length - p.pad_r_mm)
        near = torch.hypot(X - px - t * ux, Y - py - t * uy) < p.strut_r_mm
        out[f"strut_{k}"] = near & under_pad
    return out


def frame_anchors(frame: Frame) -> dict[str, torch.Tensor]:
    """anchor_masks on the grid of `frame`, clipped to its solid cells."""
    d = frame.domain
    X, Y, Z = cell_centres(d.solid.shape, d.h_mm, d.origin_mm)
    return {k: m & d.solid for k, m in anchor_masks(frame.params, X, Y, Z).items()}


def build_frame(params: FrameParams, h_mm: float) -> Frame:
    """Voxelise the frame; a cell is filled when its centre lies inside the region."""
    p = params
    for name, extent in (
        ("slab_xy_mm", p.slab_xy_mm),
        ("slab_t_mm", p.slab_t_mm),
        ("leg_depth_mm", p.leg_depth_mm),
    ):
        if abs(extent / h_mm - round(extent / h_mm)) > 1e-9 * extent / h_mm:
            raise SettingsRefused(f"h_mm={h_mm} does not divide {name}={extent}")
    nx = ny = round(p.slab_xy_mm / h_mm)
    nz = round((p.slab_t_mm + p.leg_depth_mm) / h_mm)
    origin = (0.0, 0.0, -p.leg_depth_mm)
    cx = cy = p.slab_xy_mm / 2

    X, Y, Z = cell_centres((nx, ny, nz), h_mm, origin)

    # rounded-square slab with a void electronics bay on top
    inner = p.slab_xy_mm / 2 - p.corner_r_mm
    rx = (X - cx).abs().sub(inner).clamp(min=0)
    ry = (Y - cy).abs().sub(inner).clamp(min=0)
    slab = (torch.hypot(rx, ry) < p.corner_r_mm) & (Z > 0) & (Z < p.slab_t_mm)
    bay = ((X - cx).abs() < p.bay_half_mm) & ((Y - cy).abs() < p.bay_half_mm) & (Z > p.bay_floor_mm)

    # motor order (-,-), (-,+), (+,-), (+,+)
    motors = torch.tensor(
        [[cx + sx * p.motor_offset_mm, cy + sy * p.motor_offset_mm] for sx, sy in MOTOR_SIGNS],
        dtype=torch.float64,
    )

    legs = torch.zeros_like(slab)
    for mx, my in motors.tolist():
        d = torch.hypot(X - mx, Y - my)
        legs |= (d < p.leg_r_mm) & (Z < 0) & (Z > -p.leg_depth_mm)

    anchors = anchor_masks(p, X, Y, Z)
    anchored = torch.zeros_like(slab)
    for mask in anchors.values():
        anchored |= mask

    envelope = (slab & ~bay) | legs
    solid = anchored & envelope
    domain = Domain(
        design=envelope & ~solid, solid=solid, void=~envelope, h_mm=h_mm, origin_mm=origin
    )
    return Frame(domain=domain, motors_mm=motors, params=p)
