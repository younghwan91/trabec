"""tools/stress_field.py: von Mises stress of a known strain state, and the loads it shows."""

import importlib.util
from pathlib import Path

import pytest
import torch

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("stress_field", ROOT / "tools" / "stress_field.py")
stress_field = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(stress_field)


def test_uniaxial_tension_and_pure_shear():
    E0, nu, h, eps = 1900.0, 0.35, 3.0, 1e-3
    x, y, z = torch.meshgrid(*[torch.arange(n + 1, dtype=torch.float64) * h for n in (3, 2, 2)],
                             indexing="ij")  # fmt: skip
    E = torch.full((3, 2, 2), E0, dtype=torch.float64)
    E[0] = 0.0  # a void cell carries none
    tension = torch.stack([eps * x, -nu * eps * y, -nu * eps * z])
    shear = torch.stack([eps * y, torch.zeros_like(x), torch.zeros_like(x)])
    s = stress_field.von_mises(torch.stack([tension, shear]), E, nu, h)
    assert s[0, 1:].numpy() == pytest.approx(E0 * eps)
    assert s[1, 1:].numpy() == pytest.approx(3**0.5 * E0 / (2 * (1 + nu)) * eps)
    assert not s[:, 0].any()


def test_loads_shown_are_means_full_directions_and_every_scenario():
    from trabec.problem.spec import Case, direction_case, discrete_case

    gauss = Case("g", torch.tensor([1.0, 0, 0], dtype=torch.float64), torch.eye(3), 1.0)
    crash = direction_case("d", 3, 1, 2, 300.0, 0.0, 0.5, 1.0)
    land = discrete_case("s", torch.tensor([0.5, 0.5]), torch.eye(3)[:2] * 4, 1.0)
    A = stress_field.load_vectors([gauss, crash, land])
    assert A.tolist() == [[1, 0, 0], [0, 300, 0], [4, 0, 0], [0, 4, 0]]
