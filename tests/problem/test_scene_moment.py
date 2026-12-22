"""A scene's `moment_Nmm` load: a couple of exactly the given moment about an axis through a point,
per part, with no net force (`trabec.problem.loads.couple_about_axis`)."""

import copy
from pathlib import Path

import jsonschema
import pytest
import torch
import yaml

from trabec.problem.domain import node_coords
from trabec.problem.loads import couple_about_axis
from trabec.problem.scene import SceneError, build_scene, load_scene, read_yaml, scene_json_schema
from trabec.problem.scene_confirm import conditions_summary

ROOT = Path(__file__).resolve().parents[2]
SCENES = ROOT / "problems" / "scenes"
CANTILEVER = SCENES / "cantilever.yaml"
COOLER = SCENES / "chip_cooler.yaml"


def _cantilever() -> dict:
    return copy.deepcopy(read_yaml(CANTILEVER))


def _twist(raw: dict, parts, M: float = 2.0, axis: str = "z") -> dict:
    """The scene plus a solid `top` (+z face) region and a couple load `twist` on `parts`
    [(region, about_mm)], used by a first case `turn`."""
    raw["regions"]["top"] = {"face": "+z"}
    raw["roles"]["keep_solid"].append("top")
    raw["loads"]["twist"] = {
        "moment_Nmm": M,
        "axis": axis,
        "parts": [{"region": r, "about_mm": list(a)} for r, a in parts],
    }
    raw["cases"] = {"turn": {"mean": {"twist": 1.0}, "weight": 1.0}, **raw["cases"]}
    return raw


def _coords(p):
    return node_coords(p.domain.design.shape, 2.5, (0.0, 0.0, 0.0))


def test_a_couple_has_no_net_force_and_one_n_mm_per_part():
    p = load_scene(_twist(_cantilever(), [("top", [30.0, 10.0, 20.0])]))
    r = p.basis.names.index("twist")
    F = p.basis.F[r]
    X, Y, Z = _coords(p)
    assert torch.allclose(F.sum(dim=(1, 2, 3)), torch.zeros(3, dtype=torch.float64), atol=1e-12)
    assert abs(float(((X - 30) * F[1] - (Y - 10) * F[0]).sum()) - 1.0) < 1e-12 and not F[2].any()
    assert not F[:, 12, 4, 8].any()  # the node on the axis takes nothing
    assert p.cases[0].mean[r] == 2.0  # coefficient x moment_Nmm
    assert "twist" in p.basis.names and not any(n.startswith("twist_") for n in p.basis.names)


def test_each_part_carries_the_moment_about_its_own_axis():
    raw = _cantilever()
    raw["regions"] |= {
        "left": {"box": {"min_mm": [0, 0, 0], "max_mm": [30, 20, 20]}},
        "right": {"box": {"min_mm": [30, 0, 0], "max_mm": [60, 20, 20]}},
        "top_left": {"face": "+z", "within": "left"},
        "top_right": {"face": "+z", "within": "right"},
    }
    b = build_scene(
        _twist(raw, [("top_left", [15.0, 10.0, 0.0]), ("top_right", [45.0, 10.0, 0.0])])
    )
    p = b.problem
    F = p.basis.F[p.basis.names.index("twist")]
    X, Y, Z = _coords(p)
    parts = []
    for name, (cx, cy) in (("top_left", (15.0, 10.0)), ("top_right", (45.0, 10.0))):
        part = couple_about_axis(b.regions[name].nodes, (X, Y, Z), (cx, cy, 0.0), 2)
        assert not (part.ne(0).any(dim=0) & ~b.regions[name].nodes).any()
        assert abs(float(((X - cx) * part[1] - (Y - cy) * part[0]).sum()) - 1.0) < 1e-12
        assert part.sum(dim=(1, 2, 3)).abs().max() < 1e-12
        parts.append(part)
    assert torch.equal(F, parts[0] + parts[1])
    # no net force, so 2 N mm about any z axis
    assert abs(float((X * F[1] - Y * F[0]).sum()) - 2.0) < 1e-12
    assert b.load_nodes["twist"] == 225  # 117 + 117 nodes, the x = 30 column of 9 shared


def test_a_couple_about_x_acts_in_y_and_z():
    raw = _cantilever()
    raw["regions"]["end"] = {"face": "+x"}
    raw["roles"]["keep_solid"].append("end")
    p = load_scene(_twist(raw, [("end", [0.0, 10.0, 10.0])], M=3.0, axis="x"))
    F = p.basis.F[p.basis.names.index("twist")]
    X, Y, Z = _coords(p)
    assert not F[0].any() and F[1].any() and F[2].any()
    assert abs(float(((Y - 10) * F[2] - (Z - 10) * F[1]).sum()) - 1.0) < 1e-12
    assert F.sum(dim=(1, 2, 3)).abs().max() < 1e-12
    assert not F[:, 24, 4, 4].any()  # (60, 10, 10): on the axis
    assert p.cases[0].mean[p.basis.names.index("twist")] == 3.0


def test_the_couple_is_the_documented_sum_bit_for_bit():
    raw = _cantilever()
    raw["regions"] |= {
        "left": {"box": {"min_mm": [0, 0, 0], "max_mm": [30, 20, 20]}},
        "top_left": {"face": "+z", "within": "left"},
    }
    parts = [("top", (31.0, 9.0, 0.0)), ("top_left", (7.5, 12.5, 0.0))]
    b = build_scene(_twist(raw, parts))
    coords = _coords(b.problem)
    total = torch.zeros(3, *coords[0].shape, dtype=torch.float64)
    for name, about in parts:
        nodes = b.regions[name].nodes
        b_, c_ = 0, 1  # axis z
        db, dc = coords[b_] - about[b_], coords[c_] - about[c_]
        r = torch.hypot(db, dc)
        tang = nodes & (r > 0)
        fb, fc = (-dc / r)[tang], (db / r)[tang]
        fb, fc = fb - fb.mean(), fc - fc.mean()
        m = (db[tang] * fc - dc[tang] * fb).sum()
        want = torch.zeros_like(total)
        want[b_][tang] = fb / m
        want[c_][tang] = fc / m
        assert torch.equal(couple_about_axis(nodes, coords, about, 2), want)
        total = total + want
    assert torch.equal(b.problem.basis.F[b.problem.basis.names.index("twist")], total)


def _base_twist():
    return _twist(_cantilever(), [("top", [30.0, 10.0, 20.0])])


@pytest.mark.parametrize(
    "edit, field",
    [
        (lambda s: s.update(moment_Nmm=0.0), "loads.twist.moment_Nmm"),
        (lambda s: s.update(moment_Nmm=float("inf")), "loads.twist.moment_Nmm"),
        (lambda s: s.update(axis="w"), "loads.twist.axis"),
        (lambda s: s.update(parts=[]), "loads.twist.parts"),
        (lambda s: s.update(parts={"region": "top"}), "loads.twist.parts"),
        (lambda s: s["parts"][0].update(region="nowhere"), "loads.twist.parts[0].region"),
        (lambda s: s["parts"][0].update(about_mm=[1, 2]), "loads.twist.parts[0].about_mm"),
        (lambda s: s["parts"][0].update(extra=1), "loads.twist.parts[0].extra"),
        (lambda s: s.update(region="top"), "loads.twist.region"),
        (lambda s: s.update(force_N=[0, 0, 1]), "loads.twist"),  # two kinds
    ],
)
def test_bad_couples_name_the_field(edit, field):
    raw = _base_twist()
    edit(raw["loads"]["twist"])
    with pytest.raises(SceneError) as e:
        load_scene(raw)
    assert e.value.field == field and str(e.value).startswith(f"{field}: ")


def test_a_couple_off_solid_is_refused():
    raw = _cantilever()
    raw["regions"]["mid"] = {"box": {"min_mm": [20, 0, 0], "max_mm": [40, 20, 20]}}  # design
    raw["loads"]["twist"] = {"moment_Nmm": 1.0, "axis": "z",
                             "parts": [{"region": "mid", "about_mm": [30, 10, 0]}]}  # fmt: skip
    with pytest.raises(SceneError) as e:
        load_scene(raw)
    assert e.value.field == "loads.twist" and "'mid'" in str(e.value)


def test_no_moment_is_refused():  # a part whose nodes all lie on its axis line
    raw = _base_twist()
    raw["regions"] |= {
        "a": {"box": {"min_mm": [0, 0, 0], "max_mm": [30, 10, 20]}},
        "b": {"box": {"min_mm": [30, 10, 0], "max_mm": [60, 20, 20]}},
        "line": {"shared_nodes": ["a", "b"]},  # the nodes at x = 30, y = 10
    }
    raw["roles"]["keep_solid"].extend(["a", "b"])
    raw["loads"]["twist"]["parts"] = [{"region": "line", "about_mm": [30.0, 10.0, 0.0]}]
    with pytest.raises(SceneError) as e:
        load_scene(raw)
    assert e.value.field == "loads.twist.parts[0].region"
    assert "carries no moment about its axis" in str(e.value)


def test_a_moment_is_not_a_conduction_load():
    raw = read_yaml(COOLER)
    region = next(iter(raw["regions"]))
    raw["loads"]["spin"] = {"moment_Nmm": 1.0, "axis": "z",
                            "parts": [{"region": region, "about_mm": [0, 0, 0]}]}  # fmt: skip
    with pytest.raises(SceneError) as e:
        load_scene(raw, COOLER.parent)
    assert e.value.field == "loads.spin.moment_Nmm" and "not a conduction load" in str(e.value)


def test_a_moment_is_a_thermoelastic_load():
    hb = SCENES / "heated_bracket.yaml"
    raw = read_yaml(hb)
    plain = load_scene(copy.deepcopy(raw), hb.parent)
    region = next(n for n, s in raw["loads"].items() if "force_N" in s)
    raw["loads"]["spin"] = {"moment_Nmm": 1.0, "axis": "z",
                            "parts": [{"region": raw["loads"][region]["region"],
                                       "about_mm": [0, 0, 0]}]}  # fmt: skip
    p = load_scene(raw, hb.parent)
    r = p.basis.names.index("spin")
    assert p.basis.names[:r] == plain.basis.names and r == len(plain.basis.names)
    assert p.basis.F[r].any() and not p.basis.thermal.Q[r].any() and p.basis.thermal.offset[r] == 0


def test_direction_cases_still_need_force():
    raw = _base_twist()
    raw["cases"]["spin"] = {"direction": {"load": "twist", "plane": "xy", "sigma_deg": 10.0},
                            "weight": 1.0}  # fmt: skip
    with pytest.raises(SceneError) as e:
        load_scene(raw)
    assert e.value.field == "cases.spin.direction"


def test_json_schema_takes_the_couple():
    jsonschema.validate(_base_twist(), scene_json_schema())
    bad = _base_twist()
    bad["loads"]["twist"]["axis"] = "w"
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(bad, scene_json_schema())


def test_summary_and_preview_say_the_couple(tmp_path):
    path = tmp_path / "twist.yaml"
    raw = _base_twist()
    path.write_text(yaml.safe_dump(raw, sort_keys=False))
    text = conditions_summary(build_scene(path), read_yaml(path), path)
    assert (
        "  twist: couple 2 N mm about +z (right-handed) on each of 1 part (2 N mm in total) -- "
        "225 nodes"
    ) in text
    assert "    top about (30, 10, 20) mm -- 225 nodes" in text  # the 25 x 9 nodes of the +z face


def test_summary_says_a_negative_couple_turns_the_other_way(tmp_path):
    raw = _twist(_cantilever(), [("top", [30.0, 10.0, 20.0]), ("top", [15.0, 10.0, 20.0])], M=-1.5)
    path = tmp_path / "twist.yaml"
    path.write_text(yaml.safe_dump(raw, sort_keys=False))
    text = conditions_summary(build_scene(path), read_yaml(path), path)
    assert (
        "  twist: couple 1.5 N mm about -z (right-handed) on each of 2 parts (3 N mm in total) -- "
        "225 nodes"
    ) in text
