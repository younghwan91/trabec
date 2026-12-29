"""The vibration of a finished design (`trabec.report.modes`) against closed forms."""

import math
from types import SimpleNamespace

import numpy as np
import pytest

from trabec.report import modes

PETG = SimpleNamespace(E0=1900.0, nu=0.0)
RHO = 1.27


def held_end(shape):
    fixed = np.zeros([n + 1 for n in shape], bool)
    fixed[0] = True
    return fixed


def test_a_held_beam_bends_as_the_textbook_says_and_nearer_with_half_the_cells():
    L, t, h = 120.0, 12.0, 3.0
    shape = (40, 4, 4)
    doc, shapes = modes.design_modes(np.ones(shape, bool), h, PETG, RHO, fixed=held_end(shape))
    c = math.sqrt(PETG.E0 / (RHO * 1e-9))
    euler = 1.8751**2 / (2 * math.pi) * c * (t / math.sqrt(12)) / L**2
    coarse, fine = doc["hz"][0], doc["hz_half_cells"][0]
    assert euler * 0.97 < fine < coarse < euler * 1.05
    assert doc["hz"][1] == pytest.approx(coarse, rel=1e-6)  # square section: a pair
    assert doc["design_g"] == pytest.approx(L * t * t * RHO * 1e-3) and doc["added_g"] == 0
    assert len(shapes) == modes.COUNT and doc["held"]


def test_a_mass_on_the_end_lowers_it_as_a_spring_and_a_mass():
    shape = (20, 2, 2)
    end = np.zeros([n + 1 for n in shape], bool)
    end[-1] = True
    doc, _ = modes.design_modes(np.ones(shape, bool), 2.0, PETG, RHO, fixed=held_end(shape),
                                masses=[(end, 500.0)])  # fmt: skip
    k = 3 * PETG.E0 * (4.0**4 / 12) / 40.0**3
    f = math.sqrt(k / ((500.0 + 0.24 * doc["design_g"]) * 1e-6)) / (2 * math.pi)
    assert doc["hz_half_cells"][0] == pytest.approx(f, rel=0.06) and doc["added_g"] == 500.0


def test_a_free_body_leaves_its_rigid_motions_out():
    doc, _ = modes.design_modes(np.ones((30, 3, 3), bool), 1.0, PETG, RHO)
    assert not doc["held"] and doc["hz"][0] > 100


def test_the_refined_mask_keeps_a_face_and_a_line():
    face = held_end((3, 2, 2))
    fine = modes.split_nodes(face, 2)
    assert fine[0].all() and not fine[1:].any() and fine.shape == (7, 5, 5)


def test_the_surface_is_closed_and_faces_out():
    design = np.ones((3, 2, 2), bool)
    design[2, 1, 1] = False
    shapes = np.random.default_rng(0).normal(size=(2, 3, 4, 3, 3))
    v, s, q = modes.surface(design, 2.0, (1.0, 0.0, 0.0), shapes)
    p = v[q]
    n = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
    volume = (p.mean(axis=1) * n).sum() / 3
    assert volume == pytest.approx(design.sum() * 8.0)
    edges = np.sort(np.stack([q, np.roll(q, -1, axis=1)], 2).reshape(-1, 2), axis=1)
    assert (np.unique(edges, axis=0, return_counts=True)[1] % 2 == 0).all()
    assert np.linalg.norm(s, axis=2).max(axis=1) == pytest.approx([1, 1])


def test_too_large_a_design_and_a_mass_in_the_air_are_refused(monkeypatch):
    design = np.ones((4, 2, 2), bool)
    design[3] = False
    end = np.zeros((5, 3, 3), bool)
    end[-1] = True
    with pytest.raises(ValueError, match="no material"):
        modes.design_modes(design, 1.0, PETG, RHO, fixed=held_end((4, 2, 2)), masses=[(end, 1.0)])
    monkeypatch.setattr(modes, "MAX_CELLS", 3)
    with pytest.raises(ValueError, match="at most 3"):
        modes.design_modes(design, 1.0, PETG, RHO)
