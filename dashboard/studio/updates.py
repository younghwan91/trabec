"""A newer release of trabec: whether there is one, and bringing this checkout to it.

GitHub is asked only when the page says so (its button, or its own check at the start for who has
switched that on): the studio sends nothing anywhere by itself. The request holds no more than any
visit of the releases page does.

`start` moves the checkout only the way `git pull` on `main` would: forward, to the tag of the
release, from the official repository. It leaves a checkout alone whose tracked files were changed, or
that holds a file, ignored or not, where the release brings one. Then it brings the packages in line
with `uv sync`, in the environment the studio runs in, which is never made anew (a CUDA build of
PyTorch stays). If a step fails, the version of before is put back, and it is checked that it is.
Everything in `build/` stays. This runs in a thread of its own, since fetching can take minutes; the
page asks how it stands. At its end the studio starts again.
"""  # noqa: E501

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import tomllib
import urllib.request
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path

from ..editor.words import Said, say
from .confirm import Refused

log = logging.getLogger("trabec.studio")
REPO = "https://github.com/younghwan91/trabec"
LATEST = "https://api.github.com/repos/younghwan91/trabec/releases/latest"
TAG = re.compile(r"v(\d{1,4})\.(\d{1,4})\.(\d{1,4})")
ASK_S, GIT_S, SYNC_S, BACK_S = 15.0, 120.0, 1800.0, 120.0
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


class _Failed(Exception):
    """Why an update did not come about: `args[0]`, for the reader."""


class Updates:
    def __init__(self, repo: Path):
        self.repo, self.remote, self.latest = Path(repo), REPO, LATEST
        self.version = version_of(self.repo)  # of the code that runs, whatever lies there later
        self.working = False  # from the start of an update until it failed or the studio ended
        self.error: Said | None = None  # of the last one
        self._using = 0
        self._stopping = False
        self._thread: threading.Thread | None = None
        self._child: subprocess.Popen | None = None
        self._lock = threading.Lock()

    @contextmanager
    def using(self) -> Iterator[None]:
        """Around whatever needs the engine to stay as it is: refused during an update, and no
        update begins meanwhile."""
        with self._lock:
            if self.working:
                raise Refused(409, "", say("update_under_way"))
            self._using += 1
        try:
            yield
        finally:
            with self._lock:
                self._using -= 1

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

    def _call(self, command: list[str], limit: float, **env: str) -> tuple[int, str]:
        """(exit code, what it printed). In a session of its own: Ctrl+C at the terminal does not
        cut it off halfway, `stop` ends it in order."""
        child = subprocess.Popen(command, cwd=self.repo, env={**os.environ, **env}, text=True,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, start_new_session=True)  # fmt: skip
        self._child = child
        if self._stopping and limit == SYNC_S:  # `stop` came before there was a child to end
            child.terminate()
        try:
            return self._wait(child, limit)
        finally:
            self._child = None

    @staticmethod
    def _wait(child: subprocess.Popen, limit: float) -> tuple[int, str]:
        try:
            out, _ = child.communicate(timeout=limit)
        except subprocess.TimeoutExpired:
            with suppress(ProcessLookupError):
                os.killpg(child.pid, signal.SIGKILL)
            child.communicate()
            return -1, ""
        return child.returncode, out

    def _git(self, *args: str) -> tuple[int, str]:
        return self._call(["git", *args], GIT_S, GIT_TERMINAL_PROMPT="0", LC_ALL="C")

    def _uv(self) -> str | None:
        return os.environ.get("UV") or shutil.which("uv")

    def _hindrance(self) -> Said | None:
        """Why the studio leaves this checkout alone, None when it may move it."""
        try:
            no_top, top = self._git("rev-parse", "--show-toplevel")
            _, branch = self._git("symbolic-ref", "--short", "-q", "HEAD")
            no_status, changed = self._git("status", "--porcelain", "--untracked-files=no")
        except OSError:
            return say("update_no_git")
        # a copy unpacked inside another repository is not that repository
        if no_top or no_status or Path(top.strip()) != self.repo.resolve():
            return say("update_no_git")
        if branch.strip() != "main":
            return say("update_other_branch")
        if changed.strip():
            return say("update_changed_files")
        return None if self._uv() else say("update_no_uv")

    def _sync(self, torch: str, limit: float, *more: str) -> bool:
        """`--python`: without it uv deletes an environment of another Python than the one the
        checkout names, with all that was installed there, and makes a new one."""
        # an unknown build is left alone as well: better than a CPU build in the place of a CUDA one
        keep = KEEP_TORCH if "+cu" in torch or not torch else []
        command = [str(self._uv()), "sync", "--locked", "--inexact", "--extra", "studio",
                   "--python", sys.executable, *keep, *more]  # fmt: skip
        try:
            return self._call(command, limit, UV_PROJECT_ENVIRONMENT=sys.prefix)[0] == 0
        except OSError:
            return False

    def _brought(self, tag: str) -> list[Path]:
        """The files the release adds; refused when something of the user's lies there: git would
        write over a file that it ignores."""
        code, names = self._git("diff", "--name-only", "--no-renames", "--diff-filter=A", "-z",
                                "HEAD", tag)  # fmt: skip
        if code:
            raise _Failed(say("update_failed"))
        paths = [self.repo / name for name in names.split("\0") if name]
        for path in paths:
            above = [p for p in path.parents if self.repo in p.parents]
            if os.path.lexists(path) or any(
                p.is_symlink() or (p.exists() and not p.is_dir()) for p in above
            ):
                raise _Failed(say("update_file_in_the_way", path=str(path.relative_to(self.repo))))
        return paths

    def _put_back(self, before: str, brought: list[Path]) -> bool:
        """The checkout as it was at `before`, where no tracked file differed from it. What the files
        hold now is kept in a stash first, should somebody have changed one meanwhile."""  # noqa: E501
        try:
            who = ("-c", "user.name=trabec", "-c", "user.email=trabec@localhost")  # git wants one
            code, now = self._git(*who, "stash", "create", "trabec: a failed update")
            if code:
                return False
            if now.strip():
                self._git(*who, "stash", "store", "-m", "trabec: a failed update", now.strip())
            self._git("reset", "--hard", before)
            for path in brought:  # nothing was there before; a merge cut short leaves them behind
                path.unlink(missing_ok=True)
            at, changed = (
                self._git("rev-parse", "HEAD"),
                self._git("status", "--porcelain", "--untracked-files=no"),
            )
        except OSError:
            return False
        return at == (0, f"{before}\n") and changed == (0, "")

    def _move(self, version: str, torch: str) -> None:
        tag = f"refs/tags/v{version}"
        if self._git("fetch", "--no-tags", self.remote, f"{tag}:{tag}")[0]:
            raise _Failed(say("update_no_answer"))
        code, before = self._git("rev-parse", "HEAD")
        before = before.strip()
        if code or self._git("merge-base", "--is-ancestor", "HEAD", tag)[0]:
            raise _Failed(say("update_own_commits"))
        brought = self._brought(tag)
        if why := self._hindrance():  # fetching took a while
            raise _Failed(why)
        moved = self._git("merge", "--ff-only", "--no-overwrite-ignore", tag)[0] == 0
        if moved and not self._stopping and self._sync(torch, SYNC_S):
            return
        back = self._put_back(before, brought)
        if moved and back:  # from uv's own store: what it replaced was installed from there
            back = self._sync(torch, BACK_S, "--offline")
        if not back:
            raise _Failed(say("update_not_put_back"))
        raise _Failed(say("update_sync_failed") if moved else say("update_failed"))

    def start(self, version: object, torch: str, busy: Callable[[], bool],
              done: Callable[[], None]) -> None:  # fmt: skip
        """Begins to bring the checkout to the release `version`, the one the person was shown.
        `torch`: the build that is installed; `busy`: whether a run is under way; `done`: called
        once the new version is there."""
        if not isinstance(version, str) or _numbers(version) is None:
            raise Refused(422, "version", say("update_failed"))
        if (_numbers(version) or ()) <= (_numbers(self.version) or ()):
            raise Refused(409, "version", say("update_not_newer"))
        with self._lock:
            if self.working:
                raise Refused(409, "", say("update_under_way"))
            if self._using or busy():
                raise Refused(409, "", say("update_while_running"))
            self.working, self.error = True, None
        why = self._hindrance()
        if why:
            self.working = False
            raise Refused(409, "", why)

        def work() -> None:
            try:
                self._move(version, torch)
            except _Failed as err:
                self.error = err.args[0]
            except Exception:
                log.exception("the update to %s", version)
                self.error = say("update_not_put_back")
            if self.error is None:
                done()
            else:
                self.working = False

        self._thread = threading.Thread(target=work, name="update")
        self._thread.start()

    def stop(self) -> None:
        """At the end of the studio: an update under way is given up and the old version put back,
        before another studio may take this checkout."""
        self._stopping = True
        thread, child = self._thread, self._child
        if thread is None or not thread.is_alive():
            return
        if child is not None and Path(str(child.args[0])).name != "git":  # git is quick
            with suppress(ProcessLookupError):
                os.killpg(child.pid, signal.SIGTERM)
        thread.join()
