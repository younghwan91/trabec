"""The studio counts a scene's cells as the engine does, without the engine."""

import copy
from pathlib import Path

import pytest
import yaml

from dashboard.studio.examples import CARDS
from dashboard.studio.grid import bounds_mm, cells
from trabec.problem.scene import build_scene

SCENES = Path(__file__).resolve().parents[3] / "problems" / "scenes"
CANTILEVER = yaml.safe_load((SCENES / "cantilever.yaml").read_text())
BOX = {"box": {"min_mm": [0, 0, 0], "max_mm": [60, 20, 20]}}


def _with(*items: dict, envelope: dict | None = None) -> dict:
    raw = copy.deepcopy(CANTILEVER)
    source = {"kind": "primitives", "items": [{"name": f"s{i}", **s} for i, s in enumerate(items)]}
    raw["geometry"] = {"source": source, "h_mm": 2.5}
    # boxes: a face of the grid need not touch the shape
    raw["regions"]["root"] = {"box": {"min_mm": [0, 0, 0], "max_mm": [5, 20, 20]}}
    raw["regions"]["tip"] = {"box": {"min_mm": [50, 5, 5], "max_mm": [60, 15, 15]}}
    if envelope:
        raw["geometry"]["envelope"] = envelope
    return raw


SHAPES = [
    _with(BOX, {"sphere": {"centre_mm": [60, 10, 10], "r_mm": 14.0}}),
    _with(BOX, {"cylinder": {"axis": "y", "centre_mm": [0, 10, 10], "r_mm": 11, "length_mm": 31}}),
    _with(BOX, {"slot": {"axis": "z", "a_mm": [0, 0, 10], "b_mm": [70, 20, 10], "r_mm": 6,
                         "length_mm": "2.6e1"}}),
    _with(BOX, envelope={"box": {"min_mm": [-5, 0, 0], "max_mm": [60, 20, 33]}}),
]  # fmt: skip


@pytest.mark.parametrize("raw", SHAPES)
def test_the_box_of_every_shape_is_the_engines(raw):
    problem = build_scene({"name": "x"} | raw, SCENES).problem
    lo, hi = bounds_mm(raw)
    assert lo == pytest.approx(list(problem.domain.origin_mm))
    assert cells(raw, 2.5) == problem.domain.design.numel()
    assert all(b > a for a, b in zip(lo, hi, strict=True))


@pytest.mark.parametrize("name", CARDS)
def test_the_cells_of_every_card_are_the_engines(name):
    raw = yaml.safe_load((SCENES / f"{name}.yaml").read_text())
    h = CARDS[name].h_mm
    assert cells(raw, h) == build_scene(raw, SCENES, h_mm=h).problem.domain.design.numel()


@pytest.mark.parametrize(
    "geometry",
    [None, {}, {"source": 3}, {"source": {"kind": "mesh"}}, {"source": {"kind": "primitives"}},
     {"source": {"kind": "box", "min_mm": [0, 0, 0], "max_mm": [1, "x", 1]}},
     {"source": {"kind": "box", "min_mm": [0, 0, 0], "max_mm": [1, float("nan"), 1]}},
     {"source": {"kind": "box", "min_mm": [0, 0, 0], "max_mm": [1, 10**400, 1]}},
     {"source": {"kind": "primitives", "items": [{"name": "a", "cone": {}}]}}],
)  # fmt: skip
def test_a_geometry_that_cannot_be_read_has_no_box(geometry):
    raw = {"geometry": geometry}
    assert bounds_mm(raw) is None and cells(raw, 1.0) is None
