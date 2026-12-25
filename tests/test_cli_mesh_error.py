"""`trabec mesh-error` on a small finished run: optional, checked against the run's own record."""

import json
import shutil
from pathlib import Path

import pytest
import torch

from trabec import cli
from trabec.examples import load_problem
from trabec.topopt.optimize import binarize, evaluate_binary

CANTILEVER = Path(__file__).resolve().parents[1] / "problems" / "cantilever.yaml"


@pytest.fixture(scope="module")
def finished(tmp_path_factory):
    """What `p0 run` leaves of a run whose density is highest near the top and bottom faces."""
    out = tmp_path_factory.mktemp("run")
    p = load_problem(CANTILEVER, h_mm=5.0)
    rho = torch.zeros(p.domain.design.shape, dtype=torch.float64)
    rho[:, 1:3, :] = 0.5
    rho[..., 0] = rho[..., -1] = 1.0
    torch.save(rho, out / "rho.pt")
    design = binarize(rho, p.domain, 0.6)
    final = evaluate_binary(design, p.domain, p.basis, p.cases, p.settings)
    options = {"problem": str(CANTILEVER), "h_mm": 5.0, "max_iter": 300, "cut": "plain"}
    for name, doc in {
        "final": final,
        "history": {"result": {"converged": True}},
        "runtime": {"options": options, "status": "9 steps, converged"},
    }.items():
        (out / f"{name}.json").write_text(json.dumps(doc))
    return out


def test_it_writes_its_own_file_and_leaves_the_run_alone(finished, capsys):
    before = {p.name: p.read_bytes() for p in finished.iterdir()}
    assert cli.main(["mesh-error", str(finished)]) == 0
    said = capsys.readouterr()
    doc = json.loads((finished / "mesh_error.json").read_text())
    assert [m["h_mm"] for m in doc["meshes"]] == [5.0, 2.5, 1.25]
    final = json.loads((finished / "final.json").read_text())
    for name, case in doc["cases"].items():
        assert case["mean"]["values"][0] == pytest.approx(final["cases"][name]["mean"], rel=1e-6)
        assert ("error" in case["mean"]) == (case["mean"]["status"] == "converging")
        assert f"{name} mean" in said.err
    (finished / "mesh_error.json").unlink()
    assert before == {p.name: p.read_bytes() for p in finished.iterdir()}


def test_a_run_that_is_no_result_or_not_this_problem_is_refused(finished, tmp_path, capsys):
    run = tmp_path / "run"
    shutil.copytree(finished, run)
    text = CANTILEVER.read_text().replace("load_N: 100.0", "load_N: 90.0")
    (tmp_path / "other.yaml").write_text(text)
    args = ["mesh-error", str(run), "--problem", str(tmp_path / "other.yaml")]
    assert cli.main(args) == cli.EXIT_USAGE
    assert "not the one of this run" in capsys.readouterr().err
    history = json.loads((run / "history.json").read_text())
    history["result"]["converged"] = False
    (run / "history.json").write_text(json.dumps(history))
    assert cli.main(["mesh-error", str(run)]) == cli.EXIT_USAGE
    assert "no result" in capsys.readouterr().err
    assert cli.main(["mesh-error", str(tmp_path / "none")]) == cli.EXIT_USAGE
    assert not (run / "mesh_error.json").exists()
