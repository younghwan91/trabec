"""A part of the reader's own (`dashboard/studio/parts.py`, `stl.py`): its size, areas, load cases
and material as form fields. The engine's own loader checks the scenes."""

import copy
import json
import struct
from pathlib import Path

import pytest
import torch
import trimesh
import yaml

from dashboard.editor.form import FormError, dump_scene
from dashboard.studio import parts, stl
from dashboard.studio.grid import bounds_mm
from trabec.problem.scene import build_scene

SCENES = Path(__file__).resolve().parents[3] / "problems" / "scenes"
CANT = yaml.safe_load((SCENES / "cantilever.yaml").read_text())
DOWN = {"magnitude_N": 50.0, "azimuth_deg": 0.0, "elevation_deg": -90.0}
TOP = {"face": "+z", "min_mm": [40.0, 10.0, 0.0], "max_mm": [60.0, 30.0, 40.0]}


def form_of(start: dict) -> dict:
    return json.loads(json.dumps(parts.form_from_scene(start)))


def applied(start: dict, edit) -> tuple[dict, list[str]]:
    f = form_of(start)
    edit(f)
    doc, changes = parts.apply_form(start, f)
    return yaml.safe_load(dump_scene(doc, "x")), [c["field"] for c in changes]


def built(doc: dict, folder: Path = SCENES, **kw):
    return build_scene(doc, folder, **kw)


def cube(lo=0.0, hi=10.0) -> bytes:
    """A closed cube as a binary STL, its faces out."""
    c = [[(hi if i >> k & 1 else lo) for k in range(3)] for i in range(8)]
    quads = [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)]
    tris = [t for a, b, d, e in quads for t in ((a, b, d), (a, d, e))]
    out = b"\0" * 80 + struct.pack("<I", len(tris))
    for t in tris:
        out += struct.pack("<12fH", 0, 0, 0, *(x for i in t for x in c[i]), 0)
    return out


# a start scene round trips


@pytest.mark.parametrize("path", sorted(SCENES.glob("*.yaml")), ids=lambda p: p.stem)
def test_every_example_round_trips(path):
    start = yaml.safe_load(path.read_text())
    doc, fields = applied(start, lambda f: None)
    assert fields == []
    want = copy.deepcopy(start)
    want.pop("confirmation", None)
    want["provenance"]["author"] = "editor"
    assert doc == want


def test_a_form_without_the_new_fields_leaves_them_as_they_are():
    f = form_of(CANT)
    for k in parts.MORE:
        del f[k]
    assert parts.apply_form(CANT, f)[1] == []


# a box


def test_a_blank_box_is_a_scene_the_engine_takes():
    start = parts.blank([100, 40, 30])
    problem = built(start).problem
    assert bounds_mm(start) == [[0, 0, 0], [100, 40, 30]]
    assert 1000 < problem.domain.design.numel() <= parts.START_CELLS
    assert form_of(start)["size_mm"] == [100, 40, 30]
    assert applied(start, lambda f: None)[1] == []


@pytest.mark.parametrize("size", [[1, 1, 1], [3000, 2000, 10], [0.5, 200, 200]])
def test_a_blank_box_of_any_size_starts_within_the_limit(size):
    built(parts.blank(size), max_cells=200_000)


@pytest.mark.parametrize(
    "size", [None, [], [1, 2], [0, 1, 1], [1, -1, 1], [1, 1, 1e9], [1, "2", 3], [1, True, 3]]
)
def test_a_blank_box_without_a_size_is_refused(size):
    with pytest.raises(FormError) as e:
        parts.blank(size)
    assert e.value.field.startswith("size_mm")


def test_a_box_is_held_at_one_end_of_its_longest_side():
    start = parts.blank([10, 20, 90])
    assert start["supports"][0]["region"] == "face_-z"
    assert start["loads"]["load1"] == {"region": "face_+z", "force_N": [100.0, 0.0, 0.0]}


def test_a_box_changes_its_size():
    doc, fields = applied(parts.blank([100, 40, 30]), lambda f: f.update(size_mm=[80, 40, 30]))
    assert bounds_mm(doc)[1] == [80, 40, 30] and fields == ["size_mm"]
    built(doc)


def test_a_part_whose_regions_are_fixed_has_no_size():
    assert form_of(CANT)["size_mm"] is None
    with pytest.raises(FormError) as e:
        applied(CANT, lambda f: f.update(size_mm=[1, 2, 3]))
    assert e.value.field == "size_mm"


# areas


def _on_top(f: dict) -> None:
    f["areas"] = {"area1": copy.deepcopy(TOP)}
    f["loads"]["load1"]["region"] = "area1"


def test_a_load_on_a_patch_of_a_face():
    start = parts.blank([100, 40, 40])
    doc, fields = applied(start, _on_top)
    assert "regions.area1" in fields and "area1" in doc["roles"]["keep_solid"]
    build = built(doc, h_mm=5.0)
    cells = build.regions["area1"].cells
    assert int(cells.sum()) == 4 * 4 and bool(cells[:, :, -1].any())
    assert parts.form_from_scene(doc)["areas"] == {"area1": TOP}
    assert "area1_box" not in parts.form_from_scene(doc)["roles"]


def test_an_area_of_a_box_grows_with_the_part():
    start, _ = applied(parts.blank([100, 40, 40]), _on_top)
    doc, _ = applied(start, lambda f: f.update(size_mm=[100, 40, 80]))
    assert int(built(doc, h_mm=5.0).regions["area1"].cells.sum()) == 16


def test_an_area_inside_the_part_takes_the_parts_cells_only():
    raw = yaml.safe_load((SCENES / "wall_bracket.yaml").read_text())
    lo, hi = bounds_mm(raw)

    def edit(f):
        f["areas"] = {"area1": {"face": None, "min_mm": lo, "max_mm": hi}}

    doc, _ = applied(raw, edit)
    build = built(doc, h_mm=4.0)
    assert bool((build.regions["area1"].cells == build.regions["source"].cells).all())


def test_an_area_can_be_kept_empty_moved_and_removed():
    start = parts.blank([100, 40, 40])
    hole = {"face": None, "min_mm": [40, 0, 10], "max_mm": [60, 40, 30]}

    def add(f):
        f["areas"], f["roles"]["area1"] = {"area1": hole}, "keep_out"

    doc, _ = applied(start, add)
    assert doc["roles"]["keep_out"] == ["area1"]
    assert bool(built(doc, h_mm=5.0).problem.domain.void.any())
    moved, fields = applied(doc, lambda f: f["areas"]["area1"].update(max_mm=[70, 40, 30]))
    assert fields == ["regions.area1"] and moved["roles"] == doc["roles"]

    def drop(f):
        f["areas"].clear()
        del f["roles"]["area1"]

    gone, fields = applied(doc, drop)
    assert not [n for n in gone["regions"] if n.startswith("area")]
    assert "area1" not in json.dumps(gone["roles"]) and "regions.area1" in fields


@pytest.mark.parametrize(
    "area, field",
    [
        (3, "areas.area1"),
        ({**TOP, "face": "top"}, "areas.area1.face"),
        ({**TOP, "min_mm": [70, 10, 0]}, "areas.area1.max_mm"),
        ({**TOP, "min_mm": [0, 0]}, "areas.area1.min_mm"),
        ({**TOP, "min_mm": [0, 0, None]}, "areas.area1.min_mm"),
        ({**TOP, "more": 1}, "areas.area1.more"),
    ],
)
def test_a_bad_area_names_its_field(area, field):
    with pytest.raises(FormError) as e:
        applied(parts.blank([100, 40, 40]), lambda f: f.update(areas={"area1": area}))
    assert e.value.field == field


def test_bad_area_names_and_faces_of_other_parts_are_refused():
    for start, areas in (
        (parts.blank([9, 9, 9]), {"x": TOP}),
        (parts.blank([9, 9, 9]), {f"area{i}": TOP for i in range(1, 60)}),
        (parts.of_stl("x", [9.0, 9.0, 9.0]), {"area1": TOP}),
    ):
        with pytest.raises(FormError) as e:
            applied(start, lambda f, a=areas: f.update(areas=a))
        assert e.value.field.startswith("areas")


def test_a_load_on_an_area_that_is_gone_is_refused():
    start, _ = applied(parts.blank([100, 40, 40]), _on_top)
    with pytest.raises(FormError) as e:
        applied(start, lambda f: f["areas"].clear() or f["roles"].pop("area1"))
    assert e.value.field == "loads.load1.region"


# load cases


def _two_loads(f: dict) -> None:
    f["loads"]["side"] = {"region": "face_+y", "force": DOWN, "power_W": None, "plane": None}


def test_two_loads_at_once_or_in_turn():
    start = parts.blank([100, 40, 40])

    def together(f):
        _two_loads(f)
        f["cases"] = {"both": {"mean": {"load1": 1.0, "side": -2.0}, "weight": 3.0}}

    doc, fields = applied(start, together)
    assert doc["cases"] == {"both": {"mean": {"load1": 1.0, "side": -2.0}, "weight": 3.0}}
    assert "cases.both" in fields and "cases.case1" in fields
    assert parts.form_from_scene(doc)["cases"] == doc["cases"]
    built(doc, h_mm=5.0)


def test_a_case_that_swings_stays_beside_the_edited_ones():
    doc, fields = applied(CANT, lambda f: f["cases"]["down"].update(weight=2.0))
    assert doc["cases"]["swing"] == CANT["cases"]["swing"] and list(doc["cases"]) == [
        "down",
        "swing",
    ]
    assert doc["cases"]["down"]["weight"] == 2.0 and fields == ["cases.down"]


def test_a_case_loses_the_loads_another_physics_has_no_use_for():
    raw = yaml.safe_load((SCENES / "heated_bracket.yaml").read_text())
    doc, _ = applied(raw, lambda f: f.update(physics="conduction"))
    names = {n for c in doc["cases"].values() for n in c.get("mean", {})}
    assert names and names <= set(doc["loads"])
    built(doc)


@pytest.mark.parametrize(
    "cases, field",
    [
        ([], "cases"),
        ({"a b": {"mean": {"tip": 1}, "weight": 1}}, "cases.a b"),
        ({"swing": {"mean": {"tip": 1}, "weight": 1}}, "cases.swing"),
        ({"a": {"mean": {"nobody": 1}, "weight": 1}}, "cases.a.mean.nobody"),
        ({"a": {"mean": {"tip": 1e9}, "weight": 1}}, "cases.a.mean.tip"),
        ({"a": {"mean": {}, "weight": 1}}, "cases.a"),
        ({"a": {"mean": {"tip": 1}, "weight": -1}}, "cases.a.weight"),
        ({"a": {"mean": {"tip": 1}}}, "cases.a.weight"),
    ],
)
def test_a_bad_case_names_its_field(cases, field):
    with pytest.raises(FormError) as e:
        applied(CANT, lambda f: f.update(cases=cases))
    assert e.value.field == field


def test_no_case_at_all_is_refused():
    with pytest.raises(FormError) as e:
        applied(parts.blank([9, 9, 9]), lambda f: f.update(cases={}))
    assert e.value.field == "cases"


# material


def test_the_material_is_the_readers():
    doc, fields = applied(CANT, lambda f: f["material"].update(E0=68900.0, nu=0.33))
    assert (doc["material"]["E0"], doc["material"]["nu"]) == (68900.0, 0.33)
    assert doc["material"]["source"] == parts.SOURCE
    assert fields == ["material.E0", "material.nu"]
    built(doc)


def test_a_given_conductivity_opens_the_other_physics():
    def heat(f):
        f["material"]["k0"] = 0.2
        f["physics"] = "conduction"
        f["loads"] = {"heat": {"region": "face_+x", "force": None, "power_W": 5.0, "plane": None}}
        f["cases"] = {"heat": {"mean": {"heat": 1.0}, "weight": 1.0}}
        f["supports"][0].update(fix=[], cooled=True)
        f["temperature_K"] = 293.15

    built(applied(parts.blank([100, 40, 40]), heat)[0])


@pytest.mark.parametrize(
    "key, value", [("E0", 0), ("nu", 0.5), ("k0", -1), ("alpha", 1), ("density_g_cm3", "x")]
)
def test_a_bad_material_names_its_field(key, value):
    with pytest.raises(FormError) as e:
        applied(CANT, lambda f: f["material"].update({key: value}))
    assert e.value.field == f"material.{key}"


# an STL


def test_an_stl_is_read_moved_to_the_origin_and_kept_as_the_engine_reads_it(tmp_path):
    data, size = stl.read(cube(-5.0, 15.0))
    assert size == [20.0, 20.0, 20.0]
    (tmp_path / "part.stl").write_bytes(data)
    start = parts.of_stl("my cube", size)
    assert bounds_mm(start, tmp_path) == [[0, 0, 0], [20, 20, 20]]
    build = built(start, tmp_path)
    assert int(build.regions["source"].cells.sum()) == build.problem.domain.design.numel()
    doc, fields = applied(start, lambda f: f.update(scale=25.4))
    assert fields == ["scale"] and bounds_mm(doc, tmp_path)[1] == pytest.approx([508.0] * 3)
    assert form_of(start)["size_mm"] is None and form_of(CANT)["scale"] is None


def test_the_text_form_of_an_stl_is_read_too():
    n = "facet normal 0 0 1\n outer loop\n vertex 0 0 0\n vertex 1e1 0 0\n vertex 0 10 2\n endloop\nendfacet\n"  # noqa: E501
    data, size = stl.read(f"solid x\n{n}endsolid x\n".encode())
    assert size == [10.0, 10.0, 2.0] and len(data) == 84 + 50


@pytest.mark.parametrize(
    "data, code",
    [
        (b"", "stl_unreadable"),
        (b"solid nothing\nendsolid", "stl_unreadable"),
        (b"PK\x03\x04" + b"x" * 200, "stl_unreadable"),
        (cube()[:-3], "stl_unreadable"),
        (b"\0" * 80 + struct.pack("<I", 10**6), "stl_unreadable"),
        (cube(0.0, float("nan")), "stl_unreadable"),
        (cube(0.0, float("inf")), "stl_unreadable"),
        (cube(1.0, 1.0), "stl_flat"),
    ],
)
def test_a_file_that_is_no_stl_is_refused(data, code):
    with pytest.raises(FormError) as e:
        stl.read(data)
    assert e.value.field == "file" and e.value.message.code == code


def test_too_many_triangles_are_refused(monkeypatch):
    monkeypatch.setattr(stl, "MAX_TRIANGLES", 11)
    with pytest.raises(FormError) as e:
        stl.read(cube())
    assert e.value.message.code == "stl_too_fine"


# against a scene a person wrote


def test_marked_on_a_box_the_cantilever_is_the_one_in_the_examples():
    """The same numbers entered on the page give the engine the very problem of the file."""

    def edit(f):
        f["areas"] = {"area1": {"face": "+x", "min_mm": [0, 5, 5], "max_mm": [60, 15, 15]}}
        f["loads"]["load1"].update(region="area1", plane="yz")
        f["sigma_deg"] = 30.0
        f["roles"].update({"face_+x": "design", "area1": "keep_solid"})

    ours = built(applied(parts.blank([60, 20, 20]), edit)[0], h_mm=2.5).problem
    theirs = built(CANT, h_mm=2.5).problem
    for name in ("design", "solid", "void"):
        assert torch.equal(getattr(ours.domain, name), getattr(theirs.domain, name)), name
    assert torch.equal(ours.basis.F, theirs.basis.F)
    assert torch.equal(ours.basis.fixed, theirs.basis.fixed)
    assert len(ours.cases) == len(theirs.cases)
    for a, b in zip(ours.cases, theirs.cases, strict=True):
        assert torch.equal(a.mean, b.mean) and torch.equal(a.cov, b.cov)


# thin parts, tiny parts, and scenes the engine takes


@pytest.mark.parametrize(
    "size", [[400, 400, 3], [500, 300, 2], [1000, 500, 5], [200, 200, 3], [3, 200, 90], [0.1] * 3]
)
def test_a_thin_or_tiny_part_starts_with_conditions_that_hold(tmp_path, size):
    built(parts.blank(size), max_cells=200_000)
    mesh = trimesh.creation.box(size)
    data, found = stl.read(mesh.export(file_type="stl"))
    (tmp_path / "part.stl").write_bytes(data)
    built(parts.of_stl("plate", found), tmp_path, max_cells=200_000)


def test_a_part_too_thin_for_any_grid_is_refused_in_words():
    for make, field in (
        (lambda: parts.blank([3000, 2000, 1]), "size_mm"),
        (lambda: parts.of_stl("x", [3000.0, 2000.0, 1.0]), "file"),
    ):
        with pytest.raises(FormError) as e:
            make()
        assert e.value.field == field and e.value.message.code == "part_too_thin"


def _loose(raw: dict) -> None:
    raw["material"].update(E0="2e5", alpha="6e-5", nu=-0.2)
    raw["geometry"]["source"]["max_mm"] = ["6e1", 20.0, 20.0]
    raw["cases"]["down"]["weight"] = 5000
    raw["cases"]["none"] = {"mean": {"tip": 0}, "weight": 1.0}
    raw["cases"].update({f"c{i}": {"mean": {"tip": "1e0"}, "weight": 1.0} for i in range(47)})


def test_what_the_engine_takes_in_a_file_is_not_refused():
    """Limits are for what is entered on the page, not for what a file says already."""
    start = copy.deepcopy(CANT)
    _loose(start)
    built(start)
    form = form_of(start)
    assert form["material"]["E0"] == 2e5 and form["cases"]["c1"]["mean"] == {"tip": 1.0}
    doc, fields = applied(start, lambda f: f["constraint"].update(volume_fraction=0.4))
    assert fields == ["constraint.volume_fraction"]
    assert doc["cases"] == start["cases"] and doc["material"] == start["material"]
    box = {**parts.blank([60, 20, 20])}
    box["geometry"]["source"]["max_mm"] = ["6e1", 20.0, 20.0]
    assert form_of(box)["size_mm"] == [60, 20, 20] and applied(box, lambda f: None)[1] == []


def test_the_note_on_what_is_assumed_names_only_what_still_is():
    start = parts.blank([100, 40, 40])
    note = parts.NOTE
    assert start["provenance"]["assumed"] == [f"{note}100 N, volume fraction 0.3, PETG"]

    def force(f):
        f["loads"]["load1"]["force"]["magnitude_N"] = 250.0

    doc, _ = applied(start, force)
    assert doc["provenance"]["assumed"] == [f"{note}volume fraction 0.3, PETG"]
    doc, _ = applied(doc, lambda f: f["constraint"].update(volume_fraction=0.2))
    assert doc["provenance"]["assumed"] == [f"{note}PETG"]
    doc, _ = applied(doc, lambda f: f["material"].update(E0=68900.0))
    assert "assumed" not in doc["provenance"]
    built(doc)


def test_a_place_that_a_smaller_box_no_longer_reaches_is_named():
    def inner(f):
        f["areas"] = {"area1": {"face": None, "min_mm": [27, 0, 0], "max_mm": [53, 9, 9]}}

    start, _ = applied(parts.blank([80, 40, 40]), inner)
    with pytest.raises(FormError) as e:
        applied(start, lambda f: f.update(size_mm=[20, 40, 40]))
    assert e.value.field == "areas.area1" and e.value.message.code == "area_outside"


def test_a_byte_order_mark_does_not_hide_a_text_stl():
    n = b"facet normal 0 0 1\nouter loop\nvertex 0 0 0\nvertex 9 0 0\nvertex 0 9 2\nendloop\nendfacet\n"  # noqa: E501
    assert stl.read(b"\xef\xbb\xbfsolid x\n" + n + b"endsolid")[1] == [9.0, 9.0, 2.0]
