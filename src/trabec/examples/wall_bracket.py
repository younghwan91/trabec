"""Wall bracket example: a block bolted to a wall at x = 0 that holds a load hanging from a pin lug
at its far end; the pin points out of the wall (along x), and the hanging load swings sideways about
it, so its direction is uncertain in the y-z plane, the plane the lug ring lies in.

Physical story: a shelf or sign bracket screwed to a wall, with a cable or hook on the lug pin.

Axes: x out of the wall, y along the wall (width), z up. Solid: one washer pad per bolt on the
wall face and the lug (a square ring in the y-z plane around the pin, `length_mm` long along x).
Void (keep-out): a clearance cylinder along x at each bolt for its head and the tool, the pin bore
along x through the lug, and optional cylinders along y (e.g. a cable run). Supports: the
wall-face nodes of the washer pads. Loads: spread evenly over the nodes of the whole bore surface
(a simplification: a real pin bears on the side the load pulls towards). All positions are
absolute (mm from the grid corner), so the layout is exact where h divides the box lengths. No
penalty and no reference design.
"""

from __future__ import annotations

import math
from pathlib import Path

import torch

from trabec.problem.domain import Domain, cell_centres
from trabec.problem.loads import LoadBasis, nodes_of, require_nodes
from trabec.problem.problem import Problem
from trabec.problem.spec import Case, RunSettings, direction_case, exact_keys

NAMES: tuple[str, ...] = ("lug_x", "lug_y", "lug_z")  # unit loads on the pin bore along x, y, z

_PARAM_KEYS = {"box_mm", "bolts", "lug", "keepouts_mm", "load_N", "case_weights"}
_BOLT_KEYS = {"centres_yz_mm", "pad_r_mm", "pad_t_mm", "hole_r_mm", "clearance_mm"}
_LUG_KEYS = {"centre_mm", "pin_r_mm", "half_mm", "length_mm"}
_WEIGHT_KEYS = {"hang", "swing"}


def _positive(where: str, v: object) -> float:
    if not float(v) > 0.0:
        raise ValueError(f"{where} must be positive, got {v!r}")
    return float(v)


def _numbers(where: str, v: object, n: int, what: str) -> tuple[float, ...]:
    """`v` as n floats; ValueError naming `where` if it is not a list of n numbers."""
    ok = isinstance(v, list | tuple) and len(v) == n
    ok = ok and all(isinstance(x, int | float) and not isinstance(x, bool) for x in v)
    if not ok:
        raise ValueError(f"{where} must be {what}, got {v!r}")
    return tuple(float(x) for x in v)


def _pair(where: str, v: object) -> tuple[float, float]:
    return _numbers(where, v, 2, "two numbers")


def _check_params(params: dict) -> None:
    exact_keys(params, _PARAM_KEYS, "params")
    exact_keys(params["bolts"], _BOLT_KEYS, "params.bolts")
    exact_keys(params["lug"], _LUG_KEYS, "params.lug")
    exact_keys(params["case_weights"], _WEIGHT_KEYS, "params.case_weights")
    box = params["box_mm"]
    if not (isinstance(box, list) and len(box) == 3 and all(float(v) > 0.0 for v in box)):
        raise ValueError(f"params.box_mm must be three positive lengths (x, y, z), got {box!r}")
    b, lug = params["bolts"], params["lug"]
    centres = b["centres_yz_mm"]
    if not (isinstance(centres, list) and centres):
        raise ValueError(f"params.bolts.centres_yz_mm must list (y, z) centres, got {centres!r}")
    for i, c in enumerate(centres):
        _pair(f"params.bolts.centres_yz_mm[{i}]", c)
    for key in ("pad_r_mm", "pad_t_mm", "hole_r_mm", "clearance_mm"):
        _positive(f"params.bolts.{key}", b[key])
    if float(b["hole_r_mm"]) >= float(b["pad_r_mm"]):
        raise ValueError("params.bolts.hole_r_mm must be smaller than pad_r_mm")
    _numbers("params.lug.centre_mm", lug["centre_mm"], 3, "three numbers (x, y, z)")
    for key in ("pin_r_mm", "half_mm", "length_mm"):
        _positive(f"params.lug.{key}", lug[key])
    if float(lug["pin_r_mm"]) >= float(lug["half_mm"]):
        raise ValueError("params.lug.pin_r_mm must be smaller than half_mm")
    keepouts = params["keepouts_mm"]
    if not isinstance(keepouts, list):
        raise ValueError(f"params.keepouts_mm must be a list of [x, z, r], got {keepouts!r}")
    for i, k in enumerate(keepouts):
        if not (isinstance(k, list) and len(k) == 3 and float(k[2]) > 0.0):
            raise ValueError(f"params.keepouts_mm[{i}] must be [x, z, r > 0], got {k!r}")
    if float(params["load_N"]) < 0.0:
        raise ValueError(f"params.load_N must not be negative, got {params['load_N']}")
    for key, v in params["case_weights"].items():
        if float(v) < 0.0:
            raise ValueError(f"case_weights.{key} must not be negative, got {v}")


def build(params: dict, settings: RunSettings, base_dir: Path) -> Problem:
    """The box is round(L / h) cells per axis; every feature is voxelised by cell centre, so it
    exists at any h fine enough to hold it (a load or support with no node raises ValueError)."""
    _check_params(params)
    h = settings.h_mm
    shape = tuple(round(float(v) / h) for v in params["box_mm"])
    if min(shape) < 2:
        raise ValueError(f"box_mm {params['box_mm']} has fewer than 2 cells along an axis at h {h}")
    nx, ny, nz = shape
    X, Y, Z = cell_centres(shape, h, (0.0, 0.0, 0.0))
    b, lug = params["bolts"], params["lug"]

    # keep-outs first: they win over every solid feature
    void = torch.zeros(shape, dtype=torch.bool)
    pads = []
    for y0, z0 in b["centres_yz_mm"]:
        r2 = (Y - y0) ** 2 + (Z - z0) ** 2
        void |= (r2 < float(b["hole_r_mm"]) ** 2) & (X < float(b["clearance_mm"]))
        pads.append((r2 < float(b["pad_r_mm"]) ** 2) & (X < float(b["pad_t_mm"])))
    px, py, pz = (float(v) for v in lug["centre_mm"])
    along = (X - px).abs() < float(lug["length_mm"]) / 2  # the lug's extent along the pin (x)
    bore = ((Y - py) ** 2 + (Z - pz) ** 2 < float(lug["pin_r_mm"]) ** 2) & along
    void |= bore
    for x0, z0, r in params["keepouts_mm"]:
        void |= (X - float(x0)) ** 2 + (Z - float(z0)) ** 2 < float(r) ** 2

    a = float(lug["half_mm"])
    ring = ((Y - py).abs() < a) & ((Z - pz).abs() < a) & along
    lug_cells = ring & ~void
    pads = [p & ~void for p in pads]
    solid = lug_cells.clone()
    for p in pads:
        solid |= p
    domain = Domain(
        design=~(solid | void), solid=solid, void=void, h_mm=h, origin_mm=(0.0, 0.0, 0.0)
    )

    # loads: the bore surface inside the lug; supports: the wall-face (x = 0) nodes of the pads
    bore_nodes = require_nodes(nodes_of(lug_cells) & nodes_of(bore), "lug")
    n = int(bore_nodes.sum())
    F = torch.zeros(len(NAMES), 3, nx + 1, ny + 1, nz + 1, dtype=torch.float64)
    for i in range(3):
        F[i, i][bore_nodes] = 1.0 / n
    fixed = torch.zeros(nx + 1, ny + 1, nz + 1, dtype=torch.bool)
    for i, p in enumerate(pads):
        face = nodes_of(p)
        face[1:] = False
        fixed |= require_nodes(face, f"bolt_{i}")

    P = float(params["load_N"])
    w = {k: float(v) for k, v in params["case_weights"].items()}
    sigma = math.radians(settings.direction_sigma_deg)
    # hang: P straight down (-z) on the pin
    hang = Case(
        "hang",
        torch.tensor([0.0, 0.0, -P], dtype=torch.float64),
        torch.zeros(3, 3, dtype=torch.float64),
        w["hang"],
    )
    # swing: P at angle t ~ N(-90 deg, sigma) from +y in the y-z plane (normal to the pin): down,
    # swaying along the wall
    swing = direction_case("swing", len(NAMES), 1, 2, P, -math.pi / 2, sigma, w["swing"])
    anchors = {f"bolt_{i}": p for i, p in enumerate(pads)}
    anchors["lug"] = lug_cells
    return Problem(
        name="wall_bracket",
        settings=settings,
        domain=domain,
        basis=LoadBasis(F=F, names=NAMES, fixed=fixed),
        cases=[hang, swing],
        anchors=anchors,
    )
