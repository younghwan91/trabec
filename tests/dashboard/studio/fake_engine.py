"""Stands in for `python -m trabec.cli` in the studio's tests, with the engine's arguments, files
and exit codes. `<folder>/plan.json` says what a run does (all optional):

    say: [lines]       printed first
    hold: true         wait for `<folder>/go` before the end
    on_int: "exit"     SIGINT ends it (default), "ignore", or "finish": writes its files, exits 0
    on_term: "ignore"  SIGTERM does nothing
    child: true        start a process that ignores SIGINT and SIGTERM and outlives this one
    converged, refused what final.json says (refused: the reason)
    final: false       write no final.json and no session.pt
    exit: n            exit code (default: 3 when refused, else 0)
    export: "refuse", "usage" or "hang" (default: writes design_smooth.stl)
    steps: [n, s]      n live frames of a growing block, one every s seconds, before `hold`
    shape: true        design.stl, design_smooth.stl and scene.json that can be drawn
    final_json: {...}  put over what final.json says, e.g. its cases and stress
    view: {...}        put over the scene view, e.g. its loads and masks

Every call appends {at, event, what, run, argv, pid} lines to `events.jsonl` in the
working directory.
"""

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

argv = sys.argv[1:]
exporting = argv[0] == "export"
run = Path(argv[1]) if exporting else Path(argv[argv.index("--out") + 1])
folder = run.parent
plan = json.loads((folder / "plan.json").read_text())


def event(name):
    row = {
        "at": time.monotonic(),
        "event": name,
        "what": argv[0],
        "run": folder.name,
        "argv": argv,
        "pid": os.getpid(),
    }
    with open("events.jsonl", "a") as f:
        f.write(json.dumps(row) + "\n")


GRID = [24, 8, 8]
VIEW = {
    "schema": "trabec-scene-view/1",
    "units": {"length": "mm", "force": "N"},
    "grid": {"shape": GRID, "h": 2.5, "origin": [0.0, 0.0, 0.0]},
    "loads": [],
    "supports": [],
}


VIEW |= plan.get("view", {})


def solid(name):
    """The STL of a tetrahedron, or no STL at all."""
    if not plan.get("shape"):
        return f"solid {name}"
    p = [(0, 0, 0), (60, 0, 0), (0, 20, 0), (0, 0, 20)]
    faces = [(0, 2, 1), (0, 1, 3), (1, 2, 3), (0, 3, 2)]
    rows = [f"solid {name}"]
    for f in faces:
        corners = [f"vertex {p[i][0]} {p[i][1]} {p[i][2]}" for i in f]
        rows += ["facet normal 0 0 0", "outer loop", *corners, "endloop", "endfacet"]
    return "\n".join([*rows, f"endsolid {name}", ""])


def grow(n, pause):
    """`n` steps written by the engine's own writer; a continuation counts on from the last."""
    import numpy as np

    from trabec.viz.grid import GridMeta
    from trabec.viz.live import LiveWriter

    first, last = 0, run / "last_step"
    if "--resume" in argv and last.exists():
        first = int(last.read_text()) + 1
    out = LiveWriter(run, "a part", GridMeta(tuple(GRID), 2.5, (0.0, 0.0, 0.0)), min_interval=0.0)
    out.scene(VIEW)
    for i in range(first, first + n):
        rho = np.zeros(GRID)
        rho[: 1 + i % 24] = 1.0
        row = {"iteration": i, "J": 1.0 + 1.0 / (1 + i), "f": 1.0, "beta": 1.0, "change": 0.2,
               "volume": 0.3, "seconds_total": pause}  # fmt: skip
        out.step(row, lambda rho=rho: rho)
        last.write_text(str(i))
        time.sleep(pause)


def finish():
    refused = plan.get("refused")
    converged = plan.get("converged", True)
    if plan.get("final", True):
        (run / "session.pt").write_text("steps so far")
        (run / "design.stl").write_text(solid("design"))
        doc = {"converged": converged, "status": "2 steps, the engine's own status"}
        if refused:
            doc |= {"refused": True, "reason": refused}
        else:
            doc |= {
                "cases": {"down": {"mean": 5.0, "std": 0.5, "weight": 1.0, "scale": 1.0}},
                "stress": {"computed": True, "unit": "MPa"},
            }
        (run / "final.json").write_text(json.dumps(doc | plan.get("final_json", {})))
        (run / "scene.json").write_text(
            json.dumps(VIEW if plan.get("shape") else {})
        )  # the engine's last file
    event("end")
    sys.exit(plan.get("exit", 3 if refused else 0))


def interrupted(*_):
    if plan.get("on_int") == "finish":
        finish()
    event("interrupted")
    sys.exit(130)


signal.signal(signal.SIGINT, signal.SIG_IGN if plan.get("on_int") == "ignore" else interrupted)


def terminated(*_):
    event("terminated")
    sys.exit(143)


signal.signal(signal.SIGTERM, signal.SIG_IGN if plan.get("on_term") == "ignore" else terminated)

if exporting:
    event("start")
    if plan.get("export") == "hang":
        time.sleep(60)
    if plan.get("export") == "refuse":
        print("trabec: not exported, nothing written", file=sys.stderr)
        print(json.dumps({"command": "export", "written": False, "reason": "not closed"}))
        sys.exit(3)
    if plan.get("export") == "usage":
        print("trabec: error: design.stl cannot be read", file=sys.stderr)
        sys.exit(2)
    (run / "design_smooth.stl").write_text(solid("smooth"))
    event("end")
    sys.exit(0)

(run / "live").mkdir(parents=True, exist_ok=True)
(run / "live" / "frame.json").write_text(json.dumps({"step": 1, "is_result": False}))
if plan.get("child"):
    code = (
        "import signal, sys, time\n"
        "signal.signal(signal.SIGINT, signal.SIG_IGN)\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "open(sys.argv[1], 'w').close()\n"
        "time.sleep(60)\n"
    )
    subprocess.Popen([sys.executable, "-c", code, str(folder / "child")])
    while not (folder / "child").exists():
        time.sleep(0.01)
for line in plan.get("say", []):
    print(line, flush=True)
event("start")
if plan.get("steps"):
    grow(*plan["steps"])
while plan.get("hold") and not (folder / "go").exists():
    time.sleep(0.01)
finish()
