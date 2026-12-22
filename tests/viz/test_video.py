import sys

import numpy as np
import pytest

from trabec.viz.record import (
    CONDITIONS,
    EVALUATOR,
    VERIFIED,
    Event,
    GridMeta,
    Recording,
    RunRecorder,
    load,
)
from trabec.viz.video import (
    FramePlan,
    _encode,
    bitrate,
    choose_encoder,
    decode_video,
    ffmpeg_cmd,
    ffmpeg_encoders,
    find_ffmpeg,
    frame_content,
    plan_frames,
    render_video,
)

GRID = GridMeta((10, 8, 4), h=1.5)
FEM = {"J": 1.5, "std": 0.05, "evaluator": "fem", "volume": 0.2}


def _recording(steps=6, synthetic=False, verify=True):
    rec = RunRecorder(GRID, evaluator="surrogate", synthetic=synthetic)
    axes = [np.arange(n) + 0.5 for n in GRID.shape]
    X, Y, Z = np.meshgrid(*axes, indexing="ij")
    for k in range(steps):
        if k == steps // 2:
            rec.mark(CONDITIONS, "load moved")
        if k == steps - 1:
            rec.mark(EVALUATOR, "fem")
        r = 1.0 + 2.5 * k / (steps - 1)
        rho = np.clip(r + 0.5 - np.sqrt((X - 5) ** 2 + (Y - 4) ** 2 + (Z - 2) ** 2), 0, 1)
        j0 = 2.0 if k < steps // 2 else 1.8
        rec.record(rho, {"iteration": k, "J": 2.0 - 0.1 * k, "J0": j0, "volume": 0.3})
    if verify:
        rec.mark(VERIFIED, "final", rho=(rho > 0.5), evidence=FEM, step=steps - 1)
    return rec


def _statuses(rec, plans):
    return [frame_content(rec, p)[1].status for p in plans]


def test_plan_holds_captions_and_honest_status(tmp_path):
    rec = load(_recording().save(tmp_path / "r.npz"))
    plans = plan_frames(rec, fps=20, hold_event=0.5, hold_end=0.5)
    s = np.array([p.s for p in plans])
    assert s[0] == 0.0 and s[-1] == rec.steps - 1
    assert np.all(np.diff(s) >= 0)  # never runs backwards
    assert len(plans) == round((min(max(7 / 8, 2.0), 24.0) + 0.5 + 0.5 + 0.5) * 20)
    held = [p for p in plans if p.caption.startswith("load moved")]
    assert held and all(p.s == pytest.approx(2.0) for p in held if p.caption_alpha == 1.0)
    statuses = _statuses(rec, plans)
    assert "verified" not in statuses[: len(plans) // 2]
    assert statuses[-1] == "verified"
    ov = frame_content(rec, plans[-1])[1]
    # the badge shows the verified design's own numbers: FEM J and its volume, no stale objective
    assert ov.status_detail == "J = 1.5 \u00b1 0.05 (FEM) \u00b7 volume 20.0 %"
    assert ov.volume == pytest.approx(0.2) and ov.objective is None
    # between a surrogate step and a FEM step the frame stays unverified
    mixed = next(p for p in plans if 4 < p.s < 5)
    assert rec.evaluator_at(4) == "surrogate" and rec.evaluator_at(5) == "fem"
    assert frame_content(rec, mixed)[1].status == "surrogate"


def test_badge_agrees_with_verification_of(tmp_path):
    rec = load(_recording().save(tmp_path / "r.npz"))
    for p in plan_frames(rec, fps=20):
        verified = frame_content(rec, p)[1].status == "verified"
        assert verified == (p.s == int(p.s) and rec.verification_of(int(p.s)) is not None
                            and p.verified is not None)  # fmt: skip
    # an event without FEM evidence (e.g. a hand-edited file) never turns the badge green
    forged = Recording(
        rec.grid, rec.densities, rec.rows,
        [*rec.events[:-1], Event(rec.events[-1].at, VERIFIED, "x", {})], synthetic=False,
    )  # fmt: skip
    assert forged.verification_of(rec.steps - 1) is None
    plans = plan_frames(forged, fps=20)
    assert "verified" not in _statuses(forged, plans)
    assert "not verified" in plans[-1].caption


def test_synthetic_recording_never_shows_verified(tmp_path):
    rec = load(_recording(synthetic=True).save(tmp_path / "r.npz"))
    plans = plan_frames(rec, fps=20)
    assert set(_statuses(rec, plans)) == {"synthetic"}
    assert all("checked by FEM" not in p.caption for p in plans)
    assert all("FEM takes over" not in p.caption for p in plans)
    assert any("synthetic data" in p.caption for p in plans)


def test_objective_baseline_is_named(tmp_path):
    rec = load(_recording(verify=False).save(tmp_path / "r.npz"))
    plans = plan_frames(rec, fps=20)
    first, last = frame_content(rec, plans[0])[1], frame_content(rec, plans[-1])[1]
    assert first.objective_baseline == "run start" and first.resets == ()
    assert last.objective_baseline == "start of current conditions"
    assert last.resets == (3,)
    # J over the first J of the period (J at step 3 is 1.7), not over the rows' J0 (1.8)
    assert last.objective == pytest.approx((2.0 - 0.5) / 1.7)


def _rows_recording(tmp_path, js, j0s, conditions_at=None):
    rec = RunRecorder(GRID)
    for k, (j, j0) in enumerate(zip(js, j0s, strict=True)):
        if k == conditions_at:
            rec.mark(CONDITIONS, "load moved")
        rec.record(np.full(GRID.shape, 0.3), {"iteration": k, "J": j, "J0": j0})
    return load(rec.save(tmp_path / "r.npz"))


def test_warm_start_with_a_foreign_j0_reads_against_this_run(tmp_path):
    """A warm start carries J0 from another run (here 10): the video must not show 0.35x."""
    rec = _rows_recording(tmp_path, [3.5, 3.0, 2.8], [10.0, 10.0, 10.0])
    plans = plan_frames(rec, fps=20)
    first, last = frame_content(rec, plans[0])[1], frame_content(rec, plans[-1])[1]
    assert first.objective == pytest.approx(1.0) and first.objective_baseline == "run start"
    assert last.objective == pytest.approx(2.8 / 3.5) and last.objective_baseline == "run start"


def test_conditions_event_restarts_the_baseline_even_with_the_same_j0(tmp_path):
    rec = _rows_recording(tmp_path, [4.0, 3.0, 5.0, 4.5], [4.0] * 4, conditions_at=2)
    plans = plan_frames(rec, fps=20)
    last = frame_content(rec, plans[-1])[1]
    assert last.objective_baseline == "start of current conditions"
    assert last.objective == pytest.approx(4.5 / 5.0)
    before = next(p for p in plans if p.s == 1.0)
    ov = frame_content(rec, before)[1]
    assert ov.objective_baseline == "run start" and ov.objective == pytest.approx(3.0 / 4.0)


def test_a_blend_across_a_conditions_event_shows_the_new_period(tmp_path):
    """J = 4, 3, 2 | event | 8, 7: half way from step 2 to 3 the old ratio (0.5) and the new
    one (1.0) must not be mixed (0.75 belongs to neither baseline)."""
    rec = _rows_recording(tmp_path, [4.0, 3.0, 2.0, 8.0, 7.0], [1.0] * 5, conditions_at=3)
    c = 3
    ov = frame_content(rec, FramePlan(t=0.0, s=c - 0.5, azimuth=0.0))[1]
    assert ov.objective == pytest.approx(1.0)
    assert ov.objective_baseline == "start of current conditions"
    assert ov.history[-1] == pytest.approx(1.0) and ov.resets == (c,)
    # within a period a blend still interpolates
    inside = frame_content(rec, FramePlan(t=0.0, s=0.5, azimuth=0.0))[1]
    assert inside.objective == pytest.approx((1.0 + 0.75) / 2)
    assert inside.objective_baseline == "run start"


def test_frame_content_does_not_trust_a_hand_built_plan(tmp_path):
    rec = load(_recording(verify=False).save(tmp_path / "r.npz"))
    fake = Event(rec.steps, VERIFIED, "x", {"evidence": FEM, "step": 2})
    plan = FramePlan(t=0.0, s=2.0, azimuth=0.0, verified=fake)
    assert frame_content(rec, plan)[1].status != "verified"
    real = load(_recording().save(tmp_path / "v.npz"))
    last = real.steps - 1
    ev = real.verification_of(last)
    assert frame_content(real, FramePlan(0.0, float(last), 0.0, verified=ev))[1].status == (
        "verified"
    )
    half = FramePlan(0.0, last - 0.5, 0.0, verified=ev)
    assert frame_content(real, half)[1].status != "verified"


def test_plan_respects_seconds(tmp_path):
    rec = load(_recording().save(tmp_path / "r.npz"))
    assert len(plan_frames(rec, fps=10, seconds=1.2)) == 12


def test_video_decodes_with_expected_frames(tmp_path):
    path = _recording().save(tmp_path / "r.npz")
    res = render_video(path, tmp_path / "v.mp4", fps=10, seconds=1.2, size=(128, 72))
    assert res.frames == 12 and res.backend in ("vtk", "matplotlib")
    if res.encoder is None:
        assert len(sorted(res.path.glob("frame_*.png"))) == 12
        return
    assert res.encoder in ("libopenh264", "libvpx-vp9")  # never GPL by itself
    assert res.path.exists() and not list(tmp_path.glob("*.partial.*"))
    assert decode_video(res.path, (128, 72)).shape == (12, 72, 128, 3)


def test_png_sequence_without_encoder(tmp_path):
    path = _recording().save(tmp_path / "r.npz")
    res = render_video(path, tmp_path / "v.mp4", fps=5, seconds=1.0, size=(64, 36), encoder=None)
    assert res.encoder is None and res.path.is_dir()
    assert len(sorted(res.path.glob("frame_*.png"))) == res.frames == 5


def test_odd_size_rejected(tmp_path):
    path = _recording().save(tmp_path / "r.npz")
    with pytest.raises(ValueError, match="even"):
        render_video(path, tmp_path / "v.mp4", size=(65, 36))


def test_encoder_choice_is_licence_clean():
    both = {"libx264", "libopenh264", "libvpx-vp9"}
    assert choose_encoder(both, "auto") == "libopenh264"
    assert choose_encoder({"libx264", "libvpx-vp9"}, "auto") == "libvpx-vp9"
    assert choose_encoder({"libx264", "h264_nvenc"}, "auto") is None  # never GPL by itself
    assert choose_encoder(both, None) is None
    assert choose_encoder(both, "libx264") == "libx264"  # explicit: allowed, logged
    with pytest.raises(ValueError, match="unknown encoder"):
        choose_encoder(both, "h264")
    with pytest.raises(RuntimeError, match="not available"):
        choose_encoder({"libvpx-vp9"}, "libopenh264")


def test_unknown_encoder_raises_in_render_video(tmp_path):
    path = _recording().save(tmp_path / "r.npz")
    with pytest.raises(ValueError, match="unknown encoder"):
        render_video(path, tmp_path / "v.mp4", size=(64, 36), encoder="h264")


def test_openh264_command_and_bitrate(tmp_path):
    assert 8e6 <= bitrate((1920, 1080), 30) <= 12e6
    cmd = ffmpeg_cmd("ffmpeg", "libopenh264", (1920, 1080), 30, tmp_path / "v.mp4")
    i = cmd.index("-c:v")
    assert cmd[i + 1] == "libopenh264"
    assert cmd[cmd.index("-b:v") + 1] == str(bitrate((1920, 1080), 30))
    assert "+faststart" in cmd and cmd[-1].endswith("v.mp4")
    webm = ffmpeg_cmd("ffmpeg", "libvpx-vp9", (1280, 720), 30, tmp_path / "v.webm")
    assert "libvpx-vp9" in webm and "+faststart" not in webm


# stands in for ffmpeg: copies stdin to the output file, then exits with a given code
_SINK = (
    "import sys\n"
    "out = open(sys.argv[1], 'wb')\n"
    "out.write(sys.stdin.buffer.read())\n"
    "out.close()\n"
    "sys.stderr.write(sys.argv[3])\n"
    "sys.exit(int(sys.argv[2]))\n"
)


def _sink(partial, code=0, stderr=""):
    return [sys.executable, "-c", _SINK, str(partial), str(code), stderr]


def test_failed_render_leaves_no_partial_file(tmp_path):
    partial = tmp_path / "v.partial.mp4"
    partial.write_bytes(b"half a video")  # as if ffmpeg had already written part of it

    def frames():
        yield np.zeros((4, 4, 3), np.uint8)
        raise KeyError("render broke")

    with pytest.raises(KeyError, match="render broke"):
        _encode(frames(), _sink(partial), partial)
    assert not partial.exists()


def test_ffmpeg_failure_is_reported(tmp_path):
    partial = tmp_path / "v.partial.mp4"
    with pytest.raises(RuntimeError, match="exit 3.*bad codec"):
        _encode(iter([np.zeros((4, 4, 3), np.uint8)]), _sink(partial, 3, "bad codec"), partial)
    assert not partial.exists()  # the sink wrote it before failing


def test_encode_success_keeps_the_output(tmp_path):
    partial = tmp_path / "v.partial.mp4"
    _encode(iter([np.ones((4, 4, 3), np.uint8)]), _sink(partial), partial)
    assert partial.read_bytes() == np.ones((4, 4, 3), np.uint8).tobytes()


def test_failed_png_render_keeps_the_previous_frames(tmp_path, monkeypatch):
    import trabec.viz.video as video

    path = _recording().save(tmp_path / "r.npz")
    res = render_video(path, tmp_path / "v.mp4", fps=5, seconds=1.0, size=(64, 36), encoder=None)
    before = sorted(p.name for p in res.path.iterdir())
    calls = {"n": 0}
    real = video.render_frame

    def flaky(*a, **k):
        calls["n"] += 1
        if calls["n"] == 3:
            raise KeyError("render broke")
        return real(*a, **k)

    monkeypatch.setattr(video, "render_frame", flaky)
    with pytest.raises(KeyError):
        render_video(path, tmp_path / "v.mp4", fps=5, seconds=1.0, size=(64, 36), encoder=None)
    assert sorted(p.name for p in res.path.iterdir()) == before
    assert not list(tmp_path.glob("*.partial"))


def test_ffmpeg_lookup_honours_the_override(monkeypatch, tmp_path):
    monkeypatch.setenv("TRABEC_VIZ_FFMPEG", str(tmp_path / "nope"))
    assert find_ffmpeg() == str(tmp_path / "nope")
    assert ffmpeg_encoders(str(tmp_path / "nope")) == frozenset()


# ----------------------------------------------------------------------------- conditions overlays


def _spec(force):
    from trabec.viz.scene import LoadGroup, SceneSpec, SupportPatch

    solid = np.zeros(GRID.shape, dtype=bool)
    solid[0] = True
    lo, hi = GRID.extent
    tip = (hi[0], (lo[1] + hi[1]) / 2, (lo[2] + hi[2]) / 2)
    support = SupportPatch((lo[0], tip[1], tip[2]), tuple(lo), (lo[0], hi[1], hi[2]), 0, -1, 45)
    return SceneSpec(
        GRID,
        (LoadGroup("tip", 0, tip, force, 9),),
        (support,),
        solid,
        np.zeros(GRID.shape, dtype=bool),
        k=1.0,
    )


def _scene_recording(steps=6, label=""):
    rec = _recording(steps=0, verify=False)
    rec.set_scene(_spec((0.0, 0.0, -10.0)))
    axes = [np.arange(n) + 0.5 for n in GRID.shape]
    X, _, _ = np.meshgrid(*axes, indexing="ij")
    for k in range(steps):
        if k == steps // 2:
            rec.mark(CONDITIONS, label, scene=_spec((0.0, 5.0, -8.660254037844386)))
        rec.record(
            np.clip(X / 10 + 0.1 * k, 0, 1),
            {"iteration": k, "J": 1.0, "volume": 0.3},
            field=np.full(GRID.shape, float(k + 1)),
        )
    return rec


def test_conditions_caption_comes_from_the_change(tmp_path):
    rec = load(_scene_recording().save(tmp_path / "r.npz"))
    plans = plan_frames(rec, fps=20, hold_event=1.2)
    captions = {p.caption for p in plans if p.caption}
    assert captions == {"load tip rotated 30°"}
    # an explicit caption still wins; a label alone yields to the data
    labelled = load(_scene_recording(label="free text").save(tmp_path / "l.npz"))
    assert {p.caption for p in plan_frames(labelled, fps=20) if p.caption} == {
        "load tip rotated 30°"
    }


def test_the_change_is_highlighted_for_about_a_second(tmp_path):
    from trabec.viz.video import scene_content

    rec = load(_scene_recording().save(tmp_path / "r.npz"))
    fps = 20
    plans = plan_frames(rec, fps=fps, hold_event=1.2)
    lit = [p for p in plans if p.pulse > 0]
    assert lit and all(p.highlight_at == 3 for p in lit)
    assert 0.8 <= len(lit) / fps <= 1.05
    first = scene_content(rec, lit[0])
    assert first.diff.loads == (0,) and first.previous is not None and first.pulse > 0
    np.testing.assert_allclose(first.spec.loads[0].force, (0.0, 5.0, -8.660254037844386))
    # the hold already shows the new conditions on the old shape, through its whole length
    held = [p for p in plans if p.scene_step == 3]
    assert held and all(p.s == pytest.approx(2.0) for p in held)
    assert all(scene_content(rec, p).spec.loads[0].force[1] == 5.0 for p in held)
    # before the event: the old conditions, nothing highlighted
    early = scene_content(rec, plans[0])
    assert early.spec.loads[0].force == (0.0, 0.0, -10.0) and early.pulse == 0.0
    # after the highlight: the new conditions, calm
    late = scene_content(rec, plans[-1])
    assert late.spec.loads[0].force[1] == 5.0 and late.pulse == 0.0 and late.previous is None


def test_field_only_on_request(tmp_path):
    from trabec.viz.video import scene_content

    rec = load(_scene_recording().save(tmp_path / "r.npz"))
    p = plan_frames(rec, fps=10)[-1]
    assert scene_content(rec, p).field is None
    np.testing.assert_allclose(scene_content(rec, p, field=True).field, float(rec.steps))


def test_recording_without_scenes_has_no_overlays(tmp_path):
    from trabec.viz.video import scene_content

    rec = load(_recording().save(tmp_path / "r.npz"))
    assert all(scene_content(rec, p) is None for p in plan_frames(rec, fps=5))


def test_video_with_overlays_renders(tmp_path):
    path = _scene_recording().save(tmp_path / "r.npz")
    res = render_video(
        path, tmp_path / "v.mp4", fps=5, seconds=2.0, size=(128, 72), encoder=None, field=True
    )
    assert res.frames == 10 and len(sorted(res.path.glob("frame_*.png"))) == 10
