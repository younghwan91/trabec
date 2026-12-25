"""tools/variance_ablation.py: the job list, the held-out metrics, the paired statistics, the
pre-registered verdicts, and one tiny run end to end."""

from __future__ import annotations

import importlib.util
import math
from pathlib import Path

import pytest
import torch

from trabec import cli
from trabec.examples import load_problem

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "variance_ablation", ROOT / "tools" / "variance_ablation.py"
)
va = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(va)


def test_jobs_cover_the_prereg_once_and_come_seed_by_seed():
    pre = va.load_prereg()
    order = pre["seeds"]["order"]
    jobs = va.jobs_of(pre["problems"], pre["arms"], order)
    keys = [j["key"] for j in jobs]
    assert len(keys) == len(set(keys)) == (1 + 4 * 2 + 1 + 4) * len(order)
    assert [j["seed"] for j in jobs] == sorted(j["seed"] for j in jobs)
    # the pilot shares neither its sigma nor its seeds with the evaluation
    assert all(pre["pilot"]["sigma_deg"] not in p["sigmas_deg"] for p in pre["problems"].values())
    assert not set(pre["pilot"]["seeds"]) & set(order)


def test_only_the_clock_ends_the_run(tmp_path):
    plan = {"order": [1, 2, 3, 4], "minimum": 2, "no_new_seed_after_s": 10}
    assert va.admit(1, 2, plan, [], 99)  # the minimum always runs
    assert va.admit(2, 3, plan, [], 9) and not va.admit(2, 3, plan, [], 10)
    (tmp_path / "designs").mkdir()
    (tmp_path / "designs" / "wall_bracket_k0_s30_r3.json").write_text("{}")
    started = va.seeds_started(plan["order"], tmp_path)
    assert started == [3]
    assert va.admit(2, 3, plan, started, 99) and not va.admit(3, 4, plan, started, 99)


def test_prereg_is_read_strictly(tmp_path):
    p = tmp_path / "prereg.yaml"
    p.write_text(va.PREREG.read_text() + "\nextra: 1\n")
    with pytest.raises(ValueError, match="extra"):
        va.load_prereg(p)


def test_metrics_match_the_exact_moments_and_the_cli_objective():
    cases = load_problem(ROOT / "problems/cantilever.yaml", h_mm=5, direction_sigma_deg=30).cases
    R = cases[0].mean.shape[0]
    A = torch.randn(R, R, generator=torch.Generator().manual_seed(0), dtype=torch.float64)
    G = A @ A.T
    scales = [2.0, 5.0]
    n, seed = 200_000, 1
    z = torch.randn(n, generator=torch.Generator().manual_seed(seed), dtype=torch.float64)
    m = va.metrics_of(G, cases, scales, z)
    for k in (1, 3):
        want = cli.objective_under(G, cases, k, cli.DISTRIBUTIONS["normal"], n, seed, scales)
        assert m[f"J{k}"] == pytest.approx(want, rel=1e-12)
    from trabec.topopt.robust import robust_objective

    exact = float(robust_objective(G, cases, 0.0, scales))
    assert m["mean"] == pytest.approx(exact, rel=0.01)
    assert m["cvar95"] > m["mean"] + m["std"]  # a tail beyond one std for this distribution


def test_paired_differences_are_relative_and_drop_unpaired_seeds():
    base = {0: 1.0, 1: 2.0, 2: 3.0, 3: 99.0}
    arm = {0: 0.9, 1: 1.7, 2: 2.8, 9: 5.0}
    c = va.paired(arm, base)
    assert c["pairs"] == 3 and c["seeds_lower"] == 3
    assert c["diff"] == pytest.approx(-0.1)
    assert c["ci95"][0] < c["diff"] < c["ci95"][1]
    assert c["run_to_run"] == pytest.approx(0.5)
    assert va.paired({0: 1.0}, base) == {"pairs": 1}


def test_holm():
    assert va.holm([0.01, 0.04, 0.03]) == pytest.approx([0.03, 0.06, 0.06])


@pytest.mark.parametrize(
    ("diff", "ci", "p", "pairs", "want"),
    [
        (-0.08, (-0.10, -0.06), 0.001, 10, "useful"),
        (-0.03, (-0.04, -0.02), 0.001, 10, "small"),
        (0.03, (0.02, 0.04), 0.001, 10, "worse"),
        (-0.01, (-0.03, 0.01), 0.5, 10, "null"),
        (-0.04, (-0.09, 0.01), 0.1, 10, "undecided"),
        (-0.08, (-0.10, -0.06), 0.001, 4, "undecided"),
    ],
)
def test_cell_verdict(diff, ci, p, pairs, want):
    c = {"diff": diff, "ci95": list(ci), "p_holm": p, "pairs": pairs}
    assert va.cell_verdict(c, margin=0.05, min_pairs=5) == want


def test_arm_verdict():
    assert va.arm_verdict(["useful"] * 2 + ["null"]) == "useful"
    assert va.arm_verdict(["useful"] * 2 + ["worse"]) == "mixed"
    assert va.arm_verdict(["null", "worse", "undecided"]) == "nothing useful here"
    assert va.arm_verdict(["null", "undecided", "undecided"]) == "mixed"


def test_run_refuses_an_uncommitted_prereg(tmp_path):
    (tmp_path / "prereg.yaml").write_text("x: 1\n")
    import subprocess

    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    with pytest.raises((RuntimeError, subprocess.CalledProcessError)):
        va.committed(tmp_path / "prereg.yaml")


def test_a_design_is_saved_counted_and_resumed(tmp_path, monkeypatch):
    """Two coarse steps: the design misses its stop rule, so it is kept, counted as unconverged
    and left out of the metrics; a second call loads it."""
    from trabec.topopt.optimize import OptConfig

    monkeypatch.setattr(cli, "_config", lambda args: OptConfig(max_iter=2))
    spec = {"file": "problems/cantilever.yaml", "h_mm": 5.0, "sigmas_deg": [30.0]}
    pre = va.load_prereg()
    pre.update(problems={"c": spec}, arms={"k0": pre["arms"]["k0"]})
    pre["contrasts"] = {"primary": [["k0", "k0"]], "secondary": []}
    pre["evaluation"]["samples"] = 100
    (job,) = va.jobs_of(pre["problems"], pre["arms"], [1])
    first = va.optimise(job, spec, pre["arms"]["k0"], 30.0, tmp_path)
    assert first["status"] in ("unconverged", "refused") and first["iterations"] == 2
    assert (tmp_path / "designs" / f"{job['key']}.pt").is_file()
    monkeypatch.setattr(cli, "_optimize", lambda *a, **k: pytest.fail("not resumed"))
    again = va.optimise(job, spec, pre["arms"]["k0"], 30.0, tmp_path)
    assert again["iterations"] == 2
    out = va.judge(pre, {job["key"]: first})
    assert out["counts"]["c"]["k0"][first["status"]] == 1 and out["designs"] == []
    assert out["verdicts"]["k0 - k0"]["cells"]["c s30"] == "undecided"
    assert math.isfinite(first["seconds_optimize"])


def test_figure_is_drawn_from_the_results_file(tmp_path):
    import json

    c = {"diff": -0.03, "ci95": [-0.05, -0.01]}
    contrasts = {n: {m: c for m, _ in va.FIGURE_METRICS} for n, *_ in va.FIGURE_ARMS}
    contrasts["k3 - k0"]["std"] = {"pairs": 2}  # too few pairs: no mark, no error
    doc = {"cells": {"wall_bracket s30": {"contrasts": contrasts}}}
    (tmp_path / "ablation.json").write_text(json.dumps(doc))
    assert va.main(["figure", "--results", str(tmp_path)]) == 0
    assert (tmp_path / "ablation.png").stat().st_size > 1000
