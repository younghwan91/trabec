import copy
import math
import subprocess
import sys
from pathlib import Path

import jsonschema
import pytest
import torch
import yaml

from tests.problem.twins import assert_same_problem
from trabec.cli import _digest
from trabec.examples import load_problem
from trabec.physics import Conduction, Elasticity, physics_of
from trabec.problem.loads import nodes_of
from trabec.problem.scene import SceneError, build_scene, is_scene, load_scene, scene_json_schema

ROOT = Path(__file__).resolve().parents[2]
SCENES = ROOT / "problems" / "scenes"
CANTILEVER = SCENES / "cantilever.yaml"
SHELF = SCENES / "shelf_bracket.yaml"
COOLER = SCENES / "chip_cooler.yaml"
SAMPLES = sorted(SCENES.glob("*.yaml"))


def _raw(path: Path) -> dict:
    return yaml.safe_load(path.read_text())


@pytest.mark.parametrize("overrides", [{}, {"h_mm": 5.0}, {"direction_sigma_deg": 0.0}])
def test_cantilever_scene_builds_the_example_problem(overrides):
    example = load_problem(ROOT / "problems" / "cantilever.yaml", **overrides)
    scene = load_scene(CANTILEVER, **overrides)
    assert scene.name == example.name == "cantilever"
    assert_same_problem(scene, example)


def test_load_problem_reads_scene_files():
    assert is_scene(_raw(CANTILEVER)) and not is_scene(_raw(ROOT / "problems" / "cantilever.yaml"))
    p = load_problem(COOLER, h_mm=3.0)  # written by a person: no confirmation needed
    assert p.name == "chip_cooler" and p.settings.h_mm == 3.0 and p.domain.h_mm == 3.0
    with pytest.raises(TypeError, match="unknown RunSettings"):
        load_problem(CANTILEVER, crash_sigma_deg=0.0)


def test_shelf_bracket_from_primitives():
    b = build_scene(SHELF)
    p = b.problem
    assert isinstance(physics_of(p.settings.material), Elasticity)
    assert p.domain.design.shape == (30, 15, 30) and p.domain.origin_mm == (0.0, 0.0, 0.0)
    assert p.basis.names == ("shelf_x", "shelf_z")  # z from the force, x from the tilt plane
    shelf, tilt = p.cases
    assert torch.equal(shelf.mean, torch.tensor([0.0, -49.0], dtype=torch.float64))
    d = tilt.direction
    assert (d.ix, d.iy, d.magnitude, d.theta0) == (0, 1, 49.0, -math.pi / 2)
    assert d.sigma == math.radians(20.0) and p.settings.direction_sigma_deg == 20.0
    # each load row is a unit resultant spread over the shelf's top face
    top = b.regions["shelf_top"].nodes
    assert bool(top[:, :, -1].any()) and not top[:, :, :-1].any()
    for r, axis in ((0, 0), (1, 2)):
        assert math.isclose(float(p.basis.F[r, axis].sum()), 1.0, rel_tol=1e-14)
        assert torch.equal(p.basis.F[r, axis] != 0, top)
    # the screw holes and the screwdriver reach are void; the supports ring the holes on x = 0
    holes = b.regions["holes"].cells
    assert holes.any() and bool(p.domain.void[holes].all())
    assert not (p.domain.solid & b.regions["reach_top"].cells).any()
    fixed = p.basis.fixed
    assert fixed.any() and not fixed[1:].any()
    assert not (fixed & nodes_of(holes) & ~nodes_of(p.domain.solid)).any()
    # the volume fraction is the one that makes the part weigh 60 g in PETG
    g = p.settings.h_mm**3 * 1e-3 * 1.27
    mass = g * (int(p.domain.solid.sum()) + p.settings.volume_fraction * int(p.domain.design.sum()))
    assert math.isclose(mass, 60.0, rel_tol=1e-12)
    assert set(p.anchors) == {"wall_solid", "shelf_plate"}
    assert b.provenance["author"] == "agent" and b.provenance["assumed"]


def test_conduction_scene():
    b = build_scene(COOLER)
    p = b.problem
    assert isinstance(physics_of(p.settings.material), Conduction)
    nx, ny, nz = p.domain.design.shape
    assert p.basis.F.shape == (4, 1, nx + 1, ny + 1, nz + 1)
    assert p.basis.names == ("chip", "spot_a", "spot_b", "spot_c")
    assert torch.allclose(p.basis.F.flatten(1).sum(dim=1), torch.ones(4, dtype=torch.float64))
    assert not p.basis.F[:, 0, :, :, 1:].any()  # heat enters through the bottom face only
    fixed = p.basis.fixed
    assert fixed[:, :, -1].any() and not fixed[:, :, :-1].any()
    base, spot = p.cases
    assert torch.equal(base.mean, torch.tensor([10.0, 0.0, 0.0, 0.0], dtype=torch.float64))
    s = spot.scenarios
    assert s.coeffs.tolist() == [[10.0, 5.0, 0.0, 0.0], [10.0, 0.0, 5.0, 0.0], [10.0, 0, 0, 5.0]]
    assert math.isclose(float(s.probs.sum()), 1.0, abs_tol=1e-15)


def test_mesh_source_voxelises_like_the_box(tmp_path):
    trimesh = pytest.importorskip("trimesh")
    mesh = trimesh.creation.box(extents=(60.0, 20.0, 20.0))
    mesh.apply_translation((30.0, 10.0, 10.0))
    for suffix in ("obj", "stl"):
        mesh.export(tmp_path / f"beam.{suffix}")
        raw = _raw(CANTILEVER)
        raw["geometry"]["source"] = {"kind": "mesh", "path": f"beam.{suffix}", "unit": "mm"}
        assert_same_problem(load_scene(raw, tmp_path), load_scene(CANTILEVER))
    # a sphere: the inside cells are those whose centre lies within the radius
    ball = trimesh.creation.icosphere(subdivisions=4, radius=10.0)
    ball.apply_translation((10.0, 10.0, 10.0))
    ball.export(tmp_path / "ball.stl")
    raw = _raw(CANTILEVER)
    raw["geometry"] = {"source": {"kind": "mesh", "path": "ball.stl", "unit": "mm"}, "h_mm": 2.0}
    raw["regions"] = {"root": {"face": "-z"}, "tip": {"face": "+z"}}
    raw["roles"] = {"keep_solid": ["root", "tip"]}
    b = build_scene(raw, tmp_path)
    cells = b.regions["source"].cells
    c = (torch.arange(10, dtype=torch.float64) + 0.5) * 2.0 - 10.0
    r = (c[:, None, None] ** 2 + c[None, :, None] ** 2 + c[None, None, :] ** 2).sqrt()
    assert int((cells != (r < 9.9)).sum()) <= int(((r > 9.5) & (r < 10.5)).sum())
    assert bool(cells[r < 9.0].all()) and not cells[r > 10.0].any()


def _set(path: str, value):
    """Mutation: set the dotted `path` (list indices as numbers) to `value`, or delete it."""

    def go(raw: dict):
        keys = [int(k) if k.isdigit() else k for k in path.split(".")]
        node = raw
        for k in keys[:-1]:
            node = node[k]
        if value is _DELETE:
            del node[keys[-1]]
        else:
            node[keys[-1]] = value

    return go


_DELETE = object()
_THIN = {"min_mm": [0.0, 0.0, 0.0], "max_mm": [0.6, 30.0, 60.0]}  # no cell centre at h 2


def _add_case(name: str, sigma_deg: float):
    """Mutation: a second direction case on the tip load with its own sigma."""

    def go(raw: dict):
        direction = {"load": "tip", "plane": "yz", "sigma_deg": sigma_deg}
        raw["cases"][name] = {"direction": direction, "weight": 1.0}

    return go


def _zero_weights(raw: dict):
    for case in raw["cases"].values():
        case["weight"] = 0.0


_OUTSIDE = {"min_mm": [0.0, 25.0, 5.0], "max_mm": [60.0, 30.0, 15.0]}  # y beyond the 20 mm grid


@pytest.mark.parametrize(
    ("scene", "mutate", "field"),
    [
        # every loaded node touches a solid cell (the Problem rule, named by the scene's load)
        (CANTILEVER, _set("roles.keep_solid", ["root"]), "loads.tip"),
        # regions are non-empty (this box lies outside the grid)
        (CANTILEVER, _set("regions.tip_pad", {"box": _OUTSIDE}), "regions.tip_pad"),
        (CANTILEVER, _set("regions.tip.within", "nowhere"), "regions.tip.within"),
        # at least one support
        (CANTILEVER, _set("supports", []), "supports"),
        (CANTILEVER, _set("supports", _DELETE), "supports"),
        # keep_solid and keep_out do not overlap
        (SHELF, _set("roles.keep_solid", ["wall_plate", "shelf_plate"]), "roles"),
        # units are present, for every listed physics
        (CANTILEVER, _set("units", _DELETE), "units"),
        (CANTILEVER, _set("units.force", _DELETE), "units.force"),
        (CANTILEVER, _set("units.length", "m"), "units.length"),
        (COOLER, _set("units.temperature", _DELETE), "units.temperature"),
        # the material values each listed physics needs
        (CANTILEVER, _set("material.E0", _DELETE), "material.E0"),
        (CANTILEVER, _set("material.nu", _DELETE), "material.nu"),
        (CANTILEVER, _set("material.source", _DELETE), "material.source"),
        (COOLER, _set("material.k0", _DELETE), "material.k0"),
        (SHELF, _set("material.density_g_cm3", _DELETE), "material.density_g_cm3"),
        (SHELF, _set("physics", ["elasticity", "conduction"]), "units.power"),
        # provenance.assumed is present when the author is an agent
        (SHELF, _set("provenance.assumed", _DELETE), "provenance.assumed"),
        # names, values and the rest
        (CANTILEVER, _set("schema", "trabec.scene/2"), "schema"),
        (CANTILEVER, _set("supports.0.fix", ["x"]), "supports[0].fix"),
        (CANTILEVER, _set("loads.tip.region", "nowhere"), "loads.tip.region"),
        (CANTILEVER, _set("cases.down.mean", {"nothing": 1.0}), "cases.down.mean.nothing"),
        (CANTILEVER, _set("cases.swing.direction.plane", "xy"), "cases.swing.direction.plane"),
        (CANTILEVER, _set("constraint", {"volume_fraction": 1.5}), "constraint.volume_fraction"),
        (SHELF, _set("constraint.mass_g", 5.0), "constraint.mass_g"),
        (COOLER, _set("supports.1.temperature_K", 310.0), "supports[1].temperature_K"),
        (COOLER, _set("cases.spot.scenarios.0.p", 0.5), "cases.spot.scenarios"),
        (CANTILEVER, _set("regions.tip_pad", {"union": ["tip_pad", "root"]}), "regions.tip_pad"),
        (CANTILEVER, _set("objective.normalise", "none"), "objective.normalise"),
        (CANTILEVER, _set("extra", 1), "extra"),
        # fix round 1: an agent must list at least one assumption, none blank
        (SHELF, _set("provenance.assumed", []), "provenance.assumed"),
        (CANTILEVER, _set("provenance.assumed", ["nu 0.35", "  "]), "provenance.assumed"),
        # every region a scene names holds a cell; `envelope` exists only when given
        (SHELF, _set("geometry.source.items.0.box.max_mm.0", 0.6), "geometry.source.items[0]"),
        (CANTILEVER, _set("roles.keep_solid", ["root", "tip", "envelope"]), "roles.keep_solid[2]"),
        (SHELF, _set("geometry.envelope", {"box": _THIN}), "geometry.envelope"),
        # direction cases share one sigma (RunSettings holds one)
        (CANTILEVER, _add_case("swing2", 10.0), "cases.swing2.direction.sigma_deg"),
        # degenerate values
        (COOLER, _set("supports.0.temperature_K", 0.0), "supports[0].temperature_K"),
        (COOLER, _set("loads.spot_a.power_W", 0.0), "loads.spot_a.power_W"),
        (CANTILEVER, _set("loads.tip.force_N", [0.0, 0.0, 0.0]), "loads.tip.force_N"),
        (CANTILEVER, _set("cases.down.weight", 0.0), None),  # one positive weight is enough
        (CANTILEVER, _zero_weights, "cases"),
    ],
)
def test_bad_scenes_name_the_field(scene, mutate, field):
    raw = copy.deepcopy(_raw(scene))
    mutate(raw)
    if field is None:  # a control: the mutation alone is fine
        load_scene(raw, scene.parent)
        return
    with pytest.raises(SceneError) as e:
        load_scene(raw, scene.parent)
    assert e.value.field == field and str(e.value).startswith(f"{field}: ")


def _as_text(node):
    """The scene with every number written as YAML reads 2.1e5: as text."""
    if isinstance(node, dict):
        return {k: _as_text(v) for k, v in node.items()}
    if isinstance(node, list):
        return [_as_text(v) for v in node]
    if isinstance(node, bool) or not isinstance(node, int | float):
        return node
    return f"{node:.17e}".replace("e+", "e")


@pytest.mark.parametrize("path", SAMPLES, ids=lambda p: p.stem)
def test_a_number_yaml_reads_as_text_is_still_a_number(path):
    raw = _raw(path)
    text = _as_text(raw)
    assert text != raw
    a, b = (load_scene(r, path.parent) for r in (text, raw))
    a, b = (_digest((p.domain, p.basis, p.cases, p.settings)) for p in (a, b))
    assert a == b


@pytest.mark.parametrize("written", ["2.1e5", "2.1E+5", "+210000", "210000.", "210e3", ".21e6"])
def test_plain_decimal_and_scientific_text_is_read(written):
    raw = _raw(CANTILEVER)
    raw["material"]["E0"] = written
    assert load_scene(raw).settings.material.E0 == 210000.0


@pytest.mark.parametrize("written", ["", " 2.1e5", "2.1e5\n", "2.1e5 MPa", "2,1e5", "210_000", "e5",
                                     "nan", "inf", "-Infinity", "1e999", "0x10", ".", "2.1e", "1/2",
                                     "\u0662", True, None, [2.1e5]])  # fmt: skip
def test_any_other_text_is_no_number(written):
    raw = _raw(CANTILEVER)
    raw["material"]["E0"] = written
    with pytest.raises(SceneError, match=r"^material\.E0: expected a finite number, got "):
        load_scene(raw)


def test_two_physics_wait_for_coupling():
    raw = _raw(CANTILEVER)
    raw["physics"] = ["elasticity", "conduction"]
    raw["units"].update(power="W", temperature="K", conductivity="W/(mm K)")
    raw["material"]["k0"] = 0.2
    with pytest.raises(SceneError, match=r"^physics: .*coupled physics is not supported yet"):
        load_scene(raw)


def test_json_schema_validates_the_samples():
    schema = scene_json_schema()
    jsonschema.Draft202012Validator.check_schema(schema)
    validator = jsonschema.Draft202012Validator(schema)
    assert len(SAMPLES) >= 3
    for path in SAMPLES:
        errors = list(validator.iter_errors(_raw(path)))
        assert not errors, (path.name, [e.message for e in errors])
    bad = _raw(SHELF)
    del bad["provenance"]["assumed"]  # an agent author must list its assumptions
    assert not validator.is_valid(bad)
    bad["provenance"]["assumed"] = []  # ... at least one
    assert not validator.is_valid(bad)
    bad = _raw(CANTILEVER)
    bad["regions"]["root"] = {"face": "-w"}
    assert not validator.is_valid(bad)


def test_scene_check_prints_a_summary(tmp_path):
    tool = ROOT / "tools" / "scene_check.py"
    ok = subprocess.run([sys.executable, str(tool), str(SHELF)], capture_output=True, text=True)
    assert ok.returncode == 0, ok.stderr
    for text in ("shelf_bracket", "elasticity", "30 x 15 x 30", "shelf_top", "tilt", "60.0 g",
                 "confirmation: unconfirmed (run: uv run trabec scene confirm"):  # fmt: skip
        assert text in ok.stdout, text
    raw = _raw(SHELF)
    del raw["provenance"]["assumed"]
    bad = tmp_path / "bad.yaml"
    bad.write_text(yaml.safe_dump(raw))
    out = subprocess.run([sys.executable, str(tool), str(bad)], capture_output=True, text=True)
    assert out.returncode == 1 and "provenance.assumed" in out.stderr


def test_one_sigma_override_turns_every_direction_case():
    raw = _raw(CANTILEVER)
    _add_case("swing2", 10.0)(raw)
    p = load_scene(raw, direction_sigma_deg=15.0)
    sigmas = [c.direction.sigma for c in p.cases if c.direction is not None]
    assert sigmas == [math.radians(15.0)] * 2 and p.settings.direction_sigma_deg == 15.0


def test_overrides_are_range_checked():
    with pytest.raises(SceneError, match=r"^overrides\.volume_fraction: "):
        load_scene(CANTILEVER, volume_fraction=1.7)
    with pytest.raises(SceneError, match=r"^overrides\.k: "):
        load_scene(CANTILEVER, k=-1.0)
    with pytest.raises(SceneError, match=r"^geometry\.h_mm: "):
        load_scene(CANTILEVER, h_mm=0.0)


def test_conduction_keeps_the_support_temperature():
    assert build_scene(COOLER).temperature_K == 300.0
    assert build_scene(CANTILEVER).temperature_K is None


def test_duplicate_keys_are_refused(tmp_path):
    text = CANTILEVER.read_text().replace(
        "loads:\n", "loads:\n  tip: {region: root, force_N: [0.0, 0.0, -1.0]}\n", 1
    )
    path = tmp_path / "dup.yaml"
    path.write_text(text)
    for load in (load_scene, load_problem):
        with pytest.raises(SceneError, match=r"^loads\.tip: given twice \(lines \d+ and \d+\)"):
            load(path)
    # the example path reads strictly too
    example = (ROOT / "problems" / "cantilever.yaml").read_text()
    path.write_text(example.replace("k: 1.0", "k: 1.0\nk: 2.0", 1))
    with pytest.raises(SceneError, match=r"^k: given twice"):
        load_problem(path)


def _mesh_scene(source: dict) -> dict:
    raw = _raw(CANTILEVER)
    raw["geometry"]["source"] = source
    return raw


def test_mesh_units_and_scale(tmp_path):
    trimesh = pytest.importorskip("trimesh")
    box = trimesh.creation.box(extents=(0.060, 0.020, 0.020))  # metres
    box.apply_translation((0.030, 0.010, 0.010))
    box.export(tmp_path / "beam_m.stl")
    want = load_scene(CANTILEVER)
    raw = _mesh_scene({"kind": "mesh", "path": "beam_m.stl", "unit": "m"})
    assert_same_problem(load_scene(raw, tmp_path), want)
    # a half-size print of the part, scaled back up and moved into place
    trimesh.creation.box(extents=(30.0, 10.0, 10.0)).export(tmp_path / "half.obj")
    source = {"kind": "mesh", "path": "half.obj", "unit": "mm", "scale": 2.0}
    raw = _mesh_scene({**source, "offset_mm": [30.0, 10.0, 10.0]})
    b = build_scene(raw, tmp_path)
    assert_same_problem(b.problem, want)
    assert "half.obj in mm x scale 2" in b.source
    for bad, field in (
        ({"kind": "mesh", "path": "beam_m.stl"}, "geometry.source.unit"),
        ({"kind": "mesh", "path": "beam_m.stl", "unit": "cm"}, "geometry.source.unit"),
        ({**source, "scale": 0}, "geometry.source.scale"),
    ):
        with pytest.raises(SceneError) as e:
            load_scene(_mesh_scene(bad), tmp_path)
        assert e.value.field == field


def test_mesh_paths_stay_inside_the_scene_directory(tmp_path):
    trimesh = pytest.importorskip("trimesh")
    scene_dir = tmp_path / "scene"
    scene_dir.mkdir()
    trimesh.creation.box(extents=(60.0, 20.0, 20.0)).export(tmp_path / "outside.stl")
    (scene_dir / "notes.txt").write_text("not a mesh")
    (scene_dir / "garbage.stl").write_text("solid nothing here\nthis is not an stl\n")
    (scene_dir / "link.stl").symlink_to(tmp_path / "outside.stl")
    cases = {
        str(tmp_path / "outside.stl"): "is absolute",
        "../outside.stl": "leaves the scene's directory",
        "link.stl": "leaves the scene's directory",
        "notes.txt": "only",
        "missing.stl": "no mesh file",
        "garbage.stl": "garbage.stl",
    }
    for rel, words in cases.items():
        raw = _mesh_scene({"kind": "mesh", "path": rel, "unit": "mm"})
        with pytest.raises(SceneError) as e:
            load_scene(raw, scene_dir)
        assert e.value.field == "geometry.source.path" and words in str(e.value), rel
    # the check tool reports a bad mesh path as a field, not a traceback
    raw = _mesh_scene({"kind": "mesh", "path": "../outside.stl", "unit": "mm"})
    path = scene_dir / "bad.yaml"
    path.write_text(yaml.safe_dump(raw))
    tool = ROOT / "tools" / "scene_check.py"
    out = subprocess.run([sys.executable, str(tool), str(path)], capture_output=True, text=True)
    assert out.returncode == 1 and "geometry.source.path" in out.stderr
    assert "Traceback" not in out.stderr
