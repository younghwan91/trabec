import json
from pathlib import Path

import pytest
import torch
import yaml

from trabec.examples import EXAMPLES, load_problem
from trabec.physics import ThermoElastic, physics_of
from trabec.problem.spec import ThermoElasticMaterial
from trabec.topopt.density import physical_density
from trabec.topopt.optimize import DesignRefused, FemEvaluator, evaluate_binary

ROOT = Path(__file__).resolve().parents[2]
YAML = ROOT / "problems" / "heated_bracket.yaml"


@pytest.fixture(scope="module")
def problem():
    return load_problem(YAML)


def grey(p, seed=0):
    g = torch.Generator().manual_seed(seed)
    x = torch.rand(p.domain.design.shape, generator=g, dtype=torch.float64)
    return physical_density(x, p.domain, 2.0 * p.domain.h_mm, 2.0)


def test_registered_and_built_from_its_problem_file(problem):
    assert "heated_bracket" in EXAMPLES and problem.name == "heated_bracket"
    assert isinstance(problem.settings.material, ThermoElasticMaterial)
    assert isinstance(physics_of(problem.settings.material), ThermoElastic)
    d, b = problem.domain, problem.basis
    assert d.design.shape == (20, 6, 6) and not d.void.any()
    assert b.names == ("weight", "heat", "offset")
    assert b.F.shape == (3, 3, 21, 7, 7) and b.thermal.Q.shape == (3, 1, 21, 7, 7)
    # 1 N down on the pad, 1 W into the pad's top face, a uniform 1 K
    assert float(b.F[0, 2].sum()) == pytest.approx(-1.0) and not b.F[0, :2].any()
    assert not b.F[1:].any()
    assert float(b.thermal.Q[1].sum()) == pytest.approx(1.0) and not b.thermal.Q[[0, 2]].any()
    assert not b.thermal.Q[1, 0, :, :, :-1].any()
    assert b.thermal.offset.tolist() == [0.0, 0.0, 1.0]
    # both walls' outer faces clamped and cooled
    assert b.fixed[0].all() and b.fixed[-1].all() and not b.fixed[1:-1].any()
    assert torch.equal(b.thermal.fixed, b.fixed)
    assert set(problem.anchors) == {"walls", "pad"}
    assert all(not (m & ~d.solid).any() for m in problem.anchors.values())


def test_power_case_is_one_of_three_equally_likely_powers(problem):
    service, power = problem.cases
    assert service.mean.tolist() == [500.0, 2.0, 0.5] and not service.cov.any()
    s = power.scenarios
    assert s.probs.tolist() == pytest.approx([1 / 3] * 3)
    assert s.coeffs.tolist() == [[500.0, 1.0, 0.5], [500.0, 2.0, 0.5], [500.0, 4.0, 0.5]]


def test_evaluator_gradient_matches_finite_differences(problem):
    """The wiring of `FemEvaluator` for a coupled physics (active cells, multigrid, the adjoint
    conduction solve) against central differences of its own J."""
    p = problem
    rho = grey(p)
    ev = FemEvaluator(p.domain, p.basis, p.cases, p.settings, warm_start=False,
                      tol_schedule=((0, 1e-12),), scales=[50.0, 80.0])  # fmt: skip
    e = ev.evaluate(rho, 0)
    assert e.info["converged"] and e.info["physics"] == "thermoelastic"
    assert set(e.info["coupled"]) == {"elastic", "thermal", "adjoint"}
    eps = 1e-6
    design = p.domain.design.nonzero().tolist()
    for cell in [tuple(design[i]) for i in (0, 97, 301, len(design) - 1)]:
        up, dn = rho.clone(), rho.clone()
        up[cell] += eps
        dn[cell] -= eps
        fd = (float(ev.evaluate(up, 0).J) - float(ev.evaluate(dn, 0).J)) / (2 * eps)
        assert float(e.dJ_drho[cell]) == pytest.approx(fd, rel=1e-5, abs=1e-7 * float(e.J))


def test_evaluator_warm_starts_from_its_peer(problem):
    p = problem
    rho = grey(p, seed=1)
    first = FemEvaluator(p.domain, p.basis, p.cases, p.settings)
    e = first.evaluate(rho, 0)
    assert not e.info["warm_start"] and first.theta is not None and first.lam is not None
    second = FemEvaluator(p.domain, p.basis, p.cases, p.settings)
    second.warm_start_from(first)
    assert second.u is first.u and second.theta is first.theta and second.lam is first.lam
    e2 = second.evaluate(rho, 0)
    assert e2.info["warm_start"] and float(e2.J) == pytest.approx(float(e.J), rel=1e-2)


def test_binary_design_must_reach_both_walls(problem):
    p = problem
    d = p.domain
    beam = torch.zeros(d.design.shape, dtype=torch.bool)
    beam[:, 1:5, 3:] = True  # a full-span beam under the pad: walls, pad and beam connect
    ev = evaluate_binary((beam & d.design).double(), d, p.basis, p.cases, p.settings)
    assert ev["void"] == "removed" and ev["overall"]["J"] > 0
    assert ev["solved_loads"] == ["weight", "heat", "offset"]
    half = beam.clone()
    half[10:] = False  # pad to the x = 0 wall only: the other wall is its own component
    with pytest.raises(DesignRefused, match="different components"):
        evaluate_binary((half & d.design).double(), d, p.basis, p.cases, p.settings)


ELASTIC = {"E0": 1.0, "nu": 0.3, "source": ""}


@pytest.mark.parametrize(
    ("mutate", "match"),
    [
        (lambda d: d["params"].update(pad_half_mm=40.0), "reaching a wall"),
        (lambda d: d["params"]["power_W"].pop("scenarios"), "missing keys"),
        (lambda d: d.update(physics="elasticity", material=ELASTIC), "thermo-elastic problem"),
        (lambda d: d["material"].update(alpha=0.0), "alpha must be positive"),
    ],
)
def test_bad_params_are_rejected(tmp_path, mutate, match):
    data = yaml.safe_load(YAML.read_text())
    mutate(data)
    path = tmp_path / "p.yaml"
    path.write_text(yaml.safe_dump(data))
    with pytest.raises(ValueError, match=match):
        load_problem(path)


def test_cli_run_end_to_end(tmp_path):
    """`trabec p0 run` on the thermo-elastic problem (a few steps): optimised by `FemEvaluator`
    and reported by `evaluate_binary` with the void removed (heat and load on the material)."""
    from trabec import cli

    out = tmp_path / "run"
    code = cli.main(["p0", "run", str(YAML), "--out", str(out), "--threads", "1",
                     "--max-iter", "15"])  # fmt: skip
    assert code == cli.EXIT_OK
    hist = json.loads((out / "history.json").read_text())
    rows = hist["rows"]
    assert len(rows) == 15 and all(r["info"]["physics"] == "thermoelastic" for r in rows)
    assert rows[-1]["J"] < 0.5 * rows[0]["J"]
    final = json.loads((out / "final.json").read_text())
    assert final["void"] == "removed" and final["overall"]["J"] > 0
    assert set(final["cases"]) == {"service", "power"}
