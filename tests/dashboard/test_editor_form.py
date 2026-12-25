"""The editor's form model (`dashboard/editor/form.py`): a start scene to a form and a form back
to a scene revision, plain Python. The engine's own loader checks the scenes it writes here."""

import copy
import json
import math
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from dashboard.editor import form
from dashboard.editor.form import (
    FACE_REGIONS,
    FormError,
    angles_from_force,
    apply_form,
    check_run,
    dump_scene,
    force_from_angles,
    form_from_scene,
    grid_cells,
)

REPO = Path(__file__).resolve().parents[2]
SCENES = REPO / "problems" / "scenes"
AUTO = "하중이나 지지가 걸려 고체로 바꿨습니다"


def _raw(path: Path) -> dict:
    return yaml.safe_load(path.read_text())


CANT = _raw(SCENES / "cantilever.yaml")
HEAT = _raw(SCENES / "heated_bracket.yaml")
CHIP = _raw(SCENES / "chip_cooler.yaml")
SHELF = _raw(SCENES / "shelf_bracket.yaml")
CANT_BOUNDS = [[0, 0, 0], [60, 20, 20]]


def _as_editor(start: dict) -> dict:
    doc = copy.deepcopy(start)
    doc.pop("confirmation", None)
    doc["provenance"]["author"] = "editor"
    return doc


def _fields(changes: list[dict]) -> list[str]:
    return [c["field"] for c in changes]


def _json(f: dict) -> dict:
    """The form as the browser sends it back: through JSON."""
    return json.loads(json.dumps(f))


# round trips and directions


def test_start_round_trips_to_the_same_bytes():
    paths = sorted(SCENES.glob("*.yaml"))
    assert len(paths) >= 4
    for p in paths:
        start = _raw(p)
        doc, changes = apply_form(start, _json(form_from_scene(start)))
        assert changes == [], p.name
        assert dump_scene(doc, "h") == dump_scene(_as_editor(start), "h"), p.name


def test_the_form_has_the_documented_shape():
    assert form_from_scene(CANT) == {
        "physics": "elasticity",
        "loads": {
            "tip": {
                "region": "tip",
                "force": {"magnitude_N": 100.0, "azimuth_deg": 0.0, "elevation_deg": -90.0},
                "power_W": None,
                "plane": "yz",
            }
        },
        "delta_T_K": None,
        "supports": [{"region": "root", "fix": ["x", "y", "z"], "cooled": False}],
        "temperature_K": None,
        "roles": {"root": "keep_solid", "tip_pad": "design", "tip": "keep_solid"},
        "sigma_deg": 30.0,
        "constraint": {"volume_fraction": 0.3},
    }
    h = form_from_scene(HEAT)
    assert h["physics"] == "thermoelastic" and h["delta_T_K"] == 0.5
    assert h["temperature_K"] == 293.15 and "offset" not in h["loads"]
    assert h["loads"]["heat"] == {"region": "pad", "force": None, "power_W": 2.0, "plane": None}
    assert h["supports"][0] == {"region": "wall_lo_face", "fix": ["x", "y", "z"], "cooled": True}
    s = form_from_scene(SHELF)
    assert s["roles"]["wall_plate"] == "design" and s["roles"]["holes"] == "keep_out"
    assert s["constraint"] == {"mass_g": 60.0}


def test_axis_directions_are_exact():
    assert force_from_angles(100, 0, -90) == [0.0, 0.0, -100.0]
    assert force_from_angles(100, 90, 0) == [0.0, 100.0, 0.0]
    assert force_from_angles(100, 45, 0) == [70.710678119, 70.710678119, 0.0]
    assert force_from_angles(100, 180, 0) == [-100.0, 0.0, 0.0]
    assert force_from_angles(49, 37.5, 90) == [0.0, 0.0, 49.0]
    for v in (force_from_angles(100, a, e) for a in (0, 90, 180, -90) for e in (0, 90, -90)):
        assert all(c == 0.0 or abs(c) == 100.0 for c in v), v
        assert all(str(c) != "-0.0" for c in v), v


def test_angles_from_force():
    assert angles_from_force([0.0, 0.0, -100.0]) == (100.0, 0.0, -90.0)
    assert angles_from_force([0, 100, 0]) == (100.0, 90.0, 0.0)
    assert angles_from_force([-100.0, 0.0, 0.0]) == (100.0, 180.0, 0.0)
    assert angles_from_force([-100.0, -0.0, 0.0]) == (100.0, 180.0, 0.0)
    assert angles_from_force([70.710678119, 70.710678119, 0.0]) == (100.0, 45.0, 0.0)
    m, az, el = angles_from_force([1.0, 2.0, 3.0])
    assert (az, el) == (63.435, 53.301)
    with pytest.raises(ValueError):
        angles_from_force([0.0, 0.0, 0.0])


# each field and its YAML change


def _cant_force(f):
    f["loads"]["tip"]["force"]["elevation_deg"] = -45.0


def test_each_field_gives_its_yaml_change():
    f = form_from_scene(CANT)
    _cant_force(f)
    doc, changes = apply_form(CANT, f)
    assert doc["loads"]["tip"]["force_N"] == [70.710678119, 0.0, -70.710678119]
    assert _fields(changes) == ["loads.tip.force_N"]


def _edit(scene, fn):
    f = _json(form_from_scene(scene))
    fn(f)
    return apply_form(scene, f)


# (start, edit, the changed fields, a check on the new scene); every one builds in the engine
FIELD_EDITS = [
    (CANT, lambda f: f["loads"]["tip"]["force"].update(azimuth_deg=90.0, elevation_deg=-45.0),
     ["loads.tip.force_N"],
     lambda d: d["loads"]["tip"]["force_N"] == [0.0, 70.710678119, -70.710678119]),
    (CANT, lambda f: f["loads"]["tip"]["force"].update(magnitude_N=250.0),
     ["loads.tip.force_N"], lambda d: d["loads"]["tip"]["force_N"] == [0.0, 0.0, -250.0]),
    (CANT, lambda f: (_cant_force(f), f["loads"]["tip"].update(plane="xz")),
     ["loads.tip.force_N", "cases.swing.direction.plane"],
     lambda d: d["cases"]["swing"]["direction"]["plane"] == "xz"),
    (CANT, lambda f: f["loads"]["tip"].update(plane=None), ["cases.swing"],
     lambda d: list(d["cases"]) == ["down"]),
    (CANT, lambda f: f.update(sigma_deg=12.5), ["cases.swing.direction.sigma_deg"],
     lambda d: d["cases"]["swing"]["direction"]["sigma_deg"] == 12.5),
    (SHELF, lambda f: f["roles"].update(reach_top="design"), ["roles.reach_top"],
     lambda d: d["roles"]["keep_out"] == ["holes", "reach_bottom"]),
    (CANT, lambda f: f["supports"][0].update(region="face_-x"),
     ["regions.face_-x", "roles.face_-x", "supports[0].region"],
     lambda d: d["regions"]["face_-x"] == {"face": "-x"}
     and d["roles"]["keep_solid"] == ["root", "tip", "face_-x"]),
    (HEAT, lambda f: f["supports"][1].update(fix=[]), ["supports[1].fix"],
     lambda d: d["supports"][1] == {"region": "wall_hi_face", "temperature_K": 293.15}),
    (CANT, lambda f: f.update(constraint={"volume_fraction": 0.45}),
     ["constraint.volume_fraction"], lambda d: d["constraint"] == {"volume_fraction": 0.45}),
    (SHELF, lambda f: f.update(constraint={"mass_g": 80.0}), ["constraint.mass_g"],
     lambda d: d["constraint"] == {"mass_g": 80.0}),
    (HEAT, lambda f: f.update(physics="elasticity"),
     ["physics", "supports[0].temperature_K", "supports[1].temperature_K", "loads.heat",
      "loads.offset", "cases.service.mean", "cases.power.scenarios"],
     lambda d: d["physics"] == ["elasticity"] and list(d["loads"]) == ["weight"]),
    (HEAT, lambda f: f.update(delta_T_K=-1.5), ["loads.offset.delta_T_K"],
     lambda d: d["loads"]["offset"] == {"delta_T_K": -1.5}),
    (HEAT, lambda f: f.update(temperature_K=300.0),
     ["supports[0].temperature_K", "supports[1].temperature_K"],
     lambda d: {s["temperature_K"] for s in d["supports"]} == {300.0}),
    (HEAT, lambda f: f["loads"]["heat"].update(power_W=3.0), ["loads.heat.power_W"],
     lambda d: d["loads"]["heat"] == {"region": "pad", "power_W": 3.0, "spread": "face_area"}),
    (CHIP, lambda f: f["loads"]["chip"].update(power_W=12.0), ["loads.chip.power_W"],
     lambda d: d["loads"]["chip"]["power_W"] == 12.0),
]  # fmt: skip


@pytest.mark.parametrize("scene, edit, fields, check", FIELD_EDITS)
def test_each_field_edit(scene, edit, fields, check):
    doc, changes = _edit(scene, edit)
    assert _fields(changes) == fields
    assert check(doc)
    assert all(isinstance(c["what"], str) and c["what"] for c in changes)


def test_a_role_change_is_said():
    doc, changes = _edit(CANT, lambda f: f["roles"].update(tip_pad="keep_out"))
    assert doc["roles"] == {"keep_solid": ["root", "tip"], "keep_out": ["tip_pad"]}
    assert changes == [{"field": "roles.tip_pad", "what": "설계 → 비움"}]


def test_loaded_region_is_made_solid_and_said():
    f = form_from_scene(CANT)
    f["loads"]["tip"]["region"] = "face_+z"
    doc, changes = apply_form(CANT, f)
    assert "face_+z" in doc["roles"]["keep_solid"] and doc["regions"]["face_+z"] == {"face": "+z"}
    assert {"field": "roles.face_+z", "what": AUTO} in changes
    assert list(doc)[list(doc).index("regions") + 1] == "roles"


def test_a_region_given_design_under_a_load_is_made_solid():
    f = form_from_scene(CANT)
    f["roles"]["tip"] = "design"
    doc, changes = apply_form(CANT, f)
    assert doc["roles"] == CANT["roles"]
    assert changes == []  # put back to solid: the file is the start's, so nothing changed
    f = form_from_scene(CANT)
    f["loads"]["tip"]["region"] = "tip_pad"
    doc, changes = apply_form(CANT, f)
    assert doc["roles"]["keep_solid"] == ["root", "tip", "tip_pad"]
    assert _fields(changes) == ["roles.tip_pad", "loads.tip.region"]


def _listed_design() -> dict:
    """The cantilever with an explicit design list: the source only, so tip_pad (named in no
    list) is void to the engine, not design."""
    start = copy.deepcopy(CANT)
    start["roles"] = {"design": ["source"], "keep_solid": ["root", "tip"]}
    return start


def test_an_explicit_design_list_shows_the_unlisted_as_void():
    start = _listed_design()
    f = form_from_scene(start)
    assert f["roles"] == {
        "root": "keep_solid", "tip_pad": "void", "tip": "keep_solid", "source": "design"
    }  # fmt: skip
    doc, changes = apply_form(start, _json(f))
    assert changes == [] and dump_scene(doc, "h") == dump_scene(_as_editor(start), "h")


def test_setting_design_under_an_explicit_list_rewrites_it():
    from trabec.problem.scene import build_scene

    start = _listed_design()
    f = form_from_scene(start)
    f["roles"]["tip_pad"] = "design"
    doc, changes = apply_form(start, f)
    assert doc["roles"]["design"] == ["source", "tip_pad"]
    assert changes == [{"field": "roles.tip_pad", "what": "설계 밖 → 설계"}]
    build_scene(yaml.safe_load(dump_scene(doc, "h")), base_dir=SCENES)
    f = form_from_scene(start)
    f["roles"]["source"] = "void"
    f["roles"]["tip_pad"] = "design"
    doc, changes = apply_form(start, f)
    assert doc["roles"]["design"] == ["tip_pad"]
    assert _fields(changes) == ["roles.tip_pad", "roles.source"]
    f["roles"]["tip_pad"] = "void"
    doc, _ = apply_form(start, f)
    assert doc["roles"]["design"] == []  # kept: an empty list is no design cell, not the default
    # void needs a design list to be outside of
    f = form_from_scene(CANT)
    f["roles"]["tip_pad"] = "void"
    with pytest.raises(FormError) as e:
        apply_form(CANT, f)
    assert e.value.field == "roles.tip_pad"


def test_loaded_regions_the_start_left_unnamed_stay_unnamed():
    # chip_cooler's loads sit on regions inside the solid plate, not named as solid themselves
    doc, changes = _edit(CHIP, lambda f: None)
    assert changes == [] and doc["roles"] == CHIP["roles"]


def test_a_face_region_the_start_defines_otherwise_is_refused():
    start = copy.deepcopy(CANT)
    start["regions"]["face_+z"] = {"face": "+z", "within": "tip_pad"}
    f = form_from_scene(start)
    f["loads"]["tip"]["region"] = "face_+z"
    with pytest.raises(FormError) as e:
        apply_form(start, f)
    assert e.value.field == "loads.tip.region"
    f = form_from_scene(start)
    f["supports"][0]["region"] = "face_+z"
    with pytest.raises(FormError) as e:
        apply_form(start, f)
    assert e.value.field == "supports[0].region"
    # a start whose own load sits on its own face_+z keeps it
    start["loads"]["tip"]["region"] = "face_+z"
    doc, changes = apply_form(start, form_from_scene(start))
    assert changes == [] and doc["regions"]["face_+z"] == start["regions"]["face_+z"]
    assert FACE_REGIONS["face_+z"] == {"face": "+z"} and len(FACE_REGIONS) == 6


# refusals


def _new_load(f, name="side", **kw):
    load = {"region": "face_+y", "force": {"magnitude_N": 50.0, "azimuth_deg": 90.0,
            "elevation_deg": 0.0}, "power_W": None, "plane": None}  # fmt: skip
    load.update(kw)
    f["loads"][name] = load


@pytest.mark.parametrize(
    "edit, field",
    [
        (lambda f: f.update(extra=1), "extra"),
        (lambda f: f.pop("sigma_deg"), "sigma_deg"),
        (lambda f: f["loads"]["tip"]["force"].update(magnitude_N=1e7),
         "loads.tip.force.magnitude_N"),
        (lambda f: f["loads"]["tip"]["force"].update(magnitude_N=float("nan")),
         "loads.tip.force.magnitude_N"),
        (lambda f: f["loads"]["tip"]["force"].update(magnitude_N=10**400),
         "loads.tip.force.magnitude_N"),
        (lambda f: f["loads"]["tip"]["force"].update(magnitude_N=0), "loads.tip.force.magnitude_N"),
        (lambda f: f["loads"]["tip"]["force"].update(magnitude_N=True),
         "loads.tip.force.magnitude_N"),
        (lambda f: f["loads"]["tip"]["force"].update(magnitude_N="100"),
         "loads.tip.force.magnitude_N"),
        (lambda f: f["loads"]["tip"]["force"].update(elevation_deg=91),
         "loads.tip.force.elevation_deg"),
        (lambda f: f["loads"]["tip"]["force"].update(azimuth_deg=-10**400),
         "loads.tip.force.azimuth_deg"),
        (lambda f: f["loads"]["tip"]["force"].update(spin=1), "loads.tip.force.spin"),
        (lambda f: f["loads"]["tip"].update(colour="red"), "loads.tip.colour"),
        (lambda f: f["loads"]["tip"].update(region="nowhere"), "loads.tip.region"),
        (lambda f: f["loads"]["tip"].update(plane="xx"), "loads.tip.plane"),
        (lambda f: f["loads"]["tip"].update(power_W=5.0), "loads.tip"),
        (lambda f: f["loads"]["tip"].update(force=None), "loads.tip"),
        (lambda f: _new_load(f, power_W=5.0, force=None), "loads.side.power_W"),
        (lambda f: _new_load(f, name="a b: c"), "loads.a b: c"),
        (lambda f: _new_load(f, name="x" * 41), "loads." + "x" * 40 + "…"),
        (lambda f: f.update(loads={}), "loads"),
        (lambda f: f.update(sigma_deg=61), "sigma_deg"),
        (lambda f: f.update(sigma_deg=-1), "sigma_deg"),
        (lambda f: f.update(sigma_deg=None), "sigma_deg"),  # the swing still needs one
        (lambda f: f.update(constraint={"volume_fraction": 0.7}), "constraint.volume_fraction"),
        (lambda f: f.update(constraint={"volume_fraction": 0.04}), "constraint.volume_fraction"),
        (lambda f: f.update(constraint={"mass_g": 50.0}), "constraint"),  # the start uses vf
        (lambda f: f.update(constraint={"volume_fraction": 0.3, "mass_g": 1.0}), "constraint"),
        (lambda f: f.update(delta_T_K=5.0), "delta_T_K"),  # cantilever has no uniform load
        (lambda f: f.update(physics="thermoelastic"), "physics"),  # no alpha, k0 in the start
        (lambda f: f.update(physics="plasticity"), "physics"),
        (lambda f: f["roles"].update(tip="keep_out"), "roles.tip"),
        (lambda f: f["roles"].update(tip="gone"), "roles.tip"),
        (lambda f: f["roles"].pop("tip_pad"), "roles.tip_pad"),
        (lambda f: f["roles"].update(elsewhere="design"), "roles.elsewhere"),
        (lambda f: f["supports"][0].update(fix=["x", "x"]), "supports[0].fix"),
        (lambda f: f["supports"][0].update(fix=["w"]), "supports[0].fix"),
        (lambda f: f["supports"][0].update(fix=[]), "supports[0]"),
        (lambda f: f["supports"][0].update(cooled=True), "supports[0].cooled"),
        (lambda f: f["supports"][0].update(cooled=1), "supports[0].cooled"),
        (lambda f: f["supports"][0].update(region="nowhere"), "supports[0].region"),
        (lambda f: f.update(supports=[]), "supports"),
        (lambda f: f.update(physics=["elasticity"]), "physics"),
    ],
)  # fmt: skip
def test_bad_forms_name_the_field(edit, field):
    f = form_from_scene(CANT)
    edit(f)
    with pytest.raises(FormError) as e:
        apply_form(CANT, f)
    assert e.value.field == field
    assert isinstance(e.value.message, str) and e.value.message
    assert any("가" <= ch <= "힣" for ch in e.value.message), e.value.message


@pytest.mark.parametrize(
    "edit, field",
    [
        (lambda f: f.update(delta_T_K=0.0), "delta_T_K"),
        (lambda f: f.update(delta_T_K=201.0), "delta_T_K"),
        (lambda f: f.update(temperature_K=None), "temperature_K"),
        (lambda f: f.update(temperature_K=0.0), "temperature_K"),
        (lambda f: f["loads"]["heat"].update(power_W=0.0), "loads.heat.power_W"),
        (lambda f: f["loads"]["heat"].update(power_W=2e6), "loads.heat.power_W"),
        (lambda f: f["loads"]["heat"].update(plane="xy"), "loads.heat.plane"),
        (lambda f: f["loads"].update(offset=f["loads"]["weight"]), "loads.offset"),
        (lambda f: f["supports"][0].update(fix=[], cooled=False), "supports[0]"),
        (lambda f: f["loads"].pop("weight") and f["loads"].pop("heat") and f.update(delta_T_K=None),
         "loads"),
    ],
)  # fmt: skip
def test_bad_thermal_forms_name_the_field(edit, field):
    f = form_from_scene(HEAT)
    edit(f)
    with pytest.raises(FormError) as e:
        apply_form(HEAT, f)
    assert e.value.field == field


def _force(**kw):
    return lambda f: f["loads"]["tip"]["force"].update(**kw)


@pytest.mark.parametrize(
    "scene, edit, where, value",
    [
        (CANT, _force(magnitude_N=1e6), lambda d: d["loads"]["tip"]["force_N"][2], -1e6),
        (CANT, _force(magnitude_N=10**6), lambda d: d["loads"]["tip"]["force_N"][2], -1e6),
        (CANT, _force(azimuth_deg=360.0), lambda d: d["loads"]["tip"]["force_N"], [0, 0, -100]),
        (CANT, _force(azimuth_deg=-360.0), lambda d: d["loads"]["tip"]["force_N"], [0, 0, -100]),
        (CANT, _force(elevation_deg=90.0), lambda d: d["loads"]["tip"]["force_N"], [0, 0, 100]),
        (CANT, _force(elevation_deg=-90.0), lambda d: d["loads"]["tip"]["force_N"], [0, 0, -100]),
        (CANT, lambda f: f.update(sigma_deg=0.0),
         lambda d: d["cases"]["swing"]["direction"]["sigma_deg"], 0.0),
        (CANT, lambda f: f.update(sigma_deg=60),
         lambda d: d["cases"]["swing"]["direction"]["sigma_deg"], 60.0),
        (CANT, lambda f: f.update(constraint={"volume_fraction": 0.05}),
         lambda d: d["constraint"]["volume_fraction"], 0.05),
        (CANT, lambda f: f.update(constraint={"volume_fraction": 0.6}),
         lambda d: d["constraint"]["volume_fraction"], 0.6),
        (SHELF, lambda f: f.update(constraint={"mass_g": 1e6}),
         lambda d: d["constraint"]["mass_g"], 1e6),
        (HEAT, lambda f: f["loads"]["heat"].update(power_W=1e6),
         lambda d: d["loads"]["heat"]["power_W"], 1e6),
        (HEAT, lambda f: f.update(delta_T_K=200),
         lambda d: d["loads"]["offset"]["delta_T_K"], 200.0),
        (HEAT, lambda f: f.update(delta_T_K=-200.0),
         lambda d: d["loads"]["offset"]["delta_T_K"], -200.0),
        (HEAT, lambda f: f.update(temperature_K=1e4),
         lambda d: d["supports"][0]["temperature_K"], 1e4),
    ],
)  # fmt: skip
def test_every_inclusive_boundary_is_accepted(scene, edit, where, value):
    doc, _ = _edit(scene, edit)
    assert where(doc) == value
    assert isinstance(where(doc), float | list)


@pytest.mark.parametrize(
    "run",
    [
        {"h_mm": 1.0, "max_iter": 1, "max_usd": 0.25},
        {"h_mm": 10.0, "max_iter": 300, "max_usd": 1e-9},
        *({"h_mm": h, "max_iter": 150, "max_usd": 0.05} for h in form.H_CHOICES),
    ],
)
def test_every_run_boundary_is_accepted(run):
    assert check_run(run, CANT_BOUNDS, 200_000) == run
    assert check_run({**run, "h_mm": 1.0}, CANT_BOUNDS, 24_000)["h_mm"] == 1.0  # cells == max


def test_a_form_that_is_not_an_object_is_refused():
    for bad in (None, [], "form"):
        with pytest.raises(FormError):
            apply_form(CANT, bad)
    f = form_from_scene(CANT)
    f["loads"]["tip"] = None
    with pytest.raises(FormError) as e:
        apply_form(CANT, f)
    assert e.value.field == "loads.tip"


@pytest.mark.parametrize(
    "edit",
    [
        lambda f: f["loads"]["tip"].update(region="r" * 10_000),
        lambda f: f["supports"][0].update(region=["s"] * 5_000),
        lambda f: f.update({"k" * 10_000: 1}),
        lambda f: f["loads"]["tip"].update({"k" * 10_000: 1}),
        lambda f: _new_load(f, name="n" * 10_000),
        lambda f: f["roles"].update({"r" * 10_000: "design"}),
    ],
)
def test_a_refusal_repeats_little_of_the_clients_text(edit):
    f = form_from_scene(CANT)
    edit(f)
    with pytest.raises(FormError) as e:
        apply_form(CANT, f)
    assert len(e.value.field) <= 60 and len(e.value.message) <= 120, (
        e.value.field,
        e.value.message,
    )
    assert "…" in e.value.field + e.value.message


def test_form_error_is_a_value_error():
    e = FormError("sigma_deg", "0–60 사이여야 합니다")
    assert (
        isinstance(e, ValueError) and e.field == "sigma_deg" and e.message == "0–60 사이여야 합니다"
    )


# loads and cases


def test_new_load_brings_its_own_case():
    f = form_from_scene(CANT)
    _new_load(f)
    doc, changes = apply_form(CANT, f)
    assert doc["loads"]["side"] == {"region": "face_+y", "force_N": [0.0, 50.0, 0.0]}
    assert doc["cases"]["side"] == {"mean": {"side": 1.0}, "weight": 1.0}
    assert list(doc["cases"]) == ["down", "swing", "side"]
    assert _fields(changes) == ["regions.face_+y", "roles.face_+y", "loads.side", "cases.side"]
    # a taken case name takes a suffix, and a plane brings a swing case
    f = form_from_scene(CANT)
    _new_load(f, name="down", plane="xy")
    doc, _ = apply_form(CANT, f)
    assert doc["cases"]["down_2"] == {"mean": {"down": 1.0}, "weight": 1.0}
    assert doc["cases"]["down_swing"] == {
        "direction": {"load": "down", "plane": "xy", "sigma_deg": 30.0},
        "weight": 1.0,
    }


def test_a_plane_on_a_load_without_a_swing_brings_one():
    f = form_from_scene(SHELF)
    f["loads"]["shelf"]["plane"] = None
    start, changes = apply_form(SHELF, f)
    assert list(start["cases"]) == ["shelf"] and changes == [
        {"field": "cases.tilt", "what": "방향 불확실성을 껐습니다"}
    ]
    f = form_from_scene(start)  # a start with no swing: the form has no sigma yet
    assert f["sigma_deg"] is None
    f["loads"]["shelf"]["plane"] = "yz"
    with pytest.raises(FormError) as e:
        apply_form(start, f)
    assert e.value.field == "sigma_deg"
    f["sigma_deg"] = 15.0
    doc, changes = apply_form(start, f)
    assert doc["cases"]["shelf_swing"] == {
        "direction": {"load": "shelf", "plane": "yz", "sigma_deg": 15.0},
        "weight": 1.0,
    }
    assert _fields(changes) == ["cases.shelf_swing"]
    # a start that has a swing for the load: the form changes that one
    f = form_from_scene(SHELF)
    f["loads"]["shelf"]["plane"] = "yz"
    f["sigma_deg"] = 15.0
    doc, changes = apply_form(SHELF, f)
    assert list(doc["cases"]) == ["shelf", "tilt"]
    assert _fields(changes) == ["cases.tilt.direction.plane", "cases.tilt.direction.sigma_deg"]


def _two_swings() -> dict:
    """The cantilever with a second swing of the tip load, in another plane and at another sigma
    (the engine wants one sigma, but a start may hold two; the form shows the first)."""
    start = copy.deepcopy(CANT)
    start["cases"]["sway"] = {
        "direction": {"load": "tip", "plane": "xz", "sigma_deg": 10.0},
        "weight": 0.5,
    }
    return start


def test_cases_and_supports_keep_their_own_values_on_an_unedited_save():
    heat = copy.deepcopy(HEAT)
    heat["supports"][1]["temperature_K"] = 300.0  # the form shows the first, 293.15
    for start in (_two_swings(), heat):
        doc, changes = apply_form(start, _json(form_from_scene(start)))
        assert changes == [] and dump_scene(doc, "h") == dump_scene(_as_editor(start), "h")
    # another field changed: still each its own
    start = _two_swings()
    doc, changes = _edit(start, lambda f: f["loads"]["tip"]["force"].update(magnitude_N=80.0))
    assert _fields(changes) == ["loads.tip.force_N"]


def test_a_changed_single_value_goes_to_every_case_and_support():
    start = _two_swings()
    doc, changes = _edit(start, lambda f: f.update(sigma_deg=20.0))
    assert [doc["cases"][c]["direction"]["sigma_deg"] for c in ("swing", "sway")] == [20.0, 20.0]
    assert _fields(changes) == [
        "cases.swing.direction.sigma_deg", "cases.sway.direction.sigma_deg"
    ]  # fmt: skip
    doc, changes = _edit(start, lambda f: f["loads"]["tip"].update(plane="xz"))
    assert [doc["cases"][c]["direction"]["plane"] for c in ("swing", "sway")] == ["xz", "xz"]
    assert _fields(changes) == ["cases.swing.direction.plane"]  # sway was xz already
    heat = copy.deepcopy(HEAT)
    heat["supports"][1]["temperature_K"] = 300.0
    doc, changes = _edit(heat, lambda f: f.update(temperature_K=310.0))
    assert [s["temperature_K"] for s in doc["supports"]] == [310.0, 310.0]
    assert _fields(changes) == ["supports[0].temperature_K", "supports[1].temperature_K"]
    # a support newly cooled takes the form's value
    doc, _ = _edit(heat, lambda f: f["supports"].append(
        {"region": "pad", "fix": [], "cooled": True}))  # fmt: skip
    assert doc["supports"][2] == {"region": "pad", "temperature_K": 293.15}


def _aim(**force):
    return lambda f: f["loads"]["tip"]["force"].update(force)


@pytest.mark.parametrize(
    ("edit", "what"),
    [
        (_aim(magnitude_N=150.0), "100 N, −z → 150 N, −z"),
        (_aim(azimuth_deg=0.0, elevation_deg=0.0), "100 N, −z → 100 N, +x"),
        (_aim(magnitude_N=150.0, elevation_deg=-45.0),
         "100 N, −z → 150 N, x 106.1 y 0 z −106.1"),
        # never so rounded that the two read the same, or that a slanted force reads as an axis
        (_aim(magnitude_N=100.00001), "100 N, −z → 100.00001 N, −z"),
        (_aim(elevation_deg=-89.999), "100 N, −z → 100 N, x 0.002 y 0 z −100"),
    ],
)  # fmt: skip
def test_a_changed_force_is_told_as_size_and_direction(edit, what):
    _, changes = _edit(CANT, edit)
    assert {"field": "loads.tip.force_N", "what": what} in changes


def test_two_different_forces_never_read_the_same():
    slanted = [70.710678119, 0.0, -70.710678119]
    for i in (0, 2):
        for step in (1e-3, 1e-6, 1e-9):
            near = list(slanted)
            near[i] += step
            was, now = form._force_change(slanted, near).split(" → ")
            assert was != now, (i, step)
    assert "[" not in form._force_change([1.0, 2.0, 3.0], [1.0, 2.0, math.nextafter(3.0, 4.0)])
    assert form._force_change([math.inf, 0.0, 0.0], [1.0, 0.0, 0.0]) == "inf 0 0 → 1 0 0"


def test_the_other_values_of_a_change_are_words_with_their_units():
    def what(start, edit):
        return {c["field"]: c["what"] for c in _edit(start, edit)[1]}

    def edit(f):
        f["loads"]["tip"].update(region="face_+x")
        f.update(sigma_deg=20.0)
        f["supports"][0].update(fix=["x", "z"])

    got = what(CANT, edit)
    assert got["loads.tip.region"] == "tip → 격자 면 +x"
    assert got["supports[0].fix"] == "x y z → x z"
    assert got["cases.swing.direction.sigma_deg"] == "30° → 20°"
    got = what(
        HEAT, lambda f: (f["loads"]["heat"].update(power_W=2.5), f.update(temperature_K=300))
    )
    assert got["loads.heat.power_W"] == "2 W → 2.5 W"
    assert got["supports[0].temperature_K"] == "293.15 K → 300 K"


def test_a_removed_load_takes_its_cases_with_it():
    f = form_from_scene(CANT)
    del f["loads"]["tip"]
    _new_load(f)
    doc, changes = apply_form(CANT, f)
    assert list(doc["loads"]) == ["side"] and list(doc["cases"]) == ["side"]
    assert _fields(changes) == [
        "regions.face_+y", "roles.face_+y", "loads.tip", "loads.side",
        "cases.down", "cases.swing", "cases.side",
    ]  # fmt: skip
    f = form_from_scene(HEAT)
    del f["loads"]["heat"]
    doc, changes = apply_form(HEAT, f)
    assert doc["cases"]["service"]["mean"] == {"weight": 1.0, "offset": 1.0}
    assert [s["mean"] for s in doc["cases"]["power"]["scenarios"]] == [
        {"weight": 1.0, "offset": 1.0}
    ] * 3
    f["delta_T_K"] = None
    doc, changes = apply_form(HEAT, f)
    assert "offset" not in doc["loads"] and "loads.offset" in _fields(changes)


def test_the_read_only_parts_stay():
    f = form_from_scene(HEAT)
    f["loads"]["weight"]["force"]["magnitude_N"] = 400.0
    f["constraint"] = {"volume_fraction": 0.25}
    doc, _ = apply_form(HEAT, f)
    for key in ("schema", "name", "units", "geometry", "objective", "material"):
        assert doc[key] == HEAT[key], key
    assert doc["cases"] == HEAT["cases"]
    assert doc["provenance"] == {**HEAT["provenance"], "author": "editor"}


# physics


def test_thermoelastic_to_elasticity_drops_and_says():
    doc, changes = _edit(HEAT, lambda f: f.update(physics="elasticity"))
    assert doc["physics"] == ["elasticity"]
    assert doc["units"] == {"length": "mm", "force": "N", "stress": "MPa"}
    assert doc["supports"] == [
        {"region": "wall_lo_face", "fix": ["x", "y", "z"]},
        {"region": "wall_hi_face", "fix": ["x", "y", "z"]},
    ]
    assert doc["cases"]["service"]["mean"] == {"weight": 1.0}
    what = {c["field"]: c["what"] for c in changes}
    assert what["physics"].startswith("열-탄성 → 탄성")
    assert what["loads.heat"] == "탄성에서 쓰지 않는 하중이라 뺐습니다"
    assert what["supports[0].temperature_K"] == "탄성에서 쓰지 않아 뺐습니다"


def test_thermoelastic_to_conduction_drops_and_says():
    doc, changes = _edit(HEAT, lambda f: f.update(physics="conduction"))
    assert doc["physics"] == ["conduction"] and list(doc["loads"]) == ["heat"]
    assert doc["units"] == {"length": "mm", "power": "W", "temperature": "K",
                            "conductivity": "W/(mm K)"}  # fmt: skip
    assert doc["supports"] == [
        {"region": "wall_lo_face", "temperature_K": 293.15},
        {"region": "wall_hi_face", "temperature_K": 293.15},
    ]
    assert doc["cases"]["service"]["mean"] == {"heat": 1.0}
    assert {"loads.weight", "loads.offset", "supports[0].fix"} <= set(_fields(changes))


def test_a_physics_without_its_material_is_refused():
    with pytest.raises(FormError) as e:
        _edit(CANT, lambda f: f.update(physics="conduction"))
    assert e.value.field == "physics"
    assert e.value.message == "출발점의 재료에 k0 값이 없어 열전도로 바꿀 수 없습니다"


def test_a_new_load_of_a_kind_the_physics_lacks_is_refused():
    with pytest.raises(FormError) as e:
        _edit(HEAT, lambda f: (f.update(physics="elasticity"),
                               _new_load(f, force=None, power_W=1.0)))  # fmt: skip
    assert e.value.field == "loads.side.power_W"


def test_material_needs_match_the_engine():
    from trabec.problem import scene_schema as engine

    assert form.MATERIAL_NEEDS == engine.MATERIAL_NEEDS
    assert form.UNITS == engine.UNITS
    assert form.LOAD_KINDS == engine.LOAD_KINDS
    assert form.PHYSICS == engine.PHYSICS and form.AXES == engine.AXES
    assert form.PLANES == engine.PLANES and form.FACES == engine.FACES
    assert form.SCHEMA == engine.SCHEMA and "editor" in engine.AUTHORS


# determinism and the file


def test_same_form_same_bytes():
    f = form_from_scene(CANT)
    _new_load(f, plane="xy")
    f["loads"]["tip"]["region"] = "face_+z"
    a = dump_scene(apply_form(CANT, copy.deepcopy(f))[0], "r2")
    b = dump_scene(apply_form(copy.deepcopy(CANT), copy.deepcopy(f))[0], "r2")
    assert a == b


def test_a_revision_read_back_gives_the_same_revision():
    f = form_from_scene(CANT)
    _new_load(f, plane="xy")
    f["loads"]["tip"]["region"] = "face_+z"
    f["roles"]["tip_pad"] = "keep_out"
    doc, changes = apply_form(CANT, f)
    again, changes2 = apply_form(CANT, _json(form_from_scene(doc)))
    assert dump_scene(again, "h") == dump_scene(doc, "h") and _fields(changes2) == _fields(changes)
    # read back, the solid face is the form's own choice now, and said in its words
    assert {"field": "roles.face_+z", "what": AUTO} in changes
    assert {"field": "roles.face_+z", "what": "설계 → 고체"} in changes2


def test_a_users_own_solid_choice_keeps_its_wording():
    doc, changes = _edit(CHIP, lambda f: f["roles"].update(chip="keep_solid"))
    assert doc["roles"]["keep_solid"] == ["plate", "cool_left", "cool_right", "chip"]
    assert changes == [{"field": "roles.chip", "what": "설계 → 고체"}]


def test_dump_marks_the_editor_and_drops_the_confirmation():
    start = copy.deepcopy(SHELF)
    start["confirmation"] = {"by": "Kim", "at": "2026-12-22", "digest": "sha256:" + "0" * 64}
    doc, _ = apply_form(start, form_from_scene(start))
    text = dump_scene(doc, "cantilever r1 — 문제 편집기")
    assert text.startswith("# cantilever r1 — 문제 편집기\n")
    back = yaml.safe_load(text)
    assert back["provenance"]["author"] == "editor" and "confirmation" not in back
    assert "agent" == start["provenance"]["author"]  # the start is not touched


def test_dump_cannot_be_steered_by_values():
    doc = _as_editor(CANT)
    nasty = "x\n---\n!!python/object:os.system &a *a # 'q' \"q\" \u2028 : - [ {"
    doc["name"] = nasty
    doc["material"]["source"] = nasty
    doc["provenance"]["assumed"] = [nasty, "--- ...", "&id001", "*id001", "!!binary", "null"]
    shared = ["x", "y", "z"]
    doc["supports"] = [{"region": "root", "fix": shared}, {"region": "tip", "fix": shared}]
    text = dump_scene(doc, "header\n---\nschema: evil")
    assert text.splitlines()[0] == "# header --- schema: evil"
    docs = list(yaml.safe_load_all(text))
    assert len(docs) == 1 and docs[0] == doc and list(docs[0]) == list(doc)
    events = list(yaml.parse(text))
    assert sum(isinstance(e, yaml.DocumentStartEvent) for e in events) == 1
    assert not any(isinstance(e, yaml.AliasEvent) for e in events)
    nodes = [e for e in events if isinstance(e, yaml.NodeEvent)]
    assert all(e.anchor is None for e in nodes)
    assert all(e.tag is None for e in nodes if not isinstance(e, yaml.ScalarEvent))
    assert all(e.tag is None or e.implicit[1] for e in nodes if isinstance(e, yaml.ScalarEvent))


def test_dump_writes_only_editor_revisions():
    with pytest.raises(ValueError):
        dump_scene(CANT, "h")  # a human's file
    doc = _as_editor(CANT)
    doc["confirmation"] = {"by": "Kim"}
    with pytest.raises(ValueError):
        dump_scene(doc, "h")


def test_dump_refuses_what_yaml_would_tag():
    doc = _as_editor(CANT)
    doc["name"] = object()
    with pytest.raises(yaml.representer.RepresenterError):
        dump_scene(doc, "h")


# the engine reads what the form writes


@pytest.mark.parametrize("scene, edit, fields, check", FIELD_EDITS)
def test_edited_scenes_build_in_the_engine(scene, edit, fields, check):
    from trabec.problem.scene import build_scene

    doc, _ = _edit(scene, edit)
    built = build_scene(yaml.safe_load(dump_scene(doc, "h")), base_dir=SCENES)
    assert built.physics == doc["physics"][0]


def test_more_edits_build_in_the_engine():
    from trabec.problem.scene import build_scene

    builds = []
    for scene, edit in [
        (CANT, lambda f: f["loads"]["tip"].update(region="face_+z")),
        (CANT, lambda f: _new_load(f, plane="xy")),
        (CANT, lambda f: (f["loads"].pop("tip"), _new_load(f))),
        (CANT, lambda f: f["roles"].update(tip="design")),
        (HEAT, lambda f: f.update(physics="conduction")),
        (HEAT, lambda f: (f["loads"].pop("heat"), f.update(delta_T_K=None))),
        (SHELF, lambda f: f["loads"]["shelf"].update(plane=None)),
        (CHIP, lambda f: f["loads"].pop("spot_a")),
    ]:
        doc, _ = _edit(scene, edit)
        builds.append(build_scene(yaml.safe_load(dump_scene(doc, "h")), base_dir=SCENES))
    assert len(builds) == 8


def test_what_only_the_engine_judges_comes_back_from_it():
    """A force off the swing's plane, or overlapping roles, pass the form; the preview's
    `trabec scene preview` names the field (the engine's SceneError)."""
    from trabec.problem.scene import SceneError, build_scene

    for edit, field in [
        (_cant_force, "cases.swing.direction.plane"),
        (lambda f: f["roles"].update(tip_pad="keep_out"), "roles"),
    ]:
        doc, _ = _edit(CANT, edit)
        with pytest.raises(SceneError) as e:
            build_scene(doc, base_dir=SCENES)
        assert e.value.field == field


# run settings


def test_grid_cells_is_the_engines_count():
    assert grid_cells(CANT_BOUNDS, 2.5) == 24 * 8 * 8
    assert grid_cells([[0, 0, 0], [5, 3, 1]], 2.0) == 2 * 2 * 1  # round half to even, at least 1
    assert grid_cells([[0, 0, 0], [60, 18, 18]], 3.0) == 20 * 6 * 6


def test_check_run_limits():
    good = {"h_mm": 2.5, "max_iter": 150, "max_usd": 0.05}
    assert check_run(good, CANT_BOUNDS, 200_000) == good
    assert check_run({**good, "h_mm": 1, "max_iter": 300, "max_usd": 0.25}, CANT_BOUNDS,
                     200_000) == {"h_mm": 1.0, "max_iter": 300, "max_usd": 0.25}  # fmt: skip
    for bad, field in [
        ({"h_mm": 2.4}, "h_mm"),
        ({"h_mm": "2.5"}, "h_mm"),
        ({"h_mm": True}, "h_mm"),
        ({"max_iter": 301}, "max_iter"),
        ({"max_iter": 0}, "max_iter"),
        ({"max_iter": 150.0}, "max_iter"),
        ({"max_iter": 10**400}, "max_iter"),
        ({"max_usd": 0.26}, "max_usd"),
        ({"max_usd": 0}, "max_usd"),
        ({"max_usd": float("inf")}, "max_usd"),
        ({"max_usd": 10**400}, "max_usd"),
        ({"extra": 1}, "extra"),
    ]:
        with pytest.raises(FormError) as e:
            check_run({**good, **bad}, CANT_BOUNDS, 200_000)
        assert e.value.field == field, bad
    with pytest.raises(FormError) as e:
        check_run({"h_mm": 2.5, "max_iter": 150}, CANT_BOUNDS, 200_000)
    assert e.value.field == "max_usd"
    with pytest.raises(FormError) as e:  # 60 x 20 x 20 at 1 mm is 24,000 cells
        check_run({**good, "h_mm": 1.0}, CANT_BOUNDS, 20_000)
    assert e.value.field == "h_mm" and "24,000" in e.value.message
    with pytest.raises(FormError):
        check_run(None, CANT_BOUNDS, 200_000)


def test_the_form_module_never_imports_the_engine():
    code = (
        "import sys, dashboard.editor.form\n"
        "bad = [m for m in ('trabec', 'torch', 'numpy', 'scipy') if m in sys.modules]\n"
        "assert not bad, bad\n"
    )
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, cwd=REPO)
    assert r.returncode == 0, r.stderr.decode()


# read-only blocks (spec 2026-12-22 scene features, D8): a couple, a support that fixes some of
# its region's nodes and a free body are shown, carried into every revision unchanged, never edited

from dashboard.editor.form import locked_conditions  # noqa: E402

CANTILEVER_RAW = CANT


def _locked() -> dict:
    """The cantilever with every new block: a clamp of three nodes (supports[0]), a couple
    `twist` on the tip, lumped masses (a free body) and a nodes-only region `seam`."""
    raw = copy.deepcopy(CANT)
    raw["regions"] |= {
        "base": {"box": {"min_mm": [0, 0, 0], "max_mm": [5, 20, 20]}},
        "left": {"box": {"min_mm": [0, 0, 0], "max_mm": [30, 20, 20]}},
        "right": {"box": {"min_mm": [30, 0, 0], "max_mm": [60, 20, 20]}},
        "seam": {"shared_nodes": ["left", "right"]},
        "slit": {"slot": {"axis": "z", "a_mm": [20, 10, 10], "b_mm": [40, 10, 10],
                          "r_mm": 3.0}},
        "mid": {"intersection": ["left", "tip_pad"]},
    }  # fmt: skip
    raw["roles"] = {"keep_solid": ["root", "tip", "base"]}
    raw["supports"] = [{"region": "base", "fix": ["x", "y", "z"], "nodes": "three_node_clamp"}]
    raw["loads"]["twist"] = {
        "moment_Nmm": 50.0,
        "axis": "x",
        "parts": [{"region": "tip", "about_mm": [60.0, 10.0, 10.0]}],
    }
    raw["cases"]["turn"] = {"mean": {"twist": 1.0}, "weight": 1.0}
    raw["inertia_relief"] = {
        "masses": [{"region": "root", "mass_g": 10.0}, {"region": "tip", "mass_g": 5.0}]
    }
    return raw


LOCKED = _locked()


def test_new_blocks_round_trip_unchanged():
    doc, changes = apply_form(LOCKED, _json(form_from_scene(LOCKED)))
    assert changes == []
    for key in ("loads", "supports", "inertia_relief", "regions", "cases", "roles"):
        assert doc[key] == LOCKED[key], key
    assert dump_scene(doc, "h") == dump_scene(_as_editor(LOCKED), "h")
    assert "twist" not in form_from_scene(LOCKED)["loads"]  # a couple has no form row
    assert form_from_scene(LOCKED)["supports"] == [
        {"region": "base", "fix": ["x", "y", "z"], "cooled": False}
    ]
    assert "seam" not in form_from_scene(LOCKED)["roles"]  # a nodes-only region has no role


def test_locked_lists_what_the_form_cannot_edit():
    assert locked_conditions(LOCKED) == [
        {"field": "supports[0]", "text": "base 세 점 고정"},
        {"field": "loads.twist", "text": "twist: 짝힘 50 N·mm, x축, 부분 1개"},
        {"field": "inertia_relief", "text": "자유 물체: 질량 2곳, 모두 15 g"},
    ]
    assert locked_conditions(CANTILEVER_RAW) == []
    for p in sorted(SCENES.glob("*.yaml")):  # no sample start has a read-only block yet
        raw = _raw(p)
        if not any("moment_Nmm" in s for s in raw["loads"].values()):
            if "inertia_relief" not in raw and not any("nodes" in s for s in raw["supports"]):
                assert locked_conditions(raw) == [], p.name


def test_locked_conditions_follow_the_file_order():
    raw = {k: v for k, v in LOCKED.items() if k != "supports"}
    raw = {"inertia_relief": raw.pop("inertia_relief"), **raw, "supports": LOCKED["supports"]}
    assert [x["field"] for x in locked_conditions(raw)] == [
        "inertia_relief", "loads.twist", "supports[0]"
    ]  # fmt: skip
    raw = copy.deepcopy(LOCKED)
    raw["supports"] = [{"region": "root", "fix": ["x"]}, {**LOCKED["supports"][0], "nodes": "all"}]
    assert locked_conditions(raw)[0] == {
        "field": "supports[1]", "text": "base 모든 절점 고정"
    }  # fmt: skip


def test_a_locked_support_cannot_change():
    f = form_from_scene(LOCKED)
    f["supports"][0]["region"] = "tip"
    with pytest.raises(FormError, match=r"^supports\[0\]: "):
        apply_form(LOCKED, f)
    f = form_from_scene(LOCKED)
    f["supports"][0]["fix"] = ["x", "y"]
    refusal = r"^supports\[0\]: 이 지지는 여기서 바꾸거나 지울 수 없습니다$"
    with pytest.raises(FormError, match=refusal):
        apply_form(LOCKED, f)
    f = form_from_scene(LOCKED)
    f["supports"] = []
    with pytest.raises(FormError, match=r"^supports\[0\]: |^supports: "):
        apply_form(LOCKED, f)
    two = copy.deepcopy(LOCKED)
    two["supports"].append({"region": "root", "fix": ["x", "y", "z"]})
    f = form_from_scene(two)
    f["supports"] = f["supports"][1:]  # the plain one moved to the clamp's place
    with pytest.raises(FormError, match=r"^supports\[0\]: "):
        apply_form(two, f)
    f = form_from_scene(two)
    f["supports"].pop()  # removing the plain one after it is fine
    doc, changes = apply_form(two, f)
    assert doc["supports"] == LOCKED["supports"] and _fields(changes) == ["supports[1]"]


def test_a_couple_cannot_be_replaced_by_a_form_load():
    f = form_from_scene(LOCKED)
    f["loads"]["twist"] = copy.deepcopy(f["loads"]["tip"])
    with pytest.raises(FormError, match=r"^loads\.twist: .*짝힘"):
        apply_form(LOCKED, f)


def test_physics_cannot_switch_under_locked_blocks():
    f = form_from_scene(LOCKED)
    f["physics"] = "thermoelastic"
    with pytest.raises(FormError, match="^physics: .*지금 물리에서만"):  # before the material check
        apply_form(LOCKED, f)


def test_a_node_only_region_is_never_made_solid():
    f = form_from_scene(LOCKED)
    f["loads"]["tip"]["region"] = "seam"
    doc, changes = apply_form(LOCKED, f)
    assert "seam" not in (doc.get("roles") or {}).get("keep_solid", [])
    assert _fields(changes) == ["loads.tip.region"]
    f = form_from_scene(LOCKED)
    f["roles"]["seam"] = "keep_solid"
    with pytest.raises(FormError, match=r"^roles\.seam: "):
        apply_form(LOCKED, f)


def test_regions_under_a_couple_or_a_mass_are_kept_solid():
    f = form_from_scene(LOCKED)
    f["roles"]["tip"] = "keep_out"
    with pytest.raises(FormError, match=r"^roles\.tip: 하중·질량이 걸린 영역은 비울 수 없습니다"):
        apply_form(LOCKED, f)
    f = form_from_scene(LOCKED)
    f["roles"]["root"] = "keep_out"  # only a mass sits there: the refusal names the mass
    with pytest.raises(FormError, match=r"^roles\.root: 질량이 걸린 영역은 비울 수 없습니다"):
        apply_form(LOCKED, f)
    f = form_from_scene(CANT)
    f["roles"]["root"] = "keep_out"  # a support only
    with pytest.raises(FormError, match=r"^roles\.root: 지지가 걸린 영역은 비울 수 없습니다"):
        apply_form(CANT, f)
    f = form_from_scene(LOCKED)
    f["roles"]["root"] = "design"  # a mass sits there: made solid again, said so
    doc, changes = apply_form(LOCKED, f)
    assert doc["roles"] == LOCKED["roles"] and changes == []


def test_other_edits_under_locked_blocks_keep_them():
    f = form_from_scene(LOCKED)
    f["loads"]["tip"]["force"]["magnitude_N"] = 80.0
    f["constraint"] = {"volume_fraction": 0.25}
    doc, changes = apply_form(LOCKED, f)
    assert _fields(changes) == ["loads.tip.force_N", "constraint.volume_fraction"]
    for key in ("supports", "inertia_relief", "regions", "cases"):
        assert doc[key] == LOCKED[key], key
    assert doc["loads"]["twist"] == LOCKED["loads"]["twist"]


def test_locked_scene_revisions_build_in_the_engine(tmp_path):
    from trabec.problem.scene import build_scene

    doc, _ = apply_form(LOCKED, _json(form_from_scene(LOCKED)))
    p = tmp_path / "r1.yaml"
    p.write_text(dump_scene(doc, "h"))
    built = build_scene(yaml.safe_load(p.read_text()), base_dir=tmp_path)  # the engine accepts it
    assert "twist" in built.problem.basis.names
