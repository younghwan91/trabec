"""The Modal live relay of cloud/modal_p0.py, without Modal: the container side mirrors every
`out/**/live/` folder a case writes into queue messages, the local side writes the same files
under build/modal/<tag>/case-<i>/; a broken relay never stops the run."""

import importlib.util
import json
import random
import sys
import threading
from pathlib import Path

import numpy as np
import pytest

from trabec.viz.grid import GridMeta
from trabec.viz.live import FRAME, STEPS, LiveWriter

PATH = Path(__file__).resolve().parents[1] / "cloud" / "modal_p0.py"
GRID = GridMeta((6, 5, 4), 2.0, (0.0, 0.0, 0.0))


@pytest.fixture
def runner(monkeypatch):
    monkeypatch.setitem(sys.modules, "modal", None)  # `import modal` now raises ImportError
    spec = importlib.util.spec_from_file_location("modal_p0", PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


def row(i):
    return {"iteration": i, "J": 1.0 / (i + 1), "f": 1.0, "beta": 1.0, "change": 0.1,
            "volume": 0.3, "seconds_total": 0.01}  # fmt: skip


def rho(i):
    return np.random.default_rng(i).random(GRID.shape)  # random: compresses badly, many parts


def live_files(d: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in sorted(d.iterdir()) if not p.name.startswith(".")}


class FakeQueue:
    def __init__(self):
        self.items = []

    def put(self, m):
        self.items.append(m)

    def get_many(self):
        out, self.items = self.items, []
        return out


def test_relay_round_trip_writes_the_same_files(runner, tmp_path):
    out, dest = tmp_path / "container" / "out", tmp_path / "local"
    clock = Clock()
    w = LiveWriter(out / "run", "r", GRID, clock=clock)
    w.scene({"schema": "trabec-scene-view/1"})
    q = FakeQueue()
    relay = runner.LiveRelay(out, case=3, put=q.put, chunk=700)
    sink = runner.LiveSink(dest)
    for i in range(6):
        w.step(row(i), lambda i=i: rho(i))
        clock.t += 1.0
        assert relay.poll() > 0
        for m in q.get_many():
            sink.apply(m)
        assert live_files(dest / "case-03" / "run" / "live") == live_files(out / "run" / "live")
    w.close(lambda: rho(5))
    relay.poll()
    for m in q.get_many():
        sink.apply(m)
    got = dest / "case-03" / "run" / "live"
    assert live_files(got) == live_files(out / "run" / "live")
    assert json.loads((got / FRAME).read_text())["final"] is True
    assert len((got / STEPS).read_text().splitlines()) == 6
    assert relay.poll() == 0  # nothing changed: nothing sent


def test_density_is_split_under_the_queue_item_cap(runner, tmp_path):
    out = tmp_path / "out"
    LiveWriter(out, "r", GRID, clock=Clock()).step(row(0), lambda: rho(0))
    q = FakeQueue()
    runner.LiveRelay(out, case=0, put=q.put, chunk=100).poll()
    parts = [m for m in q.items if m["path"].endswith(".u8.gz")]
    assert len(parts) > 1 and all(len(m["data"]) <= 100 for m in parts)
    assert {m["parts"] for m in parts} == {len(parts)}
    assert q.items[-1]["path"] == "live/frame.json"  # the frame after the density it names
    assert runner.LIVE_CHUNK_BYTES < 2**20  # Modal: an item is at most 1 MiB


def test_an_incomplete_density_never_lands(runner, tmp_path):
    """A part dropped on the way: the file is not written and the next frame replaces it."""
    out, dest = tmp_path / "out", tmp_path / "local"
    clock = Clock()
    w = LiveWriter(out, "r", GRID, clock=clock)
    w.step(row(0), lambda: rho(0))
    q = FakeQueue()
    relay, sink = runner.LiveRelay(out, case=0, put=q.put, chunk=100), runner.LiveSink(dest)
    relay.poll()
    msgs = q.get_many()
    lost = [k for k, m in enumerate(msgs) if m["path"].endswith(".u8.gz") and m["part"] == 1]
    del msgs[lost[0]]  # a lost part of rho-000000
    for m in msgs[:-1]:  # without the frame
        sink.apply(m)
    assert not (dest / "case-00" / "live" / "rho-000000.u8.gz").exists()
    clock.t += 1.0
    w.step(row(1), lambda: rho(1))
    relay.poll()
    for m in q.get_many():
        sink.apply(m)
    got, want = live_files(dest / "case-00" / "live"), live_files(out / "live")
    assert "rho-000000.u8.gz" not in got
    assert {k: want[k] for k in got} == got and set(got) == {FRAME, STEPS, "rho-000001.u8.gz"}


def test_sink_writes_only_live_files_inside_the_case(runner, tmp_path):
    sink = runner.LiveSink(tmp_path / "o")
    base = {"v": 1, "case": 0, "op": "write", "seq": 0, "part": 0, "parts": 1, "data": b"x"}
    for bad in ("../live/frame.json", "/live/frame.json", "a/../../live/frame.json",
                "run/frame.json", "live/history.json", "live/x.pt", "live", "live/../frame.json",
                "live/rho-1.u8.gz/../../evil"):  # fmt: skip
        with pytest.raises(ValueError):
            sink.apply({**base, "path": bad})
    for bad_case in (-1, "0", True, None):
        with pytest.raises(ValueError):
            sink.apply({**base, "case": bad_case, "path": "live/frame.json"})
    assert not any(p.is_file() for p in tmp_path.rglob("*"))
    sink.apply({**base, "path": "a/b/live/scene.json"})
    assert (tmp_path / "o" / "case-00" / "a" / "b" / "live" / "scene.json").read_bytes() == b"x"


def test_a_broken_put_is_reported_once_and_never_raises(runner, tmp_path):
    out = tmp_path / "out"
    clock = Clock()
    w = LiveWriter(out, "r", GRID, clock=clock)
    said = []

    def put(m):
        raise ConnectionError("queue gone")

    relay = runner.LiveRelay(out, case=0, put=put, warn=said.append)
    for i in range(3):
        w.step(row(i), lambda i=i: rho(i))
        clock.t += 1.0
        relay.poll()
    assert len(said) == 1 and "queue gone" in said[0]


def test_drain_writes_until_stopped_and_a_broken_get_only_logs(runner, tmp_path):
    out, dest = tmp_path / "out", tmp_path / "local"
    LiveWriter(out, "r", GRID, clock=Clock()).step(row(0), lambda: rho(0))
    q = FakeQueue()
    runner.LiveRelay(out, case=1, put=q.put).poll()
    drain = runner.LiveDrain(q.get_many, runner.LiveSink(dest)).start()
    drain.stop(timeout=10)
    assert live_files(dest / "case-01" / "live") == live_files(out / "live")

    said = []

    def broken():
        raise ConnectionError("no queue")

    d = runner.LiveDrain(broken, runner.LiveSink(dest), warn=said.append).start()
    d.stop(timeout=10)
    assert len(said) == 1 and "no queue" in said[0] and not d.thread.is_alive()


def test_returned_outputs_win_over_late_relay_messages(runner, tmp_path):
    """Once a case's outputs are saved, a relay message still in the queue for it is ignored."""
    out = tmp_path / "o"
    sink = runner.LiveSink(out)
    late = {"v": 1, "case": 0, "op": "write", "seq": 9, "part": 0, "parts": 1,
            "path": "run/live/frame.json", "data": b'{"step": 1}'}  # fmt: skip

    def starmap(inputs):
        assert inputs == [(["x.py"], "none", "Q", 0)]  # the queue and the case index go along
        yield {"args": ["x.py"], "returncode": 0, "wall_seconds": 1.0, "gpu_name": "none",
               "json": None, "stderr_tail": "", "task_id": "t", "container_seconds": 1.0,
               "outputs": {"run/live/frame.json": b'{"step": 2}'}}  # fmt: skip

    runner.run_and_record(starmap, [["x.py"]], "none", 1e-3, 0.1, out, tmp_path / "s.jsonl", "s",
                          live_queue="Q", live_sink=sink)  # fmt: skip
    sink.apply(late)
    assert (out / "case-00" / "run" / "live" / "frame.json").read_bytes() == b'{"step": 2}'


LIVE_SCRIPT = """\
import sys, time
from pathlib import Path
import numpy as np
from trabec.viz.grid import GridMeta
from trabec.viz.live import LiveWriter
w = LiveWriter(Path("out/run"), "r", GridMeta((6, 5, 4), 2.0, (0.0, 0.0, 0.0)), min_interval=0.0)
for i in range(int(sys.argv[1])):
    rows = {"iteration": i, "J": 1.0, "f": 1.0, "beta": 1.0, "change": 0.1, "volume": 0.3,
            "seconds_total": 0.01}
    w.step(rows, lambda: np.full((6, 5, 4), i / 10))
    time.sleep(0.15)
w.close(lambda: np.full((6, 5, 4), 0.5))
print('{"done": true}')
"""


def _repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "tools").mkdir(parents=True)
    (root / "src").symlink_to(PATH.parents[1] / "src")
    (root / "tools" / "live.py").write_text(LIVE_SCRIPT)
    return root


def test_execute_relays_frames_while_the_case_runs(runner, tmp_path):
    """The container-side function with a fake queue: frames arrive while the case runs, and the
    relayed files equal the outputs the case returns."""
    q, seen = FakeQueue(), []
    lock = threading.Lock()

    def put(m):
        with lock:
            seen.append(m["path"])
            q.put(m)

    r = runner.execute(["tools/live.py", "6"], "none", 60, threads=1, root=_repo(tmp_path),
                       live_put=put, case=2)  # fmt: skip
    assert r["returncode"] == 0, r["stderr_tail"]
    assert seen.count("run/live/frame.json") >= 2  # more than the final frame: while it ran
    sink = runner.LiveSink(tmp_path / "local")
    for m in q.get_many():
        sink.apply(m)
    got = live_files(tmp_path / "local" / "case-02" / "run" / "live")
    returned = {k.split("/")[-1]: v for k, v in r["outputs"].items() if "/live/" in k}
    named = json.loads(returned[FRAME])["rho"]["file"]
    for name in (FRAME, STEPS, named):  # the relay may skip frames, so not every older density
        assert got[name] == returned[name], name


def test_execute_with_a_broken_relay_still_runs_the_case(runner, tmp_path, capsys):
    def put(m):
        raise ConnectionError("queue gone")

    r = runner.execute(["tools/live.py", "3"], "none", 60, threads=1, root=_repo(tmp_path),
                       live_put=put)  # fmt: skip
    assert r["returncode"] == 0 and r["json"] == {"done": True}
    assert "run/live/frame.json" in r["outputs"]
    assert capsys.readouterr().err.count("live relay") == 1


def test_messages_shuffled_between_files_keep_each_file_whole(runner, tmp_path):
    """Parts of one file arrive in order (one FIFO); files in any order still land whole."""
    out = tmp_path / "out"
    LiveWriter(out, "r", GRID, clock=Clock()).step(row(0), lambda: rho(0))
    q = FakeQueue()
    runner.LiveRelay(out, case=0, put=q.put, chunk=200).poll()
    files: dict[str, list] = {}
    for m in q.items:
        files.setdefault(m["path"], []).append(m)
    assert max(len(v) for v in files.values()) > 1
    order = list(files)
    random.Random(0).shuffle(order)
    sink = runner.LiveSink(tmp_path / "local")
    for path in order:
        for m in files[path]:
            sink.apply(m)
    assert live_files(tmp_path / "local" / "case-00" / "live") == live_files(out / "live")


# ---- fix round 1: the relay only with --live, its lifetime, retries after a failed send --------


def test_the_relay_runs_only_when_a_case_asks_for_it(runner):
    plain = [["-m", "trabec.cli", "p0", "run", "p.yaml", "--out", "out/r"], ["x.py", "--h", "6"]]
    assert not runner.wants_live(plain)
    assert not runner.wants_live([["x.py", "--lively"], ["x.py", "--live-x"]])  # whole tokens only
    asked = [*plain, ["-m", "trabec.cli", "p0", "run", "p.yaml", "--live"]]
    assert runner.wants_live(asked)
    assert not runner.wants_live(asked, allowed=False)  # --no-live


def test_without_the_relay_the_inputs_are_exactly_as_before(runner, tmp_path):
    """No queue: every starmap input is the (argv, gpu) pair the runner always sent, byte for
    byte (pickled the way Modal sends them)."""
    import pickle

    argvs = [["x.py", "0"], ["x.py", "1", "--h", "6"]]
    sent = []

    def starmap(inputs):
        sent.extend(inputs)
        return []

    runner.run_and_record(starmap, argvs, "none", 1e-3, 0.1, tmp_path / "o", tmp_path / "s", "s")
    assert pickle.dumps(sent) == pickle.dumps([(a, "none") for a in argvs])


def test_a_failed_send_is_retried_at_the_next_poll(runner, tmp_path):
    """One full queue must not lose the conditions or the step rows for the rest of the run."""
    out, dest = tmp_path / "out", tmp_path / "local"
    clock = Clock()
    w = LiveWriter(out, "r", GRID, clock=clock)
    w.scene({"schema": "trabec-scene-view/1"})
    w.step(row(0), lambda: rho(0))
    q, full = FakeQueue(), [True]

    def put(m):
        if full[0]:
            raise RuntimeError("queue.Full")
        q.put(m)

    relay = runner.LiveRelay(out, case=0, put=put, warn=lambda m: None)
    assert relay.poll() == 0
    full[0] = False
    assert relay.poll() > 0
    sink = runner.LiveSink(dest)
    for m in q.get_many():
        sink.apply(m)
    assert live_files(dest / "case-00" / "live") == live_files(out / "live")


def test_a_new_writer_that_outgrew_the_old_steps_file_is_sent_whole(runner, tmp_path):
    out, dest = tmp_path / "out", tmp_path / "local"
    clock = Clock()
    LiveWriter(out, "r", GRID, clock=clock).step(row(0), lambda: rho(0))
    q = FakeQueue()
    relay, sink = runner.LiveRelay(out, case=0, put=q.put), runner.LiveSink(dest)
    relay.poll()
    w2 = LiveWriter(out, "r", GRID, clock=clock)  # starts over: a new steps.jsonl (new inode)
    for i in range(3):
        clock.t += 1.0
        w2.step(row(i), lambda i=i: rho(i))
    relay.poll()
    for m in q.get_many():
        sink.apply(m)
    got = (dest / "case-00" / "live" / STEPS).read_bytes()
    assert got == (out / "live" / STEPS).read_bytes() and len(got.splitlines()) == 3


def test_a_steps_file_rewritten_in_place_with_its_inode_is_sent_whole(runner, tmp_path):
    """Inode and size do not name the file: a filesystem may hand a new steps.jsonl the old
    inode back, and a new writer's file may be larger than the old one. Rewritten in place
    (same inode, longer, a different first line), the relay must still resend it whole."""
    out, dest = tmp_path / "out", tmp_path / "local"
    LiveWriter(out, "r", GRID, clock=Clock()).step(row(0), lambda: rho(0))
    steps = out / "live" / STEPS
    q = FakeQueue()
    relay, sink = runner.LiveRelay(out, case=0, put=q.put), runner.LiveSink(dest)
    relay.poll()
    inode, old = steps.stat().st_ino, steps.read_bytes()
    new = b"".join(json.dumps({"iteration": i, "t_wall": 1.0 + i}).encode() + b"\n"
                   for i in range(len(old)))  # fmt: skip
    assert len(new) > len(old) and new[: len(old)] != old
    with steps.open("r+b") as f:  # the same file object: truncated and rewritten
        f.truncate(0)
        f.write(new)
    assert steps.stat().st_ino == inode
    relay.poll()
    for m in q.get_many():
        sink.apply(m)
    assert (dest / "case-00" / "live" / STEPS).read_bytes() == new


def test_a_steps_file_left_unchanged_is_not_sent_again(runner, tmp_path):
    out = tmp_path / "out"
    LiveWriter(out, "r", GRID, clock=Clock()).step(row(0), lambda: rho(0))
    q = FakeQueue()
    relay = runner.LiveRelay(out, case=0, put=q.put)
    relay.poll()
    q.get_many()
    assert relay.poll() == 0 and q.items == []


def test_a_cancelled_relay_sends_nothing(runner, tmp_path):
    out = tmp_path / "out"
    LiveWriter(out, "r", GRID, clock=Clock()).step(row(0), lambda: rho(0))
    q = FakeQueue()
    relay = runner.LiveRelay(out, case=0, put=q.put)
    relay.cancel()
    stop = threading.Event()
    stop.set()
    relay.run(stop, every=0.01)
    assert relay.poll() == 0 and q.items == []


def test_the_relay_thread_ends_with_its_case_on_any_error(runner, tmp_path, monkeypatch):
    def boom(*a, **k):
        raise OSError("no python")

    root = _repo(tmp_path)
    monkeypatch.setattr(runner, "runtime_record", lambda env, root: {})
    monkeypatch.setattr(runner.subprocess, "run", boom)
    with pytest.raises(OSError):
        runner.execute(["tools/live.py", "1"], "none", 60, threads=1, root=root,
                       live_put=lambda m: None)  # fmt: skip
    assert not [t for t in threading.enumerate() if t.name == "live-relay" and t.is_alive()]


def test_the_drain_stops_even_while_messages_keep_coming(runner, tmp_path, monkeypatch):
    import time

    monkeypatch.setattr(runner, "LIVE_DRAIN_S", 0.2)
    msg = {"v": 1, "case": 0, "op": "append", "seq": 0, "part": 0, "parts": 1,
           "path": "live/steps.jsonl", "data": b"{}\n"}  # fmt: skip

    def busy():
        time.sleep(0.01)
        return [dict(msg)]

    d = runner.LiveDrain(busy, runner.LiveSink(tmp_path / "o")).start()
    t0 = time.monotonic()
    d.stop(timeout=10)
    assert not d.thread.is_alive() and time.monotonic() - t0 < 2.0
