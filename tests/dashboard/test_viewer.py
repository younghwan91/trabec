"""The 3D viewer's backend: design.stl and scene.json are named by /api/runs and served only by the
root-confined /files route; an oversize STL and a malformed scene.json are refused with a reason;
nothing (batch dirs, histories, designs) is read through a symlink that leads out of a root."""

import ast
import json
import os
from pathlib import Path

import pytest

import dashboard.files as files_mod
from dashboard.files import MAX_STL_BYTES, Refused, resolve_served
from dashboard.runs import collect_runs, provenance
from dashboard.scene import SCHEMA, SceneError, validate_scene

from .lab_files import address

PKG = Path(__file__).resolve().parents[2] / "dashboard"
LOCAL = "build/local/run1"  # the fixture's local CLI run (history_cli.json)
MODAL = "build/modal/t10-drone-h6-20261220T140636Z/case-00/drone_h6"  # wt-b's CLI case


def scene_doc(**over) -> dict:
    """A small valid scene: one direction-uncertain load, one scenario load, one support."""
    doc = {
        "schema": SCHEMA,
        "units": {"length": "mm", "force": "N"},
        "grid": {"shape": [24, 8, 8], "h": 2.5, "origin": [0.0, 0.0, 0.0], "units": "mm"},
        "loads": [
            {"case": "swing", "index": 0, "centroid": [60.0, 10.0, 10.0],
             "force": [0.0, 0.0, -100.0], "nodes": 9, "push": True, "band_deg": 30.0,
             "band_edges": [[0.0, 50.0, -86.6], [0.0, -50.0, -86.6]], "band_k": 1.0,
             "sigma_deg": 30.0, "band_planar": True, "band_normal": [1.0, 0.0, 0.0]},
            {"case": "either", "index": 0, "centroid": [60.0, 10.0, 10.0], "force": [0.0, 5.0, 0.0],
             "nodes": 9, "push": False, "scenarios": [[0.0, 10.0, 0.0], [0.0, 0.0, 0.0]],
             "probs": [0.5, 0.5]},
        ],
        "supports": [{"centroid": [0.0, 10.0, 10.0], "lo": [0.0, 0.0, 0.0], "hi": [0.0, 20.0, 20.0],
                      "normal_axis": 0, "side": -1, "nodes": 81, "kind": "fixed"}],
        "k": 1.0,
        "cases": ["swing", "either"],
        "credits": [],
        "masks": {"encoding": "packbits-base64", "solid": "", "void": ""},
    }  # fmt: skip
    doc.update(over)
    return doc


def put_design(run_dir: Path, scene=None, stl: bytes = b"solid t\nendsolid t\n") -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "design.stl").write_bytes(stl)
    if scene is not None:
        text = scene if isinstance(scene, str) else json.dumps(scene)
        (run_dir / "scene.json").write_text(text)


def by_id(roots, guard) -> dict:
    out = collect_runs(roots, guard)
    return {r["id"]: r for r in out["runs"]}, out


# ---- /api/runs names the viewer's files ---------------------------------------------------------


def test_runs_name_design_and_scene_beside_the_history(roots, guard):
    put_design(roots[0].path / LOCAL, scene_doc())
    put_design(roots[1].path / MODAL)  # an old run: design.stl, no scene.json
    rows, out = by_id(roots, guard)
    assert out["errors"] == []
    local = rows[f"wt-a/{LOCAL}/history.json"]
    assert local["design"]["url"] == address(roots[0], f"{LOCAL}/design.stl")
    assert local["design"]["too_large"] is False and local["design"]["bytes"] > 0
    assert local["scene"]["url"] == address(roots[0], f"{LOCAL}/scene.json")
    modal = rows["wt-b/t10-drone-h6-20261220T140636Z/case-00"]
    assert modal["design"]["path"] == f"{MODAL}/design.stl" and modal["scene"] is None
    pytest_run = rows["wt-a/t8-slow-20261220T140836Z/case-00"]
    assert pytest_run["design"] is None and pytest_run["scene"] is None
    for r in rows.values():  # no record says synthetic or surrogate-only: unknown, not "verified"
        assert r["synthetic"] is None and r["unverified"] is None and r["supplementary"] is None


def test_provenance_flags_come_from_the_records_only():
    assert provenance([{}]) == {"synthetic": None, "unverified": None, "supplementary": None}
    assert provenance([{"result": {"surrogate_only": True}}])["unverified"] is True
    assert provenance([{"verified": False}])["unverified"] is True
    assert provenance([{"design_status": "surrogate"}])["unverified"] is True
    assert provenance([{"options": {"synthetic": True}}])["synthetic"] is True
    assert provenance([{}], "build/SYNTHETIC_demo/history.json")["synthetic"] is True
    assert provenance([{"verified": True}]) == {
        "synthetic": None,
        "unverified": None,
        "supplementary": None,
    }
    hybrid = [{"J": 1.0}, {"J": 0.9, "info": {"charge": "surrogate"}}]
    assert provenance([{}], rows=hybrid)["unverified"] is True
    assert provenance([{}], rows=hybrid[:1] + [{"info": {"charge": "fem"}}])["unverified"] is None


def test_stl_is_not_a_gallery_item(roots, guard):
    """The viewer's design.stl is served by /files but is never a picture or video in the media
    library (shape 2: projects -> runs -> items and older_items, each with its copies)."""
    from dashboard.media import collect_media

    put_design(roots[0].path / LOCAL)
    (roots[0].path / LOCAL / "design.png").write_bytes(b"png beside the stl")
    body = collect_media(roots, guard)
    paths = [
        path
        for p in body["projects"]
        for r in p["runs"]
        for m in r["items"] + r["older_items"]
        for path in [m["path"], *(c["path"] for c in m["copies"])]
    ]
    assert f"{LOCAL}/design.png" in paths  # the folder was scanned
    assert not any(path.lower().endswith(".stl") for path in paths)


# ---- the confined route serves them -------------------------------------------------------------


def test_route_serves_stl_and_only_scene_json(roots, guard):
    put_design(roots[0].path / LOCAL, scene_doc())
    p = resolve_served(roots, "wt-a", f"{LOCAL}/design.stl", guard)
    assert files_mod.media_type(p) == "model/stl"
    p = resolve_served(roots, "wt-a", f"{LOCAL}/scene.json", guard)
    assert files_mod.media_type(p) == "application/json"
    for rel in (f"{LOCAL}/history.json", "build/modal/t8-slow-20261220T140836Z/summary.json"):
        with pytest.raises(Refused, match="not a served"):
            resolve_served(roots, "wt-a", rel, guard)


def test_stl_cap_is_50_mb():
    assert MAX_STL_BYTES == 50 * 1024 * 1024


def test_oversize_stl_is_refused_in_korean(roots, guard, monkeypatch):
    monkeypatch.setattr(files_mod, "MAX_STL_BYTES", 100)
    monkeypatch.setattr("dashboard.runs.MAX_STL_BYTES", 100)
    put_design(roots[0].path / LOCAL, stl=b"x" * 101)
    with pytest.raises(files_mod.TooLarge, match="상한"):
        resolve_served(roots, "wt-a", f"{LOCAL}/design.stl", guard)
    rows, _ = by_id(roots, guard)
    assert rows[f"wt-a/{LOCAL}/history.json"]["design"]["too_large"] is True


# ---- through the app (needs the `dashboard` extra) ----------------------------------------------


@pytest.fixture
def client(tree, tmp_path):
    pytest.importorskip("starlette")
    from starlette.testclient import TestClient

    from dashboard.app import build
    from dashboard.config import parse
    from dashboard.prs import PrCache
    from dashboard.service import Service

    web = tmp_path / "web"
    web.mkdir()
    (web / "index.html").write_text("<!doctype html><title>t</title>")
    config = parse({"paths": {"roots": [str(tree / "roots" / "*")], "state": str(tmp_path / "s"),
                              "web": str(web)}})  # fmt: skip
    return TestClient(build(Service(config, prs=PrCache(None, runner=lambda a: "[]"))))


def test_app_serves_the_urls_the_runs_api_names(client, roots):
    put_design(roots[0].path / LOCAL, scene_doc(), stl=b"solid t\nendsolid t\n")
    runs = client.get("/api/runs").json()["runs"]
    row = next(r for r in runs if r["id"] == f"wt-a/{LOCAL}/history.json")
    stl = client.get(row["design"]["url"])
    assert stl.status_code == 200 and stl.headers["content-type"] == "model/stl"
    assert stl.content == b"solid t\nendsolid t\n"
    scene = client.get(row["scene"]["url"])
    assert scene.status_code == 200 and scene.headers["content-type"] == "application/json"
    assert scene.json() == scene_doc()


@pytest.mark.parametrize(
    "text, words",
    [
        ("{not json", "올바른 JSON이 아닙니다"),
        (json.dumps(scene_doc(schema="x")), "형식이 맞지 않습니다: schema"),
        (json.dumps(scene_doc(supports=[{"centroid": [0, 0, 0]}])), "supports[0].lo"),
        (json.dumps([1, 2]), "scene.json: 객체여야 합니다"),
    ],
)
def test_app_answers_a_malformed_scene_with_its_reason(client, roots, text, words):
    put_design(roots[0].path / LOCAL, text)
    r = client.get(f"/files/wt-a/{LOCAL}/scene.json")
    assert r.status_code == 422 and words in r.json()["error"]


@pytest.mark.parametrize(
    "text, words",
    [
        ('{"x": NaN}', "NaN: 유한한 숫자가 아닙니다"),
        (json.dumps(scene_doc())[:-1] + ', "extra": Infinity}', "Infinity"),
        ("[" * 100_000 + "]" * 100_000, "RecursionError"),
    ],
)
def test_app_answers_constants_and_deep_nesting_with_422(client, roots, text, words):
    """NaN or Infinity in any field (validated or not) and deep nesting: a 422, not a 500."""
    put_design(roots[0].path / LOCAL, text)
    r = client.get(f"/files/wt-a/{LOCAL}/scene.json")
    assert r.status_code == 422 and words in r.json()["error"]


def test_app_answers_an_oversize_scene_in_korean(client, roots, monkeypatch):
    monkeypatch.setattr("dashboard.app.MAX_SCENE_BYTES", 10)
    put_design(roots[0].path / LOCAL, scene_doc())
    r = client.get(f"/files/wt-a/{LOCAL}/scene.json")
    assert r.status_code == 422 and "상한" in r.json()["error"] and "bytes" not in r.json()["error"]


def test_app_refuses_an_oversize_stl_with_413(client, roots, monkeypatch):
    monkeypatch.setattr(files_mod, "MAX_STL_BYTES", 100)
    put_design(roots[0].path / LOCAL, stl=b"x" * 101)
    r = client.get(f"/files/wt-a/{LOCAL}/design.stl")
    assert r.status_code == 413 and "그리지 않습니다" in r.text


def test_app_never_serves_other_json(client):
    assert client.get(f"/files/wt-a/{LOCAL}/history.json").status_code == 404
    assert client.get("/files/wt-a/build/examples/cantilever/q4.json").status_code == 404


# ---- scene.json validation ----------------------------------------------------------------------
OLD_RUN = Path(__file__).resolve().parents[2] / "docs/results/p0/superseded/problem_v2/drone_h3"


def test_a_scene_from_before_the_rename_is_drawn_like_any_other():
    # a committed run whose scene.json still has the package's old name
    doc = json.loads((OLD_RUN / "scene.json").read_text())
    assert doc["schema"] == "regrow-scene-view/1"
    got = validate_scene(doc)
    assert got == {**doc, "schema": SCHEMA}  # the page knows one tag
    assert doc["schema"] == "regrow-scene-view/1"  # and the caller's document is left alone


@pytest.mark.parametrize("tag", ["regrow-scene-view/2", "regrowscene-view/1", "x-scene-view/1", 1])
def test_only_the_old_name_of_the_same_format_is_taken(tag):
    with pytest.raises(SceneError, match="^schema: "):
        validate_scene(scene_doc(schema=tag))


def test_valid_scene_passes():
    doc = scene_doc()
    assert validate_scene(doc) is doc


@pytest.mark.parametrize(
    "over, field",
    [
        ({"schema": "other/1"}, "schema"),
        ({"units": {"length": "m", "force": "N"}}, "units"),
        ({"grid": {"shape": [24, 8], "h": 2.5, "origin": [0, 0, 0]}}, "grid.shape"),
        ({"grid": {"shape": [24, 8, 8], "h": -1, "origin": [0, 0, 0]}}, "grid.h"),
        ({"loads": "many"}, "loads"),
        ({"loads": [{"case": "a", "centroid": [0, 0], "force": [0, 0, 1]}]}, "loads[0].centroid"),
        ({"loads": [{"case": "a", "centroid": [0, 0, 0], "force": [0, 0, "1"]}]}, "loads[0].force"),
        ({"loads": [{"case": "a", "centroid": [0, 0, 0], "force": [0, 0, 1], "band_deg": 400,
                     "band_edges": [[0, 0, 1], [0, 0, 1]], "band_k": 1}]}, "band_deg"),
        ({"loads": [{"case": "a", "centroid": [0, 0, 0], "force": [0, 0, 1],
                     "scenarios": [[0, 0, 1]], "probs": []}]}, "probs"),
        ({"supports": [{"centroid": [0, 0, 0], "lo": [0, 0, 0], "hi": [0, 0, 0],
                        "normal_axis": 3, "side": 1}]}, "normal_axis"),
        ({"cases": [1]}, "cases[0]"),
    ],
)  # fmt: skip
def test_malformed_scene_names_the_field(over, field):
    with pytest.raises(SceneError, match=field.replace("[", r"\[").replace("]", r"\]")):
        validate_scene(scene_doc(**over))


def test_nan_is_not_a_number():
    doc = scene_doc()
    doc["loads"][0]["force"] = [0.0, float("nan"), 1.0]
    with pytest.raises(SceneError, match="유한한"):
        validate_scene(doc)


def test_heat_entries_are_validated():
    heat = {"case": "service", "index": 0, "centroid": [30.0, 9.0, 18.0], "lo": [27.0, 6.0, 18.0],
            "hi": [33.0, 12.0, 18.0], "power_W": 2.0, "nodes": 9, "area_mm2": 36.0,
            "scenarios_W": [], "probs": []}  # fmt: skip
    cooled = {"centroid": [0.0, 9.0, 9.0], "lo": [0.0, 0.0, 0.0], "hi": [0.0, 18.0, 18.0],
              "normal_axis": 0, "side": -1, "nodes": 49, "kind": "cooled"}  # fmt: skip
    doc = scene_doc(heat=[heat], cooled=[cooled])
    assert validate_scene(doc) is doc
    bad = scene_doc(heat=[{**heat, "power_W": "x"}], cooled=[cooled])
    with pytest.raises(SceneError, match=r"heat\[0\]\.power_W: 유한한 숫자여야 합니다"):
        validate_scene(bad)
    for over, field in [
        ({"heat": "hot"}, "heat"),
        ({"heat": [{**heat, "lo": [0, 0]}]}, r"heat\[0\]\.lo"),
        ({"heat": [{**heat, "case": 3}]}, r"heat\[0\]\.case"),
        ({"heat": [{**heat, "area_mm2": "a"}]}, r"heat\[0\]\.area_mm2"),
        ({"heat": [{**heat, "scenarios_W": [1.0], "probs": []}]}, r"heat\[0\]\.probs"),
        ({"cooled": [{**cooled, "side": 0}]}, r"cooled\[0\]\.side"),
    ]:
        with pytest.raises(SceneError, match=field):
            validate_scene(scene_doc(**over))


def test_the_thermal_cli_scenes_are_valid_for_the_viewer():
    from trabec import cli
    from trabec.examples import load_problem

    root = Path(__file__).resolve().parents[2]
    for name in ("heat_sink", "heated_bracket"):
        problem = load_problem(root / "problems" / f"{name}.yaml")
        doc = json.loads(json.dumps(cli._scene_doc(problem), allow_nan=False))
        assert validate_scene(doc)["heat"] and doc["cooled"]


def test_the_cli_scene_is_valid_for_the_viewer():
    """The writer (trabec.cli) and this validator agree on the cantilever's real scene."""
    from trabec import cli
    from trabec.examples import load_problem
    from trabec.viz.scene import scene_from_problem

    root = Path(__file__).resolve().parents[2]
    problem = load_problem(root / "problems" / "cantilever.yaml", h_mm=5.0)
    doc = {"schema": cli.SCENE_SCHEMA, "units": cli.SCENE_UNITS,
           **scene_from_problem(problem).to_json()}  # fmt: skip
    validate_scene(json.loads(json.dumps(doc)))


# ---- symlinks never lead out of a root ----------------------------------------------------------


def test_symlinked_batch_dir_outside_the_root_is_skipped(tree, roots, guard):
    outside = tree / "outside" / "batch-20261220T000000Z"
    outside.mkdir(parents=True)
    (outside / "summary.json").write_text(json.dumps({"cases": 1}))
    (outside / "case-00.json").write_text(json.dumps({"returncode": 0, "args": []}))
    os.symlink(outside, roots[0].path / "build/modal/batch-20261220T000000Z")
    read = []
    real = guard.read_json
    guard.read_json = lambda p, *a, **k: read.append(p) or real(p, *a, **k)
    rows, out = by_id(roots, guard)
    assert out["errors"] == []
    assert not any("batch-20261220T000000Z" in k for k in rows)
    assert all(any(p.resolve().is_relative_to(r.path) for r in roots) for p in read)
    assert any("outside its root" in w for w in out["warnings"])


def test_symlinked_history_and_design_outside_the_root_are_not_read(tree, roots, guard):
    outside = tree / "outside"
    outside.mkdir(exist_ok=True)
    (outside / "history.json").write_text(json.dumps([{"J": 1.0, "J0": 2.0}]))
    (outside / "design.stl").write_text("solid secret\nendsolid secret\n")
    link_dir = roots[0].path / "build/linked"
    link_dir.mkdir(parents=True)
    os.symlink(outside / "history.json", link_dir / "history.json")
    put_design(roots[0].path / LOCAL)
    (roots[0].path / LOCAL / "design.stl").unlink()
    os.symlink(outside / "design.stl", roots[0].path / LOCAL / "design.stl")
    rows, out = by_id(roots, guard)
    assert "wt-a/build/linked/history.json" not in rows
    assert any("linked/history.json" in w for w in out["warnings"])
    assert rows[f"wt-a/{LOCAL}/history.json"]["design"] is None
    with pytest.raises(Refused, match="escapes"):
        resolve_served(roots, "wt-a", f"{LOCAL}/design.stl", guard)


def test_spend_and_verdicts_read_inside_the_root_only(tree, roots, guard):
    from dashboard.spend import collect_spend
    from dashboard.verdicts import collect_verdicts

    outside = tree / "outside"
    outside.mkdir(exist_ok=True)
    (outside / "spend.jsonl").write_text('{"out_dir": "x", "usd": 9.0}\n')
    spend = roots[1].path / "build/modal/spend.jsonl"
    spend.unlink()
    os.symlink(outside / "spend.jsonl", spend)
    out = collect_spend(roots, guard, 10.0, {}, [])
    assert any("outside its root" in e for e in out["errors"])
    assert out["total"]["spent_usd"] < 9.0
    (outside / "q1.json").write_text(json.dumps({"pass": True}))
    os.symlink(outside / "q1.json", roots[0].path / "build/q1.json")
    v = collect_verdicts(roots, guard)
    assert {x["question"]: x["status"] for x in v["verdicts"]}["Q1"] == "none"
    assert any("q1.json" in e and "outside its root" in e for e in v["errors"])


# ---- the dashboard stays light: no trabec, torch or numpy -------------------------------------


def test_dashboard_never_imports_the_engine():
    for path in sorted(PKG.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text())):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                names = [node.module or ""]
            for n in names:
                top = n.split(".")[0]
                assert top not in {"trabec", "torch", "numpy", "scipy"}, (path.name, n)


def test_a_repaired_cut_run_is_badged_supplementary():
    """The same rule as the verdicts: a label, a cut other than plain (also the unlabelled
    legacy "connected"), or `--cut connect` on the command line."""
    sup = lambda *a, **k: provenance(*a, **k)["supplementary"]  # noqa: E731
    assert sup([{"json": {}, "args": ["-m", "trabec.cli", "p0", "run", "x.yaml"]}]) is None
    assert sup([{"supplementary": True}]) is True
    assert sup([{"options": {"cut": "connected"}}]) is True  # a legacy history.json
    assert sup([{"options": {"cut": "plain"}}, {"cut": {"cut": "plain"}}]) is None
    assert sup([{"cut": {"cut": "connect", "refused": None}}]) is True  # an opt_run summary
    assert sup([{"args": ["p0", "q4", "x.yaml", "--cut", "connect"]}]) is True
    assert sup([{"args": ["p0", "q4", "x.yaml", "--cut=connect"]}]) is True
    assert sup([{"args": ["p0", "q4", "x.yaml", "--cut", "plain"]}]) is None
