"""A regular grid of cells in world coordinates (shared by recordings and overlay scenes)."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class GridMeta:
    """A regular grid of cells: `shape` cells of edge `h`, `origin` is the grid corner."""

    shape: tuple[int, int, int]
    h: float = 1.0
    origin: tuple[float, float, float] = (0.0, 0.0, 0.0)
    units: str = "mm"

    @property
    def extent(self) -> np.ndarray:
        """(2, 3) array: lower and upper corner of the grid."""
        lo = np.asarray(self.origin, dtype=float)
        return np.stack([lo, lo + np.asarray(self.shape, dtype=float) * self.h])

    def to_json(self) -> dict:
        return {
            "shape": list(self.shape),
            "h": self.h,
            "origin": list(self.origin),
            "units": self.units,
        }

    @classmethod
    def from_json(cls, d: dict) -> GridMeta:
        return cls(
            shape=tuple(int(n) for n in d["shape"]),
            h=float(d["h"]),
            origin=tuple(float(o) for o in d["origin"]),
            units=str(d.get("units", "")),
        )
