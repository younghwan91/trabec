"""Turn a recording into a video: eased step playback, holds on events, slow orbit, final hold.

Densities are interpolated between optimiser steps, so a few hundred steps fill 20-30 s
smoothly; playback time per step grows with how much the design changes in that step.

A recording that carries its conditions (`RunRecorder.set_scene`, `mark("conditions",
scene=...)`) gets them drawn in every frame (`viz.scene`, `render.render_frame`). At a conditions
event the hold already shows the new conditions on the old shape, the changed loads or supports
pulse for about a second with the previous ones as grey ghosts, and the caption is generated from
the change ("load swing rotated 30°"). `field=True` colours the surface by the recording's
per-step field, if it has one.

Encoding goes through an ffmpeg executable (`TRABEC_VIZ_FFMPEG`, else `ffmpeg` on PATH) and only
picks licence-clean encoders by itself: libopenh264 (H.264 in MP4, BSD) first, then libvpx-vp9
(VP9 in WebM, BSD). libx264 (GPL) is used only when asked for by name. Without any of them the
frames are written as a PNG sequence. A recording renders to the same frames every time.
"""

from __future__ import annotations

import contextlib
import functools
import logging
import math
import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import NamedTuple

import numpy as np
from PIL import Image

from trabec.viz.overlays import overlay_extent
from trabec.viz.record import CONDITIONS, EVALUATOR, VERIFIED, Event, Recording, load
from trabec.viz.render import (
    Camera,
    Overlay,
    Style,
    render_frame,
    resolve_backend,
)
from trabec.viz.scene import SceneDiff, SceneFrame, diff_scenes

log = logging.getLogger(__name__)

_RANK = {"unknown": 0, "surrogate": 0, "fem": 1, "verified": 2}


@dataclass(frozen=True)
class FramePlan:
    t: float  # seconds
    s: float  # step position, 0 .. steps-1 (fractional between steps)
    azimuth: float
    caption: str = ""
    caption_alpha: float = 0.0
    verified: Event | None = None  # set during the hold of a "verified" event about this step
    scene_step: int | None = None  # show this step's conditions (the hold of a conditions event)
    highlight_at: int | None = None  # the conditions event (its `at`) whose change is highlighted
    pulse: float = 0.0  # highlight strength, 0 .. 1


class _Piece(NamedTuple):
    kind: str  # "play" or "hold"
    t0: float
    length: float
    s0: int
    s1: int
    events: tuple[Event, ...]


@dataclass
class VideoResult:
    path: Path  # the video file, or the directory of PNG frames
    frames: int
    fps: int
    encoder: str | None  # None: PNG sequence
    backend: str  # renderer that drew the frames: "vtk" or "matplotlib"
    plan: list[FramePlan] = field(repr=False, default_factory=list)


def caption_for(e: Event, rec: Recording) -> str:
    if e.kind == VERIFIED:
        # a "verified" caption must agree with the badge, so no custom text here
        if rec.verification_of(e.at - 1) is not None:
            return "design checked by FEM"
        if rec.synthetic:
            return "final design (synthetic data, no FEM check)"
        return "verification mark without FEM evidence: not verified"
    if "caption" in e.data and e.kind != EVALUATOR:
        return str(e.data["caption"])
    if e.kind == CONDITIONS:
        change = conditions_change(rec, e.at)
        if change is not None and change.captions:
            return change.caption()
        return e.label or "conditions changed \u2192 design adapts"
    if e.kind == EVALUATOR:
        if rec.synthetic:  # no evaluator ran on made-up data
            return "evaluator switch (synthetic data, no FEM)"
        return {
            "fem": "FEM takes over the evaluation",
            "surrogate": "surrogate drives the search (unverified)",
        }.get(e.label, f"evaluator: {e.label}")
    return e.label or e.kind


def conditions_change(rec: Recording, at: int) -> SceneDiff | None:
    """What changed at a conditions event `at`: the scene before it against the one from it on;
    None if the recording does not carry both."""
    old, new = rec.scene_at(at - 1), rec.scene_at(at)
    if old is None or new is None or old is new:
        return None
    return diff_scenes(old, new)


def _pulse(dt: float, length: float) -> float:
    """Highlight strength `dt` seconds after a change: two beats a second, fading out at the
    end of `length`."""
    if not 0.0 <= dt < length:
        return 0.0
    wave = 0.6 + 0.4 * math.cos(2 * math.pi * dt / 0.5)
    return wave * min(1.0, (length - dt) / 0.25)


def _ease(x: float, amount: float = 0.6) -> float:
    """Blend of linear and cosine ease-in-out on [0, 1]."""
    return (1 - amount) * x + amount * (0.5 - 0.5 * math.cos(math.pi * x))


def plan_frames(
    rec: Recording,
    *,
    fps: int = 30,
    seconds: float | None = None,
    hold_event: float = 1.2,
    hold_end: float = 2.5,
    fade: float = 0.8,
    camera: Camera | None = None,
    orbit_deg: float = 40.0,
    highlight: float = 1.0,
) -> list[FramePlan]:
    """Where each video frame sits in the run. `seconds` is the total length including holds;
    by default the steps get clip(steps / 8, 2, 24) seconds plus the holds. A conditions
    event's change is highlighted for `highlight` seconds from the start of its hold."""
    camera = camera or Camera()
    n = rec.steps
    # holds: events grouped by the step they follow (an event at 0 holds on the first step)
    holds: dict[int, list[Event]] = {}
    for e in rec.events:
        holds.setdefault(min(max(e.at - 1, 0), n - 1), []).append(e)
    last = n - 1
    hold_len = {k: hold_event for k in holds}
    hold_len[last] = max(hold_end, hold_len.get(last, 0.0))
    total_hold = sum(hold_len.values())
    if seconds is None:
        play = float(np.clip(n / 8.0, 2.0, 24.0)) if n > 1 else 0.0
    else:
        if seconds <= 0:
            raise ValueError("seconds must be positive")
        play = seconds - total_hold if n > 1 else 0.0
        if n > 1 and play < 0.4 * seconds:  # holds would crowd out the run: shrink them
            scale = 0.6 * seconds / total_hold
            hold_len = {k: v * scale for k, v in hold_len.items()}
            play = 0.4 * seconds
        if n == 1:
            hold_len = {last: seconds}
    total = play + sum(hold_len.values())
    n_frames = max(1, round(total * fps))

    # playback time per step interval: half uniform, half by how much the density moves
    if n > 1:
        change = np.array(
            [float(np.abs(rec.density(k + 1) - rec.density(k)).mean()) for k in range(n - 1)]
        )
        moved = change / change.sum() if change.sum() > 0 else np.full(n - 1, 1.0 / (n - 1))
        w = 0.5 / (n - 1) + 0.5 * moved  # an array even when nothing moves
        dur = play * w
    else:
        dur = np.zeros(0)

    # timeline: play segments up to each hold step, then the hold
    pieces: list[_Piece] = []
    t = 0.0
    k = 0
    for stop in sorted(hold_len):
        if stop > k:
            length = float(dur[k:stop].sum())
            pieces.append(_Piece("play", t, length, k, stop, ()))
            t += length
            k = stop
        pieces.append(_Piece("hold", t, hold_len[stop], stop, stop, tuple(holds.get(stop, []))))
        t += hold_len[stop]

    plans = []
    for i in range(n_frames):
        ti = i / fps
        cur = pieces[0]
        for pc in pieces:
            if pc.t0 <= ti:
                cur = pc
        if cur.kind == "play":
            x = (ti - cur.t0) / cur.length if cur.length > 0 else 1.0
            s = cur.s0 + _step_at(dur[cur.s0 : cur.s1], x)
            verified = None
        else:
            s = float(cur.s0)
            # the badge follows Recording.verification_of, the single rule for "verified"
            has_mark = any(e.kind == VERIFIED for e in cur.events)
            verified = rec.verification_of(cur.s0) if has_mark else None
        # captions: shown during their hold, then fade out
        caption, alpha = "", 0.0
        for pc in pieces:
            if pc.kind == "hold" and pc.events and pc.t0 <= ti < pc.t0 + pc.length + fade:
                caption = " \u00b7 ".join(caption_for(e, rec) for e in pc.events)
                fade_in = min(1.0, (ti - pc.t0) / 0.2)
                fade_out = 1.0 if ti < pc.t0 + pc.length else 1 - (ti - pc.t0 - pc.length) / fade
                alpha = max(0.0, min(fade_in, fade_out))
        # conditions: the hold shows the new ones; the change pulses for `highlight` seconds
        scene_step, lit_at, pulse = None, None, 0.0
        for pc in pieces:
            if pc.kind != "hold":
                continue
            cond = [e for e in pc.events if e.kind == CONDITIONS]
            if not cond:
                continue
            if pc is cur:
                scene_step = cond[-1].at
            beat = _pulse(ti - pc.t0, highlight)
            if beat > 0:
                lit_at, pulse = cond[-1].at, beat
        az = camera.azimuth + orbit_deg * (ti / total if total > 0 else 0.0)
        plans.append(FramePlan(ti, s, az, caption, alpha, verified, scene_step, lit_at, pulse))
    return plans


def _step_at(dur: np.ndarray, x: float) -> float:
    """Fractional step offset at eased fraction x of a play segment with these durations."""
    x = _ease(float(np.clip(x, 0.0, 1.0)))
    cum = np.concatenate([[0.0], np.cumsum(dur)])
    if cum[-1] <= 0:
        return x * len(dur)
    return float(np.interp(x * cum[-1], cum, np.arange(len(cum))))


# ----------------------------------------------------------------------------- frame content


def baseline_resets(rec: Recording) -> list[int]:
    """Steps where the objective's baseline restarts: the conditions events."""
    return sorted({e.at for e in rec.events if e.kind == CONDITIONS and 0 < e.at < rec.steps})


def objective_series(rec: Recording) -> np.ndarray:
    """J over J_first, the first recorded J of its period; a period starts at the start of the
    recording and at each conditions event (`baseline_resets`). The rows' own "J0" is ignored
    on purpose: it may come from another run (a warm start) or survive a conditions change,
    and then the number would not match the baseline its label names. Steps without J are
    NaN."""
    resets = set(baseline_resets(rec))
    out = []
    first = None
    for i, r in enumerate(rec.rows):
        if i in resets:
            first = None
        j = r.get("J")
        if isinstance(j, (int, float)) and not isinstance(j, bool) and math.isfinite(j):
            first = first if first is not None else j
            out.append(j / first if first else math.nan)
        else:
            out.append(math.nan)
    return np.asarray(out, dtype=float)


def _volume(rows: list[dict]) -> np.ndarray:
    return np.asarray([r.get("volume", math.nan) for r in rows], dtype=float)


def _lerp(a: np.ndarray, s: float) -> float:
    k = int(math.floor(s))
    f = s - k
    if k + 1 >= len(a) or f == 0.0:
        return float(a[min(k, len(a) - 1)])
    return float((1 - f) * a[k] + f * a[k + 1])


def _evidence_text(e: Event) -> str:
    ev = e.data["evidence"]
    text = f"J = {ev['J']:.4g} \u00b1 {ev['std']:.2g} (FEM)"
    if ev.get("volume") is not None:
        text += f" \u00b7 volume {100 * ev['volume']:.1f} %"
    return text


def frame_content(
    rec: Recording, p: FramePlan, title: str | None = None, subtitle: str | None = None
) -> tuple[np.ndarray, Overlay]:
    """Density and overlay of one planned frame. `title` and `subtitle` (a smaller line under
    it, e.g. where the data came from) default to the recording's meta "title" and
    "subtitle"."""
    s = p.s
    k = int(math.floor(s))
    f = s - k
    rho = rec.density(k)
    if f > 0 and k + 1 < rec.steps:
        rho = (1 - f) * rho + f * rec.density(k + 1)
    obj = objective_series(rec)
    vol = _volume(rec.rows)
    # a blend from the last step of one period into the first step of the next mixes two
    # baselines; it shows the new period's value (that of step k + 1), never the mix
    crossing = f > 0 and (k + 1) in baseline_resets(rec)
    obj_now = float(obj[k + 1]) if crossing else _lerp(obj, s)
    hist = list(obj[: k + 1])
    if f > 0:
        hist.append(obj_now)
    resets = tuple(i for i in baseline_resets(rec) if i < len(hist))
    # a blended frame is only as verified as the less verified of its two steps
    who = [rec.evaluator_at(k)] + ([rec.evaluator_at(k + 1)] if f > 0 else [])
    status = min(who, key=lambda w: _RANK.get(w, 0))
    status = status if status in _RANK else "unknown"
    detail = ""
    # derived here again, not trusted from the plan: only a whole step that
    # Recording.verification_of accepts is shown as verified
    verified = rec.verification_of(k) if p.verified is not None and f == 0.0 else None
    if verified is not None:
        status, detail = "verified", _evidence_text(verified)
    if rec.synthetic:  # overrides everything, "verified" included
        status, detail = "synthetic", ""
    row = rec.rows[min(round(s), rec.steps - 1)]
    it = row.get("iteration", round(s))
    vol_now = _lerp(vol, s)
    baseline = "start of current conditions" if resets else "run start"
    ov = Overlay(
        iteration=int(it) if it is not None else None,
        objective=obj_now if math.isfinite(obj_now) else None,
        objective_baseline=baseline,
        volume=vol_now if math.isfinite(vol_now) else None,
        history=tuple(hist),
        resets=resets,
        status=status,
        status_detail=detail,
        caption=p.caption,
        caption_alpha=p.caption_alpha,
        title=rec.meta.get("title", "") if title is None else title,
        subtitle=str(rec.meta.get("subtitle", "")) if subtitle is None else subtitle,
    )
    return rho, ov


def scene_content(
    rec: Recording,
    p: FramePlan,
    *,
    field: bool = False,
    fit: np.ndarray | None = None,
    field_max: float | None = None,
) -> SceneFrame | None:
    """The conditions one planned frame draws (None if the recording carries none): those of
    the step shown (of the next step during a blend into it, of the event's step during its
    hold), the highlighted change, and with `field` the nearest step's field."""
    k = int(math.floor(p.s))
    step = p.scene_step if p.scene_step is not None else (k + 1 if p.s > k else k)
    spec = rec.scene_at(step)
    if spec is None:
        return None
    diff, previous, pulse = SceneDiff(), None, 0.0
    if p.highlight_at is not None and p.pulse > 0 and spec is rec.scene_at(p.highlight_at):
        change = conditions_change(rec, p.highlight_at)
        if change is not None:
            diff, previous, pulse = change, rec.scene_at(p.highlight_at - 1), float(p.pulse)
    values = rec.field(min(round(p.s), rec.steps - 1)) if field else None
    return SceneFrame(
        spec,
        diff=diff,
        pulse=pulse,
        previous=previous,
        field=values,
        field_label=str(rec.meta.get("field_label", "")),
        field_max=field_max,
        fit=fit,
    )


def conditions_extent(rec: Recording) -> np.ndarray | None:
    """(2, 3) box holding the overlays of every period, so the camera does not jump at a
    change of conditions; None without scenes."""
    boxes = [overlay_extent(spec) for _, spec in rec.scenes]
    if not boxes:
        return None
    pts = np.concatenate(boxes)
    return np.stack([pts.min(0), pts.max(0)])


# ----------------------------------------------------------------------------- encoding

# GPL encoders an ffmpeg build may offer: never picked by "auto"; tools refuse them by name
GPL_ENCODERS = frozenset({"libx264", "libx264rgb", "libx265", "libxvid", "libxavs", "libxavs2"})
AUTO_ENCODERS = ("libopenh264", "libvpx-vp9")  # licence-clean, in order of preference
CONTAINERS = {"libopenh264": ".mp4", "libvpx-vp9": ".webm", "libx264": ".mp4"}
BITS_PER_PIXEL = 0.16  # bitrate = 0.16 * w * h * fps: 9.95 Mbit/s at 1080p30, 4.4 at 720p30


def find_ffmpeg() -> str | None:
    """`TRABEC_VIZ_FFMPEG` if set, else `ffmpeg` on PATH."""
    exe = os.environ.get("TRABEC_VIZ_FFMPEG")
    if exe:
        return exe
    return shutil.which("ffmpeg")


@functools.cache
def ffmpeg_encoders(exe: str) -> frozenset[str]:
    try:
        out = subprocess.run(
            [exe, "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=30
        ).stdout
    except (OSError, subprocess.TimeoutExpired):
        return frozenset()
    names = set()
    for line in out.splitlines():
        parts = line.split()
        if len(parts) > 1 and parts[0].startswith("V"):
            names.add(parts[1])
    return frozenset(names)


def choose_encoder(available: frozenset[str] | set[str], requested: str | None) -> str | None:
    """The encoder to use: "auto" takes the first licence-clean one available (None if there is
    none: PNG sequence), None means PNG sequence, a name must be known and available."""
    if requested is None:
        return None
    if requested == "auto":
        return next((e for e in AUTO_ENCODERS if e in available), None)
    if requested not in CONTAINERS:
        raise ValueError(f"unknown encoder {requested!r}; use 'auto', None or one of {CONTAINERS}")
    if requested not in available:
        raise RuntimeError(f"encoder {requested!r} is not available in this ffmpeg")
    if requested in GPL_ENCODERS:
        log.warning("encoder %s is GPL-licensed; it runs as a separate ffmpeg process", requested)
    return requested


def bitrate(size: tuple[int, int], fps: int) -> int:
    """Target bits per second for the bitrate-driven encoders."""
    w, h = size
    return round(BITS_PER_PIXEL * w * h * fps)


def ffmpeg_cmd(exe: str, enc: str, size: tuple[int, int], fps: int, out: Path) -> list[str]:
    w, h = size
    if enc == "libx264":
        codec = ["-c:v", "libx264", "-preset", "medium", "-crf", "18", "-threads", "4"]
    elif enc == "libopenh264":
        codec = ["-c:v", "libopenh264", "-rc_mode", "bitrate", "-b:v", str(bitrate(size, fps))]
        codec += ["-g", str(2 * fps)]
    elif enc == "libvpx-vp9":
        codec = [
            "-c:v", "libvpx-vp9", "-b:v", str(bitrate(size, fps)), "-deadline", "good",
            "-cpu-used", "4", "-row-mt", "0", "-threads", "1", "-g", str(2 * fps),
        ]  # fmt: skip
    else:
        raise ValueError(f"unknown encoder {enc!r}")
    container = ["-movflags", "+faststart"] if out.suffix == ".mp4" else []
    return [
        exe, "-y", "-loglevel", "error",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", str(fps), "-i", "-",
        "-an", *codec, "-pix_fmt", "yuv420p", *container,
        "-fflags", "+bitexact", "-flags:v", "+bitexact", "-map_metadata", "-1",
        str(out),
    ]  # fmt: skip


def decode_video(path: str | Path, size: tuple[int, int]) -> np.ndarray:
    """All frames of a video as (n, h, w, 3) uint8, through the same ffmpeg."""
    exe = find_ffmpeg()
    if exe is None:
        raise RuntimeError("no ffmpeg to decode with")
    w, h = size
    r = subprocess.run(
        [exe, "-loglevel", "error", "-i", str(path), "-map", "0:v:0",
         "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True, check=True,
    )  # fmt: skip
    return np.frombuffer(r.stdout, np.uint8).reshape(-1, h, w, 3)


def render_video(
    recording_path: str | Path,
    out_path: str | Path,
    *,
    fps: int = 30,
    seconds: float | None = None,
    size: tuple[int, int] = (1280, 720),
    camera: Camera | None = None,
    style: Style | None = None,
    title: str | None = None,
    subtitle: str | None = None,
    hold_event: float = 1.2,
    hold_end: float = 2.5,
    orbit_deg: float = 40.0,
    encoder: str | None = "auto",
    progress: Callable[[int, int], None] | None = None,
    conditions: bool = True,
    field: bool = False,
    field_max: float | None = None,
) -> VideoResult:
    """Render the recording at `recording_path` to a video next to `out_path`.

    The suffix follows the encoder (.mp4 for H.264, .webm for VP9). `encoder`: "auto" (a
    licence-clean encoder if ffmpeg has one, else PNGs), None (PNGs), or an encoder name, which
    must be available. PNG frames go to `<out_path stem>_frames/`. `title` and `subtitle` default
    to the recording's meta "title" and "subtitle". A failed render leaves no partial video
    behind. `conditions` draws the recording's loads, supports and regions (if it carries them);
    `field` colours the surface by its per-step field (off by default), on a fixed scale from 0
    to `field_max` if given."""
    w, h = size
    if w % 2 or h % 2:
        raise ValueError(f"size must be even for yuv420p video, got {size}")
    rec = load(recording_path)
    camera = camera or Camera()
    style = style or Style()
    exe = find_ffmpeg() if encoder is not None else None
    enc = choose_encoder(ffmpeg_encoders(exe) if exe else frozenset(), encoder)
    plans = plan_frames(
        rec,
        fps=fps,
        seconds=seconds,
        hold_event=hold_event,
        hold_end=hold_end,
        camera=camera,
        orbit_deg=orbit_deg,
    )
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    backend = resolve_backend(style.backend)
    style = replace(style, backend=backend)
    fit = conditions_extent(rec) if conditions else None

    def frames():
        for i, p in enumerate(plans):
            rho, ov = frame_content(rec, p, title, subtitle)
            sf = (
                scene_content(rec, p, field=field, fit=fit, field_max=field_max)
                if conditions
                else None
            )
            cam = replace(camera, azimuth=p.azimuth)
            yield render_frame(
                rho, rec.grid, camera=cam, style=style, overlay=ov, size=size, scene=sf
            )
            if progress is not None:
                progress(i + 1, len(plans))

    if enc is None:
        # written beside the target and swapped in only when complete
        frames_dir = out_path.with_name(out_path.stem + "_frames")
        partial_dir = frames_dir.with_name(frames_dir.name + ".partial")
        shutil.rmtree(partial_dir, ignore_errors=True)
        partial_dir.mkdir(parents=True)
        try:
            for i, img in enumerate(frames()):
                Image.fromarray(img).save(partial_dir / f"frame_{i:05d}.png")
        except BaseException:
            shutil.rmtree(partial_dir, ignore_errors=True)
            raise
        shutil.rmtree(frames_dir, ignore_errors=True)
        partial_dir.rename(frames_dir)
        return VideoResult(frames_dir, len(plans), fps, None, backend, plans)

    final = out_path.with_suffix(CONTAINERS[enc])
    partial = final.with_name(final.stem + ".partial" + final.suffix)
    _encode(frames(), ffmpeg_cmd(exe, enc, size, fps, partial), partial)
    partial.replace(final)
    return VideoResult(final, len(plans), fps, enc, backend, plans)


def _encode(frames, cmd: list[str], partial: Path) -> None:
    """Pipe frames into ffmpeg; on any failure remove the partial file and raise with ffmpeg's
    own message, keeping a rendering error as the cause."""
    with tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=err)
        try:
            for img in frames:
                proc.stdin.write(img.tobytes())
            proc.stdin.close()
            code = proc.wait()
        except BrokenPipeError:
            with contextlib.suppress(BrokenPipeError):
                proc.stdin.close()
            code = proc.wait()
            err.seek(0)
            partial.unlink(missing_ok=True)
            msg = err.read().decode(errors="replace").strip()
            raise RuntimeError(f"ffmpeg stopped early (exit {code}): {msg}") from None
        except BaseException:
            proc.kill()
            proc.wait()
            with contextlib.suppress(BrokenPipeError):
                proc.stdin.close()
            partial.unlink(missing_ok=True)
            raise
        if code != 0:
            err.seek(0)
            partial.unlink(missing_ok=True)
            msg = err.read().decode(errors="replace").strip()
            raise RuntimeError(f"ffmpeg failed (exit {code}): {msg}")
