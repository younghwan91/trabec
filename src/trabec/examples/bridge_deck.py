"""Bridge deck example: a deck slab spanning x between two bearings, carrying its own spread load,
a vehicle that may stand at any of several stations along the span, and a side wind whose
direction is uncertain in the horizontal plane.

Physical story: a short footbridge or road bridge; the optimiser grows what carries the deck down
to the abutments.

Axes: x along the span, y across it, z up. Solid: the deck (the top layers, full span and width)
and one bearing block at the bottom of each end, full width. Supports: the bottom (z = 0) nodes of
both bearings. Loads: the deck load spread over the deck's top-face nodes; each vehicle station
spread over a lane patch of the top face; the wind spread over every deck node. No void, no
penalty and no reference design.
"""

from __future__ import annotations

import math
from pathlib import Path

import torch

from trabec.problem.domain import Domain, cell_centres, node_coords
from trabec.problem.loads import LoadBasis, nodes_of, require_nodes
from trabec.problem.problem import Problem
from trabec.problem.spec import Case, RunSettings, direction_case, exact_keys

_PARAM_KEYS = {
    "box_mm",
    "deck_t_mm",
    "bearing_mm",
    "stations",
    "lane_half_mm",
    "patch_half_mm",
    "loads_N",
    "case_weights",
}
_BEARING_KEYS = {"length", "height"}
_LOAD_KEYS = {"deck", "vehicle", "wind"}
_WEIGHT_KEYS = {"deck", "vehicle", "wind"}  # vehicle is split equally over the stations


def basis_names(stations: int) -> tuple[str, ...]:
    """deck (z), one vehicle load (z) per station, wind_x and wind_y; all unit loads."""
    return ("deck", *(f"vehicle_{i}" for i in range(stations)), "wind_x", "wind_y")


def _check_params(params: dict) -> None:
    exact_keys(params, _PARAM_KEYS, "params")
    exact_keys(params["bearing_mm"], _BEARING_KEYS, "params.bearing_mm")
    exact_keys(params["loads_N"], _LOAD_KEYS, "params.loads_N")
    exact_keys(params["case_weights"], _WEIGHT_KEYS, "params.case_weights")
    box = params["box_mm"]
    if not (isinstance(box, list) and len(box) == 3 and all(float(v) > 0.0 for v in box)):
        raise ValueError(f"params.box_mm must be three positive lengths (x, y, z), got {box!r}")
    for key in ("deck_t_mm", "lane_half_mm", "patch_half_mm"):
        if not float(params[key]) > 0.0:
            raise ValueError(f"params.{key} must be positive, got {params[key]!r}")
    for key, v in params["bearing_mm"].items():
        if not float(v) > 0.0:
            raise ValueError(f"params.bearing_mm.{key} must be positive, got {v!r}")
    n = params["stations"]
    if isinstance(n, bool) or not isinstance(n, int) or n < 1:
        raise ValueError(f"params.stations must be a positive whole number, got {n!r}")
    for group in ("loads_N", "case_weights"):
        for key, v in params[group].items():
            if float(v) < 0.0:
                raise ValueError(f"{group}.{key} must not be negative, got {v}")


def build(params: dict, settings: RunSettings, base_dir: Path) -> Problem:
    """The box is round(L / h) cells per axis; the deck and the bearings are voxelised by cell
    centre and the load patches by node position, so each exists at any h fine enough to hold it
    (a load or support with no node raises ValueError). Station i sits at x = (i + 1/2) L / n."""
    _check_params(params)
    h = settings.h_mm
    shape = tuple(round(float(v) / h) for v in params["box_mm"])
    if min(shape) < 2:
        raise ValueError(f"box_mm {params['box_mm']} has fewer than 2 cells along an axis at h {h}")
    nx, ny, nz = shape
    L, W, H = nx * h, ny * h, nz * h
    X, _, Z = cell_centres(shape, h, (0.0, 0.0, 0.0))
    deck = Z > H - float(params["deck_t_mm"])
    bl, bh = float(params["bearing_mm"]["length"]), float(params["bearing_mm"]["height"])
    bearings = [(X < bl) & (Z < bh), (X > L - bl) & (Z < bh)]
    solid = deck | bearings[0] | bearings[1]
    domain = Domain(
        design=~solid,
        solid=solid,
        void=torch.zeros(shape, dtype=torch.bool),
        h_mm=h,
        origin_mm=(0.0, 0.0, 0.0),
    )

    n = int(params["stations"])
    names = basis_names(n)
    NX, NY, _ = node_coords(shape, h, (0.0, 0.0, 0.0))
    top = nodes_of(deck)
    top[:, :, :-1] = False
    lane = (NY - W / 2).abs() <= float(params["lane_half_mm"])
    a = float(params["patch_half_mm"])
    patches = [
        require_nodes(top & lane & ((NX - (i + 0.5) * L / n).abs() <= a), f"vehicle_{i}")
        for i in range(n)
    ]
    deck_nodes = require_nodes(nodes_of(deck), "wind")
    F = torch.zeros(len(names), 3, nx + 1, ny + 1, nz + 1, dtype=torch.float64)
    for i, mask in enumerate([require_nodes(top, "deck"), *patches]):
        F[i, 2][mask] = 1.0 / int(mask.sum())
    F[n + 1, 0][deck_nodes] = 1.0 / int(deck_nodes.sum())
    F[n + 2, 1][deck_nodes] = 1.0 / int(deck_nodes.sum())
    fixed = torch.zeros(nx + 1, ny + 1, nz + 1, dtype=torch.bool)
    for i, cells in enumerate(bearings):
        bottom = nodes_of(cells)
        bottom[:, :, 1:] = False
        fixed |= require_nodes(bottom, f"bearing_{i}")

    R = len(names)
    P = {k: float(v) for k, v in params["loads_N"].items()}
    w = {k: float(v) for k, v in params["case_weights"].items()}
    zero = torch.zeros(R, R, dtype=torch.float64)

    def down(i: int, load: float) -> torch.Tensor:
        m = torch.zeros(R, dtype=torch.float64)
        m[i] = -load
        return m

    # deck: the spread load (surfacing, crowd) straight down on the whole top face
    cases = [Case("deck", down(0, P["deck"]), zero, w["deck"])]
    # vehicle at station i: one case per station, the vehicle weight split equally over them
    cases += [
        Case(f"vehicle_{i}", down(1 + i, P["vehicle"]), zero, w["vehicle"] / n) for i in range(n)
    ]
    # wind: horizontal, at angle t ~ N(90 deg, sigma) from +x: across the span (+y), gusting
    # obliquely along it
    sigma = math.radians(settings.direction_sigma_deg)
    cases.append(direction_case("wind", R, n + 1, n + 2, P["wind"], math.pi / 2, sigma, w["wind"]))
    return Problem(
        name="bridge_deck",
        settings=settings,
        domain=domain,
        basis=LoadBasis(F=F, names=names, fixed=fixed),
        cases=cases,
        anchors={"deck": deck, "bearing_0": bearings[0], "bearing_1": bearings[1]},
    )
