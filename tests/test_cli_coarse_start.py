"""`trabec p0 run --coarse-start`: recorded, resumable, refused clearly, off by default."""

import json
from pathlib import Path

import pytest
import torch

from trabec import cli
from trabec.topopt.coarse_start import DEFAULT_STEPS

PROBLEMS = Path(__file__).resolve().parents[1] / "problems"
CANTILEVER = str(PROBLEMS / "cantilever.yaml")
SMALL = ["--h", "2.5", "--threads", "1"]


def _json(path: Path) -> dict:
    return json.loads(path.read_text())


def _run(out: Path, *more: str) -> int:
    return cli.main(["p0", "run", CANTILEVER, "--out", str(out), *SMALL, *more])


def test_the_default_is_off_and_the_flag_alone_means_the_default_steps():
    parse = cli.build_parser().parse_args
    base = ["p0", "run", "x.yaml", "--out", "o"]
    assert parse(base).coarse_start is None
    assert parse([*base, "--coarse-start"]).coarse_start == DEFAULT_STEPS
    assert parse([*base, "--coarse-start", "40"]).coarse_start == 40


def test_the_record_says_the_start_was_coarse_and_what_it_cost(tmp_path, capsys):
    out, cold = tmp_path / "c", tmp_path / "cold"
    _run(cold, "--max-iter", "1")
    assert "coarse_start" not in _json(cold / "history.json")
    capsys.readouterr()
    _run(out, "--coarse-start", "41", "--max-iter", "2")
    summary = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    hist, rt = _json(out / "history.json"), _json(out / "runtime.json")
    c = hist["coarse_start"]
    assert (c["steps"], c["h_mm"], c["fine_beta_start"]) == (41, 5.0, 2.0) and len(c["rows"]) == 41
    assert len(hist["rows"]) == 2 and hist["rows"][0]["schedule_step"] == 40
    assert hist["rows"][0]["J0"] == _json(cold / "history.json")["rows"][0]["J0"]
    brief = {k: v for k, v in c.items() if k != "rows"}
    assert rt["coarse_start"] == summary["coarse_start"] == brief
    assert hist["options"]["coarse_start"] == {"factor": 2, "steps": 41}
    assert rt["seconds"]["optimize"] > c["seconds"] > 0  # the total holds the coarse stage
    assert summary["status"].startswith("after 41 coarse steps at h = 5 mm: 2 steps")


def test_resume_continues_the_fine_run_without_a_second_coarse_stage(tmp_path, monkeypatch):
    whole, cut = tmp_path / "whole", tmp_path / "cut"
    flags = ["--coarse-start", "3"]
    _run(whole, *flags, "--max-iter", "4")
    _run(cut, *flags, "--max-iter", "2")
    first = _json(cut / "history.json")["coarse_start"]
    with monkeypatch.context() as m:
        m.setattr(cli, "_run_coarse", lambda *a: pytest.fail("the coarse stage ran again"))
        _run(cut, *flags, "--max-iter", "4", "--resume")
    hist = _json(cut / "history.json")
    assert hist["coarse_start"] == first and len(hist["rows"]) == 4
    assert torch.allclose(torch.load(cut / "x.pt"), torch.load(whole / "x.pt"), atol=1e-2)
    # another start is another run
    assert _run(cut, "--max-iter", "4", "--resume") == cli.EXIT_USAGE
    assert _run(cut, "--coarse-start", "4", "--max-iter", "4", "--resume") == cli.EXIT_USAGE


def test_the_coarse_stage_counts_in_max_seconds(tmp_path):
    _run(tmp_path / "o", "--coarse-start", "3", "--max-seconds", "1e-6")
    hist = _json(tmp_path / "o" / "history.json")
    assert hist["result"]["stopped_by"] == "max_seconds" and len(hist["rows"]) == 1


@pytest.mark.parametrize(
    "argv, why",
    [
        (["--h", "4", "--coarse-start"], "does not halve"),
        (["--coarse-start", "--init", "reference"], "both choose the start"),
        (["--coarse-start", "0"], "at least 1"),
    ],
)
def test_refusals_cost_nothing(tmp_path, capsys, argv, why):
    out = tmp_path / "o"
    assert _run(out, *argv) == cli.EXIT_USAGE
    assert why in capsys.readouterr().err and not out.exists()
