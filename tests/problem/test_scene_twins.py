"""Scene twins: each sample scene that mirrors an example problem file builds the same problem (the
same conditions, `tests.problem.twins.assert_same_conditions`) at its default h and at the other h
it is checked at. Every sample scene is a template candidate for the problem editor."""

from dataclasses import replace
from pathlib import Path

import pytest
import torch

from tests.problem.twins import assert_same_conditions
from trabec.examples import load_problem
from trabec.problem.scene import is_scene, load_scene, read_yaml

ROOT = Path(__file__).resolve().parents[2]
SCENES = ROOT / "problems" / "scenes"

TWINS = ["heated_bracket", "heat_sink", "bridge_deck", "wall_bracket", "drone_frame"]
# the h each twin is checked at besides its default: the example's other named runs, and 1.2 mm,
# where round(L / h) and the cell centres fall differently from the coarse grids (heated_bracket
# differs there: test_heated_bracket_twin_differs_at_h_1_2_by_one_wall_layer)
OTHER_H = {
    "heated_bracket": (1.5, 2.0),
    "heat_sink": (4.0, 1.2),
    "bridge_deck": (2.5, 2.0, 1.2),
    # not h 4 or 2: there cell centres fall on |y - 20| = 10 (h 4) or x = 5 (h 2), where the
    # example's strict < and the scene's inclusive shapes differ
    "wall_bracket": (2.5,),
    "drone_frame": (6.0,),
}
# the example's own parts left out of the twin comparison; owner ruling 2026-12-22
# (docs/superpowers/specs/2026-12-22-scene-features-design.md, D3)
EXAMPLE_ONLY = {"drone_frame": frozenset({"penalties", "reference", "credits"})}
# the drone example divides its unit loads in float32 (1.0 / mask.sum()); the scene's are exact (D4)
LOAD_RTOL = {"drone_frame": 1e-6}
# sample scenes an agent wrote on purpose (they show an unconfirmed scene); every other is a human's
AGENT_SAMPLES = {"shelf_bracket", "wall_bracket", "drone_frame"}


@pytest.mark.parametrize(
    "name, h", [(n, None) for n in TWINS] + [(n, h) for n in TWINS for h in OTHER_H[n]]
)
def test_scene_twin_builds_the_example(name, h):
    over = {} if h is None else {"h_mm": h}
    scene = load_scene(SCENES / f"{name}.yaml", **over)
    example = load_problem(ROOT / "problems" / f"{name}.yaml", **over)
    assert scene.name == example.name
    assert_same_conditions(scene, example, example_only=EXAMPLE_ONLY.get(name, frozenset()),
                           load_rtol=LOAD_RTOL.get(name, 0.0))  # fmt: skip


def test_heated_bracket_twin_differs_at_h_1_2_by_one_wall_layer():
    """The example's walls are round(3 / h) layers, and Python rounds 2.5 to 2; the scene's walls
    are the cells centred within 3 mm, 3 at h 1.2. No box bound fixes it: at h 2 the example rounds
    1.5 up to 2, which needs the cell centred on 3 mm. This pins the solid mask only."""
    scene = load_scene(SCENES / "heated_bracket.yaml", h_mm=1.2)
    example = load_problem(ROOT / "problems" / "heated_bracket.yaml", h_mm=1.2)
    s, e = scene.domain.solid, example.domain.solid
    assert s.shape == (50, 15, 15)
    assert s[2].all() and s[-3].all() and not e[2].any() and not e[-3].any()
    keep = torch.ones(50, dtype=torch.bool)
    keep[[2, -3]] = False
    assert torch.equal(s[keep], e[keep])


def test_every_sample_scene_is_a_template_candidate():
    paths = sorted(SCENES.glob("*.yaml"))
    assert {p.stem for p in paths} >= set(TWINS)
    for p in paths:
        raw = read_yaml(p)
        # a drone frame template is wanted: owner ruling 2026-12-22 (spec D3)
        assert is_scene(raw), p
        author = raw["provenance"]["author"]
        assert author == ("agent" if p.stem in AGENT_SAMPLES else "human"), p


# the helper compares a plain Gaussian case's covariance as an applied-load covariance


def _with_cov(p, name: str, cov: torch.Tensor):
    cases = [replace(c, cov=cov) if c.name == name else c for c in p.cases]
    return replace(p, cases=cases)


def _heat_sink_pair():
    return load_scene(SCENES / "heat_sink.yaml"), load_problem(ROOT / "problems" / "heat_sink.yaml")


def test_twins_catch_a_covariance_only_one_side_has():
    scene, example = _heat_sink_pair()
    R = example.basis.F.shape[0]
    cov = torch.zeros(R, R, dtype=torch.float64)
    cov[0, 0] = 4.0  # 2 W standard deviation on the footprint power
    with pytest.raises(AssertionError, match="cov"):
        assert_same_conditions(scene, _with_cov(example, "base", cov))
    with pytest.raises(AssertionError, match="cov"):
        assert_same_conditions(_with_cov(scene, "base", cov), example)


def test_twins_compare_covariance_of_the_applied_load_not_of_the_rows():
    scene, example = _heat_sink_pair()
    R = example.basis.F.shape[0]
    cov = torch.zeros(R, R, dtype=torch.float64)
    cov[0, 0] = 4.0
    assert_same_conditions(_with_cov(scene, "base", cov), _with_cov(example, "base", cov))
    # the example's footprint row negated and its coefficients with it: the same applied load
    sign = torch.ones(R, dtype=torch.float64)
    sign[0] = -1.0

    def resign(c):
        if c.scenarios is not None:
            return replace(c, scenarios=replace(c.scenarios, coeffs=c.scenarios.coeffs * sign))
        return replace(c, mean=c.mean * sign, cov=cov * sign[:, None] * sign[None, :])

    flipped = replace(
        example,
        basis=replace(example.basis, F=example.basis.F * sign.view(-1, 1, 1, 1, 1)),
        cases=[resign(c) for c in example.cases],
    )
    assert_same_conditions(_with_cov(scene, "base", cov), flipped)
    # a different spread of the same load is a different case
    with pytest.raises(AssertionError, match="cov"):
        assert_same_conditions(_with_cov(scene, "base", 2.0 * cov), _with_cov(example, "base", cov))


# the example-only allow-list and the load tolerance


def test_example_only_accepts_only_the_named_parts():
    scene, example = _heat_sink_pair()
    with pytest.raises(ValueError, match="cases"):
        assert_same_conditions(scene, example, example_only=frozenset({"cases"}))


def test_example_only_never_skips_the_scene_side():
    scene, example = _heat_sink_pair()
    with_ref = replace(scene, reference=lambda vf: scene.domain.solid)
    with pytest.raises(AssertionError):
        assert_same_conditions(with_ref, example, example_only=frozenset({"reference"}))


def test_load_rtol_widens_only_the_loads():
    # a 1e-8 relative change of one row passes at 1e-6, fails at 0
    scene, example = _heat_sink_pair()
    F = example.basis.F.clone()
    F[0] = F[0] * (1.0 + 1e-8)
    nudged = replace(example, basis=replace(example.basis, F=F))
    assert_same_conditions(scene, nudged, load_rtol=1e-6)
    with pytest.raises(AssertionError, match="max difference"):
        assert_same_conditions(scene, nudged)
    # the tolerance does not reach the masks: one design cell made void
    design, void = example.domain.design.clone(), example.domain.void.clone()
    cell = tuple(torch.nonzero(design)[0].tolist())
    design[cell], void[cell] = False, True
    holed = replace(nudged, domain=replace(example.domain, design=design, void=void))
    with pytest.raises(AssertionError, match="design"):
        assert_same_conditions(scene, holed, load_rtol=1e-6)


def test_the_drone_twin_is_a_free_body_on_three_nodes():
    p = load_scene(SCENES / "drone_frame.yaml")
    assert int(p.basis.fixed.sum()) == 3 and len(p.basis.names) == 17 and len(p.cases) == 9
