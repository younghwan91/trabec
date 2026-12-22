"""`trabec scene preview <file> --out <dir> --json`: a draft scene's conditions as one JSON line
(the problem editor reads it), scene.json for the viewer, and never a confirmation."""

import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import ANY

import yaml

from trabec.cli import PREVIEW_SCHEMA
from trabec.problem.scene import read_yaml
from trabec.problem.scene_confirm import conditions_digest

ROOT = Path(__file__).resolve().parents[1]
SCENES = ROOT / "problems" / "scenes"
TRABEC = [sys.executable, "-m", "trabec.cli"]


def _run(scene: Path, tmp_path: Path, *extra: str) -> subprocess.CompletedProcess:
    cmd = [*TRABEC, "scene", "preview", str(scene), "--out", str(tmp_path / "out"), *extra]
    return subprocess.run(cmd, capture_output=True, text=True, cwd=tmp_path, check=False)


def _preview(scene: Path, tmp_path: Path, *extra: str, rc: bool = False):
    """The last stdout line of `scene preview --json`, parsed; with rc=True also the exit code
    (without, the command must succeed)."""
    proc = _run(scene, tmp_path, *extra, "--json")
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    if rc:
        return out, proc.returncode
    assert proc.returncode == 0, proc.stderr
    return out


def _scene_with(tmp_path: Path, **blocks) -> Path:
    """The cantilever scene with the given top-level blocks replaced."""
    raw = read_yaml(SCENES / "cantilever.yaml") | blocks
    path = tmp_path / "draft.yaml"
    path.write_text(yaml.safe_dump(raw, sort_keys=False))
    return path


def _copy(src: Path, tmp_path: Path, author: str) -> Path:
    raw = read_yaml(src)
    raw["provenance"]["author"] = author
    path = tmp_path / src.name
    path.write_text(yaml.safe_dump(raw, sort_keys=False))
    return path


def test_preview_json_of_the_cantilever(tmp_path):
    out = _preview(SCENES / "cantilever.yaml", tmp_path)
    assert out["ok"] and out["schema"] == PREVIEW_SCHEMA and out["physics"] == "elasticity"
    assert out["grid"] == {
        "shape": [24, 8, 8],
        "h_mm": 2.5,
        "cells": 1536,
        "origin_mm": [0, 0, 0],
        "bounds_mm": [[0, 0, 0], [60, 20, 20]],
    }
    assert out["regions"]["root"] == {"cells": 64, "nodes": 81}
    assert out["loads"]["tip"] == {"kind": "force", "region": "tip", "nodes": 25, "area_mm2": None}
    assert out["supports"] == [
        {"region": "root", "nodes": 81, "fix": ["x", "y", "z"], "temperature_K": None}
    ]
    assert out["digest"] == conditions_digest(read_yaml(SCENES / "cantilever.yaml"), SCENES)
    assert out["summary"].endswith(out["digest"]) and Path(out["scene_json"]).is_file()
    assert out["scene_json_status"] == "written" and out["author"] == "human"
    assert out["confirmation"] == "not needed"
    doc = json.loads(Path(out["scene_json"]).read_text())
    assert doc["schema"] == "trabec-scene-view/1"


def test_the_summary_comes_first_for_a_person(tmp_path):
    proc = _run(SCENES / "cantilever.yaml", tmp_path, "--json")
    lines = proc.stdout.strip().splitlines()
    out = json.loads(lines[-1])
    assert "\n".join(lines[:-1]).startswith(out["summary"])


def test_without_json_it_prints_only_the_summary(tmp_path):
    proc = _run(SCENES / "cantilever.yaml", tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert "digest of these conditions: sha256:" in proc.stdout
    assert not proc.stdout.strip().splitlines()[-1].startswith("{")


def test_preview_names_the_failing_field(tmp_path):
    bad = _scene_with(tmp_path, loads={"tip": {"region": "nowhere", "force_N": [0, 0, -1]}})
    out, rc = _preview(bad, tmp_path, rc=True)
    assert rc == 2 and out == {"ok": False, "schema": PREVIEW_SCHEMA,
                               "error": {"field": "loads.tip.region", "message": ANY}}  # fmt: skip
    assert "nowhere" in out["error"]["message"]
    assert not (tmp_path / "out" / "scene.json").exists()


def test_a_failed_preview_leaves_no_older_scene_json(tmp_path):
    """A draft that stops building must not keep showing the scene.json of an earlier revision."""
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "scene.json").write_text('{"schema": "an earlier preview"}')
    bad = _scene_with(tmp_path, loads={"tip": {"region": "nowhere", "force_N": [0, 0, -1]}})
    for extra in ((), ("--json",)):
        assert _run(bad, tmp_path, *extra).returncode == 2
        assert not (tmp_path / "out" / "scene.json").exists()


def test_a_file_that_is_not_a_scene_fails_without_a_field(tmp_path):
    for name, text in [("plain.yaml", "name: x\n"), ("broken.yaml", "a: [1, 2\n")]:
        path = tmp_path / name
        path.write_text(text)
        out, rc = _preview(path, tmp_path, rc=True)
        assert rc == 2 and out["ok"] is False and out["error"]["field"] is None
        assert out["error"]["message"]
    out, rc = _preview(tmp_path / "missing.yaml", tmp_path, rc=True)
    assert rc == 2 and out["error"]["field"] is None


def test_preview_never_writes_a_confirmation(tmp_path):
    p = _copy(SCENES / "cantilever.yaml", tmp_path, author="editor")
    before = p.read_bytes()
    out = _preview(p, tmp_path)
    assert p.read_bytes() == before
    assert out["author"] == "editor" and out["confirmation"] == "unconfirmed"
    yes = [*TRABEC, "scene", "preview", str(p), "--out", str(tmp_path), "--yes"]
    assert subprocess.run(yes, capture_output=True, check=False).returncode == 2
    assert p.read_bytes() == before


def test_preview_at_another_h(tmp_path):
    out = _preview(SCENES / "cantilever.yaml", tmp_path, "--h", "5")
    assert out["grid"]["shape"] == [12, 4, 4] and out["grid"]["h_mm"] == 5.0
    assert out["digest"] == conditions_digest(read_yaml(SCENES / "cantilever.yaml"), SCENES)


def test_preview_area_of_a_face_heat_load(tmp_path):
    out = _preview(SCENES / "heated_bracket.yaml", tmp_path)
    assert out["physics"] == "thermoelastic"
    assert out["loads"]["heat"] == {
        "kind": "power",
        "region": "pad",
        "nodes": ANY,
        "area_mm2": 4 * 9.0,
    }
    assert out["loads"]["weight"]["kind"] == "force" and out["loads"]["weight"]["area_mm2"] is None
    assert out["loads"]["offset"] == {
        "kind": "uniform",
        "region": None,
        "nodes": 0,
        "area_mm2": None,
    }
    assert out["supports"][0]["temperature_K"] == 293.15
    assert out["supports"][0]["fix"] == ["x", "y", "z"]


def test_preview_of_a_couple_load(tmp_path):
    raw = read_yaml(SCENES / "cantilever.yaml")
    regions = raw["regions"] | {"top": {"face": "+z"}}
    roles = {"keep_solid": [*raw["roles"]["keep_solid"], "top"]}
    loads = raw["loads"] | {
        "twist": {"moment_Nmm": 2.0, "axis": "z",
                  "parts": [{"region": "top", "about_mm": [30.0, 10.0, 20.0]}]}
    }  # fmt: skip
    cases = raw["cases"] | {"turn": {"mean": {"twist": 1.0}, "weight": 1.0}}
    doc = _preview(_scene_with(tmp_path, regions=regions, roles=roles, loads=loads, cases=cases),
                   tmp_path)  # fmt: skip
    assert doc["loads"]["twist"] == {
        "kind": "moment",
        "region": None,
        "parts": ["top"],
        "nodes": 225,
        "area_mm2": None,
    }
    assert doc["loads"]["tip"] == {"kind": "force", "region": "tip", "nodes": 25, "area_mm2": None}


def test_preview_of_an_inertia_relief_block(tmp_path):
    masses = [{"region": "root", "mass_g": 10.0}, {"region": "tip", "mass_g": 5.0}]
    doc = _preview(_scene_with(tmp_path, inertia_relief={"masses": masses}), tmp_path)
    assert doc["inertia_relief"] == {
        "masses": [
            {"region": "root", "mass_g": 10.0, "nodes": 81},
            {"region": "tip", "mass_g": 5.0, "nodes": 25},
        ],
        "total_g": 15.0,
    }
    assert _preview(SCENES / "cantilever.yaml", tmp_path)["inertia_relief"] is None


def test_preview_counts_a_clamp_s_own_nodes(tmp_path):
    clamp = [{"region": "tip_pad", "fix": ["x", "y", "z"], "nodes": "three_node_clamp"}]
    out = _preview(_scene_with(tmp_path, supports=clamp), tmp_path)
    assert out["supports"][0]["nodes"] == 3 and out["regions"]["tip_pad"]["nodes"] > 3


def test_preview_of_the_drone_frame_twin(tmp_path):
    doc = _preview(SCENES / "drone_frame.yaml", tmp_path)
    assert doc["ok"] and doc["scene_json_status"] == "written"
    assert doc["supports"][0]["nodes"] == 3
    assert doc["loads"]["yaw"]["kind"] == "moment"
