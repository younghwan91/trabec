"""A newer release of trabec: whether there is one, and bringing this checkout to it.

GitHub is asked only when the page says so (its button, or its own check at the start for who has
switched that on): the studio sends nothing anywhere by itself. The request holds no more than any
visit of the releases page does.

`update` moves the checkout only the way `git pull` on `main` would: forward, to the tag of the
release, from the official repository, and only when no tracked file has been changed. Then it
brings the packages in line with `uv sync` (a CUDA build of PyTorch stays). If a step fails, the checkout is
put back. Everything in `build/` stays. The caller starts the studio again.
"""  # noqa: E501

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import tomllib
import urllib.request
from pathlib import Path

from ..editor.words import Said, say
from .confirm import Refused

REPO = "https://github.com/younghwan91/trabec"
LATEST = "https://api.github.com/repos/younghwan91/trabec/releases/latest"
TAG = re.compile(r"v(\d{1,4})\.(\d{1,4})\.(\d{1,4})")
ASK_S, GIT_S, SYNC_S = 15.0, 120.0, 900.0
MAX_ANSWER, MAX_NOTES = 1024 * 1024, 20_000
KEEP_TORCH = ["--no-install-package", "torch"]


def by_hand(torch: str) -> list[str]:
    """The commands that do the same at a terminal."""
    start = ["uv run --extra studio trabec studio"]
    if "+cu" in torch:  # a plain `uv run` would put the CPU build back
        start = [f"uv sync --inexact --extra studio {' '.join(KEEP_TORCH)}",
                 "uv run --no-sync trabec studio"]  # fmt: skip
    return ["git switch main", "git pull", *start]


def version_of(repo: Path) -> str:
    """The version the checkout says it is, "" when it does not."""
    try:
        text = (repo / "pyproject.toml").read_text(encoding="utf-8")
        return str(tomllib.loads(text)["project"]["version"])
    except (OSError, ValueError, LookupError, TypeError):
        return ""


def _numbers(version: str) -> tuple[int, ...] | None:
    m = TAG.fullmatch(f"v{version.removeprefix('v')}")
    return tuple(map(int, m.groups())) if m else None


class Updates:
    def __init__(self, repo: Path):
        self.repo, self.remote, self.latest = Path(repo), REPO, LATEST
        self.version = version_of(self.repo)  # of the code that runs, whatever lies there later
        self.working = False  # an update is under way: nothing else may start
        self._lock = threading.Lock()

    def begin(self) -> None:
        """Takes the one place there is for an update; `working` is set back when it fails and
        stays when it is done, until the studio has started again."""
        with self._lock:
            if self.working:
                raise Refused(409, "", say("update_under_way"))
            self.working = True

    # asking

    def _release(self) -> dict:
        ask = urllib.request.Request(self.latest, headers={
            "User-Agent": "trabec-studio", "Accept": "application/vnd.github+json"})  # fmt: skip
        try:
            with urllib.request.urlopen(ask, timeout=ASK_S) as answer:
                doc = json.loads(answer.read(MAX_ANSWER))
            if not TAG.fullmatch(doc["tag_name"]):
                raise ValueError(doc["tag_name"])
        except (OSError, ValueError, LookupError, TypeError):
            raise Refused(502, "", say("update_no_answer")) from None
        return doc

    def check(self) -> dict:
        """`{current, latest, newer, notes, url, why}`: `why`, when the studio cannot do it by
        itself."""
        doc = self._release()
        latest, here = doc["tag_name"][1:], _numbers(self.version)
        newer = here is not None and _numbers(latest) > here  # type: ignore[operator]
        why = self._hindrance() if newer else None
        return {"current": self.version, "latest": latest, "newer": newer,
                "notes": str(doc.get("body") or "")[:MAX_NOTES],
                "url": f"{REPO}/releases/tag/v{latest}", "why": why}  # fmt: skip

    # the checkout

    def _git(self, *args: str) -> subprocess.CompletedProcess:
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
        return subprocess.run(["git", *args], cwd=self.repo, env=env, capture_output=True,
                              text=True, timeout=GIT_S, stdin=subprocess.DEVNULL)  # fmt: skip

    def _uv(self) -> str | None:
        return os.environ.get("UV") or shutil.which("uv")

    def _hindrance(self) -> Said | None:
        """Why the studio leaves this checkout alone, None when it may move it."""
        try:
            top = self._git("rev-parse", "--show-toplevel")
            branch = self._git("symbolic-ref", "--short", "-q", "HEAD")
            changed = self._git("status", "--porcelain", "--untracked-files=no")
        except (OSError, subprocess.SubprocessError):
            return say("update_no_git")
        # a copy unpacked inside another repository is not that repository
        if top.returncode or changed.returncode or Path(top.stdout.strip()) != self.repo.resolve():
            return say("update_no_git")
        if branch.stdout.strip() != "main":
            return say("update_other_branch")
        if changed.stdout.strip():
            return say("update_changed_files")
        return None if self._uv() else say("update_no_uv")

    def _synced(self, torch: str) -> bool:
        # an unknown build is left alone as well: better than a CPU build in the place of a CUDA one
        keep = KEEP_TORCH if "+cu" in torch or not torch else []
        env = {**os.environ, "UV_PROJECT_ENVIRONMENT": sys.prefix}
        command = [str(self._uv()), "sync", "--locked", "--inexact", "--extra", "studio", *keep]
        try:
            got = subprocess.run(command, cwd=self.repo, env=env, capture_output=True,
                                 timeout=SYNC_S, stdin=subprocess.DEVNULL)  # fmt: skip
        except (OSError, subprocess.SubprocessError):
            return False
        return got.returncode == 0

    def update(self, version: object, torch: str = "") -> str:
        """The checkout at the release `version`, the one the person was shown; `torch`: the build
        that is installed."""
        if not isinstance(version, str) or _numbers(version) is None:
            raise Refused(422, "version", say("update_failed"))
        if (_numbers(version) or ()) <= (_numbers(self.version) or ()):
            raise Refused(409, "version", say("update_not_newer"))
        if why := self._hindrance():
            raise Refused(409, "", why)
        tag = f"refs/tags/v{version}"
        try:
            if self._git("fetch", "--no-tags", self.remote, f"{tag}:{tag}").returncode:
                raise Refused(502, "", say("update_no_answer"))
            before = self._git("rev-parse", "HEAD").stdout.strip()
            if self._git("merge-base", "--is-ancestor", "HEAD", tag).returncode:
                raise Refused(409, "", say("update_other_branch"))
            if self._git("merge", "--ff-only", tag).returncode:
                raise Refused(409, "", say("update_failed"))
        except (OSError, subprocess.SubprocessError):
            raise Refused(500, "", say("update_failed")) from None
        if not self._synced(torch):
            self._git("reset", "--keep", before)  # stops at a file that was changed meanwhile
            self._synced(torch)  # the packages of before, as far as some were replaced
            raise Refused(500, "", say("update_sync_failed"))
        return version
