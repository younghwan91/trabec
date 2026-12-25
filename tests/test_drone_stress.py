"""tools/drone_stress.py: stresses are compared at equal mass only, on the recorded bodies, and a
split mesh keeps the load patches."""

import importlib.util
import json
from pathlib import Path

import pytest
import torch

from trabec.examples import load_problem
from trabec.problem.domain import node_coords
from trabec.problem.loads import resultants

ROOT = Path(__file__).resolve().parents[1]
RECORD = ROOT / "docs/results/p0/drone_h3_v3"
_spec = importlib.util.spec_from_file_location("drone_stress", ROOT / "tools" / "drone_stress.py")
drone_stress = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(drone_stress)


def result(vf: float, peak: float, p99: float = 1.0) -> dict:
    """The parts of an `evaluate_binary` result that the comparison reads."""
    c = {"mean": 2.0, "std": 0.5, "weight": 1.0}
    stress = {
        "sampled_peak": {"mean": peak, "std": 0.1, "p95": 1.1 * peak},
        "peak_away": {"value": peak},
        "percentiles": {"p99": p99, "p99.9": p99},
    }
    return {
        "cases": {"a": dict(c)},
        "overall": dict(c),
        "volume_fraction": vf,
        "stress": {"h_mm": 3.0, "cells": 10, "cases": {"a": stress}},
    }


def test_bodies_of_different_mass_are_refused():
    # the published mistake: step 0 (volume 0.164) against the final design (0.0818)
    with pytest.raises(ValueError, match="mass mismatch"):
        drone_stress.compare_stress(result(0.0818, 15.0), result(0.164, 8.0))
    with pytest.raises(ValueError, match="mass mismatch"):
        drone_stress.compare_stress(result(0.0818, 15.0), result(0.0830, 8.0))


def test_what_got_worse_is_listed():
    doc = drone_stress.compare_stress(result(0.08, 10.0, p99=3.0), result(0.08, 20.0, p99=2.0))
    assert doc["cases"]["a"]["ratio"]["sampled_peak_mean"] == pytest.approx(0.5)
    assert doc["higher_in_design"] == ["a: p99", "a: p99.9"]


def test_another_body_than_the_recorded_one_is_refused():
    record = result(0.08, 1.0)
    assert drone_stress.check_record(result(0.08, 9.0), record, "design") == 0.0
    other = result(0.08, 1.0)
    other["cases"]["a"]["std"] *= 1.001
    with pytest.raises(ValueError, match="misses the record"):
        drone_stress.check_record(other, record, "design")


def test_split_mesh_keeps_the_body_and_the_load_patches():
    path = ROOT / "problems" / "drone_frame.yaml"
    p = load_problem(path, h_mm=6.0)
    same, basis = drone_stress.split_loads(path, 6.0, 1)
    assert torch.equal(same.solid, p.domain.solid) and torch.equal(basis.F, p.basis.F)
    domain, fine = drone_stress.split_loads(path, 6.0, 2)
    assert domain.h_mm == 3.0 and domain.solid.sum() == 8 * p.domain.solid.sum()

    def patch(F, d):
        xyz = node_coords(d.design.shape, d.h_mm, d.origin_mm)
        on = F.ne(0).any(dim=0)
        return [(float(c[on].min()), float(c[on].max())) for c in xyz]

    for a, b in zip(p.basis.F, fine.F, strict=True):
        assert patch(a, p.domain) == patch(b, domain)
    coords = node_coords(domain.design.shape, 3.0, domain.origin_mm)
    total = resultants(fine.F, coords, torch.zeros(3, dtype=torch.float64))
    assert total.abs().max() < 1e-9  # still a free body in balance


def test_committed_comparison_is_at_equal_mass():
    doc = json.loads((RECORD / "stress_comparison.json").read_text())
    assert max(doc["compliance_deviation_from_record"].values()) <= drone_stress.RECORD_TOLERANCE
    for mesh in doc["meshes"]:
        assert mesh["cells"]["design"] == mesh["cells"]["reference"]
        assert mesh["mass_mismatch"] == 0.0
