"""`trabec.agent.draft`: an agent's answer becomes a scene only through the engine's loader.

The agent is a fake runner everywhere; the default runner is tested against a fake `claude`
executable, so nothing here calls a model."""

import json
import stat
from pathlib import Path

import pytest
import yaml

from trabec.agent import draft as d
from trabec.problem.scene import build_scene, parse_yaml
from trabec.problem.scene_confirm import SceneUnconfirmed, require_confirmed
from trabec.problem.scene_schema import LOAD_KINDS, PHYSICS, SELECTORS

ROOT = Path(__file__).resolve().parents[2]
SCENES = ROOT / "problems" / "scenes"
SAMPLES = {
    "elasticity": "cantilever.yaml",
    "conduction": "chip_cooler.yaml",
    "thermoelastic": "heated_bracket.yaml",
}


METRES = {"length": "m", "force": "N", "stress": "MPa"}


def answer(sample="elasticity", **over) -> str:
    """What an agent would send: a sample scene with `reason`, some blocks replaced (None: gone)."""
    raw = yaml.safe_load((SCENES / SAMPLES[sample]).read_text())
    raw["reason"] = f"because of {sample}"
    raw |= over
    return yaml.safe_dump({k: v for k, v in raw.items() if v is not None}, sort_keys=False)


class Runner:
    """Gives the answers in turn (the last one again) and keeps what it was asked."""

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def __call__(self, prompt, photo):
        self.calls.append((prompt, photo))
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


@pytest.mark.parametrize("physics", PHYSICS)
def test_each_physics_is_accepted(physics):
    run = Runner(answer(physics))
    got = d.draft_scene("a part", runner=run)
    assert (got.physics, got.reason, got.attempts) == (physics, f"because of {physics}", 1)
    raw = parse_yaml(got.yaml_text)
    assert build_scene(raw).physics == physics
    assert raw["provenance"]["author"] == "agent" and raw["provenance"]["said"] == "a part"
    assert raw["provenance"]["assumed"] == got.assumed != []
    assert got.reason in got.yaml_text.splitlines()[0]


def test_a_refused_scene_is_sent_back_with_its_error():
    run = Runner(answer(units=METRES), answer())
    got = d.draft_scene("a part", runner=run)
    assert got.attempts == 2 and got.physics == "elasticity"
    first, second = (c[0] for c in run.calls)
    assert "units.length" in second and "length: m\n" in second  # the error and the answer
    assert "units.length:" not in first and first in second


def test_refused_after_three_attempts_with_every_error():
    run = Runner(answer(units=METRES), "not a scene", answer(loads={}))
    with pytest.raises(d.DraftError) as err:
        d.draft_scene("a part", runner=run)
    assert len(run.calls) == 3 and len(err.value.errors) == 3
    for part in ("units.length", "mapping", "loads"):
        assert part in str(err.value)


def test_a_confirmation_block_is_stripped_and_the_author_forced():
    raw = yaml.safe_load(answer())
    raw["provenance"]["author"] = "human"
    block = {"by": "x", "at": "2026-12-22", "digest": "sha256:" + "0" * 64}
    got = d.draft_scene("a part", runner=Runner(yaml.safe_dump(raw | {"confirmation": block})))
    out = parse_yaml(got.yaml_text)
    assert "confirmation" not in got.yaml_text and out["provenance"]["author"] == "agent"
    with pytest.raises(SceneUnconfirmed):
        require_confirmed(out, "scene.yaml")


@pytest.mark.parametrize("assumed", [[], None, [" "]])
def test_empty_assumed_is_refused(assumed):
    run = Runner(answer(provenance={"author": "agent", "assumed": assumed}))
    with pytest.raises(d.DraftError, match="provenance.assumed"):
        d.draft_scene("a part", runner=run)
    assert len(run.calls) == 3


@pytest.mark.parametrize(
    ("over", "field"),
    [
        ({"reason": None}, "reason"),
        ({"physics": ["elasticity", "conduction"]}, "physics"),
        ({"physics": ["magnetism"]}, "physics"),
        ({"provenance": "me"}, "provenance"),
    ],
)
def test_other_refusals_name_the_field(over, field):
    with pytest.raises(d.DraftError, match=field):
        d.draft_scene("a part", runner=Runner(answer(**over)), max_attempts=1)


def test_a_mesh_and_a_huge_grid_are_refused_before_building():
    raw = yaml.safe_load(answer())
    mesh = {"source": {"kind": "mesh", "path": "a.stl", "unit": "mm"}, "h_mm": 1.0}
    with pytest.raises(d.DraftError, match="geometry.source.kind"):
        d.draft_scene("a", runner=Runner(answer(geometry=mesh)), max_attempts=1)
    fine = raw["geometry"] | {"h_mm": 1e-3}
    with pytest.raises(d.DraftError, match="geometry.h_mm"):
        d.draft_scene("a", runner=Runner(answer(geometry=fine)), max_attempts=1)


def test_fenced_yaml_and_a_multi_line_reason():
    text = f"Here it is.\n```yaml\n{answer(reason='one\ntwo')}```\nDone."
    assert d.draft_scene("a part", runner=Runner(text)).reason == "one two"


def test_the_prompt_carries_the_schema_and_two_examples_but_no_confirmation():
    run = Runner(answer())
    d.draft_scene("선반 브래킷", runner=run)
    prompt = run.calls[0][0]
    for word in (*PHYSICS, *SELECTORS, *(k for v in LOAD_KINDS.values() for k in v), "keep_out"):
        assert word in prompt
    assert "선반 브래킷" in prompt
    schema = json.loads(prompt.split("<schema>")[1].split("</schema>")[0])
    assert "confirmation" not in schema["properties"]
    examples = d.example_scenes()
    assert len(examples) == 2 and all(e in prompt for e in examples)
    assert len({tuple(yaml.safe_load(e)["physics"]) for e in examples}) == 2


def test_every_physics_has_a_line_of_guidance():
    assert set(d.PHYSICS_WHEN) == set(PHYSICS)


def test_photo(tmp_path):
    photo = tmp_path / "part.png"
    with pytest.raises(d.DraftError, match="part.png"):
        d.draft_scene("a part", photo, runner=Runner(answer()))
    photo.write_bytes(b"x")
    run = Runner(answer())
    got = d.draft_scene("a part", photo, runner=run)
    assert run.calls[0][1] == photo
    assert parse_yaml(got.yaml_text)["provenance"]["photo"] == str(photo)
    secret = tmp_path / ".env"
    secret.write_text("x")
    with pytest.raises(d.DraftError, match="image"):
        d.draft_scene("a part", secret, runner=run)


def test_a_blank_description_is_refused():
    with pytest.raises(d.DraftError, match="description"):
        d.draft_scene("  ", runner=Runner(answer()))


# the default runner, against a fake `claude`


@pytest.fixture
def fake_claude(tmp_path, monkeypatch):
    """A `claude` on PATH that records its arguments, stdin and folder and prints `reply`."""
    folder = tmp_path / "bin"
    folder.mkdir()

    def make(reply: str, code: int = 0) -> Path:
        (folder / "reply").write_text(reply)
        exe = folder / "claude"
        exe.write_text(
            f"#!/usr/bin/env python3\nimport json, os, sys\nseen = {str(folder / 'seen')!r}\n"
            "json.dump({'argv': sys.argv[1:], 'stdin': sys.stdin.read(),"
            " 'files': os.listdir('.')}, open(seen, 'w'))\n"
            f"print(open({str(folder / 'reply')!r}).read())\nsys.exit({code})\n"
        )
        exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
        monkeypatch.setenv("PATH", str(folder), prepend=":")
        return folder / "seen"

    return make


def _result(text, **more):
    return json.dumps({"type": "result", "is_error": False, "result": text} | more)


def test_run_claude_without_a_photo_has_no_tools(fake_claude, monkeypatch):
    monkeypatch.delenv("TRABEC_AGENT_MODEL", raising=False)
    seen = fake_claude(_result("hello"))
    assert d.run_claude("the prompt", None) == "hello"
    got = json.loads(seen.read_text())
    argv = got["argv"]
    assert got["stdin"] == "the prompt" and "-p" in argv
    assert argv[argv.index("--output-format") + 1] == "json"
    assert argv[argv.index("--model") + 1] == d.DEFAULT_MODEL
    assert argv[argv.index("--tools") + 1] == ""


def test_run_claude_with_a_photo_may_only_read_a_copy(fake_claude, tmp_path, monkeypatch):
    monkeypatch.setenv("TRABEC_AGENT_MODEL", "some-model")
    photo = tmp_path / "my part.PNG"
    photo.write_bytes(b"x")
    seen = fake_claude(_result("hello"))
    d.run_claude("the prompt", photo)
    got = json.loads(seen.read_text())
    argv = got["argv"]
    assert argv[argv.index("--tools") + 1] == argv[argv.index("--allowedTools") + 1] == "Read"
    assert argv[argv.index("--model") + 1] == "some-model"
    assert got["files"] == ["photo.png"] and "photo.png" in got["stdin"]
    assert "--restricted" in argv


def test_run_claude_failures_are_clear(fake_claude, monkeypatch):
    fake_claude(_result("Not logged in", is_error=True), code=1)
    with pytest.raises(d.DraftError, match="Not logged in"):
        d.run_claude("p", None)
    fake_claude("garbage")
    with pytest.raises(d.DraftError, match="JSON"):
        d.run_claude("p", None)
    monkeypatch.setattr(d.shutil, "which", lambda name: None)
    with pytest.raises(d.DraftError, match="claude.*PATH"):
        d.run_claude("p", None)


# what the engine adds, and answers or photos that must not escape as tracebacks


@pytest.mark.parametrize("sample", PHYSICS)
def test_the_engine_lists_the_grid_and_every_region(sample):
    raw = yaml.safe_load(answer(sample))
    own = raw["provenance"]["assumed"]
    got = d.draft_scene("a part", runner=Runner(answer(sample)))
    assert got.assumed[: len(own)] == own
    added = got.assumed[len(own) :]
    assert all(a.startswith(d.ENGINE) for a in added)
    heat = [a for a in added if a.startswith(f"{d.ENGINE}temperature of case")]
    assert bool(heat) == (sample != "elasticity")
    added = added[len(heat) :]
    assert f"grid h {raw['geometry']['h_mm']:g} mm" in added[0]
    named = [a.removeprefix(d.ENGINE).split()[1].rstrip(":") for a in added[1:]]
    assert named == list(build_scene(parse_yaml(got.yaml_text)).regions)
    assert set(raw["regions"]) < set(named)
    assert got == d.draft_scene("a part", runner=Runner(answer(sample)))  # deterministic


def test_the_engine_gives_roles_and_dimensions():
    raw = yaml.safe_load(answer())
    raw["regions"] |= {
        "gap": {"box": {"min_mm": [20.0, 0.0, 0.0], "max_mm": [30.0, 10.0, 5.0]}},
        "seam": {"shared_nodes": ["root", "tip_pad"]},
    }
    raw["roles"]["keep_out"] = ["gap"]
    got = d.draft_scene("a part", runner=Runner(yaml.safe_dump(raw, sort_keys=False)))

    def line(name):
        return next(a for a in got.assumed if a.startswith(f"{d.ENGINE}region {name}:"))

    assert "role keep_solid" in line("root") and "2.5 x 20 x 20 mm" in line("root")
    assert "role keep_out" in line("gap") and "10 x 10 x 5 mm" in line("gap")
    assert "no role listed" in line("tip_pad") and "min_mm" in line("tip_pad")
    assert "nodes only" in line("seam")
    assert "60 x 20 x 20 mm" in line("source") and "role design (default)" in line("source")


def test_the_agent_cannot_pass_with_engine_lines_only():
    prov = {"author": "agent", "assumed": [f"{d.ENGINE}all fine"]}
    with pytest.raises(d.DraftError, match="provenance.assumed"):
        d.draft_scene("a", runner=Runner(answer(provenance=prov)), max_attempts=1)


BOMB = "a: &a [1, 1]\nb: &b [*a, *a]\nc: [*b, *b]\n"


@pytest.mark.parametrize("bad", ["a: &a [*a]\n", BOMB, "a: &a 1\n", "a: " + "[" * 5000])
def test_aliases_and_deep_nesting_are_retried(bad):
    got = d.draft_scene("a part", runner=Runner(bad, answer()))
    assert got.attempts == 2


def test_an_alias_is_refused_before_anything_is_constructed(monkeypatch):
    monkeypatch.setattr(d, "parse_yaml", lambda text: pytest.fail("constructed"))
    with pytest.raises(d.DraftError, match="line 1.*anchor"):
        d.draft_scene("a", runner=Runner(BOMB), max_attempts=1)


@pytest.mark.parametrize("h", [1e-320, 1e-9])
def test_absurd_voxel_sizes_are_retried(h):
    geometry = yaml.safe_load(answer())["geometry"] | {"h_mm": h}
    run = Runner(answer(geometry=geometry), answer())
    assert d.draft_scene("a part", runner=run).attempts == 2
    assert "geometry.h_mm" in run.calls[1][0].split("<error>")[1]


def test_an_integer_too_large_for_a_float_is_retried():
    material = yaml.safe_load(answer())["material"] | {"E0": 10**400}
    run = Runner(answer(material=material), answer())
    assert d.draft_scene("a part", runner=run).attempts == 2


def test_an_unreadable_photo_is_a_clear_error(tmp_path, monkeypatch):
    photo = tmp_path / "part.png"
    photo.write_bytes(b"x")

    def denied(*args, **kwargs):  # chmod 0 does not stop root (the Modal container)
        raise PermissionError(13, "Permission denied")

    run = Runner(answer())
    monkeypatch.setattr(Path, "open", denied)
    with pytest.raises(d.DraftError, match="cannot read the photo.*part.png.*Permission denied"):
        d.draft_scene("a part", photo, runner=run)
    assert run.calls == []
