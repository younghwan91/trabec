"""Runs: Modal batches (`build/modal/<out_dir>/summary.json` + `case-*.json`) and the
`history.json` each run writes, plus local runs (a `history.json` elsewhere under `build/`),
across every configured root.

One row per case. `status` is about the process: "ok", "failed" or "unknown". A Modal case is ok
with exit code 0, or with 3, the CLI's word for a refusal, when a refusal is on record; a local run
has no exit code, so it is never "failed" unless its record says so (see `local_status`), and
"unknown" while it is still going or was cut short. Fields come only from the files; a field no
file records is null. `seconds`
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
run (two worktrees may each have build/local/run1), so local runs are never merged with each
other. A local folder whose history holds the very same rows as a Modal run's, their times
included, is a copy of that run (`_merge_local`): it has no row, its id is in that row's `copies`.

What a run did stands in its own folder's records (`media.folder_records`, one read for the label
and for these fields; a Modal case's own line comes first): `refused` (why the FEM check refused
the 0/1 design) and `components`, `stopped_by`, `device`, `seconds`, `volume_fraction` (what the
run was allowed), `gain` (over the reference at equal mass, only for a confirmed plain design).
While a run writes (`verification` "running", or "aborted" once it is silent for
`media.ABORTED_AFTER_S`), the other records in its folder are an earlier run's and are not read.
`unreadable` names the records that are there and could not be read (each an `errors` line, too);
`fem_record` says whether final.json, the FEM check of the 0/1 design, was "read", is "missing" or
"unreadable" (null: no folder came back).

`started_at` only from a time stamp in a folder name. A local run without one has `ended_at`, the
file time of its last record; `written_at` is that time also while it is still going.

`task` is what the arguments ran: "optimisation", "study" (Q4), "tests", "measurement"
(tools/bench_*, stagnation_ab, `p0 profile`) or null. `converged` is an optimisation's; a
measurement's linear solver has `solver_converged`. A study has `sigmas` and `refused_sigmas`,
and is `refused` only when every one of its sigmas was.

`resumed_from` is the session a run was continued from (`--resume`), `resumes` the id of the run
that wrote it (null when it is not in the list) and `chain` {parts, iterations, seconds, usd} what
the whole took, over all of its parts; a sum with a part unknown is null. The row's own `seconds`
and `batch_usd` stay those of its own part, so sums over rows stay right.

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

import hashlib
import json
import os
import re
import stat
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from . import media
from .config import DEFAULT_EXCLUDE_DIRS
from .files import MAX_STL_BYTES, MAX_YAML_BYTES, Guard, Refused, Root, file_url
from .media import FolderRecords
from .records import (
    Lines,
    Rows,
    finite,
    fit,
    history_rows,
    load_json,
    not_numbers,
    points,
    read_yaml,
    reason_of,
    shown,
)  # noqa: E501
from .spend import batch_cost
from .verdicts import is_supplementary
from .walk import EDITOR_DIR, SKIPPED, STAMP, find_files, is_editor_path, list_folder

MODAL_CASE = re.compile(r"(?:^|/)build/modal/([^/]+)/(case-\d+)/")
EDITOR_BATCH = re.compile(r"^editor-(\d+)" + STAMP.pattern)
PROBLEM_ARG = re.compile(r"(?:^|/)problems/([\w.-]+)\.ya?ml$")


def stamp_iso(out_dir: str) -> str | None:
    """`t8-slow-20261220T140836Z` -> `2026-12-20T14:08:36+00:00`; None without a stamp."""
    m = STAMP.search(out_dir)
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1), "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC).isoformat()
    except ValueError:  # digits that are no time
        return None


def folder_stamp(rel: str) -> str | None:
    """The time stamp of the innermost stamped folder of `rel`, as `stamp_iso`; else None."""
    return next((t for part in reversed(rel.split("/")) if (t := stamp_iso(part))), None)


def _arg(args: list[str], flag: str) -> str | None:
    for k, a in enumerate(args[:-1]):
        if a == flag:
            return args[k + 1]
    return None


def curve(rows: list[dict], max_points: int) -> list[dict]:
    """[{iteration, j_ratio}] where J and J0 are finite numbers and J0 > 0."""
    return thin(points(rows), max_points)


def thin(pts: tuple[list, list], max_points: int) -> list[dict]:
    its, ratios = pts
    at = range(len(its))
    if len(its) > max_points >= 2:
        step = (len(its) - 1) / (max_points - 1)
        at = [round(i * step) for i in range(max_points)]
    return [{"iteration": its[k], "j_ratio": ratios[k]} for k in at]


def _design_j(rec: FolderRecords) -> float | None:
    """`overall.J` of the 0/1 design in the run folder's own final.json, or None: no such file, one
    reached through a link (another run's), a refused or disconnected design, or no FEM numbers."""
    doc = rec.get("final.json")
    if not isinstance(doc.get("overall"), dict) or doc.get("refused"):
        return None
    if doc.get("evaluator") not in (None, "fem") or not media._fem_numbers(doc):
        return None
    return finite(doc["overall"].get("J"))


def _ratio(design: float | None, step: float | None, j0: float | None) -> dict:
    """J0, J_final, j_ratio and what they measure: the 0/1 design's value when there is one, else
    the last step's (module docstring)."""
    j = design if design is not None else step
    ratio = finite(j / j0) if j0 and j is not None else None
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
    if "trabec.cli" in joined or _is_cli(args):
        return "cli"
    return "script" if args else "unknown"


_BENCH = re.compile(r"(?:^|/)(?:bench_\w+|stagnation_ab)\.py$")
_CLI_TASK = {"run": "optimisation", "q4": "study", "profile": "measurement"}


def _is_cli(args: list[str]) -> bool:
    """`python -m trabec.cli ...` (or the package's name before it was trabec)."""
    return len(args) > 1 and args[0] == "-m" and args[1].endswith(".cli")


def _task(args: list[str]) -> str | None:
    """What a command does (module docstring), from its arguments alone."""
    if _kind(args) == "tests":
        return "tests"
    if _is_cli(args):
        return _CLI_TASK.get(args[3]) if args[2:3] == ["p0"] and len(args) > 3 else None
    if any(_BENCH.search(a) for a in args[:1]):
        return "measurement"
    return "optimisation" if args and args[0].endswith("opt_run.py") else None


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

    def name_in(text: str) -> str | None:
        raw = read_yaml(text)
        name = raw.get("name") if isinstance(raw, dict) else None
        return shown(name) if isinstance(name, str) and name else None

    try:
        return guard.made(root / rel, "scene name", name_in, MAX_YAML_BYTES, within=root)
    except (OSError, ValueError, Refused):
        return None


def _h_mm(args: list[str], j: dict) -> float | None:
    opts = j.get("options") if isinstance(j.get("options"), dict) else {}
    for v in (j.get("h_mm"), opts.get("h_mm")):
        if finite(v) is not None:
            return float(v)
    h = _arg(args, "--h")
    try:
        return finite(float(h)) if h is not None else None
    except ValueError:
        return None


def _run_seconds(j: dict) -> float | None:
    """`run_seconds` (opt_run) or `seconds.total` (CLI) of the run's own JSON line."""
    secs = j.get("seconds") if isinstance(j.get("seconds"), dict) else {}
    for v in (j.get("run_seconds"), secs.get("total")):
        if finite(v) is not None:
            return float(v)
    return None


def _seconds(run: float | None, wall: float | None) -> dict:
    source = "run" if run is not None else "wall" if wall is not None else None
    return {"seconds": run if run is not None else wall, "seconds_from": source,
            "wall_seconds": wall}  # fmt: skip


def _dicts(*docs) -> list[dict]:
    return [d for d in docs if isinstance(d, dict)]


def _refusal(rec: FolderRecords) -> str | None:
    """Why the FEM check refused the 0/1 design, from the run folder's records, or None."""
    for doc in _dicts(rec.get("check.json").get("refused"), rec.get("final.json")):
        if doc.get("refused") is True:
            return _text(doc.get("reason")) or "0/1 cut refused"
    m = media.CUT_REFUSED.search(_text(rec.get("runtime.json").get("status")) or "")
    return (m[1] or m[0]) if m else None


def _sigmas(j: dict) -> dict:
    """{"sigmas", "refused_sigmas"} of a Q4 study's own line, None each for any other run, and
    the reason of the first refusal under "why"."""
    all_, bad = j.get("sigmas"), j.get("invalid_sigmas")
    if not isinstance(all_, dict) or not isinstance(bad, list):
        return {"sigmas": None, "refused_sigmas": None}
    bad = [str(s) for s in bad]
    first = all_.get(bad[0]) if bad else None
    invalid = first.get("invalid") if isinstance(first, dict) else None
    why = _text(invalid.get("reason")) if isinstance(invalid, dict) else None
    return {"sigmas": [str(s) for s in all_], "refused_sigmas": bad, "why": why}


def _volume(rec: FolderRecords, hist: dict, *options) -> float | None:
    """The volume fraction a run was allowed: its options', else the problem's own settings."""
    places = [hist.get("options"), rec.get("runtime.json").get("options"), *options,
              hist.get("settings")]  # fmt: skip
    found = (finite(d.get("volume_fraction")) for d in _dicts(*places))
    return next((v for v in found if v is not None), None)


def _gain(rec: FolderRecords, row: dict) -> float | None:
    """The reference's mean compliance over the design's, minus 1 (trabec/problem/reference.py), at
    equal mass, for a confirmed plain design."""
    doc = rec.get("comparison.json")
    if (
        row["verification"] != "fem"
        or any(row[k] for k in FLAGS)
        or doc.get("equal_mass") is not True
    ):
        return None
    overall = doc.get("overall")
    return finite(overall.get("gain")) if isinstance(overall, dict) else None


def _records_say(rec: FolderRecords, folder: bool) -> dict:
    """{"unreadable", "fem_record"} (module docstring)."""
    fem = None
    if folder:
        fem = "unreadable" if "final.json" in rec.errors else "missing"
        if rec.get("final.json") or rec.label[0] == "fem":
            fem = "read"
    return {"unreadable": sorted(rec.errors), "fem_record": fem}


FLAGS = ("synthetic", "unverified", "supplementary", "linked")


def _int(v) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _text(v) -> str | None:
    return v if isinstance(v, str) else None


def _lexical(path: Path, root: Path) -> Path | None:
    """`path` with ".." folded but no symlink followed, when it stays under `root` so; else None."""
    lex, base = os.path.normpath(path), os.path.normpath(root)
    return Path(lex) if lex == base or lex.startswith(base.rstrip("/") + "/") else None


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
    closed: dict[str, str] | None = None,
    resolved: Callable[[str], str] = os.path.realpath,
) -> Path | None:
    """The first output ending in `name` that is a file inside `root`. The case record names its
    outputs, so an absolute or `../` key is never followed out of its case folder (another batch's
    outputs are not this case's) nor out of the root; it is skipped and named in `warnings`.
    `lexical`: the path as the case names it (symlinks not followed, so a linked design.stl stays
    in its own run folder) when that stays under `root`. `closed` gets {output: why} of one in a
    folder that cannot be looked into; `resolved` follows links (`Kept.real`)."""
    base, root = root, Path(resolved(str(root)))
    for rel in sorted(k for k in outputs if isinstance(k, str)):
        if not rel.endswith(name):
            continue
        if _lexical(case_dir / rel, case_dir) is None:
            where = "its case folder" if _lexical(case_dir / rel, base) else "the root"
            warnings.append(f"{case_dir.name}: output {rel!r} is outside {where}; skipped")
            continue
        try:
            cand = Path(resolved(str(case_dir / rel)))
        except (OSError, RuntimeError, ValueError):
            cand = None
        if cand is None or not cand.is_relative_to(root):
            warnings.append(f"{case_dir.name}: output {rel!r} is outside the root; skipped")
            continue
        try:
            if cand.is_file():
                return (_lexical(case_dir / rel, base) or cand) if lexical else cand
        except OSError as err:
            if closed is not None:
                closed[rel] = f"파일을 열지 못했습니다({err.strerror or type(err).__name__})"
    return None


def run_records(
    run_dir: Path | None, root: Root, guard: Guard, ended: str | None = None
) -> FolderRecords:
    """`media.folder_records` of a run's own folder as it is named; empty without one."""
    folder = _lexical(run_dir, root.path) if run_dir is not None else None
    try:
        if folder is None:
            if run_dir is None:
                return FolderRecords()
            rel = run_dir.resolve().relative_to(root.path.resolve())
        else:
            rel = folder.relative_to(os.path.normpath(root.path))
    except (OSError, ValueError):
        return FolderRecords()
    return media.folder_records(root, guard, rel.as_posix(), ended)


def viewer_files(run_dir: Path | None, root: Root, guard: Guard, rec: FolderRecords) -> dict:
    """{"design", "scene", "verification", "verification_from"}: the run's design.stl and the
    scene.json beside it, each {path, url, bytes} (the design also `too_large`, over the viewer's
    cap) or None when it is missing, a secret or resolves outside the root; paths are the run
    folder's own (a linked file is not followed to its target's folder). `verification` is that
    folder's own label (`rec`: its records alone, never a copy's elsewhere), None
    without a folder. A design reached through a link (the file, or a folder on its way) is not
    the shape those records checked: `linked` is True and `verification` "unknown"."""
    out: dict = {"design": None, "scene": None, "verification": None, "verification_from": None,
                 "linked": None}  # fmt: skip
    if run_dir is None:
        return out
    out["verification"], out["verification_from"] = rec.label
    for key, name in (("design", "design.stl"), ("scene", "scene.json")):
        try:
            real = rec.own(name) or guard.check(run_dir / name, within=root.path)
            st = os.stat(real)
        except (OSError, Refused):
            continue
        if not stat.S_ISREG(st.st_mode):
            continue
        lex = _lexical(run_dir / name, root.path)
        rel = (lex.relative_to(os.path.normpath(root.path)) if lex is not None
               else real.relative_to(root.path.resolve())).as_posix()  # fmt: skip
        entry = {"path": rel, "url": file_url(root.id, rel, st), "bytes": st.st_size}
        if key == "design":
            entry["too_large"] = st.st_size > MAX_STL_BYTES
            if rec.own(name) is None and not _unlinked(run_dir / name, root.path):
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


def _history(path: Path | None, run_dir: Path | None, rec: FolderRecords, root: Path,
             guard: Guard) -> tuple[object, Rows]:  # fmt: skip
    """The history at `path` without its rows, and what they say; ({}, no rows) when it is
    unreadable, or reached through a link: that is another run's, so neither its curve nor its
    flags count (as its folder's label does not count it either)."""
    here = path is not None and path.parent == run_dir
    if path is None or not (here and rec.own(path.name)) and not _unlinked(path, root):
        return {}, Rows()
    if here and path.name in rec.docs and path.name not in rec.errors:
        return rec.docs[path.name], rec.rows.get(path.name, Rows())
    try:
        got = guard.record(path, within=root)
    except (OSError, ValueError, Refused):
        return {}, Rows()
    return got.doc, got.rows


def _printed(case: dict, case_path: Path, root: Path, guard: Guard) -> str | None:
    """`error_text` of what a failed case printed: its standard error, else its output. The case's
    record is kept without them, so its file is read for them once more."""

    def last_lines(text: str) -> str | None:
        doc = load_json(text)[0]
        doc = doc if isinstance(doc, dict) else {}
        return error_text(doc.get("stderr_tail")) or error_text(doc.get("stdout"))

    if "stdout" in case or "stderr_tail" in case:  # not from a case file (`batch_case`)
        return error_text(case.get("stderr_tail")) or error_text(case.get("stdout"))
    try:
        return guard.made(case_path, "printed", last_lines, within=root)
    except (OSError, ValueError, Refused):
        return None


def run_from_case(
    case: dict,
    case_path: Path,
    guard: Guard,
    max_points: int,
    root: Root,
    warnings: list[str] | None = None,
) -> dict:
    """One run row from a Modal case JSON and the records of its run folder when that came back.
    Outputs are read only inside `root`."""
    args = [str(a) for a in case.get("args", [])] if isinstance(case.get("args"), list) else []
    j = case.get("json") if isinstance(case.get("json"), dict) else {}
    runtime = case.get("runtime") if isinstance(case.get("runtime"), dict) else {}
    outputs = case.get("outputs") if isinstance(case.get("outputs"), dict) else {}
    case_dir = case_path.with_suffix("")  # case-00.json -> case-00/
    warnings, closed = warnings if warnings is not None else [], {}
    how = {"lexical": True, "closed": closed, "resolved": guard.kept.real}
    hist_path = _find_output(case_dir, outputs, root.path, warnings, **how)
    design_path = _find_output(case_dir, outputs, root.path, [], "design.stl", **how)
    run_dir = (design_path or hist_path).parent if (design_path or hist_path) else None
    code = case.get("returncode")
    rec = run_records(run_dir, root, guard, media.ended_by(code))
    doc, rows = _history(hist_path, run_dir, rec, root.path, guard)
    hist = doc if isinstance(doc, dict) else {}
    iterations = _int(j.get("steps", j.get("iterations")))
    if iterations is None and rows.n:
        iterations = rows.n
    j0 = finite(j.get("J0"))
    if j0 is None and rows.last:
        j0 = finite(rows.last.get("J0"))
    task, sigmas = _task(args), _sigmas(j)
    every = bool(sigmas["refused_sigmas"]) and sigmas["refused_sigmas"] == sigmas["sigmas"]
    why = sigmas.pop("why", None)
    refused = _text(j.get("refused")) or _refusal(rec) or ((why or "refused") if every else None)
    # a refused cut is no design: its run has the last step's value only
    design = None if refused else finite(j.get("J_final"))
    if design is None and not refused:
        design = _design_j(rec)
    step = next((v for k in ("J_run_last", "J_opt_last") if (v := finite(j.get(k))) is not None),
                rows.step)  # fmt: skip
    # exit code 3 is the CLI's word for "refused", when a refusal is on record; else a failure (a
    # Modal case with no exit code was killed: the page says "종료 코드 없음")
    on_record = refused or sigmas["refused_sigmas"] or _text(j.get("comparison_refused")) or (
        rec.label[0] in ("reference_refused", "mass_refused"))  # fmt: skip
    ok = code == 0 or (code == 3 and _is_cli(args) and bool(on_record))
    converged = j.get("converged") if isinstance(j.get("converged"), bool) else None
    options = _dicts(j.get("options"))
    row = {
        "kind": _kind(args),
        "task": task,
        "example": _example(args, j),
        "h_mm": _h_mm(args, j),
        "device": _text(runtime.get("device")) or _text(case.get("gpu_name")),
        "gpu": _text(case.get("gpu_requested")),
        "threads": _int(case.get("threads")),
        "iterations": iterations,
        "stopped_by": _text(j.get("stopped_by")),
        "converged": converged if task in ("optimisation", None) else None,
        "converged_by": _text(j.get("converged_by")),
        "solver_converged": converged if task == "measurement" else None,
        "refused": refused,
        **sigmas,
        "components": _int(rec.get("check.json").get("components")),
        "returncode": _int(code),
        "status": "ok" if ok else "failed",
        "error_tail": None if ok else _printed(case, case_path, root.path, guard),
        **_seconds(_run_seconds(j), finite(case.get("wall_seconds"))),
        **_ratio(design, step, j0),
        "volume_fraction": _volume(rec, hist, *options),
        "history": _rel(hist_path, root.path) if hist_path else None,
        **viewer_files(run_dir, root, guard, rec),
        **_records_say(rec, run_dir is not None),
        **provenance([case, j, hist], f"{case_path.parent.name}/{case_path.name}",
                     [rows.last] if rows.last else None),
        "curve": thin(rows.points, max_points),
        "args": args,
        "resumed_from": _arg(args, "--resume") or next(
            (v for d in options if (v := _text(d.get("resumed_from")))), None),
        "_rows": rows,
        "_history": hist_path,
        "_errors": {**closed, **rec.errors, **{n: not_numbers(b) for n, b in rec.bad.items()}},
    }  # fmt: skip
    return {**row, "gain": _gain(rec, row)}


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
    """{runs: [...] newest first, duplicates_dropped, errors: [...], warnings: [...], left_out:
    [...]} over `<root>/build/modal/*/summary.json` and local history files. A case that cannot be
    read or processed becomes an error line; it never fails the whole collection. `left_out`
    ({file, why}) are the records whose runs are not in `runs` for that reason, in no other copy
    either: the list says how many it lacks."""
    exclude_dirs = DEFAULT_EXCLUDE_DIRS if exclude_dirs is None else exclude_dirs
    with guard.kept.scan("runs"):
        return _collect(roots, guard, max_points, exclude_dirs)


def _collect(roots: list[Root], guard: Guard, max_points: int, exclude_dirs: list[str]) -> dict:
    runs: list[dict] = []
    lost: list[dict] = []  # {file, why, batch, case (None: the whole batch)}
    lines = Lines(end="/")
    warnings: list[str] = []
    for root in roots:
        runs += _modal_runs(root, guard, max_points, lines, warnings, lost)
        runs += _local_runs(root, guard, max_points, exclude_dirs, lines, warnings, lost)
    lost += [{**e, "batch": None, "case": None} for e in lines.left]
    have = {b for r in runs for b in (r.get("out_dir"), (r.get("out_dir"), r.get("case")))}
    runs, dropped = _merge_copies(runs, {r.id for r in roots if _is_main_checkout(r.path)})
    runs, bare = _one_row_per_batch(runs)
    dropped += bare
    runs, local = _merge_local(runs, {r.id: r for r in roots}, guard)
    dropped += local
    _link_parts(runs)
    for r in runs:
        del r["_rows"], r["_history"]
    at = lambda r: r["started_at"] or r["ended_at"] or r["written_at"] or ""  # noqa: E731
    runs.sort(key=lambda r: (at(r), r["id"]), reverse=True)
    left_out: dict = {}  # copies of one record are one run: the first root's is named
    for e in lost:
        key = (e["batch"], e["case"]) if e["case"] else e["batch"] or e["file"]
        if key not in have:
            left_out.setdefault(key, {"file": e["file"], "why": e["why"]})
    body = {"runs": runs, "duplicates_dropped": dropped, "errors": lines.out,
            "warnings": [shown(w) for w in warnings],
            "left_out": list(left_out.values())}  # fmt: skip
    return fit(body, {"runs": lambda r: str(r.get("id"))})


def _modal_runs(root: Root, guard: Guard, max_points: int, lines: Lines, warnings: list[str],
                lost: list[dict]) -> list[dict]:  # fmt: skip
    """Rows of the batches under `build/modal`, one per case. One bad record is one line."""
    out = []
    modal = root.path / "build" / "modal"
    batches = list_folder(modal, lambda err: lines.closed(f"{root.id}/build/modal", err))
    for entry in sorted(batches, key=lambda e: e.name):
        batch, at = modal / entry.name, f"{root.id}/{entry.name}"
        names = {e.name for e in list_folder(batch, lambda err, at=at: lines.closed(at, err))}
        if "summary.json" not in names or lines.misnamed(at, folder=True):
            continue

        def gone(file: str, why: str, case: str | None = None, batch: Path = batch) -> None:
            lines.add(file, why)
            lost.append({"file": shown(file), "why": shown(why), "batch": batch.name, "case": case})

        summary_path = batch / "summary.json"
        try:
            real = guard.inside(summary_path, root.path)
        except Refused as err:
            warnings.append(f"{at}: {err}; skipped")
            continue
        try:
            record = guard.record(real)
        except FileNotFoundError:
            continue  # gone since the folder was read
        except (OSError, ValueError, Refused) as err:
            gone(f"{at}/summary.json", str(err))
            continue
        if not isinstance(record.doc, dict):
            gone(f"{at}/summary.json", "not an object")
            continue
        summary = record.doc
        cost = batch_cost(summary, record.bad)
        if record.bad or cost["error"]:
            lines.add(
                f"{at}/summary.json", not_numbers(record.bad) if record.bad else cost["error"]
            )
        cases = sorted(n for n in names if n.startswith("case-") and n.endswith(".json"))
        for name in cases or ["summary.json"]:
            case_path, where = batch / name, f"{at}/{name}"
            stem = case_path.stem if cases else None
            if lines.misnamed(where):
                continue
            try:
                real = guard.inside(case_path, root.path)
            except Refused as err:
                warnings.append(f"{where}: {err}; skipped")
                continue
            try:
                record = guard.record(real)
                if not isinstance(record.doc, dict):
                    raise ValueError("not an object")
            except FileNotFoundError:
                continue
            except (OSError, ValueError, Refused) as err:
                gone(where, str(err), stem)
                continue
            if cases and record.bad:
                lines.add(where, not_numbers(record.bad))
            case = record.doc if cases else batch_case(record.doc)
            try:
                found: list[str] = []
                row = run_from_case(case, case_path, guard, max_points, root, found)
                made = EDITOR_BATCH.match(batch.name)
                if made and row["example"] is None:
                    row["example"] = _frozen_name(made[1], row["args"], root.path, guard)
            except Exception as err:  # one bad record must not take down /api/runs
                gone(where, reason_of(err), stem)
                continue
            warnings += [f"{at}/{w}" for w in found]
            for n, reason in row.pop("_errors").items():
                lines.add(f"{where}, {n}", reason)
            row.update(
                id=f"{at}/{case_path.stem}",
                job=int(made[1]) if made else None,
                source="modal",
                root=root.id,
                out_dir=batch.name,
                case=stem,
                editor=is_editor_path(batch.name),
                started_at=stamp_iso(batch.name),
                ended_at=None,  # its files were written by the download
                written_at=None,
                batch_cases=_int(summary.get("cases")),
                batch_usd=cost["usd"],
                batch_usd_estimate=cost["estimate"],
                batch_worst_case_usd=finite(summary.get("worst_case_usd")),
            )
            if case.get("ended") is False:  # no record says how the batch ended
                row["status"] = "unknown"
            out.append(row)
    return out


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


def _merge_local(runs: list[dict], roots: dict[str, Root], guard: Guard) -> tuple[list[dict], int]:
    """A local folder whose history has the very same rows as a Modal run's is a copy of it: its id
    goes to that run's `copies` (module docstring). Rows count only when each says how long its step
    took: equal values may be a repeat, equal times are not."""

    def key(rows: Rows):
        return rows.n, rows.last.get("J"), rows.last["seconds_total"]

    def every_row(r: dict) -> str | None:
        """A digest of the run's rows; its history is read for it once more, and only when it looks
        like another's."""

        def digest(text: str) -> str:
            rows = json.dumps(history_rows(load_json(text)[0]), sort_keys=True)
            return hashlib.blake2b(rows.encode("utf-8", "replace")).hexdigest()

        root = roots[r["root"]]
        try:
            return guard.made(r["_history"], "rows", digest, within=root.path)
        except (OSError, ValueError, Refused):
            return None

    timed = [r for r in runs if r["_rows"].timed]
    modal = {key(r["_rows"]): r for r in timed if r["source"] == "modal"}
    out = []
    for r in runs:
        local = r["source"] == "local" and r["_rows"].timed
        same = modal.get(key(r["_rows"])) if local else None
        if same is not None and (rows := every_row(same)) and rows == every_row(r):
            same["copies"].append(r["id"])
        else:
            out.append(r)
    return out, len(runs) - len(out)


def _link_parts(runs: list[dict]) -> None:
    """`resumes` and `chain` of every run continued from another (module docstring)."""
    by_id = {i: r for r in runs for i in (r["id"], *r["copies"])}
    modal = {(r["out_dir"], r["case"]): r for r in runs if r["source"] == "modal"}

    def before(r: dict) -> dict | None:
        source = r["resumed_from"]
        if source is None:
            return None
        if m := MODAL_CASE.search(source):
            return modal.get((m[1], m[2]))
        folder = source.rsplit("/", 1)[0] if source.endswith(".pt") else source.rstrip("/")
        at = folder.find("build/")
        return by_id.get(f"{r['root']}/{folder[at:]}/history.json") if at >= 0 else None

    for r in runs:
        r["resumes"] = r["chain"] = None
        if r["resumed_from"] is None:
            continue
        parts = [r]
        while (prev := before(parts[-1])) is not None and prev not in parts:
            parts.append(prev)
        if len(parts) > 1:
            r["resumes"] = parts[1]["id"]
        whole = parts[-1]["resumed_from"] is None  # else a part is not in the list
        secs = [p["seconds"] if p["seconds_from"] == "run" else None for p in parts]
        # a batch of several cases has one price, which is not this case's
        usd = [p["batch_usd"] if p["batch_cases"] in (None, 1) else None for p in parts]
        r["chain"] = {
            "parts": len(parts) if whole else None,
            "iterations": r["iterations"],
            "seconds": sum(secs) if whole and None not in secs else None,
            "usd": sum(usd) if whole and None not in usd else None,
            "usd_estimate": any(p["batch_usd_estimate"] for p in parts),
        }


_STATUS = {"ok": "ok", "completed": "ok", "done": "ok", "success": "ok", "failed": "failed",
           "error": "failed", "refused": "failed"}  # fmt: skip


def local_status(meta: dict) -> str:
    """A local run has no exit code. Its own `status` (top level or in `result`) decides when it
    has one; else a written `result` means the run finished ("ok"), unless it says "running";
    else "unknown". Never "failed" without a record saying so."""
    res = meta.get("result") if isinstance(meta.get("result"), dict) else {}
    if res.get("stopped_by") == "running":
        return "unknown"
    for v in (meta.get("status"), res.get("status")):
        if isinstance(v, str):
            return _STATUS.get(v.lower(), "unknown")
    return "ok" if res else "unknown"


def _local_runs(
    root: Root,
    guard: Guard,
    max_points: int,
    exclude_dirs: list[str],
    lines: Lines,
    warnings: list[str],
    lost: list[dict],
) -> list[dict]:
    """Rows for history.json files under build/ outside build/modal (local runs).

    The CLI's history ({"options", "result", "rows"}) names the example and grid; a bare list of
    rows names none of them, so those fields stay null. What the run's end left beside it
    (runtime.json, final.json, check.json, comparison.json) counts unless the run is still writing.
    A history that cannot be read keeps its row, which says so.
    """
    out = []
    keep, skip = "history.json".__eq__, ("modal", *SKIPPED)
    for f in find_files(root, keep, exclude_dirs, lines, skip):
        where = f"{root.id}/{f.rel}"
        if lines.misnamed(where):
            continue
        try:
            f.inside(root)  # a linked folder is never entered; the file itself may be a link
        except Refused as err:
            warnings.append(f"{where}: {err}; skipped")
            continue
        try:
            out.append(_local_row(f.path, f.rel, root, guard, max_points, lines))
        except Exception as err:  # as for a Modal case: one bad record, one error line
            lines.add(where, reason_of(err))
            lost.append({"file": where, "why": shown(reason_of(err)), "batch": None, "case": None})
    return out


def _local_row(
    path: Path, rel: str, root: Root, guard: Guard, max_points: int, lines: Lines
) -> dict:
    folder = path.parent.relative_to(root.path).as_posix()
    rec = run_records(path.parent, root, guard)
    for n, reason in {**rec.errors, **{n: not_numbers(b) for n, b in rec.bad.items()}}.items():
        lines.add(f"{root.id}/{folder}/{n}", reason)
    # a history reached through a link is another run's: nothing is read from it (no curve,
    # flags, convergence or steps), as on the Modal path
    doc, rows = _history(path, path.parent, rec, root.path, guard)
    meta = doc if isinstance(doc, dict) else {}
    res = meta.get("result") if isinstance(meta.get("result"), dict) else {}
    writing = res.get("stopped_by") == "running"  # the optimiser has not stopped
    going = rec.label[0] in ("running", "aborted")  # nor, perhaps, has the run: no final.json yet
    # until a run ends, the records beside its history are an earlier run's
    own = FolderRecords(label=rec.label) if going else rec
    runtime = own.get("runtime.json")
    options = _dicts(meta.get("options"), runtime.get("options"))
    machine = _dicts(runtime.get("runtime"), meta.get("runtime"))

    def first(docs: list[dict], key: str, kind):
        return next((v for d in docs if (v := kind(d.get(key))) is not None), None)

    times = [rec.mtimes[n] for n in ("history.json", "final.json", "runtime.json")
             if n in rec.mtimes]  # fmt: skip
    written = (datetime.fromtimestamp(max(times), UTC).isoformat() if times and _unlinked(
        path, root.path) else None)  # fmt: skip
    refused = _refusal(own)
    design = None if refused else _design_j(own)
    converged = res.get("converged") if isinstance(res.get("converged"), bool) else None
    row = {
        "id": f"{root.id}/{rel}",
        "source": "local",
        "root": root.id,
        "out_dir": folder,
        "case": None,
        "editor": is_editor_path(rel),
        "kind": "cli" if meta.get("command") else "unknown",
        "task": "optimisation" if meta.get("command") == "run" or rows.step else None,
        "example": first(options, "name", _text),
        "h_mm": first(options, "h_mm", finite),
        "device": first(machine, "device", _text) or first(options, "device", _text),
        "gpu": None,
        "threads": first(machine, "threads", _int) or first(options, "threads", _int),
        "iterations": _int(res.get("iterations", rows.n or None)),
        "stopped_by": None if writing else _text(res.get("stopped_by")),
        "converged": None if writing else converged,
        "converged_by": None if writing else _text(res.get("converged_by")),
        "solver_converged": None,
        "refused": refused,
        "sigmas": None,
        "refused_sigmas": None,
        "components": _int(own.get("check.json").get("components")),
        "returncode": None,
        "status": local_status(meta),
        **_seconds(_run_seconds(runtime), None),
        "error_tail": None,
        **_ratio(design, rows.step, finite(rows.last.get("J0")) if rows.last else None),
        "volume_fraction": _volume(own, meta),
        "history": rel,
        **viewer_files(path.parent, root, guard, rec),
        **_records_say(rec, not going),
        **provenance([meta], rel, [rows.last] if rows.last else None),
        "curve": thin(rows.points, max_points),
        "args": [],
        "resumed_from": first(options, "resumed_from", _text),
        "started_at": folder_stamp(folder),
        "ended_at": None if going or path.name in rec.errors else written,
        "written_at": written,
        "batch_cases": None,
        "batch_usd": None,
        "batch_usd_estimate": False,
        "batch_worst_case_usd": None,
        "_rows": rows,
        "_history": path,
    }
    return {**row, "gain": _gain(own, row)}
