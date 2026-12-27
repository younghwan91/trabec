"""The CDP driver leaves nothing behind when a page hangs (tests/dashboard/cdp_run.py): neither
its own deadline nor the caller's timeout may leave a Chromium process or its profile folder.
The driver's `hang` scenario makes a page call that never returns. Only the processes of the
group each test started are looked at (/proc), never anything else on the machine."""

import importlib.util
import json
import shutil
import sys
import time
from pathlib import Path

import pytest

from tests.dashboard.cdp_run import NOT_STARTED, Driver, alive, group

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("viewer_shot", ROOT / "tools" / "viewer_shot.py")
shot = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(shot)
CHROME = shot.find_chrome()
pytestmark = [
    pytest.mark.skipif(CHROME is None, reason="needs Chromium (TRABEC_CHROMIUM)"),
    pytest.mark.skipif(shutil.which("node") is None, reason="needs node"),
    pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc"),
]


def _seen(out: str) -> dict:
    try:
        return json.loads(out)
    except ValueError:
        return {"unparsed": out}


def _skip_if_not_started(d: Driver) -> None:
    """Skip, with Chromium's own words, when the browser cannot launch on this machine: the driver
    ended with NOT_STARTED while Chromium had not yet opened its DevTools port (it exited, or never
    listened). A stall after that (the target list, the socket, the first commands) is a failure,
    reported with the phase and timings, not a skip."""
    if d.proc.poll() == NOT_STARTED:
        out = d.proc.stdout.read()
        seen = _seen(out)
        if seen.get("phase") in ("launch", "port"):
            pytest.skip(f"Chromium cannot launch here: {seen.get('error')}; "
                        f"its stderr ends: {seen.get('chromeLog', '')[-600:]!r}")  # fmt: skip
        pytest.fail(f"the driver could not start the page: {seen!r}; its stderr: "
                    f"{d.proc.stderr.read()!r}")  # fmt: skip


def _chromium(d: Driver, timeout: float = 60) -> dict[int, int]:
    """{pid: start time} of the Chromium processes in the driver's group, once the browser is up
    with its children (the driver itself excluded)."""
    t0 = time.monotonic()
    seen: dict[int, int] = {}
    while time.monotonic() - t0 < timeout:
        seen = {p: t for p, t in group(d.pgid).items() if p != d.proc.pid}
        if len(seen) >= 2:  # the browser and at least one child (zygote, renderer, gpu)
            break
        _skip_if_not_started(d)
        time.sleep(0.05)
    assert seen, "Chromium never appeared in the driver's group"
    return seen


def _gone(pids: dict[int, int], timeout: float = 60) -> list[int]:
    t0 = time.monotonic()
    while (left := alive(pids)) and time.monotonic() - t0 < timeout:
        time.sleep(0.05)
    return left


def test_the_drivers_deadline_ends_a_hung_page():
    """The driver's own deadline (3 s after the page is ready; Chromium's start-up has its own
    clock, so a slow cold start does not eat it): it kills Chromium, removes the profile, reports
    what it saw and exits 3, with nothing left in its group. A Chromium that cannot start here
    skips the test with its reason. All of it is looked at after the end: by the time this process
    gets to look, a driver with 3 s to live may be gone."""
    with Driver([CHROME, "about:blank", "hang"], timeout=120, deadline_s=3, startup_s=60) as d:
        rc = d.proc.wait(150)  # the driver ends by itself: nothing here kills it
        _skip_if_not_started(d)
        out, err = d.proc.stdout.read(), d.proc.stderr.read()
        seen = _seen(out)
        why = f"exit {rc}; what the driver saw: {seen!r}; its stderr: {err!r}"
        assert rc == 3, why
        assert seen["steps"].get("hanging") is True, why
        assert seen.get("phase") == "ready" and "deadline" in seen.get("error", ""), why
        assert _gone(group(d.pgid)) == [], why  # "ready": Chromium ran, and in this group
        assert not d.profile.exists(), why  # removed by the driver itself


# A browser that never opens its port, and whose child still writes to the profile for a moment
# after the browser is killed, as Chromium's own children do.
LATE_CHILD = """#!{python}
import os, sys, time
from pathlib import Path
profile = next(Path(a.split("=", 1)[1]) for a in sys.argv if a.startswith("--user-data-dir="))
browser = os.getpid()
if os.fork():
    time.sleep(60)
    os._exit(0)
end, i = time.monotonic() + 60, 0
while time.monotonic() < end:
    if os.getppid() != browser:
        end, browser = min(end, time.monotonic() + 0.5), os.getppid()
    (profile / "Default").mkdir(parents=True, exist_ok=True)
    (profile / "Default" / str(i)).touch()
    i += 1
    time.sleep(0.001)
"""


def test_the_profile_goes_after_the_browsers_last_process(tmp_path):
    """The driver removes the profile once every process of the browser is gone, not only the first:
    one that still writes there makes the removal fail, or the folder come back."""
    browser = tmp_path / "browser"
    browser.write_text(LATE_CHILD.format(python=sys.executable))
    browser.chmod(0o755)
    with Driver([str(browser), "about:blank", "hang"], timeout=60, deadline_s=1, startup_s=2) as d:
        rc = d.proc.wait(60)
        why = f"exit {rc}; stdout: {d.proc.stdout.read()!r}; stderr: {d.proc.stderr.read()!r}"
        assert rc == NOT_STARTED, why
        assert group(d.pgid) == {}, why
        assert not d.profile.exists(), why


def test_the_callers_timeout_ends_a_stuck_driver():
    """A driver past the caller's timeout (its own clocks set later, as if it were stuck): the
    caller kills the whole group and removes the profile folder."""
    d = Driver([CHROME, "about:blank", "hang"], timeout=4, deadline_s=120)
    chromium = _chromium(d)
    run = d.finish()
    # ended by the caller's kill ("timeout" in what it adds), not by the driver's own (late) clocks
    assert run.returncode != 0 and "timeout" in run.stderr, run
    assert _gone(chromium) == [] and d.proc.poll() is not None
    assert not d.profile.exists()
    assert group(d.pgid) == {}
