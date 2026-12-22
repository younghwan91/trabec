import pytest
import torch
from scipy import ndimage

from trabec.examples.drone_frame.geometry import (
    FrameParams,
    build_frame,
    corner_points_mm,
    frame_anchors,
)
from trabec.problem.domain import cell_centres


def count_components(mask: torch.Tensor) -> int:
    """Number of face-connected components of a boolean voxel array."""
    _, n = ndimage.label(mask.numpy())
    return int(n)


def test_masks_partition_the_grid():
    d = build_frame(FrameParams(), h_mm=3.0).domain
    assert d.design.shape == (66, 66, 14)
    assert not (d.design & d.solid).any() and not (d.design & d.void).any()
    assert not (d.solid & d.void).any()
    assert (d.design | d.solid | d.void).all()


def test_grid_geometry():
    f = build_frame(FrameParams(), h_mm=3.0)
    assert f.domain.origin_mm == (0.0, 0.0, -18.0)
    assert f.motors_mm.tolist() == [[21, 21], [21, 177], [177, 21], [177, 177]]


def test_voxel_count_matches_the_sketch():
    d = build_frame(FrameParams(), h_mm=3.0).domain
    assert abs(int(d.active.sum()) - 33952) <= 0.02 * 33952


def test_fourfold_symmetry():
    d = build_frame(FrameParams(), h_mm=3.0).domain
    assert torch.equal(d.active, torch.rot90(d.active, 1, dims=(0, 1)))


def test_solid_parts_exist():
    d = build_frame(FrameParams(), h_mm=3.0).domain
    # problem v3: each corner (pad, boss, foot, strut, bumper) is one body; 4 corners + 4 posts
    assert count_components(d.solid) == 8


@pytest.mark.parametrize("h", [6.0, 3.0, 1.5])
def test_each_corner_is_one_solid_body(h):
    """Problem v3: foot and bumper are face-connected to their pad through solid cells alone
    (boss and strut), so no grey design cell next to an anchor can be their only link."""
    f = build_frame(FrameParams(), h_mm=h)
    anchors = frame_anchors(f)
    labels, _ = ndimage.label(f.domain.solid.numpy())  # default structure: 6 face neighbours
    labels = torch.from_numpy(labels)
    for i in range(4):
        (pad,) = set(labels[anchors[f"pad_{i}"]].tolist())
        for part in ("foot", "bumper", "boss", "strut"):
            assert set(labels[anchors[f"{part}_{i}"]].tolist()) == {pad}, (h, part, i)
        for j in range(4):
            assert pad not in set(labels[anchors[f"post_{j}"]].tolist())


def test_boss_and_strut_geometry():
    p = FrameParams()
    f = build_frame(p, h_mm=3.0)
    d, anchors = f.domain, frame_anchors(f)
    X, Y, Z = cell_centres(d.design.shape, d.h_mm, d.origin_mm)
    for i, ((mx, my), (px, py)) in enumerate(
        zip(f.motors_mm.tolist(), corner_points_mm(p).tolist(), strict=True)
    ):
        boss = anchors[f"boss_{i}"]
        assert (torch.hypot(X[boss] - mx, Y[boss] - my) < p.boss_r_mm).all()
        assert Z[boss].min() - 1.5 == pytest.approx(-18.0) and Z[boss].max() + 1.5 == 24.0
        strut = anchors[f"strut_{i}"]
        assert Z[strut].min() - 1.5 == pytest.approx(12.0) and Z[strut].max() + 1.5 == 18.0
        # between the bumper and the pad rim, not towards the hub
        dm = torch.hypot(X[strut] - mx, Y[strut] - my)
        assert dm.min() > p.pad_r_mm - p.strut_r_mm - 1e-9
        assert (torch.hypot(X[strut] - px, Y[strut] - py) < 19.8 - p.pad_r_mm + p.strut_r_mm).all()


@pytest.mark.parametrize("h", [6.0, 3.0, 1.5])
def test_every_anchor_is_solid_and_inside_the_envelope(h):
    f = build_frame(FrameParams(), h_mm=h)
    anchors = frame_anchors(f)
    assert sorted(anchors) == sorted(
        f"{part}_{i}"
        for part in ("pad", "foot", "post", "bumper", "boss", "strut")
        for i in range(4)
    )
    union = torch.zeros_like(f.domain.solid)
    for name, m in anchors.items():
        assert m.any(), name
        union |= m
    assert torch.equal(union, f.domain.solid)


@pytest.mark.parametrize("h", [6.0, 3.0, 1.5])
def test_bumpers_sit_on_the_corners_at_mid_depth(h):
    p = FrameParams()
    f = build_frame(p, h_mm=h)
    d = f.domain
    X, Y, Z = cell_centres(d.design.shape, d.h_mm, d.origin_mm)
    for i, (px, py) in enumerate(corner_points_mm(p).tolist()):
        m = frame_anchors(f)[f"bumper_{i}"]
        assert (torch.hypot(X[m] - px, Y[m] - py) < p.bumper_r_mm).all()
        # the band is the same on every grid that divides it: 6 mm < z < 18 mm
        assert Z[m].min() - h / 2 == pytest.approx(6.0)
        assert Z[m].max() + h / 2 == pytest.approx(18.0)


@pytest.mark.parametrize("h", [6.0, 3.0, 1.5])
def test_bay_is_void_above_the_same_floor_on_every_grid(h):
    d = build_frame(FrameParams(), h_mm=h).domain
    i = d.design.shape[0] // 2
    _, _, Z = cell_centres(d.design.shape, h, d.origin_mm)
    z = Z[i, i]
    slab = (z > 0) & (z < 24.0)
    assert d.active[i, i][slab & (z < 12.0)].all() and d.void[i, i][slab & (z > 12.0)].all()


def test_h_must_divide_the_extents():
    with pytest.raises(ValueError, match=r"h_mm=9\.0.*slab_t_mm"):
        build_frame(FrameParams(), h_mm=9.0)


@pytest.mark.parametrize("h", [6.0, 1.5])
def test_other_valid_resolutions(h):
    d = build_frame(FrameParams(), h_mm=h).domain
    assert torch.equal(d.active, torch.rot90(d.active, 1, dims=(0, 1)))
    assert torch.equal(d.solid, torch.rot90(d.solid, 1, dims=(0, 1)))
    assert count_components(d.solid) == 8
