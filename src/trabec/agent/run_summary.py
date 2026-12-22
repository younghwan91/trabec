"""A finished `trabec p0 run` folder as a few lines of text, for the agent that edits its scene.

The first line says whether the run is a result at all: one that did not finish, did not converge
or was refused is labelled NOT A RESULT, so its numbers are not taken for one.
"""

from __future__ import annotations

import json
from pathlib import Path

from trabec.agent.draft import DraftError


def _read(folder: Path, name: str) -> dict:
    """The JSON mapping in `folder`/`name`, {} when there is no such file."""
    path = folder / name
    if not path.is_file():
        return {}
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as err:
        raise DraftError(f"--run: cannot read {path}: {type(err).__name__}") from None
    if not isinstance(doc, dict):
        raise DraftError(f"--run: {path} is not a run record")
    return doc


def _num(v: object) -> str:
    return f"{v:.4g}" if isinstance(v, int | float) else "unknown"


def _problems(history: dict, runtime: dict, final: dict, reference: dict, comparison: dict):
    """Why the run is not a result, one phrase each; empty for a converged, accepted run."""
    result = history.get("result", {})
    if not (runtime and final):
        yield "it did not finish"
    if not result.get("converged"):
        yield f"it did not converge (stopped by {result.get('stopped_by', 'unknown')})"
    for what, doc in (("0/1 design", final), ("reference design", reference),
                      ("equal-mass comparison", comparison)):  # fmt: skip
        if doc.get("refused"):
            yield f"the engine refused the {what}: {doc.get('reason', 'no reason recorded')}"


def summarise_run(run_dir: str | Path) -> str:
    """The run's status, compliances per case, gain over the reference and check findings."""
    folder = Path(run_dir)
    history = _read(folder, "history.json")
    if not history:
        raise DraftError(f"--run: {folder} has no history.json: not the folder of a p0 run")
    runtime, final = _read(folder, "runtime.json"), _read(folder, "final.json")
    check, comparison = _read(folder, "check.json"), _read(folder, "comparison.json")
    bad = list(_problems(history, runtime, final, _read(folder, "reference.json"), comparison))
    if bad:
        lines = [f"NOT A RESULT: {'; '.join(bad)}. Treat its numbers as hints, never as findings."]
    else:
        lines = ["A converged run; its 0/1 design was solved by FEM."]
    options = runtime.get("options") or history.get("options", {})
    lines.append(
        f"run of {options.get('problem', 'unknown')} (name {options.get('name', 'unknown')}), "
        f"h {_num(options.get('h_mm'))} mm, volume fraction {_num(options.get('volume_fraction'))}"
    )
    steps = history.get("result", {}).get("iterations")
    lines.append(f"status: {runtime.get('status') or f'{steps} steps, unfinished'}")
    if final.get("supplementary"):
        lines.append("supplementary: the 0/1 cut was joined afterwards")
    if cases := final.get("cases"):
        lines.append("compliance per case (lower is better), mean and std over its uncertainty:")
        lines += [
            f"  {name}: mean {_num(c.get('mean'))}, std {_num(c.get('std'))}, "
            f"weight {_num(c.get('weight'))}"
            for name, c in cases.items()
        ]
    if comparison and not comparison.get("refused"):
        lines.append("gain over the reference at equal mass (reference / optimised - 1):")
        lines.append(f"  overall: {_num(comparison.get('overall', {}).get('gain'))}")
        lines += [
            f"  {name}: {_num(c.get('gain'))}" for name, c in comparison.get("cases", {}).items()
        ]
    else:
        lines.append("gain over a reference: none reported")
    if check:
        found = {k: check.get(k) for k in ("ok", "components", "watertight", "enclosed_voids",
                                           "detached_anchors")}  # fmt: skip
        found["floating_cells_removed"] = check.get("removed", {}).get("floating_cells_removed")
        lines.append("check of the 0/1 design: " + json.dumps(found, ensure_ascii=False))
    return "\n".join(lines)
