"""The outline of a flat part from a top-down photo on a plain background, in mm.

The background colour is a smooth surface (a plane fitted to the photo's border, then a quartic
fitted to all the background found, so a lighting gradient or a soft flash spot is allowed).
Pixels far from it for the background's own spread are the part, split at half the part's distance
and cleaned by morphology; the largest component counts. Its contours are
simplified, turned so that the part's own bounding box is aligned with the axes (the photo may be
slightly rotated) and scaled by one known length. The camera is taken to look straight down:
perspective is not corrected.

The outline is in mm with its bounding box's low corner at the origin, x to the right and y up
as in the photo.
"""

from __future__ import annotations

import warnings
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps
from scipy import ndimage
from shapely import affinity
from shapely.geometry import Polygon
from skimage import color, measure, morphology, segmentation

MAX_PIXELS = 80_000_000  # refused before decoding: a small file can unpack to gigabytes
MAX_SIDE_PX = 2000  # larger photos are scaled down: half a pixel is then 0.03 % of a side
BORDER = 0.02  # width of the border strip the background is first fitted to, of the shorter side
MIN_SPREAD = 0.7  # CIELAB: the background spread assumed at least, per channel
CLEAR = 4.0  # spreads away from the background from which a pixel can belong to the part
SKEW_TIE = 0.03  # bounding boxes within this share of the smallest are ties; least turn wins


class PhotoError(ValueError):
    """The photo does not show one clear part, or the given length cannot scale it."""


@dataclass(frozen=True)
class Outline:
    polygon: Polygon  # mm, holes kept
    mm_per_px: float  # in the pixels of the original photo
    rotation_deg: float  # the turn that aligned the part with the axes (counter-clockwise)
    pixels: Polygon  # the same outline in the original photo's pixels (x right, y down)

    @property
    def size_mm(self) -> tuple[float, float]:
        lo_x, lo_y, hi_x, hi_y = self.polygon.bounds
        return hi_x - lo_x, hi_y - lo_y


def _open_photo(path: str | Path) -> Image.Image:
    """The photo as upright 8-bit RGB (transparent pixels white); PhotoError if it cannot be read
    or has more than `MAX_PIXELS` pixels, which is checked before any pixel is decoded."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)  # our limit is lower
            im = Image.open(path)
        with im:
            if im.width * im.height > MAX_PIXELS:
                raise PhotoError(
                    f"the photo has {im.width} x {im.height} pixels, more than the "
                    f"limit of {MAX_PIXELS / 1e6:.0f} million; scale it down"
                )
            image = ImageOps.exif_transpose(im)
            if image.mode.startswith("I"):  # 16-bit grey: `convert` would clip it to white
                grey = np.asarray(image).astype(np.float64)
                if grey.min() < 0 or grey.max() > 65535:
                    raise PhotoError(f"{path} has more than 16 bits per pixel; save it as 8-bit")
                image = Image.fromarray((grey / 257.0).round().astype(np.uint8))
            elif image.mode == "F":
                raise PhotoError(f"{path} holds floating-point pixels; save it as 8-bit")
            image = image.convert("RGBA")
    except (OSError, SyntaxError, Image.DecompressionBombError) as err:
        raise PhotoError(f"cannot read {path} as a photo ({err})") from None
    return Image.alpha_composite(Image.new("RGBA", image.size, "white"), image).convert("RGB")


def _background_distance(rgb: np.ndarray) -> np.ndarray:
    """(H, W) distance of every pixel from the background surface, in units of the background's
    own spread per CIELAB channel (at least `MIN_SPREAD`), so that a faint but steady difference
    in colour counts as much as a strong one in lightness under uneven light."""
    lab = color.rgb2lab(rgb)
    lab = np.stack([ndimage.gaussian_filter(lab[..., c], 1.5) for c in range(3)], axis=-1)
    height, width = lab.shape[:2]
    y, x = np.mgrid[0:height, 0:width]
    x, y = 2.0 * x / width - 1.0, 2.0 * y / height - 1.0
    quartic = np.stack([x**i * y**j for i in range(5) for j in range(5 - i)], axis=-1)
    plane = np.stack([np.ones(x.shape), x, y], axis=-1)
    strip = max(2, round(BORDER * min(height, width)))
    border = np.ones((height, width), dtype=bool)
    border[strip:-strip, strip:-strip] = False
    sample = np.zeros((height, width), dtype=bool)
    sample[::3, ::3] = True

    def distance(terms: np.ndarray, keep: np.ndarray) -> np.ndarray:
        coef, *_ = np.linalg.lstsq(terms[keep], lab[keep], rcond=None)
        off = lab - terms @ coef
        spread = 1.4826 * np.median(np.abs(off[keep]), axis=0)
        return np.linalg.norm(off / np.maximum(spread, MIN_SPREAD), axis=-1)

    dist = distance(plane, border)
    dist = distance(plane, border & (dist < CLEAR))
    for _ in range(8):  # grow from the border to all the background seen so far
        ground = (dist < CLEAR) & sample
        if ground.sum() < 200:
            break
        dist = distance(quartic, ground)
    return dist


def _part_mask(rgb: np.ndarray) -> np.ndarray:
    """(H, W) bool mask of the one part in the photo; PhotoError when none is clear."""
    dist = _background_distance(rgb)
    rough = ndimage.binary_opening(dist > CLEAR, iterations=2)
    if not rough.any():
        raise PhotoError("no clear part in the photo: nothing differs from the background; use "
                         "a plain background of another colour than the part")  # fmt: skip
    # a blurred edge lies where the distance is half the part's own (its fainter areas')
    mask = dist > max(CLEAR, 0.5 * float(np.percentile(dist[rough], 25)))
    n = max(1, round(min(mask.shape) / 400))
    disk = morphology.disk(n)
    # padded, so that a part cut off by the photo's edge still reaches it afterwards
    wide = np.pad(mask, 2 * n, mode="edge")
    wide = ndimage.binary_opening(ndimage.binary_closing(wide, disk), disk)
    mask = wide[2 * n : -2 * n, 2 * n : -2 * n]
    labels, n = ndimage.label(mask)
    if n == 0:
        raise PhotoError("no clear part in the photo: only specks differ from the background")
    sizes = np.bincount(labels.ravel())[1:]
    main = int(np.argmax(sizes)) + 1
    share = sizes[main - 1] / mask.size
    if share < 0.005:
        raise PhotoError(f"no clear part in the photo: the largest shape covers {share:.2%} of it")
    if n > 1 and np.sort(sizes)[-2] > 0.25 * sizes[main - 1]:
        raise PhotoError("more than one part in the photo; crop it to one")
    part = labels == main
    if part[0].any() or part[-1].any() or part[:, 0].any() or part[:, -1].any():
        raise PhotoError("the part touches the edge of the photo; show all of it with some "
                         "background around")  # fmt: skip
    return _snapped(part, rgb)


def _snapped(part: np.ndarray, rgb: np.ndarray) -> np.ndarray:
    """The mask with its boundary moved to the nearest strong edge of the photo (a watershed of
    the gradient from inside and outside), which leaves out a soft shadow beside the part and
    completes a hole found only in part. An opening without an edge around it is a glint."""
    lab = color.rgb2lab(rgb)
    slopes = [ndimage.gaussian_gradient_magnitude(lab[..., c], 2.0) for c in range(3)]
    slope = np.linalg.norm(slopes, axis=0)
    reach = max(2.0, 0.012 * min(part.shape))
    filled = ndimage.binary_fill_holes(part)
    inside = ndimage.distance_transform_edt(filled) > reach
    outside = ndimage.distance_transform_edt(~filled) > 0.3 * reach
    if not inside.any():
        return part

    def split(ours: np.ndarray, others: np.ndarray, box=np.s_[:, :]) -> np.ndarray:
        markers = np.where(ours, 1, np.where(others, 2, 0))
        return segmentation.watershed(slope[box], markers) == 1

    def edge(region: np.ndarray, box=np.s_[:, :]) -> float:
        rim = ndimage.binary_dilation(region, iterations=2) & ~ndimage.binary_erosion(
            region, iterations=2
        )
        return float(np.median(slope[box][rim]))

    whole = ndimage.binary_opening(split(inside, outside), morphology.disk(1))
    labels, _ = ndimage.label(whole)
    whole = ndimage.binary_fill_holes(labels == int(np.argmax(np.bincount(labels.ravel())[1:])) + 1)
    least = 0.5 * edge(whole)
    rim = ndimage.binary_dilation(~whole, iterations=3)
    result = whole.copy()
    seeds, _ = ndimage.label(filled & ~part)
    margin = round(6 * reach)
    for i, at in enumerate(ndimage.find_objects(seeds), start=1):
        box = tuple(slice(max(0, a.start - margin), a.stop + margin) for a in at)
        seed = seeds[box] == i
        far = ndimage.distance_transform_edt(~seed) > 3.0 * reach
        opening = ndimage.binary_opening(split(seed, far, box), morphology.disk(1))
        if opening.any() and not (opening & rim[box]).any() and edge(opening, box) >= least:
            result[box] &= ~opening
    return result


def _polygon(mask: np.ndarray, min_hole_px: float, tolerance_px: float) -> Polygon:
    """The mask's outer contour minus its holes, simplified, in pixel-centre coordinates."""
    soft = ndimage.gaussian_filter(np.pad(mask, 2).astype(np.float64), 0.7)
    rings = [c[:, ::-1] - 2.0 for c in measure.find_contours(soft, 0.5) if len(c) > 3]
    shapes = sorted((Polygon(r) for r in rings), key=lambda p: -p.area)
    if not shapes:
        raise PhotoError("no clear part in the photo: it has no outline")
    holes = [p.exterior.coords for p in shapes[1:] if p.area >= min_hole_px]
    poly = Polygon(shapes[0].exterior.coords, holes).buffer(0).simplify(tolerance_px)
    if poly.geom_type != "Polygon":  # a neck of zero width: keep the body
        poly = max(poly.geoms, key=lambda p: p.area)
    return poly


def _skew_deg(poly: Polygon) -> float:
    """The turn in (-45, 45] degrees that gives the smallest axis-aligned bounding box; of boxes
    about as small (`SKEW_TIE`), the least turn."""
    pts = np.asarray(poly.convex_hull.exterior.coords)
    deg = np.arange(-45.0, 45.0, 0.05)
    c, s = np.cos(np.radians(deg)), np.sin(np.radians(deg))
    x = np.outer(c, pts[:, 0]) - np.outer(s, pts[:, 1])
    y = np.outer(s, pts[:, 0]) + np.outer(c, pts[:, 1])
    area = np.ptp(x, axis=1) * np.ptp(y, axis=1)
    minima = (area <= np.roll(area, 1)) & (area <= np.roll(area, -1))
    good = deg[minima & (area <= (1.0 + SKEW_TIE) * area.min())]
    return float(good[np.argmin(np.abs(good))])


def outline_from_photo(
    path: str | Path,
    known_mm: float,
    *,
    known_px: tuple[tuple[float, float], tuple[float, float]] | None = None,
    min_hole_mm: float = 1.5,
) -> Outline:
    """The part in the photo as a polygon with holes, in mm.

    `known_mm` is the real length of the longest side of the part's bounding box, or with
    `known_px` the real distance between those two (x, y) pixels of the photo. Holes of an area
    under a disc `min_hole_mm` across are filled (specks and glints)."""
    if not (np.isfinite(known_mm) and known_mm > 0):
        raise PhotoError(f"the known length must be positive, got {known_mm}")
    image = _open_photo(path)
    shrink = min(1.0, MAX_SIDE_PX / max(image.size))
    if min(image.size) * shrink < 50:
        raise PhotoError(f"the photo is too small ({image.size[0]} x {image.size[1]} pixels)")
    if shrink < 1.0:
        image = image.resize([round(s * shrink) for s in image.size], Image.Resampling.LANCZOS)
    mask = _part_mask(np.asarray(image))
    raw = _polygon(mask, 0.0, 0.0)
    # y up, then turned
    turn = _skew_deg(affinity.scale(raw, 1.0, -1.0, origin=(0, 0)))
    upright = affinity.rotate(affinity.scale(raw, 1.0, -1.0, origin=(0, 0)), turn, origin=(0, 0))
    lo_x, lo_y, hi_x, hi_y = upright.bounds
    if known_px is None:
        length_px = max(hi_x - lo_x, hi_y - lo_y)
    else:
        length_px = float(np.hypot(*np.subtract(*np.asarray(known_px, dtype=float)))) * shrink
        if not length_px > 1.0:
            raise PhotoError("the two known pixels are the same point")
    scale = known_mm / length_px  # mm per working pixel
    simple = _polygon(mask, np.pi / 4 * (min_hole_mm / scale) ** 2, 0.75)
    full = affinity.rotate(affinity.scale(simple, 1.0, -1.0, origin=(0, 0)), turn, origin=(0, 0))
    full = affinity.scale(affinity.translate(full, -lo_x, -lo_y), scale, scale, origin=(0, 0))
    full = affinity.translate(full, -full.bounds[0], -full.bounds[1])
    pixels = affinity.affine_transform(  # pixel centres of the working image -> original pixels
        simple, [1 / shrink, 0, 0, 1 / shrink, 0.5 / shrink - 0.5, 0.5 / shrink - 0.5]
    )
    return Outline(full, scale * shrink, turn, pixels)


def draw_outline(photo: str | Path, outline: Outline, path: str | Path) -> None:
    """The photo with the found outline and holes drawn on it, as a PNG: what a person checks."""
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    image = _open_photo(photo)
    fig = Figure(figsize=(8, 8 * image.height / image.width + 0.6), dpi=150)
    FigureCanvasAgg(fig)
    ax = fig.add_subplot()
    ax.imshow(image)
    for ring in (outline.pixels.exterior, *outline.pixels.interiors):
        ax.plot(*np.asarray(ring.coords).T, color="#e4002b", linewidth=1.5)
    ax.set_axis_off()
    w, h = outline.size_mm
    ax.set_title(f"outline {w:.1f} x {h:.1f} mm, {len(outline.polygon.interiors)} hole(s)")
    fig.tight_layout()
    fig.savefig(path)
