import importlib.util
import json
from pathlib import Path

import pytest
import torch
import yaml

from trabec.examples import EXAMPLES, load_problem
from trabec.fem.solve import solve
from trabec.physics import Conduction, physics_of
from trabec.problem.spec import ThermalMaterial
from trabec.topopt.robust import case_moments, gram, uniform_density

ROOT = Path(__file__).resolve().parents[2]
YAML = ROOT / "problems" / "heat_sink.yaml"
_spec = importlib.util.spec_from_file_location("short_run", ROOT / "tools" / "short_run.py")
short_run = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(short_run)


@pytest.fixture(scope="module")
def problem():
    return load_problem(YAML)


def test_registered_and_built_from_its_problem_file(problem):
    assert "heat_sink" in EXAMPLES and problem.name == "heat_sink"
    assert isinstance(problem.settings.material, ThermalMaterial)
    assert isinstance(physics_of(problem.settings.material), Conduction)
    d, b = problem.domain, problem.basis
    assert d.design.shape == (20, 20, 10) and not d.void.any()
    assert b.F.shape == (4, 1, 21, 21, 11)
    assert b.names == ("footprint", "hot_spot_0", "hot_spot_1", "hot_spot_2")
    # every basis input is 1 W, entering through the bottom face of the solid spreader plate
    assert torch.allclose(b.F.sum(dim=(1, 2, 3, 4)), torch.ones(4, dtype=torch.float64))
    assert not b.F[..., 1:].any() and bool((b.F >= 0).all())
    # T = 0 only on the top faces of the cold bars, which are solid
    assert b.fixed[..., :-1].sum() == 0 and b.fixed.any()
    assert set(problem.anchors) == {"base", "cold_bars"}
    assert all(not (m & ~d.solid).any() for m in problem.anchors.values())


def test_hot_spot_case_is_one_of_three_equally_likely_scenarios(problem):
    base, spot = problem.cases
    assert base.scenarios is None and not base.cov.any()
    assert base.mean.tolist() == [10.0, 0.0, 0.0, 0.0]
    s = spot.scenarios
    assert s.probs.tolist() == pytest.approx([1 / 3] * 3)
    assert s.coeffs.tolist() == [
        [10.0, 5.0, 0.0, 0.0],
        [10.0, 0.0, 5.0, 0.0],
        [10.0, 0.0, 0.0, 5.0],
    ]
    # the spots sit at different distances from the cold bars, so even the uniform design
    # heats them differently and the case has a spread
    phys = physics_of(problem.settings.material)
    k = phys.coefficient(uniform_density(problem.domain, 0.2))
    r = solve(k, problem.basis.F, problem.basis.fixed, phys.ke, problem.domain.h_mm, tol=1e-10,
              max_iter=5000, precond="mg", active=problem.domain.active)  # fmt: skip
    mean, var = case_moments(gram(problem.basis.F, r.u), spot)
    assert float(mean) > 0 and float(var) > 0


def test_five_steps_reduce_the_objective(problem):
    _, rows = short_run.run(problem, 5)
    J = [r["J"] for r in rows]
    assert J[-1] < 0.5 * J[0], J
    assert all(abs(r["volume"] - 0.2) < 0.03 for r in rows)


ELASTIC = {"E0": 1.0, "nu": 0.3, "source": ""}


@pytest.mark.parametrize(
    ("mutate", "match"),
    [
        (lambda d: d["params"]["hot_spots_mm"].append([2.0, 2.0]), "outside the chip"),
        (lambda d: d["params"].pop("cold_bar_mm"), "missing keys"),
        (lambda d: d.update(physics="elasticity", material=ELASTIC), "conduction problem"),
    ],
)
def test_bad_params_are_rejected(tmp_path, mutate, match):
    data = yaml.safe_load(YAML.read_text())
    mutate(data)
    path = tmp_path / "p.yaml"
    path.write_text(yaml.safe_dump(data))
    with pytest.raises(ValueError, match=match):
        load_problem(path)


def test_cli_run_end_to_end(tmp_path, capsys):
    """`trabec p0 run` on the conduction problem: the physics-generic `FemEvaluator` optimises it
    and `evaluate_binary` reports the 0/1 design with the void removed."""
    from trabec import cli

    out = tmp_path / "run"
    code = cli.main(["p0", "run", str(YAML), "--out", str(out), "--threads", "1"])
    assert code == cli.EXIT_OK
    hist = json.loads((out / "history.json").read_text())
    assert all(r["info"]["physics"] == "conduction" for r in hist["rows"])
    assert hist["result"]["converged"]
    final = json.loads((out / "final.json").read_text())
    assert final["void"] == "removed" and final["overall"]["J"] > 0
    assert set(final["cases"]) == {"base", "hot_spot"}
