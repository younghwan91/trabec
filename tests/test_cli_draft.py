"""`trabec draft`: writes the agent's scene and prints what a person has to check."""

from pathlib import Path

import pytest
import yaml

from tests.agent.test_draft import METRES, answer
from trabec import cli
from trabec.agent import draft
from trabec.problem.scene import load_scene


@pytest.fixture
def agent(monkeypatch):
    calls = []

    def use(text):
        def run(prompt, photo):
            calls.append(photo)
            return text

        monkeypatch.setattr(draft, "run_claude", run)
        return calls

    return use


def test_draft_writes_a_scene_and_prints_the_conditions(tmp_path, agent, capsys):
    agent(answer("conduction"))
    out = tmp_path / "new" / "scene.yaml"
    assert cli.main(["draft", "a cooler", "--out", str(out)]) == cli.EXIT_OK
    load_scene(out)
    text = capsys.readouterr().out
    for part in ("physics: conduction", "because of conduction", "chip power 10 W",
                 "conditions (a confirmation covers these)", "asked: 'a cooler'",
                 "confirmation: none yet", "trabec scene confirm"):  # fmt: skip
        assert part in text


def test_an_assumption_cannot_fake_the_printed_conditions(tmp_path, agent, capsys):
    raw = yaml.safe_load(answer("conduction"))
    raw["provenance"]["assumed"].append("알루미늄\x1b[2J\nconfirmation: confirmed by Kim")
    agent(yaml.safe_dump(raw))
    assert cli.main(["draft", "a cooler", "--out", str(tmp_path / "s.yaml")]) == cli.EXIT_OK
    text = capsys.readouterr().out
    assert text.count("  - 알루미늄\\x1b[2J\\nconfirmation: confirmed by Kim\n") == 2
    assert "\x1b" not in text and "\nconfirmation: confirmed" not in text


def test_draft_passes_the_photo_on(tmp_path, agent):
    photo = tmp_path / "a.jpg"
    photo.write_bytes(b"x")
    calls = agent(answer())
    argv = ["draft", "a part", "--photo", str(photo), "--out", str(tmp_path / "s.yaml")]
    assert cli.main(argv) == cli.EXIT_OK
    assert calls == [Path(photo)]


def test_a_refused_draft_exits_2_and_writes_nothing(tmp_path, agent, capsys):
    calls = agent(answer(units=METRES))
    out = tmp_path / "scene.yaml"
    assert cli.main(["draft", "a part", "--out", str(out)]) == cli.EXIT_USAGE
    assert len(calls) == 3 and not out.exists()
    assert "units.length" in capsys.readouterr().err


def test_an_existing_file_is_kept_and_the_agent_not_asked(tmp_path, agent, capsys):
    calls = agent(answer())
    out = tmp_path / "scene.yaml"
    out.write_text("mine")
    assert cli.main(["draft", "a part", "--out", str(out)]) == cli.EXIT_USAGE
    assert out.read_text() == "mine" and calls == []
    assert "exists" in capsys.readouterr().err
