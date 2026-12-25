"""What `trabec p0 run` leaves of an earlier run in its --out folder, and what final.json and
q4.json say about convergence. The optimiser and the FEM evaluation are stubs: nothing is solved."""

import dataclasses
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import torch

from tests.test_cli import CANTILEVER, COARSE, ROOT, _core
from tests.test_cli import RUN_OUTPUTS as FRESH
from trabec import cli
from trabec.report.printable import SCHEMA
from trabec.topopt.optimize import OptResult

SCENE = ROOT / "problems" / "scenes" / "cantilever.yaml"


@pytest.fixture
def solver(monkeypatch):
    """The stubs; `converged` and `refuses` (what the evaluation refuses) are set by a test."""
    knobs = SimpleNamespace(converged=True, refuses=())

    def optimize(problem, args, x_init=None, cases=None, label="", every=1, on_step=None, **kw):
        x = torch.full(problem.domain.design.shape, 0.5, dtype=torch.float64)
        row = {"iteration": 1, "J": 1.0, "f": 1.0, "beta": 1.0}
        session = SimpleNamespace(
            iteration=1, rho=x, state=lambda: {"iteration": 1},
            evaluator=SimpleNamespace(scales=torch.ones(len(problem.cases))),
        )  # fmt: skip
        if on_step is not None:
            on_step(session, None)
            on_step(session, row)
        by = "objective" if knobs.converged else None
        res = OptResult(x, x, [row], converged=knobs.converged, converged_by=by, scales={})
        return res, "rule" if knobs.converged else "max_iter"

    def evaluate(design, problem, args, cases=None, what="", scales=None):
        if what in knobs.refuses:
            raise cli.Refused("evaluate_binary: design is not connected: 3 components", what)
        one = {"mean": 1.0, "std": 0.0, "J": 1.0}
        return {
            "overall": one, "cases": {c.name: one for c in problem.cases}, "volume_fraction": 0.3,
            "volume_fraction_before_removal": 0.3, "floating_components_removed": 0,
            "floating_cells_removed": 0, "connectivity": {"connected": True},
            "stress": {"computed": False, "reason": "a stub"},
            "gram": torch.eye(len(problem.basis.names)).tolist(),
        }  # fmt: skip

    def render(problem, vf, mesh, ref_mesh, status, out, footer):
        for name in ("design", *(("reference", "comparison") if ref_mesh is not None else ())):
            (out / f"{name}.png").write_text(status)

    monkeypatch.setattr(cli, "_optimize", optimize)
    monkeypatch.setattr(cli, "_evaluate_binary", evaluate)
    monkeypatch.setattr(cli, "_render_run", render)
    return knobs


@pytest.fixture
def with_reference(monkeypatch):
    load = cli._load
    monkeypatch.setattr(cli, "_load", lambda args, **overrides: dataclasses.replace(
        p := load(args, **overrides), reference=lambda vf: _core(p.domain)))  # fmt: skip


def _run(out: Path, *extra: str, problem: Path = CANTILEVER) -> int:
    return cli.main(["p0", "run", str(problem), "--out", str(out), *COARSE, *extra])


def _json(path: Path) -> dict:
    return json.loads(path.read_text())


def _files(folder: Path) -> dict[str, bytes]:
    return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def _export(path: Path, run: Path, text: str = "a surface") -> None:
    """A file and its sidecar as `trabec export` of the folder `run` leaves them."""
    path.write_text(text)
    doc = {"schema": SCHEMA, "file": path.name, "source": {"run": str(run.resolve())},
           "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}  # fmt: skip
    path.with_name(path.name + ".print.json").write_text(json.dumps(doc))


# (1) a fresh run in a folder that holds one


def test_a_fresh_run_leaves_nothing_of_the_earlier_one(tmp_path, solver, with_reference):
    out = tmp_path / "run"
    assert _run(out, "--init", "reference", "--live", "--record") == cli.EXIT_OK
    first = set(_files(out))
    assert first >= FRESH | {"reference.json", "reference.stl", "reference.png", "recording.npz",
                             "comparison.json", "comparison.png", "live/frame.json"}  # fmt: skip
    (out / "mesh_error.json").write_text("{}")
    for name in ("design_smooth.stl", "design_smooth.3mf", "for-the-printer.stl"):
        _export(out / name, out)
    _export(out / "moved.stl", out)
    (out / "moved.stl").unlink()  # its sidecar stays behind
    assert _run(out) == cli.EXIT_OK  # the same folder again, as the README's command is repeated
    assert set(_files(out)) == FRESH and not (out / "live").exists()


def test_a_fresh_run_removes_nothing_else(tmp_path, solver):
    out = tmp_path / "run"
    (out / "live").mkdir(parents=True)
    (out / "sub").mkdir()
    for name in ("notes.txt", "x.pt.bak", "design_smooth.stl", "part.stl", "live/notes.txt",
                 "sub/final.json", "q4.json", "outline.png"):  # fmt: skip
        (out / name).write_text("mine")
    _export(out / "changed.stl", out)
    (out / "changed.stl").write_text("edited by hand since")
    _export(out / "other-run.stl", tmp_path / "elsewhere")
    (out / "sheet.print.json").write_text('{"notes": "mine"}')
    before = _files(out)
    assert _run(out) == cli.EXIT_OK
    after = _files(out)
    assert {k: after[k] for k in before} == before and set(after) == set(before) | FRESH


def test_a_fresh_run_keeps_what_it_reads(tmp_path, solver, monkeypatch):
    """`trabec from-photo` writes scene.yaml and the reference.stl it reads into one folder."""
    import trimesh
    import yaml

    out = tmp_path / "part"
    out.mkdir()
    raw = yaml.safe_load(SCENE.read_text())
    raw["geometry"]["source"] = {"kind": "mesh", "path": "reference.stl", "unit": "mm"}
    beam = trimesh.creation.box(extents=(60.0, 20.0, 20.0))
    beam.apply_translation((30.0, 10.0, 10.0))
    beam.export(out / "reference.stl")
    (out / "scene.yaml").write_text(yaml.safe_dump(raw))
    torch.save(torch.full((12, 4, 4), 0.5, dtype=torch.float64), out / "x.pt")
    before = _files(out)

    def crash(*args, **kwargs):
        raise RuntimeError("crash before anything is written")

    monkeypatch.setattr(cli, "_optimize", crash)
    with pytest.raises(RuntimeError, match="crash before"):
        _run(out, "--init", str(out / "x.pt"), problem=out / "scene.yaml")
    assert _files(out) == before


@pytest.mark.parametrize("bad", [
    ["--resume", "--max-iter", "7", "--precond", "jacobi"],  # other conditions
    ["--resume", "nowhere"],
    ["--resume", "--record"],  # the earlier run was not recorded
    ["--record-every", "0"],
    ["--record", "movie.mp4"],
    ["--checkpoint-every", "-1"],
    ["--max-seconds", "0"],
    ["--init", "nowhere.pt"],
    ["--threads", "0"],
])  # fmt: skip
def test_a_refused_call_removes_nothing(tmp_path, solver, capsys, bad):
    out = tmp_path / "run"
    assert _run(out) == cli.EXIT_OK
    (out / "mesh_error.json").write_text("{}")
    before = _files(out)
    assert _run(out, *bad) == cli.EXIT_USAGE
    assert _files(out) == before


def test_a_refused_call_makes_no_folder(tmp_path, solver):
    assert _run(tmp_path / "new", "--resume") == cli.EXIT_USAGE
    assert not (tmp_path / "new").exists()


def test_a_resumed_run_keeps_its_own_files(tmp_path, solver, monkeypatch):
    out = tmp_path / "run"
    assert _run(out) == cli.EXIT_OK

    def crash(*args, **kwargs):
        raise RuntimeError("cut off")

    monkeypatch.setattr(cli, "_optimize", crash)
    with pytest.raises(RuntimeError, match="cut off"):
        _run(out, "--resume")
    assert set(_files(out)) == FRESH - {"scene.json"}


# (2) final.json and q4.json say whether the runs converged


@pytest.mark.parametrize("converged", [True, False])
@pytest.mark.parametrize("refuses", [(), ("design",)])
def test_final_json_says_whether_the_run_converged(tmp_path, solver, converged, refuses):
    solver.converged, solver.refuses = converged, refuses
    out = tmp_path / "run"
    assert _run(out) == (cli.EXIT_REFUSED if refuses else cli.EXIT_OK)
    final = _json(out / "final.json")
    assert final["converged"] is converged and bool(final.get("refused")) is bool(refuses)
    assert final["status"] == _json(out / "runtime.json")["status"]
    assert ("not converged" in final["status"]) is not converged
    assert final["status"].endswith("not a result") is (bool(refuses) or not converged)


def test_final_json_has_the_status_after_the_comparison(tmp_path, solver, with_reference):
    solver.refuses = ("reference",)
    out = tmp_path / "run"
    assert _run(out, "--init", "reference") == cli.EXIT_REFUSED
    final = _json(out / "final.json")
    assert final["converged"] is True and "reference refused" in final["status"]
    assert final["status"] == _json(out / "runtime.json")["status"]


@pytest.mark.parametrize("converged", [True, False])
def test_q4_counts_and_warns_of_unconverged_runs(tmp_path, solver, monkeypatch, capsys, converged):
    solver.converged = converged
    monkeypatch.setattr(cli, "_held", lambda args, sigma, grams=None: cli._Held(
        sigma, (cases := cli._load(args, direction_sigma_deg=sigma).cases), [1.0] * len(cases)
    ))  # fmt: skip
    out = tmp_path / "q4"
    argv = ["p0", "q4", str(CANTILEVER), "--out", str(out), "--repeats", "2", "--sigmas", "30",
            "--samples", "50", *COARSE]  # fmt: skip
    assert cli.main(argv) == cli.EXIT_OK
    said, q4 = capsys.readouterr(), _json(out / "q4.json")
    n = 0 if converged else 4  # two deterministic and two robust runs
    assert len(q4["runs"]) == 4 and q4["unconverged_runs"] == n
    assert json.loads(said.out.splitlines()[-1])["unconverged_runs"] == n
    assert ("warning: 4 of 4 q4 runs did not converge" in said.err) is not converged
    s = q4["sigmas"]["30"]  # the pass rule is as it was
    assert s["pass"] == cli.q4_verdict(s["iou"], s["gain"], s["scatter"])
