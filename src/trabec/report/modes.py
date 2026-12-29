"""Natural frequencies of a finished run's design, and its surface to show how it moves.

`design_modes` solves the 0/1 design with `trabec.fem.modal`: held at its supports, or free with its
lumped masses where the scene is a free body. Things that ride on the part (a motor, a battery) are
added as masses on named regions, spread evenly over the region's nodes on material: they bring
inertia and no stiffness. The same body is solved once more with every cell split 2 x 2 x 2, as far
as FINE_CELLS allows: the change is what is known of the error of the grid, which makes a coarse
part too stiff and its frequencies too high.

`write` puts modes.json and modes.bin into the run's folder. modes.bin, little endian:
float32 vertices (n, 3) in mm, float32 shapes (m, n, 3) with the largest movement 1, uint32
quads (q, 4).
"""

from __future__ import annotations

import itertools
import json
from pathlib import Path

import numpy as np

from trabec.fem.modal import natural_modes

MAX_CELLS = 30_000  # of material: more take minutes and gigabytes to factor
FINE_CELLS = 20_000
COUNT = 6
RIGID = 6  # motions of a free body that bend nothing
JSON, BIN = "modes.json", "modes.bin"


def split_nodes(mask: np.ndarray, k: int) -> np.ndarray:
    """A node mask on the k times finer grid: a new node belongs to it when all the old ones round
    it do."""
    at = [np.arange(k * (n - 1) + 1) for n in mask.shape]
    out = np.ones([len(i) for i in at], dtype=bool)
    for up in itertools.product((False, True), repeat=3):
        out &= mask[np.ix_(*[-(-i // k) if u else i // k for i, u in zip(at, up, strict=True)])]
    return out


def _material_nodes(design: np.ndarray) -> np.ndarray:
    out = np.zeros([n + 1 for n in design.shape], dtype=bool)
    for c in itertools.product((0, 1), repeat=3):
        out[tuple(slice(o, n + o) for o, n in zip(c, design.shape, strict=True))] |= design
    return out


def _solve(design, h, material, density, fixed, masses, count, k=1):
    """The modes on the grid split k times. `masses`: [(node mask, g)]."""
    fine = design.repeat(k, 0).repeat(k, 1).repeat(k, 2) if k > 1 else design
    on = _material_nodes(fine)
    point = np.zeros(on.shape)
    for mask, g in masses:
        spread = (split_nodes(mask, k) if k > 1 else mask) & on
        if not spread.any():
            raise ValueError("a mass sits on a place that has no material")
        point[spread] += g / spread.sum()
    held = None if fixed is None else (split_nodes(fixed, k) if k > 1 else fixed)
    return natural_modes(fine, h / k, material.E0, material.nu, density,
                         node_mass_g=point if masses else None, fixed=held,
                         count=count)  # fmt: skip


def design_modes(design, h_mm: float, material, density_g_cm3: float, *, fixed=None,
                 masses=(), count: int = COUNT) -> tuple[dict, np.ndarray]:  # fmt: skip
    """(what modes.json says, the shapes (count, 3, nodes...)). `fixed` None: a free body."""
    design = np.asarray(design, dtype=bool)
    cells = int(design.sum())
    if cells > MAX_CELLS:
        raise ValueError(f"{cells} cells of material; at most {MAX_CELLS} are solved")
    skip = RIGID if fixed is None else 0
    args = (design, h_mm, material, density_g_cm3, fixed, list(masses), count + skip)
    got = _solve(*args)
    hz = [float(f) for f in got.hz[skip:]]
    fine = _solve(*args, k=2) if 8 * cells <= FINE_CELLS else None
    added = float(sum(g for _, g in masses))
    doc = {
        "hz": hz,
        "hz_half_cells": None if fine is None else [float(f) for f in fine.hz[skip:]],
        "rel_res": float(got.rel_res[skip:].max()),
        "held": fixed is not None,
        "h_mm": h_mm,
        "cells": cells,
        "density_g_cm3": density_g_cm3,
        "design_g": got.mass_g - added,
        "added_g": added,
        "caveat": "linear, undamped, unloaded; stair-stepped voxel surface; supports held rigid",
    }
    return doc, got.shapes[skip:]


def surface(design: np.ndarray, h: float, origin, shapes: np.ndarray):
    """(vertices, shapes at them with the largest movement 1, quads): the sides of the material's
    cells that nothing covers, wound with their normals out."""
    pad = np.pad(design, 1)
    quads = []
    for a in range(3):
        u, v = (a + 1) % 3, (a + 2) % 3
        for side in (0, 1):
            beside = np.roll(pad, -1 if side else 1, axis=a)
            cells = np.argwhere(pad & ~beside) - 1
            ring = [(0, 0), (1, 0), (1, 1), (0, 1)] if side else [(0, 0), (0, 1), (1, 1), (1, 0)]
            corner = np.repeat(cells[:, None, :], 4, axis=1)
            corner[:, :, a] += side
            for i, (p, q) in enumerate(ring):
                corner[:, i, u] += p
                corner[:, i, v] += q
            quads.append(corner)
    corners = np.concatenate(quads)
    flat = np.ravel_multi_index(corners.reshape(-1, 3).T, [n + 1 for n in design.shape])
    used, index = np.unique(flat, return_inverse=True)
    nodes = np.stack(np.unravel_index(used, [n + 1 for n in design.shape]), 1)
    at = shapes.reshape(len(shapes), 3, -1)[:, :, used].transpose(0, 2, 1)
    at = at / np.linalg.norm(at, axis=2).max(axis=1)[:, None, None]
    return np.asarray(origin) + nodes * h, at, index.reshape(-1, 4)


def write(folder: Path, doc: dict, vertices, shapes, quads) -> dict:
    doc = {**doc, "vertices": len(vertices), "quads": len(quads), "modes": len(shapes)}
    data = b"".join((np.asarray(vertices, "<f4").tobytes(), np.asarray(shapes, "<f4").tobytes(),
                     np.asarray(quads, "<u4").tobytes()))  # fmt: skip
    (folder / BIN).write_bytes(data)
    (folder / JSON).write_text(json.dumps(doc, indent=1, allow_nan=False) + "\n")
    return doc
