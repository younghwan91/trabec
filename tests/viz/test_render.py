import numpy as np
import pytest
from scipy import ndimage

from trabec.viz.record import GridMeta
from trabec.viz.render import (
    Camera,
    Overlay,
    Style,
    isosurface,
    render_frame,
    smoothed,
    vtk_available,
)

GRID = GridMeta((12, 10, 6), h=2.0, origin=(-5.0, 0.0, 1.0))
SIZE = (192, 108)


def _ball(r):
    axes = [np.arange(n) + 0.5 for n in GRID.shape]
    X, Y, Z = np.meshgrid(*axes, indexing="ij")
    d = np.sqrt((X - 6) ** 2 + (Y - 5) ** 2 + (Z - 3) ** 2)
    return np.clip(r + 0.5 - d, 0.0, 1.0)


@pytest.fixture(params=["matplotlib", "vtk"])
def backend(request):
    # probed at test time, not at collection: the VTK self-test runs a subprocess
    if request.param == "vtk" and not vtk_available():
        pytest.skip("vtk (viz group) or an offscreen OpenGL is missing")
    return request.param


def test_isosurface_in_world_coordinates_with_outward_normals():
    s = isosurface(_ball(2.5), GRID, 0.5, 1)
    centre = np.array([-5.0 + 12, 10.0, 1.0 + 6])  # cell-centre (6, 5, 3) in mm
    radial = s.verts - centre
    assert np.all(np.linalg.norm(radial, axis=1) < 2 * 3.6)
    out = np.einsum("ij,ij->i", radial, s.normals)
    assert (out > 0).mean() > 0.95
    # winding agrees with the normals (front faces face out)
    v = s.verts[s.faces]
    fn = np.cross(v[:, 1] - v[:, 0], v[:, 2] - v[:, 0])
    assert (np.einsum("ij,ij->i", fn, s.normals[s.faces].mean(1)) > 0).mean() > 0.95
    assert isosurface(np.full(GRID.shape, 0.3, np.float32), GRID, 0.5, 1) is None


def test_frame_shape_content_and_change(backend):
    style = Style(backend=backend)
    a = render_frame(_ball(2.0), GRID, style=style, size=SIZE)
    b = render_frame(_ball(3.5), GRID, style=style, size=SIZE)
    assert a.shape == (SIZE[1], SIZE[0], 3) and a.dtype == np.uint8
    assert a.std() > 5.0  # not blank
    assert np.abs(a.astype(int) - b.astype(int)).mean() > 1.0
    again = render_frame(_ball(2.0), GRID, style=style, size=SIZE)
    np.testing.assert_array_equal(a, again)  # deterministic


def test_unverified_badge_differs_from_verified(backend):
    style = Style(backend=backend)
    ov = Overlay(iteration=3, objective=0.8, volume=0.3, history=(1.0, 0.9, 0.8))
    w, h = 640, 360
    u = render_frame(_ball(2.0), GRID, style=style, overlay=ov, size=(w, h))
    v = render_frame(
        _ball(2.0),
        GRID,
        style=style,
        overlay=Overlay(**{**ov.__dict__, "status": "verified"}),
        size=(w, h),
    )
    s = Overlay(**{**ov.__dict__, "status": "surrogate"})
    s_img = render_frame(_ball(2.0), GRID, style=style, overlay=s, size=(w, h))
    syn = Overlay(**{**ov.__dict__, "status": "synthetic"})
    syn_img = render_frame(_ball(2.0), GRID, style=style, overlay=syn, size=(w, h))
    strip = int(style.strip * h)
    badge = (slice(h - strip, h), slice(w // 2, w))
    numbers = (slice(h - strip, h), slice(0, w // 5))
    assert np.abs(u[badge].astype(int) - v[badge].astype(int)).mean() > 5.0
    assert np.abs(s_img[badge].astype(int) - v[badge].astype(int)).mean() > 5.0
    for other in (u, v, s_img):
        assert np.abs(syn_img[badge].astype(int) - other[badge].astype(int)).mean() > 5.0
    np.testing.assert_array_equal(u[numbers], v[numbers])
    # the 3-D view above the strip does not depend on the badge
    np.testing.assert_array_equal(u[: h - strip], v[: h - strip])


def test_up_axis_permutes_the_view():
    style = Style(backend="matplotlib")
    rho = np.zeros(GRID.shape, np.float32)
    rho[2:10, 4:6, 1:5] = 1.0
    z_up = render_frame(rho, GRID, style=style, size=SIZE)
    x_up = render_frame(rho, GRID, style=style, camera=Camera(up_axis=0), size=SIZE)
    assert np.abs(z_up.astype(int) - x_up.astype(int)).mean() > 1.0


def test_missing_numbers_and_baseline_label_are_drawn():
    """Missing numbers show a dash (fields keep their place) and the label names the baseline."""
    style = Style(backend="matplotlib")
    w, h = 640, 360
    a = Overlay(iteration=3, objective=0.8, volume=0.3)
    b = Overlay(iteration=3, objective=None, volume=0.3)
    c = Overlay(iteration=3, objective=0.8, volume=0.3, objective_baseline="x")
    imgs = [render_frame(_ball(2.0), GRID, style=style, overlay=o, size=(w, h)) for o in (a, b, c)]
    strip = (slice(h - int(style.strip * h), h), slice(0, w // 2))
    assert np.abs(imgs[0][strip].astype(int) - imgs[1][strip].astype(int)).mean() > 0.5
    assert np.abs(imgs[0][strip].astype(int) - imgs[2][strip].astype(int)).mean() > 0.5


def test_wrong_shape_raises():
    with pytest.raises(ValueError, match="does not match"):
        render_frame(np.zeros((3, 3, 3)), GRID, style=Style(backend="matplotlib"), size=SIZE)


# ----------------------------------------------------------------------------- conditions overlays


def _scene(force=(0.0, 0.0, -30.0), band=None, scenarios=()):
    from trabec.viz.scene import LoadGroup, SceneSpec, SupportPatch

    solid = np.zeros(GRID.shape, dtype=bool)
    solid[0] = True  # keep-in root layer at x = -5..-3
    void = np.zeros(GRID.shape, dtype=bool)
    void[8:11, 6:9, 3:6] = True  # a keep-out box
    lo, hi = GRID.extent
    tip = (hi[0], (lo[1] + hi[1]) / 2, (lo[2] + hi[2]) / 2)
    edges = None
    if band is not None:
        import math

        t = math.radians(band)
        edges = (
            (0.0, 30 * math.sin(t), -30 * math.cos(t)),
            (0.0, -30 * math.sin(t), -30 * math.cos(t)),
        )
    loads = [
        LoadGroup(
            "tip",
            0,
            tip,
            force,
            9,
            push=True,
            band_deg=band,
            band_edges=edges,
            band_k=None if band is None else 1.0,
        )
    ]
    if scenarios:
        loads.append(
            LoadGroup(
                "either",
                0,
                (lo[0] + 12, lo[1], hi[2]),
                (0.0, 0.0, 5.0),
                4,
                push=False,
                scenarios=scenarios,
                probs=(0.5, 0.5),
            )
        )
    support = SupportPatch(
        (lo[0], tip[1], tip[2]), (lo[0], lo[1], lo[2]), (lo[0], hi[1], hi[2]), 0, -1, 77
    )
    return SceneSpec(GRID, tuple(loads), (support,), solid, void, k=1.0)


def test_frame_with_overlays_renders(backend):
    from trabec.viz.scene import SceneFrame

    style = Style(backend=backend)
    sf = SceneFrame(_scene(band=25.0, scenarios=((0, 0, 5.0), (0, 0, 0))))
    plain = render_frame(_ball(2.0), GRID, style=style, size=SIZE)
    a = render_frame(_ball(2.0), GRID, style=style, size=SIZE, scene=sf)
    assert a.shape == plain.shape
    assert np.abs(a.astype(int) - plain.astype(int)).mean() > 1.0
    np.testing.assert_array_equal(
        a, render_frame(_ball(2.0), GRID, style=style, size=SIZE, scene=sf)
    )


def _chroma_match(img, colour, tol=0.08):
    """Pixels whose normalised colour is close to `colour`'s (shading changes brightness)."""
    rgb = img.astype(float) + 1.0
    target = np.asarray(colour, float) + 1.0 / 255
    c = rgb / rgb.sum(-1, keepdims=True)
    t = target / target.sum()
    return (np.abs(c - t).max(-1) < tol) & (img.max(-1) > 60)


def test_arrow_colour_is_drawn_at_the_projected_load_point():
    if not vtk_available():
        pytest.skip("vtk (viz group) or an offscreen OpenGL is missing")
    from trabec.viz.overlays import CASE_COLOURS
    from trabec.viz.render import frame_view, project
    from trabec.viz.scene import SceneFrame

    style = Style(backend="vtk", shadow=False)
    size = (480, 270)
    sf = SceneFrame(_scene(), legend=False)
    img = render_frame(np.zeros(GRID.shape, np.float32), GRID, style=style, size=size, scene=sf)
    view = frame_view(GRID, Camera(), size, strip=0.0, scene=sf)
    g = sf.spec.loads[0]
    ((x, y),) = project(view, size, np.array([g.centroid]))
    match = _chroma_match(img, CASE_COLOURS[0])
    yy, xx = np.nonzero(match)
    assert len(xx) > 20, "no arrow-coloured pixels at all"
    near = np.hypot(xx - x, yy - y) < 0.06 * size[0]
    assert near.sum() > 5, f"arrow colour not near the projected point ({x:.0f}, {y:.0f})"
    # the arrow pushes down onto the point: its pixels lie above the point, not below
    assert np.median(yy) < y + 2


def test_enlarged_thin_arrow_has_gaps_along_its_shaft():
    """An enlarged (clamped) scenario arrow is drawn with gaps along its shaft, so it reads as
    enlarged at any thickness: along the projected shaft the arrow colour is interrupted."""
    if not vtk_available():
        pytest.skip("vtk (viz group) or an offscreen OpenGL is missing")
    from trabec.viz.overlays import CASE_COLOURS, dashed, items_for
    from trabec.viz.render import frame_view, project
    from trabec.viz.scene import SceneFrame

    style = Style(backend="vtk", shadow=False)
    size = (1280, 720)
    sf = SceneFrame(_scene(force=(0.0, 0.0, -60.0), scenarios=((0, 0, 5.0), (0, 0, 0))),
                    legend=False)  # fmt: skip
    (thin,) = [a for a in items_for(sf, GRID).arrows if a.enlarged]
    img = render_frame(np.zeros(GRID.shape, np.float32), GRID, style=style, size=size, scene=sf)
    view = frame_view(GRID, Camera(), size, strip=0.0, scene=sf)
    match = _chroma_match(img, CASE_COLOURS[1])
    dashes = dashed(thin).dashes

    def coloured(world):
        ((x, y),) = project(view, size, np.array([world]))
        x, y = round(x), round(y)
        return bool(match[y - 1 : y + 2, x - 1 : x + 2].any())

    # inside every dash: coloured; in the middle of every gap between dashes: not
    for a, b in dashes:
        assert coloured((a + b) / 2)
    for (_, b), (a, _) in zip(dashes[:-1], dashes[1:], strict=True):
        assert not coloured((a + b) / 2), "a gap between dashes is filled in"


def _background(img):
    """Pixels of the plain backdrop: bright and unsaturated (an arrow's shading keeps its hue)."""
    i = img.astype(int)
    return (i.max(-1) - i.min(-1) < 14) & (i.min(-1) > 120)


def test_full_thickness_enlarged_arrow_has_open_gaps_from_the_demo_camera():
    """A full-thickness arrow at the minimum length, pointing up and seen from the demo camera
    (28 degrees elevation): the backdrop shows between the head and the nearest dash, and between
    the dashes, so it reads as dashed and not as a solid arrow."""
    if not vtk_available():
        pytest.skip("vtk (viz group) or an offscreen OpenGL is missing")
    from trabec.viz.overlays import ARROW_MIN, CASE_COLOURS, dashed, items_for
    from trabec.viz.render import frame_view, project
    from trabec.viz.scene import LoadGroup, SceneFrame, SceneSpec

    lo, hi = GRID.extent
    mid = (lo + hi) / 2
    up = LoadGroup("small", 0, (mid[0], mid[1], hi[2]), (0.0, 0.0, 0.9 * ARROW_MIN * 100.0), 4,
                   push=False)  # fmt: skip
    big = LoadGroup("big", 0, (hi[0], mid[1], mid[2]), (100.0, 0.0, 0.0), 4, push=False)
    empty = np.zeros(GRID.shape, dtype=bool)
    sf = SceneFrame(SceneSpec(GRID, (up, big), (), empty, empty, k=1.0), legend=False)
    arrows = items_for(sf, GRID).arrows
    assert [a.enlarged for a in arrows] == [True, False]
    arrow = arrows[0]
    lengths = [float(np.linalg.norm(a.end - a.start)) for a in arrows]
    np.testing.assert_allclose(lengths[0], ARROW_MIN * lengths[1])
    style = Style(backend="vtk", shadow=False)
    size = (1280, 720)
    camera = Camera(azimuth=-60.0, elevation=28.0)
    img = render_frame(np.zeros(GRID.shape, np.float32), GRID, style=style, size=size,
                       camera=camera, scene=sf)  # fmt: skip
    view = frame_view(GRID, camera, size, strip=0.0, scene=sf)
    parts = dashed(arrow)
    match = _chroma_match(img, CASE_COLOURS[0])
    bg = _background(img)

    def pixels(a, b, n=200):
        xy = np.round(project(view, size, np.linspace(a, b, n))).astype(int)
        return np.unique(xy, axis=0)

    for a, b in parts.dashes:
        x, y = np.round(project(view, size, np.array([(a + b) / 2]))[0]).astype(int)
        assert match[y - 1 : y + 2, x - 1 : x + 2].any(), "a dash is not drawn"
    gaps = [(parts.dashes[-1][1], parts.base)]
    gaps += [(b, a) for (_, b), (a, _) in zip(parts.dashes[:-1], parts.dashes[1:], strict=True)]
    for a, b in gaps:
        xy = pixels(a, b)
        open_px = int(bg[xy[:, 1], xy[:, 0]].sum())
        assert open_px >= 2, f"gap {a} -> {b} shows {open_px} backdrop pixels"


def test_enlarged_arrow_heads_read_as_cones_at_native_size():
    """Thin (scenario) and full-thickness enlarged arrows, seen from the demo camera at 1280x720,
    end in the same head, a cone that shows the direction. This scene draws arrows about 1.25
    times as large as the demo's drone stills, where the bar is 8 px along the arrow and 6 px
    across: here at least 10 px long, 8 px wide at the base and twice the thin arrow's dash."""
    if not vtk_available():
        pytest.skip("vtk (viz group) or an offscreen OpenGL is missing")
    from trabec.viz.overlays import ARROW_MIN, CASE_COLOURS, dashed, items_for
    from trabec.viz.render import frame_view, project
    from trabec.viz.scene import LoadGroup, SceneFrame, SceneSpec

    lo, hi = GRID.extent
    mid = (lo + hi) / 2
    f = 0.9 * ARROW_MIN * 100.0
    full = LoadGroup("small", 0, (mid[0], mid[1], hi[2]), (0.0, 0.0, f), 4, push=False)
    big = LoadGroup("big", 0, (hi[0], mid[1], mid[2]), (100.0, 0.0, 0.0), 4, push=False)
    thin = LoadGroup("either", 0, (lo[0] + 4.0, mid[1], hi[2]), (0.0, 0.0, f), 4, push=False,
                     scenarios=((0.0, 0.0, f),), probs=(1.0,))  # fmt: skip
    empty = np.zeros(GRID.shape, dtype=bool)
    sf = SceneFrame(SceneSpec(GRID, (full, big, thin), (), empty, empty, k=1.0), legend=False)
    arrows = items_for(sf, GRID).arrows
    assert [a.enlarged for a in arrows] == [True, False, True]
    assert arrows[2].shaft_r < arrows[0].shaft_r
    style = Style(backend="vtk", shadow=False)
    size = (1280, 720)
    camera = Camera(azimuth=-60.0, elevation=28.0)
    img = render_frame(np.zeros(GRID.shape, np.float32), GRID, style=style, size=size,
                       camera=camera, scene=sf)  # fmt: skip
    view = frame_view(GRID, camera, size, strip=0.0, scene=sf)

    def run(match, centre, step, reach=40):
        """Longest run of matching pixels through `centre` along the unit image vector `step`."""
        t = np.arange(-reach, reach + 0.25, 0.25)
        xy = np.unique(np.round(centre + t[:, None] * step).astype(int), axis=0)
        hit = match[xy[:, 1], xy[:, 0]]
        # pixels on one straight line: the run is their extent along the line
        along = (xy[hit] - centre) @ step
        return 0.0 if not hit.any() else float(along.max() - along.min()) + 1.0

    widths = {}
    for name, arrow, colour in (("full", arrows[0], 0), ("thin", arrows[2], 2)):
        parts = dashed(arrow)
        match = _chroma_match(img, CASE_COLOURS[colour])
        base, apex = project(view, size, np.stack([parts.base, arrow.end]))
        axis = (apex - base) / np.linalg.norm(apex - base)
        across = np.array([-axis[1], axis[0]])
        # coloured pixels of the head only: between its base and its apex along the axis
        yy, xx = np.nonzero(match)
        pts = np.stack([xx, yy], axis=1) - base
        head = (np.abs(pts @ across) < 12) & (pts @ axis > -3) & (pts @ axis < 30)
        along = pts[head] @ axis
        length_px = float(along.max() - along.min()) + 1.0
        width_px = run(match, base + 0.15 * (apex - base), across)
        a, b = parts.dashes[0]
        (dash_mid,) = project(view, size, np.array([(a + b) / 2]))
        widths[name] = (length_px, width_px, run(match, dash_mid, across))
        assert length_px >= 10, f"{name} head is {length_px:.0f} px long"
        assert width_px >= 8, f"{name} head is {width_px:.0f} px wide"
    assert widths["thin"][1] >= 2 * widths["thin"][2], widths
    assert abs(widths["thin"][0] - widths["full"][0]) <= 2, widths
    assert abs(widths["thin"][1] - widths["full"][1]) <= 2, widths


def test_projection_matches_vtk():
    if not vtk_available():
        pytest.skip("vtk (viz group) or an offscreen OpenGL is missing")
    import vtk

    from trabec.viz.render import _VtkScene, frame_view, project

    size = (320, 180)
    view = frame_view(GRID, Camera(azimuth=-35.0, elevation=20.0), size, strip=0.14)
    scene = _VtkScene(size, Style(ambient_occlusion=False))
    lo, hi = GRID.extent
    scene.render(view, float(np.linalg.norm(hi - lo) / 2))
    pts = np.array([lo, hi, (lo + hi) / 2, [lo[0], hi[1], lo[2]]])
    ours = project(view, size, pts)
    coord = vtk.vtkCoordinate()
    coord.SetCoordinateSystemToWorld()
    for p, (x, y) in zip(pts, ours, strict=True):
        coord.SetValue(*p)
        dx, dy = coord.GetComputedDoubleDisplayValue(scene.ren)
        assert x == pytest.approx(dx, abs=0.6) and y == pytest.approx(size[1] - dy, abs=0.6)


def test_highlight_and_ghost_change_the_frame(backend):
    from trabec.viz.scene import SceneFrame, diff_scenes

    style = Style(backend=backend)
    old, new = _scene(force=(0.0, 0.0, -30.0)), _scene(force=(0.0, 15.0, -26.0))
    d = diff_scenes(old, new)
    assert d.loads == (0,)
    calm = render_frame(_ball(2.0), GRID, style=style, size=SIZE, scene=SceneFrame(new))
    hot = render_frame(
        _ball(2.0),
        GRID,
        style=style,
        size=SIZE,
        scene=SceneFrame(new, diff=d, pulse=1.0, previous=old),
    )
    assert np.abs(calm.astype(int) - hot.astype(int)).mean() > 0.2


def test_field_colouring_changes_the_surface():
    if not vtk_available():
        pytest.skip("vtk (viz group) or an offscreen OpenGL is missing")
    from trabec.viz.scene import SceneFrame

    style = Style(backend="vtk")
    field = np.linspace(0.0, 1.0, int(np.prod(GRID.shape))).reshape(GRID.shape)
    a = render_frame(_ball(3.0), GRID, style=style, size=SIZE, scene=SceneFrame(_scene()))
    b = render_frame(
        _ball(3.0),
        GRID,
        style=style,
        size=SIZE,
        scene=SceneFrame(_scene(), field=field, field_label="energy"),
    )
    assert np.abs(a.astype(int) - b.astype(int)).mean() > 1.0


def test_render_design_png_tiles_the_views(tmp_path, backend):
    from PIL import Image

    from trabec.viz.overlays import render_design_png

    path = render_design_png(
        _ball(2.5),
        _scene(band=20.0),
        tmp_path / "d.png",
        views=(Camera(), Camera(azimuth=30.0)),
        size=(320, 180),
        style=Style(backend=backend),
        title="t",
    )
    img = np.asarray(Image.open(path))
    assert img.shape == (180, 640, 3)
    assert img[:, :320].std() > 5 and img[:, 320:].std() > 5
    assert np.abs(img[:, :320].astype(int) - img[:, 320:].astype(int)).mean() > 1.0


def test_smoothing_keeps_thin_members_joined():
    # two blocks joined by a bar one cell thick: a plain blur at 0.8 erased the bar, and the
    # drone video showed a design in one piece as two
    rho = np.zeros((30, 12, 12), np.float32)
    rho[2:8, 2:10, 2:10] = rho[22:28, 2:10, 2:10] = 1.0
    rho[8:22, 5, 5:7] = 1.0
    plain = ndimage.gaussian_filter(rho, 0.8)
    assert ndimage.label(plain > 0.5)[1] == 2
    style = Style()
    out = smoothed(rho, style.smooth, style.iso)
    assert ndimage.label(out > style.iso)[1] == 1
    assert (out > style.iso).sum() == pytest.approx((rho > 0.5).sum(), rel=0.02)
    assert 0.0 <= out.min() and out.max() <= 1.0
    empty = np.zeros((4, 4, 4), np.float32)
    assert not smoothed(empty, 0.6, 0.5).any()
