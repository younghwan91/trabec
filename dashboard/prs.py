"""Pull requests via `gh pr list --json`, cached (default 60 s) and failing soft.

The only subprocess the dashboard runs: a fixed, read-only argument list (no shell, no request
data in it). When gh is missing, unauthenticated or slow, the section is empty with the error,
and the last good list is not shown as current.
"""

from __future__ import annotations

import json
import subprocess
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime

FIELDS = "number,title,state,isDraft,headRefName,baseRefName,url,updatedAt,mergedAt,author"
TIMEOUT_S = 15


def gh_args(repo: str | None, limit: int) -> list[str]:
    args = ["gh", "pr", "list", "--state", "all", "--limit", str(int(limit)), "--json", FIELDS]
    if repo:
        args += ["--repo", repo]
    return args


def _run_gh(args: list[str]) -> str:
    done = subprocess.run(
        args,
        capture_output=True,
        text=True,
        timeout=TIMEOUT_S,
        check=False,
        stdin=subprocess.DEVNULL,
    )
    if done.returncode != 0:
        raise RuntimeError((done.stderr or done.stdout).strip()[:300] or f"exit {done.returncode}")
    return done.stdout


def parse(raw: str) -> list[dict]:
    items = json.loads(raw)
    if not isinstance(items, list):
        raise ValueError("gh output is not a list")
    out = []
    for p in items:
        if not isinstance(p, dict):
            continue
        author = p.get("author") if isinstance(p.get("author"), dict) else {}
        state = p.get("state")
        out.append(
            {
                "number": p.get("number"),
                "title": p.get("title"),
                "state": "draft" if p.get("isDraft") and state == "OPEN" else str(state).lower(),
                "head": p.get("headRefName"),
                "base": p.get("baseRefName"),
                "url": p.get("url"),
                "updated_at": p.get("updatedAt"),
                "merged_at": p.get("mergedAt"),
                "author": author.get("login"),
            }
        )
    return out


class PrCache:
    """`get()` returns {ok, prs, error, fetched_at, cached}; gh runs at most once per ttl, which
    `clock` measures: one that nobody can set back (time.monotonic)."""

    def __init__(
        self,
        repo: str | None,
        limit: int = 30,
        ttl: float = 60.0,
        runner: Callable[[list[str]], str] = _run_gh,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.args = gh_args(repo, limit)
        self.ttl, self.runner, self.clock = ttl, runner, clock
        self._at: float | None = None
        self._value: dict | None = None
        self._lock = threading.Lock()

    def get(self) -> dict:
        with self._lock:
            return self._get()

    def _get(self) -> dict:
        now = self.clock()
        if self._value is not None and self._at is not None and now - self._at < self.ttl:
            return {**self._value, "cached": True}
        try:
            value = {"ok": True, "prs": parse(self.runner(self.args)), "error": None}
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as err:
            value = {"ok": False, "prs": None, "error": f"{type(err).__name__}: {err}"}
        value["fetched_at"] = datetime.now(UTC).isoformat()
        self._at, self._value = now, value
        return {**value, "cached": False}
