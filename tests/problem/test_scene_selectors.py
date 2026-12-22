"""The set selectors of a scene's regions: `intersection` (common cells) and `shared_nodes`
(a nodes-only region: the nodes every operand offers, where two bodies meet)."""

import re
from pathlib import Path

import jsonschema
import pytest
import torch
import yaml

from trabec.problem.loads import nodes_of
from trabec.problem.scene import SceneError, build_scene, load_scene, scene_json_schema
from trabec.problem.scene_confirm import conditions_summary

ROOT = Path(__file__).resolve().parents[2]
CANTILEVER = ROOT / "problems" / "scenes" / "cantilever.yaml"  # h 2.5, 24 x 8 x 8 cells


def _base():  # the cantilever scene plus two halves that meet on the x = 30 plane
    raw = yaml.safe_load(CANTILEVER.read_text())
    raw["regions"] |= {
        "left": {"box": {"min_mm": [0, 0, 0], "max_mm": [30, 20, 20]}},
        "right": {"box": {"min_mm": [30, 0, 0], "max_mm": [60, 20, 20]}},
    }
    return raw


def test_intersection_keeps_the_common_cells_and_their_nodes():
    raw = _base()
    raw["regions"]["both"] = {"intersection": ["left", "tip_pad"]}
    r = build_scene(raw).regions
    want = r["left"].cells & r["tip_pad"].cells
    assert want.any() and torch.equal(r["both"].cells, want)
    assert torch.equal(r["both"].nodes, nodes_of(want)) and not r["both"].nodes_only


def test_intersection_with_a_face_keeps_the_face_nodes():
    raw = _base()
    raw["regions"]["edge"] = {"intersection": ["root", "tip_pad"]}
    r = build_scene(raw).regions
    assert torch.equal(r["edge"].nodes, r["root"].nodes & nodes_of(r["edge"].cells))
    assert r["edge"].nodes[1:].sum() == 0  # only the x = 0 node plane


def test_shared_nodes_are_the_nodes_both_regions_offer():
    raw = _base()
    raw["regions"]["seam"] = {"shared_nodes": ["left", "right"]}
    seam = build_scene(raw).regions["seam"]
    assert seam.nodes_only and not seam.cells.any()
    assert int(seam.nodes.sum()) == 9 * 9 and seam.nodes[12].all()  # the x = 30 plane only


def test_loads_and_supports_may_sit_on_shared_nodes():
    raw = _base()
    raw["regions"]["seam"] = {"shared_nodes": ["left", "right"]}
    raw["supports"].append({"region": "seam", "fix": ["x", "y", "z"]})
    p = load_scene(raw)
    assert p.basis.fixed[12].all()


@pytest.mark.parametrize(
    "edit, field",
    [
        (lambda r: r["roles"]["keep_solid"].append("seam"), "roles.keep_solid[2]"),
        (lambda r: r["regions"].update(bad={"face": "+x", "within": "seam"}), "regions.bad.within"),
        (lambda r: r["regions"].update(bad={"union": ["seam", "left"]}), "regions.bad.union[0]"),
        (
            lambda r: r["regions"].update(bad={"intersection": ["left", "seam"]}),
            "regions.bad.intersection[1]",
        ),
        (
            lambda r: r["regions"].update(bad={"intersection": ["left"]}),
            "regions.bad.intersection",
        ),
        (  # no common cell
            lambda r: r["regions"].update(bad={"intersection": ["root", "right"]}),
            "regions.bad",
        ),
        (  # no common node
            lambda r: r["regions"].update(bad={"shared_nodes": ["root", "right"]}),
            "regions.bad",
        ),
    ],
)
def test_bad_set_regions_name_the_field(edit, field):
    raw = _base()
    raw["regions"]["seam"] = {"shared_nodes": ["left", "right"]}
    edit(raw)
    with pytest.raises(SceneError, match=f"^{re.escape(field)}: "):
        build_scene(raw)


def test_json_schema_and_summary_know_the_set_regions(tmp_path):
    raw = _base()
    raw["regions"] |= {
        "both": {"intersection": ["left", "tip_pad"]},
        "seam": {"shared_nodes": ["left", "right"]},
    }
    jsonschema.Draft202012Validator(scene_json_schema()).validate(raw)
    text = conditions_summary(build_scene(raw), raw, tmp_path / "s.yaml")
    assert "  seam: {shared_nodes: [left, right]} -- 0 / 81 (nodes only)" in text
