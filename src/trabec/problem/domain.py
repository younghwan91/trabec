"""Design domain on a 3D voxel grid (mm, axis order x, y, z) and its coordinates."""

from __future__ import annotations

from dataclasses import dataclass

import torch


@dataclass(frozen=True)
class Domain:
    design: torch.Tensor  # (nx, ny, nz) bool, optimised
    solid: torch.Tensor  # always material
    void: torch.Tensor  # never material (includes everything outside the envelope)
    h_mm: float
    origin_mm: tuple[float, float, float]  # coordinate of the grid corner

    def __post_init__(self) -> None:
        masks = {"design": self.design, "solid": self.solid, "void": self.void}
        for name, m in masks.items():
            if m.dtype != torch.bool or m.ndim != 3:
                raise ValueError(f"Domain.{name} must be a 3D bool tensor, got {m.dtype} {m.ndim}D")
            if m.shape != self.design.shape:
                raise ValueError(
                    f"Domain.{name} has shape {tuple(m.shape)}, design {tuple(self.design.shape)}"
                )
        count = self.design.to(torch.uint8) + self.solid.to(torch.uint8) + self.void.to(torch.uint8)
        if not bool((count == 1).all()):
            raise ValueError("Domain masks must partition the grid: each cell exactly one of "
                             "design, solid, void")  # fmt: skip

    @property
    def active(self) -> torch.Tensor:
        return self.design | self.solid


def cell_centres(
    shape: tuple[int, int, int],
    h_mm: float,
    origin_mm: tuple[float, float, float],
    dtype: torch.dtype = torch.float64,
    device: torch.device | str | None = None,
) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
    """Cell-centre coordinates X, Y, Z (mm), each of `shape` (meshgrid, indexing "ij")."""
    axes = [
        (torch.arange(n, dtype=dtype, device=device) + 0.5) * h_mm + origin_mm[a]
        for a, n in enumerate(shape)
    ]
    return tuple(torch.meshgrid(*axes, indexing="ij"))  # type: ignore[return-value]


def node_coords(
    shape: tuple[int, int, int],
    h_mm: float,
    origin_mm: tuple[float, float, float],
    dtype: torch.dtype = torch.float64,
) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
    """Node coordinates X, Y, Z (mm) of a grid of `shape` cells, each (nx+1, ny+1, nz+1)."""
    axes = [torch.arange(n + 1, dtype=dtype) * h_mm + origin_mm[a] for a, n in enumerate(shape)]
    return tuple(torch.meshgrid(*axes, indexing="ij"))  # type: ignore[return-value]
