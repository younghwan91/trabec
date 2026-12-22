"""Time one batched FEM solve of all basis loads on a seeded SIMP-like density (CPU or CUDA).

    uv run python tools/bench_solve.py problems/drone_frame.yaml --h 3 --dtype float32 \
        --precond mg --tol 1e-5 --device cpu

Any problem file works (`trabec.examples.load_problem`). The density is a blurred random 0/1 field
(3x3x3 box filter, the one the multigrid tests use), solid cells set to 1, SIMP moduli
E = Emin + rho^p (E0 - Emin) from the problem's material (p = 3, Emin = 1e-4 E0) on the active
cells and E = 0 on void cells, as the optimisation solves it (void cells must not ground the part:
timings before that fix solved void cells at Emin, a different system on problems with void). It is
drawn on the CPU from `--seed`, so CPU and GPU runs solve the same system. One warm-up solve is not
timed; then `--repeats` solves are timed (CUDA: synchronised before each timestamp) and min /
median reported. `runtime` holds the record `trabec.runtime.configure(threads=--threads)` returns.
Prints one JSON object as the last stdout line; progress goes to stderr. A CUDA
out-of-memory error is reported in the JSON (`error`) with exit code 2 instead of a traceback.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from pathlib import Path

import torch
import torch.nn.functional as Fn

from trabec import runtime
from trabec.examples import load_problem
from trabec.fem.element import hex8_ke
from trabec.fem.multigrid import build_mg
from trabec.fem.solve import SolveResult, solve

DTYPES = {"float32": torch.float32, "float64": torch.float64}


def simp_density(active_shape: tuple[int, ...], solid: torch.Tensor, seed: int) -> torch.Tensor:
    """Blurred random 0/1 field in [0, 1] (float64, CPU), 1 on solid cells."""
    g = torch.Generator().manual_seed(seed)
    rho = (torch.rand(active_shape, generator=g, dtype=torch.float64) < 0.5).double()
    rho = Fn.avg_pool3d(rho[None, None], 3, stride=1, padding=1, count_include_pad=False)[0, 0]
    return torch.where(solid, 1.0, rho)


def _sync(device: torch.device) -> None:
    if device.type == "cuda":
        torch.cuda.synchronize(device)


def _now(device: torch.device) -> float:
    _sync(device)
    return time.perf_counter()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("problem", type=Path, help="problem yaml")
    p.add_argument("--h", type=float, required=True, help="voxel edge (mm)")
    p.add_argument("--dtype", choices=sorted(DTYPES), default="float32")
    p.add_argument("--precond", choices=("jacobi", "mg"), default="jacobi")
    p.add_argument("--tol", type=float, default=1e-5)
    p.add_argument("--max-iter", type=int, default=2000)
    p.add_argument("--device", choices=("cpu", "cuda"), default="cpu")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--repeats", type=int, default=3, help="timed solves after one warm-up")
    p.add_argument("--threads", type=int, default=None, help="torch threads (default: as is)")
    return p.parse_args(argv)


def bench(args: argparse.Namespace) -> dict:
    device = torch.device(args.device)
    if device.type == "cuda" and not torch.cuda.is_available():
        raise SystemExit("--device cuda given but torch.cuda.is_available() is False")
    dtype = DTYPES[args.dtype]
    out: dict = {
        "device": args.device,
        "device_name": torch.cuda.get_device_name(device) if device.type == "cuda" else "cpu",
        "torch": torch.__version__,
        "threads": torch.get_num_threads(),
        "dtype": args.dtype,
        "h": args.h,
        "precond_requested": args.precond,
        "tol": args.tol,
        "max_iter": args.max_iter,
        "seed": args.seed,
        "repeats": args.repeats,
    }
    if device.type == "cuda":
        torch.cuda.reset_peak_memory_stats(device)

    t0 = _now(device)
    problem = load_problem(args.problem, h_mm=args.h)
    domain, basis, mat = problem.domain, problem.basis, problem.settings.material
    rho = simp_density(domain.active.shape, domain.solid, args.seed)
    # E and ke stay float64 (solve casts them to the work dtype, see its docstring); F's dtype
    # is the work dtype.
    E = mat.Emin + rho**mat.penal * (mat.E0 - mat.Emin)
    E = torch.where(domain.active, E, torch.zeros((), dtype=E.dtype)).to(device=device)
    F = basis.F.to(device=device, dtype=dtype)
    fixed = basis.fixed.to(device)
    active = domain.active.to(device)
    ke = hex8_ke(mat.nu).to(device)
    out["seconds_setup"] = _now(device) - t0
    out["problem"] = problem.name
    out["grid_cells"] = list(domain.active.shape)
    out["n_dof"] = 3 * fixed.numel()
    out["n_rhs"] = int(F.shape[0])
    out["active_cells"] = int(domain.active.sum())

    def run():
        return solve(
            E, F, fixed, ke, args.h, tol=args.tol, max_iter=args.max_iter,
            precond=args.precond, active=active,
        )  # fmt: skip

    print(
        f"warm-up solve ({args.device}, {args.dtype}, {args.precond}, h={args.h})", file=sys.stderr
    )
    run()
    times = []
    for i in range(args.repeats):
        t = _now(device)
        result = run()
        times.append(_now(device) - t)
        print(f"repeat {i}: {times[-1]:.3f} s", file=sys.stderr)
    if args.precond == "mg":  # the hierarchy build alone (it is also inside every timed solve)
        t = _now(device)
        build_mg(E, fixed, ke, args.h, active)
        out["seconds_mg_build"] = _now(device) - t

    out.update(solve_fields(result))
    out.update(
        seconds_solve=times,
        seconds_solve_min=min(times),
        seconds_solve_median=statistics.median(times),
    )
    return out


def solve_fields(result: SolveResult) -> dict:
    """The per-solve record of one timed `solve`, JSON-ready (sums and maxima over the rows).

    Everything a timing row needs to say what ran: the preconditioner asked for and used, the
    work dtype and device, iterations and work counters, the Jacobi fallback, how each row stopped
    and the forced stagnation restarts (a float32 row with `stagnant_restarts_sum > 0` restarted).
    """
    stops: dict[str, int] = {}
    for reason in result.stop_reason:
        stops[reason] = stops.get(reason, 0) + 1
    return {
        "precond_solve": result.precond,
        "precond_reported": result.preconditioner,
        "dtype_solve": str(result.dtype).removeprefix("torch."),
        "device_solve": str(result.device),
        "iters_max": int(result.iters.max()),
        "iters_sum": int(result.iters.sum()),
        "iters_mg_sum": int(result.iters_mg.sum()),
        "iters_jacobi_sum": int(result.iters_jacobi.sum()),
        "true_res_evals_max": int(result.true_res_evals.max()),
        "true_res_evals_sum": int(result.true_res_evals.sum()),
        "work_max": float(result.work.max()),
        "work_sum": float(result.work.sum()),
        "stagnant_restarts_max": int(result.stagnant_restarts.max()),
        "stagnant_restarts_sum": int(result.stagnant_restarts.sum()),
        "fell_back_rows": int(result.fell_back.sum()),
        "fallback_reason": result.fallback_reason,
        "stop_reasons": stops,
        "rel_res_max": float(result.rel_res.max()),
        "converged": bool(result.converged),
    }


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.repeats < 1:
        raise SystemExit("--repeats must be >= 1")
    device = torch.device(args.device)
    record = runtime.configure(threads=args.threads)
    try:
        out = bench(args)
        code = 0
    except torch.cuda.OutOfMemoryError as exc:
        out = {"device": args.device, "dtype": args.dtype, "h": args.h}
        out.update(precond_requested=args.precond, tol=args.tol, error=f"out of memory: {exc}")
        code = 2
    if device.type == "cuda":
        out["peak_gpu_memory_bytes"] = int(torch.cuda.max_memory_allocated(device))
    else:
        out["peak_gpu_memory_bytes"] = None
        out["load_average_1m"] = os.getloadavg()[0]
    out["runtime"] = record  # every timing stores it
    print(json.dumps(out))
    return code


if __name__ == "__main__":
    sys.exit(main())
