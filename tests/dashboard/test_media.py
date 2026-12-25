"""The media library: projects by attribution order, runs, dedupe, versions, hidden-file counts,
verification evidence, symlink confinement and the hash cache. Each test lays out its own roots."""

import json
import os
import zipfile
from pathlib import Path

import pytest

from dashboard.files import Guard, Root
from dashboard.media import NPZ_HEADER_MAX_BYTES, HashCache, _npz_meta, collect_media

from .lab_files import address, settle

T0 = 1_766_000_000


def put(path: Path, data: bytes | str = b"x", mtime: int | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data.encode() if isinstance(data, str) else data)
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


@pytest.fixture
def lib(tmp_path):
    """Two roots that know cantilever, drone_frame, wall_bracket (wt-a) and heat_sink (wt-b)."""
    a, b = tmp_path / "wt-a", tmp_path / "wt-b"
    for name in ("cantilever", "drone_frame", "wall_bracket"):
        put(a / "problems" / f"{name}.yaml", f"problem: {name}\n")
    put(b / "problems" / "heat_sink.yaml", "problem: heat_sink\n")
    roots = [Root("wt-a", a.resolve()), Root("wt-b", b.resolve())]
    guard = Guard(config_path=tmp_path / "home" / "d.toml", home=tmp_path / "home")
    return a, b, roots, guard


def scan(roots, guard, **kw):
    return collect_media(roots, guard, **kw)


def items(body, project=None):
    return [
        (p["id"], i)
        for p in body["projects"]
        if project in (None, p["id"])
        for r in p["runs"]
        for i in r["items"]
    ]


def by_path(body):
    return {i["path"]: (pid, i) for pid, i in items(body)}


def npz(path: Path, meta: dict) -> Path:
    np = pytest.importorskip("numpy")
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(path, densities=np.zeros((1, 2, 2, 2)), meta=np.array(json.dumps(meta)))
    return path


# ---- shape ---------------------------------------------------------------------------------------
def test_shape(lib):
    a, b, roots, guard = lib
    put(a / "build/examples/wall_bracket.png", b"wb", T0)
    body = scan(roots, guard)
    assert body["shape"] == 2 and body["errors"] == []
    ids = [p["id"] for p in body["projects"]]
    # projects with media first, then the known examples with none; no "other" when it is empty
    assert ids[0] == "wall_bracket" and set(ids) == {"cantilever", "drone_frame", "heat_sink",
                                                     "wall_bracket"}  # fmt: skip
    p = body["projects"][0]
    assert p["count"] == 1 and p["name"] == "wall_bracket" and p["capped"] is False
    run = p["runs"][0]
    assert set(run) >= {"run_id", "worktree", "time", "verification", "items", "older"}
    assert run["run_id"] == "wt-a/build/examples" and run["worktree"] == "wt-a"
    item = run["items"][0]
    assert item["url"] == address(roots[0], "build/examples/wall_bracket.png")
    assert item["media"] == "image" and item["kind"] == "design" and item["places"] == 1
    assert set(body["hidden"]) >= {"count", "reasons"}


# ---- attribution, in its four orders -------------------------------------------------------------
def test_attribution_1_run_record_beats_scene_and_name(lib):
    a, b, roots, guard = lib
    out = a / "build/modal/batch/case-00/out"
    put(out / "runtime.json", json.dumps({"options": {"name": "cantilever"}}))
    put(out / "scene.json", json.dumps({"problem": "wall_bracket"}))
    put(out / "drone_frame_view.png", b"1")
    batch = a / "build/modal/b2"
    put(batch / "case-00.json", json.dumps({"args": ["tools/x.py", "problems/drone_frame.yaml"]}))
    put(batch / "fig.png", b"2")
    got = by_path(scan(roots, guard))
    pid, item = got["build/modal/batch/case-00/out/drone_frame_view.png"]
    assert (pid, item["project_from"]) == ("cantilever", "record:runtime.json")
    pid, item = got["build/modal/b2/fig.png"]
    assert (pid, item["project_from"]) == ("drone_frame", "record:case-00.json")


def test_attribution_2_scene_or_problem_yaml_in_the_run_folder(lib):
    a, b, roots, guard = lib
    run = a / "build/spike/s1"
    put(run / "problem.yaml", "# a scan\nproblem: wall_bracket\nh_mm: 3\n")
    put(run / "drone_frame.png", b"1")  # the yaml wins over the name
    put(run / "stills/still_1.png", b"2")  # stills/ belongs to its parent run folder
    put(a / "build/scenes/s2/scene.json", json.dumps({"example": "cantilever"}))
    put(a / "build/scenes/s2/v.webm", b"3")
    got = by_path(scan(roots, guard))
    assert got["build/spike/s1/drone_frame.png"][0] == "wall_bracket"
    assert got["build/spike/s1/drone_frame.png"][1]["project_from"] == "scene:problem.yaml"
    assert got["build/spike/s1/stills/still_1.png"][0] == "wall_bracket"
    assert got["build/spike/s1/stills/still_1.png"][1]["kind"] == "still"
    assert got["build/scenes/s2/v.webm"][1]["project_from"] == "scene:scene.json"
    assert got["build/scenes/s2/v.webm"][0] == "cantilever"


def test_attribution_3_file_or_folder_name(lib):
    a, b, roots, guard = lib
    put(a / "build/video/scene_demo_0_cantilever.webm", b"1")
    put(a / "build/video/scene_demo_1_drone_frame.webm", b"2")
    put(a / "build/drone_frame/out/fig.png", b"3")
    put(b / "build/examples/heat_sink.png", b"4")  # known only from wt-b's problems/
    got = by_path(scan(roots, guard))
    assert got["build/video/scene_demo_0_cantilever.webm"][0] == "cantilever"
    assert got["build/video/scene_demo_1_drone_frame.webm"][0] == "drone_frame"
    assert got["build/drone_frame/out/fig.png"][0] == "drone_frame"
    assert got["build/examples/heat_sink.png"][0] == "heat_sink"
    assert all(i["project_from"] == "name" for _, i in got.values())
    body = scan(roots, guard)
    # one folder holding two projects gives one card per project
    runs = {(p["id"], r["run_id"]) for p in body["projects"] for r in p["runs"]}
    assert {("cantilever", "wt-a/build/video"), ("drone_frame", "wt-a/build/video")} <= runs


def test_attribution_4_other(lib):
    a, b, roots, guard = lib
    put(a / "build/misc/fig.png", b"1")
    put(a / "build/spike/problem.yaml", "name: scan_part\n")  # only `problem:` declares one
    put(a / "build/spike/still.png", b"2")
    put(a / "build/x/drone_frames_extra.png", b"3")  # not a whole-word match
    body = scan(roots, guard)
    assert body["projects"][-1]["id"] == "other" and body["projects"][-1]["name"] == "기타"
    got = by_path(body)
    for path in ("build/misc/fig.png", "build/spike/still.png", "build/x/drone_frames_extra.png"):
        assert got[path][0] == "other" and got[path][1]["project_from"] == "none", path


def test_examples_come_from_problem_files(lib, tmp_path):
    a, b, roots, guard = lib
    put(a / "build/video/bogus_example.webm", b"1")
    assert by_path(scan(roots, guard))["build/video/bogus_example.webm"][0] == "other"
    put(a / "problems/bogus_example.yaml", "problem: bogus_example\n")
    assert by_path(scan(roots, guard))["build/video/bogus_example.webm"][0] == "bogus_example"


# ---- dedupe, versions, runs ----------------------------------------------------------------------
def test_dedupe_across_two_roots(lib):
    a, b, roots, guard = lib
    put(a / "build/examples/wall_bracket.png", b"same bytes", T0 + 50)
    put(b / "build/examples/wall_bracket.png", b"same bytes", T0)  # the older copy is the original
    put(b / "build/other/wall_bracket_copy.png", b"same bytes", T0 + 60)
    put(b / "build/examples/heat_sink.png", b"different", T0)
    body = scan(roots, guard)
    found = [i for _, i in items(body, "wall_bracket")]
    assert len(found) == 1
    one = found[0]
    assert (one["root"], one["places"]) == ("wt-b", 3)
    assert sorted((c["root"], c["path"]) for c in one["copies"]) == [
        ("wt-a", "build/examples/wall_bracket.png"),
        ("wt-b", "build/other/wall_bracket_copy.png"),
    ]
    assert body["total_found"] == 4 and body["unique"] == 2


def test_versions_fold_to_the_newest(lib):
    a, b, roots, guard = lib
    run = a / "build/examples/cantilever"
    put(run / "design.png", b"new", T0 + 30)
    put(run / "design_v1.png", b"v1", T0 + 10)
    put(run / "design (1).png", b"copy", T0 + 20)
    put(run / "design-20261220T1500.png", b"stamped", T0 + 5)
    put(run / "curve.png", b"graph", T0 + 1)
    put(run / "design.webm", b"video", T0 + 2)  # another medium is not a version of the png
    body = scan(roots, guard)
    run_card = body["projects"][0]["runs"][0]
    shown = {i["path"].rsplit("/", 1)[1]: i for i in run_card["items"]}
    assert set(shown) == {"design.png", "curve.png", "design.webm"}
    assert shown["design.png"]["versions"] == 3 and shown["curve.png"]["kind"] == "graph"
    assert run_card["older"] == 3
    assert [i["path"].rsplit("/", 1)[1] for i in run_card["older_items"]] == [
        "design (1).png", "design_v1.png", "design-20261220T1500.png"]  # fmt: skip
    assert body["projects"][0]["count"] == 3 and body["projects"][0]["older"] == 3


def test_runs_newest_first_and_cap_per_project(lib):
    a, b, roots, guard = lib
    for k in range(4):
        put(a / f"build/runs/r{k}/cantilever.png", f"p{k}", T0 + k)
    body = scan(roots, guard, max_items=3)
    p = next(p for p in body["projects"] if p["id"] == "cantilever")
    assert [r["run_id"] for r in p["runs"]] == [f"wt-a/build/runs/r{k}" for k in (3, 2, 1)]
    assert (p["count"], p["shown"], p["capped"]) == (4, 3, True)


# ---- noise filter --------------------------------------------------------------------------------
def test_noise_is_hidden_and_counted_by_reason(lib, tmp_path):
    a, b, roots, guard = lib
    put(a / "build/examples/cantilever.png", b"real")
    put(a / "build/pt/test_render0/fig.png", b"t1")
    (a / "build/outline0").mkdir()  # a hand-named basetemp: pytest's `<name>current` link
    (a / "build/outlinecurrent").symlink_to(a / "build/outline0")
    (a / "build/pt/test_rendercurrent").symlink_to(a / "build/pt/test_render0")  # pytest's link
    put(a / "build/bt-r6/test_video_decodes0/v.webm", b"t2")
    put(a / "build/pytest-of-me/pytest-3/x.png", b"t3")
    put(a / "build/video/demo.partial.mp4", b"partial")
    put(a / "build/video/empty.png", b"")
    put(a / "build/video/.thumbnails/demo.png", b"thumb")
    put(a / "build/video/._demo.png", b"apple double")
    put(a / "build/.venv/lib/site.png", b"venv")  # an excluded dir: not entered, counted as a dir
    put(a / "build/scratch/q2/still.png", b"scratch")
    put(a / "build/notes.txt", "not media, not counted")
    put(a / "build/examples/design.stl", "solid x")  # served to the 3D viewer, not a picture
    body = scan(roots, guard)
    assert [i["path"] for _, i in items(body)] == ["build/examples/cantilever.png"]
    hidden = body["hidden"]
    assert hidden["reasons"] == {"pytest_temp": 3, "partial": 1, "empty": 1, "thumbnail_cache": 2}
    assert hidden["count"] == 7
    assert hidden["excluded_dirs"] == 2 and hidden["excluded_names"] == {".venv": 1, "scratch": 1}


# ---- verification --------------------------------------------------------------------------------
FINAL_FEM = {"cases": {"hover": {"mean": 1.0, "std": 0.0}},
             "overall": {"mean": 2.0, "std": 0.5, "J": 2.5},
             "connectivity": {"components": 1, "connected": True}}  # fmt: skip
FEM_EV = {"J": 1.0, "std": 0.1, "evaluator": "fem"}
CONVERGED = {"result": {"iterations": 9, "converged": True, "stopped_by": "rule"}}


def cli_done(final=FINAL_FEM, **over) -> dict:
    """The records of a converged CLI run whose 0/1 design FEM evaluated (test_media_run_state.py
    covers every other state); `over` adds or replaces records."""
    return {"final.json": final, "check.json": {"ok": True}, "history.json": CONVERGED, **over}


def put_records(run: Path, records: dict) -> None:
    for name, doc in records.items():
        put(run / name, json.dumps(doc))


@pytest.mark.parametrize(
    "records, expected, source",
    [
        ({}, "unknown", None),
        ({"runtime.json": {"options": {"name": "cantilever"}}}, "unknown", None),
        (cli_done(), "fem", "final.json"),
        ({"final.json": FINAL_FEM}, "unknown", None),  # FEM numbers, no record of convergence
        (cli_done({"refused": True, "reason": "not connected"}), "refused", "final.json"),
        (cli_done(**{"check.json": {"ok": False}}), "check_failed", "check.json"),
        ({"final.json": {"cases": {}, "overall": {"mean": "NaN", "std": 0}}}, "unknown", None),
        ({"result.json": {"verified": True}}, "unknown", None),  # a claim without numbers
        # another producer: FEM evidence alone is not a result (review I1), its convergence is
        ({"result.json": {"verified": True, "evidence": FEM_EV}}, "unknown", None),
        ({"result.json": {"verified": True, "evidence": FEM_EV, "converged": True}}, "fem",
         "result.json"),
        ({"result.json": {"verified": True, "evidence": FEM_EV,
                          "history": [{"converged": False}, {"converged": True}]}}, "fem",
         "result.json"),
        ({"result.json": {"verified": True, "evidence": FEM_EV,
                          "history": [{"converged": True}, {"converged": False}]}}, "unknown",
         None),
        ({"result.json": {"verified": True, "evidence": {**FEM_EV, "evaluator": "surrogate"}}},
         "unknown", None),
        ({"result.json": {"verified": True, "evidence": {**FEM_EV, "connected": False}}},
         "unknown", None),
        ({"result.json": {"verified": False}}, "unverified", "result.json"),
        ({"result.json": {"evaluator": "surrogate"}}, "unverified", "result.json"),
        (cli_done(**{"run.json": {"synthetic": True}}), "synthetic", "run.json"),
    ],
)  # fmt: skip
def test_verification_from_run_records(lib, records, expected, source):
    a, b, roots, guard = lib
    run = a / "build/runs/cantilever_r1"
    for name, doc in records.items():
        put(run / name, json.dumps(doc))
    put(run / "design.png", b"d")
    item = by_path(scan(roots, guard))["build/runs/cantilever_r1/design.png"][1]
    assert (item["verification"], item["verification_from"]) == (expected, source)


def test_synthetic_path_wins_over_fem_evidence(lib):
    a, b, roots, guard = lib
    put_records(a / "build/runs/r", cli_done())
    put(a / "build/runs/r/SYNTHETIC_cantilever.png", b"s")
    put(a / "build/runs/r/design.png", b"d")
    body = scan(roots, guard)
    got = by_path(body)
    assert got["build/runs/r/SYNTHETIC_cantilever.png"][1]["verification"] == "synthetic"
    assert got["build/runs/r/design.png"][1]["verification"] == "fem"
    run = next(r for p in body["projects"] for r in p["runs"] if r["run_id"] == "wt-a/build/runs/r")
    assert run["verification"] == "synthetic"  # a card is as verified as its least verified file


EVIDENCE = {"J": 1.0, "std": 0.1, "evaluator": "fem"}


@pytest.mark.parametrize(
    "meta, expected",
    [
        ({"synthetic": True, "events": [{"kind": "verified", "data": {"evidence": EVIDENCE}}]},
         "synthetic"),
        ({"synthetic": False, "events": [{"kind": "verified", "data": {"evidence": EVIDENCE}}]},
         "fem"),
        ({"synthetic": False, "events": []}, "unverified"),
        ({"synthetic": False, "events": [{"kind": "verified", "data": {
            "evidence": {**EVIDENCE, "evaluator": "surrogate"}}}]}, "unverified"),
        ({"events": []}, "unknown"),  # an old recording that does not say
    ],
)  # fmt: skip
def test_verification_from_the_recording_sidecar(lib, meta, expected):
    a, b, roots, guard = lib
    run = a / "build/video"
    npz(run / "scene_demo_0_cantilever.npz", {"format": "trabec.viz.recording/3", **meta})
    put(run / "scene_demo_0_cantilever.webm", b"v")
    put(run / "stills/1_cantilever_change.png", b"s")  # a still of that recording's project
    got = by_path(scan(roots, guard))
    video = got["build/video/scene_demo_0_cantilever.webm"][1]
    still = got["build/video/stills/1_cantilever_change.png"][1]
    # a recording alone is no record that the run is a result (review I1/I2): a verified one
    # gives nothing; test_a_verified_recording_needs_a_result_run covers "fem_final"
    assert video["verification"] == ("unknown" if expected == "fem" else expected)
    # a still of the recording inherits synthetic or unverified, never the verified step's "fem"
    assert still["verification"] == ("unknown" if expected == "fem" else expected)
    if expected not in ("unknown", "fem"):
        assert video["verification_from"] == "recording"


def test_a_recording_with_an_oversized_header_is_not_parsed(tmp_path):
    """The header of an .npy is a Python literal, and a crafted one of a few MB (kB in the zip) can
    take the parser all the memory there is; numpy itself refuses more than 10,000 bytes."""
    text = json.dumps({"format": "trabec.viz.recording/3", "synthetic": True})
    assert NPZ_HEADER_MAX_BYTES == 10_000

    def recording(size: int) -> Path:
        head = f"{{'descr': '<U{len(text)}', 'fortran_order': False, 'shape': ()}}".ljust(size)
        path = tmp_path / f"{size}.npz"
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("meta.npy", b"\x93NUMPY\x02\x00" + size.to_bytes(4, "little")
                       + head.encode() + text.encode("utf-32-le"))  # fmt: skip
        return path

    assert _npz_meta(recording(10_000)) == json.loads(text)
    assert _npz_meta(recording(10_001)) is None


def test_fem_is_never_shown_without_evidence(lib):
    """Every way a file can say nothing, or claim without numbers, ends below "fem"."""
    a, b, roots, guard = lib
    put(a / "build/a/design.png", b"1")
    put(a / "build/b/check.json", json.dumps({"ok": True}))
    put(a / "build/b/design.png", b"2")
    put(a / "build/c/result.json", json.dumps({"verified": True, "fem": {"cases": {}}}))
    put(a / "build/c/design.png", b"3")
    put(a / "build/d/verified_fem.png", b"4")
    put(a / "build/e/demo.npz", b"not a zip")
    put(a / "build/e/demo.webm", b"5")
    for _, item in items(scan(roots, guard)):
        assert item["verification"] != "fem", item["path"]


# ---- confinement ---------------------------------------------------------------------------------
def test_symlinks_out_of_the_root_are_skipped_and_counted(lib, tmp_path):
    a, b, roots, guard = lib
    outside = tmp_path / "outside"
    put(outside / "secret.png", b"outside")
    put(outside / "dir/inner.png", b"inner")
    put(a / "build/examples/cantilever.png", b"real")
    (a / "build/examples/leak.png").symlink_to(outside / "secret.png")
    (a / "build/linked_dir").symlink_to(outside / "dir", target_is_directory=True)
    (a / "build/inside.png").symlink_to(a / "build/examples/cantilever.png")
    (a / "build/broken.png").symlink_to(tmp_path / "nope.png")
    body = scan(roots, guard)
    paths = {i["path"] for _, i in items(body)}
    assert "build/examples/leak.png" not in paths
    assert not any(p.startswith("build/linked_dir") for p in paths)
    assert body["hidden"]["reasons"]["outside_root"] == 2
    assert body["hidden"]["reasons"]["unreadable"] == 1
    # a symlink inside the root has the same bytes as its target: one item, two places
    (only,) = [i for _, i in items(body)]
    assert only["places"] == 2


def test_records_outside_the_root_are_not_read(lib, tmp_path):
    a, b, roots, guard = lib
    put(tmp_path / "outside/final.json", json.dumps(FINAL_FEM))
    put(tmp_path / "outside/runtime.json", json.dumps({"options": {"name": "drone_frame"}}))
    run = a / "build/runs/r"
    put(run / "cantilever.png", b"d")
    (run / "final.json").symlink_to(tmp_path / "outside/final.json")
    (run / "runtime.json").symlink_to(tmp_path / "outside/runtime.json")
    pid, item = by_path(scan(roots, guard))["build/runs/r/cantilever.png"]
    assert pid == "cantilever" and item["project_from"] == "name"
    assert item["verification"] == "unknown"


# ---- hash cache ----------------------------------------------------------------------------------
def test_hash_cache_reuses_hashes_on_a_second_scan(lib, monkeypatch):
    a, b, roots, guard = lib
    for k in range(3):
        put(a / f"build/r{k}/cantilever.png", f"p{k}", T0)
    settle()
    cache = HashCache()
    first = scan(roots, guard, cache=cache)
    assert (cache.hits, cache.misses) == (0, 3)

    import dashboard.media as media

    def boom(path, algo):
        raise AssertionError(f"re-hashed {path}")

    monkeypatch.setattr(media, "_hash_file", boom)
    second = scan(roots, guard, cache=cache)
    assert (cache.hits, cache.misses) == (3, 3)
    assert [i["id"] for _, i in items(first)] == [i["id"] for _, i in items(second)]

    monkeypatch.undo()
    put(a / "build/r0/cantilever.png", "changed", T0 + 9)  # new size and mtime: hashed again
    scan(roots, guard, cache=cache)
    assert (cache.hits, cache.misses) == (5, 4)


def test_nothing_on_disk_changes(lib):
    a, b, roots, guard = lib
    put(a / "build/examples/cantilever.png", b"1", T0)
    put(a / "build/video/x.partial.mp4", b"2", T0)
    before = sorted((p, p.stat().st_mtime) for p in a.rglob("*"))
    scan(roots, guard)
    assert sorted((p, p.stat().st_mtime) for p in a.rglob("*")) == before


# ---- fix round 1: per-file FEM evidence, kinds, declared problems, scan hardening ---------------
def test_fem_applies_only_to_the_evaluated_design_in_a_cli_run(lib):
    """Review C1: final.json is the FEM of `design` only; other pictures of the run are 미상."""
    a, b, roots, guard = lib
    run = a / "build/modal/t10/case-00/cantilever_h6"
    put_records(run, cli_done({**FINAL_FEM, "design": "design"}))
    names = (
        "design.png",
        "reference.png",
        "comparison.png",
        "loss_history.png",
        "f2.png",
        "loss_final.png",
        "comparison_final.png",
        "reference_final.png",
        "still_4_final.png",
    )
    for name in names:
        put(run / name, name)
    got = by_path(scan(roots, guard))
    ver = {p.rsplit("/", 1)[1]: i["verification"] for p, (_, i) in got.items()}
    assert ver == {n: "fem" if n == "design.png" else "unknown" for n in names}
    run_card = next(r for p in scan(roots, guard)["projects"] for r in p["runs"])
    assert run_card["verification"] == "unknown"


def test_a_record_can_name_its_evaluated_design(lib):
    a, b, roots, guard = lib
    run = a / "build/runs/cantilever_r2"
    put_records(run, cli_done({**FINAL_FEM, "design": "part"}))
    put(run / "part.png", b"p")
    put(run / "other.png", b"o")
    got = by_path(scan(roots, guard))
    assert got["build/runs/cantilever_r2/part.png"][1]["verification"] == "fem"
    assert got["build/runs/cantilever_r2/other.png"][1]["verification"] == "unknown"


def test_less_verified_verdicts_still_reach_every_file(lib):
    a, b, roots, guard = lib
    run = a / "build/runs/cantilever_r3"
    put(run / "final.json", json.dumps({"refused": True, "design": "design"}))
    put(run / "reference.png", b"r")
    put(run / "design.png", b"d")
    got = by_path(scan(roots, guard))
    assert got["build/runs/cantilever_r3/reference.png"][1]["verification"] == "refused"
    assert got["build/runs/cantilever_r3/design.png"][1]["verification"] == "refused"


def test_live_style_spike_folder_badges_only_the_final_design_and_its_video(lib):
    """Review C1 on the spike layout (spike-scan2to/build/t4): frames, input, voxel and condition
    renders are 미상; still_4_final and the video with its verified recording are FEM 확인."""
    a, b, roots, guard = lib
    run = a / "build/t4"
    put(run / "problem.yaml", "problem: scan_part\n")
    put(run / "result.json", json.dumps({"verified": True, "evidence": EVIDENCE,
                                         "history": [{"converged": True}]}))  # fmt: skip
    put(run / "run.json", json.dumps({"verified": True, "fem_evidence": EVIDENCE,
                                      "video": {"path": "build/t4/scan2to.webm"}}))  # fmt: skip
    npz(run / "recording.npz", {"format": "trabec.viz.recording/3", "synthetic": False,
        "events": [{"kind": "verified", "data": {"evidence": EVIDENCE}}]})  # fmt: skip
    frames = ["f2.png", "f6.png", "f12.png", "f20.png", "f30.png", "still_1_input.png",
              "still_2_voxels.png", "still_3_conditions.png"]  # fmt: skip
    for name in [*frames, "still_4_final.png", "scan2to.webm"]:
        put(run / name, name)
    got = by_path(scan(roots, guard))
    ver = {p.rsplit("/", 1)[1]: i["verification"] for p, (_, i) in got.items()}
    assert {n: ver[n] for n in frames} == dict.fromkeys(frames, "unknown")
    # the video shows the whole history; FEM checked only its final step
    assert ver["scan2to.webm"] == "fem_final"
    assert got["build/t4/scan2to.webm"][1]["verification_from"] == "recording"
    # a still is not the design figure itself (review fix 2: only design pictures qualify)
    assert ver["still_4_final.png"] == "unknown"
    assert "fem" not in ver.values()
    assert {pid for pid, _ in got.values()} == {"scan_part"}


def test_an_example_name_never_makes_a_design_a_still(lib):
    """Review I1: the `_frame` of drone_frame is part of the name, not a frame."""
    a, b, roots, guard = lib
    for name in ("drone_frame.png", "drone_frame_design.png", "drone_frame_still_2.png",
                 "f12.png", "frame_003.png", "drone_frame_loss.png"):  # fmt: skip
        put(a / "build/examples" / name, name)
    kinds = {p.rsplit("/", 1)[1]: i["kind"] for p, (_, i) in by_path(scan(roots, guard)).items()}
    assert kinds == {"drone_frame.png": "design", "drone_frame_design.png": "design",
                     "drone_frame_still_2.png": "still", "f12.png": "still",
                     "frame_003.png": "still", "drone_frame_loss.png": "graph"}  # fmt: skip


def test_a_run_folders_own_problem_yaml_makes_a_project(lib):
    """Review I2: `problem: scan_part` in a run folder is a project without problems/scan_part.
    The name-token rule still uses only problems/: a folder called scan_part elsewhere is other."""
    a, b, roots, guard = lib
    put(a / "build/t4/problem.yaml", "# from the scan\nproblem: scan_part\nh_mm: 3\n")
    put(a / "build/t4/still_4_final.png", b"1")
    put(a / "build/t4/stills/x.png", b"2")
    put(a / "build/scan_part/loose.png", b"3")  # no yaml here: rule 3 knows only problems/
    put(a / "build/x/solid.yaml", "name: solid\n")  # not a problem spec key
    put(a / "build/x/fig.png", b"4")
    body = scan(roots, guard)
    got = by_path(body)
    assert got["build/t4/still_4_final.png"][0] == "scan_part"
    assert got["build/t4/still_4_final.png"][1]["project_from"] == "scene:problem.yaml"
    assert got["build/t4/stills/x.png"][0] == "scan_part"
    assert got["build/scan_part/loose.png"][0] == "other"
    assert got["build/x/fig.png"][0] == "other"
    ids = [p["id"] for p in body["projects"]]
    assert "scan_part" in ids and "solid" not in ids and ids[-1] == "other"


def test_symlinked_build_and_in_root_dir_links_are_counted(lib, tmp_path):
    """Review Minors 2 and 3: a build/ that links outside is not walked; a dir link that stays
    inside the root is not followed but counted."""
    a, b, roots, guard = lib
    put(tmp_path / "elsewhere/build/x.png", b"x")
    (b / "build").symlink_to(tmp_path / "elsewhere/build", target_is_directory=True)
    put(a / "results/r.png", b"r")
    put(a / "build/real/cantilever.png", b"c")
    (a / "build/latest").symlink_to(a / "results", target_is_directory=True)
    body = scan(roots, guard)
    assert [i["path"] for _, i in items(body)] == ["build/real/cantilever.png"]
    assert body["hidden"]["reasons"] == {"outside_root": 1, "link_in_root": 1}


def test_a_symlinked_problems_dir_leaks_no_names(lib, tmp_path):
    """Review Minor 4."""
    a, b, roots, guard = lib
    put(tmp_path / "out/leaked_name.yaml", "problem: leaked_name\n")
    (b / "problems/linked.yaml").symlink_to(tmp_path / "out/leaked_name.yaml")
    c = tmp_path / "wt-c"
    (c / "build").mkdir(parents=True)
    (c / "problems").symlink_to(tmp_path / "out", target_is_directory=True)
    body = scan([*roots, Root("wt-c", c.resolve())], guard)
    ids = {p["id"] for p in body["projects"]}
    assert "leaked_name" not in ids and "linked" not in ids


def test_the_visit_cap_is_reported(lib, monkeypatch):
    """Review Minor 5."""
    import dashboard.media as media

    a, b, roots, guard = lib
    for k in range(5):
        put(a / f"build/r/cantilever_{k}.png", f"{k}")
    monkeypatch.setattr(media, "MAX_FILES_VISITED", 3)
    body = scan(roots, guard)
    assert body["hidden"]["reasons"].get("truncated") == 1
    assert len(items(body)) == 3


# ---- fix round 2 --------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "name", ["design.png", "design_final.png", "final.png", "final_design.png"]
)
def test_final_design_pictures_take_the_record_evidence(lib, name):
    a, b, roots, guard = lib
    run = a / "build/runs/cantilever_r4"
    put_records(run, cli_done())
    put(run / name, name)
    item = by_path(scan(roots, guard))[f"build/runs/cantilever_r4/{name}"][1]
    assert (item["kind"], item["verification"]) == ("design", "fem")


def test_only_a_fem_record_can_name_the_evaluated_design(lib):
    """Review fix 1 Minor 1: a non-FEM record's `design` key names nothing."""
    a, b, roots, guard = lib
    run = a / "build/runs/cantilever_r5"
    put_records(run, cli_done(**{"check.json": {"ok": True, "design": "reference"}}))
    put(run / "reference.png", b"r")
    item = by_path(scan(roots, guard))["build/runs/cantilever_r5/reference.png"][1]
    assert item["verification"] == "unknown"


def test_a_folder_declaring_problem_other_does_not_duplicate_other(lib):
    """Review fix 1 Minor 2."""
    a, b, roots, guard = lib
    put(a / "build/x/problem.yaml", "problem: other\n")
    put(a / "build/x/fig.png", b"f")
    ids = [p["id"] for p in scan(roots, guard)["projects"]]
    assert ids.count("other") == 1
    assert by_path(scan(roots, guard))["build/x/fig.png"][0] == "other"


def test_fem_final_ranks_between_unknown_and_fem(lib):
    """A card with a FEM-checked design and a final-step-verified video reads 최종 FEM 확인."""
    a, b, roots, guard = lib
    run = a / "build/runs/cantilever_r6"
    put_records(run, cli_done())
    put(run / "design.png", b"d")
    npz(run / "movie.npz", {"format": "trabec.viz.recording/3", "synthetic": False,
        "events": [{"kind": "verified", "data": {"evidence": EVIDENCE}}]})  # fmt: skip
    put(run / "movie.webm", b"m")
    card = next(r for p in scan(roots, guard)["projects"] for r in p["runs"])
    assert {i["path"].rsplit("/", 1)[1]: i["verification"] for i in card["items"]} == {
        "design.png": "fem", "movie.webm": "fem_final"}  # fmt: skip
    assert card["verification"] == "fem_final"


# ---- fix round 3: an allow-list of design names ------------------------------------------------
@pytest.mark.parametrize(
    "name",
    ["references_final.png", "comparisons_final.png", "inputs_final.png", "refs_final.png",
     "target_final.png", "x_final.png", "bracket_final.png", "design_v2.png", "final_x.png"],
)  # fmt: skip
def test_any_other_name_in_a_fem_run_is_unknown(lib, name):
    """Review fix 2 Important 1: run-record FEM evidence applies only to the allow-listed design
    names and to the file the record names; every other name is 미상, whatever its stem."""
    a, b, roots, guard = lib
    run = a / "build/runs/cantilever_r7"
    put_records(run, cli_done({**FINAL_FEM, "design": "design"}))
    put(run / name, name)
    item = by_path(scan(roots, guard))[f"build/runs/cantilever_r7/{name}"][1]
    assert item["verification"] == "unknown"


@pytest.mark.parametrize("rel", ["stills/final.png", "frames/design.png", "stills/part.png"])
def test_a_still_never_takes_the_record_evidence(lib, rel):
    """Review fix 2 Minor 1: a still named like the design (or like the named design) is not it."""
    a, b, roots, guard = lib
    run = a / "build/runs/cantilever_r8"
    put_records(run, cli_done({**FINAL_FEM, "design": "part"}))
    put(run / rel, rel)
    item = by_path(scan(roots, guard))[f"build/runs/cantilever_r8/{rel}"][1]
    assert (item["kind"], item["verification"]) == ("still", "unknown")


def test_design_names_are_pictures_the_library_lists():
    """Every allow-listed design name has a media suffix; one that does not could never match."""
    from dashboard.media import DESIGN_NAMES, MEDIA_SUFFIXES

    assert all(Path(n).suffix in MEDIA_SUFFIXES for n in DESIGN_NAMES)


def test_a_reference_shape_is_given_not_an_outcome(lib):
    """R7-23: reference.png beside a run's records shows the shape the run was given. Its state says
    nothing about the run's own design; a refused reference and synthetic data still do."""
    a, _, roots, guard = lib
    for name, over in {
        "late": {"history.json": {"result": {"converged": False, "stopped_by": "max_iter"}}},
        "done": {},
        "refused": {"reference.json": {"refused": True}},
        "both": {
            "reference.json": {"refused": True},
            "history.json": {"result": {"converged": False, "stopped_by": "max_iter"}},
        },
        "made": {"history.json": {**CONVERGED, "synthetic": True}},
    }.items():
        put_records(a / "build/runs" / name, cli_done(**over))
        for pic in ("reference", "reference_v2", "design", "references_final"):
            put(a / f"build/runs/{name}/{pic}.png", f"{name} {pic}")
    put(a / "build/notes/reference.png", b"nobody's run")
    body = scan(roots, guard)
    given = {i["path"] for _, i in items(body) if i["given"]}
    given |= {i["path"] for p in body["projects"] for r in p["runs"] for i in r["older_items"]
              if i["given"]}  # fmt: skip
    assert given == {
        f"build/runs/{n}/reference{v}.png" for n in ("late", "done") for v in ("", "_v2")
    }
    design = by_path(body)["build/runs/late/design.png"][1]
    assert design["verification"] == "unconverged" and design["given"] is False
