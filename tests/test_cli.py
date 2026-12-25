"""The `trabec p0` command line: run, q4 and profile on the cantilever (small grids, few steps)."""

import json
import math
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import torch

from trabec import cli
from trabec.examples import load_problem
from trabec.problem.spec import Case, direction_case
from trabec.topopt.robust import case_moments

ROOT = Path(__file__).resolve().parents[1]
CANTILEVER = ROOT / "problems" / "cantilever.yaml"
RUN_OUTPUTS = {
    "x.pt",
    "rho.pt",
    "history.json",
    "design.stl",
    "design.png",
    "scene.json",
    "session.pt",
    "check.json",
    "final.json",
    "runtime.json",
}
COARSE = ["--h", "5"]  # cantilever 12 x 4 x 4 cells


def _json(path: Path) -> dict:
    return json.loads(path.read_text())


# pure helpers


def test_profile_ceiling_formula():
    p = cli.profile_from_history(
        [{"seconds": {"solve": 8, "sensitivity": 1, "density": 0.5, "update": 0.5}}]
    )
    assert p["solve_share"] == pytest.approx(0.8)
    assert p["ceiling"]["0.2"] == pytest.approx(1 / (1 - 0.8 * 0.8))
    assert p["ceiling"]["0"] == pytest.approx(1 / (1 - 0.8))
    assert p["ceiling"]["0.25"] == pytest.approx(1 / (1 - 0.8 * 0.75))


def test_profile_averages_steps_and_counters():
    rows = [
        {"seconds": {"solve": 3.0, "update": 1.0}, "info": {"iters_sum": 10, "tol": 0.01}},
        {"seconds": {"solve": 1.0, "update": 1.0}, "info": {"iters_sum": 20, "tol": 0.01}},
    ]
    p = cli.profile_from_history(rows)
    assert p["steps"] == 2
    assert p["seconds_per_step"] == {"solve": 2.0, "update": 1.0}
    assert p["solve_share"] == pytest.approx(2.0 / 3.0)
    assert p["counters_per_step"] == {"iters_sum": 15.0}
    with pytest.raises(ValueError):
        cli.profile_from_history([])


def test_q4_verdict_rule():
    assert cli.q4_verdict(iou=0.85, gain=0.06, scatter=0.02) is True
    assert cli.q4_verdict(iou=0.95, gain=0.06, scatter=0.02) is False
    assert cli.q4_verdict(iou=0.85, gain=0.03, scatter=0.02) is False


def _direction_cases() -> list[Case]:
    fixed = Case(
        "fixed",
        torch.tensor([0.0, -2.0], dtype=torch.float64),
        torch.zeros(2, 2, dtype=torch.float64),
        0.5,
    )
    return [fixed, direction_case("dir", 2, 0, 1, 3.0, -math.pi / 2, math.radians(30), 2.0)]


def test_sampled_objective_matches_the_analytic_moments():
    G = torch.tensor([[2.0, 0.3], [0.3, 0.7]], dtype=torch.float64)
    cases, k = _direction_cases(), 1.5
    sampled = cli.objective_under(G, cases, k, cli.Distribution("normal"), 200_000, seed=0)
    want = 0.0
    for c in cases:
        mean, var = case_moments(G, c)
        want += c.weight * (float(mean) + k * float(var.sqrt()))
    assert sampled == pytest.approx(want, rel=2e-3)
    # same seed, same angles; the worst direction on the band bounds the band's mean
    assert cli.objective_under(G, cases, k, cli.Distribution("normal"), 500, 3) == pytest.approx(
        cli.objective_under(G.clone(), cases, k, cli.Distribution("normal"), 500, 3), abs=0.0
    )
    worst = cli.objective_under(G, cases, 0.0, cli.Distribution("worst", 2.0), 0, seed=0)
    uniform = cli.objective_under(G, cases, 0.0, cli.Distribution("uniform", 2.0), 5000, seed=0)
    assert worst >= uniform


def test_objective_divides_each_case_by_its_scale():
    G = torch.tensor([[2.0, 0.3], [0.3, 0.7]], dtype=torch.float64)
    cases, normal = _direction_cases(), cli.Distribution("normal")

    def J(scales):
        return cli.objective_under(G, cases, 1.5, normal, 500, 3, scales)

    assert J([1.0, 1.0]) == pytest.approx(J(None), abs=0.0)
    assert J([2.0, 2.0]) == pytest.approx(J(None) / 2)
    # the terms add: halving one case at a time removes half of that case's term
    assert J([2.0, 1.0]) + J([1.0, 2.0]) == pytest.approx(1.5 * J(None))
    assert J([2.0, 1.0]) != pytest.approx(J([1.0, 2.0]))  # the scales follow the case order
    for bad in ([1.0], [1.0, 0.0], [1.0, math.inf]):
        with pytest.raises(ValueError, match="scale"):
            J(bad)


def test_objective_needs_a_direction_case():
    G = torch.eye(2, dtype=torch.float64)
    with pytest.raises(ValueError, match="direction"):
        cli.objective_under(G, _direction_cases()[:1], 1.0, cli.Distribution("normal"), 10, 0)


def test_three_direction_cases():
    cases = _direction_cases()
    out = cli.three_direction_cases(cases)
    assert out[0] is cases[0]
    d = cases[1].direction
    assert [c.weight for c in out[1:]] == pytest.approx([2.0 / 3] * 3)
    for c, t in zip(out[1:], (d.theta0 - d.sigma, d.theta0, d.theta0 + d.sigma), strict=True):
        assert c.direction is None and not c.cov.any()
        assert torch.allclose(c.mean, 3.0 * torch.tensor([math.cos(t), math.sin(t)]).double())


def test_iou_counts_design_cells_only():
    design = torch.tensor([True, True, True, False])
    a = torch.tensor([True, True, False, True])
    b = torch.tensor([True, False, False, True])
    assert cli.iou(a, b, design) == pytest.approx(1 / 2)
    assert cli.iou(a, a, design) == 1.0


def test_gain_and_scatter():
    out = cli.q4_gain_and_scatter([100.0, 102.0, 98.0], [80.0, 81.0, 79.0])
    assert out["gain"] == pytest.approx(0.2)
    assert out["scatter"] == pytest.approx(2.0 / 100.0)  # the larger stdev, over mean J_det


def test_objective_needs_the_direction_loads_solved():
    G = torch.tensor([[2.0, 0.0], [0.0, 0.0]], dtype=torch.float64)  # load 1 not solved
    with pytest.raises(ValueError, match="no solution"):
        cli.objective_under(G, _direction_cases(), 1.0, cli.Distribution("normal"), 10, 0)


# commands


@pytest.fixture
def full_material(monkeypatch):
    """binarize to every design and solid cell: always connected, cheap and deterministic."""
    from trabec.topopt import optimize as opt

    monkeypatch.setattr(opt, "binarize", lambda rho, domain, vf: domain.design | domain.solid)


def _summary(capsys) -> dict:
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def test_run_writes_all_outputs(tmp_path, capsys):
    out = tmp_path / "run"
    argv = ["p0", "run", str(CANTILEVER), "--out", str(out), "--max-iter", "5", "--threads", "1"]
    argv += ["--cut", "plain"]
    code = cli.main(argv)
    assert {p.name for p in out.iterdir()} == RUN_OUTPUTS  # nothing reference-related
    check = _json(out / "check.json")
    assert isinstance(check["ok"], bool)
    hist = _json(out / "history.json")
    assert 1 <= len(hist["rows"]) <= 5
    assert hist["options"]["max_iter"] == 5 and hist["options"]["init"] == "uniform"
    for key in ("precond", "dtype", "device", "threads", "h_mm"):
        assert key in hist["options"]
    assert hist["runtime"]["threads"] >= 1
    final = _json(out / "final.json")
    # deterministic (one thread): after five steps the plain 0/1 cut does not connect the tip
    assert code == cli.EXIT_REFUSED and final["refused"] is True
    assert check["refused"].items() <= final.items() and "connect" in final["reason"]
    assert check["cut"] == {"cut": "plain"} and hist["options"]["cut"] == "plain"
    rt = _json(out / "runtime.json")
    assert rt["runtime"] == hist["runtime"] and rt["seconds"]["total"] > 0
    assert torch.load(out / "x.pt").shape == torch.load(out / "rho.pt").shape
    summary = _summary(capsys)
    assert summary["command"] == "run" and summary["check_ok"] == check["ok"]
    assert summary["runtime"] == hist["runtime"] and summary["options"] == hist["options"]


def test_run_refuses_a_join_beyond_the_cap(tmp_path, capsys):
    """The same five steps with `--cut connect`: joining the tip needs a member of 8 grey cells,
    more than the cap ceil(radius / h) = 3, so the cut is refused by "cut" with the numbers, never
    trimmed, and every output carries the supplementary label."""
    out = tmp_path / "run"
    code = cli.main(["p0", "run", str(CANTILEVER), "--out", str(out), "--max-iter", "5",
                     "--cut", "connect"])  # fmt: skip
    check, final = _json(out / "check.json"), _json(out / "final.json")
    assert code == cli.EXIT_REFUSED and final["refused"] is True and final["by"] == "cut"
    assert "more than the cap of 3" in final["reason"] and check["refused"]["by"] == "cut"
    assert check["cut"]["limits"]["max_join_cells"] == 3 and check["cut"]["max_join_added"] > 3
    assert final["supplementary"] is True and final["repaired_designs"] == 0
    summary = _summary(capsys)
    assert summary["supplementary"] is True and summary["options"]["cut"] == "connect"
    assert cli.SUPPLEMENTARY in summary["status"] and "not a result" in summary["status"]


def test_run_labels_a_joined_cut_supplementary(tmp_path, monkeypatch, capsys):
    """A run whose cut was joined says so wherever its numbers are read: final.json, the summary
    and the status line (design.png gets the same in English)."""
    from trabec.topopt import cut as cut_mod

    def joined(design, rho, domain, basis, used=None, **caps):
        record = {"cut": "connect", "plain_connected": False, "joined": 1, "added_cells": 3,
                  "dropped_cells": 3, "extra_cells": 0, "added": [], "dropped": [],
                  "refused": None}  # fmt: skip
        return domain.design | domain.solid, record

    monkeypatch.setattr(cut_mod, "connect_cut", joined)
    out = tmp_path / "run"
    code = cli.main(["p0", "run", str(CANTILEVER), "--out", str(out), "--max-iter", "1",
                     *COARSE, "--cut", "connect"])  # fmt: skip
    final = _json(out / "final.json")
    assert code == cli.EXIT_OK and final["supplementary"] is True
    assert final["repaired_designs"] == 1 and cli.SUPPLEMENTARY in final["status"]
    summary = _summary(capsys)
    assert summary["repaired_designs"] == 1
    assert summary["status"].endswith(
        f"{cli.SUPPLEMENTARY}: 0/1 cut joined (+3/-3 cells, connect_cut)"
    )
    assert _json(out / "runtime.json")["status"] == summary["status"]


def test_run_writes_a_scene_that_round_trips(tmp_path, capsys):
    """scene.json holds SceneSpec.to_json() of the problem's conditions, tagged for the viewer."""
    from trabec.viz.scene import SceneSpec, scene_from_problem

    out = tmp_path / "run"
    cli.main(["p0", "run", str(CANTILEVER), "--out", str(out), "--max-iter", "1", *COARSE])
    assert _summary(capsys)["scene"] == "written"
    doc = json.loads((out / "scene.json").read_text())  # strict JSON: no NaN
    assert doc["schema"] == "trabec-scene-view/1"
    assert doc["units"] == {"length": "mm", "force": "N"}
    back = SceneSpec.from_json(doc)
    assert back.to_json() == {k: v for k, v in doc.items() if k not in ("schema", "units")}
    want = scene_from_problem(load_problem(CANTILEVER, h_mm=5.0))
    assert back.loads == want.loads and back.supports == want.supports
    assert back.grid == want.grid and back.cases == ("down", "swing")
    np.testing.assert_array_equal(back.solid, want.solid)
    assert any(g.band_deg is not None for g in back.loads)  # the swing case's direction band


@pytest.mark.parametrize("fail", ["scene", "nan"])
def test_a_scene_failure_never_costs_the_run(tmp_path, monkeypatch, capsys, fail):
    """scene.json is a view-only side file: if building or encoding it fails, every other output
    is still written, the exit code is the run's own and the summary says why there is no scene."""
    import trabec.viz.scene as scene_mod

    common = ["--max-iter", "1", *COARSE]
    ref = tmp_path / "ref"
    want_code = cli.main(["p0", "run", str(CANTILEVER), "--out", str(ref), *common])
    capsys.readouterr()
    if fail == "scene":

        def boom(problem, cases=None):
            raise RuntimeError("no scene for this problem kind")

        monkeypatch.setattr(scene_mod, "scene_from_problem", boom)
        why = "RuntimeError: no scene for this problem kind"
    else:  # a NaN in the record: strict JSON refuses it
        real = scene_mod.SceneSpec.to_json
        monkeypatch.setattr(
            scene_mod.SceneSpec, "to_json", lambda self: {**real(self), "k": math.nan}
        )
        why = "ValueError"
    out = tmp_path / "run"
    out.mkdir()
    (out / "scene.json").write_text("{}")  # left from an earlier run: must not survive
    code = cli.main(["p0", "run", str(CANTILEVER), "--out", str(out), *common])
    captured = capsys.readouterr()
    assert code == want_code
    assert {p.name for p in out.iterdir()} == RUN_OUTPUTS - {"scene.json"}
    summary = json.loads(captured.out.strip().splitlines()[-1])
    assert summary["scene"].startswith("unavailable: " + why)
    assert "scene.json skipped" in captured.err

    def timeless(final: dict) -> dict:  # the solve's wall seconds differ between two calls
        return {**final, "solver": {**final.get("solver", {}), "seconds": None}}

    assert timeless(_json(ref / "final.json")) == timeless(_json(out / "final.json"))


def test_run_reports_a_refused_design(tmp_path, monkeypatch, capsys):
    from trabec.topopt import optimize as opt

    # binarize to the solid cells alone: root and tip, nothing between them
    monkeypatch.setattr(opt, "binarize", lambda rho, domain, vf: domain.solid.clone())
    out = tmp_path / "run"
    code = cli.main(["p0", "run", str(CANTILEVER), "--out", str(out), "--max-iter", "1", *COARSE,
                     "--cut", "plain"])  # fmt: skip
    assert code == cli.EXIT_REFUSED
    final = _json(out / "final.json")
    assert final["refused"] is True and final["by"] == "evaluate_binary" and final["reason"]
    assert _json(out / "check.json")["refused"].items() <= final.items()
    assert "refused" in capsys.readouterr().err


def test_run_has_no_escape_hatch_for_disconnected_designs():
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["p0", "run", "x.yaml", "--out", "o", "--allow-disconnected"])


def test_run_starts_from_a_saved_design(tmp_path, full_material):
    first, second = tmp_path / "a", tmp_path / "b"
    common = ["--max-iter", "1", *COARSE]
    assert cli.main(["p0", "run", str(CANTILEVER), "--out", str(first), *common]) == 0
    init = first / "x.pt"
    assert cli.main(["p0", "run", str(CANTILEVER), "--out", str(second), "--init", str(init),
                     *common]) == 0  # fmt: skip
    assert _json(second / "history.json")["options"]["init"] == str(init)
    final, check = _json(second / "final.json"), _json(second / "check.json")
    assert final["overall"]["J"] > 0 and final["void"] == "removed"
    assert check["removed"]["floating_cells_removed"] == final["floating_cells_removed"] == 0


def test_init_reference_needs_a_reference(tmp_path, capsys):
    out = tmp_path / "run"
    code = cli.main(["p0", "run", str(CANTILEVER), "--out", str(out), "--init", "reference"])
    assert code == cli.EXIT_USAGE
    assert "reference" in capsys.readouterr().err
    assert not out.exists() or not any(out.iterdir())


def _core(domain):
    """A straight 2 x 2-cell core along x through the coarse cantilever plus its solid cells:
    connects the fixed root to the tip pad, a quarter of the design cells."""
    layout = domain.solid.clone()
    layout[:, 1:3, 1:3] = True
    return layout & (domain.design | domain.solid)


@pytest.fixture
def with_reference(monkeypatch):
    """The cantilever with `_core` as its reference design (and a credit line), and binarize
    returning that same layout, so the comparison is the reference against itself."""
    import dataclasses

    from trabec.topopt import optimize as opt

    load = cli._load

    def loaded(args, **overrides):
        p = load(args, **overrides)
        return dataclasses.replace(
            p, reference=lambda vf, d=p.domain: _core(d), credits=("outline credit line",)
        )

    monkeypatch.setattr(cli, "_load", loaded)
    monkeypatch.setattr(opt, "binarize", lambda rho, domain, vf: _core(domain))


def test_run_from_the_reference_compares_at_its_volume_fraction(tmp_path, with_reference, capsys):
    from trabec.problem.reference import design_volume_fraction

    out = tmp_path / "run"
    code = cli.main(["p0", "run", str(CANTILEVER), "--out", str(out), "--init", "reference",
                     "--max-iter", "2", "--density-g-cm3", "1.27", *COARSE])  # fmt: skip
    assert code == cli.EXIT_OK
    names = {p.name for p in out.iterdir()}
    assert names == RUN_OUTPUTS | {
        "reference.json", "reference.stl", "reference.png", "comparison.json", "comparison.png"
    }  # fmt: skip
    domain = load_problem(CANTILEVER, h_mm=5.0).domain
    vf_ref = design_volume_fraction(_core(domain), domain)
    options = _json(out / "history.json")["options"]
    assert options["init"] == "reference" and options["volume_fraction_file"] == 0.3
    assert options["volume_fraction"] == pytest.approx(vf_ref) and vf_ref != 0.3
    assert _json(out / "history.json")["settings"]["volume_fraction"] == pytest.approx(vf_ref)
    cmp, ref = _json(out / "comparison.json"), _json(out / "reference.json")
    assert ref["void"] == "removed" and ref["volume_fraction"] == pytest.approx(vf_ref)
    assert ref["scales"] == _json(out / "final.json")["scales"]  # same scales on both sides
    assert cmp["overall"]["gain"] == pytest.approx(0.0) and cmp["equal_mass"] is True
    for case in cmp["cases"].values():
        assert case["gain"] == pytest.approx(0.0)
        assert case["optimised"]["std"] == pytest.approx(case["reference"]["std"])
    n_cells = int(_core(domain).sum())
    volume = n_cells * 5.0**3
    assert cmp["material_volume_mm3"]["reference"] == pytest.approx(volume)
    assert cmp["mass_g"]["optimised"] == pytest.approx(volume * 1.27e-3)
    assert cmp["credits"] == ["outline credit line"]
    ovv = cmp["optimised_J_opt_vs_void_removed"]
    assert ovv["J_void_removed"] == _json(out / "final.json")["overall"]["J"]
    assert ovv["J_opt_last"] == _json(out / "history.json")["rows"][-1]["J"]
    summary = _summary(capsys)
    assert summary["gain_overall"] == pytest.approx(0.0) and summary["equal_mass"] is True


def test_run_refuses_a_comparison_at_unequal_mass(tmp_path, with_reference, monkeypatch, capsys):
    from trabec.topopt import optimize as opt

    def heavier(rho, domain, vf):  # the reference's core plus a second, connected core
        layout = _core(domain)
        layout[:, 1:3, 0] = True
        return layout & (domain.design | domain.solid)

    monkeypatch.setattr(opt, "binarize", heavier)
    out = tmp_path / "run"
    code = cli.main(["p0", "run", str(CANTILEVER), "--out", str(out), "--init", "reference",
                     "--max-iter", "1", *COARSE])  # fmt: skip
    assert code == cli.EXIT_REFUSED
    cmp = _json(out / "comparison.json")
    assert cmp["refused"] is True and cmp["by"] == "equal_mass" and cmp["mass_mismatch"] > 0.01
    assert not any("gain" in k for k in cmp) and "overall" not in cmp and "cases" not in cmp
    captured = capsys.readouterr()
    assert "no equal-mass comparison" in captured.err
    summary = json.loads(captured.out.strip().splitlines()[-1])
    assert "gain_overall" not in summary and summary["comparison_refused"]


def test_run_checkpoints_and_stops_on_wall_time(tmp_path, full_material, monkeypatch):
    written = []
    write = cli._write

    def spy(path, data):
        if path.name == "history.json":
            written.append((len(data["rows"]), data["result"]["stopped_by"]))
        write(path, data)

    monkeypatch.setattr(cli, "_write", spy)
    out = tmp_path / "run"
    args = ["p0", "run", str(CANTILEVER), "--out", str(out), *COARSE]
    assert cli.main([*args, "--max-iter", "3", "--checkpoint-every", "1"]) == 0
    assert written == [(1, "running"), (2, "running"), (3, "running"), (3, "max_iter")]
    written.clear()
    assert cli.main([*args, "--max-iter", "3", "--max-seconds", "1e-9"]) == 0
    assert written == [(1, "max_seconds")]  # stopped after the first step; checkpoints at 25
    assert _json(out / "runtime.json")["options"]["max_seconds"] == 1e-9
    assert cli.main([*args, "--checkpoint-every", "-1"]) == cli.EXIT_USAGE


def test_run_live_writes_frames_while_it_optimises(tmp_path, full_material, monkeypatch, capsys):
    """--live: live/ holds the latest frame (density of the run's own last step), every step's
    scalars and the conditions; without --live there is no live/ (test_run_writes_all_outputs)."""
    from trabec.viz import live

    seen = []
    step = live.LiveWriter.step

    def spy(self, row, rho):
        seen.append(row["iteration"])  # called from the run's own per-step callback
        return step(self, row, rho)

    monkeypatch.setattr(live.LiveWriter, "step", spy)
    out = tmp_path / "run"
    args = ["p0", "run", str(CANTILEVER), "--out", str(out), *COARSE, "--max-iter", "4"]
    assert cli.main([*args, "--live"]) == cli.EXIT_OK
    assert seen == [0, 1, 2, 3]
    d = out / live.LIVE_DIR
    frame = _json(d / live.FRAME)
    assert frame["step"] == 3 and frame["final"] is True and frame["is_result"] is False
    assert frame["grid"] == {"shape": [12, 4, 4], "h_mm": 5.0, "origin_mm": [0.0, 0.0, 0.0]}
    rows = _json(out / "history.json")["rows"]
    steps = [json.loads(s) for s in (d / live.STEPS).read_text().splitlines()]
    assert [s["step"] for s in steps] == [0, 1, 2, 3]
    assert [s["J"] for s in steps] == [r["J"] for r in rows]
    np.testing.assert_allclose(live.read_rho(d), torch.load(out / "rho.pt").numpy(), atol=0.5 / 255)
    assert _json(d / "scene.json") == _json(out / "scene.json")
    summary = _summary(capsys)
    assert summary["options"]["live"] is True


def test_run_resumes_a_cut_off_optimisation(tmp_path, full_material, capsys):
    """--resume continues <out>/session.pt: calls cut off by --max-seconds add up to one run of
    --max-iter steps (rows numbered on), and a call under other conditions, or with nothing to
    continue, is a usage error."""
    out = tmp_path / "run"
    args = ["p0", "run", str(CANTILEVER), "--out", str(out), *COARSE, "--max-iter", "4"]
    assert cli.main([*args, "--resume"]) == cli.EXIT_USAGE  # no session.pt yet
    assert cli.main([*args, "--max-seconds", "1e-9"]) == cli.EXIT_OK
    assert _summary(capsys)["stopped_by"] == "max_seconds"
    for n in (2, 3):
        assert cli.main([*args, "--max-seconds", "1e-9", "--resume"]) == cli.EXIT_OK
        assert _summary(capsys)["iterations"] == n
    assert cli.main([*args, "--resume"]) == cli.EXIT_OK
    summary = _summary(capsys)
    assert summary["stopped_by"] == "max_iter" and summary["iterations"] == 4
    assert summary["options"]["resumed_at_iteration"] == 3
    rows = _json(out / "history.json")["rows"]
    assert [r["iteration"] for r in rows] == [0, 1, 2, 3]
    assert len({r["J0"] for r in rows}) == 1  # one objective scale across the calls
    assert cli.main([*args, "--resume", "--precond", "jacobi"]) == cli.EXIT_USAGE
    # from another folder (an earlier call's returned outputs) into a new --out
    other = tmp_path / "next"
    moved = ["p0", "run", str(CANTILEVER), "--out", str(other), *COARSE, "--max-iter", "4"]
    assert cli.main([*moved, "--resume", str(out)]) == cli.EXIT_OK
    assert _json(other / "history.json")["rows"] == rows  # converged-or-done: nothing to add
    assert cli.main([*moved[:-1], "3", "--resume", str(out / "session.pt")]) == cli.EXIT_USAGE
    saved = torch.load(out / "session.pt", weights_only=True)  # plain tensors and values
    assert set(saved) == {"conditions", "state", "scales", "optimize_seconds", "run_id"}
    (out / "bad.pt").write_bytes(b"not a session")
    assert cli.main([*args, "--resume", str(out / "bad.pt")]) == cli.EXIT_USAGE


def test_run_keeps_the_relaxed_schedule_across_a_resume(tmp_path, full_material, capsys):
    """--tol-schedule relaxed reaches the solver (step 21 still solves at 1e-2, the default
    schedule at 1e-5), is recorded with its numbers, and a resumed call must ask for it again."""
    out = tmp_path / "run"
    base = ["p0", "run", str(CANTILEVER), "--out", str(out), *COARSE]
    args = [*base, "--tol-schedule", "relaxed"]
    assert cli.main([*args, "--max-iter", "2"]) == cli.EXIT_OK
    assert cli.main([*base, "--max-iter", "22", "--resume"]) == cli.EXIT_USAGE
    assert "tol_schedule" in capsys.readouterr().err
    assert cli.main([*args, "--max-iter", "22", "--resume"]) == cli.EXIT_OK
    doc = _json(out / "history.json")
    assert doc["rows"][21]["info"]["tol"] == 1e-2
    assert doc["options"]["tol_schedule"] == {
        "name": "relaxed", "steps": [[0, 1e-2], [120, 1e-3]], "stop_tol": 1e-5}  # fmt: skip
    plain = tmp_path / "plain"
    assert cli.main([*base[:3], "--out", str(plain), *COARSE, "--max-iter", "22"]) == cli.EXIT_OK
    doc = _json(plain / "history.json")
    assert doc["rows"][21]["info"]["tol"] == 1e-5
    assert doc["options"]["tol_schedule"]["name"] == "default"


def test_a_resumed_call_uses_the_saved_scales(tmp_path, full_material, capsys):
    """The per-case scales come from session.pt, not recomputed: with the saved scales doubled,
    the resumed step's J (a sum over cases divided by their scales) is exactly half."""
    rows = {}
    for name, factor in (("plain", 1.0), ("doubled", 2.0)):
        out = tmp_path / name
        args = ["p0", "run", str(CANTILEVER), "--out", str(out), *COARSE, "--max-iter", "2"]
        assert cli.main([*args, "--max-seconds", "1e-9"]) == cli.EXIT_OK
        saved = torch.load(out / "session.pt", weights_only=True)
        saved["scales"] = saved["scales"] * factor
        torch.save(saved, out / "session.pt")
        assert cli.main([*args, "--resume"]) == cli.EXIT_OK
        rows[name] = _json(out / "history.json")["rows"]
    capsys.readouterr()
    assert rows["doubled"][0]["J"] == rows["plain"][0]["J"]  # the first call's row, as saved
    assert rows["doubled"][1]["J"] == pytest.approx(rows["plain"][1]["J"] / 2, rel=1e-12)


def _untimed(obj):
    """`obj` without its wall-time fields (keys starting with "seconds"), at any depth."""
    if isinstance(obj, dict):
        return {k: _untimed(v) for k, v in obj.items() if not k.startswith("seconds")}
    if isinstance(obj, list):
        return [_untimed(v) for v in obj]
    return obj


def test_resume_may_raise_max_iter(tmp_path, full_material, capsys):
    """--max-iter is a bound only, so a resumed call may change it (to no fewer steps than were
    saved): calls stopped at max_iter 1, 2 and 3 and resumed with --max-iter 6 are bit for bit
    the run of max_iter 6 cut off after each of its first 3 steps and resumed (the same cold
    restarts), and the record names every change. Lowering it below the saved step, or changing
    anything else with it, is still a usage error."""
    base = ["p0", "run", str(CANTILEVER), *COARSE]
    ok = (cli.EXIT_OK, cli.EXIT_REFUSED)  # the tiny run's 0/1 cut may be refused; not tested here
    raised = tmp_path / "raised"
    assert cli.main([*base, "--out", str(raised), "--max-iter", "1"]) in ok
    for n in (2, 3):
        assert cli.main([*base, "--out", str(raised), "--max-iter", str(n), "--resume"]) in ok
        assert _summary(capsys)["stopped_by"] == "max_iter"
    assert cli.main([*base, "--out", str(raised), "--max-iter", "2", "--resume"]) == cli.EXIT_USAGE
    assert "saved at step 3" in capsys.readouterr().err
    assert cli.main([*base, "--out", str(raised), "--max-iter", "6", "--resume", "--precond",
                     "jacobi"]) == cli.EXIT_USAGE  # fmt: skip
    assert "options.precond" in capsys.readouterr().err
    assert cli.main([*base, "--out", str(raised), "--max-iter", "6", "--resume"]) in ok
    summary = _summary(capsys)
    assert summary["iterations"] == 6 and summary["options"]["max_iter"] == 6
    changes = [{"at_iteration": n, "from": n, "to": to} for n, to in ((1, 2), (2, 3), (3, 6))]
    assert summary["options"]["max_iter_changes"] == changes
    hist = _json(raised / "history.json")
    assert hist["options"]["max_iter_changes"] == changes and hist["config"]["max_iter"] == 6
    # a later resume under the new bound keeps the record of the changes
    assert cli.main([*base, "--out", str(raised), "--max-iter", "6", "--resume"]) in ok
    assert _summary(capsys)["options"]["max_iter_changes"] == changes

    cut = tmp_path / "cut"  # max_iter 6 throughout, cut off after each of the first 3 steps
    for i in range(3):
        resume = ["--resume"] if i else []
        assert cli.main([*base, "--out", str(cut), "--max-iter", "6", "--max-seconds", "1e-9",
                         *resume]) in ok  # fmt: skip
    assert cli.main([*base, "--out", str(cut), "--max-iter", "6", "--resume"]) in ok
    assert "max_iter_changes" not in _summary(capsys)["options"]
    assert torch.equal(torch.load(raised / "x.pt"), torch.load(cut / "x.pt"))
    rows = _json(raised / "history.json")["rows"]
    assert _untimed(rows) == _untimed(_json(cut / "history.json")["rows"])
    # and, to the solver tolerance (the resumed solve starts cold), the uninterrupted run
    full = tmp_path / "full"
    assert cli.main([*base, "--out", str(full), "--max-iter", "6"]) in ok
    capsys.readouterr()
    torch.testing.assert_close(torch.load(raised / "x.pt"), torch.load(full / "x.pt"),
                               rtol=0, atol=1e-6)  # fmt: skip


def test_a_resumed_call_times_its_own_steps(tmp_path, full_material, capsys):
    """runtime.json after --resume: seconds_per_step is this call's optimisation time over this
    call's steps, on the scale of a fresh run's; the run's totals (steps and optimisation seconds
    of every call, from session.pt) are recorded separately."""
    out = tmp_path / "run"
    args = ["p0", "run", str(CANTILEVER), "--out", str(out), *COARSE, "--max-iter", "8"]
    assert cli.main(args) == cli.EXIT_OK
    capsys.readouterr()
    fresh = _json(out / "runtime.json")
    assert fresh["iterations_this_call"] == fresh["iterations"] == 8
    assert fresh["seconds_per_step"] == fresh["seconds"]["optimize"] / 8
    cut = tmp_path / "cut"
    cut_args = [*args[:4], str(cut), *args[5:-1], "9", "--max-seconds", "1e-9"]
    for _ in range(8):  # 8 one-step calls, the last one resumed at step 7
        assert cli.main([*cut_args, *(["--resume"] if (cut / "session.pt").exists() else [])]) == 0
    capsys.readouterr()
    last = _json(cut / "runtime.json")
    assert last["iterations"] == 8 and last["iterations_this_call"] == 1
    assert last["seconds_per_step"] == last["seconds"]["optimize"]
    # dividing by all 8 steps would put it near 1/8 of the fresh scale
    assert last["seconds_per_step"] > 0.4 * fresh["seconds_per_step"]
    assert last["optimize_seconds_total"] > 4 * last["seconds"]["optimize"]
    assert last["seconds_per_step_total"] == last["optimize_seconds_total"] / 8


def test_figures_label_an_unconverged_or_refused_design(tmp_path, full_material, monkeypatch):
    """design.png and comparison.png carry the run's status: a design that did not converge, or
    whose 0/1 cut was refused, is marked "not a result" in the title (and the panel label)."""
    import trabec.report.export as export

    titles = {}
    monkeypatch.setattr(export, "render", lambda mesh, path, title="", footer="": titles.update(
        {Path(path).name: title}))  # fmt: skip
    out = tmp_path / "run"
    args = ["p0", "run", str(CANTILEVER), "--out", str(out), *COARSE]
    assert cli.main([*args, "--max-iter", "2"]) == cli.EXIT_OK
    assert "2 steps, not converged (stopped by max_iter) - not a result" in " ".join(
        titles["design.png"].split()
    )
    assert _json(out / "runtime.json")["status"] in " ".join(titles["design.png"].split())

    def refuse(design, problem, args, what, scales=None):
        raise cli.Refused(
            "evaluate_binary: design is not connected: loads and supports lie in 6 different "
            "components",
            what,
        )

    monkeypatch.setattr(cli, "_evaluate_binary", refuse)
    assert cli.main([*args, "--max-iter", "2"]) == cli.EXIT_REFUSED
    assert " ".join(titles["design.png"].split()).endswith(
        "not converged (stopped by max_iter); 0/1 cut refused (loads and supports lie in 6 "
        "different components) - not a result"
    )


def test_run_status_says_when_a_design_is_a_result():
    class Res:
        history = [{}] * 120
        converged, converged_by = True, "objective"

    assert cli._run_status(Res(), "rule", {}) == "120 steps, converged (objective rule)"
    refused = {"refused": True, "reason": "equal_mass: delivered mass differs by 3 %"}
    assert cli._run_status(Res(), "rule", {}, refused).endswith(
        "equal-mass comparison refused (delivered mass differs by 3 %) - not a result"
    )
    # a refused reference leaves the side-by-side without a comparison: the figure says so
    ref = {"refused": True, "reason": "evaluate_binary: design is not connected: 3 components"}
    assert cli._run_status(Res(), "rule", {}, None, ref).endswith(
        "reference refused (3 components), no comparison - not a result"
    )


def test_profile_writes_shares_and_ceilings(tmp_path, capsys):
    out = tmp_path / "profile"
    code = cli.main(["p0", "profile", str(CANTILEVER), "--out", str(out), "--max-iter", "3",
                     *COARSE])  # fmt: skip
    assert code == 0
    p = _json(out / "profile.json")
    assert p["steps"] == 3 and 0.0 < p["solve_share"] < 1.0
    assert set(p["ceiling"]) == {"0", "0.2", "0.25"}
    assert p["stop"]["r"] == 0.2 and isinstance(p["stop"]["below_2"], bool)
    assert "iters_sum" in p["counters_per_step"] and "unattributed" in p["convention"]
    assert p["runtime"]["threads"] >= 1 and p["options"]["device"] == "cpu"
    summary = _summary(capsys)
    assert summary["runtime"] == p["runtime"] and summary["options"] == p["options"]


def _q4(out: Path, *extra: str) -> list[str]:
    return ["p0", "q4", str(CANTILEVER), "--out", str(out), "--repeats", "2", "--max-iter", "2",
            "--samples", "100", *COARSE, *extra]  # fmt: skip


@pytest.fixture
def distinct_material(monkeypatch):
    """binarize to every design and solid cell minus the design cells below the 10th density
    percentile: designs differ run to run (they follow rho) and stay connected on this grid."""
    from trabec.topopt import optimize as opt

    def planted(rho, domain, vf):
        cut = torch.quantile(rho[domain.design], 0.1)
        return (domain.design & (rho > cut)) | domain.solid

    monkeypatch.setattr(opt, "binarize", planted)


def test_q4_small(tmp_path, full_material, capsys):
    out = tmp_path / "q4"
    assert cli.main(_q4(out, "--sigmas", "30")) == cli.EXIT_OK
    q = _json(out / "q4.json")
    s = q["sigmas"]["30"]
    for key in ("iou", "gain", "scatter", "pass", "J_deterministic", "J_robust", "iou_runs"):
        assert key in s
    assert len(s["J_robust"]) == 2 and isinstance(s["pass"], bool)
    assert s["pass"] == cli.q4_verdict(s["iou"], s["gain"], s["scatter"])
    assert q["direction_cases"] == ["swing"] and q["samples"] == 100
    assert "controls" not in q and q["invalid_sigmas"] == [] and q["complete"] is True
    assert len(q["runs"]) == 4  # 2 deterministic + 2 robust
    summary = _summary(capsys)
    assert summary["runtime"] == q["runtime"] and summary["options"] == q["options"]
    assert summary["runs"] == q["runs"]
    assert summary["scene"] == "written"  # every design-writing command draws its conditions
    assert _json(out / "scene.json")["schema"] == cli.SCENE_SCHEMA
    assert all(r["removed"]["floating_cells_removed"] == 0 for r in q["runs"])  # full material
    names = [c.name for c in load_problem(CANTILEVER, h_mm=5).cases]
    assert list(s["scales"]) == names and all(v > 0 for v in s["scales"].values())


def _counting_optimize(monkeypatch) -> list:
    calls = []
    optimize = cli._optimize

    def counted(*a, **k):
        calls.append(1)
        return optimize(*a, **k)

    monkeypatch.setattr(cli, "_optimize", counted)
    return calls


def _q4_on(problem: Path, out: Path, *extra: str) -> list[str]:
    return ["p0", "q4", str(problem), "--out", str(out), "--repeats", "2", "--max-iter", "2",
            "--samples", "100", "--sigmas", "30", *COARSE, *extra]  # fmt: skip


def test_q4_reuses_matching_designs(tmp_path, distinct_material, monkeypatch):
    first, second = tmp_path / "a", tmp_path / "b"
    assert cli.main(_q4(first, "--sigmas", "30")) == cli.EXIT_OK
    meta = _json(first / "designs" / "robust_s30_noise1.json")
    assert meta["conditions"]["settings"]["direction_sigma_deg"] == 30.0
    assert meta["conditions"]["problem_file"]["params"]["tip_pad_mm"] == 5.0
    assert len(meta["conditions"]["code"]) == 64 and meta["runtime"]["threads"] >= 1
    assert meta["code"]["source_sha256"] == meta["conditions"]["code"]
    # bool in a checkout; None where there is no .git (a Modal container, see code_version)
    has_git = (ROOT / ".git").exists()
    assert (
        isinstance(meta["code"]["git_dirty"], bool)
        if has_git
        else meta["code"]["git_dirty"] is None
    )
    calls = []
    monkeypatch.setattr(cli, "_optimize", lambda *a, **k: calls.append(1))  # must not run
    assert cli.main(_q4(second, "--sigmas", "30", "--design-cache", str(first))) == cli.EXIT_OK
    a, b = _json(first / "q4.json"), _json(second / "q4.json")
    assert not calls and b["sigmas"] == a["sigmas"]
    assert all(r["reused_from"].startswith(str(first)) for r in b["runs"])
    keep = ("key", *cli.RUN_META_KEYS, *cli.OPT_J_KEYS, "J_binary_at_eval_sigma")
    assert [{k: r[k] for k in keep} for r in b["runs"]] == [
        {k: r[k] for k in keep} for r in a["runs"]
    ]


def _edited(tmp_path: Path, old: str, new: str) -> Path:
    text = CANTILEVER.read_text()
    assert text.count(old) == 1
    path = tmp_path / f"edited_{len(list(tmp_path.glob('edited_*')))}.yaml"
    path.write_text(text.replace(old, new))
    return path


@pytest.mark.parametrize(
    "old, new",
    [
        ("tip_pad_mm: 5.0", "tip_pad_mm: 10.0"),  # geometry: other solid cells
        ("    down: 1.0", "    down: 5.0"),  # case weights
        ("load_N: 100.0", "load_N: 50.0"),  # load magnitude (the scales absorb it in J)
        ("k: 1.0  ", "k: 2.0  "),  # the base k
        ("--noise", None),  # the start noise
        ("code", None),  # another code version
        ("torch", None),  # another torch version
    ],
)
def test_q4_does_not_reuse_designs_made_under_other_conditions(
    tmp_path, distinct_material, monkeypatch, capsys, old, new
):
    first = tmp_path / "a"
    assert cli.main(_q4_on(CANTILEVER, first)) == cli.EXIT_OK
    problem, extra = CANTILEVER, []
    if old == "--noise":
        extra = ["--noise", "0.02"]
    elif old == "code":
        monkeypatch.setattr(cli, "source_digest", lambda: "0" * 64)
    elif old == "torch":
        monkeypatch.setattr(torch, "__version__", "0.0.0")
    else:
        problem = _edited(tmp_path, old, new)
    calls = _counting_optimize(monkeypatch)
    capsys.readouterr()
    second = tmp_path / "b"
    cli.main(_q4_on(problem, second, "--design-cache", str(first), *extra))
    err = capsys.readouterr().err
    assert len(calls) == 4  # every design optimised again
    assert "not reusing" in err and "conditions differ in" in err
    assert not any("reused_from" in r for r in _json(second / "q4.json")["runs"])


def test_q4_ignores_designs_without_a_run_record(tmp_path, distinct_material, monkeypatch, capsys):
    first = tmp_path / "a"
    assert cli.main(_q4_on(CANTILEVER, first)) == cli.EXIT_OK
    for f in (first / "designs").glob("*.json"):
        f.unlink()  # an output written before the records existed
    calls = _counting_optimize(monkeypatch)
    capsys.readouterr()
    assert cli.main(_q4_on(CANTILEVER, tmp_path / "b", "--design-cache", str(first))) == 0
    assert len(calls) == 4 and "no run record" in capsys.readouterr().err


def test_find_design_checks_the_shape(tmp_path, capsys):
    (tmp_path / "designs").mkdir()
    torch.save(torch.zeros(2, 2, 2, dtype=torch.bool), tmp_path / "designs" / "k.pt")
    (tmp_path / "designs" / "k.json").write_text(json.dumps({"conditions": {"a": 1}}))
    assert cli._find_design([tmp_path], "k", {"a": 1}, (2, 2, 2)) is not None
    assert cli._find_design([tmp_path], "k", {"a": 1}, (3, 2, 2)) is None
    assert "shape" in capsys.readouterr().err


def test_q4_runs_record_the_optimisation_and_void_removed_j(tmp_path, full_material):
    out = tmp_path / "q4"
    assert cli.main(_q4(out, "--sigmas", "30")) == cli.EXIT_OK
    for r in _json(out / "q4.json")["runs"]:
        assert r["J_opt_last"] > 0 and r["J_void_removed_own"] > 0 and r["emin_ratio"] == 1e-4
        assert r["own_refused"] is None


def test_q4_with_the_joined_cut_is_labelled_supplementary(tmp_path, full_material, monkeypatch):
    """`--cut connect` is opt-in; its q4.json says at the top level that the verdict is
    supplementary and how many designs the cut joined, so a pass is never read as the
    optimiser's own."""
    from trabec.topopt import cut as cut_mod

    def joined(design, rho, domain, basis, used=None, **caps):
        record = {"cut": "connect", "plain_connected": False, "joined": 1, "added_cells": 1,
                  "dropped_cells": 1, "extra_cells": 0, "added": [], "dropped": [],
                  "refused": None}  # fmt: skip
        return design, record

    monkeypatch.setattr(cut_mod, "connect_cut", joined)
    out = tmp_path / "q4"
    cli.main(_q4(out, "--sigmas", "30", "--cut", "connect"))
    q = _json(out / "q4.json")
    n = len(q["runs"])
    assert n > 0 and q["supplementary"] is True and q["repaired_designs"] == n
    assert q["status"] == f"{cli.SUPPLEMENTARY}: {n} of {n} designs joined by connect_cut"


def test_q4_jobs_make_the_serial_designs(tmp_path):
    serial, pooled = tmp_path / "serial", tmp_path / "pooled"
    argv = ["p0", "q4", str(CANTILEVER), "--repeats", "2", "--max-iter", "30", "--samples",
            "100", "--sigmas", "30", *COARSE]  # fmt: skip
    code = cli.main([*argv, "--out", str(pooled), "--jobs", "2"])
    args = cli.build_parser().parse_args([*argv, "--out", str(serial)])
    jobs = cli._q4_jobs(args)
    for job in jobs:  # the same designs, made one after another in this process (one thread)
        cli._q4_optimise(args, *job, serial)
    for job in jobs:
        key = cli._q4_key(*job)[0]
        a, b = (torch.load(d / "designs" / f"{key}.pt") for d in (serial, pooled))
        assert torch.equal(a, b), key
        ma, mb = (_json(d / "designs" / f"{key}.json") for d in (serial, pooled))
        drop = ("seconds_optimize",)
        assert {k: v for k, v in ma.items() if k not in drop} == {
            k: v for k, v in mb.items() if k not in drop
        }
        assert mb["threads"] == 1
    # the judging pass loaded the pooled designs instead of optimising them again
    q = _json(pooled / "q4.json")
    assert q["jobs"] == 2 and code == cli.EXIT_REFUSED  # 30 steps on 12 x 4 x 4 cells
    assert q["options"]["cut"] == "plain" and "supplementary" not in q  # the default
    assert all(r["cut"] == {"cut": "plain"} for r in q["runs"])
    assert all("reused_from" not in r and r["seconds_optimize"] > 0 for r in q["runs"])
    assert cli.main([*argv, "--out", str(tmp_path / "x"), "--jobs", "0"]) == cli.EXIT_USAGE


def test_q4_jobs_list_every_design_once():
    args = cli.build_parser().parse_args(
        ["p0", "q4", "x.yaml", "--out", "o", "--sigmas", "15", "30", "--repeats", "2", "--controls"]
    )
    jobs = cli._q4_jobs(args)
    keys = [cli._q4_key(*j)[0] for j in jobs]
    assert len(keys) == len(set(keys)) == 2 + 2 * 2 + 2 * 2 * 2 + 2 + 2 * 2


def test_q4_an_invalid_sigma_fails_alone(tmp_path, full_material, monkeypatch):
    evaluate = cli._evaluate_binary

    def planted(design, problem, args, cases=None, what="", scales=None):
        if what.startswith("robust_s45"):
            raise cli.Refused("planted refusal", what)
        return evaluate(design, problem, args, cases, what, scales)

    monkeypatch.setattr(cli, "_evaluate_binary", planted)
    out = tmp_path / "q4"
    assert cli.main(_q4(out, "--sigmas", "30", "45")) == cli.EXIT_REFUSED
    q = _json(out / "q4.json")
    assert q["sigmas"]["45"]["pass"] is False
    assert q["sigmas"]["45"]["invalid"]["reason"] == "planted refusal"
    assert "invalid" not in q["sigmas"]["30"] and "iou" in q["sigmas"]["30"]
    assert q["invalid_sigmas"] == ["45"]
    keys = [r["key"] for r in q["runs"]]
    assert keys.count("deterministic_s0_noise0") == 1  # shared by both sigmas, optimised once
    refused = [r for r in q["runs"] if "refused" in r]
    assert [r["key"] for r in refused] == ["robust_s45_noise0"]  # the refusal is recorded once


def _plant_in_get(monkeypatch, failures: dict):
    """Make `_Q4Designs.get` raise `failures[variant]` for that variant."""
    get = cli._Q4Designs.get

    def planted(self, v, s, start, seed):
        if v in failures:
            raise failures[v]
        return get(self, v, s, start, seed)

    monkeypatch.setattr(cli._Q4Designs, "get", planted)


def test_q4_controls_never_change_the_verdict(tmp_path, distinct_material, monkeypatch):
    plain, with_controls = tmp_path / "plain", tmp_path / "controls"
    assert cli.main(_q4(plain, "--sigmas", "30")) == cli.EXIT_OK
    reference = _json(plain / "q4.json")["sigmas"]
    assert reference["30"]["iou"] < 1.0  # the designs differ, so mixing would show
    _plant_in_get(
        monkeypatch,
        {"k0": cli.Refused("planted refusal", "k0"), "three_directions": RuntimeError("boom")},
    )
    code = cli.main(_q4(with_controls, "--sigmas", "30", "--controls"))
    assert code == cli.EXIT_CONTROL_ERROR  # a control crashed: reported, never swallowed
    q = _json(with_controls / "q4.json")
    assert q["sigmas"] == reference and q["complete"] is True and q["control_errors"] == 1
    c = q["controls"]["30"]
    assert set(c["designs"]) == {"deterministic", "robust", "k0", "three_directions"}
    assert c["designs"]["k0"]["invalid"]["reason"] == "planted refusal"
    error = c["designs"]["three_directions"]["error"]
    assert error["type"] == "RuntimeError" and "boom" in error["traceback"]
    for v in ("deterministic", "robust"):
        assert set(c["designs"][v]["J"]) == {"normal", "uniform_2sigma", "worst_2sigma",
                                              "shifted_sigma"}  # fmt: skip
    assert {"scatter", "gain", "iou", "seeds"} <= set(c["independent_starts"])
    sc = c["scatter_comparison"]
    assert sc["noise_starts"] == q["sigmas"]["30"]["scatter"]
    assert sc["independent_starts"] == c["independent_starts"]["scatter"]
    assert "supplementary" in sc["label"] and isinstance(
        sc["verdict_with_independent_scatter"], bool
    )


def test_q4_a_crash_in_the_main_path_propagates_but_keeps_what_was_judged(
    tmp_path, full_material, monkeypatch
):
    get = cli._Q4Designs.get

    def planted(self, v, s, start, seed):
        if s == 45.0 and v == "robust":
            raise RuntimeError("main crash")
        return get(self, v, s, start, seed)

    monkeypatch.setattr(cli._Q4Designs, "get", planted)
    out = tmp_path / "q4"
    with pytest.raises(RuntimeError, match="main crash"):
        cli.main(_q4(out, "--sigmas", "30", "45"))
    q = _json(out / "q4.json")
    assert q["complete"] is False and "main crash" in q["error"] and "30" in q["sigmas"]


def test_q4_a_crash_outside_the_control_scopes_is_recorded_and_propagates(
    tmp_path, full_material, monkeypatch
):
    def crash(*args, **kwargs):
        raise RuntimeError("control phase crash")

    monkeypatch.setattr(cli, "_q4_controls", crash)
    out = tmp_path / "q4"
    with pytest.raises(RuntimeError, match="control phase crash"):
        cli.main(_q4(out, "--sigmas", "30", "--controls"))
    q = _json(out / "q4.json")
    assert q["complete"] is False and "control phase crash" in q["error"]
    assert "30" in q["sigmas"] and isinstance(q["q4_pass"], bool)  # the verdict stands


def test_q4_sigmas_share_one_uniform_solve(tmp_path, full_material, monkeypatch):
    from trabec.topopt import robust

    calls = []
    real = robust.uniform_gram

    def counted(*args, **kwargs):
        calls.append(sys._getframe(1).f_code.co_name)  # the optimisations call it too
        return real(*args, **kwargs)

    monkeypatch.setattr(robust, "uniform_gram", counted)
    out = tmp_path / "q4"
    assert cli.main(_q4(out, "--sigmas", "30", "45")) == cli.EXIT_OK
    assert calls.count("_held") == 1
    q = _json(out / "q4.json")
    for sigma in (30.0, 45.0):  # the same scales as one solve per sigma
        p = load_problem(CANTILEVER, h_mm=5.0, direction_sigma_deg=sigma)
        want = robust.uniform_case_scales(
            p.domain, p.basis, p.cases, p.settings, p.settings.volume_fraction
        )
        names = [c.name for c in p.cases]
        assert q["sigmas"][f"{sigma:g}"]["scales"] == dict(zip(names, want.tolist(), strict=True))


@pytest.mark.parametrize("command", ["run", "q4"])
def test_a_crash_leaves_no_older_scene_json(tmp_path, monkeypatch, command):
    """A rerun into the same --out that crashes before its own scene.json is written must not
    leave the previous run's scene.json next to its new outputs."""
    from trabec.topopt import optimize as opt

    out = tmp_path / command
    out.mkdir()
    (out / "scene.json").write_text('{"schema": "an older run"}')

    def broken(*args, **kwargs):
        raise RuntimeError("crash mid-run")

    monkeypatch.setattr(opt, "binarize", broken)
    argv = (["p0", "run", str(CANTILEVER), "--out", str(out), "--max-iter", "1", *COARSE]
            if command == "run" else _q4(out, "--sigmas", "30"))  # fmt: skip
    with pytest.raises(RuntimeError, match="crash mid-run"):
        cli.main(argv)
    assert not (out / "scene.json").exists()


def test_a_value_error_below_evaluate_binary_is_not_a_refusal(tmp_path, monkeypatch):
    from trabec.topopt import optimize as opt

    def broken(*args, **kwargs):
        raise ValueError("a bug in the solver")

    def binarize(rho, domain, vf):  # after the optimisation: break the solver evaluate_binary calls
        monkeypatch.setattr(opt, "void_removed_solve", broken)
        return domain.design | domain.solid

    monkeypatch.setattr(opt, "binarize", binarize)
    out = tmp_path / "run"
    with pytest.raises(ValueError, match="a bug in the solver"):
        cli.main(["p0", "run", str(CANTILEVER), "--out", str(out), "--max-iter", "1", *COARSE])
    assert not (out / "final.json").exists()  # never reported as a refused design


def test_q4_refuses_bad_sigmas(tmp_path):
    for bad in ("0", "inf", "nan", "-5"):
        assert cli.main(_q4(tmp_path / bad, "--sigmas", bad)) == cli.EXIT_USAGE


def test_module_entry_point_runs():
    out = subprocess.run(
        [sys.executable, "-m", "trabec.cli", "p0", "--help"],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert out.returncode == 0, out.stderr
    for command in ("run", "q4", "profile"):
        assert command in out.stdout
