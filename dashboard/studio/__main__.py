"""`python -m dashboard.studio [--port N] [--no-browser]`: the studio of this checkout, on
127.0.0.1 only (`trabec studio` ends up here).

There is one studio per checkout. It holds an exclusive lock on `build/studio/server.lock` from
before its queue starts until the process ends, however it ends, and writes `{port, pid}` to
`server.json`. A second start finds the lock taken, opens the first one's address and ends.

Ctrl+C, SIGTERM and, unless it was started with `nohup`, a closed terminal stop the server and with
it the run that is under way.
"""

from __future__ import annotations

import argparse
import asyncio
import errno
import fcntl
import http.client
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import TextIO

import uvicorn

from ..__main__ import bind
from ..config import HOST
from .app import APP, STUDIO, create_app
from .results import load_dict

ROOT = Path(__file__).resolve().parents[2]
ENGINE = (sys.executable, "-m", "trabec.cli")
COMMAND = (sys.executable, "-m", "dashboard.studio")
DEFAULT_PORT = 8780
PORTS = 20
RESTART = -1  # what `_serve` returns when the checkout holds another version now
ANSWER_S = 5.0  # how long a second start waits for the first one's answer
GRACEFUL_S = 3  # a preview that is still running does not hold up the end


def _url(port: int) -> str:
    return f"http://{HOST}:{port}/"


def _say(line: str) -> None:
    print(f"trabec studio: {line}", file=sys.stderr)


def take_lock(repo: Path) -> TextIO | None:
    """The open lock file of the checkout, locked until it is closed or the process ends (no child
    inherits it); None when another studio holds it."""
    path = repo / STUDIO / "server.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.open("a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock.close()
        return None
    except BaseException:
        lock.close()
        raise
    return lock


def _server_file(repo: Path) -> Path:
    return repo / STUDIO / "server.json"


def _write_server(repo: Path, port: int) -> None:
    path = _server_file(repo)
    tmp = path.with_name(".server.json.tmp")
    tmp.write_text(json.dumps({"port": port, "pid": os.getpid()}) + "\n")
    os.replace(tmp, path)


def answers(port: object, pid: object, repo: Path) -> bool:
    """Whether the studio of this checkout, in process `pid`, answers at `port`."""
    if not isinstance(port, int) or not 0 < port < 65536:
        return False
    conn = http.client.HTTPConnection(HOST, port, timeout=1.0)
    try:
        conn.request("GET", "/api/studio")
        said = json.loads(conn.getresponse().read(65536))
    except (OSError, http.client.HTTPException, ValueError):
        return False
    finally:
        conn.close()
    if not isinstance(said, dict):
        return False
    return (said.get("app"), said.get("pid"), said.get("checkout")) == (APP, pid, str(repo))


def _browse(port: int) -> None:
    """Open the page in a browser with a window: without a display Python would start a text one in
    this terminal. macOS has no such variable; there `open` takes the default browser."""
    if sys.platform == "darwin" and not os.environ.get("BROWSER"):
        subprocess.run(["/usr/bin/open", _url(port)], stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # fmt: skip
    elif any(os.environ.get(k) for k in ("BROWSER", "DISPLAY", "WAYLAND_DISPLAY")):
        webbrowser.open(_url(port))


def _open_first(repo: Path, browser: bool) -> int:
    """Another studio holds the lock: open its address, or say that it does not answer."""
    end = time.monotonic() + ANSWER_S
    while True:
        said = load_dict(_server_file(repo))  # read again: the first one may be starting
        port = said.get("port")
        if answers(port, said.get("pid"), repo):
            print(f"trabec studio is already running at {_url(port)}", flush=True)
            if browser:
                _browse(port)
            return 0
        if time.monotonic() >= end:
            _say("another studio of this checkout is already running but does not answer. "
                 "Stop it, or wait for it to end, and start again.")  # fmt: skip
            return 1
        time.sleep(0.2)


def _taken(port: int) -> bool:
    """Whether a server may hold `port`: only a refused connection says that none does, a busy one
    may not answer in time. macOS lets the studio bind 127.0.0.1 beside a server on every address,
    whose local visitors would then get the studio."""
    with socket.socket() as s:
        s.settimeout(1.0)
        return s.connect_ex((HOST, port)) != errno.ECONNREFUSED


def _bind(port: int):
    """A socket on `port` or the next free one of PORTS; None when all are taken. (0: any.)"""
    for p in range(port, min(port + PORTS, 65536)):
        if sys.platform == "darwin" and p and _taken(p):
            continue
        try:
            return bind(p)
        except OSError:
            continue
    return None


class _Server(uvicorn.Server):
    """Tells the reader once the studio answers."""

    def __init__(self, config: uvicorn.Config, browser: bool):
        super().__init__(config)
        self.browser = browser
        self.ended = False  # by a signal

    def handle_exit(self, sig, frame) -> None:
        # noted here: started with `&`, a studio ignores the SIGINT that uvicorn raises again
        self.ended = True
        super().handle_exit(sig, frame)

    async def startup(self, sockets=None) -> None:
        await super().startup(sockets=sockets)
        if self.started and not self.should_exit:
            print(f"trabec studio: {_url(self.config.port)}")
            print("Press Ctrl+C to stop it; a run under way stops with it.", flush=True)
            if self.browser:
                threading.Thread(target=_browse, args=(self.config.port,), daemon=True).start()


def _interrupt(*_) -> None:
    raise KeyboardInterrupt


def _hung_up(*_) -> None:
    """The terminal was closed: end as on SIGTERM, whoever handles that at the moment."""
    os.kill(os.getpid(), signal.SIGTERM)


def _serve(repo: Path, engine: tuple[str, ...], port: int, browser: bool) -> int:
    sock = _bind(port)
    if sock is None:
        _say(f"no free port from {port} to {min(port + PORTS, 65536) - 1}. "
             "Choose another one with --port.")  # fmt: skip
        return 1
    port = sock.getsockname()[1]
    _write_server(repo, port)
    app = create_app(repo, engine)
    config = uvicorn.Config(app, host=HOST, port=port, log_level="warning", access_log=False,
                            proxy_headers=False, timeout_graceful_shutdown=GRACEFUL_S)  # fmt: skip
    held = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
    # the server ends in order on a signal and then raises it again, for these
    signal.signal(signal.SIGTERM, _interrupt)
    if signal.getsignal(signal.SIGHUP) is not signal.SIG_IGN:  # ignored under nohup: stay
        signal.signal(signal.SIGHUP, _hung_up)
    server, again = _Server(config, browser), False

    def restart() -> None:
        nonlocal again
        again = server.should_exit = True

    def stay_ended(*_) -> None:  # somebody ends the studio while it is about to start again
        server.ended = True

    app.state.restart = restart
    try:
        server.run(sockets=[sock])
    except KeyboardInterrupt:
        server.ended = True  # an update that is just done may still ask for the start
    except SystemExit:  # uvicorn's, after the traceback of what the app raised as it started
        if server.started:
            raise
        _say("the studio could not start (the reason is the last error above): start it again.")
        return 1
    finally:
        # a second Ctrl+C makes the server skip the app's own end: no run may outlive the studio.
        # It takes at most three grace periods of the runner, so nothing interrupts it
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            if sig != signal.SIGHUP or signal.getsignal(sig) is not signal.SIG_IGN:
                signal.signal(sig, stay_ended)
        app.state.updates.stop()
        asyncio.run(app.state.runner.close())
        sock.close()  # it is inheritable: the program that follows needs the port
    if again and not server.ended:
        # what is ignored now would stay ignored in the program that follows
        for sig, was in held.items():
            signal.signal(sig, was)
        return RESTART
    return 0


def _port(text: str) -> int:
    port = int(text)
    if not 0 <= port <= 65535:
        raise ValueError(text)
    return port


def main(argv: list[str] | None = None, repo: Path = ROOT, engine: tuple[str, ...] = ENGINE,
         again: tuple[str, ...] | None = None) -> int:  # fmt: skip
    """`again`: the command that starts the studio anew after an update, for a test."""
    ap = argparse.ArgumentParser(prog="trabec studio", description="the studio of this checkout")
    ap.add_argument("--port", type=_port, default=DEFAULT_PORT,
                    help=f"port, or the next free one (default {DEFAULT_PORT})")  # fmt: skip
    ap.add_argument("--no-browser", action="store_true", help="do not open a browser")
    args = ap.parse_args(argv)
    repo = Path(repo).resolve()
    try:
        lock = take_lock(repo)
        if lock is None:
            return _open_first(repo, not args.no_browser)
        with lock:
            code = _serve(repo, engine, args.port, not args.no_browser)
        if code != RESTART:
            return code
        port = str(load_dict(_server_file(repo)).get("port", args.port))
        print("trabec studio: starting again with the new version", flush=True)
        os.execv(sys.executable, [*(again or COMMAND), "--port", port, "--no-browser"])
    except OSError as err:  # a folder that cannot be written, a full disk
        _say(str(err))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
