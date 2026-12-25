"""The media library reads a run video's provenance file (`<video stem>.provenance.json`,
schema `trabec.run-video/1`, written by tools/run_video.py): the video's project comes from its
`problem`, and its verification from the run folder it names, but only when the recording in that
folder has the sha256 the file records. "fem_final" (최종 FEM 확인) needs, as for a recording
beside a video, a run `run_label` says is a result and a recording with a "verified" event; a
provenance file whose run or recording cannot be found or does not match stays 미상."""

import hashlib
import json
from pathlib import Path

import pytest

from dashboard import media
from dashboard.files import Guard, Root
from dashboard.media import HashCache, collect_media

from .lab_files import settle
from .test_media_run_state import FEM_EVIDENCE, done, history

RUN = "build/modal/batch-1/case-00/run"
VIDEO = "build/video/drone-v3-run.webm"
VERIFIED = {"kind": "verified", "data": {"evidence": FEM_EVIDENCE}}
RECORDING = {"format": "trabec.viz.recording/3", "synthetic": False, "events": [VERIFIED]}


@pytest.fixture
def lib(tmp_path):
    a = tmp_path / "wt-a"
    for name in ("cantilever", "drone_frame"):
        (a / "problems").mkdir(parents=True, exist_ok=True)
        (a / "problems" / f"{name}.yaml").write_text(f"problem: {name}\n")
    roots = [Root("wt-a", a.resolve())]
    guard = Guard(config_path=tmp_path / "home" / "d.toml", home=tmp_path / "home")
    return a.resolve(), roots, guard


def npz(path: Path, meta: dict) -> Path:
    np = pytest.importorskip("numpy")
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(path, densities=np.zeros((1, 2, 2, 2)), meta=np.array(json.dumps(meta)))
    return path


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def lay_out(a: Path, records: dict, recording: dict | None = RECORDING, **prov) -> dict:
    """A run folder with `records` and recording.npz, a video in build/video and its provenance
    file as tools/run_video.py writes it (`prov` replaces its keys)."""
    run = a / RUN
    run.mkdir(parents=True, exist_ok=True)
    for name, doc in records.items():
        (run / name).write_text(json.dumps(doc))
    rec = npz(run / "recording.npz", recording) if recording is not None else None
    video = a / VIDEO
    video.parent.mkdir(parents=True, exist_ok=True)
    video.write_bytes(b"webm bytes")
    doc = {
        "schema": "trabec.run-video/1",
        "kind": "real run",
        "synthetic": False,
        "problem": "drone_frame",
        "run_dir": RUN,
        "status": "315 steps, converged",
        "run": {"result": True, "verified": True},
        # the writer records the path it read, often in another worktree
        "recording": {
            "path": "/elsewhere/wt-c2/" + RUN + "/recording.npz",
            "sha256": sha256(rec) if rec else "0" * 64,
        },
        "video": {"path": str(video), "encoder": "libvpx-vp9"},
    }
    doc.update(prov)
    (video.parent / "drone-v3-run.provenance.json").write_text(json.dumps(doc))
    return doc


def label(roots, guard, path=VIDEO, cache=None):
    body = collect_media(roots, guard, cache=cache)
    for p in body["projects"]:
        for r in p["runs"]:
            for i in r["items"]:
                if i["path"] == path:
                    return p["id"], i["verification"], i["verification_from"]
    raise AssertionError(f"{path} not listed")


def test_a_result_run_with_the_recorded_recording_is_final_fem(lib):
    a, roots, guard = lib
    lay_out(a, done())
    # the project from `problem` (the file name says drone-v3, not drone_frame)
    assert label(roots, guard) == ("drone_frame", "fem_final", "provenance")


def test_records_from_before_the_rename_say_the_same(lib):
    a, roots, guard = lib
    old = {**RECORDING, "format": "regrow.viz.recording/3"}
    lay_out(a, done(), old, schema="regrow.run-video/1")
    assert label(roots, guard) == ("drone_frame", "fem_final", "provenance")


def test_the_schema_tag_is_the_writers():
    assert media.RUN_VIDEO_SCHEMA == "trabec.run-video/1"  # pinned to tools/run_video.py too


@pytest.mark.parametrize(
    "why, prov",
    [
        ("run folder missing", {"run_dir": "build/modal/gone/case-00/run"}),
        ("recording changed", {"recording": {"path": "x/recording.npz", "sha256": "1" * 64}}),
        ("no sha256", {"recording": {"path": "x/recording.npz"}}),
        ("run folder outside the root", {"run_dir": "../../outside/run"}),
        ("absolute run folder outside the root", {"run_dir": "/tmp/somewhere/run"}),
        ("no run folder", {"run_dir": None}),
        ("another schema", {"schema": "trabec.run-video/2"}),
    ],
)
def test_a_provenance_that_does_not_lead_to_its_recording_stays_unknown(lib, why, prov):
    a, roots, guard = lib
    lay_out(a, done(), **prov)
    _, verification, source = label(roots, guard)
    assert (verification, source) == ("unknown", None), why


def gap(roots, guard, path=VIDEO):
    body = collect_media(roots, guard)
    return next(i["gap"] for p in body["projects"] for r in p["runs"] for i in r["items"]
                if i["path"] == path)  # fmt: skip


@pytest.mark.parametrize(
    "prov, want",
    [
        (
            {"run_dir": "/tmp/somewhere/run"},
            "folder",
        ),  # another tree, not served here
        ({"run_dir": "build/modal/gone/case-00/run"}, "folder"),
        ({"recording": {"path": "x/recording.npz", "sha256": "1" * 64}}, "recording"),
        ({"video": {"sha256": "1" * 64}}, "recording"),  # another video's file
        ({"run_dir": None}, None),  # names no run: nothing to follow
        ({"schema": "trabec.run-video/2"}, None),
    ],
)
def test_unknown_tells_no_record_from_one_that_leads_nowhere(lib, prov, want):
    """R7-23: 미상 stays, and `gap` says which kind of nothing it is."""
    a, roots, guard = lib
    lay_out(a, done(), **prov)
    assert label(roots, guard)[1] == "unknown" and gap(roots, guard) == want


def test_a_record_that_cannot_be_read_is_not_a_missing_one(lib):
    a, roots, guard = lib
    lay_out(a, done())
    assert gap(roots, guard) is None  # 최종 FEM 확인: no gap to explain
    (a / RUN / "final.json").write_text('{"J": 0.31')
    (a / RUN / "design.png").write_bytes(b"png")
    assert label(roots, guard)[1] == "unknown" and gap(roots, guard) == "unreadable"
    assert gap(roots, guard, f"{RUN}/design.png") == "unreadable"
    (a / VIDEO).with_name("drone-v3-run.provenance.json").write_text("{")
    assert gap(roots, guard) == "unreadable"


def test_a_missing_recording_stays_unknown(lib):
    a, roots, guard = lib
    lay_out(a, done(), recording=None)
    assert label(roots, guard)[1:] == ("unknown", None)


def test_another_schema_names_no_project(lib):
    a, roots, guard = lib
    lay_out(a, done(), schema="something/1")
    assert label(roots, guard)[0] == media.OTHER


def test_an_absolute_run_folder_inside_the_root_is_followed(lib):
    """The writer records `--run-dir` as given, so an absolute path in this root counts."""
    a, roots, guard = lib
    lay_out(a, done(), run_dir=str(a / RUN))
    assert label(roots, guard)[1] == "fem_final"


@pytest.mark.parametrize(
    "records, recording, want",
    [
        # the run's records decide: a run that is not a result marks its video too
        (done(**{"history.json": history(False, "max_seconds")}), RECORDING, "unconverged"),
        (done(**{"final.json": {"refused": True}}), RECORDING, "refused"),
        ({}, RECORDING, "unknown"),  # no records: the recording alone verifies nothing
        # a result run, but a recording without a verified event: not even its last step
        (done(), {**RECORDING, "events": []}, "unverified"),
        (done(), {**RECORDING, "synthetic": True}, "synthetic"),
    ],
)  # fmt: skip
def test_the_linked_run_and_recording_decide(lib, records, recording, want):
    a, roots, guard = lib
    lay_out(a, records, recording)
    assert label(roots, guard)[1] == want


def test_a_provenance_that_says_synthetic_or_not_a_result_is_believed(lib):
    """A claim that lowers the label is taken as it is; one that raises it never is."""
    a, roots, guard = lib
    lay_out(a, done(), synthetic=True)
    assert label(roots, guard)[1:] == ("synthetic", "provenance")
    lay_out(a, done(), run={"result": False, "verified": False})
    assert label(roots, guard)[1:] == ("not_a_result", "provenance")


def test_the_recording_is_hashed_once_per_change(lib):
    a, roots, guard = lib
    lay_out(a, done())
    settle()
    cache = HashCache()
    assert label(roots, guard, cache=cache)[1] == "fem_final"
    misses = cache.misses
    assert label(roots, guard, cache=cache)[1] == "fem_final"
    assert cache.misses == misses  # a rescan hashes nothing new


# ---- review of eb747ee -------------------------------------------------------------------------
def test_a_linked_run_without_records_gets_nothing_from_the_videos_own_folder(lib):
    """Linked by provenance, the video's "fem_final" needs the linked run's own records to say it
    is a result: records that happen to lie beside the video are another run's."""
    a, roots, guard = lib
    lay_out(a, {})
    assert label(roots, guard)[1] == "unknown"
    for name, doc in done().items():
        (a / VIDEO).parent.joinpath(name).write_text(json.dumps(doc))
    assert label(roots, guard)[1] == "unknown"


def test_a_run_folder_linked_out_of_the_root_is_not_followed(lib, tmp_path):
    a, roots, guard = lib
    lay_out(a, done())
    outside = tmp_path / "outside"
    (a / RUN).rename(outside)
    (a / RUN).symlink_to(outside)
    assert label(roots, guard)[1:] == ("unknown", None)


@pytest.mark.parametrize(
    "prov, want",
    [
        ({"synthetic": True}, "synthetic"),
        ({"run": {"result": False}}, "not_a_result"),
        ({"run": {"verified": False}}, "unverified"),
        ({"status": "164 steps, not converged (stopped by max_seconds)"}, "unconverged"),
        ({"run": {"converged": False}}, "unconverged"),
    ],
)
def test_lowering_claims_count_beside_a_sidecar_recording_too(lib, prov, want):
    """A video with its own recording.npz is labelled from it, but its provenance file can still
    lower the label (never raise it)."""
    a, roots, guard = lib
    lay_out(a, done(), **prov)
    video = a / RUN / "movie.webm"
    video.write_bytes(b"sidecar video")
    (a / RUN / "movie.provenance.json").write_text(
        (a / "build/video/drone-v3-run.provenance.json").read_text()
    )
    assert label(roots, guard, path=f"{RUN}/movie.webm")[1:] == (want, "provenance")


def test_without_a_provenance_file_a_sidecar_video_is_unchanged(lib):
    a, roots, guard = lib
    lay_out(a, done())
    (a / RUN / "movie.webm").write_bytes(b"sidecar video")
    assert label(roots, guard, path=f"{RUN}/movie.webm")[1:] == ("fem_final", "recording")


def test_not_converged_in_the_status_lowers(lib):
    a, roots, guard = lib
    lay_out(a, done(), status="3 steps, not converged - not a result - not verified")
    assert label(roots, guard)[1:] == ("unconverged", "provenance")


def test_a_recorded_video_hash_must_match(lib):
    """`video.sha256` (written since this review) ties the file to these bytes; a file without it
    (older provenance) links on the recording alone."""
    a, roots, guard = lib
    video = a / VIDEO
    lay_out(a, done(), video={"path": VIDEO, "sha256": hashlib.sha256(b"webm bytes").hexdigest()})
    assert label(roots, guard)[1] == "fem_final"
    lay_out(a, done(), video={"path": VIDEO, "sha256": "2" * 64})
    assert label(roots, guard)[1:] == ("unknown", None)
    lay_out(a, done(), video={"path": VIDEO})  # no hash recorded: the recording decides
    assert label(roots, guard)[1] == "fem_final"
    video.write_bytes(b"another video")  # (lay_out rewrites the video, so check last)
    assert label(roots, guard)[1] == "fem_final"
