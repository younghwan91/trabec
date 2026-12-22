"""tools/run_video.py: a real run's recording -> a video that says where it came from."""

import importlib.util
import json
from pathlib import Path

import numpy as np
import pytest

from trabec import cli
from trabec.viz.record import RunRecorder, load
from trabec.viz.video import frame_content, plan_frames

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("run_video", ROOT / "tools" / "run_video.py")
run_video = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(run_video)


@pytest.fixture(scope="module")
def recorded(tmp_path_factory):
    """A 3-step cantilever run with --record (full-material cut, so it is evaluated)."""
    from trabec.topopt import optimize as opt

    out = tmp_path_factory.mktemp("run")
    keep = opt.binarize
    opt.binarize = lambda rho, domain, vf: domain.design | domain.solid
    try:
        argv = ["p0", "run", str(ROOT / "problems" / "cantilever.yaml"), "--out", str(out),
                "--h", "5", "--max-iter", "3", "--record"]  # fmt: skip
        assert cli.main(argv) == cli.EXIT_OK
    finally:
        opt.binarize = keep
    return out / cli.RECORDING


def test_renders_a_real_run_with_its_provenance(recorded, tmp_path, capsys):
    out = tmp_path / "v.mp4"
    argv = [str(recorded), "--out", str(out), "--size", "128", "72", "--fps", "5",
            "--seconds", "2", "--encoder", "none"]  # fmt: skip
    assert run_video.main(argv) == 0
    printed = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    frames = sorted(Path(printed["video"]).glob("frame_*.png"))
    assert len(frames) == printed["frames"] == 10
    doc = json.loads((tmp_path / "v.provenance.json").read_text())
    assert doc["kind"] == "real run" and doc["synthetic"] is False
    assert doc["run_dir"] == str(recorded.parent) and doc["problem"] == "cantilever"
    assert doc["status"] == "3 steps, not converged - not a result - not verified"
    assert doc["run"]["status"].startswith("3 steps, not converged (stopped by max_iter)")
    assert doc["commit"] == cli.code_version()["git"]  # recorded here, from this checkout's git
    assert doc["recording"]["sha256"] and doc["video"]["encoder"] is None
    assert "threads" in doc["runtime"]
    rec = load(recorded)
    sub = run_video.subtitle(run_video.provenance(rec, recorded.parent))
    assert "not verified" in sub and str(recorded.parent)[-8:] in sub and len(sub) <= 110
    overlays = [frame_content(rec, p, subtitle=sub)[1] for p in plan_frames(rec, fps=5)]
    assert {o.status for o in overlays} == {"fem"}  # never synthetic, never verified here
    assert {o.subtitle for o in overlays} == {sub} and "real run" in overlays[0].title


def test_refuses_synthetic_or_unlabelled_recordings_and_gpl(tmp_path, capsys):
    for name, kwargs in (("synthetic", {"synthetic": True}), ("bare", {})):
        rec = RunRecorder(**kwargs)
        rec.record(np.zeros((2, 2, 2)), {"iteration": 0})
        path = rec.save(tmp_path / f"{name}.npz")
        assert run_video.main([str(path), "--encoder", "none"]) == 2
    assert run_video.main([str(path), "--encoder", "libx264"]) == 2
    err = capsys.readouterr().err
    assert "synthetic" in err and "real run" in err and "GPL" in err


def test_commit_comes_from_the_run_or_a_clean_matching_checkout():
    resolve = run_video.resolve_commit
    clean = {"source_sha256": "d", "git": "head", "git_dirty": False}
    dirty = {**clean, "git_dirty": True}
    assert resolve({"git": "abc", "git_dirty": False}, dirty) == {
        "commit": "abc",
        "basis": "recorded",
    }
    assert resolve({"git": "abc", "git_dirty": True}, clean)["basis"].endswith(
        "uncommitted changes"
    )
    run = {"git": None, "source_sha256": "d"}  # a Modal call: no .git, only the digest
    assert resolve(run, clean)["commit"] == "head"
    # the same digest over an uncommitted src/ names no commit
    assert resolve(run, dirty) == {
        "commit": None,
        "basis": "uncommitted source matching this checkout",
    }
    assert resolve(run, {**clean, "git": None, "git_dirty": None})["commit"] is None
    other = resolve({"git": None, "source_sha256": "d" * 64}, {**clean, "source_sha256": "e"})
    assert other["commit"] is None and other["basis"].startswith("unknown")
    prov = {"commit": None, "commit_basis": "x", "status": "s", "run_dir": "r"}
    assert run_video.subtitle(prov).endswith("commit unknown")
    sub = run_video.subtitle({**prov, "commit": "a" * 40, "commit_basis": "recorded, uncommitted"})
    assert sub.endswith("commit aaaaaaaaaa (uncommitted src)")


def test_gpl_encoders_are_refused_by_name(tmp_path):
    from trabec.viz.video import GPL_ENCODERS

    assert {"libx264", "libx265", "libxvid"} <= GPL_ENCODERS
    for enc in sorted(GPL_ENCODERS):
        assert run_video.main([str(tmp_path / "none.npz"), "--encoder", enc]) == 2


def test_a_recording_without_a_run_id_still_renders(recorded, tmp_path, capsys):
    """Recordings written before run ids (50d978b) render as before."""
    from trabec.viz.record import save

    rec = load(recorded)
    rec.meta.pop("run_id")
    old = save(rec, tmp_path / "old" / "recording.npz")
    argv = [str(old), "--size", "128", "72", "--fps", "2", "--seconds", "1", "--encoder", "none"]
    assert run_video.main(argv) == 0
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1])["frames"] == 2


def test_a_given_commit_is_named_only_if_its_source_matches():
    """`--commit`: the digest of the package at that commit must equal the run's."""
    head = cli.code_version()["git"]
    at_head = run_video.digest_at(head)
    assert at_head is not None and len(at_head) == 64
    run = {"git": None, "source_sha256": at_head}
    assert run_video.resolve_commit(run, {}, head) == {
        "commit": head,
        "basis": "source digest matches the given commit",
    }
    other = run_video.resolve_commit({"git": None, "source_sha256": "0" * 64}, {}, head)
    assert other["commit"] is None and "another source digest" in other["basis"]
    if not cli.code_version()["git_dirty"]:  # a clean checkout: the two digests agree
        assert at_head == cli.source_digest()


def test_the_dashboard_reads_the_provenance_this_writes(recorded, tmp_path):
    """dashboard/media.py repeats `SCHEMA` (it never imports trabec) and reads `problem`,
    `run_dir` and `recording` {path, sha256} from this file: a video is linked to its run only
    while the recording there has the bytes the file records."""
    import shutil

    from dashboard.files import Guard, Root
    from dashboard.media import RUN_VIDEO_SCHEMA, collect_media

    assert RUN_VIDEO_SCHEMA == run_video.SCHEMA
    wt = (tmp_path / "wt").resolve()
    (wt / "problems").mkdir(parents=True)
    shutil.copy(ROOT / "problems" / "cantilever.yaml", wt / "problems")
    run = wt / "build" / "runs" / "r1"
    shutil.copytree(recorded.parent, run)
    out = wt / "build" / "video" / "clip.mp4"
    argv = [str(run / cli.RECORDING), "--out", str(out), "--size", "128", "72", "--fps", "2",
            "--seconds", "1", "--encoder", "none"]  # fmt: skip
    assert run_video.main(argv) == 0
    (out.parent / "clip.webm").write_bytes(b"video")  # an encoded video beside the file
    guard = Guard(config_path=tmp_path / "home" / "d.toml", home=tmp_path / "home")

    assert json.loads((out.parent / "clip.provenance.json").read_text())["video"]["sha256"] is None

    def label():
        body = collect_media([Root("wt", wt)], guard, max_items=1000)
        got = {i["path"]: (p["id"], i["verification"], i["verification_from"])
               for p in body["projects"] for r in p["runs"] for i in r["items"]}  # fmt: skip
        return got["build/video/clip.webm"]

    # a 3-step run that did not converge: its video says so, from the run's own records
    assert label() == ("cantilever", "unconverged", "history.json")
    with (run / cli.RECORDING).open("ab") as f:  # the recording changed since the video
        f.write(b"\0")
    # unlinked: only the file's own status ("not converged"), a claim that lowers, is left
    assert label() == ("cantilever", "unconverged", "provenance")


def test_an_encoded_video_records_its_own_sha256(recorded, tmp_path, monkeypatch):
    """The dashboard links a video to its run only while the video has these bytes."""
    import hashlib
    from types import SimpleNamespace

    def fake_render(recording, out, **kw):
        out.write_bytes(b"encoded")
        return SimpleNamespace(path=out, frames=1, fps=2, encoder="libvpx-vp9", backend="vtk")

    monkeypatch.setattr(run_video, "render_video", fake_render)
    out = tmp_path / "v.webm"
    assert run_video.main([str(recorded), "--out", str(out)]) == 0
    doc = json.loads((tmp_path / "v.provenance.json").read_text())
    assert doc["video"]["sha256"] == hashlib.sha256(b"encoded").hexdigest()


def test_without_conditions_the_credits_stay_in_the_subtitle(recorded, tmp_path, monkeypatch):
    from types import SimpleNamespace

    rec = SimpleNamespace(scenes=[(0, SimpleNamespace(credits=("Outline by A, CC BY 4.0",)))])
    prov = {"status": "315 steps, converged"}
    assert run_video.credited(prov, rec) == "315 steps, converged  \u00b7  Outline by A, CC BY 4.0"
    seen = {}

    def fake(path, out, **kw):
        seen.update(kw)
        raise RuntimeError("stop")

    monkeypatch.setattr(run_video, "render_video", fake)
    with pytest.raises(RuntimeError, match="stop"):
        run_video.main([str(recorded), "--out", str(tmp_path / "v.mp4"), "--no-conditions"])
    assert seen["conditions"] is False and "3 steps, not converged" in seen["subtitle"]


def test_stress_colours_the_surface_and_fills_the_cells_beside_it(recorded, tmp_path, monkeypatch):
    rec = load(recorded)
    folder = tmp_path / "stress"
    folder.mkdir()
    last = rec.steps - 1
    np.save(folder / "00000.npy", np.full(rec.grid.shape, 2.0, dtype=np.float32))
    with pytest.raises(run_video.Refused, match="first and the last"):
        run_video.with_stress(rec, folder)
    solid = np.asarray(rec.density(last)) >= 0.5
    np.save(folder / f"{last:05d}.npy", np.where(solid, 4.0, 0.0).astype(np.float32))
    out, top, solved = run_video.with_stress(rec, folder)
    assert (top, solved) == (pytest.approx(4.0), 2)
    assert np.allclose(out.field(last), 4.0)  # void cells take their neighbour's stress
    mid = last // 2
    assert np.allclose(out.field(mid), 2.0 + 2.0 * mid / last)
