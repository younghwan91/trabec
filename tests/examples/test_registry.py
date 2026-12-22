import pytest
import yaml

from tests.examples.drone_frame.helpers import DEFAULT
from trabec.examples import EXAMPLES, build_problem, load_problem
from trabec.problem.problem import Problem
from trabec.problem.spec import load_run


def test_drone_frame_loads_through_the_registry():
    p = load_problem(DEFAULT, h_mm=6.0)
    assert isinstance(p, Problem) and p.name == "drone_frame"
    assert p.settings.h_mm == 6.0 and p.domain.h_mm == 6.0
    assert [q.name for q in p.penalties] == ["aero"]
    assert callable(p.reference)
    assert len(p.anchors) == 24  # pads, feet, posts, crash bumpers, motor bosses, bumper struts
    assert all(not (m & ~p.domain.solid).any() for m in p.anchors.values())


def test_overrides_replace_settings():
    p = load_problem(DEFAULT, h_mm=6.0, direction_sigma_deg=0.0)
    assert p.settings.direction_sigma_deg == 0.0
    assert all(c.direction.sigma == 0.0 for c in p.cases if c.direction is not None)
    with pytest.raises(TypeError):
        load_problem(DEFAULT, crash_sigma_deg=0.0)


def test_unknown_problem_lists_the_examples():
    _, params, settings = load_run(DEFAULT)
    with pytest.raises(ValueError, match=r"unknown problem 'bridge'.*drone_frame"):
        build_problem("bridge", params, settings, DEFAULT.parent)
    assert "drone_frame" in EXAMPLES


def test_penalty_weights_must_match_the_example(tmp_path):
    data = yaml.safe_load(DEFAULT.read_text())
    data["penalties"] = {}
    data["params"]["reference_outline"] = str(DEFAULT.parent / "reference/x_frame_outline.json")
    p = tmp_path / "p.yaml"
    p.write_text(yaml.safe_dump(data))
    with pytest.raises(ValueError, match="aero"):
        load_problem(p, h_mm=6.0)
