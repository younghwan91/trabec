"""A scene's `inertia_relief` block: every basis row made self-equilibrated by the inertia of
lumped masses (`trabec.problem.loads.inertia_relief`), for a free body (elasticity only)."""

import copy
from pathlib import Path

import jsonschema
import pytest
import torch
import yaml

from trabec.problem.domain import node_coords
from trabec.problem.loads import inertia_relief, resultants
from trabec.problem.scene import SceneError, build_scene, load_scene, read_yaml, scene_json_schema
from trabec.problem.scene_confirm import conditions_summary

ROOT = Path(__file__).resolve().parents[2]
SCENES = ROOT / "problems" / "scenes"
CANTILEVER = SCENES / "cantilever.yaml"
COOLER = SCENES / "chip_cooler.yaml"
HEATED = SCENES / "heated_bracket.yaml"


def _cantilever() -> dict:
    return copy.deepcopy(read_yaml(CANTILEVER))


def _relief(raw: dict) -> dict:  # cantilever plus two lumped masses on its root face and tip
    raw["inertia_relief"] = {
        "masses": [{"region": "root", "mass_g": 10.0}, {"region": "tip", "mass_g": 5.0}]
    }
    return raw


def _coords(p):
    return node_coords(p.domain.design.shape, 2.5, (0.0, 0.0, 0.0))


def test_every_row_is_self_equilibrated():
    p = load_scene(_relief(_cantilever()))
    R = resultants(p.basis.F, _coords(p), torch.zeros(3, dtype=torch.float64))
    assert R.abs().max() < 1e-9 * p.basis.F.abs().max()
    plain = load_scene(_cantilever())
    R0 = resultants(plain.basis.F, _coords(plain), torch.zeros(3, dtype=torch.float64))
    assert R0.abs().max() > 0.5  # without the block the rows are not balanced
    assert p.basis.names == plain.basis.names and torch.equal(p.basis.fixed, plain.basis.fixed)
    assert all(torch.equal(a.mean, b.mean) for a, b in zip(p.cases, plain.cases, strict=True))


def test_relief_is_the_generic_function_on_the_plain_rows():
    plain = build_scene(_cantilever())
    b = build_scene(_relief(_cantilever()))
    want = inertia_relief(
        plain.problem.basis.F,
        [b.regions["root"].nodes, b.regions["tip"].nodes],
        [10.0, 5.0],
        node_coords(b.problem.domain.design.shape, 2.5, (0.0, 0.0, 0.0)),
    )
    assert torch.equal(b.problem.basis.F, want)


def test_relief_takes_the_masses_in_file_order():
    raw = _relief(_cantilever())
    raw["inertia_relief"]["masses"].reverse()
    b = build_scene(raw)
    want = inertia_relief(
        build_scene(_cantilever()).problem.basis.F,
        [b.regions["tip"].nodes, b.regions["root"].nodes],
        [5.0, 10.0],
        _coords(b.problem),
    )
    assert torch.equal(b.problem.basis.F, want)


def _far(r):
    r["regions"].update(far={"box": {"min_mm": [30, 0, 0], "max_mm": [40, 20, 20]}})
    r["inertia_relief"]["masses"][0].update(region="far")


def _line(r):
    r["regions"].update(
        a={"box": {"min_mm": [0, 0, 0], "max_mm": [30, 10, 20]}},
        b={"box": {"min_mm": [30, 10, 0], "max_mm": [60, 20, 20]}},
        line={"shared_nodes": ["a", "b"]},
    )
    r["roles"]["keep_solid"].extend(["a", "b"])
    r["inertia_relief"].update(masses=[{"region": "line", "mass_g": 1.0}])


def _mass(i, **kw):
    return lambda r: r["inertia_relief"]["masses"][i].update(**kw)


M0 = "inertia_relief.masses[0]"


@pytest.mark.parametrize(
    "edit, field",
    [
        (_mass(0, mass_g=0.0), f"{M0}.mass_g"),
        (_mass(0, mass_g=-1.0), f"{M0}.mass_g"),
        (_mass(0, region="nowhere"), f"{M0}.region"),
        (_mass(1, extra=1), "inertia_relief.masses[1].extra"),
        (lambda r: r["inertia_relief"].update(masses=[]), "inertia_relief.masses"),
        (lambda r: r["inertia_relief"].update(masses={"region": "root"}), "inertia_relief.masses"),
        (lambda r: r["inertia_relief"].update(extra=1), "inertia_relief.extra"),
        (lambda r: r.update(inertia_relief=[]), "inertia_relief"),
        (_far, f"{M0}.region"),  # not on solid
        (_line, "inertia_relief.masses"),  # on one line
    ],
)  # fmt: skip
def test_bad_relief_names_the_field(edit, field):
    raw = _relief(_cantilever())
    edit(raw)
    with pytest.raises(SceneError) as e:
        load_scene(raw)
    assert e.value.field == field and str(e.value).startswith(f"{field}: ")


def test_a_mass_partly_off_solid_is_refused_by_its_own_field():
    raw = _relief(_cantilever())
    raw["regions"]["over"] = {"box": {"min_mm": [0, 0, 0], "max_mm": [10, 20, 20]}}  # root + design
    raw["inertia_relief"]["masses"][1].update(region="over")
    with pytest.raises(SceneError) as e:
        load_scene(raw)
    assert e.value.field == "inertia_relief.masses[1].region"


@pytest.mark.parametrize("scene", [COOLER, HEATED])
def test_relief_is_elasticity_only(scene):
    raw = read_yaml(scene)
    region = next(iter(raw["regions"]))
    raw["inertia_relief"] = {"masses": [{"region": region, "mass_g": 1.0}]}
    with pytest.raises(SceneError) as e:
        load_scene(raw, scene.parent)
    assert e.value.field == "inertia_relief" and "elasticity only" in str(e.value)


def test_json_schema_takes_the_block():
    jsonschema.validate(_relief(_cantilever()), scene_json_schema())
    for edit in (
        lambda r: r["inertia_relief"]["masses"][0].update(mass_g=0.0),
        lambda r: r["inertia_relief"].update(masses=[]),
        lambda r: r["inertia_relief"].update(extra=1),
    ):
        bad = _relief(_cantilever())
        edit(bad)
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(bad, scene_json_schema())


def _summary(raw: dict, tmp_path: Path, shown: dict | None = None) -> str:
    """The confirmation summary of `raw` built from a file; `shown` (default `raw`) is the parsed
    scene the summary reads."""
    path = tmp_path / "free.yaml"
    path.write_text(yaml.safe_dump(raw, sort_keys=False))
    return conditions_summary(build_scene(path), read_yaml(path) if shown is None else shown, path)


HEAD = (
    "free body (inertia relief): every load is balanced by the inertia of 15 g of lumped "
    "masses (the design's own mass is left out); "
)
MINIMAL = HEAD + "the supports then carry next to no reaction"


def test_summary_says_the_free_body_held_by_a_full_support(tmp_path):
    text = _summary(_relief(_cantilever()), tmp_path)  # root fully clamped: 81 nodes
    assert (
        HEAD + "the supports fix 81 nodes (not a single three_node_clamp), so they can still "
        "carry reactions, and relief forces on fixed nodes go into the supports"
    ) in text
    assert "next to no reaction" not in text
    assert "  root: 10 g on 81 nodes\n    81 mass nodes are fixed: their relief goes into the " \
        "support" in text  # fmt: skip
    assert "  tip: 5 g on 25 nodes\n" in text and text.count("mass nodes are fixed") == 1
    assert "loaded nodes are fixed" not in text  # the tip load is off the clamped root
    lines = text.splitlines()
    assert lines.index("cases:") > next(i for i, s in enumerate(lines) if s.startswith("free body"))
    assert "free body" not in conditions_summary(build_scene(CANTILEVER), read_yaml(CANTILEVER),
                                                 CANTILEVER)  # fmt: skip


def test_summary_claims_no_reaction_only_for_minimal_supports(tmp_path):
    raw = _relief(_cantilever())
    shown = copy.deepcopy(raw)
    shown["supports"][0]["nodes"] = "three_node_clamp"  # the wording follows the file's supports
    assert MINIMAL + ", except the relief on fixed mass nodes" in _summary(raw, tmp_path, shown)
    shown["supports"].append({"region": "tip", "fix": ["x", "y", "z"]})  # one full support
    assert "next to no reaction" not in _summary(raw, tmp_path, shown)


CLAMP = {"fix": ["x", "y", "z"], "nodes": "three_node_clamp"}


def test_two_clamps_are_not_a_minimal_support(tmp_path):
    raw = _relief(_cantilever())  # two clamps far apart: real reactions under balanced loads
    raw["regions"]["root_cells"] = {"box": {"min_mm": [0, 0, 0], "max_mm": [2.5, 20, 20]}}
    raw["regions"]["tip_cells"] = {"box": {"min_mm": [57.5, 0, 0], "max_mm": [60, 20, 20]}}
    raw["roles"]["keep_solid"].append("tip_cells")
    raw["supports"] = [{"region": "root_cells", **CLAMP}, {"region": "tip_cells", **CLAMP}]
    text = _summary(raw, tmp_path)
    assert "next to no reaction" not in text
    assert (
        HEAD + "the supports fix 6 nodes (not a single three_node_clamp), so they can still "
        "carry reactions, and relief forces on fixed nodes go into the supports"
    ) in text


def test_summary_says_applied_loads_on_fixed_nodes_go_into_the_supports(tmp_path):
    raw = _relief(_cantilever())
    raw["loads"]["push"] = {"region": "root", "force_N": [1.0, 0.0, 0.0]}  # on the clamped face
    text = _summary(raw, tmp_path)
    assert "  81 loaded nodes are fixed: the applied loads on them go into the supports too" in text


def test_summary_of_a_free_body_on_a_three_node_clamp(tmp_path):
    raw = _relief(_cantilever())
    # a clamp picks from a region's cells, so a box over the root layer (a face is refused)
    raw["regions"]["root_cells"] = {"box": {"min_mm": [0, 0, 0], "max_mm": [2.5, 20, 20]}}
    raw["supports"] = [
        {"region": "root_cells", "fix": ["x", "y", "z"], "nodes": "three_node_clamp"}
    ]
    text = _summary(raw, tmp_path)
    assert MINIMAL + ", except the relief on fixed mass nodes\n" in text
    # two of the L's corners are on the x = 0 face, where the root mass sits
    assert "  root: 10 g on 81 nodes\n    2 mass nodes are fixed: their relief goes into the " \
        "support" in text  # fmt: skip


def test_a_clamp_off_the_masses_claims_next_to_no_reaction(tmp_path):
    raw = _relief(_cantilever())
    raw["regions"]["mid"] = {"box": {"min_mm": [27.5, 0, 0], "max_mm": [32.5, 20, 20]}}
    raw["roles"]["keep_solid"].append("mid")
    raw["supports"] = [{"region": "mid", **CLAMP}]  # three nodes of the top face mid-span
    text = _summary(raw, tmp_path)
    assert MINIMAL + "\n" in text and "are fixed" not in text
