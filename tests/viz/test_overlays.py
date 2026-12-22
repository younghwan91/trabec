"""Overlay geometry and legend: lengths that do not lie, planar bands as fans."""

import math

import numpy as np

from trabec.viz.grid import GridMeta
from trabec.viz.overlays import (
    ARROW_MIN,
    DASHES,
    HEAD_GAP,
    LENGTH_NOTE,
    dashed,
    draw_legend,
    frame_fmax,
    items_for,
    legend_notes,
    legend_rows,
)
from trabec.viz.render import Style
from trabec.viz.scene import LoadGroup, SceneFrame, SceneSpec

GRID = GridMeta((10, 6, 6), h=2.0)


def _spec(*loads):
    empty = np.zeros(GRID.shape, dtype=bool)
    return SceneSpec(GRID, tuple(loads), (), empty, empty, k=1.0)


def _band(half, planar=True, normal=None):
    t = math.radians(half)
    edges = ((0.0, 100 * math.sin(t), -100 * math.cos(t)),
             (0.0, -100 * math.sin(t), -100 * math.cos(t)))  # fmt: skip
    return LoadGroup("swing", 0, (20.0, 6.0, 12.0), (0.0, 0.0, -100.0), 9, band_deg=half,
                     band_edges=edges, band_k=1.0, sigma_deg=half, band_planar=planar,
                     band_normal=normal)  # fmt: skip


def test_small_load_is_flagged_enlarged_and_big_one_is_not():
    small = LoadGroup("hover", 0, (5.0, 6.0, 12.0), (0.0, 0.0, 1.6), 4, push=False)
    big = LoadGroup("crash", 0, (15.0, 6.0, 12.0), (300.0, 0.0, 0.0), 4)
    mid = LoadGroup("roll", 0, (10.0, 6.0, 12.0), (0.0, 0.0, 300.0 * (ARROW_MIN + 0.01)), 4)
    items = items_for(SceneFrame(_spec(small, big, mid)), GRID)
    lengths = [float(np.linalg.norm(a.end - a.start)) for a in items.arrows]
    flags = [a.enlarged for a in items.arrows]
    assert flags == [True, False, False]
    # the enlarged arrow is drawn at the clamp, the others in proportion
    np.testing.assert_allclose(lengths[0], lengths[1] * ARROW_MIN)
    np.testing.assert_allclose(lengths[2] / lengths[1], ARROW_MIN + 0.01)


def test_legend_states_forces_and_the_enlargement():
    small = LoadGroup("hover", 0, (5.0, 6.0, 12.0), (0.0, 0.0, 1.6), 4, push=False)
    big = LoadGroup("crash", 0, (15.0, 6.0, 12.0), (300.0, 0.0, 0.0), 4)
    spec = _spec(small, big)
    rows = {r.case: r for r in legend_rows(spec)}
    assert rows["hover"].kind == "dashed" and rows["hover"].text == "hover  1.6 N"
    assert rows["crash"].kind == "arrow" and rows["crash"].text == "crash  300 N"
    assert legend_notes(spec) == [LENGTH_NOTE, "longest arrow = 300 N"]
    # nothing enlarged: no dashed claim
    assert legend_notes(_spec(big))[0] == "length ∝ force"


def test_planar_band_is_a_fan_between_its_edges():
    g = _band(30.0)
    items = items_for(SceneFrame(_spec(g)), GRID)
    assert len(items.fans) == 1 and not items.cones
    fan = items.fans[0]
    d = fan.dirs
    # all directions lie in the plane of the edges (the y-z plane here) ...
    np.testing.assert_allclose(d[:, 0], 0.0, atol=1e-12)
    # ... and sweep from one edge to the other, through the mean (the arrow comes from above:
    # the fan opens against the force)
    mean = -np.asarray(g.force) / np.linalg.norm(g.force)
    angles = np.degrees(np.arccos(np.clip(d @ mean, -1, 1)))
    np.testing.assert_allclose(angles.max(), angles[[0, -1]].max())
    np.testing.assert_allclose(angles[[0, -1]], 30.0, atol=1e-9)
    assert angles.min() < 1.0
    rows = {r.case: r for r in legend_rows(_spec(g))}
    assert rows["swing"].text == "swing  100 N  ±30° fan (1σ, σ=30°)"


def test_band_spread_over_a_solid_angle_is_a_cone():
    items = items_for(SceneFrame(_spec(_band(25.0, planar=False))), GRID)
    assert len(items.cones) == 1 and not items.fans
    assert "cone" in legend_rows(_spec(_band(25.0, planar=False)))[0].text


def test_enlarged_scenario_arrows_are_flagged_and_dashed():
    """Discrete scenarios (thin arrows) go through the same clamp and flag as force arrows."""
    big = LoadGroup("crash", 0, (15.0, 6.0, 12.0), (300.0, 0.0, 0.0), 4)
    landing = LoadGroup("landing", 0, (5.0, 6.0, 0.0), (0.0, 0.0, 13.0), 4, push=False,
                        scenarios=((0.0, 0.0, 26.0), (0.0, 0.0, 0.0)),
                        probs=(0.5, 0.5))  # fmt: skip
    items = items_for(SceneFrame(_spec(big, landing)), GRID)
    flags = [a.enlarged for a in items.arrows]
    assert flags == [False, True]  # the zero scenario draws nothing
    thin = items.arrows[1]
    assert thin.shaft_r < items.arrows[0].shaft_r
    parts = dashed(thin)
    dashes = parts.dashes
    assert len(dashes) == DASHES
    # dashes run from the tail towards the head with equal gaps ...
    seg = [float(np.linalg.norm(b - a)) for a, b in dashes]
    gaps = [float(np.linalg.norm(dashes[k + 1][0] - dashes[k][1])) for k in range(DASHES - 1)]
    np.testing.assert_allclose(seg + gaps, seg[0])
    np.testing.assert_allclose(dashes[0][0], thin.start)
    # ... and the head, smaller than a normal one, is detached by HEAD_GAP of its radii
    head_gap = float(np.linalg.norm(parts.base - dashes[-1][1]))
    np.testing.assert_allclose(head_gap, HEAD_GAP * parts.head_r)
    np.testing.assert_allclose(parts.base + (thin.end - thin.start) / np.linalg.norm(
        thin.end - thin.start) * parts.head_len, thin.end)  # fmt: skip
    assert parts.shaft_r < thin.shaft_r
    assert {r.case: r for r in legend_rows(_spec(big, landing))}["landing"].kind == "dashed"


def test_enlarged_thin_and_full_arrows_share_one_head():
    """A thin (scenario) enlarged arrow carries the head of a full-thickness one, smaller than a
    normal head but not thinned with the shaft, and the parts fit inside the arrow's length."""
    big = LoadGroup("crash", 0, (15.0, 6.0, 12.0), (300.0, 0.0, 0.0), 4)
    small = LoadGroup("hover", 0, (10.0, 6.0, 12.0), (0.0, 0.0, 20.0), 4, push=False)
    landing = LoadGroup("landing", 0, (5.0, 6.0, 0.0), (0.0, 0.0, 13.0), 4, push=False,
                        scenarios=((0.0, 0.0, 26.0),), probs=(1.0,))  # fmt: skip
    normal, full, thin = items_for(SceneFrame(_spec(big, small, landing)), GRID).arrows
    assert [normal.enlarged, full.enlarged, thin.enlarged] == [False, True, True]
    assert thin.shaft_r < full.shaft_r
    pf, pt = dashed(full), dashed(thin)
    np.testing.assert_allclose([pt.head_len, pt.head_r], [pf.head_len, pf.head_r])
    assert pt.shaft_r < pf.shaft_r
    # smaller than a normal head, yet a cone several dash widths across
    assert pf.head_len < normal.tip_len and pf.head_r < normal.tip_r
    assert pt.head_r > 3 * pt.shaft_r and pt.head_len > 1.5 * pt.head_r
    # head, head gap and shaft add up to the arrow, with real dashes left
    length = float(np.linalg.norm(thin.end - thin.start))
    dash = float(np.linalg.norm(pt.dashes[0][1] - pt.dashes[0][0]))
    np.testing.assert_allclose((2 * DASHES - 1) * dash + HEAD_GAP * pt.head_r + pt.head_len, length)
    assert dash > 0.15 * length


def test_case_with_some_enlarged_arrows_says_so():
    a = LoadGroup("pads", 0, (5.0, 6.0, 12.0), (0.0, 0.0, 300.0), 4)
    b = LoadGroup("pads", 1, (15.0, 6.0, 12.0), (0.0, 0.0, 10.0), 4)
    (row,) = legend_rows(_spec(a, b))
    assert row.kind == "dashed" and row.text.endswith("(some dashed)")


def test_legend_uses_the_frame_s_full_length_force_during_a_change():
    """While the previous (larger) conditions are ghosted, arrows are sized against them, and
    the legend says so."""
    old = _spec(LoadGroup("lift", 0, (5.0, 6.0, 12.0), (0.0, 0.0, 300.0), 4))
    new = _spec(LoadGroup("lift", 0, (5.0, 6.0, 12.0), (0.0, 0.0, 60.0), 4))
    sf = SceneFrame(new, pulse=1.0, previous=old)
    assert frame_fmax(sf) == 300.0
    assert items_for(sf, GRID).arrows[0].enlarged
    assert legend_rows(new, frame_fmax(sf))[0].kind == "dashed"
    assert legend_notes(new, frame_fmax(sf)) == [LENGTH_NOTE, "longest arrow = 300 N"]
    assert legend_notes(new) == ["length ∝ force", "longest arrow = 60 N"]
    img = np.full((360, 640, 3), 200, np.uint8)
    assert draw_legend(img, sf, Style()).shape == img.shape


def test_half_circle_band_is_a_full_circle_fan():
    """At 180 degrees both edges point opposite the mean; the stored plane normal keeps the fan
    in the band's plane (here y-z)."""
    g = _band(180.0, normal=(1.0, 0.0, 0.0))
    (fan,) = items_for(SceneFrame(_spec(g)), GRID).fans
    d = fan.dirs
    np.testing.assert_allclose(d[:, 0], 0.0, atol=1e-12)
    np.testing.assert_allclose(np.linalg.norm(d, axis=1), 1.0)
    # the sweep closes on itself: it starts and ends opposite the mean, through every angle
    mean = -np.asarray(g.force) / np.linalg.norm(g.force)
    angles = np.degrees(np.arccos(np.clip(d @ mean, -1, 1)))
    np.testing.assert_allclose(angles[[0, -1]], 180.0, atol=1e-6)
    assert angles.min() < 1.0
    np.testing.assert_allclose(d[0], d[-1], atol=1e-9)


def test_enlarged_head_shares_follow_the_normal_head():
    """The comment's coupling: at ARROW_MIN an enlarged head is 0.4 of a normal head's length and
    0.55 of its radius; changing TIP_LEN, TIP_R or ARROW_MIN without HEAD_LEN / HEAD_R fails."""
    from trabec.viz import overlays as ov

    assert math.isclose(ov.HEAD_LEN * ov.ARROW_MIN / ov.TIP_LEN, 0.4, rel_tol=1e-3)
    assert math.isclose(ov.HEAD_R * ov.ARROW_MIN / ov.TIP_R, 0.55, rel_tol=1e-3)
