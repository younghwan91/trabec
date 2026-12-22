"""Overlay records built from a generic Problem: load groups, uncertainty bands, supports, regions,
and the captions of a change between two sets of conditions."""

import json
import math
from dataclasses import replace

import numpy as np
import pytest
import torch

from trabec.problem.domain import Domain
from trabec.problem.loads import LoadBasis, nodes_of
from trabec.problem.problem import Problem
from trabec.problem.spec import Case, Material, RunSettings, direction_case, discrete_case
from trabec.viz.scene import SceneSpec, diff_scenes, scene_from_problem

SHAPE = (6, 4, 4)
H = 2.0
ORIGIN = (10.0, 0.0, -4.0)


def _settings(k=1.0):
    return RunSettings(H, 0.3, k, 20.0, Material(1900.0, 0.35), {})


def _node_xyz(mask):
    idx = np.argwhere(mask.numpy())
    return np.asarray(ORIGIN) + idx * H


def _problem(cases_fn, k=1.0, fixed=None):
    """A 6 x 4 x 4 box: root layer and a tip block solid; loads on the tip block (two regions:
    its x+ face and its z+ face top corner), supports on the root's x- face."""
    nx, ny, nz = SHAPE
    root = torch.zeros(SHAPE, dtype=torch.bool)
    root[0] = True
    tip = torch.zeros(SHAPE, dtype=torch.bool)
    tip[-1, 1:3, 1:3] = True
    corner = torch.zeros(SHAPE, dtype=torch.bool)
    corner[3, 0, 3] = True
    solid = root | tip | corner
    domain = Domain(
        design=~solid,
        solid=solid,
        void=torch.zeros(SHAPE, dtype=torch.bool),
        h_mm=H,
        origin_mm=ORIGIN,
    )
    tip_nodes = nodes_of(tip)
    tip_nodes[:-1] = False  # the x = L face of the tip block
    top_nodes = torch.zeros(nx + 1, ny + 1, nz + 1, dtype=torch.bool)
    top_nodes[3:5, 0:2, 4] = True  # top face of the corner cell
    F = torch.zeros(4, 3, nx + 1, ny + 1, nz + 1, dtype=torch.float64)
    n_tip = int(tip_nodes.sum())
    F[0, 1][tip_nodes] = 1.0 / n_tip  # tip, +y
    F[1, 2][tip_nodes] = 1.0 / n_tip  # tip, +z
    F[2, 2][top_nodes] = 1.0 / 4  # corner top, +z
    # a couple on the corner's top face: +x on one edge, -x on the other (no net force)
    F[3, 0, 3:5, 0, 4] = 1.0
    F[3, 0, 3:5, 1, 4] = -1.0
    if fixed is None:
        fixed = torch.zeros(nx + 1, ny + 1, nz + 1, dtype=torch.bool)
        fixed[0] = True
    basis = LoadBasis(F=F, names=("tip_y", "tip_z", "top_z", "twist"), fixed=fixed)
    return Problem("box", _settings(k), domain, basis, cases_fn(4), anchors={"root": root}), {
        "tip": tip_nodes,
        "top": top_nodes,
    }


def _gauss(name, R, coeffs, weight=1.0):
    m = torch.zeros(R, dtype=torch.float64)
    for i, v in coeffs.items():
        m[i] = v
    return Case(name, m, torch.zeros(R, R, dtype=torch.float64), weight)


def test_load_nodes_aggregate_into_one_group_per_region():
    p, nodes = _problem(lambda R: [_gauss("both", R, {0: 30.0, 2: -8.0})])
    scene = scene_from_problem(p)
    groups = [g for g in scene.loads if g.case == "both"]
    assert len(groups) == 2  # tip face and corner top: two regions, not one arrow per node
    by_nodes = {g.nodes: g for g in groups}
    tip, top = by_nodes[int(nodes["tip"].sum())], by_nodes[int(nodes["top"].sum())]
    np.testing.assert_allclose(tip.centroid, _node_xyz(nodes["tip"]).mean(0))
    np.testing.assert_allclose(top.centroid, _node_xyz(nodes["top"]).mean(0))
    np.testing.assert_allclose(tip.force, (0.0, 30.0, 0.0), atol=1e-12)  # summed nodal force
    np.testing.assert_allclose(top.force, (0.0, 0.0, -8.0), atol=1e-12)
    assert tip.band_deg is None and tip.scenarios == () and tip.moment is None


def test_basis_loads_a_case_does_not_use_are_not_drawn():
    p, _ = _problem(lambda R: [_gauss("tip only", R, {1: 5.0})])
    scene = scene_from_problem(p)
    assert len(scene.loads) == 1 and scene.loads[0].force == pytest.approx((0.0, 0.0, 5.0))


@pytest.mark.parametrize("sigma_deg, k", [(20.0, 1.5), (10.0, 1.0), (30.0, 0.5)])
def test_cone_half_angle_is_the_k_sigma_band(sigma_deg, k):
    theta0 = math.radians(-60.0)

    def cases(R):
        return [direction_case("swing", R, 0, 1, 40.0, theta0, math.radians(sigma_deg), 1.0)]

    p, _ = _problem(cases, k=k)
    (g,) = scene_from_problem(p).loads
    assert g.band_deg == pytest.approx(k * sigma_deg)
    assert g.sigma_deg == pytest.approx(sigma_deg) and g.band_planar is True
    # the band's plane is the y-z plane of the two basis loads
    np.testing.assert_allclose(np.abs(g.band_normal), (1.0, 0.0, 0.0), atol=1e-12)
    assert type(g).from_json(g.to_json()).band_normal == pytest.approx(g.band_normal)
    # the arrow is the mean direction (theta0 in the y-z plane of the two basis loads), full L
    np.testing.assert_allclose(g.force, (0.0, 40 * math.cos(theta0), 40 * math.sin(theta0)))
    lo, hi = (np.asarray(e) for e in g.band_edges)
    for edge, sign in ((lo, -1), (hi, 1)):
        t = theta0 + sign * k * math.radians(sigma_deg)
        np.testing.assert_allclose(edge, (0.0, 40 * math.cos(t), 40 * math.sin(t)), atol=1e-12)


def test_deterministic_direction_case_has_no_band():
    p, _ = _problem(lambda R: [direction_case("fixed dir", R, 0, 1, 40.0, 0.3, 0.0, 1.0)])
    (g,) = scene_from_problem(p).loads
    assert g.band_deg is None and g.band_edges is None


def test_discrete_scenarios_give_one_force_per_scenario():
    def cases(R):
        coeffs = torch.zeros(2, R, dtype=torch.float64)
        coeffs[0, 1] = 12.0  # tip takes it
        coeffs[1, 2] = 12.0  # or the corner
        return [discrete_case("either", torch.tensor([0.25, 0.75]), coeffs, 1.0)]

    p, nodes = _problem(cases)
    groups = {g.nodes: g for g in scene_from_problem(p).loads}
    tip, top = groups[int(nodes["tip"].sum())], groups[int(nodes["top"].sum())]
    assert tip.probs == pytest.approx((0.25, 0.75))
    np.testing.assert_allclose(tip.scenarios, [(0, 0, 12.0), (0, 0, 0)], atol=1e-12)
    np.testing.assert_allclose(top.scenarios, [(0, 0, 0), (0, 0, 12.0)], atol=1e-12)
    np.testing.assert_allclose(tip.force, (0, 0, 3.0))  # probability-weighted mean
    np.testing.assert_allclose(top.force, (0, 0, 9.0))


def test_a_couple_is_a_moment_not_a_zero_arrow():
    p, _ = _problem(lambda R: [_gauss("twist", R, {3: 2.0})])
    (g,) = scene_from_problem(p).loads
    assert np.linalg.norm(g.force) < 1e-12
    # +x at y = 0 and -x at y = h (two nodes each): moment about z = -sum(y f_x) = 2 * 2 * h
    np.testing.assert_allclose(g.moment, (0.0, 0.0, 2 * 2.0 * H), atol=1e-12)


def test_arrow_comes_from_the_side_without_material():
    p, _ = _problem(lambda R: [_gauss("up", R, {2: 5.0}), _gauss("down", R, {2: -5.0})])
    by_case = {g.case: g for g in scene_from_problem(p).loads}
    # the corner's top face is the top of the grid: an upward load pulls (arrow starts there),
    # a downward one pushes into the material (arrow ends there)
    assert by_case["up"].push is False
    assert by_case["down"].push is True


def test_support_patches_from_fixed_nodes():
    p, _ = _problem(lambda R: [_gauss("x", R, {0: 1.0})])
    (s,) = scene_from_problem(p).supports
    nx, ny, nz = SHAPE
    assert s.nodes == (ny + 1) * (nz + 1) and s.kind == "fixed"
    assert s.normal_axis == 0 and s.side == -1  # the material is at +x, the pad outside it
    np.testing.assert_allclose(s.lo, (ORIGIN[0], 0.0, -4.0))
    np.testing.assert_allclose(s.hi, (ORIGIN[0], ny * H, -4.0 + nz * H))

    fixed = torch.zeros(nx + 1, ny + 1, nz + 1, dtype=torch.bool)
    fixed[0, :2, :2] = True
    fixed[0, 3:, 3:] = True  # two separate patches
    p2, _ = _problem(lambda R: [_gauss("x", R, {0: 1.0})], fixed=fixed)
    patches = scene_from_problem(p2).supports
    assert sorted(q.nodes for q in patches) == [4, 4]


def test_regions_and_credits_come_from_the_problem():
    p, _ = _problem(lambda R: [_gauss("x", R, {0: 1.0})])
    p = replace(p, credits=("credit line",))
    scene = scene_from_problem(p)
    np.testing.assert_array_equal(scene.solid, p.domain.solid.numpy())
    np.testing.assert_array_equal(scene.void, p.domain.void.numpy())
    assert scene.grid.shape == SHAPE and scene.grid.h == H and scene.grid.origin == ORIGIN
    assert scene.credits == ("credit line",)


def test_scene_json_round_trip():
    def cases(R):
        coeffs = torch.zeros(2, R, dtype=torch.float64)
        coeffs[0, 1], coeffs[1, 2] = 12.0, 12.0
        return [
            direction_case("swing", R, 0, 1, 40.0, 0.2, 0.3, 1.0),
            discrete_case("either", torch.tensor([0.5, 0.5]), coeffs, 1.0),
            _gauss("twist", R, {3: 2.0}),
        ]

    p, _ = _problem(cases)
    scene = scene_from_problem(p)
    meta, arrays = scene.to_record()
    back = SceneSpec.from_record(meta, arrays)
    assert back.loads == scene.loads and back.supports == scene.supports
    assert back.grid == scene.grid and back.k == scene.k
    np.testing.assert_array_equal(back.solid, scene.solid)
    np.testing.assert_array_equal(back.void, scene.void)
    doc = json.loads(json.dumps(scene.to_json(), allow_nan=False))
    back = SceneSpec.from_json({**doc, "schema": "any tag", "units": {}})
    assert back.loads == scene.loads and back.supports == scene.supports
    assert back.grid == scene.grid and back.k == scene.k and back.cases == scene.cases
    assert back.credits == scene.credits and back.to_json() == doc
    np.testing.assert_array_equal(back.solid, scene.solid)
    np.testing.assert_array_equal(back.void, scene.void)
    good = doc["masks"]["solid"]
    for bad in ("", good[:-4], good[:-1] + "!", "@@" + good):  # empty, short, bad alphabet
        broken = {**doc, "masks": {**doc["masks"], "solid": bad}}
        with pytest.raises(ValueError):
            SceneSpec.from_json(broken)


def _swing(theta_deg, sigma_deg=20.0):
    def cases(R):
        t, s = math.radians(theta_deg), math.radians(sigma_deg)
        return [_gauss("down", R, {1: -10.0}), direction_case("swing", R, 0, 1, 40.0, t, s, 1.0)]

    return cases


def test_change_captions_name_what_changed():
    a = scene_from_problem(_problem(_swing(-90.0))[0])
    b = scene_from_problem(_problem(_swing(-60.0))[0])
    d = diff_scenes(a, b)
    assert d.captions == ("load swing rotated 30°",)
    (i,) = d.loads
    assert b.loads[i].case == "swing"
    assert [a.loads[j].case for j in d.ghost_loads] == ["swing"]
    assert d.supports == () and d.ghost_supports == ()

    c = scene_from_problem(_problem(_swing(-90.0, sigma_deg=30.0))[0])
    assert diff_scenes(a, c).captions == ("load swing direction band ±20° → ±30°",)
    assert diff_scenes(a, a).captions == ()


def test_moved_support_is_named():
    nx, ny, nz = SHAPE
    moved = torch.zeros(nx + 1, ny + 1, nz + 1, dtype=torch.bool)
    moved[0, :, :2] = True
    a = scene_from_problem(_problem(_swing(-90.0))[0])
    b = scene_from_problem(_problem(_swing(-90.0), fixed=moved)[0])
    d = diff_scenes(a, b)
    assert d.captions == ("support moved",)
    assert d.supports == (0,) and d.ghost_supports == (0,) and d.loads == ()


def test_scaled_load_is_named():
    a = scene_from_problem(_problem(lambda R: [_gauss("lift", R, {2: 5.0})])[0])
    b = scene_from_problem(_problem(lambda R: [_gauss("lift", R, {2: 10.0})])[0])
    assert diff_scenes(a, b).captions == ("load lift ×2 force",)


def test_a_region_moving_past_another_of_its_case_is_one_change():
    """Regions are paired by nearest centroid, not by their sort order."""
    from trabec.viz.scene import LoadGroup

    empty = np.zeros(SHAPE, dtype=bool)
    grid = scene_from_problem(_problem(lambda R: [_gauss("x", R, {0: 1.0})])[0]).grid

    def spec(xs):
        loads = tuple(LoadGroup("lift", i, (x, 0.0, 0.0), (0.0, 0.0, 5.0), 4)
                      for i, x in enumerate(sorted(xs)))  # fmt: skip
        return SceneSpec(grid, loads, (), empty, empty)

    d = diff_scenes(spec([10.0, 12.0]), spec([10.0, 9.0]))  # the one at 12 moves to 9
    assert d.captions == ("load lift moved 3 mm",)
    assert len(d.loads) == 1 and len(d.ghost_loads) == 1
