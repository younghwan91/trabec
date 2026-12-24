"""Whether the run a file lies in is over, for records and scenes kept in a run's folder.

A run on Modal is over when the runner has written its outcome (`case-NN.json` beside `case-NN/`).
Any other run that has not finished counts as over (중단됨) once nothing in its folder was written
for `media.ABORTED_AFTER_S`: the one rule for the gallery, the run list and these."""

from __future__ import annotations

import os
import re
import time
from pathlib import Path

from .files import Guard, Root

CASE_DIR = re.compile(r"^case-\d+$")
MAX_ENTRIES = 5000  # files looked at for the newest one


def case_closed(folder: Path, root: Path) -> bool:
    """Whether the runner has written the outcome of the Modal case `folder` lies in."""
    for d in (folder, *folder.parents):
        if d == root or not d.is_relative_to(root):
            return False
        if CASE_DIR.match(d.name) and d.with_name(d.name + ".json").is_file():
            return True
    return False


def silent(folder: Path, now: float | None = None) -> bool:
    """Whether nothing in `folder` and the folders right inside it was written for
    `media.ABORTED_AFTER_S`."""
    from .media import ABORTED_AFTER_S  # media imports verdicts, which imports this module

    newest, seen, level = 0.0, 0, [folder]
    for depth in (0, 1):
        inner: list[Path] = []
        for d in level:
            try:
                entries = list(os.scandir(d))
            except OSError:
                continue
            for e in entries:
                seen += 1
                if seen > MAX_ENTRIES:
                    break
                try:
                    if e.is_dir(follow_symlinks=False):
                        inner += [Path(e.path)] if depth == 0 else []
                    else:
                        newest = max(newest, e.stat(follow_symlinks=False).st_mtime)
                except OSError:
                    continue
        level = inner
    return (time.time() if now is None else now) - newest > ABORTED_AFTER_S


def run_over(folder: Path, root: Root, guard: Guard) -> bool:
    """Whether `folder` holds a run and that run is over: a scene in it is an input of the past."""
    from .media import folder_label

    if case_closed(folder, root.path):
        return True
    final = (folder / "final.json").is_file()
    if not final and not (folder / "history.json").is_file():
        return False
    label = folder_label(root, guard, folder.relative_to(root.path).as_posix())[0]
    if label == "running":
        return False
    return final or label == "aborted" or silent(folder)
