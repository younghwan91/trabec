"""Heated bracket example (one-way thermo-elasticity): a bracket spans between two walls, which
clamp it and hold it at the coolant temperature. A device on a solid pad in the middle of its top
face weighs on it and heats it; the heat flows to the walls, and the warmed bracket, held by both
walls, cannot expand freely, so its own thermal strain loads it on top of the weight.

Uncertainty: the device's power is not known in advance (it depends on its duty), so the "power"
case is a discrete set of equally likely powers. The walls sit `ambient_offset_K` above the
temperature at which the bracket was mounted stress-free, a uniform temperature change in every
case. Units mm, N, MPa, W, K.

Basis loads: "weight" (1 N down on the pad's top nodes), "heat" (1 W into the pad's top face) and
"offset" (a uniform 1 K). No void, no penalty and no reference design.
"""

from __future__ import annotations

from pathlib import Path

import torch

from trabec.problem.domain import Domain, cell_centres
from trabec.problem.loads import LoadBasis, ThermalLoads, nodes_of, require_nodes
from trabec.problem.problem import Problem
from trabec.problem.spec import (
    Case,
    RunSettings,
    ThermoElasticMaterial,
    discrete_case,
    exact_keys,
)

NAMES: tuple[str, ...] = ("weight", "heat", "offset")

_PARAM_KEYS = {"box_mm", "wall_mm", "pad_half_mm", "weight_N", "power_W", "ambient_offset_K",
               "case_weights"}  # fmt: skip
_POWER_KEYS = {"nominal", "scenarios"}
_WEIGHT_KEYS = {"service", "power"}


def _check_params(params: dict) -> None:
    exact_keys(params, _PARAM_KEYS, "params")
    exact_keys(params["power_W"], _POWER_KEYS, "params.power_W")
    exact_keys(params["case_weights"], _WEIGHT_KEYS, "params.case_weights")
    box = params["box_mm"]
    if not (isinstance(box, list) and len(box) == 3 and all(float(v) > 0.0 for v in box)):
        raise ValueError(f"params.box_mm must be three positive lengths (x, y, z), got {box!r}")
    for key in ("wall_mm", "pad_half_mm"):
        if not float(params[key]) > 0.0:
            raise ValueError(f"params.{key} must be positive, got {params[key]!r}")
    if float(params["weight_N"]) < 0.0:
        raise ValueError(f"params.weight_N must not be negative, got {params['weight_N']}")
    powers = params["power_W"]["scenarios"]
    if not (isinstance(powers, list) and powers and all(float(p) >= 0.0 for p in powers)):
        raise ValueError(f"params.power_W.scenarios must be nonnegative powers, got {powers!r}")
    if float(params["power_W"]["nominal"]) < 0.0:
        raise ValueError("params.power_W.nominal must not be negative")
    for key, v in params["case_weights"].items():
        if float(v) < 0.0:
            raise ValueError(f"params.case_weights.{key} must not be negative, got {v}")


def build(params: dict, settings: RunSettings, base_dir: Path) -> Problem:
    """The box is round(L / h) cells per axis. Solid: the walls (the first and last
    max(1, round(wall_mm / h)) layers along x) and the pad (the top layer within `pad_half_mm`
    of the top face's centre). The walls' outer faces (x = 0 and x = L) are clamped and cooled."""
    _check_params(params)
    if not isinstance(settings.material, ThermoElasticMaterial):
        raise ValueError("heated_bracket is a thermo-elastic problem: set `physics: thermoelastic`")
    h = settings.h_mm
    shape = tuple(round(float(v) / h) for v in params["box_mm"])
    nx, ny, nz = shape
    wall = max(1, round(float(params["wall_mm"]) / h))
    if min(shape) < 2 or 2 * wall >= nx - 1:
        raise ValueError(f"box_mm {params['box_mm']} is too small at h {h} for the walls")
    X, Y, _ = cell_centres(shape, h, (0.0, 0.0, 0.0))
    a = float(params["pad_half_mm"])
    walls = torch.zeros(shape, dtype=torch.bool)
    walls[:wall] = walls[-wall:] = True
    pad = torch.zeros(shape, dtype=torch.bool)
    pad[:, :, -1] = (((X - nx * h / 2).abs() < a) & ((Y - ny * h / 2).abs() < a))[:, :, -1]
    if not pad.any() or bool((pad & walls).any()):
        raise ValueError(f"pad_half_mm {a} gives no pad, or one reaching a wall, at h {h}")
    solid = walls | pad
    domain = Domain(
        design=~solid,
        solid=solid,
        void=torch.zeros(shape, dtype=torch.bool),
        h_mm=h,
        origin_mm=(0.0, 0.0, 0.0),
    )

    N = (nx + 1, ny + 1, nz + 1)
    top = nodes_of(pad)
    top[..., :-1] = False
    top = require_nodes(top, "pad")
    F = torch.zeros(len(NAMES), 3, *N, dtype=torch.float64)
    F[0, 2][top] = -1.0 / int(top.sum())  # 1 N of weight, spread over the pad's top nodes
    Q = torch.zeros(len(NAMES), 1, *N, dtype=torch.float64)
    share = pad[:, :, -1].to(torch.float64) / (4 * int(pad.sum()))  # 1 W, h^2 / 4 per corner
    for dx in (0, 1):
        for dy in (0, 1):
            Q[1, 0, dx : dx + nx, dy : dy + ny, nz] += share
    offset = torch.tensor([0.0, 0.0, 1.0], dtype=torch.float64)
    fixed = torch.zeros(N, dtype=torch.bool)
    fixed[0] = fixed[-1] = True  # clamped and cooled: the walls' outer faces
    thermal = ThermalLoads(Q=Q, fixed=fixed.clone(), offset=offset)

    W, dT = float(params["weight_N"]), float(params["ambient_offset_K"])
    P = float(params["power_W"]["nominal"])
    w = {k: float(v) for k, v in params["case_weights"].items()}
    service = Case(
        "service",
        torch.tensor([W, P, dT], dtype=torch.float64),
        torch.zeros(3, 3, dtype=torch.float64),
        w["service"],
    )
    powers = torch.tensor([float(p) for p in params["power_W"]["scenarios"]], dtype=torch.float64)
    coeffs = torch.stack([torch.full_like(powers, W), powers, torch.full_like(powers, dT)], dim=1)
    probs = torch.full((len(powers),), 1.0 / len(powers), dtype=torch.float64)
    power = discrete_case("power", probs, coeffs, w["power"])
    return Problem(
        name="heated_bracket",
        settings=settings,
        domain=domain,
        basis=LoadBasis(F=F, names=NAMES, fixed=fixed, thermal=thermal),
        cases=[service, power],
        anchors={"walls": walls, "pad": pad},
    )
