"""Stands in for `python -m trabec.cli` behind the studio's server: `p0` and `export` are
`fake_engine.py`, `scene preview` and `scene confirm` are played here for the cantilever's box.

`<cwd>/plan.json` is the plan of every run without one of its own (see `fake_engine.py`), and
`preview: "refuse"` or `"nonsense"` in it says how a preview ends, `view` what it draws.
Each `scene` call adds its arguments to `scenes.jsonl`.
"""

import json
import runpy
import sys
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[3]))
argv = sys.argv[1:]
default = Path("plan.json")
plan = json.loads(default.read_text()) if default.exists() else {}

if argv[0] == "devices":
    print(json.dumps({"torch": "2.16.0+cpu", "gpus": [], **plan.get("devices", {})}))
    sys.exit(0)
if argv[0] != "scene":
    if argv[0] == "p0":
        own = Path(argv[argv.index("--out") + 1]).parent / "plan.json"
        if not own.exists():
            own.write_text(json.dumps(plan))
    runpy.run_path(str(HERE.with_name("fake_engine.py")), run_name="__main__")
    sys.exit(0)

import yaml  # noqa: E402

from dashboard.files import Guard  # noqa: E402
from dashboard.scenes import conditions_digest  # noqa: E402

with open("scenes.jsonl", "a") as f:
    f.write(json.dumps(argv) + "\n")
path = Path(next(a for a in argv if a.endswith(".yaml")))
raw = yaml.safe_load(path.read_text())
if argv[1] == "confirm":
    print(f"scene {raw.get('name')} ({path}): the conditions")
    print(f"  grid at h {raw['geometry']['h_mm']:g} mm")
    print(f"digest of these conditions: {conditions_digest(raw, path.parent, Path.cwd(), Guard())}")
    print("not confirmed. If these conditions are right: trabec scene confirm x --yes")
    sys.exit(0)
if plan.get("preview") == "nonsense":
    print("nothing a program can read")
    sys.exit(1)
if plan.get("preview") == "refuse":
    error = {"field": "loads.tip", "message": "loads.tip: the engine's own words"}
    print(json.dumps({"ok": False, "schema": "trabec.scene-preview/1", "error": error}))
    sys.exit(2)
h = float(argv[argv.index("--h") + 1])
shape = [max(1, round(x / h)) for x in (60.0, 20.0, 20.0)]
view = {
    "schema": "trabec-scene-view/1",
    "units": {"length": "mm", "force": "N"},
    "grid": {"shape": shape, "h": h, "origin": [0.0, 0.0, 0.0]},
    "loads": [],
    "supports": [],
    **plan.get("view", {}),
}
(Path(argv[argv.index("--out") + 1]) / "scene.json").write_text(json.dumps(view))
grid = {"shape": shape, "h_mm": h, "cells": shape[0] * shape[1] * shape[2],
        "origin_mm": [0.0] * 3, "bounds_mm": [[0.0] * 3, [60.0, 20.0, 20.0]]}  # fmt: skip
print(json.dumps({"ok": True, "schema": "trabec.scene-preview/1", "summary": "the conditions",
                  "grid": grid, "scene_json_status": "written"}))  # fmt: skip
