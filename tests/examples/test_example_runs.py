"""A few optimisation steps on the generic examples, through the generic optimiser only."""

from pathlib import Path

import pytest

from trabec.examples import load_problem

optimize = pytest.importorskip(
    "trabec.topopt.optimize", reason="the optimisation loop has not landed on this branch yet"
)

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("name", ["wall_bracket", "bridge_deck"])
def test_five_steps_reduce_the_objective(name):
    p = load_problem(ROOT / "problems" / f"{name}.yaml")
    ev = optimize.FemEvaluator(p.domain, p.basis, p.cases, p.settings)
    r = optimize.optimize(
        p.domain, p.settings, ev, optimize.OptConfig(max_iter=5), penalties=p.penalties
    )
    J = [row["J"] for row in r.history]
    assert len(J) == 5
    assert J[-1] < J[0], J
    # per-case normalisation: one scale per case, each case's mean compliance on the uniform design
    scales = r.history[-1]["scales"]
    assert set(scales) == {c.name for c in p.cases} and all(s > 0 for s in scales.values())
