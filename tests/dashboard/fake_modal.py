"""A stand-in for `uv run --extra cloud modal` in the editor's job tests: no Modal, no spend.

Run as `python fake_modal.py run cloud/modal_p0.py --entry ... --tag editor-<id> ...` (the job
queue's `submit_command` with this file in place of `MODAL_COMMAND`), in the editor repo. It reads
the runner's arguments and, like `cloud/modal_p0.py`, prints the worst case, makes
`build/modal/<tag>-<UTC stamp>/`, fills `case-00/run/live/` (frame.json, steps.jsonl, scene.json,
rho-N.u8.gz: the shape of `conftest.write_live`), then writes the run's records into `case-00/run/`
(history.json, final.json, check.json, runtime.json in the shapes `trabec p0 run` writes, and
design.stl), `case-00.json`, `summary.json` and one line of `build/modal/spend.jsonl`. Every record
says `synthetic: true`, so `media.run_label` labels a fake run "synthetic" and it is never shown
as a result; without that mark its records read as a real run's would (fem when converged).

`FAKE_MODAL_MODE` (default ok):
    ok           a converged run, case return code 0
    unconverged  the same, but the run did not converge (history `converged: false`)
    fail         the case fails (return code 1): records, summary and spend line, no design
    cut_refused  the run ends but its 0/1 design is refused (return code 3, `trabec.cli`
                 EXIT_REFUSED): every record (final.json `refused`), design.stl and scene.json
    hang         ignores SIGINT (prints that it did) and never ends; SIGTERM kills it
    refuse       prints "...; not started" and exits 1 before anything is made
`FAKE_MODAL_SECONDS` (default 0): how long ok/unconverged/fail run between the live frames and
the records; `FAKE_MODAL_UNTIL` (a path): they run until that file is there, so a test, not the
machine's speed, says when. A SIGINT then writes a `complete: false` spend line (usd = the worst
case) and exits 130, as `modal run` does after the runner's `finally`.

Standard library only (and dashboard.scene for the scene schema), so a start costs milliseconds.
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import signal
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from dashboard.editor.cost import worst_case_usd  # noqa: E402
from dashboard.scene import SCHEMA as SCENE_SCHEMA  # noqa: E402

MODES = ("ok", "unconverged", "fail", "cut_refused", "hang", "refuse")
SHAPE = (4, 3, 2)
H_MM = 2.5
USD = 0.0123  # what an ok run "costs" (its spend line)
_V = ((0, 0, 0), (10, 0, 0), (0, 7.5, 0), (0, 0, 5))  # a tetrahedron inside the fake grid
TETRA_STL = (
    "solid fake\n"
    + "".join(
        "facet normal 0 0 0\nouter loop\n"
        + "".join(f"vertex {x} {y} {z}\n" for x, y, z in tri)
        + "endloop\nendfacet\n"
        for tri in (
            (_V[0], _V[2], _V[1]),
            (_V[0], _V[1], _V[3]),
            (_V[0], _V[3], _V[2]),
            (_V[1], _V[2], _V[3]),
        )
    )
    + "endsolid fake\n"
)


def say(msg: str) -> None:
    """Unbuffered: the SIGINT handlers speak too, and a print inside an interrupted print raises
    "reentrant call", which ended the run with 1 and not 130."""
    os.write(1, f"{msg}\n".encode())


def parse(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser()
    p.add_argument("command")
    p.add_argument("script")
    for name in ("--entry", "--common", "--gpu", "--cpu", "--timeout", "--max-usd",
                 "--budget-usd", "--spent-usd", "--tag"):  # fmt: skip
        p.add_argument(name, required=True)
    a = p.parse_args(argv)
    if a.command != "run" or not a.script.endswith("modal_p0.py"):
        raise SystemExit(f"fake modal: not a runner call {argv!r}")
    return a


def scene_doc() -> dict:
    return {
        "schema": SCENE_SCHEMA,
        "units": {"length": "mm", "force": "N"},
        "grid": {"shape": list(SHAPE), "h": H_MM, "origin": [0.0, 0.0, 0.0], "units": "mm"},
        "loads": [{"case": "tip", "index": 0, "centroid": [10.0, 3.75, 2.5],
                   "force": [0.0, 0.0, -100.0], "nodes": 4, "push": False}],
        "supports": [{"centroid": [0.0, 3.75, 2.5], "lo": [0.0, 0.0, 0.0], "hi": [0.0, 7.5, 5.0],
                      "normal_axis": 0, "side": -1, "nodes": 12, "kind": "fixed"}],
        "k": 1.0,
        "cases": ["tip"],
        "credits": [],
        "masks": {"encoding": "packbits-base64", "solid": "", "void": ""},
    }  # fmt: skip


def write_json(path: Path, doc) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=1))


def write_live(live: Path, tag: str, steps: int = 2) -> None:
    """Frames as trabec.viz.live.LiveWriter writes them (see conftest.write_live)."""
    live.mkdir(parents=True, exist_ok=True)
    write_json(live / "scene.json", scene_doc())
    n = SHAPE[0] * SHAPE[1] * SHAPE[2]
    for i in range(steps):
        now = time.time()
        row = {"step": i, "J": 2.0 - i, "f": 1.0 - i / 2, "beta": 1.0 + i, "change": 0.2,
               "volume": 0.3, "seconds": 0.1, "t_wall": now}  # fmt: skip
        with (live / "steps.jsonl").open("a") as f:
            f.write(json.dumps(row) + "\n")
        name = f"rho-{i:06d}.u8.gz"
        packed = gzip.compress(bytes([64 * (i + 1)] * n), compresslevel=1, mtime=0)
        (live / name).write_bytes(packed)
        frame = {
            "schema": "trabec.live/1", "run": f"{tag} (fake)", **row, "final": i == steps - 1,
            "is_result": False,
            "grid": {"shape": list(SHAPE), "h_mm": H_MM, "origin_mm": [0.0, 0.0, 0.0]},
            "rho": {"file": name, "dtype": "uint8", "scale": 255, "order": "C",
                    "encoding": "gzip", "bytes": len(packed)},
            "steps_file": "steps.jsonl",
        }  # fmt: skip
        write_json(live / "frame.json", frame)


def append_spend(repo: Path, record: dict) -> None:
    path = repo / "build" / "modal" / "spend.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        f.write(json.dumps(record) + "\n")


def main(argv: list[str]) -> int:
    mode = os.environ.get("FAKE_MODAL_MODE", "ok")
    if mode not in MODES:
        raise SystemExit(f"fake modal: FAKE_MODAL_MODE must be one of {MODES}, got {mode!r}")
    a = parse(argv)
    timeout = int(a.timeout)
    worst = worst_case_usd(timeout)
    say(f"1 case(s) on {a.gpu}, {float(a.cpu):g} cores, 16 GiB; worst case {worst:.4f} USD")
    say(f"recorded spend {a.spent_usd} USD, budget {a.budget_usd} USD")
    say(f"upload {os.environ.get('TRABEC_MODAL_UPLOAD')}")
    say(f"cwd {Path.cwd()}")
    say("argv " + " ".join(argv))
    if mode == "refuse":
        print(f"worst case {worst:.4f} USD would pass the budget {a.budget_usd} USD; not started",
              file=sys.stderr, flush=True)  # fmt: skip
        return 1
    repo = Path.cwd()
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out_dir = repo / "build" / "modal" / f"{a.tag}-{stamp}"
    run = out_dir / "case-00" / "run"
    base = {"date": stamp, "gpu": a.gpu, "out_dir": out_dir.name, "cpu": float(a.cpu),
            "memory_gib": 16.0, "threads": 8, "cases": 1, "estimate": True}  # fmt: skip

    def interrupted(signum, frame):
        append_spend(repo, {**base, "usd": worst, "complete": False})
        say("fake modal: interrupted; the app is stopped")
        raise SystemExit(130)

    if mode == "hang":
        signal.signal(signal.SIGINT, lambda s, f: say("fake modal: SIGINT ignored"))
    else:
        signal.signal(signal.SIGINT, interrupted)
    out_dir.mkdir(parents=True, exist_ok=True)
    write_live(run / "live", a.tag)
    say(f"live frames in {run / 'live'}")
    if mode == "hang":
        while True:
            time.sleep(0.05)
    time.sleep(float(os.environ.get("FAKE_MODAL_SECONDS", "0")))
    gate = os.environ.get("FAKE_MODAL_UNTIL")
    while gate and not os.path.exists(gate):
        time.sleep(0.02)
    rc = {"fail": 1, "cut_refused": 3}.get(mode, 0)
    converged = mode == "ok"
    if rc in (0, 3):
        connected = {"components": 1, "connected": True, "reason": ""}
        status = ("2 steps, converged (objective rule)" if converged
                  else "2 steps, not converged (stopped by max_iter) - not a result")  # fmt: skip
        write_json(run / "history.json", {"synthetic": True, "command": "run", "result": {
            "converged": converged, "stopped_by": "rule" if converged else "max_iter"},
            "rows": [{"iteration": 0, "J": 2.0}, {"iteration": 1, "J": 1.0}]})  # fmt: skip
        if rc == 3:  # the shapes `trabec p0 run` writes when evaluate_binary refuses
            why = "design is not connected: loads and supports lie in 2 different components"
            refused = {"refused": True, "by": "evaluate_binary", "what": "design",
                       "reason": f"evaluate_binary: {why}"}  # fmt: skip
            write_json(run / "final.json", {"synthetic": True, **refused})
            write_json(run / "check.json", {"synthetic": True, "ok": False, "refused": refused})
            status = ("2 steps, not converged (stopped by max_iter); 0/1 cut refused (2 different "
                      "components) - not a result")  # fmt: skip
        else:
            write_json(run / "final.json", {"synthetic": True, "cases": {"tip": {"mean": 1.0,
                       "std": 0.0}}, "overall": {"mean": 1.0, "std": 0.0, "J": 1.0},
                       "connectivity": connected, "volume": 0.3})  # fmt: skip
            write_json(run / "check.json", {"synthetic": True, "ok": True, "components": 1,
                                            "connectivity": connected})  # fmt: skip
        write_json(run / "runtime.json", {"synthetic": True, "status": status})
        (run / "design.stl").write_text(TETRA_STL)  # one small solid the 3D view can draw
        write_json(run / "scene.json", scene_doc())
    write_json(out_dir / "case-00.json", {"args": a.common.split(), "returncode": rc,
                                         "wall_seconds": 1.0, "json": None,
                                         "stderr_tail": "fake failure" if rc else ""})  # fmt: skip
    write_json(out_dir / "summary.json", {"synthetic": True, "gpu": a.gpu, "cases": 1,
                                          "returncodes": [rc], "usd_estimate": USD,
                                          "worst_case_usd": worst})  # fmt: skip
    append_spend(repo, {**base, "usd": USD, "complete": True})
    say(f"== case 0 rc={rc}")
    say(f"-> {out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
