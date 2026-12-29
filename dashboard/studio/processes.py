"""What the system says about running processes, on Linux and macOS: who runs, with which command
line, in which process group. A zombie (it has exited, and its parent has not asked how) runs
nothing: it has no command line and no group here. An answer that could not be had is an OSError,
never "gone": a run whose engine still works must not be taken for one that ended.

Linux answers in /proc. macOS has none: `ps` tells the processes, groups and states, and the kernel
(sysctl KERN_PROCARGS2) the arguments one by one, which `ps` joins with spaces.
"""

from __future__ import annotations

import ctypes
import errno
import functools
import os
import re
import struct
import subprocess
import sys
import time
from pathlib import Path

# ---- Linux -----------------------------------------------------------------------------------


# gone (also in the middle of the read), or somebody else's
_NOTHING = (FileNotFoundError, ProcessLookupError, PermissionError)


def _proc_pids() -> list[int]:
    return [int(e.name) for e in os.scandir("/proc") if e.name.isdigit()]


def _proc_cmdline(pid: int) -> list[str]:
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except _NOTHING:
        return []
    return [os.fsdecode(a) for a in raw.split(b"\0")[:-1]]


def _proc_live_group(pid: int) -> int | None:
    try:
        stat = Path(f"/proc/{pid}/stat").read_bytes()
    except _NOTHING:
        return None
    state, _ppid, pgrp = stat[stat.rindex(b")") + 1 :].split()[:3]  # the name may hold spaces
    return None if state in (b"Z", b"X") else int(pgrp)


def _proc_group_alive(pgid: int) -> bool:
    return any(_proc_live_group(pid) == pgid for pid in _proc_pids())


# ---- macOS -----------------------------------------------------------------------------------

RETRY_S = 0.05
CTL_KERN, KERN_ARGMAX, KERN_PROCARGS2 = 1, 8, 49  # <sys/sysctl.h>
FRAMEWORK_PYTHON = re.compile(r"(.*/(PythonT?)\.framework/Versions/[^/]+)/bin/python[^/]*")


def _table(text: str) -> dict[int, int | None]:
    """{pid: its process group, None for a zombie} from ps's columns pid, pgid and stat."""
    rows = (line.split() for line in text.splitlines())
    return {int(pid): None if state[0] == "Z" else int(pgid) for pid, pgid, state in rows}


def _ps(*which: str) -> dict[int, int | None]:
    # one -o for each column: an "=" makes the rest of its argument the header. A process group of
    # its own, so that a Ctrl+C in the studio's terminal does not end it
    done = subprocess.run(
        ["/bin/ps", *which, "-o", "pid=", "-o", "pgid=", "-o", "stat="],
        stdin=subprocess.DEVNULL, capture_output=True, text=True, process_group=0,
    )  # fmt: skip
    if done.returncode == 1 and which[0] == "-p" and not (done.stdout or done.stderr):
        return {}  # there is no such process
    if done.returncode or not done.stdout.strip():
        raise OSError(f"ps failed ({done.returncode}): {done.stderr.strip()}")
    return _table(done.stdout)


def _mac_pids() -> list[int]:
    return list(_ps("-ax"))


def _mac_live_group(pid: int) -> int | None:
    return _ps("-p", str(pid)).get(pid)


def _mac_group_alive(pgid: int) -> bool:
    """Signal 0 finds the live processes of a group; there is none (ESRCH) once all are gone. It is
    refused (EPERM) when only zombies are left, and also when none of them may be signalled: `ps`
    tells which."""
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return pgid in _ps("-ax").values()
    return True


@functools.cache
def _sysctl():
    call = ctypes.CDLL(None, use_errno=True).sysctl
    call.argtypes = [ctypes.POINTER(ctypes.c_int), ctypes.c_uint, ctypes.c_void_p,
                     ctypes.POINTER(ctypes.c_size_t), ctypes.c_void_p, ctypes.c_size_t]  # fmt: skip
    call.restype = ctypes.c_int
    return call


def _kernel(size: int, *name: int) -> bytes:
    """At most `size` bytes of the kernel's value `name`; an OSError when it gives none."""
    value, length = ctypes.create_string_buffer(size), ctypes.c_size_t(size)
    mib = (ctypes.c_int * len(name))(*name)
    if _sysctl()(mib, len(name), value, ctypes.byref(length), None, 0):
        raise OSError(ctypes.get_errno(), f"sysctl {name} failed")
    return value.raw[: length.value]


@functools.cache
def _argmax() -> int:
    return struct.unpack("=i", _kernel(4, CTL_KERN, KERN_ARGMAX))[0]


def _arguments(data: bytes) -> list[str]:
    """The arguments in a KERN_PROCARGS2 value: their number, the program's path, zeros, then each
    argument with a zero after it (and the environment, which is left alone). [] when they are not
    all there."""
    if len(data) < 4:
        return []
    (argc,) = struct.unpack_from("=i", data)
    _path, _, rest = data[4:].partition(b"\0")
    args = rest.lstrip(b"\0").split(b"\0", max(argc, 0))
    if argc < 1 or len(args) <= argc:  # the last piece is what follows the last zero
        return []
    return [os.fsdecode(a) for a in args[:argc]]


def _mac_cmdline(pid: int) -> list[str]:
    size, tries = _argmax(), 3
    while True:
        try:
            return _arguments(_kernel(size, CTL_KERN, KERN_PROCARGS2, pid))
        except OSError as err:
            if err.errno in (errno.EINVAL, errno.ESRCH, errno.EPERM):
                return []  # gone, a zombie, or somebody else's
            tries -= 1
            if not tries:
                raise
        time.sleep(RETRY_S)  # a process that is just ending may not be readable, and is gone soon


def _framework_program(python: str) -> str | None:
    """The program a framework build of Python (Homebrew's, python.org's) starts itself again as,
    for the interpreter at `python`, a venv's too; None for any other interpreter."""
    found = FRAMEWORK_PYTHON.fullmatch(os.path.realpath(python))
    if not found:
        return None
    inside, name = found.groups()
    return os.path.realpath(f"{inside}/Resources/{name}.app/Contents/MacOS/{name}")


def _same_but_framework(seen: list[str], command: list[str]) -> bool:
    """Whether `seen` is `command`. A framework build puts the path of the program inside it in
    argv[0]: that is accepted for the interpreter `command` names, and nothing else may differ."""
    if seen == command:
        return True
    if not seen or not command or seen[1:] != command[1:]:
        return False
    return os.path.realpath(seen[0]) == _framework_program(command[0])


# ---- the system this runs on -----------------------------------------------------------------

_MAC = sys.platform == "darwin"


def pids() -> list[int]:
    """Every process, zombies too."""
    return _mac_pids() if _MAC else _proc_pids()


def cmdline(pid: int) -> list[str]:
    """The arguments of `pid`; [] when it is gone, a zombie or cannot be read."""
    return _mac_cmdline(pid) if _MAC else _proc_cmdline(pid)


def runs(pid: int, command: list[str]) -> bool:
    """Whether `pid` runs exactly `command`."""
    seen = cmdline(pid)
    return _same_but_framework(seen, command) if _MAC else seen == command


def live_group(pid: int) -> int | None:
    """The process group of `pid`; None when it is gone or a zombie."""
    return _mac_live_group(pid) if _MAC else _proc_live_group(pid)


def group_alive(pgid: int) -> bool:
    """Whether a process of the group is there that is not a zombie."""
    return _mac_group_alive(pgid) if _MAC else _proc_group_alive(pgid)


def signal_group(pgid: int, sig: int) -> None:
    """Send `sig` to the group: ProcessLookupError when there is none, PermissionError when it is
    refused. macOS also refuses when only zombies are left, which is no error here."""
    try:
        os.killpg(pgid, sig)
    except PermissionError:
        if not _MAC or _mac_group_alive(pgid):
            raise
