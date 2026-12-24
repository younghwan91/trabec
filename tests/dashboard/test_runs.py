"""Runs: Modal batches and local histories, every field from a file or null."""

import json
import shutil

import pytest

from dashboard.runs import collect_runs, curve, error_text, local_status, stamp_iso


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
    """By the start, or by the last file time of a local run without one."""
    stamps = [r["started_at"] or r["written_at"] for r in collect_runs(roots, guard)["runs"]]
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


def _case(roots, name: str, case: dict, files: dict | None = None) -> None:
    """A one-case Modal batch of root wt-a; `files` go to its case-00/run/ and are its outputs."""
    batch = roots[0].path / "build/modal" / name
    (batch / "case-00/run").mkdir(parents=True)
    for n, doc in (files or {}).items():
        (batch / "case-00/run" / n).write_text(json.dumps(doc))
    case = {"args": ["-m", "trabec.cli", "p0", "run"], "returncode": 0,
            "outputs": {f"run/{n}": 1 for n in files or {}}, **case}  # fmt: skip
    (batch / "summary.json").write_text(json.dumps({"cases": 1}))
    (batch / "case-00.json").write_text(json.dumps(case))


def _row(roots, guard, rid: str) -> dict:
    return {r["id"]: r for r in collect_runs(roots, guard)["runs"]}[rid]


STEPS = [{"iteration": 0, "J": 8.0, "J0": 8.0}, {"iteration": 9, "J": 0.4, "J0": 8.0}]
FINAL = {"cases": {}, "overall": {"mean": 0.3, "std": 0.02, "J": 0.32},
         "connectivity": {"connected": True}}  # fmt: skip


@pytest.mark.parametrize(
    "line, final, ratio, of",
    [
        ({"J0": 8.0, "J_final": 0.32}, None, 0.04, "design"),  # the CLI's own line
        ({"J0": 8.0}, FINAL, 0.04, "design"),  # the line lost it, the folder's record has it
        ({"J0": 8.0, "J_run_last": 0.4}, None, 0.05, "step"),  # tools/opt_run.py
        ({"J0": 8.0, "J_final": None, "refused": "split"}, {"refused": True}, 0.05, "step"),
        ({}, None, 0.05, "step"),  # killed: only its history is left
    ],
)
def test_a_modal_ratio_says_what_it_measures(roots, guard, line, final, ratio, of):
    files = {"history.json": {"rows": STEPS}, **({"final.json": final} if final else {})}
    _case(roots, "ratio-20261222T010000Z", {"json": line}, files)
    r = _row(roots, guard, "wt-a/ratio-20261222T010000Z/case-00")
    assert r["j_ratio"] == pytest.approx(ratio) and r["j_ratio_of"] == of
    assert r["curve"][-1]["j_ratio"] == pytest.approx(0.05)  # the curve keeps its own values


def test_no_ratio_measures_nothing(runs):
    assert runs["wt-a/t8-slow-20261220T140836Z/case-00"]["j_ratio_of"] is None


@pytest.mark.parametrize(
    "final, stopped, ratio, of",
    [
        (FINAL, "rule", 0.04, "design"),
        (None, "rule", 0.05, "step"),
        ({"refused": True, "by": "evaluate_binary"}, "max_iter", 0.05, "step"),
        ({**FINAL, "connectivity": {"connected": False}}, "rule", 0.05, "step"),
        ({**FINAL, "evaluator": "surrogate"}, "rule", 0.05, "step"),
        ({**FINAL, "overall": {"mean": 0.3, "std": 0.02}}, "rule", 0.05, "step"),
        (FINAL, "running", 0.05, "step"),  # final.json is an earlier run's
    ],
)
def test_a_local_ratio_reads_the_design_from_final_json(roots, guard, final, stopped, ratio, of):
    d = roots[0].path / "build/runs/ratio"
    d.mkdir(parents=True)
    doc = {"rows": STEPS, "result": {"stopped_by": stopped}}
    (d / "history.json").write_text(json.dumps(doc))
    if final:
        (d / "final.json").write_text(json.dumps(final))
    r = _row(roots, guard, "wt-a/build/runs/ratio/history.json")
    assert r["j_ratio"] == pytest.approx(ratio) and r["j_ratio_of"] == of


def test_a_linked_final_json_is_another_runs_value(roots, guard):
    d = roots[0].path / "build/runs/linked"
    d.mkdir(parents=True)
    (d / "history.json").write_text(json.dumps({"rows": STEPS, "result": {}}))
    (d.parent / "other.json").write_text(json.dumps(FINAL))
    (d / "final.json").symlink_to(d.parent / "other.json")
    assert _row(roots, guard, "wt-a/build/runs/linked/history.json")["j_ratio_of"] == "step"


def test_a_failed_case_tells_why(roots, guard):
    """stderr first, else stdout; the last lines, short; nothing for a run that did not fail."""
    _case(roots, "e1-20261222T010000Z", {"returncode": None, "stdout": "....",
                                         "stderr_tail": "timed out after 520.0 s"})  # fmt: skip
    stdout = "\n".join(f"FAILED t.py::t{i}" for i in range(50)) + "\n50 failed in 3s\n"
    _case(roots, "e2-20261222T010000Z", {"returncode": 1, "stderr_tail": " \n", "stdout": stdout})
    _case(roots, "e3-20261222T010000Z", {"returncode": 0, "stderr_tail": "a warning"})
    _case(
        roots, "e4-20261222T010000Z", {"returncode": 1, "stderr_tail": "ValueError: " + "x " * 900}
    )
    _case(roots, "e5-20261222T010000Z", {"returncode": 1, "stderr_tail": {"odd": 1}})
    tail = [_row(roots, guard, f"wt-a/e{k}-20261222T010000Z/case-00")["error_tail"]
            for k in range(1, 6)]  # fmt: skip
    assert tail[0] == "timed out after 520.0 s"
    lines = tail[1].splitlines()
    assert lines[-1] == "50 failed in 3s" and 3 <= len(lines) <= 8
    assert tail[2] is None and tail[4] is None
    assert tail[3].startswith("ValueError: x") and len(tail[3]) <= 600


@pytest.mark.parametrize(
    "line",
    [
        "MODAL_TOKEN_ID=ak-1",
        "Authorization: Bearer abc",
        "password hunter2",
        "db_passwd: x",
        '{"api_key": "x"}',
        "AWS_SECRET_ACCESS_KEY=x",
        "SIGNING_KEY = x",
        "cloning https://me:pw@example.com/repo.git",
        "GET https://example.com/a?X-Amz-Signature=abc",
        "using sk-ant-api03-abcdefgh",
        "ghp_abcdefghijklmnop1234",
        "got eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.abc",
        "value 9f86d081884c7d659a2feaa0c55ad015a3bf4f1b",
        "\x1b[31mTOK\x1b[0mEN=abc",
    ],
)
def test_error_text_drops_a_line_that_may_carry_a_secret(line):
    assert error_text(f"before\n{line}\nValueError: bad") == "before\nValueError: bad"


def test_error_text_drops_a_private_key_block_even_when_cut():
    head, tail = "-----BEGIN RSA PRIVATE KEY-----", "-----END RSA PRIVATE KEY-----"
    assert error_text(f"a\n{head}\nMIIabc\nxyz=\n{tail}\nb") == "a\nb"
    assert error_text(f"xyz=\n{tail}\nb") == "b"
    assert error_text(f"a\n{head}\nMIIabc") == "a"
    assert error_text("password:\nhunter2\nb") == "b"  # the value on the next line


def test_error_text_keeps_the_words_of_an_ordinary_failure():
    text = (
        "ValueError: problem: missing keys ['h_mm', 'k'], unknown keys ['cases']\n"
        "KeyError: 'h_mm'\n"
        "FAILED tests/fem/test_solve.py::test_float32_converges_on_high_contrast[3e-5]"
    )
    assert error_text(text) == text


def test_an_editor_run_takes_its_problem_from_the_scene_it_froze(roots, guard):
    """A job that stopped before it wrote a record still says which problem it ran, and its number;
    a scene its arguments do not name is not taken for it."""
    root = roots[0].path
    scene = "build/editor/jobs/0007/scene.yaml"
    (root / scene).parent.mkdir(parents=True)
    (root / scene).write_text("schema: trabec.scene/1\nname: wall_bracket\n")
    for folder, asked in (
        ("editor-0007-20261222T020304Z", scene),
        ("editor-0007-20261222T030405Z", "x"),
    ):
        batch = root / "build/modal" / folder
        batch.mkdir(parents=True)
        (batch / "summary.json").write_text("{}")
        case = {"args": ["-m", "trabec.cli", "p0", "run", asked, "--h", "5.0"], "returncode": 1}
        (batch / "case-00.json").write_text(json.dumps(case))
    rows = {r["out_dir"]: r for r in collect_runs(roots, guard)["runs"] if r["source"] == "modal"}
    named, other = rows["editor-0007-20261222T020304Z"], rows["editor-0007-20261222T030405Z"]
    assert (named["example"], named["h_mm"], named["job"]) == ("wall_bracket", 5.0, 7)
    assert (other["example"], other["job"]) == (None, 7)
    assert {r["job"] for r in rows.values() if not r["editor"]} == {None}


def _suite(root, name="pytest-20261221T173936Z", **over):
    """A batch that wrote only its summary (the runner's remote test runs)."""
    doc = {"gpu": "none", "phase": "P1", "args": ["-m", "pytest", "-q"], "cpu": 8.0, "cases": 1,
           "usd": 0.035, "estimate": True, "final": {"returncode": 1, "wall_seconds": 234.6},
           "pytest_summary": "2 failed, 1381 passed, 45 skipped in 227.74s (0:03:47)",
           **over}  # fmt: skip
    path = root.path / "build/modal" / name / "summary.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({k: v for k, v in doc.items() if v is not None}))
    return f"{root.id}/{name}/summary"


@pytest.mark.parametrize(
    "over, status, code, tail",
    [
        ({}, "failed", 1, "2 failed, 1381 passed, 45 skipped in 227.74s (0:03:47)"),
        ({"final": {"returncode": 0, "wall_seconds": 9.0}}, "ok", 0, None),
        ({"pytest_summary": None}, "failed", 1, None),
        ({"final": None, "returncodes": [0, 0]}, "ok", 0, None),
        ({"final": None, "returncodes": [0, 2], "pytest_summary": None}, "failed", 2, None),
        # nothing says how it ended: neither a failure nor a success
        ({"final": None, "pytest_summary": None}, "unknown", None, None),
    ],
)
def test_a_batch_without_case_files_is_one_row(roots, guard, over, status, code, tail):
    rid = _suite(roots[0], **over)
    out = collect_runs(roots, guard)
    r = next(r for r in out["runs"] if r["id"] == rid)
    assert out["errors"] == []
    assert (r["status"], r["returncode"], r["error_tail"]) == (status, code, tail)
    assert (r["kind"], r["case"], r["source"], r["batch_cases"]) == ("tests", None, "modal", 1)
    assert (r["batch_usd"], r["batch_usd_estimate"]) == (0.035, True)
    assert r["started_at"] == "2026-12-21T17:39:36+00:00" and r["design"] is None


def test_a_copy_with_the_case_files_stands_for_the_bare_one(roots, guard):
    """One worktree kept the case files and the other the summary only: one run, not two."""
    name = "pytest-20261221T173936Z"
    bare, _ = _suite(roots[0], name), _suite(roots[1], name)
    case = {"args": ["-m", "pytest"], "returncode": 1, "stdout": "x"}
    (roots[1].path / "build/modal" / name / "case-00.json").write_text(json.dumps(case))
    out = collect_runs(roots, guard)
    (r,) = [r for r in out["runs"] if r["out_dir"] == name]
    assert r["case"] == "case-00" and r["copies"] == [bare]
    assert out["duplicates_dropped"] == 1
