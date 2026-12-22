"""`trabec.agent.edit`: the agent's edit of a scene, the engine's own diff and its warnings.

The agent is a fake runner everywhere: it returns a scene the test edited itself."""

import copy
import json

import pytest
import trimesh
import yaml

from tests.agent.test_draft import METRES, SCENES, Runner
from trabec.agent import draft as d
from trabec.agent import edit as e
from trabec.agent.run_summary import summarise_run
from trabec.problem.scene import build_scene, parse_yaml
from trabec.problem.scene_confirm import conditions_digest, confirmation_state, write_confirmation

BRACKET = SCENES / "wall_bracket.yaml"


def _copy(tmp_path, source=BRACKET, name="scene.yaml"):
    path = tmp_path / name
    path.write_text(source.read_text())
    return path


def _raw(path=BRACKET):
    return parse_yaml(path.read_text())


def _reply(raw, reason="as asked", **over):
    return yaml.safe_dump(raw | {"reason": reason} | over, sort_keys=False)


def _heavier(raw):
    raw = copy.deepcopy(raw)
    raw["loads"]["lug"]["force_N"] = [0.0, 0.0, -200.0]
    return raw


def test_an_edit_is_the_agents_scene_and_the_engines_diff(tmp_path):
    path = _copy(tmp_path)
    text = path.read_text()
    run = Runner(_reply(_heavier(_raw())))
    got = e.edit_scene(path, "double the load", runner=run)
    assert got.diff[0] == "changed loads.lug.force_N: [0, 0, -100] -> [0, 0, -200]"
    assert [line.split(":")[0] for line in got.diff[1:]] == [
        "added provenance.said", "added provenance.photo"]  # fmt: skip
    out = parse_yaml(got.yaml_text)
    assert out["provenance"]["author"] == "agent" and "confirmation" not in out
    assert out["provenance"]["said"] == "edit: double the load"
    assert got.reason in got.yaml_text.splitlines()[0]
    assert (got.physics, got.attempts, got.warnings) == ("elasticity", 1, [])
    assert path.read_text() == text  # only read


def test_the_prompt_has_the_scene_the_schema_and_the_other_physics(tmp_path):
    run = Runner(_reply(_heavier(_raw())))
    e.edit_scene(_copy(tmp_path), "하중을 두 배로", runner=run, run="NOT A RESULT: x")
    prompt = run.calls[0][0]
    for part in ("하중을 두 배로", BRACKET.read_text(), "NOT A RESULT: x",
                 "keep_out clearance", "move together"):  # fmt: skip
        assert part in prompt
    schema = json.loads(prompt.split("<schema>")[1].split("</schema>")[0])
    assert "confirmation" not in schema["properties"]
    samples = prompt.split("Examples of the format")[1]
    assert "physics: [conduction]" in samples and "physics: [thermoelastic]" in samples
    assert "physics: [elasticity]" not in samples


def test_a_refused_edit_goes_back_with_its_error(tmp_path):
    raw = _heavier(_raw())
    run = Runner(_reply(raw, units=METRES), _reply(raw))
    got = e.edit_scene(_copy(tmp_path), "double the load", runner=run)
    assert got.attempts == 2 and "units.length" in run.calls[1][0]


@pytest.mark.parametrize("style", ["block", "flow"])
def test_a_confirmed_scene_loses_its_confirmation_and_keeps_its_comments(tmp_path, style):
    path = _copy(tmp_path)
    if style == "block":
        write_confirmation(
            path, "Test Person", digest=conditions_digest(_raw(), tmp_path), via="terminal"
        )
    else:
        raw = _raw()
        block = {
            "by": "Test Person",
            "at": "2026-12-23",
            "digest": conditions_digest(raw, tmp_path),
        }
        path.write_text(json.dumps(raw | {"confirmation": block}))
    old = parse_yaml(path.read_text())
    assert confirmation_state(old, tmp_path) == "confirmed"
    run = Runner(_reply(_heavier(old)))  # the agent even sends the block back
    got = e.edit_scene(path, "double the load", runner=run)
    prompt = run.calls[0][0]
    assert "Test Person" not in prompt
    assert ("# x < pad_t 5" in prompt) == (style == "block")
    out = parse_yaml(got.yaml_text)
    assert confirmation_state(out, tmp_path) == "unconfirmed"
    assert any(line.startswith("removed confirmation") for line in got.diff)


def test_a_human_scene_becomes_the_agents(tmp_path):
    raw = _raw()
    raw["provenance"] = {"author": "human"}
    path = tmp_path / "scene.yaml"
    path.write_text(yaml.safe_dump(raw))
    raw["provenance"] = {"author": "human", "assumed": ["nothing"]}
    got = e.edit_scene(path, "double the load", runner=Runner(_reply(_heavier(raw))))
    assert "changed provenance.author: human -> agent" in got.diff


def test_nothing_changed_is_said_even_with_other_provenance_or_number_style(tmp_path):
    raw = _raw()
    raw["geometry"]["h_mm"] = 5
    raw["provenance"] = {"author": "agent"}
    got = e.edit_scene(_copy(tmp_path), "make it sing", runner=Runner(_reply(raw, "cannot sing")))
    assert (got.diff, got.yaml_text, got.reason) == ([], "", "cannot sing")


# the diff


def test_the_diff_names_what_came_went_and_changed():
    old = _raw()
    new = copy.deepcopy(old)
    del new["regions"]["cable"]
    new["regions"]["void"] = {"union": ["hole_0", "bore"]}
    new["regions"]["pad_0"]["cylinder"]["r_mm"] = 10
    new["roles"]["keep_solid"] = ["lug", *old["roles"]["keep_solid"][:3], "extra"]  # reordered
    new["supports"][1]["nodes"] = "all"
    new["supports"].append({"region": "bolt_0_wall", "temperature_K": 293.0})
    got = e.scene_diff(old, new)
    assert set(got) == {
        "removed regions.cable: {cylinder: {axis: y, centre_mm: [30, 20, 30], r_mm: 6}}",
        "changed regions.void.union: [hole_0, hole_1, hole_2, hole_3, bore, cable] -> "
        "[hole_0, bore]",
        "changed regions.pad_0.cylinder.r_mm: 9 -> 10",
        "removed roles.keep_solid: bolt_3",
        "added roles.keep_solid: extra",
        "added supports[bolt_1_wall].nodes: all",
        "added supports[bolt_0_wall #2]: {region: bolt_0_wall, temperature_K: 293}",
    }
    assert e.scene_diff(old, copy.deepcopy(old)) == []


def test_the_diff_shows_small_changes_in_full_and_no_engine_lines():
    old = {"a": 7.0294372515, "provenance": {"assumed": ["x", f"{d.ENGINE}grid"]}}
    new = {"a": 7.0294372516, "provenance": {"assumed": ["y"]}}
    assert e.scene_diff(old, new) == [
        "changed a: 7.0294372515 -> 7.0294372516",
        "removed provenance.assumed: x",
        "added provenance.assumed: y",
    ]


# the warnings


def _moved_pad(raw):
    """One bolt's pad moves inwards; its clearance and wall face do not follow."""
    raw = copy.deepcopy(raw)
    raw["regions"]["pad_0"]["cylinder"]["centre_mm"] = [22.5, 10.0, 10.0]
    raw["regions"]["bolt_0_wall"] = {"face": "-x", "within": "foot_print"}
    raw["regions"]["foot_print"] = {"box": {"min_mm": [0, 2, 2], "max_mm": [5, 18, 18]}}
    return raw


def test_a_support_left_behind_is_warned_about_and_stays_in_the_file(tmp_path):
    path = _copy(tmp_path)
    got = e.edit_scene(path, "move a pad", runner=Runner(_reply(_moved_pad(_raw()))))
    assert got.warnings == ["support on bolt_0_wall: its region touches no keep_solid cell"]
    assert e.WARNING + got.warnings[0] in parse_yaml(got.yaml_text)["provenance"]["assumed"]
    # a second edit that leaves it so keeps the warning; one that mends it drops it
    path.write_text(got.yaml_text)
    left = parse_yaml(got.yaml_text)
    again = e.edit_scene(path, "double the load", runner=Runner(_reply(_heavier(left))))
    assert again.warnings == got.warnings
    mended = _raw() | {"provenance": left["provenance"]}
    undone = e.edit_scene(path, "undo", runner=Runner(_reply(mended)))
    assert not any("bolt_0_wall" in w for w in undone.warnings)


def test_kept_material_that_falls_apart_is_warned_about(tmp_path):
    raw = _raw()
    raw["regions"]["extra"] = {"box": {"min_mm": [25, 0, 0], "max_mm": [35, 10, 10]}}
    raw["roles"]["keep_solid"].append("extra")
    got = e.edit_scene(_copy(tmp_path), "keep a block", runner=Runner(_reply(raw)))
    assert len(got.warnings) == 1
    assert got.warnings[0].startswith("keep_solid is in 16 separate pieces, 15 before")


def test_a_mass_off_kept_material_is_refused_not_warned_about(tmp_path):
    """The loader is stricter for loads and masses than the warning: the agent must fix those."""
    raw = _raw(SCENES / "drone_frame.yaml")
    raw["geometry"]["h_mm"] = 6.0
    path = tmp_path / "scene.yaml"
    path.write_text(yaml.safe_dump(raw))
    raw["regions"]["lost"] = {"box": {"min_mm": [24, 90, 0], "max_mm": [36, 102, 24]}}
    raw["inertia_relief"]["masses"][0]["region"] = "lost"
    with pytest.raises(d.DraftError, match="'lost' has .* off solid"):
        e.edit_scene(path, "x", runner=Runner(_reply(raw)), max_attempts=1)


# meshes


def _mesh_scene(folder):
    trimesh.creation.box((60, 40, 60)).export(folder / "part.stl")
    raw = _raw()
    raw["geometry"]["source"] = {
        "kind": "mesh", "path": "part.stl", "unit": "mm", "offset_mm": [30, 20, 30]}  # fmt: skip
    path = folder / "scene.yaml"
    path.write_text(yaml.safe_dump(raw))
    return path, raw


def test_a_mesh_scene_keeps_working_from_its_own_folder(tmp_path):
    path, raw = _mesh_scene(tmp_path)
    run = Runner(_reply(_heavier(raw)))
    got = e.edit_scene(path, "double the load", runner=run)
    assert build_scene(parse_yaml(got.yaml_text), tmp_path).source.startswith("mesh part.stl")
    assert "'part.stl'" in run.calls[0][0]


def test_an_edit_may_not_bring_in_a_mesh(tmp_path):
    path, raw = _mesh_scene(tmp_path)
    trimesh.creation.box((60, 40, 60)).export(tmp_path / "other.stl")
    other = _heavier(raw)
    other["geometry"]["source"]["path"] = "other.stl"
    with pytest.raises(d.DraftError, match="introduce a mesh"):
        e.edit_scene(path, "x", runner=Runner(_reply(other)))
    with pytest.raises(d.DraftError, match="introduce a mesh"):
        e.edit_scene(_copy(tmp_path, name="box.yaml"), "x", runner=Runner(_reply(raw)))


def test_unusable_inputs_do_not_reach_the_agent(tmp_path):
    run = Runner("")
    path = _copy(tmp_path)
    for args, says in (((path, " "), "empty"), ((tmp_path / "no.yaml", "x"), "no.yaml"),
                       ((path, "x", tmp_path / "a.txt"), "image")):  # fmt: skip
        with pytest.raises(d.DraftError, match=says):
            e.edit_scene(*args, runner=run)
    path.write_text("a: 1")
    with pytest.raises(d.DraftError, match="not a scene"):
        e.edit_scene(path, "x", runner=run)
    assert run.calls == []


# the run summary


def _run_folder(folder, converged=True, refused=False, finished=True):
    folder.mkdir()
    side = {"mean": 2.0, "std": 0.5}
    docs = {"history": {"options": {"name": "s", "h_mm": 3.0}, "result": {
        "iterations": 9, "converged": converged, "stopped_by": "max_iter"}}}  # fmt: skip
    if finished:
        docs["runtime"] = {"options": {"name": "s", "h_mm": 3.0}, "status": "9 steps, status line"}
        docs["final"] = {"cases": {"push": side | {"weight": 1.0}}}
        docs["check"] = {"ok": False, "components": 2}
        docs["comparison"] = {"overall": {"gain": 0.25}, "cases": {"push": {"gain": 0.3}}}
    if refused:
        docs["final"] = {"refused": True, "reason": "design is not connected"}
        del docs["comparison"]
    for name, doc in docs.items():
        (folder / f"{name}.json").write_text(json.dumps(doc))
    return folder


def test_a_converged_run_is_summarised(tmp_path):
    text = summarise_run(_run_folder(tmp_path / "run"))
    for part in ("9 steps, status line", "push: mean 2, std 0.5", "overall: 0.25", "push: 0.3",
                 '"ok": false', '"components": 2'):  # fmt: skip
        assert part in text
    assert "NOT A RESULT" not in text


@pytest.mark.parametrize(
    ("how", "says"),
    [({"converged": False}, "did not converge (stopped by max_iter)"),
     ({"refused": True}, "refused the 0/1 design: design is not connected"),
     ({"finished": False}, "did not finish")],
)  # fmt: skip
def test_a_run_that_is_no_result_says_so_first(tmp_path, how, says):
    first = summarise_run(_run_folder(tmp_path / "run", **how)).splitlines()[0]
    assert first.startswith("NOT A RESULT") and says in first


def test_a_folder_without_a_run_is_refused(tmp_path):
    with pytest.raises(d.DraftError, match="history.json"):
        summarise_run(tmp_path)
