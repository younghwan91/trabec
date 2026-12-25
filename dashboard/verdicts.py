"""Q1-Q4 verdicts from the judgement files the CLI writes (`q4.json` today; `q1.json`-`q3.json`
when those commands exist), found anywhere under a root's `build/`.

A question with no file is "none" (아직 없음); it is never inferred from other outputs. A file that
is there and cannot be read counts in the question's `unreadable` (and is an `errors` line); without
any other record the question is then "unknown", never "none". A file
counts only if it says so itself: `q<N>_pass` true/false. A file with `complete` other than true
is "running" while its run goes on and "aborted" once that is over (`ended.py`); it still shows its
numbers. A Q4 file in which every sigma was refused measured nothing: "refused", never "fail"; one
without any sigma's numbers is "unknown".

A question may be judged on several examples. `examples` holds the answer of each: that of its
newest record that finished, measured something and is not supplementary (`record`, null when there
is none), at whatever h. No rule that joins the examples is registered, so none is made up here:
the question has a status of its own only when all examples have the same one, else it is "mixed".

Newest is by the stamp of the record's folder (`...-20261220T163519Z`), then by a time in the
record; only where neither exists by the file's time, and `at_from: "file"` says so. A copied or
touched file therefore never turns an answer round.

A file is supplementary (`is_supplementary`, also used for runs) when it says
`supplementary: true` or names a 0/1 cut other than the plain one (`options.cut`, a top-level
`cut` name or record, e.g. "connect" or the earlier "connected", which wrote no label, or
`--cut` in its `args`; at the top level or in a nested `result` / `options`): its
designs were repaired by `connect_cut`, so it is never the optimiser's result. Such a file keeps
its numbers, carries `supplementary: true` and the badge text `SUPPLEMENTARY`, and never answers
for its example.

Editor runs (a path segment starting `editor-`, `walk.is_editor_path`) are never read: a run
someone started from the problem editor is not evidence for a research question.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import PurePath

from .config import DEFAULT_EXCLUDE_DIRS, DEFAULT_VERDICT_FILES
from .ended import case_closed, silent
from .files import Guard, Refused, Root
from .records import Lines, fit, not_numbers, number, reason_of
from .state import mtime_iso
from .walk import EDITOR_DIR, STAMP, find_files, is_editor_path

QUESTIONS = ("Q1", "Q2", "Q3", "Q4")
NAME = re.compile(r"^q([1-4])\.json$")
SIGMA_KEYS = ("iou", "gain", "scatter", "pass", "invalid")
SIGMA_NUMBERS = SIGMA_KEYS[:3]
ANSWERS = ("pass", "fail")
TIME_KEYS = ("finished_at", "written_at", "started_at")
SUPPLEMENTARY = "보조 결과(연결 보정)"  # the badge text, as the CLI's status line says it


def _cut_name(value) -> str | None:
    if isinstance(value, dict):
        value = value.get("cut")
    return value if isinstance(value, str) else None


def cut_arg(args) -> str | None:
    """The value of `--cut` in a command line (`--cut x` or `--cut=x`), or None."""
    if not isinstance(args, list):
        return None
    args = [str(a) for a in args]
    for i, a in enumerate(args):
        if a == "--cut" and i + 1 < len(args):
            return args[i + 1]
        if a.startswith("--cut="):
            return a.split("=", 1)[1]
    return None


def _says_supplementary(d: dict) -> bool:
    if d.get("supplementary") is True:
        return True
    opts = d.get("options") if isinstance(d.get("options"), dict) else {}
    names = (_cut_name(opts.get("cut")), _cut_name(d.get("cut")), cut_arg(d.get("args")))
    return any(n is not None and n != "plain" for n in names)


def is_supplementary(doc) -> bool:
    """Whether a result record comes from a repaired 0/1 cut: `supplementary: true`, or a cut
    other than "plain" in `options.cut`, the top-level `cut` (a name or a cut record) or `--cut`
    in the record's `args` (a command line). The record is checked at its top level and in its
    nested `result` and `options` dicts. A record naming no cut predates the option and used the
    plain cut. The one rule for verdicts, the run list, the 3D viewer and the media gallery."""
    if not isinstance(doc, dict):
        return False
    parts = [doc] + [doc[k] for k in ("result", "options") if isinstance(doc.get(k), dict)]
    return any(_says_supplementary(d) for d in parts)


def record_time(doc: dict, rel: str) -> tuple[str, str] | None:
    """(ISO time in UTC, "stamp" | "record") of a record: the stamp of the nearest folder that has
    one, else a time with a zone in the record; None when neither says when it was."""
    for part in reversed(PurePath(rel).parts[:-1]):
        if m := STAMP.search(part):
            try:
                t = datetime.strptime(m[1], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
            except ValueError:
                continue
            return t.isoformat(), "stamp"
    for key in TIME_KEYS:
        try:
            t = datetime.fromisoformat(doc[key]) if isinstance(doc.get(key), str) else None
        except ValueError:
            continue
        if t is not None and t.tzinfo is not None:
            return t.astimezone(UTC).isoformat(), "record"
    return None


def _measured(sigma) -> bool:
    return (
        isinstance(sigma, dict)
        and not sigma.get("invalid")
        and any(isinstance(sigma.get(k), int | float) for k in ("iou", "gain"))
    )


def verdict_from(doc: dict, q: str) -> dict:
    """Status and evidence numbers of one judgement file."""
    flag = doc.get(f"{q.lower()}_pass")
    said = doc.get("sigmas") if isinstance(doc.get("sigmas"), dict) else {}
    empty = q == "Q4" and not any(_measured(v) for v in said.values())
    if not isinstance(flag, bool):
        status = "unknown"
    elif doc.get("complete") is not True and "complete" in doc:
        status = "incomplete"  # collect_verdicts looks whether its run still goes
    elif empty:
        refused = any(isinstance(v, dict) and v.get("invalid") for v in said.values())
        status = "refused" if refused else "unknown"
    else:
        status = "pass" if flag else "fail"
    opts = doc.get("options") if isinstance(doc.get("options"), dict) else {}
    supplementary, label = is_supplementary(doc), doc.get("status")
    return {
        "status": status,
        "pass": flag if isinstance(flag, bool) else None,
        "supplementary": supplementary,
        "badge": SUPPLEMENTARY if supplementary else None,
        "repaired_designs": doc.get("repaired_designs"),
        "label": label if supplementary and isinstance(label, str) else None,
        "complete": doc.get("complete"),
        "example": opts.get("name") if isinstance(opts.get("name"), str) else None,
        "h_mm": number(opts.get("h_mm")),
        "rule": doc.get("rule"),
        "sigmas": {
            s: {k: number(v[k]) if k in SIGMA_NUMBERS else v[k] for k in SIGMA_KEYS if k in v}
            for s, v in said.items()
            if isinstance(v, dict)
        },
        "passed_sigmas": doc.get("passed_sigmas"),
        "invalid_sigmas": doc.get("invalid_sigmas"),
        "error": doc.get("error"),
    }


def example_answers(results: list[dict]) -> list[dict]:
    """The answer of each example in `results` (newest first), by name (module docstring).
    `records` are the indices of all its records but the supplementary ones."""
    of: dict[str | None, list[int]] = {}
    for i, r in enumerate(results):
        if not r["supplementary"]:
            of.setdefault(r["example"], []).append(i)
    out = []
    for name in sorted(of, key=lambda n: (n is None, n or "")):
        states = [results[i]["status"] for i in of[name]]
        record = next((i for i in of[name] if results[i]["status"] in ANSWERS), None)
        if record is not None:
            status = results[record]["status"]
        else:  # what goes on, then what was found out, then the newest
            status = next((s for s in ("running", "refused") if s in states), states[0])
        out.append({"example": name, "status": status, "record": record, "records": of[name]})
    return out


def joined_status(examples: list[dict]) -> str:
    """The word all examples share, "mixed" when they differ, "none" without any."""
    states = {e["status"] for e in examples}
    return "none" if not states else states.pop() if len(states) == 1 else "mixed"


def collect_verdicts(
    roots: list[Root],
    guard: Guard,
    files: list[str] | None = None,
    exclude_dirs: list[str] | None = None,
) -> dict:
    names = set(files or DEFAULT_VERDICT_FILES)
    exclude_dirs = DEFAULT_EXCLUDE_DIRS if exclude_dirs is None else exclude_dirs
    with guard.kept.scan("verdicts"):
        return _collect(roots, guard, names, exclude_dirs)


def _collect(roots: list[Root], guard: Guard, names: set[str], exclude_dirs: list[str]) -> dict:
    found: dict[str, list[dict]] = {q: [] for q in QUESTIONS}
    lines = Lines()
    unread = dict.fromkeys(QUESTIONS, 0)
    for root in roots:
        for f in find_files(root, names.__contains__, exclude_dirs, lines, (EDITOR_DIR,)):
            m, rel = NAME.match(f.path.name), f.rel
            if not m or is_editor_path(rel):  # editor runs are not research evidence
                continue
            q, where = f"Q{m.group(1)}", f"{root.id}/{rel}"
            if lines.misnamed(where):
                unread[q] += 1
                continue
            try:  # a link out of the root is no record of this question
                real = f.inside(root)
            except Refused as err:
                lines.add(where, str(err))
                continue
            try:
                record = guard.record(real)
                doc = record.doc
                if not isinstance(doc, dict):
                    raise ValueError("not an object")
                row = verdict_from(doc, q)
                if row["status"] == "incomplete":
                    over = case_closed(f.path.parent, root, guard) or silent(f.path.parent)
                    row["status"] = "aborted" if over else "running"
                written = mtime_iso(real)
                at, at_from = record_time(doc, rel) or (written, "file")
            except FileNotFoundError:  # gone since the folder was read
                continue
            except (OSError, ValueError, Refused) as err:
                lines.add(where, str(err))
                unread[q] += 1
                continue
            except Exception as err:  # one bad record is one line
                lines.add(where, reason_of(err))
                unread[q] += 1
                continue
            if record.bad:
                lines.add(where, not_numbers(record.bad))
            row.update(root=root.id, path=rel, at=at, at_from=at_from, file_mtime=written)
            found[q].append(row)
    out = []
    for q in QUESTIONS:
        # never by the file's time: records of one moment stand by their place
        results = sorted(found[q], key=lambda r: (r["root"], r["path"]))
        results.sort(key=lambda r: datetime.fromisoformat(r["at"]), reverse=True)
        examples = example_answers(results)
        status = joined_status(examples)
        out.append(
            {
                "question": q,
                "status": "unknown" if status == "none" and unread[q] else status,
                "unreadable": unread[q],
                "examples": examples,
                "supplementary_results": sum(r["supplementary"] for r in results),
                "results": results,
            }
        )
    return fit({"verdicts": out, "errors": lines.out}, {"verdicts": lambda v: v["question"]})
