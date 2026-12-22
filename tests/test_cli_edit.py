"""`trabec edit`: a new file, the engine's diff, the conditions and a before/after picture."""

import numpy as np
import pytest
import yaml
from PIL import Image

from tests.agent.test_draft import METRES, SCENES
from tests.agent.test_edit import (
    _copy,
    _heavier,
    _mesh_scene,
    _moved_pad,
    _raw,
    _reply,
    _run_folder,
)
from trabec import cli
from trabec.agent import draft
from trabec.problem.scene import load_scene, parse_yaml
from trabec.viz.overlays import heat_note, render_before_after_png
from trabec.viz.scene import scene_from_problem


@pytest.fixture
def agent(monkeypatch):
    calls = []

    def use(text):
        def run(prompt, photo):
            calls.append((prompt, photo))
            return text

        monkeypatch.setattr(draft, "run_claude", run)
        return calls

    return use


def test_edit_writes_a_new_scene_a_picture_and_the_diff(tmp_path, agent, capsys):
    calls = agent(_reply(_moved_pad(_heavier(_raw()))))
    scene, out = _copy(tmp_path), tmp_path / "new" / "heavier.yaml"
    before = scene.read_bytes()
    run = _run_folder(tmp_path / "run", converged=False)
    argv = ["edit", str(scene), "double the load", "--out", str(out), "--run", str(run)]
    assert cli.main(argv) == cli.EXIT_OK
    text = capsys.readouterr().out
    for part in ("changed loads.lug.force_N: [0, 0, -100] -> [0, 0, -200]", "as asked",
                 "WARNING: support on bolt_0_wall", "conditions (a confirmation covers these)",
                 "confirmation: none yet", f"trabec scene confirm {out}"):  # fmt: skip
        assert part in text
    assert "NOT A RESULT" in calls[0][0]
    load_scene(out)
    assert "confirmation" not in parse_yaml(out.read_text()) and scene.read_bytes() == before
    with Image.open(tmp_path / "new" / "heavier.edit.png") as img:
        assert img.width > img.height


def test_nothing_changed_writes_nothing(tmp_path, agent, capsys):
    agent(_reply(_raw(), "it is like that already"))
    out = tmp_path / "new" / "same.yaml"
    assert cli.main(["edit", str(_copy(tmp_path)), "x", "--out", str(out)]) == cli.EXIT_OK
    text = capsys.readouterr().out
    assert "nothing changed" in text and "it is like that already" in text
    assert not out.parent.exists()


def test_existing_files_are_kept_and_the_agent_not_asked(tmp_path, agent, capsys):
    calls = agent(_reply(_heavier(_raw())))
    scene = _copy(tmp_path)
    (tmp_path / "new.edit.png").write_text("mine")
    for out in (scene, tmp_path / "new.yaml"):
        assert cli.main(["edit", str(scene), "x", "--out", str(out)]) == cli.EXIT_USAGE
        assert "exists" in capsys.readouterr().err
    assert calls == [] and (tmp_path / "new.edit.png").read_text() == "mine"


def test_a_refused_edit_exits_2_and_writes_nothing(tmp_path, agent, capsys):
    calls = agent(_reply(_heavier(_raw()), units=METRES))
    out = tmp_path / "new.yaml"
    assert cli.main(["edit", str(_copy(tmp_path)), "x", "--out", str(out)]) == cli.EXIT_USAGE
    assert len(calls) == 3 and not out.exists()
    assert "units.length" in capsys.readouterr().err


def test_a_mesh_scene_must_stay_with_its_mesh(tmp_path, agent, capsys):
    scene, raw = _mesh_scene(tmp_path)
    calls = agent(_reply(_heavier(raw)))
    away = tmp_path / "away" / "new.yaml"
    assert cli.main(["edit", str(scene), "x", "--out", str(away)]) == cli.EXIT_USAGE
    assert "part.stl" in capsys.readouterr().err and calls == []
    here = tmp_path / "new.yaml"
    assert cli.main(["edit", str(scene), "x", "--out", str(here)]) == cli.EXIT_OK
    load_scene(here)


def test_a_failed_picture_does_not_cost_the_scene(tmp_path, agent, capsys, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("no display")

    monkeypatch.setattr("trabec.viz.overlays.render_before_after_png", broken)
    agent(_reply(_heavier(_raw())))
    out = tmp_path / "new.yaml"
    assert cli.main(["edit", str(_copy(tmp_path)), "x", "--out", str(out)]) == cli.EXIT_OK
    assert out.exists() and "no before/after picture (RuntimeError" in capsys.readouterr().out


def test_the_picture_keeps_both_credits(tmp_path):
    """The bottom left corner of each half has the credit line's ink only when there is one."""
    from dataclasses import replace

    plain = scene_from_problem(load_scene(yaml.safe_load((SCENES / "cantilever.yaml").read_text())))
    credited = replace(plain, credits=("Outline by someone, CC BY 4.0",))

    def corners(spec):
        path = render_before_after_png(spec, spec, tmp_path / "p.png")
        img = np.asarray(Image.open(path)).astype(int)
        h, half = img.shape[0], img.shape[1] // 2
        return [img[h - 30 :, x : x + 250] for x in (0, half)]

    for with_credit, without in zip(corners(credited), corners(plain), strict=True):
        assert np.abs(with_credit - without).max() > 50


def test_heat_is_said_where_it_is_not_drawn():
    """The renderer draws forces and supports only, so the picture has to name the rest."""
    warm, plain = (load_scene(SCENES / f"{n}.yaml") for n in ("heated_bracket", "cantilever"))
    assert "held at a temperature" in heat_note(scene_from_problem(warm))
    assert heat_note(scene_from_problem(plain)) == ""


def test_the_picture_note_names_a_uniform_temperature_change(tmp_path, agent, monkeypatch):
    new = _raw(SCENES / "heated_bracket.yaml")
    warm = next(load for load in new["loads"].values() if "delta_T_K" in load)
    was, warm["delta_T_K"] = warm["delta_T_K"], 33.0
    seen = {}
    monkeypatch.setattr(
        "trabec.viz.overlays.render_before_after_png", lambda *a, **kw: seen.update(kw)
    )
    agent(_reply(new))
    scene = _copy(tmp_path, SCENES / "heated_bracket.yaml")
    argv = ["edit", str(scene), "x", "--out", str(tmp_path / "new.yaml")]
    assert cli.main(argv) == cli.EXIT_OK
    assert [n.split("; ")[1] for n in seen["notes"]] == [
        f"whole body {t:+g} K (not drawn)" for t in (was, 33.0)
    ]
