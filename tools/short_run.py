"""A few optimiser steps of any problem file (any physics), and a PNG.

Runs `OptSession.step` a fixed number of times with the physics-generic `FemEvaluator` (the
settings' material selects elasticity or conduction) and a short beta schedule, ignoring the
session's stop rules, and renders the last physical density. It exists to show that a problem
runs end to end in a few seconds, not to report designs: the numbers it prints are FEM
evaluations of grey designs (Emin / kmin on empty design cells, c = 0 on void), never
verified results; `trabec p0 run` gives the void-removed evaluation of the 0/1 design.

    uv run python tools/short_run.py problems/heat_sink.yaml --steps 30 \\
        --png build/examples/heat_sink.png
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import torch

from trabec import runtime
from trabec.examples import load_problem
from trabec.physics import physics_of
from trabec.problem.problem import Problem
from trabec.topopt.optimize import FemEvaluator, OptConfig, OptSession

BETA = ((0, 1.0), (10, 2.0), (20, 4.0))


def run(
    problem: Problem,
    steps: int,
    *,
    beta_schedule=BETA,
    radius_mm: float | None = None,
    move: float = 0.2,
    precond: str = "mg",
) -> tuple[torch.Tensor, list[dict]]:
    """(final physical density, one row per step: J, f = J / J0, volume, change, beta)."""
    d, s = problem.domain, problem.settings
    radius = 2.0 * d.h_mm if radius_mm is None else max(radius_mm, 2.0 * d.h_mm)
    ev = FemEvaluator(d, problem.basis, problem.cases, s, precond=precond)
    cfg = OptConfig(max_iter=steps, radius_mm=radius, beta_schedule=beta_schedule, move=move)
    session = OptSession(d, s, ev, cfg, penalties=problem.penalties)
    rows = []
    for _ in range(steps):
        row = session.step()
        if not row["info"]["converged"]:
            raise RuntimeError(
                f"step {row['iteration']}: FEM did not converge ({row['info']['rel_res_max']:.2e})"
            )
        rows.append({k: row[k] for k in ("iteration", "J", "f", "volume", "beta", "change")})
        rows[-1]["iters_max"] = row["info"]["iters_max"]
    return session.rho.detach(), rows


def save_png(problem: Problem, rho: torch.Tensor, rows: list[dict], path: Path) -> Path:
    """One rendered frame of `rho` with the run's objective history, through the viz path."""
    from PIL import Image

    from trabec.viz.record import GridMeta
    from trabec.viz.render import Overlay, render_frame

    d = problem.domain
    grid = GridMeta(shape=tuple(d.design.shape), h=d.h_mm, origin=d.origin_mm)
    ov = Overlay(
        iteration=rows[-1]["iteration"],
        objective=rows[-1]["f"],
        objective_baseline="uniform design",
        volume=rows[-1]["volume"],
        history=tuple(r["f"] for r in rows),
        status="fem",
        caption=f"{problem.name} ({physics_of(problem.settings.material).name}), "
        f"{len(rows)} steps, grey design (not verified)",
    )
    img = render_frame(rho, grid, overlay=ov, size=(1280, 720))
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(img).save(path)
    return path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("problem", type=Path)
    ap.add_argument("--steps", type=int, default=30)
    ap.add_argument("--h", type=float, default=None, help="override h_mm")
    ap.add_argument("--precond", default="mg", choices=["mg", "jacobi"])
    ap.add_argument("--threads", type=int, default=1)
    ap.add_argument("--png", type=Path, default=None)
    a = ap.parse_args(argv)
    record = runtime.configure(threads=a.threads)
    p = load_problem(a.problem, **({} if a.h is None else {"h_mm": a.h}))
    t0 = time.perf_counter()
    rho, rows = run(p, a.steps, precond=a.precond)
    seconds = time.perf_counter() - t0
    out = {"problem": p.name, "steps": a.steps, "seconds": seconds, "runtime": record,
           "J_first": rows[0]["J"], "J_last": rows[-1]["J"], "rows": rows}  # fmt: skip
    if a.png is not None:
        out["png"] = str(save_png(p, rho, rows, a.png))
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
