"""The grid of a scene without the engine: its box and its number of cells.

The engine builds whatever grid it is asked for, so the server counts the cells before it starts
one: a tiny cell size would fill the computer's memory. The rules are those of
`trabec.problem.scene` (the test compares them).
"""

from __future__ import annotations

import math

from ..editor.form import grid_cells

SHAPES = ("box", "sphere", "cylinder", "slot")


def _num(v: object) -> float:
    x = float(v)  # type: ignore[arg-type]  # the engine also reads numbers YAML left as text
    if not math.isfinite(x):
        raise ValueError(f"{x} is not finite")
    return x


def _vec(v: list) -> list[float]:
    x, y, z = v
    return [_num(x), _num(y), _num(z)]


def _shape(spec: dict) -> tuple[list[float], list[float]]:
    (kind,) = (k for k in spec if k in SHAPES)
    s = spec[kind]
    if kind == "box":
        return _vec(s["min_mm"]), _vec(s["max_mm"])
    r = _num(s["r_mm"])
    a = _vec(s["a_mm"] if kind == "slot" else s["centre_mm"])
    b = _vec(s["b_mm"]) if kind == "slot" else a
    lo = [min(p, q) - r for p, q in zip(a, b, strict=True)]
    hi = [max(p, q) + r for p, q in zip(a, b, strict=True)]
    if kind != "sphere":
        k, half = "xyz".index(s["axis"]), _num(s["length_mm"]) / 2
        lo[k], hi[k] = a[k] - half, a[k] + half
    return lo, hi


def bounds_mm(raw: dict) -> list[list[float]] | None:
    """`[[x0, y0, z0], [x1, y1, z1]]` of the grid of a scene, or None for a geometry that cannot be
    read (a mesh, or one the engine refuses before it makes a grid)."""
    try:
        geometry = raw["geometry"]
        source = geometry["source"]
        if source["kind"] == "box":
            shapes = [{"box": source}]
        elif source["kind"] == "primitives":
            shapes = list(source["items"])
        else:
            return None
        if "envelope" in geometry:
            shapes.append(geometry["envelope"])
        los, his = zip(*map(_shape, shapes), strict=True)
        return [[min(v) for v in zip(*los, strict=True)], [max(v) for v in zip(*his, strict=True)]]
    except (KeyError, TypeError, ValueError, OverflowError, AttributeError):
        return None


def cells(raw: dict, h_mm: float) -> int | float | None:
    """The cells of the scene's grid at `h_mm`: infinity when they cannot be counted, None without
    a readable geometry."""
    bounds = bounds_mm(raw)
    if bounds is None:
        return None
    try:
        return grid_cells(bounds, h_mm)
    except (OverflowError, ValueError):  # an infinite side, or none (NaN)
        return math.inf
