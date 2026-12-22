"""The live-frame writer (trabec.viz.live): throttled, atomic, latest frame plus steps.jsonl."""

import gzip
import json
from pathlib import Path

import numpy as np
import pytest

from trabec.viz.grid import GridMeta
from trabec.viz.live import FRAME, LIVE_DIR, STEPS, LiveWriter, read_rho

GRID = GridMeta((4, 3, 2), 2.5, (1.0, -2.0, 0.5))


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


def row(i, **kw):
    return {"iteration": i, "J": 10.0 - i, "f": 1.0 - 0.1 * i, "beta": 1.0 + i, "change": 0.5,
            "volume": 0.3, "seconds_total": 0.2, **kw}  # fmt: skip


def rho_of(i):
    return np.full(GRID.shape, min(1.0, 0.1 * i))


Q3 = int(np.rint(rho_of(3)[0, 0, 0] * 255))  # 0.3 -> 77


def writer(tmp_path, clock, **kw):
    return LiveWriter(tmp_path, "cantilever h 2.5", GRID, clock=clock, **kw)


def frame(tmp_path) -> dict:
    return json.loads((tmp_path / LIVE_DIR / FRAME).read_text())


def steps(tmp_path) -> list[dict]:
    lines = (tmp_path / LIVE_DIR / STEPS).read_text().splitlines()
    return [json.loads(line) for line in lines]


def test_first_step_writes_a_frame_with_metadata_and_density(tmp_path):
    w = writer(tmp_path, Clock())
    assert w.step(row(0), lambda: rho_of(3))
    f = frame(tmp_path)
    assert f["schema"] == "trabec.live/1" and f["run"] == "cantilever h 2.5"
    assert (f["step"], f["J"], f["beta"], f["change"], f["volume"]) == (0, 10.0, 1.0, 0.5, 0.3)
    assert f["seconds"] == 0.2 and f["t_wall"] == 1000.0 and f["final"] is False
    assert f["is_result"] is False
    assert f["grid"] == {"shape": [4, 3, 2], "h_mm": 2.5, "origin_mm": [1.0, -2.0, 0.5]}
    rho = f["rho"]
    assert rho["dtype"] == "uint8" and rho["scale"] == 255 and rho["order"] == "C"
    assert rho["encoding"] == "gzip"
    data = gzip.decompress((tmp_path / LIVE_DIR / rho["file"]).read_bytes())
    assert len(data) == 4 * 3 * 2 and set(data) == {Q3}
    assert rho["bytes"] == (tmp_path / LIVE_DIR / rho["file"]).stat().st_size
    np.testing.assert_allclose(read_rho(tmp_path / LIVE_DIR), np.full(GRID.shape, Q3 / 255))


def test_quantisation_keeps_the_c_order_and_clips(tmp_path):
    w = writer(tmp_path, Clock())
    rho = np.linspace(-0.2, 1.2, 24).reshape(GRID.shape)
    w.step(row(0), lambda: rho)
    got = read_rho(tmp_path / LIVE_DIR)
    np.testing.assert_allclose(got, np.clip(rho, 0, 1), atol=0.5 / 255 + 1e-12)


def test_throttle_by_wall_time_keeps_every_scalar_row(tmp_path):
    clock = Clock()
    w = writer(tmp_path, clock)  # at most 4 frames/s
    written = []
    for i in range(10):
        written.append(w.step(row(i), lambda i=i: rho_of(i)))
        clock.t += 0.1
    # frames at t = 0, 0.3 (0.3 >= 0.25), 0.6, 0.9: steps 0, 3, 6, 9
    assert [i for i, w_ in enumerate(written) if w_] == [0, 3, 6, 9]
    assert [s["step"] for s in steps(tmp_path)] == list(range(10))
    s = steps(tmp_path)[4]
    assert set(s) == {"step", "J", "f", "beta", "change", "volume", "seconds", "t_wall"}
    assert frame(tmp_path)["step"] == 9


def test_rho_is_not_computed_for_a_dropped_frame(tmp_path):
    clock = Clock()
    w = writer(tmp_path, clock)
    w.step(row(0), lambda: rho_of(0))

    def boom():
        raise AssertionError("throttled steps must not compute the density")

    clock.t += 0.01
    assert not w.step(row(1), boom)


def test_close_always_writes_the_last_step(tmp_path):
    clock = Clock()
    w = writer(tmp_path, clock)
    w.step(row(0), lambda: rho_of(0))
    clock.t += 0.01
    w.step(row(1), lambda: rho_of(1))  # throttled
    assert frame(tmp_path)["step"] == 0
    clock.t += 0.01
    assert w.close(lambda: rho_of(1))
    f = frame(tmp_path)
    assert f["step"] == 1 and f["final"] is True
    np.testing.assert_allclose(read_rho(tmp_path / LIVE_DIR), np.rint(rho_of(1) * 255) / 255)


def test_close_after_a_written_last_step_only_marks_it_final(tmp_path):
    w = writer(tmp_path, Clock())
    w.step(row(0), lambda: rho_of(0))
    before = frame(tmp_path)

    def boom():
        raise AssertionError("the last step's density is already on disk")

    assert w.close(boom)
    after = frame(tmp_path)
    assert after["final"] is True and after["rho"] == before["rho"] and after["step"] == 0


def test_only_the_latest_frames_densities_are_kept(tmp_path):
    clock = Clock()
    w = writer(tmp_path, clock)
    for i in range(7):
        w.step(row(i), lambda i=i: rho_of(i))
        clock.t += 1.0
    names = sorted(p.name for p in (tmp_path / LIVE_DIR).iterdir())
    kept = [f"rho-{i:06d}.u8.gz" for i in range(3, 7)]  # KEEP_DENSITIES = 4
    assert names == sorted([FRAME, STEPS, *kept])
    assert frame(tmp_path)["rho"]["file"] == "rho-000006.u8.gz"


def test_writes_are_atomic(tmp_path, monkeypatch):
    """Every file is written beside its target and renamed over it: a reader never sees a part."""
    import os

    from trabec.viz import live

    renamed = []
    real = os.replace

    def spy(src, dst):
        assert Path(src).parent == Path(dst).parent and Path(src).name.startswith(".")
        assert Path(src).read_bytes()  # complete before the rename
        renamed.append(Path(dst).name)
        real(src, dst)

    monkeypatch.setattr(live.os, "replace", spy)
    w = writer(tmp_path, Clock())
    w.step(row(0), lambda: rho_of(0))
    assert renamed == ["rho-000000.u8.gz", FRAME]  # the density first, then the frame naming it
    assert not [p for p in (tmp_path / LIVE_DIR).iterdir() if p.name.startswith(".")]


def test_a_new_writer_starts_from_an_empty_live_folder(tmp_path):
    w = writer(tmp_path, Clock())
    w.step(row(0), lambda: rho_of(0))
    w.scene({"schema": "x"})
    w2 = writer(tmp_path, Clock())
    assert sorted(p.name for p in w2.dir.iterdir()) == []
    w2.step(row(0), lambda: rho_of(0))
    assert len(steps(tmp_path)) == 1


def test_scene_is_written_beside_the_frames(tmp_path):
    w = writer(tmp_path, Clock())
    w.scene({"schema": "trabec-scene-view/1", "a": 1})
    assert json.loads((w.dir / "scene.json").read_text()) == {"schema": "trabec-scene-view/1",
                                                              "a": 1}  # fmt: skip


def test_non_finite_numbers_become_null(tmp_path):
    w = writer(tmp_path, Clock())
    w.step(row(0, J=float("nan"), change=float("inf")), lambda: rho_of(0))
    text = (tmp_path / LIVE_DIR / FRAME).read_text()
    assert "NaN" not in text and "Infinity" not in text
    assert frame(tmp_path)["J"] is None and steps(tmp_path)[0]["change"] is None


def test_a_failing_disk_never_stops_the_caller(tmp_path, monkeypatch):
    from trabec.viz import live

    said = []
    w = writer(tmp_path, Clock(), warn=said.append)

    def full(*a, **k):
        raise OSError("No space left on device")

    monkeypatch.setattr(live.os, "replace", full)
    assert w.step(row(0), lambda: rho_of(0)) is False
    assert w.step(row(1), lambda: rho_of(1)) is False
    assert w.close(lambda: rho_of(1)) is False
    assert len(said) == 1 and "No space left" in said[0]


def test_bad_interval_is_refused(tmp_path):
    with pytest.raises(ValueError):
        writer(tmp_path, Clock(), min_interval=-1)
