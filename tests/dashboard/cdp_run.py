"""Runs tests/dashboard/editor_cdp.mjs (or `driver`) so that nothing it starts outlives the call.

The driver runs in its own session (`start_new_session`): node leads a new process group, and
Chromium, which it spawns without `detached`, is in that group with every one of its children.
The driver ends itself: a browser not ready within `CDP_STARTUP_MS` (STARTUP_S) exits 4 ("Chromium
did not start", with the phase and Chromium's stderr), and a run still going `CDP_DEADLINE_MS`
after the page was ready (timeout - DEADLINE_MARGIN_S - STARTUP_S by default) exits 3; both kill
Chromium and remove its profile. Should that not happen (node itself stuck, or killed), the
timeout here still ends it; and whichever way the call ends, a `finally` kills the whole group
(`killpg`, only the group this call started) and removes the profile folder, which this side made
and handed over as `CDP_PROFILE`.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, wait
from pathlib import Path

from tests.dashboard.studio import procs

DRIVER = Path(__file__).with_name("editor_cdp.mjs")
TIMEOUT_S = 300.0
DEADLINE_MARGIN_S = 30.0  # the driver ends itself at least this long before the timeout
STARTUP_S = 60.0  # how long Chromium may take to be ready (a cold runner builds its font cache)
NOT_STARTED = 4  # the driver's exit code when Chromium did not start


def _stat(pid: int) -> tuple[str, int, str] | None:
    """(state, process group, start time) of `pid`, or None when it is gone: from /proc, on a Mac
    from `ps`."""
    if sys.platform == "darwin":
        return procs.table().get(pid)
    try:
        text = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return None
    fields = text.rsplit(")", 1)[1].split()  # after "pid (comm)": state is field 3
    return fields[0], int(fields[2]), fields[19]


def group(pgid: int) -> dict[int, str]:
    """{pid: start time} of the live (not zombie) processes in process group `pgid`."""
    if sys.platform == "darwin":
        return {p: t for p, (state, of, t) in procs.table().items() if of == pgid and state != "Z"}
    out = {}
    for entry in os.scandir("/proc"):
        if entry.name.isdigit():
            st = _stat(int(entry.name))
            if st and st[1] == pgid and st[0] != "Z":
                out[int(entry.name)] = st[2]
    return out


def alive(pids: dict[int, str]) -> list[int]:
    """Those of `pids` ({pid: start time}) still running: same pid, same start, not a zombie."""
    return [p for p, t in pids.items() if (st := _stat(p)) and st[0] != "Z" and st[2] == t]


class Driver:
    """One driver run. `startup_s` and `deadline_s` (default: what is left of the timeout after
    DEADLINE_MARGIN_S and `startup_s`) are the driver's own two clocks."""

    def __init__(self, args: list[str], env: dict | None = None, *, timeout: float = TIMEOUT_S,
                 deadline_s: float | None = None, startup_s: float = STARTUP_S,
                 driver: Path = DRIVER):  # fmt: skip
        self.timeout = timeout
        if deadline_s is None:
            deadline_s = timeout - DEADLINE_MARGIN_S - startup_s
        if deadline_s <= 0:
            raise ValueError(f"timeout {timeout} s leaves no deadline after start-up {startup_s} s")
        self.profile = Path(tempfile.mkdtemp(prefix="trabec-cdp-"))
        env = {**(os.environ if env is None else env), "CDP_PROFILE": str(self.profile),
               "CDP_STARTUP_MS": str(int(startup_s * 1000)),
               "CDP_DEADLINE_MS": str(int(deadline_s * 1000))}  # fmt: skip
        self.proc = subprocess.Popen(
            ["node", str(driver), *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, env=env, start_new_session=True,
        )  # fmt: skip
        self.pgid = self.proc.pid  # the session's leader leads its group too

    def __enter__(self) -> Driver:
        return self

    def __exit__(self, *exc) -> None:
        self.stop()

    def finish(self) -> subprocess.CompletedProcess:
        """Waits for the driver (at most `timeout`); the group is stopped either way. The driver is
        reaped only after that (`stop`), so its end is seen by its output's, then by its state."""
        end = time.monotonic() + self.timeout
        try:
            with ThreadPoolExecutor(2) as pool:
                said = [pool.submit(pipe.read) for pipe in (self.proc.stdout, self.proc.stderr)]
                late = bool(wait(said, self.timeout).not_done)
                while not late and procs.state(self.proc.pid) != "Z":
                    time.sleep(0.05)
                    late = time.monotonic() >= end
                self.stop()  # ends a read that still waits
                out, err = (s.result() for s in said)
        finally:
            self.stop()
        if late:
            err += f"\n(cdp_run: past its {self.timeout:g} s timeout; the group was killed)"
        return subprocess.CompletedProcess(self.proc.args, self.proc.returncode, out, err)

    def stop(self) -> None:
        """Kill everything left in the driver's group, wait for it to go, remove the profile. A
        driver that was reaped is signalled no more: its number may be another group's by now."""
        if self.proc.returncode is None:  # not poll(), which would reap it
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(self.pgid, signal.SIGKILL)
            t0 = time.monotonic()
            while group(self.pgid) and time.monotonic() - t0 < 10:
                time.sleep(0.05)
            with contextlib.suppress(subprocess.TimeoutExpired):
                self.proc.wait(5)
        shutil.rmtree(self.profile, ignore_errors=True)


def run_driver(args: list[str], env: dict | None = None, *, timeout: float = TIMEOUT_S,
               deadline_s: float | None = None,
               startup_s: float = STARTUP_S,
               driver: Path = DRIVER) -> subprocess.CompletedProcess:  # fmt: skip
    """`node <driver> <args>` with nothing left behind (see the module docstring)."""
    with Driver(args, env, timeout=timeout, deadline_s=deadline_s, startup_s=startup_s,
                driver=driver) as d:  # fmt: skip
        return d.finish()
