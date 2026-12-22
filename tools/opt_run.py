"""One default optimisation run of a problem file, with its binary design evaluated with the void
removed, checkpointed so a timeout still leaves partial results.

    uv run python tools/opt_run.py problems/drone_frame.yaml --h 6 --out out/run [--device cuda]

Runs the `optimize` loop (an `OptSession`) with the default `OptConfig` (or `--max-iter`) and the
default (multigrid, float64) `FemEvaluator`. Every `--every` steps (default 25) and at exit it
binarizes the current density at the problem's volume fraction (with `--cut connect`, opt-in,
joined into one body by `trabec.topopt.cut.connect_cut` at the same design-cell count; its record
is the summary's "cut", a refused join is reported as `refused`, and the summary carries
"supplementary": true and "repaired_designs" (0 or 1); its `status` line, as `trabec p0 run`
writes it, then ends in the supplementary label), checks it with `check_printable`,
evaluates it with `evaluate_binary` at the run's own per-case scales, and writes to `--out`:
history.json (rows without the per-step solver lists), design.npy (the bool binary design),
x.pt, and summary.json. The summary holds: steps, `stopped_by` ("rule", "max_iter",
"max_seconds" or "running" for an intermediate checkpoint), converged_by / converged_at, the
run's last J, and for the binary design J (void removed), each case's share of J, the volume
fractions, the floating-material record, the print check and the part's mass (kept cells
including solid ones, times h^3, times `--density-g-cm3`, PETG by default). A refused design is
reported (`refused`) instead of the evaluation. The final summary is also printed as the last
stdout line; progress goes to stderr.

`--max-seconds` stops the loop after the first step that ends past that wall time and still
writes and reports the final checkpoint. An exception from a step or a checkpoint writes a last
checkpoint with `stopped_by` "error" and the message under "error" (when it can), then
propagates.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import torch

from trabec import runtime
from trabec.cli import _run_status
from trabec.examples import load_problem
from trabec.problem.problem import Problem
from trabec.report.export import check_printable, to_mesh
from trabec.topopt.cut import connect_cut, join_cap
from trabec.topopt.optimize import (
    DesignRefused,
    FemEvaluator,
    OptConfig,
    OptSession,
    binarize,
    evaluate_binary,
    used_loads,
)

PETG_G_CM3 = 1.27  # typical datasheet value
DTYPES = {"float32": torch.float32, "float64": torch.float64}


def checkpoint(session: OptSession, p: Problem, args, stopped_by: str, extra: dict) -> dict:
    """Write history.json, design.npy, x.pt and summary.json for the session's current state."""
    r = session.result()
    args.out.mkdir(parents=True, exist_ok=True)
    rows = [{**row, "info": {k: v for k, v in row["info"].items() if k not in ("iters",
             "true_res_evals")}} for row in r.history]  # fmt: skip
    (args.out / "history.json").write_text(json.dumps(rows))
    torch.save(r.x, args.out / "x.pt")
    design = binarize(r.rho, p.domain, p.settings.volume_fraction)
    cut = {"cut": "plain"}
    if args.cut == "connect":
        cap = join_cap(session.radius_mm, p.settings.h_mm)
        design, cut = connect_cut(design, r.rho, p.domain, p.basis, used_loads(p.basis, p.cases),
                                  max_join_cells=cap)  # fmt: skip
    np.save(args.out / "design.npy", design.numpy())
    check = check_printable(design, p.anchors, to_mesh(design.double(), p.domain))
    summary = {
        "problem": p.name,
        "h_mm": p.settings.h_mm,
        "volume_fraction_target": p.settings.volume_fraction,
        "steps": len(r.history),
        "stopped_by": stopped_by,
        "converged": r.converged,
        "converged_by": r.converged_by,
        "converged_at": r.converged_at,
        "J_run_last": r.history[-1]["J"] if r.history else None,
        "J0": r.J0,
        "scales": r.scales,
        "cut": cut,
        **(
            {
                "supplementary": True,
                "repaired_designs": int(
                    not cut.get("plain_connected", True) and not cut.get("refused")
                ),
            }
            if args.cut == "connect"
            else {}
        ),
        "print_check": {
            "ok": check.ok,
            "components": check.components,
            "watertight": check.watertight,
            "enclosed_voids": check.enclosed_voids,
            "detached_anchors": check.detached_anchors,
        },
        **extra,
    }
    try:
        if cut.get("refused"):
            raise DesignRefused(cut["refused"])
        out = evaluate_binary(design, p.domain, p.basis, p.cases, p.settings, scales=r.scales,
                              precond=args.precond, device=args.device)  # fmt: skip
    except DesignRefused as e:
        summary["refused"] = str(e)
    else:
        J, k = out["overall"]["J"], out["k"]
        n_design = int(p.domain.design.sum())
        cell_g = p.settings.h_mm**3 * args.density_g_cm3 * 1e-3
        summary.update(
            {
                "J_binary_void_removed": J,
                "overall": out["overall"],
                "cases": out["cases"],
                "case_shares": {
                    n: c["weight"] * (c["mean"] + k * c["std"]) / c["scale"] / J
                    for n, c in out["cases"].items()
                },
                "volume_fraction": out["volume_fraction"],
                "volume_fraction_before_removal": out["volume_fraction_before_removal"],
                "floating_cells_removed": out["floating_cells_removed"],
                "floating_components_removed": out["floating_components_removed"],
                "mass_g": (out["volume_fraction"] * n_design + int(p.domain.solid.sum())) * cell_g,
                "mass_design_cells_g": out["volume_fraction"] * n_design * cell_g,
                "solver": out["solver"],
            }
        )
    # the same status line `trabec p0 run` writes ("not a result", the supplementary label)
    final = {"refused": True, "reason": summary["refused"]} if "refused" in summary else {}
    summary["status"] = _run_status(r, stopped_by, final, cut=cut)
    (args.out / "summary.json").write_text(json.dumps(summary))
    return summary


def main(argv: list[str] | None = None) -> dict:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("problem", type=Path)
    ap.add_argument("--h", type=float, default=None, help="cell size in mm (default: the file's)")
    ap.add_argument("--max-iter", type=int, default=None)
    ap.add_argument("--max-seconds", type=float, default=None, help="wall-time bound of the loop")
    ap.add_argument("--every", type=int, default=25, help="checkpoint every this many steps")
    ap.add_argument("--precond", default="mg")
    ap.add_argument("--device", default="cpu")
    ap.add_argument("--dtype", choices=sorted(DTYPES), default="float64")
    ap.add_argument("--density-g-cm3", type=float, default=PETG_G_CM3)
    ap.add_argument("--out", type=Path, default=Path("out/run"))
    ap.add_argument(
        "--cut",
        choices=("plain", "connect"),
        default="plain",
        help="0/1 cut: plain, or joined by connect_cut (opt-in, supplementary)",
    )
    args = ap.parse_args(argv)
    if args.every < 1:
        ap.error(f"--every must be >= 1, got {args.every}")

    record = runtime.configure()
    p = load_problem(args.problem, **({} if args.h is None else {"h_mm": args.h}))
    cfg = OptConfig() if args.max_iter is None else OptConfig(max_iter=args.max_iter)
    ev = FemEvaluator(p.domain, p.basis, p.cases, p.settings, precond=args.precond,
                      device=args.device, dtype=DTYPES[args.dtype])  # fmt: skip
    gpu = torch.cuda.get_device_name(0) if torch.cuda.is_available() else None

    t0 = time.perf_counter()
    session = OptSession(p.domain, p.settings, ev, cfg, penalties=p.penalties)
    stopped_by = "max_iter"
    try:
        stopped_by = loop(session, cfg, args, p, t0, record, gpu)
    except Exception as e:  # keep what the run reached, then fail loudly
        extra = {"run_seconds": time.perf_counter() - t0, "runtime": record, "gpu": gpu,
                 "error": f"{type(e).__name__}: {e}"}  # fmt: skip
        if session.history:
            try:
                checkpoint(session, p, args, "error", extra)
            except Exception as again:  # the checkpoint's own evaluation may fail the same way
                print(f"error checkpoint failed: {again}", file=sys.stderr, flush=True)
        raise
    extra = {"run_seconds": time.perf_counter() - t0, "runtime": record, "gpu": gpu}
    return checkpoint(session, p, args, stopped_by, extra)


def loop(session: OptSession, cfg: OptConfig, args, p: Problem, t0: float, record, gpu) -> str:
    """Step until a stop; checkpoint every `args.every` steps; return why it stopped."""
    while session.iteration < cfg.max_iter:
        row = session.step()
        print(f"{row['iteration']} J={row['J']:.6g} f={row['f']:.6f} beta={row['beta']} "
              f"change={row['change']:.4f} t={row['seconds_total']:.1f}s "
              f"converged={row['converged_by']}", file=sys.stderr, flush=True)  # fmt: skip
        if session.converged:
            return "rule"
        if args.max_seconds is not None and time.perf_counter() - t0 > args.max_seconds:
            return "max_seconds"
        if session.iteration % args.every == 0:
            extra = {"run_seconds": time.perf_counter() - t0, "runtime": record, "gpu": gpu}
            s = checkpoint(session, p, args, "running", extra)
            print(f"checkpoint {s['steps']}: J binary {s.get('J_binary_void_removed')} "
                  f"refused={s.get('refused')}", file=sys.stderr, flush=True)  # fmt: skip
    return "max_iter"


if __name__ == "__main__":
    print(json.dumps(main()))
