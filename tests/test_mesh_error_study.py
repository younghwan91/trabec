"""tools/mesh_error_study.py: the judging, on made-up solves (nothing is solved here)."""

import importlib.util
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("mes", ROOT / "tools" / "mesh_error_study.py")
mes = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mes)

SEEDS = [2000, 2001, 2002, 2003]


def judged(k1_rise: float) -> dict:
    """Designs whose compliance is that of the arm, times 1.04 and 1.06 (k1: its own rise)."""
    pre = yaml.safe_load(mes.PREREG.read_text())
    problems = mes.va.load_prereg()["problems"]
    cases = {
        p: mes.cli._load(mes.va._args({**problems[p], "h_mm": 5.0}), direction_sigma_deg=30.0).cases
        for p in pre["designs"]["problems"]
    }
    docs = {}
    for p, cs in cases.items():
        n = len(cs[0].mean)
        for arm, s in pre["designs"]["arms"].items():
            for i, seed in enumerate(SEEDS):
                level = {"deterministic": 2.0, "k0": 1.2, "k1": 1.0}[arm] * (1 + 0.01 * i)
                end = k1_rise if arm == "k1" else 1.06
                meshes = []
                for k, f in ((1, 1.0), (2, 1 + (end - 1) * 2 / 3), (4, end)):
                    gram = [[level * f * (r == c) for c in range(n)] for r in range(n)]
                    meshes.append({"split": k, "gram": gram})
                key = mes.key_of(p, arm, s, seed)
                docs[key] = {
                    "key": key,
                    "meshes": meshes,
                    "scales": [1.0, 1.0],
                    "cells": 10,
                    "contacts": {"edge": i, "corner": 0},
                    "faces_per_cell": 2.0,
                }
    return mes.judge(pre, docs, SEEDS, cases)


def test_an_advantage_that_halves_does_not_survive():
    kept, lost = judged(1.06), judged(1.7)
    assert kept["survives_on_both_parts"] and not lost["survives_on_both_parts"]
    part = kept["parts"]["cantilever"]
    assert part["advantage"]["k1 - deterministic"]["1"]["diff"] == pytest.approx(-0.5)
    assert part["change"]["k1 - deterministic"]["4"]["diff"] == pytest.approx(-0.0, abs=1e-9)
    assert part["convergence"]["k1"]["mean"] == {
        "not_converged": 0, "of": 4, "ratios": pytest.approx([0.5] * 4)
    }  # fmt: skip


def test_ranks_are_compared_within_groups_only():
    # y rises with x inside each group, while the group with the larger x has the smaller y
    r = mes.within_group_spearman(
        [[(i, i) for i in range(6)], [(100 + i, i - 100) for i in range(6)]]
    )
    assert r["rho"] == pytest.approx(1.0) and r["p"] < 0.01
    assert mes.within_group_spearman([[(1, 2), (1, 3)]])["rho"] is None
