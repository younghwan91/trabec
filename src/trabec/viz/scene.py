"""What a frame shows besides the shape: loads, their uncertainty, supports and regions.

`scene_from_problem(problem, cases)` turns the generic problem data into a `SceneSpec`, the
overlay record a recording stores per period of conditions:

- loads: one `LoadGroup` per case and loaded region. The nodes a case loads are split into
  connected regions (26-neighbourhood on the nodes) and each region becomes one arrow at its
  node centroid carrying the summed nodal force. A direction-uncertain case also carries its
  k sigma band (the forces at theta0 -+ k sigma and the half-angle between them and the mean
  arrow); a discrete-scenario case carries the force of every scenario; a region whose forces
  sum to zero (a couple) carries its moment instead.
- supports: one `SupportPatch` per connected patch of fixed nodes (all three dofs fixed, the only
  kind of support a `LoadBasis` has).
- regions: the solid (keep-in) and void (keep-out) cell masks; the rest is the design domain.
- heat: one `HeatSource` per case and connected region of heat input nodes (split like the
  loads), carrying the summed power in W (and each scenario's power for a discrete case).
- cooled: one `SupportPatch` of kind "cooled" per connected patch of cooled (T = 0) nodes.

A conduction basis (one dof per node) has heat inputs in `F` and cooled nodes in `fixed`, so its
scene has heat and cooled faces but no loads or supports; a thermo-elastic basis keeps its forces
and supports and adds `thermal.Q` and `thermal.fixed`; an elastic basis has neither.

`diff_scenes(old, new)` says what changed between two periods, for the highlight and the caption
of a conditions event. Everything here reads the generic Problem, Domain, LoadBasis and Case
fields only, so any example works.
"""

from __future__ import annotations

import base64
import math
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np
from scipy import ndimage

from trabec.viz.grid import GridMeta

Vec = tuple[float, float, float]

_NODES = ndimage.generate_binary_structure(3, 3)  # 26-neighbourhood
_ZERO = (
    1e-9  # relative: a region whose net force is below this share of its nodal forces is a couple
)


def _np(t: Any) -> np.ndarray:
    if hasattr(t, "detach"):  # torch tensor, without importing torch
        t = t.detach().cpu().numpy()
    return np.asarray(t)


def _vec(v: Any) -> Vec:
    a = np.asarray(v, dtype=float).reshape(3)
    return (float(a[0]), float(a[1]), float(a[2]))


def _angle_deg(a: Any, b: Any) -> float:
    a, b = np.asarray(a, float), np.asarray(b, float)
    na, nb = np.linalg.norm(a), np.linalg.norm(b)
    if na == 0 or nb == 0:
        return 0.0
    return math.degrees(math.acos(float(np.clip(a @ b / (na * nb), -1.0, 1.0))))


@dataclass(frozen=True)
class LoadGroup:
    """One arrow: case `case`'s load on one connected region of nodes (mm, N).

    `force` is the summed nodal force: the case's mean coefficients for a Gaussian case, the
    load at its mean angle theta0 for a direction-uncertain case, the probability-weighted mean
    for a discrete-scenario case. `push`: the arrow ends at the centroid (it comes from the side
    with less material) rather than starting there.

    A direction band is stored as what is drawn: its half-angle, the forces at its two edges and
    its sigma multiple, plus the case's sigma itself (`sigma_deg`). `band_planar`: the band's
    directions lie in one plane (a fan); a Direction case turns one angle in the plane of its two
    basis forces, so its band is always planar. `band_normal` is that plane's unit normal: at a
    half-angle of 180 degrees both edges point opposite the mean and no longer fix the plane.
    False is for a band spread over a solid angle (drawn as a cone), which no Case kind produces
    today."""

    case: str
    index: int  # the region's number within its case (regions sorted by centroid)
    centroid: Vec
    force: Vec
    nodes: int
    push: bool = True
    band_deg: float | None = None  # half-angle of the k sigma direction band, degrees
    band_edges: tuple[Vec, Vec] | None = None  # force at theta0 - k sigma and at theta0 + k sigma
    band_k: float | None = None  # the sigma multiple of the band (k, or 1 when k = 0)
    sigma_deg: float | None = None  # the case's direction sigma, degrees
    band_planar: bool = True
    band_normal: Vec | None = None  # unit normal of a planar band's plane
    scenarios: tuple[Vec, ...] = ()  # force of each scenario on this region (zero if not loaded)
    probs: tuple[float, ...] = ()
    moment: Vec | None = None  # N mm about the centroid, for a region with no net force

    @property
    def magnitude(self) -> float:
        return float(np.linalg.norm(self.force))

    def to_json(self) -> dict:
        d = {
            "case": self.case,
            "index": self.index,
            "centroid": list(self.centroid),
            "force": list(self.force),
            "nodes": self.nodes,
            "push": self.push,
        }
        if self.band_deg is not None:
            d.update(
                band_deg=self.band_deg,
                band_edges=[list(e) for e in self.band_edges],
                band_k=self.band_k,
                sigma_deg=self.sigma_deg,
                band_planar=self.band_planar,
            )
            if self.band_normal is not None:
                d["band_normal"] = list(self.band_normal)
        if self.scenarios:
            d.update(scenarios=[list(s) for s in self.scenarios], probs=list(self.probs))
        if self.moment is not None:
            d["moment"] = list(self.moment)
        return d

    @classmethod
    def from_json(cls, d: dict) -> LoadGroup:
        edges = d.get("band_edges")
        return cls(
            case=str(d["case"]),
            index=int(d["index"]),
            centroid=_vec(d["centroid"]),
            force=_vec(d["force"]),
            nodes=int(d["nodes"]),
            push=bool(d.get("push", True)),
            band_deg=None if d.get("band_deg") is None else float(d["band_deg"]),
            band_edges=None if edges is None else (_vec(edges[0]), _vec(edges[1])),
            band_k=None if d.get("band_k") is None else float(d["band_k"]),
            sigma_deg=None if d.get("sigma_deg") is None else float(d["sigma_deg"]),
            band_planar=bool(d.get("band_planar", True)),
            band_normal=None if d.get("band_normal") is None else _vec(d["band_normal"]),
            scenarios=tuple(_vec(s) for s in d.get("scenarios", ())),
            probs=tuple(float(p) for p in d.get("probs", ())),
            moment=None if d.get("moment") is None else _vec(d["moment"]),
        )


@dataclass(frozen=True)
class SupportPatch:
    """A connected patch of fixed nodes: node bounding box `lo`..`hi` (mm), the axis it is
    flattest along and the side of it (+1 / -1 along that axis) with less material, where the
    pad is drawn."""

    centroid: Vec
    lo: Vec
    hi: Vec
    normal_axis: int
    side: int
    nodes: int
    kind: str = "fixed"  # "fixed": all dofs (a LoadBasis support); "cooled": T = 0 nodes

    def to_json(self) -> dict:
        return {
            "centroid": list(self.centroid),
            "lo": list(self.lo),
            "hi": list(self.hi),
            "normal_axis": self.normal_axis,
            "side": self.side,
            "nodes": self.nodes,
            "kind": self.kind,
        }

    @classmethod
    def from_json(cls, d: dict) -> SupportPatch:
        return cls(
            centroid=_vec(d["centroid"]),
            lo=_vec(d["lo"]),
            hi=_vec(d["hi"]),
            normal_axis=int(d["normal_axis"]),
            side=int(d["side"]),
            nodes=int(d["nodes"]),
            kind=str(d.get("kind", "fixed")),
        )


@dataclass(frozen=True)
class HeatSource:
    """Case `case`'s heat input on one connected region of nodes (mm, W).

    `power_W` is the summed nodal heat input under the case's mean coefficients (the
    probability-weighted mean for a discrete-scenario case, whose `scenarios_W` and `probs` give
    each scenario's power). `lo`..`hi` is the node bounding box; `area_mm2` is the product of its
    two other sides when the box is flat along exactly one axis (a heated face), else None."""

    case: str
    index: int  # the region's number within its case (regions sorted by centroid)
    centroid: Vec
    lo: Vec
    hi: Vec
    power_W: float
    nodes: int
    area_mm2: float | None = None
    scenarios_W: tuple[float, ...] = ()
    probs: tuple[float, ...] = ()

    def to_json(self) -> dict:
        return {
            "case": self.case,
            "index": self.index,
            "centroid": list(self.centroid),
            "lo": list(self.lo),
            "hi": list(self.hi),
            "power_W": self.power_W,
            "nodes": self.nodes,
            "area_mm2": self.area_mm2,
            "scenarios_W": list(self.scenarios_W),
            "probs": list(self.probs),
        }

    @classmethod
    def from_json(cls, d: dict) -> HeatSource:
        return cls(
            case=str(d["case"]),
            index=int(d["index"]),
            centroid=_vec(d["centroid"]),
            lo=_vec(d["lo"]),
            hi=_vec(d["hi"]),
            power_W=float(d["power_W"]),
            nodes=int(d["nodes"]),
            area_mm2=None if d.get("area_mm2") is None else float(d["area_mm2"]),
            scenarios_W=tuple(float(w) for w in d.get("scenarios_W", ())),
            probs=tuple(float(p) for p in d.get("probs", ())),
        )


@dataclass(frozen=True, eq=False)
class SceneSpec:
    """The conditions of one period, in world coordinates of the problem's cell grid."""

    grid: GridMeta
    loads: tuple[LoadGroup, ...]
    supports: tuple[SupportPatch, ...]
    solid: np.ndarray  # (nx, ny, nz) bool: always material (keep-in)
    void: np.ndarray  # (nx, ny, nz) bool: never material (keep-out)
    k: float = 0.0  # the std weight of the robust objective the band uses
    cases: tuple[str, ...] = ()  # case names in the problem's order (legend and colour order)
    credits: tuple[str, ...] = ()  # attribution lines every image of this problem must show
    heat: tuple[HeatSource, ...] = ()  # heat inputs (conduction and thermo-elasticity)
    cooled: tuple[SupportPatch, ...] = ()  # cooled (T = 0) patches, kind "cooled"

    def __post_init__(self):
        for name in ("solid", "void"):
            m = np.asarray(getattr(self, name), dtype=bool)
            if m.shape != tuple(self.grid.shape):
                raise ValueError(f"{name} mask {m.shape} does not match grid {self.grid.shape}")
            object.__setattr__(self, name, m)
        if not self.cases:
            names = list(dict.fromkeys(g.case for g in self.loads))
            object.__setattr__(self, "cases", tuple(names))

    @property
    def design(self) -> np.ndarray:
        return ~(self.solid | self.void)

    @property
    def max_force(self) -> float:
        """The largest arrow force of the scene (scenarios included), N; 0 without loads."""
        mags = [g.magnitude for g in self.loads]
        mags += [float(np.linalg.norm(s)) for g in self.loads for s in g.scenarios]
        return max(mags, default=0.0)

    def to_record(self) -> tuple[dict, dict[str, np.ndarray]]:
        """JSON metadata and the arrays (packed masks) a recording stores."""
        meta = {
            "grid": self.grid.to_json(),
            "loads": [g.to_json() for g in self.loads],
            "supports": [s.to_json() for s in self.supports],
            "k": self.k,
            "cases": list(self.cases),
            "credits": list(self.credits),
        }
        if self.heat:  # optional keys: an elastic scene stays as it was
            meta["heat"] = [h.to_json() for h in self.heat]
        if self.cooled:
            meta["cooled"] = [c.to_json() for c in self.cooled]
        arrays = {"solid": np.packbits(self.solid.ravel()), "void": np.packbits(self.void.ravel())}
        return meta, arrays

    @classmethod
    def from_record(cls, meta: dict, arrays: dict[str, np.ndarray]) -> SceneSpec:
        grid = GridMeta.from_json(meta["grid"])
        n = int(np.prod(grid.shape))

        def mask(name):
            return np.unpackbits(np.asarray(arrays[name]), count=n).astype(bool).reshape(grid.shape)

        return cls(
            grid=grid,
            loads=tuple(LoadGroup.from_json(g) for g in meta["loads"]),
            supports=tuple(SupportPatch.from_json(s) for s in meta["supports"]),
            solid=mask("solid"),
            void=mask("void"),
            k=float(meta.get("k", 0.0)),
            cases=tuple(meta.get("cases", ())),
            credits=tuple(meta.get("credits", ())),
            heat=tuple(HeatSource.from_json(h) for h in meta.get("heat", ())),
            cooled=tuple(SupportPatch.from_json(c) for c in meta.get("cooled", ())),
        )

    def to_json(self) -> dict:
        """One JSON object: `to_record`'s metadata plus the masks as base64 of their packed bits
        (`masks.encoding` says so), e.g. for a run's scene.json."""
        meta, arrays = self.to_record()
        masks = {name: base64.b64encode(a.tobytes()).decode("ascii") for name, a in arrays.items()}
        return {**meta, "masks": {"encoding": "packbits-base64", **masks}}

    @classmethod
    def from_json(cls, d: dict) -> SceneSpec:
        """The inverse of `to_json`; other top-level keys (a schema tag, units) are ignored."""
        masks = d["masks"]
        if masks.get("encoding") != "packbits-base64":
            raise ValueError(f"unknown mask encoding {masks.get('encoding')!r}")
        nbytes = (int(np.prod([int(n) for n in d["grid"]["shape"]])) + 7) // 8
        arrays = {}
        for name in ("solid", "void"):
            raw = base64.b64decode(masks[name], validate=True)  # no silently dropped characters
            if len(raw) != nbytes:  # a short mask would be padded with zeros or garbage
                raise ValueError(f"{name} mask has {len(raw)} bytes, the grid needs {nbytes}")
            arrays[name] = np.frombuffer(raw, dtype=np.uint8)
        return cls.from_record(d, arrays)


# ----------------------------------------------------------------------------- from a problem


def _node_points(grid: GridMeta, idx: np.ndarray) -> np.ndarray:
    return np.asarray(grid.origin, float) + idx * grid.h


def _active_at(active: np.ndarray, grid: GridMeta, pts: np.ndarray) -> np.ndarray:
    """Trilinear sample of the cell mask `active` at world points (0 outside the grid); a point
    on a face between a material and an empty cell reads 0.5."""
    c = (pts - np.asarray(grid.origin, float)) / grid.h - 0.5  # cell-centre index coordinates
    return ndimage.map_coordinates(active.astype(float), c.T, order=1, mode="constant", cval=0.0)


def _material_along(active, grid, p, d, length) -> float:
    ts = np.linspace(0.5 * grid.h, max(length, grid.h), 12)
    return float(_active_at(active, grid, p[None] + ts[:, None] * d[None]).sum())


def _case_coeff_support(case, R: int) -> np.ndarray:
    """(R,) bool: basis loads the case's distribution can put a nonzero coefficient on."""
    if case.direction is not None:
        used = np.zeros(R, dtype=bool)
        used[[case.direction.ix, case.direction.iy]] = True
        return used
    if case.scenarios is not None:
        return (np.abs(_np(case.scenarios.coeffs)) > 0).any(axis=0)
    return (np.abs(_np(case.mean)) > 0) | (np.abs(np.diag(_np(case.cov))) > 0)


def scene_from_problem(problem: Any, cases: list | None = None) -> SceneSpec:
    """The overlay record of `problem` under `cases` (default: the problem's own cases).

    Uses `problem.domain` (masks, h_mm, origin_mm), `problem.basis` (F, fixed, thermal),
    `problem.settings.k` (the band is k sigma; with k = 0 it is 1 sigma, so an uncertainty the
    mean still averages over stays visible) and `problem.credits`. A conduction basis (F with
    one dof per node) gives heat sources from F and cooled faces from `fixed`; a thermo-elastic
    one (`basis.thermal`) gives loads and supports as an elastic one does, plus heat sources from
    `thermal.Q` and cooled faces from `thermal.fixed`."""
    cases = list(problem.cases if cases is None else cases)
    dom = problem.domain
    solid, void = _np(dom.solid).astype(bool), _np(dom.void).astype(bool)
    grid = GridMeta(
        tuple(int(n) for n in solid.shape), float(dom.h_mm), tuple(float(o) for o in dom.origin_mm)
    )
    active = ~void
    k = float(problem.settings.k)
    basis = problem.basis
    F = _np(basis.F).astype(np.float64)  # (R, d, nx+1, ny+1, nz+1)
    fixed = _np(basis.fixed).astype(bool)
    thermal = getattr(basis, "thermal", None)
    loads: tuple[LoadGroup, ...] = ()
    supports: tuple[SupportPatch, ...] = ()
    heat: tuple[HeatSource, ...] = ()
    cooled: tuple[SupportPatch, ...] = ()
    if F.shape[1] == 1:  # conduction: F is the nodal heat input, fixed the cooled nodes
        heat = _heat_sources(F[:, 0], cases, grid)
        cooled = _support_patches(fixed, active, grid, kind="cooled")
    else:
        loads = _load_groups(F, cases, active, grid, k)
        supports = _support_patches(fixed, active, grid)
        if thermal is not None:
            heat = _heat_sources(_np(thermal.Q).astype(np.float64)[:, 0], cases, grid)
            cooled = _support_patches(_np(thermal.fixed).astype(bool), active, grid, kind="cooled")
    return SceneSpec(
        grid=grid,
        loads=loads,
        supports=supports,
        solid=solid,
        void=void,
        k=k,
        cases=tuple(c.name for c in cases),
        credits=tuple(getattr(problem, "credits", ())),
        heat=heat,
        cooled=cooled,
    )


def _regions(loaded: np.ndarray, grid: GridMeta) -> list[tuple[np.ndarray, np.ndarray]]:
    """The connected regions (26-neighbourhood) of the `loaded` nodes as (node indices, node
    points), sorted by centroid."""
    labels, n = ndimage.label(loaded, _NODES)
    out = []
    for r in range(1, n + 1):
        idx = np.argwhere(labels == r)
        pts = _node_points(grid, idx)
        out.append((tuple(np.round(pts.mean(axis=0), 9)), idx, pts))
    out.sort(key=lambda r: r[0])
    return [(idx, pts) for _, idx, pts in out]


def _load_groups(F: np.ndarray, cases: list, active, grid: GridMeta, k: float):
    R = F.shape[0]
    size = float(np.max(grid.extent[1] - grid.extent[0]))
    loads: list[LoadGroup] = []
    for case in cases:
        used = _case_coeff_support(case, R)
        if not used.any():
            continue
        loaded = np.abs(F[used]).sum(axis=(0, 1)) > 0
        j = 0
        for idx, pts in _regions(loaded, grid):
            c = pts.mean(axis=0)
            f_nodes = F[:, :, idx[:, 0], idx[:, 1], idx[:, 2]]  # (R, 3, N)
            S = f_nodes.sum(axis=2)  # (R, 3) summed force of each basis load on this region
            M = np.cross((pts - c)[None], f_nodes.transpose(0, 2, 1)).sum(axis=1)  # (R, 3)
            g = _group(case, j, c, len(idx), S, M, f_nodes, k)
            if g is None:
                continue
            loads.append(_placed(g, active, grid, 0.25 * size))
            j += 1
    return tuple(loads)


def _case_mean_coeffs(case) -> np.ndarray:
    """(R,) the coefficients a heat source's power is reported at: the mean for a Gaussian case,
    the mean angle for a direction case, the probability-weighted mean for a discrete one."""
    if case.direction is not None:
        d = case.direction
        c = np.zeros(len(_np(case.mean)))
        c[d.ix] += d.magnitude * math.cos(d.theta0)
        c[d.iy] += d.magnitude * math.sin(d.theta0)
        return c
    if case.scenarios is not None:
        return _np(case.scenarios.probs).astype(float) @ _np(case.scenarios.coeffs).astype(float)
    return _np(case.mean).astype(float)


def _flat_area(ext: np.ndarray, h: float) -> float | None:
    flat = np.isclose(ext, 0.0, rtol=0.0, atol=1e-9 * h)
    if int(flat.sum()) != 1:
        return None
    return float(np.prod(ext[~flat]))


def _heat_sources(Q: np.ndarray, cases: list, grid: GridMeta) -> tuple[HeatSource, ...]:
    """Q (R, nx+1, ny+1, nz+1) nodal heat input (W) per basis load -> one source per case and
    connected region it heats (regions with no heat under the case are skipped)."""
    R = Q.shape[0]
    out: list[HeatSource] = []
    for case in cases:
        used = _case_coeff_support(case, R)
        if not used.any():
            continue
        loaded = np.abs(Q[used]).sum(axis=0) > 0
        mean = _case_mean_coeffs(case)
        j = 0
        for idx, pts in _regions(loaded, grid):
            S = Q[:, idx[:, 0], idx[:, 1], idx[:, 2]].sum(axis=1)  # (R,) W per basis load
            scenarios: tuple[float, ...] = ()
            probs: tuple[float, ...] = ()
            if case.scenarios is not None:
                p = _np(case.scenarios.probs).astype(float)
                per = _np(case.scenarios.coeffs).astype(float) @ S
                power = float(p @ per)
                scenarios, probs = tuple(float(w) for w in per), tuple(float(q) for q in p)
                if not np.any(per):
                    continue
            else:
                power = float(mean @ S)
                # Deliberate: a region with no mean heat is not drawn, even when the case's
                # covariance gives it a spread around 0 W (an uncertain input with zero mean).
                # A heat box labelled "0 W" would read as a mistake; no problem has one today.
                # Like a load region whose mean force and moment are both zero (`_couple`).
                if power == 0.0:
                    continue
            lo, hi = pts.min(0), pts.max(0)
            out.append(
                HeatSource(
                    case=case.name,
                    index=j,
                    centroid=_vec(pts.mean(axis=0)),
                    lo=_vec(lo),
                    hi=_vec(hi),
                    power_W=power,
                    nodes=len(idx),
                    area_mm2=_flat_area(hi - lo, grid.h),
                    scenarios_W=scenarios,
                    probs=probs,
                )
            )
            j += 1
    return tuple(out)


def _group(case, j, c, count, S, M, f_nodes, k) -> LoadGroup | None:
    """The region's arrow under the case, None if the case puts no load on it."""
    scale = float(np.abs(f_nodes).sum(axis=(1, 2)).max()) or 1.0
    common = dict(case=case.name, index=j, centroid=_vec(c), nodes=count)
    if case.direction is not None:
        d = case.direction

        def at(t):
            return d.magnitude * (math.cos(t) * S[d.ix] + math.sin(t) * S[d.iy])

        force = at(d.theta0)
        moment = d.magnitude * (math.cos(d.theta0) * M[d.ix] + math.sin(d.theta0) * M[d.iy])
        if np.linalg.norm(force) <= _ZERO * scale * d.magnitude:
            return _couple(common, force, moment, scale * d.magnitude)
        if d.sigma <= 0:
            return LoadGroup(force=_vec(force), **common)
        band_k = k if k > 0 else 1.0
        t = band_k * d.sigma
        lo, hi = at(d.theta0 - t), at(d.theta0 + t)
        half = max(_angle_deg(force, lo), _angle_deg(force, hi))
        if band_k * d.sigma >= math.pi:  # the band covers every direction of the plane
            half = 180.0
        normal = np.cross(force, at(d.theta0 + math.pi / 2))
        nn = float(np.linalg.norm(normal))
        return LoadGroup(
            force=_vec(force),
            band_deg=half,
            band_edges=(_vec(lo), _vec(hi)),
            band_k=band_k,
            sigma_deg=math.degrees(d.sigma),
            band_planar=True,  # one angle in the plane of the two basis forces
            band_normal=_vec(normal / nn) if nn > 0 else None,
            **common,
        )
    if case.scenarios is not None:
        probs = _np(case.scenarios.probs).astype(float)
        coeffs = _np(case.scenarios.coeffs).astype(float)
        forces = coeffs @ S  # (S, 3)
        ref = scale * float(np.abs(coeffs).max())
        if not (np.linalg.norm(forces, axis=1) > _ZERO * ref).any():
            return _couple(common, probs @ forces, probs @ (coeffs @ M), ref)
        return LoadGroup(
            force=_vec(probs @ forces),
            scenarios=tuple(_vec(f) for f in forces),
            probs=tuple(float(p) for p in probs),
            **common,
        )
    mean = _np(case.mean).astype(float)
    force, moment = mean @ S, mean @ M
    ref = scale * float(np.abs(mean).max())
    if np.linalg.norm(force) <= _ZERO * ref:
        return _couple(common, force, moment, ref)
    return LoadGroup(force=_vec(force), **common)


def _couple(common: dict, force, moment, ref: float) -> LoadGroup | None:
    if ref == 0 or np.linalg.norm(moment) == 0:
        return None  # nothing on this region under this case
    return LoadGroup(force=(0.0, 0.0, 0.0), moment=_vec(moment), **common)


def _placed(g: LoadGroup, active, grid, length: float) -> LoadGroup:
    """Set `push`: the arrow lies on the side of the centroid with less material."""
    f = np.asarray(g.force if g.moment is None else (0.0, 0.0, 0.0))
    if g.scenarios and not f.any():
        f = np.asarray(max(g.scenarios, key=lambda s: np.linalg.norm(s)))
    n = np.linalg.norm(f)
    if n == 0:
        return g
    d = f / n
    p = np.asarray(g.centroid)
    ahead = _material_along(active, grid, p, d, length)
    behind = _material_along(active, grid, p, -d, length)
    return replace(g, push=bool(ahead >= behind))


def _support_patches(
    fixed: np.ndarray, active, grid: GridMeta, kind: str = "fixed"
) -> tuple[SupportPatch, ...]:
    labels, n = ndimage.label(fixed, _NODES)
    out = []
    for r in range(1, n + 1):
        idx = np.argwhere(labels == r)
        pts = _node_points(grid, idx)
        lo, hi, c = pts.min(0), pts.max(0), pts.mean(0)
        ext = hi - lo
        # flattest axis; among equally flat ones, the one with the most lopsided material
        asym = []
        for a in range(3):
            e = np.zeros(3)
            e[a] = 0.5 * grid.h
            plus, minus = _active_at(active, grid, np.stack([c + e, c - e]))
            asym.append((plus, minus))
        flat = np.flatnonzero(np.isclose(ext, ext.min()))
        axis = int(max(flat, key=lambda a: abs(asym[a][0] - asym[a][1])))
        plus, minus = asym[axis]
        side = 1 if plus < minus else -1
        out.append(SupportPatch(_vec(c), _vec(lo), _vec(hi), axis, side, len(idx), kind))
    out.sort(key=lambda s: s.centroid)
    return tuple(out)


# ----------------------------------------------------------------------------- changes


@dataclass(frozen=True)
class SceneDiff:
    """What changed from `old` to `new`: indices into new.loads / new.supports to highlight,
    indices into old.loads / old.supports to show as ghosts, and the captions."""

    loads: tuple[int, ...] = ()
    supports: tuple[int, ...] = ()
    ghost_loads: tuple[int, ...] = ()
    ghost_supports: tuple[int, ...] = ()
    captions: tuple[str, ...] = ()
    regions: bool = False  # the keep-in or keep-out masks changed

    @property
    def empty(self) -> bool:
        return not (
            self.loads or self.supports or self.ghost_loads or self.ghost_supports or self.regions
        )

    def caption(self, limit: int = 2) -> str:
        if not self.captions:
            return ""
        text = " · ".join(self.captions[:limit])
        if len(self.captions) > limit:
            text += f" · +{len(self.captions) - limit} more"
        return text


def _load_changes(a: LoadGroup, b: LoadGroup, grid: GridMeta) -> list[str]:
    name = f"load {b.case}" + (f" #{b.index + 1}" if b.index else "")
    out = []
    fa, fb = np.asarray(a.force), np.asarray(b.force)
    if a.moment is None and b.moment is None and fa.any() and fb.any():
        ang = _angle_deg(fa, fb)
        if ang >= 0.5:
            out.append(f"{name} rotated {ang:.0f}°")
        ratio = np.linalg.norm(fb) / np.linalg.norm(fa)
        if abs(ratio - 1.0) > 0.01:
            out.append(f"{name} ×{ratio:.2g} force")
    elif (a.moment is None) != (b.moment is None) or not np.allclose(a.moment, b.moment):
        out.append(f"{name} changed")
    moved = float(np.linalg.norm(np.subtract(b.centroid, a.centroid)))
    if moved > 0.5 * grid.h:
        out.append(f"{name} moved {moved:.3g} {grid.units}".rstrip())
    if (a.band_deg or 0.0) != (b.band_deg or 0.0) and abs(
        (a.band_deg or 0) - (b.band_deg or 0)
    ) >= 0.5:
        if a.band_deg is None or b.band_deg is None:
            out.append(f"{name} direction band {'added' if a.band_deg is None else 'removed'}")
        else:
            out.append(f"{name} direction band ±{a.band_deg:.0f}° → ±{b.band_deg:.0f}°")
    if (
        len(a.scenarios) != len(b.scenarios)
        or not np.allclose(np.asarray(a.scenarios).reshape(-1), np.asarray(b.scenarios).reshape(-1))
        or a.probs != b.probs
    ):
        out.append(f"{name} scenarios changed")
    return out


def _patch_key(s: SupportPatch) -> tuple:
    return (s.nodes, *np.round(s.lo, 6), *np.round(s.hi, 6))


def _match_loads(old: tuple[LoadGroup, ...], new: tuple[LoadGroup, ...]) -> tuple[dict, dict]:
    """Keys pairing each case's regions old -> new by nearest centroid (greedy, closest pair
    first), so a region that moves past another of its case is still one change. Returns
    ({key: old index}, {key: new index}); unpaired regions get a key of their own."""
    old_by, new_by = {}, {}
    for case in dict.fromkeys([g.case for g in old] + [g.case for g in new]):
        a = [i for i, g in enumerate(old) if g.case == case]
        b = [i for i, g in enumerate(new) if g.case == case]
        pairs = sorted(
            (float(np.linalg.norm(np.subtract(old[i].centroid, new[j].centroid))), i, j)
            for i in a
            for j in b
        )
        used_a, used_b = set(), set()
        for _, i, j in pairs:
            if i in used_a or j in used_b:
                continue
            used_a.add(i)
            used_b.add(j)
            old_by[(case, "pair", i)] = i
            new_by[(case, "pair", i)] = j
        for i in a:
            if i not in used_a:
                old_by[(case, "old", i)] = i
        for j in b:
            if j not in used_b:
                new_by[(case, "new", j)] = j
    return old_by, new_by


def diff_scenes(old: SceneSpec, new: SceneSpec) -> SceneDiff:
    """Loads are matched per case by nearest centroid, supports by their node boxes."""
    captions: list[str] = []
    hl, ghost = [], []
    old_by, new_by = _match_loads(old.loads, new.loads)
    for key, i in new_by.items():
        if key not in old_by:
            hl.append(i)
            captions.append(f"load {key[0]} added")
            continue
        j = old_by[key]
        texts = _load_changes(old.loads[j], new.loads[i], new.grid)
        if texts:
            hl.append(i)
            ghost.append(j)
            captions += texts
    for key, j in old_by.items():
        if key not in new_by:
            ghost.append(j)
            captions.append(f"load {key[0]} removed")

    old_keys = {_patch_key(s): j for j, s in enumerate(old.supports)}
    new_keys = {_patch_key(s): i for i, s in enumerate(new.supports)}
    s_new = sorted(i for k, i in new_keys.items() if k not in old_keys)
    s_old = sorted(j for k, j in old_keys.items() if k not in new_keys)
    if s_new or s_old:
        if len(s_new) == len(s_old):
            captions.append("support moved" if len(s_new) == 1 else f"{len(s_new)} supports moved")
        else:
            if s_new:
                captions.append(
                    "support added" if len(s_new) == 1 else f"{len(s_new)} supports added"
                )
            if s_old:
                captions.append(
                    "support removed" if len(s_old) == 1 else f"{len(s_old)} supports removed"
                )

    regions = False
    if old.grid == new.grid:
        if not np.array_equal(old.solid, new.solid):
            captions.append("keep-in region changed")
            regions = True
        if not np.array_equal(old.void, new.void):
            captions.append("keep-out region changed")
            regions = True
    else:
        captions.append("design domain changed")
        regions = True
    return SceneDiff(
        loads=tuple(sorted(hl)),
        supports=tuple(s_new),
        ghost_loads=tuple(sorted(ghost)),
        ghost_supports=tuple(s_old),
        captions=tuple(dict.fromkeys(captions)),  # one caption per text (e.g. 4 regions alike)
        regions=regions,
    )


@dataclass(frozen=True, eq=False)
class SceneFrame:
    """What one rendered frame draws besides the shape: the current conditions, what to
    highlight (a recent change) with which strength, the previous conditions to ghost, and an
    optional per-cell field (on the density grid) to colour the surface with."""

    spec: SceneSpec
    diff: SceneDiff = field(default_factory=SceneDiff)
    pulse: float = 0.0  # 0 .. 1 highlight strength
    previous: SceneSpec | None = None  # the conditions before the change (ghosts)
    field: np.ndarray | None = None
    field_label: str = ""
    field_max: float | None = None  # colours run linearly from 0 to this, not per frame
    legend: bool = True  # draw the legend and the problem's credit lines
    fit: np.ndarray | None = None  # (2, 3) box the camera must hold, e.g. every period's overlays
