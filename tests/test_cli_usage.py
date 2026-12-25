"""An ordinary mistake on the command line or in a problem file is one line and exit code 2, never
a traceback. Nothing here reaches a solve."""

import json

import pytest
import torch
import yaml

from tests.test_cli import CANTILEVER, ROOT
from trabec import cli

SCENE = ROOT / "problems" / "scenes" / "cantilever.yaml"
COMMANDS = ("run", "q4", "profile")


def _refused(capsys, tmp_path, problem, *extra: str, command: str = "run") -> str:
    """The one line on stderr of a p0 command that is refused before it writes anything."""
    out = tmp_path / "out"
    assert cli.main(["p0", command, str(problem), "--out", str(out), *extra]) == cli.EXIT_USAGE
    said = capsys.readouterr()
    lines = said.err.splitlines()
    assert len(lines) == 1 and lines[0].startswith("trabec: error: ") and said.out == ""
    assert not out.exists()
    return lines[0]


def _edited(tmp_path, source, edit):
    raw = yaml.safe_load(source.read_text())
    edit(raw)
    path = tmp_path / "edited.yaml"
    path.write_text(yaml.safe_dump(raw))
    return path


@pytest.mark.parametrize("command", COMMANDS)
def test_a_missing_problem_file(tmp_path, capsys, command):
    line = _refused(capsys, tmp_path, tmp_path / "nowhere.yaml", command=command)
    assert "nowhere.yaml" in line and "No such file" in line


def test_a_file_that_is_no_yaml(tmp_path, capsys):
    path = tmp_path / "broken.yaml"
    path.write_text("problem: cantilever\n  h_mm: [2.5\n")
    line = _refused(capsys, tmp_path, path)
    assert "broken.yaml" in line and "line 2" in line


@pytest.mark.parametrize("source", [CANTILEVER, SCENE], ids=["problem", "scene"])
def test_an_unknown_key(tmp_path, capsys, source):
    path = _edited(tmp_path, source, lambda raw: raw.update(colour="red"))
    line = _refused(capsys, tmp_path, path)
    assert "unknown key" in line and "colour" in line


def test_an_unknown_region(tmp_path, capsys):
    path = _edited(tmp_path, SCENE, lambda raw: raw["loads"]["tip"].update(region="nowhere"))
    line = _refused(capsys, tmp_path, path)
    assert "loads.tip.region: unknown region 'nowhere'" in line


@pytest.mark.parametrize("command", COMMANDS)
@pytest.mark.parametrize("h", ["0", "-1", "nan", "inf", "20"])
def test_a_cell_size_that_gives_no_problem(tmp_path, capsys, command, h):
    line = _refused(capsys, tmp_path, CANTILEVER, "--h", h, command=command)
    why = "fewer than 2 cells" if h == "20" else f"--h must be positive and finite, got {h}"
    assert why in line


@pytest.mark.parametrize("n", ["0", "-2"])
def test_a_thread_count_below_one(tmp_path, capsys, n):
    line = _refused(capsys, tmp_path, CANTILEVER, "--threads", n)
    assert f"--threads must be at least 1, got {n}" in line


@pytest.mark.parametrize("device", ["cuda", "cuda:0"])
def test_cuda_without_cuda(tmp_path, capsys, monkeypatch, device):
    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    line = _refused(capsys, tmp_path, CANTILEVER, "--device", device)
    assert f"--device {device}: " in line and "no CUDA device" in line


def test_an_error_of_the_solve_keeps_its_traceback(tmp_path, monkeypatch):
    def broken(*args, **kwargs):
        raise ValueError("a bug in the solver")

    monkeypatch.setattr(cli, "_optimize", broken)
    with pytest.raises(ValueError, match="a bug in the solver"):
        cli.main(["p0", "run", str(CANTILEVER), "--out", str(tmp_path / "o"), "--h", "5"])


def test_mesh_error_reads_the_problem_file_the_same_way(tmp_path, capsys):
    """Its problem file comes from the run's own record, or `--problem`."""
    torch.save(torch.zeros(2, 2, 2), tmp_path / "rho.pt")
    options = {"problem": str(CANTILEVER), "h_mm": 20.0, "max_iter": 5, "cut": "plain"}
    for name, doc in {"final": {}, "history": {"result": {"converged": True}},
                      "runtime": {"options": options, "status": "converged"}}.items():  # fmt: skip
        (tmp_path / f"{name}.json").write_text(json.dumps(doc))
    assert cli.main(["mesh-error", str(tmp_path)]) == cli.EXIT_USAGE
    assert "fewer than 2 cells" in capsys.readouterr().err
