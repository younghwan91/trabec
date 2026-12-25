"""The media library: figures and videos (png, webm, mp4) under every root's `build/`, sorted by
project and run, deduplicated by content. Read-only: nothing on disk is moved, renamed or deleted.

- **Project** = the problem/example a file belongs to. The known examples are the
  `problems/*.yaml` names under the roots (never a hard-coded list), plus the `problem:` names
  that problem yamls in the scanned run folders declare. Each file is attributed, in this order,
  by (1) a run record next to it (final.json, check.json, q4.json, profile.json, runtime.json,
  result.json, run.json, case-*.json), (1b) for a video, the `problem` of its provenance file
  (below), else the records of the run that file links, (2) a scene.json or problem yaml in its
  run folder, (3) a `problems/*.yaml` example name in its file or folder names, else (4) "other".
- **Editor runs** (a path segment starting `editor-`, `walk.is_editor_path`: the runs the
  problem editor starts) form their own group "editor" (편집기) whatever their records name, and
  every item and run card says `editor: true`; their verification is `run_label`'s like any other.
- **Run** = one run folder (the file's folder; `stills/` and `frames/` count as their parent) in
  one worktree, newest first.
- **Dedupe**: files with the same bytes (blake2b) appear once, at their oldest copy, with the
  other places listed. Hashes are cached by (path, size, mtime) in a `HashCache`, so a rescan
  only hashes new or changed files.
- **Versions**: in one run folder, `design_v2.png`, `design (1).png`, `design-20261220T1500.png`
  and `design.png` are versions of one figure; the newest is shown, the rest are `older`.
- **Verification** of a file is one of `RANK`: "fem", "fem_final", "synthetic", a state of
  `NOT_A_RESULT` (aborted, running, refused, unconverged, check_failed, reference_refused,
  mass_refused, not_a_result), "supplementary" (a repaired 0/1 cut, `verdicts.is_supplementary`),
  "unverified" or "unknown". One function, `run_label`, reads a run folder's records and says
  which, for every producer; "fem" (FEM 확인) needs a positive record that the run converged, that
  its 0/1 design was FEM evaluated, connected and passed its check and, from a reference, that it
  kept equal mass with a reference that was not refused. A missing or unreadable record fails
  closed. "fem" also needs evidence about that very file: the final design picture
  (`_is_evaluated`: a design figure a FEM record names, or one named exactly as in
  `DESIGN_NAMES`). "fem_final" (최종 FEM 확인) is a video whose own recording (`.npz` sidecar)
  has a "verified" event with FEM numbers, in a run `run_label` says is a result: only its final
  step was checked, not the history it shows. A video without its own recording may have a
  provenance file (`<stem>.provenance.json`, `RUN_VIDEO_SCHEMA`, tools/run_video.py): it links the
  video to the run folder it names only when that folder holds the recording with the sha256 the
  file records (and, when it records `video.sha256`, the video has those bytes); the video is then
  labelled from that run and recording as if they lay beside it, and "fem_final" needs that run's
  own records to say it is a result. An unlinked one (folder gone, recording or video changed) is
  미상. For any video, sidecar recording or not, a claim of the file that lowers the label
  (synthetic, not converged, not a result, not verified) is taken as it is; nothing in it raises
  one. A recording alone never verifies anything. Every
  other picture of the run (frames, inputs, references, comparisons, graphs) inherits only the
  less verified states, else it is "unknown" (미상); so a reference.png of a run whose reference
  was refused reads 참조 거부. A path or recording that says synthetic wins over everything. A run
  card shows the least verified of its files.
- **Hidden** files are counted by reason, never dropped silently: pytest temp dirs, partial
  encodes, zero-byte files, thumbnail caches, symlinks that lead outside the root, secrets and
  unreadable files. Directories matched by `exclude_dirs` (virtualenvs, scratch) are not entered;
  their number is reported as `excluded_dirs`. Two reasons count roots, not files: a `build/`
  that links outside its root (`outside_root`, not walked) and `truncated` (visit cap hit). Dir
  links inside pytest temp dirs (pytest's `<name>current`) are not counted: nothing there is shown.
"""

from __future__ import annotations

import ast
import hashlib
import math
import os
import re
import stat
import threading
import time
import zipfile
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from fnmatch import fnmatch, translate
from functools import lru_cache
from pathlib import Path, PurePosixPath

from .config import DEFAULT_EXCLUDE_DIRS
from .files import (
    MAX_READ_BYTES,
    MAX_SCENE_BYTES,
    MAX_YAML_BYTES,
    Guard,
    Refused,
    Root,
    file_url,
    version,
)  # noqa: E501
from .records import (
    HISTORIES,
    Lines,
    Rows,
    fit,
    format_name,
    load_json,
    misnamed,
    reason_of,
    settled,
    shown,
)
from .verdicts import is_supplementary
from .walk import EDITOR_DIR, MAX_FILES_VISITED, excluded, is_editor_path, list_folder, tree

# The library's own media types, not files.SERVED_SUFFIXES: /files may serve more than media
# (the 3D viewer adds .stl), and those must not show up as pictures or videos here.
MEDIA_SUFFIXES = {".png": "image/png", ".webm": "video/webm", ".mp4": "video/mp4"}
SHAPE = 2  # bumped with dashboard/web/api-shape.md when the body changes
OTHER = "other"
OTHER_NAME = "기타"
EDITOR = "editor"  # the problem editor's runs, apart from the research projects
EDITOR_NAME = "편집기"

PYTEST_DIRS = ("pt", "pt-*", "pytest*", "test_*", "basetemp*")
THUMB_DIRS = (".thumbnails", "thumbnails", ".thumbs", "thumbs", "__thumbs__", ".cache")
THUMB_FILES = ("._*", "*.thumb.*", "*_thumb.*", "*-thumb.*", "thumb_*", "thumbnail_*")
_THUMB_FILE = re.compile("|".join(translate(p) for p in THUMB_FILES))
RUN_SUBDIRS = ("stills", "still", "frames", "frame")  # a file here belongs to the parent run
RECORDS = ("final.json", "check.json", "q4.json", "profile.json", "runtime.json", "result.json",
           "run.json", "history.json", "history_slim.json", "reference.json",
           "comparison.json")  # fmt: skip
RUN_OPTIONS = (*HISTORIES, "runtime.json")  # the CLI records that carry the run's `options`
RECORD_MAX_BYTES = MAX_READ_BYTES  # one cap for a record, whoever reads it
NPZ_META_MAX_BYTES = 32 * 1024 * 1024
NPZ_HEADER_MAX_BYTES = 10_000  # of its .npy header, a Python literal: numpy's own limit
MEMO = 16_384  # paths whose parts are remembered, more than the pictures of ten labs
REASONS = ("pytest_temp", "partial", "empty", "thumbnail_cache", "outside_root", "link_in_root",
           "secret", "unreadable", "truncated")  # fmt: skip
# The states of a run whose design is not a result (`run_label`), in the order the rule checks them.
NOT_A_RESULT = ("aborted", "running", "refused", "unconverged", "check_failed",
                "reference_refused", "mass_refused", "not_a_result")  # fmt: skip
# least verified first; "fem_final" = a video whose own recording verified only its final step
# "supplementary" = a repaired-cut output (보조 결과): FEM numbers, but not the optimiser's design
RANK = {"synthetic": 0, "aborted": 1, "running": 2, "refused": 3, "unconverged": 4,
        "check_failed": 5, "reference_refused": 6, "mass_refused": 7, "not_a_result": 8,
        "supplementary": 9, "unverified": 10, "unknown": 11, "fem_final": 12,
        "fem": 13}  # fmt: skip

_STILL = re.compile(r"(^|[_\-.])(still|frame)s?([_\-.]|\d|$)|^f\d+$")
_GRAPH = {"curve", "curves", "plot", "graph", "chart", "history", "convergence", "loss", "hist",
          "pareto", "sweep", "timing", "profile", "speed"}  # fmt: skip
_VERSION = re.compile(
    r"([_\-. ](v|rev|r)\d+|\s*\(\d+\)|[_\-.]\d{8}(t\d{4,6}z?)?|[_\-.](old|copy|prev))$"
)
# Only the `problem:` key of a problem spec names a project (not `name:` or other keys).
_YAML_PROBLEM = re.compile(r"^problem\s*:\s*['\"]?([A-Za-z0-9_\-]+)", re.MULTILINE)
# The file a run record's FEM numbers are about: the final design picture. Any other picture in
# the run (frames, inputs, references, comparisons, graphs) never inherits "fem" from the record.
# The only names a run record's FEM evidence applies to without the record naming the file: an
# allow-list, so an unforeseen name (references_final, target_final, x_final) stays 미상.
# Pictures only: the library lists png/webm/mp4, so an STL (the 3D viewer's) never reaches here.
DESIGN_NAMES = frozenset({"design.png", "design_final.png", "final.png", "final_design.png"})
# tools/run_video.py's `SCHEMA`, repeated here because the dashboard never imports trabec;
# tests/test_run_video.py pins the two equal and reads a file that tool wrote.
RUN_VIDEO_SCHEMA = "trabec.run-video/1"
PROVENANCE_SUFFIX = ".provenance.json"  # `<video stem>.provenance.json` beside the video


class HashCache:
    """Content hashes keyed by (path, `files.version`); entries not seen in a scan are dropped.
    ctime cannot be set from userland, so a rewrite with a restored mtime is caught. Two scans at
    the same time each keep what they saw; the last to end decides what stays."""

    def __init__(self):
        self._known: dict[tuple, str] = {}
        self._scan = threading.local()
        self.hits = 0
        self.misses = 0

    def begin(self) -> None:
        self._scan.seen = {}

    def end(self) -> None:
        self._known = self._scan.seen

    def digest(self, path: Path | str, st: os.stat_result, algo: str = "blake2b") -> str:
        """The file's blake2b (the dedupe key) or, with `algo="sha256"`, its sha256 (what a run
        video's provenance file records of its recording)."""
        if not hasattr(self._scan, "seen"):
            self.begin()
        key, seen = (algo, str(path), version(st)), self._scan.seen
        h = self._known.get(key) or seen.get(key)
        if h is None:
            self.misses += 1
            h = _hash_file(path, algo)
        else:
            self.hits += 1
        if settled(st):
            seen[key] = h
        return h


def _hash_file(path: Path | str, algo: str = "blake2b") -> str:
    h = hashlib.sha256() if algo == "sha256" else hashlib.blake2b(digest_size=16)
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass
class _File:
    root: Root
    rel: str  # relative to the root, posix
    real: str
    size: int
    mtime: float
    stat: os.stat_result
    digest: str = ""
    copies: list[_File] = field(default_factory=list)


def _any(name: str, patterns) -> bool:
    return any(fnmatch(name, p) for p in patterns)


def _hidden_folder(parts: tuple[str, ...]) -> str | None:
    if any(_any(p, PYTEST_DIRS) for p in parts):
        return "pytest_temp"
    return "thumbnail_cache" if any(p.lower() in THUMB_DIRS for p in parts) else None


def _hidden_name(low: str) -> str | None:
    if _THUMB_FILE.match(low):
        return "thumbnail_cache"
    return "partial" if ".partial." in low else None


def _scan_root(root: Root, guard: Guard, exclude_dirs: list[str], hidden: dict, left: dict,
               lines: Lines) -> list[_File]:  # fmt: skip
    """The media files of one root to show; hidden ones are counted in `hidden` by reason, the
    folders not entered in `left` by name."""
    base = root.path / "build"
    real_base = Path(os.path.realpath(base))
    if not real_base.is_relative_to(root.path):  # build/ itself links outside: not walked
        hidden["outside_root"] += 1
        return []
    out: list[_File] = []
    visited = 0
    pytest_dir, not_entered = excluded(PYTEST_DIRS), excluded(exclude_dirs)

    def closed(rel: str, err: OSError) -> None:
        lines.closed(f"{root.id}/build/{rel}".rstrip("/"), err)

    for path, rel, dirs, entries in tree(base, closed):
        parts = rel.split("/") if rel else []
        in_pytest = any(pytest_dir(p) for p in parts)
        keep = []
        for d in dirs:
            name = d.name
            if not parts and name == EDITOR_DIR:  # build/editor: drafts and previews, not media
                continue
            if d.is_symlink():  # never followed, always counted (one dir = one entry)
                try:
                    target = Path(d.path).resolve(strict=True)
                except (OSError, RuntimeError):
                    hidden["unreadable"] += 1
                    continue
                # pytest's `<name>current` links to a sibling test dir are noise, wherever the
                # basetemp sits (e.g. build/bt-r6); so is anything inside a pytest temp dir
                pytest_link = (
                    name.endswith("current")
                    and target.parent == Path(path)
                    and re.fullmatch(re.escape(name[: -len("current")]) + r"\d+", target.name)
                    is not None
                )
                if not (in_pytest or pytest_link):
                    inside = target.is_relative_to(root.path)
                    hidden["link_in_root" if inside else "outside_root"] += 1
                continue
            if pytest_dir(name):
                keep.append(d)  # entered, so its files are counted as pytest temp
            elif not_entered(name):
                if not in_pytest:  # inside a pytest temp dir the pytest dir is the reason
                    left[shown(name)] = left.get(shown(name), 0) + 1
            else:
                keep.append(d)
        dirs[:] = keep
        real_dir = f"{real_base}/{rel}" if rel else str(real_base)  # no folder on the way is a link
        temp = _hidden_folder(tuple(parts))
        for e in entries:
            visited += 1
            if visited > MAX_FILES_VISITED:  # the rest of this root is not scanned; say so
                hidden["truncated"] += 1
                return out
            if os.path.splitext(e.name.lower())[1] not in MEDIA_SUFFIXES:
                continue
            reason = temp or _hidden_name(e.name.lower())
            if reason:
                hidden[reason] += 1
                continue
            try:
                real = f"{real_dir}/{e.name}"
                if e.is_symlink():
                    real = os.path.realpath(e.path, strict=True)
                st = os.stat(real)
            except FileNotFoundError:
                if e.is_symlink():  # a link to nothing; else gone since the folder was read
                    hidden["unreadable"] += 1
                continue
            except (OSError, RuntimeError):
                hidden["unreadable"] += 1
                continue
            if not real.startswith(f"{root.path}/"):
                hidden["outside_root"] += 1
                continue
            if guard.names_secret(real):
                hidden["secret"] += 1
                continue
            if st.st_size == 0:
                hidden["empty"] += 1
                continue
            where = f"build/{rel}/{e.name}" if rel else f"build/{e.name}"
            if lines.misnamed(f"{root.id}/{where}"):
                continue
            out.append(_File(root, where, real, st.st_size, st.st_mtime, st))
    return out


def known_examples(roots: list[Root], lines: Lines | None = None) -> list[str]:
    """Example names: the `problems/*.yaml` stems under the roots."""
    names, lines = set(), lines or Lines()
    for root in roots:
        d = root.path / "problems"
        if not Path(os.path.realpath(d)).is_relative_to(root.path):  # a linked problems/
            continue
        for e in list_folder(d, lambda err, r=root: lines.closed(f"{r.id}/problems", err)):
            stem, ext = os.path.splitext(e.name)
            if ext not in (".yaml", ".yml") or misnamed(e.name):
                continue
            try:
                real = Path(e.path).resolve(strict=True) if e.is_symlink() else Path(e.path)
                if real.is_file() and (real.is_relative_to(root.path) or not e.is_symlink()):
                    names.add(stem)
            except (OSError, RuntimeError):
                continue
    return sorted(names)


# ---- attribution and verification --------------------------------------------------------------
@lru_cache(maxsize=MEMO)
def _run_dir(rel: str) -> str:
    """The run folder of a file (relative to the root): its folder, or the parent of stills/."""
    folder = _folder(rel)
    head, _, last = folder.rpartition("/")
    return (head or ".") if last.lower() in RUN_SUBDIRS else folder


def _folder(rel: str) -> str:
    """The folder of a relative path, "." for one at the top."""
    return rel.rpartition("/")[0] or "."


def _as_example(value, known: set[str]) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    stem = PurePosixPath(value.replace("\\", "/")).name
    for ext in (".yaml", ".yml"):
        if stem.endswith(ext):
            stem = stem[: -len(ext)]
    return stem if stem in known else None


def _names_in(doc) -> list:
    """Candidate problem names in a run record, most specific first."""
    if not isinstance(doc, dict):
        return []
    out = [doc.get(k) for k in ("example", "problem", "name")]
    for sub in ("options", "meta", "problem"):
        s = doc.get(sub)
        if isinstance(s, dict):
            out += [s.get(k) for k in ("example", "problem", "name")]
    args = doc.get("args")
    if isinstance(args, list):
        out += [a for a in args if isinstance(a, str) and a.endswith((".yaml", ".yml"))]
    return out


def _num(v) -> bool:
    return isinstance(v, int | float) and not isinstance(v, bool) and math.isfinite(v)


def _fem_numbers(d) -> bool:
    """True when `d` is FEM evidence: evaluate_binary's {"overall": {mean, std}} or
    {"J", "std", "evaluator": "fem"}, finite, std >= 0, and not a disconnected design."""
    if not isinstance(d, dict):
        return False
    conn = d.get("connectivity") if isinstance(d.get("connectivity"), dict) else {}
    if d.get("connected") is False or conn.get("connected") is False:
        return False
    if isinstance(d.get("overall"), dict):
        j, s = d["overall"].get("mean"), d["overall"].get("std")
    elif d.get("evaluator") == "fem":
        j, s = d.get("J"), d.get("std")
    else:
        return False
    return _num(j) and _num(s) and s >= 0


def _dict(v) -> dict:
    return v if isinstance(v, dict) else {}


_NOT_CONVERGED = re.compile(r"\bnot converged\b")
_CONVERGED = re.compile(r"(?<!not )\bconverged\b")
_NOT_A_RESULT = re.compile(r"\bnot a result\b")
CUT_REFUSED = re.compile(r"\b0/1 cut refused(?: \((.*?)\)(?=;| - |$))?")  # cli.py `_run_status`
_CASE_DIR = re.compile(r"(build/modal/[^/]+/case-\d+)(?:/|$)")
UNREADABLE = "_unreadable"  # `docs` value key of a record that exists but could not be read
# An unfinished run that has written nothing for this long has stopped (중단됨: crashed, killed or
# timed out): the CLI rewrites history.json every --checkpoint-every steps and writes final.json
# minutes after its last history.json.
ABORTED_AFTER_S = 3600.0


def _converged_record(d: dict) -> bool:
    """Whether one record of another producer positively says its run converged: `converged`,
    `result.converged` or the last history row's `converged` is true."""
    rows = d.get("history")
    last = rows[-1] if isinstance(rows, list) and rows else None
    return (
        d.get("converged") is True
        or _dict(d.get("result")).get("converged") is True
        or _dict(last).get("converged") is True
    )


def _connected(d: dict) -> bool | None:
    conn = _dict(d.get("connectivity"))
    for v in (conn.get("connected"), conn.get("loads_and_supports_connected"), d.get("connected")):
        if isinstance(v, bool):
            return v
    return None


def silent(seconds: float) -> bool:
    """Whether an unfinished run whose newest record is this old has stopped (`ABORTED_AFTER_S`)."""
    return seconds > ABORTED_AFTER_S


def ended_by(returncode) -> str:
    """How the process of a Modal case on record ended: "ok" (exit 0, or 3, the CLI's word for a
    refusal: it ran to its end) or "broke" (any other code, or none: killed)."""
    return "ok" if returncode in (0, 3) and not isinstance(returncode, bool) else "broke"


def run_label(
    docs: dict, ages: dict | None = None, ended: str | None = None
) -> tuple[str, str] | None:
    """The one labelling rule: (verification, the record that decides it) of a run folder's
    design, from its records (`docs`: file name -> parsed JSON, or {UNREADABLE: True} for one that
    exists but could not be read; `ages`: file name -> seconds since it was written; `ended`:
    `ended_by` of the process when a record outside the folder says that it is over), or None
    when they say nothing (미상). Every producer and every recording goes through it: a
    recording's verified event is shown as "fem_final" only where this says "fem".

    The CLI's `trabec p0 run` (src/trabec/cli.py, `cmd_run`) writes history.json (`result`:
    `converged`, `stopped_by` "rule" | "max_iter" | "max_seconds", "running" while it
    checkpoints), final.json (`evaluate_binary` of the 0/1 design, or a refusal), check.json
    (`ok`, `connectivity`, `refused`), runtime.json (`status`, with "not a result" for a design
    that is not one) and, from a reference (`options.init: "reference"`), reference.json (its
    evaluation or a refusal) and comparison.json (`equal_mass`, or an equal-mass refusal).
    docs/results keeps history_slim.json in place of history.json. A `--cut connect` run marks
    its outputs supplementary (`is_supplementary`). The first state that applies wins:

    synthetic (a record says so) > aborted (중단됨: unfinished, and its process broke or wrote
    nothing for `ABORTED_AFTER_S`) > running (진행 중: checkpointing, or optimised but not yet
    evaluated) > refused (the 0/1 cut) > unconverged (미수렴) > check_failed (check not ok, or not
    connected) > reference_refused > mass_refused (no equal mass) > not_a_result (the run's
    status says so for a reason not listed here) > supplementary (보조 결과(연결 보정): a repaired
    cut, never the optimiser's result) > unverified (another record refuses, fails or says
    surrogate-only or `verified: false`) > fem.

    A run whose process ended by itself (`ended` "ok", or a runtime.json, its last record, as new as
    its history) is neither running nor aborted: without a final.json the confirmation is missing,
    and the other records decide.

    "fem" (FEM 확인) needs a positive record of each condition; a missing or unreadable record
    fails closed (None). From the CLI's records: final.json with FEM numbers and its own
    connectivity connected, a record that the run converged (history `converged: true`, or a
    status that says converged), check.json ok, and, from a reference, reference.json not refused
    and comparison.json at equal mass. A record of another producer (result.json, run.json) needs
    `verified: true` with FEM evidence and a record that its run converged (`_converged_record`),
    and is not disconnected. A FEM number alone never makes a design verified."""
    unreadable = {n for n, d in docs.items() if isinstance(d, dict) and d.get(UNREADABLE)}
    docs = {n: d for n, d in docs.items() if isinstance(d, dict) and n not in unreadable}
    ages = ages or {}
    for n, d in docs.items():
        if d.get("synthetic") is True:
            return "synthetic", n
    hists = [n for n in HISTORIES if isinstance(_dict(docs.get(n)).get("result"), dict)]
    hist_name = hists[0] if hists else None
    result = docs[hist_name]["result"] if hist_name else {}
    status = _dict(docs.get("runtime.json")).get("status")
    status = status if isinstance(status, str) else ""
    final, check = _dict(docs.get("final.json")), _dict(docs.get("check.json"))
    reference, comparison = docs.get("reference.json"), docs.get("comparison.json")
    inits = [_dict(_dict(docs.get(n)).get("options")).get("init") for n in RUN_OPTIONS]
    from_reference = reference is not None or comparison is not None or "reference" in inits
    finished = "final.json" in docs or "final.json" in unreadable

    writing = result.get("stopped_by") == "running"
    if ended is None and not writing and "runtime.json" in docs:
        ended = "ok" if ages.get("runtime.json", 0.0) <= ages.get(hist_name, 0.0) else None
    if hist_name and (writing or not finished):
        if ended is None or ended == "broke":
            newest = min((ages.get(n, 0.0) for n in (*docs, *unreadable)), default=0.0)
            return ("aborted" if ended or silent(newest) else "running"), hist_name
        if writing:
            return None  # the process ended, yet its last history says otherwise: nothing holds
    for n in ("final.json", "check.json"):
        if _dict(docs.get(n)).get("refused"):
            return "refused", n
    if CUT_REFUSED.search(status):
        return "refused", "runtime.json"
    if hist_name and (
        result.get("converged") is False or result.get("stopped_by") not in (None, "rule")
    ):
        return "unconverged", hist_name
    if _NOT_CONVERGED.search(status):
        return "unconverged", "runtime.json"
    for n, d in docs.items():  # another producer's run record (a profile measures time only)
        if n in ("profile.json", "q4.json"):
            continue
        if d.get("converged") is False or _dict(d.get("result")).get("converged") is False:
            return "unconverged", n
    final_conn = _dict(final.get("connectivity")).get("connected")
    if check.get("ok") is False or _dict(check.get("connectivity")).get("connected") is False:
        return "check_failed", "check.json"
    if final_conn is False:
        return "check_failed", "final.json"
    for n, d in docs.items():
        if n not in ("final.json", "check.json", "reference.json") and _connected(d) is False:
            return "check_failed", n
    if _dict(reference).get("refused"):
        return "reference_refused", "reference.json"
    if _dict(comparison).get("refused") or _dict(comparison).get("equal_mass") is False:
        return "mass_refused", "comparison.json"
    if _NOT_A_RESULT.search(status):
        return "not_a_result", "runtime.json"
    for n, d in docs.items():
        if is_supplementary(d):
            return "supplementary", n
    for n, d in docs.items():
        if d.get("refused") or d.get("ok") is False or d.get("verified") is False:
            return "unverified", n
        if d.get("evaluator") == "surrogate":
            return "unverified", n

    if unreadable:
        return None  # a record that exists but could not be read: fail closed
    if isinstance(final.get("cases"), dict) and _fem_numbers(final):
        converged = result.get("converged") is True or bool(_CONVERGED.search(status))
        if from_reference:
            ref_ok = isinstance(reference, dict) and not reference.get("refused")
            equal_mass = ref_ok and _dict(comparison).get("equal_mass") is True
        else:
            equal_mass = True
        if converged and final_conn is True and check.get("ok") is True and equal_mass:
            return "fem", "final.json"
        return None  # the CLI's evaluation, without a record that it is a result: 미상
    for n, d in docs.items():
        if d.get("verified") is True and _converged_record(d):
            ev = (d.get(k) for k in ("evidence", "fem_evidence", "fem"))
            if any(_fem_numbers(e) for e in ev):
                return "fem", n
    return None


@dataclass
class FolderRecords:
    """The records of one run folder: `docs` as `run_label` takes them, `mtimes` when each was
    written (epoch s), `errors` {name: why} of those that are there and could not be read. A
    history's document stands without its rows (`records.Rows`)."""

    docs: dict[str, object] = field(default_factory=dict)
    mtimes: dict[str, float] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)
    label: tuple[str, str | None] = ("unknown", None)
    bad: dict[str, tuple[str, ...]] = field(default_factory=dict)  # name -> fields emptied
    rows: dict[str, Rows] = field(default_factory=dict)  # what a history's rows say
    folder: Path | None = None  # the folder resolved, when it is no link and holds these itself
    files: frozenset[str] = frozenset()  # the names in it that are no links

    def get(self, name: str) -> dict:
        """The record `name`, {} when it is missing, unreadable or no object."""
        doc = _dict(self.docs.get(name))
        return {} if doc.get(UNREADABLE) else doc

    def own(self, name: str) -> Path | None:
        """What is called `name` in the folder itself, resolved; None when it is not there or is
        reached through a link."""
        return self.folder / name if self.folder is not None and name in self.files else None


def folder_records(
    root: Root, guard: Guard, rel_dir: str, ended: str | None = None
) -> FolderRecords:
    """One run folder's records (relative to `root`), read as the gallery reads them, and their
    label by `run_label` alone; "unknown" (미상) when they say nothing. `ended` spares the look at
    the folder's Modal case (`_Folders.case_end`)."""
    return _Folders(root, guard, set()).read(rel_dir, ended)


def folder_label(root: Root, guard: Guard, rel_dir: str) -> tuple[str, str | None]:
    """(verification, the record that decides it) of one run folder: `folder_records`' label.
    The problem editor labels a finished job with this (`editor/jobs.py`)."""
    return folder_records(root, guard, rel_dir).label


def _npz_meta(path: Path) -> dict | None:
    """The JSON metadata of a trabec recording (.npz), read without numpy; None if not one."""
    try:
        return _read_npz_meta(path)
    except Exception:  # whatever a file that is none does to the readers of zip and npy
        return None


def _read_npz_meta(path: Path) -> dict | None:
    try:
        with zipfile.ZipFile(path) as z:
            info = z.getinfo("meta.npy")
            if info.file_size > NPZ_META_MAX_BYTES:
                return None
            raw = z.read(info)
    except (OSError, KeyError, zipfile.BadZipFile, RuntimeError, ValueError):
        return None
    if raw[:6] != b"\x93NUMPY":
        return None
    major = raw[6]
    if major == 1:
        hlen, start = int.from_bytes(raw[8:10], "little"), 10
    else:
        hlen, start = int.from_bytes(raw[8:12], "little"), 12
    if hlen > NPZ_HEADER_MAX_BYTES:  # a small literal can take the parser very much memory
        return None
    try:
        header = ast.literal_eval(raw[start : start + hlen].decode("latin1"))
        descr = header["descr"]
        if header.get("shape") != () or not isinstance(descr, str) or descr[1:2] != "U":
            return None
        codec = "utf-32-le" if descr[0] in "<|=" else "utf-32-be"
        meta = load_json(raw[start + hlen :].decode(codec).rstrip("\x00"))[0]
    except (ValueError, SyntaxError, KeyError, TypeError, RecursionError, MemoryError):
        return None
    fmt = meta.get("format") if isinstance(meta, dict) else None
    if not isinstance(fmt, str) or not format_name(fmt).startswith("trabec.viz.recording"):
        return None
    return meta


@dataclass
class _Provenance:
    """What a run video's provenance file says, and the run it leads to. `run_dir` and `verdict`
    are set only when the run folder it names holds a recording with the sha256 it records."""

    name: str  # the provenance file's name
    problem: object
    claim: str | None  # a state the file itself gives that lowers the label (synthetic, ...)
    run_dir: str | None = None  # the linked run folder, relative to the root
    verdict: str | None = None  # what the linked recording says (`_recording_verdict`)
    gap: str | None = None  # why the run it names was not followed: "folder" | "recording"


def _recording_verdict(meta: dict) -> str:
    if meta.get("synthetic") is True:
        return "synthetic"
    if meta.get("synthetic") is not False:
        return "unknown"  # an old recording that does not say
    events = meta.get("events")
    for e in events if isinstance(events, list) else ():
        if isinstance(e, dict) and e.get("kind") == "verified":
            data = e.get("data") if isinstance(e.get("data"), dict) else {}
            if _fem_numbers(data.get("evidence")):
                return "fem"
    return "unverified"


class _Folders:
    """Per-scan cache of what a folder's records say (attribution, verification, recordings)."""

    def __init__(self, root: Root, guard: Guard, known: set[str], cache: HashCache | None = None):
        self.root, self.guard, self.known = root, guard, known
        self.cache = cache or HashCache()
        self._dirs: dict[str, dict[str, os.DirEntry]] = {}
        self._rec: dict[str, tuple] = {}
        self._npz: dict[str, dict] = {}
        self._scenes: dict[str, tuple] = {}
        self._prov: dict[str, _Provenance | None] = {}
        self._bad: set[str] = set()  # folders and provenance files with a record not readable
        self.refused_reference: set[str] = set()  # folders whose reference.json is a refusal

    def _entries(self, rel_dir: str) -> dict[str, os.DirEntry]:
        """What lies in a folder, by name. (One that is closed is a line of the walk already.)"""
        if rel_dir not in self._dirs:
            found = list_folder(self.root.path / rel_dir, lambda err: None)
            self._dirs[rel_dir] = {e.name: e for e in found}
        return self._dirs[rel_dir]

    def _files(self, rel_dir: str, *suffixes: str) -> list[str]:
        """The names in a folder that end so, sorted suffix by suffix."""
        names = self._entries(rel_dir)
        return [n for x in suffixes for n in sorted(names) if n.endswith(x)]

    def _own_dir(self, d: Path) -> Path | None:
        """Folder `d` resolved, when no link lies on its way inside the root (its real path is the
        one it is named by) and it is a folder; else None. A linked folder speaks for another."""
        named, top = os.path.normpath(d), os.path.normpath(self.root.path)
        if named != top and not named.startswith(top + "/"):
            return None
        real = self.guard.kept.real(named)
        same = real == self.guard.kept.real(top) + named[len(top) :]
        return Path(real) if same and os.path.isdir(real) else None

    def _own_file(self, folder: Path, p: Path) -> Path | None:
        """`p` resolved when it is a file of the real folder `folder` itself (not a link out)."""
        r = self._confined(p)
        return r if r is not None and r.parent == folder else None

    def _confined(self, p: Path) -> Path | None:
        try:
            r = self.guard.inside(p, self.root.path)
            return r if r.is_file() else None
        except (OSError, RuntimeError, Refused):
            return None

    def case_end(self, rel_dir: str) -> str | None:
        """`ended_by` of the Modal case that `rel_dir` belongs to: the runner writes
        build/modal/<batch>/case-NN.json beside case-NN/ when the process is over. None without."""
        m = _CASE_DIR.match(rel_dir)
        p = self._confined(self.root.path / f"{m[1]}.json") if m else None
        try:
            doc = self.guard.record(p, RECORD_MAX_BYTES).doc if p is not None else None
        except (OSError, ValueError, Refused):
            return None
        return ended_by(doc.get("returncode")) if isinstance(doc, dict) else None

    def read(self, rel_dir: str, ended: str | None = None) -> FolderRecords:
        """The run records in one folder and what `run_label` says about them."""
        d, out = self.root.path / rel_dir, FolderRecords()
        # a folder reached through a link speaks for another folder: none of its records count,
        # nor does a record that is a link out of this folder (fail closed, never "fem")
        out.folder = real_dir = self._own_dir(d)
        if real_dir is None:
            return out
        entries = self._entries(rel_dir)
        out.files = frozenset(n for n, e in entries.items() if not e.is_symlink())
        cases = sorted(n for n in entries if n.startswith("case-") and n.endswith(".json"))
        for n in [*(n for n in RECORDS if n in entries), *cases]:
            p = real_dir / n
            if n not in out.files:
                p = self._confined(d / n)
                if p is None:
                    continue
                if p.parent != real_dir:  # a link to another folder's record
                    out.docs[n] = {UNREADABLE: True}
                    continue
            try:
                written = p.stat()
                if not stat.S_ISREG(written.st_mode):
                    continue
                out.mtimes[n] = written.st_mtime
                got = self.guard.record(p, RECORD_MAX_BYTES, name=n)
                out.docs[n], out.rows[n] = got.doc, got.rows
                if got.bad:
                    out.bad[n] = got.bad
            except FileNotFoundError:  # gone since the folder was read
                out.mtimes.pop(n, None)
            except (OSError, ValueError, Refused) as err:
                out.docs[n] = {UNREADABLE: True}  # too large or cut off: no "fem"
                out.errors[n] = str(err)
        if ended is None and any(n in out.docs for n in HISTORIES):
            result = next((r for n in HISTORIES if (r := _dict(out.get(n).get("result")))), {})
            if result.get("stopped_by") == "running" or "final.json" not in out.docs:
                ended = self.case_end(rel_dir)  # only an unfinished folder asks
        now = time.time()
        ages = {n: now - t for n, t in out.mtimes.items()}
        extra = {} if ended is None else {"ended": ended}
        out.label = run_label(out.docs, ages, **extra) or ("unknown", None)
        return out

    def records(self, rel_dir: str) -> tuple:
        """(example, source, (verdict, source) or None, design stems) from the run records in one
        folder; the verdict is `run_label`'s."""
        if rel_dir in self._rec:
            return self._rec[rel_dir]
        rec = self.read(rel_dir)
        if any(rec.docs[n].get(UNREADABLE) for n in rec.docs if isinstance(rec.docs[n], dict)):
            self._bad.add(rel_dir)
        if rec.get("reference.json").get("refused"):
            self.refused_reference.add(rel_dir)
        example = source = None
        for n in rec.docs:
            if ex := next((e for v in _names_in(rec.get(n)) if (e := _as_example(v, self.known))),
                          None):  # fmt: skip
                example, source = ex, n
                break
        verdict = None if rec.label == ("unknown", None) else rec.label
        designs: set[str] = set()  # the stem of the design the FEM record names explicitly
        # only the record whose own numbers are the FEM evidence can name the evaluated design
        if verdict and verdict[0] == "fem" and isinstance(rec.docs[verdict[1]].get("design"), str):
            designs.add(PurePosixPath(rec.docs[verdict[1]]["design"]).stem.lower())
        out = (example, source, verdict, designs)
        self._rec[rel_dir] = out
        return out

    def _named(self, rel_dir: str, name: str) -> tuple[str, ...]:
        """The problem names that a scene.json or problem yaml in a run folder gives."""

        def names_in(text: str) -> tuple[str, ...]:
            if name.endswith(".json"):
                return tuple(v for v in _names_in(load_json(text)[0]) if isinstance(v, str))
            return tuple(_YAML_PROBLEM.findall(text))

        p = self._confined(self.root.path / rel_dir / name)
        cap = MAX_SCENE_BYTES if name.endswith(".json") else MAX_YAML_BYTES
        try:
            return self.guard.made(p, "problem names", names_in, cap) if p is not None else ()
        except (OSError, ValueError, Refused):
            return ()

    def scene(self, rel_dir: str) -> tuple[str | None, str | None]:
        """(example, source) from a scene.json or problem yaml in a run folder."""
        if rel_dir not in self._scenes:
            names = [n for n in ("scene.json",) if n in self._entries(rel_dir)]
            names += self._files(rel_dir, ".yaml", ".yml")
            found = (
                (_as_example(v, self.known), n) for n in names for v in self._named(rel_dir, n)
            )
            self._scenes[rel_dir] = next(((ex, n) for ex, n in found if ex), (None, None))
        return self._scenes[rel_dir]

    def declared(self, rel_dir: str) -> set[str]:
        """The `problem:` names of the problem yamls in a run folder (projects of their own)."""
        names = self._files(rel_dir, ".yaml", ".yml")[:20]
        return {v for n in names for v in self._named(rel_dir, n)}

    def _run_folder(self, value) -> Path | None:
        """A provenance file's `run_dir` (relative to the root, or absolute inside it) as a real
        folder inside the root, else None."""
        if not isinstance(value, str) or not value:
            return None
        p = Path(value)
        return self._own_dir(p if p.is_absolute() else self.root.path / p)

    def provenance(self, rel: str) -> _Provenance | None:
        """The provenance file (`RUN_VIDEO_SCHEMA`) of the video at `rel`, None without one. Its
        run is linked only when the run folder it names holds a trabec recording, named as the
        file's `recording.path` ends, whose sha256 is the `recording.sha256` it records: the
        recording's bytes tie the video to that folder's records; when the file records the
        video's own sha256 (`video.sha256`, written since 2026-12-22) the video must have it too,
        and an older file without it links on the recording alone. The writer's claims are read
        only to lower a label (`claim`: synthetic, unconverged, not a result, not verified),
        never as evidence."""
        if rel in self._prov:
            return self._prov[rel]
        path = PurePosixPath(rel)
        side = self.root.path / path.parent / (path.stem + PROVENANCE_SUFFIX)
        out = None
        here = side.name in self._entries(path.parent.as_posix())
        p = self._confined(side) if here else None
        try:
            doc = self.guard.record(p, RECORD_MAX_BYTES).doc if p is not None else None
        except (OSError, ValueError, Refused):
            doc = None
            self._bad.add(rel)
        if isinstance(doc, dict) and format_name(doc.get("schema")) == RUN_VIDEO_SCHEMA:
            run, status = _dict(doc.get("run")), doc.get("status")
            status = status if isinstance(status, str) else ""
            claim = None  # the least verified state the file gives, checked in RANK order
            if doc.get("synthetic") is True:
                claim = "synthetic"
            elif run.get("converged") is False or _NOT_CONVERGED.search(status):
                claim = "unconverged"
            elif run.get("result") is False or _NOT_A_RESULT.search(status):
                claim = "not_a_result"
            elif run.get("verified") is False:
                claim = "unverified"
            out = _Provenance(side.name, doc.get("problem"), claim)
            if self._video_matches(rel, _dict(doc.get("video")).get("sha256")):
                out.run_dir, out.verdict = self._linked(doc)
            if out.run_dir is None and isinstance(doc.get("run_dir"), str) and doc["run_dir"]:
                out.gap = "recording" if self._run_folder(doc["run_dir"]) else "folder"
        self._prov[rel] = out
        return out

    def gap(self, rel: str) -> str | None:
        """Why nothing confirms the file at `rel` although something was recorded: a record that
        cannot be read ("unreadable"), or a provenance file whose run folder is not under this root
        ("folder") or holds another recording ("recording"); None when there is no record."""
        prov = self._prov.get(rel)
        dirs = {_run_dir(rel), _folder(rel), prov and prov.run_dir}
        if rel in self._bad or dirs & self._bad:
            return "unreadable"
        return prov.gap if prov else None

    def _video_matches(self, rel: str, want) -> bool:
        if want is None:  # a provenance file older than the field
            return True
        video = self._confined(self.root.path / rel)
        if video is None or not isinstance(want, str):
            return False
        try:
            return self.cache.digest(video, video.stat(), "sha256") == want.lower()
        except OSError:
            return False

    def _recording(self, path: Path) -> str | None:
        """`_recording_verdict` of the recording at `path`, None when it is none."""
        st = path.stat()

        def verdict() -> str | None:
            meta = _npz_meta(path)
            return None if meta is None else _recording_verdict(meta)

        key = ("recording", str(path), version(st))
        return self.guard.kept.get(key, verdict, settled(st))

    def _linked(self, doc: dict) -> tuple[str | None, str | None]:
        folder = self._run_folder(doc.get("run_dir"))
        rec = _dict(doc.get("recording"))
        want, name = rec.get("sha256"), rec.get("path")
        if folder is None or not isinstance(want, str) or not isinstance(name, str):
            return None, None
        name = PurePosixPath(name.replace("\\", "/")).name
        cand = self._own_file(folder, folder / name) if name.endswith(".npz") else None
        if cand is None:
            return None, None
        try:
            got = self.cache.digest(cand, cand.stat(), "sha256")
            verdict = self._recording(cand) if got == want.lower() else None
        except OSError:
            return None, None
        if verdict is None:
            return None, None
        return folder.relative_to(self.root.path).as_posix(), verdict

    def recordings(self, rel_dir: str) -> dict[str, str]:
        """{stem: what it says} of the trabec recordings (.npz) in one folder."""
        if rel_dir in self._npz:
            return self._npz[rel_dir]
        out, names = {}, self._files(rel_dir, ".npz")[:50]
        # a linked folder's recordings: none; nor is one linked in from elsewhere this run's
        folder = self._own_dir(self.root.path / rel_dir) if names else None
        for n in names if folder is not None else ():
            p = self._own_file(folder, folder / n)
            try:
                verdict = self._recording(p) if p is not None else None
            except OSError:
                continue
            if verdict is not None:
                out[n[: -len(".npz")]] = verdict
        self._npz[rel_dir] = out
        return out

    def holds_records(self, rel_dir: str) -> bool:
        return any(n in self._entries(rel_dir) for n in RECORDS)


@lru_cache(maxsize=8)
def _name_patterns(names: frozenset[str]) -> tuple[tuple[str, re.Pattern], ...]:
    """(name, where it stands as a word of its own in lower case), the longest names first."""
    return tuple(
        (n, re.compile(rf"(?<![a-z0-9]){re.escape(n.lower())}(?![a-z0-9])"))
        for n in sorted(names, key=lambda n: (-len(n), n))
    )


@lru_cache(maxsize=MEMO)
def _token_example(rel: str, known: frozenset[str]) -> str | None:
    """A known example named in the file name, else in the nearest folder name."""
    path = PurePosixPath(rel)
    segs = [path.stem] + [p for p in reversed(path.parent.parts) if p != "build"]
    for seg in segs:
        low = seg.lower()
        for name, word in _name_patterns(known):
            if word.search(low):
                return name
    return None


@lru_cache(maxsize=MEMO)
def _kind(rel: str, names: frozenset[str] = frozenset()) -> str:
    """video, still, graph or design. Project names are taken out of the stem first, so the
    `_frame` of `drone_frame.png` never makes a design picture a still."""
    path = PurePosixPath(rel)
    if path.suffix.lower() != ".png":
        return "video"
    stem = path.stem.lower()
    for _, word in _name_patterns(names):
        stem = word.sub("", stem)
    if path.parent.name.lower() in RUN_SUBDIRS or _STILL.search(stem):
        return "still"
    if set(re.split(r"[^a-z0-9]+", stem)) & _GRAPH:
        return "graph"
    return "design"


@lru_cache(maxsize=MEMO)
def _version_key(rel: str) -> tuple[str, str]:
    path = PurePosixPath(rel)
    stem = path.stem.lower()
    while True:
        new = _VERSION.sub("", stem)
        if new == stem or not new:
            break
        stem = new
    media = "video" if path.suffix.lower() != ".png" else "image"
    return path.parent.as_posix(), media + ":" + stem


def _least(verdicts) -> str:
    vs = list(verdicts)
    return min(vs, key=RANK.__getitem__) if vs else "unknown"


def _attribute(f: _File, folders: _Folders, known: list[str]) -> tuple[str, str]:
    """Rules 1 and 2 accept the problems/ names and the problems run folders declare (the
    folders' `known`); rule 3, name tokens, only the problems/ list (`known`)."""
    rd = _run_dir(f.rel)
    file_dir = _folder(f.rel)
    for d in dict.fromkeys([file_dir, rd]):
        ex, src = folders.records(d)[:2]
        if ex:
            return ex, f"record:{src}"
    prov = folders.provenance(f.rel) if PurePosixPath(f.rel).suffix.lower() != ".png" else None
    if prov is not None:
        if ex := _as_example(prov.problem, folders.known):
            return ex, f"provenance:{prov.name}"
        if prov.run_dir is not None and (ex := folders.records(prov.run_dir)[0]):
            return ex, f"provenance:{prov.name}"
    ex, src = folders.scene(rd)
    if ex:
        return ex, f"scene:{src}"
    if ex := _token_example(f.rel, frozenset(known)):
        return ex, "name"
    return OTHER, "none"


def _is_evaluated(rel: str, kind: str, designs: set[str]) -> bool:
    """True for the picture a run record's FEM numbers are about: the file a FEM record names
    explicitly (`"design": "part"` → part.png), or a design figure named exactly as in
    `DESIGN_NAMES`. Every other name, whatever its stem, is not the design (it shows 미상)."""
    path = PurePosixPath(rel)
    if path.suffix.lower() != ".png" or kind != "design":  # stills/ and frames/ are never it
        return False
    return path.stem.lower() in designs or path.name.lower() in DESIGN_NAMES


def _verify(f: _File, project: str, kind: str, folders: _Folders) -> tuple[str, str | None]:
    """A file's own verification: the least verified of its recording's verdict and its run
    folder's (`run_label`). "fem" comes only from the run's records (`run_label` says "fem") and
    only for the evaluated final design picture; a video whose own recording has a verified event
    is "fem_final" only when `run_label` says the run is a result. Every other file of the run
    inherits only the less verified verdicts (synthetic, any not-a-result state, supplementary,
    unverified); when unsure it is "unknown" (미상), never "fem". A run whose records say it is
    not a result marks every file, videos included."""
    if "synthetic" in f.rel.lower():
        return "synthetic", "path"
    rd = _run_dir(f.rel)
    file_dir = _folder(f.rel)
    stem = PurePosixPath(f.rel).stem
    recs = {**folders.recordings(rd), **folders.recordings(file_dir)}
    said = recs.get(stem)
    if said is None and kind == "video":
        said = recs.get("recording")  # the spike layout: one recording.npz beside its video
    own = said is not None
    rec_src, linked = "recording", None
    # a video's provenance file: its claims may lower the label of any video; a video without its
    # own recording is labelled from the run and recording the file leads to (`provenance`)
    prov = folders.provenance(f.rel) if kind == "video" else None
    if said is None and prov is not None and prov.run_dir is not None:
        said, own, rec_src, linked = prov.verdict, True, "provenance", prov.run_dir
    if said is None and kind == "still" and project != OTHER:
        mine = [m for s, m in recs.items() if project in s]
        said = mine[0] if len(mine) == 1 else None
    verdicts: list[tuple[str, str]] = []
    designs: set[str] = set()
    for d in dict.fromkeys([file_dir, rd, *([linked] if linked else [])]):
        _, _, verdict, ds = folders.records(d)
        verdicts += [verdict] if verdict else []
        designs |= ds
    if prov is not None and prov.claim:  # a claim that lowers the label is taken as it is
        verdicts.append((prov.claim, "provenance"))  # after the records: they name the source
    evaluated = _is_evaluated(f.rel, kind, designs)
    # whether `run_label` says the run is a result; a recording alone never says so. Linked by
    # provenance, the linked run's own records must say so: records beside the video are not its.
    run_is_result = bool(verdicts) and all(v == "fem" for v, _ in verdicts)
    if linked:
        own_label = folders.records(linked)[2]
        run_is_result = run_is_result and own_label is not None and own_label[0] == "fem"
    if said is not None:
        v = said
        if v == "fem":
            # the whole history is shown; FEM checked only its final step. Any other file (a
            # still need not show the verified step; a design picture takes the run's records)
            # gets nothing from the recording's verified event.
            v = "fem_final" if own and kind == "video" and run_is_result else "unknown"
        if v != "unknown":
            verdicts.insert(0, (v, rec_src))
    if not evaluated:
        verdicts = [(v, src) for v, src in verdicts if v != "fem"]
    if verdicts:
        v = _least(v for v, _ in verdicts)
        return v, next(src for vv, src in verdicts if vv == v)
    return "unknown", None


def _is_given(f: _File, verification: str, folders: _Folders) -> bool:
    """Whether a file shows the shape a run was given (`reference.*` beside its records), which no
    state of the run's own design describes. What speaks of the reference itself stays: it was
    refused, or the data is synthetic."""
    if verification == "synthetic" or _run_dir(f.rel) in folders.refused_reference:
        return False
    if any(_version_key(c.rel)[1] != "image:reference" for c in (f, *f.copies)):
        return False
    return folders.holds_records(_run_dir(f.rel))


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, UTC).isoformat()


def _item(
    f: _File, kind: str, project_from: str, verification: str, verified_from: str | None
) -> dict:
    suffix = os.path.splitext(f.rel)[1].lower()
    return {
        "id": f.digest,
        "root": f.root.id,
        "path": f.rel,
        "url": file_url(f.root.id, f.rel, f.stat),
        "media": "image" if suffix == ".png" else "video",
        "kind": kind,
        "media_type": MEDIA_SUFFIXES[suffix],
        "bytes": f.size,
        "file_mtime": _iso(f.mtime),
        "verification": verification,
        "verification_from": verified_from,
        "project_from": project_from,
        "editor": is_editor_path(f.rel),
        "places": 1 + len(f.copies),
        "copies": [
            {"root": c.root.id, "path": c.rel, "url": file_url(c.root.id, c.rel, c.stat)}
            for c in f.copies
        ],  # fmt: skip
    }


def collect_media(
    roots: list[Root],
    guard: Guard,
    max_items: int = 500,
    exclude_dirs: list[str] | None = None,
    cache: HashCache | None = None,
) -> dict:
    """{shape, projects: [{id, name, count, older, total, capped, runs: [...]}], hidden, errors}.

    `max_items` caps the files shown per project (newest runs first); `total` is the uncapped
    count. See the module docstring for the rules."""
    exclude_dirs = DEFAULT_EXCLUDE_DIRS if exclude_dirs is None else exclude_dirs
    with guard.kept.scan("media"):
        return _collect(roots, guard, max_items, exclude_dirs, cache or HashCache())


def _collect(
    roots: list[Root], guard: Guard, max_items: int, exclude_dirs: list[str], cache: HashCache
) -> dict:
    hidden = {r: 0 for r in REASONS}
    not_entered: dict[str, int] = {}
    lines = Lines()
    files: list[_File] = []
    for root in roots:
        files += _scan_root(root, guard, exclude_dirs, hidden, not_entered, lines)

    cache.begin()
    by_digest: dict[str, list[_File]] = defaultdict(list)
    for f in files:
        try:
            f.digest = cache.digest(f.real, f.stat)
        except FileNotFoundError:  # gone since the folder was read
            continue
        except OSError as err:
            hidden["unreadable"] += 1
            lines.add(f"{f.root.id}/{f.rel}", str(err))
            continue
        by_digest[f.digest].append(f)

    canon: list[_File] = []
    for group in by_digest.values():
        group.sort(key=lambda g: (g.mtime, g.root.id, g.rel))  # the oldest copy is the original
        group[0].copies = group[1:]
        canon.append(group[0])

    known = known_examples(roots, lines)
    names = set(known)  # problems/ names plus those the run folders' problem yamls declare
    folders = {r.id: _Folders(r, guard, names, cache) for r in roots}
    for f in canon:
        fo = folders[f.root.id]
        for d in dict.fromkeys([_folder(f.rel), _run_dir(f.rel)]):
            names |= fo.declared(d)
    declared = sorted(names - set(known) - {OTHER})  # `problem: other` is still "other"
    all_names = frozenset(names)
    cards: dict[tuple, list[dict]] = defaultdict(list)
    for f in canon:
        fo = folders[f.root.id]
        try:
            kind = _kind(f.rel, all_names)
            project, pfrom = (EDITOR, "path") if is_editor_path(f.rel) else _attribute(f, fo, known)
            verification, vfrom = _verify(f, project, kind, fo)
            item = _item(f, kind, pfrom, verification, vfrom) | {
                "given": _is_given(f, verification, fo),
                "gap": fo.gap(f.rel) if verification == "unknown" else None,
                "_mtime": f.mtime,
            }
        except Exception as err:  # one bad file or record beside it is one line
            lines.add(f"{f.root.id}/{f.rel}", reason_of(err))
            continue
        cards[(project, f.root.id, _run_dir(f.rel))].append(item)
    cache.end()  # after the provenance files' recordings are hashed too

    projects: dict[str, list[dict]] = defaultdict(list)
    for (project, root_id, run_dir), items in cards.items():
        versions: dict[tuple, list[dict]] = defaultdict(list)
        for it in items:
            versions[_version_key(it["path"])].append(it)
        shown, older = [], []
        for vs in versions.values():
            vs.sort(key=lambda i: (i["_mtime"], i["path"]), reverse=True)
            shown.append(vs[0] | {"versions": len(vs) - 1})
            older += vs[1:]
        shown.sort(key=lambda i: (i["_mtime"], i["path"]), reverse=True)
        older.sort(key=lambda i: (i["_mtime"], i["path"]), reverse=True)
        newest = max(i["_mtime"] for i in items)
        projects[project].append(
            {
                "run_id": f"{root_id}/{run_dir}",
                "worktree": root_id,
                "folder": run_dir,
                "editor": is_editor_path(run_dir),
                "time": _iso(newest),
                "_mtime": newest,
                "verification": _least(i["verification"] for i in shown),
                "kinds": sorted({i["kind"] for i in shown}),
                "items": [_strip(i) for i in shown],
                "older": len(older),
                "older_items": [_strip(i) for i in older],
            }
        )

    out = []
    for pid in dict.fromkeys([*known, *declared, EDITOR, OTHER]):
        runs = sorted(projects.get(pid, []), key=lambda r: (r["_mtime"], r["run_id"]), reverse=True)
        if pid not in known and not runs:  # editor, other, declared names: only holding files
            continue
        total = sum(len(r["items"]) for r in runs)
        kept, n = [], 0
        for r in runs:
            if n >= max_items:
                break
            r = {k: v for k, v in r.items() if k != "_mtime"}
            room = max_items - n
            if len(r["items"]) > room:
                r["items"] = r["items"][:room]
            n += len(r["items"])
            kept.append(r)
        out.append(
            {
                "id": pid,
                "name": {OTHER: OTHER_NAME, EDITOR: EDITOR_NAME}.get(pid, pid),
                "count": total,
                "older": sum(r["older"] for r in runs),
                "shown": n,
                "capped": total > n,
                "newest": runs[0]["time"] if runs else None,
                "_mtime": runs[0]["_mtime"] if runs else -1.0,
                "runs": kept,
            }
        )
    # projects with media first (newest first), then empty examples; then the editor's runs,
    # apart from the research; "other" always last
    out.sort(key=lambda p: (p["id"] == OTHER, p["id"] == EDITOR, -p["_mtime"], p["id"]))
    for p in out:
        del p["_mtime"]
    body = {
        "shape": SHAPE,
        "projects": out,
        "hidden": {
            "count": sum(hidden.values()),
            "reasons": {k: v for k, v in hidden.items() if v},
            "excluded_dirs": sum(not_entered.values()),
            "excluded_names": dict(sorted(not_entered.items(), key=lambda kv: -kv[1])[:10]),
        },
        "total_found": len(files),
        "unique": len(canon),
        "errors": lines.out,
    }
    return fit(body, {"projects": lambda p: str(p.get("id"))})


def _strip(item: dict) -> dict:
    return {k: v for k, v in item.items() if not k.startswith("_")}
