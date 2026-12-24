"""What the dashboard may cost, as counts (rules of round 9: a time is measured, never asserted).

The real server runs over a small made-up lab (tools/dashboard_shots.made_up_site, editor off) and a
real browser visits it (budgets_cdp.mjs). The server's side counts every answer, its bytes as sent
(head and body) and every file of the lab it opens; the page's side counts nodes, listeners and
graphics contexts. The page lives by a clock that only the driver moves, so how busy the machine is
changes how long this takes and none of the numbers.

Each number of BUDGETS stands a little above what is reached. A change that passes one either has
a reason worth writing here beside a new number, or made the page heavier by mistake."""

import contextlib
import importlib.util
import json
import os
import shutil
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

pytest.importorskip("starlette")
pytest.importorskip("uvicorn")

from tests.dashboard.cdp_run import run_driver  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "dashboard_shots", ROOT / "tools" / "dashboard_shots.py"
)
shots = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(shots)
CHROME = shots.find_chrome()
pytestmark = [
    pytest.mark.skipif(CHROME is None, reason="needs Chromium (TRABEC_CHROMIUM)"),
    pytest.mark.skipif(shutil.which("node") is None, reason="needs node (drives Chromium)"),
]
DRIVER = Path(__file__).with_name("budgets_cdp.mjs")
KB = 1000

# name: (the most it may be, why it is worth holding)
BUDGETS = {
    "first visit, bytes": (1_900 * KB, "3.7 s on a phone's link when it was 4 MB, half of it type"),
    "first visit, requests": (45, "each costs a phone a turn of 80 ms, some of them one by one"),
    "second visit, bytes": (20 * KB, "nothing changed since: only the question whether it did"),
    "second visit, requests": (45, "each is a question that the reader waits for"),
    "30 s, nothing changed, bytes": (5 * KB, "925 MB a day went to a page left open"),
    "30 s, one run changed, bytes": (60 * KB, "what changed, compressed, and nothing beside it"),
    "30 s, nothing changed, files opened": (0, "the host read the whole lab again, all day"),
    "30 s, one run changed, files opened": (8, "the changed file, by each source that reads it"),
    "hidden for ten minutes, requests": (4, "a forgotten tab asks for what its title shows"),
    "hidden for ten minutes, bytes": (200 * KB, "20 kB a minute"),
    "refresh with nothing changed, nodes touched": (60, "what is not drawn again cannot flicker"),
    "first 3D view, bytes": (900 * KB, "3.5 s between the press and the shape on a phone's link"),
    "20 openings of a layer, nodes left": (0, "a page stays open for days"),
    "20 openings of a layer, listeners left": (0, "each answers every key and click once more"),
    "graphics contexts": (1, "a browser takes the oldest away when there are too many"),
}


# ---- the server that counts ----------------------------------------------------------------------
class Counted:
    """The app with a tally per phase: answers [(path, status, bytes)] and the files of `lab`
    opened. `/__phase/<name>` starts the next one, after running `acts[name]`."""

    def __init__(self, app, lab: Path, acts: dict):
        self.app, self.lab, self.acts = app, str(lab), acts
        self.phase, self.answers, self.opened = "", {}, {}

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope["path"]
        if path.startswith("/__phase/"):
            name = path.removeprefix("/__phase/")
            self.acts.get(name, lambda: None)()
            self.answers[name], self.opened[name] = [], []
            self.phase = name
            await send({"type": "http.response.start", "status": 204, "headers": []})
            return await send({"type": "http.response.body", "body": b""})
        mine, got = self.phase, {"status": 0, "bytes": 0}

        async def tally(message):
            if message["type"] == "http.response.start":
                got["status"] = message["status"]
                got["bytes"] += sum(len(k) + len(v) + 4 for k, v in message.get("headers", ()))
            else:
                got["bytes"] += len(message.get("body", b""))
            await send(message)

        await self.app(scope, receive, tally)
        self.answers.setdefault(mine, []).append((path, got["status"], got["bytes"]))

    def heard(self, event: str, args: tuple) -> None:
        if event == "open" and isinstance(args[0], str | bytes | os.PathLike):
            path = os.fsdecode(args[0])
            if path.startswith(self.lab) and self.phase in self.opened:
                self.opened[self.phase].append(path)


LISTENING: list[Counted] = []  # an audit hook stays for good: it only hears while a test counts


def _hook(event, args):
    for c in LISTENING:
        c.heard(event, args)


@contextlib.contextmanager
def served(lab: Path, acts: dict | None = None):
    """(base url, Counted) of the real app over `lab`; every request scans anew (no stored answer
    hides a second scan)."""
    import uvicorn

    from dashboard.__main__ import bind
    from dashboard.app import build
    from dashboard.config import parse
    from dashboard.prs import PrCache
    from dashboard.service import Service

    config = parse({
        "paths": {"roots": [str(lab / "site")], "state": str(lab / "state.json"),
                  "ledger": [str(lab / "site/docs/ledger.md")]},
        "runs": {"scan_ttl_seconds": 0},
    })  # fmt: skip
    app = Counted(build(Service(config, prs=PrCache(None, runner=lambda a: "[]"))), lab, acts or {})
    sock = bind(0)
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", proxy_headers=False))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    LISTENING.append(app)
    try:
        yield f"http://127.0.0.1:{sock.getsockname()[1]}", app
    finally:
        LISTENING.remove(app)
        server.should_exit = True
        thread.join(10)
        sock.close()


def made_lab(at: Path) -> Path:
    """The made-up site, two days old: no run of it goes from "going on" to "silent" meanwhile."""
    shots.made_up_site(at)
    then = time.time() - 2 * 86400
    for p in at.rglob("*"):
        if p.is_file():
            os.utime(p, (then, then))
    return at.resolve()


def _drive(what: str, base: str) -> dict:
    run = run_driver([CHROME, what, base], timeout=300, driver=DRIVER)
    try:
        got = json.loads(run.stdout)
    except ValueError:
        got = {"error": f"no answer (exit {run.returncode}): {run.stderr[-2000:]}"}
    assert not got["error"], got["error"]
    assert got["broken"] == [], got["broken"]
    return got


@pytest.fixture(scope="module")
def counted(tmp_path_factory):
    lab, other = (made_lab(tmp_path_factory.mktemp(n)) for n in ("lab", "layers"))
    history = lab / "site/build/modal/t8r5-drone-h6-gpu-20261220T150126Z/case-00/run/history.json"

    def one_more_step():
        rows = json.loads(history.read_text())
        rows.append({**rows[-1], "iteration": rows[-1]["iteration"] + 1})
        history.write_text(json.dumps(rows))

    if not any(h is _hook for h in getattr(sys, "_trabec_hooks", [])):
        sys.addaudithook(_hook)
        sys._trabec_hooks = [_hook]
    with served(lab, {"changed": one_more_step}) as (base, app), served(other) as (base2, _):
        with ThreadPoolExecutor(2) as pool:
            wire, layers = pool.submit(_drive, "wire", base), pool.submit(_drive, "layers", base2)
            wire, layers = wire.result(), layers.result()
    assert wire["changed"], "the changed run never reached the page"
    return {"wire": wire, "layers": layers, "answers": app.answers, "opened": app.opened}


def reached(counted: dict) -> dict[str, tuple[int, object]]:
    """{name of a budget: (its number, what it is made of)}."""
    answers, opened = counted["answers"], counted["opened"]
    size = lambda k: sum(b for *_, b in answers[k])  # noqa: E731
    most = lambda k: sorted(answers[k], key=lambda a: -a[2])[:12]  # noqa: E731
    left = counted["layers"]["left"]
    nodes = counted["wire"]["nodes"]
    return {
        "first visit, bytes": (size("first"), most("first")),
        "first visit, requests": (len(answers["first"]), answers["first"]),
        "second visit, bytes": (size("second"), most("second")),
        "second visit, requests": (len(answers["second"]), answers["second"]),
        "30 s, nothing changed, bytes": (size("same"), most("same")),
        "30 s, one run changed, bytes": (size("changed"), most("changed")),
        "30 s, nothing changed, files opened": (len(opened["same"]), opened["same"]),
        "30 s, one run changed, files opened": (len(opened["changed"]), opened["changed"]),
        "hidden for ten minutes, requests": (len(answers["hidden"]), answers["hidden"][:20]),
        "hidden for ten minutes, bytes": (size("hidden"), most("hidden")),
        "refresh with nothing changed, nodes touched": (max(nodes.values()), nodes),
        "first 3D view, bytes": (size("shape"), most("shape")),
        "20 openings of a layer, nodes left": (max(x["nodes"] for x in left.values()), left),
        "20 openings of a layer, listeners left": (max(x["listeners"] for x in left.values()),
                                                   left),
        "graphics contexts": (counted["layers"]["contexts"], ""),
    }  # fmt: skip


@pytest.mark.parametrize("name", BUDGETS)
def test_the_budget_holds(counted, name):
    most, why = BUDGETS[name]
    value, parts = reached(counted)[name]
    print(f"BUDGET {name}: {value} of {most}")
    assert value <= most, f"{name}: {value}, budget {most} ({why}); made of: {parts}"


def test_a_page_that_is_looked_at_again_asks_for_everything_at_once(counted):
    asked = {path for path, *_ in counted["answers"]["back"]}
    assert {f"/api/{k}" for k in shots.API if k != "live"} <= asked, asked


def test_nothing_of_the_3d_library_comes_before_it_is_asked_for(counted):
    before = [p for k, got in counted["answers"].items() if k != "shape" for p, *_ in got]
    assert not [p for p in before if "/three" in p or p.endswith("viewer3d.js")]
    assert any("/three" in p for p, *_ in counted["answers"]["shape"])
