"""Test helpers: does a scene file build the same problem as an example module (its twin)?

`assert_same_problem` is the strict check, row by row: the same basis names, rows and signs.
`assert_same_conditions` is the physical one: the same settings, domain, supports and anchors, and
in every case the same applied loads (the coefficient-weighted sums of the basis rows, and for a
plain Gaussian case the covariance of that sum), so a scene may name, order and sign its unit rows
differently from the example (the example's `weight` row of -1/n times 500 is the scene's
`weight_z` row of +1/n times -500).
"""

from __future__ import annotations

import math
from dataclasses import replace

import torch

from trabec.problem.problem import Problem

ATOL = 1e-12
# the parts of an example `assert_same_conditions` may leave out (CLAUDE.md: what only one example
# needs lives in that example, so its scene twin has none of them)
EXAMPLE_ONLY_PARTS = frozenset({"penalties", "reference", "credits"})


def assert_same_problem(a: Problem, b: Problem) -> None:
    """a and b are the same problem, basis row for basis row (b's cases have no scenarios)."""
    assert a.settings == b.settings
    for m in ("design", "solid", "void"):
        assert torch.equal(getattr(a.domain, m), getattr(b.domain, m)), m
    assert (a.domain.h_mm, a.domain.origin_mm) == (b.domain.h_mm, b.domain.origin_mm)
    assert a.basis.names == b.basis.names
    assert a.basis.F.dtype == b.basis.F.dtype and torch.equal(a.basis.F, b.basis.F)
    assert torch.equal(a.basis.fixed, b.basis.fixed)
    assert len(a.cases) == len(b.cases)
    for x, y in zip(a.cases, b.cases, strict=True):
        assert (x.name, x.weight, x.direction, x.scenarios) == (y.name, y.weight, y.direction, None)
        assert torch.equal(x.mean, y.mean) and torch.equal(x.cov, y.cov)
    _same_anchors_and_extras(a, b)


def _same_anchors_and_extras(
    a: Problem, b: Problem, example_only: frozenset[str] = frozenset()
) -> None:
    """Anchors always; penalties, reference and credits unless named in `example_only`, and then
    `a` (the scene) must have none of that part."""
    assert a.anchors.keys() == b.anchors.keys()
    assert all(torch.equal(a.anchors[k], b.anchors[k]) for k in a.anchors)
    if "penalties" in example_only:
        assert a.penalties == (), "penalties: the scene has its own"
    else:
        assert a.penalties == b.penalties, "penalties"
    if "reference" in example_only:
        assert a.reference is None, "reference: the scene has its own"
    else:
        assert a.reference == b.reference, "reference"
    if "credits" in example_only:
        assert a.credits == (), "credits: the scene has its own"
    else:
        assert a.credits == b.credits, "credits"


def _applied(p: Problem, coeffs: torch.Tensor) -> tuple[torch.Tensor, ...]:
    """(sum a_r F_r, sum a_r Q_r, sum a_r offset_r) of coefficients a; no thermal half: (F,)."""
    a = coeffs.to(torch.float64)
    out = (torch.einsum("r,r...->...", a, p.basis.F.to(torch.float64)),)
    th = p.basis.thermal
    if th is not None:
        out += (
            torch.einsum("r,r...->...", a, th.Q.to(torch.float64)),
            a @ th.offset.to(torch.float64),
        )
    return out


def _same_load(
    a: Problem, ca: torch.Tensor, b: Problem, cb: torch.Tensor, what: str, rtol: float = 0.0
) -> None:
    """The applied loads agree within ATOL + rtol * max|b's load| (b is the example)."""
    la, lb = _applied(a, ca), _applied(b, cb)
    assert len(la) == len(lb), f"{what}: one problem has a thermal half, the other not"
    for part, x, y in zip(("F", "Q", "offset"), la, lb, strict=False):
        assert x.shape == y.shape, f"{what} {part}: shapes {tuple(x.shape)} / {tuple(y.shape)}"
        tol = ATOL + rtol * (float(y.abs().max()) if y.numel() else 0.0)
        diff = float((x - y).abs().max()) if x.numel() else 0.0
        assert diff <= tol, f"{what} {part}: max difference {diff} (tolerance {tol})"


def _rows(p: Problem) -> torch.Tensor:
    """(R, n) float64: each basis row's applied load, flattened (F, then Q and offset if any)."""
    parts = [p.basis.F.to(torch.float64).flatten(1)]
    th = p.basis.thermal
    if th is not None:
        parts += [th.Q.to(torch.float64).flatten(1), th.offset.to(torch.float64)[:, None]]
    return torch.cat(parts, dim=1)


def _same_cov(a: Problem, ca: torch.Tensor, b: Problem, cb: torch.Tensor, what: str) -> None:
    """The applied loads' covariances A_a^T C_a A_a and A_b^T C_b A_b are equal. Both live in the
    span of the two bases' rows, so they are compared in an orthonormal basis U of that span:
    (A U)^T C (A U), a small matrix, instead of the n x n covariance."""
    ca, cb = ca.to(torch.float64), cb.to(torch.float64)
    if not ca.any() and not cb.any():
        return
    Aa, Ab = _rows(a), _rows(b)
    assert Aa.shape[1] == Ab.shape[1], f"{what} cov: load shapes differ"
    U, _ = torch.linalg.qr(torch.cat([Aa, Ab]).T)  # (n, Ra + Rb), orthonormal columns
    Pa, Pb = Aa @ U, Ab @ U
    Ka, Kb = Pa.T @ ca @ Pa, Pb.T @ cb @ Pb
    assert torch.allclose(Ka, Kb, rtol=1e-10, atol=ATOL), (
        f"{what} cov: the applied covariances differ by up to {float((Ka - Kb).abs().max())}"
    )


def _direction_coeffs(p: Problem, case, theta: float) -> torch.Tensor:
    d = case.direction
    c = torch.zeros(p.basis.F.shape[0], dtype=torch.float64)
    c[d.ix] += d.magnitude * math.cos(theta)
    c[d.iy] += d.magnitude * math.sin(theta)
    return c


def assert_same_conditions(
    scene: Problem,
    example: Problem,
    *,
    example_only: frozenset[str] = frozenset(),
    load_rtol: float = 0.0,
) -> None:
    """The scene sets the example's conditions: settings, domain (masks, h, origin), fixed nodes
    (elastic and thermal), anchors, penalties, reference and credits, and per case its kind, name,
    weight and applied loads (a Gaussian case's applied covariance too). Row names, order and signs
    are not compared.

    `example_only` names the example's own parts left out of the comparison (CLAUDE.md: what only
    one example needs lives in it), a subset of EXAMPLE_ONLY_PARTS; the scene must not have them.
    `load_rtol` widens only the applied-load checks to ATOL + load_rtol * max|example load|."""
    unknown = example_only - EXAMPLE_ONLY_PARTS
    if unknown:
        raise ValueError(
            f"example_only: {sorted(unknown)} are not example-only parts "
            f"(only {sorted(EXAMPLE_ONLY_PARTS)})"
        )
    a, b = scene, example
    if "penalties" in example_only:
        assert a.settings.penalties == {}, "settings.penalties: the scene has its own"
        assert replace(a.settings, penalties={}) == replace(b.settings, penalties={}), "settings"
    else:
        assert a.settings == b.settings
    for m in ("design", "solid", "void"):
        assert torch.equal(getattr(a.domain, m), getattr(b.domain, m)), m
    assert (a.domain.h_mm, a.domain.origin_mm) == (b.domain.h_mm, b.domain.origin_mm)
    assert torch.equal(a.basis.fixed, b.basis.fixed), "basis.fixed"
    assert (a.basis.thermal is None) == (b.basis.thermal is None), "thermal half"
    if a.basis.thermal is not None:
        assert torch.equal(a.basis.thermal.fixed, b.basis.thermal.fixed), "thermal.fixed"
    _same_anchors_and_extras(a, b, example_only)
    assert [c.name for c in a.cases] == [c.name for c in b.cases]
    for x, y in zip(a.cases, b.cases, strict=True):
        what = f"case {x.name}"
        assert x.weight == y.weight, what
        kind = (x.direction is None, x.scenarios is None)
        assert kind == (y.direction is None, y.scenarios is None), f"{what}: kind"
        if x.scenarios is not None:
            sx, sy = x.scenarios, y.scenarios
            assert sx.probs.shape == sy.probs.shape, f"{what}: scenario count"
            assert torch.allclose(sx.probs, sy.probs, rtol=0.0, atol=ATOL), f"{what}: p"
            for s in range(sx.probs.numel()):
                _same_load(a, sx.coeffs[s], b, sy.coeffs[s], f"{what} scenario {s}", load_rtol)
        elif x.direction is not None:
            dx, dy = x.direction, y.direction
            assert dx.sigma == dy.sigma, f"{what}: sigma"
            for label, turn in (("", 0.0), ("- sigma", -dx.sigma), ("+ sigma", dx.sigma),
                                ("+ pi/2", math.pi / 2)):  # fmt: skip
                ca = _direction_coeffs(a, x, dx.theta0 + turn)
                cb = _direction_coeffs(b, y, dy.theta0 + turn)
                _same_load(a, ca, b, cb, f"{what} at theta0 {label}", load_rtol)
        else:  # Gaussian N(mean, cov): the same applied mean and covariance
            _same_load(a, x.mean, b, y.mean, what, load_rtol)
            _same_cov(a, x.cov, b, y.cov, what)
