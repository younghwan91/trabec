"""Live runs (dashboard/live.py and its routes): discovery of `live/frame.json` written within the
last minute under the roots, the frame and its density served by run id, all inside the roots
and through the Guard; plus a small end-to-end `trabec p0 run --live` read back over HTTP."""

import gzip
import json
import os

import pytest

from dashboard.files import Refused
from dashboard.live import MAX_CURVE_POINTS, collect_live, live_frame, live_rho, live_steps
from tests.dashboard.conftest import LIVE_NOW as NOW
from tests.dashboard.conftest import write_live
from tests.dashboard.fake_modal import write_live as fake_live
from tests.dashboard.lab_files import address


def test_discovery_lists_fresh_runs_only_newest_first(roots, guard, lives):
    out = collect_live(roots, guard, NOW, max_age=60.0)
    ids = [r["id"] for r in out["live"]]
    assert ids == ["wt-a/build/local/live-run/live",
                   "wt-a/build/modal/x-20261221T000000Z/case-00/run/live"]  # fmt: skip
    first = out["live"][0]
    assert first["run"] == "cantilever h 2.5 mm" and first["step"] == 1 and first["final"] is True
    assert first["age_seconds"] == pytest.approx(5.0)
    assert first["frame_url"] == "/api/live/frame?run=wt-a%2Fbuild%2Flocal%2Flive-run%2Flive"
    assert first["scene"]["url"] == address(roots[0], "build/local/live-run/live/scene.json")
    assert out["live"][1]["scene"] is None
    assert out["errors"] == []


def test_a_frame_outside_its_root_is_never_read(roots, guard, lives, tree):
    outside = write_live(tree / "outside" / "run", t=NOW)
    (roots[1].path / "build").mkdir(exist_ok=True)
    os.symlink(outside, roots[1].path / "build" / "live")  # build/live -> outside its root
    os.symlink(outside / "frame.json", roots[1].path / "build/old-run/live/link.json")
    ids = [r["id"] for r in collect_live(roots, guard, NOW, max_age=60.0)["live"]]
    assert not any(i.startswith("wt-b") for i in ids)
    with pytest.raises(Refused):
        live_frame(roots, guard, "wt-b/build/live", NOW)


def test_frame_by_id_carries_the_density_url_and_staleness(roots, guard, lives):
    f = live_frame(roots, guard, "wt-a/build/local/live-run/live", NOW)
    assert f["step"] == 1 and f["J"] == 1.0 and f["beta"] == 2.0 and f["is_result"] is False
    assert f["grid"] == {"shape": [4, 3, 2], "h_mm": 2.5, "origin_mm": [0.0, 0.0, 0.0]}
    assert f["live"] is True and f["age_seconds"] == pytest.approx(5.0)
    assert f["rho_url"] == (
        "/api/live/rho?run=wt-a%2Fbuild%2Flocal%2Flive-run%2Flive&file=rho-000001.u8.gz"
    )
    old = live_frame(roots, guard, "wt-b/build/old-run/live", NOW)
    assert old["live"] is False  # still readable by id, marked as not live


@pytest.mark.parametrize(
    "run_id",
    ["wt-a/../wt-b/build/old-run/live", "wt-a/build/local/live-run", "nope/build/x/live",
     "wt-a//etc/live", "wt-a/build/local/live-run/live/../../../../../outside/run/live",
     "wt-a/build/local/live-run/live\x00", "", "wt-a"],
)  # fmt: skip
def test_bad_run_ids_are_refused(roots, guard, lives, run_id, tree):
    write_live(tree / "outside" / "run", t=NOW)
    with pytest.raises(Refused):
        live_frame(roots, guard, run_id, NOW)


def test_density_is_served_by_name_only(roots, guard, lives):
    rid = "wt-a/build/local/live-run/live"
    path = live_rho(roots, guard, rid, "rho-000001.u8.gz")
    assert gzip.decompress(path.read_bytes()) == bytes([round(0.5 * 255)]) * 24
    for bad in ("frame.json", "../frame.json", "rho-1.u8", "rho-000009.u8.gz", "scene.json",
                "rho-000001.u8.gz/x"):  # fmt: skip
        with pytest.raises(Refused):
            live_rho(roots, guard, rid, bad)


def test_a_malformed_frame_is_an_error_line_not_a_crash(roots, guard, lives):
    (lives["fresh"] / "frame.json").write_text('{"schema": "trabec.live/1", "grid": 3}')
    os.utime(lives["fresh"] / "frame.json", (NOW, NOW))
    out = collect_live(roots, guard, NOW, max_age=60.0)
    assert [r["id"] for r in out["live"]] == [
        "wt-a/build/modal/x-20261221T000000Z/case-00/run/live"
    ]
    assert any("live-run" in e for e in out["errors"])
    with pytest.raises(Refused):
        live_frame(roots, guard, "wt-a/build/local/live-run/live", NOW)


def test_steps_give_the_convergence_curve_and_j0(roots, guard, lives):
    """`live_steps`: [step, J] of every row of steps.jsonl, and J0 where the rows hold it, so the
    page draws J/J0; resolved like a frame (a bad id is Refused)."""
    rid = "wt-a/build/local/live-run/live"
    s = live_steps(roots, guard, rid)
    assert s["id"] == rid and s["rows"] == 2 and s["j0"] == 2.0
    assert s["steps"] == [[0, 2.0], [1, 1.0]] and s["last_step"] == 1
    with pytest.raises(Refused):
        live_steps(roots, guard, "wt-a/build/local/live-run")


def test_steps_skip_bad_rows_and_thin_a_long_run(roots, guard, lives):
    live = lives["fresh"]
    rows = [json.dumps({"step": i, "J": 10.0 / (i + 1)}) for i in range(5 * MAX_CURVE_POINTS)]
    rows[3] = "{not json"
    rows[4] = json.dumps({"step": 4, "J": None})  # a non-finite J is written as null
    (live / "steps.jsonl").write_text(json.dumps({"step": 0, "J": None}) + "\n"
                                      + "\n".join(rows[1:]) + "\n")  # fmt: skip
    s = live_steps(roots, guard, "wt-a/build/local/live-run/live")
    assert s["j_first"] == 5.0 and s["j0"] is None  # the first finite J (step 1) is not J0
    assert len(s["steps"]) <= MAX_CURVE_POINTS
    assert s["steps"][0] == [1, 5.0] and s["steps"][-1][0] == 5 * MAX_CURVE_POINTS - 1
    assert s["last_step"] == 5 * MAX_CURVE_POINTS - 1
    assert all(st not in (0, 3, 4) for st, _ in s["steps"])


@pytest.mark.parametrize(
    "rows, j0",
    [
        ([(3.0, 0.5), (1.5, 0.25)], 6.0),  # started from a reference: the first J is not J0
        ([(3.0, 0.5), (1.5, 0.30)], None),  # f holds penalties too: J0 cannot be told
        ([(3.0, 0.5)], None),  # one row does not show whether it does
        ([(3.0, None), (1.5, None)], None),
        ([(3.0, 0.5), (1.5, 0.0)], None),
    ],
)
def test_j0_is_said_only_when_the_rows_hold_it(roots, guard, lives, rows, j0):
    """R7-10: `f` is J/J0 plus the weighted penalties (topopt/optimize.py), so J / f is J0 where it
    is the same in every row, and otherwise the live file does not say what J0 is."""
    text = "".join(json.dumps({"step": i, "J": j, "f": f}) + "\n" for i, (j, f) in enumerate(rows))
    (lives["fresh"] / "steps.jsonl").write_text(text)
    s = live_steps(roots, guard, "wt-a/build/local/live-run/live")
    assert s["j_first"] == 3.0
    assert s["j0"] == (None if j0 is None else pytest.approx(j0))


def test_the_fake_runner_writes_an_f_an_engine_could(roots, guard, lives):
    """The browser tests wait for the J/J0 of its run, which the page says only where the rows
    hold J0; they run in CI alone, so what they need is held here too."""
    (lives["fresh"] / "steps.jsonl").unlink()
    fake_live(lives["fresh"], "x")
    assert live_steps(roots, guard, "wt-a/build/local/live-run/live")["j0"] == 2.0


def test_steps_refuse_a_link_out_of_the_live_folder(roots, guard, lives, tree):
    """A steps.jsonl that is a symlink to a file elsewhere (outside the root, or another run's
    in the same root) is never read."""
    live = lives["fresh"]
    outside = tree / "outside.jsonl"
    outside.write_text(json.dumps({"step": 0, "J": 9.0}) + "\n")
    other = lives["modal"] / "steps.jsonl"
    for target in (outside, other):
        (live / "steps.jsonl").unlink()
        (live / "steps.jsonl").symlink_to(target)
        with pytest.raises(Refused):
            live_steps(roots, guard, "wt-a/build/local/live-run/live")


def test_steps_over_the_size_cap_are_refused(roots, guard, lives, monkeypatch):
    import dashboard.live as lv

    rid = "wt-a/build/local/live-run/live"
    size = (lives["fresh"] / "steps.jsonl").stat().st_size
    monkeypatch.setattr(lv, "MAX_STEPS_BYTES", size)
    assert live_steps(roots, guard, rid)["rows"] == 2  # at the cap: read
    monkeypatch.setattr(lv, "MAX_STEPS_BYTES", size - 1)
    with pytest.raises(Refused, match="파일이 너무 큽니다"):
        live_steps(roots, guard, rid)
