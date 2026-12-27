"""The studio's queue: `trabec p0 run` on this machine, one run at a time, then `trabec export`.

Each run is a folder `build/studio/runs/<id>/`: `scene.yaml` (the confirmed copy), `run/` (the
engine's --out), `log.txt`, `export.txt` and the record `run.json`, replaced atomically.

One worker thread starts and watches every process, so nothing blocks the event loop and two never
overlap. All state is changed under one lock. What ends a run is decided once: the first of its own
exit, `stop` (cancelled) and `close` (interrupted) wins, except that a complete accepted design
already on disk makes it `done` whatever stopped the process. A run stays `running` while its STL
is exported. An export cut short by `stop`, `close` or a crash is made at the next start.

A run that did not converge can be continued (`resume`) from the engine's `session.pt`, and so can
a continuation that was cancelled; an interrupted one goes on from there when it is queued again.

After a restart queued runs are held until `requeue`, and an engine that outlived the studio is
stopped. Linux only: processes are looked up in /proc.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import secrets
import shutil
import signal
import subprocess
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

from dashboard.studio.results import RECORD, RUN_DIR, SMOOTH, accepted, load, load_dict

STATES = ("queued", "running", "done", "not_converged", "refused", "failed", "cancelled",
          "interrupted")  # fmt: skip
RUNS_DIR = Path("build/studio/runs")
EXTRA_STEPS = 300  # what `resume` adds to max_iter
EXPORT_TIMEOUT_S = 120.0
EXIT_REFUSED = 3  # the engine's exit code for a refused design, converged or not
SESSION = "session.pt"  # what the engine continues from, in its --out
POLL_S = 0.1
LOG_TAIL_BYTES = 65536
REASON_CHARS = 500
VIEW_KEYS = ("id", "title", "digest", "by", "run", "state", "reason", "held", "created_at",
             "started_at", "ended_at")  # fmt: skip

log = logging.getLogger(__name__)


class UnknownRun(LookupError):
    """No run has this id."""


class NotAllowed(ValueError):
    """The run's state does not allow this."""


# ---- processes -------------------------------------------------------------------------------


def _pids() -> list[int]:
    return [int(e.name) for e in os.scandir("/proc") if e.name.isdigit()]


def _cmdline(pid: int) -> list[str]:
    """The arguments of `pid`; [] when it is gone or a zombie."""
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return []
    return [os.fsdecode(a) for a in raw.split(b"\0")[:-1]]


def _live_group(pid: int) -> int | None:
    """The process group of `pid`; None when it is gone or a zombie."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_bytes()
    except OSError:
        return None
    state, _ppid, pgrp = stat[stat.rindex(b")") + 1 :].split()[:3]  # the name may hold spaces
    return None if state in (b"Z", b"X") else int(pgrp)


def group_alive(pgid: int) -> bool:
    return any(_live_group(pid) == pgid for pid in _pids())


def _engine_groups(process: dict, out: Path) -> set[int]:
    """The process groups still running a recorded process of the run whose --out is `out`. A pid
    is trusted only while its command line is the recorded one, which must name that folder;
    without such a pid (the studio died before it wrote it) every process is looked at."""
    command, pid = process["command"], process["pid"]
    if str(out) not in command:
        return set()
    if pid is not None and _cmdline(pid) == command:
        pids = [pid]
    else:
        pids = [p for p in _pids() if _cmdline(p) == command]
    return {_live_group(p) for p in pids} - {None, os.getpgrp()}


def _stop_group(pgid: int, grace_s: float, proc: subprocess.Popen | None = None) -> None:
    """End every process of the group: SIGINT, after `grace_s` SIGTERM, then SIGKILL."""

    def alive() -> bool:
        if proc is not None and proc.poll() is None:  # polling also reaps the leader
            return True
        return group_alive(pgid)

    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGKILL):
        if not alive():
            return
        try:
            os.killpg(pgid, sig)
        except ProcessLookupError:
            return
        end = time.monotonic() + grace_s
        while alive() and time.monotonic() < end:
            time.sleep(0.05)
    if alive():
        log.error("process group %d is still there after SIGKILL", pgid)


# ---- records ---------------------------------------------------------------------------------


def _number(v) -> bool:
    return isinstance(v, int | float) and not isinstance(v, bool) and math.isfinite(v)


def _count(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and v > 0


def _text(v) -> bool:
    return isinstance(v, str)


def _maybe(check):
    return lambda v: v is None or check(v)


def _shape(**checks):
    """A dict with these keys, each value passing its check."""
    return lambda v: isinstance(v, dict) and all(k in v and ok(v[k]) for k, ok in checks.items())


def _flag(v) -> bool:
    return isinstance(v, bool)


def _command(v) -> bool:
    return isinstance(v, list) and bool(v) and all(map(_text, v))


_is_record = _shape(
    id=_text, title=_text, digest=_text, by=_text,
    run=_shape(h_mm=_number, max_iter=_count), resume=_flag,
    state=lambda v: v in STATES, reason=_maybe(_text), held=_flag,
    created_at=_number, started_at=_maybe(_number), ended_at=_maybe(_number),
    export=_maybe(_shape(ok=_flag, reason=_maybe(_text))),
    process=_maybe(_shape(command=_command, pid=_maybe(_count))),
)  # fmt: skip


# ---- the engine's words ----------------------------------------------------------------------


def _last_line(path: Path) -> str | None:
    """The last line of a log that is not blank, None when there is none."""
    try:
        with path.open("rb") as f:
            f.seek(max(0, f.seek(0, os.SEEK_END) - LOG_TAIL_BYTES))
            text = f.read().decode("utf-8", "replace")
    except OSError:
        return None
    return next((ln.strip() for ln in reversed(text.splitlines()) if ln.strip()), None)


def _outcome(folder: Path, code: int | None, cause: str | None) -> tuple[str, str | None]:
    """(state, reason) of a run whose process is gone: it ended by itself with `code`, or `cause`
    is the state that whatever stopped it leads to."""
    out = folder / RUN_DIR
    final = load_dict(out / "final.json")
    if cause is not None:
        # scene.json is the engine's last file: with it the result is complete
        complete = accepted(final) and load(out / "scene.json") is not None
        return ("done", None) if complete else (cause, None)
    if code == 0 and accepted(final):
        return "done", None
    # refused or not: a design that is still in pieces may connect in later steps
    if code in (0, EXIT_REFUSED) and final.get("converged") is False:
        return "not_converged", final.get("status")
    if code == EXIT_REFUSED and final.get("converged") is True:
        return "refused", final.get("reason")
    line = _last_line(folder / "log.txt")
    return "failed", line and line[:REASON_CHARS]


def _export_reason(path: Path) -> str | None:
    """Why `trabec export` refused: the reason in its last line (JSON), or that line itself."""
    line = _last_line(path)
    try:
        return str(json.loads(line)["reason"])
    except (TypeError, ValueError, KeyError):
        return line and line[:REASON_CHARS]


# ---- the queue -------------------------------------------------------------------------------


class Runner:
    """See the module docstring. `add`, `resume` and `requeue` write a small file and may be called
    from any thread."""

    def __init__(self, repo: Path, engine: tuple[str, ...], grace_s: float = 10.0):
        self.repo = Path(repo).resolve()
        self.engine = tuple(engine)
        self.grace_s = grace_s
        self._cond = threading.Condition()  # guards everything below
        self._runs: dict[str, dict] = {}  # oldest first
        self._queue: list[str] = []
        self._exports: list[str] = []  # done runs whose export was cut short
        self._current: str | None = None
        self._cause: str | None = None  # the state the first stop of the current run leads to
        self._open = False
        self._worker: threading.Thread | None = None

    # -- life ------------------------------------------------------------------------------------

    async def start(self) -> None:
        """Read the records, stop engines that outlived the last studio, start the worker."""
        await asyncio.to_thread(self._start)

    async def close(self) -> None:
        """Stop the current run (interrupted) and the worker; queued runs stay queued."""
        await asyncio.to_thread(self._close)

    def _start(self) -> None:
        if self._worker is not None:
            raise RuntimeError("the runner has already started")
        runs = self._load()
        for rec in runs.values():  # nobody sees these yet: no lock while an engine is stopped
            if rec["process"]:
                for pgid in _engine_groups(rec["process"], self._folder(rec) / RUN_DIR):
                    _stop_group(pgid, self.grace_s)
                self._set(rec, process=None)
            if rec["state"] == "running":
                state, reason = _outcome(self._folder(rec), None, "interrupted")
                self._set(rec, state=state, reason=reason, ended_at=time.time())
            elif rec["state"] == "queued":
                self._set(rec, held=True)
        with self._cond:
            self._runs, self._queue = runs, []
            self._exports = [r["id"] for r in runs.values()
                             if r["state"] == "done" and r["export"] is None]  # fmt: skip
            self._open = True
            # a daemon: a studio that dies does not wait for its run (the next start stops it)
            self._worker = threading.Thread(target=self._work, name="studio-runner", daemon=True)
            self._worker.start()

    def _close(self) -> None:
        with self._cond:
            worker, self._open = self._worker, False
            if self._current is not None and self._cause is None:
                self._cause = "interrupted"
            self._cond.notify_all()
        if worker is not None:
            worker.join()
        with self._cond:
            if self._worker is worker:
                self._worker = None

    # -- records ---------------------------------------------------------------------------------

    def _folder(self, rec: dict) -> Path:
        return self.repo / RUNS_DIR / rec["id"]

    def _load(self) -> dict[str, dict]:
        found = []
        for path in sorted((self.repo / RUNS_DIR).glob(f"*/{RECORD}")):
            rec = load_dict(path)
            if _is_record(rec) and rec["id"] == path.parent.name:
                found.append(rec)
            else:
                log.warning("%s is not a run's record; skipped", path)
        return {r["id"]: r for r in sorted(found, key=lambda r: r["created_at"])}

    def _write(self, rec: dict) -> None:
        path = self._folder(rec) / RECORD
        tmp = path.with_name(f".{RECORD}.tmp")
        tmp.write_text(json.dumps(rec, indent=1) + "\n", encoding="utf-8")
        os.replace(tmp, path)

    def _set(self, rec: dict, **fields) -> None:
        """Change a run (under the lock once started). A record that cannot be written (a full
        disk) keeps no process from being watched or stopped: it then changes in memory only."""
        rec.update(fields)
        try:
            self._write(rec)
        except OSError as err:
            log.error("%s: the record was not written: %s", rec["id"], err)

    def _rec(self, id: str) -> dict:
        try:
            return self._runs[id]
        except KeyError:
            raise UnknownRun(id) from None

    def _view(self, rec: dict) -> dict:
        running = rec["state"] == "running"
        return {**{k: rec[k] for k in VIEW_KEYS}, "run": dict(rec["run"]),
                "stopping": running and self._current == rec["id"] and self._cause is not None,
                "folder": str(RUNS_DIR / rec["id"])}  # fmt: skip

    def get(self, id: str) -> dict:
        with self._cond:
            return self._view(self._rec(id))

    def ways_on(self, view: dict) -> dict:
        """What `view` (one of `get`'s) does not say itself: `can_resume`, whether `resume` takes
        the run in that state; `goes_on`, whether its steps so far are kept when it is stopped or
        queued again; `ahead`, for a run in the queue, how many go first; `continued`, whether
        its times are those of a later part only."""
        with self._cond:
            id, state = view["id"], view["state"]
            rec, ahead = self._rec(id), None
            goes_on = self._cut_short(rec)
            if state == "queued" and not view["held"]:
                before = self._queue.index(id) if id in self._queue else 0
                ahead = before + (self._current not in (None, id))
            can_resume = state == "not_converged" or (state == "cancelled" and goes_on)
            return {"can_resume": can_resume, "goes_on": goes_on, "ahead": ahead,
                    "continued": rec["resume"]}  # fmt: skip

    # -- what a person asks for ------------------------------------------------------------------

    def new_folder(self) -> Path:
        """A new empty run folder; its name is the run's id."""
        folder = self.repo / RUNS_DIR / f"r{datetime.now(UTC):%Y%m%dT%H%M%SZ}{secrets.token_hex(3)}"
        folder.mkdir(parents=True)
        return folder

    def _enqueue(self, rec: dict, **fields) -> dict:
        """Put a run in the queue; an OSError (its record cannot be written) changes nothing."""
        if not self._open:
            raise RuntimeError("the runner is not running")
        new = rec | {"state": "queued", "reason": None, "held": False, "started_at": None,
                     "ended_at": None, "export": None, "process": None} | fields  # fmt: skip
        self._write(new)
        rec.update(new)
        self._runs.setdefault(rec["id"], rec)
        self._queue.append(rec["id"])
        self._cond.notify_all()
        return self._view(rec)

    def add(self, accepted: dict, title: str) -> dict:
        """Queue a confirmed scene (`Confirmer.accept`'s dict), its copy in a `new_folder()`."""
        scene = (self.repo / accepted["scene"]).resolve()
        folder = scene.parent
        if scene.name != "scene.yaml" or folder.parent != (self.repo / RUNS_DIR).resolve():
            raise ValueError(f"{scene} is not the scene.yaml of a run folder")
        h_mm, max_iter = float(accepted["run"]["h_mm"]), int(accepted["run"]["max_iter"])
        if not (math.isfinite(h_mm) and h_mm > 0 and max_iter > 0):
            raise ValueError(f"h_mm and max_iter must be positive, got {h_mm} and {max_iter}")
        with self._cond:
            if folder.name in self._runs or (folder / RECORD).exists():
                raise ValueError(f"{folder.name} is already a run")
            rec = {"id": folder.name, "title": title, "digest": accepted["digest"],
                   "by": accepted["by"], "run": {"h_mm": h_mm, "max_iter": max_iter},
                   "resume": False, "created_at": time.time()}  # fmt: skip
            return self._enqueue(rec)

    def _cut_short(self, rec: dict) -> bool:
        """Whether an ended run was a continuation whose session is there to go on from."""
        return rec["resume"] and (self._folder(rec) / RUN_DIR / SESSION).is_file()

    def resume(self, id: str) -> dict:
        """Continue a run that did not converge, for EXTRA_STEPS more steps, or a cancelled
        continuation up to the limit it already had."""
        with self._cond:
            rec = self._rec(id)
            if rec["state"] == "cancelled" and self._cut_short(rec):
                return self._enqueue(rec)
            if rec["state"] != "not_converged":
                raise NotAllowed(f"{id} is {rec['state']}: only a run that did not converge "
                                 "or a cancelled continuation can continue")  # fmt: skip
            run = rec["run"] | {"max_iter": rec["run"]["max_iter"] + EXTRA_STEPS}
            return self._enqueue(rec, run=run, resume=True)

    def requeue(self, id: str) -> dict:
        """Let a held run go on, or queue an interrupted one again: a continuation goes on from
        its session, any other run starts from the beginning."""
        with self._cond:
            rec = self._rec(id)
            if rec["state"] == "queued" and rec["held"]:
                return self._enqueue(rec)
            if rec["state"] != "interrupted":
                raise NotAllowed(f"{id} is {rec['state']}: only a held or interrupted run "
                                 "can be queued again")  # fmt: skip
            if not self._open:
                raise RuntimeError("the runner is not running")
            if self._cut_short(rec):
                return self._enqueue(rec)
            out = self._folder(rec) / RUN_DIR
            if out.exists():
                shutil.rmtree(out)
            return self._enqueue(rec, resume=False)

    async def stop(self, id: str) -> None:
        """Cancel a queued run, or stop the running one; returns once its processes are gone.
        A run that has ended stays as it is."""
        await asyncio.to_thread(self._stop, id)

    def _stop(self, id: str) -> None:
        with self._cond:
            rec = self._rec(id)
            if rec["state"] == "queued":
                if id in self._queue:
                    self._queue.remove(id)
                self._set(rec, state="cancelled", held=False, ended_at=time.time())
            elif rec["state"] == "running":
                if self._cause is None:
                    self._cause = "cancelled"
                self._cond.notify_all()
                self._cond.wait_for(lambda: rec["state"] != "running")

    # -- the worker ------------------------------------------------------------------------------

    def _work(self) -> None:
        while True:
            with self._cond:
                self._cond.wait_for(lambda: not self._open or self._exports or self._queue)
                if not self._open:
                    return
                if self._exports:
                    rec = self._runs[self._exports.pop(0)]
                else:
                    rec = self._runs[self._queue.pop(0)]
                    self._set(rec, state="running", started_at=time.time())
                self._current, self._cause = rec["id"], None
            state, reason = rec["state"], rec["reason"]
            try:
                if state == "running":
                    state, reason = "failed", None
                    state, reason = self._run(rec)
                if state == "done":
                    self._export(rec)
            except Exception as err:  # the one worker never dies
                log.exception("%s", rec["id"])
                reason = str(err) if state == "failed" else reason
            with self._cond:
                if rec["state"] == "running":
                    self._set(rec, state=state, reason=reason, ended_at=time.time())
                self._current = None
                self._cond.notify_all()

    def _run(self, rec: dict) -> tuple[str, str | None]:
        folder = self._folder(rec)
        command = [*self.engine, "p0", "run", str(folder / "scene.yaml"),
                   "--out", str(folder / RUN_DIR), "--h", str(rec["run"]["h_mm"]),
                   "--max-iter", str(rec["run"]["max_iter"]), "--live",
                   *(["--resume"] if rec["resume"] else [])]  # fmt: skip
        code, cause = self._execute(rec, command, folder / "log.txt", append=rec["resume"])
        return _outcome(folder, code, cause)

    def _export(self, rec: dict) -> None:
        """Make the smoothed STL and record how that went; nothing is recorded when it was cut
        short, so the next start makes it."""
        out, said = self._folder(rec) / RUN_DIR, self._folder(rec) / "export.txt"
        cause = None
        try:
            code, cause = self._execute(rec, [*self.engine, "export", str(out)], said,
                                        limit_s=EXPORT_TIMEOUT_S)  # fmt: skip
            reason = None if code is None else _export_reason(said)
        except OSError as err:
            code, reason = None, str(err)
        ok = code == 0 and (out / SMOOTH).is_file()
        if ok or cause is None:
            with self._cond:
                self._set(rec, export={"ok": ok, "reason": None if ok else reason})

    def _execute(self, rec: dict, command: list[str], output: Path, *, append: bool = False,
                 limit_s: float = math.inf) -> tuple[int | None, str | None]:  # fmt: skip
        """Run `command` in a session of its own until it ends, the run is stopped or `limit_s` is
        over: (its exit code, None) if it ended before any signal was sent, even when a stop came
        before the exit was seen; else (None, the cause of the stop, None for the limit). No
        process of its group is left either way."""
        with self._cond:
            if self._cause is not None:
                return None, self._cause
            # written before the process exists, so a crash in between can still find it
            self._set(rec, process={"command": command, "pid": None})
        proc = None
        try:
            with output.open("ab" if append else "wb") as out:
                proc = subprocess.Popen(command, cwd=self.repo, stdin=subprocess.DEVNULL,
                                        stdout=out, stderr=subprocess.STDOUT,
                                        start_new_session=True)  # fmt: skip
            end = time.monotonic() + limit_s
            with self._cond:
                self._set(rec, process={"command": command, "pid": proc.pid})
                while (code := proc.poll()) is None:
                    if self._cause is not None or time.monotonic() >= end:
                        return None, self._cause
                    self._cond.wait(POLL_S)
                return code, None
        finally:
            if proc is not None:
                _stop_group(proc.pid, self.grace_s, proc)
            with self._cond:
                self._set(rec, process=None)

    def list(self) -> list[dict]:
        """Every run, newest first."""
        with self._cond:
            return [self._view(rec) for rec in reversed(self._runs.values())]
