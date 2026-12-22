"""Natural frequencies of a drone-frame design flying free with its motors and payload.

    uv run python tools/drone_modes.py <problem.yaml> <recording.npz> <out dir> \
        [--density 1.27] [--refine 1] [--count 16]

The last recorded step (the 0/1 design of a finished run) and the problem's reference frame at
its mass are solved by `trabec.fem.modal`. The motors and the payload are the problem's lumped
masses, as point masses on the pads' tops and the post tops: they add inertia, no stiffness.
`--refine 2` splits every cell into 2 x 2 x 2 of the same shape, to see how far the grid itself
still changes the numbers. Writes modes.json and, per design, <name>.npz (hz, shapes, material).
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np

from trabec.examples import load_problem
from trabec.examples.drone_frame.loads import MassParams, _top_face
from trabec.fem.modal import natural_modes
from trabec.viz.record import load


def mass_points(problem, params: MassParams) -> list[tuple[np.ndarray, float]]:
    """[(node mask, total g)]: each motor on its pad's top face, the payload on the post tops."""
    a = problem.anchors
    posts = np.zeros([n + 1 for n in problem.domain.design.shape], dtype=bool)
    for i in range(4):
        posts |= _top_face(a[f"post_{i}"]).numpy()
    pads = [_top_face(a[f"pad_{i}"]).numpy() for i in range(4)]
    return [*((p, params.motor) for p in pads), (posts, params.payload)]


def refined(material: np.ndarray, masks, k: int):
    """The same body on a k times finer grid; a mask on a horizontal face keeps that face."""
    fine = material.repeat(k, 0).repeat(k, 1).repeat(k, 2)
    out = []
    for mask, g in masks:
        idx = np.argwhere(mask)
        # a fine node is on the face if the coarse nodes around it all are
        big = np.zeros([k * (n - 1) + 1 for n in mask.shape], dtype=bool)
        for z in np.unique(idx[:, 2]):
            m = mask[:, :, z]
            quads = m[:-1, :-1] & m[1:, :-1] & m[:-1, 1:] & m[1:, 1:]
            for x, y in np.argwhere(quads):
                big[k * x : k * x + k + 1, k * y : k * y + k + 1, k * z] = True
        out.append((big, g))
    return fine, out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("problem", type=Path)
    ap.add_argument("recording", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--density", type=float, default=1.27, help="g/cm3 (PETG)")
    ap.add_argument("--refine", type=int, default=1)
    ap.add_argument("--count", type=int, default=16)
    args = ap.parse_args(argv)
    rec = load(args.recording)
    h = float(rec.grid.h)
    p = load_problem(args.problem, h_mm=h)
    design = np.asarray(rec.density(rec.steps - 1))
    if not np.isin(design, (0.0, 1.0)).all():
        ap.error("the last recorded step is not a 0/1 design (the run has not finished)")
    design = design > 0.5
    vf = design[p.domain.design.numpy()].mean()
    reference = np.asarray(p.reference(float(vf))) > 0.5
    masks = mass_points(p, MassParams())
    mat = p.settings.material
    args.out.mkdir(parents=True, exist_ok=True)
    doc = {"h_mm": h / args.refine, "density_g_cm3": args.density, "E_mpa": mat.E0, "nu": mat.nu}
    for name, material in (("reference", reference), ("design", design)):
        t = time.perf_counter()
        fine, points = refined(material, masks, args.refine)
        node_g = np.zeros([n + 1 for n in fine.shape])
        for mask, g in points:
            node_g[mask] += g / mask.sum()
        m = natural_modes(fine, h / args.refine, mat.E0, mat.nu, args.density,
                          node_mass_g=node_g, count=args.count)  # fmt: skip
        doc[name] = {
            "hz": [round(float(f), 2) for f in m.hz],
            "rel_res_elastic": float(m.rel_res[6:].max()),
            "frame_g": round(float(m.mass_g - node_g.sum()), 2),
            "total_g": round(m.mass_g, 2),
            "seconds": round(time.perf_counter() - t, 1),
        }
        np.savez_compressed(args.out / f"{name}.npz", hz=m.hz, shapes=m.shapes, material=fine)
        print(name, json.dumps(doc[name]), flush=True)
    (args.out / "modes.json").write_text(json.dumps(doc, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
