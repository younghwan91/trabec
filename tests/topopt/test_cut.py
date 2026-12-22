"""The connected 0/1 cut: a plain top-k cut that leaves solid cells, loads or supports apart is
joined along the cheapest path of grey design cells, at the same design-cell count and within
its caps (else refused), and every cell it adds or drops is recorded."""

from pathlib import Path

import pytest
import torch
from scipy import ndimage

from trabec.examples import load_problem
from trabec.problem.domain import Domain
from trabec.problem.loads import LoadBasis
from trabec.problem.spec import Case, Material, RunSettings
from trabec.topopt.cut import connect_cut, join_cap
from trabec.topopt.optimize import (
    DesignRefused,
    _cells_touching,
    binarize,
    connectivity,
    evaluate_binary,
    used_loads,
)

ROOT = Path(__file__).resolve().parents[2]
FACE = ndimage.generate_binary_structure(3, 1)
LOOSE = {"max_join_cells": 2, "max_swap_fraction": 0.5}  # the 30-cell bar's joins, uncapped


def _bar(solid_root: bool = True, wall: bool = False):
    """A 7 x 3 x 2 bar: solid root cells at x = 0 (fixed on the x = 0 face) unless `solid_root`
    is False (then the root cells are design cells), a solid tip at x = 6 loaded down on its end
    face, design cells between; `wall` makes x = 3 void, so nothing can join root and tip."""
    shape = (7, 3, 2)
    solid = torch.zeros(shape, dtype=torch.bool)
    solid[6] = True
    if solid_root:
        solid[0] = True
    void = torch.zeros(shape, dtype=torch.bool)
    if wall:
        void[3] = True
    domain = Domain(design=~(solid | void), solid=solid, void=void, h_mm=1.0,
                    origin_mm=(0.0, 0.0, 0.0))  # fmt: skip
    F = torch.zeros(1, 3, 8, 4, 3, dtype=torch.float64)
    F[0, 2, 7] = -1.0 / 12
    fixed = torch.zeros(8, 4, 3, dtype=torch.bool)
    fixed[0] = True
    basis = LoadBasis(F=F, names=("tip",), fixed=fixed)
    z = torch.zeros(1, 1, dtype=torch.float64)
    cases = [Case("down", torch.ones(1, dtype=torch.float64), z, 1.0)]
    settings = RunSettings(h_mm=1.0, volume_fraction=0.2, k=0.0, direction_sigma_deg=0.0,
                           material=Material(E0=1.0, nu=0.3), penalties={})  # fmt: skip
    return domain, basis, cases, settings


def _decoy_rho(domain):
    """A dense decoy block (y = 2, x 2-4) that touches neither end, grey cells next to each end
    in the same row, everything else nearly empty: the plain cut picks the decoy alone."""
    rho = torch.full(domain.design.shape, 0.02, dtype=torch.float64)
    rho[2:5, 2, :] = 0.9
    rho[1, 2, :] = 0.15
    rho[5, 2, :] = 0.15
    return torch.where(domain.design, rho, torch.zeros_like(rho))


def test_a_connected_cut_is_returned_unchanged():
    domain, basis, cases, settings = _bar()
    rho = torch.full(domain.design.shape, 0.02, dtype=torch.float64)
    rho[:, 0, 0] = 0.9  # one straight row root to tip: the plain cut connects
    rho = torch.where(domain.design, rho, torch.zeros_like(rho))
    plain = binarize(rho, domain, 5 / 30)
    out, rec = connect_cut(plain, rho, domain, basis, max_join_cells=1)
    assert torch.equal(out, plain)
    assert rec["cut"] == "connect" and rec["plain_connected"] is True and rec["refused"] is None
    assert rec["added_cells"] == rec["dropped_cells"] == rec["extra_cells"] == 0
    assert rec["added"] == [] and rec["dropped"] == [] and rec["unreachable"] == []


def test_detached_ends_are_joined_through_the_grey_cells_at_equal_count():
    domain, basis, cases, settings = _bar()
    rho = _decoy_rho(domain)
    plain = binarize(rho, domain, settings.volume_fraction)  # 6 of 30 design cells: the decoy
    assert torch.equal(plain[domain.design], (rho > 0.5)[domain.design])
    with pytest.raises(DesignRefused):
        evaluate_binary(plain, domain, basis, cases, settings)
    out, rec = connect_cut(plain, rho, domain, basis, **LOOSE)
    # the two grey cells next to the ends join root, decoy and tip; two decoy cells go
    assert rec["plain_connected"] is False and rec["joined"] == 1  # the tip, through the decoy
    assert rec["refused"] is None and rec["max_join_added"] == 2 and rec["design_cells"] == 6
    assert rec["swap_fraction"] == pytest.approx(2 / 6) and rec["dropped_floating"] == 0
    assert rec["added_cells"] == 2 and rec["dropped_cells"] == 2 and rec["extra_cells"] == 0
    assert sorted((a[0], a[1]) for a in rec["added"]) == [(1, 2), (5, 2)]
    assert all(a[3] == pytest.approx(0.15) for a in rec["added"])
    assert all(d[3] == pytest.approx(0.9) for d in rec["dropped"])
    for i, j, k, _ in rec["added"]:
        assert bool(out[i, j, k]) and not bool(plain[i, j, k])
    for i, j, k, _ in rec["dropped"]:
        assert not bool(out[i, j, k]) and bool(plain[i, j, k])
    assert int(out[domain.design].sum()) == int(plain[domain.design].sum())  # equal mass
    assert bool(out[domain.solid].all()) and not bool(out[domain.void].any())
    res = evaluate_binary(out, domain, basis, cases, settings)
    assert res["connectivity"]["connected"] and res["floating_cells_removed"] == 0


def test_cells_beyond_the_count_are_refused():
    """A join that cannot drop as many cells as it added is not equal mass: refused with the
    numbers, the plain cut returned."""
    domain, basis, cases, settings = _bar()
    rho = _decoy_rho(domain)
    nothing = domain.solid.clone()  # a cut with no design cell: nothing to drop
    out, rec = connect_cut(nothing, rho, domain, basis, max_join_cells=5, max_swap_fraction=1e9)
    assert rec["dropped_cells"] == 0 and rec["added_cells"] == rec["extra_cells"] == 5
    assert "not equal mass" in rec["refused"] and "5 cells added" in rec["refused"]
    assert out is nothing


def test_a_join_longer_than_the_cap_is_refused_not_trimmed():
    domain, basis, cases, settings = _bar()
    rho = _decoy_rho(domain)
    plain = binarize(rho, domain, settings.volume_fraction)
    out, rec = connect_cut(plain, rho, domain, basis, max_join_cells=1, max_swap_fraction=0.5)
    assert out is plain and rec["max_join_added"] == 2
    assert "needs 2 design cells, more than the cap of 1" in rec["refused"]


def test_a_swap_above_the_fraction_is_refused():
    domain, basis, cases, settings = _bar()
    rho = _decoy_rho(domain)
    plain = binarize(rho, domain, settings.volume_fraction)
    out, rec = connect_cut(plain, rho, domain, basis, max_join_cells=2)  # default cap 5 %
    assert out is plain and rec["added_cells"] == 2
    assert "33.3% of the 6 design cells, more than the cap of 5%" in rec["refused"]


def test_join_cap_is_the_filter_halo():
    """ceil(r / h) with the optimiser's radius (raised to 2 h): 2 at h 5, 3 at h 2.5, 2 at h 6."""
    assert [join_cap(6.0, h) for h in (5.0, 2.5, 6.0, 3.0, 2.0)] == [2, 3, 2, 2, 3]


def test_unreachable_parts_are_reported_and_left_alone():
    domain, basis, cases, settings = _bar(wall=True)
    rho = torch.where(domain.design, torch.full_like(domain.design, 0.3, dtype=torch.float64), 0.0)
    plain = binarize(rho, domain, settings.volume_fraction)
    out, rec = connect_cut(plain, rho, domain, basis, **LOOSE)
    assert torch.equal(out, plain)
    assert rec["unreachable"] and rec["added_cells"] == rec["dropped_cells"] == 0
    with pytest.raises(DesignRefused):
        evaluate_binary(out, domain, basis, cases, settings)


def test_supports_on_design_cells_are_reached():
    domain, basis, cases, settings = _bar(solid_root=False)
    rho = torch.where(domain.design, torch.full_like(domain.design, 0.02, dtype=torch.float64), 0.0)
    rho[1:6, 1, 1] = 0.4
    rho[3, 1, 0] = 0.39  # a spur on the row: the one cell that can go
    plain = binarize(rho, domain, 5 / 36)  # the row x 1-5 reaches the tip, not the fixed face
    assert not connectivity(plain | domain.solid, basis, [0])["connected"]
    out, rec = connect_cut(plain, rho, domain, basis, **LOOSE)
    assert [a[0] for a in rec["added"]] == [0]  # one root cell, on the fixed face
    assert "not equal mass" in rec["refused"]  # every row cell is a bridge: nothing can go
    plain = binarize(rho, domain, 6 / 36)  # row and spur
    out, rec = connect_cut(plain, rho, domain, basis, **LOOSE)
    assert rec["refused"] is None and [a[0] for a in rec["added"]] == [0]
    assert [d[:3] for d in rec["dropped"]] == [[3, 1, 0]]
    assert evaluate_binary(out, domain, basis, cases, settings)["connectivity"]["connected"]


def test_used_restricts_the_loads_that_must_join():
    """Only the loads `used` names must be in the body, as `evaluate_binary` requires."""
    domain, basis, cases, settings = _bar()
    assert used_loads(basis, cases) == [0]
    assert used_loads(basis, [Case("off", torch.zeros(1, dtype=torch.float64),
                                   torch.zeros(1, 1, dtype=torch.float64), 1.0)]) == []  # fmt: skip


@pytest.mark.parametrize("problem,h", [("wall_bracket", 5.0), ("cantilever", 5.0)])
def test_random_fields_cut_into_one_body_or_are_refused(problem, h):
    """On real problems the connected cut of any field is either one body holding every solid
    cell, load and support at exactly the plain cut's design-cell count, within the caps, or a
    refusal that returns the plain cut."""
    p = load_problem(ROOT / "problems" / f"{problem}.yaml", h_mm=h)
    d, vf = p.domain, p.settings.volume_fraction
    used = used_loads(p.basis, p.cases)
    for seed in range(3):
        g = torch.Generator().manual_seed(seed)
        field = torch.rand(d.design.shape, generator=g, dtype=torch.float64)
        rho = torch.where(d.design, field, 0.0)
        plain = binarize(rho, d, vf)
        for frac in (0.05, 1.0):
            out, rec = connect_cut(plain, rho, d, p.basis, used, max_join_cells=join_cap(6.0, h),
                                   max_swap_fraction=frac)  # fmt: skip
            if rec["refused"]:
                assert out is plain
                continue
            assert connectivity(out | d.solid, p.basis, used)["connected"]
            lab, _ = ndimage.label((out | d.solid).numpy(), structure=FACE)
            assert len(set(lab[d.solid.numpy()].tolist())) == 1  # no solid cell floats
            assert int(out[d.design].sum()) == int(plain[d.design].sum())
            assert rec["extra_cells"] == 0 and rec["swap_fraction"] <= frac
            assert rec["max_join_added"] <= join_cap(6.0, h)


def test_wall_bracket_pads_split_into_face_pieces_at_h5():
    """Why the h=5 bracket cut was refused: each washer pad voxelises to four solid pieces that
    touch only along edges, each on the fixed wall face, so the optimiser has no reason to join
    them; at h=2.5 each pad is one piece."""
    for h, pieces in ((5.0, 4), (2.5, 1)):
        p = load_problem(ROOT / "problems" / "wall_bracket.yaml", h_mm=h)
        for name, cells in p.anchors.items():
            if name.startswith("bolt"):
                assert ndimage.label(cells.numpy(), structure=FACE)[1] == pieces


def _accepted(material, domain, basis, used) -> bool:
    """`evaluate_binary`'s own rule without the solve: loads and supports in one component, and
    every solid cell in the component of the supported cells."""
    if not connectivity(material, basis, used)["connected"]:
        return False
    lab, _ = ndimage.label(material.numpy(), structure=FACE)
    supported = (_cells_touching(basis.fixed) & material).numpy()
    main = lab[supported][0]
    return bool((lab[domain.solid.numpy()] == main).all())


@pytest.mark.parametrize("problem", ["wall_bracket", "cantilever", "bridge_deck", "heat_sink"])
def test_plain_connected_is_what_evaluate_binary_accepts(problem):
    """The cut is left alone exactly when `evaluate_binary` would accept the plain cut (loads and
    supports in one component, no solid cell afloat), so a run whose plain cut was accepted
    reports the same design and numbers as before."""
    p = load_problem(ROOT / "problems" / f"{problem}.yaml", h_mm=5.0)
    d = p.domain
    used = used_loads(p.basis, p.cases)
    seen = set()
    for seed in range(6):
        for vf in (0.3, 0.6, 0.9):
            g = torch.Generator().manual_seed(seed)
            field = torch.rand(d.design.shape, generator=g, dtype=torch.float64)
            rho = torch.where(d.design, field, 0.0)
            plain = binarize(rho, d, vf)
            out, rec = connect_cut(plain, rho, d, p.basis, used, max_join_cells=2)
            material = plain | d.solid
            accepted = _accepted(material, d, p.basis, used)
            assert rec["plain_connected"] == accepted
            if accepted:
                assert out is plain
            seen.add(accepted)
    assert seen == {True, False}  # both branches were exercised
