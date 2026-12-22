"""Thermo-elastic scenes: the heated bracket scene builds the example's problem, and the rules of
thermo-elastic supports and loads (and the `spread` of a heat input) name the offending field."""

import copy
import math
from pathlib import Path

import jsonschema
import pytest
import yaml

from tests.problem.twins import assert_same_conditions
from trabec.examples import load_problem
from trabec.problem.scene import SceneError, build_scene, load_scene, read_yaml, scene_json_schema
from trabec.problem.scene_confirm import conditions_summary
from trabec.problem.spec import ThermoElasticMaterial

ROOT = Path(__file__).resolve().parents[2]
SCENES = ROOT / "problems" / "scenes"
HB = SCENES / "heated_bracket.yaml"
COOLER = SCENES / "chip_cooler.yaml"


def _raw(path: Path) -> dict:
    return yaml.safe_load(path.read_text())


@pytest.mark.parametrize("h", [3.0, 1.5])
def test_heated_bracket_scene_is_the_example(h):
    scene = load_scene(HB, h_mm=h)
    example = load_problem(ROOT / "problems" / "heated_bracket.yaml", h_mm=h)
    assert scene.name == example.name
    assert_same_conditions(scene, example)


def test_thermoelastic_basis_rows():
    p = load_scene(HB)
    assert isinstance(p.settings.material, ThermoElasticMaterial)
    assert p.basis.names == ("weight_z", "heat", "offset")
    assert p.basis.thermal.offset.tolist() == [0.0, 0.0, 1.0]
    assert math.isclose(float(p.basis.thermal.Q[1].sum()), 1.0, rel_tol=1e-12)
    assert not p.basis.F[1:].any() and not p.basis.thermal.Q[[0, 2]].any()
    assert math.isclose(float(p.basis.F[0, 2].sum()), 1.0, rel_tol=1e-12)


def _pop_all(key):
    def go(raw):
        for s in raw["supports"]:
            s.pop(key)

    return go


@pytest.mark.parametrize(
    "mutate, field",
    [
        (lambda r: r["material"].pop("alpha"), "material.alpha"),
        (lambda r: r["material"].update(alpha=0.0), "material.alpha"),
        (_pop_all("temperature_K"), "supports"),  # no cooled support left
        (_pop_all("fix"), "supports"),  # no clamped support left
        (
            lambda r: r["supports"][0].pop("fix") and r["supports"][0].pop("temperature_K"),
            "supports[0]",
        ),  # fmt: skip
        (lambda r: r["supports"][1].update(temperature_K=300.0), "supports[1].temperature_K"),
        (lambda r: r["loads"]["heat"].update(force_N=[0, 0, 1]), "loads.heat"),  # two kinds
        (lambda r: r["loads"].update(off2={"delta_T_K": 1.0}), "loads.off2"),  # a second uniform
        (lambda r: r["loads"]["offset"].update(delta_T_K=0.0), "loads.offset.delta_T_K"),
        (lambda r: r["loads"]["offset"].update(region="pad"), "loads.offset.region"),
        (
            lambda r: r["loads"]["heat"].update(spread="face_area", region="walls"),
            "loads.heat.spread",
        ),  # fmt: skip
        (lambda r: r["loads"]["heat"].update(spread="cells"), "loads.heat.spread"),
        (lambda r: r["loads"]["weight"].update(spread="nodes"), "loads.weight.spread"),
    ],
)
def test_bad_thermoelastic_scenes_name_the_field(mutate, field):
    raw = copy.deepcopy(_raw(HB))
    mutate(raw)
    with pytest.raises(SceneError) as e:
        load_scene(raw, HB.parent)
    assert e.value.field == field and str(e.value).startswith(f"{field}: ")


def test_elasticity_and_conduction_keep_their_load_kinds():
    raw = _raw(COOLER)
    raw["loads"]["chip"] = {"delta_T_K": 1.0}
    with pytest.raises(SceneError) as e:
        load_scene(raw, COOLER.parent)
    assert e.value.field == "loads.chip.region"


def test_nodes_spread_stays_the_default():  # chip_cooler has no `spread`: unchanged
    for row in load_scene(COOLER).basis.F[:, 0]:
        n = int((row != 0).sum())
        assert set(row[row != 0].tolist()) == {1.0 / n}


def test_face_area_spread_in_conduction():
    """The same heat input as face_area: edge and corner nodes of the face take less."""
    raw = _raw(COOLER)
    raw["loads"]["chip"]["spread"] = "face_area"
    F = load_scene(raw, COOLER.parent).basis.F[0, 0]
    assert math.isclose(float(F.sum()), 1.0, rel_tol=1e-12)
    cells = build_scene(raw, COOLER.parent).regions["chip"].cells
    share = 1.0 / (4 * int(cells.sum()))
    assert set(F[F != 0].tolist()) == {share, 2 * share, 4 * share}


def test_json_schema_takes_the_thermoelastic_scene():
    validator = jsonschema.Draft202012Validator(scene_json_schema())
    assert not list(validator.iter_errors(_raw(HB)))
    bad = _raw(HB)
    bad["loads"]["heat"]["spread"] = "cells"
    assert not validator.is_valid(bad)


def test_summary_lists_both_halves():
    text = conditions_summary(build_scene(HB), read_yaml(HB), HB)
    assert (
        "fixed in x, y, z and held at" in text and "uniform 0.5 K" in text and "power 2 W" in text
    )
