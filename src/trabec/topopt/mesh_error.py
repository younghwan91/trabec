"""How far the compliance of a finished 0/1 design is from mesh-converged: solve the same shape
again with every cell split 2 x 2 x 2 and 4 x 4 x 4 (`trabec.problem.refine`), without optimising.

Three meshes give two increments, d1 (h to h/2) and d2 (h/2 to h/4), and their ratio r = d2 / d1.
At |r| above `MAX_RATIO` the value still moves about as much as before: it is reported as not
mesh-converged, with no error bar. Below it the error is estimated by assuming that every further
halving shrinks the increment by the same r, so what is left after h is d1 (1 + r + r^2 + ...) =
d1 / (1 - r). That is an extrapolation from three meshes, not a bound, and it covers the elements
only: the split shape keeps its stair steps, so the error against a smooth part is not in it.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence

import torch

from trabec.problem.domain import Domain
from trabec.problem.loads import LoadBasis
from trabec.problem.refine import split, split_basis, split_domain
from trabec.problem.spec import Case, RunSettings
from trabec.topopt.optimize import evaluate_binary, used_loads

MAX_RATIO = 0.7  # |second increment / first| above this: not mesh-converged
NOISE = 1e-6  # of the case's mean: increments this small are the solver's tolerance
GB_PER_MCELL_LOAD = (
    2.0  # peak memory per million grid cells and load (measured on the CPU, float64)
)
GROWTH = 8.0  # least growth of a solve's time per halving (8 times the cells)
NOT_CONVERGED = "not mesh-converged"
METHOD = (
    "estimate, not a bound: assumes each further halving of the cells shrinks the increment by the "
    "measured ratio r, so the error at h is d1 / (1 - r); covers the element size only, for this "
    "stair-stepped shape"
)


def judge(values: Sequence[float], scale: float) -> dict:
    """What the values at h, h/2 (and h/4) say; `scale` is the size against which an increment
    counts as solver noise. "error" (value at h minus the estimated limit) is only there when the
    increments shrink enough."""
    d = [b - a for a, b in zip(values, values[1:], strict=False)]
    out = {"values": list(values), "increments": d, "ratio": None}
    if len(d) < 2:
        return {**out, "status": "not assessed: needs three meshes"}
    if max(map(abs, d)) <= NOISE * scale:
        return {**out, "status": "does not change with the mesh"}
    out["ratio"] = r = d[1] / d[0] if d[0] else None
    if r is None or abs(r) > MAX_RATIO:
        return {**out, "status": NOT_CONVERGED}
    limit = values[0] + d[0] / (1 - r)
    return {
        **out,
        "status": "converging",
        "limit_estimate": limit,
        "error": values[0] - limit,
        "error_relative": (values[0] - limit) / limit if limit else None,
    }


def contacts(cells: torch.Tensor) -> dict[str, int]:
    """Places where two filled cells touch only along an edge, or only at a corner (no other cell
    around that edge or corner is filled). Trilinear elements carry load through both, by nodes
    that a finer mesh makes smaller."""
    c = cells.to(torch.bool)
    edges = 0
    for axis in range(3):
        m = c.movedim(axis, -1)
        a, b, e, f = m[:-1, :-1], m[1:, 1:], m[1:, :-1], m[:-1, 1:]
        edges += int(((a & b & ~e & ~f) | (e & f & ~a & ~b)).sum())
    blocks = c.unfold(0, 2, 1).unfold(1, 2, 1).unfold(2, 2, 1).flatten(3)  # corner i against 7 - i
    pair = (blocks & blocks.flip(-1)).any(dim=-1)
    return {"edge": edges, "corner": int((pair & (blocks.sum(dim=-1) == 2)).sum())}


def available_gb() -> float | None:
    """Memory the system could give now, or None where it does not say (no /proc)."""
    try:
        with open("/proc/meminfo") as f:
            kb = next(int(line.split()[1]) for line in f if line.startswith("MemAvailable"))
    except (OSError, StopIteration):
        return None
    return kb / 1e6


def _refusal(cells: int, loads: int, seconds: list[float], limits: dict) -> str | None:
    """Why a mesh of this size is not solved, or None."""
    need = GB_PER_MCELL_LOAD * cells / 1e6 * max(loads, 1)
    if limits["gb"] is not None and need > limits["gb"]:
        return f"needs about {need:.1f} GB, more than the {limits['gb']:.1f} GB allowed"
    if seconds and limits["seconds"] is not None:
        growth = seconds[-1] / seconds[-2] if len(seconds) > 1 else GROWTH
        expect = seconds[-1] * max(GROWTH, growth)
        if expect > limits["seconds"]:
            return f"would take about {expect:.0f} s, more than the {limits['seconds']:.0f} allowed"
    return None


def mesh_error(
    design: torch.Tensor,
    domain: Domain,
    basis: LoadBasis,
    cases: list[Case],
    settings: RunSettings,
    *,
    scales,
    splits: Sequence[int] = (1, 2, 4),
    max_seconds: float | None = 3600.0,
    max_gb: float | None = None,
    precond: str = "mg",
    check: Callable[[dict], None] | None = None,
) -> dict:
    """The design's compliance on the given mesh and on `splits` of it (JSON-ready), and per case
    `judge` of mean and std. Every solve is `evaluate_binary`, at the same `scales` (the run's).

    A finer mesh is skipped, with the reason, when it is expected to need more than `max_gb`
    (default: most of the memory free now) or `max_seconds` (from the coarser solves), or when its
    solve fails; the coarser ones are kept. What the first mesh raises is raised, and so is what
    `check` raises, called with the first mesh's `evaluate_binary` before any finer solve."""
    if tuple(splits) not in ((1, 2), (1, 2, 4)):
        raise ValueError(f"splits must be (1, 2) or (1, 2, 4), got {tuple(splits)}")
    if max_gb is None and (free := available_gb()) is not None:
        max_gb = 0.8 * free
    material = design.to(torch.bool).cpu() | domain.solid
    loads, limits = len(used_loads(basis, cases)), {"gb": max_gb, "seconds": max_seconds}
    meshes, seconds, why = [], [], None
    for k in splits:
        n = material.numel() * k**3
        row = {"split": k, "h_mm": domain.h_mm / k, "grid_cells": n}
        if k > 1:
            why = why or _refusal(n, loads, seconds, limits)
        if why is None:
            t0 = time.perf_counter()
            try:
                got = evaluate_binary(
                    split(material, k), split_domain(domain, k), split_basis(basis, domain, k),
                    cases, settings, scales=scales, precond=precond,
                )  # fmt: skip
            except RuntimeError as err:  # tolerance missed or out of memory
                if k == 1:
                    raise
                why = str(err)
            else:
                seconds.append(time.perf_counter() - t0)
                if k == 1 and check is not None:
                    check(got)
                row |= {key: got[key] for key in ("cases", "overall", "gram", "solver")}
                row["seconds"] = seconds[-1]
        if why is not None:
            row["skipped"] = why
        meshes.append(row)
    solved = [m for m in meshes if "skipped" not in m]

    def judged(entries: list[dict]) -> dict:
        scale = abs(entries[0]["mean"])
        return {q: judge([e[q] for e in entries], scale) for q in entries[0] if q in QUANTITIES}

    return {
        "schema": "trabec.mesh-error/1",
        "meshes": meshes,
        "cases": {c: judged([m["cases"][c] for m in solved]) for c in solved[0]["cases"]},
        "overall": judged([m["overall"] for m in solved]),
        "max_ratio": MAX_RATIO,
        "method": METHOD,
        "contacts": contacts(material),
    }


QUANTITIES = ("mean", "std", "J")


def headline(doc: dict) -> list[str]:
    """One line per case for the terminal."""
    lines = [f"mesh {m['h_mm']:g} mm skipped: {m['skipped']}"
             for m in doc["meshes"] if "skipped" in m]  # fmt: skip
    for name, case in doc["cases"].items():
        for q, j in case.items():
            text = " -> ".join(f"{v:.4g}" for v in j["values"])
            if j["status"] == "converging":
                note = (
                    f"the value at the run's cell size is off by about "
                    f"{100 * j['error_relative']:+.1f} % (an estimate from three meshes)"
                )
            else:
                note = j["status"]
            lines.append(f"{name} {q}: {text}; {note}")
    return lines
