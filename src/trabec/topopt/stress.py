"""von Mises stress of a solved 0/1 design under uncertain loads: a report, never a constraint.

The optimiser lowers compliance; the peak stress may rise meanwhile. `stress_report` takes the
basis displacements the reported compliance came from, so it costs no solve: with s_i the stress
of basis load i at a cell centre, a load case's stress is s(a) = sum_i a_i s_i and
vm(a)^2 = |T s(a)|^2 = a^T Q a, quadratic in the coefficients a (T: `_VM`). So
E[vm^2] = tr(Q M) with M = E[a a^T], exact for every kind of case (`second_moment`). The peak of
a random load has no such closed form; its spread comes from seeded samples of a. The peak sits in
another cell for another load, so a typical load's peak is above the peak of the per-cell
sqrt(E[vm^2]): the sampled peaks are what `headline` leads with and ranks the cases by.

Thermo-elasticity: u already holds the response to the thermal load, and the thermal stress to
subtract, beta dT (1, 1, 1, 0, 0, 0) / (1 - 2 nu), is hydrostatic (isotropic expansion), which von
Mises stress does not see. The total strain therefore gives the exact von Mises stress, with no
temperature field needed (tested against `trabec.physics.thermoelastic.centre_stress`).

Free bodies (inertia relief) need nothing special: their loads are self-equilibrated in the basis.
The cells their inertial forces act on count as touching a load.

Limits, written with every report (`CAVEAT`): stress is read at cell centres of a stair-stepped
voxel surface. Cells at a load or a support, and re-entrant corners, are singular (the value grows
as h falls), while bending across a member few cells thick is underestimated (n cells through the
thickness give 1 - 1/n of the surface stress, one cell gives none of it).
"""

from __future__ import annotations

import math

import torch

from trabec.fem.element import hex8_centre_strain, unit_elasticity_matrix
from trabec.fem.operator import _element_disp
from trabec.problem.domain import Domain
from trabec.problem.loads import direction_moments
from trabec.problem.spec import Case

SAMPLES = 1000
SEED = 0
CAVEAT = (
    "cell-centre stress on a stair-stepped voxel surface, not converged with h: singular (mesh "
    "dependent) at loads, supports and re-entrant corners, and too low where a member bends across "
    "few cells"
)
_BLOCK = 20_000_000  # float64 stress components held at once while sampling (160 MB)

# vm^2 = |T s|^2 for s = (xx, yy, zz, xy, yz, xz)
_VM = torch.zeros(6, 6, dtype=torch.float64)
for _row, (_i, _j) in enumerate(((0, 1), (1, 2), (2, 0))):
    _VM[_row, _i], _VM[_row, _j] = math.sqrt(0.5), -math.sqrt(0.5)
    _VM[3 + _row, 3 + _row] = math.sqrt(3.0)


def not_computed(reason: str) -> dict:
    """The record of a run without stress: it says why."""
    return {"computed": False, "reason": reason}


def second_moment(case: Case) -> torch.Tensor:
    """M = E[a a^T] (R, R) float64 of the case's own distribution of basis coefficients."""
    if case.direction is not None:
        d = case.direction
        m, c = direction_moments(d.theta0, d.sigma)
        M = torch.zeros(case.cov.shape, dtype=torch.float64)
        pair = torch.tensor([d.ix, d.iy])
        M[pair[:, None], pair[None, :]] = d.magnitude**2 * (c + torch.outer(m, m))
        return M
    if case.scenarios is not None:
        p, a = (x.to(torch.float64).cpu() for x in (case.scenarios.probs, case.scenarios.coeffs))
        return a.T @ (p[:, None] * a)
    m = case.mean.to(torch.float64).cpu()
    return case.cov.to(torch.float64).cpu() + torch.outer(m, m)


def _root(S: torch.Tensor) -> torch.Tensor:
    """B with B B^T = S for a symmetric positive semidefinite S (rounding below 0 is dropped)."""
    w, V = torch.linalg.eigh(0.5 * (S + S.T))
    return V * w.clamp(min=0.0).sqrt()


def sample_coefficients(case: Case, n: int, seed: int) -> torch.Tensor:
    """(n, R) float64 seeded draws of the case's basis coefficients."""
    g = torch.Generator().manual_seed(seed)
    R = case.mean.shape[0]
    if case.direction is not None:
        d = case.direction
        t = d.theta0 + d.sigma * torch.randn(n, generator=g, dtype=torch.float64)
        a = torch.zeros(n, R, dtype=torch.float64)
        a[:, d.ix], a[:, d.iy] = d.magnitude * t.cos(), d.magnitude * t.sin()
        return a
    if case.scenarios is not None:
        p = case.scenarios.probs.to(torch.float64).cpu()
        rows = torch.multinomial(p, n, replacement=True, generator=g)
        return case.scenarios.coeffs.to(torch.float64).cpu()[rows]
    z = torch.randn(n, R, generator=g, dtype=torch.float64)
    return case.mean.to(torch.float64).cpu() + z @ _root(case.cov.to(torch.float64).cpu()).T


def basis_stress(u: torch.Tensor, filled: torch.Tensor, E0: float, nu: float, h: float):
    """T s_i (R, 6, C) float64 of each basis load at the centres of the C `filled` cells (in
    `filled.nonzero()` order), MPa, for displacements u (R, 3, nx+1, ny+1, nz+1): the norm over
    the middle axis of a combination sum_i a_i T s_i is that load's von Mises stress."""
    S = (E0 / h * _VM @ unit_elasticity_matrix(nu) @ hex8_centre_strain()).to(u.device)
    rows = []
    for ui in u:  # one load at a time: only the filled cells of each are kept
        ue = _element_disp(ui.to(torch.float64), tuple(filled.shape))
        rows.append(S @ ue.reshape(24, *filled.shape)[:, filled])
    return torch.stack(rows)


def rms_von_mises(ts: torch.Tensor, M: torch.Tensor) -> torch.Tensor:
    """(C,) sqrt(E[vm^2]) in closed form, for `basis_stress` ts and the second moment M."""
    B = _root(M).to(ts)
    return torch.einsum("ir,ikc->rkc", B, ts).square().sum(dim=(0, 1)).sqrt()


def sampled_peaks(ts: torch.Tensor, a: torch.Tensor) -> torch.Tensor:
    """(n,) the largest von Mises stress over the cells for each row of coefficients a (n, R)."""
    used = a.ne(0).any(dim=0)
    ts, a = ts[used.to(ts.device)], a[:, used].to(ts)
    peaks = ts.new_zeros(a.shape[0])
    step = max(1, _BLOCK // (6 * a.shape[0]))
    for part in ts.split(step, dim=2):
        vm2 = torch.tensordot(a, part, dims=1).square().sum(dim=1)  # (n, cells)
        peaks = torch.maximum(peaks, vm2.amax(dim=1))
    return peaks.sqrt()


def _percentile(sorted_values: torch.Tensor, q: float) -> float:
    """Nearest-rank percentile: the smallest value that at least q % of the values do not exceed."""
    n = sorted_values.numel()
    return float(sorted_values[max(0, math.ceil(q / 100 * n - 1e-9) - 1)])


def stress_report(
    u: torch.Tensor,
    filled: torch.Tensor,
    domain: Domain,
    names: tuple[str, ...],
    touching: dict[str, torch.Tensor],
    cases: list[Case],
    E0: float,
    nu: float,
    *,
    samples: int = SAMPLES,
    seed: int = SEED,
) -> dict:
    """The JSON-ready stress record (MPa) of a 0/1 design solved for every basis load.

    `u` (R, 3, nx+1, ny+1, nz+1) are the basis displacements of the void-removed solve and
    `filled` its material cells; `names` are the R basis loads. `touching` maps "supports" and
    the names of loads that act at nodes to the cells touching them. Cases of weight 0 are left
    out, as in `evaluate_binary` (their loads may not be solved).

    Per case: "peak" and "percentiles" of sqrt(E[vm^2]) over the cells (all of one size, so these
    are percentiles of the material volume), "peak_away" the same peak over the cells that touch
    neither a support nor one of the case's loads (None if there are none), and "sampled_peak" the
    spread of the peak over the seeded loads. A peak names its cell, its centre and what it
    touches. "peak_case" is the case with the largest 95th percentile of the sampled peak.
    """
    ts = basis_stress(u, filled, E0, nu, domain.h_mm)
    cells = filled.nonzero().cpu()
    touch = {k: v.to(filled.device)[filled].cpu() for k, v in touching.items()}

    def at(vm: torch.Tensor, c: int, near: dict[str, torch.Tensor]) -> dict:
        ijk = cells[c].tolist()
        centre = [o + (i + 0.5) * domain.h_mm for o, i in zip(domain.origin_mm, ijk, strict=True)]
        return {
            "value": float(vm[c]),
            "cell": ijk,
            "centre_mm": centre,
            "touches_support": bool(near["supports"][c]),
            "touches_loads": [k for k, m in near.items() if k != "supports" and bool(m[c])],
        }

    out = {}
    for case in cases:
        if case.weight == 0:
            continue
        M = second_moment(case)
        acting = {names[i] for i in M.diagonal().nonzero().flatten().tolist()}
        near = {k: m for k, m in touch.items() if k == "supports" or k in acting}
        vm = rms_von_mises(ts, M).cpu()
        away = ~torch.stack(list(near.values())).any(dim=0)
        ranked = vm.sort().values
        peaks = sampled_peaks(ts, sample_coefficients(case, samples, seed)).cpu().sort().values
        out[case.name] = {
            "peak": at(vm, int(vm.argmax()), near),
            "peak_away": (
                at(vm, int(torch.where(away, vm, -1.0).argmax()), near)
                if bool(away.any())
                else None
            ),
            "percentiles": {f"p{q:g}": _percentile(ranked, q) for q in (50, 99, 99.9)},
            "sampled_peak": {
                "mean": float(peaks.mean()),
                "std": float(peaks.std(correction=0)),
                **{f"p{q}": _percentile(peaks, q) for q in (5, 50, 95)},
                "max": float(peaks[-1]),
            },
        }
    return {
        "computed": True,
        "unit": "MPa",
        "measure": "sqrt(E[vm^2]) per cell over the case's loads, von Mises at the cell centre; "
        "sampled_peak: the largest von Mises stress over the cells, per sampled load",
        "caveat": CAVEAT,
        "strength": None,
        "strength_note": "the material has no sourced strength, so no strength claim or safety "
        "factor is made",
        "h_mm": domain.h_mm,
        "cells": int(cells.shape[0]),
        "samples": samples,
        "seed": seed,
        "peak_case": max(out, key=lambda k: out[k]["sampled_peak"]["p95"], default=None),
        "cases": out,
    }


def headline(record: dict) -> str:
    """One line for the terminal: the largest peak, its spread and where it is, or why not."""
    if not record["computed"]:
        return f"stress not computed: {record['reason']}"
    name = record["peak_case"]
    if name is None:
        return "stress not computed: no case has a weight"
    c = record["cases"][name]
    peak, sampled, away = c["peak"], c["sampled_peak"], c["peak_away"]
    where = ["a support"] * peak["touches_support"] + [f"load {n}" for n in peak["touches_loads"]]
    sd = sampled["std"] if sampled["std"] > 1e-9 * sampled["mean"] else 0.0
    return (
        f"peak von Mises stress {sampled['mean']:.3g} +- {sd:.2g} MPa over {record['samples']} "
        f"sampled loads (95 %: {sampled['p95']:.3g}; case {name}); largest rms over the loads in "
        f"one cell {peak['value']:.3g} MPa, "
        + (f"touching {' and '.join(where)}" if where else "away from loads and supports")
        + (f" ({away['value']:.3g} MPa away from them)" if where and away else "")
        + f". {record['caveat']}; no strength check"
    )
