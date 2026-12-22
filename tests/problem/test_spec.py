import math
import shutil
from pathlib import Path

import pytest
import torch
import yaml

from trabec.problem.loads import direction_moments
from trabec.problem.spec import (
    Case,
    Direction,
    Material,
    Scenarios,
    ThermalMaterial,
    direction_case,
    discrete_case,
    load_run,
)

# the only problem file so far; used here as data for the generic part of the schema
DEFAULT = Path(__file__).resolve().parents[2] / "problems" / "drone_frame.yaml"


def test_default_file_loads():
    name, params, s = load_run(DEFAULT)
    assert name == "drone_frame" and isinstance(params, dict)
    assert s.material.E0 == 1900.0 and s.material.nu == 0.35
    assert isinstance(s.material.source, str) and s.material.source
    assert s.penalties == {"aero": 0.1}
    assert 0 < s.volume_fraction < 1 and s.direction_sigma_deg == 30.0


def test_material_defaults_follow_the_constraints():
    m = Material(E0=1900.0, nu=0.35)
    assert m.penal == 3.0 and m.Emin == 1e-4 * 1900.0


def _write(tmp_path, mutate):
    data = yaml.safe_load(DEFAULT.read_text())
    mutate(data)
    p = tmp_path / "p.yaml"
    p.write_text(yaml.safe_dump(data))
    return p


@pytest.mark.parametrize(
    ("mutate", "match"),
    [
        (lambda d: d.update(bogus=1), "bogus"),
        (lambda d: d.pop("k"), "k"),
        (lambda d: d.pop("params"), "params"),
        (lambda d: d["material"].update(bogus=1), "bogus"),
        (lambda d: d["material"].pop("nu"), "nu"),
        (lambda d: d.update(crash_sigma_deg=30.0), "crash_sigma_deg"),  # the old key name
        (lambda d: d.update(params=[1, 2]), "params"),
        (lambda d: d.update(penalties=None), "penalties"),
        (lambda d: d.update(problem=3), "problem"),
    ],
)
def test_bad_structure_is_rejected(tmp_path, mutate, match):
    with pytest.raises(ValueError, match=match):
        load_run(_write(tmp_path, mutate))


def test_physics_selects_the_material(tmp_path):
    explicit = load_run(_write(tmp_path, lambda d: d.update(physics="elasticity")))
    assert explicit == load_run(DEFAULT)  # elasticity is the default
    conductor = {"k0": 0.167, "source": "assumed"}
    _, _, s = load_run(
        _write(tmp_path, lambda d: d.update(physics="conduction", material=conductor))
    )
    assert s.material == ThermalMaterial(k0=0.167, source="assumed")
    assert s.material.kmin == pytest.approx(1e-3 * 0.167) and s.material.penal == 3.0


@pytest.mark.parametrize(
    ("mutate", "match"),
    [
        (lambda d: d.update(physics="acoustics"), "physics must be one of"),
        (lambda d: d.update(physics="conduction"), "material: missing keys"),  # elastic keys
        (lambda d: d.update(physics="conduction", material={"k0": 0.0, "source": ""}), "k0"),
        (lambda d: d["material"].update(k0=1.0), "k0"),  # a conduction key under elasticity
    ],
)
def test_bad_physics_is_rejected(tmp_path, mutate, match):
    with pytest.raises(ValueError, match=match):
        load_run(_write(tmp_path, mutate))


def test_copy_of_default_round_trips(tmp_path):
    p = tmp_path / "copy.yaml"
    shutil.copy(DEFAULT, p)
    assert load_run(p) == load_run(DEFAULT)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("h_mm",), 0.0),
        (("h_mm",), -3.0),
        (("volume_fraction",), 0.0),
        (("volume_fraction",), 1.0),
        (("direction_sigma_deg",), -1.0),
        (("k",), -0.1),
        (("penalties", "aero"), -0.1),
    ],
)
def test_out_of_range_values_are_rejected(tmp_path, path, value):
    def mutate(d):
        node = d
        for key in path[:-1]:
            node = node[key]
        node[path[-1]] = value

    with pytest.raises(ValueError, match=path[-1]):
        load_run(_write(tmp_path, mutate))


def test_direction_case_is_the_moment_matched_gaussian():
    R, ix, iy, L, theta0, sigma = 5, 3, 1, 2.5, 0.3, math.radians(20.0)
    case = direction_case("swing", R, ix, iy, L, theta0, sigma, 0.5)
    assert case.name == "swing" and case.weight == 0.5
    assert case.direction == Direction(ix, iy, L, theta0, sigma)
    m2, c2 = direction_moments(theta0, sigma)
    assert torch.equal(case.mean[[ix, iy]], L * m2)
    assert torch.equal(case.cov[[ix, iy]][:, [ix, iy]], L**2 * c2)
    others = [i for i in range(R) if i not in (ix, iy)]
    assert case.mean[others].abs().max() == 0
    assert case.cov[others].abs().max() == 0 and case.cov[:, others].abs().max() == 0


def test_discrete_case_stores_its_scenarios_and_their_moments():
    probs = torch.tensor([0.1, 0.2, 0.3, 0.4], dtype=torch.float64)
    coeffs = torch.tensor(
        [[1.0, 0.0, 0.0], [0.0, 2.0, 0.0], [0.0, 0.0, 3.0], [1.0, 1.0, 0.0]], dtype=torch.float64
    )
    case = discrete_case("drop", probs, coeffs, 0.5)
    assert case.name == "drop" and case.weight == 0.5 and case.direction is None
    assert torch.equal(case.scenarios.probs, probs) and torch.equal(case.scenarios.coeffs, coeffs)
    mean = probs @ coeffs
    second = coeffs.T @ (probs[:, None] * coeffs)
    assert torch.allclose(case.mean, mean, rtol=1e-15, atol=0)
    assert torch.allclose(case.cov, second - torch.outer(mean, mean), rtol=1e-14, atol=1e-15)


@pytest.mark.parametrize(
    ("probs", "coeffs", "match"),
    [
        ([0.5, 0.6], [[1.0], [2.0]], "sum to 1"),
        ([1.5, -0.5], [[1.0], [2.0]], "nonnegative"),
        ([0.5, 0.5], [[1.0], [2.0], [3.0]], "one row per scenario"),
        ([1.0], [1.0], "one row per scenario"),
        ([0.5, float("nan")], [[1.0], [2.0]], "finite"),
    ],
)
def test_bad_scenarios_are_rejected(probs, coeffs, match):
    with pytest.raises(ValueError, match=match):
        Scenarios(
            torch.tensor(probs, dtype=torch.float64), torch.tensor(coeffs, dtype=torch.float64)
        )


def test_a_case_has_one_exact_distribution_at_most():
    d = direction_case("swing", 2, 0, 1, 1.0, 0.0, 0.1, 1.0)
    s = Scenarios(torch.ones(1, dtype=torch.float64), torch.ones(1, 2, dtype=torch.float64))
    with pytest.raises(ValueError, match="both"):
        Case("x", d.mean, d.cov, 1.0, direction=d.direction, scenarios=s)
    with pytest.raises(ValueError, match="R = 3"):
        Case("x", torch.zeros(3, dtype=torch.float64), torch.zeros(3, 3, dtype=torch.float64), 1.0,
             scenarios=s)  # fmt: skip
