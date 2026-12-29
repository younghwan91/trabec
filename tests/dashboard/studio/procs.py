"""What the studio's tests ask the system about processes, on Linux (/proc) and macOS (`ps`). It
does not use the studio's own `processes.py`, so that one is checked against something else."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def _ps(*args: str) -> str:
    # one -o for each column: an "=" makes the rest of its argument the header
    done = subprocess.run(["/bin/ps", *args], capture_output=True, text=True, errors="replace")
    assert done.returncode == 0 or not done.stdout + done.stderr, done.stderr
    return done.stdout


def table() -> dict[int, tuple[str, int, str]]:
    """{pid: (state letter, process group, start time)} of every process, zombies too, from `ps`."""
    rows = _ps("-ax", "-o", "pid=", "-o", "pgid=", "-o", "stat=", "-o", "lstart=").splitlines()
    split = (row.split(None, 3) for row in rows)
    return {int(pid): (stat[0], int(pgid), start) for pid, pgid, stat, start in split}


def state(pid: int) -> str | None:
    """The state letter of `pid` ("Z": it has exited and nobody has waited for it yet), None when
    it is gone."""
    if sys.platform == "darwin":
        return _ps("-o", "stat=", "-p", str(pid)).strip()[:1] or None
    try:
        return Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0]
    except OSError:
        return None


def at_home(home: Path) -> dict[int, str]:
    """{pid: command line} of the live processes whose HOME is `home`."""
    mark = f"HOME={home}"
    if sys.platform == "darwin":  # -E: the environment, after the arguments
        rows = _ps("-axwwE", "-o", "pid=", "-o", "command=").splitlines()
        return {int(row.split(None, 1)[0]): row for row in rows if mark in row.split()}
    found = {}
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit():
            try:
                if os.fsencode(mark) in (entry / "environ").read_bytes().split(b"\0"):
                    said = (entry / "cmdline").read_bytes().replace(b"\0", b" ")
                    found[int(entry.name)] = os.fsdecode(said)
            except OSError:  # another user's, or gone
                continue
    return found


def naming(path: Path) -> list[int]:
    """Live processes with `path` in their command line."""
    if sys.platform == "darwin":
        rows = _ps("-axww", "-o", "pid=", "-o", "command=").splitlines()
        return [int(row.split(None, 1)[0]) for row in rows if str(path) in row]
    found = []
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit():
            try:
                if os.fsencode(path) in (entry / "cmdline").read_bytes():
                    found.append(int(entry.name))
            except OSError:
                continue
    return found
