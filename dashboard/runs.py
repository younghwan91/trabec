"""Runs: Modal batches (`build/modal/<out_dir>/summary.json` + `case-*.json`) and the
`history.json` each run writes, plus local runs (a `history.json` elsewhere under `build/`),
across every configured root.

One row per case. `status` is "ok", "failed" or "unknown": a Modal case is ok only with exit
code 0; a local run has no exit code, so it is never "failed" unless its record says so (see
`local_status`). Fields come only from the files; a field no file records is null. `seconds`
is the time the run itself reports when it does (`seconds_from: "run"`), else the case's wall time
in the container, setup included (`"wall"`); `wall_seconds` is always the latter. The
convergence curve is J / J0 per history row (J0 from the row itself), thinned to at most
`max_points` points (first and last kept). Costs are per batch (Modal bills the batch, not
the case): `batch_usd` is read by `spend.batch_cost`, the runner's estimate unless its summary says
it was billed (`batch_usd_estimate`). A batch that left a summary and no case files (a remote test
run) is one row too, `case` null: its `final` and `pytest_summary` say how it ended (`batch_case`).

For the 3D viewer each row names the run's `design` (design.stl) and `scene` (scene.json beside
it) when they exist inside the root, with their `/files/` URLs, and three provenance flags taken
from the run's own records: `synthetic`, `unverified` (surrogate-only) and `supplementary` (its
0/1 cut was repaired by `connect_cut`, the rule of `verdicts.is_supplementary`), true or null (no
record says so). Every file is read only inside its root: a batch directory, case file or history
that resolves outside it (a symlink) is skipped with a warning.

Worktrees made from each other carry copies of the same Modal batch, so a Modal case counts once
per `out_dir` + case (as spend.py counts a spend line once per `out_dir`): the kept row is a
copy the 3D view can open (a design, else a history, else any), among those the main checkout's
(a root whose `.git` is a folder; a worktree's is a file), so its id outlives the temporary
worktrees, else the first in root order; `copies` lists the ids of the others (empty for every
other row). A local run's path names no
run (two worktrees may each have build/local/run1), so local runs are never merged.

`j_ratio` is J_final / J0, and `j_ratio_of` says which J that is: "design", the FEM evaluation of
the finished 0/1 design (the CLI's `J_final`, else `overall.J` of the run folder's own
final.json), or "step", J of the last optimisation step, a grey density (a refused, killed or
older run has no other). The two never compare. The curve always holds the steps' values.

`error_tail` is the end of what a failed Modal case printed (`error_text`), else null.

`editor` is true for a run the problem editor started (`walk.is_editor_path`: a segment of its
path starts with `editor-`, as `build/modal/editor-<job>-<stamp>/` does), else false. `job` is
that job's number, and such a run whose own record names no problem (it stopped before it wrote one)
takes `example` from the scene the job froze (`build/editor/jobs/<job>/scene.yaml`).
"""

from __future__ import annotations

import math
import os
import re
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

import yaml

from . import media
from .config import DEFAULT_EXCLUDE_DIRS
from .files import MAX_STL_BYTES, Guard, Refused, Root, inside
from .spend import batch_cost
from .state import mtime_iso
from .verdicts import is_supplementary
from .walk import EDITOR_DIR, build_files, is_editor_path

STAMP = re.compile(r"-(\d{8}T\d{6}Z)$")
EDITOR_BATCH = re.compile(r"^editor-(\d+)-\d{8}T\d{6}Z$")
MAX_SCENE_BYTES = 1024 * 1024  # a scene is a few kB
PROBLEM_ARG = re.compile(r"(?:^|/)problems/([\w.-]+)\.ya?ml$")


def stamp_iso(out_dir: str) -> str | None:
    """`t8-slow-20261220T140836Z` -> `2026-12-20T14:08:36+00:00`; None without a stamp."""
    m = STAMP.search(out_dir)
    if not m:
        return None
    return datetime.strptime(m.group(1), "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC).isoformat()


def _arg(args: list[str], flag: str) -> str | None:
    for k, a in enumerate(args[:-1]):
        if a == flag:
            return args[k + 1]
    return None


def _float(v) -> float | None:
    return float(v) if isinstance(v, int | float) and not isinstance(v, bool) else None


def history_rows(doc) -> list[dict]:
    """Rows of a history.json: either a list of rows or {"rows": [...]} (the CLI's form)."""
    rows = doc.get("rows") if isinstance(doc, dict) else doc
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def curve(rows: list[dict], max_points: int) -> list[dict]:
    """[{iteration, j_ratio}] where J and J0 are finite numbers and J0 > 0."""
    pts = []
    for k, r in enumerate(rows):
        j, j0 = _float(r.get("J")), _float(r.get("J0"))
        if j is None or j0 is None or j0 <= 0:
            continue
        it = r.get("iteration", k)
        pts.append({"iteration": it, "j_ratio": j / j0})
    if len(pts) > max_points >= 2:
        step = (len(pts) - 1) / (max_points - 1)
        pts = [pts[round(i * step)] for i in range(max_points)]
    return pts


def _finite(v) -> float | None:
    v = _float(v)
    return v if v is not None and math.isfinite(v) else None


def _last_step(rows: list[dict]) -> float | None:
    """J of the last history row that has one."""
    return next((j for r in reversed(rows) if (j := _finite(r.get("J"))) is not None), None)


def _design_j(run_dir: Path | None, root: Path, guard: Guard) -> float | None:
    """`overall.J` of the 0/1 design in the run folder's own final.json, or None: no such file, one
    reached through a link (another run's), a refused or disconnected design, or no FEM numbers."""
    path = run_dir / "final.json" if run_dir is not None else None
    if path is None or not _unlinked(path, root):
        return None
    try:
        doc = guard.read_json(path, within=root)
    except (OSError, ValueError, Refused):
        return None
    if not isinstance(doc, dict) or not isinstance(doc.get("overall"), dict) or doc.get("refused"):
        return None
    if doc.get("evaluator") not in (None, "fem") or not media._fem_numbers(doc):
        return None
    return _finite(doc["overall"].get("J"))


def _ratio(design: float | None, step: float | None, j0: float | None) -> dict:
    """J0, J_final, j_ratio and what they measure: the 0/1 design's value when there is one, else
    the last step's (module docstring)."""
    j = design if design is not None else step
    ratio = j / j0 if j0 and j is not None else None
    of = None if ratio is None else "design" if design is not None else "step"
    return {"J0": j0, "J_final": j, "j_ratio": ratio, "j_ratio_of": of}


ERROR_LINES, ERROR_CHARS = 6, 600
TAIL_CUT = 4000  # the runner keeps this much of stderr: a tail this long starts inside a line
_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_KEY_BLOCK = re.compile(
    r"\A(?:(?!-----BEGIN).)*?-----END[^\n]*|-----BEGIN.*?(?:-----END[^\n]*|\Z)", re.S
)
_SECRET = re.compile(
    r"token|secret|passw|passphrase|\bpwd\b|credential|authorization|bearer|cookie|signature"
    r"|(?:api|access|private)[ _-]?key|key[\"']?\s*[=:]"  # not "missing keys [...]" or "KeyError:"
    r"|://[^\s/@]+@"  # a URL with credentials
    r"|\b(?:sk|ak|as|gh[a-z]|github_pat|xox[a-z]|hf|glpat)[-_][a-z0-9_-]{8,}|\bAKIA|\beyJ",
    re.I,
)
# a long run of letters and digits: a bare key, or a hash nobody reads
_OPAQUE = re.compile(r"(?=[A-Za-z+/=]*\d)(?=[\d+/=]*[A-Za-z])[A-Za-z0-9+/=]{32,}")


def error_text(text) -> str | None:
    """The last few lines a program printed, short enough for the page, or None. The text is
    whatever the program wrote, so a line that looks like it carries a secret is dropped whole
    (and the next one when it ends in ":" or "=", its value being there), before any shortening
    could hide what gave it away."""
    if not isinstance(text, str):
        return None
    cut = len(text) >= TAIL_CUT
    lines = _KEY_BLOCK.sub("", _ANSI.sub("", text)).splitlines()[1 if cut else 0 :]
    kept, hidden = [], False
    for line in lines:
        value_of_hidden, hidden = hidden, False
        if _SECRET.search(line) or _OPAQUE.search(line):
            hidden = line.rstrip().endswith((":", "="))
        elif line.strip() and not value_of_hidden:
            kept.append(line.rstrip())
    out: list[str] = []
    for line in reversed(kept[-ERROR_LINES:]):
        if out and len("\n".join([line, *out])) > ERROR_CHARS:
            break
        out.insert(0, line if len(line) <= ERROR_CHARS else line[: ERROR_CHARS - 1] + "…")
    return "\n".join(out) or None


def _kind(args: list[str]) -> str:
    joined = " ".join(args)
    if "-m pytest" in joined or joined.startswith("pytest"):
        return "tests"
    if "trabec.cli" in joined:
        return "cli"
    return "script" if args else "unknown"


def _example(args: list[str], j: dict) -> str | None:
    opts = j.get("options") if isinstance(j.get("options"), dict) else {}
    for v in (j.get("problem"), opts.get("name")):
        if isinstance(v, str):
            return v
    for a in args:
        m = PROBLEM_ARG.search(a)
        if m:
            return m.group(1)
    return None


def _frozen_name(job: str, args: list[str], root: Path, guard: Guard) -> str | None:
    """`name` of the scene that editor job `job` ran, when the run's arguments name that file."""
    rel = f"build/{EDITOR_DIR}/jobs/{job}/scene.yaml"
    if rel not in args:
        return None
    try:
        raw = yaml.safe_load(guard.read_text(root / rel, MAX_SCENE_BYTES, within=root))
    except (OSError, ValueError, Refused, yaml.YAMLError, RecursionError):
        return None
    name = raw.get("name") if isinstance(raw, dict) else None
    return name if isinstance(name, str) and name else None


def _h_mm(args: list[str], j: dict) -> float | None:
    opts = j.get("options") if isinstance(j.get("options"), dict) else {}
    for v in (j.get("h_mm"), opts.get("h_mm")):
        if _float(v) is not None:
            return float(v)
    h = _arg(args, "--h")
    try:
        return float(h) if h is not None else None
    except ValueError:
        return None


def _run_seconds(j: dict) -> float | None:
    """`run_seconds` (opt_run) or `seconds.total` (CLI) of the run's own JSON line."""
    secs = j.get("seconds") if isinstance(j.get("seconds"), dict) else {}
    for v in (j.get("run_seconds"), secs.get("total")):
        if _float(v) is not None:
            return float(v)
    return None


def _seconds(run: float | None, wall: float | None) -> dict:
    source = "run" if run is not None else "wall" if wall is not None else None
    return {"seconds": run if run is not None else wall, "seconds_from": source,
            "wall_seconds": wall}  # fmt: skip


def _int(v) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _text(v) -> str | None:
    return v if isinstance(v, str) else None


def _lexical(path: Path, root: Path) -> Path | None:
    """`path` with ".." folded but no symlink followed, when it stays under `root` so; else None."""
    lex = Path(os.path.normpath(path))
    return lex if lex.is_relative_to(Path(os.path.normpath(root))) else None


def _unlinked(path: Path, root: Path) -> bool:
    """True when `path` is the file it is named as: no link on its way below `root`."""
    lex = _lexical(path, root)
    try:
        return lex is not None and path.resolve(strict=True) == root.resolve() / lex.relative_to(
            os.path.normpath(root)
        )
    except (OSError, RuntimeError):
        return False


def _rel(path: Path, root: Path) -> str:
    """`path` relative to `root` as named (no link followed), else as resolved."""
    lex = _lexical(path, root)
    if lex is not None:
        return lex.relative_to(os.path.normpath(root)).as_posix()
    return path.resolve().relative_to(root.resolve()).as_posix()


def _find_output(
    case_dir: Path,
    outputs: dict,
    root: Path,
    warnings: list[str],
    name: str = "history.json",
    lexical: bool = False,
) -> Path | None:
    """The first output ending in `name` that is a file inside `root`. The case record names its
    outputs, so an absolute or `../` key is never followed out of its case folder (another batch's
    outputs are not this case's) nor out of the root; it is skipped and named in `warnings`.
    `lexical`: the path as the case names it (symlinks not followed, so a linked design.stl stays
    in its own run folder) when that stays under `root`."""
    base, root = root, root.resolve()
    for rel in sorted(k for k in outputs if isinstance(k, str)):
        if not rel.endswith(name):
            continue
        if _lexical(case_dir / rel, case_dir) is None:
            where = "its case folder" if _lexical(case_dir / rel, base) else "the root"
            warnings.append(f"{case_dir.name}: output {rel!r} is outside {where}; skipped")
            continue
        try:
            cand = (case_dir / rel).resolve()
        except (OSError, RuntimeError, ValueError):
            cand = None
        if cand is None or not cand.is_relative_to(root):
            warnings.append(f"{case_dir.name}: output {rel!r} is outside the root; skipped")
            continue
        if cand.is_file():
            return (_lexical(case_dir / rel, base) or cand) if lexical else cand
    return None


def viewer_files(run_dir: Path | None, root: Root, guard: Guard) -> dict:
    """{"design", "scene", "verification", "verification_from"}: the run's design.stl and the
    scene.json beside it, each {path, url, bytes} (the design also `too_large`, over the viewer's
    cap) or None when it is missing, a secret or resolves outside the root; paths are the run
    folder's own (a linked file is not followed to its target's folder). `verification` is that
    folder's own `media.folder_label` (its records alone, never a copy's elsewhere), None
    without a folder. A design reached through a link (the file, or a folder on its way) is not
    the shape those records checked: `linked` is True and `verification` "unknown"."""
    out: dict = {"design": None, "scene": None, "verification": None, "verification_from": None,
                 "linked": None}  # fmt: skip
    if run_dir is None:
        return out
    folder = _lexical(run_dir, root.path)
    try:
        rel_dir = (folder.relative_to(os.path.normpath(root.path)) if folder is not None
                   else run_dir.resolve().relative_to(root.path.resolve())).as_posix()  # fmt: skip
    except (OSError, ValueError):
        rel_dir = None
    if rel_dir is not None:
        out["verification"], out["verification_from"] = media.folder_label(root, guard, rel_dir)
    for key, name in (("design", "design.stl"), ("scene", "scene.json")):
        try:
            real = guard.check(run_dir / name, within=root.path)
        except (OSError, Refused):
            continue
        if not real.is_file():
            continue
        lex = _lexical(run_dir / name, root.path)
        rel = (lex.relative_to(os.path.normpath(root.path)) if lex is not None
               else real.relative_to(root.path.resolve())).as_posix()  # fmt: skip
        size = real.stat().st_size
        entry = {"path": rel, "url": f"/files/{quote(root.id)}/{quote(rel)}", "bytes": size}
        if key == "design":
            entry["too_large"] = size > MAX_STL_BYTES
            if not _unlinked(run_dir / name, root.path):
                out.update(verification="unknown", verification_from=None, linked=True)
        out[key] = entry
    return out


def provenance(docs: list, where: str = "", rows: list | None = None) -> dict:
    """{"synthetic", "unverified", "supplementary"}: true when a record says so, else None
    (unknown, no badge).

    A record says synthetic with `synthetic: true` or `design_status: "synthetic"` (or a path
    naming SYNTHETIC, as the gallery reads it); unverified with `surrogate_only: true`,
    `verified: false`, `design_status: "surrogate"` (the `Overlay.status` word of the videos) or,
    on the history's last row, `info.charge == "surrogate"` (the hybrid loop's mark of a step the
    surrogate took); supplementary by `verdicts.is_supplementary` (`supplementary: true`, a cut
    other than "plain" in `options.cut` or the `cut` record, or `--cut <not plain>` in `args`),
    the same rule the media gallery's `run_label` applies. Each doc is checked at its top level
    and in its `result` and `options`.
    No writer sets these keys yet; a surrogate path that writes design.stl must (api-shape.md)."""
    flat = []
    for d in docs:
        if isinstance(d, dict):
            flat += [d] + [d[k] for k in ("result", "options") if isinstance(d.get(k), dict)]
    last = rows[-1] if rows else {}
    info = last.get("info") if isinstance(last, dict) and isinstance(last.get("info"), dict) else {}
    if info.get("charge") == "surrogate":
        flat.append({"surrogate_only": True})
    syn = "synthetic" in where.lower() or any(
        d.get("synthetic") is True or d.get("design_status") == "synthetic" for d in flat
    )
    unv = any(
        d.get("surrogate_only") is True
        or d.get("verified") is False
        or d.get("design_status") == "surrogate"
        for d in flat
    )
    sup = any(is_supplementary(d) for d in docs)
    return {
        "synthetic": True if syn else None,
        "unverified": True if unv else None,
        "supplementary": True if sup else None,
    }


def run_from_case(
    case: dict,
    case_path: Path,
    guard: Guard,
    max_points: int,
    root: Path | None = None,
    warnings: list[str] | None = None,
) -> dict:
    """One run row from a Modal case JSON (and its history.json when it came back). Outputs are
    read only inside `root` (default: the batch's own directory)."""
    args = [str(a) for a in case.get("args", [])] if isinstance(case.get("args"), list) else []
    j = case.get("json") if isinstance(case.get("json"), dict) else {}
    runtime = case.get("runtime") if isinstance(case.get("runtime"), dict) else {}
    outputs = case.get("outputs") if isinstance(case.get("outputs"), dict) else {}
    case_dir = case_path.with_suffix("")  # case-00.json -> case-00/
    root = root if root is not None else case_path.parent
    warnings = warnings if warnings is not None else []
    hist_path = _find_output(case_dir, outputs, root, warnings, lexical=True)
    design_path = _find_output(case_dir, outputs, root, [], "design.stl", lexical=True)
    rows: list[dict] = []
    hist: dict = {}
    # a history reached through a link is another run's: neither its curve nor its flags (as
    # its folder's label, media.folder_label, does not count it either)
    if hist_path is not None and _unlinked(hist_path, root):
        try:
            doc = guard.read_json(hist_path, within=root)
            rows, hist = history_rows(doc), doc if isinstance(doc, dict) else {}
        except (OSError, ValueError, Refused):
            rows = []
    run_dir = (design_path or hist_path).parent if (design_path or hist_path) else None
    iterations = _int(j.get("steps", j.get("iterations")))
    if iterations is None and rows:
        iterations = len(rows)
    j0 = _finite(j.get("J0"))
    if j0 is None and rows:
        j0 = _finite(rows[-1].get("J0"))
    # a refused cut is no design: its run has the last step's value only
    design = None if j.get("refused") else _finite(j.get("J_final"))
    if design is None and not j.get("refused"):
        design = _design_j(run_dir, root, guard)
    step = next((v for k in ("J_run_last", "J_opt_last") if (v := _finite(j.get(k))) is not None),
                _last_step(rows))  # fmt: skip
    return {
        "kind": _kind(args),
        "example": _example(args, j),
        "h_mm": _h_mm(args, j),
        "device": _text(runtime.get("device")) or _text(case.get("gpu_name")),
        "gpu": _text(case.get("gpu_requested")),
        "threads": _int(case.get("threads")),
        "iterations": iterations,
        "stopped_by": _text(j.get("stopped_by")),
        "converged": j.get("converged") if isinstance(j.get("converged"), bool) else None,
        "converged_by": _text(j.get("converged_by")),
        "refused": _text(j.get("refused")),
        "returncode": _int(case.get("returncode")),
        # a Modal case with no exit code was killed: failed (the page says "종료 코드 없음")
        "status": "ok" if case.get("returncode") == 0 else "failed",
        "error_tail": None
        if case.get("returncode") == 0
        else error_text(case.get("stderr_tail")) or error_text(case.get("stdout")),
        **_seconds(_run_seconds(j), _float(case.get("wall_seconds"))),
        **_ratio(design, step, j0),
        "history_path": hist_path,
        "run_dir": run_dir,
        **provenance([case, j, hist], f"{case_path.parent.name}/{case_path.name}", rows),
        "curve": curve(rows, max_points),
        "args": args,
    }


def batch_case(summary: dict) -> dict:
    """The case record of a batch that left only its summary, in the form `run_from_case` reads.
    Its exit code is `final.returncode`, else the first of `returncodes` that is not 0."""
    final = summary.get("final") if isinstance(summary.get("final"), dict) else {}
    codes = summary.get("returncodes")
    codes = codes if isinstance(codes, list) else []
    code = final.get("returncode", next((c for c in codes if c != 0), 0 if codes else None))
    return {
        "args": final.get("args") or summary.get("args"),
        "returncode": code,
        "ended": "returncode" in final or bool(codes),
        "wall_seconds": final.get("wall_seconds"),
        "gpu_requested": summary.get("gpu"),
        "threads": summary.get("threads"),
        "stdout": summary.get("pytest_summary"),
    }


def _one_row_per_batch(runs: list[dict]) -> tuple[list[dict], int]:
    """A batch whose case files another root still has is those cases: the row made from its summary
    alone goes, its ids kept in the first case's `copies`."""
    cases: dict[str, dict] = {}
    for r in runs:
        if r["source"] == "modal" and r["case"] is not None:
            if r["out_dir"] not in cases or r["case"] < cases[r["out_dir"]]["case"]:
                cases[r["out_dir"]] = r
    kept = []
    for r in runs:
        if r["source"] == "modal" and r["case"] is None and r["out_dir"] in cases:
            cases[r["out_dir"]]["copies"] += [r["id"], *r["copies"]]
        else:
            kept.append(r)
    return kept, len(runs) - len(kept)


def collect_runs(
    roots: list[Root], guard: Guard, max_points: int = 200, exclude_dirs: list[str] | None = None
) -> dict:
    """{runs: [...] newest first, duplicates_dropped, errors: [...], warnings: [...]} over
    `<root>/build/modal/*/summary.json` and local history files. A case that cannot be read or
    processed becomes an error line; it never fails the whole collection."""
    runs: list[dict] = []
    errors: list[str] = []
    warnings: list[str] = []
    exclude_dirs = DEFAULT_EXCLUDE_DIRS if exclude_dirs is None else exclude_dirs
    for root in roots:
        modal = root.path / "build" / "modal"
        for summary_path in sorted(modal.glob("*/summary.json")):
            batch = summary_path.parent
            try:  # check first to warn and skip; read_json(within=) re-checks (a race)
                inside(summary_path, root.path)
            except Refused as err:
                warnings.append(f"{root.id}/{batch.name}: {err}; skipped")
                continue
            try:
                summary = guard.read_json(summary_path, within=root.path)
            except (OSError, ValueError, Refused) as err:
                errors.append(f"{root.id}/{batch.name}/summary.json: {err}")
                continue
            if not isinstance(summary, dict):
                errors.append(f"{root.id}/{batch.name}/summary.json: not an object")
                continue
            cost = batch_cost(summary)
            if cost["error"]:
                errors.append(f"{root.id}/{batch.name}/summary.json: {cost['error']}")
            case_paths = sorted(batch.glob("case-*.json"))
            for case_path in case_paths or [summary_path]:
                try:  # as above: warn and skip; read_json(within=) re-checks
                    inside(case_path, root.path)
                except Refused as err:
                    warnings.append(f"{root.id}/{batch.name}/{case_path.name}: {err}; skipped")
                    continue
                try:
                    case = guard.read_json(case_path, within=root.path)
                except (OSError, ValueError, Refused) as err:
                    errors.append(f"{root.id}/{batch.name}/{case_path.name}: {err}")
                    continue
                if not isinstance(case, dict):
                    continue
                if not case_paths:
                    case = batch_case(case)
                where = f"{root.id}/{batch.name}/{case_path.name}"
                try:
                    found: list[str] = []
                    row = run_from_case(case, case_path, guard, max_points, root.path, found)
                    warnings += [f"{root.id}/{batch.name}/{w}" for w in found]
                    hist = row.pop("history_path")
                    hist_rel = _rel(hist, root.path) if hist else None
                    row.update(viewer_files(row.pop("run_dir"), root, guard))
                except Exception as err:  # one bad record must not take down /api/runs
                    errors.append(f"{where}: {type(err).__name__}: {err}")
                    continue
                made = EDITOR_BATCH.match(batch.name)
                if made and row["example"] is None:
                    row["example"] = _frozen_name(made[1], row["args"], root.path, guard)
                row.update(
                    id=f"{root.id}/{batch.name}/{case_path.stem}",
                    job=int(made[1]) if made else None,
                    source="modal",
                    root=root.id,
                    out_dir=batch.name,
                    case=case_path.stem if case_paths else None,
                    editor=is_editor_path(batch.relative_to(root.path)),
                    history=hist_rel,
                    started_at=stamp_iso(batch.name),
                    batch_cases=summary.get("cases"),
                    batch_usd=cost["usd"],
                    batch_usd_estimate=cost["estimate"],
                    batch_worst_case_usd=_float(summary.get("worst_case_usd")),
                )
                if case.get("ended") is False:  # no record says how the batch ended
                    row["status"] = "unknown"
                runs.append(row)
        runs += _local_runs(root, guard, max_points, exclude_dirs, errors, warnings)
    runs, dropped = _merge_copies(runs, {r.id for r in roots if _is_main_checkout(r.path)})
    runs, bare = _one_row_per_batch(runs)
    dropped += bare
    runs.sort(key=lambda r: (r["started_at"] or "", r["id"]), reverse=True)
    return {"runs": runs, "duplicates_dropped": dropped, "errors": errors, "warnings": warnings}


def _is_main_checkout(path: Path) -> bool:
    try:
        return (path / ".git").is_dir()
    except OSError:
        return False


def _merge_copies(runs: list[dict], main: set[str]) -> tuple[list[dict], int]:
    """One row per Modal `out_dir` + case, the copies' ids in its `copies` (module docstring)."""
    groups: dict[tuple[str, str], list[dict]] = {}
    for r in runs:
        r["copies"] = []
        if r["source"] == "modal":
            groups.setdefault((r["out_dir"], r["case"]), []).append(r)
    drop: set[int] = set()
    for same in groups.values():
        keep = min(
            same, key=lambda r: (r["design"] is None, r["history"] is None, r["root"] not in main)
        )  # stable: else root order
        keep["copies"] = [r["id"] for r in same if r is not keep]
        drop |= {id(r) for r in same if r is not keep}
    return [r for r in runs if id(r) not in drop], len(drop)


_STATUS = {"ok": "ok", "completed": "ok", "done": "ok", "success": "ok", "failed": "failed",
           "error": "failed", "refused": "failed"}  # fmt: skip


def local_status(meta: dict) -> str:
    """A local run has no exit code. Its own `status` (top level or in `result`) decides when it
    has one; else a written `result` means the run finished ("ok"); else "unknown". Never
    "failed" without a record saying so."""
    res = meta.get("result") if isinstance(meta.get("result"), dict) else {}
    for v in (meta.get("status"), res.get("status")):
        if isinstance(v, str):
            return _STATUS.get(v.lower(), "unknown")
    return "ok" if res else "unknown"


def _local_runs(
    root: Root,
    guard: Guard,
    max_points: int,
    exclude_dirs: list[str],
    errors: list[str],
    warnings: list[str],
) -> list[dict]:
    """Rows for history.json files under build/ outside build/modal (local runs).

    The CLI's history ({"options", "result", "rows"}) names the example, grid and device; a bare
    list of rows names none of them, so those fields stay null. Time: the file's mtime.
    """
    out = []
    for path in build_files(
        root.path, lambda n: n == "history.json", exclude_dirs, ("modal", EDITOR_DIR)
    ):
        rel = str(path.relative_to(root.path))
        try:
            inside(path, root.path)  # build_files never enters a symlinked dir; a file may be one
        except Refused as err:
            warnings.append(f"{root.id}/{rel}: {err}; skipped")
            continue
        try:
            # a history reached through a link is another run's: nothing is read from it (no
            # curve, flags, convergence or steps), as on the Modal path
            doc = guard.read_json(path, within=root.path) if _unlinked(path, root.path) else {}
        except (OSError, ValueError, Refused) as err:
            errors.append(f"{root.id}/{rel}: {err}")
            continue
        rows = history_rows(doc)
        meta = doc if isinstance(doc, dict) else {}
        opts = meta.get("options") if isinstance(meta.get("options"), dict) else {}
        res = meta.get("result") if isinstance(meta.get("result"), dict) else {}
        last = rows[-1] if rows else {}
        # while a run writes, a final.json beside it is an earlier run's
        design = None if res.get("stopped_by") == "running" else _design_j(
            path.parent, root.path, guard)  # fmt: skip
        out.append(
            {
                "id": f"{root.id}/{rel}",
                "source": "local",
                "root": root.id,
                "out_dir": str(path.parent.relative_to(root.path)),
                "case": None,
                "editor": is_editor_path(rel),
                "kind": "cli" if meta.get("command") else "unknown",
                "example": opts.get("name") if isinstance(opts.get("name"), str) else None,
                "h_mm": _float(opts.get("h_mm")),
                "device": _text(opts.get("device")),
                "gpu": None,
                "threads": _int(opts.get("threads")),
                "iterations": _int(res.get("iterations", len(rows) if rows else None)),
                "stopped_by": None,
                "converged": c if isinstance(c := res.get("converged"), bool) else None,
                "converged_by": _text(res.get("converged_by")),
                "refused": None,
                "returncode": None,
                "status": local_status(meta),
                **_seconds(None, None),
                "error_tail": None,
                **_ratio(design, _last_step(rows), _finite(last.get("J0"))),
                "history": rel,
                **viewer_files(path.parent, root, guard),
                **provenance([meta], rel, rows),
                "curve": curve(rows, max_points),
                "args": [],
                "started_at": mtime_iso(path),
                "batch_cases": None,
                "batch_usd": None,
                "batch_usd_estimate": False,
                "batch_worst_case_usd": None,
            }
        )
    return out
