"""`trabec p0` on scene files (`schema: trabec.scene/1`): a run, a resume and q4 work end to end
on a scene a person confirmed, and the conditions a session or a q4 design is reused under fix the
scene's content. The editor's own command line (dashboard/editor/jobs.py `submit_command`,
split as the Modal runner splits it) runs here, small, so a scene job cannot fail on the runner
for a reason a local run would have shown (editor job 0001, 2026-12-22: `_conditions` read the
scene as a problem file)."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest
import torch

from trabec import cli
from trabec.problem.scene import read_yaml
from trabec.problem.scene_confirm import conditions_digest, write_confirmation

ROOT = Path(__file__).resolve().parents[1]
SCENE = ROOT / "problems" / "scenes" / "cantilever.yaml"
LEGACY = ROOT / "problems" / "cantilever.yaml"
COARSE = ["--h", "5"]  # 12 x 4 x 4 cells
RUN_OUTPUTS = {"x.pt", "rho.pt", "history.json", "design.stl", "design.png", "scene.json",
               "session.pt", "check.json", "final.json", "runtime.json"}  # fmt: skip


@pytest.fixture
def full_material(monkeypatch):
    """binarize to every design and solid cell: always connected, cheap and deterministic.

    Only for tests of the conditions plumbing (run, resume, q4), which need exit 0 to assert the
    outputs and step counts whatever a few-step design is: unpatched, the cantilever scene at
    h 5 mm is refused (0/1 cut not connected, exit 3) at 3 and at 30 steps. The editor-argv
    guard runs unpatched."""
    from trabec.topopt import optimize as opt

    monkeypatch.setattr(opt, "binarize", lambda rho, domain, vf: domain.design | domain.solid)


def _confirmed_scene(path: Path, author: str = "editor") -> Path:
    """The cantilever scene sample at `path`, written by `author` (the problem editor by
    default), confirmed as a person at the terminal would (the digest they were shown)."""
    text = SCENE.read_text()
    assert text.count("author: human") == 1
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text.replace("author: human", f"author: {author}"))
    write_confirmation(path, "test", digest=conditions_digest(read_yaml(path), path.parent))
    return path


def _summary(capsys) -> dict:
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def test_run_on_a_confirmed_scene(tmp_path, full_material, capsys):
    scene = _confirmed_scene(tmp_path / "scene.yaml")
    out = tmp_path / "run"
    argv = ["p0", "run", str(scene), "--out", str(out), *COARSE, "--max-iter", "3", "--live"]
    assert cli.main(argv) == cli.EXIT_OK
    assert RUN_OUTPUTS <= {p.name for p in out.iterdir()}
    summary = _summary(capsys)
    assert summary["command"] == "run" and summary["iterations"] >= 1
    saved = torch.load(out / "session.pt", weights_only=True)
    file = saved["conditions"]["scene_file"]
    assert file["name"] == "cantilever" and file["schema"] == "trabec.scene/1"
    raw = read_yaml(scene)
    assert file["conditions_digest"] == conditions_digest(raw, scene.parent)
    assert file["content_sha256"].startswith("sha256:")
    assert "problem_file" not in saved["conditions"]


def test_resume_of_a_scene_refuses_a_changed_scene(tmp_path, full_material, capsys):
    """A scene run continues as itself: a comment or a new confirmation of the same conditions
    leaves it resumable; a changed material (not covered by the confirmation, so the scene stays
    confirmed) is other conditions."""
    scene = _confirmed_scene(tmp_path / "scene.yaml")
    out = tmp_path / "run"
    args = ["p0", "run", str(scene), "--out", str(out), *COARSE, "--max-iter", "3"]
    assert cli.main([*args, "--max-seconds", "1e-9"]) == cli.EXIT_OK
    assert _summary(capsys)["stopped_by"] == "max_seconds"
    scene.write_text("# a comment\n" + scene.read_text())
    assert cli.main([*args, "--max-seconds", "1e-9", "--resume"]) == cli.EXIT_OK
    assert _summary(capsys)["iterations"] == 2
    text = scene.read_text()
    assert text.count("E0: 1900.0") == 1
    scene.write_text(text.replace("E0: 1900.0", "E0: 1800.0"))
    assert read_yaml(scene)["confirmation"]["digest"] == conditions_digest(
        read_yaml(scene), scene.parent
    )  # still confirmed: the material is not a condition a person confirms
    assert cli.main([*args, "--resume"]) == cli.EXIT_USAGE
    assert "scene_file.content_sha256" in capsys.readouterr().err


def test_q4_on_a_confirmed_scene(tmp_path, full_material, capsys):
    scene = _confirmed_scene(tmp_path / "scene.yaml")
    out = tmp_path / "q4"
    argv = ["p0", "q4", str(scene), "--out", str(out), "--repeats", "2", "--max-iter", "2",
            "--samples", "100", *COARSE]  # fmt: skip
    assert cli.main(argv) == cli.EXIT_OK
    meta = json.loads(next((out / "designs").glob("*.json")).read_text())
    assert meta["conditions"]["scene_file"]["name"] == "cantilever"


def test_profile_on_a_confirmed_scene(tmp_path):
    scene = _confirmed_scene(tmp_path / "scene.yaml")
    out = tmp_path / "profile"
    argv = ["p0", "profile", str(scene), "--out", str(out), *COARSE, "--max-iter", "2"]
    assert cli.main(argv) == cli.EXIT_OK
    assert (out / "profile.json").is_file()


def test_legacy_conditions_keep_their_shape():
    """Sessions and q4 designs saved before scenes ran are reused only under the same
    conditions dict: a problem file's keeps exactly its fields."""
    from dataclasses import asdict

    from trabec.problem.spec import load_run

    args = cli.build_parser().parse_args(["p0", "run", str(LEGACY), "--out", "unused", *COARSE])
    got = cli._conditions(args, cli._load(args))
    assert set(got) == {"problem_file", "problem_sha256", "settings", "config", "noise",
                        "options", "code", "torch"}  # fmt: skip
    name, params, settings = load_run(LEGACY)  # what it held before scene files ran
    want = {"name": name, "params": params, "settings": asdict(settings)}
    assert got["problem_file"] == json.loads(json.dumps(want, default=str))


# the editor's real command line


def _runner(monkeypatch):
    monkeypatch.setitem(sys.modules, "modal", None)  # the runner imports without Modal
    spec = importlib.util.spec_from_file_location("modal_p0", ROOT / "cloud" / "modal_p0.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _value(argv: list[str], flag: str) -> str:
    return argv[argv.index(flag) + 1]


def test_the_editor_job_command_runs_p0_run(tmp_path, monkeypatch, capsys):
    """The argv `submit_command` hands the Modal runner, split into the case's python argv as
    the runner splits it, runs `p0 run` on a confirmed editor scene in the job folder (small:
    h 5 mm, 3 steps, nothing patched) to its end: exit 0, or EXIT_REFUSED when the 0/1 cut of so
    few steps is refused (what this scene gives at h 5), with the files the editor reads back
    (RESULT_FILES) and the run's records written in both cases."""
    from dashboard.editor.jobs import JOBS_DIR, RESULT_FILES, submit_command

    jid = "0001"
    job = {"job": jid, "run": {"h_mm": 5.0, "max_iter": 3, "max_usd": 0.05}, "timeout_s": 120,
           "spent_usd": 0.0}  # fmt: skip
    argv = submit_command(job)
    runner = _runner(monkeypatch)
    cases = runner.split_cases("")
    assert cases == [""]
    python_argv = runner.case_argv(_value(argv, "--entry"), _value(argv, "--common"), cases[0])
    assert python_argv[:2] == ["-m", "trabec.cli"]
    monkeypatch.chdir(tmp_path)  # the runner's working directory is the repo copy
    _confirmed_scene(tmp_path / JOBS_DIR / jid / "scene.yaml")
    rc = cli.main(python_argv[2:])
    assert rc in {cli.EXIT_OK, cli.EXIT_REFUSED}
    out = tmp_path / _value(python_argv, "--out")
    written = {p.name for p in out.iterdir()}
    assert set(RESULT_FILES) <= written  # design.stl, scene.json, history.json
    assert RUN_OUTPUTS <= written  # cmd_run writes every record before it returns either code
    assert (out / "live").is_dir()
    summary = _summary(capsys)
    assert summary["command"] == "run" and summary["exit"] == rc and summary["scene"] == "written"
    final = json.loads((out / "final.json").read_text())
    assert bool(final.get("refused")) == (rc == cli.EXIT_REFUSED)
    if rc == cli.EXIT_REFUSED:
        assert "not a result" in summary["status"]


def test_the_editor_knows_the_refused_exit_code():
    """dashboard/editor/jobs.py never imports trabec, so it repeats `EXIT_REFUSED` as a number."""
    from dashboard.editor.jobs import CUT_REFUSED_RC

    assert CUT_REFUSED_RC == cli.EXIT_REFUSED
