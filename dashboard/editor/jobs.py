"""The editor's job queue and each job's life, on the Modal runner (`cloud/modal_p0.py`).

Spec 2026-12-22 ("작업의 일생", "지출"). A confirmed revision is frozen into
`build/editor/jobs/<id>/scene.yaml` (Task 12) and `enqueue`d; one manager task per server takes
queued jobs in order while fewer than `max_running` are submitting or running. Under one lock it
checks the repo (`repo_state`: `src/` and `cloud/` clean, HEAD recorded), asks
`Budget.refusal(worst, max_usd)`, reserves the job's worst case and starts the runner, so two jobs
can never both pass on the same money. The runner is a subprocess with list arguments and no
shell (`submit_command`), in a new session (its pid is its process group), its output in
`build/editor/jobs/<id>/log.txt`. Its result folder is `build/modal/editor-<id>-<UTC stamp>/`
(`--tag editor-<id>`); the job is `running` once that folder exists. Only a folder stamped at or
after the job's start is its own (`clock` is wall time, as the runner's stamp is): an older one is
a run of the same id whose record was lost. Ids never repeat while any trace of one is left: the
next id is one more than any the record, `build/editor/jobs/`, `build/modal/`, its spend lines or
this repo's entries in the editor's spend log name.

States: queued, submitting, running, done, refused, failed, cancelled, stopped, budget_refused,
aborted. `refused`: the case ran to its end but exited CUT_REFUSED_RC (the run's 0/1 design was
refused, e.g. not connected), so its design, history and scene exist and are listed like a done
job's and its spend is booked the same way, but it is no result; `failed` is any other non-zero
case code.
`build/editor/jobs.jsonl` is an append-only record of events `{job, state, at, ...}`; a job's
current state and fields are its events folded in order. When a job ends, its spend line (the
runner's `build/modal/spend.jsonl` line whose `out_dir` is the job's folder) gives `usd` and
`complete`; without one the job's worst case is recorded as `usd` (`estimate: true`), and a job that
never started (refused, or a dirty repo) records 0. `estimate` marks the worst case alone: the
line's amount is an estimate too, the runner's, and a view's `usd_from` names which it is. The
reservation is released whenever a job ends, whatever the end (`try`/`finally` around every path
that holds one). A job that ended with a spend (`usd` > 0) is also appended to the editor's spend
log (`Budget.log_spend`, outside the repository), and `start` logs every ended job the log does not
have yet: the editor cap counts them after their worktree and its spend file are gone.

The runner is a `subprocess.Popen` polled by its watcher (asyncio's subprocess transport would
kill it when finalised at shutdown); a job is alive while its leader runs or any process of its
group still has this job's runner command line. Stopping sends SIGINT to the process group
(`modal run` stops the app; the runner's `finally` writes an incomplete spend line) and SIGTERM
after STOP_GRACE_S if it is still there. After a restart a job recorded as submitting or running
is watched again only if a process of its group is alive with a command line naming
`modal_p0.py` and `editor-<id>` and its working directory in this queue's repo (a reused pid is
never adopted, nor the same job id's runner of a dashboard over another repo: ids are per repo);
otherwise it ends: by its `summary.json` if the runner wrote one, else `aborted`.

A job that ended with a result folder records its display label (`label`, `label_from`): what
`media.run_label`, the dashboard's one labelling rule, says about the records in its
`case-00/run/` (`media.folder_label`, read as the gallery reads them), "unknown" (미상) when it
says nothing or they cannot be read. A job without a result folder has no label (null). This
module holds no label text and no rule of its own; the page's words come from media.js.
Standard library only, like the rest of the dashboard.
"""

from __future__ import annotations

import asyncio
import collections
import json
import math
import os
import re
import signal
import subprocess
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

from .. import media
from ..files import Root
from ..walk import EDITOR_PREFIX
from .budget import JOB_MAX_USD, TOTAL_STOP_USD, Budget, spend_log_key
from .cost import MAX_TIMEOUT_S, MIN_TIMEOUT_S, worst_case_usd

MODAL_COMMAND = ("uv", "run", "--extra", "cloud", "modal")
QUEUE_MAX = 5  # queued jobs at most; one more is QueueFull (409)
MAX_RUNNING_MAX = 4  # `[editor] max_running` is 1-4 (config.py), default 2
STOP_GRACE_S = 30.0  # SIGINT, then SIGTERM after this long
# A job still active this long after its timeout T is stopped (its client hangs: the Modal
# function itself ends at T); the allowance covers the image build and the upload.
OVERDUE_ALLOWANCE_S = 300.0
LOG_TAIL_LINES = 40
LOG_TAIL_BYTES = 64 * 1024
MAX_ITER_MAX = 300
MAX_ERRORS = 50  # the newest errors kept (a full disk fails every poll)

JOBS_DIR = "build/editor/jobs"
RECORD = "build/editor/jobs.jsonl"
RESULTS_DIR = "build/modal"
CASE_RUN = "case-00/run"  # `--out out/run` of the case comes back as case-00/run/
RESULT_FILES = ("design.stl", "scene.json", "history.json")
NOT_STARTED = "; not started"  # how the runner ends when it refuses before starting the app
TAG_PREFIX = EDITOR_PREFIX  # the result folder's name marks it an editor run (walk.is_editor_path)

# `trabec.cli` EXIT_REFUSED (repeated here: the dashboard never imports trabec; the trabec test
# tests/test_cli_scene.py keeps the two equal): the run finished and wrote its records, but
# evaluate_binary or the 0/1 cut refused its design
CUT_REFUSED_RC = 3

STATES = ("queued", "submitting", "running", "done", "refused", "failed", "cancelled", "stopped",
          "budget_refused", "aborted")  # fmt: skip
ACTIVE = frozenset({"submitting", "running"})
ENDED = frozenset(STATES) - ACTIVE - {"queued"}
STATE_KO = {
    "queued": "대기",
    "submitting": "준비 중",
    "running": "진행 중 — 결과 아님",
    "done": "끝남",
    "refused": "0/1 거부 — 결과 아님",
    "failed": "실패 — 결과 아님",
    "cancelled": "취소됨",
    "stopped": "중지됨 — 결과 아님",
    "budget_refused": "시작 안 함(예산)",
    "aborted": "중단됨 — 결과 아님",
}
JOB_ID = re.compile(r"\d{4,}")  # always fullmatch: "$" would let a final newline in
STAMP = re.compile(r"\d{8}T\d{6}Z")
RESULT_NAME = re.compile(rf"{re.escape(EDITOR_PREFIX)}(?P<job>\d{{4,}})-\d{{8}}T\d{{6}}Z")
ABORTED_REASON = "대시보드 재시작 뒤 실행기가 없고 summary.json도 없습니다"
FROZEN_KEYS = ("draft", "rev", "file_sha256", "digest", "run", "worst_usd", "timeout_s", "login",
               "credential")  # fmt: skip


class QueueFull(Exception):
    def __init__(self):
        super().__init__(
            f"대기열이 가득 찼습니다(대기 {QUEUE_MAX}개까지). 앞의 작업이 끝난 뒤 다시 하세요."
        )


class UnknownJob(KeyError):
    pass


class NotCancellable(Exception):
    pass


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, UTC).isoformat(timespec="seconds")


def _num(x) -> str:
    """A number as the runner's CLI reads it (2.5 -> "2.5", 5 -> "5.0")."""
    return repr(float(x))


def _usd4(x: float) -> str:
    """`x` USD to 4 decimals, rounded up (the runner's `--spent-usd` must never understate)."""
    return f"{math.ceil(round(x * 10**4, 6)) / 10**4:.4f}"


def _bounded(x, lo: float, hi: float, *, integer: bool = False) -> bool:
    """lo < x <= hi for a JSON number; a huge int compares exactly (no float() of it)."""
    if isinstance(x, bool) or not isinstance(x, int if integer else int | float):
        return False
    if isinstance(x, float) and not math.isfinite(x):
        return False
    return lo < x <= hi


def _stamp_s(stamp: str) -> int | None:
    """The UTC time (whole seconds) of a result folder's stamp `YYYYMMDDTHHMMSSZ`, or None."""
    if not STAMP.fullmatch(stamp):
        return None
    try:
        return int(datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC).timestamp())
    except ValueError:
        return None


def _result_job(name: str) -> str | None:
    """The job id of a result folder name `editor-<id>-<stamp>`, or None."""
    m = RESULT_NAME.fullmatch(name)
    return m["job"] if m else None


def submit_command(job: dict, *, modal_command: tuple[str, ...] = MODAL_COMMAND) -> list[str]:
    """The runner call of `job` (a record with `job`, `run`, `timeout_s` and `spent_usd`, the
    floor plus the other jobs' reservations; the runner adds this job's worst case itself)."""
    jid, run, t = job["job"], job["run"], int(job["timeout_s"])
    common = (f"p0 run {JOBS_DIR}/{jid}/scene.yaml --out out/run --h {_num(run['h_mm'])} "
              f"--max-iter {int(run['max_iter'])} --max-seconds {t - 60} --live")  # fmt: skip
    return [*modal_command, "run", "cloud/modal_p0.py", "--entry", "-m trabec.cli", "--common",
            common, "--gpu", "none", "--cpu", "8", "--timeout", str(t), "--max-usd",
            _num(run["max_usd"]), "--budget-usd", str(TOTAL_STOP_USD), "--spent-usd",
            _usd4(job["spent_usd"]), "--tag", f"{TAG_PREFIX}{jid}"]  # fmt: skip


GIT_TIMEOUT_S = 10.0  # git runs under the queue lock: a stuck one must not block a stop


async def _git(repo: Path, *args: str) -> tuple[int, str]:
    """`git <args>` in `repo`; TimeoutError (the process killed) after GIT_TIMEOUT_S."""
    proc = await asyncio.create_subprocess_exec(
        "git", *args, cwd=repo, stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    )  # fmt: skip
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), GIT_TIMEOUT_S)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        raise
    return proc.returncode, out.decode("utf-8", "replace")


async def repo_state(repo: Path) -> tuple[str | None, str | None]:
    """(HEAD sha, None) when `src/` and `cloud/` of `repo` are clean, else (sha or None, the
    Korean reason the job may not run from it)."""
    try:
        rc, head = await _git(repo, "rev-parse", "HEAD")
        if rc != 0:
            return None, "editor.repo의 커밋을 읽지 못했습니다(git rev-parse HEAD)"
        sha = head.strip()
        rc, status = await _git(repo, "status", "--porcelain", "--untracked-files=all", "--",
                                 "src", "cloud")  # fmt: skip
    except TimeoutError:  # an OSError subclass: caught first
        return (
            None,
            f"editor.repo의 상태를 읽지 못했습니다(git이 {GIT_TIMEOUT_S:g}초 안에 끝나지 않음)",
        )
    except OSError as err:
        return None, f"git을 실행하지 못했습니다: {err}"
    if rc != 0:
        return sha, "editor.repo의 작업 트리 상태를 읽지 못했습니다(git status)"
    if status.strip():
        changed = ", ".join(line[3:] for line in status.splitlines()[:3])
        return sha, f"src/·cloud/에 커밋하지 않은 변경이 있어 실행하지 않습니다: {changed}"
    return sha, None


def _cmdline(pid: int) -> list[str]:
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()  # empty for a zombie
    except OSError:
        return []
    return [a.decode("utf-8", "replace") for a in raw.split(b"\0") if a]


def _runs_in(pid: int, repo: Path) -> bool:
    """Whether `pid`'s working directory is `repo` (False for a zombie or a process gone)."""
    try:
        return os.path.samefile(f"/proc/{pid}/cwd", repo)
    except OSError:
        return False


def is_job_process(pid, job_id: str, repo: Path) -> bool:
    """Whether `pid` is alive and runs this job's runner (not a process that reused the pid, nor
    one that merely names the job, like `rg editor-0003 cloud/modal_p0.py`): its arguments name
    `modal_p0.py` and have `--tag editor-<id>` as two consecutive arguments, and it runs in
    `repo` (the runner is started there and never changes directory; job ids are per repo, so
    another repo's dashboard runs an `editor-0001` too)."""
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        return False
    args = _cmdline(pid)
    tag = f"{TAG_PREFIX}{job_id}"
    return (any(a.endswith("modal_p0.py") for a in args)
            and any(a == "--tag" and b == tag for a, b in zip(args, args[1:], strict=False))
            and _runs_in(pid, repo))  # fmt: skip


def _pgrp(pid: int) -> int | None:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return None
    try:  # "pid (comm) state ppid pgrp ..."; comm may hold spaces and parentheses
        return int(stat[stat.rindex(")") + 1 :].split()[2])
    except (ValueError, IndexError):
        return None


def job_group_alive(pgid, job_id: str, repo: Path) -> bool:
    """Whether process group `pgid` still has a live process running this job's runner (`uv`,
    or the `modal` client it started, which outlives a `uv` that was killed alone). Never the
    dashboard's own group: every runner it starts has a session of its own."""
    if isinstance(pgid, bool) or not isinstance(pgid, int) or pgid <= 0 or pgid == os.getpgrp():
        return False
    if _pgrp(pgid) == pgid and is_job_process(pgid, job_id, repo):  # the leader, the usual case
        return True
    try:
        pids = [int(e.name) for e in os.scandir("/proc") if e.name.isdigit()]
    except OSError:
        return False
    return any(_pgrp(pid) == pgid and is_job_process(pid, job_id, repo) for pid in pids)


def find_job_group(job_id: str, repo: Path) -> int | None:
    """The process group of a live process running this job's runner in `repo`, found by its
    command line (a job recorded as submitting whose pid was never written)."""
    try:
        pids = [int(e.name) for e in os.scandir("/proc") if e.name.isdigit()]
    except OSError:
        return None
    own = os.getpgrp()  # a match in the dashboard's own group is never a runner it started
    return next((g for pid in pids if is_job_process(pid, job_id, repo)
                 and (g := _pgrp(pid)) is not None and g > 0 and g != own), None)  # fmt: skip


def log_tail(path: Path, n: int = LOG_TAIL_LINES) -> list[str]:
    try:
        with path.open("rb") as f:
            size = f.seek(0, os.SEEK_END)
            f.seek(max(0, size - LOG_TAIL_BYTES))
            data = f.read()
    except OSError:
        return []
    lines = data.decode("utf-8", "replace").splitlines()
    if size > LOG_TAIL_BYTES and lines:
        lines = lines[1:]  # the first may be cut
    return lines[-n:]


# A Python exception line, as a traceback ends: "ValueError: ...", "pkg.mod.Error", "SystemExit"
EXCEPTION_LINE = re.compile(
    r"(?:[A-Za-z_]\w*\.)*[A-Z]\w*(?:Error|Exception|Interrupt|Exit)(?::\s.*)?"
)
CAUSE_CHARS = 240


def usd_from(rec: dict) -> str | None:
    """What an ended job's `usd` is: "worst" (no spend line, so its worst case counts), "runner"
    (the runner's own estimate, the usual spend line), "bill" (a line that says it is no estimate)
    or None (nothing was spent, or nothing is recorded)."""
    if not rec.get("usd"):
        return None
    return "worst" if rec.get("estimate") is True else "bill" if rec.get("billed") else "runner"


def last_exception(tail: list[str]) -> str | None:
    """The last exception line of a log tail, cut to CAUSE_CHARS, or None: the cause a failed
    job's reason names (the runner prints a failed case's traceback before its summary)."""
    for ln in reversed(tail):
        line = ln.strip()
        if EXCEPTION_LINE.fullmatch(line):
            return line if len(line) <= CAUSE_CHARS else line[: CAUSE_CHARS - 1] + "…"
    return None


# The runner's own line for a case it stopped at its limit (cloud/modal_p0.py)
LIMIT_LINE = re.compile(r"timed out after [\d.]+ s")


def stopped_by_limit(codes, tail: list[str]) -> bool:
    """Whether the time limit ended the job: the runner gives a case it stopped the code None and
    no other case one. Without codes (no summary) its log line says so. A case that crashed, or an
    exception in the log, is an error to read and comes first."""
    if last_exception(tail):
        return False
    if isinstance(codes, list) and codes:
        return None in codes and all(c in (None, 0, CUT_REFUSED_RC) for c in codes)
    return any(LIMIT_LINE.fullmatch(ln.strip()) for ln in tail)


class Jobs:
    """The job queue (a `budget.JobsView`): see the module docstring. `start()` once the event
    loop runs; `enqueue` from the confirmation (Task 12); `cancel`, `list`, `get` for the routes."""

    POLL_S = 0.25  # a started runner's result folder and exit are looked for this often
    REATTACH_POLL_S = 2.0  # a process adopted after a restart is looked at this often
    MANAGER_IDLE_S = 1.0

    def __init__(
        self,
        repo: Path,
        budget: Budget,
        *,
        max_running: int = 2,
        modal_command: tuple[str, ...] = MODAL_COMMAND,
        clock=time.time,
    ):
        if (isinstance(max_running, bool) or not isinstance(max_running, int)
                or not 1 <= max_running <= MAX_RUNNING_MAX):  # fmt: skip
            raise ValueError(f"max_running must be 1-{MAX_RUNNING_MAX}, got {max_running!r}")
        self.repo = Path(repo).resolve()
        self.budget = budget
        budget.jobs = self  # the budget must count this queue's reservations
        self.max_running = max_running
        self.modal_command = tuple(modal_command)
        self.clock = clock
        self.errors: collections.deque[str] = collections.deque(maxlen=MAX_ERRORS)
        self._jobs: dict[str, dict] = {}
        self._issued: set[str] = set()
        self._reserved: dict[str, float] = {}
        self._rlock = threading.Lock()  # reserved() is also read from the thread pool
        # Popen, not asyncio's Process: its transport kills the child when it is finalised (at
        # shutdown), and a runner must outlive the server so that the next start adopts it.
        self._procs: dict[str, subprocess.Popen] = {}
        self._stopping: set[str] = set()
        self._tasks: set[asyncio.Task] = set()
        self._manager: asyncio.Task | None = None
        self._loop_thread: int | None = None  # the event loop's thread while started
        self.lock = asyncio.Lock()
        self._wake = asyncio.Event()
        self._load()

    def _error(self, msg: str) -> None:
        """Keep `msg` among the newest MAX_ERRORS, once when it repeats the last one."""
        if not self.errors or self.errors[-1] != msg:
            self.errors.append(msg)

    # ---- the record ---------------------------------------------------------------------------

    @property
    def record_path(self) -> Path:
        return self.repo / RECORD

    def job_dir(self, job_id: str) -> Path:
        return self.repo / JOBS_DIR / job_id

    def _load(self) -> None:
        self._jobs = {}
        self.errors.clear()
        try:
            lines = self.record_path.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            return
        except OSError as err:
            self._error(f"{RECORD}: 읽지 못했습니다: {err}")
            return
        for k, raw in enumerate(lines, 1):
            if not raw.strip():
                continue
            try:
                ev = json.loads(raw)
            except ValueError:
                self._error(f"{RECORD} {k}번째 줄: JSON이 아닙니다")
                continue
            jid = ev.get("job") if isinstance(ev, dict) else None
            ok_id = isinstance(jid, str) and JOB_ID.fullmatch(jid) is not None
            if not ok_id or ev.get("state") not in STATES:
                self._error(f"{RECORD} {k}번째 줄: 작업 기록이 아닙니다")
                continue
            self._fold(ev)

    def _fold(self, ev: dict) -> None:
        with self._rlock:  # estimates() reads the records from the thread pool
            rec = self._jobs.setdefault(ev["job"], {"job": ev["job"], "created_at": ev.get("at")})
            rec.update(ev)

    def _append(self, job_id: str, state: str, **fields) -> dict:
        ev = {"job": job_id, "state": state, "at": _iso(self.clock()), **fields}
        self.record_path.parent.mkdir(parents=True, exist_ok=True)
        with self.record_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(ev, ensure_ascii=False) + "\n")
        self._fold(ev)
        return ev

    def new_id(self) -> str:
        """The next job id: one more than any id the record, this server or any folder or spend
        line of a job names (`build/editor/jobs/<id>`, `build/modal/editor-<id>-<stamp>` and
        its spend line), or the editor's spend log names for this repo: a record lost while the
        results stay never gives an id again, nor does a repo folder removed and made again (the
        log knows a run with no result folder by its repo and id only)."""
        used = set(self._jobs) | self._issued
        jobs_dir = self.repo / JOBS_DIR
        if jobs_dir.is_dir():
            used |= {p.name for p in jobs_dir.iterdir() if JOB_ID.fullmatch(p.name)}
        results = self.repo / RESULTS_DIR
        if results.is_dir():
            used |= {j for p in results.iterdir() if (j := _result_job(p.name))}
        used |= {j for name in self._spend_out_dirs() if (j := _result_job(name))}
        logged, _ = self.budget.logged()  # an unreadable log refuses every job in the budget
        used |= {e["job"] for e in logged.values()
                 if e["repo"] == str(self.repo) and JOB_ID.fullmatch(e["job"])}  # fmt: skip
        jid = f"{max((int(j) for j in used), default=0) + 1:04d}"
        self._issued.add(jid)
        return jid

    def _spend_out_dirs(self) -> list[str]:
        """Every `out_dir` the repo's spend lines name (unreadable lines skipped)."""
        try:
            lines = (self.repo / RESULTS_DIR / "spend.jsonl").read_text().splitlines()
        except OSError:
            return []
        out = []
        for raw in lines:
            try:
                doc = json.loads(raw)
            except ValueError:
                continue
            if isinstance(doc, dict) and isinstance(doc.get("out_dir"), str):
                out.append(doc["out_dir"])
        return out

    # ---- reservations (budget.JobsView) -------------------------------------------------------

    def reserved(self) -> list[dict]:
        with self._rlock:
            return [{"job": j, "worst_usd": w} for j, w in self._reserved.items()]

    def estimates(self) -> list[dict]:
        """Ended jobs whose spend is their worst case, recorded with no spend line."""
        with self._rlock:
            return [{"job": j, "out_dir": r.get("out_dir"), "usd": r["usd"]}
                    for j, r in self._jobs.items()
                    if r["state"] in ENDED and r.get("estimate") is True
                    and not isinstance(r.get("usd"), bool) and isinstance(r.get("usd"), int | float)
                    and r["usd"] > 0]  # fmt: skip

    def _reserve(self, job_id: str, worst: float) -> None:
        with self._rlock:
            self._reserved[job_id] = worst

    def _release(self, job_id: str) -> None:
        with self._rlock:
            self._reserved.pop(job_id, None)

    # ---- the queue ----------------------------------------------------------------------------

    def _check_frozen(self, frozen: dict) -> dict:
        if not isinstance(frozen, dict):
            raise ValueError("frozen job must be a dict")
        run = frozen.get("run")
        if not isinstance(run, dict):
            raise ValueError("run must be {h_mm, max_iter, max_usd}")
        if not _bounded(run.get("h_mm"), 0.0, 1e3):
            raise ValueError(f"run.h_mm out of range: {run.get('h_mm')!r}")
        if not _bounded(run.get("max_iter"), 0, MAX_ITER_MAX, integer=True):
            raise ValueError(f"run.max_iter out of range: {run.get('max_iter')!r}")
        if not _bounded(run.get("max_usd"), 0.0, JOB_MAX_USD):
            raise ValueError(f"run.max_usd out of range: {run.get('max_usd')!r}")
        t = frozen.get("timeout_s")
        if not _bounded(t, MIN_TIMEOUT_S - 1, MAX_TIMEOUT_S, integer=True):
            raise ValueError(f"timeout_s out of range: {t!r}")
        w = frozen.get("worst_usd")
        if not _bounded(w, 0.0, JOB_MAX_USD) or abs(w - worst_case_usd(t)) > 1e-9:
            raise ValueError(f"worst_usd {w!r} is not the worst case of {t} s")
        if w > run["max_usd"]:
            raise ValueError(f"worst_usd {w} is over run.max_usd {run['max_usd']}")
        return {k: frozen.get(k) for k in FROZEN_KEYS}

    def enqueue(self, frozen: dict) -> dict:
        """Queue a confirmed job (its frozen scene is already in `job_dir`): its view.
        `frozen` carries FROZEN_KEYS and, when the caller took one, `job` (`new_id()`).

        Once started, only on the event loop's thread (an async handler, never a sync one or
        `to_thread`): the QUEUE_MAX check and the wake-up are not thread-safe, so any other
        thread gets RuntimeError."""
        if self._loop_thread is not None and threading.get_ident() != self._loop_thread:
            raise RuntimeError("Jobs.enqueue must be called on the event loop's thread")
        fields = self._check_frozen(frozen)
        if sum(1 for r in self._jobs.values() if r["state"] == "queued") >= QUEUE_MAX:
            raise QueueFull()
        jid = frozen.get("job") or self.new_id()
        if not isinstance(jid, str) or not JOB_ID.fullmatch(jid) or jid in self._jobs:
            raise ValueError(f"job id {jid!r} is not new")
        self._issued.add(jid)
        self._append(jid, "queued", **fields)
        self._wake.set()
        return self.get(jid)

    async def start(self) -> None:
        """Read the record, adopt or end the jobs it shows submitting or running, start the
        manager."""
        self.lock, self._wake = asyncio.Lock(), asyncio.Event()  # bound to the running loop
        self._loop_thread = threading.get_ident()
        self._load()
        self._log_unlogged()
        for jid, rec in list(self._jobs.items()):
            if rec["state"] not in ACTIVE:
                continue
            pgid = rec.get("pgid") or rec.get("pid")
            if pgid is None:  # it went down between the submitting line and the spawn's pid
                pgid = find_job_group(jid, self.repo)
                if pgid is not None:
                    self._append(jid, rec["state"], pid=pgid, pgid=pgid)
            if job_group_alive(pgid, jid, self.repo):
                self._reserve(jid, rec.get("worst_usd"))
                if not _bounded(rec.get("started_s"), 0.0, math.inf):  # an older record
                    self._append(jid, rec["state"], started_s=self.clock())
                if rec.get("stop"):
                    self._stopping.add(jid)
                    self._spawn(self._escalate(jid, self.clock() + STOP_GRACE_S))
                self._spawn(self._watch_group(jid, pgid))
            else:
                self._end(jid, None, adopted=True)
        self._manager = asyncio.create_task(self._manage())

    async def close(self) -> None:
        """Stop watching (the runners go on; the next `start` adopts them)."""
        tasks = [t for t in (self._manager, *self._tasks) if t is not None]
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._manager, self._tasks = None, set()
        self._loop_thread = None

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _manage(self) -> None:
        while True:
            self._wake.clear()
            try:
                await self._fill()
            except Exception as err:  # never let the one manager die
                self._error(f"대기열 관리자 오류: {type(err).__name__}: {err}")
            try:
                await asyncio.wait_for(self._wake.wait(), self.MANAGER_IDLE_S)
            except TimeoutError:
                pass

    async def _fill(self) -> None:
        async with self.lock:
            while sum(1 for r in self._jobs.values() if r["state"] in ACTIVE) < self.max_running:
                queued = sorted(j for j, r in self._jobs.items() if r["state"] == "queued")
                if not queued:
                    return
                await self._submit(queued[0])

    async def _submit(self, jid: str) -> None:
        """Repo check, budget check, reservation and subprocess of one queued job (under the
        lock). Every exit that does not leave a running process releases the reservation."""
        rec = self._jobs[jid]
        if not (self.job_dir(jid) / "scene.yaml").is_file():
            self._append(jid, "failed", reason="얼린 장면 파일(scene.yaml)이 없습니다", usd=0.0)
            return
        sha, dirty = await repo_state(self.repo)
        if dirty:
            self._append(jid, "failed", reason=dirty, repo_sha=sha, usd=0.0)
            return
        # one read of the budget: the check and the runner's --spent-usd are the same figures
        snap = await asyncio.to_thread(self.budget.snapshot)
        refusal = self.budget.refusal(rec["worst_usd"], rec["run"]["max_usd"], snap)
        if refusal:
            self._append(jid, "budget_refused", reason=refusal, repo_sha=sha, usd=0.0)
            return
        spent = snap["floor_usd"] + snap["reserved_usd"]  # this job is not reserved yet
        self._reserve(jid, rec["worst_usd"])
        # Recorded before the spawn: a server that dies in between never submits the job again
        # (the next start looks for its runner by command line, else ends it as aborted).
        try:
            self._append(jid, "submitting", repo_sha=sha, spent_usd=float(_usd4(spent)),
                         started_s=self.clock())  # fmt: skip
        except Exception:
            self._release(jid)
            raise
        try:
            argv = submit_command({**rec, "spent_usd": spent}, modal_command=self.modal_command)
            env = {**os.environ, "TRABEC_MODAL_UPLOAD": f"{JOBS_DIR}/{jid}"}
            with (self.job_dir(jid) / "log.txt").open("ab") as log:
                proc = subprocess.Popen(
                    argv, cwd=self.repo, env=env, stdin=subprocess.DEVNULL, stdout=log,
                    stderr=subprocess.STDOUT, start_new_session=True,
                )  # fmt: skip
        except Exception as err:
            self._release(jid)
            self._append(jid, "failed", reason=f"실행기를 띄우지 못했습니다: {err}",
                         repo_sha=sha, usd=0.0)  # fmt: skip
            return
        # The process runs: from here the job is active (never taken from the queue again) and
        # its watcher settles it, even if the record line cannot be written.
        self._procs[jid] = proc
        fields = {"pid": proc.pid, "pgid": proc.pid}
        try:
            self._append(jid, "submitting", **fields)
        except Exception as err:
            self._fold({"job": jid, "state": "submitting", "at": _iso(self.clock()), **fields})
            self._error(f"작업 {jid}: 기록하지 못했습니다: {type(err).__name__}: {err}")
        self._spawn(self._watch_child(jid, proc))

    # ---- watching and ending ------------------------------------------------------------------

    def _since(self, jid: str) -> int | None:
        """The whole second this job's runner may first have stamped a folder: its start
        (`started_s`), or its queued time when that is earlier or the start is not recorded."""
        rec = self._jobs.get(jid, {})
        times = []
        if _bounded(rec.get("started_s"), 0.0, math.inf):
            times.append(rec["started_s"])
        try:
            times.append(datetime.fromisoformat(rec.get("created_at")).timestamp())
        except (TypeError, ValueError):
            pass
        return math.floor(min(times)) if times else None

    def result_dir(self, jid: str) -> Path | None:
        """This job's result folder: the newest `editor-<id>-<stamp>` stamped at or after the
        job's start (`_since`). An older one is another run's that had the same id (a record
        lost), never this job's; a job with no known start has none."""
        since = self._since(jid)
        if since is None:
            return None
        base = self.repo / RESULTS_DIR
        prefix = f"{TAG_PREFIX}{jid}-"
        found = [p for p in base.glob(f"{prefix}*")
                 if p.is_dir() and (t := _stamp_s(p.name.removeprefix(prefix))) is not None
                 and t >= since]  # fmt: skip
        return max(found, key=lambda p: p.name) if found else None

    def _see_running(self, jid: str) -> None:
        if self._jobs[jid]["state"] == "submitting" and (d := self.result_dir(jid)):
            self._append(jid, "running", out_dir=d.name)

    async def _watch_child(self, jid: str, proc: subprocess.Popen) -> None:
        """Until the runner and every process of its group that runs this job are gone (a
        cancelled watcher, at shutdown, leaves them running for the next `start`)."""
        rc = None
        while True:
            if rc is None:
                rc = proc.poll()
            if rc is not None and not job_group_alive(proc.pid, jid, self.repo):
                break
            self._try(self._see_running, jid)
            self._try(self._stop_overdue, jid)
            await asyncio.sleep(self.POLL_S)
        try:
            self._end(jid, rc)
        finally:
            self._procs.pop(jid, None)
            self._settle(jid)

    async def _watch_group(self, jid: str, pgid: int) -> None:
        while job_group_alive(pgid, jid, self.repo):
            self._try(self._see_running, jid)
            self._try(self._stop_overdue, jid)
            await asyncio.sleep(self.REATTACH_POLL_S)
        try:
            self._end(jid, None, adopted=True)
        finally:
            self._settle(jid)

    def _try(self, fn, *args) -> None:
        try:
            fn(*args)
        except Exception as err:  # a full disk must not stop the watcher
            self._error(f"{fn.__name__}: {type(err).__name__}: {err}")

    def _end(self, jid: str, rc: int | None, adopted: bool = False) -> None:
        """`_finish`, and if that fails the job still ends (failed) and lets its money go."""
        try:
            self._finish(jid, rc, adopted)
        except Exception as err:
            self._error(f"작업 {jid}: 끝을 기록하지 못했습니다: {type(err).__name__}: {err}")
            reason = f"끝을 기록하지 못했습니다: {err}"
            # its worst case stays in the budget (an estimate) until a spend line replaces it
            ended = dict(reason=reason, usd=self._jobs[jid].get("worst_usd"), complete=False,
                         estimate=True)  # fmt: skip
            try:
                self._append(jid, "failed", **ended)
            except Exception:
                with self._rlock:  # memory at least
                    self._jobs[jid].update(state="failed", **ended)
        finally:
            try:
                self._log_spend(jid)
            finally:
                self._release(jid)

    # ---- the editor's spend log (budget.Budget.log_spend) -------------------------------------

    def _log_row(self, jid: str) -> dict | None:
        """The log entry of an ended job that spent something, else None."""
        rec = self._jobs[jid]
        usd = rec.get("usd")
        if rec["state"] not in ENDED or not _bounded(usd, 0.0, math.inf):
            return None
        return {"job": jid, "repo": str(self.repo), "out_dir": rec.get("out_dir"),
                "usd": float(usd), "estimate": rec.get("estimate") is True,
                "state": rec["state"], "at": _iso(self.clock())}  # fmt: skip

    def _log_spend(self, jid: str) -> None:
        """Log what job `jid` spent, once it ended (a failure is an error, never a crash)."""
        try:
            row = self._log_row(jid)
            if row is not None:
                self.budget.log_spend(row)
        except Exception as err:
            self._error(
                f"작업 {jid}: 편집기 지출 기록에 쓰지 못했습니다: {type(err).__name__}: {err}"
            )

    def _log_unlogged(self) -> None:
        """Log every ended job of the record that spent something and is not in the log yet
        (jobs that ended before the log existed, or whose line could not be written)."""
        try:
            logged, errors = self.budget.logged()
        except Exception as err:
            errors = [f"{type(err).__name__}: {err}"]
        if errors:  # never append to a log that cannot be read; the budget refuses meanwhile
            self._error(f"편집기 지출 기록을 읽지 못해 빠진 줄을 채우지 않았습니다: {errors[0]}")
            return
        for jid in sorted(self._jobs):
            row = self._log_row(jid)
            if row is not None and spend_log_key(row["repo"], jid, row["out_dir"]) not in logged:
                self._log_spend(jid)

    def _settle(self, jid: str) -> None:
        """After a watcher ended its job: no reservation, and the manager looks at the queue."""
        if self._jobs[jid]["state"] not in ACTIVE:
            self._release(jid)
            self._stopping.discard(jid)
        self._wake.set()

    def _spend_line(self, out_dir: str) -> dict | None:
        try:
            lines = (self.repo / RESULTS_DIR / "spend.jsonl").read_text().splitlines()
        except OSError:
            return None
        found = None
        for raw in lines:
            try:
                doc = json.loads(raw)
            except ValueError:
                continue
            usd = doc.get("usd") if isinstance(doc, dict) else None
            if (doc.get("out_dir") if isinstance(doc, dict) else None) == out_dir and \
                    not isinstance(usd, bool) and isinstance(usd, int | float) and \
                    math.isfinite(usd) and usd >= 0:  # fmt: skip
                found = doc
        return found

    def _label(self, jid: str, d: Path) -> dict:
        """{label, label_from} of result folder `d`: `media.folder_label` of its CASE_RUN records
        (`run_label`, the one rule); a folder that cannot be read is 미상."""
        try:
            label, source = media.folder_label(Root("editor", self.repo),
                                               self.budget.service.guard,
                                               f"{RESULTS_DIR}/{d.name}/{CASE_RUN}")  # fmt: skip
        except Exception as err:  # a broken record must not keep the job from ending
            self._error(f"작업 {jid}: 결과를 판정하지 못했습니다: {type(err).__name__}: {err}")
            label, source = "unknown", None
        return {"label": label, "label_from": source}

    def _finish(self, jid: str, rc: int | None, adopted: bool = False) -> None:
        """Record how job `jid` ended (its process is gone) and release its reservation."""
        try:
            rec = self._jobs[jid]
            if rec["state"] not in ACTIVE:
                return
            d = self.result_dir(jid)
            if d is not None and rec["state"] == "submitting":
                self._append(jid, "running", out_dir=d.name)
            summary = None
            if d is not None:
                try:
                    summary = json.loads((d / "summary.json").read_text())
                except (OSError, ValueError):
                    summary = None
            codes = summary.get("returncodes") if isinstance(summary, dict) else None
            ok_codes = isinstance(codes, list) and bool(codes) and all(c == 0 for c in codes)
            # every case ended, at least one with its design refused (no crash among them)
            cut_refused = (isinstance(codes, list) and CUT_REFUSED_RC in codes
                           and all(c in (0, CUT_REFUSED_RC) for c in codes))  # fmt: skip
            tail = log_tail(self.job_dir(jid) / "log.txt")
            refused = next((ln.strip() for ln in reversed(tail)
                            if ln.strip().endswith(NOT_STARTED)), None)  # fmt: skip
            if jid in self._stopping or rec.get("stop"):
                state, reason = "stopped", rec.get("stop_reason") or "중지 요청으로 멈췄습니다"
            elif refused and d is None:
                state, reason = "budget_refused", f"실행기가 거부했습니다: {refused}"
            elif summary is not None and ok_codes and rc in (0, None):
                state, reason = "done", None
            elif summary is not None and cut_refused and rc in (0, None):
                state = "refused"
                reason = (f"케이스별 종료 코드 {codes}: 계산은 끝났지만 FEM 확인에서 0/1 설계가 "
                          "거부되었습니다(하중과 지지가 이어지지 않는 등). "
                          "결과가 아닙니다")  # fmt: skip
            elif summary is not None:
                state, reason = "failed", f"케이스별 종료 코드 {codes}"
            elif adopted:
                state, reason = "aborted", ABORTED_REASON
            else:
                state, reason = (
                    "failed",
                    f"실행기가 종료 코드({rc})로 끝났습니다(summary.json 없음)",
                )
            if state == "failed" and stopped_by_limit(codes, tail):
                reason = f"제한 시간 {rec.get('timeout_s')}초를 넘겨 멈췄습니다"
            cause = last_exception(tail) if state == "failed" else None
            if cause:
                reason = f"{reason} · {cause}"
            fields = {"out_dir": d.name if d else rec.get("out_dir"), "reason": reason,
                      "phase": "editor"}  # fmt: skip
            if rc is not None:
                fields["returncode"] = rc
            line = self._spend_line(d.name) if d is not None else None
            if state == "budget_refused":
                fields.update(usd=0.0, complete=False, estimate=False)
            elif line is not None:
                fields.update(usd=float(line["usd"]), complete=line.get("complete") is True,
                              estimate=False,
                              billed=line.get("estimate") is False)  # fmt: skip
            else:
                fields.update(usd=rec.get("worst_usd"), complete=False, estimate=True)
            if d is not None:
                fields.update(self._label(jid, d))
            self._append(jid, state, **fields)
        finally:
            if self._jobs[jid]["state"] not in ACTIVE:
                self._release(jid)

    # ---- stopping -----------------------------------------------------------------------------

    def _signal(self, jid: str, sig: int) -> None:
        """`sig` to the job's process group, while its leader runs or a process of the group
        still runs this job's runner (never to a group whose number was reused)."""
        rec = self._jobs[jid]
        pgid = rec.get("pgid") or rec.get("pid")
        proc = self._procs.get(jid)
        if not ((proc is not None and proc.poll() is None)
                or job_group_alive(pgid, jid, self.repo)):  # fmt: skip
            return
        try:
            os.killpg(pgid, sig)
        except (ProcessLookupError, PermissionError):
            pass

    async def _escalate(self, jid: str, deadline: float) -> None:
        while self._jobs[jid]["state"] in ACTIVE:
            if self.clock() >= deadline:
                self._signal(jid, signal.SIGTERM)
                self._note(jid, stop="SIGTERM")
                return
            await asyncio.sleep(self.POLL_S)

    def _stop(self, jid: str, reason: str) -> None:
        """SIGINT now, SIGTERM after STOP_GRACE_S (once per job). The signals go first: a record
        that cannot be written (a full disk) never keeps a job from stopping."""
        if jid in self._stopping:
            return
        self._stopping.add(jid)
        self._signal(jid, signal.SIGINT)
        self._spawn(self._escalate(jid, self.clock() + STOP_GRACE_S))
        self._note(jid, stop="SIGINT", stop_reason=reason)

    def _note(self, jid: str, **fields) -> None:
        """An event in the job's current state; kept in memory when it cannot be written."""
        state = self._jobs[jid]["state"]
        try:
            self._append(jid, state, **fields)
        except Exception as err:
            self._fold({"job": jid, "state": state, "at": _iso(self.clock()), **fields})
            self._error(f"작업 {jid}: 기록하지 못했습니다: {type(err).__name__}: {err}")

    def _stop_overdue(self, jid: str) -> None:
        rec = self._jobs[jid]
        t, started = rec.get("timeout_s"), rec.get("started_s")
        if (rec["state"] in ACTIVE and _bounded(started, 0.0, math.inf)
                and self.clock() >= started + t + OVERDUE_ALLOWANCE_S):  # fmt: skip
            self._stop(
                jid,
                f"제한 시간 {t}초에 여유 {OVERDUE_ALLOWANCE_S:.0f}초를 더해도 끝나지 않아 "
                "멈췄습니다",
            )

    async def cancel(self, job_id: str) -> dict:
        """A queued job is cancelled; a submitting or running one gets SIGINT now and SIGTERM
        after STOP_GRACE_S (it becomes `stopped` when its process ends). Its view."""
        if job_id not in self._jobs:
            raise UnknownJob(job_id)
        async with self.lock:  # the manager is not between its checks and the subprocess
            rec = self._jobs[job_id]
            if rec["state"] == "queued":
                self._append(job_id, "cancelled", reason="대기 중에 취소했습니다", usd=0.0)
            elif rec["state"] in ACTIVE:
                self._stop(job_id, "중지 요청으로 멈췄습니다")
            else:
                raise NotCancellable(f"이미 끝난 작업입니다({STATE_KO[rec['state']]}).")
        return self.get(job_id)

    # ---- views --------------------------------------------------------------------------------

    def _root(self):
        return next((r for r in self.budget.service.roots() if r.path == self.repo), None)

    def _view(self, rec: dict, root, tail: bool) -> dict:
        jid = rec["job"]
        with self._rlock:
            reserved = self._reserved.get(jid, 0.0)
        live, files = None, {}
        out_dir = rec.get("out_dir")
        if out_dir and root is not None:
            run = self.repo / RESULTS_DIR / out_dir / CASE_RUN
            rel = f"{RESULTS_DIR}/{out_dir}/{CASE_RUN}"
            if (run / "live").is_dir():
                live = f"{root.id}/{rel}/live"
            files = {name: f"/files/{quote(root.id)}/{quote(f'{rel}/{name}')}"
                     for name in RESULT_FILES if (run / name).is_file()}  # fmt: skip
        view = {
            "id": jid,
            "state": rec["state"],
            "state_text": STATE_KO[rec["state"]],
            "stopping": jid in self._stopping or bool(rec.get("stop")),
            "label": rec.get("label"),
            "label_from": rec.get("label_from"),
            "reason": rec.get("reason"),
            **{k: rec.get(k) for k in ("draft", "rev", "digest", "run", "login", "worst_usd",
                                       "timeout_s", "repo_sha", "out_dir")},
            "reserved_usd": reserved,
            "usd": rec.get("usd"),
            "complete": rec.get("complete"),
            "estimate": rec.get("estimate"),
            "usd_from": usd_from(rec),
            "live": live,
            "files": files,
            "created_at": rec.get("created_at"),
            "updated_at": rec.get("at"),
        }  # fmt: skip
        if tail:
            view["log_tail"] = log_tail(self.job_dir(jid) / "log.txt")
        return view

    def recorded(self, job_id: str) -> bool:
        """True when the queue holds a record of `job_id` (whatever its view would say)."""
        with self._rlock:
            return job_id in self._jobs

    def get(self, job_id: str) -> dict:
        """One job: state, its Korean text, label, reserved and actual spend, live run id,
        result file URLs and the last LOG_TAIL_LINES lines of its log."""
        rec = self._jobs.get(job_id)
        if rec is None:
            raise UnknownJob(job_id)
        return self._view(rec, self._root(), tail=True)

    def list(self) -> list[dict]:
        """Every job, newest first, as `get` without the log."""
        root = self._root()
        return [self._view(self._jobs[j], root, tail=False)
                for j in sorted(self._jobs, key=int, reverse=True)]  # fmt: skip
