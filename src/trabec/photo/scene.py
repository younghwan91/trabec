"""A photographed part's outline and an agent's loads -> a scene that upgrades the part.

The outline extruded to the part's thickness is the scene's mesh source and its `reference`. The
design space is the outline's bounding box plus a margin in plan, at the part's own thickness:
inside the outline alone the reference would fill the whole design space, so at equal mass there
would be nothing to move; and the part may not grow thicker, since it has to fit where the old
one sat. Round holes stay clear; the ring around one is solid only when a support, load or mass
sits on it, since a solid ring nothing holds can be left floating. Every notch of the plan (a jaw, a
slot open to the side) gets a named region too, and the agent says which must stay clear.

The agent (`trabec.agent.draft.draft_scene`) drafts on a stand-in: the same grid and the same
named regions with a plain box for the part, since it cannot write a mesh. Of its answer the
physics, material, supports, loads, cases, objective and the regions it keeps as measured (a whole
jaw, a mounting end) are kept; geometry, reference, the mass
limit and every region named here are this module's. In the stand-in the notches are cut from the
box, in the scene the part's own cells are cut from the notches, so the measured part always wins.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import torch
import trimesh
import yaml
from scipy import ndimage
from shapely import maximum_inscribed_circle
from shapely.geometry import Point, Polygon

from trabec.photo.outline import Outline, PhotoError
from trabec.problem.loads import nodes_of
from trabec.problem.reference import design_volume_fraction
from trabec.problem.scene import SceneBuild, SceneError, build_scene
from trabec.problem.scene_schema import SCHEMA

MESH_NAME = "reference.stl"
ROUND = 0.85  # a hole whose area is at least this share of its enclosing circle's is round
END = 0.1  # the end regions cover this share of the part's length or width
NOTCH = 0.01  # a notch counts from this share of the outline's convex hull
PLAN_CELLS = 64  # default resolution: about this many cells along the part's longest side


class DraftRefused(PhotoError):
    """The draft does not fit the measured part; the agent may correct it."""


@dataclass(frozen=True)
class Layout:
    """The part on its grid: what both the stand-in and the final scene share."""

    outline: Outline
    thickness_mm: float
    h_mm: float
    margin_mm: float
    regions: dict[str, dict]
    text: tuple[str, ...]  # one line per region the agent may name
    holes: tuple[str, ...]  # keep_out
    lands: tuple[str, ...]  # the rings of the holes, solid when used
    notches: tuple[str, ...]  # keep_out if the agent says so
    windows: int  # openings that are not round: left to the optimiser

    @property
    def envelope(self) -> tuple[list[float], list[float]]:
        w, d = self.outline.size_mm
        m, h = self.margin_mm, self.h_mm
        # whole cells: the box grows on its high sides to the next multiple of h
        hi = [round(math.ceil((s + 2 * m) / h - 1e-6) * h - m, 6) for s in (w, d)]
        return [-m, -m, 0.0], [*hi, self.thickness_mm]


def _hole_circle(ring) -> tuple[float, float, float] | None:
    """(x, y, r) of a round hole (r from its area), or None."""
    hole = Polygon(ring)
    r = math.sqrt(hole.area / math.pi)
    c = hole.centroid
    reach = max(math.hypot(x - c.x, y - c.y) for x, y in ring.coords)
    return (c.x, c.y, r) if r * r / (reach * reach) >= ROUND else None


def _notches(poly: Polygon) -> list[tuple[Point, tuple[float, float], float]]:
    """(centre, unit direction out of the part, radius) of the largest disc in every notch: a
    pocket between the outline and its convex hull, open through its side on the hull."""
    hull = poly.convex_hull
    pockets = hull.difference(Polygon(poly.exterior))
    found = []
    for pocket in getattr(pockets, "geoms", [pockets]):
        if pocket.geom_type != "Polygon" or pocket.area < NOTCH * hull.area:
            continue
        spoke = maximum_inscribed_circle(pocket)
        centre, r = Point(spoke.coords[0]), spoke.length
        ends = list(pocket.exterior.coords)
        a, b = max(  # the pocket's side on the hull
            ((p, q) for p, q in zip(ends, ends[1:], strict=False)
             if hull.exterior.distance(Point((p[0] + q[0]) / 2, (p[1] + q[1]) / 2)) < 1e-6),
            key=lambda e: math.dist(*e), default=(None, None),
        )  # fmt: skip
        if a is None:
            continue
        out = ((b[1] - a[1]) / math.dist(a, b), (a[0] - b[0]) / math.dist(a, b))
        if (a[0] - centre.x) * out[0] + (a[1] - centre.y) * out[1] < 0:
            out = (-out[0], -out[1])
        found.append((centre, out, r))
    return sorted(found, key=lambda n: (n[0].y, n[0].x))


def part_layout(
    outline: Outline, thickness_mm: float, h_mm: float | None = None, margin_mm: float | None = None
) -> Layout:
    """The grid and the named regions of an outlined part. `h_mm` (default: about `PLAN_CELLS`
    cells along the part, finer if a round hole needs it) is rounded so that a whole number of
    layers, at least two, makes the thickness; `margin_mm` (default a tenth of the longest side)
    is rounded to whole cells."""
    if not (math.isfinite(thickness_mm) and thickness_mm > 0):
        raise PhotoError(f"the thickness must be positive, got {thickness_mm}")
    w, d = outline.size_mm
    longest = max(w, d)
    circles = [_hole_circle(ring) for ring in outline.polygon.interiors]
    rounds = sorted((c for c in circles if c is not None), key=lambda c: (c[0], c[1]))
    want = h_mm
    if want is None:
        want = min([longest / PLAN_CELLS, *(1.3 * r for _, _, r in rounds)])
    if not (math.isfinite(want) and want > 0):
        raise PhotoError(f"the cell size must be positive, got {want}")
    h = thickness_mm / max(2, round(thickness_mm / want))
    margin = round(max(1, round((0.1 * longest if margin_mm is None else margin_mm) / h)) * h, 6)
    small = [r for _, _, r in rounds if r < h / math.sqrt(2)]
    if small:
        raise PhotoError(
            f"a round hole {2 * min(small):.2f} mm across is lost on {h:.3g} mm cells; use "
            f"--h {math.sqrt(2) * min(small):.2g} or less"
        )

    mid = thickness_mm / 2
    regions: dict[str, dict] = {}
    text: list[str] = []
    holes = [f"hole_{i}" for i in range(1, len(rounds) + 1)]
    for name, (x, y, r) in zip(holes, rounds, strict=True):
        regions[name] = {"cylinder": {"axis": "z", "centre_mm": [round(x, 3), round(y, 3), mid],
                                      "r_mm": round(r, 3)}}  # fmt: skip
    regions["part"] = {"difference": ["source", *holes]} if holes else {
        "box": {"min_mm": [0.0, 0.0, 0.0], "max_mm": [round(w, 3), round(d, 3), thickness_mm]}
    }  # fmt: skip
    if not holes:  # `source` itself cannot be renamed, so cut it with its own box
        regions["part_box"] = regions.pop("part")
        regions["part"] = {"intersection": ["source", "part_box"]}
    lands = []
    for name, (x, y, r) in zip(holes, rounds, strict=True):
        land, disc = name.replace("hole", "land"), name.replace("hole", "disc")
        ring = max(2.0 * h, 0.5 * r)
        regions[disc] = {"cylinder": {"axis": "z", "centre_mm": [round(x, 3), round(y, 3), mid],
                                      "r_mm": round(r + ring, 3)}}  # fmt: skip
        regions[land] = {"intersection": ["part", disc]}
        lands.append(land)
        text.append(f"{land}: ring around round hole {name}, centre ({x:.1f}, {y:.1f}) mm, "
                    f"hole diameter {2 * r:.1f} mm")  # fmt: skip
    ends = {
        "end_x_low": ([0, 0], [END * w, d], "left end of the part (low x)"),
        "end_x_high": ([(1 - END) * w, 0], [w, d], "right end of the part (high x)"),
        "end_y_low": ([0, 0], [w, END * d], "lower end of the part (low y)"),
        "end_y_high": ([0, (1 - END) * d], [w, d], "upper end of the part (high y)"),
    }
    for name, (lo, hi, what) in ends.items():
        regions[f"{name}_box"] = {"box": {"min_mm": [*(round(float(v), 3) for v in lo), 0.0],
                                          "max_mm": [*(round(float(v), 3) for v in hi),
                                                     thickness_mm]}}  # fmt: skip
        regions[name] = {"intersection": ["part", f"{name}_box"]}
        text.append(f"{name}: {what}, a tenth of its {'width' if '_x_' in name else 'height'}")
    notches = []
    for i, (c, out, r) in enumerate(_notches(outline.polygon), start=1):
        if r < 1.5 * h:
            continue
        reach = longest + margin  # past the grid: the way in stays clear as well
        regions[f"notch_{i}_way"] = {"slot": {
            "axis": "z", "a_mm": [round(c.x, 3), round(c.y, 3), mid],
            "b_mm": [round(c.x + reach * out[0], 3), round(c.y + reach * out[1], 3), mid],
            "r_mm": round(r, 3)}}  # fmt: skip
        regions[f"notch_{i}"] = {"difference": [f"notch_{i}_way", "part"]}
        notches.append(f"notch_{i}")
        text.append(f"notch_{i}: an opening in the part's side {2 * r:.1f} mm wide, centre "
                    f"({c.x:.1f}, {c.y:.1f}) mm, "
                    f"open towards ({out[0]:+.2f}, {out[1]:+.2f})")  # fmt: skip
    windows = len(circles) - len(rounds)
    return Layout(outline, float(thickness_mm), h, margin, regions, tuple(text), tuple(holes),
                  tuple(lands), tuple(notches), windows)  # fmt: skip


def _geometry(layout: Layout, source: dict) -> dict:
    lo, hi = layout.envelope
    return {"source": source, "envelope": {"box": {"min_mm": lo, "max_mm": hi}},
            "h_mm": layout.h_mm}  # fmt: skip


def agent_brief(description: str, layout: Layout) -> str:
    """The description for the drafting agent: the owner's words, then the measured part and the
    geometry and regions blocks it must copy."""
    w, d = layout.outline.size_mm
    t = layout.thickness_mm
    box = {"kind": "box", "min_mm": [0.0, 0.0, 0.0], "max_mm": [round(w, 3), round(d, 3), t]}
    # the box fills the notches, so here they are cut from it instead of the other way round
    ways = [f"{n}_way" for n in layout.notches]
    regions = dict(layout.regions)
    if ways:
        whole = regions.pop("part")
        regions = {"whole": whole, "part": {"difference": ["whole", *ways]}, **regions}
        regions |= {n: json.loads(json.dumps(regions[way])) for n, way in
                    zip(layout.notches, ways, strict=True)}  # fmt: skip
    blocks = {
        "geometry": _geometry(layout, box),
        "regions": regions,
        "roles": {"keep_solid": [], "keep_out": list(layout.holes)},
    }
    places = "\n".join(f"- {t}" for t in layout.text if not t.startswith("notch_"))
    openings = "\n".join(f"- {t}" for t in layout.text if t.startswith("notch_")) or "- (none)"
    words = description.strip() or "(no description given: judge the part's use from its photo)"
    return f"""{words}

The part already exists and was measured from the photo: {w:.1f} x {d:.1f} mm in plan, {t:g} mm
thick. The photo was turned {layout.outline.rotation_deg:.0f} degrees counter-clockwise to align it:
x runs right and y up in the turned photo, z out of it. The geometry is fixed. Copy these three
blocks into the scene as they are (the box stands in for the measured shape, which is put back
afterwards, so do not refine it; the cell sizes are right as they are):

{yaml.safe_dump(blocks, sort_keys=False, width=100)}
You choose the physics, material, supports, loads, cases and objective only. Every support and
load must name one of these regions, and each region they name must also be in keep_solid:
{places}
Do not support and load the same region. A ring around a hole that no support or load uses must not
be in keep_solid.

Everything not in keep_solid may be removed or moved. So also keep every working end of the part
exactly as measured: for each jaw, mounting end or seat add two regions,
  <name>_box: {{box: {{min_mm: [...], max_mm: [...]}}}}  (z from 0 to {t:g})
  <name>: {{intersection: [part, <name>_box]}}
and put <name> in keep_solid. Take the whole working end, not only its tips: from the tips to at
least half the opening's width behind the bottom of the opening, where the end joins the rest of
the part. Leave the material between the
working ends free. Each kept region must contain a region that a support or load uses.

These openings may be filled with material unless they
are in keep_out; add the ones the part's use needs open (what it grips, holds or lets through):
{openings}
For the constraint write volume_fraction: 0.5; it is replaced by the existing part's own mass.
List every value you chose, and why an opening stays clear, in provenance.assumed.
"""


def reference_mesh(outline: Outline, thickness_mm: float) -> trimesh.Trimesh:
    """The outline extruded from z = 0 to the thickness: a closed mesh in mm."""
    mesh = trimesh.creation.extrude_polygon(outline.polygon, thickness_mm, engine="earcut")
    if not mesh.is_watertight:
        raise PhotoError("the outline does not extrude to a closed solid; try a cleaner photo")
    return mesh


def _used_regions(raw: dict) -> list[str]:
    """Every region a support, a load or a lumped mass names, in file order."""
    names = [s.get("region") for s in raw["supports"]]
    for load in raw["loads"].values():
        names += [load.get("region"), *(p.get("region") for p in load.get("parts", []))]
    names += [m.get("region") for m in raw.get("inertia_relief", {}).get("masses", [])]
    return list(dict.fromkeys(n for n in names if n is not None))


def _require_inside_part(build: SceneBuild, used: list[str]) -> None:
    """DraftRefused when a region that is kept, supported, loaded or carries a mass leaves the
    measured part: it becomes solid, so the existing design would gain material it does not have."""
    part = build.regions["part"]
    for name in used:
        region = build.regions[name]
        ours, theirs = (part.nodes, region.nodes) if region.nodes_only else (
            part.cells, region.cells)  # fmt: skip
        if outside := int((theirs & ~ours).sum()):
            what = "nodes" if region.nodes_only else "cells"
            raise DraftRefused(
                f"region {name!r} is kept solid or carries a support, load or mass, but {outside} "
                f"of its {int(theirs.sum())} {what} lie outside the measured part; use one of the "
                "listed regions, or intersect yours with 'part'"
            )


def _require_held(build: SceneBuild, used: list[str]) -> None:
    """DraftRefused when a body of solid cells has no support, load or mass on it: the optimiser
    has no reason to connect it, so it can end up floating."""
    solid = build.problem.domain.solid
    labels, n = ndimage.label(solid.numpy())
    for i in range(1, n + 1):
        body = torch.from_numpy(labels == i)
        nodes = nodes_of(body)
        if any(
            bool((r.nodes & nodes).any() if r.nodes_only else (r.cells & body).any())
            for r in (build.regions[name] for name in used)
        ):
            continue
        kept = [k for k, cells in build.problem.anchors.items() if (cells & body).any()]
        raise DraftRefused(
            f"keep_solid region {', '.join(map(repr, kept))} has a body of {int(body.sum())} cells "
            "with no support or load on it, so it can float free of the design; take it out of "
            "keep_solid, or make it reach a region that a support or load uses"
        )


def _digest(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def write_part_scene(
    draft: dict,
    layout: Layout,
    out: Path,
    *,
    photo: Path,
    description: str,
    known: str,
    assumed: list[str] | None = None,
) -> Path:
    """`out`/scene.yaml and `out`/reference.stl: the drafted conditions on the photographed part.
    `known` says where the scale came from. The scene is built once, so what is written loads."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    reference_mesh(layout.outline, layout.thickness_mm).export(out / MESH_NAME)

    raw = {k: v for k, v in draft.items() if k not in ("confirmation", "reason", "constraint")}
    theirs = {
        k: v for k, v in draft.get("regions", {}).items() if k not in (*layout.regions, "whole")
    }
    regions = {**layout.regions, **theirs}
    used = _used_regions(raw)
    kept = draft.get("roles", {}).get("keep_solid", [])
    kept = [kept] if isinstance(kept, str) else list(kept)
    # a ring nothing uses is left out: inside a larger kept region it is solid anyway
    solid = [n for n in dict.fromkeys(kept) if n not in layout.lands or n in used]
    for name in used:
        spec = regions.get(name, {})
        if name not in solid and name not in ("source", "envelope") and "shared_nodes" not in spec:
            solid.append(name)
    asked = draft.get("roles", {}).get("keep_out", [])
    asked = [asked] if isinstance(asked, str) else asked
    clear = [n for n in layout.notches if n in asked]
    dropped = [n for n in asked if n not in (*layout.holes, *layout.notches)]
    fixed = {"source", "envelope", "part", "whole", *layout.holes, *layout.notches}
    clash = sorted({*used, *solid} & fixed)
    if clash:
        raise DraftRefused(
            f"the draft loads, supports or keeps {', '.join(clash)}; it must "
            "name a land, an end of the part or a region of its own inside it"
        )
    raw |= {
        "schema": SCHEMA,
        "geometry": _geometry(layout, {"kind": "mesh", "path": MESH_NAME, "unit": "mm"}),
        "regions": regions,
        "roles": {"keep_solid": solid, "keep_out": [*layout.holes, *clear]},
        "reference": "part",
        "constraint": {"volume_fraction": 0.5},
    }
    w, d = layout.outline.size_mm
    mine = [
        f"scale: {known} ({layout.outline.mm_per_px:.4g} mm per pixel), camera straight above, "
        "no perspective correction",
        f"part {w:.1f} x {d:.1f} x {layout.thickness_mm:g} mm; the thickness is not in the photo",
        *(assumed or []),
        f"design space: the part's bounding box plus {layout.margin_mm:g} mm in plan, at the "
        "part's own thickness",
        f"{len(layout.holes)} round hole(s) stay clear; solid rings only where a support, load or "
        f"mass sits: {', '.join(n for n in layout.lands if n in solid) or 'none'}; "
        f"{layout.windows} other opening(s) are free to be filled",
        f"openings kept clear: {', '.join(clear) or 'none'}; free to be filled: "
        f"{', '.join(n for n in layout.notches if n not in clear) or 'none'}",
        f"kept solid as measured: {', '.join(solid)}; the rest of the part may change",
        "mass limit: the existing part's own mass",
    ]
    for i, s in enumerate(raw["supports"]):
        mine.append(f"supports[{i}] = {json.dumps(s, ensure_ascii=False)}")
    for name, load in raw["loads"].items():
        mine.append(f"loads.{name} = {json.dumps(load, ensure_ascii=False)}")
    mine.append(f"material = {json.dumps(raw['material'], ensure_ascii=False)}")
    mine += [f"cases.{n} = {json.dumps(c, ensure_ascii=False)}" for n, c in raw["cases"].items()]
    mine.append(f"objective = {json.dumps(raw['objective'], ensure_ascii=False)}")
    for m in raw.get("inertia_relief", {}).get("masses", []):
        mine.append(f"inertia_relief mass = {json.dumps(m, ensure_ascii=False)}")
    if dropped:
        mine.append(f"the draft's own keep-out regions {', '.join(dropped)} were not taken over")
    said = draft.get("provenance", {}).get("assumed") or []
    raw["provenance"] = {
        "author": "agent",
        "said": description.strip() or None,
        "photo": f"{_digest(Path(photo))} {photo}",
        "assumed": mine + [str(a) for a in said],
    }
    try:
        build = build_scene({"name": "from_photo"} | raw, out)
    except SceneError as err:
        raise DraftRefused(str(err)) from None
    _require_inside_part(build, list(dict.fromkeys([*used, *solid])))
    _require_held(build, used)
    problem = build.problem
    fraction = design_volume_fraction(
        problem.reference(problem.settings.volume_fraction), problem.domain
    )
    if not 0.0 < fraction < 1.0:
        raise PhotoError(f"the part fills {fraction:.0%} of the design space; nothing to improve")
    raw["constraint"] = {"volume_fraction": round(fraction, 6)}
    path = out / "scene.yaml"
    path.write_text(yaml.safe_dump(raw, sort_keys=False, allow_unicode=True, width=100))
    return path


def scene_from_photo(
    photo: Path,
    layout: Layout,
    out: Path,
    *,
    description: str = "",
    known: str,
    assumed: list[str] | None = None,
    draft: Callable | None = None,
    max_attempts: int = 3,
) -> tuple[Path, object]:
    """(scene file, the agent's `DraftResult`): the agent drafts loads and supports from the photo
    and the description on the stand-in, and they are put on the measured part.
    A draft that does not fit the part goes back to the agent, up to `max_attempts` times."""
    if draft is None:
        from trabec.agent.draft import draft_scene as draft
    first = brief = agent_brief(description, layout)
    for attempt in range(1, max_attempts + 1):
        got = draft(brief, Path(photo))
        try:
            path = write_part_scene(
                yaml.safe_load(got.yaml_text),
                layout,
                out,
                photo=Path(photo),
                description=description,
                known=known,
                assumed=assumed,
            )
            return path, got
        except DraftRefused as err:
            if attempt == max_attempts:
                raise DraftRefused(f"no usable draft after {attempt} attempts: {err}") from None
            brief = f"{first}\nYour previous scene was refused on the measured part: {err}\n"
    raise ValueError(f"max_attempts must be at least 1, got {max_attempts}")


__all__ = ["Layout", "agent_brief", "part_layout", "reference_mesh", "scene_from_photo",
           "write_part_scene"]  # fmt: skip
