"""`python -m dashboard.studio` as a process of its own: its port, its lock, its end. The checkout
is a folder in tmp_path, the engine a stand-in and the browser a script that writes down what it
was asked to open."""

from __future__ import annotations

import errno
import http.client
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("uvicorn")

from dashboard.studio import __main__ as main_module  # noqa: E402
from tests.dashboard.studio import procs  # noqa: E402
from tests.dashboard.studio.test_app import ENGINE, ROOT, RUN  # noqa: E402
from trabec import cli  # noqa: E402

START = """
import sys
from pathlib import Path
from dashboard.studio.__main__ import main
repo, *argv = sys.argv[1:]
raise SystemExit(main(argv, repo=Path(repo), engine={engine!r}))
"""


FAILS = """
from dashboard.studio.runner import Runner
async def start(self):
    raise OSError(24, "Too many open files")
Runner.start = start
"""


@pytest.fixture
def repo(tmp_path):
    repo = (tmp_path / "checkout").resolve()
    shutil.copytree(ROOT / "problems/scenes", repo / "problems/scenes")
    yield repo
    left = procs.naming(repo)
    for pid in left:
        os.kill(pid, signal.SIGKILL)
    assert not left


class Process:
    def __init__(self, repo: Path, *argv: str, nohup: bool = False, before: str = "",
                 behind: bool = False):  # fmt: skip
        """`behind`: as a shell starts it with `&`, which ignores SIGINT."""
        self.repo, self.opened = repo, repo / "opened.txt"
        browser = repo / "browser.sh"
        browser.write_text(f'#!/bin/sh\necho "$1" >> {self.opened}\n')
        browser.chmod(0o755)
        env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}
        hup = signal.SIG_IGN if nohup else signal.SIG_DFL
        interrupt = signal.SIG_IGN if behind else signal.SIG_DFL

        def as_started():
            signal.signal(signal.SIGHUP, hup)
            signal.signal(signal.SIGINT, interrupt)

        self.proc = subprocess.Popen(
            [sys.executable, "-c", before + START.format(engine=ENGINE), str(repo), *argv],
            cwd=ROOT, env={**env, "BROWSER": f"{browser} %s"}, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True,
            preexec_fn=as_started,
        )  # fmt: skip

    def port(self) -> int:
        """The port in the first line it prints; the second and last says how to stop it."""
        line = self.proc.stdout.readline()
        assert "http://127.0.0.1:" in line, line + self.proc.stderr.read()
        assert "Ctrl+C" in self.proc.stdout.readline()
        return int(line.split("http://127.0.0.1:")[1].split("/")[0])

    def end(self, sig: int | None = None) -> tuple[int, str, str]:
        if sig is not None:
            self.proc.send_signal(sig)
        out, err = self.proc.communicate(timeout=60)
        return self.proc.returncode, out, err


@pytest.fixture
def start(repo):
    made = []

    def go(*argv: str, **how) -> Process:
        made.append(Process(repo, *argv, **how))
        return made[-1]

    yield go
    for p in made:
        if p.proc.poll() is None:
            p.end(signal.SIGTERM)


def ask(port: int, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    at = f"127.0.0.1:{port}"
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    headers = {"Origin": f"http://{at}", "Content-Type": "application/json"} if body else {}
    try:
        conn.request(method, path, json.dumps(body) if body else None, headers)
        r = conn.getresponse()
        return r.status, json.loads(r.read())
    finally:
        conn.close()


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def until(condition):
    end = time.monotonic() + 60
    while not (value := condition()):
        assert time.monotonic() < end
        time.sleep(0.02)
    return value


def run_of(port: int) -> str:
    """A run started over HTTP, as the page does it."""
    d = ask(port, "POST", "/api/drafts", {"example": "cantilever"})[1]["id"]
    at = f"/api/drafts/{d}/revisions/1"
    assert ask(port, "POST", f"{at}/preview", {"h_mm": 2.5})[0] == 200
    token = ask(port, "POST", f"{at}/confirm", {"run": RUN})[1]["token"]
    status, run = ask(port, "POST", "/api/runs", {"token": token, "title": None})
    assert status == 201
    return run["id"]


def test_the_whole_path_over_http(repo, start):
    p = start("--port", str(free_port()), "--no-browser")
    port = p.port()
    id = run_of(port)
    run = until(lambda: (r := ask(port, "GET", f"/api/runs/{id}")[1])["state"] == "done" and r)
    assert run["result"]["is_result"] is True
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    conn.request("GET", run["result"]["stl_url"] + "&download=1")
    r = conn.getresponse()
    assert r.read() == b"solid smooth"
    assert r.getheader("content-disposition") == f'attachment; filename="cantilever-{id}.stl"'
    conn.close()
    code, out, err = p.end(signal.SIGINT)
    assert (code, out, err) == (0, "", "")
    assert not p.opened.exists()


@pytest.mark.parametrize("sig", [signal.SIGINT, signal.SIGTERM, signal.SIGHUP])
def test_the_end_of_the_studio_ends_its_run(repo, start, sig):
    (repo / "plan.json").write_text(json.dumps({"hold": True}))
    p = start("--port", str(free_port()), "--no-browser")
    port = p.port()
    id = run_of(port)
    events = repo / "events.jsonl"
    until(lambda: events.exists() and '"start"' in events.read_text())
    code, _, err = p.end(sig)
    assert code == 0 and "Traceback" not in err
    record = json.loads((repo / f"build/studio/runs/{id}/run.json").read_text())
    assert record["state"] == "interrupted" and procs.naming(repo) == []


def test_under_nohup_a_closed_terminal_changes_nothing(start):
    p = start("--port", str(free_port()), "--no-browser", nohup=True)
    port = p.port()
    p.proc.send_signal(signal.SIGHUP)
    time.sleep(0.5)  # the server looks for its end ten times a second
    assert p.proc.poll() is None and ask(port, "GET", "/api/runs")[0] == 200
    assert p.end(signal.SIGTERM)[0] == 0


def test_an_impatient_second_ctrl_c_still_ends_the_run(repo, start):
    (repo / "plan.json").write_text(json.dumps({"hold": True}))
    p = start("--port", str(free_port()), "--no-browser")
    id = run_of(p.port())
    events = repo / "events.jsonl"
    until(lambda: events.exists() and '"start"' in events.read_text())
    p.proc.send_signal(signal.SIGINT)
    time.sleep(0.05)
    code, _, _ = p.end(signal.SIGINT)
    record = json.loads((repo / f"build/studio/runs/{id}/run.json").read_text())
    assert code == 0 and record["state"] == "interrupted" and procs.naming(repo) == []


def test_a_second_start_opens_the_first(repo, start):
    first = start("--port", str(free_port()))
    port = first.port()
    url = f"http://127.0.0.1:{port}/"
    until(first.opened.exists)
    second = start("--port", str(free_port()))
    code, out, _ = second.end()
    assert code == 0 and url in out
    assert until(lambda: (t := first.opened.read_text()).count("\n") == 2 and t) == f"{url}\n" * 2
    assert ask(port, "GET", "/api/runs")[0] == 200  # the first goes on
    third = start("--no-browser")
    assert third.end()[0] == 0 and first.opened.read_text().count("\n") == 2


def test_a_held_lock_without_an_answer_is_said(repo, start, monkeypatch, capsys):
    monkeypatch.setattr(main_module, "ANSWER_S", 0.5)
    lock = main_module.take_lock(repo)
    try:
        assert main_module.take_lock(repo) is None
        (repo / "build/studio/server.json").write_text(json.dumps({"port": free_port(), "pid": 1}))
        assert main_module.main(["--no-browser"], repo=repo, engine=ENGINE) == 1
    finally:
        lock.close()
    said = capsys.readouterr()
    assert said.out == "" and "already" in said.err and len(said.err.splitlines()) == 1


def test_another_studios_answer_is_not_this_ones(repo, start, tmp_path):
    port = start("--port", str(free_port()), "--no-browser").port()
    pid = json.loads((repo / "build/studio/server.json").read_text())["pid"]
    assert main_module.answers(port, pid, repo)
    assert not main_module.answers(port, pid, tmp_path)
    assert not main_module.answers(port, pid + 1, repo)


def test_a_taken_port_moves_to_the_next(repo, start):
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen(1)
        port = taken.getsockname()[1]
        assert port < start("--port", str(port), "--no-browser").port() < port + 20


def test_a_port_that_another_server_holds_on_every_address_is_taken(repo, start):
    """macOS would let the studio have 127.0.0.1 beside it, and the studio would answer for it."""
    with socket.socket() as taken:
        taken.bind(("0.0.0.0", 0))
        taken.listen(1)
        port = taken.getsockname()[1]
        assert port < start("--port", str(port), "--no-browser").port() < port + 20


@pytest.mark.parametrize("code, taken", [
    (0, True), (errno.EAGAIN, True), (errno.ETIMEDOUT, True), (errno.ECONNREFUSED, False),
])  # fmt: skip
def test_on_a_mac_only_a_refused_connection_means_a_free_port(monkeypatch, code, taken):
    """A server that is too busy to answer in time holds its port as well."""
    port, bound = free_port(), []
    monkeypatch.setattr(main_module.sys, "platform", "darwin")
    monkeypatch.setattr(main_module.socket.socket, "connect_ex",
                        lambda s, at: code if at[1] == port else errno.ECONNREFUSED)  # fmt: skip
    monkeypatch.setattr(main_module, "bind", lambda p: bound.append(p) or p)
    assert main_module._bind(port) == port + taken and bound == [port + taken]


@pytest.mark.parametrize("env, asked", [
    ({}, ["open"]), ({"DISPLAY": ":0"}, ["open"]), ({"BROWSER": "mine"}, ["webbrowser"]),
])  # fmt: skip
def test_a_mac_opens_its_own_browser_without_a_display(monkeypatch, env, asked):
    seen = []
    for name in ("BROWSER", "DISPLAY", "WAYLAND_DISPLAY"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(main_module.sys, "platform", "darwin")
    browser = main_module.webbrowser
    monkeypatch.setattr(browser, "open", lambda url: seen.append(["webbrowser", url]))
    monkeypatch.setattr(main_module.subprocess, "run", lambda argv, **_: seen.append(argv))
    main_module._browse(8780)
    assert [[Path(a[0]).name, *a[1:]] for a in seen] == [[*asked, "http://127.0.0.1:8780/"]]


def test_twenty_taken_ports_are_an_error(repo, monkeypatch, capsys):
    tried = []

    def bind(port):
        tried.append(port)
        raise OSError("taken")

    monkeypatch.setattr(main_module, "bind", bind)
    assert main_module.main(["--port", "8780", "--no-browser"], repo=repo, engine=ENGINE) == 1
    assert tried == list(range(8780, 8800))
    assert "--port" in capsys.readouterr().err
    main_module.take_lock(repo).close()  # it was given back


def test_a_studio_that_cannot_start_says_so_in_one_sentence(repo, start):
    p = start("--port", str(free_port()), "--no-browser", before=FAILS)
    code, out, err = p.end()
    *before, last = err.splitlines()
    assert (code, out) == (1, "")
    assert last.startswith("trabec studio: ") and last.count("trabec studio") == 1
    assert "could not start" in last and "last error above" in last and "again" in last
    assert "Too many open files" in "\n".join(before)  # the reason, as Starlette wrote it
    assert "SystemExit" not in err
    main_module.take_lock(repo).close()  # it was given back


ENDS = """
from dashboard.studio import __main__ as studio
async def main_loop(self):
    raise SystemExit(5)
studio._Server.main_loop = main_loop
"""


def test_an_end_after_the_start_is_not_called_a_failed_start(start):
    p = start("--port", str(free_port()), "--no-browser", before=ENDS)
    p.port()
    code, _, err = p.end()
    assert code == 5 and "could not start" not in err


def test_the_engine_and_the_port_are_the_commands():
    assert main_module.DEFAULT_PORT == cli.STUDIO_PORT
    assert main_module.ENGINE == (sys.executable, "-m", "trabec.cli")
    assert main_module.ROOT == ROOT
