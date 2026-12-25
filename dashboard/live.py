"""Live runs: the `live/` folders a running optimisation writes (`trabec p0 run --live`, or the
Modal relay into build/modal/<batch>/case-<i>/.../live/), schema `trabec.live/1`.

`collect_live` lists every `<root>/build/**/live/frame.json` written within `max_age` seconds
(default 60), newest first; an older one is not listed (a run that stopped or ended). A run's id
is `<root id>/<path of its live folder>`; `live_frame` reads one by id (also when stale, with
`live: false`), `live_rho` resolves the density file the frame names. The id is resolved like
every served path (`files.resolve_served`): inside its root after symlinks and `..`, never a
secret, and it must be a folder named `live`. Only the frame's known keys are passed on, each
checked (numbers finite, the grid three positive cells counts, the density file name
`rho-<step>.u8.gz`), so a malformed frame is refused, never echoed. `live_steps` reads the
run's `steps.jsonl` for its convergence curve: [step, J] of every readable row (thinned to
MAX_CURVE_POINTS, first and last kept), the first J, and J0 where the rows hold it. `editor`
is true for a run the problem editor started (`walk.is_editor_path`). Standard library only.
"""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urlencode

from .config import DEFAULT_EXCLUDE_DIRS
from .files import Guard, Refused, Root, file_url
from .records import Lines, finite, load_json, reason_of
from .walk import EDITOR_DIR, find_files, is_editor_path

SCHEMA = "trabec.live/1"
LIVE_DIR = "live"
MAX_AGE_S = 60.0  # a frame older than this is not a live run
MAX_FRAME_BYTES = 256 * 1024  # a frame.json is ~600 bytes
MAX_RHO_BYTES = 64 * 1024 * 1024  # gzip of uint8 cells; a 2M-cell grid is well under this
MAX_CELLS = 64 * 1024 * 1024
RHO_NAME = re.compile(r"^rho-\d{6,}\.u8\.gz$")
SCALARS = ("J", "f", "beta", "change", "volume", "seconds", "t_wall")
STEPS = "steps.jsonl"
MAX_STEPS_BYTES = 8 * 1024 * 1024  # ~150 bytes a row: 50,000 steps, far over any run's
MAX_CURVE_POINTS = 400  # points of the curve sent; a longer run is thinned evenly


def _num(v) -> float | None:
    return finite(v)


def _bad(why: str) -> Refused:
    return Refused(f"live frame: {why}")


def clean_frame(doc) -> dict:
    """The known keys of a frame.json, checked; Refused when it is not a usable frame."""
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        raise _bad("not a trabec.live/1 frame")
    step = doc.get("step")
    if isinstance(step, bool) or not isinstance(step, int) or step < 0:
        raise _bad("no step")
    grid = doc.get("grid")
    if not isinstance(grid, dict):
        raise _bad("no grid")
    shape, h, origin = grid.get("shape"), _num(grid.get("h_mm")), grid.get("origin_mm")
    if (
        not isinstance(shape, list)
        or len(shape) != 3
        or not all(isinstance(n, int) and not isinstance(n, bool) and n > 0 for n in shape)
        or shape[0] * shape[1] * shape[2] > MAX_CELLS
    ):
        raise _bad("grid shape must be three positive cell counts")
    if h is None or h <= 0:
        raise _bad("grid h_mm must be a positive number")
    if not isinstance(origin, list) or len(origin) != 3 or any(_num(o) is None for o in origin):
        raise _bad("grid origin_mm must be three numbers")
    rho = doc.get("rho")
    if not isinstance(rho, dict) or not isinstance(rho.get("file"), str):
        raise _bad("no density file")
    if not RHO_NAME.match(rho["file"]) or rho.get("dtype") != "uint8":
        raise _bad("density must be rho-<step>.u8.gz of uint8 cells")
    if rho.get("encoding") != "gzip" or rho.get("order") != "C" or rho.get("scale") != 255:
        raise _bad("density must be gzip, C order, scale 255")
    run = doc.get("run")
    return {
        "schema": SCHEMA,
        "run": run if isinstance(run, str) else None,
        "step": step,
        **{k: _num(doc.get(k)) for k in SCALARS},
        "final": doc.get("final") is True,
        "is_result": False,  # never a result, whatever the file says
        "grid": {"shape": list(shape), "h_mm": h, "origin_mm": [float(o) for o in origin]},
        "rho_file": rho["file"],
    }


def _urls(root: Root, live_dir: Path, guard: Guard) -> dict:
    rel = live_dir.relative_to(root.path).as_posix()
    rid = f"{root.id}/{rel}"
    scene = None
    try:
        real = guard.check(live_dir / "scene.json", within=root.path)
        if real.is_file():
            srel = real.relative_to(root.path).as_posix()
            scene = {"path": srel, "url": file_url(root.id, srel, real.stat())}
    except (OSError, Refused):
        scene = None
    return {"id": rid, "root": root.id, "path": rel, "scene": scene,
            "editor": is_editor_path(rel),
            "frame_url": "/api/live/frame?" + urlencode({"run": rid}),
            "steps_url": "/api/live/steps?" + urlencode({"run": rid})}  # fmt: skip


def _read(root: Root, live_dir: Path, guard: Guard, now: float, max_age: float) -> dict:
    frame = live_dir / "frame.json"
    real = guard.check(frame, within=root.path)
    mtime = real.stat().st_mtime
    doc = clean_frame(guard.record(real, MAX_FRAME_BYTES).doc)
    age = max(0.0, now - mtime)
    return {**_urls(root, live_dir, guard), **doc, "age_seconds": age, "updated_at": mtime,
            "live": age <= max_age}  # fmt: skip


def collect_live(
    roots: list[Root],
    guard: Guard,
    now: float,
    max_age: float = MAX_AGE_S,
    exclude_dirs: list[str] | None = None,
) -> dict:
    """{live: [...] newest first, errors: [...]}: every live folder under a root's build/ whose
    frame.json changed within `max_age` seconds of `now`."""
    exclude_dirs = DEFAULT_EXCLUDE_DIRS if exclude_dirs is None else exclude_dirs
    out: list[dict] = []
    lines = Lines()
    with guard.kept.scan("live"):
        for root in roots:
            for f in find_files(root, "frame.json".__eq__, exclude_dirs, lines, (EDITOR_DIR,)):
                if f.path.parent.name != LIVE_DIR:
                    continue
                where = f"{root.id}/{f.rel}"
                try:
                    if now - f.inside(root).stat().st_mtime > max_age or lines.misnamed(where):
                        continue
                    out.append(_read(root, f.path.parent, guard, now, max_age))
                except FileNotFoundError:  # gone since the folder was read
                    continue
                except (OSError, ValueError, Refused) as err:
                    lines.add(where, str(err))
                except Exception as err:  # one bad frame is one line
                    lines.add(where, reason_of(err))
    out.sort(key=lambda r: (-r["updated_at"], r["id"]))
    return {"live": out, "errors": lines.out}


def resolve_live(roots: list[Root], run_id: str, guard: Guard) -> tuple[Root, Path]:
    """(root, live folder) of a run id, or Refused."""
    if not isinstance(run_id, str) or "\x00" in run_id or "/" not in run_id:
        raise Refused("run must be <root id>/<path of a live folder>")
    root_id, rel = run_id.split("/", 1)
    root = next((r for r in roots if r.id == root_id), None)
    if root is None:
        raise Refused(f"unknown root {root_id!r}")
    if not rel or rel.startswith(("/", "\\")):
        raise Refused("path must be relative to its root")
    try:
        target = (root.path / rel).resolve(strict=True)
    except (OSError, RuntimeError) as err:
        raise Refused(f"no such run: {rel}") from err
    if not target.is_relative_to(root.path) or target.name != LIVE_DIR or not target.is_dir():
        raise Refused("not a live folder inside its root")
    guard.check(target)
    return root, target


def live_frame(
    roots: list[Root], guard: Guard, run_id: str, now: float, max_age: float = MAX_AGE_S
) -> dict:
    """The run's latest frame (see `clean_frame`) with `rho_url`, `scene`, `age_seconds` and
    `live` (false when older than `max_age`), or Refused."""
    root, live_dir = resolve_live(roots, run_id, guard)
    try:
        doc = _read(root, live_dir, guard, now, max_age)
    except (OSError, ValueError) as err:
        raise Refused(f"live frame unreadable: {err}") from err
    doc["rho_url"] = "/api/live/rho?" + urlencode({"run": doc["id"], "file": doc["rho_file"]})
    return doc


def live_rho(roots: list[Root], guard: Guard, run_id: str, name: str) -> Path:
    """The density file `name` of a run (gzip bytes), or Refused."""
    root, live_dir = resolve_live(roots, run_id, guard)
    if not isinstance(name, str) or not RHO_NAME.match(name):
        raise Refused("not a density file name")
    real = guard.check(live_dir / name, within=root.path)
    if real.parent != live_dir or not real.is_file():
        raise Refused("no such density file")
    if real.stat().st_size > MAX_RHO_BYTES:
        raise Refused("density file over its cap")
    return real


def _thin(points: list, n: int) -> list:
    """At most `n` of `points`, evenly spaced, the first and the last always among them."""
    if len(points) <= n:
        return points
    picks = sorted({round(i * (len(points) - 1) / (n - 1)) for i in range(n)})
    return [points[i] for i in picks]


def _j0(scales: list) -> float | None:
    """J0, the J of the evenly filled block, from J / f of every row, or None. A row does not name
    J0, but f = J / J0 + the weighted penalties (trabec/topopt/optimize.py), so without penalties
    J / f is J0 in every row; with them it moves. One row alone does not show which. The first J is
    J0 only for a run that starts from that block, which the file does not say either."""
    if len(scales) < 2 or None in scales or min(scales) <= 0:
        return None
    return scales[0] if max(scales) - min(scales) <= 1e-6 * scales[0] else None


def live_steps(roots: list[Root], guard: Guard, run_id: str) -> dict:
    """{id, rows, steps: [[step, J], ...], j_first, j0, last_step} of a run's steps.jsonl, or
    Refused. A row that is not JSON, has no integer step or no finite J is skipped (the writer
    writes a non-finite J as null); `j_first` is the first finite J and `j0` is `_j0`'s."""
    root, live_dir = resolve_live(roots, run_id, guard)
    rid = f"{root.id}/{live_dir.relative_to(root.path).as_posix()}"
    points: list[list] = []
    scales: list[float | None] = []
    try:
        real = guard.check(live_dir / STEPS, within=root.path)
        if real.parent != live_dir:
            raise Refused("steps file outside its live folder")
        text = guard.read_text(real, MAX_STEPS_BYTES, within=root.path) if real.is_file() else ""
    except OSError as err:
        raise Refused(f"steps unreadable: {err}") from err
    for line in text.splitlines():
        try:
            row = load_json(line)[0]
        except ValueError:
            continue
        if not isinstance(row, dict):
            continue
        step, j = row.get("step"), _num(row.get("J"))
        if isinstance(step, bool) or not isinstance(step, int) or step < 0 or j is None:
            continue
        points.append([step, j])
        f = _num(row.get("f"))
        scales.append(j / f if f else None)
    return {"id": rid, "rows": len(points), "steps": _thin(points, MAX_CURVE_POINTS),
            "j_first": points[0][1] if points else None,
            "j0": _j0(scales),
            "last_step": points[-1][0] if points else None}  # fmt: skip
