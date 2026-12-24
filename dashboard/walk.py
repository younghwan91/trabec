"""Bounded walk over a root's `build/` tree, pruning virtualenvs and test scratch directories."""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterator
from fnmatch import fnmatch
from pathlib import Path, PurePath

# the time stamp the runner ends a batch folder's name with
STAMP = re.compile(r"-(\d{8}T\d{6}Z)$")
MAX_FILES_VISITED = 200_000  # per root and walk; a build tree with more is not scanned further
# the problem editor's drafts, previews and job copies (build/editor/); no collector lists them
EDITOR_DIR = "editor"

# The editor's runs: `modal_p0.py --tag editor-<job>` makes `build/modal/editor-<job>-<stamp>/`
EDITOR_PREFIX = "editor-"


def is_editor_path(rel: str | PurePath) -> bool:
    """Whether a path (relative to its root) lies in an editor run: a segment starts with
    `editor-`. Such runs are marked `editor: true` in runs, media and live, grouped apart in
    the gallery and never read as Q1-Q4 evidence (spec 2026-12-22 problem editor, "표시")."""
    return any(part.startswith(EDITOR_PREFIX) for part in PurePath(rel).parts)


def build_files(
    root: Path,
    keep: Callable[[str], bool],
    exclude_dirs: list[str],
    skip: tuple[str, ...] = (),
) -> Iterator[Path]:
    """Files under `root/build` whose name passes `keep`, never following symlinked dirs.

    Directories whose name matches an `exclude_dirs` pattern are pruned; `skip` lists paths
    relative to `build/` (e.g. "modal") that are not entered either.
    """
    base = root / "build"
    if not base.is_dir():
        return
    visited = 0
    for dirpath, dirnames, filenames in os.walk(base):
        rel = os.path.relpath(dirpath, base)
        dirnames[:] = sorted(
            d
            for d in dirnames
            if not any(fnmatch(d, pat) for pat in exclude_dirs)
            and os.path.normpath(os.path.join(rel, d)) not in skip
        )
        for name in filenames:
            visited += 1
            if visited > MAX_FILES_VISITED:
                return
            if keep(name):
                yield Path(dirpath) / name
