"""Tests for the studio's plain-language condition assistant (`dashboard/studio/assistant.py`)."""

from __future__ import annotations

import copy
import json
import os
import shutil
import stat
from pathlib import Path

import pytest
import yaml

pytest.importorskip("httpx2")

from dashboard.editor.form import FormError  # noqa: E402
from dashboard.studio import assistant, parts  # noqa: E402
from dashboard.studio.app import create_app  # noqa: E402
from dashboard.studio.confirm import Refused  # noqa: E402
from tests.dashboard.client import BASE, client_of  # noqa: E402
from tests.dashboard.studio import test_page_browser as page  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
ENGINE = (str(Path(__file__).with_name("studio_engine.py")),)


def _box_scene() -> dict:
    return parts.blank([80.0, 20.0, 20.0], name="demo_bar")


def _answer(form: dict, summary: str = "Updated load", assumed: list[str] | None = None) -> str:
    return json.dumps({"form": form, "summary": summary, "assumed": assumed or ["g = 9.81 m/s^2"]})


def _make_fake_claude(folder: Path, script: str) -> Path:
    exe = folder / "claude"
    exe.write_text("#!/bin/sh\n" + script, encoding="utf-8")
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    return exe


# ---- runner discovery & helpers --------------------------------------------------------------


def _only_claude(name: str) -> str | None:
    return "/usr/bin/claude" if name == "claude" else None


def test_which_runner_prefers_api_when_key_and_sdk_present(monkeypatch):
    monkeypatch.delenv("TRABEC_AGENT_RUNNER", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-secret")
    monkeypatch.setattr(assistant, "_has_sdk", lambda: True)
    monkeypatch.setattr(shutil, "which", _only_claude)
    assert assistant.which_runner() == "api"


def test_which_runner_falls_back_to_claude_code(monkeypatch):
    monkeypatch.delenv("TRABEC_AGENT_RUNNER", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-secret")
    monkeypatch.setattr(assistant, "_has_sdk", lambda: False)
    monkeypatch.setattr(shutil, "which", _only_claude)
    assert assistant.which_runner() == "claude-code"


def test_which_runner_none_when_nothing_available(monkeypatch):
    monkeypatch.delenv("TRABEC_AGENT_RUNNER", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(assistant, "_has_sdk", lambda: False)
    monkeypatch.setattr(shutil, "which", lambda _: None)
    assert assistant.which_runner() is None
    assert assistant.Assistant().status() == {"available": False, "runner": None}


def test_which_runner_honours_explicit_choice(monkeypatch):
    monkeypatch.setenv("TRABEC_AGENT_RUNNER", "claude-code")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-secret")
    monkeypatch.setattr(assistant, "_has_sdk", lambda: True)
    monkeypatch.setattr(shutil, "which", _only_claude)
    assert assistant.which_runner() == "claude-code"

    monkeypatch.setenv("TRABEC_AGENT_RUNNER", "bogus")
    assert assistant.which_runner() is None


def test_extract_json_variants():
    assert assistant._extract_json('{"form": {}}') == {"form": {}}
    assert assistant._extract_json('```json\n{"form": {"a": 1}}\n```') == {"form": {"a": 1}}
    assert assistant._extract_json('Here is the JSON:\n{"form": {"b": 2}}\nDone.') == {
        "form": {"b": 2}
    }
    with pytest.raises(ValueError):
        assistant._extract_json("not json at all")
    with pytest.raises(ValueError):
        assistant._extract_json("[1, 2, 3]")


def test_changed_keys_diffs_accurately():
    start = parts.form_from_scene(_box_scene())
    after = copy.deepcopy(start)
    after["loads"]["load1"]["force"]["magnitude_N"] = 49.05
    after["supports"][0]["fix"] = ["x", "z"]
    after["constraint"] = {"volume_fraction": 0.4}
    assert set(assistant.changed_keys(start, after)) == {
        "loads.load1",
        "supports[0]",
        "amount",
    }


def test_clean_strips_api_key(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-top-secret")
    assert "sk-ant-top-secret" not in assistant._clean("error sk-ant-top-secret leaked")
    assert "[key]" in assistant._clean("error sk-ant-top-secret leaked")


# ---- Assistant.ask ---------------------------------------------------------------------------


def test_ask_validates_and_normalizes_answer():
    start = _box_scene()
    form = parts.form_from_scene(start)
    edited = copy.deepcopy(form)
    edited["loads"]["load1"]["force"]["magnitude_N"] = 49.05
    seen: list[str] = []

    def runner(prompt: str) -> str:
        seen.append(prompt)
        return _answer(edited, "5 kg downward load", ["g = 9.81 m/s^2"])

    got = assistant.Assistant(runner).ask(
        start, form, "Hang 5 kg", part="box", bounds_mm=[[0, 0, 0], [80, 20, 20]]
    )
    assert got["attempts"] == 1
    assert got["form"]["loads"]["load1"]["force"]["magnitude_N"] == 49.05
    assert got["changed"] == ["loads.load1"]
    assert got["summary"] == "5 kg downward load"
    assert got["assumed"] == ["g = 9.81 m/s^2"]
    assert "Hang 5 kg" in seen[0]


def test_ask_retries_with_validation_error():
    start = _box_scene()
    form = parts.form_from_scene(start)
    bad = copy.deepcopy(form)
    bad["constraint"] = {"volume_fraction": 0.99}  # out of range (0.05..0.6)
    good = copy.deepcopy(form)
    good["constraint"] = {"volume_fraction": 0.45}
    prompts: list[str] = []
    answers = iter(["not json", _answer(bad), _answer(good, "Set volume fraction to 45%")])

    def runner(prompt: str) -> str:
        prompts.append(prompt)
        return next(answers)

    got = assistant.Assistant(runner).ask(start, form, "Use 45% volume")
    assert got["attempts"] == 3
    assert got["form"]["constraint"] == {"volume_fraction": 0.45}
    assert "one JSON object" in prompts[1]
    assert "volume_fraction" in prompts[2]


def test_ask_refuses_changing_locked_physics():
    start = _box_scene()
    form = parts.form_from_scene(start)
    other = copy.deepcopy(form)
    other["physics"] = "conduction"
    prompts: list[str] = []

    def runner(prompt: str) -> str:
        prompts.append(prompt)
        return _answer(other, "Switched to conduction")

    with pytest.raises(Refused) as err:
        assistant.Assistant(runner).ask(
            start, form, "Switch to heat", locked=[{"field": "inertia_relief", "text": "locked"}]
        )
    assert err.value.status == 422
    assert len(prompts) == assistant.MAX_ATTEMPTS
    assert "locked" in prompts[1]


def test_ask_validates_request_and_missing_runner(monkeypatch):
    start = _box_scene()
    form = parts.form_from_scene(start)
    bot = assistant.Assistant(lambda _: "")
    with pytest.raises(FormError) as err:
        bot.ask(start, form, "   ")
    assert err.value.field == "prompt"
    with pytest.raises(FormError) as err:
        bot.ask(start, form, "x" * (assistant.MAX_TEXT + 1))
    assert err.value.field == "prompt"
    with pytest.raises(FormError) as err:
        bot.ask(start, "not-a-dict", "hello")
    assert err.value.field == "form"

    monkeypatch.delenv("TRABEC_AGENT_RUNNER", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(assistant, "_has_sdk", lambda: False)
    monkeypatch.setattr(shutil, "which", lambda _: None)
    with pytest.raises(Refused) as refused:
        assistant.Assistant().ask(start, form, "hello")
    assert refused.value.status == 503


def test_run_claude_invokes_restricted_cli_without_api_key(tmp_path, monkeypatch):
    dump = tmp_path / "env_args.txt"
    _make_fake_claude(
        tmp_path,
        f"""
echo "ARGS=$*" > "{dump}"
echo "KEY=${{ANTHROPIC_API_KEY:-UNSET}}" >> "{dump}"
cat > /dev/null
cat <<'EOF'
{{"result":"{{\\"form\\":{{}},\\"summary\\":\\"ok\\",\\"assumed\\":[]}}","is_error":false}}
EOF
""",
    )
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-must-not-leak")
    out = assistant._run_claude("test prompt")
    assert json.loads(out)["summary"] == "ok"
    recorded = dump.read_text(encoding="utf-8")
    assert "--restricted" in recorded
    assert "--tools" in recorded
    assert "KEY=UNSET" in recorded
    assert "sk-must-not-leak" not in recorded


def test_run_claude_handles_error_json(tmp_path, monkeypatch):
    _make_fake_claude(tmp_path, 'echo \'{"result":"boom","is_error":true}\'\nexit 1\n')
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ.get('PATH', '')}")
    with pytest.raises(assistant._AskError):
        assistant._run_claude("test prompt")


# ---- HTTP routes -----------------------------------------------------------------------------


@pytest.fixture
def repo(tmp_path) -> Path:
    repo = (tmp_path / "checkout").resolve()
    shutil.copytree(ROOT / "problems/scenes", repo / "problems/scenes")
    return repo


def test_api_routes_status_ask_and_no_side_effects(repo):
    app = create_app(repo, ENGINE)
    with client_of(app) as client:
        assert client.get("/api/assistant").status_code == 200
        # Inject fake runner: never touches real API or writes a revision
        seen: list[str] = []

        def runner(prompt: str) -> str:
            seen.append(prompt)
            r1 = repo / "build/studio/drafts" / draft_id / "r1.yaml"
            edited = parts.form_from_scene(yaml.safe_load(r1.read_text()))
            edited["loads"]["tip"]["force"]["magnitude_N"] = 49.05
            return _answer(edited, "Changed load to 49.05 N", ["5 kg * 9.81 m/s^2"])

        app.state.assistant._runner = runner
        assert client.get("/api/assistant").json() == {"available": True, "runner": "custom"}

        r = client.post("/api/drafts", json={"example": "cantilever"}, headers={"origin": BASE})
        assert r.status_code == 201, r.text
        draft = r.json()
        draft_id = draft["id"]
        assert len(draft["revisions"]) == 1

        # Unknown draft -> 404 before calling runner
        miss = client.post(
            "/api/drafts/does-not-exist/ask",
            json={"prompt": "hi", "form": draft["form"]},
            headers={"origin": BASE},
        )
        assert miss.status_code == 404
        assert seen == []

        # Wrong origin -> 403
        bad_origin = client.post(
            f"/api/drafts/{draft_id}/ask",
            json={"prompt": "hi", "form": draft["form"]},
            headers={"origin": "http://evil.example"},
        )
        assert bad_origin.status_code == 403
        assert seen == []

        # Valid request -> returns proposed form without creating a revision or run
        ok = client.post(
            f"/api/drafts/{draft_id}/ask",
            json={"prompt": "Hang 5 kg", "form": draft["form"]},
            headers={"origin": BASE},
        )
        assert ok.status_code == 200, ok.text
        body = ok.json()
        assert body["form"]["loads"]["tip"]["force"]["magnitude_N"] == 49.05
        assert body["changed"] == ["loads.tip"]
        assert body["summary"] == "Changed load to 49.05 N"
        assert body["assumed"] == ["5 kg * 9.81 m/s^2"]
        assert len(client.get(f"/api/drafts/{draft_id}").json()["revisions"]) == 1
        assert client.get("/api/runs").json()["runs"] == []


@pytest.mark.skipif(page.CHROME is None or shutil.which("node") is None, reason="needs Chromium")
def test_assistant_bar_consent_highlight_and_undo(repo, monkeypatch):
    monkeypatch.setenv("TRABEC_CHROMIUM", page.CHROME)
    with page.serve(repo, page.ENGINE) as base:
        # Grab the app via monkeypatching Assistant._runner isn't possible across server thread,
        # so install a fake `claude` on PATH instead — exercises the real CLI path too!
        bin_dir = repo.parent / "fake_bin"
        bin_dir.mkdir()
        _make_fake_claude(
            bin_dir,
            "python3 -c '"
            "import json, re, sys; "
            "p = sys.stdin.read(); "
            'm = re.search(r"<current_form>\\n(.*?)\\n</current_form>", p, re.S); '
            "f = json.loads(m.group(1)); "
            'f["loads"]["tip"]["force"]["magnitude_N"] = 49.05; '
            'a = {"form": f, "summary": "Set tip load to 49.05 N", '
            '"assumed": ["5 kg * 9.81 = 49.05 N"]}; '
            'print(json.dumps({"result": json.dumps(a), "is_error": False}))'
            "'\n",
        )
        monkeypatch.setenv("TRABEC_AGENT_RUNNER", "claude-code")
        monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
        steps = [
            *page.OPEN,
            ["open cantilever", "q('.part').click()", "q('#askbar') && !q('#askbar').hidden"],
            [
                "type prompt",
                "q('.ask-input').value = 'Hang 5 kg'; "
                "q('.ask-input').dispatchEvent(new Event('input'));",
                "!q('.askbar button[type=submit]').disabled",
            ],
            [
                "consent dialog",
                "q('.askbar button[type=submit]').click()",
                "q('#ask-consent')?.open === true",
            ],
            [
                "agree and apply",
                "press('Agree and send')",
                "q('.ask-note')?.hidden === false && "
                "q('.ask-note').textContent.includes('49.05 N')",
            ],
            [
                "changed node highlighted",
                "",
                "q('.node.touched[data-key=\"loads.tip\"]') !== null",
            ],
            [
                "undo restores",
                "press('Undo')",
                "q('.ask-note')?.hidden === true && q('.node.touched') === null",
            ],
        ]
        page.walk(base, steps)
