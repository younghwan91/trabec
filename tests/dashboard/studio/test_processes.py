"""What the runner asks the system about processes (`dashboard/studio/processes.py`): real
processes on the system the tests run on, and macOS's answers as recorded text and bytes."""

from __future__ import annotations

import contextlib
import errno
import glob
import os
import signal
import struct
import subprocess
import sys
import time

import pytest

from dashboard.studio import processes
from tests.dashboard.studio import procs

# argv[0] of a process of this Python: a framework build of macOS puts its own program there
ITSELF = sys.executable
if getattr(sys, "_framework", ""):
    ITSELF = f"{sys.base_prefix}/Resources/Python.app/Contents/MacOS/Python"
SLEEP = "import sys, time; print('up', flush=True); time.sleep(60)"


@contextlib.contextmanager
def process(*args: str, python: str = sys.executable, code: str = SLEEP):
    """(process, its command) in a session of its own, once it runs its code."""
    command = [python, "-c", code, *args]
    proc = subprocess.Popen(command, stdout=subprocess.PIPE, start_new_session=True)
    try:
        assert proc.stdout.readline() == b"up\n"
        yield proc, command
    finally:
        if proc.returncode is None:  # else the test has ended it, and the number may be another's
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()
        proc.stdout.close()


def exited(proc: subprocess.Popen) -> None:
    """Kill it and wait until it is a zombie: nobody has asked for its exit code."""
    proc.kill()
    end = time.monotonic() + 30
    while procs.state(proc.pid) != "Z":
        assert time.monotonic() < end
        time.sleep(0.01)


# ---- real processes --------------------------------------------------------------------------


@pytest.mark.parametrize("args", [
    ["/a folder/with  two spaces/run", "--out"],
    ["", "an empty one before", ""],
    ["line\nbreak", "tab\t", "'quoted'", "김하늘", "\udcff"],
    ["x" * 100_000, "after a long one"],
])  # fmt: skip
def test_a_command_line_is_read_argument_by_argument(args):
    with process(*args) as (proc, command):
        assert processes.cmdline(proc.pid) == [ITSELF, *command[1:]]
        assert processes.runs(proc.pid, command)


def test_arguments_that_only_look_the_same_joined_are_another_command():
    with process("/my", "folder/run") as (proc, command):
        assert not processes.runs(proc.pid, [*command[:-2], "/my folder/run"])
        assert not processes.runs(proc.pid, command[:-1])
        assert not processes.runs(proc.pid, [*command, ""])
        assert not processes.runs(proc.pid, ["/other/python", *command[1:]])


def test_a_live_process_is_listed_with_its_group():
    with process() as (proc, _):
        assert {proc.pid, os.getpid()} <= set(processes.pids())
        assert processes.live_group(proc.pid) == proc.pid
        assert processes.live_group(os.getpid()) == os.getpgrp()
        assert processes.group_alive(proc.pid)


def test_a_zombie_runs_nothing_and_its_group_is_not_alive():
    with process() as (proc, command):
        exited(proc)
        assert processes.cmdline(proc.pid) == []
        assert not processes.runs(proc.pid, command)
        assert processes.live_group(proc.pid) is None
        assert not processes.group_alive(proc.pid)


def test_a_process_that_is_gone_is_nothing():
    with process() as (proc, command):
        proc.kill()
        proc.wait()
        assert processes.cmdline(proc.pid) == []
        assert not processes.runs(proc.pid, command)
        assert processes.live_group(proc.pid) is None
        assert not processes.group_alive(proc.pid)


def test_a_group_lives_as_long_as_a_child_of_its_dead_leader():
    code = ("import subprocess, sys, time\n"
            "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
            "print('up', flush=True); time.sleep(60)")  # fmt: skip
    with process(code=code) as (proc, _):
        exited(proc)
        assert processes.live_group(proc.pid) is None and processes.group_alive(proc.pid)
        proc.wait()
        assert processes.group_alive(proc.pid)
        os.killpg(proc.pid, signal.SIGKILL)
        end = time.monotonic() + 30
        while processes.group_alive(proc.pid):
            assert time.monotonic() < end
            time.sleep(0.01)


@pytest.mark.parametrize("ask", [
    lambda: processes._proc_cmdline(7), lambda: processes._proc_live_group(7),
    lambda: processes._proc_group_alive(7),
])  # fmt: skip
@pytest.mark.parametrize("code, gone", [
    (errno.ENOENT, True), (errno.ESRCH, True), (errno.EACCES, True), (errno.EPERM, True),
    (errno.EMFILE, False), (errno.ENFILE, False), (errno.EIO, False), (errno.ENOMEM, False),
])  # fmt: skip
def test_on_linux_only_a_process_that_is_gone_or_anothers_is_nothing(monkeypatch, ask, code, gone):
    """With no file descriptor left, say, nothing is known: an engine at work is not "gone"."""

    def fails(path):
        raise OSError(code, os.strerror(code), str(path))

    monkeypatch.setattr(processes.Path, "read_bytes", fails)
    monkeypatch.setattr(processes, "_proc_pids", lambda: [7])
    if gone:
        assert not ask()
    else:
        with pytest.raises(OSError) as err:
            ask()
        assert err.value.errno == code


FRAMEWORK_PYTHONS = (
    "/opt/homebrew/opt/python@3.*/bin/python3.*[0-9]",
    "/usr/local/opt/python@3.*/bin/python3.*[0-9]",
    "/Library/Frameworks/Python.framework/Versions/3.*/bin/python3.*[0-9]",
)


@pytest.mark.skipif(sys.platform != "darwin", reason="Python's framework builds are macOS's")
def test_a_framework_python_is_recognised_under_its_other_name():
    found = [p for pattern in FRAMEWORK_PYTHONS for p in sorted(glob.glob(pattern))]
    assert found, "no framework build of Python here: brew install python"
    with process("/a folder/run", python=found[0]) as (proc, command):
        seen = processes.cmdline(proc.pid)
        assert seen != command and seen[1:] == command[1:], seen
        assert processes.runs(proc.pid, command)
        assert not processes.runs(proc.pid, [*command[:-1], "/another folder/run"])


# ---- macOS's answers -------------------------------------------------------------------------


def test_the_table_of_ps():
    text = ("    1     1 Ss\n  345   345 S+\n  346   345 Z\n  347   345 R+\n"
            "  348   348 ?Es\n99999 99999 Us\n")  # fmt: skip
    assert processes._table(text) == {1: 1, 345: 345, 346: None, 347: 345, 348: 348, 99999: 99999}
    assert processes._table("") == {}


def _ps_says(monkeypatch, code: int, out: str = "", err: str = "") -> None:
    done = subprocess.CompletedProcess([], code, out, err)
    monkeypatch.setattr(processes.subprocess, "run", lambda *_, **__: done)


def test_only_a_silent_1_for_one_process_means_that_it_is_gone(monkeypatch):
    _ps_says(monkeypatch, 1)
    assert processes._mac_live_group(7) is None
    with pytest.raises(OSError):
        processes._mac_pids()


@pytest.mark.parametrize("said", [
    (-9,), (-9, "  7  7 S\n"), (1, "  7  7 S\n"), (1, "", "ps: no"), (2,), (0,),
])  # fmt: skip
@pytest.mark.parametrize("ask", [processes._mac_pids, lambda: processes._mac_live_group(7)])
def test_a_ps_that_failed_is_an_error(monkeypatch, said, ask):
    _ps_says(monkeypatch, *said)
    with pytest.raises(OSError):
        ask()


def _kernel_fails(monkeypatch, on: int, *codes: int) -> None:
    """The kernel refuses the value `on` with each code in turn, then with the last one."""
    left = list(codes)

    def kernel(size, *name):
        if name[1] != on:
            return struct.pack("=i", 1 << 20)
        raise OSError(left.pop(0) if len(left) > 1 else left[0], "sysctl failed")

    processes._argmax.cache_clear()
    monkeypatch.setattr(processes, "_kernel", kernel)
    monkeypatch.setattr(processes, "RETRY_S", 0.0)


@pytest.mark.parametrize("code", [errno.EINVAL, errno.ESRCH, errno.EPERM])
def test_a_process_without_arguments_to_read_runs_nothing(monkeypatch, code):
    _kernel_fails(monkeypatch, processes.KERN_PROCARGS2, code)
    assert processes._mac_cmdline(7) == []


def test_arguments_that_could_not_be_read_are_an_error(monkeypatch):
    args, size = processes.KERN_PROCARGS2, processes.KERN_ARGMAX
    for on, code in ((args, errno.ENOMEM), (args, errno.EIO), (size, errno.EINVAL)):
        _kernel_fails(monkeypatch, on, code)
        with pytest.raises(OSError):
            processes._mac_cmdline(7)


def test_a_process_that_was_just_ending_is_asked_again(monkeypatch):
    _kernel_fails(monkeypatch, processes.KERN_PROCARGS2, errno.EIO, errno.EINVAL)
    assert processes._mac_cmdline(7) == []


@pytest.mark.parametrize("table, refused", [
    ("  7  7 Z\n  8  8 S\n", False), ("  7  7 Z\n  9  7 S\n", True),
])  # fmt: skip
def test_on_a_mac_a_refused_signal_is_told_from_a_group_of_zombies(monkeypatch, table, refused):
    def killpg(pgid, sig):
        raise PermissionError(errno.EPERM, "refused")

    monkeypatch.setattr(processes.os, "killpg", killpg)
    monkeypatch.setattr(processes, "_MAC", True)
    _ps_says(monkeypatch, 0, table)
    assert processes.group_alive(7) is refused
    with pytest.raises(PermissionError) if refused else contextlib.nullcontext():
        processes.signal_group(7, signal.SIGINT)


def test_on_linux_a_refused_signal_is_an_error(monkeypatch):
    def killpg(pgid, sig):
        raise PermissionError(errno.EPERM, "refused")

    monkeypatch.setattr(processes.os, "killpg", killpg)
    monkeypatch.setattr(processes, "_MAC", False)
    with pytest.raises(PermissionError):
        processes.signal_group(7, signal.SIGINT)


def _args(argc: int, path: bytes, *strings: bytes, pad: int = 5) -> bytes:
    return struct.pack("=i", argc) + path + b"\0" * pad + b"\0".join(strings) + b"\0"


def test_the_arguments_in_the_kernels_buffer():
    path, home = b"/venv/bin/python3", b"HOME=/Users/x"
    got = processes._arguments(_args(4, path, b"python", b"-c", b"", b"/a b/run", home))
    assert got == ["python", "-c", "", "/a b/run"]  # never the environment that follows
    assert processes._arguments(_args(1, path, b"python", pad=1)) == ["python"]
    assert processes._arguments(_args(2, path, b"python", b"\xff")) == ["python", "\udcff"]


@pytest.mark.parametrize("data", [
    b"", b"\1\0", struct.pack("=i", 1), struct.pack("=i", 0) + b"/bin/x\0\0",
    _args(3, b"/bin/x", b"x", b"y"), _args(2, b"/bin/x", b"x", b"cut of")[:-1],
])  # fmt: skip
def test_a_buffer_without_all_arguments_is_no_command(data):
    assert processes._arguments(data) == []


@pytest.fixture
def pythons(tmp_path):
    """Two versions of a framework build, 3.12 and 3.13, and a venv of the first."""
    for version in ("3.12", "3.13"):
        inside = tmp_path / "Python.framework/Versions" / version
        for program in ("Resources/Python.app/Contents/MacOS/Python", f"bin/python{version}"):
            (inside / program).parent.mkdir(parents=True)
            (inside / program).touch()
    (tmp_path / "opt").symlink_to(tmp_path / "Python.framework/Versions/3.12")
    (tmp_path / "venv/bin").mkdir(parents=True)
    (tmp_path / "venv/bin/python").symlink_to(tmp_path / "opt/bin/python3.12")
    (tmp_path / "venv/bin/python3").symlink_to("python")
    return tmp_path


def test_a_framework_build_may_differ_in_its_own_name_only(pythons):
    command = [f"{pythons}/venv/bin/python3", "-m", "trabec.cli", "--out", "/a b/run"]
    program = "Resources/Python.app/Contents/MacOS/Python"
    app, inside = f"{pythons}/opt/{program}", f"{pythons}/Python.framework/Versions"
    for name in (command[0], app, f"{inside}/3.12/{program}"):
        assert processes._same_but_framework([name, *command[1:]], command)
    for seen in ([app, *command[1:-1], "/a b/other"], [app, *command[1:], "x"], [app], [],
                 [f"{inside}/3.13/{program}", *command[1:]],
                 [f"{inside}/3.12/bin/python3.12", *command[1:]]):  # fmt: skip
        assert not processes._same_but_framework(seen, command)
    for other in ("/other/python", f"{inside}/3.13/bin/python3.13", "python3", ""):
        assert not processes._same_but_framework([app, *command[1:]], [other, *command[1:]])
    assert not processes._same_but_framework([app], [])
