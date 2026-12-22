"""Drone-frame parameters from the problem file's `params`, and its load cases (mm, N)."""

from __future__ import annotations

import math
from dataclasses import dataclass, fields
from pathlib import Path

import torch

from trabec.examples.drone_frame.geometry import MOTOR_SIGNS, FrameParams
from trabec.examples.drone_frame.loads import MassParams
from trabec.problem.loads import LoadBasis
from trabec.problem.spec import Case, RunSettings, direction_case, discrete_case, exact_keys


@dataclass(frozen=True)
class DroneParams:
    frame: FrameParams
    loads_N: dict[str, float]  # thrust_hover, thrust_max, landing_total, yaw_torque_Nmm, crash
    case_weights: dict[str, float]
    masses_g: MassParams  # lumped masses for inertia relief (problem v3)
    reference_outline: Path  # plan outline of the reference X frame (JSON)


_PARAM_KEYS = {"frame", "loads_N", "case_weights", "masses_g", "reference_outline"}
_LOAD_KEYS = {"thrust_hover", "thrust_max", "landing_total", "yaw_torque_Nmm", "crash"}
_WEIGHT_KEYS = {
    "hover",
    "roll",
    "pitch",
    "yaw",
    "landing",
    "crash",
}  # crash is split over 4 corners


def parse_params(params: dict, base_dir: Path) -> DroneParams:
    """Strict keys; `reference_outline` is relative to `base_dir` (the problem file's folder)."""
    exact_keys(params, _PARAM_KEYS, "params")
    exact_keys(params["frame"], {f.name for f in fields(FrameParams)}, "params.frame")
    exact_keys(params["loads_N"], _LOAD_KEYS, "params.loads_N")
    exact_keys(params["case_weights"], _WEIGHT_KEYS, "params.case_weights")
    exact_keys(params["masses_g"], {f.name for f in fields(MassParams)}, "params.masses_g")
    for key, v in params["masses_g"].items():
        if not float(v) > 0.0:
            raise ValueError(f"masses_g.{key} must be positive, got {v}")
    for group in ("loads_N", "case_weights"):
        for key, v in params[group].items():
            if float(v) < 0.0:
                raise ValueError(f"{group}.{key} must not be negative, got {v}")
    frame = dict(params["frame"])
    post_z = frame["post_z_mm"]
    if not (isinstance(post_z, list | tuple) and len(post_z) == 2 and post_z[0] < post_z[1]):
        raise ValueError(f"params.frame.post_z_mm must be [bottom, top] mm, got {post_z!r}")
    frame["post_z_mm"] = tuple(float(v) for v in post_z)
    return DroneParams(
        frame=FrameParams(**frame),
        loads_N={k: float(v) for k, v in params["loads_N"].items()},
        case_weights={k: float(v) for k, v in params["case_weights"].items()},
        masses_g=MassParams(**{k: float(v) for k, v in params["masses_g"].items()}),
        reference_outline=Path(base_dir) / params["reference_outline"],
    )


def build_cases(params: DroneParams, settings: RunSettings, basis: LoadBasis) -> list[Case]:
    R = len(basis.names)
    ix = basis.names.index
    L = params.loads_N
    w = params.case_weights
    zero = lambda: torch.zeros(R, R, dtype=torch.float64)  # noqa: E731

    def mean_of(coeffs: dict[str, float]) -> torch.Tensor:
        m = torch.zeros(R, dtype=torch.float64)
        for name, v in coeffs.items():
            m[ix(name)] = v
        return m

    cases = [
        Case(
            "hover",
            mean_of({f"thrust_{i}": L["thrust_hover"] for i in range(4)}),
            zero(),
            w["hover"],
        )
    ]
    # roll loads the motors on the y- side, pitch those on the x- side (signs from MOTOR_SIGNS)
    roll = [i for i, (_, sy) in enumerate(MOTOR_SIGNS) if sy < 0]
    pitch = [i for i, (sx, _) in enumerate(MOTOR_SIGNS) if sx < 0]
    cases.append(
        Case("roll", mean_of({f"thrust_{i}": L["thrust_max"] for i in roll}), zero(), w["roll"])
    )
    cases.append(
        Case("pitch", mean_of({f"thrust_{i}": L["thrust_max"] for i in pitch}), zero(), w["pitch"])
    )
    cases.append(Case("yaw", mean_of({"yaw": L["yaw_torque_Nmm"]}), zero(), w["yaw"]))

    # landing: one foot takes the whole load, each foot equally likely: four exact scenarios
    # with coefficients L * e_i (not a Gaussian with their covariance, which would put 28 % of
    # its mass on pulling loads and report a spread where the four feet are alike)
    coeffs = torch.zeros(4, R, dtype=torch.float64)
    for i in range(4):
        coeffs[i, ix(f"foot_{i}")] = L["landing_total"]
    probs = torch.full((4,), 0.25, dtype=torch.float64)
    cases.append(discrete_case("landing", probs, coeffs, w["landing"]))

    sigma = math.radians(settings.direction_sigma_deg)
    for i, (sx, sy) in enumerate(MOTOR_SIGNS):
        theta0 = math.atan2(-sy, -sx)  # horizontal, from the corner towards the centre
        cases.append(
            direction_case(
                f"crash_{i}",
                R,
                ix(f"crash_{i}_x"),
                ix(f"crash_{i}_y"),
                L["crash"],
                theta0,
                sigma,
                w["crash"] / 4,
            )
        )
    return cases
