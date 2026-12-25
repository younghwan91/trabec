"""Splitting cells: the same body and patches, and loads that do the same work."""

from pathlib import Path

import pytest
import torch

from trabec.examples import load_problem
from trabec.problem.domain import node_coords
from trabec.problem.loads import resultants
from trabec.problem.refine import split, split_basis, split_domain

ROOT = Path(__file__).resolve().parents[2]


def nodes(domain):
    return node_coords(domain.design.shape, domain.h_mm, domain.origin_mm)


def extent(on, domain):
    return [(float(c[on].min()), float(c[on].max())) for c in nodes(domain)]


@pytest.mark.parametrize(
    "name, h", [("cantilever", 5.0), ("wall_bracket", 5.0), ("drone_frame", 6.0)]
)
def test_patches_keep_their_extent_and_loads_their_resultants(name, h):
    p = load_problem(ROOT / "problems" / f"{name}.yaml", h_mm=h)
    fine, basis = split_domain(p.domain, 2), split_basis(p.basis, p.domain, 2)
    assert fine.h_mm == h / 2 and int(fine.solid.sum()) == 8 * int(p.domain.solid.sum())
    assert extent(basis.fixed, fine) == extent(p.basis.fixed, p.domain)
    for a, b in zip(p.basis.F, basis.F, strict=True):
        assert extent(a.ne(0).any(0), p.domain) == extent(b.abs().amax(0) > 0, fine)
    about = torch.tensor([1.0, 2.0, 3.0], dtype=torch.float64)
    before = resultants(p.basis.F.double(), nodes(p.domain), about)
    assert torch.allclose(resultants(basis.F, nodes(fine), about), before, atol=1e-9)


def test_loads_do_the_same_work_in_any_coarse_field():
    p = load_problem(ROOT / "problems" / "wall_bracket.yaml", h_mm=5.0)
    k = 4
    basis = split_basis(p.basis, p.domain, k)
    v = torch.randn(3, *p.basis.fixed.shape, dtype=torch.float64)
    shape = [k * n + 1 for n in p.domain.design.shape]
    fine = torch.nn.functional.interpolate(
        v[None], size=shape, mode="trilinear", align_corners=True
    )[0]
    want = (p.basis.F.double() * v).flatten(1).sum(1)
    assert torch.allclose((basis.F * fine).flatten(1).sum(1), want)


def test_a_support_is_not_widened_and_heat_loads_split_too():
    p = load_problem(ROOT / "problems" / "heated_bracket.yaml")
    basis = split_basis(p.basis, p.domain, 2)
    # coarse nodes sit at every second fine node, and only held ones are held there
    assert torch.equal(basis.fixed[::2, ::2, ::2], p.basis.fixed)
    assert torch.equal(basis.thermal.fixed[::2, ::2, ::2], p.basis.thermal.fixed)
    total = p.basis.thermal.Q.double().flatten(1).sum(1)
    assert torch.allclose(basis.thermal.Q.flatten(1).sum(1), total)


def test_split_repeats_every_cell():
    c = torch.rand(2, 3, 4) > 0.5
    assert torch.equal(split(c, 3)[1::3, 1::3, 1::3], c) and int(split(c, 3).sum()) == 27 * c.sum()
