import importlib.util
from pathlib import Path

import pytest
import torch
import yaml

from trabec.examples import EXAMPLES, load_problem
from trabec.physics import Conduction, physics_of
from trabec.problem.spec import ThermalMaterial
from trabec.viz.scene import scene_from_problem

ROOT = Path(__file__).resolve().parents[2]
YAML = ROOT / "problems" / "fin_sink.yaml"
_spec = importlib.util.spec_from_file_location("short_run", ROOT / "tools" / "short_run.py")
short_run = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(short_run)


@pytest.fixture(scope="module")
def problem():
    return load_problem(YAML)


def test_registered_and_built_from_its_problem_file(problem):
    assert "fin_sink" in EXAMPLES and problem.name == "fin_sink"
    mat = problem.settings.material
    assert isinstance(mat, ThermalMaterial) and mat.h_conv == pytest.approx(5e-4)
    assert mat.conv_exterior is False
    phys = physics_of(mat)
    assert isinstance(phys, Conduction) and phys.has_convection
    d, b = problem.domain, problem.basis
    assert d.design.shape == (24, 24, 12) and not d.void.any()
    assert b.F.shape == (5, 1, 25, 25, 13)
    assert torch.allclose(b.F.sum(dim=(1, 2, 3, 4)), torch.ones(5, dtype=torch.float64))
    assert not b.fixed.any()  # pure convection: no T = 0 Dirichlet wall
    assert set(problem.anchors) == {"base"}
    # scene builder handles empty fixed mask cleanly
    spec = scene_from_problem(problem)
    assert spec.cooled == () and len(spec.heat) > 0


def test_five_steps_reduce_the_objective(problem):
    _, rows = short_run.run(problem, 5)
    J = [r["J"] for r in rows]
    assert J[-1] < 0.85 * J[0], J


@pytest.mark.parametrize(
    ("mutate", "match"),
    [
        (lambda d: d["material"].update(h_conv=0.0), "positive `material.h_conv`"),
        (lambda d: d["params"]["hot_spots_mm"].append([2.0, 2.0]), "outside the chip"),
    ],
)
def test_bad_params_are_rejected(tmp_path, mutate, match):
    data = yaml.safe_load(YAML.read_text())
    mutate(data)
    path = tmp_path / "p.yaml"
    path.write_text(yaml.safe_dump(data))
    with pytest.raises(ValueError, match=match):
        load_problem(path)
