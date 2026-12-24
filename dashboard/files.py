"""Read-only file access for the dashboard: allowlisted roots, secret denylist, size caps.

Every collector reads through `read_text` / `read_json`, so no collector can open a secret file
(`.env*`, `~/.modal.toml`, any `*.toml` under the home directory other than the dashboard's own
config, keys and credentials). Files are served to the browser only through `resolve_served`, which
accepts a path relative to a configured root, resolves symlinks and `..`, and refuses anything that
lands outside that root, is not a served file or is a secret. Served files are media (png, webm,
mp4), design meshes (`.stl`, at most `MAX_STL_BYTES`) and a run's `scene.json` (the app validates
it before sending it). An address (`file_url`) carries the file's `version`, so that what a browser
has kept is never shown for a file written again at the same path. Collectors pass `within=<root>`
so that a symlinked batch directory or file never leads a read outside the root either.
"""

from __future__ import annotations

import glob
import hashlib
import json
import os
from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path
from urllib.parse import quote

MAX_READ_BYTES = 32 * 1024 * 1024  # a history.json is ~200 kB; anything this big is not ours
MAX_STL_BYTES = 50 * 1024 * 1024  # the 3D viewer's cap; a drone design.stl is ~0.3-5 MB
MAX_SCENE_BYTES = 8 * 1024 * 1024  # a scene.json is ~10-200 kB (masks are packed bits)
MEDIA_SUFFIXES = {".png": "image/png", ".webm": "video/webm", ".mp4": "video/mp4"}  # gallery
SERVED_SUFFIXES = {**MEDIA_SUFFIXES, ".stl": "model/stl"}
SERVED_NAMES = {"scene.json": "application/json"}  # served by exact file name only
SECRET_NAMES = (".env", ".env.*", "*.env", ".modal.toml", ".netrc", ".pgpass", "id_rsa*",
                "id_ed25519*", "id_ecdsa*", "*.pem", "*.key", "credentials*", "secrets*",
                "hosts.yml")  # fmt: skip


class Refused(Exception):
    """A path the dashboard will not read or serve."""


class TooLarge(Refused):
    """A served file over its size cap; the message is shown to the reader (Korean)."""


def inside(path: Path, root: Path) -> Path:
    """`path` resolved, or Refused if it (or a symlink on the way) leads outside `root`."""
    try:
        p = path.resolve(strict=True)
    except (OSError, RuntimeError) as err:
        raise Refused(f"no such file: {path.name}") from err
    if not p.is_relative_to(root.resolve()):
        raise Refused(f"{path.name} leads outside its root")
    return p


@dataclass(frozen=True)
class Root:
    """A configured, resolved directory the dashboard may read under (a worktree or checkout)."""

    id: str
    path: Path


class Guard:
    """Decides which files may be read. `config_path` is the one `*.toml` under home allowed."""

    def __init__(self, config_path: Path | None = None, home: Path | None = None):
        self.home = (home or Path.home()).resolve()
        self.config_path = config_path.resolve() if config_path else None

    def is_secret(self, path: Path) -> bool:
        p = path.resolve()
        name = p.name.lower()
        if any(fnmatch(name, pat) for pat in SECRET_NAMES):
            return True
        if p == self.home / ".modal.toml":
            return True
        if p.suffix.lower() == ".toml" and p.is_relative_to(self.home):
            return p != self.config_path
        return False

    def check(self, path: Path, within: Path | None = None) -> Path:
        """The resolved path, or Refused if it is a secret or resolves outside `within`."""
        if within is not None:
            inside(path, within)
        if self.is_secret(path):
            raise Refused(f"refused to read a secret file: {path.name}")
        return path.resolve()

    def read_text(
        self, path: Path, max_bytes: int = MAX_READ_BYTES, within: Path | None = None
    ) -> str:
        p = self.check(path, within)
        size = p.stat().st_size
        if size > max_bytes:
            raise Refused(f"{p.name} is {size} bytes, over the {max_bytes} byte read cap")
        return p.read_text(encoding="utf-8", errors="replace")

    def read_json(self, path: Path, max_bytes: int = MAX_READ_BYTES, within: Path | None = None):
        return json.loads(self.read_text(path, max_bytes, within))


def expand_roots(patterns: list[str], home: Path | None = None) -> list[Root]:
    """Configured root patterns (`~` and globs) to existing, resolved, de-duplicated directories.

    Ids are the directory names; a repeated name gets `-2`, `-3`, ... in configuration order.
    """
    home = home or Path.home()
    seen: set[Path] = set()
    roots: list[Root] = []
    ids: set[str] = set()
    for pattern in patterns:
        expanded = pattern.replace("~", str(home), 1) if pattern.startswith("~") else pattern
        magic = any(c in expanded for c in "*?[")
        for m in map(Path, sorted(glob.glob(expanded)) if magic else [expanded]):
            if not m.is_dir():
                continue
            r = m.resolve()
            if r in seen:
                continue
            seen.add(r)
            rid, n = r.name, 2
            while rid in ids:
                rid, n = f"{r.name}-{n}", n + 1
            ids.add(rid)
            roots.append(Root(rid, r))
    return roots


def resolve_served(roots: list[Root], root_id: str, rel: str, guard: Guard) -> Path:
    """The file to serve for `/files/<root_id>/<rel>`, or Refused.

    Only served files (media, `.stl` up to MAX_STL_BYTES, `scene.json`) under the root's
    `build/` (where the gallery and the runs look), after resolving symlinks and `..`. An STL
    over the cap is TooLarge (a Korean message).
    """
    root = next((r for r in roots if r.id == root_id), None)
    if root is None:
        raise Refused(f"unknown root {root_id!r}")
    if not rel or rel.startswith(("/", "\\")) or "\x00" in rel:
        raise Refused("path must be relative to its root")
    try:
        target = (root.path / rel).resolve(strict=True)
    except (OSError, RuntimeError) as err:
        raise Refused(f"no such file: {rel}") from err
    if not target.is_relative_to(root.path):
        raise Refused("path escapes its root")
    if not target.is_relative_to((root.path / "build").resolve()):  # what the gallery lists
        raise Refused("only files under the root's build/ are served")
    if target.suffix.lower() not in SERVED_SUFFIXES and target.name not in SERVED_NAMES:
        raise Refused(f"not a served media type: {target.suffix or '(none)'}")
    if not target.is_file():
        raise Refused(f"not a file: {rel}")
    guard.check(target)
    if target.suffix.lower() == ".stl":
        size = target.stat().st_size
        if size > MAX_STL_BYTES:
            raise TooLarge(
                f"STL 파일이 {size / 1e6:.1f} MB로 상한 {MAX_STL_BYTES / 1e6:.0f} MB를 넘어 "
                "그리지 않습니다."
            )
    return target


def version(st: os.stat_result) -> str:
    """Short text that changes whenever the file does, also when it is replaced within the same
    second or gets its old time back (ctime and inode cannot be set by whoever writes it)."""
    key = f"{st.st_mtime_ns}.{st.st_ctime_ns}.{st.st_size}.{st.st_ino}"
    return hashlib.sha256(key.encode()).hexdigest()[:16]


def file_url(root_id: str, rel: str, st: os.stat_result) -> str | None:
    """The address of a served file with its version, or None for a name that no address can
    hold (bytes that are not UTF-8). `v` is only compared by the server, never used to find a
    file: `resolve_served` decides from the path alone."""
    try:
        return f"/files/{quote(root_id)}/{quote(rel)}?v={version(st)}"
    except UnicodeEncodeError:
        return None


def media_type(path: Path) -> str:
    return SERVED_NAMES.get(path.name) or SERVED_SUFFIXES[path.suffix.lower()]
