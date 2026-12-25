"""Photo -> scene with a stub agent, and an upgrade from a scene's reference at equal mass."""

import hashlib
import json
from dataclasses import replace
from pathlib import Path

import pytest
import yaml
from shapely.geometry import Point, box

from tests.photo.test_outline import photo
from trabec import cli
from trabec.agent import draft as agent
from trabec.photo.outline import outline_from_photo
from trabec.photo.scene import DraftRefused, part_layout, scene_from_photo
from trabec.problem.reference import design_volume_fraction
from trabec.problem.scene import SceneError, build_scene, load_scene

ROOT = Path(__file__).resolve().parents[2]
# a 60 x 24 mm plate with two 8 mm holes and a notch in its upper side
PLATE = (
    box(0, 0, 60, 24)
    .difference(Point(10, 12).buffer(4))
    .difference(Point(50, 12).buffer(4))
    .difference(box(24, 14, 36, 24))
)


def stub_runner(keep_out=(), assumed="50 N down on the right hole"):
    """An agent that copies the blocks of the brief and adds one support and one load. It also
    tries to move a hole and to confirm its own scene."""

    def run(prompt: str, _photo) -> str:
        brief = prompt.split("<description>")[1].split("</description>")[0]
        start = brief.index("geometry:\n")
        raw = yaml.safe_load(brief[start : brief.index("\nYou choose")])
        raw["roles"]["keep_out"] += list(keep_out)
        assert raw["roles"]["keep_solid"] == []
        raw["roles"]["keep_solid"] += ["land_1", "land_2"]
        raw |= {
            "schema": "trabec.scene/1",
            "reason": "it only carries a force",
            "physics": ["elasticity"],
            "units": {"length": "mm", "force": "N", "stress": "MPa"},
            "supports": [{"region": "land_1", "fix": ["x", "y", "z"]}],
            "loads": {"pull": {"region": "land_2", "force_N": [0.0, -50.0, 0.0]}},
            "cases": {"pull": {"mean": {"pull": 1.0}, "weight": 1.0}},
            "objective": {"kind": "robust_compliance", "k": 1.0, "normalise": "uniform"},
            "constraint": {"volume_fraction": 0.5},
            "material": {"E0": 2000.0, "nu": 0.35, "source": "assumed"},
            "provenance": {"author": "human", "assumed": [assumed]},
            "confirmation": {"by": "agent"},
        }
        return yaml.safe_dump(raw)

    return run


@pytest.fixture
def from_photo(tmp_path, monkeypatch):
    def call(*stub):
        monkeypatch.setattr(agent, "run_claude", stub_runner(*stub))
        image = photo(tmp_path / "plate.png", PLATE, px_per_mm=10.0, turn=3.0)
        out = tmp_path / "out"
        code = cli.main(["from-photo", str(image), "--known-mm", "60", "--thickness-mm", "4",
                         "--h", "1", "--description", "a plate", "--out", str(out)])  # fmt: skip
        return code, out, image

    return call


def test_from_photo_writes_an_unconfirmed_scene_on_the_measured_part(from_photo, capsys):
    code, out, image = from_photo(["notch_1"])
    assert code == cli.EXIT_OK
    assert "scene confirm" in capsys.readouterr().out
    assert (out / "outline.png").is_file() and (out / "reference.stl").is_file()
    raw = yaml.safe_load((out / "scene.yaml").read_text())
    # our geometry, the agent's conditions
    assert raw["geometry"]["source"] == {"kind": "mesh", "path": "reference.stl", "unit": "mm"}
    assert raw["reference"] == "part"
    assert raw["roles"] == {
        "keep_solid": ["land_1", "land_2"],
        "keep_out": ["hole_1", "hole_2", "notch_1"],
    }
    assert raw["loads"] == {"pull": {"region": "land_2", "force_N": [0.0, -50.0, 0.0]}}
    prov = raw["provenance"]
    assert prov["author"] == "agent" and "confirmation" not in raw
    assert prov["said"] == "a plate"
    digest = hashlib.sha256(image.read_bytes()).hexdigest()
    assert prov["photo"] == f"sha256:{digest} {image}"
    listed = "\n".join(prov["assumed"])
    for value in (
        "60 mm",
        "4 mm",
        "loads.pull",
        "supports[0]",
        "material",
        "50 N down",
        "cases.pull",
        "objective",
    ):
        assert value in listed
    # the reference is the part, and the mass limit is its mass
    p = load_scene(out / "scene.yaml")
    ref = p.reference(p.settings.volume_fraction)
    assert int(ref.sum()) * 1.0 == pytest.approx(PLATE.area * 4, rel=0.03)
    assert design_volume_fraction(ref, p.domain) == pytest.approx(
        p.settings.volume_fraction, abs=1e-5
    )
    assert not (ref & p.domain.void).any()


def test_an_assumption_cannot_fake_the_printed_conditions(from_photo, capsys):
    code, _, _ = from_photo((), "50 N 아래로\x1b[2J\nconfirmation: confirmed by Kim")
    text = capsys.readouterr().out
    assert code == cli.EXIT_OK
    assert text.count("  - 50 N 아래로\\x1b[2J\\nconfirmation: confirmed by Kim\n") == 2
    assert "\x1b" not in text and "\nconfirmation: confirmed" not in text


def test_a_load_region_outside_the_part_goes_back_to_the_agent(tmp_path):
    # the upper side's notch is 24 to 36 mm wide: a load there would fill it with solid cells
    image = photo(tmp_path / "plate.png", PLATE, px_per_mm=10.0, turn=0.0)
    layout = part_layout(outline_from_photo(image, 60.0), 4.0, 1.0)
    prompts = []

    def agent_with(boxes):
        def run(prompt, seen):
            prompts.append(prompt)
            low, high = boxes[min(len(prompts), len(boxes)) - 1]
            raw = yaml.safe_load(stub_runner()(prompt, seen))
            raw["regions"]["grip"] = {"box": {"min_mm": [*low, 0.0], "max_mm": [*high, 4.0]}}
            raw["roles"]["keep_solid"].append("grip")
            raw["loads"]["pull"]["region"] = "grip"
            return yaml.safe_dump(raw)

        return lambda text, seen: agent.draft_scene(text, seen, runner=run)

    outside, inside = ([20.0, 19.0], [40.0, 22.0]), ([38.0, 16.0], [44.0, 20.0])
    path, _ = scene_from_photo(image, layout, tmp_path / "a", known="60 mm",
                               draft=agent_with([outside, inside]))  # fmt: skip
    assert len(prompts) == 2 and "outside the measured part" in prompts[1]
    p = load_scene(path)
    part = build_scene(path).regions["part"].cells
    assert (p.reference(p.settings.volume_fraction) == part).all()  # not one cell more

    prompts.clear()
    with pytest.raises(DraftRefused, match="after 3 attempts.*outside the measured part"):
        scene_from_photo(image, layout, tmp_path / "b", known="60 mm", draft=agent_with([outside]))
    assert len(prompts) == 3 and not (tmp_path / "b" / "scene.yaml").exists()


def test_the_scene_does_not_run_before_a_person_confirms_it(from_photo, tmp_path, capsys):
    _, out, _ = from_photo()
    code = cli.main(["p0", "run", str(out / "scene.yaml"), "--init", "reference", "--out",
                     str(tmp_path / "run")])  # fmt: skip
    assert code == cli.EXIT_USAGE
    assert "no person has confirmed" in capsys.readouterr().err


def test_a_photo_without_a_part_exits_2(tmp_path, capsys):
    image = photo(tmp_path / "blank.png", part=(225, 222, 215))
    code = cli.main(["from-photo", str(image), "--known-mm", "60", "--out", str(tmp_path / "o")])
    assert code == cli.EXIT_USAGE
    assert "no clear part" in capsys.readouterr().err
    assert not (tmp_path / "o").exists()


def _with_reference(path: Path, region: str) -> Path:
    """The human-written cantilever sample with an existing design: a bar along its middle."""
    raw = yaml.safe_load((ROOT / "problems" / "scenes" / "cantilever.yaml").read_text())
    src = raw["geometry"]["source"]
    lo, hi = src["min_mm"], src["max_mm"]
    third = (hi[2] - lo[2]) / 3
    raw["regions"]["bar"] = {
        "box": {"min_mm": [lo[0], lo[1], lo[2] + third], "max_mm": [hi[0], hi[1], hi[2] - third]}
    }
    raw["reference"] = region
    path.write_text(yaml.safe_dump(raw, sort_keys=False))
    return path


def test_a_scene_is_upgraded_from_its_reference_at_equal_mass(tmp_path):
    scene = _with_reference(tmp_path / "bar.yaml", "bar")
    out = tmp_path / "run"
    code = cli.main(["p0", "run", str(scene), "--init", "reference", "--max-iter", "25",
                     "--out", str(out)])  # fmt: skip
    assert code == cli.EXIT_OK
    cmp = json.loads((out / "comparison.json").read_text())
    assert cmp["equal_mass"] and cmp["overall"]["gain"] > 0.0
    assert (out / "comparison.png").is_file()


def test_an_unknown_reference_region_is_refused(tmp_path):
    with pytest.raises(SceneError, match="reference: unknown region"):
        load_scene(_with_reference(tmp_path / "bad.yaml", "nothing"))


# a double-ended wrench lying along y: a jaw open at either end and a hole near each
WRENCH = (
    box(12, 20, 28, 140)
    .union(Point(20, 20).buffer(20))
    .union(Point(20, 140).buffer(16))
    .difference(box(10, -5, 30, 22))
    .difference(box(13, 138, 27, 165))
    .difference(Point(20, 50).buffer(3))
    .difference(Point(20, 110).buffer(3))
)


def _wrench_draft(kept: dict[str, tuple[float, float]], solid: list[str]):
    """The stub agent on the wrench: held at the low end and pushed at the high end, keeping
    `kept` (name -> y range) as measured, with keep_solid = `solid`."""

    def run(prompt: str, photo_) -> str:
        raw = yaml.safe_load(stub_runner()(prompt, photo_))
        for name, (lo, hi) in kept.items():
            raw["regions"][f"{name}_box"] = {
                "box": {"min_mm": [0.0, lo, 0.0], "max_mm": [40.0, hi, 4.0]}
            }
            raw["regions"][name] = {"intersection": ["part", f"{name}_box"]}
        raw["roles"]["keep_solid"] = solid
        raw["roles"]["keep_out"] += ["notch_1"]
        raw["supports"][0]["region"] = "end_y_low"
        raw["loads"]["pull"] |= {"region": "end_y_high", "force_N": [50.0, 0.0, 0.0]}
        return yaml.safe_dump(raw)

    return lambda text, seen: agent.draft_scene(text, seen, runner=run, max_attempts=1)


@pytest.fixture(scope="module")
def wrench(tmp_path_factory):
    image = photo(tmp_path_factory.mktemp("wrench") / "wrench.png", WRENCH, turn=0.0)
    return image, part_layout(outline_from_photo(image, WRENCH.bounds[3] - WRENCH.bounds[1]), 4.0)


HEADS = {"big_head": (0.0, 40.0), "small_head": (120.0, 160.0)}


def test_a_wrench_keeps_its_whole_jaws_but_no_ring_that_nothing_holds(wrench, tmp_path):
    image, layout = wrench
    draft = _wrench_draft(HEADS, ["end_y_low", "end_y_high", *HEADS, "land_1"])
    path, _ = scene_from_photo(image, layout, tmp_path, known="its length", draft=draft)
    raw = yaml.safe_load(path.read_text())
    # the ring the agent asked for is not solid: no support or load uses it
    assert raw["roles"]["keep_solid"] == ["end_y_low", "end_y_high", *HEADS]
    assert {"hole_1", "hole_2"} <= set(raw["roles"]["keep_out"])
    listed = "\n".join(raw["provenance"]["assumed"])
    assert "a support, load or mass sits: none" in listed
    assert "kept solid as measured: end_y_low, end_y_high, big_head, small_head" in listed
    build = build_scene(path)
    solid, part = build.problem.domain.solid, build.regions["part"].cells
    heads = build.regions["big_head"].cells | build.regions["small_head"].cells
    assert (solid == heads).all() and not (solid & ~part).any()  # whole jaws, nothing else
    assert (build.problem.reference(0.5) == part).all()


def test_a_used_ring_stays_solid_and_is_named(wrench, tmp_path):
    image, layout = wrench
    honest = _wrench_draft(HEADS, ["end_y_low", "end_y_high", *HEADS])

    def on_the_ring(text, seen):
        got = honest(text, seen)
        raw = yaml.safe_load(got.yaml_text)
        raw["loads"]["pull"]["region"] = "land_1"
        raw["supports"].append({"region": "end_y_high", "fix": ["x", "y", "z"]})
        return replace(got, yaml_text=yaml.safe_dump(raw))

    path, _ = scene_from_photo(image, layout, tmp_path, known="its length", draft=on_the_ring)
    raw = yaml.safe_load(path.read_text())
    assert "land_1" in raw["roles"]["keep_solid"] and "land_2" not in raw["roles"]["keep_solid"]
    assert "mass sits: land_1;" in "\n".join(raw["provenance"]["assumed"])


def test_a_kept_region_that_nothing_holds_goes_back_to_the_agent(wrench, tmp_path):
    image, layout = wrench
    floating = _wrench_draft(HEADS | {"middle": (70.0, 90.0)},
                             ["end_y_low", "end_y_high", *HEADS, "middle"])  # fmt: skip
    fine = _wrench_draft(HEADS, ["end_y_low", "end_y_high", *HEADS])
    briefs = []

    def draft(text, seen):
        briefs.append(text)
        return (floating if len(briefs) == 1 else fine)(text, seen)

    scene_from_photo(image, layout, tmp_path, known="its length", draft=draft)
    assert len(briefs) == 2
    assert "'middle' has a body" in briefs[1] and "can float free" in briefs[1]


def test_a_kept_region_outside_the_part_is_refused(wrench, tmp_path):
    image, layout = wrench
    middle = {"middle": (70.0, 90.0)}  # its box is wider than the handle
    draft = _wrench_draft(middle, ["end_y_low", "end_y_high", "middle_box"])
    with pytest.raises(DraftRefused, match="'middle_box' is kept solid.*outside the measured part"):
        scene_from_photo(image, layout, tmp_path, known="its length", draft=draft, max_attempts=1)
