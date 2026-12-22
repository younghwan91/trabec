"""Closed triangle meshes on the voxel grid: read an OBJ/STL file, and mark the cells inside it.

Inside is decided per cell centre by ray parity along +z (an odd number of triangle crossings
above the centre). Each triangle is a Python loop step over the columns its xy bounding box
covers, so meshes of 1e5 triangles or more are slow (seconds to minutes); fine for scanned parts
decimated to a few thousand triangles.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import torch


def read_triangles(path: Path) -> np.ndarray:
    """(T, 3 vertices, 3 coords) float64 triangles of the closed mesh in `path`, in the file's
    own units. ValueError for a file trimesh cannot read, one without triangles, or one that is
    not closed (watertight), since inside is then undefined."""
    import trimesh

    try:
        mesh = trimesh.load(str(path), force="mesh")
    except Exception as e:  # trimesh raises many types for a bad or foreign file
        raise ValueError(f"cannot read {path.name} as a mesh ({type(e).__name__}: {e})") from None
    faces = getattr(mesh, "faces", None)
    if faces is None or len(faces) == 0:
        raise ValueError(f"mesh {path.name} has no triangles")
    if not mesh.is_watertight:
        raise ValueError(f"mesh {path.name} is not closed (watertight); inside is undefined")
    return np.asarray(mesh.triangles, dtype=np.float64)


def inside_mesh(tri: np.ndarray, shape, h: float, origin) -> torch.Tensor:
    """Cells of a grid (`shape`, edge h, corner `origin`, mm) whose centre lies inside the closed
    triangle mesh `tri` (mm). The rays are nudged off the cell centres by a tiny irrational
    fraction of h so they do not run through shared edges or vertices."""
    nx, ny, nz = shape
    xs = origin[0] + (np.arange(nx) + 0.5 + 1.3e-7) * h
    ys = origin[1] + (np.arange(ny) + 0.5 + 0.7e-7) * h
    zs = origin[2] + (np.arange(nz) + 0.5) * h
    parity = np.zeros((nx, ny, nz), dtype=bool)
    a, b, c = tri[:, 0], tri[:, 1], tri[:, 2]
    det = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (c[:, 0] - a[:, 0]) * (b[:, 1] - a[:, 1])
    for t in np.nonzero(np.abs(det) > 0)[0]:  # triangles seen edge-on from z cross no ray
        lo, hi = tri[t].min(axis=0), tri[t].max(axis=0)
        i = np.nonzero((xs >= lo[0]) & (xs <= hi[0]))[0]
        j = np.nonzero((ys >= lo[1]) & (ys <= hi[1]))[0]
        if i.size == 0 or j.size == 0:
            continue
        px, py = np.meshgrid(xs[i], ys[j], indexing="ij")
        u = ((px - a[t, 0]) * (c[t, 1] - a[t, 1]) - (c[t, 0] - a[t, 0]) * (py - a[t, 1])) / det[t]
        v = ((b[t, 0] - a[t, 0]) * (py - a[t, 1]) - (px - a[t, 0]) * (b[t, 1] - a[t, 1])) / det[t]
        hit = (u >= 0) & (v >= 0) & (u + v <= 1)
        if not hit.any():
            continue
        zhit = a[t, 2] + u * (b[t, 2] - a[t, 2]) + v * (c[t, 2] - a[t, 2])
        ii, jj = np.nonzero(hit)
        parity[i[ii], j[jj], :] ^= zs[None, :] < zhit[ii, jj][:, None]
    return torch.from_numpy(parity)
