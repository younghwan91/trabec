"""The editor's job queue and each job's life, against the fake `modal` (tests/dashboard/
fake_modal.py): no Modal, no spend. The repo is a git repository in tmp_path with an empty
cloud/modal_p0.py committed, one of the dashboard's roots (skipped where there is no git).

No test depends on which process is faster: what it is about (the job's record) is written before
the runner starts, as the queue does it; a runner that must still be there runs until the test
says so (`FAKE_MODAL_UNTIL`); and a wait ends when its condition holds: LIMIT_S only ends a test
that has failed. What sleeps gives something wrong the time to happen; a slow machine can only
miss it."""

from __future__ import annotations

import asyncio
import gc
import importlib.util
import io
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from dashboard.config import parse
from dashboard.editor.budget import Budget, NoJobs
from dashboard.editor.cost import worst_case_usd
from dashboard.editor.jobs import (
    QUEUE_MAX,
    Jobs,
    NotCancellable,
    QueueFull,
    is_job_process,
    log_tail,
    submit_command,
    usd_from,
)
from dashboard.live import live_frame
from dashboard.prs import PrCache
from dashboard.service import Service

FAKE = Path(__file__).with_name("fake_modal.py")
FAKE_CMD = (sys.executable, str(FAKE))
W = worst_case_usd(214)  # the worst case of a 0.05 USD job (T = 214 s)
FAKE_USD = 0.0123  # fake_modal.USD
LIMIT_S = 60.0  # a condition not met by then never will be

JOB = {"job": "0007", "run": {"h_mm": 2.5, "max_iter": 80, "max_usd": 0.05}, "timeout_s": 214,
       "spent_usd": 1.35}  # fmt: skip
EXPECTED_ARGV = [
    "uv", "run", "--extra", "cloud", "modal", "run", "cloud/modal_p0.py", "--entry",
    "-m trabec.cli", "--common",
    "p0 run build/editor/jobs/0007/scene.yaml --out out/run --h 2.5 --max-iter 80 "
    "--max-seconds 154 --live",
    "--gpu", "none", "--cpu", "8", "--timeout", "214", "--max-usd", "0.05", "--budget-usd",
    "10.0", "--spent-usd", "1.3500", "--tag", "editor-0007",
]  # fmt: skip


def run(coro):
    return asyncio.run(coro)


class Clock:
    """Wall time at its start, then moved only by `advance` (the runner stamps its result folder
    with the wall clock, and a job takes only a folder stamped at or after its start)."""

    def __init__(self, t: float | None = None):
        self.t = time.time() if t is None else t

    def __call__(self) -> float:
        return self.t

    def advance(self, s: float) -> None:
        self.t += s


def _git(repo: Path, *args: str) -> str:
    # a throwaway test repository: its own identity, no user hooks
    env = {**os.environ, "GIT_AUTHOR_NAME": "test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
           "GIT_COMMITTER_NAME": "test", "GIT_COMMITTER_EMAIL": "test@example.invalid"}  # fmt: skip
    return subprocess.run(["git", "-c", "core.hooksPath=/dev/null", *args], cwd=repo, env=env,
                          check=True, capture_output=True, text=True).stdout  # fmt: skip


def _make_repo(r: Path) -> Path:
    """An editor repo at `r`: a git repository with an empty cloud/modal_p0.py committed."""
    if shutil.which("git") is None:  # the Modal test image has no git; CI and local runs do
        pytest.skip("needs git")
    (r / "cloud").mkdir(parents=True)
    (r / "cloud" / "modal_p0.py").write_text("")
    (r / "docs").mkdir()
    (r / "docs" / "ledger.md").write_text("# Ledger\n\nModal spend so far: 1.0000 USD of 10.00.\n")
    (r / ".gitignore").write_text("build/\n")
    _git(r, "init", "-q")
    _git(r, "add", "-A")
    _git(r, "commit", "-q", "-m", "init")
    return r.resolve()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return _make_repo(tmp_path / "roots" / "wt")


@pytest.fixture
def make_jobs(repo, tmp_path, monkeypatch):
    """Jobs over `repo` with the fake modal; every process it started is killed afterwards."""
    monkeypatch.setenv("FAKE_MODAL_MODE", "ok")
    monkeypatch.delenv("FAKE_MODAL_SECONDS", raising=False)
    monkeypatch.delenv("FAKE_MODAL_UNTIL", raising=False)
    extra: list[int] = []

    repos = {repo}

    def make(budget_usd: float = 0.50, max_running: int = 2, at: Path | None = None,
             spend_log: Path | None = None) -> Jobs:  # fmt: skip
        r = repo if at is None else at  # `at`: another repo, as a second dashboard's
        repos.add(r)
        data = {
            "paths": {"roots": [str(r)], "state": str(tmp_path / "none.json"),
                      "ledger": [str(r / "docs" / "ledger.md")]},
            "editor": {"budget_usd": budget_usd},
        }  # fmt: skip
        service = Service(parse(data), prs=PrCache(None, runner=lambda a: "[]"))
        log = spend_log or tmp_path / "state" / "editor-spend.jsonl"
        budget = Budget(service, service.config.editor, NoJobs(), spend_log=log)
        jobs = Jobs(r, budget, max_running=max_running, modal_command=FAKE_CMD, clock=Clock())
        jobs.POLL_S = 0.02
        jobs.REATTACH_POLL_S = 0.05
        jobs.MANAGER_IDLE_S = 0.05
        return jobs

    make.extra = extra
    yield make
    pids = set(extra)  # the records name every runner a Jobs started (no reference kept here)
    for r in repos:
        record = r / "build" / "editor" / "jobs.jsonl"
        if not record.exists():
            continue
        for line in record.read_text().splitlines():
            try:
                pid = json.loads(line).get("pid")
            except (ValueError, AttributeError):
                continue
            if isinstance(pid, int):
                pids.add(pid)
    for pid in pids:
        try:
            os.killpg(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


@pytest.fixture
def jobs_fake(make_jobs) -> Jobs:
    return make_jobs()


def frozen(jobs: Jobs, max_usd: float = 0.05, timeout_s: int = 214) -> dict:
    jid = jobs.new_id()
    d = jobs.job_dir(jid)
    d.mkdir(parents=True)
    (d / "scene.yaml").write_text("schema: trabec.scene/1\n")
    return {"job": jid, "draft": "d1", "rev": 1, "file_sha256": "ab" * 32,
            "digest": "sha256:" + "cd" * 32, "run": {"h_mm": 2.5, "max_iter": 80,
            "max_usd": max_usd}, "worst_usd": worst_case_usd(timeout_s), "timeout_s": timeout_s,
            "login": "owner@github", "credential": "c" * 16}  # fmt: skip


def events(jobs: Jobs, jid: str) -> list[dict]:
    lines = jobs.record_path.read_text().splitlines()
    return [e for e in map(json.loads, lines) if e["job"] == jid]


def states(jobs: Jobs, jid: str) -> list[str]:
    out: list[str] = []
    for e in events(jobs, jid):
        if not out or out[-1] != e["state"]:
            out.append(e["state"])
    return out


async def until(pred, timeout: float = LIMIT_S):
    t0 = time.monotonic()
    while not pred():
        if time.monotonic() - t0 > timeout:
            raise AssertionError("timed out waiting")
        await asyncio.sleep(0.02)


def wait_for(pred) -> None:
    """`until` where no event loop runs."""
    t0 = time.monotonic()
    while not pred():
        assert time.monotonic() - t0 < LIMIT_S, "timed out waiting"
        time.sleep(0.02)


def state(jobs: Jobs, jid: str) -> str:
    return jobs.get(jid)["state"]


async def finish(jobs: Jobs, f: dict | None = None) -> dict:
    """Start the queue, run one job to its end, its view."""
    await jobs.start()
    try:
        jid = jobs.enqueue(f or frozen(jobs))["id"]
        await until(lambda: state(jobs, jid) not in ("queued", "submitting", "running"))
        return jobs.get(jid)
    finally:
        await jobs.close()


# ---- the command ------------------------------------------------------------------------------


def test_submit_command_is_exact():
    assert submit_command(JOB) == EXPECTED_ARGV


def test_spent_is_rounded_up_never_down():
    assert submit_command({**JOB, "spent_usd": 1.23451})[-3] == "1.2346"
    assert submit_command({**JOB, "spent_usd": 0.0})[-3] == "0.0000"


# ---- the life of a job ------------------------------------------------------------------------


def test_an_amount_names_what_it_is():
    """`estimate` marks the worst case alone, so the view says whose amount `usd` is: the runner's
    spend line is an estimate too unless the line itself says it was billed."""
    recs = [{"usd": 0.05, "estimate": True}, {"usd": 0.004, "estimate": False},
            {"usd": 0.004, "estimate": False, "billed": True}, {"usd": 0.0, "estimate": False},
            {"usd": None}, {}]  # fmt: skip
    assert [usd_from(r) for r in recs] == ["worst", "runner", "bill", None, None, None]


def test_queued_to_done(jobs_fake):
    v = run(finish(jobs_fake))
    jid = v["id"]
    assert jid == "0001"
    assert states(jobs_fake, jid) == ["queued", "submitting", "running", "done"]
    assert v["usd"] == pytest.approx(FAKE_USD) and v["complete"] is True and v["estimate"] is False
    assert v["usd_from"] == "runner"
    last = events(jobs_fake, jid)[-1]
    assert last["phase"] == "editor" and last["out_dir"].startswith("editor-0001-")
    first, spawned = [e for e in events(jobs_fake, jid) if e["state"] == "submitting"]
    assert "pid" not in first and len(first["repo_sha"]) == 40  # written before the spawn
    assert first["spent_usd"] == pytest.approx(1.0)  # the ledger floor; nothing else reserved
    assert spawned["pgid"] == spawned["pid"]
    assert jobs_fake.reserved() == [] and v["reserved_usd"] == 0.0
    assert set(v["files"]) == {"design.stl", "scene.json", "history.json"}
    assert v["files"]["design.stl"].startswith("/files/wt/build/modal/editor-0001-")
    assert v["live"].startswith("wt/build/modal/editor-0001-") and v["live"].endswith("/live")
    service = jobs_fake.budget.service
    frame = live_frame(service.roots(), service.guard, v["live"], now=time.time())
    assert frame["is_result"] is False and frame["rho_file"].startswith("rho-")
    tail = "\n".join(v["log_tail"])
    assert "upload build/editor/jobs/0001" in tail and f"cwd {jobs_fake.repo}" in tail
    assert "--tag editor-0001" in tail


def test_cancel_queued(jobs_fake):
    async def go():
        jid = jobs_fake.enqueue(frozen(jobs_fake))["id"]  # the manager has not started
        v = await jobs_fake.cancel(jid)
        assert v["state"] == "cancelled" and v["usd"] == 0.0
        await jobs_fake.start()
        await asyncio.sleep(0.2)
        await jobs_fake.close()
        assert states(jobs_fake, jid) == ["queued", "cancelled"]
        with pytest.raises(NotCancellable):
            await jobs_fake.cancel(jid)

    run(go())


def test_stop_running_sends_sigint_then_sigterm(jobs_fake, monkeypatch):
    monkeypatch.setenv("FAKE_MODAL_MODE", "hang")

    async def go():
        await jobs_fake.start()
        try:
            jid = jobs_fake.enqueue(frozen(jobs_fake))["id"]
            await until(lambda: state(jobs_fake, jid) == "running")
            assert jobs_fake.reserved() == [{"job": jid, "worst_usd": W}]
            v = await jobs_fake.cancel(jid)
            assert v["stopping"] and v["state"] == "running"
            log = jobs_fake.job_dir(jid) / "log.txt"
            await until(lambda: "SIGINT ignored" in log.read_text())
            await asyncio.sleep(0.3)  # 30 s have not passed on the clock: no SIGTERM yet
            assert state(jobs_fake, jid) == "running"
            jobs_fake.clock.advance(31)
            await until(lambda: state(jobs_fake, jid) == "stopped")
            v = jobs_fake.get(jid)
        finally:
            await jobs_fake.close()
        assert [e.get("stop") for e in events(jobs_fake, jid) if e.get("stop")] == [
            "SIGINT", "SIGTERM"]  # fmt: skip
        assert events(jobs_fake, jid)[-1]["returncode"] == -signal.SIGTERM
        assert v["usd"] == pytest.approx(W) and v["estimate"] is True and v["complete"] is False
        assert jobs_fake.reserved() == []
        # no spend line: the worst case stays in the floor until a line or the ledger covers it
        assert jobs_fake.estimates() == [{"job": jid, "out_dir": v["out_dir"], "usd": W}]
        snap = jobs_fake.budget.snapshot()
        assert snap["floor_usd"] == pytest.approx(1.0 + W)
        assert snap["editor_used_usd"] == pytest.approx(W)

    run(go())


def test_a_job_past_its_timeout_is_stopped(jobs_fake, monkeypatch):
    """A client that hangs (the Modal function ended at T) is stopped at T + 300 s."""
    monkeypatch.setenv("FAKE_MODAL_MODE", "hang")

    async def go():
        await jobs_fake.start()
        try:
            jid = jobs_fake.enqueue(frozen(jobs_fake))["id"]
            await until(lambda: state(jobs_fake, jid) == "running")
            jobs_fake.clock.advance(214 + 299)
            await asyncio.sleep(0.2)
            assert not jobs_fake.get(jid)["stopping"]
            jobs_fake.clock.advance(2)
            await until(lambda: jobs_fake.get(jid)["stopping"])
            log = jobs_fake.job_dir(jid) / "log.txt"
            await until(lambda: "SIGINT ignored" in log.read_text())
            jobs_fake.clock.advance(31)
            await until(lambda: state(jobs_fake, jid) == "stopped")
            return jobs_fake.get(jid)
        finally:
            await jobs_fake.close()

    v = run(go())
    assert (
        v["reason"].startswith("제한 시간 ")
        and "여유 " in v["reason"]
        and v["usd"] == pytest.approx(W)
    )
    assert jobs_fake.reserved() == []


def test_a_record_that_cannot_be_written_does_not_block_the_stop(jobs_fake, monkeypatch):
    monkeypatch.setenv("FAKE_MODAL_MODE", "hang")
    append = jobs_fake._append

    def full_disk(jid, state, **fields):
        if "stop" in fields:
            raise OSError(28, "No space left on device")
        return append(jid, state, **fields)

    async def go():
        await jobs_fake.start()
        try:
            jid = jobs_fake.enqueue(frozen(jobs_fake))["id"]
            await until(lambda: state(jobs_fake, jid) == "running")
            monkeypatch.setattr(jobs_fake, "_append", full_disk)
            v = await jobs_fake.cancel(jid)
            assert v["stopping"]
            log = jobs_fake.job_dir(jid) / "log.txt"
            await until(lambda: "SIGINT ignored" in log.read_text())
            jobs_fake.clock.advance(31)
            await until(lambda: state(jobs_fake, jid) == "stopped")
            return jid
        finally:
            await jobs_fake.close()

    jid = run(go())
    assert events(jobs_fake, jid)[-1]["returncode"] == -signal.SIGTERM
    assert any("No space left" in e for e in jobs_fake.errors)
    assert jobs_fake.reserved() == []


def test_stop_with_sigint_records_the_incomplete_spend_line(jobs_fake, monkeypatch, tmp_path):
    monkeypatch.setenv("FAKE_MODAL_UNTIL", str(tmp_path / "never"))

    async def go():
        await jobs_fake.start()
        try:
            jid = jobs_fake.enqueue(frozen(jobs_fake))["id"]
            await until(lambda: state(jobs_fake, jid) == "running")
            await jobs_fake.cancel(jid)
            await until(lambda: state(jobs_fake, jid) == "stopped")
            return jobs_fake.get(jid), events(jobs_fake, jid)
        finally:
            await jobs_fake.close()

    v, evs = run(go())
    assert evs[-1]["returncode"] == 130
    assert v["usd"] == pytest.approx(W) and v["complete"] is False and v["estimate"] is False
    assert [e.get("stop") for e in evs if e.get("stop")] == ["SIGINT"]
    assert jobs_fake.reserved() == []


def test_failed_run(jobs_fake, monkeypatch):
    monkeypatch.setenv("FAKE_MODAL_MODE", "fail")
    v = run(finish(jobs_fake))
    assert v["state"] == "failed" and "[1]" in v["reason"]
    assert v["usd"] == pytest.approx(FAKE_USD) and v["complete"] is True
    assert jobs_fake.reserved() == []


def test_a_refused_design_is_a_finished_job_but_no_result(jobs_fake, monkeypatch):
    """Case code 3 (`trabec.cli` EXIT_REFUSED: the 0/1 design was refused) ends as `refused`:
    neither done nor failed, its files listed, its spend booked as a done job's, its label media's
    (never a result), and the job counts as ended."""
    from dashboard import media
    from dashboard.editor.jobs import CUT_REFUSED_RC, ENDED, STATE_KO

    monkeypatch.setenv("FAKE_MODAL_MODE", "cut_refused")
    v = run(finish(jobs_fake))
    assert states(jobs_fake, v["id"]) == ["queued", "submitting", "running", "refused"]
    assert v["state_text"] == STATE_KO["refused"] == "0/1 거부 — 결과 아님"
    assert f"[{CUT_REFUSED_RC}]" in v["reason"] and "결과가 아닙니다" in v["reason"]
    assert set(v["files"]) == {"design.stl", "scene.json", "history.json"}
    assert v["usd"] == pytest.approx(FAKE_USD) and v["complete"] is True and v["estimate"] is False
    assert jobs_fake.reserved() == [] and v["reserved_usd"] == 0.0
    assert v["label"] in (*media.NOT_A_RESULT, "synthetic")
    assert "refused" in ENDED
    with pytest.raises(NotCancellable):
        run(jobs_fake.cancel(v["id"]))


def _result_name(jobs: Jobs, jid: str) -> str:
    """A result folder of job `jid` stamped now by the queue's clock (a fixed stamp would be
    older than the job's start on any later day, so not its own)."""
    return f"editor-{jid}-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime(jobs.clock()))}"


def test_a_refused_and_a_crashed_case_is_failed(jobs_fake, monkeypatch):
    """Only cases that all ended (0 or the refused code) make a refused job: any other code among
    them is a failure."""
    jid = jobs_fake.enqueue(frozen(jobs_fake))["id"]
    d = jobs_fake.repo / "build" / "modal" / _result_name(jobs_fake, jid)
    d.mkdir(parents=True)
    (d / "summary.json").write_text(json.dumps({"returncodes": [3, 1]}))
    jobs_fake._append(jid, "running", out_dir=d.name)
    jobs_fake._reserve(jid, W)
    jobs_fake._end(jid, 0)
    assert state(jobs_fake, jid) == "failed"
    assert "[3, 1]" in jobs_fake.get(jid)["reason"]  # by its summary, not for lack of one


def _failed_with_log(jobs: Jobs, log: str, codes: list | None) -> dict:
    """A job whose runner ended with `log` in log.txt and `codes` in summary.json (None: none)."""
    jid = jobs.enqueue(frozen(jobs))["id"]
    (jobs.job_dir(jid) / "log.txt").write_text(log)
    d = jobs.repo / "build" / "modal" / _result_name(jobs, jid)
    d.mkdir(parents=True)
    if codes is not None:
        (d / "summary.json").write_text(json.dumps({"returncodes": codes}))
    jobs._append(jid, "running", out_dir=d.name)
    jobs._reserve(jid, W)
    jobs._end(jid, 0 if codes is not None else 2)
    return jobs.get(jid)


def test_a_failed_job_says_the_exception_its_log_ends_with(jobs_fake):
    """The reason of a failed job names its cause, the last exception line of its log (a case's
    traceback, as the runner prints it), not only the return codes; long lines are cut."""
    long = "ValueError: problem: missing keys " + "x" * 600
    log = ("== case 0 rc=1 8.2 s\n   on none: -m trabec.cli p0 run scene.yaml\nTraceback (most "
           "recent call last):\n  File \"cli.py\", line 1\nKeyError: 'h_mm'\n" + long + "\n\n"
           '{"returncodes": [1]}\n-> build/modal/x\n✓ App completed.\n')  # fmt: skip
    v = _failed_with_log(jobs_fake, log, [1])
    assert v["state"] == "failed"
    assert v["reason"].startswith("케이스별 종료 코드 [1]")
    assert "ValueError: problem: missing keys" in v["reason"] and "KeyError" not in v["reason"]
    assert len(v["reason"]) < 400
    plain = _failed_with_log(jobs_fake, "== case 0 rc=1\nno exception here\n", [1])
    assert plain["reason"] == "케이스별 종료 코드 [1]"
    crashed = _failed_with_log(jobs_fake, "Traceback\nOSError: [Errno 28] No space left\n", None)
    assert crashed["state"] == "failed" and "OSError: [Errno 28] No space left" in crashed["reason"]


def test_a_job_stopped_by_its_limit_says_the_limit(jobs_fake):
    """The runner's log line for a stopped case is no exception and its code is None: the reason is
    the limit, not an error to look for. A crash beside it stays an error."""
    line = "== case 0 rc=None 214.3 s\n   on none: -m trabec.cli p0 run\n   timed out after 214 s\n"
    for log, codes in ((line, [None]), ("== case 0 rc=None 214.3 s\n", [None]), (line, None)):
        v = _failed_with_log(jobs_fake, log, codes)
        assert (v["state"], v["reason"]) == ("failed", "제한 시간 214초를 넘겨 멈췄습니다")
    v = _failed_with_log(jobs_fake, line, [None, 1])
    assert v["reason"] == "케이스별 종료 코드 [None, 1]"
    v = _failed_with_log(jobs_fake, line + "ValueError: x\n", [None])
    assert v["reason"].endswith("ValueError: x")


def test_runner_crash_without_a_spend_line_records_the_worst_case(jobs_fake, tmp_path):
    crash = tmp_path / "crash.py"
    crash.write_text("import sys; print('boom', flush=True); sys.exit(3)\n")
    jobs_fake.modal_command = (sys.executable, str(crash))
    v = run(finish(jobs_fake))
    assert v["state"] == "failed" and "3" in v["reason"]
    assert v["usd"] == pytest.approx(W) and v["estimate"] is True and v["usd_from"] == "worst"
    assert jobs_fake.reserved() == []


def test_an_end_that_cannot_be_written_keeps_the_worst_case_in_the_budget(jobs_fake, monkeypatch):
    jid = jobs_fake.enqueue(frozen(jobs_fake))["id"]
    jobs_fake._append(jid, "running", out_dir=f"editor-{jid}-20261222T120000Z")
    jobs_fake._reserve(jid, W)

    def broken(*args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(jobs_fake, "_finish", broken)
    monkeypatch.setattr(jobs_fake, "_append", broken)
    jobs_fake._end(jid, None)  # both writes fail: the end lives in memory only
    rec = jobs_fake._jobs[jid]
    assert rec["state"] == "failed" and rec["complete"] is False and rec["estimate"] is True
    assert jobs_fake.reserved() == []
    assert jobs_fake.estimates() == [{"job": jid, "out_dir": rec["out_dir"], "usd": W}]


def test_runner_that_cannot_start_releases(jobs_fake, tmp_path):
    jobs_fake.modal_command = (str(tmp_path / "no-such-modal"),)
    v = run(finish(jobs_fake))
    assert v["state"] == "failed" and "실행기를 띄우지 못했습니다" in v["reason"]
    assert v["usd"] == 0.0 and jobs_fake.reserved() == []


def test_unconverged_run_is_done_not_judged_here(jobs_fake, monkeypatch):
    monkeypatch.setenv("FAKE_MODAL_MODE", "unconverged")
    v = run(finish(jobs_fake))
    # the state says the runner ended; the label is media.run_label's (test_editor_labels.py),
    # and the fake's records say synthetic
    assert v["state"] == "done" and v["label"] == "synthetic"


def test_runner_budget_refusal(jobs_fake, monkeypatch):
    monkeypatch.setenv("FAKE_MODAL_MODE", "refuse")
    v = run(finish(jobs_fake))
    assert v["state"] == "budget_refused" and v["reason"].endswith("; not started")
    assert v["usd"] == 0.0 and v["out_dir"] is None
    assert jobs_fake.reserved() == []


def test_the_refusal_and_the_spent_usd_come_from_one_budget_read(jobs_fake):
    """The check and the runner's --spent-usd use the same snapshot (a second
    read could see other spend than the one the check passed on)."""
    real, seen = jobs_fake.budget.snapshot, []

    def snapshot():
        s = real()
        if seen:  # the files moved between two reads
            s = {**s, "floor_usd": s["floor_usd"] + 5.0}
        seen.append(s)
        return s

    jobs_fake.budget.snapshot = snapshot
    v = run(finish(jobs_fake))
    assert v["state"] == "done" and len(seen) == 1, seen
    spent = [e["spent_usd"] for e in events(jobs_fake, v["id"]) if "spent_usd" in e]
    assert spent == [pytest.approx(seen[0]["floor_usd"] + seen[0]["reserved_usd"])]


def test_max_running_and_queue_limit(make_jobs, monkeypatch):
    monkeypatch.setenv("FAKE_MODAL_MODE", "hang")
    jobs = make_jobs(max_running=2)

    async def go():
        await jobs.start()
        try:
            ids = [jobs.enqueue(frozen(jobs))["id"] for _ in range(2)]
            await until(lambda: all(state(jobs, j) == "running" for j in ids))
            ids += [jobs.enqueue(frozen(jobs))["id"] for _ in range(QUEUE_MAX)]
            await asyncio.sleep(0.3)  # the manager had time to take more if it would
            got = [state(jobs, j) for j in ids]
            assert got == ["running"] * 2 + ["queued"] * QUEUE_MAX
            assert len(jobs.reserved()) == 2
            with pytest.raises(QueueFull):
                jobs.enqueue(frozen(jobs))
            await jobs.cancel(ids[0])  # a slot frees: the next queued job starts
            jobs.clock.advance(31)
            await until(lambda: state(jobs, ids[0]) == "stopped")
            await until(lambda: state(jobs, ids[2]) == "running")
            assert state(jobs, ids[3]) == "queued" and len(jobs.reserved()) == 2
        finally:
            await jobs.close()

    run(go())


@pytest.mark.parametrize("n", [0, 5, True, 2.0])
def test_max_running_is_one_to_four(make_jobs, n):
    with pytest.raises(ValueError):
        make_jobs(max_running=n)


def test_two_submissions_one_slot_of_money(make_jobs, monkeypatch):
    # editor cap leaves room for one W: two enqueues at once -> exactly one submitting,
    # one budget_refused
    monkeypatch.setenv("FAKE_MODAL_MODE", "hang")
    jobs = make_jobs(budget_usd=0.08)

    async def go():
        a, b = frozen(jobs), frozen(jobs)
        jobs.enqueue(a)
        jobs.enqueue(b)
        await jobs.start()
        try:
            await until(lambda: all(state(jobs, j) != "queued" for j in (a["job"], b["job"])))
            got = sorted([state(jobs, a["job"]), state(jobs, b["job"])])
            assert got == ["budget_refused", "submitting"] or got == ["budget_refused", "running"]
            refused = next(j for j in (a["job"], b["job"])
                           if state(jobs, j) == "budget_refused")  # fmt: skip
            assert "편집기 상한" in jobs.get(refused)["reason"]
            assert len(jobs.reserved()) == 1
            assert "submitting" not in states(jobs, refused)
        finally:
            await jobs.close()

    run(go())


def test_dirty_src_is_refused(jobs_fake, repo):
    (repo / "src").mkdir()
    (repo / "src" / "edit.py").write_text("x = 1\n")
    v = run(finish(jobs_fake))
    assert v["state"] == "failed" and "src/edit.py" in v["reason"]
    assert v["usd"] == 0.0 and jobs_fake.reserved() == []
    assert not (jobs_fake.job_dir(v["id"]) / "log.txt").exists()  # nothing was started


def test_dirty_cloud_is_refused_but_other_paths_are_not(jobs_fake, repo):
    (repo / "notes.txt").write_text("not code\n")
    assert run(finish(jobs_fake))["state"] == "done"
    (repo / "cloud" / "modal_p0.py").write_text("changed = True\n")
    v = run(finish(jobs_fake))
    assert v["state"] == "failed" and "cloud/modal_p0.py" in v["reason"]


def test_a_stuck_git_is_killed_and_refuses(repo, tmp_path, monkeypatch):
    import dashboard.editor.jobs as jobs_mod

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    git = bin_dir / "git"
    git.write_text("#!/bin/sh\nexec sleep 600\n")
    git.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(jobs_mod, "GIT_TIMEOUT_S", 0.3)
    started, spawn = [], asyncio.create_subprocess_exec

    async def seen(*args, **kwargs):
        started.append(await spawn(*args, **kwargs))
        return started[-1]

    monkeypatch.setattr(asyncio, "create_subprocess_exec", seen)
    sha, reason = run(jobs_mod.repo_state(repo))
    assert sha is None and "끝나지 않음" in reason
    # killed, and waited for: it never came to its own end
    assert [p.returncode for p in started] == [-signal.SIGKILL]


def test_enqueue_checks_the_frozen_job(jobs_fake):
    for bad in (dict(worst_usd=0.01), dict(timeout_s=600), dict(timeout_s=True),
                dict(run={"h_mm": 2.5, "max_iter": 80, "max_usd": 10**400}),
                dict(run={"h_mm": float("nan"), "max_iter": 80, "max_usd": 0.05}),
                dict(run={"h_mm": 2.5, "max_iter": 301, "max_usd": 0.05}),
                dict(run={"h_mm": 2.5, "max_iter": 80, "max_usd": 0.04})):  # W > cap  # fmt: skip
        with pytest.raises(ValueError):
            jobs_fake.enqueue({**frozen(jobs_fake), **bad})
    assert not jobs_fake.record_path.exists()


def test_ids_are_the_record_max_plus_one(jobs_fake):
    a = jobs_fake.enqueue(frozen(jobs_fake))["id"]
    b = jobs_fake.new_id()
    assert (a, b) == ("0001", "0002")
    jobs_fake.record_path.write_text(json.dumps({"job": "0041", "state": "done", "at": "x"}) + "\n")
    jobs_fake._load()
    assert jobs_fake.new_id() == "0042"


def _log_rows(jobs: Jobs) -> list[dict]:
    p = jobs.budget.spend_log
    return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


def test_an_ended_jobs_spend_is_logged_outside_the_repo(jobs_fake, make_jobs):
    """The editor cap still counts a job's spend once its worktree (and so its
    spend file) is gone; a start logs the ended jobs the log does not have yet, once."""
    v = run(finish(jobs_fake))
    rows = _log_rows(jobs_fake)
    assert [{k: r[k] for k in ("job", "repo", "out_dir", "usd", "estimate")} for r in rows] == [
        {"job": v["id"], "repo": str(jobs_fake.repo), "out_dir": v["out_dir"], "usd": FAKE_USD,
         "estimate": False}]  # fmt: skip
    assert not jobs_fake.budget.spend_log.is_relative_to(jobs_fake.repo)
    shutil.rmtree(jobs_fake.repo / "build" / "modal")  # the results went with their worktree
    assert jobs_fake.budget.snapshot()["editor_used_usd"] == pytest.approx(FAKE_USD)

    jobs_fake.budget.spend_log.unlink()  # a job that ended before the log existed
    again = make_jobs()
    for _ in range(2):
        run(again.start())
        run(again.close())
    assert [r["job"] for r in _log_rows(again)] == [v["id"]]


def test_a_job_that_spent_nothing_is_not_logged(jobs_fake, monkeypatch):
    monkeypatch.setenv("FAKE_MODAL_MODE", "refuse")
    assert run(finish(jobs_fake))["usd"] == 0.0
    assert _log_rows(jobs_fake) == []


def test_ids_count_result_folders_and_spend_lines_too(jobs_fake):
    """A record lost (build/editor deleted, build/modal kept) never gives an id again whose
    result folder or spend line is still there."""
    modal = jobs_fake.repo / "build" / "modal"
    (modal / "editor-0007-20261201T000000Z").mkdir(parents=True)
    (modal / "editor-x-20261201T000000Z").mkdir()  # not a job's folder
    assert jobs_fake.new_id() == "0008"
    with (modal / "spend.jsonl").open("a") as fh:
        fh.write(json.dumps({"out_dir": "editor-0011-20261201T000000Z", "usd": 0.01}) + "\n")
        fh.write("not json\n")
    assert jobs_fake.new_id() == "0012"


def test_ids_count_the_spend_log_too(jobs_fake, tmp_path):
    """A worktree removed with its build/ and made again at the same path starts with no trace of
    its jobs but the log. An id given again would share the log entry of the older job (a run
    with no result folder is known by repo and id only), so its spend would not be counted."""
    crash = tmp_path / "crash.py"
    crash.write_text("raise SystemExit(3)\n")
    jobs_fake.modal_command = (sys.executable, str(crash))
    log = jobs_fake.budget
    log.log_spend({"job": "0099", "repo": "/another/repo", "out_dir": None, "usd": 0.01,
                   "estimate": True})  # fmt: skip
    log.log_spend({"job": "0001", "repo": str(jobs_fake.repo), "out_dir": None, "usd": W,
                   "estimate": True})  # fmt: skip
    assert run(finish(jobs_fake))["id"] == "0002"  # ids are per repo: not 0100
    assert jobs_fake.budget.snapshot()["editor_used_usd"] == pytest.approx(0.01 + 2 * W)


def _stale_result(jobs: Jobs, jid: str, stamp: str = "20261201T000000Z") -> Path:
    """An older run's result folder of job id `jid` (a done run: summary, design, spend line)."""
    d = jobs.repo / "build" / "modal" / f"editor-{jid}-{stamp}"
    (d / "case-00" / "run").mkdir(parents=True)
    (d / "case-00" / "run" / "design.stl").write_text("solid old\nendsolid old\n")
    (d / "summary.json").write_text(json.dumps({"returncodes": [0]}))
    with (jobs.repo / "build" / "modal" / "spend.jsonl").open("a") as fh:
        fh.write(json.dumps({"out_dir": d.name, "usd": FAKE_USD, "complete": True}) + "\n")
    return d


def test_a_reused_id_never_takes_an_older_runs_folder(jobs_fake, monkeypatch):
    """A job ends by its own result folder only, one stamped at or after its
    start; an older run of the same id (its record lost) is not this job's."""
    monkeypatch.setenv("FAKE_MODAL_MODE", "refuse")
    f = frozen(jobs_fake)
    _stale_result(jobs_fake, f["job"])
    v = run(finish(jobs_fake, f))
    assert v["state"] == "budget_refused" and v["usd"] == 0.0, v
    assert v["out_dir"] is None and v["label"] is None and v["files"] == {}, v


def test_a_reused_id_after_a_restart_never_takes_an_older_runs_folder(jobs_fake):
    jid = _record_running(jobs_fake, pid=_dead_pid())  # submitted 2026-12-22T00:00:01
    _stale_result(jobs_fake, jid, "20261221T235959Z")
    run(jobs_fake.start())
    v = jobs_fake.get(jid)
    assert v["state"] == "aborted" and v["out_dir"] is None and v["label"] is None, v
    assert v["usd"] == pytest.approx(W) and v["estimate"] is True


# ---- after a restart --------------------------------------------------------------------------


SUBMITTING = {"state": "submitting", "at": "2026-12-22T00:00:01+00:00"}


def _record(jobs: Jobs, *rows: dict) -> None:
    with jobs.record_path.open("a") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")


def _record_running(jobs: Jobs, pid: int | None) -> str:
    """A job the record shows submitting (as a server that went down left it), with `pid`, or
    without one (None): that is what the queue writes before it starts the runner. A runner of the
    test's own starts only after this, or its result folder may take the id first."""
    f = frozen(jobs)
    jid = f["job"]
    _record(jobs, {"job": jid, "state": "queued", "at": "2026-12-22T00:00:00+00:00", **f},
            {"job": jid, **SUBMITTING, "repo_sha": "0" * 40})  # fmt: skip
    if pid is not None:
        _record_pid(jobs, jid, pid)
    return jid


def _record_pid(jobs: Jobs, jid: str, pid: int) -> None:
    """The line the queue writes once the runner has started."""
    _record(jobs, {"job": jid, **SUBMITTING, "pid": pid, "pgid": pid})


def _spawn_fake(jobs: Jobs, jid: str, mode: str, extra: list[int], until: Path | None = None):
    """A runner of job `jid`, known as one by its command line; in mode ok it ends once the file
    `until` is there."""
    argv = submit_command({**frozen_like(jid), "spent_usd": 1.0}, modal_command=FAKE_CMD)
    env = {**os.environ, "FAKE_MODAL_MODE": mode, "FAKE_MODAL_UNTIL": str(until or "")}
    p = subprocess.Popen(argv, cwd=jobs.repo, env=env, start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # fmt: skip
    extra.append(p.pid)
    wait_for(lambda: is_job_process(p.pid, jid, jobs.repo))
    return p


def frozen_like(jid: str) -> dict:
    return {"job": jid, "run": {"h_mm": 2.5, "max_iter": 80, "max_usd": 0.05}, "timeout_s": 214}


def _sleep_process_pid(extra) -> int:
    p = subprocess.Popen(["sleep", "600"], start_new_session=True)
    extra.append(p.pid)
    return p.pid


def _dead_pid() -> int:
    p = subprocess.Popen(["true"])
    p.wait()
    return p.pid


def test_restart_reattaches_a_live_pid(jobs_fake, make_jobs, tmp_path):
    jid, end = _record_running(jobs_fake, pid=None), tmp_path / "end"
    p = _spawn_fake(jobs_fake, jid, "ok", make_jobs.extra, until=end)
    _record_pid(jobs_fake, jid, p.pid)

    async def go():
        await jobs_fake.start()
        try:
            assert state(jobs_fake, jid) in ("submitting", "running")
            assert jobs_fake.reserved() == [{"job": jid, "worst_usd": W}]  # its money is held
            end.touch()
            await until(lambda: state(jobs_fake, jid) == "done")  # p is a zombie until waited
            return jobs_fake.get(jid)
        finally:
            await jobs_fake.close()
            p.wait()

    v = run(go())
    assert v["usd"] == pytest.approx(FAKE_USD) and v["out_dir"].startswith(f"editor-{jid}-")
    assert jobs_fake.reserved() == []


def test_the_fake_runner_can_speak_while_it_is_speaking(monkeypatch):
    """Its SIGINT handler speaks. With print, a signal during a print ended the run with 1."""
    spec = importlib.util.spec_from_file_location("fake_modal_alone", FAKE_CMD[-1])
    fake = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fake)

    class Interrupted(io.RawIOBase):
        def writable(self):
            return True

        def write(self, data):
            os.kill(os.getpid(), signal.SIGUSR1)
            return len(data)

    before = signal.signal(signal.SIGUSR1, lambda *_: fake.say("inner"))
    try:
        monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(io.BufferedWriter(Interrupted())))
        fake.say("outer")
    finally:
        monkeypatch.undo()
        signal.signal(signal.SIGUSR1, before)


def test_restart_can_stop_an_adopted_job(jobs_fake, make_jobs, tmp_path):
    jid = _record_running(jobs_fake, pid=None)
    p = _spawn_fake(jobs_fake, jid, "ok", make_jobs.extra, until=tmp_path / "never")
    _record_pid(jobs_fake, jid, p.pid)

    async def go():
        await jobs_fake.start()
        try:
            # the fake makes its folder once it has its SIGINT handler
            await until(lambda: jobs_fake.result_dir(jid) is not None)
            await jobs_fake.cancel(jid)
            await until(lambda: state(jobs_fake, jid) == "stopped")
            return jobs_fake.get(jid)
        finally:
            await jobs_fake.close()
            p.wait()

    v = run(go())
    assert p.returncode == 130 and v["complete"] is False and v["usd"] == pytest.approx(W)
    assert jobs_fake.reserved() == []


def test_a_graceful_shutdown_leaves_the_runner_for_the_next_start(make_jobs, monkeypatch):
    monkeypatch.setenv("FAKE_MODAL_MODE", "hang")
    jobs = make_jobs()

    async def first(j: Jobs) -> str:
        await j.start()
        jid = j.enqueue(frozen(j))["id"]
        await until(lambda: state(j, jid) == "running")
        await j.close()  # as the server's lifespan does at shutdown
        return jid

    jid = run(first(jobs))
    pid, where = jobs._jobs[jid]["pid"], jobs.repo
    del jobs
    gc.collect()
    os.kill(pid, 0)  # still there, and still the runner (not a zombie)
    assert is_job_process(pid, jid, where)

    again = make_jobs()

    async def second():
        await again.start()
        try:
            assert state(again, jid) == "running"
            assert again.reserved() == [{"job": jid, "worst_usd": W}]
            await again.cancel(jid)
            again.clock.advance(31)
            await until(lambda: state(again, jid) == "stopped")
        finally:
            await again.close()

    run(second())
    assert not is_job_process(pid, jid, again.repo) and again.reserved() == []


def test_a_job_lives_while_its_group_runs_the_runner(make_jobs, tmp_path):
    """`uv` (the group leader) killed alone leaves the `modal` client running: the job is
    still running, its money held, and stopping reaches the client."""
    jobs = make_jobs()
    leader, die = tmp_path / "leader.py", tmp_path / "die"
    leader.write_text(
        "import os, subprocess, sys, time\n"
        f"die = {str(die)!r}\n"
        f"subprocess.Popen([sys.executable, {str(FAKE)!r}, *sys.argv[1:]],\n"
        "                 env={**os.environ, 'FAKE_MODAL_MODE': 'hang'})\n"
        "while not os.path.exists(die):\n"
        "    time.sleep(0.02)\n"
        "os._exit(9)  # the leader dies, its child goes on in the same group\n"
    )  # fmt: skip
    jobs.modal_command = (sys.executable, str(leader))

    async def go():
        await jobs.start()
        try:
            jid = jobs.enqueue(frozen(jobs))["id"]
            await until(lambda: state(jobs, jid) == "running")
            die.touch()
            await until(lambda: jobs._procs[jid].poll() is not None)  # the leader is gone
            await asyncio.sleep(0.2)
            assert state(jobs, jid) == "running" and len(jobs.reserved()) == 1
            await jobs.cancel(jid)
            jobs.clock.advance(31)
            await until(lambda: state(jobs, jid) == "stopped")
            return jid
        finally:
            await jobs.close()

    jid = run(go())
    assert events(jobs, jid)[-1]["returncode"] == 9 and jobs.reserved() == []


def test_restart_after_a_crash_before_the_pid_was_written(jobs_fake, make_jobs):
    """The record says submitting with no pid: the runner is found by its command line."""
    gone = _record_running(jobs_fake, pid=None)  # never started
    jid = _record_running(jobs_fake, pid=None)
    p = _spawn_fake(jobs_fake, jid, "hang", make_jobs.extra)

    async def go():
        modal = jobs_fake.repo / "build" / "modal"
        await until(lambda: any(modal.glob(f"editor-{jid}-*")))  # it ignores SIGINT by now
        await jobs_fake.start()
        try:
            assert state(jobs_fake, gone) == "aborted"
            assert jobs_fake.get(gone)["estimate"] is True
            assert state(jobs_fake, jid) == "submitting"
            assert jobs_fake.reserved() == [{"job": jid, "worst_usd": W}]
            await jobs_fake.cancel(jid)
            jobs_fake.clock.advance(31)
            await until(lambda: state(jobs_fake, jid) == "stopped")
        finally:
            await jobs_fake.close()
            try:
                p.wait(
                    timeout=LIMIT_S
                )  # an exiting process loses its cmdline before it can be reaped
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGKILL)
                p.wait()

    run(go())
    assert p.returncode == -signal.SIGTERM


def test_restart_does_not_adopt_a_process_that_only_names_the_job(jobs_fake, make_jobs):
    """M1's search by command line takes only a runner (`--tag editor-<id>`, its own session),
    never a process that merely names the job, nor one in the dashboard's own group."""
    sleeper = "import time; time.sleep(600)"
    a = _record_running(jobs_fake, pid=None)
    named = subprocess.Popen([sys.executable, "-c", sleeper, "cloud/modal_p0.py", f"editor-{a}"],
                             cwd=jobs_fake.repo, start_new_session=True)  # fmt: skip
    b = _record_running(jobs_fake, pid=None)
    # a runner's command line, but in this test's own group (as if in the dashboard's)
    ours = subprocess.Popen([sys.executable, "-c", sleeper, "cloud/modal_p0.py", "--tag",
                             f"editor-{b}"], cwd=jobs_fake.repo)  # fmt: skip
    make_jobs.extra.append(named.pid)
    try:
        wait_for(lambda: is_job_process(ours.pid, b, jobs_fake.repo)
                 and len(_cmdline_of(named.pid)) == 5)  # fmt: skip
        assert not is_job_process(named.pid, a, jobs_fake.repo)
        run(jobs_fake.start())
        assert state(jobs_fake, a) == "aborted" and state(jobs_fake, b) == "aborted"
        assert named.poll() is None and ours.poll() is None  # nobody was signalled
    finally:
        ours.kill()
        ours.wait()
        named.kill()
        named.wait()


def _cmdline_of(pid: int) -> list[bytes]:
    try:
        return [a for a in Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0") if a]
    except OSError:
        return []


def test_restart_marks_aborted_without_summary(jobs_fake):
    jid = _record_running(jobs_fake, pid=_dead_pid())
    run(jobs_fake.start())
    v = jobs_fake.get(jid)
    assert v["state"] == "aborted" and v["usd"] == pytest.approx(W) and v["estimate"] is True
    assert jobs_fake.reserved() == []


def test_restart_ends_a_dead_job_by_its_summary(jobs_fake):
    jid = _record_running(jobs_fake, pid=_dead_pid())
    d = jobs_fake.repo / "build/modal" / f"editor-{jid}-20261222T000000Z"
    d.mkdir(parents=True)
    (d / "summary.json").write_text(json.dumps({"returncodes": [0]}))
    with (jobs_fake.repo / "build/modal/spend.jsonl").open("a") as fh:
        fh.write(json.dumps({"out_dir": d.name, "usd": 0.02, "complete": True}) + "\n")
    run(jobs_fake.start())
    v = jobs_fake.get(jid)
    assert v["state"] == "done" and v["usd"] == pytest.approx(0.02) and v["out_dir"] == d.name


def test_restart_does_not_adopt_a_reused_pid(jobs_fake, make_jobs):
    jid = _record_running(jobs_fake, pid=_sleep_process_pid(make_jobs.extra))  # alive, but `sleep`
    assert jid == "0001"
    run(jobs_fake.start())
    assert jobs_fake.get("0001")["state"] == "aborted"
    assert jobs_fake.reserved() == []


def test_restart_does_not_adopt_another_jobs_runner(jobs_fake, make_jobs):
    jid = _record_running(jobs_fake, pid=None)
    other = _spawn_fake(jobs_fake, "0099", "hang", make_jobs.extra)
    _record_pid(jobs_fake, jid, other.pid)  # a runner, but tagged editor-0099
    run(jobs_fake.start())
    assert jobs_fake.get(jid)["state"] == "aborted"


def test_two_queues_side_by_side_never_adopt_each_others_runners(jobs_fake, make_jobs, tmp_path):
    """Job ids are per repo (every repo's first job is 0001), so a second dashboard over another
    repo on the same host runs a runner with the same `--tag`. A restart finds, watches and
    signals only runners started in its own repo, whether it searches by command line (no pid
    recorded) or checks a recorded pid."""
    other = make_jobs(at=_make_repo(tmp_path / "roots" / "other"))
    assert _record_running(other, pid=None) == "0001"  # the other dashboard's live job
    theirs = _spawn_fake(other, "0001", "hang", make_jobs.extra)
    _record_pid(other, "0001", theirs.pid)
    assert not is_job_process(theirs.pid, "0001", jobs_fake.repo)

    searched = _record_running(jobs_fake, pid=None)  # this repo's 0001: no runner of its own
    recorded = _record_running(jobs_fake, pid=theirs.pid)  # 0002 with the other's pid recorded
    assert (searched, recorded) == ("0001", "0002")

    async def go():
        await jobs_fake.start()
        try:
            assert state(jobs_fake, searched) == "aborted"
            assert "pid" not in events(jobs_fake, searched)[-1]
            assert state(jobs_fake, recorded) == "aborted"
            assert jobs_fake.reserved() == []
        finally:
            await jobs_fake.close()
        await other.start()  # the other dashboard still adopts its own
        try:
            assert state(other, "0001") == "submitting"
            assert other.reserved() == [{"job": "0001", "worst_usd": W}]
        finally:
            await other.close()

    run(go())
    assert theirs.poll() is None  # nobody signalled it


# ---- views ------------------------------------------------------------------------------------


def test_log_tail_is_the_last_40_lines(tmp_path):
    p = tmp_path / "log.txt"
    p.write_text("".join(f"line {i}\n" for i in range(100)))
    tail = log_tail(p)
    assert len(tail) == 40 and tail[0] == "line 60" and tail[-1] == "line 99"
    assert log_tail(tmp_path / "missing.txt") == []


def test_list_is_newest_first_without_logs(jobs_fake):
    for _ in range(3):
        jobs_fake.enqueue(frozen(jobs_fake))
    rows = jobs_fake.list()
    assert [r["id"] for r in rows] == ["0003", "0002", "0001"]
    assert all("log_tail" not in r for r in rows) and "log_tail" in jobs_fake.get("0001")
    assert rows[0]["state_text"] == "대기"


def test_a_bad_record_line_is_an_error_not_a_crash(jobs_fake):
    jobs_fake.record_path.parent.mkdir(parents=True, exist_ok=True)
    jobs_fake.record_path.write_text('not json\n{"job": "../x", "state": "done"}\n')
    jobs_fake._load()
    assert jobs_fake.list() == [] and len(jobs_fake.errors) == 2


def test_the_queue_is_the_budgets_view(jobs_fake):
    assert jobs_fake.budget.jobs is jobs_fake
    jobs_fake._reserve("0005", W)
    assert jobs_fake.budget.snapshot()["reserved_usd"] == pytest.approx(W)


# ---- routes and the server ---------------------------------------------------------------------

ORIGIN = "https://trabec.tail1234.ts.net"
HEADERS = {"origin": ORIGIN, "tailscale-user-login": "owner@github",
           "content-type": "application/json", "sec-fetch-site": "same-origin"}  # fmt: skip


@pytest.fixture
def app_jobs(repo, tmp_path, monkeypatch, make_jobs):
    """The app with the editor on over `repo`, its queue on the fake modal (max_running 1)."""
    pytest.importorskip("starlette")
    from dashboard.app import create_app

    monkeypatch.setenv("FAKE_MODAL_MODE", "hang")
    data = {
        "paths": {"roots": [str(repo)], "state": str(tmp_path / "none.json"),
                  "ledger": [str(repo / "docs" / "ledger.md")]},
        "editor": {"enabled": True, "origin": ORIGIN, "allowed_logins": ["owner@github"],
                   "repo": str(repo), "max_running": 1},
    }  # fmt: skip
    app = create_app(Service(parse(data), prs=PrCache(None, runner=lambda a: "[]")))
    jobs = app.state.editor_jobs
    jobs.modal_command = FAKE_CMD  # never the real modal
    jobs.POLL_S = jobs.MANAGER_IDLE_S = 0.02
    yield app, jobs
    for r in jobs._jobs.values():
        if isinstance(r.get("pid"), int):
            make_jobs.extra.append(r["pid"])


def test_the_server_starts_the_queue_and_serves_it(app_jobs):
    from starlette.testclient import TestClient

    app, jobs = app_jobs
    assert jobs.max_running == 1
    a, b = jobs.enqueue(frozen(jobs))["id"], jobs.enqueue(frozen(jobs))["id"]
    with TestClient(app) as c:
        # running once its folder is there; its live frames come a moment later
        wait_for(lambda: c.get(f"/api/editor/jobs/{a}").json()["live"])
        assert c.get(f"/api/editor/jobs/{a}").json()["state"] == "running"
        r = c.get("/api/editor/jobs")
        assert r.status_code == 200
        body = r.json()
        assert [j["id"] for j in body["jobs"]] == [b, a] and body["queue_max"] == QUEUE_MAX
        assert body["jobs"][0]["state"] == "queued"  # one slot: b waits
        one = c.get(f"/api/editor/jobs/{a}").json()
        assert one["log_tail"] and one["live"] and one["reserved_usd"] == pytest.approx(W)
        assert c.get("/api/editor/budget").json()["reserved_usd"] == pytest.approx(W)
        assert c.get("/api/editor/jobs/9999").status_code == 404
        assert c.get("/api/editor/jobs/abc").status_code == 404
        # cancel: every POST check first
        assert c.post(f"/api/editor/jobs/{b}/cancel", json={}).status_code == 403
        r = c.post(f"/api/editor/jobs/{b}/cancel", content="{}", headers=HEADERS)
        assert r.status_code == 200 and r.json()["job"]["state"] == "cancelled"
        r = c.post(f"/api/editor/jobs/{b}/cancel", content="{}", headers=HEADERS)
        assert r.status_code == 409 and "이미 끝난 작업" in r.json()["error"]
        r = c.post("/api/editor/jobs/9999/cancel", content="{}", headers=HEADERS)
        assert r.status_code == 404
        r = c.post(f"/api/editor/jobs/{a}/cancel", content="{}", headers=HEADERS)
        assert r.status_code == 200 and r.json()["job"]["stopping"] is True
    assert jobs._manager is None  # shutdown stopped the watchers, not the runner


def test_job_routes_are_absent_without_a_queue(tree):
    pytest.importorskip("starlette")
    from starlette.applications import Starlette
    from starlette.testclient import TestClient

    from dashboard.editor.routes import editor_routes

    data = {"paths": {"roots": [str(tree / "roots" / "wt-a")], "state": str(tree / "none.json")},
            "editor": {"enabled": True, "origin": ORIGIN, "allowed_logins": ["owner@github"],
                       "repo": str(tree / "roots" / "wt-a")}}  # fmt: skip
    service = Service(parse(data), prs=PrCache(None, runner=lambda a: "[]"))
    c = TestClient(Starlette(routes=editor_routes(service)))
    r = c.get("/api/editor/jobs")
    assert r.status_code == 404 and r.json()["error"] == "편집기 경로를 찾지 못했습니다."


def test_errors_are_bounded_and_not_repeated(jobs_fake):
    for _ in range(10):
        jobs_fake._error("disk full")
    assert list(jobs_fake.errors) == ["disk full"]
    for i in range(120):
        jobs_fake._error(f"error {i}")
    assert len(jobs_fake.errors) == 50 and jobs_fake.errors[-1] == "error 119"


def test_a_job_id_with_a_newline_is_refused(jobs_fake):
    f = frozen(jobs_fake)
    with pytest.raises(ValueError):
        jobs_fake.enqueue({**f, "job": f["job"] + "\n"})
    jobs_fake.record_path.write_text(json.dumps({"job": "0007\n", "state": "done"}) + "\n")
    jobs_fake._load()
    assert jobs_fake.list() == [] and jobs_fake.errors


def test_enqueue_only_on_the_loop_thread(jobs_fake):
    async def go():
        await jobs_fake.start()
        try:
            with pytest.raises(RuntimeError, match="event loop"):
                await asyncio.to_thread(jobs_fake.enqueue, frozen(jobs_fake))
        finally:
            await jobs_fake.close()

    run(go())
    assert not jobs_fake.record_path.exists()
