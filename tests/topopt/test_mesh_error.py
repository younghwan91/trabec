"""The mesh check of a finished 0/1 design: what it says, and when it says nothing."""

from pathlib import Path

import pytest
import torch

from trabec.examples import load_problem
from trabec.topopt import mesh_error as me
from trabec.topopt.optimize import evaluate_binary

ROOT = Path(__file__).resolve().parents[2]


def test_shrinking_increments_give_an_estimate_of_the_limit():
    j = me.judge([8.0, 9.0, 9.5], 8.0)  # 10 - 2 / 2^i
    assert j["status"] == "converging" and j["ratio"] == 0.5
    assert j["limit_estimate"] == pytest.approx(10.0)
    assert j["error"] == pytest.approx(-2.0) and j["error_relative"] == pytest.approx(-0.2)


@pytest.mark.parametrize("values", [[1.0, 1.1, 1.18], [1.0, 1.1, 1.0], [1.0, 1.0, 1.1]])
def test_other_increments_give_no_error_bar(values):
    j = me.judge(values, 1.0)
    assert j["status"] == "not mesh-converged" and "error" not in j


def test_two_meshes_or_solver_noise_are_no_verdict():
    assert me.judge([1.0, 1.1], 1.0)["status"].startswith("not assessed")
    assert me.judge([0.0, 1e-12, 0.0], 1.0)["status"] == "does not change with the mesh"


def test_contacts_count_only_lone_pairs():
    c = torch.zeros(3, 3, 3, dtype=torch.bool)
    c[0, 0, 0] = c[1, 1, 0] = True
    assert me.contacts(c) == {"edge": 1, "corner": 0}
    c[1, 0, 0] = True  # joined by a face now
    assert me.contacts(c) == {"edge": 0, "corner": 0}
    c = torch.zeros(3, 3, 3, dtype=torch.bool)
    c[0, 1, 0] = c[1, 0, 1] = True
    assert me.contacts(c) == {"edge": 0, "corner": 1}


@pytest.fixture(scope="module")
def beam():
    p = load_problem(ROOT / "problems" / "cantilever.yaml", h_mm=5.0)
    return p, torch.ones_like(p.domain.design)


def run(beam, **kw):
    p, full = beam
    return me.mesh_error(full, p.domain, p.basis, p.cases, p.settings, scales=[1.0, 1.0], **kw)


def test_the_first_mesh_is_the_reported_number_and_compliance_only_rises(beam):
    p, full = beam
    doc = run(beam)
    first = evaluate_binary(full, p.domain, p.basis, p.cases, p.settings, scales=[1.0, 1.0])
    assert doc["meshes"][0]["cases"] == first["cases"]
    assert [m["h_mm"] for m in doc["meshes"]] == [5.0, 2.5, 1.25]
    for case in doc["cases"].values():
        assert case["mean"]["increments"][0] > 0 and case["mean"]["increments"][1] > 0
    assert any("estimate" in line for line in me.headline(doc))


def test_a_mesh_that_would_not_fit_is_skipped_with_the_reason(beam):
    doc = run(beam, max_gb=1e-9)
    assert ["skipped" in m for m in doc["meshes"]] == [False, True, True]
    assert "GB" in doc["meshes"][1]["skipped"]
    doc = run(beam, max_seconds=1e-9)
    assert "would take" in doc["meshes"][1]["skipped"]
    assert all(q["values"] and "error" not in q for q in doc["overall"].values())


def test_a_failed_finer_solve_keeps_the_coarser_ones(beam, monkeypatch):
    def fails_when_fine(design, domain, *a, **kw):
        if domain.h_mm < 2:
            raise RuntimeError("missed the tolerance")
        return evaluate_binary(design, domain, *a, **kw)

    monkeypatch.setattr(me, "evaluate_binary", fails_when_fine)
    doc = run(beam)
    assert doc["meshes"][2]["skipped"] == "missed the tolerance"
    assert doc["cases"]["down"]["mean"]["status"].startswith("not assessed")
