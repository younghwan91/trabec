"""What a run's folder may show. Numbers and an STL only for a `done` run whose `final.json` holds
a converged design that the engine's own check accepted; any other end has its state and reason.
"""

from __future__ import annotations

import json
from pathlib import Path

RECORD = "run.json"  # the runner's record, in the run's folder
RUN_DIR = "run"  # the engine's --out, in the run's folder
SMOOTH, DESIGN = "design_smooth.stl", "design.stl"


def load(path: Path):
    """The JSON of `path`, None when it cannot be read."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def load_dict(path: Path) -> dict:
    doc = load(path)
    return doc if isinstance(doc, dict) else {}


def accepted(final: dict) -> bool:
    """Whether `final.json` holds a converged design that was not refused, with its numbers."""
    return (
        final.get("converged") is True
        and not final.get("refused")
        and isinstance(final.get("cases"), dict)
        and bool(final["cases"])
    )


def read(folder: Path) -> dict:
    """{state, reason, is_result, cases, stress, stl, stl_note} of a run's folder.

    `cases` and `stress` are the engine's (`final.json`). `stl` is a file name in `<folder>/run`:
    the smoothed surface, or the design as computed when there is none, with the engine's reason
    in `stl_note` (None when it gave none, e.g. a time limit)."""
    folder = Path(folder)
    record = load_dict(folder / RECORD)
    out = {"state": record.get("state"), "reason": record.get("reason"), "is_result": False,
           "cases": None, "stress": None, "stl": None, "stl_note": None}  # fmt: skip
    final = load_dict(folder / RUN_DIR / "final.json")
    if out["state"] != "done" or not accepted(final):
        return out
    out.update(is_result=True, cases=final["cases"], stress=final.get("stress"))
    export = record.get("export")
    export = export if isinstance(export, dict) else {}
    if export.get("ok") and (folder / RUN_DIR / SMOOTH).is_file():
        out["stl"] = SMOOTH
    elif (folder / RUN_DIR / DESIGN).is_file():
        out.update(stl=DESIGN, stl_note=export.get("reason"))
    return out
