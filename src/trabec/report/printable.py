"""A run's 0/1 design as a smooth, checked, printable surface (STL or 3MF, mm).

`read_voxels` gets the 0/1 design back from the blocky design.stl a run wrote; `smooth_surface`
turns it into a smooth surface of the same volume; `check_surface` measures what a printer needs;
`export_print` writes the file and its `<file>.print.json`, and writes neither unless every check
passes on the file's own contents, read back.

The smooth surface is a drawing of the 0/1 design, not a design FEM solved: the sidecar says so,
whatever the run's status is, and `run_status` says whether the run itself is a checked result.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
import warnings
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import trimesh
from scipy import ndimage
from skimage import measure
from trimesh.smoothing import laplacian_calculation

FORMATS = ("stl", "3mf")
SCHEMA = "trabec.print/1"
VOLUME_TOLERANCE = 0.02  # surface volume against the 0/1 design's cells
MAX_MOVE = 0.5  # cells a vertex may move: half a step's height flattens a staircase
BACK_OFF = 0.2  # section loss at which the smoothing is halved nearby
MAX_SECTION_LOSS = 0.3  # refused above: stress at the same load would rise by over 1 / 0.7 = 1.4,
# a usual allowance for a printed part's scatter; the cells' own surface already loses 1/8
FINE = 6  # sample points per cell edge for the sections: 36 across a one-cell member
ALONG = math.cos(math.radians(30))  # a ray measures a wall only if it leaves within 30 degrees
TAUBIN = (0.5, 0.53)  # shrink and inflate factors, 0 < 1/0.5 - 1/0.53 < 0.12 (Taubin 1995)
MAX_RAYS = 20_000  # wall samples, spread evenly over the triangles (all of them up to this many)
_FACE = ndimage.generate_binary_structure(3, 1)
_FULL = ndimage.generate_binary_structure(3, 3)


class NotPrintable(Exception):
    """A check failed, so nothing was written; `checks` has every measurement."""

    def __init__(self, reason: str, checks: dict):
        super().__init__(reason)
        self.checks = checks


@dataclass(frozen=True)
class Voxels:
    """A 0/1 design: cells (x, y, z), edge length and the coordinate of the grid corner in mm."""

    cells: np.ndarray
    h_mm: float
    origin_mm: tuple[float, float, float]

    @property
    def volume_mm3(self) -> float:
        return float(self.cells.sum()) * self.h_mm**3


# the 0/1 design back from design.stl


def _surface_faces(cells: np.ndarray) -> list[np.ndarray]:
    """Per axis, where neighbouring cells of a zero-padded grid differ."""
    return [np.diff(cells.astype(np.int8), axis=a) != 0 for a in range(3)]


def read_voxels(path: Path, h_mm: float) -> Voxels:
    """The exact 0/1 cells behind a surface `trabec.report.export.to_mesh` made at iso 0.5.

    Marching cubes on 0/1 values puts one vertex halfway between every two neighbouring cells that
    differ, so the vertices list the cells' changes along each axis, and summing the changes along
    x gives the cells. The changes along y and z must then agree, or the file is not such a
    surface at this voxel size (ValueError)."""
    mesh = trimesh.load(path, force="mesh")
    bad = ValueError(f"{path} is not a 0/1 voxel surface at h = {h_mm:g} mm")
    if len(mesh.faces) == 0:
        raise bad
    lo, hi = mesh.bounds
    # half-cell units, +2: an empty layer of cells on every side; even = cell face, odd = centre
    at = (mesh.vertices - lo) / h_mm * 2 + 2
    half = np.rint(at).astype(np.int64)
    near = (np.abs(at - half) < 0.02).all(axis=1)
    shape = np.rint((hi - lo) / h_mm).astype(np.int64) + 2
    if np.prod(shape.astype(float)) > 1e9:
        raise bad
    changes = []
    for a in range(3):
        others = [b for b in range(3) if b != a]
        # marching cubes may add a vertex inside a cube; it lies on no cell-to-cell line
        on = near & (half[:, a] % 2 == 0) & (half[:, others] % 2 == 1).all(axis=1)
        size = shape.copy()
        size[a] -= 1
        index = half[on] // 2
        index[:, a] -= 1
        if len(index) and ((index < 0).any() or (index >= size).any()):
            raise bad
        change = np.zeros(size, dtype=bool)
        change[tuple(index.T)] = True
        changes.append(change)
    cells = np.zeros(shape, dtype=bool)
    cells[1:] = np.cumsum(changes[0], axis=0) % 2 == 1
    if not cells.any() or any(
        not np.array_equal(a, b) for a, b in zip(_surface_faces(cells), changes, strict=True)
    ):
        raise bad
    return Voxels(cells[1:-1, 1:-1, 1:-1], h_mm, tuple(float(v) for v in lo))


# the smooth surface


def _holes(void: np.ndarray) -> np.ndarray:
    """Void cells that some layer across an axis encloses: holes and pockets, not the outside."""
    out = np.zeros_like(void)
    for axis in range(3):
        for layer, found in zip(np.moveaxis(void, axis, 0), np.moveaxis(out, axis, 0), strict=True):
            found |= layer & ndimage.binary_fill_holes(~layer)
    return out


def held_cells(run: Path, voxels: Voxels) -> np.ndarray | None:
    """Cells whose surfaces must fit something: the scene's solid cells and the holes in its void
    cells, in the frame of `voxels` padded by 2 cells; None when the run has no usable scene.json.
    The outside of the design space is not held, or every outline would keep its steps."""
    from trabec.viz.scene import SceneSpec

    try:
        scene = SceneSpec.from_json(json.loads((run / "scene.json").read_text()))
        grid = scene.grid
        at = np.rint((np.asarray(voxels.origin_mm) - np.asarray(grid.origin)) / grid.h).astype(int)
        if abs(grid.h - voxels.h_mm) > 1e-9 * grid.h:
            return None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    void = np.pad(np.asarray(scene.void), 1, constant_values=True)
    fixed = np.pad(np.asarray(scene.solid), 2) | np.pad(_holes(void), 1)
    size = np.asarray(voxels.cells.shape) + 4
    if (at < 0).any() or (at + size > fixed.shape).any():
        return None
    return fixed[tuple(slice(a, a + n) for a, n in zip(at, size, strict=True))]


def _blocky(voxels: Voxels) -> trimesh.Trimesh:
    """The cells' own surface, from half cells: a member one cell wide keeps 7/8 of its section
    (marching cubes on whole cells keeps half)."""
    fine = np.pad(voxels.cells, 1)
    for axis in range(3):
        fine = np.repeat(fine, 2, axis=axis)
    with warnings.catch_warnings():
        # scikit-image 0.26 assigns ndarray.shape, deprecated since NumPy 2.5 (upstream noise)
        warnings.filterwarnings("ignore", category=DeprecationWarning, module=r"skimage\.")
        vertices, faces, _, _ = measure.marching_cubes(fine.astype(float), level=0.5)
    vertices = np.asarray(voxels.origin_mm) + (vertices - 1.5) * voxels.h_mm / 2
    mesh = trimesh.Trimesh(vertices, faces, process=True)
    # marching cubes winds every shell with the material behind it, so at most the whole surface is
    # inside out; judged shell by shell (trimesh's default), a cavity would be turned into a solid
    mesh.fix_normals(multibody=False)
    if not mesh.is_watertight:
        trimesh.repair.fill_holes(mesh)
        mesh.fix_normals(multibody=False)
    return mesh


def _free(mesh: trimesh.Trimesh, voxels: Voxels, held: np.ndarray | None) -> np.ndarray:
    """1 for a vertex that may move, 0 for one on the surface of a prescribed cell."""
    free = np.ones(len(mesh.vertices))
    if held is None:
        return free
    at = (mesh.vertices - np.asarray(voxels.origin_mm)) / voxels.h_mm + 2
    for corner in np.ndindex(2, 2, 2):
        cell = np.floor(at + (np.asarray(corner) - 0.5) * 0.6).astype(int)
        free[held[tuple(cell.T)]] = 0.0
    return free


def _smoothed(start: trimesh.Trimesh, voxels: Voxels, passes: int, weight) -> trimesh.Trimesh:
    """`passes` Taubin passes (shrink, inflate), each vertex's motion scaled by its `weight` and
    at most MAX_MOVE cells, then the lost volume given back along the normals."""
    mesh = start.copy()
    origin, limit = start.vertices.view(np.ndarray).copy(), MAX_MOVE * voxels.h_mm
    average = laplacian_calculation(mesh)
    at, weight = origin.copy(), weight[:, None]

    def bounded(points):
        move = points - origin
        far = np.linalg.norm(move, axis=1, keepdims=True)
        return origin + move * np.minimum(1.0, limit / np.maximum(far, 1e-300))

    for _ in range(passes):
        at += TAUBIN[0] * weight * (average @ at - at)
        at -= TAUBIN[1] * weight * (average @ at - at)
        at = bounded(at)
    mesh.vertices = at
    for _ in range(8):
        missing = voxels.volume_mm3 - mesh.volume
        moving = float((mesh.area_faces * weight[mesh.faces, 0].mean(axis=1)).sum())
        if abs(missing) < 1e-3 * voxels.volume_mm3 or moving <= 0:
            break
        step = np.clip(missing / moving, -limit / 4, limit / 4)
        mesh.vertices = bounded(mesh.vertices + step * weight * mesh.vertex_normals)
    return mesh


def smooth_surface(
    voxels: Voxels, passes: int = 100, held: np.ndarray | None = None
) -> trimesh.Trimesh:
    """The cells' surface, smoothed with its volume kept. Surfaces of `held` cells (`held_cells`)
    do not move. Where a member would lose more than BACK_OFF of its section the smoothing is
    halved, and measured again, up to 5 times."""
    start = _blocky(voxels)
    weight = _free(start, voxels, held)
    mesh = _smoothed(start, voxels, passes, weight)
    at = np.floor((start.vertices - np.asarray(voxels.origin_mm)) / voxels.h_mm).astype(int) + 2
    for _ in range(5):
        thin = member_sections(mesh, voxels) < 1 - BACK_OFF
        if not thin.any():
            break
        near = ndimage.binary_dilation(np.pad(thin, 2), _FULL)
        weight[near[tuple(at.T)]] *= 0.5
        mesh = _smoothed(start, voxels, passes, weight)
    return mesh


# the checks


def _inside(mesh: trimesh.Trimesh, voxels: Voxels) -> np.ndarray:
    """Whether each of FINE^3 points per cell lies in the surface; the cells are padded by 1."""
    size = (np.asarray(voxels.cells.shape) + 2) * FINE
    # points sit at (i + 1/2) / FINE cells; the small shift keeps them off mesh edges
    shift = np.array([0.5 + 1.3e-4, 0.5 + 2.1e-4, 0.5])
    corners = (mesh.triangles - np.asarray(voxels.origin_mm)) / voxels.h_mm * FINE + FINE - shift
    a, b, c = corners[:, 0], corners[:, 1], corners[:, 2]
    turn = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0])
    lo = np.maximum(np.ceil(corners[:, :, :2].min(axis=1)).astype(int), 0)
    hi = np.minimum(np.floor(corners[:, :, :2].max(axis=1)).astype(int), size[:2] - 1)
    span = np.maximum(hi - lo + 1, 0)
    span[turn == 0] = 0
    count = span[:, 0] * span[:, 1]
    face = np.repeat(np.arange(len(a)), count)  # one row per triangle and column in its box
    k = np.arange(len(face)) - np.repeat(np.cumsum(count) - count, count)
    x, y = lo[face, 0] + k // span[face, 1], lo[face, 1] + k % span[face, 1]
    a, b, c, turn = a[face], b[face], c[face], turn[face]
    u = ((b[:, 0] - x) * (c[:, 1] - y) - (b[:, 1] - y) * (c[:, 0] - x)) / turn
    v = ((c[:, 0] - x) * (a[:, 1] - y) - (c[:, 1] - y) * (a[:, 0] - x)) / turn
    hit = (u >= 0) & (v >= 0) & (u + v <= 1)
    z = u * a[:, 2] + v * b[:, 2] + (1 - u - v) * c[:, 2]
    above = np.clip(np.ceil(z[hit]).astype(int), 0, size[2])
    crossings = np.zeros((size[0], size[1], size[2] + 1), dtype=np.int32)
    np.add.at(crossings, (x[hit], y[hit], above), np.where(turn[hit] < 0, 1, -1))
    return np.cumsum(crossings, axis=2)[:, :, :-1] > 0


def member_sections(mesh: trimesh.Trimesh, voxels: Voxels) -> np.ndarray:
    """Per cell, the least share of its member's cross-section the surface keeps (inf: no member).

    Each layer of cells, along each axis, is split into face-connected patches. A patch with
    material on both sides is a member's cross-section there; its share is the least, over FINE
    planes through the layer, of the surface's area nearest the patch over the patch's own area.
    A patch open on one side is an end or a bump, which smoothing may round."""
    inside, cells = _inside(mesh, voxels), np.pad(voxels.cells, 1)
    share = np.full(cells.shape, np.inf)
    square = np.ones((3, 3), dtype=bool)
    for axis in range(3):
        solid, out = np.moveaxis(cells, axis, 0), np.moveaxis(share, axis, 0)
        fine = np.moveaxis(inside, axis, 0)
        layers, m, n = solid.shape
        # inside points per cell, for every plane
        per = fine.reshape(layers, FINE, m, FINE, n, FINE).sum(axis=(3, 5))
        for i in range(1, layers - 1):
            labels, count = ndimage.label(solid[i])
            if not count:
                continue
            ids = np.arange(1, count + 1)
            through = (ndimage.maximum(solid[i - 1], labels, ids) > 0) & (
                ndimage.maximum(solid[i + 1], labels, ids) > 0
            )
            if not through.any():
                continue
            nearest = ndimage.distance_transform_edt(
                labels == 0, return_distances=False, return_indices=True
            )
            region = np.where(ndimage.binary_dilation(solid[i], square), labels[tuple(nearest)], 0)
            area = np.stack([np.bincount(region.ravel(), p.ravel(), count + 1) for p in per[i]])
            own = np.bincount(labels.ravel(), minlength=count + 1) * FINE**2
            kept = np.where(np.r_[False, through], area.min(axis=0) / own, np.inf)
            out[i] = np.where(solid[i], np.minimum(out[i], kept[labels]), out[i])
    return share[1:-1, 1:-1, 1:-1]


def wall_thickness(mesh: trimesh.Trimesh, limit_mm: float) -> dict:
    """Wall thickness by rays: from triangle centres straight into the material to the far side.

    Rays measure the surface that is printed; a distance transform on the cells cannot resolve
    less than the cell size, which is usually coarser than the limit. A ray counts only when it
    leaves through a face within 30 degrees of parallel to the one it started on."""
    count = len(mesh.faces)
    faces = np.arange(count)
    if count > MAX_RAYS:
        faces = np.linspace(0, count - 1, MAX_RAYS).astype(np.int64)
    normals = mesh.face_normals[faces]
    step = 1e-5 * float(mesh.scale)  # off the triangle the ray starts on
    starts = mesh.triangles_center[faces] - step * normals
    caster = trimesh.ray.ray_triangle.RayMeshIntersector(mesh)
    points, rays, struck = caster.intersects_location(starts, -normals, multiple_hits=True)
    far = np.linalg.norm(points - starts[rays], axis=1) + step
    order = np.lexsort((far, rays))
    first = order[np.unique(rays[order], return_index=True)[1]]  # where each ray leaves
    # a ray that leaves through a slanted face crossed an edge or a corner, not a wall
    facing = np.einsum("ij,ij->i", mesh.face_normals[struck[first]], -normals[rays[first]])
    first = first[facing >= ALONG]
    wall = np.full(len(faces), np.inf)
    wall[rays[first]] = far[first]
    hit = np.isfinite(wall)
    if not hit.any():
        return {"method": "rays", "samples": 0, "min_mm": None, "limit_mm": limit_mm,
                "thin_area_share": None, "ok": False}  # fmt: skip
    area = mesh.area_faces[faces]
    thinnest = int(np.argmin(wall))
    return {
        "method": "rays from triangle centres along the inward normal",
        "samples": int(hit.sum()),
        "rays": len(faces),
        "triangles": count,
        "min_mm": float(wall[thinnest]),
        "min_at_mm": [float(v) for v in mesh.triangles_center[faces[thinnest]]],
        "limit_mm": limit_mm,
        "thin_area_share": float(area[wall < limit_mm].sum() / area.sum()),
        "ok": bool(wall[thinnest] >= limit_mm),
    }


def _shells(mesh: trimesh.Trimesh) -> tuple[int, int]:
    """(outer shells, inner shells): a closed shell facing inwards bounds a trapped cavity."""
    groups = trimesh.graph.connected_components(
        mesh.face_adjacency, nodes=np.arange(len(mesh.faces))
    )
    t = mesh.triangles - mesh.centroid
    signed = np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2]))
    outer = sum(1 for g in groups if signed[g].sum() > 0)
    return outer, len(groups) - outer


def check_surface(mesh: trimesh.Trimesh, voxels: Voxels) -> dict:
    """The checks a file must pass, each {"ok", ...measurements}."""
    uses = np.bincount(mesh.edges_unique_inverse)
    pieces = int(ndimage.label(voxels.cells, structure=_FACE)[1])
    outer, inner = _shells(mesh)
    target = voxels.volume_mm3
    error = float(mesh.volume / target - 1)
    lo = np.asarray(voxels.origin_mm)
    hi = lo + np.asarray(voxels.cells.shape) * voxels.h_mm
    off = float(np.abs(mesh.bounds - np.stack([lo, hi])).max())
    sections = member_sections(mesh, voxels)
    worst = np.unravel_index(int(np.argmin(sections)), sections.shape)
    loss = float(max(0.0, 1 - sections[worst])) if np.isfinite(sections[worst]) else 0.0
    return {
        "watertight": {"ok": bool(mesh.is_watertight)},
        "manifold": {
            "ok": bool((uses == 2).all() and mesh.is_winding_consistent),
            "edges_not_shared_by_two_faces": int((uses != 2).sum()),
        },
        # cells that touch only by an edge or corner are separate pieces, though a smooth surface
        # can bridge them, so both are counted
        "one_body": {"ok": pieces == 1 and outer == 1, "design_pieces": pieces, "bodies": outer,
                     "closed_cavities": inner},
        "volume": {
            "ok": abs(error) <= VOLUME_TOLERANCE,
            "surface_mm3": float(mesh.volume),
            "design_mm3": target,
            "relative_error": error,
            "tolerance": VOLUME_TOLERANCE,
        },
        "section": {
            "ok": loss <= MAX_SECTION_LOSS,
            "worst_loss": loss,
            "worst_at_mm": (lo + (np.asarray(worst) + 0.5) * voxels.h_mm).tolist(),
            "limit": MAX_SECTION_LOSS,
        },
        # the surface must sit where the design is, at its size: the check that lengths are mm
        "units": {"ok": off <= voxels.h_mm, "units": "mm", "largest_bound_offset_mm": off},
    }  # fmt: skip


# what the run says about its design


def _read(path: Path) -> dict:
    try:
        doc = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def run_status(run: Path) -> dict:
    """Whether the run's 0/1 design is a checked result, from the run's own records, and why not.

    Checked needs all of: a converged optimisation, a FEM evaluation of the 0/1 design that was
    not refused, and no record calling the run surrogate-only, synthetic, supplementary or not a
    result. A missing record counts against it."""
    history, final, runtime = (
        _read(run / name) for name in ("history.json", "final.json", "runtime.json")
    )
    result = history.get("result")
    result = result if isinstance(result, dict) else {}
    status = str(runtime.get("status") or "")
    reasons = []
    if result.get("converged") is not True:
        reasons.append("the optimisation did not converge" if result else "no optimisation record")
    if final.get("refused"):
        reasons.append(f"the FEM evaluation refused the design: {final.get('reason')}")
    elif not isinstance(final.get("overall"), dict) or final["overall"].get("J") is None:
        reasons.append("no FEM evaluation of the 0/1 design")
    records = [history, final, runtime, result]
    records += [d["options"] for d in (history, runtime) if isinstance(d.get("options"), dict)]
    for key, why in (
        ("surrogate_only", "surrogate-only shape"),
        ("synthetic", "synthetic data"),
        ("supplementary", "supplementary result (joined 0/1 cut)"),
    ):
        if any(d.get(key) for d in records):
            reasons.append(why)
    if not status:
        reasons.append("the run did not finish (no status)")
    elif "not a result" in status:
        reasons.append("the run calls itself not a result")
    if status and runtime.get("iterations") != result.get("iterations"):
        reasons.append("the run's records disagree on its steps")
    return {
        "checked_result": not reasons,
        "label": "the 0/1 design was evaluated by FEM after a converged run"
        if not reasons
        else "NOT A CHECKED RESULT: " + "; ".join(reasons),
        "reasons": reasons,
        "run_status": status or None,
    }


def voxel_size(run: Path) -> float:
    """The run's voxel edge in mm, from history.json or scene.json."""
    settings, grid = (
        _read(run / "history.json").get("settings"),
        _read(run / "scene.json").get("grid"),
    )
    for doc, key in ((settings, "h_mm"), (grid, "h")):
        value = doc.get(key) if isinstance(doc, dict) else None
        if isinstance(value, (int, float)) and math.isfinite(value) and value > 0:
            return float(value)
    raise ValueError(f"{run}: no voxel size in history.json or scene.json")


# the export


def _failed(checks: dict) -> str:
    said = {
        "watertight": lambda c: "the surface is not closed",
        "manifold": lambda c: (
            f"{c['edges_not_shared_by_two_faces']} edges are not shared by "
            "exactly two faces, or faces disagree on the outside"
        ),
        "one_body": lambda c: (
            f"not one connected body: the 0/1 design has {c['design_pieces']} "
            f"piece(s) and the surface {c['bodies']}"
        ),
        "volume": lambda c: (
            f"the volume is off by {c['relative_error']:+.1%} (limit {c['tolerance']:.0%})"
        ),
        "section": lambda c: (
            f"a member loses {c['worst_loss']:.0%} of its cross-section near "
            f"{[round(v, 1) for v in c['worst_at_mm']]} mm (limit {c['limit']:.0%})"
        ),
        "units": lambda c: f"the bounds are off by {c['largest_bound_offset_mm']:.3g} mm",
    }
    return "; ".join(said[name](c) for name, c in checks.items() if not c["ok"])


def _sidecar(out: Path) -> Path:
    return out.with_name(out.name + ".print.json")


def _written_by_export(out: Path) -> dict | None:
    """The sidecar of `out` if this command wrote both: its schema, this file's name and the
    sha256 of the file as it is on disk; else None."""
    doc = _read(_sidecar(out))
    if doc.get("schema") != SCHEMA or doc.get("file") != out.name:
        return None
    try:
        same = doc.get("sha256") == hashlib.sha256(out.read_bytes()).hexdigest()
    except OSError:
        return None
    return doc if same else None


def exports_of(run: Path) -> list[Path]:
    """The files `trabec export` wrote in the folder `run` and that are as it left them, each with
    its sidecar: those under the default name and those whose sidecar names this folder's run. A
    sidecar whose file is gone counts too; a changed file and an export of another run do not."""
    out = []
    for side in sorted(run.glob("*.print.json")):
        path = side.with_name(side.name.removesuffix(".print.json"))
        doc = _read(side) if not path.exists() else _written_by_export(path)
        if not doc or doc.get("schema") != SCHEMA or doc.get("file") != path.name:
            continue
        source = doc.get("source")
        own = isinstance(source, dict) and source.get("run") == str(run.resolve())
        if own or path.stem == "design_smooth":  # the folder may have been moved since
            out += [path, side]
    return out


def _refuse_foreign(out: Path) -> None:
    """ValueError if writing `out` would replace a file or a sidecar this command did not write."""
    if out.exists() or out.is_symlink():
        if _written_by_export(out) is None:
            raise ValueError(f"{out} exists and trabec export did not write it (or it changed "
                             "since); kept as it is: choose another --out or move it")  # fmt: skip
    elif _sidecar(out).exists() and _read(_sidecar(out)).get("schema") != SCHEMA:
        raise ValueError(f"{_sidecar(out)} exists and trabec export did not write it; kept as it "
                         "is: choose another --out or move it")  # fmt: skip


def _remove_earlier(run: Path, out: Path) -> str:
    """After a refusal: remove this run's own earlier export at `out`, and nothing else. What
    happened, for the message ("" when there was nothing at `out`)."""
    if not (out.exists() or out.is_symlink()):
        return ""
    doc = _written_by_export(out)
    source = doc.get("source") if doc else None
    if not isinstance(source, dict) or source.get("run") != str(run.resolve()):
        return f"; the older file at {out} is not this run's export and was kept"
    out.unlink()
    _sidecar(out).unlink()
    return f"; this run's earlier export at {out} was removed"


def export_print(
    run: Path, out: Path, fmt: str = "stl", min_wall_mm: float = 0.8, passes: int = 100
) -> dict:
    """Write the run's design to `out` and `<out>.print.json`; returns the sidecar document.

    NotPrintable if a check fails, ValueError if design.stl cannot be read: then nothing is written
    and this run's own earlier export at `out` is removed, so it does not outlive the refusal. A
    file this command did not write is never removed or replaced (ValueError).
    A wall under `min_wall_mm` or a closed cavity only adds to "warnings"."""
    if fmt not in FORMATS:
        raise ValueError(f"unknown format {fmt!r}")
    run, out = Path(run), Path(out)
    _refuse_foreign(out)
    try:
        voxels = read_voxels(run / "design.stl", voxel_size(run))
    except ValueError as err:
        raise ValueError(f"{err}{_remove_earlier(run, out)}") from err
    held = held_cells(run, voxels)
    mesh = smooth_surface(voxels, passes, held)
    out.parent.mkdir(parents=True, exist_ok=True)
    side = _sidecar(out)
    with tempfile.TemporaryDirectory(dir=out.parent, prefix=".print-") as tmp:
        made = Path(tmp) / f"model.{fmt}"
        if fmt == "3mf":
            mesh.units = "mm"
        mesh.export(made)
        written = trimesh.load(made, force="mesh")  # judge what the slicer will read
        checks = check_surface(written, voxels)
        if any(not c["ok"] for c in checks.values()):
            raise NotPrintable(_failed(checks) + _remove_earlier(run, out), checks)
        wall = wall_thickness(written, min_wall_mm)
        notes = []
        if not wall["ok"]:
            thin = "could not be measured" if wall["min_mm"] is None else (
                f"is {wall['min_mm']:.2f} mm at the thinnest, below {min_wall_mm:g} mm "
                f"({wall['thin_area_share']:.1%} of the surface)")  # fmt: skip
            notes.append(f"wall thickness {thin}")
        if cavities := checks["one_body"]["closed_cavities"]:
            notes.append(f"{cavities} closed {'cavity' if cavities == 1 else 'cavities'} inside: "
                         "resin or powder stays trapped")  # fmt: skip
        if held is None:
            notes.append("no usable scene.json: smoothing also moved prescribed flat faces and "
                         "holes, by up to half a cell")  # fmt: skip
        lo, hi = written.bounds
        doc = {
            "schema": SCHEMA,
            "file": out.name,
            "format": fmt,
            "bytes": made.stat().st_size,
            "sha256": hashlib.sha256(made.read_bytes()).hexdigest(),
            "units": "mm",
            "source": {"run": str(run.resolve()), "design": "design.stl", "h_mm": voxels.h_mm,
                       **run_status(run)},
            "credits": _read(run / "scene.json").get("credits", []),
            "surface": "smoothed from the 0/1 design; FEM did not solve this smooth shape",
            "smoothing": {"taubin_passes": passes, "max_move_cells": MAX_MOVE,
                          "prescribed_surfaces_held": held is not None},
            "checks": checks,
            "min_wall": wall,
            "warnings": notes,
            "volume_mm3": float(written.volume),
            "bounding_box_mm": {"min": lo.tolist(), "max": hi.tolist(),
                                "size": (hi - lo).tolist()},
            "triangles": len(written.faces),
        }  # fmt: skip
        (Path(tmp) / "side.json").write_text(json.dumps(doc, indent=1, allow_nan=False) + "\n")
        _refuse_foreign(out)  # again: the export took a while
        side.unlink(missing_ok=True)  # an old sidecar never describes the new file
        os.replace(made, out)
        os.replace(Path(tmp) / "side.json", side)
    return doc
