"""What the studio's form can do beyond the research editor's: a part of the reader's own.

`form_from_scene` and `apply_form` are those of `editor/form.py` with five more keys (`MORE`):

    "areas":    {"area<n>": {"face": "+z" | null, "min_mm": [x, y, z], "max_mm": [x, y, z]}}
    "cases":    {<name>: {"mean": {<load>: factor}, "weight": w}}    the cases that do not swing
    "material": {"E0", "nu", "k0", "alpha", "density_g_cm3": number | null}
    "size_mm":  [x, y, z] of a plain box, null for every other part
    "scale":    of an STL, null for every other part

A key that is left out stays as the start has it. The new keys go into the start first; the rest of
the form is then applied to that by `form.apply_form`, so its rules hold for all of it.

An area with a `face` (box parts only) is a patch of that outer face; its extent across the face is
the part's own. Any other area is the part's cells inside its box, so a load there never adds
material outside the part. In the scene it is two regions, of which the form shows one.
"""

from __future__ import annotations

import copy
import re

from ..editor import form as base
from ..editor.form import FACES, FormError, _clip, _keys, _number, _role_of, _unlisted
from ..editor.words import say
from .grid import bounds_mm

MORE = ("areas", "cases", "material", "size_mm", "scale")
MESH = "part.stl"  # beside every scene of a part opened as an STL
AREA = re.compile(r"area[1-9]\d{0,3}")
HELPER = re.compile(r"area[1-9]\d{0,3}_box")
CASE = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,39}")
MAX_AREAS = MAX_CASES = 40
MAX_MM = 1e5
MAX_FACTOR = MAX_WEIGHT = 1000.0
SCALE = (1e-4, 1e4)
MATERIAL: dict[str, tuple[float, float]] = {  # above the first (nu: from it), up to the second
    "E0": (0.0, 1e7),
    "nu": (0.0, 0.49),
    "k0": (0.0, 1e3),
    "alpha": (0.0, 1e-2),
    "density_g_cm3": (0.0, 50.0),
}
NOTE = "the studio's start values: "
SOURCE = "entered by the person who set the conditions in the studio"
START_CELLS = 8000
THIN_CELLS = 100_000
MAX_CELLS = 200_000  # a run's limit
START_H = (
    0.001,
    0.002,
    0.005,
    0.01,
    0.02,
    0.05,
    0.1,
    0.2,
    0.25,
    0.5,
    *base.H_CHOICES,
    20.0,
    25.0,
    50.0,
    100.0,
    200.0,
    500.0,
    1000.0,
)


# starts


def _start_h(size: list[float], field: str) -> float:
    """A cell size that is quick to run; finer for a part that would be under three cells thin."""

    def first(limit: int) -> float:
        fits = (h for h in START_H if base.grid_cells([[0, 0, 0], size], h) <= limit)
        return next(fits, START_H[-1])

    h = first(START_CELLS)
    if h > min(size) / 3:
        h = min(h, first(THIN_CELLS))
    if h / 2 >= min(size):  # the middle of a cell would lie outside the part
        h = min(h, first(MAX_CELLS))
    if h / 2 >= min(size):
        raise FormError(field, say("part_too_thin", limit=MAX_CELLS))
    return h


def _scene(name: str, source: dict, h: float, regions: dict, at: tuple, axis: str) -> dict:
    """Held at `at[0]` and pushed sideways at `at[1]`, the two ends of the part's longest side
    `axis`: down, or along x when the part stands upright."""
    held, pushed = at
    return {
        "schema": base.SCHEMA,
        "name": name,
        "physics": ["elasticity"],
        "units": dict(base.UNITS["elasticity"]),
        "geometry": {"source": source, "h_mm": h},
        "regions": regions,
        "roles": {"keep_solid": [held, pushed]},
        "supports": [{"region": held, "fix": ["x", "y", "z"]}],
        "loads": {
            "load1": {
                "region": pushed,
                "force_N": [100.0, 0.0, 0.0] if axis == "z" else [0.0, 0.0, -100.0],
            }
        },
        "cases": {"case1": {"mean": {"load1": 1.0}, "weight": 1.0}},
        "objective": {"kind": "robust_compliance", "k": 1.0, "normalise": "uniform"},
        "constraint": {"volume_fraction": 0.3},
        "material": {
            "E0": 1900.0,
            "nu": 0.35,
            "source": "assumed: PETG, E0 within the datasheet values 1655-1939 MPa; isotropic",
        },
        "provenance": {
            "author": "editor",
            "assumed": [f"{NOTE}100 N, volume fraction 0.3, PETG"],
        },
    }


def _size(v: object) -> list[float]:
    if not isinstance(v, list) or len(v) != 3:
        raise FormError("size_mm", say("not_three_numbers"))
    return [_number(x, f"size_mm[{i}]", 0, MAX_MM, lo_open=True) for i, x in enumerate(v)]


def blank(size: object, name: str = "my_part") -> dict:
    """A box of `size` mm, held at one end of its longest side."""
    size = _size(size)
    axis = "xyz"[size.index(max(size))]
    held, pushed = f"face_-{axis}", f"face_+{axis}"
    source = {"kind": "box", "min_mm": [0.0, 0.0, 0.0], "max_mm": size}
    regions = {n: dict(base.FACE_REGIONS[n]) for n in (held, pushed)}
    return _scene(name, source, _start_h(size, "size_mm"), regions, (held, pushed), axis)


def of_stl(name: str, size: list[float]) -> dict:
    """The STL `MESH`, `size` large, held at one end of its longest side."""
    source = {"kind": "mesh", "path": MESH, "unit": "mm"}
    h, k = _start_h(size, "file"), size.index(max(size))
    deep = max(1.5 * h, min(size[k] / 4, 2 * h))  # at least one cell
    near, far = list(size), [0.0, 0.0, 0.0]
    near[k], far[k] = deep, size[k] - deep
    regions = {
        **_regions("area1", {"face": None, "min_mm": [0.0, 0.0, 0.0], "max_mm": near}),
        **_regions("area2", {"face": None, "min_mm": far, "max_mm": list(size)}),
    }
    return _scene(name, source, h, regions, ("area1", "area2"), "xyz"[k])


# reading a scene


def _regions(name: str, area: dict) -> dict:
    box = {f"{name}_box": {"box": {k: list(area[k]) for k in ("min_mm", "max_mm")}}}
    if area["face"]:
        return {**box, name: {"face": area["face"], "within": f"{name}_box"}}
    return {**box, name: {"intersection": [f"{name}_box", "source"]}}


def _areas(raw: dict) -> dict[str, dict]:
    """The regions of a scene that are areas of the form: exactly what `_regions` writes."""
    regions, out = raw.get("regions") or {}, {}
    for name, spec in regions.items():
        if not (isinstance(name, str) and AREA.fullmatch(name) and isinstance(spec, dict)):
            continue
        try:
            box = regions[f"{name}_box"]["box"]
            area = {"face": spec.get("face"), "min_mm": list(box["min_mm"]),
                    "max_mm": list(box["max_mm"])}  # fmt: skip
        except (KeyError, TypeError):
            continue
        if all(regions.get(n) == s for n, s in _regions(name, area).items()):
            out[name] = area
    return out


def _source(raw: dict) -> dict:
    return raw["geometry"]["source"]


def _plain(v: object) -> object:
    """A number that YAML left as text (`2e5`), as the engine reads it; anything else as it is."""
    if not isinstance(v, str):
        return v
    try:
        return float(v)
    except ValueError:
        return v


def _own_cases(raw: dict) -> dict[str, dict]:
    """The cases that do not swing, as the form shows them."""
    return {
        n: {"mean": {k: _plain(x) for k, x in c["mean"].items()}, "weight": _plain(c["weight"])}
        for n, c in raw["cases"].items()
        if "mean" in c
    }


def _box_size(raw: dict) -> list[float]:
    lo, hi = bounds_mm(raw)
    return [b - a for a, b in zip(lo, hi, strict=True)]


def _kind_of(raw: dict) -> str | None:
    geometry = raw.get("geometry")
    source = geometry.get("source") if isinstance(geometry, dict) else None
    return source.get("kind") if isinstance(source, dict) else None


def _plain_box(raw: dict) -> bool:
    """A box whose every region follows its size: areas and whole faces."""
    if _kind_of(raw) != "box" or "envelope" in raw["geometry"]:
        return False
    areas = _areas(raw)
    return (
        all(
            name in areas
            or (name.removesuffix("_box") in areas)
            or (isinstance(spec, dict) and list(spec) == ["face"])
            for name, spec in (raw.get("regions") or {}).items()
        )
        and bounds_mm(raw) is not None
    )


def form_from_scene(raw: dict) -> dict:
    """The studio's form of a scene, JSON-ready."""
    form = base.form_from_scene(raw)
    areas = _areas(raw)
    form["roles"] = {n: r for n, r in form["roles"].items() if not _helps(n, areas)}
    material = raw.get("material") or {}
    return {
        **form,
        "areas": areas,
        "cases": _own_cases(raw),
        "material": {k: _plain(material.get(k)) for k in MATERIAL},
        "size_mm": _box_size(raw) if _plain_box(raw) else None,
        "scale": _plain(_source(raw).get("scale", 1.0)) if _kind_of(raw) == "mesh" else None,
    }


def _helps(name: str, areas: dict) -> bool:
    return bool(HELPER.fullmatch(name)) and name.rsplit("_", 1)[0] in areas


# applying a form


def _corner(v: object, field: str) -> list[float]:
    if not isinstance(v, list) or len(v) != 3:
        raise FormError(field, say("not_three_numbers"))
    return [_number(x, field, -MAX_MM, MAX_MM) for x in v]


def _checked_areas(raw: dict, areas: object) -> dict[str, dict]:
    if not isinstance(areas, dict):
        raise FormError("areas", say("not_an_object"))
    if len(areas) > MAX_AREAS:
        raise FormError("areas", say("too_many", limit=MAX_AREAS))
    bounds, out = bounds_mm(raw) if _kind_of(raw) == "box" else None, {}
    for name, area in areas.items():
        f = f"areas.{_clip(name)}"
        if not AREA.fullmatch(name):
            raise FormError(f, say("bad_area_name"))
        _keys(area, f, ("face", "min_mm", "max_mm"))
        face = area["face"]
        if face is not None and (not isinstance(face, str) or face not in FACES):
            raise FormError(f"{f}.face", say("bad_face"))
        if face is not None and bounds is None:
            raise FormError(f"{f}.face", say("face_needs_box"))
        lo, hi = _corner(area["min_mm"], f"{f}.min_mm"), _corner(area["max_mm"], f"{f}.max_mm")
        if face is not None:  # across the face it is as deep as the part
            k = "xyz".index(face[1])
            lo[k], hi[k] = float(bounds[0][k]), float(bounds[1][k])
        if not all(a < b for a, b in zip(lo, hi, strict=True)):
            raise FormError(f"{f}.max_mm", say("empty_box"))
        if bounds and any(b <= p or a >= q for a, b, p, q in zip(lo, hi, *bounds, strict=True)):
            raise FormError(f, say("area_outside"))
        out[name] = {"face": face, "min_mm": lo, "max_mm": hi}
    return out


def _checked_cases(raw: dict, cases: object, loads: set[str]) -> dict[str, dict]:
    if not isinstance(cases, dict):
        raise FormError("cases", say("not_an_object"))
    own, out = _own_cases(raw), {}
    if len(cases) > max(MAX_CASES, len(own)):
        raise FormError("cases", say("too_many", limit=MAX_CASES))
    for name, case in cases.items():
        f = f"cases.{_clip(name)}"
        old = raw["cases"].get(name)
        if name in own and case == own[name]:
            out[name] = old  # the file's own, whatever it is
            continue
        if old is None and not CASE.fullmatch(name):
            raise FormError(f, say("bad_case_name"))
        if old is not None and "mean" not in old:
            raise FormError(f, say("case_name_taken"))
        _keys(case, f, ("mean", "weight"))
        if not isinstance(case["mean"], dict):
            raise FormError(f"{f}.mean", say("not_an_object"))
        mean = {}
        for load, factor in case["mean"].items():
            if load not in loads:
                raise FormError(f"{f}.mean.{_clip(load)}", say("unknown_load"))
            mean[load] = _number(factor, f"{f}.mean.{load}", -MAX_FACTOR, MAX_FACTOR)
        if not any(mean.values()):
            raise FormError(f, say("case_without_a_load"))
        out[name] = {"mean": mean, "weight": _number(case["weight"], f"{f}.weight", 0, MAX_WEIGHT)}
    return out


def _with_material(raw: dict, given: object) -> list[dict]:
    given = _keys(given, "material", tuple(MATERIAL))
    changes = []
    for key, (lo, hi) in MATERIAL.items():
        was, now = _plain(raw["material"].get(key)), given[key]
        if was == now and not isinstance(now, bool):
            continue  # the file's own, whatever it is
        if now is not None:
            now = _number(now, f"material.{key}", lo, hi, lo_open=key != "nu")
        if now is None:
            del raw["material"][key]
        else:
            raw["material"][key] = now
        changes.append({"field": f"material.{key}", "what": base._change(was, now)})
    if changes:
        raw["material"]["source"] = SOURCE
    return changes


def _with_size(raw: dict, size: object, scale: object) -> list[dict]:
    changes = []
    if size is not None:
        if not _plain_box(raw):
            raise FormError("size_mm", say("size_is_fixed"))
        lo, was, now = bounds_mm(raw)[0], _box_size(raw), _size(size)
        if was != now:
            _source(raw)["max_mm"] = [a + s for a, s in zip(lo, now, strict=True)]
            changes.append({"field": "size_mm", "what": base._change(was, now)})
    if scale is not None:
        if _kind_of(raw) != "mesh":
            raise FormError("scale", say("scale_needs_stl"))
        was, now = _plain(_source(raw).get("scale", 1.0)), _number(scale, "scale", *SCALE)
        if was != now:
            _source(raw)["scale"] = now
            changes.append({"field": "scale", "what": base._change(was, now)})
    return changes


def _with_areas(raw: dict, areas: dict[str, dict]) -> list[dict]:
    old, changes = _areas(raw), []
    if areas == old:
        return changes
    regions = raw["regions"] = dict(raw.get("regions") or {})
    for name in old:
        if name not in areas:
            for n in _regions(name, old[name]):
                del regions[n]
            changes.append({"field": f"regions.{name}", "what": say("deleted")})
    for name, area in areas.items():
        if old.get(name) == area:
            continue
        if name not in old and any(n in regions for n in _regions(name, area)):
            raise FormError(f"areas.{name}", say("region_name_taken"))
        regions.update(_regions(name, area))
        said = say("area_moved") if name in old else say("added")
        changes.append({"field": f"regions.{name}", "what": said})
    return changes


def _with_cases(doc: dict, start: dict, cases: dict[str, dict], loads: set[str]) -> list[dict]:
    """Puts `cases` in the place of the ones of `doc` that do not swing. A load that a change of
    physics dropped leaves its cases, and a case without a load goes."""
    left = {}
    for name, case in cases.items():
        mean = {n: x for n, x in case["mean"].items() if n in loads}
        if mean == case["mean"]:
            left[name] = case
        elif any(mean.values()):
            left[name] = {"mean": mean, "weight": case["weight"]}
    out = {n: c for n, c in doc["cases"].items() if "mean" not in c}
    order = [n for n in start["cases"] if n in left or n in out]
    out = {n: left.get(n, out.get(n)) for n in [*order, *left, *out]}
    if not out:
        raise FormError("cases", say("no_case_left"))
    doc["cases"] = out
    changes = []
    was = {n: c for n, c in start["cases"].items() if "mean" in c}
    for name in dict.fromkeys([*was, *left]):
        a, b = was.get(name), left.get(name)
        if a != b:
            if a is None:
                what = say("added")
            else:
                what = say("deleted") if b is None else say("case_changed")
            changes.append({"field": f"cases.{name}", "what": what})
    return changes


def _still_assumed(start: dict, doc: dict) -> None:
    """Takes out of the note on the studio's start values what has been changed since."""
    assumed = (doc.get("provenance") or {}).get("assumed")
    if not isinstance(assumed, list):
        return

    def force(raw: dict) -> object:
        return (raw["loads"].get("load1") or {}).get("force_N")

    def material(raw: dict) -> dict:
        return {k: v for k, v in raw["material"].items() if k != "source"}

    changed = {
        "100 N": force(start) != force(doc),
        "volume fraction 0.3": start["constraint"] != doc["constraint"],
        "PETG": material(start) != material(doc),
    }
    for i, line in enumerate(assumed):
        if isinstance(line, str) and line.startswith(NOTE):
            left = [x for x in line.removeprefix(NOTE).split(", ") if not changed.get(x)]
            assumed[i : i + 1] = [NOTE + ", ".join(left)] if left else []
            break
    if not assumed:
        del doc["provenance"]["assumed"]


def apply_form(start: dict, form: object) -> tuple[dict, list[dict]]:
    """`form.apply_form` for the studio's form: (the revision, its changes against the start)."""
    if not isinstance(form, dict):
        raise FormError("", say("not_an_object"))
    more = {k: form[k] for k in MORE if k in form}
    rest = {k: v for k, v in form.items() if k not in MORE}
    raw = copy.deepcopy(start)
    changes = _with_size(raw, more.get("size_mm"), more.get("scale"))
    areas = _checked_areas(raw, more.get("areas", _areas(raw)))
    changes += _with_areas(raw, areas)
    if "material" in more:
        changes += _with_material(raw, more["material"])
    helpers = {n for n in base._region_names(raw) if _helps(n, areas)}
    roles = rest.get("roles")
    if isinstance(roles, dict):
        if found := next((n for n in roles if n in helpers), None):
            raise FormError(f"roles.{found}", say("unknown_region"))
        own = _role_of(raw)
        rest["roles"] = {
            **{n: own[n] for n in helpers},
            **{n: _unlisted(raw) for n in areas},
            **roles,
        }
    gone = [n for n in _areas(start) if n not in areas]
    for members in (raw.get("roles") or {}).values():
        if isinstance(members, list):
            members[:] = [n for n in members if n not in gone]
    doc, more_changes = base.apply_form(raw, rest)
    changes += more_changes
    if "cases" in more:
        cases = _checked_cases(start, more["cases"], set(doc["loads"]) | set(start["loads"]))
        swinging = {f"cases.{n}" for n, c in {**start["cases"], **doc["cases"]}.items()
                    if "mean" not in c}  # fmt: skip
        changes = [
            c
            for c in changes
            if not c["field"].startswith("cases.") or c["field"].startswith(tuple(swinging) or "-")
        ]
        changes += _with_cases(doc, start, cases, set(doc["loads"]))
    _still_assumed(start, doc)
    return doc, changes
