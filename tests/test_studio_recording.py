"""tools/studio_recording.py: the order and the times of its pictures, what it takes from a run and
what it refuses. The runs are made up here (the fake engine's, by "Test script"): they are written
as files, so nothing is confirmed, and are gone with the test's folder."""

from __future__ import annotations

import importlib.util
import json
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

import pytest

pytest.importorskip("starlette")
pytest.importorskip("uvicorn")

from PIL import Image, ImageDraw  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "studio_recording", ROOT / "tools/studio_recording.py"
)
rec = importlib.util.module_from_spec(_spec)
sys.modules["studio_recording"] = rec  # its dataclasses look themselves up
_spec.loader.exec_module(rec)
CHROME = rec.viewer_shot.find_chrome()  # looked for here: in a test, ~ may be another folder
FAKE = ROOT / "tests/dashboard/studio/fake_engine.py"
A, B = Path("a.png"), Path("b.png")


# ---- pictures and their times --------------------------------------------------------------------
def test_a_step_is_photographed_once_it_is_true():
    steps = [rec.Step("one", "f()", "g()"), rec.Step("two", "click:#x", "h()", 300)]
    assert rec.driver_steps(steps) == [["one", "f()", "g()"], ["two", "click:#x", "h()"],
                                       ["picture: two", "shoot:001", "h()"]]  # fmt: skip


def test_the_pointer_walks_over_the_last_picture_and_a_click_is_seen_before_what_it_does():
    shots = [rec.Shot(A, 500, (0.0, 0.0)), rec.Shot(B, 700, (300.0, 0.0), clicked=True)]
    first, *walk, press, last = rec.timeline(shots)
    assert (first.file, first.ms) == (A, 500) and (last.file, last.ms) == (B, 700)
    assert all(f.file == A and f.ms == rec.TICK_MS and not f.pressed for f in walk)
    xs = [f.at[0] for f in walk]
    assert len(xs) >= 5 and xs == sorted(xs) and 0 < xs[0] and xs[-1] < 300
    assert (press.file, press.at, press.pressed) == (A, (300.0, 0.0), True)


def test_a_drag_and_a_page_without_a_pointer_have_only_their_own_pictures():
    drag = [rec.Shot(A, 80, (10.0 * i, 0.0), down=True) for i in range(5)]
    assert [f.at for f in rec.timeline(drag)] == [s.at for s in drag]
    still = [rec.Shot(A, 80, None), rec.Shot(B, 80, None)]
    assert [(f.file, f.at) for f in rec.timeline(still)] == [(A, None), (B, None)]


def test_the_looks_at_a_run_are_evenly_spaced_in_its_time():
    # quick steps, a pause of 6 s, quick steps
    times = [0.0, 1.0, 2.0, 8.0, 9.0, 10.0]
    got = rec.pick(times, 11)
    assert got == [(0, 1), (1, 1), (2, 6), (3, 1), (4, 1), (5, 1)]
    dense = rec.pick([i / 10 for i in range(301)], 31)
    assert [i for i, _ in dense] == list(range(0, 301, 10)) and {n for _, n in dense} == {1}


# ---- the GIF and its limits ----------------------------------------------------------------------
def picture(path: Path, colour: str) -> Path:
    im = Image.new("RGB", (200, 160), "#eef1f3")
    ImageDraw.Draw(im).rectangle((10, 10, 29, 19), fill=colour)
    im.save(path)
    return path


def frames(tmp_path: Path, ms: int = 5000) -> list:
    return [rec.Frame(picture(tmp_path / "1.png", "#157a43"), ms, None),
            rec.Frame(picture(tmp_path / "2.png", "#e8590c"), ms, (100.0, 60.0))]  # fmt: skip


def test_a_gif_loops_keeps_its_times_and_its_colours(tmp_path):
    made = rec.write_gif("dashboard", frames(tmp_path), tmp_path / "out")
    with Image.open(made["gif"]) as im:
        assert im.info["loop"] == 0 and im.n_frames == 2 and im.info["duration"] == 5000
        rgb = im.convert("RGB")
        assert rgb.getpixel((15, 15)) == (0x15, 0x7A, 0x43)
        assert rgb.getpixel((150, 100)) == (0xEE, 0xF1, 0xF3)
        im.seek(1)
        rgb = im.convert("RGB")
        assert rgb.getpixel((15, 15)) == (0xE8, 0x59, 0x0C)
        assert max(rgb.getpixel((128, 80))) < 60  # the pointer, at the scale of the pictures
    assert made["bytes"] == Path(made["gif"]).stat().st_size and made["seconds"] == 10
    assert [p.name for p in (tmp_path / "out").iterdir()] == ["dashboard.gif"]


@pytest.mark.parametrize("limit", ["short", "long", "one", "all"])
def test_a_gif_past_a_limit_is_refused_and_the_old_one_stays(tmp_path, monkeypatch, limit):
    out = tmp_path / "out"
    out.mkdir()
    (out / "dashboard.gif").write_text("the old one")
    (out / "studio-run.gif").write_bytes(b"x" * 5000)
    (out / "vibration.gif").write_bytes(b"x" * 90000)  # not one of this tool's
    if limit == "one":
        monkeypatch.setattr(rec, "MAX_BYTES", 100)
    if limit == "all":
        monkeypatch.setattr(rec, "MAX_TOTAL", 5100)
    ms = {"short": 3900, "long": 7600}.get(limit, 5000)
    with pytest.raises(rec.Refused, match={"one": "more than", "all": "all GIFs"}.get(limit, "s;")):
        rec.write_gif("dashboard", frames(tmp_path, ms), out)
    assert (out / "dashboard.gif").read_text() == "the old one"
    assert len(list(out.iterdir())) == 3


def test_the_limits_are_those_of_the_readme():
    assert (rec.MAX_BYTES, rec.MAX_TOTAL) == (2_500_000, 10_000_000)
    assert (rec.SHORTEST_S, rec.LONGEST_S) == (8, 15)
    found = {p.stem: p.stat().st_size for p in rec.MEDIA.glob("*.gif") if p.stem in rec.NAMES}
    assert all(size <= rec.MAX_BYTES for size in found.values())
    assert sum(found.values()) <= rec.MAX_TOTAL


# ---- runs ----------------------------------------------------------------------------------------
RECORD = {"title": "cantilever", "digest": "sha256:0", "by": "Test script", "resume": False,
          "run": {"h_mm": 2.5, "max_iter": 300}, "state": "done", "reason": None, "held": False,
          "export": {"ok": True, "reason": None}, "process": None}  # fmt: skip
RESULT = {"stress": {"computed": False}, "cases": {"down": {"mean": 5.0, "std": 0.5}}}


def made_up(runs: Path, kept: Path, id: str = "r1", n: int = 14, **record) -> Path:
    """A run of the fake engine as the studio leaves it; `keep` stood by for each of its frames."""
    folder = runs / id
    folder.mkdir(parents=True)
    shutil.copy(ROOT / "problems/scenes/cantilever.yaml", folder / "scene.yaml")
    plan = {"steps": [n, 0.15], "shape": True, "final_json": RESULT}
    (folder / "plan.json").write_text(json.dumps(plan))
    engine = subprocess.Popen([sys.executable, str(FAKE), "p0", "--out", str(folder / "run")],
                              cwd=runs.parent)  # fmt: skip
    try:
        while engine.poll() is None:
            rec.keep(runs, kept)
    finally:
        engine.kill()
        engine.wait()
    subprocess.run([sys.executable, str(FAKE), "export", str(folder / "run")], cwd=runs.parent,
                   check=True)  # fmt: skip
    rows = [json.loads(r) for r in (folder / "run/live/steps.jsonl").read_text().splitlines()]
    times = {"created_at": rows[0]["t_wall"] - 2, "started_at": rows[0]["t_wall"] - 1,
             "ended_at": rows[-1]["t_wall"] + 1}  # fmt: skip
    (folder / "run.json").write_text(json.dumps({"id": id, **RECORD, **times, **record}))
    return folder


def everything(folder: Path) -> dict:
    return {str(p.relative_to(folder)): (p.stat().st_mtime_ns, p.read_bytes())
            for p in folder.rglob("*") if p.is_file()}  # fmt: skip


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    base = tmp_path_factory.mktemp("someone")
    return made_up(base / "runs", base / "kept"), base / "kept"


@pytest.fixture
def broken(run, tmp_path):
    """A copy of the run and its frames, to be damaged."""
    shutil.copytree(run[0].parent, tmp_path / "runs")
    shutil.copytree(run[1], tmp_path / "kept")
    return tmp_path / "runs/r1", tmp_path / "kept"


def change(path: Path, **what) -> None:
    path.write_text(json.dumps(json.loads(path.read_text()) | what))


@pytest.mark.parametrize("state", ["running", "refused", "not_converged", "interrupted", None])
def test_a_run_that_is_not_done_is_refused(broken, tmp_path, state):
    change(broken[0] / "run.json", state=state)
    with pytest.raises(rec.Refused, match="not done"):
        rec.copy_run(broken[0], tmp_path / "scratch")
    assert not (tmp_path / "scratch").exists()


@pytest.mark.parametrize("final", [{"converged": False}, {"refused": True}, {"cases": {}}])
def test_a_run_without_an_accepted_result_is_refused(broken, tmp_path, final):
    change(broken[0] / "run/final.json", **final)
    with pytest.raises(rec.Refused, match="no accepted result"):
        rec.copy_run(broken[0], tmp_path / "scratch")


def test_the_original_is_never_the_copy(run):
    checkout = run[0].parent
    with pytest.raises(rec.Refused):  # no run there
        rec.copy_run(checkout / "r2", checkout)
    own = checkout.parent / "own/build/studio/runs"
    shutil.copytree(checkout, own)
    with pytest.raises(rec.Refused, match="originals"):
        rec.copy_run(own / "r1", checkout.parent / "own")


def test_keep_copies_each_frame_once_and_only_reads(run, tmp_path):
    before = everything(run[0])
    assert rec.keep(run[0].parent, tmp_path) == 1  # an ended run shows its last frame
    assert rec.keep(run[0].parent, tmp_path) == 0
    assert everything(run[0]) == before
    (frame,) = (tmp_path / "r1").glob("frame-*.json")
    assert (tmp_path / "r1" / json.loads(frame.read_text())["rho"]["file"]).is_file()


def test_the_moments_are_the_runs_own_in_their_order(run):
    got = rec.moments(*run)
    rows = (run[0] / "run/live/steps.jsonl").read_text().splitlines(keepends=True)
    assert [m.doc["step"] for m in got] == list(range(14))
    assert [m.at for m in got] == [json.loads(r)["t_wall"] for r in rows]
    assert got[4].rows == "".join(rows[:5])


def test_frames_of_another_start_do_not_count(broken):
    for path in sorted((broken[1] / "r1").glob("frame-*.json"))[3:5]:
        change(path, t_wall=1.0)
    with pytest.raises(rec.Refused, match="12 of its frames|start"):
        change(broken[1] / "r1/frame-000005.json", J=0.1)
        rec.moments(*broken)


@pytest.mark.parametrize("lost", ["frame-000000.json", "frame-000013.json", "rho-000000.u8.gz"])
def test_a_progress_without_its_first_or_last_step_is_refused(broken, lost):
    (broken[1] / "r1" / lost).unlink()
    with pytest.raises(rec.Refused, match="`keep` before the run"):
        rec.moments(*broken)


def test_a_finished_run_alone_has_no_progress(run, tmp_path):
    rec.keep(run[0].parent, tmp_path)
    with pytest.raises(rec.Refused, match="only its last shapes"):
        rec.moments(run[0], tmp_path)


def test_a_continued_run_is_refused(broken):
    change(broken[0] / "run.json", resume=True)
    with pytest.raises(rec.Refused, match="continued"):
        rec.moments(*broken)


# ---- the studio over a copy ----------------------------------------------------------------------
def ask(base: str, url: str, method: str = "GET"):
    head = {"content-type": "application/json", "origin": base}
    data = b"{}" if method == "POST" else None
    with urllib.request.urlopen(urllib.request.Request(base + url, data, head), timeout=30) as r:
        text = r.read()
        return json.loads(text) if text else None


def test_the_page_gets_the_runs_own_frames_in_order_and_then_its_end(run, tmp_path):
    before = everything(run[0]), everything(run[1])
    live = "run=studio/build/studio/runs/r1/run/live"
    with rec.studio_of(run[0], tmp_path, run[1]) as (base, seen):
        for i in (0, 5, 13):
            ask(base, f"/recording/{i}", "POST")
            got, frame = ask(base, "/api/runs/r1"), ask(base, f"/api/live/frame?{live}")
            assert (got["state"], got["ended_at"], got["result"]["is_result"]) == (
                "running", None, False)  # fmt: skip
            assert got["result"]["cases"] is got["result"]["stl_url"] is None
            for k in ("step", "J", "t_wall"):
                assert frame[k] == seen[i].doc[k]
            assert ask(base, f"/api/live/steps?{live}")["last_step"] == seen[i].doc["step"]
            with urllib.request.urlopen(base + frame["rho_url"]) as r:
                assert r.read() == seen[i].rho.read_bytes()
        ask(base, "/recording/end", "POST")
        got = ask(base, "/api/runs/r1")
        record = json.loads((run[0] / "run.json").read_text())
        assert got["state"] == "done" and got["ended_at"] == record["ended_at"]
        assert got["result"]["cases"] == RESULT["cases"]
    assert (everything(run[0]), everything(run[1])) == before


@pytest.mark.parametrize("url", ["/api/runs", "/api/runs/", "/api/runs/r1/stop",
                                 "/api/runs/r1/resume", "/api/runs/r1/requeue"])  # fmt: skip
def test_nothing_can_be_confirmed_or_started_while_recording(run, tmp_path, url):
    with rec.studio_of(run[0], tmp_path) as (base, _):
        with pytest.raises(urllib.error.HTTPError) as err:
            ask(base, url, "POST")
        assert err.value.code == 403
        assert len(ask(base, "/api/runs")["runs"]) == 1


def test_the_steps_never_name_or_press_a_confirmation():
    said = " ".join(f"{s.act} {s.want}" for s in rec.conditions_steps())
    assert "#review" in said and "#by" not in said and ".go" not in said and "submit" not in said


def test_the_steps_of_a_run_show_every_look_at_its_own_time(run):
    seen = rec.moments(*run)
    steps = [s for s in rec.run_steps("r1", seen, 14) if s.what.startswith("step ")]
    looks = rec.pick([m.at for m in seen], 14)
    assert [s.what for s in steps] == [f"step {seen[i].doc['step']}" for i, _ in looks]
    taken = [re.fullmatch(r"take\((\d+), (.+)\)", s.act) for s in steps[1:]]
    assert [(int(m[1]), float(m[2])) for m in taken] == [
        (i, 1000 * seen[i].at) for i, _ in looks[1:]
    ]


@pytest.mark.parametrize("text", ["/home/x/git", "someone@example.org", "in /tmp/a", "/Users/x"])
def test_what_no_public_picture_may_show(text):
    assert re.search(rec.private(), text)
    assert not re.search(rec.private(), "examples/bridge_deck J/J0 0.068 120 x 30 mm")


@pytest.mark.skipif(
    CHROME is None or shutil.which("node") is None, reason="needs Chromium and node"
)
def test_a_made_up_run_becomes_two_gifs(run, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("TRABEC_CHROMIUM", CHROME)
    monkeypatch.setattr(rec, "SHORTEST_S", 1)  # the fake engine's run is short
    monkeypatch.setattr(rec, "PICTURES", 14)
    argv = ["runs", "--runs", str(run[0].parent), "--kept", str(run[1]), "--out", str(tmp_path)]
    assert rec.main(argv) == 2  # no heat run
    assert "no conduction run" in capsys.readouterr().err and not list(tmp_path.glob("*.gif"))
    assert rec.main([*argv, "--heat", "r1"]) == 0, capsys.readouterr().err
    assert sorted(p.name for p in tmp_path.glob("*.gif")) == [
        "studio-heat.gif", "studio-result.gif", "studio-run.gif"]  # fmt: skip
    with Image.open(tmp_path / "studio-run.gif") as im:
        assert im.size == (1120, 700) and im.n_frames > 8
