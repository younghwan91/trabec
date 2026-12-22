"""`trabec.agent.heat`: the engine's temperature check of what the agent wrote."""

import copy

import pytest

from tests.agent.test_draft import SCENES, Runner
from tests.agent.test_edit import _copy, _raw, _reply
from trabec.agent import edit as e
from trabec.agent.heat import HeatCheck, temperature_rise
from trabec.problem.scene import SceneError, build_scene, parse_yaml


def _bar(power, cooled="low"):
    """A 40 x 10 x 10 mm bar of 0.2 W/(mm K), heated on one end face and cooled on the other."""
    return {
        "schema": "trabec.scene/1", "name": "bar", "physics": ["conduction"],
        "units": {"length": "mm", "power": "W", "temperature": "K", "conductivity": "W/(mm K)"},
        "geometry": {"source": {"kind": "box", "min_mm": [0.0, 0.0, 0.0],
                                "max_mm": [40.0, 10.0, 10.0]}, "h_mm": 2.5},
        "regions": {"a": {"box": {"min_mm": [0.0, 0.0, 0.0], "max_mm": [2.5, 10.0, 10.0]}},
                    "b": {"box": {"min_mm": [37.5, 0.0, 0.0], "max_mm": [40.0, 10.0, 10.0]}},
                    "low": {"face": "-x", "within": "a"}, "high": {"face": "+x", "within": "b"}},
        "roles": {"keep_solid": ["a", "b"]},
        "supports": [{"region": cooled, "temperature_K": 300.0}],
        "loads": {"chip": {"region": "high", "power_W": power, "spread": "face_area"}},
        "cases": {"on": {"mean": {"chip": 1.0}, "weight": 1.0}},
        "objective": {"kind": "robust_compliance", "k": 1.0, "normalise": "uniform"},
        "constraint": {"volume_fraction": 0.3},
        "material": {"k0": 0.2, "source": "made up"},
        "provenance": {"author": "human", "assumed": []},
    }  # fmt: skip


def test_the_rise_of_a_bar_counts_only_the_material_the_constraint_allows():
    # two solid end layers of 2.5 mm and 35 mm in between at 30 % of the conductivity
    want = 3.0 / (0.2 * 100) * (5.0 + 35.0 / 0.3)
    assert temperature_rise(build_scene(_bar(3.0))) == {"on": pytest.approx(want, rel=1e-3)}


def test_a_scene_without_heat_has_no_rise():
    assert temperature_rise(build_scene(_raw())) == {}


def test_a_large_rise_is_refused_once_and_then_kept_as_a_warning():
    check, hot = HeatCheck(), build_scene(_bar(50.0))
    with pytest.raises(SceneError, match="case on by about 304 K"):
        check.lines(hot)
    facts, warnings = check.lines(hot)
    assert "304 K" in facts[0] and "304 K" in warnings[0]


def test_heat_that_was_there_before_the_edit_is_not_the_agents():
    hot = build_scene(_bar(50.0))
    facts, warnings = HeatCheck(before=hot).lines(hot)
    assert facts and warnings


def test_an_edit_that_overheats_goes_back_to_the_agent_with_the_number(tmp_path):
    path = _copy(tmp_path, SCENES / "chip_cooler.yaml")
    cool = _raw(path)
    watts = {n: v for n, v in cool["loads"].items() if "power_W" in v}
    hot, mild = copy.deepcopy(cool), copy.deepcopy(cool)
    for n, v in watts.items():
        hot["loads"][n]["power_W"] = 1000.0 * v["power_W"]
        mild["loads"][n]["power_W"] = 1.1 * v["power_W"]
    run = Runner(_reply(hot), _reply(mild))
    got = e.edit_scene(path, "a stronger chip", runner=run)
    assert got.attempts == 2 and "softens or melts" in run.calls[1][0]
    assert any(
        "temperature of case" in a for a in parse_yaml(got.yaml_text)["provenance"]["assumed"]
    )
