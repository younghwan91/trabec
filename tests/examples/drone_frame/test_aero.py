import dataclasses

import pytest
import torch

from trabec.examples.drone_frame.aero import _disc_columns, aero_penalty
from trabec.examples.drone_frame.geometry import FrameParams, build_frame


def test_aero_extremes():
    f = build_frame(FrameParams(), h_mm=6.0)
    d = f.domain
    zero = torch.zeros(d.design.shape, dtype=torch.float64)
    assert aero_penalty(zero, f).item() == 0.0
    assert abs(aero_penalty(torch.ones_like(zero), f).item() - 1.0) < 1e-12


def test_aero_ignores_material_outside_discs():
    f = build_frame(FrameParams(), h_mm=6.0)
    d = f.domain
    inside = _disc_columns(f, torch.zeros(1, dtype=torch.float64))
    assert inside.any() and (~inside).any()
    rho = torch.zeros(d.design.shape, dtype=torch.float64)
    rho[~inside] = 1.0
    assert aero_penalty(rho, f).item() == 0.0


def test_aero_is_differentiable():
    f = build_frame(FrameParams(), h_mm=6.0)
    d = f.domain
    rho = torch.full(d.design.shape, 0.2, dtype=torch.float64, requires_grad=True)
    (grad,) = torch.autograd.grad(aero_penalty(rho, f), rho)
    inside = _disc_columns(f, rho)
    assert (grad[inside] > 0).all()
    assert (grad[~inside] == 0).all()


def test_aero_raises_when_a_disc_has_no_column():
    f = build_frame(FrameParams(prop_r_mm=1.0), h_mm=6.0)
    f = dataclasses.replace(f, motors_mm=f.motors_mm + 3.0)  # motor centres fall between cells
    with pytest.raises(ValueError, match="propeller disc"):
        aero_penalty(torch.zeros(f.domain.design.shape, dtype=torch.float64), f)


def test_a_disc_without_a_column_fails_when_the_problem_is_built():
    import yaml

    from tests.examples.drone_frame.helpers import DEFAULT
    from trabec.examples import drone_frame, load_problem

    params = yaml.safe_load(DEFAULT.read_text())["params"]
    params["frame"]["prop_r_mm"] = 1.0  # no cell centre within 1 mm of a motor at h = 3
    settings = load_problem(DEFAULT, h_mm=3.0).settings
    with pytest.raises(ValueError, match="propeller disc"):
        drone_frame.build(params, settings, DEFAULT.parent)
