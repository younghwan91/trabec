"""Deterministic vs robust q4 design (start 0) side by side, with the sigma's verdict numbers.

    uv run python tools/q4_figure.py problems/cantilever.yaml --h 2.5 --q4 <q4 out dir> \
        --sigma 30 --out docs/results/p0/cantilever_q4_s30.png

Reads <q4 out dir>/q4.json and designs/{deterministic_s0_noise0,robust_s<sigma>_noise0}.pt (the
0/1 designs as binarized, before floating material is removed), adds the solid cells and renders
both on shared axis limits. The title carries the sigma's IoU, gain and 2 x the noise-start
scatter (the pre-registered one) and the independent-start scatter when the controls exist;
the footer carries the problem's credits. A q4 folder made from repaired 0/1 cuts
(`supplementary: true`, or `options.cut` other than "plain", e.g. the unlabelled "connected")
gets the supplementary label in the title, so the figure is never read as the verdict.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import torch

from trabec.cli import SUPPLEMENTARY_FIGURE
from trabec.examples import load_problem
from trabec.report.export import render_side_by_side, to_mesh


def is_supplementary(q: dict) -> bool:
    """Whether a q4.json judged repaired 0/1 cuts (labelled, or a cut other than plain)."""
    opts = q.get("options") if isinstance(q.get("options"), dict) else {}
    return q.get("supplementary") is True or opts.get("cut", "plain") != "plain"


def main(argv: list[str] | None = None) -> Path:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("problem", type=Path)
    ap.add_argument("--h", type=float, required=True)
    ap.add_argument("--q4", type=Path, required=True, help="q4 output folder")
    ap.add_argument("--sigma", required=True, help="sigma label as in q4.json, e.g. 30")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)

    p = load_problem(args.problem, h_mm=args.h)
    q = json.loads((args.q4 / "q4.json").read_text())
    s = q["sigmas"][args.sigma]
    ind = q.get("controls", {}).get(args.sigma, {}).get("independent_starts", {})
    designs = [
        torch.load(args.q4 / "designs" / f"{key}.pt")
        for key in ("deterministic_s0_noise0", f"robust_s{args.sigma}_noise0")
    ]
    meshes = [to_mesh((d | p.domain.solid).double(), p.domain) for d in designs]
    title = (
        f"{p.name}  h = {args.h:g} mm  vf = {p.settings.volume_fraction:g}  sigma {args.sigma} "
        f"deg: IoU {s['iou']:.2f}, gain {s['gain']:.1%}\n"
        f"vs 2 x scatter {2 * s['scatter']:.2%} (noise starts)"
    )
    if "scatter" in ind:
        title += f", {2 * ind['scatter']:.1%} (independent starts)"
    if is_supplementary(q):
        n = q.get("repaired_designs")
        count = f", {n} designs repaired" if n is not None else ""
        title = f"{SUPPLEMENTARY_FIGURE.upper()}{count} - not the verdict\n{title}"
    labels = ("deterministic (sigma 0), start 0", f"robust (sigma {args.sigma}), start 0")
    render_side_by_side(*meshes, args.out, labels=labels, title=title + "\n0/1, void removed",
                        footer="  ".join(p.credits))  # fmt: skip
    print(args.out)
    return args.out


if __name__ == "__main__":
    main()
