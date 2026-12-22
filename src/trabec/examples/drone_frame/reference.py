"""Reference design of the drone frame: a plan outline derived from a real X frame (JeNo 5.1,
rescaled per axis to the problem's square motor layout, not the product's exact geometry:
problems/reference/README.md) extruded, as deep as the target mass needs, from the slab bottom;
and the best prismatic plate at that mass (control 1 of the comparison). Units mm; array axes
(x, y, z)."""

from __future__ import annotations

import json
import warnings
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import torch
from matplotlib.path import Path as MplPath
from scipy import ndimage

from trabec.examples.drone_frame.geometry import Frame, corner_points_mm
from trabec.problem.domain import cell_centres
from trabec.problem.loads import LoadBasis
from trabec.problem.reference import anchors_attached, design_volume_fraction
from trabec.problem.spec import Material
from trabec.topopt.robust import void_removed_gram

# Radius of the reference's leg and motor post under each motor (full height, so pads, plate
# and feet stay connected): a 12 mm printed post, thinner than the 21 mm leg envelope, so that
# the outline at JeNo's own 6 mm arm thickness weighs about 140 g (assumed, no source).
COLUMN_R_MM = 6.0


def _inside_slab(pts: torch.Tensor, frame: Frame) -> bool:
    """All points inside the rounded-square slab (convex, so vertices decide for edges)."""
    p = frame.params
    half = p.slab_xy_mm / 2
    inner = half - p.corner_r_mm
    over = (pts.abs() - inner).clamp(min=0)
    return bool(
        (pts.abs() < half).all() and (torch.hypot(over[:, 0], over[:, 1]) < p.corner_r_mm).all()
    )


def load_outline(path: Path, frame: Frame | None = None) -> list[torch.Tensor]:
    """Closed polygons in slab-centred mm, each (N, 2) float64. The first is the outer
    boundary, the rest are holes. The JSON holds {"polygons": [[[x, y], ...], ...]}.

    Raises ValueError when "polygons" is missing, for a polygon with fewer than 3 vertices or
    non-finite coordinates and, when `frame` is given, for any vertex outside its rounded-square
    slab."""
    data = json.loads(Path(path).read_text())
    if not isinstance(data, dict) or "polygons" not in data:
        raise ValueError(f"{path}: no 'polygons' entry")
    polys = [torch.tensor(p, dtype=torch.float64) for p in data["polygons"]]
    if not polys:
        raise ValueError(f"{path}: no polygons")
    for i, p in enumerate(polys):
        if p.ndim != 2 or p.shape[1] != 2 or p.shape[0] < 3:
            raise ValueError(f"{path}: polygon {i} needs at least 3 (x, y) vertices")
        if not torch.isfinite(p).all():
            raise ValueError(f"{path}: polygon {i} has non-finite coordinates")
        if frame is not None and not _inside_slab(p, frame):
            raise ValueError(f"{path}: polygon {i} leaves the slab")
    return polys


def outline_credit(path: Path) -> str:
    """The attribution line stored with an outline (JSON key "credit"); it must accompany every
    figure, video or report that shows the reference. ValueError if it is missing or empty."""
    data = json.loads(Path(path).read_text())
    credit = data.get("credit") if isinstance(data, dict) else None
    if not isinstance(credit, str) or not credit.strip():
        raise ValueError(f"{path}: no 'credit' line; a licensed outline must carry its attribution")
    return credit


def _subsample_inside(
    outline: list[torch.Tensor], xs: torch.Tensor, ys: torch.Tensor, h_mm: float, n: int
) -> np.ndarray:
    """(len(xs) * n, len(ys) * n) bool raster of n x n sub-samples per cell (spacing h_mm / n),
    True inside the outline (holes subtracted). xs, ys are cell centres in slab-centred mm."""
    off = ((torch.arange(n, dtype=torch.float64) + 0.5) / n - 0.5) * h_mm
    X = (xs[:, None, None, None] + off[None, :, None, None]).expand(-1, n, len(ys), n)
    Y = (ys[None, None, :, None] + off[None, None, None, :]).expand(len(xs), n, -1, n)
    pts = np.stack([X.reshape(-1).numpy(), Y.reshape(-1).numpy()], axis=1)
    inside = MplPath(outline[0].numpy()).contains_points(pts)
    for hole in outline[1:]:
        inside &= ~MplPath(hole.numpy()).contains_points(pts)
    return inside.reshape(len(xs) * n, len(ys) * n)


def _signed_distance(inside: np.ndarray, spacing_mm: float) -> np.ndarray:
    """Distance (mm) to the outline boundary on the sub-sample raster: negative inside."""
    d_in = ndimage.distance_transform_edt(inside) * spacing_mm
    d_out = ndimage.distance_transform_edt(~inside) * spacing_mm
    return np.where(inside, -d_in, d_out)


def _cells_from_subsamples(region: np.ndarray, nx: int, ny: int, n: int) -> torch.Tensor:
    """(nx, ny) bool: a cell is in when at least half of its n x n sub-samples are."""
    frac = region.reshape(nx, n, ny, n).mean(axis=(1, 3))
    return torch.from_numpy(frac >= 0.5 - 1e-9)


def _plan_mask(
    outline: list[torch.Tensor],
    xs: torch.Tensor,
    ys: torch.Tensor,
    h_mm: float,
    n: int = 4,
) -> torch.Tensor:
    """(len(xs), len(ys)) bool: a cell is inside when at least half of an n x n sub-sample of
    the cell is inside the outline (holes subtracted). xs, ys are cell centres in slab-centred
    mm. Even n keeps sample points off the cell centre lines, so cells whose centre lies exactly
    on an edge are decided by area, not by a floating-point tie, and the mask is deterministic
    and mirrors with the outline. Thin features under one cell still register. The plates use
    the same rule through `_layout` and `_plan` (with an offset)."""
    inside = _subsample_inside(outline, xs, ys, h_mm, n)
    return _cells_from_subsamples(inside, len(xs), len(ys), n)


def _bumper_links(frame: Frame, X: torch.Tensor, Y: torch.Tensor) -> torch.Tensor:
    """(nx, ny) plan cells within bumper_r_mm of the segment from each corner point to its
    motor centre: the arm extended to the solid crash bumper, which the traced outline does not
    always reach (on the 6 mm grid it misses every bumper), so both designs carry the crash
    loads through material, not through Emin cells alone (the Emin cells still add stiffness
    at this low volume fraction)."""
    p = frame.params
    out = torch.zeros_like(X, dtype=torch.bool)
    for (px, py), (mx, my) in zip(
        corner_points_mm(p).tolist(), frame.motors_mm.tolist(), strict=True
    ):
        ax, ay = mx - px, my - py
        t = (((X - px) * ax + (Y - py) * ay) / (ax * ax + ay * ay)).clamp(0.0, 1.0)
        out |= torch.hypot(X - px - t * ax, Y - py - t * ay) < p.bumper_r_mm
    return out


@dataclass(frozen=True)
class _Layout:
    """The pieces every plate of one frame shares: cell-centre axes, the fixed extras (motor
    columns and bumper links) and the outline's sub-sample raster."""

    zs: torch.Tensor  # (nz,) cell-centre z, mm
    columns: torch.Tensor  # (nx, ny, 1) full-height columns under the motors
    links: torch.Tensor  # (nx, ny, 1) motor-to-bumper links, part of every plate's plan
    sd: np.ndarray  # signed distance (mm) to the outline on its sub-sample raster, < 0 inside
    n: int


def _plan(layout: _Layout, offset_mm: float = 0.0) -> torch.Tensor:
    """(nx, ny) bool plan of the outline grown by `offset_mm` (shrunk if negative), cells by
    the half-of-the-sub-samples rule of `_plan_mask`; offset 0 is the outline itself."""
    nx, ny = layout.columns.shape[:2]
    return _cells_from_subsamples(layout.sd < offset_mm, nx, ny, layout.n)


def _layout(frame: Frame, outline: list[torch.Tensor], n: int = 4) -> _Layout:
    p, d = frame.params, frame.domain
    X3, Y3, Z3 = cell_centres(d.design.shape, d.h_mm, d.origin_mm)
    xs, ys = X3[:, 0, 0], Y3[0, :, 0]
    X, Y = torch.meshgrid(xs, ys, indexing="ij")
    columns = torch.zeros_like(X, dtype=torch.bool)
    for mx, my in frame.motors_mm.tolist():
        columns |= torch.hypot(X - mx, Y - my) < COLUMN_R_MM
    c = p.slab_xy_mm / 2
    sd = _signed_distance(_subsample_inside(outline, xs - c, ys - c, d.h_mm, n), d.h_mm / n)
    return _Layout(Z3[0, 0, :], columns[:, :, None], _bumper_links(frame, X, Y)[:, :, None],
                   sd, n)  # fmt: skip


def _plate(frame: Frame, layout: _Layout, layers: int, plan: torch.Tensor) -> torch.Tensor:
    """Material (nx, ny, nz) bool: `plan` (nx, ny) plus the bumper links extruded upward from the
    slab bottom by `layers` cells, plus the motor columns and every solid cell; no void cell."""
    d = frame.domain
    extruded = (plan[:, :, None] | layout.links) & (layout.zs > 0) & (
        layout.zs < layers * d.h_mm
    )  # fmt: skip
    return (((extruded | layout.columns) & d.design) | d.solid) & ~d.void


def plate(
    frame: Frame, outline: list[torch.Tensor], depth_mm: float, offset_mm: float = 0.0
) -> torch.Tensor:
    """Material (nx, ny, nz) bool of a prismatic plate: the outline, grown in plan by
    `offset_mm` (shrunk if negative), extruded `depth_mm` up from the slab bottom (a whole
    number of cell layers), plus the motor columns, the bumper links and every solid cell."""
    layers = _whole_layers(depth_mm, frame)
    layout = _layout(frame, outline)
    return _plate(frame, layout, layers, _plan(layout, offset_mm))


def _whole_layers(depth_mm: float, frame: Frame) -> int:
    h, t = frame.domain.h_mm, frame.params.slab_t_mm
    layers = round(depth_mm / h)
    if abs(depth_mm / h - layers) > 1e-9 or not 1 <= layers <= round(t / h):
        raise ValueError(
            f"plate depth {depth_mm} mm must be a whole number of {h} mm layers within the "
            f"{t} mm slab"
        )
    return layers


def reference_design(
    frame: Frame,
    outline: list[torch.Tensor],
    anchors: Mapping[str, torch.Tensor],
    volume_fraction: float,
) -> torch.Tensor:
    """Material (nx, ny, nz) bool: the outline extruded upward from the slab bottom by a whole
    number of cell layers, as a real frame's bottom plate and arms are (`plate`, no offset).

    The layer count is the one whose design-cell volume fraction is closest to
    `volume_fraction` among those that keep every anchor attached to the main body (a
    one-layer plate at h = 3 mm leaves the board posts floating above it). The achieved fraction
    can therefore differ from the request by up to half a layer; callers must run the
    optimisation at `design_volume_fraction(reference, domain)` so both designs have the same
    mass. A warning is issued when the miss exceeds one layer's worth.
    """
    if not 0.0 < volume_fraction < 1.0:
        raise ValueError(f"volume_fraction must be in (0, 1), got {volume_fraction}")
    layout = _layout(frame, outline)
    plan = _plan(layout)
    n_layers = round(frame.params.slab_t_mm / frame.domain.h_mm)
    materials = [_plate(frame, layout, k, plan) for k in range(1, n_layers + 1)]
    fracs = [design_volume_fraction(m, frame.domain) for m in materials]
    ok = [i for i, m in enumerate(materials) if anchors_attached(m, anchors)]
    if not ok:
        raise ValueError("no extrusion depth keeps every anchor attached")
    best = min(ok, key=lambda i: abs(fracs[i] - volume_fraction))
    one_layer = max(b - a for a, b in zip(fracs, fracs[1:], strict=False))
    if abs(fracs[best] - volume_fraction) > one_layer:
        if volume_fraction > fracs[best]:
            why = "the full slab thickness is the deepest extrusion"
        else:
            why = "thinner depths detach an anchor"
        warnings.warn(
            f"reference volume fraction {fracs[best]:.3f} misses the requested "
            f"{volume_fraction:.3f} by more than one layer ({one_layer:.3f}): {why}",
            stacklevel=2,
        )
    return materials[best]


@dataclass(frozen=True)
class Plate:
    depth_mm: float
    offset_mm: float  # plan offset of the outline that brings this depth to the target mass
    volume_fraction: float  # achieved design-cell fraction
    J: float | None  # objective; None when the plate was not evaluated (see `skipped`)
    material: torch.Tensor  # (nx, ny, nz) bool
    skipped: str = ""  # why it is not a candidate ("" if it is)


@dataclass(frozen=True)
class PlateSweep:
    target_volume_fraction: float
    plates: tuple[Plate, ...]
    best: Plate  # lowest J among the candidates


def best_prismatic_plate(
    frame: Frame,
    outline: list[torch.Tensor],
    anchors: Mapping[str, torch.Tensor],
    volume_fraction: float,
    basis: LoadBasis | None,
    props: Material,
    objective: Callable[[torch.Tensor], float],
    depths_mm: tuple[float, ...] = (6.0, 9.0, 12.0, 18.0),
    mass_tol: float = 0.01,
    *,
    evaluate: Callable[[torch.Tensor], torch.Tensor] | None = None,
) -> PlateSweep:
    """Control 1 for the reference comparison: the best prismatic plate at equal mass.

    For each depth, the outline is grown or shrunk in plan (bisection on the offset) until the
    plate's design-cell fraction is closest to `volume_fraction`; the plate is then solved with
    the void removed (`void_removed_gram` with `basis` and `props`: only the plate's own cells
    carry load, E = 0 elsewhere) and scored by `objective(G)` on its Gram matrix G, e.g.
    `lambda G: float(robust_objective(G, cases, k, scales))`. The void must be removed: the
    plates differ in depth at equal mass, and an Emin filling of the slab helps a thin plate
    proportionally more than a deep one, so it would bias the choice toward the reference's
    own depth. `evaluate` (material -> G) replaces the solve; it exists for tests and must also
    remove the void (`basis` may then be None).

    A depth is skipped, with the reason recorded, when it is not a whole number of cell layers,
    when the closest fraction misses the target by more than `mass_tol` (relative), or when that
    plate leaves an anchor detached (a deep plate at a low mass erodes the outline's thin
    arm-tip rings away); skipped plates are not solved. The best plate is the candidate with
    the lowest objective; ValueError if there is none. The reference is the plate at its own
    depth with no offset, so a gain over this best plate is a gain over the strongest prismatic
    design the sweep found, not over one extrusion.
    """
    if not 0.0 < volume_fraction < 1.0:
        raise ValueError(f"volume_fraction must be in (0, 1), got {volume_fraction}")
    d = frame.domain
    if evaluate is None:
        if basis is None:
            raise ValueError("best_prismatic_plate needs the load basis to solve the plates")

        def evaluate(m: torch.Tensor) -> torch.Tensor:
            return void_removed_gram(m, d, basis, props)

    layout = _layout(frame, outline)
    reach = frame.params.slab_xy_mm / 2

    def at(layers: int, offset: float) -> tuple[torch.Tensor, float]:
        m = _plate(frame, layout, layers, _plan(layout, offset))
        return m, design_volume_fraction(m, d)

    plates = []
    for depth in depths_mm:
        try:
            layers = _whole_layers(depth, frame)
        except ValueError as e:
            plates.append(Plate(float(depth), 0.0, float("nan"), None, d.solid.clone(), str(e)))
            continue
        lo, hi = -reach, reach
        m_lo, v_lo = at(layers, lo)
        m_hi, v_hi = at(layers, hi)
        for _ in range(48):  # the fraction is a step function of the offset
            mid = 0.5 * (lo + hi)
            m_mid, v_mid = at(layers, mid)
            if v_mid < volume_fraction:
                lo, m_lo, v_lo = mid, m_mid, v_mid
            else:
                hi, m_hi, v_hi = mid, m_mid, v_mid
        offset, m, v = min(
            ((lo, m_lo, v_lo), (hi, m_hi, v_hi)), key=lambda c: abs(c[2] - volume_fraction)
        )
        skipped = ""
        if abs(v - volume_fraction) > mass_tol * volume_fraction:
            skipped = (
                f"closest fraction {v:.4f} misses {volume_fraction:.4f} by over {mass_tol:.0%}"
            )
        elif not anchors_attached(m, anchors):
            skipped = "the equal-mass offset detaches an anchor"
        J = None if skipped else float(objective(evaluate(m)))
        plates.append(Plate(float(depth), float(offset), v, J, m, skipped))
    candidates = [q for q in plates if not q.skipped]
    if not candidates:
        raise ValueError(
            "no plate depth reaches the target mass with every anchor attached: "
            + "; ".join(f"{q.depth_mm} mm: {q.skipped}" for q in plates)
        )
    best = min(candidates, key=lambda q: q.J)
    return PlateSweep(float(volume_fraction), tuple(plates), best)
