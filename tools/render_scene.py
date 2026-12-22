"""Render a saved design with its problem's conditions (loads, bands, supports, regions) to a PNG.

    uv run --group viz python tools/render_scene.py problems/cantilever.yaml design.pt \
        --out build/design.png [--h 2.5] [--title "..."] [--view -60 28 --view 35 22]

The design is a density (nx, ny, nz) on the problem's grid, read from `.npy`, `.npz` (an array
named rho, design or x, the only 3-D array, or the last step of a `viz` recording) or `.pt` (a
tensor, or a dict holding one under rho, design or x). The conditions are the problem file's own
(`scene_from_problem`), so the image shows what the optimiser was given. Without VTK (the `viz`
group) the matplotlib fallback draws the arrows, pads and outlines only.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

from trabec.examples import load_problem
from trabec.viz.overlays import render_design_png
from trabec.viz.render import Camera, Style
from trabec.viz.scene import scene_from_problem

KEYS = ("rho", "design", "x")


def _pick(arrays: dict, where: Path) -> np.ndarray:
    for k in KEYS:
        if k in arrays:
            return np.asarray(arrays[k])
    cubes = [np.asarray(v) for v in arrays.values() if np.asarray(v).ndim == 3]
    if len(cubes) == 1:
        return cubes[0]
    raise ValueError(f"{where}: no array named {'/'.join(KEYS)} and not exactly one 3-D array")


def load_design(path: Path) -> np.ndarray:
    """(nx, ny, nz) float32 density from a .npy, .npz or .pt file."""
    path = Path(path)
    if path.suffix == ".npy":
        a = np.load(path, allow_pickle=False)
    elif path.suffix == ".npz":
        with np.load(path, allow_pickle=False) as z:
            if "densities" in z.files and "meta" in z.files:  # a viz recording
                from trabec.viz.record import load

                rec = load(path)
                a = rec.density(rec.steps - 1)
            else:
                a = _pick({k: z[k] for k in z.files}, path)
    elif path.suffix == ".pt":
        import torch

        obj = torch.load(path, map_location="cpu", weights_only=True)
        if isinstance(obj, dict):
            obj = _pick(
                {k: v.detach().numpy() for k, v in obj.items() if hasattr(v, "detach")}, path
            )
        a = obj.detach().cpu().numpy() if hasattr(obj, "detach") else np.asarray(obj)
    else:
        raise ValueError(f"{path}: expected .npy, .npz or .pt")
    a = np.asarray(a, dtype=np.float32)
    if a.ndim != 3:
        raise ValueError(f"{path}: expected a 3-D density, got shape {a.shape}")
    return a


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("problem", type=Path)
    ap.add_argument("design", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--h", type=float, default=None, help="cell size override (h_mm)")
    ap.add_argument("--title", default=None)
    ap.add_argument("--size", type=int, nargs=2, default=(960, 540), help="per view")
    ap.add_argument(
        "--view",
        type=float,
        nargs=2,
        action="append",
        metavar=("AZ", "EL"),
        help="camera azimuth and elevation in degrees; repeat for more views",
    )
    ap.add_argument("--backend", default="auto", choices=("auto", "vtk", "matplotlib"))
    args = ap.parse_args(argv)
    overrides = {} if args.h is None else {"h_mm": args.h}
    problem = load_problem(args.problem, **overrides)
    design = load_design(args.design)
    scene = scene_from_problem(problem)
    if design.shape != scene.grid.shape:
        raise SystemExit(
            f"design shape {design.shape} does not match the problem's grid {scene.grid.shape}"
            " (pass --h if it was optimised at another cell size)"
        )
    views = tuple(Camera(azimuth=a, elevation=e) for a, e in (args.view or [(-60, 28), (35, 22)]))
    out = render_design_png(
        design,
        scene,
        args.out,
        views=views,
        size=tuple(args.size),
        style=Style(backend=args.backend),
        title=problem.name if args.title is None else args.title,
    )
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
