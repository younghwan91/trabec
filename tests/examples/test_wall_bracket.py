import math
from pathlib import Path

import pytest
import torch
import yaml

from trabec.examples import EXAMPLES, load_problem
from trabec.problem.domain import cell_centres
from trabec.problem.loads import nodes_of

ROOT = Path(__file__).resolve().parents[2]
YAML = ROOT / "problems" / "wall_bracket.yaml"


@pytest.fixture(scope="module")
def problem():
    return load_problem(YAML)


def test_registered_and_built_from_its_problem_file(problem):
    assert "wall_bracket" in EXAMPLES
    assert problem.name == "wall_bracket"
    assert problem.penalties == () and problem.reference is None
    assert problem.settings.penalties == {}
    assert problem.domain.design.shape == (12, 8, 12)
    assert set(problem.anchors) == {"bolt_0", "bolt_1", "bolt_2", "bolt_3", "lug"}


# 5 is the coarse local run, 2.5 and 2 the finer Modal ones; 3 and 4 do not put the features on
# cell boundaries
@pytest.mark.parametrize("h", [5.0, 4.0, 3.0, 2.5, 2.0])
def test_masks_loads_and_supports_at_any_h(h):
    p = load_problem(YAML, h_mm=h)
    d, b = p.domain, p.basis
    nx, ny, nz = d.design.shape
    assert (nx, ny, nz) == tuple(round(v / h) for v in (60.0, 40.0, 60.0))
    count = d.design.int() + d.solid.int() + d.void.int()
    assert bool((count == 1).all())
    union = torch.zeros_like(d.solid)
    for name, cells in p.anchors.items():
        assert cells.any() and not (cells & ~d.solid).any(), name
        union |= cells
    assert torch.equal(union, d.solid)
    # bolt pads sit on the wall; the lug sits at the far end
    for i in range(4):
        assert p.anchors[f"bolt_{i}"][0].any()
    assert not p.anchors["lug"][: nx // 2].any()
    # the pin bore runs along x (out of the wall) through the lug and is a keep-out; the lug ring
    # lies in the y-z plane, the plane the swing load acts in
    X, Y, Z = cell_centres(d.design.shape, h, d.origin_mm)
    axis = (Y - 20.0) ** 2 + (Z - 50.0) ** 2 < 4.0**2
    in_lug = (X - 50.0).abs() < 10.0
    assert (axis & in_lug).any() and bool(d.void[axis & in_lug].all())
    assert not d.void[axis & (X < 40.0)].any()  # no bore behind the lug
    # bolts, lug and keep-outs are placed symmetrically across the 40 mm width (y) where the grid
    # spans exactly 40 mm (the bolt centres are absolute, so h = 3, 13 cells = 39 mm, is not)
    if ny * h == 40.0:
        for m in (d.design, d.solid, d.void):
            assert torch.equal(m, m.flip(1))

    # three unit loads on one set of bore nodes, each along its own axis, all on the lug
    loaded = b.F[0].abs().sum(dim=0) != 0
    assert loaded.any() and not (loaded & ~nodes_of(p.anchors["lug"])).any()
    assert not (loaded & ~nodes_of(d.void & axis)).any()  # on the bore surface
    for i in range(3):
        assert torch.equal(b.F[i, i] != 0, loaded)
        assert not b.F[i, [a for a in range(3) if a != i]].any()
        assert math.isclose(float(b.F[i, i].sum()), 1.0, rel_tol=1e-13)
    # supports: wall-face nodes of the pads only
    assert b.fixed[0].any() and not b.fixed[1:].any()
    pads = torch.zeros_like(d.solid)
    for i in range(4):
        pads |= p.anchors[f"bolt_{i}"]
    assert torch.equal(b.fixed[0], nodes_of(pads)[0])


def test_cases(problem):
    hang, swing = problem.cases
    assert (hang.name, swing.name) == ("hang", "swing")
    assert problem.basis.names == ("lug_x", "lug_y", "lug_z")
    assert hang.direction is None and hang.weight == 1.0
    assert torch.equal(hang.mean, torch.tensor([0.0, 0.0, -100.0], dtype=torch.float64))
    assert not hang.cov.any()
    d = swing.direction
    assert (d.ix, d.iy, d.magnitude, d.theta0) == (1, 2, 100.0, -math.pi / 2)
    assert d.sigma == math.radians(30.0) and swing.weight == 1.0


def _write(tmp_path, mutate):
    data = yaml.safe_load(YAML.read_text())
    mutate(data["params"])
    p = tmp_path / "p.yaml"
    p.write_text(yaml.safe_dump(data))
    return p


@pytest.mark.parametrize(
    ("mutate", "match"),
    [
        (lambda q: q.update(extra=1), "unknown keys"),
        (lambda q: q.pop("load_N"), "missing keys"),
        (lambda q: q["bolts"].pop("pad_r_mm"), "params.bolts"),
        (lambda q: q["lug"].update(colour=1), "params.lug"),
        (lambda q: q["case_weights"].pop("swing"), "case_weights"),
        (lambda q: q.update(box_mm=[60.0, 40.0]), "box_mm"),
        (lambda q: q.update(box_mm=[60.0, 40.0, 4.0]), "fewer than 2 cells"),
        (lambda q: q["bolts"].update(centres_yz_mm=[]), "centres_yz_mm"),
        (lambda q: q["bolts"].update(centres_yz_mm=[[10.0]]), r"centres_yz_mm\[0\]"),
        (lambda q: q["bolts"].update(hole_r_mm=9.0), "hole_r_mm"),
        (lambda q: q["lug"].update(pin_r_mm=10.0), "pin_r_mm"),
        (lambda q: q["lug"].update(length_mm=0.0), "length_mm"),
        (lambda q: q["lug"].update(centre_mm=[50.0, 50.0]), "centre_mm"),
        (lambda q: q["lug"].update(centre_mm=[50.0, "a", 50.0]), "centre_mm"),
        (lambda q: q["lug"].update(centre_mm=[50.0, None, 50.0]), "centre_mm"),
        (lambda q: q["bolts"].update(centres_yz_mm=[[10.0, "a"]]), r"centres_yz_mm\[0\]"),
        (lambda q: q.update(keepouts_mm=[[30.0, 30.0]]), r"keepouts_mm\[0\]"),
        (lambda q: q.update(load_N=-1.0), "load_N"),
        (lambda q: q["case_weights"].update(hang=-1.0), "case_weights.hang"),
        # a pad smaller than half a cell has no cell, so the bolt has no support node
        (lambda q: q["bolts"].update(pad_r_mm=5.5, hole_r_mm=5.0), "'bolt_0' has no nodes"),
        # a keep-out over the lug leaves the load nowhere to sit
        (lambda q: q.update(keepouts_mm=[[50.0, 50.0, 20.0]]), "'lug' has no nodes"),
    ],
)
def test_params_are_checked(tmp_path, mutate, match):
    with pytest.raises(ValueError, match=match):
        load_problem(_write(tmp_path, mutate))
