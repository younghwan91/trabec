"""The example cards, in display order: each a scene in problems/scenes/ by its file stem, with
the cell size the studio starts it at and its measured time."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Card:
    h_mm: float
    seconds: int | None  # measured on a 4-core cloud CPU; None: not timed yet
    long_run: bool = False


CARDS: dict[str, Card] = {
    "cantilever": Card(2.5, 44),
    "wall_bracket": Card(4.0, 39),
    "heat_sink": Card(2.0, 41),
    "chip_cooler": Card(2.0, 40),
    "heated_bracket": Card(3.0, 45),
    "bridge_deck": Card(5.0, 53),
    "shelf_bracket": Card(2.0, None),
    "drone_frame": Card(3.0, None, long_run=True),
}
