"""Heat sources, cooled faces and masks in the conditions record: a conduction problem draws its
heat inputs and cooled nodes instead of forces and supports; a thermo-elastic one keeps its forces
and supports and adds both; an elastic problem's scene.json stays byte for byte what it was."""

import json
import math
from pathlib import Path

import numpy as np
import pytest

from trabec import cli
from trabec.examples import load_problem
from trabec.viz.scene import HeatSource, SceneSpec, scene_from_problem

ROOT = Path(__file__).resolve().parents[2]
# cli._scene_doc(cantilever) as `trabec p0 run` wrote it before heat sources existed
GOLDEN_CANTILEVER_SCENE = (Path(__file__).parent / "golden" / "cantilever_scene.json").read_text()


def _problem(name: str):
    return load_problem(ROOT / "problems" / f"{name}.yaml")


def test_conduction_scene_has_heat_and_cooled_faces():
    p = _problem("heat_sink")
    s = scene_from_problem(p)
    assert s.loads == () and s.supports == () and s.heat and s.cooled
    assert all(c.kind == "cooled" for c in s.cooled)
    c = p.cases[0]
    F = p.basis.F
    assert math.isclose(sum(h.power_W for h in s.heat if h.case == c.name),
                        float(c.mean @ F.flatten(1).sum(1)), rel_tol=1e-9)  # fmt: skip
    hot = [h for h in s.heat if h.case == p.cases[1].name]
    assert hot and all(len(h.scenarios_W) == len(h.probs) > 0 for h in hot)
    for h in hot:  # the mean power is the probability-weighted scenario power
        assert h.power_W == pytest.approx(float(np.dot(h.probs, h.scenarios_W)))


def test_thermoelastic_scene_keeps_forces_and_adds_heat():
    s = scene_from_problem(_problem("heated_bracket"))
    assert s.loads and s.supports and s.heat[0].area_mm2 == pytest.approx(36.0)
    assert s.cooled and all(c.kind == "cooled" for c in s.cooled)
    service = [h for h in s.heat if h.case == "service"]
    assert len(service) == 1 and service[0].power_W == pytest.approx(2.0)
    power = [h for h in s.heat if h.case == "power"]
    assert len(power) == 1 and power[0].scenarios_W == pytest.approx((1.0, 2.0, 4.0))


def test_elastic_scene_json_is_unchanged():
    text = json.dumps(cli._scene_doc(_problem("cantilever")), allow_nan=False) + "\n"
    assert text == GOLDEN_CANTILEVER_SCENE
    assert "heat" not in json.loads(text) and "cooled" not in json.loads(text)


def _same(a: SceneSpec, b: SceneSpec) -> None:
    assert a.heat == b.heat and a.cooled == b.cooled
    assert a.loads == b.loads and a.supports == b.supports
    assert np.array_equal(a.solid, b.solid) and np.array_equal(a.void, b.void)
    assert a.to_json() == b.to_json()


@pytest.mark.parametrize("name", ["heat_sink", "heated_bracket"])
def test_record_round_trip_keeps_heat(name):
    s = scene_from_problem(_problem(name))
    _same(SceneSpec.from_record(*s.to_record()), s)
    _same(SceneSpec.from_json(json.loads(json.dumps(s.to_json()))), s)


def test_heat_source_json_round_trip():
    h = HeatSource("hot", 1, (1.0, 2.0, 3.0), (0.0, 1.0, 3.0), (2.0, 3.0, 3.0), 2.5, 9,
                   area_mm2=4.0, scenarios_W=(1.0, 4.0), probs=(0.5, 0.5))  # fmt: skip
    assert HeatSource.from_json(json.loads(json.dumps(h.to_json()))) == h
    bare = HeatSource("c", 0, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0), (0.0, 0.0, 0.0), 1.0, 1)
    assert HeatSource.from_json(bare.to_json()) == bare
