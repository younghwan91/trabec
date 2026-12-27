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


def finish():
    refused = plan.get("refused")
    converged = plan.get("converged", True)
    if plan.get("final", True):
        (run / "session.pt").write_text("steps so far")
        (run / "design.stl").write_text("solid design")
        doc = {"converged": converged, "status": "2 steps, the engine's own status"}
        if refused:
            doc |= {"refused": True, "reason": refused}
        else:
            doc |= {
                "cases": {"down": {"mean": 5.0, "std": 0.5, "weight": 1.0, "scale": 1.0}},
                "stress": {"computed": True, "unit": "MPa"},
            }
        (run / "final.json").write_text(json.dumps(doc))
        (run / "scene.json").write_text("{}")  # the engine's last file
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
    (run / "design_smooth.stl").write_text("solid smooth")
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
while plan.get("hold") and not (folder / "go").exists():
    time.sleep(0.01)
finish()
