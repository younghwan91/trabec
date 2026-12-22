import math
from pathlib import Path

import pytest
import torch
import yaml

from trabec.examples import EXAMPLES, load_problem
from trabec.problem.domain import node_coords
from trabec.problem.loads import nodes_of

ROOT = Path(__file__).resolve().parents[2]
YAML = ROOT / "problems" / "bridge_deck.yaml"


@pytest.fixture(scope="module")
def problem():
    return load_problem(YAML)


def test_registered_and_built_from_its_problem_file(problem):
    assert "bridge_deck" in EXAMPLES
    assert problem.name == "bridge_deck"
    assert problem.penalties == () and problem.reference is None
    assert problem.settings.penalties == {}
    assert problem.domain.design.shape == (24, 6, 8)
    assert set(problem.anchors) == {"deck", "bearing_0", "bearing_1"}
    assert problem.basis.names == (
        "deck",
        "vehicle_0",
        "vehicle_1",
        "vehicle_2",
        "wind_x",
        "wind_y",
    )


# 5 is the coarse local run, 2.5 and 2 the finer Modal ones; 3 and 4 do not divide every length
@pytest.mark.parametrize("h", [5.0, 4.0, 3.0, 2.5, 2.0])
def test_masks_loads_and_supports_at_any_h(h):
    p = load_problem(YAML, h_mm=h)
    d, b = p.domain, p.basis
    nx, ny, nz = d.design.shape
    assert (nx, ny, nz) == tuple(round(v / h) for v in (120.0, 30.0, 40.0))
    count = d.design.int() + d.solid.int() + d.void.int()
    assert bool((count == 1).all()) and not d.void.any()
    deck, b0, b1 = (p.anchors[k] for k in ("deck", "bearing_0", "bearing_1"))
    assert torch.equal(deck | b0 | b1, d.solid)
    assert bool(deck[:, :, -1].all())  # the deck is the top layer(s), full span and width
    assert bool(b0[0, :, 0].all()) and bool(b1[-1, :, 0].all())
    assert not b0[nx // 2 :].any() and not b1[: nx // 2].any()
    for m in (d.solid, d.design):  # symmetric along and across the span
        assert torch.equal(m, m.flip(0)) and torch.equal(m, m.flip(1))

    top = nodes_of(deck)
    top[:, :, :-1] = False
    X, Y, _ = node_coords(d.design.shape, h, d.origin_mm)
    R = len(b.names)
    for i in range(R):
        loaded = b.F[i].abs().sum(dim=0) != 0
        axis = {R - 2: 0, R - 1: 1}.get(i, 2)
        assert torch.equal(b.F[i, axis] != 0, loaded)
        assert math.isclose(float(b.F[i, axis].sum()), 1.0, rel_tol=1e-13)
        if axis == 2:  # deck and vehicle loads sit on the top face
            assert not (loaded & ~top).any()
        else:  # wind on every deck node
            assert torch.equal(loaded, nodes_of(deck))
    assert torch.equal(b.F[0, 2] != 0, top)
    # vehicle station i is centred at x = (i + 1/2) L / 3 (within half a cell: the patch takes
    # whole nodes) on the centre line
    L, W = nx * h, ny * h
    for i in range(3):
        w = b.F[1 + i, 2]
        assert abs(float((w * X).sum()) - (i + 0.5) * L / 3) <= h / 2
        assert math.isclose(float((w * Y).sum()), W / 2, rel_tol=1e-12)
    # supports: the bottom nodes of both bearings only
    assert torch.equal(b.fixed, (nodes_of(b0) | nodes_of(b1)) & (torch.arange(nz + 1) == 0))


def test_cases(problem):
    names = [c.name for c in problem.cases]
    assert names == ["deck", "vehicle_0", "vehicle_1", "vehicle_2", "wind"]
    deck, *vehicles, wind = problem.cases
    assert deck.direction is None and deck.weight == 1.0 and not deck.cov.any()
    assert torch.equal(deck.mean, torch.tensor([-50.0, 0, 0, 0, 0, 0], dtype=torch.float64))
    for i, v in enumerate(vehicles):
        assert v.direction is None and not v.cov.any()
        assert v.weight == pytest.approx(1.0 / 3)
        expect = torch.zeros(6, dtype=torch.float64)
        expect[1 + i] = -100.0
        assert torch.equal(v.mean, expect)
    d = wind.direction
    assert (d.ix, d.iy, d.magnitude, d.theta0) == (4, 5, 20.0, math.pi / 2)
    assert d.sigma == math.radians(30.0) and wind.weight == 1.0


def _write(tmp_path, mutate):
    data = yaml.safe_load(YAML.read_text())
    mutate(data["params"])
    p = tmp_path / "p.yaml"
    p.write_text(yaml.safe_dump(data))
    return p


def test_station_count_sets_the_vehicle_cases(tmp_path):
    p = load_problem(_write(tmp_path, lambda q: q.update(stations=5)))
    assert [c.name for c in p.cases] == ["deck", *(f"vehicle_{i}" for i in range(5)), "wind"]
    assert sum(c.weight for c in p.cases if c.name.startswith("vehicle")) == pytest.approx(1.0)
    assert p.basis.names[-2:] == ("wind_x", "wind_y") and len(p.basis.names) == 8


@pytest.mark.parametrize(
    ("mutate", "match"),
    [
        (lambda q: q.update(extra=1), "unknown keys"),
        (lambda q: q.pop("stations"), "missing keys"),
        (lambda q: q["loads_N"].pop("wind"), "params.loads_N"),
        (lambda q: q["bearing_mm"].update(width=1.0), "params.bearing_mm"),
        (lambda q: q["case_weights"].pop("deck"), "case_weights"),
        (lambda q: q.update(box_mm=[120.0, 30.0]), "box_mm"),
        (lambda q: q.update(box_mm=[120.0, 4.0, 40.0]), "fewer than 2 cells"),
        (lambda q: q.update(stations=0), "stations"),
        (lambda q: q.update(stations=2.5), "stations"),
        (lambda q: q.update(deck_t_mm=0.0), "deck_t_mm"),
        (lambda q: q["bearing_mm"].update(height=-1.0), "bearing_mm.height"),
        (lambda q: q["loads_N"].update(vehicle=-1.0), "loads_N.vehicle"),
        (lambda q: q["case_weights"].update(wind=-1.0), "case_weights.wind"),
        # thinner than half a cell: no deck layer, so no load has a node to sit on
        (lambda q: q.update(deck_t_mm=2.0), "'vehicle_0' has no nodes"),
        # a patch narrower than the node spacing misses every node
        (lambda q: q.update(patch_half_mm=1.0, stations=7), "'vehicle_0' has no nodes"),
        (lambda q: q["bearing_mm"].update(length=2.0), "'bearing_0' has no nodes"),
    ],
)
def test_params_are_checked(tmp_path, mutate, match):
    with pytest.raises(ValueError, match=match):
        load_problem(_write(tmp_path, mutate))
