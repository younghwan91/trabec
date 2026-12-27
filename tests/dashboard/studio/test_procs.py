"""The helpers of the browser tests on both systems: on Linux the Mac's way is tried too, since the
`ps` there takes the same arguments."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from tests.dashboard import cdp_run
from tests.dashboard.studio import procs
from tests.dashboard.studio.page_server import ROOT
from tests.dashboard.studio.test_processes import process

sys.path.insert(0, str(ROOT / "tools"))
import viewer_shot  # noqa: E402

FAMILY = ("import subprocess, sys, time\n"
          "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
          "print('up', flush=True); time.sleep(60)")  # fmt: skip


@pytest.fixture(params=dict.fromkeys((sys.platform, "darwin")))
def system(request, monkeypatch):
    if request.param != sys.platform:  # a Mac has no /proc
        scandir, read = os.scandir, Path.read_text

        def no_proc(real):
            def look(path, *args, **kwargs):
                if str(path).startswith("/proc"):
                    raise FileNotFoundError(path)
                return real(path, *args, **kwargs)

            return look

        monkeypatch.setattr(os, "scandir", no_proc(scandir))
        monkeypatch.setattr(Path, "read_text", no_proc(read))
    monkeypatch.setattr(sys, "platform", request.param)
    return request.param


def until(true) -> None:
    end = time.monotonic() + 30
    while not true():
        assert time.monotonic() < end
        time.sleep(0.02)


def test_a_group_is_its_live_processes(system):
    with process(code=FAMILY) as (proc, _):
        until(lambda: len(cdp_run.group(proc.pid)) == 2)
        seen = cdp_run.group(proc.pid)
        assert proc.pid in seen and sorted(cdp_run.alive(seen)) == sorted(seen)
        proc.kill()
        until(lambda: procs.state(proc.pid) == "Z")
        (child,) = cdp_run.group(proc.pid)  # a zombie is not in it
        assert child != proc.pid and cdp_run.alive(seen) == [child]
        os.killpg(proc.pid, signal.SIGKILL)
        until(lambda: cdp_run.group(proc.pid) == {})
        assert cdp_run.alive(seen) == []


def test_a_number_given_to_another_process_is_not_the_one_that_was_seen(system):
    with process() as (proc, _):
        assert cdp_run.alive({proc.pid: "another start"}) == []


def test_a_driver_that_was_ended_leaves_no_process_and_no_profile(system, tmp_path):
    """As `run_driver` ends one that is stuck, without a browser."""
    stuck = tmp_path / "stuck.mjs"
    stuck.write_text("console.log(process.pid); setInterval(() => {}, 1000);")
    with cdp_run.Driver([], timeout=60, deadline_s=20, startup_s=5, driver=stuck) as d:
        assert int(d.proc.stdout.readline()) == d.pgid
        assert list(cdp_run.group(d.pgid)) == [d.pgid]
    assert d.proc.returncode == -signal.SIGKILL and not d.profile.exists()
    assert cdp_run.group(d.pgid) == {}


LEAVES = """import { spawn } from "node:child_process";
spawn("sleep", ["60"], { stdio: "ignore" });
console.log("said"); console.error("told"); process.exitCode = 3;
setTimeout(() => process.exit(), 200);"""


@pytest.mark.parametrize("code, returned", [
    (LEAVES, 3), ("console.log('said'); setInterval(() => {}, 1000);", -signal.SIGKILL),
], ids=["ends", "stuck"])  # fmt: skip
def test_a_driver_that_was_waited_for_is_signalled_no_more(
    system, monkeypatch, tmp_path, code, returned
):
    """Its number may be another group's by then. What it left in its own is killed before."""
    driver, real, waited = tmp_path / "driver.mjs", os.killpg, []
    driver.write_text(code)
    with cdp_run.Driver([], timeout=4, deadline_s=2, startup_s=1, driver=driver) as d:

        def killpg(pgid, sig):
            waited.append(d.proc.returncode is not None)
            real(pgid, sig)

        monkeypatch.setattr(os, "killpg", killpg)
        run = d.finish()
        d.stop()
    assert (run.returncode, run.stdout) == (returned, "said\n")
    assert ("told" if returned == 3 else "timeout") in run.stderr
    assert waited == [False] and cdp_run.group(d.pgid) == {} and not d.profile.exists()


def test_a_failed_ps_is_no_empty_group(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    failed = subprocess.CompletedProcess([], 1, "", "ps: no")
    monkeypatch.setattr(procs.subprocess, "run", lambda *_, **__: failed)
    with pytest.raises(AssertionError):
        cdp_run.group(7)


def test_a_macs_browser_is_found_in_its_applications(monkeypatch, tmp_path):
    chrome = tmp_path / "Google Chrome.app/Contents/MacOS/Google Chrome"
    monkeypatch.delenv("TRABEC_CHROMIUM", raising=False)
    monkeypatch.setattr(viewer_shot.shutil, "which", lambda name: None)
    monkeypatch.setattr(viewer_shot, "PLAYWRIGHT", ())
    monkeypatch.setattr(viewer_shot, "MAC", (str(chrome),))
    assert viewer_shot.find_chrome() is None
    chrome.parent.mkdir(parents=True)
    chrome.touch()
    assert viewer_shot.find_chrome() == str(chrome)
