"""The stress report of a 0/1 design: analytic states, the closed form against sampled loads, and
what `evaluate_binary` records for each physics."""

import json
import math
from dataclasses import replace
from pathlib import Path

import pytest
import torch

from trabec.examples import load_problem
from trabec.physics import physics_of
from trabec.physics.thermoelastic import centre_stress, coupled_solve
from trabec.problem.domain import Domain
from trabec.problem.loads import LoadBasis
from trabec.problem.spec import Case, Material, RunSettings, direction_case, discrete_case
from trabec.topopt.optimize import evaluate_binary
from trabec.topopt.robust import void_removed_solve
from trabec.topopt.stress import (
    basis_stress,
    headline,
    rms_von_mises,
    sample_coefficients,
    sampled_peaks,
    second_moment,
)

ROOT = Path(__file__).resolve().parents[2]
E0 = 1900.0


def f64(x):
    return torch.tensor(x, dtype=torch.float64)


def bar(shape, h, nu, axis_load, fixed=None):
    """A full bar clamped at x = 0 (or on `fixed`), its x = L face loaded along `axis_load` with
    1 N in total, spread as a uniform traction (nodal weights by tributary area)."""
    nx, ny, nz = shape
    root = torch.zeros(shape, dtype=torch.bool)
    root[0] = root[-1] = True
    d = Domain(design=~root, solid=root, void=torch.zeros_like(root), h_mm=h,
               origin_mm=(10.0, 0.0, 0.0))  # fmt: skip
    w = [torch.ones(n + 1, dtype=torch.float64) for n in (ny, nz)]
    for v in w:
        v[0] = v[-1] = 0.5
    F = torch.zeros(1, 3, nx + 1, ny + 1, nz + 1, dtype=torch.float64)
    F[0, axis_load, -1] = torch.outer(*w) / (ny * nz)
    if fixed is None:
        fixed = torch.zeros(nx + 1, ny + 1, nz + 1, dtype=torch.bool)
        fixed[0] = True
    s = RunSettings(h, 0.5, 1.0, 0.0, Material(E0, nu), {})
    return d, LoadBasis(F=F, names=("tip",), fixed=fixed), s


def report(d, b, s, cases):
    full = torch.ones(d.design.shape, dtype=torch.bool)
    return evaluate_binary(full, d, b, cases, s, scales=[1.0] * len(cases))["stress"]


def test_uniform_tension_is_the_load_over_the_section():
    """nu = 0: the clamp does not disturb the uniform state, so every cell carries P / A."""
    d, b, s = bar((6, 3, 2), 2.0, 0.0, 0)
    P, sd = 50.0, 20.0
    r = report(d, b, s, [Case("pull", f64([P]), f64([[sd**2]]), 1.0)])
    A = 3 * 2 * 2.0**2
    c = r["cases"]["pull"]
    want = math.hypot(P, sd) / A  # E[vm^2] = (P^2 + sd^2) / A^2
    assert c["peak"]["value"] == pytest.approx(want, rel=1e-6)
    assert c["percentiles"] == pytest.approx({"p50": want, "p99": want, "p99.9": want}, rel=1e-6)
    assert c["sampled_peak"]["mean"] == pytest.approx(P / A, rel=0.05)
    assert c["sampled_peak"]["std"] == pytest.approx(sd / A, rel=0.1)
    assert c["peak_away"]["value"] == pytest.approx(want, rel=1e-6)
    assert not c["peak_away"]["touches_support"] and c["peak_away"]["touches_loads"] == []


def test_beam_bending_matches_beam_theory_at_mid_span():
    """End-loaded clamped beam, 8 cells through the depth: at mid-span the outermost cell centres
    carry P (L - x) z_c / I within 3 % (Euler-Bernoulli; the locking of full integration and the
    depth's shear are in that error). The peak is at the clamp and says so."""
    shape, h, P = (40, 4, 8), 1.0, 10.0
    d, b, s = bar(shape, h, 0.0, 2)
    from trabec.topopt.robust import void_removed_solve

    full = torch.ones(shape, dtype=torch.bool)
    _, sol = void_removed_solve(full, d, b, s.material)
    vm = rms_von_mises(basis_stress(sol.u, full, E0, 0.0, h), f64([[P**2]])).reshape(shape)
    width, depth = 4 * h, 8 * h
    inertia = width * depth**3 / 12
    x = 20.5 * h
    want = P * (40 * h - x) * (depth / 2 - h / 2) / inertia
    got = vm[20, :, [0, -1]]
    assert float((got / want - 1).abs().max()) < 0.03, got / want
    peak = report(d, b, s, [Case("tip", f64([P]), f64([[0.0]]), 1.0)])["cases"]["tip"]["peak"]
    assert peak["cell"][0] == 0 and peak["cell"][2] in (0, 7)
    assert peak["touches_support"] and peak["touches_loads"] == []
    assert peak["centre_mm"][0] == 10.5


CASES = [
    Case("gauss", f64([3.0, -1.0, 0.5]), f64([[1.0, 0.3, 0.0], [0.3, 2.0, 0.0], [0, 0, 0]]), 1.0),
    direction_case("dir", 3, 0, 2, 4.0, 0.7, 0.6, 1.0),
    discrete_case("disc", f64([0.2, 0.3, 0.5]), f64([[4, 0, 0], [0, 4, 0], [1, 1, 5]]), 1.0),
]


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.name)
def test_closed_form_second_moment_matches_monte_carlo(case):
    """E[vm^2] of random stress states against 200 000 draws, evaluated the long way."""
    g = torch.Generator().manual_seed(1)
    shape, nu, h = (2, 2, 2), 0.35, 1.5
    u = torch.randn(3, 3, 3, 3, 3, generator=g, dtype=torch.float64) * 1e-3
    ts = basis_stress(u, torch.ones(shape, dtype=torch.bool), E0, nu, h)
    a = sample_coefficients(case, 200_000, seed=2)
    vm2 = torch.einsum("nr,rkc->nkc", a, ts).square().sum(1)
    se = vm2.std(0) / len(a) ** 0.5
    got = rms_von_mises(ts, second_moment(case)).square()
    assert float(((vm2.mean(0) - got).abs() / se).max()) < 4.5
    assert torch.allclose(sampled_peaks(ts, a), vm2.amax(1).sqrt(), rtol=1e-12)


def test_sampling_in_blocks_changes_nothing(monkeypatch):
    g = torch.Generator().manual_seed(1)
    ts = torch.randn(3, 6, 50, generator=g, dtype=torch.float64)
    a = sample_coefficients(CASES[0], 40, seed=0)
    whole = sampled_peaks(ts, a)
    monkeypatch.setattr("trabec.topopt.stress._BLOCK", 6 * 40 * 7)
    assert torch.allclose(sampled_peaks(ts, a), whole, rtol=1e-12)


def test_thermal_strain_is_no_von_mises_stress():
    """Heated bracket: the report's stress (total strain) equals the von Mises stress of the full
    thermo-elastic stress, whose thermal part is subtracted explicitly."""
    p = load_problem(ROOT / "problems" / "heated_bracket.yaml")
    phys, h = physics_of(p.settings.material), p.domain.h_mm
    full = p.domain.active
    fields = phys.solid_fields(full)
    sol = coupled_solve(phys, fields, p.basis, h, full, tol=1e-10, max_iter=20000, precond="mg")
    assert sol.converged
    a = p.cases[0].mean
    u, dT = (torch.einsum("r,r...->...", a, x) for x in (sol.u, sol.dT))
    x, y, z, xy, yz, xz = centre_stress(phys, fields, u, dT, h)
    want = (0.5 * ((x - y) ** 2 + (y - z) ** 2 + (z - x) ** 2) + 3 * (xy**2 + yz**2 + xz**2)).sqrt()
    m = p.settings.material
    got = rms_von_mises(basis_stress(sol.u, full, m.E0, m.nu, h), second_moment(p.cases[0]))
    assert torch.allclose(got, want[full], rtol=1e-6, atol=1e-6 * float(want.max()))
    r = report(p.domain, p.basis, p.settings, p.cases)
    assert r["cases"]["service"]["peak"]["value"] == pytest.approx(float(want.max()), rel=1e-5)


def test_every_elastic_evaluation_carries_the_record():
    p = load_problem(ROOT / "problems" / "cantilever.yaml", h_mm=5.0)
    full = p.domain.active
    out = evaluate_binary(full, p.domain, p.basis, p.cases, p.settings)
    r = out["stress"]
    json.dumps(r, allow_nan=False)
    assert r["computed"] and set(r["cases"]) == {"down", "swing"}
    assert r["samples"] == 1000 and r["seed"] == 0 and r["cells"] == int(full.sum())
    assert r["strength"] is None and "no strength claim" in r["strength_note"]
    assert "not converged with h" in r["caveat"] and "not converged with h" in headline(r)
    down = r["cases"]["down"]
    assert down["sampled_peak"]["std"] == pytest.approx(0.0, abs=1e-9)  # one load, no spread
    assert down["sampled_peak"]["mean"] == pytest.approx(down["peak"]["value"], rel=1e-9)
    assert r["cases"]["swing"]["sampled_peak"]["std"] > 0
    # the peak moves with the load, so no cell's rms reaches the root mean square of the peaks
    sw = r["cases"]["swing"]
    s = sw["sampled_peak"]
    assert math.hypot(s["mean"], s["std"]) >= 0.97 * sw["peak"]["value"]
    assert r["peak_case"] == max(r["cases"], key=lambda c: r["cases"][c]["sampled_peak"]["p95"])
    assert f"case {r['peak_case']}" in headline(r) and f"{s['mean']:.3g} +- " in headline(r)
    again = evaluate_binary(full, p.domain, p.basis, p.cases, p.settings)["stress"]
    assert again == r  # seeded


def test_conduction_says_why_there_is_no_stress():
    p = load_problem(ROOT / "problems" / "heat_sink.yaml")
    r = report(p.domain, p.basis, p.settings, p.cases)
    assert r["computed"] is False and "conduction" in r["reason"]
    assert "not computed" in headline(r)


# A plate in tension with a circular hole: the largest stress is known, 3.14 times the gross stress
# by Heywood's finite-width formula, (2 + (1 - d/W)^3) / (1 - d/W). Read at the cell centres of a
# stair-stepped hole it comes out too low, less so on a finer mesh. The ranges pin that bias, so a
# change in the recovery shows. They are what this mesh and recovery give, not an accuracy goal.
@pytest.mark.parametrize(
    "cells_per_diameter, low, high",
    [(4, 1.93, 2.01), (8, 2.24, 2.32), pytest.param(16, 2.67, 2.77, marks=pytest.mark.slow)],
)
def test_hole_in_a_plate_against_heywood(cells_per_diameter, low, high):
    length, width, hole = 120.0, 60.0, 12.0
    h = hole / cells_per_diameter
    shape = (round(length / h), round(width / h), 2)
    d, b, _ = bar(shape, h, 0.35, 0)
    x, y = ((torch.arange(n) + 0.5) * h - n * h / 2 for n in shape[:2])
    plate = (x[:, None] ** 2 + y[None] ** 2 > (hole / 2) ** 2)[..., None].expand(shape)
    _, r = void_removed_solve(plate, replace(d, void=~plate, design=d.design & plate), b,
                              Material(E0, 0.35))  # fmt: skip
    gross = 1.0 / (width * 2 * h)  # 1 N over the section
    vm = basis_stress(r.u, plate, E0, 0.35, h)[0].norm(dim=0) / gross
    near = x[plate.nonzero()[:, 0]].abs() < 20.0  # away from the clamped and the loaded end
    peak = float(vm[near].max())
    ratio = 1 - hole / width
    known = (2 + ratio**3) / ratio
    assert known == pytest.approx(3.14)
    assert low < peak < high < known
