"""von Mises stress of a finished drone run's 0/1 design next to its equal-mass reference.

    uv run python tools/drone_stress.py <problem.yaml> <rho.pt> <record dir> \\
        [--split 2 [--split-cases crash_0,crash_2]] [--threads 4] [--out <json>]

`<record dir>` holds the run's committed final.json and reference.json; the result goes to its
stress_comparison.json unless --out says otherwise. Both bodies are rebuilt (the run's final
density cut to 0/1 at the reference's mass, and the reference itself) and solved again by
`evaluate_binary` (void removed, float64, tol 1e-8) under all the problem's cases. Nothing is
written when the two masses differ by more than 1 % (`compare_to_reference`: a stress "rise"
between bodies of different mass says nothing), or when a compliance misses the record by more
than `RECORD_TOLERANCE` (then these are not the recorded bodies or loads).

`--split 2` also solves both bodies with every cell split into 2 x 2 x 2: the same shape and
load patches in mm on a finer mesh, not re-optimised, to see how far the mesh alone moves the
numbers (`--split-cases`: only these cases there, to save time). "Touching a load or a support" is
then judged on the finer cells, so `peak_away` may lie nearer to one than before.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from pathlib import Path

import torch

from trabec import runtime
from trabec.examples import load_problem
from trabec.examples.drone_frame.cases import parse_params
from trabec.examples.drone_frame.geometry import build_frame, frame_anchors
from trabec.examples.drone_frame.loads import load_basis
from trabec.problem.domain import Domain
from trabec.problem.reference import compare_to_reference, design_volume_fraction
from trabec.problem.spec import load_run
from trabec.topopt.optimize import binarize, evaluate_binary

RECORD_TOLERANCE = 1e-5  # relative, on every case's mean and std
RATIO = "design / reference: below 1 the design's value is lower"


def split(cells: torch.Tensor, k: int) -> torch.Tensor:
    """The same cells on a grid k times finer."""
    for axis in range(3):
        cells = cells.repeat_interleave(k, axis)
    return cells


def split_loads(path: Path, h_mm: float, k: int):
    """(domain, load basis) of the h_mm grid with every cell split k x k x k: unlike a problem
    loaded at h_mm / k, whose round pads and bumpers are voxelised anew, the anchors (hence the
    load patches) keep their extent in mm."""
    params = parse_params(load_run(path)[1], path.parent)
    coarse = build_frame(params.frame, h_mm)
    d = coarse.domain
    domain = Domain(*(split(m, k) for m in (d.design, d.solid, d.void)), h_mm / k, d.origin_mm)
    fine = type(coarse)(domain, coarse.motors_mm, coarse.params)
    anchors = {name: split(m, k) for name, m in frame_anchors(coarse).items()}
    return domain, load_basis(fine, params.masses_g, anchors=anchors)


def check_record(result: dict, record: dict, what: str) -> float:
    """The largest relative deviation of the case compliances from the record's; ValueError above
    `RECORD_TOLERANCE`."""
    if result["cases"].keys() != record["cases"].keys():
        raise ValueError(f"{what}: load cases differ from the record's")
    worst = max(
        abs(c[key] - record["cases"][name][key]) / record["cases"][name]["mean"]
        for name, c in result["cases"].items()
        for key in ("mean", "std")
    )
    if not worst <= RECORD_TOLERANCE:
        raise ValueError(f"{what}: compliance misses the record by {worst:.2g} (relative)")
    return worst


def _side(case: dict, compliance: dict) -> dict:
    away = case["peak_away"]
    return {
        "compliance_mean": compliance["mean"],
        "sampled_peak": case["sampled_peak"],
        "peak_away": None if away is None else away["value"],
        "p99": case["percentiles"]["p99"],
        "p99.9": case["percentiles"]["p99.9"],
    }


def compare_stress(design: dict, reference: dict) -> dict:
    """Per case, both sides' stresses (MPa) and their ratios, from two `evaluate_binary` results.
    ValueError if the masses differ by more than `compare_to_reference` allows (1 %)."""
    masses = compare_to_reference(design, reference)
    sides = {"design": design, "reference": reference}
    cases = {}
    for name in design["stress"]["cases"]:
        a, b = (_side(r["stress"]["cases"][name], r["cases"][name]) for r in (design, reference))
        keys = ("compliance_mean", "peak_away", "p99", "p99.9")
        ratio = {k: a[k] / b[k] for k in keys if a[k] and b[k]}
        for key in ("mean", "p95"):
            ratio[f"sampled_peak_{key}"] = a["sampled_peak"][key] / b["sampled_peak"][key]
        cases[name] = {"reference": b, "design": a, "ratio": ratio}
    return {
        "h_mm": design["stress"]["h_mm"],
        "volume_fraction": masses["volume_fraction"],
        "mass_mismatch": masses["mass_mismatch"],
        "cells": {side: r["stress"]["cells"] for side, r in sides.items()},
        "higher_in_design": [
            f"{name}: {key}" for name, c in cases.items() for key, v in c["ratio"].items() if v > 1
        ],
        "cases": cases,
    }  # fmt: skip


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("problem", type=Path)
    ap.add_argument("rho", type=Path)
    ap.add_argument("record", type=Path)
    ap.add_argument("--split", type=int, default=1)
    ap.add_argument("--split-cases", default="", help="comma-separated (default: all)")
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--out", type=Path)
    args = ap.parse_args(argv)
    if args.split < 1:
        ap.error("--split must be at least 1")
    out = args.out or args.record / "stress_comparison.json"
    used = runtime.configure(threads=args.threads)
    record = {s: json.loads((args.record / f"{f}.json").read_text())
              for s, f in (("design", "final"), ("reference", "reference"))}  # fmt: skip
    h = float(json.loads((args.record / "runtime.json").read_text())["options"]["h_mm"])
    p = load_problem(args.problem, h_mm=h)
    some = [c for c in p.cases if c.name in args.split_cases.split(",")] or p.cases
    if args.split_cases and len(some) != len(set(args.split_cases.split(","))):
        ap.error(f"--split-cases: not all are cases of {p.name}: {args.split_cases}")
    reference = p.reference(p.settings.volume_fraction)
    vf = design_volume_fraction(reference, p.domain)
    rho = torch.load(args.rho, map_location="cpu", weights_only=True)
    bodies = {"design": binarize(rho, p.domain, vf), "reference": reference}
    scales = record["design"]["scales"]

    def solve(domain, basis, k: int, cases) -> dict:
        got = {}
        for name, body in bodies.items():
            t = time.perf_counter()
            got[name] = evaluate_binary(split(body, k), domain, basis, cases, p.settings,
                                        scales=[scales[c.name] for c in cases])  # fmt: skip
            print(f"{name}, h = {domain.h_mm:g} mm: {time.perf_counter() - t:.0f} s", flush=True)
        return got

    results = solve(p.domain, p.basis, 1, p.cases)
    deviation = {s: check_record(r, record[s], s) for s, r in results.items()}
    s = results["design"]["stress"]
    doc = {
        "schema": "trabec.stress-comparison/1",
        "problem": p.name,
        "rho_sha256": hashlib.sha256(args.rho.read_bytes()).hexdigest(),
        "compliance_deviation_from_record": deviation,
        **{k: s[k] for k in ("unit", "measure", "caveat", "strength_note", "samples", "seed")},
        "ratio": RATIO,
        "meshes": [compare_stress(**results)],
        "runtime": used,
        "credits": list(p.credits),
    }
    if args.split > 1:
        fine = solve(*split_loads(args.problem, h, args.split), args.split, some)
        doc["meshes"].append({"split": args.split, **compare_stress(**fine)})
    out.write_text(json.dumps(doc, indent=1) + "\n")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
