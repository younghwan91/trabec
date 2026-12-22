"""von Mises stress of a recorded elastic run, step by step, to colour its video with.

    uv run --group viz python tools/stress_field.py <problem.yaml> <recording.npz> <out dir> \
        [--every 3] [--part 0 --parts 1] [--threads 4] [--tol 1e-4] \
        [--device cpu]

Every chosen step's density is solved again by FEM under all basis loads. A cell's value is the
largest von Mises stress (MPa) at its centre over the load cases: a Gaussian case at its mean, a
direction case at its mean direction with the full force, a scenario case at each scenario. The
stress is E(rho) times the strain, so a grey cell shows its smeared stress. Voxel-centre stresses
show where load flows; they are no strength check. One `<step>.npy` per step; an existing file
is kept, so parts can run side by side and a stopped run goes on.
"""

from __future__ import annotations

import argparse
import time
from pathlib import Path

import numpy as np
import torch

from trabec import runtime
from trabec.examples import load_problem
from trabec.fem.element import hex8_centre_strain, unit_elasticity_matrix
from trabec.fem.operator import _element_disp
from trabec.topopt.optimize import FemEvaluator
from trabec.viz.record import load


def load_vectors(cases) -> torch.Tensor:
    """(L, R) basis coefficients of the loads shown."""
    rows = []
    for c in cases:
        if c.direction is not None:
            d, a = c.direction, torch.zeros_like(c.mean)
            a[d.ix] = d.magnitude * np.cos(d.theta0)
            a[d.iy] = d.magnitude * np.sin(d.theta0)
            rows.append(a)
        elif c.scenarios is not None:
            rows += list(c.scenarios.coeffs)
        else:
            rows.append(c.mean)
    return torch.stack(rows).to(torch.float64)


def von_mises(u: torch.Tensor, E: torch.Tensor, nu: float, h: float) -> torch.Tensor:
    """(L, nx, ny, nz) von Mises stress at the cell centres for displacements u (L, 3, N...)."""
    n = tuple(E.shape)
    S = (unit_elasticity_matrix(nu) @ hex8_centre_strain() / h).to(u)
    ue = _element_disp(u, n).reshape(u.shape[0], 24, *n)
    x, y, z, xy, yz, xz = (torch.einsum("ij,lj...->il...", S, ue) * E).unbind(0)
    shear = xy**2 + yz**2 + xz**2
    return (0.5 * ((x - y) ** 2 + (y - z) ** 2 + (z - x) ** 2) + 3.0 * shear).sqrt()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("problem", type=Path)
    ap.add_argument("recording", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--every", type=int, default=3)
    ap.add_argument("--part", type=int, default=0)
    ap.add_argument("--parts", type=int, default=1)
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--tol", type=float, default=1e-4)
    ap.add_argument("--device", default="cpu")
    args = ap.parse_args(argv)
    runtime.configure(threads=args.threads)
    rec = load(args.recording)
    p = load_problem(args.problem, h_mm=float(rec.grid.h))
    if tuple(p.domain.design.shape) != tuple(rec.grid.shape):
        ap.error(f"{args.problem} does not have the recording's grid {tuple(rec.grid.shape)}")
    dtype = torch.float64 if args.device == "cpu" else torch.float32
    ev = FemEvaluator(p.domain, p.basis, p.cases, p.settings, scales=[1.0] * len(p.cases),
                      tol_schedule=((0, args.tol),), device=args.device, dtype=dtype)  # fmt: skip
    A = load_vectors(p.cases).to(args.device)
    args.out.mkdir(parents=True, exist_ok=True)
    steps = sorted({*range(0, rec.steps, args.every), rec.steps - 1})
    for i in np.array_split(np.array(steps), args.parts)[args.part]:
        path = args.out / f"{i:05d}.npy"
        if path.exists():
            continue
        t = time.perf_counter()
        rho = torch.as_tensor(
            np.asarray(rec.density(int(i))), dtype=torch.float64, device=args.device
        )
        e = ev.evaluate(rho, 0)
        if not e.info["converged"]:
            raise RuntimeError(f"step {i}: the FEM solve did not converge")
        E = ev.physics.coefficient(rho, ev.active)
        worst = torch.zeros_like(E)
        for a in A:
            u = torch.einsum("r,r...->...", a, ev.u)[None]
            worst = torch.maximum(worst, von_mises(u, E, p.settings.material.nu, p.domain.h_mm)[0])
        np.save(path, worst.cpu().numpy().astype(np.float32))
        v = worst[rho > 0.5]
        print(f"step {i}: median {v.median():.3g}, 99 % {v.quantile(0.99):.3g}, max {v.max():.3g}"
              f" MPa, {time.perf_counter() - t:.1f} s", flush=True)  # fmt: skip
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
