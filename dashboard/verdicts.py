"""Q1-Q4 verdicts from the judgement files the CLI writes (`q4.json` today; `q1.json`-`q3.json`
when those commands exist), found anywhere under a root's `build/`.

A question with no file is "none" (아직 없음); it is never inferred from other outputs. A file
counts only if it says so itself: `q<N>_pass` true/false. A file without `complete: true` is
"incomplete" (the run stopped or its controls are still running) and still shows its numbers.
Each question lists every file found, newest first; its status is the newest file's that is not
supplementary (none if every file is).

A file is supplementary (`is_supplementary`, also used for runs) when it says
`supplementary: true` or names a 0/1 cut other than the plain one (`options.cut`, a top-level
`cut` name or record, e.g. "connect" or the earlier "connected", which wrote no label, or
`--cut` in its `args`; at the top level or in a nested `result` / `options`): its
designs were repaired by `connect_cut`, so it is never the optimiser's result. Such a file keeps
its numbers, carries `supplementary: true` and the badge text `SUPPLEMENTARY`, and never sets a
question's headline `status`.

Editor runs (a path segment starting `editor-`, `walk.is_editor_path`) are never read: a run
someone started from the problem editor is not evidence for a research question.
"""

from __future__ import annotations

import re

from .config import DEFAULT_EXCLUDE_DIRS, DEFAULT_VERDICT_FILES
from .files import Guard, Refused, Root
from .state import mtime_iso
from .walk import EDITOR_DIR, build_files, is_editor_path

QUESTIONS = ("Q1", "Q2", "Q3", "Q4")
NAME = re.compile(r"^q([1-4])\.json$")
SIGMA_KEYS = ("iou", "gain", "scatter", "pass", "invalid")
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


def verdict_from(doc: dict, q: str) -> dict:
    """Status and evidence numbers of one judgement file."""
    flag = doc.get(f"{q.lower()}_pass")
    if not isinstance(flag, bool):
        status = "unknown"
    elif doc.get("complete") is not True and "complete" in doc:
        status = "incomplete"
    else:
        status = "pass" if flag else "fail"
    opts = doc.get("options") if isinstance(doc.get("options"), dict) else {}
    sigmas = doc.get("sigmas") if isinstance(doc.get("sigmas"), dict) else {}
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
        "h_mm": opts.get("h_mm"),
        "rule": doc.get("rule"),
        "sigmas": {
            s: {k: v[k] for k in SIGMA_KEYS if k in v}
            for s, v in sigmas.items()
            if isinstance(v, dict)
        },
        "passed_sigmas": doc.get("passed_sigmas"),
        "invalid_sigmas": doc.get("invalid_sigmas"),
        "error": doc.get("error"),
    }


def collect_verdicts(
    roots: list[Root],
    guard: Guard,
    files: list[str] | None = None,
    exclude_dirs: list[str] | None = None,
) -> dict:
    names = set(files or DEFAULT_VERDICT_FILES)
    exclude_dirs = DEFAULT_EXCLUDE_DIRS if exclude_dirs is None else exclude_dirs
    found: dict[str, list[dict]] = {q: [] for q in QUESTIONS}
    errors: list[str] = []
    for root in roots:
        for path in build_files(root.path, lambda n: n in names, exclude_dirs, (EDITOR_DIR,)):
            m = NAME.match(path.name)
            rel = str(path.relative_to(root.path))
            if not m or is_editor_path(rel):  # editor runs are not research evidence
                continue
            q = f"Q{m.group(1)}"
            try:
                doc = guard.read_json(path, within=root.path)
            except (OSError, ValueError, Refused) as err:
                errors.append(f"{root.id}/{rel}: {err}")
                continue
            if not isinstance(doc, dict):
                errors.append(f"{root.id}/{rel}: not an object")
                continue
            found[q].append(
                {
                    **verdict_from(doc, q),
                    "root": root.id,
                    "path": rel,
                    "file_mtime": mtime_iso(path),
                }
            )
    out = []
    for q in QUESTIONS:
        results = sorted(found[q], key=lambda r: r["file_mtime"], reverse=True)
        main = [r for r in results if not r["supplementary"]]
        out.append(
            {
                "question": q,
                "status": main[0]["status"] if main else "none",
                "headline": results.index(main[0]) if main else None,
                "supplementary_results": len(results) - len(main),
                "results": results,
            }
        )
    return {"verdicts": out, "errors": errors}
