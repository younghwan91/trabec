"""Heat sink example (steady heat conduction): a chip heats a solid spreader plate at the bottom
of a box from below, and two cold bars on the top edges (e.g. heat-pipe clamps or a cold plate's
channels) hold T = 0. The rest of the box is the design region, which routes the heat from the
spreader to the bars at a given volume fraction of conductor.

Uncertainty: where the chip's hot spot sits is not known in advance (it depends on the
workload), so the "hot_spot" case is a discrete set of scenarios, one per hot-spot position, each
adding the hot-spot power on top of the steady footprint power. Units mm, W, K, W / (mm K).

No void, no penalty and no reference design.
"""

from __future__ import annotations

from pathlib import Path

import torch

from trabec.problem.domain import Domain, cell_centres
from trabec.problem.loads import LoadBasis, require_nodes
from trabec.problem.problem import Problem
from trabec.problem.spec import (
    Case,
    RunSettings,
    SettingsRefused,
    ThermalMaterial,
    discrete_case,
    exact_keys,
)

_PARAM_KEYS = {
    "box_mm",
    "base_mm",
    "footprint_half_mm",
    "hot_spots_mm",
    "hot_spot_half_mm",
    "cold_bar_mm",
    "power_W",
    "case_weights",
}
_POWER_KEYS = {"footprint", "hot_spot"}
_WEIGHT_KEYS = {"base", "hot_spot"}


def _positive(value, name: str) -> float:
    if not float(value) > 0.0:
        raise ValueError(f"params.{name} must be positive, got {value!r}")
    return float(value)


def _check_params(params: dict) -> None:
    exact_keys(params, _PARAM_KEYS, "params")
    exact_keys(params["power_W"], _POWER_KEYS, "params.power_W")
    exact_keys(params["case_weights"], _WEIGHT_KEYS, "params.case_weights")
    box = params["box_mm"]
    if not (isinstance(box, list) and len(box) == 3 and all(float(v) > 0.0 for v in box)):
        raise ValueError(f"params.box_mm must be three positive lengths (x, y, z), got {box!r}")
    for key in ("base_mm", "footprint_half_mm", "hot_spot_half_mm", "cold_bar_mm"):
        _positive(params[key], key)
    spots = params["hot_spots_mm"]
    if not (
        isinstance(spots, list)
        and spots
        and all(isinstance(s, list) and len(s) == 2 for s in spots)
    ):
        raise ValueError(f"params.hot_spots_mm must be a list of (x, y) centres, got {spots!r}")
    for group in ("power_W", "case_weights"):
        for key, v in params[group].items():
            if float(v) < 0.0:
                raise ValueError(f"params.{group}.{key} must not be negative, got {v}")


def _flux_on_bottom(cells2d: torch.Tensor, nz: int, name: str) -> torch.Tensor:
    """(1, nx+1, ny+1, nz+1) nodal heat input of 1 W spread evenly over the bottom faces of the
    cells (nx, ny) of the first layer: consistent loads of a uniform flux, h^2 / 4 per corner."""
    nx, ny = cells2d.shape
    n = int(cells2d.sum())
    if n == 0:
        raise ValueError(f"heat input '{name}' covers no cell of the base")
    F = torch.zeros(1, nx + 1, ny + 1, nz + 1, dtype=torch.float64)
    share = cells2d.to(torch.float64) / (4 * n)
    for dx in (0, 1):
        for dy in (0, 1):
            F[0, dx : dx + nx, dy : dy + ny, 0] += share
    require_nodes(F[0] != 0, name)
    return F


def build(params: dict, settings: RunSettings, base_dir: Path) -> Problem:
    """The box is round(L / h) cells per axis. Solid: the spreader plate (the chip footprint in
    the bottom round(base_mm / h) layers, at least one) and the cold bars (the top layer within
    `cold_bar_mm` of x = 0 and x = L). The heat enters through the plate's bottom face; the
    bars' top faces are T = 0."""
    _check_params(params)
    if not isinstance(settings.material, ThermalMaterial):
        raise SettingsRefused("heat_sink is a conduction problem: set `physics: conduction`")
    h = settings.h_mm
    shape = tuple(round(float(v) / h) for v in params["box_mm"])
    nx, ny, nz = shape
    base_layers = max(1, round(float(params["base_mm"]) / h))
    if min(shape) < 2 or base_layers >= nz - 1:
        raise ValueError(f"box_mm {params['box_mm']} is too small at h {h} for the base plate")
    X, Y, _ = cell_centres(shape, h, (0.0, 0.0, 0.0))
    Lx = nx * h
    cx, cy = Lx / 2, ny * h / 2
    a = float(params["footprint_half_mm"])
    X2, Y2 = X[:, :, 0], Y[:, :, 0]
    chip = ((X2 - cx).abs() < a) & ((Y2 - cy).abs() < a)  # (nx, ny) footprint cells
    base = torch.zeros(shape, dtype=torch.bool)
    base[:, :, :base_layers] = chip[:, :, None]
    bar = float(params["cold_bar_mm"])
    cold = torch.zeros(shape, dtype=torch.bool)
    cold[:, :, -1] = ((X < bar) | (X > Lx - bar))[:, :, -1]
    if not cold.any():
        raise ValueError(f"cold_bar_mm {bar} selects no cell at h {h}")
    solid = base | cold
    domain = Domain(
        design=~solid,
        solid=solid,
        void=torch.zeros(shape, dtype=torch.bool),
        h_mm=h,
        origin_mm=(0.0, 0.0, 0.0),
    )

    # heat inputs: the footprint and each hot spot, 1 W each, on the plate's bottom face
    names = ["footprint"]
    rows = [_flux_on_bottom(chip, nz, "footprint")]
    s = float(params["hot_spot_half_mm"])
    for i, (x, y) in enumerate(params["hot_spots_mm"]):
        names.append(f"hot_spot_{i}")
        patch = ((X2 - float(x)).abs() < s) & ((Y2 - float(y)).abs() < s)
        if bool((patch & ~chip).any()):
            raise ValueError(f"hot spot {i} at {(x, y)} reaches outside the chip footprint")
        rows.append(_flux_on_bottom(patch, nz, names[-1]))
    F = torch.stack(rows)  # (R, 1, nx+1, ny+1, nz+1)
    fixed = torch.zeros(nx + 1, ny + 1, nz + 1, dtype=torch.bool)
    for dx in (0, 1):
        for dy in (0, 1):
            fixed[dx : dx + nx, dy : dy + ny, nz] |= cold[:, :, -1]

    P = {k: float(v) for k, v in params["power_W"].items()}
    w = {k: float(v) for k, v in params["case_weights"].items()}
    R, S = len(names), len(names) - 1
    steady = torch.zeros(R, dtype=torch.float64)
    steady[0] = P["footprint"]
    base_case = Case("base", steady, torch.zeros(R, R, dtype=torch.float64), w["base"])
    # hot spot: the footprint power plus one hot spot, which one being equally likely
    coeffs = steady.repeat(S, 1)
    coeffs[torch.arange(S), torch.arange(1, R)] = P["hot_spot"]
    probs = torch.full((S,), 1.0 / S, dtype=torch.float64)
    spot_case = discrete_case("hot_spot", probs, coeffs, w["hot_spot"])
    return Problem(
        name="heat_sink",
        settings=settings,
        domain=domain,
        basis=LoadBasis(F=F, names=tuple(names), fixed=fixed),
        cases=[base_case, spot_case],
        anchors={"base": base, "cold_bars": cold},
    )
