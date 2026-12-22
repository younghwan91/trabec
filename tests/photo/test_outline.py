"""Outlines from synthetic photos of a known part: size, holes and refusals."""

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFilter
from shapely.geometry import Point, Polygon, box

from trabec.photo.outline import PhotoError, outline_from_photo

H = 2.0  # mm, the voxel size the outline must be good to
# an L with two round holes and a square window, 120 x 80 mm
TRUTH = (
    Polygon([(0, 0), (120, 0), (120, 35), (45, 35), (45, 80), (0, 80)])
    .difference(Point(100, 17.5).buffer(6))
    .difference(Point(22, 62).buffer(6))
    .difference(box(45, 10, 70, 25))
)


def photo(path, truth=TRUTH, px_per_mm=5.0, turn=4.0, noise=6.0, part=(70, 75, 85), seed=0):
    """A noisy photo of `truth` turned by `turn` degrees on a light, unevenly lit background."""
    from shapely import affinity

    ss = 3  # drawn larger and scaled down, for soft edges
    shape = affinity.rotate(truth, turn, origin="center")
    lo_x, lo_y, hi_x, hi_y = shape.bounds
    pad, k = 20.0, px_per_mm * ss
    size = (round((hi_x - lo_x + 2 * pad) * k), round((hi_y - lo_y + 2 * pad) * k))

    def px(ring):
        return [((x - lo_x + pad) * k, (hi_y + pad - y) * k) for x, y in ring.coords]

    mask = Image.new("L", size, 0)
    draw = ImageDraw.Draw(mask)
    draw.polygon(px(shape.exterior), fill=255)
    for ring in shape.interiors:
        draw.polygon(px(ring), fill=0)
    mask = mask.resize((size[0] // ss, size[1] // ss), Image.Resampling.BOX)
    a = np.asarray(mask.filter(ImageFilter.GaussianBlur(0.8)))[..., None] / 255.0
    light = np.linspace(0.85, 1.0, a.shape[1])[None, :, None]
    img = ((1 - a) * np.array([225, 222, 215]) + a * np.array(part)) * light
    img = img + np.random.default_rng(seed).normal(0, noise, img.shape)
    Image.fromarray(img.clip(0, 255).astype(np.uint8)).save(path)
    return path


@pytest.mark.parametrize("turn", [0.0, 4.0, -7.0])
def test_outline_is_within_a_cell_and_the_scale_within_a_percent(tmp_path, turn):
    got = outline_from_photo(photo(tmp_path / "p.png", turn=turn), 120.0)
    assert got.rotation_deg == pytest.approx(-turn, abs=0.3)
    assert got.mm_per_px == pytest.approx(1 / 5.0, rel=0.01)
    assert got.size_mm == pytest.approx((120.0, 80.0), rel=0.01)
    assert got.polygon.area == pytest.approx(TRUTH.area, rel=0.02)
    assert len(got.polygon.interiors) == 3
    # both ways: no point of either boundary is a cell away from the other
    assert got.polygon.boundary.hausdorff_distance(TRUTH.boundary) < H


def test_known_pixels_set_the_scale(tmp_path):
    path = photo(tmp_path / "p.png", turn=0.0)
    got = outline_from_photo(path, 30.0, known_px=((100, 100), (250, 100)))  # 150 px at 5 px/mm
    assert got.size_mm == pytest.approx((120.0, 80.0), rel=0.01)


def test_light_part_on_a_dark_background(tmp_path):
    path = photo(tmp_path / "p.png")
    Image.fromarray(255 - np.asarray(Image.open(path))).save(path)
    got = outline_from_photo(path, 120.0)
    assert got.polygon.boundary.hausdorff_distance(TRUTH.boundary) < H


def test_a_photo_without_a_clear_part_is_refused(tmp_path):
    with pytest.raises(PhotoError, match="no clear part"):  # background and noise only
        outline_from_photo(photo(tmp_path / "a.png", part=(225, 222, 215)), 120.0)


def test_a_cut_off_part_and_two_parts_are_refused(tmp_path):
    whole = Image.open(photo(tmp_path / "a.png"))
    whole.crop((0, 0, whole.width // 2, whole.height)).save(tmp_path / "cut.png")
    with pytest.raises(PhotoError, match="edge of the photo"):
        outline_from_photo(tmp_path / "cut.png", 120.0)
    two = Image.new("RGB", (2 * whole.width, whole.height))
    two.paste(whole, (0, 0))
    two.paste(whole, (whole.width, 0))
    two.save(tmp_path / "two.png")
    with pytest.raises(PhotoError):
        outline_from_photo(tmp_path / "two.png", 120.0)


def test_a_file_that_is_no_photo_and_a_bad_length_are_refused(tmp_path):
    (tmp_path / "x.png").write_text("not an image")
    with pytest.raises(PhotoError, match="cannot read"):
        outline_from_photo(tmp_path / "x.png", 120.0)
    with pytest.raises(PhotoError, match="positive"):
        outline_from_photo(photo(tmp_path / "p.png"), 0.0)


def test_a_16_bit_photo_reads_like_an_8_bit_one(tmp_path):
    grey = np.asarray(Image.open(photo(tmp_path / "p.png")).convert("L"))
    Image.fromarray(grey.astype(np.uint16) * 257).save(tmp_path / "deep.png")
    with Image.open(tmp_path / "deep.png") as im:
        assert im.mode.startswith("I")
    got = outline_from_photo(tmp_path / "deep.png", 120.0)
    assert got.polygon.boundary.hausdorff_distance(TRUTH.boundary) < H


def test_a_huge_photo_is_refused_before_it_is_decoded(tmp_path, monkeypatch):
    Image.new("1", (10000, 9000)).save(tmp_path / "huge.png")  # 90 million pixels in a small file

    def decode(*_args, **_kwargs):
        raise AssertionError("decoded")

    monkeypatch.setattr("PIL.ImageFile.ImageFile.load", decode)
    with pytest.raises(PhotoError, match="limit of 80 million"):
        outline_from_photo(tmp_path / "huge.png", 120.0)
