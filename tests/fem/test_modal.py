"""Natural frequencies against closed forms: a free bar, a slender beam, a mass on a spring."""

import math

import numpy as np
import pytest

from trabec.fem.modal import natural_modes, unit_mass

E, RHO = 1900.0, 1.27  # MPa, g/cm3
C = math.sqrt(E / (RHO * 1e-9))  # bar wave speed, mm/s


def test_unit_mass_sums_to_one():
    assert unit_mass().sum() == pytest.approx(1.0)


def test_free_bar_has_six_rigid_motions_and_the_axial_frequency():
    L = 40.0
    m = natural_modes(np.ones((40, 2, 2), bool), 1.0, E, 0.0, RHO, count=30)
    assert (m.hz[:6] < 1e-4 * m.hz[6]).all() and m.rel_res[6:].max() < 1e-4
    assert m.mass_g == pytest.approx(L * 4 * RHO * 1e-3)
    assert np.abs(m.hz / (C / (2 * L)) - 1).min() < 2e-3  # f1 = c / 2L


def test_free_beam_bending_frequency():
    L, t = 120.0, 6.0  # six cells through the thickness
    m = natural_modes(np.ones((120, 6, 6), bool), 1.0, E, 0.0, RHO, count=8)
    euler = 4.7300**2 / (2 * math.pi) * C * (t / math.sqrt(12)) / L**2
    # shear and rotary inertia lower the slender-beam value slightly (L / t = 20)
    assert 0.97 * euler < m.hz[6] < 1.02 * euler
    assert m.hz[7] == pytest.approx(m.hz[6], rel=1e-6)  # square section: a pair


def test_a_tip_mass_on_a_held_column_is_a_spring_and_a_mass():
    solid = np.ones((2, 2, 10), bool)
    mass, fixed = np.zeros((3, 3, 11)), np.zeros((3, 3, 11), bool)
    fixed[:, :, 0] = True
    weights = np.outer([1, 2, 1], [1, 2, 1]) / 16  # by face area, so the end stays flat
    mass[:, :, -1] = 1000.0 * weights
    m = natural_modes(solid, 1.0, E, 0.0, RHO, node_mass_g=mass, fixed=fixed, count=6)
    f = math.sqrt(E * 4 / 10 / 1e-3) / (2 * math.pi)  # k = EA / L, 1 kg = 1e-3 t
    assert np.abs(m.hz / f - 1).min() < 2e-3
    with pytest.raises(ValueError, match="without material"):
        solid[:, :, -1] = False
        natural_modes(solid, 1.0, E, 0.0, RHO, node_mass_g=mass)
