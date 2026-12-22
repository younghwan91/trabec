"""`nodes: three_node_clamp` supports: a minimal clamp of three nodes picked from the region's
cells, refused where it cannot mean anything, and said in the confirmation summary."""

import re
from pathlib import Path

import jsonschema
import pytest
import torch
import yaml

from trabec.problem.loads import three_node_clamp
from trabec.problem.scene import SceneError, build_scene, scene_json_schema
from trabec.problem.scene_confirm import conditions_summary
from trabec.problem.scene_schema import SUPPORT_NODES

ROOT = Path(__file__).resolve().parents[2]
SCENES = ROOT / "problems" / "scenes"
CLAMP_LINE = (
    "  tip_pad: fixed in x, y, z on 3 nodes picked from the region's 384 cells (three_node_clamp: "
    "an L of three corners on the top face of one cell of the region's top layer)"
)


def _cantilever() -> dict:  # h 2.5, 24 x 8 x 8 cells; root is the x = 0 layer, 81 nodes
    return yaml.safe_load((SCENES / "cantilever.yaml").read_text())


def _clamped() -> dict:  # tip_pad: a box region, 24 x 4 x 4 cells, all design or solid
    raw = _cantilever()
    raw["supports"] = [{"region": "tip_pad", "fix": ["x", "y", "z"], "nodes": "three_node_clamp"}]
    return raw


def test_support_nodes_vocabulary():
    assert SUPPORT_NODES == ("all", "three_node_clamp")


def test_three_node_clamp_fixes_an_l_on_one_top_face():
    b = build_scene(_clamped())
    want = three_node_clamp(b.regions["tip_pad"].cells)
    assert torch.equal(b.problem.basis.fixed, want)
    assert int(b.problem.basis.fixed.sum()) == 3 and b.support_nodes == (3,)
    # the top layer (k 5) cell nearest its centroid is (11, 3, 5): an L on its z = 15 face
    assert torch.nonzero(want).tolist() == [[11, 3, 6], [11, 4, 6], [12, 3, 6]]


def test_nodes_all_is_the_default():
    raw = _cantilever()
    plain = build_scene(raw)
    raw["supports"][0]["nodes"] = "all"
    assert torch.equal(build_scene(raw).problem.basis.fixed, plain.problem.basis.fixed)
    assert plain.support_nodes == (81,)


def test_support_nodes_count_each_support_in_file_order():
    raw = _cantilever()
    raw["supports"] = [
        {"region": "root", "fix": ["x", "y", "z"]},
        {"region": "tip_pad", "fix": ["x", "y", "z"], "nodes": "three_node_clamp"},
    ]
    b = build_scene(raw)
    assert b.support_nodes == (81, 3)
    want = b.regions["root"].nodes | three_node_clamp(b.regions["tip_pad"].cells)
    assert torch.equal(b.problem.basis.fixed, want)


@pytest.mark.parametrize("edit, field", [
    (lambda r: r["supports"][0].update(nodes="two"), "supports[0].nodes"),
    (lambda r: r["supports"][0].update(nodes=["three_node_clamp"]), "supports[0].nodes"),
])  # fmt: skip
def test_bad_subsets_name_the_field(edit, field):
    raw = _cantilever()
    edit(raw)
    with pytest.raises(SceneError, match=f"^{re.escape(field)}: "):
        build_scene(raw)


def test_a_nodes_only_region_takes_no_clamp():
    raw = _cantilever()
    raw["regions"]["seam"] = {"shared_nodes": ["root", "tip_pad"]}
    raw["supports"][0].update(region="seam", nodes="three_node_clamp")
    assert "seam" in build_scene({**raw, "supports": _cantilever()["supports"]}).regions
    with pytest.raises(SceneError, match=r"^supports\[0\]\.nodes: .*'seam' selects nodes only"):
        build_scene(raw)


def test_a_held_temperature_takes_no_subset():
    raw = yaml.safe_load((SCENES / "heated_bracket.yaml").read_text())
    raw["supports"][1]["nodes"] = "three_node_clamp"  # fix + temperature_K + nodes
    with pytest.raises(SceneError, match=r"^supports\[1\]\.nodes: "):
        build_scene(raw)


def test_a_thermoelastic_fix_only_support_may_clamp():
    raw = yaml.safe_load((SCENES / "heated_bracket.yaml").read_text())
    held = raw["supports"][1]
    raw["supports"][1] = {"region": held["region"], "temperature_K": held["temperature_K"]}
    raw["supports"].append({"region": "walls_hi", "fix": ["x", "y", "z"],
                            "nodes": "three_node_clamp"})  # fmt: skip
    b = build_scene(raw)
    assert b.support_nodes[2] == 3
    assert b.support_nodes[1] == int(b.regions[held["region"]].nodes.sum())


def test_a_conduction_support_takes_no_subset():
    raw = yaml.safe_load((SCENES / "chip_cooler.yaml").read_text())
    raw["supports"][0]["nodes"] = "three_node_clamp"
    with pytest.raises(SceneError, match=r"^supports\[0\]\.nodes: "):
        build_scene(raw)


@pytest.mark.parametrize("region", ["root", "tip"])  # -x face; +x face within tip_pad
def test_a_face_region_takes_no_clamp(region):
    # the clamp works from the cells, so on a face it would fix a node off the face: on root it
    # picks [0, 3, 8], [0, 4, 8] and [1, 3, 8], the last inside the body
    raw = _cantilever()
    raw["supports"] = [{"region": region, "fix": ["x", "y", "z"], "nodes": "three_node_clamp"}]
    with pytest.raises(SceneError, match=r"^supports\[0\]\.nodes: .* face .*use a box region"):
        build_scene(raw)


def test_a_face_derived_region_takes_no_clamp():
    # the intersection of the -x face with a box keeps only face nodes but carries no face
    # marker; the clamp would still fix [1, 3, 8], off those nodes
    raw = _cantilever()
    raw["regions"]["root_box"] = {"box": {"min_mm": [0.0, 0.0, 0.0], "max_mm": [10.0, 20.0, 20.0]}}
    raw["regions"]["root_cut"] = {"intersection": ["root", "root_box"]}
    raw["supports"] = [{"region": "root_cut", "fix": ["x", "y", "z"], "nodes": "three_node_clamp"}]
    r = build_scene({**raw, "supports": _cantilever()["supports"]}).regions["root_cut"]
    assert r.face is None and not r.nodes[1:].any()
    assert three_node_clamp(r.cells)[1, 3, 8]
    with pytest.raises(
        SceneError, match=r"^supports\[0\]\.nodes: .* 1 of its 3 nodes are not among"
    ):
        build_scene(raw)


def test_every_clamp_node_must_be_on_material():
    # keep_out x 27.5-45 voids tip_pad's centroid cell (11, 3, 5) and its +x neighbours, while
    # the cells at x < 27.5 stay design: the clamp's x-index 11 nodes are on material, its
    # (12, 3, 6) is not, so it would leave a pivot
    raw = _clamped()
    raw["regions"]["gap"] = {"box": {"min_mm": [27.5, 0.0, 0.0], "max_mm": [45.0, 20.0, 20.0]}}
    raw["roles"]["keep_out"] = ["gap"]
    b = build_scene(_clamped())
    node = three_node_clamp(b.regions["tip_pad"].cells)
    assert node[12, 3, 6] and node[11, 3, 6]
    with pytest.raises(SceneError, match=r"^supports\[0\]\.nodes: .* 1 of its 3 nodes touch no"):
        build_scene(raw)
    raw["supports"][0]["nodes"] = "all"  # the whole region still has nodes on material
    assert build_scene(raw).support_nodes == (int(b.regions["tip_pad"].nodes.sum()),)


def test_summary_says_which_nodes(tmp_path):
    raw = _clamped()
    text = conditions_summary(build_scene(raw), raw, tmp_path / "s.yaml")
    assert CLAMP_LINE in text
    assert "of 81" not in text and "3 nodes picked" in text
    plain = _cantilever()
    plain["supports"][0]["nodes"] = "all"
    text = conditions_summary(build_scene(plain), plain, tmp_path / "s.yaml")
    assert "  root: fixed in x, y, z -- 81 nodes" in text


def test_json_schema_knows_the_subset():
    v = jsonschema.Draft202012Validator(scene_json_schema())
    v.validate(_clamped())
    raw = _clamped()
    raw["supports"][0]["nodes"] = "two"
    assert not v.is_valid(raw)
    hb = yaml.safe_load((SCENES / "heated_bracket.yaml").read_text())
    hb["supports"][0]["nodes"] = "three_node_clamp"  # with temperature_K: not in the schema
    assert not v.is_valid(hb)
