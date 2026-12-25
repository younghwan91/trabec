"""The scenes collector (`dashboard/scenes.py`): which scene files need a person's confirmation,
with the digest kept equal to the engine's (`trabec.problem.scene_confirm`)."""

import copy
import json
import os
import shutil
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

from dashboard import scenes as ds
from dashboard.config import DEFAULT_EXCLUDE_DIRS
from dashboard.files import MAX_YAML_BYTES, Guard, Root
from tests.dashboard.client import client_of
from tests.dashboard.page_src import page_css, page_js
from trabec.problem import scene_confirm as sc
from trabec.problem.scene_schema import CONFIRMED_BLOCKS, CONFIRMED_IF_GIVEN

ROOT = Path(__file__).resolve().parents[2]
SCENES = ROOT / "problems" / "scenes"
SHELF = SCENES / "shelf_bracket.yaml"
WEB = ROOT / "dashboard" / "web"


def _raw(path: Path) -> dict:
    return yaml.safe_load(path.read_text())


def test_the_blocks_and_the_digest_match_the_engine(tmp_path):
    assert ds.CONFIRMED_BLOCKS == CONFIRMED_BLOCKS and ds.SCHEMA == "trabec.scene/1"
    assert ds.CONFIRMED_IF_GIVEN == CONFIRMED_IF_GIVEN
    guard = Guard(home=tmp_path)
    raws = [_raw(p) for p in sorted(SCENES.glob("*.yaml"))]
    shelf = _raw(SHELF)
    for edit in (
        lambda r: r["loads"]["shelf"].update(force_N=[0, 0, -49]),
        lambda r: r["cases"]["tilt"]["direction"].update(sigma_deg=10),
        lambda r: r.update(confirmation={"by": "Kim", "at": "t", "digest": "sha256:" + "0" * 64}),
        lambda r: r["regions"].update({1: {"face": "+x"}, None: {"face": "-x"}}),
        lambda r: r["geometry"].pop("envelope"),
        lambda r: r["roles"].update(keep_out=["holes"]),  # roles are covered
        lambda r: r.pop("roles"),
        lambda r: r.update(physics=["conduction"]),  # physics is covered
        lambda r: r.update(inertia_relief={"masses": [{"region": "wall_solid", "mass_g": 9.0}]}),
        lambda r: r["provenance"].update(author="editor"),
    ):
        r = copy.deepcopy(shelf)
        edit(r)
        raws.append(r)
    for r in raws:
        assert ds.conditions_digest(r, SCENES, ROOT, guard) == sc.conditions_digest(r, SCENES)
    for i in (-5, -4, -3, -2):  # a keep_out role, no roles, another physics, a relief block
        assert ds.conditions_digest(raws[i], SCENES, ROOT, guard) != ds.conditions_digest(
            shelf, SCENES, ROOT, guard
        )
    editor = raws[-1]
    assert ds.scene_state(editor, SCENES, ROOT, guard) == "unconfirmed"
    assert sc.confirmation_state(editor, SCENES) == "unconfirmed"
    for author in ("human", "agent", "editor", None):
        r = copy.deepcopy(shelf)
        r["provenance"]["author"] = author
        state = sc.confirmation_state(r, SCENES)
        assert ds.scene_state(r, SCENES, ROOT, guard) == state
        assert (state == "not needed") == (author == "human"), author
    trimesh = pytest.importorskip("trimesh")
    trimesh.creation.box(extents=(60.0, 20.0, 20.0)).export(tmp_path / "part.stl")
    mesh = copy.deepcopy(shelf)
    mesh["geometry"]["source"] = {"kind": "mesh", "path": "part.stl", "unit": "mm"}
    want = sc.conditions_digest(mesh, tmp_path)
    assert ds.conditions_digest(mesh, tmp_path, tmp_path, guard) == want
    trimesh.creation.box(extents=(60.0, 20.0, 21.0)).export(tmp_path / "part.stl")
    assert ds.conditions_digest(mesh, tmp_path, tmp_path, guard) != want  # the mesh counts


def test_editor_revisions_digest_matches_the_engine(tmp_path):
    """Every revision the editor's draft store writes from a few form edits has the same
    conditions digest here as in the engine (the confirm window shows the dashboard's)."""
    from dashboard.editor.drafts import DraftStore

    repo = tmp_path / "wt"
    shutil.copytree(SCENES, repo / "problems" / "scenes")
    store = DraftStore(repo)
    guard = Guard(home=tmp_path)

    def tip(f):
        f["loads"]["tip"]["force"].update(azimuth_deg=90.0, elevation_deg=-45.0)

    edits = {
        "cantilever": [
            tip,
            lambda f: f.update(sigma_deg=12.5),
            lambda f: f["roles"].update(tip_pad="keep_solid"),
            lambda f: f["supports"].append({"region": "face_+z", "fix": ["z"], "cooled": False}),
            lambda f: f.update(constraint={"volume_fraction": 0.45}),
        ],
        "heated_bracket": [
            lambda f: f.update(delta_T_K=-35.0),
            lambda f: f.update(temperature_K=310.0),
            lambda f: f.update(physics="elasticity"),
        ],
        "chip_cooler": [
            lambda f: f.update(constraint={k: v * 1.1 for k, v in f["constraint"].items()})
        ],  # fmt: skip
    }
    seen = set()
    for template, fns in edits.items():
        d = store.create(template, "owner@github")
        rev = 1
        for fn in fns:
            f = copy.deepcopy(store.get(d["id"])["form"])
            fn(f)
            rev = store.add_revision(d["id"], rev, f)["rev"]
        for r in store.get(d["id"])["revisions"]:
            path = store.revision_path(d["id"], r["rev"])
            raw = _raw(path)
            want = sc.conditions_digest(raw, path.parent)
            assert ds.conditions_digest(raw, path.parent, repo, guard) == want, (template, r)
            assert ds.scene_state(raw, path.parent, repo, guard) == "unconfirmed"
            seen.add(want)
    # every revision differs; only the two constraint edits keep their digest (the constraint is
    # a design target, not one of the CONFIRMED_BLOCKS)
    assert len(seen) == sum(len(fns) for fns in edits.values()) + len(edits) - 2


def _put(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def _digest(path: Path) -> str:
    return sc.conditions_digest(yaml.safe_load(path.read_text()), path.parent)


@pytest.fixture
def roots(tmp_path: Path) -> list[Root]:
    a, b = tmp_path / "wt-a", tmp_path / "wt-b"
    text = SHELF.read_text()
    _put(a / "problems/scenes/shelf.yaml", text)  # agent, unconfirmed
    _put(b / "problems/scenes/shelf.yaml", text)  # the same bytes in another worktree
    shutil.copyfile(SCENES / "chip_cooler.yaml", _put(a / "problems/scenes/cooler.yaml", ""))
    ok = _put(a / "build/agent/ok.yaml", text.replace("name: shelf_bracket", "name: ok"))
    sc.write_confirmation(ok, "Kim", digest=_digest(ok), at="2026-12-21T10:00:00+00:00")
    stale = _put(a / "build/agent/stale.yaml", text.replace("name: shelf_bracket", "name: stale"))
    sc.write_confirmation(stale, "Kim", digest=_digest(stale))
    stale.write_text(stale.read_text().replace("sigma_deg: 20.0", "sigma_deg: 30.0"))
    _put(a / "build/pytest-of-x/test_a0/shelf.yaml", text)  # test scratch: not shown
    _put(a / "problems/cantilever.yaml", "problem: cantilever\nh_mm: 2.5\n")  # not a scene
    _put(a / "build/agent/broken.yaml", "schema: trabec.scene/1\nloads: [\n")
    return [Root("wt-a", a.resolve()), Root("wt-b", b.resolve())]


def test_what_the_agent_assumed_is_told_apart_from_the_engines_notes(roots, tmp_path):
    """The number a person judges by counts the agent's lines only; they come as written."""
    from trabec.agent.edit import ENGINE, WARNING

    assert (ds.ENGINE, ds.ENGINE_WARNING) == (ENGINE, WARNING)  # what starts the engine's own lines
    raw = yaml.safe_load(SHELF.read_text())
    own = ["the lug's heat input is now 0.04 W (assumed), lowered from 2 W", {"wall": "3 mm"}]
    raw["provenance"]["assumed"] = [f"{ENGINE}grid h 2.5 mm", *own, f"{WARNING}hot"]
    raw["name"] = "mixed"
    _put(roots[0].path / "problems/scenes/mixed.yaml", yaml.safe_dump(raw))
    out = ds.collect_scenes(roots, Guard(home=tmp_path), list(DEFAULT_EXCLUDE_DIRS))
    s = next(s for s in out["scenes"] if s["name"] == "mixed")
    assert s["assumed_lines"] == [own[0], "wall: 3 mm"]
    assert (s["assumed"], s["engine_notes"], s["assumed_cut"]) == (2, 2, 0)
    assert s["engine_warnings"] == 1


def test_the_agents_lines_have_a_limit_that_parts_no_number():
    none = {"assumed": 0, "assumed_lines": [], "assumed_cut": 0, "engine_notes": 0,
            "engine_warnings": 0}  # fmt: skip
    assert [ds.assumed_lines(v) for v in (None, "", [], [None])] == [none] * 4
    assert ds.assumed_lines("wall 3 mm")["assumed_lines"] == ["wall 3 mm"]  # a text, not a list
    many = ds.assumed_lines([f"line {i}" for i in range(ds.MAX_ASSUMED + 5)])
    assert (many["assumed"], len(many["assumed_lines"])) == (ds.MAX_ASSUMED + 5, ds.MAX_ASSUMED)
    deep = ds.assumed_lines([{"a": {"b": 1}}, "x"])
    assert (deep["assumed"], deep["assumed_lines"]) == (2, ["x"])  # not sent, still counted
    for pad in range(12):  # wherever the limit falls: the number keeps its unit and its size
        start = "w" * (ds.MAX_ASSUMED_LINE - 14 - pad)
        got = ds.assumed_lines([f"{start} plate of 10 x 20 mm and then more words follow here"])
        [line] = got["assumed_lines"]
        assert got["assumed_cut"] == 1 and len(line) <= ds.MAX_ASSUMED_LINE + 2
        kept = line.removeprefix(start).removesuffix(" …").split()
        assert kept in (["plate"], ["plate", "of"], []) or kept[:6] == "plate of 10 x 20 mm".split()
    assert ds.assumed_lines(["9" * 2000])["assumed_lines"] == []  # no place to end it


def test_collect_scenes_marks_what_needs_a_person(roots, tmp_path):
    out = ds.collect_scenes(roots, Guard(home=tmp_path), list(DEFAULT_EXCLUDE_DIRS))
    by = {s["name"]: s for s in out["scenes"]}
    assert set(by) == {"shelf_bracket", "chip_cooler", "ok", "stale"}
    assert out["pending"] == 2 and out["errors"] == []
    assert [s["needs_confirmation"] for s in out["scenes"]] == [True, True, False, False]
    shelf = by["shelf_bracket"]
    assert (shelf["state"], shelf["author"], shelf["root"]) == ("unconfirmed", "agent", "wt-a")
    assert shelf["path"] == "problems/scenes/shelf.yaml"
    assert shelf["also_in"] == [{"root": "wt-b", "path": "problems/scenes/shelf.yaml"}]
    assert shelf["command"] == "uv run trabec scene confirm problems/scenes/shelf.yaml --by <이름>"
    assert shelf["assumed"] == len(shelf["assumed_lines"]) == 7 and shelf["engine_notes"] == 0
    assert shelf["said"].startswith("A bracket")
    assert by["stale"]["state"] == "stale" and by["stale"]["confirmed_by"] is None
    assert (by["ok"]["state"], by["ok"]["confirmed_by"]) == ("confirmed", "Kim")
    assert by["ok"]["confirmed_at"] == "2026-12-21T10:00:00+00:00" and by["ok"]["command"] is None
    assert by["chip_cooler"]["state"] == "not needed"
    assert len(out["warnings"]) == 1 and "broken.yaml" in out["warnings"][0]


def test_a_mesh_it_cannot_read_is_unknown_never_confirmed(tmp_path, monkeypatch):
    scene_dir = tmp_path / "wt/problems/scenes"
    _put(scene_dir / "part.stl", "solid x\nendsolid x\n")
    raw = _raw(SHELF)
    raw["geometry"]["source"] = {"kind": "mesh", "path": "part.stl", "unit": "mm"}
    raw["confirmation"] = {"by": "Kim", "at": "t", "digest": sc.conditions_digest(raw, scene_dir)}
    _put(scene_dir / "m.yaml", yaml.safe_dump(raw))
    root = [Root("wt", (tmp_path / "wt").resolve())]
    (s,) = ds.collect_scenes(root, Guard(home=tmp_path), [])["scenes"]
    assert s["state"] == "confirmed"  # readable: the same digest as the engine
    monkeypatch.setattr(ds, "MAX_MESH_BYTES", 4)
    (s,) = ds.collect_scenes(root, Guard(home=tmp_path), [])["scenes"]
    assert s["state"] == "unknown" and s["needs_confirmation"] and s["command"]


def test_the_page_shows_the_badge():
    js = page_js()
    assert '"확인 필요"' in js and "pendingScenes()" in js and "sceneBlock(scenes)" in js
    assert ".vbadge.need" in page_css()


def test_api_scenes(roots, tmp_path):
    pytest.importorskip("starlette")

    from dashboard.app import build
    from dashboard.config import parse
    from dashboard.prs import PrCache
    from dashboard.service import Service

    config = parse({"paths": {"roots": [str(tmp_path / "wt-*")], "state": str(tmp_path / "s")}})
    client = client_of(build(Service(config, prs=PrCache(None, runner=lambda a: "[]"))))
    body = client.get("/api/scenes").json()
    assert body["pending"] == 2 and "generated_at" not in body


def test_the_request_is_sent_whole(tmp_path):
    """The owner checks the conditions against it; it once stopped in mid-word at 200."""
    whole, over = "잡는 곳은 30 mm. " * 60, "x" * (ds.MAX_SAID + 1)
    for name, said in (("whole", whole), ("over", over)):
        text = f"schema: {ds.SCHEMA}\nname: {name}\nprovenance: {{author: agent, said: {said!r}}}\n"
        _put(tmp_path / f"problems/{name}.yaml", text)
    out = ds.collect_scenes([Root("r", tmp_path.resolve())], Guard(home=tmp_path), [])
    by = {s["name"]: (s["said"], s["said_cut"]) for s in out["scenes"]}
    assert by == {"whole": (whole, False), "over": (over[: ds.MAX_SAID], True)}


# ---- a confirmation that no longer matches, and the inputs of runs that are over ----------------
AT = 1_766_000_000  # when the scenes below were confirmed


def _confirmed_mesh(folder: Path, name: str = "wrench") -> Path:
    """An agent's scene with a mesh beside it, confirmed by a person at AT."""
    _put(folder / "reference.stl", "solid x\nendsolid x\n")
    raw = _raw(SHELF)
    raw["name"] = name
    raw["geometry"]["source"] = {"kind": "mesh", "path": "reference.stl", "unit": "mm"}
    at = datetime.fromtimestamp(AT, UTC).isoformat()
    raw["confirmation"] = {"by": "Kim", "at": at, "digest": sc.conditions_digest(raw, folder)}
    scene = _put(folder / "scene.yaml", yaml.safe_dump(raw))
    os.utime(scene, (AT + 0.9, AT + 0.9))  # the confirmation's own write
    os.utime(folder / "reference.stl", (AT - 60, AT - 60))
    return scene


def _collected(tmp_path: Path) -> dict:
    return ds.collect_scenes([Root("wt", (tmp_path / "wt").resolve())], Guard(home=tmp_path), [])


def test_a_mismatch_names_the_file_written_after_the_confirmation(tmp_path):
    """R7-11: a run wrote its own reference.stl over the scene's shape file; the page said that the
    conditions had been changed."""
    folder = tmp_path / "wt/problems"
    scene = _confirmed_mesh(folder)
    (s,) = _collected(tmp_path)["scenes"]
    assert s["state"] == "confirmed" and s["written_after"] == []
    mesh = folder / "reference.stl"
    mesh.write_text("solid y\nendsolid y\n")
    os.utime(mesh, (AT + 1257, AT + 1257))
    (s,) = _collected(tmp_path)["scenes"]
    assert s["state"] == "stale" and s["needs_confirmation"] and s["command"]
    later = datetime.fromtimestamp(AT + 1257, UTC).isoformat()
    assert s["written_after"] == [{"file": "reference.stl", "kind": "shape", "at": later}]
    assert s["confirmed_by"] is None  # it does not hold; what the file says stands apart
    at = datetime.fromtimestamp(AT, UTC).isoformat()
    assert s["confirmation_says"] == {"by": "Kim", "at": at}
    # the scene file edited instead
    _confirmed_mesh(folder)
    scene.write_text(scene.read_text().replace("sigma_deg: 20.0", "sigma_deg: 30.0"))
    os.utime(scene, (AT + 500, AT + 500))
    (s,) = _collected(tmp_path)["scenes"]
    assert s["state"] == "stale"
    assert [(f["file"], f["kind"]) for f in s["written_after"]] == [("scene.yaml", "scene")]
    # the shape file is gone: no time to give
    _confirmed_mesh(folder)
    mesh.unlink()
    (s,) = _collected(tmp_path)["scenes"]
    assert s["state"] == "stale"
    assert s["written_after"] == [{"file": "reference.stl", "kind": "missing", "at": None}]


def _history(folder: Path, stopped_by: str, age_s: float = 0.0) -> None:
    result = {"converged": stopped_by == "rule", "stopped_by": stopped_by}
    p = _put(folder / "history.json", json.dumps({"result": result, "rows": []}))
    if stopped_by != "running":
        _put(folder / "final.json", '{"refused": "cut"}')
    t = time.time() - age_s
    for q in folder.iterdir():
        if q.name in ("history.json", "final.json"):
            os.utime(q, (t, t))
    assert p.is_file()


def test_the_input_of_a_run_that_is_over_does_not_wait(tmp_path):
    text = SHELF.read_text()
    for name in ("waits", "going", "ended", "dead", "modal"):
        where = "build/modal/x-20261221T000000Z/case-00/run" if name == "modal" else f"build/{name}"
        named = text.replace("name: shelf_bracket", f"name: {name}")
        _put(tmp_path / "wt" / where / "s.yaml", named)
    build = tmp_path / "wt/build"
    _history(build / "going", "running")
    _history(build / "ended", "max_iter")
    _history(build / "dead", "running", age_s=7200)
    for p in (build / "dead").iterdir():
        os.utime(p, (time.time() - 7200,) * 2)
    _put(build / "modal/x-20261221T000000Z/case-00.json", '{"returncode": 0}')
    out = _collected(tmp_path)
    by = {s["name"]: s for s in out["scenes"]}
    assert {n for n, s in by.items() if s["of_ended_run"]} == {"ended", "dead", "modal"}
    assert out["pending"] == 2
    # the state is never softened: not confirmed, with the command
    assert all(s["state"] == "unconfirmed" and s["needs_confirmation"] and s["command"]
               for s in by.values())  # fmt: skip
    assert [s["of_ended_run"] for s in out["scenes"]] == [False, False, True, True, True]


def test_a_copy_that_still_waits_stands_before_the_runs_own(tmp_path):
    text = SHELF.read_text()
    a, b = tmp_path / "wt-a", tmp_path / "wt-b"
    _put(a / "build/run/s.yaml", text)
    _history(a / "build/run", "rule")
    _put(b / "problems/s.yaml", text)
    roots = [Root(p.name, p.resolve()) for p in (a, b)]
    out = ds.collect_scenes(roots, Guard(home=tmp_path), [])
    (s,) = out["scenes"]
    assert (s["root"], s["path"], s["of_ended_run"]) == ("wt-b", "problems/s.yaml", False)
    assert s["also_in"] == [{"root": "wt-a", "path": "build/run/s.yaml"}] and out["pending"] == 1


# ---- a small file that names one value many times (YAML aliases) --------------------------------
def _grown(levels: int, leaf: object = 0) -> object:
    """A list of 10**levels leaves; `yaml.safe_dump` writes it with aliases, in a few lines."""
    for _ in range(levels):
        leaf = [leaf] * 10
    return leaf


def _agents(tmp_path: Path, name: str, **confirmation) -> dict:
    """What is collected of an agent's scene confirmed with `confirmation`."""
    raw = _raw(SHELF)
    raw["name"] = name
    raw["confirmation"] = {"by": "Kim", "digest": sc.conditions_digest(raw, tmp_path)}
    raw["confirmation"].update(confirmation)
    path = _put(tmp_path / "wt" / "problems" / f"{name}.yaml", yaml.safe_dump(raw))
    assert path.stat().st_size < 8000
    (one,) = [s for s in _collected(tmp_path)["scenes"] if s["name"] == name]
    assert one["state"] == "confirmed"
    return one


def test_only_a_text_or_a_time_is_when_it_was_confirmed(tmp_path):
    when = datetime(2026, 12, 20, 9, 30, tzinfo=UTC)
    for name, at, says in (("text", "어제", "어제"), ("time", when, str(when)),
                           ("day", when.date(), "2026-12-20"), ("list", _grown(4), None),
                           ("map", {"a": _grown(4)}, None), ("number", 5, None),
                           ("none", None, None)):  # fmt: skip
        assert _agents(tmp_path, name, at=at)["confirmed_at"] == says, name


def test_a_pair_of_assumed_is_no_way_round_the_limit():
    """`!!pairs` and `!!omap` make tuples, which were written out with all that they hold."""
    text = "a: &a [0, 0]\nassumed: !!%s [wall: 3 mm, deep: [*a, *a]]\n"
    for tag in ("pairs", "omap"):
        said = ds.assumed_lines(yaml.safe_load(text % tag)["assumed"])
        assert said["assumed"] == 2 and said["assumed_lines"] == ["wall, 3 mm"], tag
        inner = yaml.safe_load((text % tag).replace("assumed: ", "assumed:\n- "))["assumed"]
        said = ds.assumed_lines(inner)
        assert said["assumed"] == 1 and said["assumed_lines"] == [], tag


def test_the_texts_of_a_scene_count_to_its_limit(tmp_path):
    """One long text named many times, as a value or as a key, is not written out for the digest;
    a scene without aliases never reaches the limit, however long its texts are."""
    guard, long = Guard(home=tmp_path), "x" * 100_000
    for many in ([long] * 20, [{long: 1}] * 20, [{long.encode(): 1}] * 20, [long.encode()] * 20):
        raw = {**_raw(SHELF), "roles": many}
        assert ds.conditions_digest(raw, tmp_path, tmp_path, guard) is None
        raw["confirmation"] = {"by": "Kim", "at": "t", "digest": "sha256:" + "0" * 64}
        assert ds.scene_state(raw, tmp_path, tmp_path, guard) == "unknown"  # never "confirmed"
    whole = {**_raw(SHELF), "roles": {f"{i:04}" + long[:996]: long[:3000] for i in range(250)}}
    assert len(yaml.safe_dump(whole)) > 0.95 * MAX_YAML_BYTES
    digest = ds.conditions_digest(whole, tmp_path, tmp_path, guard)
    assert digest == sc.conditions_digest(whole, tmp_path)
