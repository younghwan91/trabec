from dataclasses import replace
from pathlib import Path

import pytest
import torch

from trabec.examples import load_problem
from trabec.problem.domain import Domain
from trabec.problem.loads import LoadBasis, nodes_of
from trabec.problem.problem import Problem
from trabec.problem.spec import Case, Material, RunSettings

PROBLEMS = Path(__file__).resolve().parents[2] / "problems"


def _settings() -> RunSettings:
    return RunSettings(
        h_mm=1.0,
        volume_fraction=0.3,
        k=1.0,
        direction_sigma_deg=0.0,
        material=Material(E0=1.0, nu=0.3),
        penalties={},
    )


def _bar(load_x: int) -> Problem:
    """4 x 1 x 1 bar: cell 0 and cell 3 solid, 1-2 design; one unit load on the node column
    x = load_x."""
    shape = (4, 1, 1)
    solid = torch.zeros(shape, dtype=torch.bool)
    solid[0] = solid[3] = True
    domain = Domain(
        design=~solid,
        solid=solid,
        void=torch.zeros(shape, dtype=torch.bool),
        h_mm=1.0,
        origin_mm=(0.0, 0.0, 0.0),
    )
    F = torch.zeros(1, 3, 5, 2, 2, dtype=torch.float64)
    F[0, 2, load_x] = 0.25
    fixed = torch.zeros(5, 2, 2, dtype=torch.bool)
    fixed[0] = True
    zero = torch.zeros(1, 1, dtype=torch.float64)
    return Problem(
        name="bar",
        settings=_settings(),
        domain=domain,
        basis=LoadBasis(F=F, names=("tip",), fixed=fixed),
        cases=[Case("tip", torch.ones(1, dtype=torch.float64), zero, 1.0)],
        anchors={"root": solid},
    )


@pytest.mark.parametrize("x", [0, 1, 3, 4])  # node columns that a solid cell touches
def test_loads_on_solid_nodes_are_accepted(x):
    assert _bar(x).basis.names == ("tip",)


def test_a_load_that_only_design_cells_carry_is_rejected():
    # node column x = 2 touches cells 1 and 2 only, both design: an empty design would leave the
    # load to Emin cells, and its compliance would measure Emin
    with pytest.raises(ValueError, match=r"'tip'.*4 loaded node\(s\).*no solid cell"):
        _bar(2)


@pytest.mark.parametrize(
    ("yaml", "h"), [("drone_frame.yaml", 6.0), ("drone_frame.yaml", 3.0), ("cantilever.yaml", 2.5)]
)
def test_every_example_puts_its_loads_on_solid_and_the_rule_catches_a_moved_one(yaml, h):
    p = load_problem(PROBLEMS / yaml, h_mm=h)
    solid_nodes = nodes_of(p.domain.solid)
    loaded = p.basis.F.abs().sum(dim=1) != 0  # (R, nodes)
    assert loaded.any(dim=(1, 2, 3)).all()
    assert not (loaded & ~solid_nodes).any()

    # move the last basis load onto one node that only design cells touch
    design_only = (nodes_of(p.domain.design) & ~solid_nodes).nonzero()[0]
    F = p.basis.F.clone()
    F[-1] = 0.0
    F[-1, 0, design_only[0], design_only[1], design_only[2]] = 1.0
    name = p.basis.names[-1]
    with pytest.raises(ValueError, match=rf"'{name}'.*1 loaded node\(s\).*no solid cell"):
        replace(p, basis=replace(p.basis, F=F))
