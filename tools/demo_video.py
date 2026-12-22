"""Synthetic recordings of example problems -> one short video with the conditions drawn in.

For each problem file (default: the cantilever and the drone frame) the problem's real domain,
loads, supports and uncertainty bands are drawn, while the density is made up: grey material
condenses into bars that run from each loaded region to the nearest support, bent along the
load's direction. Halfway, the first direction-uncertain case is rotated by `--rotate` degrees
(a real change of the case, so the overlay, its highlight and the caption come from the data)
and the bars re-route. Nothing here is an optimisation result: every recording is marked
synthetic, so every frame carries the SYNTHETIC badge and nothing shows as verified.

    uv run --group viz python tools/demo_video.py              # build/video/scene_demo.webm
    uv run --group viz python tools/demo_video.py --size 640 360 --seconds 4

Writes one video per problem, joins them (same encoder settings, stream copy) and renders
`--stills` lossless PNGs straight from the recordings: the first problem's change highlight,
and the second problem before and during its change. The render time of each part is stored with
the runtime record (`trabec.runtime.configure`), the host and the renderer in
`<out stem>.timing.json` beside the video.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import subprocess
import time
from dataclasses import replace
from pathlib import Path

import numpy as np
from PIL import Image

from trabec import runtime
from trabec.examples import load_problem
from trabec.problem.spec import direction_case
from trabec.viz.record import CONDITIONS, GridMeta, RunRecorder, load
from trabec.viz.render import Camera, Style, render_frame
from trabec.viz.scene import SceneSpec, scene_from_problem
from trabec.viz.video import (
    conditions_extent,
    find_ffmpeg,
    frame_content,
    render_video,
    scene_content,
)

ROOT = Path(__file__).resolve().parents[1]
PROBLEMS = ("problems/cantilever.yaml", "problems/drone_frame.yaml")


def rotated_cases(problem, degrees: float) -> tuple[list, str]:
    """The problem's cases with the first direction-uncertain one turned by `degrees` in its
    own plane (rebuilt with `direction_case`, so its moments match), and that case's name."""
    cases = list(problem.cases)
    for i, c in enumerate(cases):
        if c.direction is not None:
            d = c.direction
            R = c.mean.shape[0]
            theta = d.theta0 + math.radians(degrees)
            cases[i] = direction_case(c.name, R, d.ix, d.iy, d.magnitude, theta, d.sigma, c.weight)
            return cases, c.name
    raise ValueError(f"problem {problem.name!r} has no direction-uncertain case to rotate")


def _capsules(grid: GridMeta, segments, radius: float) -> np.ndarray:
    """Signed distance (mm) from the cell centres to a union of capsules, negative inside."""
    axes = [grid.origin[a] + (np.arange(n) + 0.5) * grid.h for a, n in enumerate(grid.shape)]
    P = np.stack(np.meshgrid(*axes, indexing="ij"), -1)
    d = np.full(grid.shape, np.inf)
    for a, b in segments:
        a, b = np.asarray(a, float), np.asarray(b, float)
        ab = b - a
        L2 = float(ab @ ab)
        t = np.clip(((P - a) @ ab) / L2, 0.0, 1.0) if L2 > 0 else np.zeros(grid.shape)
        d = np.minimum(d, np.linalg.norm(P - (a + t[..., None] * ab), axis=-1))
    return d - radius


def made_up_layout(spec: SceneSpec) -> np.ndarray:
    """Signed distance of a made-up bar layout: from each loaded region a bar along its load
    line into the domain, then on to the nearest support. Not a design; it only reacts to the
    conditions so that a change of them shows."""
    lo, hi = spec.grid.extent
    size = float(np.max(hi - lo))
    inset = lo + spec.grid.h, hi - spec.grid.h
    supports = [np.asarray(s.centroid) for s in spec.supports]
    segments = []
    for g in spec.loads:
        p = np.asarray(g.centroid)
        f = np.asarray(g.force if g.moment is None and np.any(g.force) else (0.0, 0.0, 0.0))
        if g.scenarios:
            f = np.asarray(max(g.scenarios, key=lambda s: np.linalg.norm(s)))
        bend = p
        if np.any(f):
            d = f / np.linalg.norm(f)
            # into the material: along the load when it pushes, against it when it pulls
            bend = np.clip(p + (d if g.push else -d) * 0.3 * size, *inset)
            segments.append((p, bend))
        if supports:
            s = min(supports, key=lambda q: np.linalg.norm(q - bend))
            segments.append((bend, s))
    for a, b in zip(supports, supports[1:], strict=False):
        segments.append((a, b))
    return _capsules(spec.grid, segments, max(1.5 * spec.grid.h, 0.045 * size))


def synth_recording(problem, steps: int, rotate_deg: float, seed: int = 0) -> RunRecorder:
    """Made-up densities on the problem's grid under its real conditions; at `steps // 2` the
    first direction-uncertain case turns by `rotate_deg` (a conditions mark with the scene)."""
    before = scene_from_problem(problem)
    cases, _ = rotated_cases(problem, rotate_deg)
    after = scene_from_problem(problem, cases)
    grid = before.grid
    solid, void = before.solid, before.void
    rng = np.random.default_rng(seed)
    noise = rng.standard_normal(grid.shape) * 0.15
    vf = problem.settings.volume_fraction

    def design(sd, beta):
        phi = -sd / (1.5 * grid.h) + noise
        rho = 1.0 / (1.0 + np.exp(-beta * phi))
        return np.where(solid, 1.0, np.where(void, 0.0, rho))

    sd_a, sd_b = made_up_layout(before), made_up_layout(after)
    rec = RunRecorder(
        grid,
        synthetic=True,  # every frame is labelled synthetic and nothing is shown as verified
        meta={"title": f"{problem.name}: synthetic demo, not an optimisation result"},
    )
    rec.set_scene(before)
    half = steps // 2
    grey = np.where(solid, 1.0, np.where(void, 0.0, vf))
    for k in range(steps):
        if k == half:
            rec.mark(CONDITIONS, scene=after)  # the caption comes from the change itself
        if k < half:
            a = 1.0 - math.exp(-k / (0.12 * steps))
            beta = 1.0 + 7.0 * k / half
            rho = (1 - a) * grey + a * design(sd_a, beta)
            J = 0.55 + 0.45 * math.exp(-k / (0.1 * steps))
        else:
            m = 1.0 - math.exp(-(k - half) / (0.07 * steps))
            rho = (1 - m) * design(sd_a, 8.0) + m * design(sd_b, 8.0)
            J = 0.6 + 0.4 * math.exp(-(k - half) / (0.08 * steps))
        rec.record(rho, {"iteration": k, "J": J, "volume": float(rho[~(solid | void)].mean())})
    return rec


def _still(rec_path: Path, plan, out: Path, size, camera: Camera) -> Path:
    """One frame rendered straight from the recording (lossless), as the video draws it."""
    rec = load(rec_path)
    rho, ov = frame_content(rec, plan)
    sf = scene_content(rec, plan, fit=conditions_extent(rec))
    img = render_frame(
        rho,
        rec.grid,
        camera=replace(camera, azimuth=plan.azimuth),
        style=Style(),
        overlay=ov,
        size=size,
        scene=sf,
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(img).save(out)
    return out


def _join(parts: list[Path], out: Path) -> Path:
    exe = find_ffmpeg()
    listing = out.with_suffix(".txt")
    listing.write_text("".join(f"file '{p.resolve()}'\n" for p in parts))
    try:
        subprocess.run(
            [
                exe,
                "-y",
                "-loglevel",
                "error",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(listing),
                "-c",
                "copy",
                str(out),
            ],
            check=True,
        )
    finally:
        listing.unlink(missing_ok=True)
    return out


def timing_record(
    record: dict, timings: list[dict], parts, size, fps: int, load_before: list[float]
) -> dict:
    """What a render time needs to be read: the runtime record, the host's CPU and its load
    average before and after the run, the renderer and encoder, and the per-part times (wall
    time of `render_video`)."""
    try:
        import vtk

        vtk_version = vtk.vtkVersion.GetVTKVersion()
    except ImportError:
        vtk_version = None
    cpu = ""
    try:
        cpu = next(
            (ln.split(":", 1)[1].strip() for ln in Path("/proc/cpuinfo").read_text().splitlines()
             if ln.startswith("model name")), "")  # fmt: skip
    except OSError:
        pass
    return {
        "runtime": record,
        "host": {
            "cpu": cpu,
            "cores": os.cpu_count(),
            "load_average_before": load_before,
            "load_average_after": list(os.getloadavg()),
            "platform": platform.platform(),
        },  # fmt: skip
        "renderer": parts[0].backend if parts else None,
        "vtk": vtk_version,
        "encoder": parts[0].encoder if parts else None,
        "size": list(size),
        "fps": fps,
        "parts": timings,
        "frames": sum(t["frames"] for t in timings),
        "seconds": round(sum(t["seconds"] for t in timings), 2),
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("problems", nargs="*", type=Path, default=[ROOT / p for p in PROBLEMS])
    ap.add_argument("--out", type=Path, default=ROOT / "build" / "video" / "scene_demo.webm")
    ap.add_argument("--stills", type=Path, default=ROOT / "build" / "video" / "stills")
    ap.add_argument("--seconds", type=float, default=8.0, help="per problem")
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--size", type=int, nargs=2, default=(1280, 720))
    ap.add_argument("--steps", type=int, default=80)
    ap.add_argument("--rotate", type=float, default=30.0, help="degrees")
    ap.add_argument("--encoder", default="auto", help="'auto', 'none' (PNGs) or a name")
    ap.add_argument("--threads", type=int, default=1, help="torch threads (runtime record)")
    args = ap.parse_args()
    record = runtime.configure(threads=args.threads)
    print("runtime:", record)
    load_before = list(os.getloadavg())
    size = tuple(args.size)
    encoder = None if args.encoder == "none" else args.encoder
    camera = Camera(azimuth=-60.0, elevation=28.0)

    parts, stills, timings = [], [], []
    for n, path in enumerate(args.problems):
        problem = load_problem(path)
        rec = synth_recording(problem, args.steps, args.rotate)
        rec_path = rec.save(args.out.with_name(f"{args.out.stem}_{n}_{problem.name}.npz"))
        t0 = time.perf_counter()
        res = render_video(
            rec_path,
            args.out.with_name(f"{args.out.stem}_{n}_{problem.name}{args.out.suffix}"),
            fps=args.fps,
            seconds=args.seconds,
            size=size,
            camera=camera,
            hold_event=1.4,
            hold_end=1.5,
            orbit_deg=30.0,
            encoder=encoder,
        )
        dt = time.perf_counter() - t0
        print(f"{res.path}: {res.frames} frames, renderer {res.backend}, encoder {res.encoder}, "
              f"{dt:.1f} s ({dt / res.frames:.3f} s/frame)")  # fmt: skip
        timings.append({"part": res.path.name, "frames": res.frames, "seconds": round(dt, 2),
                        "seconds_per_frame": round(dt / res.frames, 4)})  # fmt: skip
        parts.append(res)
        # stills: the change highlight of every problem, and the last one before its change
        plan = res.plan
        lit = max(range(len(plan)), key=lambda i: plan[i].pulse * plan[i].caption_alpha)
        tag = f"{n + 1}_{problem.name}"
        if n == len(args.problems) - 1:
            ev = next(i for i, p in enumerate(res.plan) if p.scene_step is not None)
            stills.append(
                _still(
                    rec_path,
                    res.plan[max(ev - 1, 0)],
                    args.stills / f"{tag}_before_change.png",
                    size,
                    camera,
                )
            )
        stills.append(
            _still(rec_path, res.plan[lit], args.stills / f"{tag}_change.png", size, camera)
        )
    timing = timing_record(record, timings, parts, size, args.fps, load_before)
    side = args.out.with_name(args.out.stem + ".timing.json")
    side.parent.mkdir(parents=True, exist_ok=True)
    side.write_text(json.dumps(timing, indent=2) + "\n")
    print(side)
    if all(r.encoder is not None for r in parts):
        out = _join([r.path for r in parts], args.out.with_suffix(parts[0].path.suffix))
        print(out)
    for s in stills:
        print(s)


if __name__ == "__main__":
    print("ffmpeg:", find_ffmpeg())
    main()
