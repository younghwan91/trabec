"""Bounded walk over a root's `build/` tree, pruning virtualenvs and test scratch directories."""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterator
from fnmatch import fnmatch
from pathlib import Path, PurePath

from .files import Root, inside
from .records import Lines

# the time stamp the runner ends a batch folder's name with
STAMP = re.compile(r"-(\d{8}T\d{6}Z)$")
MAX_FILES_VISITED = 200_000  # per root and walk; a build tree with more is not scanned further
# the problem editor's drafts, previews and job copies (build/editor/); no collector lists them
EDITOR_DIR = "editor"
# the studio's visitor drafts, previews and jobs (build/studio/), not the research dashboard's
STUDIO_DIR = "studio"
# the top folders of build/ that no collector enters
SKIPPED = (EDITOR_DIR, STUDIO_DIR)

# The editor's runs: `modal_p0.py --tag editor-<job>` makes `build/modal/editor-<job>-<stamp>/`
EDITOR_PREFIX = "editor-"


def is_editor_path(rel: str | PurePath) -> bool:
    """Whether a path (relative to its root) lies in an editor run: a segment starts with
    `editor-`. Such runs are marked `editor: true` in runs, media and live, grouped apart in
    the gallery and never read as Q1-Q4 evidence (spec 2026-12-22 problem editor, "표시")."""
    parts = rel.split("/") if isinstance(rel, str) else rel.parts
    return any(part.startswith(EDITOR_PREFIX) for part in parts)


def list_folder(path: str | Path, closed: Callable[[OSError], object]) -> list[os.DirEntry]:
    """What lies in a folder: [] when it is gone or no folder, and `closed(err)` is told when it is
    there and cannot be looked into."""
    try:
        with os.scandir(path) as entries:
            return list(entries)
    except (FileNotFoundError, NotADirectoryError):  # gone since the folder above it was read
        return []
    except OSError as err:
        closed(err)
        return []


def _is_dir(e: os.DirEntry) -> bool:
    try:
        return e.is_dir()
    except OSError:
        return False


def tree(
    top: Path, closed: Callable[[str, OSError], object]
) -> Iterator[tuple[str, str, list[os.DirEntry], list[os.DirEntry]]]:
    """(path, path relative to `top` ("" for itself), folders, files) of `top` and every folder
    below it, each before what it holds. The caller takes folders out of the list it is given to
    keep the walk out of them; a linked folder is listed and never entered. `closed(rel, err)`: a
    folder that cannot be looked into."""
    stack = [("", str(top))]
    while stack:
        rel, path = stack.pop()
        dirs, files = [], []
        for e in list_folder(path, lambda err, rel=rel: closed(rel, err)):
            (dirs if _is_dir(e) else files).append(e)
        dirs.sort(key=lambda e: e.name)
        yield path, rel, dirs, files
        for e in reversed(dirs):
            if not e.is_symlink():
                stack.append((f"{rel}/{e.name}" if rel else e.name, e.path))


class Found:
    """A file of a walk: `rel` to its root, and where it really is."""

    __slots__ = ("path", "rel", "_real")

    def __init__(self, path: Path, rel: str, real: Path | None):
        self.path, self.rel, self._real = path, rel, real

    def inside(self, root: Root) -> Path:
        """The file resolved, or Refused when a link leads it out of its root."""
        return self._real or inside(self.path, root.path)


def excluded(patterns: list[str]) -> Callable[[str], bool]:
    """Whether a folder's name matches one of `patterns`, each name matched once."""
    known: dict[str, bool] = {}

    def test(name: str) -> bool:
        if name not in known:
            known[name] = any(fnmatch(name, p) for p in patterns)
        return known[name]

    return test


def find_files(
    root: Root,
    keep: Callable[[str], bool],
    exclude_dirs: list[str],
    lines: Lines,
    skip: tuple[str, ...] = (),
    top: str = "build",
) -> Iterator[Found]:
    """Files under `<root>/<top>` whose name passes `keep`, never following symlinked dirs.

    Directories whose name matches an `exclude_dirs` pattern are pruned; `skip` lists paths
    relative to `top` (e.g. "modal") that are not entered either. A folder that cannot be looked
    into is a line of `lines`, and so is the cap on the files visited. A name that is not UTF-8 is
    passed on like any other: the caller, who knows whether the file is one of its own, asks
    `lines.misnamed`.
    """
    base = root.path / top
    out = excluded(exclude_dirs)
    real = Path(os.path.realpath(base)) == base  # else each file is resolved by itself

    def closed(rel: str, err: OSError) -> None:
        lines.closed("/".join(p for p in (root.id, top, rel) if p), err)

    visited = 0
    for path, rel, dirs, files in tree(base, closed):
        at = f"{rel}/" if rel else ""
        dirs[:] = [d for d in dirs if not out(d.name) and at + d.name not in skip]
        for e in files:
            visited += 1
            if visited > MAX_FILES_VISITED:
                lines.closed(
                    f"{root.id}/{top}", f"파일이 {MAX_FILES_VISITED:,}개를 넘어 다 보지 못했습니다"
                )
                return
            if keep(e.name):
                p = Path(path, e.name)
                yield Found(p, f"{top}/{at}{e.name}", p if real and not e.is_symlink() else None)
