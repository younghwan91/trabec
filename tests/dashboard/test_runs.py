"""Runs: Modal batches and local histories, every field from a file or null."""

import json
import shutil

import pytest

from dashboard.runs import collect_runs, curve, local_status, stamp_iso


@pytest.fixture
def runs(roots, guard):
    out = collect_runs(roots, guard, max_points=200)
    assert out["errors"] == []
    return {r["id"]: r for r in out["runs"]}


def test_opt_run_case_with_history(runs):
    r = runs["wt-a/t8r5-drone-h6-gpu-20261220T150126Z/case-00"]
    assert r["source"] == "modal" and r["kind"] == "script"
    assert r["example"] == "drone_frame" and r["h_mm"] == 6.0
    assert r["device"] == "cuda (Tesla T4)" and r["gpu"] == "T4"
    assert r["iterations"] == 190 and r["stopped_by"] == "rule" and r["converged"] is True
    assert r["converged_by"] == "objective"
    assert r["seconds"] == pytest.approx(226.58300965799998) and r["seconds_from"] == "run"
    assert r["wall_seconds"] == pytest.approx(234.983651092)
    assert r["J0"] == pytest.approx(5.456730794566594)
    assert r["j_ratio"] == pytest.approx(2.3135083220412924 / 5.456730794566594)
    assert r["refused"].startswith("evaluate_binary")
    assert r["started_at"] == "2026-12-20T15:01:26+00:00"
    assert r["history"] == "build/modal/t8r5-drone-h6-gpu-20261220T150126Z/case-00/run/history.json"
    assert r["curve"][0] == {"iteration": 0, "j_ratio": 1.0}
    assert len(r["curve"]) == 5
    assert r["batch_usd"] == pytest.approx(0.05038914432150788)
    assert r["batch_usd_estimate"] is True and r["batch_cases"] == 1


def test_cli_case_reads_dict_history(runs):
    r = runs["wt-b/t10-drone-h6-20261220T140636Z/case-00"]
    assert r["kind"] == "cli" and r["example"] == "drone_frame" and r["h_mm"] == 6.0
    assert r["iterations"] == 30 and r["stopped_by"] is None and r["converged"] is False
    assert r["J_final"] == pytest.approx(94.63876100395377)
    assert r["converged_by"] is None and r["seconds"] == pytest.approx(150.849718467)
    assert len(r["curve"]) == 3


def test_pytest_case_has_nulls_not_guesses(runs):
    r = runs["wt-a/t8-slow-20261220T140836Z/case-00"]
    assert r["kind"] == "tests"
    assert r["seconds"] == r["wall_seconds"] == pytest.approx(175.112446912)
    assert r["seconds_from"] == "wall"
    nulls = ("example", "h_mm", "iterations", "stopped_by", "J0", "J_final", "j_ratio")
    for key in nulls:
        assert r[key] is None, key
    assert r["curve"] == [] and r["history"] is None


def test_local_history_row(runs):
    r = runs["wt-a/build/local/run1/history.json"]
    assert r["source"] == "local" and r["example"] == "drone_frame"
    assert r["iterations"] == 30 and r["seconds"] is None and r["seconds_from"] is None
    assert r["batch_usd"] is None
    assert r["batch_usd_estimate"] is False
    # no exit code on a local run: a written result means it finished, never "failed"
    assert r["returncode"] is None and r["status"] == "ok"


def test_local_row_fields_are_typed(roots, guard):
    """A dict or string where a bool or a name belongs is null, never passed to the page."""
    doc = {"result": {"converged": "yes", "converged_by": {"rule": 1}}, "rows": []}
    path = roots[0].path / "build/local/odd/history.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(doc))
    rows = {r["id"]: r for r in collect_runs(roots, guard)["runs"]}
    r = rows["wt-a/build/local/odd/history.json"]
    assert r["converged"] is None and r["converged_by"] is None


@pytest.mark.parametrize(
    "meta, status",
    [
        ({"result": {"iterations": 3}}, "ok"),
        ({}, "unknown"),  # a bare list of rows records nothing about how it ended
        ({"status": "failed", "result": {}}, "failed"),
        ({"result": {"status": "completed"}}, "ok"),
        ({"status": "weird"}, "unknown"),
    ],
)
def test_local_status_never_guesses_failure(meta, status):
    assert local_status(meta) == status


def test_modal_status_follows_the_exit_code(runs):
    assert runs["wt-a/t8r5-drone-h6-gpu-20261220T150126Z/case-00"]["status"] == "ok"


def test_newest_first(roots, guard):
    stamps = [r["started_at"] for r in collect_runs(roots, guard)["runs"]]
    assert stamps == sorted(stamps, reverse=True)


def test_bad_json_is_an_error_not_a_crash(roots, guard):
    p = roots[0].path / "build/modal/t8-slow-20261220T140836Z/case-01.json"
    p.write_text("{oops")
    out = collect_runs(roots, guard)
    assert any("case-01.json" in e for e in out["errors"])


# from <tree>/roots/wt-a/build/modal/<batch>/case-00/: five `..` reach roots/, six reach <tree>/
@pytest.mark.parametrize(
    "key", ["ABS", "../" * 6 + "outside/history.json", "../" * 5 + "history.json"]
)
def test_case_outputs_outside_the_root_are_never_read(tree, roots, guard, key):
    """Regression: a case record's `outputs` key is joined onto the case dir; an absolute or `../`
    key must not lead out of the root, and must not fail the other runs."""
    outside = tree / "outside" / "history.json"
    outside.parent.mkdir(exist_ok=True)
    outside.write_text(json.dumps([{"J": 1.0, "J0": 2.0}, {"J": 0.5, "J0": 2.0}]))
    # next to the root dirs (in roots/, inside no root)
    (tree / "roots" / "history.json").write_text(outside.read_text())
    key = str(outside) if key == "ABS" else key
    case_path = roots[0].path / "build/modal/t8r5-drone-h6-gpu-20261220T150126Z/case-00.json"
    case = json.loads(case_path.read_text())
    case["outputs"] = {key: 10}
    case_path.write_text(json.dumps(case))
    read = []
    real = guard.read_json
    guard.read_json = lambda p, *a, **k: read.append(p) or real(p, *a, **k)
    out = collect_runs(roots, guard)
    assert out["errors"] == []
    assert read and all(any(p.resolve().is_relative_to(r.path) for r in roots) for p in read)
    row = {r["id"]: r for r in out["runs"]}["wt-a/t8r5-drone-h6-gpu-20261220T150126Z/case-00"]
    assert row["history"] is None and row["curve"] == []
    assert any("outside the root" in w for w in out["warnings"])
    assert len(out["runs"]) == 4  # every other run is still there


def test_one_broken_case_is_an_error_line_not_a_500(roots, guard, monkeypatch):
    import dashboard.runs as runs_mod

    real = runs_mod.run_from_case

    def boom(case, case_path, *a, **k):
        if case_path.parent.name.startswith("t8-slow"):
            raise ValueError("bad record")
        return real(case, case_path, *a, **k)

    monkeypatch.setattr(runs_mod, "run_from_case", boom)
    out = collect_runs(roots, guard)
    assert any("t8-slow" in e and "bad record" in e for e in out["errors"])
    assert len(out["runs"]) == 3


def test_curve_thins_to_max_points_keeping_ends():
    rows = [{"iteration": i, "J": 10.0 - i * 0.01, "J0": 10.0} for i in range(1000)]
    pts = curve(rows, 50)
    assert len(pts) == 50 and pts[0]["iteration"] == 0 and pts[-1]["iteration"] == 999
    assert curve([{"J": 1.0, "J0": 0.0}, {"J": None, "J0": 1.0}], 10) == []


def test_stamp():
    assert stamp_iso("smoke + h3") is None
    assert stamp_iso("t-20261220T000000Z") == "2026-12-20T00:00:00+00:00"


def test_the_same_batch_in_two_roots_is_one_run(tree, guard):
    """Worktrees made from each other carry copies of the same Modal batch: one row per
    out_dir + case (the first root's copy), the others listed as its copies."""
    from dashboard.files import Root

    src = tree / "roots/wt-a/build/modal/t8r5-drone-h6-gpu-20261220T150126Z"
    c = tree / "roots/wt-c"
    shutil.copytree(src, c / "build/modal" / src.name)
    roots = [Root(n, (tree / "roots" / n).resolve()) for n in ("wt-a", "wt-b", "wt-c")]
    out = collect_runs(roots, guard)
    ids = [r["id"] for r in out["runs"]]
    assert "wt-c/t8r5-drone-h6-gpu-20261220T150126Z/case-00" not in ids
    kept = next(r for r in out["runs"] if r["out_dir"] == src.name)
    assert kept["id"] == "wt-a/t8r5-drone-h6-gpu-20261220T150126Z/case-00"
    assert kept["copies"] == ["wt-c/t8r5-drone-h6-gpu-20261220T150126Z/case-00"]
    assert out["duplicates_dropped"] == 1
    assert all(r["copies"] == [] for r in out["runs"] if r is not kept)


def test_a_copy_with_the_design_wins_over_one_without(tree, guard):
    """The kept copy is one the 3D view can open, when only a later root has the design."""
    from dashboard.files import Root

    src = tree / "roots/wt-a/build/modal/t8r5-drone-h6-gpu-20261220T150126Z"
    c = tree / "roots/wt-c/build/modal" / src.name
    shutil.copytree(src, c)
    (c / "case-00/run/design.stl").write_text("solid x\nendsolid x\n")
    roots = [Root(n, (tree / "roots" / n).resolve()) for n in ("wt-a", "wt-c")]
    kept = [r for r in collect_runs(roots, guard)["runs"] if r["out_dir"] == src.name]
    assert len(kept) == 1 and kept[0]["root"] == "wt-c" and kept[0]["design"]
    assert kept[0]["copies"] == ["wt-a/t8r5-drone-h6-gpu-20261220T150126Z/case-00"]


def test_local_runs_with_the_same_path_in_two_roots_stay_apart(tree, guard):
    """A local run's path is no run identity (two worktrees may each run build/local/run1)."""
    from dashboard.files import Root

    shutil.copytree(tree / "roots/wt-a/build/local", tree / "roots/wt-c/build/local")
    roots = [Root(n, (tree / "roots" / n).resolve()) for n in ("wt-a", "wt-c")]
    local = [r for r in collect_runs(roots, guard)["runs"] if r["source"] == "local"]
    assert len(local) == 2


def test_the_main_checkout_copy_is_kept_over_a_worktree_copy(tree, guard):
    """Among copies the 3D view opens equally, the main checkout's (its `.git` is a folder; a
    worktree's is a file) is kept, so a row's id outlives the temporary worktrees."""
    from dashboard.files import Root

    src = tree / "roots/wt-a/build/modal/t8r5-drone-h6-gpu-20261220T150126Z"
    main = tree / "roots/main"
    shutil.copytree(src, main / "build/modal" / src.name)
    (main / ".git").mkdir()
    (tree / "roots/wt-a/.git").write_text("gitdir: ../main/.git/worktrees/wt-a\n")
    roots = [Root(n, (tree / "roots" / n).resolve()) for n in ("wt-a", "main")]
    kept = [r for r in collect_runs(roots, guard)["runs"] if r["out_dir"] == src.name]
    assert [r["root"] for r in kept] == ["main"]
    assert kept[0]["copies"] == ["wt-a/t8r5-drone-h6-gpu-20261220T150126Z/case-00"]


def test_a_linked_design_stays_in_its_own_case_folder(tree, guard):
    """A Modal case whose design.stl links to a FEM-checked batch's file keeps its own folder's
    design path and its own folder's label: the checked batch reads "fem", the linking one (its
    own history, no FEM records) does not (runs.py does not follow the link to the target)."""
    from dashboard import media
    from dashboard.files import Root
    from tests.dashboard.test_media_run_state import done

    src = tree / "roots/wt-a/build/modal/t8r5-drone-h6-gpu-20261220T150126Z"
    other = src.parent / "t8r5-link-20261221T000000Z"
    shutil.copytree(src, other)  # its own history.json only
    case = json.loads((other / "case-00.json").read_text())  # names its design: _find_output
    case["outputs"]["run/design.stl"] = 1
    (other / "case-00.json").write_text(json.dumps(case))
    for name, doc in done().items():
        (src / "case-00/run" / name).write_text(json.dumps(doc))
    (src / "case-00/run/design.stl").write_text("solid x\nendsolid x\n")
    (other / "case-00/run/design.stl").symlink_to(src / "case-00/run/design.stl")
    roots = [Root("wt-a", (tree / "roots/wt-a").resolve())]
    rows = {r["out_dir"]: r for r in collect_runs(roots, guard)["runs"]}
    assert rows[src.name]["verification"] == "fem"
    row = rows[other.name]
    assert row["design"]["path"] == f"build/modal/{other.name}/case-00/run/design.stl"
    own = media.folder_label(roots[0], guard, f"build/modal/{other.name}/case-00/run")
    assert row["verification"] != "fem" and own[0] != "fem" and row["linked"] is True
