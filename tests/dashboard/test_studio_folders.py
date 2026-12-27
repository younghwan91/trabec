"""The parts the studio shares with the research dashboard take their folders, and the research
dashboard lists nothing under `build/studio/`."""

import asyncio
import json
import os
import shutil
import sys
from pathlib import Path

import pytest

from dashboard.editor import drafts
from dashboard.editor.drafts import DraftStore
from dashboard.editor.preview import Previewer
from dashboard.files import Guard, Refused, Root, resolve_served
from dashboard.live import collect_live
from dashboard.media import collect_media
from dashboard.runs import collect_runs
from dashboard.scenes import collect_scenes
from dashboard.verdicts import collect_verdicts
from dashboard.walk import SKIPPED, STUDIO_DIR
from tests.dashboard.conftest import LIVE_NOW, write_live

SCENES = Path(__file__).resolve().parents[2] / "problems" / "scenes"
# `studio` is skipped only as the top folder of build/, like `editor`
FOLDERS = ("studio", "other", "deep/studio")
LISTED = {"other", "deep/studio"}

# A stand-in for `trabec scene preview`: writes scene.json and prints the answer.
FAKE = """
import json, os, sys
out = sys.argv[sys.argv.index("--out") + 1]
open(os.path.join(out, "scene.json"), "w").write("{}")
print(json.dumps({"ok": True, "schema": "trabec.scene-preview/1", "scene_json_status": "written"}))
"""


def _put(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def root(tmp_path: Path) -> Root:
    """One root with the same files in `build/studio/`, `build/other/` and a deeper `studio`."""
    path = (tmp_path / "wt").resolve()
    scene = (SCENES / "shelf_bracket.yaml").read_text(encoding="utf-8")
    for i, folder in enumerate(FOLDERS):  # contents differ, so no copy is folded into another
        base = path / "build" / folder
        _put(base / "run/history.json", json.dumps({"options": {"i": i}, "result": {}, "rows": []}))
        write_live(base / "run", t=LIVE_NOW - 5 - i)
        _put(base / "design.png", f"png {i}")
        _put(base / "scene.yaml", f"# {i}\n{scene}")
        _put(base / "q1.json", json.dumps({"q1_pass": True, "complete": True, "i": i}))
    return Root("wt", path)


@pytest.fixture
def guard(tmp_path: Path) -> Guard:
    return Guard(home=tmp_path / "home")


def _folder(rel: str) -> str | None:
    return next((f for f in FOLDERS if rel.startswith(f"build/{f}/")), None)


def test_the_studio_folder_is_skipped():
    assert STUDIO_DIR == "studio" and SKIPPED == ("editor", "studio")


def test_live_lists_nothing_under_build_studio(root, guard):
    out = collect_live([root], guard, LIVE_NOW)
    assert {_folder(r["id"].removeprefix("wt/")) for r in out["live"]} == LISTED


def test_runs_list_nothing_under_build_studio(root, guard):
    out = collect_runs([root], guard)
    assert {_folder(r["id"].removeprefix("wt/")) for r in out["runs"]} == LISTED


def test_media_lists_nothing_under_build_studio(root, guard):
    body = collect_media([root], guard)
    listed = json.dumps(body["projects"])
    assert "build/other/design.png" in listed and "build/deep/studio/design.png" in listed
    assert "build/studio" not in listed and "build%2Fstudio" not in listed


def test_scenes_list_nothing_under_build_studio(root, guard):
    out = collect_scenes([root], guard, [])
    assert {_folder(s["path"]) for s in out["scenes"]} == LISTED
    assert out["pending"] == len(LISTED)


def test_verdicts_read_nothing_under_build_studio(root, guard):
    out = collect_verdicts([root], guard)
    q1 = next(v for v in out["verdicts"] if v["question"] == "Q1")
    assert {_folder(r["path"]) for r in q1["results"]} == LISTED


def test_serving_under_a_folder_refuses_everything_else(root, guard):
    for folder in ("studio", "other"):
        _put(root.path / "build" / folder / "design.stl", "solid")
    mine = resolve_served([root], "wt", "build/studio/design.stl", guard, under="build/studio")
    assert mine == root.path / "build/studio/design.stl"
    with pytest.raises(Refused, match="build/studio/"):
        resolve_served([root], "wt", "build/other/design.stl", guard, under="build/studio")
    os.symlink(root.path / "build/other/design.stl", root.path / "build/studio/leak.stl")
    with pytest.raises(Refused, match="build/studio/"):
        resolve_served([root], "wt", "build/studio/leak.stl", guard, under="build/studio")
    # the default is still the root's whole build/
    assert resolve_served([root], "wt", "build/studio/leak.stl", guard)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    r = tmp_path / "studio-repo"
    shutil.copytree(SCENES, r / "problems" / "scenes")
    return r.resolve()


def _header(repo: Path, draft_id: str, rev: int) -> str:
    path = repo / "build/studio/drafts" / draft_id / f"r{rev}.yaml"
    return path.read_text(encoding="utf-8").splitlines()[0]


def test_a_draft_store_writes_in_its_own_folder(repo):
    store = DraftStore(repo, drafts=Path("build/studio/drafts"))
    draft = store.create("cantilever", "visitor")
    assert (repo / "build/studio/drafts" / draft["id"] / "r1.yaml").is_file()
    assert not (repo / "build/editor").exists()
    assert _header(repo, draft["id"], 1).endswith("from problems/scenes/cantilever.yaml")


def test_a_draft_from_an_opened_file(repo):
    store = DraftStore(repo, drafts=Path("build/studio/drafts"))
    data = (SCENES / "shelf_bracket.yaml").read_bytes()
    draft = store.create_from("my part\n.yaml", data, "visitor")
    assert draft["template"] == "my part\n.yaml" and draft["revisions"][0]["rev"] == 1
    meta = json.loads((repo / "build/studio/drafts" / draft["id"] / "meta.json").read_text())
    assert meta["template"] == "my part\n.yaml" and meta["login"] == "visitor"
    store.add_revision(draft["id"], 1, draft["start_form"])
    for rev in (1, 2):
        header = _header(repo, draft["id"], rev)
        assert header == f"# problem editor draft {draft['id']} revision {rev}, from my part .yaml"
    assert not (repo / "build/editor").exists()


def test_previews_are_cached_in_the_given_folder(repo):
    previewer = Previewer(
        repo, command=(sys.executable, "-c", FAKE), root_id="s", previews=Path("build/studio/pv")
    )
    scene = repo / "problems/scenes/cantilever.yaml"
    doc = asyncio.run(previewer.preview(scene))
    assert doc["ok"] is True
    assert doc["scene_url"].startswith("/files/s/build/studio/pv/")
    assert list((repo / "build/studio/pv").glob("*/preview.json"))
    assert previewer.cached(scene, None) == doc
    assert not (repo / "build/editor").exists()


@pytest.mark.parametrize(
    "name, kept",
    [
        ("a\x01b.yaml", "ab.yaml"),
        ("a\x7fb.yaml", "ab.yaml"),
        ("a\udcffb.yaml", "ab.yaml"),
        ("a\ufeffb.yaml", "ab.yaml"),
        ("a\ufffeb.yaml", "ab.yaml"),
        ("a\x85b.yaml", "a\x85b.yaml"),
        ("a\u2028b.yaml", "a\u2028b.yaml"),
        ("a\U0001f600b.yaml", "a\U0001f600b.yaml"),
        ("\x01\udcff", "scene"),
        (" \n", "scene"),
        ("", "scene"),
    ],
)
def test_any_file_name_gives_a_readable_draft(repo, name, kept):
    store = DraftStore(repo, drafts=Path("build/studio/drafts"))
    data = (SCENES / "shelf_bracket.yaml").read_bytes()
    draft = store.create_from(name, data, "visitor")
    assert store.get(draft["id"])["template"] == kept
    assert store.add_revision(draft["id"], 1, draft["start_form"])["rev"] == 2
    assert len(store.get(draft["id"])["revisions"]) == 2


@pytest.mark.parametrize("failing", ["r1.yaml", "meta.json"])
def test_a_failed_create_leaves_no_draft_folder(repo, monkeypatch, failing):
    write = drafts._write_once

    def fail(path: Path, data: bytes) -> None:
        if path.name == failing:
            raise OSError("disk full")
        write(path, data)

    monkeypatch.setattr(drafts, "_write_once", fail)
    store = DraftStore(repo, drafts=Path("build/studio/drafts"))
    with pytest.raises(OSError, match="disk full"):
        store.create("cantilever", "visitor")
    assert list((repo / "build/studio/drafts").iterdir()) == []
