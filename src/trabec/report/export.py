"""Density field -> STL-ready mesh, printability checks and a headless figure."""

from __future__ import annotations

import warnings
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import torch
import trimesh
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from mpl_toolkits.mplot3d.art3d import Poly3DCollection
from scipy import ndimage
from skimage import measure

from trabec.problem.domain import Domain

_FACE = ndimage.generate_binary_structure(3, 1)  # 6-neighbourhood
_FULL = ndimage.generate_binary_structure(3, 3)  # 26-neighbourhood


def to_mesh(rho: torch.Tensor, domain: Domain, iso: float = 0.5) -> trimesh.Trimesh:
    """Marching cubes on the density field; vertices in mm. The grid is zero-padded so
    the surface is closed where material touches the grid boundary."""
    field_ = np.pad(rho.detach().cpu().double().numpy(), 1, constant_values=0.0)
    with warnings.catch_warnings():
        # scikit-image 0.26 assigns ndarray.shape, deprecated since NumPy 2.5 (upstream noise)
        warnings.filterwarnings("ignore", category=DeprecationWarning, module=r"skimage\.")
        # "ascent" winds every shell, a cavity's too, with its normals out of the material;
        # trimesh's fix_normals would turn a cavity into a solid and skip a shell that is not closed
        verts, faces, _, _ = measure.marching_cubes(field_, level=iso, gradient_direction="ascent")
    h = domain.h_mm
    origin = np.asarray(domain.origin_mm)
    verts = origin + (verts - 1.0 + 0.5) * h  # cell i has its centre at padded index i + 1
    return trimesh.Trimesh(vertices=verts, faces=faces, process=True)


@dataclass
class PrintCheck:
    components: int
    watertight: bool
    enclosed_voids: int
    detached_anchors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return (
            self.components == 1
            and self.watertight
            and self.enclosed_voids == 0
            and not self.detached_anchors
        )


def check_printable(
    design: torch.Tensor, anchors: Mapping[str, torch.Tensor], mesh: trimesh.Trimesh
) -> PrintCheck:
    """Judge connectivity on voxel face neighbours.

    `design` is the thresholded material mask and is expected to contain the domain's solid
    cells. `anchors` are the problem's named cell masks (`Problem.anchors`); an anchor without a
    cell in the main component is reported in `detached_anchors`. Raises ValueError when a named
    anchor has no cells at all.
    """
    solid = design.detach().cpu().numpy().astype(bool)
    labels, n = ndimage.label(solid, structure=_FACE)
    if n == 0:
        return PrintCheck(0, bool(mesh.is_watertight), 0, [])
    sizes = ndimage.sum(solid, labels, index=np.arange(1, n + 1))
    main = int(np.argmax(sizes)) + 1

    # a void is enclosed when it cannot reach the outside of the grid (26-connected, the
    # dual of the 6-connected solid)
    _, nv = ndimage.label(np.pad(~solid, 1, constant_values=True), structure=_FULL)
    enclosed = nv - 1 if nv else 0

    detached = []
    for name, mask in anchors.items():
        m = mask.cpu().numpy()
        if not m.any():
            raise ValueError(f"anchor {name} has no cells on this grid")
        if not (labels[m] == main).any():
            detached.append(name)
    return PrintCheck(
        components=int(n),
        watertight=bool(mesh.is_watertight),
        enclosed_voids=int(enclosed),
        detached_anchors=detached,
    )


_VIEWS = ((28, -55), (-25, 125))  # (elevation, azimuth) of render's two views


def _bounds(meshes) -> tuple[np.ndarray, float]:
    lo = np.min([m.bounds[0] for m in meshes], axis=0)
    hi = np.max([m.bounds[1] for m in meshes], axis=0)
    return (lo + hi) / 2, float((hi - lo).max() / 2)


def _save_panels(panels, path: Path, title: str, footer: str, limits=None) -> None:
    """One 3D axis per (mesh, label, elev, azim) panel, side by side, as a PNG. `limits` is the
    (centre, radius) every axis shares; default: each panel's own mesh."""
    light = np.array([0.4, -0.5, 0.75])
    light /= np.linalg.norm(light)
    fig = Figure(figsize=(5 * len(panels), 5.4 if footer else 5), dpi=150)
    FigureCanvasAgg(fig)
    for i, (mesh, label, elev, azim) in enumerate(panels):
        tris = mesh.vertices[mesh.faces]
        shade = 0.4 + 0.6 * np.abs(mesh.face_normals @ light)
        colors = np.stack([0.25 * shade, 0.55 * shade, 0.85 * shade, np.ones_like(shade)], axis=1)
        centre, radius = limits if limits is not None else _bounds([mesh])
        ax = fig.add_subplot(1, len(panels), i + 1, projection="3d")
        ax.add_collection3d(Poly3DCollection(tris, facecolors=colors, linewidths=0))
        ax.set_xlim(centre[0] - radius, centre[0] + radius)
        ax.set_ylim(centre[1] - radius, centre[1] + radius)
        ax.set_zlim(centre[2] - radius, centre[2] + radius)
        ax.set_box_aspect((1, 1, 1))
        ax.view_init(elev=elev, azim=azim)
        ax.set_xlabel("x [mm]")
        ax.set_ylabel("y [mm]")
        ax.set_zlabel("z [mm]")
        if label:
            ax.set_title(label)
    if title:
        fig.suptitle(title)
    if footer:
        fig.text(0.5, 0.01, footer, ha="center", va="bottom", fontsize=7, wrap=True)
    fig.tight_layout(rect=(0, 0.04 if footer else 0, 1, 1))
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path)


def render(mesh: trimesh.Trimesh, path: Path, title: str = "", footer: str = "") -> None:
    """Two shaded views of the mesh as a PNG; works without a display and leaves the
    process-wide matplotlib backend alone (Agg canvas on a standalone Figure, no pyplot).
    `footer` is printed small under the views (e.g. an attribution line)."""
    _save_panels([(mesh, "", e, a) for e, a in _VIEWS], path, title, footer)


def render_side_by_side(
    left: trimesh.Trimesh,
    right: trimesh.Trimesh,
    path: Path,
    labels: tuple[str, str] = ("", ""),
    title: str = "",
    footer: str = "",
) -> None:
    """The two meshes in the same view on the same axis limits (so sizes compare), left and
    right, as a PNG; `labels` title each panel, `footer` as in `render`."""
    elev, azim = _VIEWS[0]
    panels = [(left, labels[0], elev, azim), (right, labels[1], elev, azim)]
    _save_panels(panels, path, title, footer, limits=_bounds([left, right]))
