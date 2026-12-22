"""A real run's recording (`trabec p0 run --record`) -> one video, with where it came from.

    uv run --group viz python tools/run_video.py <run dir>/recording.npz
    uv run --group viz python tools/run_video.py <recording.npz> --out build/video/run.webm \
        --size 640 360 --seconds 6 --encoder none

The video shows the recorded densities step by step under the run's own conditions, titled with
the problem and "real run", and a line under the title with the run's status (steps, converged
or not, "not a result" and "not verified" when the run is not a result), the run's folder and
the commit of the code that ran it. The commit is the one the run recorded; a run without git
(a Modal container) records only its source digest, and the commit is then this checkout's HEAD
when its `src/` is clean (`git status -- src`) and `src/trabec` has the same digest, else
"unknown" (the provenance file says why); `--commit <sha>` names the commit when this checkout
has moved on, again only if that commit's `src/trabec` has the run's digest. The badge is the
recording's own: "FEM evaluated" for every step, "FEM verified" only on a "verified" mark
(which `p0 run` sets only for a converged run whose 0/1 design FEM evaluated). A synthetic
recording, or one that does not say it is a real run, is refused (use tools/demo_video.py for
made-up data).

Encoding goes through `trabec.viz.video.render_video` (licence-clean encoders only; the GPL
ones, `GPL_ENCODERS`, are refused here), else a PNG sequence. `<video stem>.provenance.json`
beside the video records the recording (path, sha256), the run's folder and calls, the commit
and how it was found, the run's status, the renderer and encoder, the video's sha256 (null for a
PNG sequence), the render's wall seconds and
the runtime record (`trabec.runtime.configure`). The dashboard's media library reads it (its own
copy of `SCHEMA`, pinned by tests/test_run_video.py) and labels the video from the run folder only
while that folder's recording has the recorded sha256.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
import time
from dataclasses import replace
from itertools import pairwise
from pathlib import Path

import numpy as np
from scipy import ndimage

from trabec import runtime
from trabec.viz.record import load, save
from trabec.viz.render import Camera
from trabec.viz.video import GPL_ENCODERS, render_video

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = "trabec.run-video/1"


class Refused(Exception):
    pass


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def digest_at(commit: str) -> str | None:
    """`trabec.cli.source_digest()` of the package as committed at `commit` (every .py under
    src/trabec, path and bytes), None if git cannot tell."""

    def git(*a: str) -> bytes:
        return subprocess.run(["git", "-C", str(ROOT), *a], capture_output=True, check=True,
                              timeout=60).stdout  # fmt: skip

    try:
        names = git("ls-tree", "-r", "--name-only", commit, "--", "src/trabec").decode().split()
        h = hashlib.sha256()
        for f in sorted(Path(n) for n in names if n.endswith(".py")):
            h.update(f.relative_to("src/trabec").as_posix().encode())
            h.update(git("show", f"{commit}:{f.as_posix()}"))
    except (OSError, subprocess.SubprocessError):
        return None
    return h.hexdigest()


def resolve_commit(code: dict, local: dict, given: str | None = None) -> dict:
    """{"commit", "basis"} for a call's code record and this checkout's (both as
    `trabec.cli.code_version()` gives them: source_sha256, git, git_dirty). The recorded git sha
    ("recorded"; "recorded, uncommitted changes" when the run's src/ was dirty); else this
    checkout's HEAD only when its src/ is clean and has the run's source digest ("source digest
    matches this checkout's commit"); a matching but uncommitted src/ names no commit
    ("uncommitted source matching this checkout"); else no commit ("unknown: source <digest>").
    `given` (`--commit`) replaces this checkout: it is named only if its committed source has the
    run's digest (`digest_at`)."""
    if code.get("git"):
        basis = "recorded, uncommitted changes" if code.get("git_dirty") else "recorded"
        return {"commit": code["git"], "basis": basis}
    digest = code.get("source_sha256")
    if given is not None:  # a commit named by hand counts only if its source has the digest
        if digest and digest_at(given) == digest:
            return {"commit": given, "basis": "source digest matches the given commit"}
        return {"commit": None, "basis": f"unknown: --commit {given} has another source digest"}
    if digest and local.get("source_sha256") == digest:
        if local.get("git") and local.get("git_dirty") is False:
            return {"commit": local["git"], "basis": "source digest matches this checkout's commit"}
        return {"commit": None, "basis": "uncommitted source matching this checkout"}
    return {"commit": None, "basis": f"unknown: source {str(digest)[:12]}"}


def provenance(rec, run_dir: Path, commit: str | None = None) -> dict:
    """Where a real recording came from; Refused for a synthetic or unlabelled one."""
    meta = rec.meta
    if rec.synthetic:
        raise Refused("a synthetic recording is not a run (use tools/demo_video.py)")
    if meta.get("provenance", {}).get("kind") != "real run":
        raise Refused("the recording does not say it is a real run (trabec p0 run --record)")
    from trabec.cli import code_version

    calls = meta.get("calls", [])
    code = calls[-1].get("code", {}) if calls else {}
    commit = resolve_commit(code, code_version(), commit)
    run = meta.get("run")
    if run is None:  # saved at a checkpoint or after the loop of a call that did not finish
        at = meta.get("session_iteration")
        status = f"unfinished call, to step {at} - not a result - not verified"
    else:
        status = run.get("short") or run["status"]
    return {
        "kind": "real run",
        "synthetic": False,
        "problem": meta["provenance"].get("problem"),
        "run_dir": str(run_dir),
        "calls": calls,
        "commit": commit["commit"],
        "commit_basis": commit["basis"],
        "source_sha256": code.get("source_sha256"),
        "status": status,
        "run": run,
        "steps_recorded": rec.steps,
        "every": meta.get("every"),
    }


SUBTITLE_CHARS = 110  # fits left of the conditions legend at any size (the font scales)


def _shown_dir(run_dir: Path) -> str:
    """The run's folder as the video shows it: relative to the repository when inside it."""
    try:
        return str(run_dir.resolve().relative_to(ROOT))
    except ValueError:
        return str(run_dir)


def subtitle(prov: dict) -> str:
    """Status, run folder and commit in one line; a long folder keeps its end."""
    sha = prov["commit"][:10] if prov["commit"] else "unknown"
    if prov["commit"] and "uncommitted" in prov["commit_basis"]:
        sha += " (uncommitted src)"
    head, tail = f"{prov['status']}  \u00b7  ", f"  \u00b7  commit {sha}"
    room = max(SUBTITLE_CHARS - len(head) - len(tail), 12)
    where = _shown_dir(Path(prov["run_dir"]))
    if len(where) > room:
        where = "\u2026" + where[-(room - 1) :]
    return head + where + tail


def credited(prov: dict, rec) -> str:
    """Status and the scene's credits, which the conditions overlay would otherwise show."""
    credits = rec.scenes[0][1].credits if rec.scenes else ()
    return "  \u00b7  ".join([prov["status"], *credits])


def with_stress(rec, folder: Path):
    """(recording with the stresses of tools/stress_field.py as its field, colour maximum in MPa,
    number of steps solved). A cell without material (density under 0.5) takes the stress of the
    nearest cell with material, so the surface shows the material's stress and not a blend with
    the void beside it. Steps between two solved ones are interpolated. The colour maximum is the
    98th percentile over the last step's material."""
    files = sorted(folder.glob("*.npy"))
    at = [int(f.stem) for f in files]
    if not at or at[0] != 0 or at[-1] != rec.steps - 1:
        raise Refused(f"{folder} must hold the stress of the first and the last recorded step")
    solved = []
    for i, f in zip(at, files, strict=True):
        s, solid = np.load(f), np.asarray(rec.density(i)) >= 0.5
        if s.shape != solid.shape:
            raise Refused(f"{f} has shape {s.shape}, the recording {solid.shape}")
        idx = ndimage.distance_transform_edt(~solid, return_distances=False, return_indices=True)
        solved.append(s[tuple(idx)])
    top = float(np.percentile(solved[-1][solid], 98))
    fields = np.empty(rec.densities.shape, dtype=np.float32)
    for (a, sa), (b, sb) in pairwise(zip(at, solved, strict=True)):
        for i in range(a, b + 1):
            t = (i - a) / (b - a)
            fields[i] = (1 - t) * sa + t * sb
    meta = {**rec.meta, "field_label": "von Mises stress, MPa"}
    # many small arrows would hide the colours: with uncertain-direction loads, draw only
    # the largest force of each such case (not the inertia that balances it)
    scenes = []
    for step, spec in rec.scenes:
        main = {}
        for g in sorted(spec.loads, key=lambda g: g.magnitude):
            if g.band_deg is not None:
                main[g.case] = g
        scenes.append((step, replace(spec, loads=tuple(main.values()) or spec.loads)))
    return replace(rec, fields=fields, meta=meta, scenes=scenes), top, len(at)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("recording", type=Path, help="recording.npz written by p0 run --record")
    ap.add_argument(
        "--out",
        type=Path,
        default=None,
        help="video path (suffix follows the encoder; default <run dir>/run_video.mp4)",
    )
    ap.add_argument(
        "--run-dir",
        type=Path,
        default=None,
        help="the run's folder shown in the video (default: the recording's folder)",
    )
    ap.add_argument(
        "--commit",
        default=None,
        help="the commit the run used, when this checkout has moved on (named only if its "
        "src/trabec has the run's source digest)",
    )
    ap.add_argument(
        "--no-conditions",
        action="store_true",
        help="draw the design only: no loads, supports or legend over it; the line under the "
        "title then gives the run's status and the credits",
    )
    ap.add_argument(
        "--stress",
        type=Path,
        default=None,
        help="folder of tools/stress_field.py: colour the surface by the largest von Mises stress "
        "over the load cases, with a colour bar in place of the conditions legend",
    )
    ap.add_argument("--stress-max", type=float, default=None, help="colour maximum, MPa")
    ap.add_argument("--margin", type=float, default=Camera.margin, help="under 1.06 zooms in")
    ap.add_argument("--seconds", type=float, default=None, help="total length (default: by steps)")
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--size", type=int, nargs=2, default=(1280, 720))
    ap.add_argument("--encoder", default="auto", help="'auto', 'none' (PNGs) or a BSD encoder")
    ap.add_argument("--threads", type=int, default=1, help="torch threads (runtime record)")
    args = ap.parse_args(argv)
    if args.encoder in GPL_ENCODERS:
        print(f"run_video: {args.encoder} is GPL-licensed; use auto, libopenh264 or libvpx-vp9",
              file=sys.stderr)  # fmt: skip
        return 2
    record = runtime.configure(threads=args.threads)
    run_dir = args.run_dir or args.recording.parent
    rec = load(args.recording)
    try:
        prov = provenance(rec, run_dir, args.commit)
    except Refused as err:
        print(f"run_video: {args.recording}: {err}", file=sys.stderr)
        return 2
    line = credited(prov, rec) if args.no_conditions else subtitle(prov)
    source, top, tmp = args.recording, None, None
    if args.stress is not None:
        try:
            rec, top, solved = with_stress(rec, args.stress)
        except Refused as err:
            print(f"run_video: {err}", file=sys.stderr)
            return 2
        top = args.stress_max or top
        prov["stress"] = {"folder": str(args.stress), "steps_solved": solved, "max_mpa": top}
        cases = len(rec.scenes[0][1].cases) if rec.scenes else 0
        line = f"{prov['status']}  \u00b7  colour: largest stress over {cases} load cases (FEM)"
        if any(g.band_deg is not None for _, spec in rec.scenes for g in spec.loads):
            line += "  \u00b7  arrows: main uncertain-direction loads"
        tmp = tempfile.TemporaryDirectory()
        source = save(rec, Path(tmp.name) / "recording.npz")
    out = args.out or run_dir / "run_video.mp4"
    t0 = time.perf_counter()
    res = render_video(
        source,
        out,
        fps=args.fps,
        seconds=args.seconds,
        size=tuple(args.size),
        camera=Camera(azimuth=-60.0, elevation=28.0, margin=args.margin),
        subtitle=line,
        conditions=not args.no_conditions,
        encoder=None if args.encoder == "none" else args.encoder,
        field=args.stress is not None,
        field_max=top,
    )
    if tmp is not None:
        tmp.cleanup()
    dt = time.perf_counter() - t0
    doc = {
        "schema": SCHEMA,
        **prov,
        "recording": {"path": str(args.recording), "sha256": _sha256(args.recording)},
        "video": {
            "path": str(res.path),
            "frames": res.frames,
            "fps": res.fps,
            "encoder": res.encoder,
            "renderer": res.backend,
            "size": list(args.size),
            "render_seconds": round(dt, 2),
            # the dashboard links the video to its run only while it has these bytes
            "sha256": _sha256(res.path) if res.path.is_file() else None,
        },
        "runtime": record,
    }
    side = out.with_name(out.stem + ".provenance.json")  # beside the video or the PNG folder
    side.write_text(json.dumps(doc, indent=1) + "\n")
    print(json.dumps({"video": str(res.path), "provenance": str(side), "frames": res.frames,
                      "encoder": res.encoder, "status": prov["status"]}))  # fmt: skip
    return 0


if __name__ == "__main__":
    sys.exit(main())
