"""The conditions drawn into a frame: loads, uncertainty bands, supports, regions and a legend.

`items_for(scene_frame, grid, up_axis)` turns a `SceneFrame` (`viz.scene`) into backend-neutral
geometry (`Items`) that `render.render_frame` draws with VTK or matplotlib, and `draw_legend`
writes the legend and the problem's credit lines on the image. `render_design_png` gives static
design figures the same overlays.

What is drawn: an arrow per loaded region, colour by case, length proportional to force against
the scene's largest; an arrow that would be shorter than `ARROW_MIN` of the longest is drawn at
that length with a dashed shaft and a smaller, detached head, so it reads as enlarged; a
direction band in one plane is a flat translucent fan between its edge rays (a cone only for a
band that is not planar); one thin arrow per scenario of a discrete-scenario case; a ring for a
couple; hatched pads on the supports; keep-in (solid) cells in grey; keep-out (void) boxes as
red outlines, irregular void as a faint envelope; the design domain as a faint box. A recent
change pulses in a highlight colour, with the previous state as a grey ghost. The matplotlib
fallback draws arrows (enlarged ones dashed), rays, fans, rings, pads and outlines, not cones or
shells.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import NamedTuple

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage

from trabec.viz.grid import GridMeta
from trabec.viz.render import (
    Camera,
    Color,
    Style,
    Surface,
    _font,
    _Layout,
    _VtkScene,
    isosurface,
    render_frame,
    resolve_backend,
)
from trabec.viz.scene import LoadGroup, SceneFrame, SceneSpec, SupportPatch

# categorical colours by case (in the scene's case order); none of them is the material blue
CASE_COLOURS: tuple[Color, ...] = (
    (0.93, 0.36, 0.05),  # orange
    (0.80, 0.11, 0.38),  # crimson
    (0.52, 0.26, 0.78),  # purple
    (0.05, 0.60, 0.42),  # green
    (0.83, 0.62, 0.02),  # amber
    (0.55, 0.34, 0.18),  # brown
    (0.94, 0.42, 0.68),  # pink
    (0.08, 0.66, 0.78),  # cyan
    (0.55, 0.66, 0.08),  # olive
    (0.36, 0.20, 0.55),  # indigo
)
HIGHLIGHT: Color = (1.0, 0.92, 0.25)
GHOST: Color = (0.70, 0.71, 0.74)
SUPPORT: Color = (0.26, 0.28, 0.33)
KEEP_IN: Color = (0.60, 0.61, 0.64)
KEEP_OUT: Color = (0.86, 0.24, 0.24)
DOMAIN_BOX: Color = (0.38, 0.43, 0.53)
ENVELOPE: Color = (0.55, 0.60, 0.70)
ARROW_SPAN = 0.30  # longest arrow, as a share of the scene's largest grid side
# shortest arrow, as a share of the longest: a smaller load is drawn at this length, dashed
ARROW_MIN = 0.32
LENGTH_NOTE = "length ∝ force; dashed = enlarged for visibility"
# An enlarged arrow: a shaft of DASHES dashes with equal gaps, and a smaller head detached from
# the shaft by a gap of HEAD_GAP head radii. The gaps are sized from the radii, so they stay open
# at any thickness and from any elevation (the head's base disc, seen from above or below, covers
# up to one head radius of the gap); an outline on a thin arrow fills in instead. The head is
# sized from the arrow's length alone, so a thin (scenario) arrow and a full one carry the same
# head and differ only in their shafts: a head scaled with a thin shaft is too small to show a
# direction. At ARROW_MIN these shares are 0.4 of a normal head's length and 0.55 of its radius.
# A normal arrow's head, as a share of the longest arrow (ARROW_SPAN).
TIP_LEN = 0.22
TIP_R = 0.075
DASHES = 2
HEAD_LEN = 0.275  # enlarged head length, as a share of the arrow's length (0.4 TIP_LEN / ARROW_MIN)
HEAD_R = 0.129  # enlarged head radius, as a share of the arrow's length (0.55 TIP_R / ARROW_MIN)
SHAFT_R = 0.7  # enlarged shaft radius, as a share of the arrow's own shaft
HEAD_GAP = 1.5


def _mix(a: Color, b: Color, t: float) -> Color:
    t = float(np.clip(t, 0.0, 1.0))
    return tuple((1 - t) * x + t * y for x, y in zip(a, b, strict=True))


def case_colour(spec: SceneSpec, case: str) -> Color:
    names = list(spec.cases)
    i = names.index(case) if case in names else len(names)
    return CASE_COLOURS[i % len(CASE_COLOURS)]


@dataclass(frozen=True)
class _Arrow:
    start: np.ndarray
    end: np.ndarray
    tip_len: float
    tip_r: float
    shaft_r: float
    colour: Color
    opacity: float = 1.0
    enlarged: bool = False  # drawn longer than its force says (ARROW_MIN): dashed shaft


@dataclass(frozen=True)
class _Fan:
    """A flat sector of directions from `apex`: `dirs` (M, 3) unit vectors across the band."""

    apex: np.ndarray
    dirs: np.ndarray
    length: float
    colour: Color
    opacity: float


@dataclass(frozen=True)
class _Cone:
    apex: np.ndarray
    opening: np.ndarray  # unit vector from the apex towards the base
    height: float
    half_deg: float
    colour: Color
    opacity: float


@dataclass(frozen=True)
class _Line:
    a: np.ndarray
    b: np.ndarray
    radius: float
    colour: Color
    opacity: float = 1.0


@dataclass(frozen=True)
class _Ring:
    centre: np.ndarray
    axis: np.ndarray
    radius: float
    tube_r: float
    colour: Color
    opacity: float = 1.0


@dataclass(frozen=True)
class _Box:
    lo: np.ndarray
    hi: np.ndarray
    colour: Color
    opacity: float = 1.0
    hatch: bool = False
    outline: bool = False  # edges only


@dataclass
class Items:
    """Backend-neutral overlay geometry of one frame, in the oriented world axes."""

    arrows: list[_Arrow] = field(default_factory=list)
    cones: list[_Cone] = field(default_factory=list)
    fans: list[_Fan] = field(default_factory=list)
    lines: list[_Line] = field(default_factory=list)
    rings: list[_Ring] = field(default_factory=list)
    boxes: list[_Box] = field(default_factory=list)
    shells: list[tuple[Surface, Color, float]] = field(default_factory=list)
    extent: np.ndarray | None = None  # (2, 3) box holding the grid and every item
    solid: np.ndarray | None = None  # keep-in mask on `solid_grid`, for the surface colours
    solid_grid: GridMeta | None = None
    field: np.ndarray | None = None  # per-cell scalar on `field_grid`
    field_grid: GridMeta | None = None
    field_max: float | None = None

    def colours(self, s: Surface, style: Style) -> np.ndarray | None:
        """(V, 3) uint8 vertex colours of the solid surface, or None for the plain material."""
        if self.field is not None:
            v = _sample_cells(self.field, self.field_grid, s.verts)
            rgb = field_colours(v, self.field, self.field_max)
            return np.round(rgb * 255).astype(np.uint8)
        if self.solid is None or not self.solid.any():
            return None
        w = _sample_cells(self.solid.astype(np.float32), self.solid_grid, s.verts)
        w = np.clip((w - 0.15) / 0.3, 0.0, 1.0)[:, None]
        rgb = (1 - w) * np.asarray(style.material) + w * np.asarray(KEEP_IN)
        return np.round(rgb * 255).astype(np.uint8)

    def points(self) -> np.ndarray:
        pts = [np.zeros((0, 3))]
        for a in self.arrows:
            pts.append(np.stack([a.start, a.end]))
        for c in self.cones:
            r = c.height * math.tan(math.radians(min(c.half_deg, 80.0)))
            base = c.apex + c.opening * c.height
            pts.append(np.stack([c.apex, base - r, base + r]))
        for f in self.fans:
            pts.append(f.apex + f.dirs * f.length)
        for ln in self.lines:
            pts.append(np.stack([ln.a, ln.b]))
        for g in self.rings:
            pts.append(np.stack([g.centre - g.radius, g.centre + g.radius]))
        for b in self.boxes:
            pts.append(np.stack([b.lo, b.hi]))
        return np.concatenate(pts)

    def add_vtk(self, scene: _VtkScene) -> None:
        _add_vtk_items(scene, self)

    def add_mpl(self, ax) -> None:
        _add_mpl_items(ax, self)


def _sample_cells(values: np.ndarray, grid: GridMeta, pts: np.ndarray) -> np.ndarray:
    c = (np.asarray(pts, float) - np.asarray(grid.origin, float)) / grid.h - 0.5
    v = np.nan_to_num(np.asarray(values, dtype=np.float64), nan=0.0)
    return ndimage.map_coordinates(v, c.T, order=1, mode="nearest")


def field_range(field: np.ndarray) -> tuple[float, float, bool]:
    """(lo, hi, log): the colour range of a per-cell field. A nonnegative field is shown on a
    log scale over the three decades below its 99th percentile; one with negative values
    linearly between its 1st and 99th percentiles."""
    v = np.asarray(field, dtype=np.float64)
    v = v[np.isfinite(v)]
    if v.size == 0:
        return 0.0, 1.0, False
    if (v < 0).any() or not (v > 0).any():
        lo, hi = np.percentile(v, [1, 99])
        return float(lo), float(hi if hi > lo else lo + 1.0), False
    hi = math.log10(float(np.percentile(v[v > 0], 99)))
    return hi - 3.0, hi, True


def field_colours(
    values: np.ndarray, field: np.ndarray, field_max: float | None = None
) -> np.ndarray:
    """(N, 3) float colours of field samples `values` on the colour range of `field`, or on
    0 to `field_max` (blue to red), the same in every frame."""
    import matplotlib

    if field_max is not None:
        t = np.clip(np.asarray(values, dtype=np.float64) / field_max, 0.0, 1.0)
        return matplotlib.colormaps["turbo"](0.08 + 0.84 * t)[:, :3]
    lo, hi, log = field_range(field)
    v = np.asarray(values, dtype=np.float64)
    if log:
        v = np.log10(np.maximum(v, 10.0**lo))
    t = np.clip((v - lo) / (hi - lo), 0.0, 1.0)
    return matplotlib.colormaps["inferno"](0.12 + 0.83 * t)[:, :3]


# --- orientation (camera.up_axis != 2)


def _perm(up_axis: int) -> tuple[int, int, int]:
    return {0: (1, 2, 0), 1: (2, 0, 1), 2: (0, 1, 2)}[up_axis]


def _pv(v, perm):
    return None if v is None else tuple(float(v[p]) for p in perm)


def _orient_spec(spec: SceneSpec, perm) -> SceneSpec:
    loads = tuple(
        replace(
            g,
            centroid=_pv(g.centroid, perm),
            force=_pv(g.force, perm),
            band_edges=None if g.band_edges is None else tuple(_pv(e, perm) for e in g.band_edges),
            band_normal=_pv(g.band_normal, perm),  # a cyclic permutation keeps cross products
            scenarios=tuple(_pv(s, perm) for s in g.scenarios),
            moment=_pv(g.moment, perm),
        )
        for g in spec.loads
    )
    supports = tuple(
        replace(
            s,
            centroid=_pv(s.centroid, perm),
            lo=_pv(s.lo, perm),
            hi=_pv(s.hi, perm),
            normal_axis=perm.index(s.normal_axis),
        )
        for s in spec.supports
    )
    g = spec.grid
    grid = GridMeta(tuple(g.shape[p] for p in perm), g.h, tuple(g.origin[p] for p in perm), g.units)
    return replace(
        spec,
        grid=grid,
        loads=loads,
        supports=supports,
        solid=np.transpose(spec.solid, perm),
        void=np.transpose(spec.void, perm),
    )


def _orient_frame(sf: SceneFrame, up_axis: int) -> SceneFrame:
    if up_axis == 2:
        return sf
    perm = _perm(up_axis)
    return replace(
        sf,
        spec=_orient_spec(sf.spec, perm),
        previous=None if sf.previous is None else _orient_spec(sf.previous, perm),
        field=None if sf.field is None else np.transpose(sf.field, perm),
        fit=None if sf.fit is None else np.asarray(sf.fit)[:, list(perm)],
    )


# --- geometry


_REGIONS: dict[int, tuple] = {}  # id(spec) -> (spec, keep-out boxes, envelope surface)


def _regions(spec: SceneSpec) -> tuple[list[tuple[np.ndarray, np.ndarray]], Surface | None]:
    """Keep-out boxes (void components that fill at least 60 % of their bounding box) and, if
    any void is irregular (e.g. everything outside a rounded envelope), the envelope surface
    of the non-void cells."""
    hit = _REGIONS.get(id(spec))
    if hit is not None and hit[0] is spec:
        return hit[1], hit[2]
    g = spec.grid
    o = np.asarray(g.origin, float)
    labels, n = ndimage.label(spec.void)
    boxes, irregular = [], False
    for sl in ndimage.find_objects(labels):
        lo = np.array([s.start for s in sl])
        hi = np.array([s.stop for s in sl])
        count = int((labels[sl] > 0).sum())
        if count / float(np.prod(hi - lo)) >= 0.6:
            boxes.append((o + lo * g.h, o + hi * g.h))
        else:
            irregular = True
    shell = None
    if irregular:
        shell = isosurface((~spec.void).astype(np.float32), g, 0.5, 1)
    if len(_REGIONS) > 16:
        _REGIONS.clear()
    _REGIONS[id(spec)] = (spec, boxes, shell)
    return boxes, shell


def _perpendicular(d: np.ndarray) -> np.ndarray:
    axis = np.eye(3)[int(np.argmin(np.abs(d)))]
    n = np.cross(d, axis)
    return n / np.linalg.norm(n)


class _Sizes(NamedTuple):
    span: float  # longest arrow
    tip_len: float
    tip_r: float
    shaft_r: float
    fmax: float
    gap: float  # arrows stop short of their point by this much, so the head is not buried


def _sizes(spec: SceneSpec, previous: SceneSpec | None) -> _Sizes:
    lo, hi = spec.grid.extent
    span = ARROW_SPAN * float(np.max(hi - lo))
    fmax = max(spec.max_force, previous.max_force if previous is not None else 0.0)
    tip_len = TIP_LEN * span
    gap = max(0.5 * spec.grid.h, 0.25 * tip_len)
    return _Sizes(span, tip_len, TIP_R * span, 0.028 * span, fmax, gap)


def is_enlarged(force, fmax: float) -> bool:
    """True if an arrow of `force` is drawn longer than proportional (below ARROW_MIN of the
    scene's largest force `fmax`)."""
    return fmax > 0 and float(np.linalg.norm(force)) / fmax < ARROW_MIN


def _length(sz: _Sizes, f) -> tuple[float, bool]:
    """(length, enlarged): proportional to |f| against the largest force, at least ARROW_MIN
    of the longest arrow."""
    m = float(np.linalg.norm(f))
    frac = m / sz.fmax if sz.fmax > 0 else 1.0
    return sz.span * float(np.clip(frac, ARROW_MIN, 1.0)), is_enlarged(f, sz.fmax)


def _arrow(p, f, push, sz: _Sizes, colour, opacity=1.0, thin=1.0) -> _Arrow:
    length, enlarged = _length(sz, f)
    d = np.asarray(f, float) / np.linalg.norm(f)
    p = p - d * sz.gap if push else p + d * sz.gap
    start, end = (p - d * length, p) if push else (p, p + d * length)
    return _Arrow(
        start,
        end,
        sz.tip_len * min(thin * 1.25, 1.0),
        sz.tip_r * thin,
        sz.shaft_r * thin,
        colour,
        opacity,
        enlarged,
    )


@dataclass(frozen=True)
class DashedArrow:
    """How an enlarged arrow is drawn: shaft dashes, then a gap, then a head from `base` to the
    arrow's end."""

    dashes: list[tuple[np.ndarray, np.ndarray]]
    base: np.ndarray
    head_len: float
    head_r: float
    shaft_r: float


def dashed(a: _Arrow, n: int = DASHES) -> DashedArrow:
    """An enlarged arrow's parts: `n` dashes from the tail with gaps as long as a dash, and a
    head (HEAD_LEN, HEAD_R of the arrow's length, whatever its thickness) detached by HEAD_GAP
    head radii. The shaft is what is left: 1 - HEAD_LEN - HEAD_GAP * HEAD_R of the length."""
    vec = a.end - a.start
    length = float(np.linalg.norm(vec))
    d = vec / length
    head_len = HEAD_LEN * length
    head_r = HEAD_R * length
    shaft = length - head_len - HEAD_GAP * head_r
    unit = shaft / (2 * n - 1)
    dashes = [(a.start + d * (2 * k) * unit, a.start + d * (2 * k + 1) * unit) for k in range(n)]
    return DashedArrow(dashes, a.end - d * head_len, head_len, head_r, SHAFT_R * a.shaft_r)


def _fan_dirs(mean, lo, hi, half_deg: float, n: int = 33, normal=None) -> np.ndarray:
    """(n, 3) unit directions sweeping from edge `lo` through `mean` to edge `hi` in their
    plane (the whole circle for a band of 180 degrees). `normal`, if given, is the plane's
    normal; otherwise the plane comes from the edges."""
    d = np.asarray(mean, float) / np.linalg.norm(mean)
    e_lo = np.asarray(lo, float) / np.linalg.norm(lo)
    e_hi = np.asarray(hi, float) / np.linalg.norm(hi)
    if normal is not None:
        normal = np.asarray(normal, float)
        normal = normal - (normal @ d) * d
    else:
        normal = np.cross(d, e_hi)
    if np.linalg.norm(normal) < 1e-9:
        normal = np.cross(d, e_hi)
    if np.linalg.norm(normal) < 1e-9:
        normal = np.cross(e_lo, d)
    if np.linalg.norm(normal) < 1e-9:
        normal = _perpendicular(d)  # edges (anti)parallel to the mean: plane not recoverable
    normal = normal / np.linalg.norm(normal)
    side = np.cross(normal, d)

    def angle(v):
        return math.atan2(float(np.cross(d, v) @ normal), float(d @ v))

    a0, a1 = angle(e_lo), angle(e_hi)
    if half_deg >= 180.0:
        a0, a1 = -math.pi, math.pi
    a0, a1 = min(a0, 0.0), max(a1, 0.0)
    t = np.linspace(a0, a1, n)
    return np.cos(t)[:, None] * d + np.sin(t)[:, None] * side


def _offsets(loads: tuple[LoadGroup, ...], h: float, sz: _Sizes) -> dict[int, np.ndarray]:
    """Arrows of several cases on one region and in about one direction sit side by side."""
    groups: dict[tuple, list[int]] = {}
    for i, g in enumerate(loads):
        f = np.asarray(g.force)
        if g.moment is not None or g.scenarios or not f.any():
            continue
        d = f / np.linalg.norm(f)
        key = tuple(np.round(np.asarray(g.centroid) / (0.25 * h)).astype(int))
        key += tuple(np.round(d * 4).astype(int))  # directions within ~15 degrees
        groups.setdefault(key, []).append(i)
    out = {}
    for members in groups.values():
        if len(members) < 2:
            continue
        g0 = loads[members[0]]
        d = np.asarray(g0.force) / np.linalg.norm(g0.force)
        n = _perpendicular(d)
        step = 2.6 * sz.tip_r
        for k, i in enumerate(members):
            out[i] = n * step * (k - (len(members) - 1) / 2)
    return out


def _load_items(items: Items, g: LoadGroup, sz: _Sizes, colour, opacity, offset, thick=1.0):
    p = np.asarray(g.centroid, float) + offset
    if g.moment is not None:
        m = np.asarray(g.moment, float)
        axis = m / np.linalg.norm(m)
        items.rings.append(
            _Ring(
                p + axis * 2 * sz.shaft_r,
                axis,
                0.22 * sz.span,
                0.8 * sz.shaft_r * thick,
                colour,
                opacity,
            )
        )
        return
    if g.scenarios:
        for s in g.scenarios:
            if np.linalg.norm(s) > 0:
                items.arrows.append(_arrow(p, s, g.push, sz, colour, opacity, thin=0.55 * thick))
        return
    a = _arrow(p, g.force, g.push, sz, colour, opacity, thin=thick)
    items.arrows.append(a)
    length = float(np.linalg.norm(a.end - a.start))
    if g.band_deg is not None and opacity >= 1.0:
        d = np.asarray(g.force, float) / np.linalg.norm(g.force)
        sign = -1.0 if g.push else 1.0
        if g.band_planar:
            dirs = _fan_dirs(g.force, *g.band_edges, g.band_deg, normal=g.band_normal)
            items.fans.append(_Fan(p, sign * dirs, length, colour, 0.25))
        else:
            items.cones.append(_Cone(p, sign * d, length, g.band_deg, colour, 0.22))
        for e in g.band_edges:
            de = np.asarray(e, float) / np.linalg.norm(e)
            oe = -de if g.push else de
            items.lines.append(_Line(p, p + oe * length, 0.35 * sz.shaft_r, colour, 0.9))


def _support_box(s: SupportPatch, h: float, size: float, colour, opacity, hatch=True) -> _Box:
    lo = np.asarray(s.lo, float) - 0.5 * h
    hi = np.asarray(s.hi, float) + 0.5 * h
    a = s.normal_axis
    t = max(0.6 * h, 0.02 * size)
    face = s.lo[a]
    lo[a], hi[a] = sorted((face, face + s.side * t))
    return _Box(lo, hi, colour, opacity, hatch=hatch)


def _overlay_items(sf: SceneFrame, grid: GridMeta) -> Items:
    spec, prev, diff = sf.spec, sf.previous, sf.diff
    items = Items()
    sz = _sizes(spec, prev)
    h = spec.grid.h
    lo, hi = spec.grid.extent
    size = float(np.max(hi - lo))
    pulse = float(np.clip(sf.pulse, 0.0, 1.0))

    # regions: design domain box, keep-out boxes, irregular void as a faint envelope
    o = np.asarray(spec.grid.origin, float)
    design = spec.design
    if design.any():
        idx = np.argwhere(design)
        items.boxes.append(
            _Box(o + idx.min(0) * h, o + (idx.max(0) + 1) * h, DOMAIN_BOX, 0.35, outline=True)
        )
    boxes, shell = _regions(spec)
    for blo, bhi in boxes:
        items.boxes.append(_Box(blo, bhi, KEEP_OUT, 0.75, outline=True))
    if shell is not None:
        items.shells.append((shell, ENVELOPE, 0.07))
    items.solid, items.solid_grid = spec.solid, spec.grid
    if sf.field is not None:
        items.field, items.field_grid, items.field_max = sf.field, grid, sf.field_max

    # supports (changed ones pulse; the old place is a ghost)
    for i, s in enumerate(spec.supports):
        c = _mix(SUPPORT, HIGHLIGHT, 0.85 * pulse) if i in diff.supports else SUPPORT
        items.boxes.append(_support_box(s, h, size, c, 1.0))
    if prev is not None:
        for j in diff.ghost_supports:
            items.boxes.append(_support_box(prev.supports[j], h, size, GHOST, 0.35, hatch=False))

    # loads
    offsets = _offsets(spec.loads, h, sz)
    zero = np.zeros(3)
    for i, g in enumerate(spec.loads):
        c = case_colour(spec, g.case)
        thick = 1.0
        if i in diff.loads and pulse > 0:
            c = _mix(c, HIGHLIGHT, 0.75 * pulse)
            thick = 1.0 + 0.4 * pulse
        _load_items(items, g, sz, c, 1.0, offsets.get(i, zero), thick)
    if prev is not None:
        prev_offsets = _offsets(prev.loads, h, sz)
        for j in diff.ghost_loads:
            _load_items(items, prev.loads[j], sz, GHOST, 0.4, prev_offsets.get(j, zero))

    pts = np.concatenate([items.points(), grid.extent, spec.grid.extent])
    if sf.fit is not None:
        pts = np.concatenate([pts, np.asarray(sf.fit, float)])
    items.extent = np.stack([pts.min(0), pts.max(0)])
    return items


def items_for(scene: SceneFrame, grid: GridMeta, up_axis: int = 2) -> Items:
    """The overlay geometry of `scene` for a density grid `grid` already oriented for
    `up_axis` (as `render.render_frame` does), with `extent` holding the grid and every item."""
    return _overlay_items(_orient_frame(scene, up_axis), grid)


def overlay_extent(spec: SceneSpec) -> np.ndarray:
    """(2, 3) box holding the grid and every overlay of `spec` (z up), e.g. to fit one camera
    to all periods of a recording (`SceneFrame.fit`)."""
    return _overlay_items(SceneFrame(spec), spec.grid).extent


# --- VTK


def _matrix(vtk, origin, xdir, scale: float):
    """vtkTransform mapping the unit x axis onto `xdir` (scaled), at `origin`."""
    x = np.asarray(xdir, float) / np.linalg.norm(xdir)
    y = _perpendicular(x)
    z = np.cross(x, y)
    m = vtk.vtkMatrix4x4()
    for r in range(3):
        m.SetElement(r, 0, x[r] * scale)
        m.SetElement(r, 1, y[r] * scale)
        m.SetElement(r, 2, z[r] * scale)
        m.SetElement(r, 3, float(origin[r]))
    t = vtk.vtkTransform()
    t.SetMatrix(m)
    return t


def _transformed(vtk, source, transform):
    f = vtk.vtkTransformFilter()
    f.SetInputConnection(source.GetOutputPort())
    f.SetTransform(transform)
    f.Update()
    return f.GetOutput()


def _tube(vtk, pts: np.ndarray, radius: float):
    points = vtk.vtkPoints()
    for p in pts:
        points.InsertNextPoint(*p)
    line = vtk.vtkPolyLine()
    line.GetPointIds().SetNumberOfIds(len(pts))
    for i in range(len(pts)):
        line.GetPointIds().SetId(i, i)
    cells = vtk.vtkCellArray()
    cells.InsertNextCell(line)
    pd = vtk.vtkPolyData()
    pd.SetPoints(points)
    pd.SetLines(cells)
    tube = vtk.vtkTubeFilter()
    tube.SetInputData(pd)
    tube.SetRadius(radius)
    tube.SetNumberOfSides(14)
    tube.CappingOn()
    tube.Update()
    return tube.GetOutput()


def _cone_pd(vtk, apex, opening, height, radius, resolution=40, capped=False):
    cone = vtk.vtkConeSource()
    cone.SetHeight(height)
    cone.SetRadius(radius)
    cone.SetResolution(resolution)
    cone.SetCapping(capped)
    opening = np.asarray(opening, float)
    cone.SetDirection(*(-opening))  # VTK's cone points from its base to its apex
    cone.SetCenter(*(np.asarray(apex, float) + opening * height / 2))
    cone.Update()
    return cone.GetOutput()


def _fan_pd(vtk, f: _Fan):
    """Triangle fan from the apex to the rim points apex + dirs * length."""
    points = vtk.vtkPoints()
    points.InsertNextPoint(*f.apex)
    for q in f.apex + f.dirs * f.length:
        points.InsertNextPoint(*q)
    polys = vtk.vtkCellArray()
    for i in range(1, len(f.dirs)):
        tri = vtk.vtkTriangle()
        for k, pid in enumerate((0, i, i + 1)):
            tri.GetPointIds().SetId(k, pid)
        polys.InsertNextCell(tri)
    pd = vtk.vtkPolyData()
    pd.SetPoints(points)
    pd.SetPolys(polys)
    return pd


def _hatch_texture(vtk):
    from vtkmodules.util.numpy_support import numpy_to_vtk

    n = 64
    yy, xx = np.mgrid[0:n, 0:n]
    stripe = ((xx + yy) % 16) < 5
    rgb = np.where(stripe[..., None], 120, 255).astype(np.uint8) * np.ones(3, np.uint8)
    img = vtk.vtkImageData()
    img.SetDimensions(n, n, 1)
    arr = numpy_to_vtk(rgb.reshape(-1, 3), deep=True)
    arr.SetNumberOfComponents(3)
    img.GetPointData().SetScalars(arr)
    tex = vtk.vtkTexture()
    tex.SetInputData(img)
    tex.InterpolateOn()
    tex.RepeatOn()
    return tex


def _add_vtk_items(scene: _VtkScene, items: Items) -> None:
    vtk = scene.vtk
    lw = max(1.0, 1.6 * scene.win.GetSize()[1] / 720.0)
    for surf, colour, opacity in items.shells:
        scene.add_surface(surf, colour, opacity, 0.0)
    for b in items.boxes:
        if b.outline:
            src = vtk.vtkOutlineSource()
            src.SetBounds(b.lo[0], b.hi[0], b.lo[1], b.hi[1], b.lo[2], b.hi[2])
            src.Update()
            scene.add_source(src.GetOutput(), b.colour, b.opacity, lighting=False, line_width=lw)
            continue
        src = vtk.vtkCubeSource()
        src.SetBounds(b.lo[0], b.hi[0], b.lo[1], b.hi[1], b.lo[2], b.hi[2])
        src.Update()
        tex = None
        if b.hatch:
            if getattr(scene, "hatch", None) is None:
                scene.hatch = _hatch_texture(vtk)
            tex = scene.hatch
        scene.add_source(src.GetOutput(), b.colour, b.opacity, texture=tex)
    for c in items.cones:
        r = c.height * math.tan(math.radians(min(c.half_deg, 80.0)))
        scene.add_source(_cone_pd(vtk, c.apex, c.opening, c.height, r), c.colour, c.opacity)
    for f in items.fans:
        scene.add_source(_fan_pd(vtk, f), f.colour, f.opacity)
    for ln in items.lines:
        scene.add_source(_tube(vtk, np.stack([ln.a, ln.b]), ln.radius), ln.colour, ln.opacity)
    for a in items.arrows:
        vec = a.end - a.start
        length = float(np.linalg.norm(vec))
        src = vtk.vtkArrowSource()
        src.SetTipLength(min(a.tip_len / length, 0.9))
        src.SetTipRadius(a.tip_r / length)
        src.SetShaftRadius(a.shaft_r / length)
        if a.enlarged:
            # dashed shaft and a detached, smaller head
            parts = dashed(a)
            for p0, p1 in parts.dashes:
                scene.add_source(_tube(vtk, np.stack([p0, p1]), parts.shaft_r), a.colour,
                                 a.opacity)  # fmt: skip
            head = _cone_pd(vtk, a.end, -vec / length, parts.head_len, parts.head_r, 32,
                            capped=True)  # fmt: skip
            scene.add_source(head, a.colour, a.opacity)
            continue
        src.SetTipResolution(32)
        src.SetShaftResolution(24)
        scene.add_source(_transformed(vtk, src, _matrix(vtk, a.start, vec, length)), a.colour,
                         a.opacity)  # fmt: skip
    for g in items.rings:
        u = _perpendicular(g.axis)
        v = np.cross(g.axis, u)
        t = np.radians(np.linspace(0.0, 300.0, 61))
        pts = g.centre + g.radius * (np.cos(t)[:, None] * u + np.sin(t)[:, None] * v)
        scene.add_source(_tube(vtk, pts, g.tube_r), g.colour, g.opacity)
        tangent = -np.sin(t[-1]) * u + np.cos(t[-1]) * v  # direction of turning about +axis
        head = 3.2 * g.tube_r
        scene.add_source(
            _cone_pd(vtk, pts[-1] + tangent * head, -tangent, head, 2.0 * g.tube_r, 24),
            g.colour,
            g.opacity,
        )


# --- matplotlib (fallback: arrows, rays, fans, rings, pads and outlines; no cones or shells)


def _box_edges(lo, hi):
    c = np.array(np.meshgrid(*zip(lo, hi, strict=True), indexing="ij")).reshape(3, -1).T
    out = []
    for i in range(8):
        for j in range(i + 1, 8):
            if np.count_nonzero(np.abs(c[i] - c[j]) > 1e-12) == 1:
                out.append((c[i], c[j]))
    return out


def _add_mpl_items(ax, items: Items) -> None:
    from mpl_toolkits.mplot3d.art3d import Line3DCollection, Poly3DCollection

    for f in items.fans:
        rim = f.apex + f.dirs * f.length
        tris = [np.stack([f.apex, rim[i], rim[i + 1]]) for i in range(len(rim) - 1)]
        ax.add_collection3d(Poly3DCollection(tris, facecolors=[(*f.colour, f.opacity)],
                                             linewidths=0))  # fmt: skip
    for b in items.boxes:
        rgba = (*b.colour, b.opacity)
        ax.add_collection3d(
            Line3DCollection(
                _box_edges(b.lo, b.hi), colors=[rgba], linewidths=2.5 if not b.outline else 1.0
            )
        )
    segs, cols = [], []
    for ln in items.lines:
        segs.append((ln.a, ln.b))
        cols.append((*ln.colour, ln.opacity))
    for g in items.rings:
        u = _perpendicular(g.axis)
        v = np.cross(g.axis, u)
        t = np.radians(np.linspace(0.0, 300.0, 31))
        pts = g.centre + g.radius * (np.cos(t)[:, None] * u + np.sin(t)[:, None] * v)
        segs += list(zip(pts[:-1], pts[1:], strict=True))
        cols += [(*g.colour, g.opacity)] * (len(pts) - 1)
    if segs:
        ax.add_collection3d(Line3DCollection(segs, colors=cols, linewidths=1.5))
    for a in items.arrows:
        vec = a.end - a.start
        rgba = (*a.colour, a.opacity)
        if a.enlarged:  # the same parts as in VTK: dashes, a gap, a detached smaller head
            parts = dashed(a)
            ax.add_collection3d(Line3DCollection(parts.dashes, colors=[rgba], linewidths=1.4))
            ax.quiver(*parts.base, *(a.end - parts.base), color=rgba, linewidth=2.0,
                      arrow_length_ratio=1.0)  # fmt: skip
            continue
        ax.quiver(
            *a.start,
            *vec,
            color=rgba,
            linewidth=2.0,
            arrow_length_ratio=min(a.tip_len / np.linalg.norm(vec), 0.9),
        )


# --- legend and credits (2-D, drawn on the image)


class LegendRow(NamedTuple):
    kind: str  # "arrow", "dashed" (an enlarged arrow), "ring", "support", "solid", "void"
    text: str
    colour: Color
    case: str = ""  # the load case of an arrow or ring row


def _amount(values: list[float], unit: str) -> str:
    vals = sorted({float(f"{v:.3g}") for v in values})
    if len(vals) == 1:
        return f"{vals[0]:.3g} {unit}"
    return f"{vals[0]:.3g}–{vals[-1]:.3g} {unit}"


def legend_rows(spec: SceneSpec, fmax: float | None = None) -> list[LegendRow]:
    """One row per loaded case (its force in N, its band or scenarios), then supports and
    regions. An arrow row is "dashed" when the case's arrows are drawn enlarged against `fmax`
    (the force of a full-length arrow; default the scene's largest), "(some dashed)" when only
    some of them are."""
    rows = []
    fmax = spec.max_force if fmax is None else fmax
    for case in spec.cases:
        groups = [g for g in spec.loads if g.case == case]
        if not groups:
            continue
        g = groups[0]
        colour = case_colour(spec, case)
        if g.moment is not None:
            moments = [float(np.linalg.norm(x.moment)) for x in groups if x.moment is not None]
            rows.append(LegendRow("ring", f"{case}  couple {_amount(moments, 'N·mm')}",
                                  colour, case))  # fmt: skip
            continue
        if g.scenarios:
            forces = [s for x in groups for s in x.scenarios if np.linalg.norm(s) > 0]
        else:
            forces = [x.force for x in groups if x.moment is None]
        text = f"{case}  {_amount([float(np.linalg.norm(f)) for f in forces], 'N')}"
        if g.band_deg is not None:
            shape = "fan" if g.band_planar else "cone"
            sigma = "" if g.sigma_deg is None else f", σ={g.sigma_deg:.0f}°"
            text += f"  ±{g.band_deg:.0f}° {shape} ({g.band_k:g}σ{sigma})"
        elif g.scenarios:
            text += f"  {sum(1 for q in g.probs if q > 0)} scenarios"
        enlarged = [is_enlarged(f, fmax) for f in forces]
        if any(enlarged) and not all(enlarged):
            text += "  (some dashed)"
        rows.append(LegendRow("dashed" if any(enlarged) else "arrow", text, colour, case))
    if spec.supports:
        rows.append(LegendRow("support", "fixed support", SUPPORT))
    if spec.solid.any():
        rows.append(LegendRow("solid", "keep-in (solid)", KEEP_IN))
    if spec.void.any():
        rows.append(LegendRow("void", "keep-out", KEEP_OUT))
    return rows


def legend_notes(spec: SceneSpec, fmax: float | None = None) -> list[str]:
    """The arrow-length notes under the legend: what length means, that dashed arrows are
    enlarged whenever one is, and the force of a full-length arrow (`fmax`, as in
    `legend_rows`)."""
    fmax = spec.max_force if fmax is None else fmax
    if fmax <= 0:
        return []
    dashed = any(r.kind == "dashed" for r in legend_rows(spec, fmax))
    first = LENGTH_NOTE if dashed else "length ∝ force"
    return [first, f"longest arrow = {fmax:.3g} N"]


def frame_fmax(sf: SceneFrame) -> float:
    """The force of a full-length arrow in this frame: the larger of the scene's and, during a
    change, the previous scene's, so the legend and the drawing agree."""
    return _sizes(sf.spec, sf.previous).fmax


def _rgba(c: Color, a: float = 1.0) -> tuple[int, int, int, int]:
    return (*(round(255 * x) for x in c), round(255 * a))


def _draw_credits(d: ImageDraw.ImageDraw, spec: SceneSpec, L: _Layout, bottom: int) -> None:
    """The problem's credit lines, the last one just above `bottom`, at the left."""
    cy = bottom - L.px(10)
    for line in reversed(spec.credits):
        font = _font(max(L.px(13), 8))
        d.text((L.px(20), cy), line, font=font, fill=(51, 65, 85, 235), anchor="lb")
        cy -= L.px(17)


def draw_legend(img: np.ndarray, sf: SceneFrame, style: Style, strip: float = 0.0) -> np.ndarray:
    """Legend (top right) and the problem's credit lines (bottom left, above the strip)."""
    h, w = img.shape[:2]
    L = _Layout(w, h)
    base = Image.fromarray(img).convert("RGBA")
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    spec = sf.spec
    fmax = frame_fmax(sf)
    # with a fixed colour scale the colours are the subject: a colour bar alone, so that the
    # legend stays clear of the shape
    rows = legend_rows(spec, fmax) if sf.field_max is None else []
    notes = legend_notes(spec, fmax) if sf.field_max is None else []
    font = _font(max(L.px(15), 9))
    small = _font(max(L.px(13), 8))
    changed = {spec.loads[i].case for i in sf.diff.loads} if sf.pulse > 0 else set()
    lh = L.px(22)
    nh = L.px(18)
    icon = L.px(30)
    pad = L.px(12)
    width = max([d.textlength(r.text, font=font) for r in rows] + [0.0]) + icon + L.px(8)
    width = max([width] + [d.textlength(t, font=small) for t in notes])
    bar = sf.field is not None
    if bar:  # the colour bar's label must fit, also without any legend row
        width = max(width, d.textlength(sf.field_label + "  (log, 3 decades)", font=small))
    height = len(rows) * lh + len(notes) * nh + (L.px(4) if notes else 0)
    height += L.px(44) if bar else 0
    if rows or notes or bar:
        x1 = w - L.px(20)
        x0 = x1 - int(width) - 2 * pad
        y0 = L.px(18)
        d.rounded_rectangle(
            (x0, y0, x1, y0 + height + 2 * pad), radius=L.px(10), fill=(255, 255, 255, 200)
        )
        y = y0 + pad
        for kind, text, colour, case in rows:
            cy = y + lh // 2
            ix0, ix1 = x0 + pad, x0 + pad + icon - L.px(6)
            if case and case in changed:
                d.rounded_rectangle(
                    (x0 + L.px(4), y, x1 - L.px(4), y + lh),
                    radius=L.px(6),
                    fill=_rgba(HIGHLIGHT, 0.55 * sf.pulse),
                )
            if kind in ("arrow", "dashed"):
                head = [(ix1, cy), (ix1 - L.px(9), cy - L.px(5)), (ix1 - L.px(9), cy + L.px(5))]
                shaft_end = ix1 - L.px(7)
                if kind == "arrow":
                    d.line([(ix0, cy), (shaft_end, cy)], fill=_rgba(colour), width=L.px(3))
                    d.polygon(head, fill=_rgba(colour))
                else:  # as drawn: DASHES pieces with equal gaps, a gap, a smaller head
                    hx = ix1 - L.px(6)
                    tip = [(ix1, cy), (hx, cy - L.px(4)), (hx, cy + L.px(4))]
                    unit = (hx - L.px(5) - ix0) / (2 * DASHES - 1)
                    for k in range(DASHES):
                        a0 = ix0 + 2 * k * unit
                        d.line([(a0, cy), (a0 + unit, cy)], fill=_rgba(colour), width=L.px(2))
                    d.polygon(tip, fill=_rgba(colour))
            elif kind == "ring":
                r = L.px(7)
                cx = (ix0 + ix1) // 2
                d.arc((cx - r, cy - r, cx + r, cy + r), 30, 330, fill=_rgba(colour), width=L.px(3))
            elif kind == "support":
                d.rectangle((ix0, cy - L.px(4), ix1, cy + L.px(4)), fill=_rgba(colour))
            elif kind == "solid":
                d.rectangle(
                    (ix0 + L.px(4), cy - L.px(7), ix1 - L.px(4), cy + L.px(7)), fill=_rgba(colour)
                )
            else:
                d.rectangle(
                    (ix0 + L.px(4), cy - L.px(7), ix1 - L.px(4), cy + L.px(7)),
                    outline=_rgba(colour),
                    width=L.px(2),
                )
            d.text((x0 + pad + icon, cy), text, font=font, fill=(30, 41, 59, 255), anchor="lm")
            y += lh
        if notes:
            y += L.px(4)
        for note in notes:
            d.text((x0 + pad, y), note, font=small, fill=(71, 85, 105, 255))
            y += nh
        if bar:
            import matplotlib

            lo_v, hi_v, log = field_range(sf.field)
            bx0, bx1 = x0 + pad, x1 - pad
            t = np.linspace(0, 1, max(bx1 - bx0, 2))
            if sf.field_max is not None:
                cols = field_colours(t * sf.field_max, sf.field, sf.field_max)
            else:
                cols = matplotlib.colormaps["inferno"](0.12 + 0.83 * t)[:, :3]
            for k, c in enumerate(cols):
                d.line([(bx0 + k, y + L.px(6)), (bx0 + k, y + L.px(18))], fill=_rgba(tuple(c)))
            label = sf.field_label or "field"
            if sf.field_max is not None:
                label += f"  0 – {sf.field_max:.3g}"
            else:
                label += " (log, 3 decades)" if log else f" ({lo_v:.3g} – {hi_v:.3g})"
            d.text((bx0, y + L.px(22)), label, font=small, fill=(30, 41, 59, 255))
    _draw_credits(d, spec, L, h - round(strip * h))
    return np.asarray(Image.alpha_composite(base, layer).convert("RGB"))


def render_design_png(
    design,
    scene: SceneSpec,
    path,
    *,
    views: tuple[Camera, ...] = (Camera(), Camera(azimuth=35.0, elevation=22.0)),
    size: tuple[int, int] = (960, 540),
    style: Style | None = None,
    title: str = "",
    grid: GridMeta | None = None,
    field: np.ndarray | None = None,
    field_label: str = "",
):
    """A PNG of a density `design` (array or tensor) with the conditions of `scene`, one tile
    per camera in `views` side by side, one legend. `grid` is the design's grid (default the
    scene's). Returns the path written."""
    from pathlib import Path

    grid = grid or scene.grid
    style = style or Style()
    style = replace(style, backend=resolve_backend(style.backend))
    sf = SceneFrame(scene, legend=False, field=field, field_label=field_label)
    tiles = [render_frame(design, grid, camera=c, style=style, size=size, scene=sf) for c in views]
    img = np.concatenate(tiles, axis=1)
    img = draw_legend(img, replace(sf, legend=True), style)
    if title:
        pil = Image.fromarray(img)
        L = _Layout(*size)
        ImageDraw.Draw(pil).text(
            (L.px(22), L.px(20)), title, font=_font(L.px(20), bold=True), fill=(30, 41, 59)
        )
        img = np.asarray(pil)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(img).save(path)
    return path


def heat_note(spec: SceneSpec) -> str:
    """The heat conditions in words ("" without any): the overlays draw forces, supports and
    regions, not heat."""
    parts = [f"{h.case} {h.power_W:.3g} W" for h in spec.heat]
    if spec.cooled:
        n = len(spec.cooled)
        parts.append(f"{n} area{'s' if n > 1 else ''} held at a temperature")
    return "heat (not drawn): " + ", ".join(parts) if parts else ""


def render_before_after_png(
    before: SceneSpec,
    after: SceneSpec,
    path,
    *,
    titles: tuple[str, str] = ("before", "after"),
    notes: tuple[str, str] = ("", ""),
    camera: Camera | None = None,
    size: tuple[int, int] = (960, 720),
    style: Style | None = None,
):
    """A PNG of the conditions of two scenes, `before` left and `after` right: the kept material
    alone, without a design. One camera holds both, so a move or a larger part shows at the same
    scale. Each side has its title, its note, its own legend (in a band above the drawing, so it
    hides nothing) and its credits. Returns the path written."""
    from pathlib import Path

    style = style or Style()
    style = replace(style, backend=resolve_backend(style.backend))
    extents = np.stack([overlay_extent(before), overlay_extent(after)])
    fit = np.stack([extents[:, 0].min(0), extents[:, 1].max(0)])
    w, h = size
    rows = max(len(legend_rows(s)) for s in (before, after))
    lines = max(len(legend_notes(s)) for s in (before, after))
    L = _Layout(w, h)
    band = min(L.px(22 * rows + 18 * lines + 60), h)
    tiles = []
    for spec, title, note in zip((before, after), titles, notes, strict=True):
        frame = SceneFrame(spec, legend=False, fit=fit)
        kept = spec.solid.astype(np.float32)
        img = render_frame(kept, spec.grid, camera=camera, style=style, size=size, scene=frame)
        # `draw_legend` sizes its text by the image: draw on one of `size` and keep the band
        blank = np.broadcast_to(img[:1, :1], img.shape).copy()  # the background's top colour
        top = draw_legend(blank, replace(frame, spec=replace(spec, credits=())), style)[:band]
        pil = Image.fromarray(np.concatenate([top, img]))
        d = ImageDraw.Draw(pil)
        _draw_credits(d, spec, L, band + h)
        d.text((L.px(22), L.px(20)), title, font=_font(L.px(20), bold=True), fill=(30, 41, 59))
        for i, line in enumerate(t for t in (note, heat_note(spec)) if t):
            at = (L.px(22), L.px(50 + 20 * i))
            d.text(at, line, font=_font(L.px(14)), fill=(71, 85, 105))
        tiles.append(np.asarray(pil))
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(np.concatenate(tiles, axis=1)).save(path)
    return path
