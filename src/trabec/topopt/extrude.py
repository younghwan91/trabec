"""Extrusion constraint for 2.5D designs: one 2D field of design variables, constant along an
axis of the 3D grid (axis order x, y, z).

A 2.5D optimisation keeps x2d as its variables, maps them to the 3D grid with `extrude`, and
maps a 3D sensitivity back with `extrude_adjoint` (the transpose of `extrude`: the sum along the
axis). Comparing a 2.5D design with a free 3D one at the same mass separates what the plan
layout gains from what sectioning through the third axis gains. Not yet wired into the
optimiser.
"""

from __future__ import annotations

import torch


def extrude(x2d: torch.Tensor, axis: int, n: int) -> torch.Tensor:
    """3D field with `x2d` repeated `n` times along `axis` (0, 1 or 2): x3d.select(axis, i) is
    x2d for every i. A copy, differentiable (autograd sums the gradient along the axis)."""
    if x2d.ndim != 2:
        raise ValueError(f"extrude needs a 2D field, got {x2d.ndim}D")
    if axis not in (0, 1, 2):
        raise ValueError(f"axis must be 0, 1 or 2, got {axis}")
    if n < 1:
        raise ValueError(f"n must be a positive number of layers, got {n}")
    shape = list(x2d.shape)
    shape.insert(axis, n)
    return x2d.unsqueeze(axis).expand(shape).clone()


def extrude_adjoint(g3d: torch.Tensor, axis: int) -> torch.Tensor:
    """Transpose of `extrude`: a 3D sensitivity dJ/dx3d summed along `axis`, which is dJ/dx2d."""
    if g3d.ndim != 3 or axis not in (0, 1, 2):
        raise ValueError(f"need a 3D field and axis 0, 1 or 2, got {g3d.ndim}D and axis {axis}")
    return g3d.sum(dim=axis)
