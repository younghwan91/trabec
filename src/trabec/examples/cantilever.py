"""Cantilever example: a box beam fixed at x = 0 with a tip load whose direction is uncertain in
the y-z plane (the cross-section), so the optimum is a 3D section, not an extruded 2D beam.

No void, no penalty and no reference design.
"""

from __future__ import annotations

import math
from pathlib import Path

import torch

from trabec.problem.domain import Domain, cell_centres
from trabec.problem.loads import LoadBasis, nodes_of, require_nodes
from trabec.problem.problem import Problem
from trabec.problem.spec import Case, RunSettings, direction_case, exact_keys

NAMES: tuple[str, ...] = ("tip_y", "tip_z")  # unit tip loads along y and along z

_PARAM_KEYS = {"box_mm", "tip_pad_mm", "load_N", "case_weights"}
_WEIGHT_KEYS = {"down", "swing"}


def _check_params(params: dict) -> None:
    exact_keys(params, _PARAM_KEYS, "params")
    exact_keys(params["case_weights"], _WEIGHT_KEYS, "params.case_weights")
    box = params["box_mm"]
    if not (isinstance(box, list) and len(box) == 3 and all(float(v) > 0.0 for v in box)):
        raise ValueError(f"params.box_mm must be three positive lengths (x, y, z), got {box!r}")
    if float(params["tip_pad_mm"]) <= 0.0:
        raise ValueError(f"params.tip_pad_mm must be positive, got {params['tip_pad_mm']}")
    if float(params["load_N"]) < 0.0:
        raise ValueError(f"params.load_N must not be negative, got {params['load_N']}")
    for key, v in params["case_weights"].items():
        if float(v) < 0.0:
            raise ValueError(f"case_weights.{key} must not be negative, got {v}")


def build(params: dict, settings: RunSettings, base_dir: Path) -> Problem:
    """The box is round(L / h) cells per axis (exactly L when h divides it). The root layer
    (x = 0) and a square pad of half-width `tip_pad_mm` on the last layer (x = L) are solid."""
    _check_params(params)
    h = settings.h_mm
    shape = tuple(round(float(v) / h) for v in params["box_mm"])
    if min(shape) < 2:
        raise ValueError(f"box_mm {params['box_mm']} has fewer than 2 cells along an axis at h {h}")
    nx, ny, nz = shape
    _, Y, Z = cell_centres(shape, h, (0.0, 0.0, 0.0))
    a = float(params["tip_pad_mm"])
    pad = ((Y - ny * h / 2).abs() < a) & ((Z - nz * h / 2).abs() < a)
    root = torch.zeros(shape, dtype=torch.bool)
    root[0] = True
    tip = torch.zeros(shape, dtype=torch.bool)
    tip[-1] = pad[-1]
    domain = Domain(
        design=~(root | tip),
        solid=root | tip,
        void=torch.zeros(shape, dtype=torch.bool),
        h_mm=h,
        origin_mm=(0.0, 0.0, 0.0),
    )

    # loads: spread evenly over the pad's nodes on the x = L face; supports: the whole x = 0 face
    tip_nodes = nodes_of(tip)
    tip_nodes[:-1] = False
    tip_nodes = require_nodes(tip_nodes, "tip")
    F = torch.zeros(len(NAMES), 3, nx + 1, ny + 1, nz + 1, dtype=torch.float64)
    F[0, 1][tip_nodes] = 1.0 / int(tip_nodes.sum())
    F[1, 2][tip_nodes] = 1.0 / int(tip_nodes.sum())
    fixed = torch.zeros(nx + 1, ny + 1, nz + 1, dtype=torch.bool)
    fixed[0] = True

    P = float(params["load_N"])
    w = {k: float(v) for k, v in params["case_weights"].items()}
    sigma = math.radians(settings.direction_sigma_deg)
    # down: P along -z
    down = Case(
        "down",
        torch.tensor([0.0, -P], dtype=torch.float64),
        torch.zeros(2, 2, dtype=torch.float64),
        w["down"],
    )
    # swing: P at angle t ~ N(-90 deg, sigma) from +y in the y-z plane: -z, swinging towards +-y
    swing = direction_case("swing", len(NAMES), 0, 1, P, -math.pi / 2, sigma, w["swing"])
    cases = [down, swing]
    return Problem(
        name="cantilever",
        settings=settings,
        domain=domain,
        basis=LoadBasis(F=F, names=NAMES, fixed=fixed),
        cases=cases,
        anchors={"root": root, "tip": tip},
    )
