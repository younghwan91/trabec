"""The studio's queue on a fake engine (`fake_engine.py`), and one run of the real one."""

import ast
import asyncio
import contextlib
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from dashboard.studio import processes, results
from dashboard.studio import runner as runner_module
from dashboard.studio.runner import NotAllowed, Runner, UnknownRun
from tests.dashboard.studio import procs

ROOT = Path(__file__).resolve().parents[3]
FAKE = (sys.executable, str(Path(__file__).with_name("fake_engine.py")))
DEADLINE_S = 30.0


@pytest.fixture
def repo(tmp_path):
    """A repository folder; no process that names it may outlive the test."""
    yield tmp_path
    left = procs.naming(tmp_path)
    for pid in left:
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)
    assert not left


@contextlib.asynccontextmanager
async def running(repo, engine=FAKE, grace_s=5.0):
    runner = Runner(repo, engine, grace_s=grace_s)
    await runner.start()
    try:
        yield runner
    finally:
        await runner.close()


def _accepted(runner, h_mm=2.5, max_iter=300, **plan) -> dict:
    folder = runner.new_folder()
    (folder / "scene.yaml").write_text("name: part\n")
    (folder / "plan.json").write_text(json.dumps(plan))
    return {"scene": folder / "scene.yaml", "digest": "sha256:0", "by": "Kim",
            "run": {"h_mm": h_mm, "max_iter": max_iter}}  # fmt: skip


def _add(runner, **plan) -> str:
    return runner.add(_accepted(runner, **plan), "Part")["id"]


def _folder(repo, id) -> Path:
    return repo / "build/studio/runs" / id


def _plan(repo, id, **plan) -> None:
    (_folder(repo, id) / "plan.json").write_text(json.dumps(plan))


def _record(repo, id) -> dict:
    return json.loads((_folder(repo, id) / "run.json").read_text())


def _events(repo) -> list[dict]:
    path = repo / "events.jsonl"
    return [json.loads(ln) for ln in path.read_text().splitlines()] if path.exists() else []


def _starts(repo, id) -> list[list[str]]:
    """The arguments of every `p0 run` of `id`, in order."""
    return [e["argv"] for e in _events(repo)
            if (e["event"], e["what"], e["run"]) == ("start", "p0", id)]  # fmt: skip


async def until(condition):
    end = time.monotonic() + DEADLINE_S
    while not (value := condition()):
        assert time.monotonic() < end, "the condition never came true"
        await asyncio.sleep(0.01)
    return value


async def started(repo, id, what="p0"):
    """Until the fake engine works on `id`; its pid."""
    return await until(lambda: next(
        (e["pid"] for e in _events(repo)
         if (e["event"], e["what"], e["run"]) == ("start", what, id)), None))  # fmt: skip


async def started_again(repo, id) -> list[str]:
    """Until the fake engine works on `id` for the second time; its arguments."""
    starts = await until(lambda: s if len(s := _starts(repo, id)) == 2 else None)
    return starts[-1]


async def ended(runner, id) -> dict:
    await until(lambda: runner.get(id)["state"] not in ("queued", "running"))
    return runner.get(id)


# ---- each end --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("plan", "state", "reason"),
    [
        ({}, "done", None),
        ({"converged": False}, "not_converged", "2 steps, the engine's own status"),
        ({"refused": "not connected"}, "refused", "not connected"),
        # the engine exits 3 here too, but more steps may still connect the design
        ({"refused": "not connected", "converged": False}, "not_converged",
         "2 steps, the engine's own status"),
        ({"exit": 3, "final": False, "say": ["odd"]}, "failed", "odd"),
        ({"exit": 2, "final": False, "say": ["step 1", "trabec: error: bad", ""]}, "failed",
         "trabec: error: bad"),
        ({"exit": 1}, "failed", None),
        ({"final": False}, "failed", None),
    ],
)  # fmt: skip
def test_each_end_has_its_state(repo, plan, state, reason):
    async def go():
        async with running(repo) as runner:
            id = _add(runner, **plan)
            view = await ended(runner, id)
            assert (view["state"], view["reason"]) == (state, reason)
            assert _record(repo, id)["state"] == state
            read = results.read(_folder(repo, id))
            assert (read["state"], read["reason"]) == (state, reason)
            assert read["is_result"] is (state == "done")
            if state != "done":
                assert read["cases"] is read["stl"] is None

    asyncio.run(go())


def test_an_engine_that_cannot_start_fails_the_run_and_the_queue_goes_on(repo):
    async def go():
        async with running(repo, engine=(str(repo / "nothing"),)) as runner:
            for id in (_add(runner), _add(runner)):
                view = await ended(runner, id)
                assert view["state"] == "failed" and "nothing" in view["reason"]

    asyncio.run(go())


def test_the_command_is_the_engines_and_its_output_is_the_log(repo):
    async def go():
        async with running(repo) as runner:
            id = _add(runner, h_mm=2.5, max_iter=300, say=["hello"], converged=False)
            assert re.fullmatch(r"r\d{8}T\d{6}Z[0-9a-f]{6}", id)
            await ended(runner, id)
            folder = _folder(repo, id)
            assert _events(repo)[0]["argv"] == [
                "p0", "run", str(folder / "scene.yaml"), "--out", str(folder / "run"),
                "--h", "2.5", "--max-iter", "300", "--live",
            ]  # fmt: skip
            assert (folder / "log.txt").read_text() == "hello\n"

    asyncio.run(go())


def test_a_view_says_what_the_page_needs(repo):
    async def go():
        async with running(repo) as runner:
            first, second = _add(runner, hold=True), _add(runner)
            await started(repo, first)
            view = runner.get(first)
            assert view.pop("created_at") <= view.pop("started_at") <= time.time()
            assert view == {
                "id": first, "title": "Part", "digest": "sha256:0",
                "run": {"h_mm": 2.5, "max_iter": 300}, "state": "running", "reason": None,
                "held": False, "stopping": False, "ended_at": None,
                "folder": f"build/studio/runs/{first}",
            }  # fmt: skip
            assert [v["id"] for v in runner.list()] == [second, first]
            with pytest.raises(UnknownRun):
                runner.get("r0")

    asyncio.run(go())


def test_a_folder_is_added_once_and_only_from_the_runs_folder(repo):
    async def go():
        async with running(repo) as runner:
            accepted = _accepted(runner, hold=True)
            runner.add(accepted, "Part")
            with pytest.raises(ValueError):
                runner.add(accepted, "Part")
            (repo / "scene.yaml").write_text("")
            with pytest.raises(ValueError):
                runner.add(accepted | {"scene": repo / "scene.yaml"}, "Part")

    asyncio.run(go())


# ---- one at a time ---------------------------------------------------------------------------


def test_runs_and_exports_never_overlap(repo):
    async def go():
        async with running(repo) as runner:
            ids = [_add(runner), _add(runner)]
            for id in ids:
                assert (await ended(runner, id))["state"] == "done"
            seen = [(e["event"], e["what"], e["run"]) for e in _events(repo)]
            assert seen == [(event, what, id) for id in ids for what in ("p0", "export")
                            for event in ("start", "end")]  # fmt: skip

    asyncio.run(go())


def test_the_event_loop_is_never_blocked(repo):
    async def go():
        async with running(repo, grace_s=1.5) as runner:
            id = _add(runner, hold=True, on_int="ignore")
            await started(repo, id)
            stopping = asyncio.create_task(runner.stop(id))
            await until(lambda: runner.get(id)["stopping"])
            worst, last = 0.0, time.monotonic()
            while not stopping.done():
                await asyncio.sleep(0.005)
                now = time.monotonic()
                worst, last = max(worst, now - last), now
            assert worst < 1.0  # the stop took at least the 1.5 s of grace

    asyncio.run(go())


# ---- stopping --------------------------------------------------------------------------------


def test_stop_sends_sigint_first(repo):
    async def go():
        async with running(repo) as runner:
            id = _add(runner, hold=True)
            await started(repo, id)
            await runner.stop(id)
            assert runner.get(id)["state"] == "cancelled"
            assert _events(repo)[-1]["event"] == "interrupted"

    asyncio.run(go())


@pytest.mark.parametrize("plan", [{"on_int": "ignore"}, {"on_int": "ignore", "on_term": "ignore"},
                                  {"child": True}])  # fmt: skip
def test_stop_leaves_no_process_of_the_group(repo, plan):
    async def go():
        async with running(repo, grace_s=0.3) as runner:
            id = _add(runner, hold=True, **plan)
            pid = await started(repo, id)
            await runner.stop(id)
            assert runner.get(id)["state"] == "cancelled"
            assert not processes.group_alive(pid)
            assert not procs.naming(repo)

    asyncio.run(go())


def test_sigterm_follows_an_ignored_sigint_after_the_grace_period(repo):
    async def go():
        async with running(repo, grace_s=2.0) as runner:
            id = _add(runner, hold=True, on_int="ignore")
            await started(repo, id)
            t0 = time.monotonic()
            await runner.stop(id)
            last = _events(repo)[-1]
            assert last["event"] == "terminated" and last["at"] - t0 >= 2.0

    asyncio.run(go())


def test_a_child_left_by_a_finished_run_is_ended(repo):
    async def go():
        async with running(repo, grace_s=0.2) as runner:
            id = _add(runner, child=True, converged=False)
            assert (await ended(runner, id))["state"] == "not_converged"
            assert not procs.naming(repo)

    asyncio.run(go())


def test_a_stop_after_the_runs_own_end_changes_nothing(repo):
    """The engine has exited, and the runner still ends a child it left."""

    async def go():
        async with running(repo, grace_s=0.5) as runner:
            id = _add(runner, hold=True, child=True, converged=False)
            pid = await started(repo, id)
            (_folder(repo, id) / "go").touch()
            await until(lambda: procs.state(pid) is None)  # the runner saw it exit
            assert runner.get(id)["state"] == "running"
            await runner.stop(id)
            assert runner.get(id)["state"] == "not_converged"

    asyncio.run(go())


@pytest.mark.parametrize("how", ["stop", "close"])
@pytest.mark.parametrize(
    ("plan", "state", "reason"),
    [
        ({"converged": False}, "not_converged", "2 steps, the engine's own status"),
        ({"refused": "not connected"}, "refused", "not connected"),
    ],
)
def test_a_stop_between_the_exit_and_the_next_look_changes_nothing(
    repo, monkeypatch, how, plan, state, reason
):
    monkeypatch.setattr(runner_module, "POLL_S", 60.0)  # only the stop wakes the worker

    async def go():
        async with running(repo) as runner:
            id = _add(runner, hold=True, **plan)
            pid = await started(repo, id)
            await until(lambda: (_record(repo, id)["process"] or {}).get("pid"))
            (_folder(repo, id) / "go").touch()
            await until(lambda: procs.state(pid) == "Z")
            await (runner.stop(id) if how == "stop" else runner.close())
            view = runner.get(id)
            assert (view["state"], view["reason"]) == (state, reason)
            assert _record(repo, id)["state"] == state

    asyncio.run(go())


def test_a_stopped_run_that_exits_0_without_a_result_is_cancelled(repo):
    async def go():
        async with running(repo) as runner:
            id = _add(runner, hold=True, on_int="finish", converged=False)
            await started(repo, id)
            await runner.stop(id)
            view = runner.get(id)
            assert (view["state"], view["reason"]) == ("cancelled", None)

    asyncio.run(go())


def test_a_complete_result_wins_over_the_stop(repo):
    async def go():
        async with running(repo) as runner:
            id = _add(runner, hold=True, on_int="finish")
            await started(repo, id)
            await runner.stop(id)
            assert runner.get(id)["state"] == "done"
            assert results.read(_folder(repo, id))["stl"] == "design.stl"

    asyncio.run(go())


def test_an_accepted_design_whose_files_are_not_all_written_is_not_done(repo):
    """final.json is written before the pictures and scene.json: stopped in between, no result."""

    async def go():
        async with running(repo) as runner:
            id = _add(runner, hold=True)
            await started(repo, id)
            run = _folder(repo, id) / "run"
            (run / "final.json").write_text(
                json.dumps({"converged": True, "cases": {"down": {"mean": 1.0}}})
            )
            await runner.stop(id)
            assert runner.get(id)["state"] == "cancelled"

    asyncio.run(go())


def test_stop_cancels_a_queued_run_and_leaves_an_ended_one(repo):
    async def go():
        async with running(repo) as runner:
            first, second = _add(runner, hold=True), _add(runner)
            await started(repo, first)
            await runner.stop(second)
            assert runner.get(second)["state"] == "cancelled"
            (_folder(repo, first) / "go").touch()
            assert (await ended(runner, first))["state"] == "done"
            await runner.stop(first)
            assert runner.get(first)["state"] == "done"
            assert second not in {e["run"] for e in _events(repo)}
            with pytest.raises(UnknownRun):
                await runner.stop("r0")

    asyncio.run(go())


@pytest.mark.parametrize("stop_first", [True, False])
def test_the_first_of_stop_and_close_decides(repo, stop_first):
    async def go():
        async with running(repo, grace_s=0.3) as runner:
            id = _add(runner, hold=True, on_int="ignore")
            await started(repo, id)
            calls = [runner.stop(id), runner.close()]
            one, two = calls if stop_first else calls[::-1]
            first = asyncio.create_task(one)
            await until(lambda: runner.get(id)["stopping"])
            await asyncio.gather(first, two)
            state = "cancelled" if stop_first else "interrupted"
            assert runner.get(id)["state"] == _record(repo, id)["state"] == state

    asyncio.run(go())


def test_stop_racing_a_normal_end_leaves_one_state(repo):
    async def go():
        async with running(repo) as runner:
            for k in range(12):
                id = _add(runner, hold=True, converged=False)
                await started(repo, id)
                (_folder(repo, id) / "go").touch()
                await asyncio.sleep(0.004 * k)
                await runner.stop(id)
                state = runner.get(id)["state"]
                assert state in ("cancelled", "not_converged")
                assert _record(repo, id)["state"] == state

    asyncio.run(go())


# ---- closing and starting again --------------------------------------------------------------


def test_close_interrupts_the_run_and_keeps_the_queue(repo):
    async def go():
        async with running(repo) as runner:
            first, second = _add(runner, hold=True), _add(runner)
            await started(repo, first)
            await runner.close()
            assert not procs.naming(repo)
            assert runner.get(first)["state"] == _record(repo, first)["state"] == "interrupted"
            assert runner.get(second)["state"] == _record(repo, second)["state"] == "queued"
            with pytest.raises(RuntimeError):
                _add(runner)
        async with running(repo) as runner:
            view = runner.get(second)
            assert view["state"] == "queued" and view["held"]
            third = _add(runner)  # a new one runs at once; the held one still waits
            assert (await ended(runner, third))["state"] == "done"
            assert runner.get(second)["held"]
            assert not runner.requeue(second)["held"]
            with pytest.raises(NotAllowed):
                runner.requeue(second)
            assert (await ended(runner, second))["state"] == "done"

    asyncio.run(go())


def test_requeue_starts_an_interrupted_run_from_the_beginning(repo):
    async def go():
        async with running(repo) as runner:
            id = _add(runner, hold=True)
            await started(repo, id)
            await runner.close()
        folder = _folder(repo, id)
        (folder / "run" / "session.pt").write_text("partial")
        blocker = {"hold": True}
        async with running(repo) as runner:
            await started(repo, _add(runner, **blocker))
            _plan(repo, id)
            view = runner.requeue(id)
            assert (view["state"], view["started_at"], view["ended_at"]) == ("queued", None, None)
            assert not (folder / "run").exists()
            await runner.stop(runner.list()[0]["id"])
            assert (await ended(runner, id))["state"] == "done"
            argv = [e["argv"] for e in _events(repo) if (e["what"], e["run"]) == ("p0", id)][-1]
            assert "--resume" not in argv

    asyncio.run(go())


@pytest.mark.parametrize("recorded", [True, False])
def test_an_engine_that_outlived_the_studio_is_stopped_at_start(repo, recorded):
    """Also when the studio died before it wrote the pid down."""

    async def go():
        async with running(repo) as runner:
            id = _add(runner, hold=True)
            pid = await started(repo, id)
            crashed = await until(lambda: (r := _record(repo, id))["process"]["pid"] and r)
            command = crashed["process"]["command"]
            await runner.close()
        if not recorded:
            crashed["process"]["pid"] = None
        survivor = subprocess.Popen(command, cwd=repo, start_new_session=True)
        try:
            await until(lambda: [e for e in _events(repo) if e["pid"] == survivor.pid])
            if recorded:
                assert crashed["process"]["pid"] == pid
                crashed["process"]["pid"] = survivor.pid
            (_folder(repo, id) / "run.json").write_text(json.dumps(crashed))
            async with running(repo) as runner:
                assert survivor.wait(5) is not None
                assert runner.get(id)["state"] == _record(repo, id)["state"] == "interrupted"
        finally:
            survivor.kill()
            survivor.wait()

    asyncio.run(go())


def test_a_recorded_pid_that_is_another_process_is_left_alone(repo):
    async def go():
        async with running(repo) as runner:
            id = _add(runner, hold=True)
            await started(repo, id)
            crashed = await until(lambda: (r := _record(repo, id))["process"]["pid"] and r)
            await runner.close()
        other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"],
                                 start_new_session=True)  # fmt: skip
        try:
            crashed["process"]["pid"] = other.pid
            (_folder(repo, id) / "run.json").write_text(json.dumps(crashed))
            async with running(repo) as runner:
                assert runner.get(id)["state"] == "interrupted"
                assert other.poll() is None
        finally:
            other.kill()
            other.wait()

    asyncio.run(go())


async def _left_running(repo) -> tuple[str, dict, subprocess.Popen]:
    """(run, its record, its engine) as a studio that died leaves them."""
    async with running(repo) as runner:
        id = _add(runner, hold=True)
        await started(repo, id)
        crashed = await until(lambda: (r := _record(repo, id))["process"]["pid"] and r)
        await runner.close()
    engine = subprocess.Popen(crashed["process"]["command"], cwd=repo, start_new_session=True)
    await until(lambda: [e for e in _events(repo) if e["pid"] == engine.pid])
    crashed["process"]["pid"] = engine.pid
    (_folder(repo, id) / "run.json").write_text(json.dumps(crashed))
    return id, crashed, engine


@pytest.mark.parametrize("broken", ["cmdline", "pids", "live_group", "group_alive", "killpg"])
def test_a_start_that_cannot_look_or_signal_keeps_the_record(repo, monkeypatch, broken):
    """The engine may still work: a run marked interrupted could be queued again beside it."""

    def fails(*_):
        raise PermissionError("cannot tell")

    async def go():
        id, crashed, engine = await _left_running(repo)
        try:
            if broken == "pids":  # asked only when the recorded pid is not the engine's
                crashed["process"]["pid"] = None
                (_folder(repo, id) / "run.json").write_text(json.dumps(crashed))
            with monkeypatch.context() as m:
                m.setattr(os if broken == "killpg" else processes, broken, fails)
                with pytest.raises(PermissionError):
                    await Runner(repo, FAKE, grace_s=5.0).start()
            assert _record(repo, id) == crashed and engine.poll() is None
        finally:
            engine.kill()
            engine.wait()

    asyncio.run(go())


def test_a_pid_that_changes_hands_while_it_is_looked_up_is_not_signalled(repo, monkeypatch):
    out = repo / "run"
    process, seen = {"command": ["engine", "--out", str(out)], "pid": 7}, [True, False]
    monkeypatch.setattr(processes, "runs", lambda pid, command: seen.pop(0))
    monkeypatch.setattr(processes, "live_group", lambda pid: 7)
    assert runner_module._engine_groups(process, out) == set()


DAMAGED = [
    "{", "[]", {"state": "odd"}, {"state": []}, {"id": "other"}, {"title": 1},
    {"process": {}}, {"process": {"pid": None}}, {"process": {"command": ["x"]}},
    {"process": "x"}, {"process": {"command": "x", "pid": None}},
    {"process": {"command": [], "pid": None}}, {"process": {"command": [1], "pid": None}},
    {"process": {"command": ["x"], "pid": "1"}}, {"process": {"command": ["x"], "pid": 0}},
    {"run": None}, {"run": {"h_mm": 2.5}}, {"run": {"h_mm": "2.5", "max_iter": 300}},
    {"run": {"h_mm": 2.5, "max_iter": 1.5}}, {"created_at": None}, {"created_at": "now"},
    {"started_at": "now"}, {"held": None}, {"resume": "no"}, {"reason": 3},
    {"export": True}, {"export": {}}, {"export": {"ok": False, "reason": 1}},
]  # fmt: skip


def test_a_damaged_record_does_not_keep_the_studio_from_starting(repo):
    """Each is skipped; the good record beside them is kept."""

    async def go():
        async with running(repo) as runner:
            good = _add(runner, converged=False)
            await ended(runner, good)
        for k, damage in enumerate(DAMAGED):
            name = f"r{k}"
            _folder(repo, name).mkdir()
            text = damage
            if isinstance(damage, dict):
                text = json.dumps(_record(repo, good) | {"id": name, "state": "running"} | damage)
            (_folder(repo, name) / "run.json").write_text(text)
        async with running(repo) as runner:
            assert [v["id"] for v in runner.list()] == [good]
            assert (await ended(runner, _add(runner)))["state"] == "done"

    asyncio.run(go())


def test_a_recorded_command_that_does_not_name_the_run_stops_nothing(repo):
    async def go():
        async with running(repo) as runner:
            id = _add(runner, converged=False)
            await ended(runner, id)
        command = [sys.executable, "-c", "import time; time.sleep(60)"]
        other = subprocess.Popen(command, start_new_session=True)
        try:
            await until(lambda: processes.runs(other.pid, command))
            record = _record(repo, id)
            record |= {"state": "running", "process": {"command": command, "pid": other.pid}}
            (_folder(repo, id) / "run.json").write_text(json.dumps(record))
            async with running(repo) as runner:
                assert runner.get(id)["state"] == "interrupted"
                assert other.poll() is None
        finally:
            other.kill()
            other.wait()

    asyncio.run(go())


# ---- continuing ------------------------------------------------------------------------------


def test_resume_continues_an_unconverged_run_with_300_more_steps(repo):
    async def go():
        async with running(repo) as runner:
            id = _add(runner, h_mm=0.1, max_iter=40, converged=False, say=["first"])
            await ended(runner, id)
            _plan(repo, id, say=["second"])
            view = runner.resume(id)
            assert view["state"] in ("queued", "running") and view["run"]["max_iter"] == 340
            assert view["reason"] is None
            assert (await ended(runner, id))["state"] == "done"
            first, second = (e["argv"] for e in _events(repo)
                             if (e["event"], e["what"]) == ("start", "p0"))  # fmt: skip
            assert "--resume" not in first
            assert second == [a if a != "40" else "340" for a in first] + ["--resume"]
            assert (_folder(repo, id) / "log.txt").read_text() == "first\nsecond\n"
            with pytest.raises(NotAllowed):
                runner.resume(id)  # done
            with pytest.raises(NotAllowed):
                runner.requeue(id)

    asyncio.run(go())


def test_a_continued_run_held_by_a_restart_still_continues(repo):
    async def go():
        async with running(repo) as runner:
            id = _add(runner, max_iter=40, converged=False)
            await ended(runner, id)
            await started(repo, _add(runner, hold=True))
            runner.resume(id)
            await runner.close()
        async with running(repo) as runner:
            assert runner.get(id)["held"]
            runner.requeue(id)
            await ended(runner, id)
            argv = [e["argv"] for e in _events(repo) if e["run"] == id][-1]
            assert argv[-1] == "--resume" and "340" in argv
            assert (_folder(repo, id) / "run" / "design.stl").exists()

    asyncio.run(go())


async def _continuing(repo, runner) -> str:
    """A run of 40 steps, continued to 340 and at work on them."""
    id = _add(runner, max_iter=40, converged=False, say=["first"])
    await ended(runner, id)
    _plan(repo, id, hold=True, say=["second"])
    runner.resume(id)
    await started_again(repo, id)
    return id


@pytest.mark.parametrize("crashed", [False, True])
def test_an_interrupted_continuation_goes_on_from_its_session(repo, crashed):
    async def go():
        async with running(repo) as runner:
            id = await _continuing(repo, runner)
            record = _record(repo, id)
            await runner.close()
            assert runner.get(id)["state"] == "interrupted"
        folder = _folder(repo, id)
        if crashed:  # the record as the studio left it when it died
            (folder / "run.json").write_text(json.dumps(record))
        _plan(repo, id, say=["third"])
        async with running(repo) as runner:
            assert runner.get(id)["state"] == "interrupted"
            blocker = _add(runner, hold=True)
            await started(repo, blocker)
            assert runner.requeue(id)["run"]["max_iter"] == 340
            assert (folder / "run/session.pt").exists() and (folder / "run/design.stl").exists()
            await runner.stop(blocker)
            assert (await ended(runner, id))["state"] == "done"
            _, second, third = _starts(repo, id)
            assert third == second and third[-1] == "--resume" and "340" in third
            assert (folder / "log.txt").read_text() == "first\nsecond\nthird\n"

    asyncio.run(go())


def test_an_interrupted_continuation_without_a_session_starts_again(repo):
    async def go():
        async with running(repo) as runner:
            id = await _continuing(repo, runner)
            await runner.close()
        (_folder(repo, id) / "run/session.pt").unlink()
        _plan(repo, id, converged=False)
        async with running(repo) as runner:
            runner.requeue(id)
            assert (await ended(runner, id))["state"] == "not_converged"
            argv = _starts(repo, id)[-1]
            assert "--resume" not in argv and "340" in argv

    asyncio.run(go())


@pytest.mark.parametrize("queued", [False, True])
def test_a_cancelled_continuation_can_go_on_to_the_same_limit(repo, queued):
    async def go():
        async with running(repo) as runner:
            if queued:  # cancelled before its continuation began
                id = _add(runner, max_iter=40, converged=False)
                await ended(runner, id)
                blocker = _add(runner, hold=True)
                await started(repo, blocker)
                runner.resume(id)
                await runner.stop(id)
                await runner.stop(blocker)
            else:
                id = await _continuing(repo, runner)
                await runner.stop(id)
            assert runner.get(id)["state"] == "cancelled"
            with pytest.raises(NotAllowed):
                runner.requeue(id)
            _plan(repo, id, converged=False)
            assert runner.resume(id)["run"]["max_iter"] == 340
            assert (await ended(runner, id))["state"] == "not_converged"
            argv = _starts(repo, id)[-1]
            assert argv[-1] == "--resume" and "340" in argv
            assert runner.resume(id)["run"]["max_iter"] == 640  # it used up those steps

    asyncio.run(go())


def test_no_other_cancelled_run_can_continue(repo):
    async def go():
        async with running(repo) as runner:
            first = _add(runner, hold=True)
            await started(repo, first)
            await runner.stop(first)
            (_folder(repo, first) / "run/session.pt").write_text("a checkpoint")
            with pytest.raises(NotAllowed):  # never a continuation
                runner.resume(first)
            id = await _continuing(repo, runner)
            await runner.stop(id)
            (_folder(repo, id) / "run/session.pt").unlink()
            with pytest.raises(NotAllowed):  # nothing to continue from
                runner.resume(id)
            assert runner.get(id)["state"] == _record(repo, id)["state"] == "cancelled"

    asyncio.run(go())


def test_the_record_of_an_earlier_version_still_loads(repo):
    """As written on 2026-12-28, before an interrupted continuation could go on."""
    id = "r20261228T004700Zab12cd"
    run = _folder(repo, id) / "run"
    run.mkdir(parents=True)
    (run / "session.pt").write_text("steps so far")
    _plan(repo, id)
    record = {"id": id, "title": "Part", "digest": "sha256:0", "by": "Kim",
              "run": {"h_mm": 2.5, "max_iter": 340}, "resume": True, "created_at": 1798418820.0,
              "state": "interrupted", "reason": None, "held": False, "started_at": 1798418821.0,
              "ended_at": 1798418822.0, "export": None, "process": None}  # fmt: skip
    (_folder(repo, id) / "run.json").write_text(json.dumps(record))

    async def go():
        async with running(repo) as runner:
            runner.requeue(id)
            assert (await ended(runner, id))["state"] == "done"
            assert _starts(repo, id)[-1][-1] == "--resume"

    asyncio.run(go())


# ---- the export ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("export", "stl", "note"),
    [
        (None, "design_smooth.stl", None),
        ("refuse", "design.stl", "not closed"),
        ("usage", "design.stl", "trabec: error: design.stl cannot be read"),
        ("hang", "design.stl", None),
    ],
)
def test_the_export_follows_a_done_run(repo, monkeypatch, export, stl, note):
    if export == "hang":
        monkeypatch.setattr(runner_module, "EXPORT_TIMEOUT_S", 0.5)

    async def go():
        async with running(repo) as runner:
            id = _add(runner, export=export)
            assert (await ended(runner, id))["state"] == "done"
            read = results.read(_folder(repo, id))
            assert read["is_result"] and read["cases"]["down"]["mean"] == 5.0
            assert (read["stl"], read["stl_note"]) == (stl, note)
            assert (_folder(repo, id) / "run" / stl).is_file()
            call = next(e for e in _events(repo) if e["what"] == "export")
            assert call["argv"] == ["export", str(_folder(repo, id) / "run")]

    asyncio.run(go())


@pytest.mark.parametrize("how", ["stop", "close"])
def test_an_export_cut_short_leaves_the_run_done_and_is_made_at_the_next_start(repo, how):
    async def go():
        async with running(repo) as runner:
            id = _add(runner, export="hang")
            await started(repo, id, "export")
            assert runner.get(id)["state"] == "running"  # done once the export has ended
            assert not results.read(_folder(repo, id))["is_result"]
            await (runner.stop(id) if how == "stop" else runner.close())
            assert runner.get(id)["state"] == _record(repo, id)["state"] == "done"
            assert results.read(_folder(repo, id))["stl"] == "design.stl"
        _plan(repo, id)
        async with running(repo) as runner:
            assert runner.get(id)["state"] == "done"
            await until(lambda: results.read(_folder(repo, id))["stl"] == "design_smooth.stl")

    asyncio.run(go())


# ---- what the studio may use -----------------------------------------------------------------


def test_the_runner_uses_neither_the_engine_nor_the_modal_editor():
    banned = {"trabec", "torch", "numpy", "scipy", "jobs", "confirm", "passkey", "budget"}
    for name in ("runner.py", "results.py", "processes.py"):
        tree = ast.parse((ROOT / "dashboard/studio" / name).read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                parts = {p for a in node.names for p in a.name.split(".")}
            elif isinstance(node, ast.ImportFrom):
                parts = {*(node.module or "").split("."), *(a.name for a in node.names)}
            else:
                continue
            assert not parts & banned, (name, node.lineno)


# ---- the real engine -------------------------------------------------------------------------


def _real_scene(runner, max_iter, volume_fraction) -> dict:
    """The cantilever in 12 x 4 x 4 cells, a test's own copy, as `Confirmer.accept` gives it."""
    from trabec.problem.scene import read_yaml
    from trabec.problem.scene_confirm import conditions_digest

    accepted = _accepted(runner, h_mm=5.0, max_iter=max_iter)
    scene = accepted["scene"]
    text = (ROOT / "problems/scenes/cantilever.yaml").read_text()
    density = "volume_fraction: "
    for old, new in (("author: human", "author: editor"),
                     (f"{density}0.3", f"{density}{volume_fraction}")):  # fmt: skip
        assert text.count(old) == 1
        text = text.replace(old, new)
    scene.write_text(text)
    digest = conditions_digest(read_yaml(scene), scene.parent)
    block = f'{{by: test, at: "2026-12-28", digest: "{digest}", via: studio}}'
    scene.write_text(f"{text}\nconfirmation: {block}\n")
    return accepted | {"digest": digest}


async def _real_end(runner, id) -> dict:
    end = time.monotonic() + 240
    while runner.get(id)["state"] in ("queued", "running"):
        assert time.monotonic() < end
        await asyncio.sleep(0.05)
    return runner.get(id)


REAL = (sys.executable, "-m", "trabec.cli")


def test_the_real_engine_runs_a_confirmed_scene(repo):
    """Two steps: not converged, so no numbers. Dense enough (0.9) that the 0/1 design stays
    connected and the engine does not refuse it."""

    async def go():
        async with running(repo, engine=REAL) as runner:
            id = runner.add(_real_scene(runner, 2, 0.9), "Cantilever")["id"]
            view = await _real_end(runner, id)
            assert view["state"] == "not_converged", view["reason"]
            assert view["reason"].startswith("2 steps, not converged")
            read = results.read(_folder(repo, id))
            assert not read["is_result"] and read["cases"] is None and read["stl"] is None
            assert (_folder(repo, id) / "run/live/frame.json").is_file()

    asyncio.run(go())


@pytest.fixture
def handles_sigint():
    """As the studio's server does, so that its engines start with the default: a test run in a
    shell's background ignores SIGINT, and they would inherit that."""
    before = signal.signal(signal.SIGINT, signal.default_int_handler)
    yield
    signal.signal(signal.SIGINT, before)


def test_the_real_engine_is_stopped_continued_and_reaches_its_stl(repo, handles_sigint):
    """At 0.5 the 0/1 design holds together, and it converges after about 130 steps (7 s). The
    long grace period leaves the stop to SIGINT."""

    async def go():
        async with running(repo, engine=REAL, grace_s=60.0) as runner:
            id = runner.add(_real_scene(runner, 2, 0.5), "Cantilever")["id"]
            view = await _real_end(runner, id)
            assert view["state"] == "not_converged", view["reason"]
            runner.resume(id)
            said, steps = _folder(repo, id) / "log.txt", _folder(repo, id) / "run/live/steps.jsonl"

            def has_step_10() -> bool:
                try:
                    return '"step": 10,' in steps.read_text()
                except FileNotFoundError:
                    return False

            await until(has_step_10)
            await runner.stop(id)
            assert runner.get(id)["state"] == "cancelled"
            assert not procs.naming(repo) and not results.read(_folder(repo, id))["is_result"]
            runner.resume(id)
            view = await _real_end(runner, id)
            assert (view["state"], view["reason"]) == ("done", None), said.read_text()[-2000:]
            read = results.read(_folder(repo, id))
            assert read["is_result"] and set(read["cases"]) == {"down", "swing"}
            assert (read["stl"], read["stl_note"]) == ("design_smooth.stl", None)
            assert (_folder(repo, id) / "run/design_smooth.stl").stat().st_size > 1000

    asyncio.run(go())


def test_the_real_engine_goes_on_from_a_design_that_is_not_connected_yet(repo, monkeypatch):
    """At 0.3 the design of the first steps is in pieces: the engine refuses it (exit 3), and the
    run can still continue from where it was."""
    monkeypatch.setattr(runner_module, "EXTRA_STEPS", 10)

    async def go():
        async with running(repo, engine=REAL) as runner:
            id = runner.add(_real_scene(runner, 2, 0.3), "Cantilever")["id"]
            view = await _real_end(runner, id)
            run = _folder(repo, id) / "run"
            final = json.loads((run / "final.json").read_text())
            assert final["refused"] is True and final["converged"] is False
            assert (view["state"], view["reason"]) == ("not_converged", final["status"])
            assert not results.read(_folder(repo, id))["is_result"]
            runner.resume(id)
            view = await _real_end(runner, id)
            assert view["state"] == "not_converged", view["reason"]
            assert view["reason"].startswith("12 steps, not converged")
            assert "resuming" in (_folder(repo, id) / "log.txt").read_text()
            assert json.loads((run / "runtime.json").read_text())["iterations_this_call"] == 10

    asyncio.run(go())
