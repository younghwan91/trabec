"""The editor's drafts, revisions and previews (`dashboard/editor/drafts.py`, `preview.py`) and
their routes. Real previews run `trabec scene preview` locally (a few seconds, no Modal); the
concurrency and timeout tests use a fake command that sleeps."""

import asyncio
import copy
import json
import os
import shutil
import sys
import time
from pathlib import Path

import pytest
import yaml

from dashboard.config import DEFAULT_EXCLUDE_DIRS
from dashboard.editor import preview as pv
from dashboard.editor.drafts import DRAFT_ID, Conflict, DraftStore, NotFound
from dashboard.editor.form import FormError, apply_form, form_from_scene
from dashboard.editor.preview import LABEL, PREVIEW_COMMAND, Previewer
from dashboard.files import Guard, Root

REPO = Path(__file__).resolve().parents[2]
SCENES = REPO / "problems" / "scenes"
REAL = (sys.executable, "-m", "trabec.cli", "scene", "preview", "--json")
TIMEOUT_KO = "미리보기가 60초 안에 끝나지 않았습니다"
ORIGIN = "https://trabec.tail1234.ts.net"
LOGIN = "owner@github"
GOOD = {
    "content-type": "application/json",
    "origin": ORIGIN,
    "sec-fetch-site": "same-origin",
    "tailscale-user-login": LOGIN,
}

# A stand-in for `trabec scene preview`: logs its start and end, sleeps FAKE_SLEEP seconds (or
# for good with a child, to test the process-group kill), waits until FAKE_MEET of them have
# started, writes scene.json and prints one line.
FAKE = r"""
import json, os, subprocess, sys, time
args = sys.argv[1:]
scene = next(a for a in args if not a.startswith("--") and args[args.index(a) - 1] != "--out"
             and args[args.index(a) - 1] != "--h")
out = args[args.index("--out") + 1]
h = float(args[args.index("--h") + 1]) if "--h" in args else 2.5
log = os.environ["FAKE_LOG"]
with open(log, "a") as f:
    f.write(f"start {time.monotonic()} {os.getpid()}\n")
mode = os.environ.get("FAKE_MODE", "ok")
if mode == "hang":
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
    with open(log, "a") as f:
        f.write(f"child {child.pid}\n")
    time.sleep(600)
time.sleep(float(os.environ.get("FAKE_SLEEP", "0")))
while open(log).read().count("start ") < int(os.environ.get("FAKE_MEET", "0")):
    time.sleep(0.02)
os.makedirs(out, exist_ok=True)
status = "written"
if mode == "unavailable":
    status = "unavailable: ValueError: no"
else:
    open(os.path.join(out, "scene.json"), "w").write("{}")
print("human lines first")
print(json.dumps({"ok": True, "schema": "trabec.scene-preview/1", "summary": scene,
                  "grid": {"shape": [1, 1, 1], "h_mm": h, "cells": 7},
                  "scene_json": os.path.join(out, "scene.json"), "scene_json_status": status}))
with open(log, "a") as f:
    f.write(f"end {time.monotonic()} {os.getpid()}\n")
"""


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A checkout with the sample scenes, standing in for `editor.repo`."""
    r = tmp_path / "roots" / "wt-ed"
    shutil.copytree(SCENES, r / "problems" / "scenes")
    return r.resolve()


@pytest.fixture
def store(repo):
    return DraftStore(repo)


@pytest.fixture
def previewer(repo):
    return Previewer(repo, command=REAL)


@pytest.fixture
def fake(tmp_path, monkeypatch):
    script = tmp_path / "fake_preview.py"
    script.write_text(FAKE)
    log = tmp_path / "fake.log"
    log.write_text("")
    monkeypatch.setenv("FAKE_LOG", str(log))
    return {"command": (sys.executable, str(script), "--json"), "log": log}


def _starts(log: Path) -> int:
    return sum(line.startswith("start") for line in log.read_text().splitlines())


@pytest.fixture
def calls(monkeypatch):
    """How many preview processes were spawned."""
    n = [0]
    real = pv.Previewer._run

    async def counted(self, args):
        n[0] += 1
        return await real(self, args)

    monkeypatch.setattr(pv.Previewer, "_run", counted)
    return n


def _app(repo: Path, monkeypatch, command=REAL):
    pytest.importorskip("starlette")
    from starlette.testclient import TestClient

    from dashboard.app import build
    from dashboard.config import parse
    from dashboard.prs import PrCache
    from dashboard.service import Service

    monkeypatch.setattr(pv, "PREVIEW_COMMAND", command)
    data = {
        "paths": {"roots": [str(repo)], "state": str(repo / "none.json")},
        "editor": {"enabled": True, "origin": ORIGIN, "allowed_logins": [LOGIN],
                   "repo": str(repo)},
    }  # fmt: skip
    return TestClient(build(Service(parse(data), prs=PrCache(None, runner=lambda a: "[]"))))


@pytest.fixture
def client(repo, monkeypatch):
    with _app(repo, monkeypatch) as c:
        yield c


def _post(client, url, body):
    return client.post(url, content=json.dumps(body), headers=GOOD)


def _raw(path: Path) -> dict:
    return yaml.safe_load(path.read_text())


def _form_with(store, draft_id, edit):
    f = copy.deepcopy(store.get(draft_id)["form"])
    edit(f)
    return f


def _force(f, elevation=-45.0):
    """The cantilever's tip force tilted within its y-z swing plane."""
    f["loads"]["tip"]["force"].update(azimuth_deg=90.0, elevation_deg=elevation)


# drafts and revisions


def test_create_draft_writes_r1_as_editor(store, repo):
    d = store.create("cantilever", "owner@github")
    assert DRAFT_ID.fullmatch(d["id"])
    raw = yaml.safe_load(store.revision_path(d["id"], 1).read_text())
    assert raw["provenance"]["author"] == "editor" and "confirmation" not in raw
    start = _raw(repo / "problems/scenes/cantilever.yaml")
    assert raw == apply_form(start, form_from_scene(start))[0]
    meta = json.loads((repo / "build/editor/drafts" / d["id"] / "meta.json").read_text())
    assert set(meta) == {"template", "template_sha256", "created_at", "login"}
    assert meta["template"] == "cantilever" and meta["login"] == "owner@github"
    assert d["template"] == "cantilever" and [r["rev"] for r in d["revisions"]] == [1]
    assert d["form"] == form_from_scene(start) and d["changes"] == []


def test_every_template_starts_a_draft(store, repo):
    ids = [t["id"] for t in store.templates()]
    assert ids == sorted(p.stem for p in (repo / "problems/scenes").glob("*.yaml"))
    for t in ids:
        d = store.create(t, LOGIN)
        assert d["changes"] == [], t


def test_templates_list(store):
    by = {t["id"]: t for t in store.templates()}
    assert by["cantilever"] == {"id": "cantilever", "name": "cantilever",
                                "physics": "elasticity", "author": "human", "h_mm": 2.5,
                                "cells": None}  # fmt: skip
    seen = store.templates(cells=lambda path, h: 1536 if path.stem == "cantilever" else None)
    assert {t["id"]: t["cells"] for t in seen}["cantilever"] == 1536


def test_a_draft_carries_its_start_form(store, repo):
    """The screen's [되돌리기] posts the start's form as a new revision, and offers the `void`
    role only for a start that lists its design regions: both come with every GET."""
    d = store.create("cantilever", LOGIN)
    start = form_from_scene(_raw(repo / "problems/scenes/cantilever.yaml"))
    assert d["start_form"] == start and d["design_list"] is False
    f = _form_with(store, d["id"], _force)
    store.add_revision(d["id"], 1, f)
    got = store.get(d["id"])
    assert got["form"] == f and got["start_form"] == start  # still the start's, not the latest
    raw = _raw(repo / "problems/scenes/cantilever.yaml")
    raw["roles"] = {"design": ["source"], "keep_solid": ["root", "tip"]}
    (repo / "problems/scenes/listed.yaml").write_text(yaml.safe_dump(raw, sort_keys=False))
    listed = store.create("listed", LOGIN)
    assert listed["design_list"] is True and listed["start_form"]["roles"]["tip_pad"] == "void"


def test_a_revision_is_the_form_on_the_start(store, repo):
    d = store.create("cantilever", LOGIN)
    f = _form_with(store, d["id"], _force)
    out = store.add_revision(d["id"], 1, f)
    assert out["rev"] == 2 and [c["field"] for c in out["changes"]] == ["loads.tip.force_N"]
    start = _raw(repo / "problems/scenes/cantilever.yaml")
    assert _raw(store.revision_path(d["id"], 2)) == apply_form(start, f)[0]
    got = store.get(d["id"])
    assert [r["rev"] for r in got["revisions"]] == [1, 2]
    assert got["changes"] == out["changes"] and got["form"]["loads"]["tip"]["force"][
        "elevation_deg"] == -45.0  # fmt: skip
    # the next form applies to the start again, not on top of r2
    out3 = store.add_revision(d["id"], 2, _form_with(store, d["id"], lambda f: _force(f, -90.0)))
    assert out3["changes"] == []


def test_a_template_edited_later_does_not_move_a_draft(store, repo):
    d = store.create("cantilever", LOGIN)
    p = repo / "problems/scenes/cantilever.yaml"
    p.write_text(p.read_text().replace("volume_fraction: 0.3", "volume_fraction: 0.4"))
    f = _form_with(store, d["id"], _force)
    out = store.add_revision(d["id"], 1, f)
    assert [c["field"] for c in out["changes"]] == ["loads.tip.force_N"]
    assert _raw(store.revision_path(d["id"], 2))["constraint"] == {"volume_fraction": 0.3}


def test_stale_base_rev_is_a_conflict(store):
    d = store.create("cantilever", LOGIN)
    store.add_revision(d["id"], 1, _form_with(store, d["id"], _force))
    with pytest.raises(Conflict):
        store.add_revision(d["id"], 1, _form_with(store, d["id"], _force))
    with pytest.raises(Conflict):
        store.add_revision(d["id"], 7, _form_with(store, d["id"], _force))


def test_a_bad_form_is_a_form_error_and_writes_nothing(store):
    d = store.create("cantilever", LOGIN)
    f = _form_with(store, d["id"], lambda f: f.update(sigma_deg=61))
    with pytest.raises(FormError) as e:
        store.add_revision(d["id"], 1, f)
    assert e.value.field == "sigma_deg"
    assert [r["rev"] for r in store.get(d["id"])["revisions"]] == [1]


def test_revision_files_are_never_rewritten(store):
    d = store.create("cantilever", LOGIN)
    r1 = store.revision_path(d["id"], 1)
    before = (r1.read_bytes(), r1.stat().st_mtime_ns)
    time.sleep(0.01)
    store.add_revision(d["id"], 1, _form_with(store, d["id"], _force))
    store.add_revision(d["id"], 2, _form_with(store, d["id"], lambda f: _force(f, -30.0)))
    assert (r1.read_bytes(), r1.stat().st_mtime_ns) == before
    assert not os.access(r1, os.W_OK) or os.geteuid() == 0  # read-only on disk
    assert [r["rev"] for r in store.get(d["id"])["revisions"]] == [1, 2, 3]
    shas = [r["sha256"] for r in store.get(d["id"])["revisions"]]
    assert len(set(shas)) == 3


def test_fifty_drafts_drop_the_oldest(repo):
    store = DraftStore(repo, max_drafts=50)
    ids = [store.create("cantilever", LOGIN)["id"] for _ in range(51)]
    base = repo / "build/editor/drafts"
    left = sorted(p.name for p in base.iterdir())
    assert len(left) == 50 and ids[0] not in left and set(ids[1:]) == set(left)
    with pytest.raises(NotFound):
        store.get(ids[0])


def test_unknown_names_are_refused(store):
    for bad in ("../../etc/passwd", "cantilever.yaml", "", "nope", 3, None):
        with pytest.raises(FormError) as e:
            store.create(bad, LOGIN)  # type: ignore[arg-type]
        assert e.value.field == "template"
    with pytest.raises(NotFound):
        store.get("d20261222T000000-abcdef")
    with pytest.raises(NotFound):
        store.get("../x")
    d = store.create("cantilever", LOGIN)
    with pytest.raises(NotFound):
        store.revision_path(d["id"], 2)


def test_a_mesh_template_is_not_offered(store, repo):
    p = repo / "problems/scenes/meshy.yaml"
    raw = _raw(repo / "problems/scenes/cantilever.yaml")
    raw["geometry"]["source"] = {"kind": "mesh", "path": "part.stl", "unit": "mm"}
    p.write_text(yaml.safe_dump(raw))
    assert "meshy" not in [t["id"] for t in store.templates()]
    with pytest.raises(FormError):
        store.create("meshy", LOGIN)


# previews


def test_preview_runs_at_the_run_h(previewer, repo):
    cant = repo / "problems/scenes/cantilever.yaml"
    out = run(previewer.preview(cant, 5.0))
    assert out["ok"] and out["grid"]["shape"] == [12, 4, 4]
    assert out["label"] == LABEL == "조건 미리보기 — 계산 전" and out["is_result"] is False
    sha = pv.file_sha256(cant)
    rel = f"build/editor/previews/{sha}-h5"
    assert out["scene_json"] == f"{rel}/scene.json"
    assert out["scene_url"] == f"/files/{repo.name}/{rel}/scene.json"
    assert (repo / rel / "scene.json").is_file() and (repo / rel / "preview.json").is_file()
    assert str(repo) not in json.dumps(out)  # no absolute path reaches the client
    assert run(previewer.preview(cant, None))["grid"]["shape"] == [24, 8, 8]  # the file's h


def test_preview_is_cached_per_sha_and_h(previewer, repo, calls):
    cant = repo / "problems/scenes/cantilever.yaml"
    first = run(previewer.preview(cant, 5.0))
    assert calls[0] == 1
    assert run(previewer.preview(cant, 5.0)) == first and calls[0] == 1  # nothing spawned
    assert run(previewer.ok_preview(cant, 5.0)) == first
    assert run(previewer.ok_preview(cant, 2.5)) is None and calls[0] == 1
    run(previewer.preview(cant, None))  # the file's h is 2.5: a new key
    assert calls[0] == 2
    assert run(previewer.preview(cant, 2.5))["grid"]["h_mm"] == 2.5 and calls[0] == 2


def test_two_previews_at_once_at_most(repo, fake, monkeypatch):
    monkeypatch.setenv("FAKE_SLEEP", "0.3")  # time for a third to start, if it would
    monkeypatch.setenv("FAKE_MEET", "2")  # the first ends only when the second is there
    p = Previewer(repo, command=fake["command"])
    scenes = []
    for i in range(5):
        s = repo / f"problems/scenes/s{i}.yaml"
        s.write_text(f"# {i}\n")
        scenes.append(s)

    async def many():
        return await asyncio.gather(*(p.preview(s, 2.5) for s in scenes))

    outs = run(many())
    assert all(o["ok"] for o in outs)
    events = []
    for line in fake["log"].read_text().splitlines():
        kind, t, _ = line.split()
        events.append((float(t), 1 if kind == "start" else -1))
    now = peak = 0
    for _, d in sorted(events):
        now += d
        peak = max(peak, now)
    assert peak == 2


def test_a_readers_preview_never_waits_for_the_ones_nobody_asked_for(repo, monkeypatch):
    """Opening the editor on a cold cache warms every start's preview. All at once they took both
    slots, and the reader's own came after them: more than 40 s in CI (2026-12-25)."""
    names = [f"s{i}" for i in range(5)] + ["mine"]
    for n in names:
        (repo / f"problems/scenes/{n}.yaml").write_text(f"# {n}\n")
    cold = [(repo / f"problems/scenes/s{i}.yaml", 2.5) for i in range(5)]
    started: list[str] = []
    ends: dict[str, asyncio.Event] = {}

    async def held(self, args):
        name = Path(next(a for a in args if a.endswith(".yaml"))).stem
        started.append(name)
        ends[name] = asyncio.Event()
        await ends[name].wait()
        return 0, json.dumps({"ok": True, "schema": pv.PREVIEW_SCHEMA})

    monkeypatch.setattr(pv.Previewer, "_run", held)
    p = Previewer(repo, command=("unused",))

    async def turns(n=20):
        for _ in range(n):
            await asyncio.sleep(0)

    async def story():
        p.warm(cold)
        await turns()
        assert started == ["s0"]  # one at a time: the other slot stays free
        p.warm(cold)  # a second listing meanwhile: nothing runs twice
        mine = asyncio.create_task(p.preview(repo / "problems/scenes/mine.yaml", 2.5))
        await turns()
        assert started == ["s0", "mine"]
        ends["s0"].set()
        await turns()
        assert started == ["s0", "mine"]  # no new one while the reader waits
        ends["mine"].set()
        assert (await mine)["ok"]
        for i in range(1, 5):
            await turns()
            assert started[2:] == [f"s{k}" for k in range(1, i + 1)]
            ends[f"s{i}"].set()
        await p._warming

    run(asyncio.wait_for(story(), 60))
    assert len(started) == 6


def test_the_same_preview_twice_at_once_runs_once(repo, fake, monkeypatch):
    monkeypatch.setenv("FAKE_SLEEP", "0.3")
    p = Previewer(repo, command=fake["command"])
    s = repo / "problems/scenes/cantilever.yaml"

    async def twice():
        return await asyncio.gather(p.preview(s, 2.5), p.preview(s, 2.5))

    a, b = run(twice())
    assert a == b and _starts(fake["log"]) == 1


def test_preview_timeout_is_reported_in_korean(repo, fake, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "hang")
    p = Previewer(repo, command=fake["command"], timeout_s=1.0)
    s = repo / "problems/scenes/cantilever.yaml"
    limit, limits = asyncio.wait_for, []

    async def once_it_hangs(what, timeout):
        """The limit passes when the process is where it hangs, however long its start took."""
        limits.append(timeout)
        task = asyncio.ensure_future(what)
        while not (fake["log"].exists() and "child" in fake["log"].read_text()):
            await asyncio.sleep(0.02)
        return await limit(task, 0.05)

    with monkeypatch.context() as m:
        m.setattr(asyncio, "wait_for", once_it_hangs)
        out = run(p.preview(s, 2.5))
    assert limits == [1.0]
    assert Previewer(repo).timeout_message == TIMEOUT_KO  # the default 60 s
    message = "미리보기가 1초 안에 끝나지 않았습니다"
    assert out == {"ok": False, "error": {"field": None, "message": message},
                   "label": LABEL, "is_result": False, "scene_url": None}  # fmt: skip
    lines = fake["log"].read_text().splitlines()
    child = int(next(x for x in lines if x.startswith("child")).split()[1])
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline and _alive(child):
        time.sleep(0.05)
    assert not _alive(child)  # the whole process group was killed
    monkeypatch.setenv("FAKE_MODE", "ok")
    p.timeout_s = 60.0
    assert run(p.preview(s, 2.5))["ok"]  # a timeout is not cached


def _alive(pid: int) -> bool:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return False
    return stat.rsplit(")", 1)[1].split()[0] != "Z"


def test_an_unavailable_scene_json_gets_no_url(repo, fake, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "unavailable")
    p = Previewer(repo, command=fake["command"])
    out = run(p.preview(repo / "problems/scenes/cantilever.yaml", 2.5))
    assert out["ok"] and out["scene_json_status"].startswith("unavailable")
    assert out["scene_url"] is None


def test_a_broken_command_is_a_failed_preview_not_cached(repo, calls):
    p = Previewer(repo, command=(sys.executable, "-c", "import sys; print('x'); sys.exit(3)"))
    s = repo / "problems/scenes/cantilever.yaml"
    out = run(p.preview(s, 2.5))
    assert out["ok"] is False and out["error"]["field"] is None and out["scene_url"] is None
    assert "미리보기" in out["error"]["message"]
    run(p.preview(s, 2.5))
    assert calls[0] == 2


def test_the_default_command_ends_in_json():
    from trabec.cli import PREVIEW_SCHEMA

    assert PREVIEW_COMMAND == ("uv", "run", "trabec", "scene", "preview", "--json")
    assert pv.PREVIEW_SCHEMA == PREVIEW_SCHEMA


# routes


def test_routes_draft_revision_preview(client, repo):
    r = client.get("/api/editor/templates")
    assert r.status_code == 200
    assert "cantilever" in [t["id"] for t in r.json()["templates"]]
    assert r.json()["max_cells"] == 200_000  # the h choices the screen offers stay under it
    r = _post(client, "/api/editor/drafts", {"template": "cantilever"})
    assert r.status_code == 201, r.text
    d = r.json()
    did = d["id"]
    got = client.get(f"/api/editor/drafts/{did}")
    assert got.status_code == 200 and got.json() == d
    f = copy.deepcopy(d["form"])
    _force(f)
    r = _post(client, f"/api/editor/drafts/{did}/revisions", {"base_rev": 1, "form": f})
    assert r.status_code == 201, r.text
    body = r.json()
    assert set(body) == {"rev", "sha256", "changes"} and body["rev"] == 2
    r = _post(client, f"/api/editor/drafts/{did}/revisions/2/preview", {"h_mm": 5})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["ok"] and out["grid"]["shape"] == [12, 4, 4] and out["label"] == LABEL
    assert str(repo) not in r.text
    assert client.get(out["scene_url"]).status_code == 200  # served by /files/
    r = _post(client, f"/api/editor/drafts/{did}/revisions/1/preview", {})
    assert r.json()["grid"]["h_mm"] == 2.5  # the revision's own h


def test_stale_base_rev_is_409(client):
    did = _post(client, "/api/editor/drafts", {"template": "cantilever"}).json()["id"]
    f = client.get(f"/api/editor/drafts/{did}").json()["form"]
    _force(f)
    url = f"/api/editor/drafts/{did}/revisions"
    assert _post(client, url, {"base_rev": 1, "form": f}).status_code == 201
    r = _post(client, url, {"base_rev": 1, "form": f})
    assert r.status_code == 409 and r.json()["field"] == "base_rev"
    assert any("가" <= ch <= "힣" for ch in r.json()["error"])


def test_a_bad_form_is_422_naming_the_field(client):
    did = _post(client, "/api/editor/drafts", {"template": "cantilever"}).json()["id"]
    f = client.get(f"/api/editor/drafts/{did}").json()["form"]
    url = f"/api/editor/drafts/{did}/revisions"
    for body, field in [
        ({"base_rev": 1, "form": {**f, "sigma_deg": 10**400}}, "sigma_deg"),
        ({"base_rev": 1, "form": {**f, "extra": 1}}, "extra"),
        ({"base_rev": True, "form": f}, "base_rev"),
        ({"base_rev": 10**400, "form": f}, "base_rev"),
        ({"base_rev": 1, "form": "x"}, ""),
        ({"base_rev": 1}, "form"),
        ({"base_rev": 1, "form": f, "path": "/etc"}, "path"),
    ]:
        r = _post(client, url, body)
        assert r.status_code == 422, (body, r.text)
        assert r.json()["field"] == field, (field, r.json())


def test_an_engine_refusal_names_the_engine_field(client):
    """A force off the swing's plane passes the form; the preview names the engine's field."""
    did = _post(client, "/api/editor/drafts", {"template": "cantilever"}).json()["id"]
    f = client.get(f"/api/editor/drafts/{did}").json()["form"]
    _force(f)
    f["loads"]["tip"]["force"]["azimuth_deg"] = 0.0  # x-z: off the y-z swing plane
    r = _post(client, f"/api/editor/drafts/{did}/revisions", {"base_rev": 1, "form": f})
    assert r.status_code == 201
    r = _post(client, f"/api/editor/drafts/{did}/revisions/2/preview", {})
    out = r.json()
    assert out["ok"] is False and out["error"]["field"] == "cases.swing.direction.plane"
    assert out["scene_url"] is None and out["label"] == LABEL
    # the reader's line is Korean; the engine's own English stays as the detail
    assert out["error"]["message"] == pv.ENGINE_REFUSED_KO, out["error"]
    assert out["error"]["message"].endswith("습니다.") and not any(
        "a" <= c.lower() <= "z" for c in out["error"]["message"])  # fmt: skip
    detail = out["error"]["detail"]
    assert isinstance(detail, str) and detail and any("a" <= c <= "z" for c in detail)
    cached = _post(client, f"/api/editor/drafts/{did}/revisions/2/preview", {}).json()
    assert cached["error"] == out["error"]  # the cached answer says the same


def test_client_cannot_name_paths(client):
    assert client.post("/api/editor/drafts", json={"template": "../../etc/passwd"},
                       headers=GOOD).status_code == 422  # fmt: skip
    for body in ({"template": "cantilever", "path": "x"}, {}, {"template": ["cantilever"]}):
        assert _post(client, "/api/editor/drafts", body).status_code == 422
    did = _post(client, "/api/editor/drafts", {"template": "cantilever"}).json()["id"]
    url = f"/api/editor/drafts/{did}/revisions/1/preview"
    for body, field in [({"h_mm": 2.7}, "h_mm"), ({"h_mm": "5"}, "h_mm"),
                        ({"h_mm": 10**400}, "h_mm"), ({"out": "/tmp"}, "out")]:  # fmt: skip
        r = _post(client, url, body)
        assert (r.status_code, r.json()["field"]) == (422, field)


@pytest.mark.parametrize(
    "path",
    [
        "drafts/x",
        "drafts/d20261222T000000-abcdef",  # well formed, no such draft
        "drafts/D20261222T000000-abcdef",
        "drafts/d20261222T000000-abcdef0",
        "drafts/..%2F..%2Fetc",
    ],
)
def test_bad_or_unknown_draft_ids_are_404(client, path):
    r = client.get(f"/api/editor/{path}")
    assert r.status_code == 404 and r.json()["field"] is None
    r = _post(client, f"/api/editor/{path}/revisions", {"base_rev": 1, "form": {}})
    assert r.status_code == 404


def test_bad_or_unknown_revisions_are_404(client):
    did = _post(client, "/api/editor/drafts", {"template": "cantilever"}).json()["id"]
    for rev in ("0", "01", "2", "10000", "-1", "x"):
        r = _post(client, f"/api/editor/drafts/{did}/revisions/{rev}/preview", {})
        assert r.status_code == 404, rev


def test_editor_posts_pass_the_guard_first(client):
    r = client.post("/api/editor/drafts", content='{"template": "cantilever"}',
                    headers={**GOOD, "origin": "https://evil.example"})  # fmt: skip
    assert r.status_code == 403
    r = client.post("/api/editor/drafts/x/revisions", content="{}",
                    headers={**GOOD, "tailscale-user-login": "stranger"})  # fmt: skip
    assert r.status_code == 403  # a refused request learns nothing about the draft


def test_templates_fill_their_cells_from_previews(repo, fake, monkeypatch):
    with _app(repo, monkeypatch, command=fake["command"]) as c:
        first = c.get("/api/editor/templates").json()["templates"]
        assert all(t["cells"] is None for t in first)
        until = time.monotonic() + 60
        while True:  # previews started behind the answer
            second = c.get("/api/editor/templates").json()["templates"]
            if all(t["cells"] == 7 for t in second) or time.monotonic() > until:
                break
            time.sleep(0.05)
        assert all(t["cells"] == 7 for t in second)
        assert _starts(fake["log"]) == len(first)  # each once, however often it was listed


def test_the_server_ends_without_the_previews_nobody_waits_for(repo, fake, monkeypatch):
    """Its end once waited for every start's preview."""
    monkeypatch.setenv("FAKE_MODE", "hang")
    with _app(repo, monkeypatch, command=fake["command"]) as c:
        assert c.get("/api/editor/templates").status_code == 200
        until = time.monotonic() + 60
        while "child" not in fake["log"].read_text() and time.monotonic() < until:
            time.sleep(0.02)
    lines = fake["log"].read_text().splitlines()
    (child,) = [int(x.split()[1]) for x in lines if x.startswith("child")]
    until = time.monotonic() + 30
    while _alive(child) and time.monotonic() < until:
        time.sleep(0.02)
    assert not _alive(child)  # and none outlives it


# the other collectors do not read the editor's folders


def test_drafts_are_not_listed_as_scenes(store, repo, previewer, tmp_path):
    from dashboard.live import collect_live
    from dashboard.runs import collect_runs
    from dashboard.scenes import collect_scenes
    from dashboard.verdicts import collect_verdicts

    d = store.create("cantilever", LOGIN)
    run(previewer.preview(store.revision_path(d["id"], 1), 5.0))
    ed = repo / "build/editor"
    for rel in ("x/history.json", "x/q4.json", "x/live/frame.json", "x/design.png"):
        (ed / rel).parent.mkdir(parents=True, exist_ok=True)
        (ed / rel).write_text("{}")
    shutil.rmtree(repo / "problems")
    roots = [Root("wt-ed", repo)]
    guard = Guard(home=tmp_path)
    ex = list(DEFAULT_EXCLUDE_DIRS)
    assert collect_scenes(roots, guard, ex)["scenes"] == []
    runs = collect_runs(roots, guard, 200, ex)
    assert runs["runs"] == [] and runs["errors"] == []
    verdicts = collect_verdicts(roots, guard, None, ex)
    assert all(v["results"] == [] for v in verdicts["verdicts"]) and verdicts["errors"] == []
    live = collect_live(roots, guard, time.time(), 60.0, ex)
    assert live["live"] == [] and live["errors"] == []
    from dashboard.media import collect_media

    media = collect_media(roots, guard, 60, ex)
    assert "design.png" not in json.dumps(media)


# read-only blocks: a start with a couple, a three-node clamp and a free body


def test_a_draft_lists_its_read_only_conditions(store, repo):
    from dashboard.editor.form import locked_conditions
    from tests.dashboard.test_editor_form import LOCKED

    (repo / "problems/scenes/locked.yaml").write_text(yaml.safe_dump(LOCKED, sort_keys=False))
    assert "locked" in [t["id"] for t in store.templates()]
    d = store.create("locked", LOGIN)
    assert d["changes"] == [] and d["locked"] == locked_conditions(LOCKED)
    assert [x["field"] for x in store.get(d["id"])["locked"]] == [
        "supports[0]", "loads.twist", "inertia_relief"
    ]  # fmt: skip
    r1 = _raw(store.revision_path(d["id"], 1))
    for key in ("loads", "supports", "inertia_relief", "regions", "cases"):
        assert r1[key] == LOCKED[key], key
    f = _form_with(store, d["id"], lambda f: f["constraint"].update(volume_fraction=0.25))
    out = store.add_revision(d["id"], 1, f)
    assert [c["field"] for c in out["changes"]] == ["constraint.volume_fraction"]
    assert store.get(d["id"])["locked"] == locked_conditions(LOCKED)
    assert store.create("cantilever", LOGIN)["locked"] == []
