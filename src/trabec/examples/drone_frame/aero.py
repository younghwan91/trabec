"""Aero proxy: how much material sits in the air column under each propeller."""

from __future__ import annotations

import torch

from trabec.examples.drone_frame.geometry import Frame
from trabec.problem.domain import cell_centres


def _disc_columns(frame: Frame, like: torch.Tensor) -> torch.Tensor:
    """(nx, ny) columns inside a propeller disc. Built on every call in `like`'s dtype and
    device: a float64 mask reused for float32 densities could flip columns on the disc edge."""
    d = frame.domain
    X, Y, _ = cell_centres(d.design.shape, d.h_mm, d.origin_mm, like.dtype, like.device)
    X, Y = X[:, :, 0], Y[:, :, 0]
    motors = frame.motors_mm.to(like.dtype)
    inside = torch.zeros_like(X, dtype=torch.bool)
    for mx, my in motors.tolist():
        disc = torch.hypot(X - mx, Y - my) < frame.params.prop_r_mm
        if not disc.any():
            raise ValueError(f"no grid column lies inside the propeller disc at ({mx}, {my})")
        inside |= disc
    return inside


def aero_penalty(rho: torch.Tensor, frame: Frame) -> torch.Tensor:
    """Mean over xy columns inside the propeller discs of 1 - prod_z (1 - rho).

    0 means nothing under the propellers, 1 means every disc column is blocked. z is the
    propeller axis.
    """
    inside = _disc_columns(frame, rho)
    blocked = 1.0 - torch.prod(1.0 - rho, dim=2)
    return blocked[inside].mean()
