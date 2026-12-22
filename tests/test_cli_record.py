"""`trabec p0 run --record`: a real run's recording for a video, on the coarse cantilever."""

import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import torch

from trabec import cli
from trabec.viz.record import VERIFIED, RunRecorder, load
from trabec.viz.video import frame_content, plan_frames

ROOT = Path(__file__).resolve().parents[1]
CANTILEVER = ROOT / "problems" / "cantilever.yaml"
COARSE = ["--h", "5"]  # cantilever 12 x 4 x 4 cells


@pytest.fixture
def full_material(monkeypatch):
    """binarize to every design and solid cell: always connected, cheap and deterministic."""
    from trabec.topopt import optimize as opt

    monkeypatch.setattr(opt, "binarize", lambda rho, domain, vf: domain.design | domain.solid)


def _summary(capsys) -> dict:
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def _run(out: Path, *extra: str) -> list[str]:
    return ["p0", "run", str(CANTILEVER), "--out", str(out), *COARSE, *extra]


def _untimed(obj):
    if isinstance(obj, dict):
        return {k: _untimed(v) for k, v in obj.items() if not k.startswith("seconds")}
    if isinstance(obj, list):
        return [_untimed(v) for v in obj]
    return obj


def test_recording_does_not_change_the_design(tmp_path, full_material, capsys):
    """The same run with and without --record: x, rho and every history row bit for bit."""
    for name, extra in (("plain", ()), ("recorded", ("--record",))):
        assert cli.main(_run(tmp_path / name, "--max-iter", "8", *extra)) == cli.EXIT_OK
    capsys.readouterr()
    a, b = tmp_path / "plain", tmp_path / "recorded"
    for f in ("x.pt", "rho.pt"):
        assert torch.equal(torch.load(a / f), torch.load(b / f)), f
    rows = [_untimed(json.loads((d / "history.json").read_text())["rows"]) for d in (a, b)]
    assert rows[0] == rows[1]
    assert not (a / cli.RECORDING).exists() and (b / cli.RECORDING).is_file()


def test_the_recording_of_a_run_round_trips(tmp_path, full_material, capsys):
    out = tmp_path / "run"
    assert cli.main(_run(out, "--max-iter", "5", "--record")) == cli.EXIT_OK
    summary = _summary(capsys)
    rec = load(out / cli.RECORDING)
    assert summary["recording"]["state"] == "written"
    assert summary["recording"]["bytes"] == (out / cli.RECORDING).stat().st_size
    assert summary["options"]["record"]["path"] == str(out / cli.RECORDING)
    assert rec.synthetic is False and rec.initial_evaluator == "fem"
    prov = rec.meta["provenance"]
    assert prov["kind"] == "real run" and prov["problem"] == "cantilever"
    assert rec.meta["calls"][0]["out"] == str(out) and "code" in rec.meta["calls"][0]
    # five steps, the density after the last one, and no verified mark (not converged)
    assert [r.get("iteration") for r in rec.rows] == [0, 1, 2, 3, 4, 5]
    assert rec.rows[-1]["after_last_step"] is True
    rows = json.loads((out / "history.json").read_text())["rows"]
    assert [r["J"] for r in rec.rows[:5]] == [r["J"] for r in rows]
    np.testing.assert_allclose(rec.density(5), torch.load(out / "rho.pt").numpy(), atol=1e-3)
    assert rec.grid.shape == (12, 4, 4) and rec.grid.h == 5.0
    assert len(rec.scenes) == 1 and rec.scenes[0][0] == 0
    assert rec.meta["run"]["converged"] is False and rec.meta["run"]["verified"] is False
    assert not any(e.kind == VERIFIED for e in rec.events)
    end = [e for e in rec.events if e.kind == "status"]
    assert len(end) == 1 and end[0].label == "not converged - not verified"
    assert rec.meta["run"]["status"].endswith("not a result")  # the run's own status line
    assert rec.meta["subtitle"] == "5 steps, not converged - not a result - not verified"
    assert "real run" in rec.meta["title"]
    # a real recording never carries the synthetic badge, nor the verified one here
    statuses = {frame_content(rec, p)[1].status for p in plan_frames(rec, fps=5)}
    assert statuses == {"fem"}


def _fake_result(converged: bool):
    return SimpleNamespace(converged=converged, converged_by="change" if converged else None,
                           history=[{}] * 3)  # fmt: skip


def _small_recorder():
    rec = RunRecorder(evaluator="fem", meta={"provenance": {"kind": "real run"}})
    for k in range(3):
        rec.record(np.full((3, 2, 2), 0.2 * k), {"iteration": k, "J": 1.0 - 0.1 * k})
    return rec


FINAL = {"overall": {"mean": 0.25, "std": 0.06, "J": 0.31}, "volume_fraction": 0.5,
         "connectivity": {"connected": True}}  # fmt: skip


def test_only_a_converged_accepted_run_is_marked_verified():
    problem = SimpleNamespace(name="p", settings=SimpleNamespace(h_mm=2.0))
    design = torch.ones(3, 2, 2, dtype=torch.bool)
    rec = _small_recorder()
    assert cli._end_recording(rec, problem, _fake_result(True), "3 steps, converged (change rule)",
                              design, FINAL, 0)  # fmt: skip
    out = rec.recording()
    assert out.verification_of(out.steps - 1) is not None
    assert out.meta["run"]["verified"] is True and "not verified" not in out.meta["subtitle"]
    unconverged = "3 steps, not converged (stopped by max_iter) - not a result"
    for res, status, final in (
        (_fake_result(False), unconverged, FINAL),
        (
            _fake_result(True),
            "3 steps, converged (change rule); 0/1 cut refused (x) - not a result",
            {"refused": True, "reason": "x"},
        ),
        (
            _fake_result(True),
            f"3 steps, converged (change rule) - {cli.SUPPLEMENTARY}: joined",
            FINAL,
        ),
    ):
        rec = _small_recorder()
        assert not cli._end_recording(rec, problem, res, status, design, final, 3)
        out = rec.recording()
        assert all(out.verification_of(i) is None for i in range(out.steps))
        assert out.events[-1].label.endswith("not verified")
        assert cli.SUPPLEMENTARY not in out.events[-1].label  # the video's fonts have no Hangul


def test_a_resumed_run_records_on_from_the_earlier_call(tmp_path, full_material, capsys):
    """Calls cut off by --max-seconds and joined by --resume record the whole run, step for step
    as its own history; the earlier recording is found beside the session file of another
    folder.

    What is compared with an uninterrupted run, and what is not: up to the first resume both
    runs are the same fresh call, so those rows and densities are bit-identical. After it they
    are not: each FEM solve warm-starts from the previous step's displacement, which session.pt
    does not keep, so the first solve of a resumed call starts cold and stops at another point
    within the solver tolerance (J of later steps differed by 3e-8 relative on the CI runner,
    1e-13 here). The recording is checked against the run it belongs to instead."""
    whole = tmp_path / "whole"
    assert cli.main(_run(whole, "--max-iter", "4", "--record")) == cli.EXIT_OK
    out = tmp_path / "run"
    args = _run(out, "--max-iter", "4", "--record", "--max-seconds", "1e-9")
    assert cli.main(args) == cli.EXIT_OK  # step 0, then the session is at step 1
    assert cli.main([*args, "--resume"]) == cli.EXIT_OK
    nxt = tmp_path / "next"
    assert cli.main([*_run(nxt, "--max-iter", "4", "--record"), "--resume", str(out)]) == 0
    capsys.readouterr()
    a, b = load(nxt / cli.RECORDING), load(whole / cli.RECORDING)
    assert [r.get("iteration") for r in a.rows] == [0, 1, 2, 3, 4]
    rows = json.loads((nxt / "history.json").read_text())["rows"]
    assert _untimed(a.rows[:4]) == _untimed(rows)  # each row as the run's own history has it
    # before the first resume: the same fresh call as the uninterrupted run, bit for bit
    assert _untimed(a.rows[:1]) == _untimed(b.rows[:1])
    np.testing.assert_array_equal(a.densities[:2], b.densities[:2])
    # the last frame is the run's own final density (float16 storage)
    np.testing.assert_allclose(a.density(4), torch.load(nxt / "rho.pt").numpy(), atol=1e-3)
    assert [e.kind for e in a.events] == [e.kind for e in b.events] == ["status"]
    assert [c.get("resumed_at") for c in a.meta["calls"]] == [None, 1, 2]


def test_resume_with_record_needs_the_recording_of_the_run(tmp_path, full_material, capsys):
    out = tmp_path / "run"
    args = _run(out, "--max-iter", "4", "--max-seconds", "1e-9")
    assert cli.main(args) == cli.EXIT_OK  # not recorded
    assert cli.main([*args, "--resume", "--record"]) == cli.EXIT_USAGE
    assert "covers its run from step 0" in capsys.readouterr().err
    assert cli.main([*args, "--record"]) == cli.EXIT_OK  # recorded call 1, at step 1
    assert cli.main([*args, "--resume", "--record", "--record-every", "2"]) == cli.EXIT_USAGE
    assert cli.main([*args, "--resume"]) == cli.EXIT_OK  # a call without --record: step 2
    assert cli.main([*args, "--resume", "--record"]) == cli.EXIT_USAGE  # recording ends at 1
    assert "ends at step 1, the session at step 2" in capsys.readouterr().err
    assert cli.main([*_run(out, "--max-iter", "4"), "--record", "x.npy"]) == cli.EXIT_USAGE
    assert cli.main([*_run(out, "--max-iter", "4"), "--record-every", "0"]) == cli.EXIT_USAGE


def test_record_every_keeps_fewer_steps_of_the_same_run(tmp_path, full_material, capsys):
    for name, extra in (("all", ()), ("half", ("--record-every", "2", "--record-uint8"))):
        assert cli.main(_run(tmp_path / name, "--max-iter", "5", "--record", *extra)) == 0
    capsys.readouterr()
    a, b = load(tmp_path / "all" / cli.RECORDING), load(tmp_path / "half" / cli.RECORDING)
    assert [r.get("iteration") for r in b.rows] == [0, 2, 4, 5]
    assert b.densities.dtype == np.uint8
    for i, k in enumerate((0, 2, 4, 5)):
        np.testing.assert_allclose(b.density(i), a.density(k), atol=0.5 / 255 + 1e-3)


def test_a_fresh_run_removes_an_earlier_runs_recording(
    tmp_path, full_material, monkeypatch, capsys
):
    """Run A records into out; run B, fresh and without --record, into the same out leaves no
    recording of A behind, so B's resume cannot pick it up. A fresh run's --record PATH inside
    out is removed before it starts too (seen with saving switched off)."""
    out = tmp_path / "run"
    b = _run(out, "--max-iter", "3", "--max-seconds", "1e-9")
    assert cli.main(_run(out, "--max-iter", "2", "--record")) == cli.EXIT_OK  # A
    assert (out / cli.RECORDING).is_file()
    assert cli.main(b) == cli.EXIT_OK  # B, fresh, without --record
    assert not (out / cli.RECORDING).exists()
    capsys.readouterr()
    assert cli.main([*b, "--resume", "--record"]) == cli.EXIT_USAGE
    assert "covers its run from step 0" in capsys.readouterr().err
    inside = out / "rec" / "a.npz"
    assert cli.main(_run(out, "--max-iter", "2", "--record", str(inside))) == cli.EXIT_OK
    assert inside.is_file()
    monkeypatch.setattr(cli, "_save_recording", lambda *a, **k: "unavailable: test")
    assert cli.main([*b, "--record", str(inside)]) == cli.EXIT_OK
    assert not inside.exists()


def test_resume_refuses_the_recording_of_another_run(tmp_path, full_material, capsys):
    """Run A recorded to step 1; run B, same conditions, unrecorded, also at step 1: resuming B
    with --record PATH=A's recording is refused (another run id), while A itself resumes."""
    a, b = tmp_path / "a", tmp_path / "b"
    cut = ["--max-iter", "3", "--max-seconds", "1e-9"]
    assert cli.main(_run(a, *cut, "--record")) == cli.EXIT_OK
    assert cli.main(_run(b, *cut)) == cli.EXIT_OK
    run_a = torch.load(a / "session.pt", weights_only=True)["run_id"]
    run_b = torch.load(b / "session.pt", weights_only=True)["run_id"]
    assert run_a != run_b and load(a / cli.RECORDING).meta["run_id"] == run_a
    capsys.readouterr()
    assert cli.main([*_run(b, *cut), "--resume", "--record", str(a / cli.RECORDING)]) == 2
    assert "recording of another run" in capsys.readouterr().err
    # a session or a recording without a run id (written before run ids) is an unknown run
    saved = torch.load(a / "session.pt", weights_only=True)
    del saved["run_id"]
    torch.save(saved, a / "session.pt")
    assert cli.main([*_run(a, *cut), "--resume", "--record"]) == cli.EXIT_USAGE
    assert "no run id" in capsys.readouterr().err
    saved["run_id"] = run_a
    torch.save(saved, a / "session.pt")
    assert cli.main([*_run(a, *cut), "--resume", "--record", "--record-uint8"]) == 2
    assert "float16 densities" in capsys.readouterr().err
    assert cli.main([*_run(a, *cut), "--resume", "--record"]) == cli.EXIT_OK
    rec = load(a / cli.RECORDING)
    assert rec.meta["run_id"] == run_a and [r.get("iteration") for r in rec.rows] == [0, 1, 2]
    assert torch.load(a / "session.pt", weights_only=True)["run_id"] == run_a  # kept on resume
