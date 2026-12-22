import math
import re
from pathlib import Path

import jsonschema
import pytest
import torch
import yaml

from trabec.problem.domain import cell_centres
from trabec.problem.scene import SceneError, build_scene, scene_json_schema
from trabec.problem.scene_schema import SELECTORS, SHAPES

ROOT = Path(__file__).resolve().parents[2]
CANTILEVER = ROOT / "problems" / "scenes" / "cantilever.yaml"


def _cantilever() -> dict:  # h 2.5, 24 x 8 x 8 cells over 60 x 20 x 20 mm
    return yaml.safe_load(CANTILEVER.read_text())


def _expected(P, a, b, r, length, k):
    """The slot's cells, written out: (b, c) are the two axes other than k, in axis order."""
    pb, pc = [P[i] for i in range(3) if i != k]
    ab, ac = [a[i] for i in range(3) if i != k]
    bb, bc = [b[i] for i in range(3) if i != k]
    L = math.hypot(bb - ab, bc - ac)
    ub, uc = (bb - ab) / L, (bc - ac) / L
    eps = 1e-9 * 2.5
    t = ((pb - ab) * ub + (pc - ac) * uc).clamp(0.0, L)
    return (torch.hypot(pb - ab - t * ub, pc - ac - t * uc) <= r + eps) & (
        (P[k] - a[k]).abs() <= length / 2 + eps
    )


def test_slot_is_a_shape_and_a_selector():
    assert SHAPES == ("box", "cylinder", "sphere", "slot") and "slot" in SELECTORS


def test_slot_holds_the_cells_near_its_segment_in_plan():
    raw = _cantilever()
    raw["regions"]["bar"] = {"slot": {"axis": "z", "a_mm": [10, 5, 10], "b_mm": [50, 15, 10],
                                      "r_mm": 3.0, "length_mm": 10.0}}  # fmt: skip
    b = build_scene(raw)
    X, Y, Z = cell_centres(b.problem.domain.design.shape, 2.5, (0.0, 0.0, 0.0))
    L = math.hypot(40, 10)
    ux, uy = 40 / L, 10 / L
    eps = 1e-9 * 2.5
    t = ((X - 10) * ux + (Y - 5) * uy).clamp(0.0, L)
    want = (torch.hypot(X - 10 - t * ux, Y - 5 - t * uy) <= 3 + eps) & ((Z - 10).abs() <= 5 + eps)
    assert want.sum() > 20 and torch.equal(b.regions["bar"].cells, want)


def test_slot_along_x_measures_in_y_and_z():
    raw = _cantilever()
    a, bb = [30, 4, 4], [30, 16, 16]
    raw["regions"]["bar"] = {"slot": {"axis": "x", "a_mm": a, "b_mm": bb, "r_mm": 2.5,
                                      "length_mm": 10.0}}  # fmt: skip
    b = build_scene(raw)
    P = cell_centres(b.problem.domain.design.shape, 2.5, (0.0, 0.0, 0.0))
    want = _expected(P, a, bb, 2.5, 10.0, 0)
    assert want.sum() > 20 and torch.equal(b.regions["bar"].cells, want)
    # the segment's ends are clamped: no cell beyond a or b along the segment
    assert not b.regions["bar"].cells[:, :, :1].any()


def test_slot_without_length_is_unbounded_along_its_axis():
    raw = _cantilever()
    raw["regions"]["bar"] = {"slot": {"axis": "z", "a_mm": [10, 5, 10], "b_mm": [50, 15, 10],
                                      "r_mm": 3.0}}  # fmt: skip
    cells = build_scene(raw).regions["bar"].cells
    assert torch.equal(cells, cells[:, :, :1].expand_as(cells)) and cells.any()


def test_a_slot_item_sets_the_grid():
    raw = _cantilever()
    raw["geometry"]["source"] = {"kind": "primitives", "items": [
        {"name": "bar", "slot": {"axis": "z", "a_mm": [5, 5, 5], "b_mm": [45, 5, 5], "r_mm": 5,
                                 "length_mm": 10}}]}  # fmt: skip
    raw["regions"] = {"root": {"face": "-x"}, "tip": {"face": "+x"}}  # loads/roles reduced to these
    assert build_scene(raw).source_bounds_mm == ((0.0, 0.0, 0.0), (50.0, 10.0, 10.0))


def test_a_slot_envelope_sets_the_grid():
    raw = _cantilever()
    raw["geometry"]["envelope"] = {"slot": {"axis": "y", "a_mm": [10, 10, 30], "b_mm": [40, 10, 30],
                                            "r_mm": 5, "length_mm": 20}}  # fmt: skip
    assert build_scene(raw).source_bounds_mm == ((0.0, 0.0, 0.0), (60.0, 20.0, 35.0))


@pytest.mark.parametrize("slot, field", [
    # off the plane across the axis, then a = b
    ({"axis": "z", "a_mm": [10, 5, 10], "b_mm": [50, 15, 12], "r_mm": 3}, "regions.bar.slot.b_mm"),
    ({"axis": "z", "a_mm": [10, 5, 10], "b_mm": [10, 5, 10], "r_mm": 3}, "regions.bar.slot.b_mm"),
    ({"axis": "w", "a_mm": [10, 5, 10], "b_mm": [50, 5, 10], "r_mm": 3}, "regions.bar.slot.axis"),
    ({"axis": "z", "a_mm": [10, 5, 10], "b_mm": [50, 5, 10], "r_mm": 0}, "regions.bar.slot.r_mm"),
    ({"axis": "z", "a_mm": [10, 5], "b_mm": [50, 5, 10], "r_mm": 3}, "regions.bar.slot.a_mm"),
    ({"axis": "z", "a_mm": [10, 5, 10], "b_mm": [50, 5, 10], "r_mm": 3, "length_mm": -1},
     "regions.bar.slot.length_mm"),
    ({"axis": "z", "a_mm": [10, 5, 10], "b_mm": [50, 5, 10]}, "regions.bar.slot.r_mm"),
    ({"axis": "z", "a_mm": [10, 5, 10], "b_mm": [50, 5, 10], "r_mm": 3, "centre_mm": [0, 0, 0]},
     "regions.bar.slot.centre_mm"),
])  # fmt: skip
def test_bad_slots_name_the_field(slot, field):
    raw = _cantilever()
    raw["regions"]["bar"] = {"slot": slot}
    with pytest.raises(SceneError, match=f"^{re.escape(field)}: "):
        build_scene(raw)


def test_bad_slot_messages():
    raw = _cantilever()
    raw["regions"]["bar"] = {"slot": {"axis": "z", "a_mm": [10, 5, 10], "b_mm": [50, 15, 12],
                                      "r_mm": 3}}  # fmt: skip
    with pytest.raises(SceneError, match="must share a_mm's z coordinate"):
        build_scene(raw)
    raw["regions"]["bar"]["slot"]["b_mm"] = [10, 5, 10]
    with pytest.raises(SceneError, match="equals a_mm: use a cylinder"):
        build_scene(raw)


def test_slot_without_length_cannot_set_the_grid():
    raw = _cantilever()
    slot = {"axis": "z", "a_mm": [5, 5, 5], "b_mm": [45, 5, 5], "r_mm": 5}
    raw["geometry"]["source"] = {"kind": "primitives", "items": [{"name": "bar", "slot": slot}]}
    raw["regions"] = {"root": {"face": "-x"}, "tip": {"face": "+x"}}
    field = "geometry.source.items[0].slot.length_mm"
    with pytest.raises(SceneError, match=f"^{re.escape(field)}: required where the slot sets"):
        build_scene(raw)


def test_json_schema_knows_the_slot():
    schema = scene_json_schema()
    v = jsonschema.Draft202012Validator(schema)
    assert "slot" in schema["$defs"]
    raw = _cantilever()
    raw["regions"]["bar"] = {"slot": {"axis": "z", "a_mm": [10, 5, 10], "b_mm": [50, 15, 10],
                                      "r_mm": 3.0, "length_mm": 10.0}}  # fmt: skip
    raw["geometry"]["envelope"] = {"slot": {"axis": "y", "a_mm": [10, 10, 30],
                                            "b_mm": [40, 10, 30], "r_mm": 5}}  # fmt: skip
    v.validate(raw)
    item = {"kind": "primitives", "items": [
        {"name": "bar", "slot": {"axis": "z", "a_mm": [5, 5, 5], "b_mm": [45, 5, 5], "r_mm": 5,
                                 "length_mm": 10}}]}  # fmt: skip
    v.validate({**raw, "geometry": {"source": item, "h_mm": 2.5}})
    raw["regions"]["bar"]["slot"]["r_mm"] = 0
    assert not v.is_valid(raw)
    raw["regions"]["bar"]["slot"] = {"axis": "z", "a_mm": [10, 5, 10], "r_mm": 3}  # no b_mm
    assert not v.is_valid(raw)


def test_a_reversed_slot_sets_the_same_grid():  # b below a on a plan axis: min / max, not a / b
    raw = _cantilever()
    raw["geometry"]["source"] = {"kind": "primitives", "items": [
        {"name": "bar", "slot": {"axis": "z", "a_mm": [45, 5, 5], "b_mm": [5, 5, 5], "r_mm": 5,
                                 "length_mm": 10}}]}  # fmt: skip
    raw["regions"] = {"root": {"face": "-x"}, "tip": {"face": "+x"}}
    assert build_scene(raw).source_bounds_mm == ((0.0, 0.0, 0.0), (50.0, 10.0, 10.0))


def test_a_cell_centre_exactly_r_from_the_segment_is_in():
    # cell centres sit at 1.25 + 2.5 n; the segment y = 1.25 from x 1.25 to 11.25, r 2.5: the
    # centres on y = 3.75 above it are exactly r away (and the sums are exact in float64)
    raw = _cantilever()
    slot = {"axis": "z", "a_mm": [1.25, 1.25, 10], "b_mm": [11.25, 1.25, 10], "r_mm": 2.5}
    raw["regions"]["bar"] = {"slot": slot}
    cells = build_scene(raw).regions["bar"].cells
    assert cells[0:5, 1].all()  # x 1.25 .. 11.25 on y = 3.75: distance exactly 2.5
    assert not cells[:, 2].any() and not cells[5:, 1].any()  # y 6.25, and past b's end cap
