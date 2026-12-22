"""Late-SIMP frame solve with the float32 stagnation rule on and off (task 14 review, Important 2).

    python tools/stagnation_ab.py --h 3 --dtypes float32 float64 --repeats 3

Densities are a blurred random field thresholded to 0/1 (seed 0), E = 0.19 + rho^3 (1900 - 0.19)
on the active cells and E = 0 on void, four basis loads
(thrust_0, foot_1, yaw, crash_2_x), Jacobi, tol 1e-5. For each dtype the same solve runs with
`_STAGNANT` disabled and at its value; it prints one JSON line per run (best wall time of the
repeats, iterations, converged, stagnant_restarts) and whether u and the iteration counts are
identical. The last stdout line is a JSON summary.
"""

from __future__ import annotations

import argparse
import json
import time

import torch
import torch.nn.functional as Fn

import trabec.fem.solve as solve_module
from trabec.examples.drone_frame.geometry import FrameParams, build_frame
from trabec.examples.drone_frame.loads import load_basis
from trabec.fem.element import hex8_ke
from trabec.runtime import configure

LOADS = ("thrust_0", "foot_1", "yaw", "crash_2_x")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--h", type=float, default=3.0)
    p.add_argument("--dtypes", nargs="+", default=["float32", "float64"])
    p.add_argument("--repeats", type=int, default=3)
    p.add_argument("--threads", type=int, default=None)
    args = p.parse_args()
    record = configure(threads=args.threads)

    frame = build_frame(FrameParams(), args.h)
    domain, basis = frame.domain, load_basis(frame)
    g = torch.Generator().manual_seed(0)
    rho = (torch.rand(domain.active.shape, generator=g, dtype=torch.float64) < 0.5).double()
    rho = Fn.avg_pool3d(rho[None, None], 3, stride=1, padding=1, count_include_pad=False)[0, 0]
    rho = torch.where(domain.solid, 1.0, (rho > 0.5).double())
    E = torch.where(domain.active, 0.19 + rho**3 * (1900.0 - 0.19), 0.0)
    F = basis.F[[basis.names.index(n) for n in LOADS]]
    ke = hex8_ke(0.35)
    window = solve_module._STAGNANT

    rows, same = [], {}
    for name in args.dtypes:
        dt = getattr(torch, name)
        results = {}
        for rule, value in (("off", 10**9), ("on", window)):
            solve_module._STAGNANT = value
            best = float("inf")
            for _ in range(args.repeats):
                t = time.perf_counter()
                r = solve_module.solve(
                    E.to(dt),
                    F.to(dt),
                    basis.fixed,
                    ke,
                    args.h,
                    tol=1e-5,
                    max_iter=20000,
                    active=domain.active,
                    precond="jacobi",
                )
                best = min(best, time.perf_counter() - t)
            results[rule] = r
            row = {
                "h": args.h,
                "dtype": name,
                "rule": rule,
                "window": value,
                "iters": r.iters.tolist(),
                "converged": r.converged,
                "stop_reason": list(r.stop_reason),
                "stagnant_restarts": r.stagnant_restarts.tolist(),
                "rel_res": r.rel_res.tolist(),
                "best_s": best,
                "repeats": args.repeats,
            }
            rows.append(row)
            print(json.dumps(row), flush=True)
        solve_module._STAGNANT = window
        on, off = results["on"], results["off"]
        same[name] = torch.equal(on.u, off.u) and torch.equal(on.iters, off.iters)
    print(json.dumps({"runtime": record, "identical": same, "rows": rows}))


if __name__ == "__main__":
    main()
