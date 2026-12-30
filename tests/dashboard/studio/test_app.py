"""The studio's web app (`dashboard/studio/app.py`) on a stand-in engine (`studio_engine.py`), in
a checkout of its own in tmp_path; one test asks the real engine."""

from __future__ import annotations

import ast
import base64
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import quote, urljoin

import pytest
import yaml

pytest.importorskip("httpx2")

from dashboard import app as research  # noqa: E402
from dashboard.files import Guard  # noqa: E402
from dashboard.scenes import conditions_digest  # noqa: E402
from dashboard.studio import app as studio_app  # noqa: E402
from dashboard.studio.app import create_app  # noqa: E402
from dashboard.studio.confirm import confirmation_text  # noqa: E402
from dashboard.studio.examples import CARDS  # noqa: E402
from tests.dashboard.client import BASE, client_of  # noqa: E402
from tests.dashboard.conftest import write_live  # noqa: E402
from tests.dashboard.studio.test_parts import cube  # noqa: E402
from tests.dashboard.test_viewer import scene_doc  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
STUDIO = ROOT / "dashboard/studio"
ENGINE = (sys.executable, str(Path(__file__).with_name("studio_engine.py")))
REAL = (sys.executable, "-m", "trabec.cli")
HANGUL = re.compile(r"[ㄱ-ㆎ가-힣]")
RUN = {"h_mm": 2.5, "max_iter": 300}
ENDED = ("done", "not_converged", "refused", "failed", "cancelled", "interrupted")


class Studio:
    """A client of the app over `repo`, which asks as the studio's own page does."""

    def __init__(self, repo: Path, client):
        self.repo, self.client = repo, client

    def plan(self, **plan) -> None:
        (self.repo / "plan.json").write_text(json.dumps(plan))

    def get(self, url: str, status: int = 200, **more):
        r = self.client.get(url, **more)
        assert r.status_code == status, r.text
        return r

    def post(self, url: str, body: object = None, status: int = 200) -> dict:
        body = {} if body is None else body
        r = self.client.post(url, json=body, headers={"origin": BASE})
        assert r.status_code == status, r.text
        return r.json()

    def error(self, answer: dict, field: str | None) -> dict:
        """The refusal, said about `field` in both languages."""
        err = answer["error"]
        assert err["field"] == field
        assert HANGUL.search(err["ko"]) and err["en"] and not HANGUL.search(err["en"])
        return err

    def draft(self, example: str = "cantilever") -> dict:
        return self.post("/api/drafts", {"example": example}, 201)

    def preview(self, draft: str, h: float = 2.5, rev: int = 1, status: int = 200) -> dict:
        return self.post(f"/api/drafts/{draft}/revisions/{rev}/preview", {"h_mm": h}, status)

    def token(self) -> str:
        d = self.draft()["id"]
        self.preview(d)
        return self.post(f"/api/drafts/{d}/revisions/1/confirm", {"run": RUN})["token"]

    def run(self, **plan) -> str:
        self.plan(**plan)
        return self.post("/api/runs", {"token": self.token(), "title": None}, 201)["id"]

    def until(self, id: str, *states: str) -> dict:
        end = time.monotonic() + 60
        while (run := self.get(f"/api/runs/{id}").json())["state"] not in states:
            assert time.monotonic() < end, run
            time.sleep(0.02)
        return run

    def ended(self, **plan) -> dict:
        return self.until(self.run(**plan), *ENDED)

    def folder(self, id: str) -> Path:
        return self.repo / "build/studio/runs" / id


@pytest.fixture
def repo(tmp_path) -> Path:
    repo = (tmp_path / "checkout").resolve()
    shutil.copytree(ROOT / "problems/scenes", repo / "problems/scenes")
    return repo


@pytest.fixture
def studio(repo):
    with client_of(create_app(repo, ENGINE)) as client:
        yield Studio(repo, client)


# ---- who may ask -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "host",
    ["evil.example", "evil.example:4770", "127.0.0.1", "127.0.0.1:4771", "localhost", "",
     "127.0.0.1:4770.evil.example", "[::1]:4770"],
)  # fmt: skip
@pytest.mark.parametrize("path", ["/", "/api/examples", "/files/studio/x", "/shared/cut.js"])
def test_another_host_is_refused(studio, host, path):
    answer = studio.get(path, 403, headers={"host": host}).json()
    assert BASE in studio.error(answer, None)["en"]


@pytest.mark.parametrize("host", ["127.0.0.1:4770", "localhost:4770", "LOCALHOST:4770"])
def test_its_own_names_are_answered(studio, host):
    studio.get("/api/examples", headers={"host": host})


def test_two_hosts_are_refused(studio):
    r = studio.client.get("/", headers=[("host", "127.0.0.1:4770"), ("host", "evil.example")])
    assert r.status_code == 403


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"origin": "http://evil.example"},
        {"origin": "null"},
        {"origin": "https://127.0.0.1:4770"},
        {"origin": "http://127.0.0.1:4771"},
        {"origin": "http://localhost:4770"},  # its own name, but not the one of this request
        {"origin": BASE, "sec-fetch-site": "cross-site"},
        {"origin": BASE, "sec-fetch-site": "same-site"},
    ],
)
@pytest.mark.parametrize("path", ["/api/drafts", "/api/runs", "/api/runs/x/stop", "/api/nothing"])
def test_a_post_of_another_site_is_refused(studio, headers, path):
    r = studio.client.post(path, json={"example": "cantilever"}, headers=headers)
    assert r.status_code == 403
    studio.error(r.json(), None)
    assert not (studio.repo / "build/studio/drafts").exists()


def test_localhost_may_post_to_itself(studio):
    headers = {"host": "localhost:4770", "origin": "http://localhost:4770",
               "sec-fetch-site": "same-origin"}  # fmt: skip
    r = studio.client.post("/api/drafts", json={"example": "cantilever"}, headers=headers)
    assert r.status_code == 201


@pytest.mark.parametrize("kind", ["text/plain", "application/x-www-form-urlencoded", ""])
def test_a_post_that_is_not_json_is_refused(studio, kind):
    r = studio.client.post(
        "/api/drafts", content=b'{"example": "cantilever"}',
        headers={"origin": BASE, "content-type": kind},
    )  # fmt: skip
    assert r.status_code == 415
    studio.error(r.json(), None)


def _raw(studio, content, status: int) -> None:
    headers = {"origin": BASE, "content-type": "application/json"}
    r = studio.client.post("/api/drafts", content=content, headers=headers)
    assert r.status_code == status
    studio.error(r.json(), None)


def test_a_body_over_the_limit_is_refused(studio):
    big = b'{"name": "' + b"x" * (512 * 1024) + b'"}'
    _raw(studio, big, 413)
    _raw(studio, iter([big[:300_000], big[300_000:]]), 413)  # without a Content-Length


@pytest.mark.parametrize(
    "body",
    [b"", b"{", b"[]", b'"x"', b'{"example": NaN}', b'{"example": 1e999}', b'{"example": "\xff"}',
     b'{"example": "\\ud800"}', b'{"example": ' + b"[" * 100_000],
)  # fmt: skip
def test_a_body_that_is_no_json_object_is_refused(studio, body):
    _raw(studio, body, 422)


def test_the_security_headers_are_the_dashboards(studio, monkeypatch):
    monkeypatch.setattr(studio.client.app.state.runner, "list", lambda: 1 / 0)
    data = {"/api/examples": 200, "/api/nothing": 404, "/files/studio/x": 404, "/api/runs": 500}
    page = {"/": 200, "/shared/cut.js": 200, "/nothing.js": 404}
    for path, status in {**data, **page}.items():
        r = studio.client.get(path)
        assert r.status_code == status
        got = {k: r.headers.get(k.decode(), "").encode() for k in research.SECURITY_HEADERS}
        assert got == research.SECURITY_HEADERS, path
        assert "access-control-allow-origin" not in r.headers
        name, value = research.OWN_SITE_ONLY
        if path in data:
            assert r.headers[name.decode()] == value.decode()
            assert r.headers["cache-control"] == "no-store"
        else:
            assert r.headers["cache-control"] == "no-cache"


def test_a_bug_is_a_plain_500(studio, monkeypatch):
    monkeypatch.setattr(studio.client.app.state.runner, "list", lambda: 1 / 0)
    r = studio.get("/api/runs", 500)
    studio.error(r.json(), None)
    assert "ZeroDivision" not in r.text and "Traceback" not in r.text


def test_unknown_addresses_are_json(studio):
    studio.error(studio.get("/api/nothing", 404).json(), None)


def test_a_wrong_method_has_its_own_message(studio):
    unknown = studio.get("/api/nothing", 404).json()["error"]
    for method, path in (("PUT", "/api/runs"), ("POST", "/api/examples"), ("DELETE", "/")):
        r = studio.client.request(method, path, headers={"origin": BASE}, json={})
        assert r.status_code == 405
        assert studio.error(r.json(), None)["en"] != unknown["en"]
    r = studio.client.get("/api/drafts/x/revisions")
    assert (r.status_code, r.headers["allow"]) == (405, "POST")
    r = studio.client.post("/api/nothing", headers={"origin": BASE}, json={})
    assert r.status_code == 404 and r.json()["error"] == unknown


# ---- what it is made of ----------------------------------------------------------------------


def _imports(path: Path) -> set[str]:
    """Every module a file of dashboard/studio names in an import, with absolute names."""
    package = ["dashboard", "studio"]
    found = set()
    for n in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(n, ast.Import):
            found |= {a.name for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            base = package[: len(package) - n.level + 1] if n.level else []
            module = ".".join([*base, *([n.module] if n.module else [])])
            found |= {module} | {f"{module}.{a.name}" for a in n.names}
    return found


ENGINE_SIDE = ("trabec", "torch", "numpy", "scipy")
PAID_SIDE = tuple(f"dashboard.editor.{m}" for m in ("jobs", "confirm", "passkey", "budget"))


def test_the_studio_never_imports_the_engine_or_what_spends_money():
    files = sorted(STUDIO.rglob("*.py"))
    assert {"app.py", "__main__.py", "runner.py"} <= {p.name for p in files}
    for path in files:
        for name in _imports(path):
            for bad in ENGINE_SIDE + PAID_SIDE:
                assert name != bad and not name.startswith(bad + "."), f"{path.name}: {name}"
        for n in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            bad = ("modal",) if path.name == "updates.py" else ("uv", "modal")  # it brings packages
            assert not (isinstance(n, ast.Constant) and n.value in bad), path.name


def test_nothing_it_loads_imports_them_either():
    code = "import sys, dashboard.studio.app, dashboard.studio.__main__; print(*sys.modules)"
    got = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True)
    loaded = set(got.stdout.split())
    assert "dashboard.studio.app" in loaded, got.stderr
    assert not loaded & {*ENGINE_SIDE, *PAID_SIDE, "webauthn", "modal", "httpx2"}


def test_the_previews_run_the_same_engine(studio):
    previewer = studio.client.app.state.previewer
    assert previewer.command == (*ENGINE, "scene", "preview", "--json")


# ---- the page --------------------------------------------------------------------------------


def test_the_page_and_the_shared_modules(studio):
    assert "trabec studio" in studio.get("/").text
    for name in ("viewer3d.js", "scene-geom.js", "live-geom.js", "cut.js", "editor-form.js",
                 "css/view3d.css", "vendor/three/three.module.js",
                 "vendor/three/addons/STLLoader.js"):  # fmt: skip
        r = studio.get(f"/shared/{name}")
        assert r.content == (ROOT / "dashboard/web" / name).read_bytes()
    assert "javascript" in studio.get("/shared/cut.js").headers["content-type"]
    assert "viewer-words.js" in studio_app.SHARED


IMPORT = re.compile(
    r"""^\s*(?:import|export)\s*(?:[\w$*{},\s]+?\bfrom\s*)?["']([^"']+)["']|"""
    r"""\bimport\(\s*["']([^"']+)["']""",
    re.M,
)


def test_every_import_of_a_shared_module_is_served(studio):
    here = {n for n in studio_app.SHARED if (ROOT / "dashboard/web" / n).exists()}
    assert studio_app.SHARED - here <= {"viewer-words.js"}  # on another branch
    left, seen = [f"/shared/{n}" for n in here if n.endswith(".js")], set()
    while left:
        if (url := left.pop()) in seen:
            continue
        seen.add(url)
        for found in IMPORT.findall(studio.get(url).text):
            name = "".join(found)
            if name == "three":  # the page's import map
                left.append("/shared/vendor/three/three.module.js")
            else:
                assert name.startswith("."), f"{url} imports {name}"
                left.append(urljoin(url, name))
    assert {"/shared/ask.js", "/shared/vendor/three/three.core.js"} <= seen


@pytest.mark.parametrize(
    "name",
    ["app.js", "index.html", "editor.js", "enroll.html", "css/editor.css", "css", "vendor", "",
     "vendor/../app.js", "vendor/%2e%2e/app.js", "..%2fapp.py", "%2e%2e/config.py",
     "vendor/%2e%2e/%2e%2e/config.py", "/etc/passwd", "CUT.JS", "cut.js%00"],
)  # fmt: skip
def test_no_other_file_of_the_dashboard_is_shared(studio, name):
    assert studio.client.get(f"/shared/{name}").status_code == 404


# ---- conditions ------------------------------------------------------------------------------


def test_the_examples(studio):
    cards = studio.get("/api/examples").json()["examples"]
    assert [c["id"] for c in cards] == list(CARDS)
    assert cards[0] == {"id": "cantilever", "name": "cantilever", "physics": "elasticity",
                        "h_mm": 2.5, "cells": 1536, "seconds": 44, "long_run": False}  # fmt: skip
    assert all(isinstance(c["cells"], int) and 0 < c["cells"] <= 200_000 for c in cards)
    assert not (studio.repo / "scenes.jsonl").exists()  # no engine for a list


def test_a_draft_of_an_example(studio):
    d = studio.draft("wall_bracket")
    assert (d["example"], d["own_h_mm"], d["start_h_mm"]) == ("wall_bracket", 5.0, 4.0)
    assert d["limits"] == {"max_cells": 200_000, "max_iter": 300,
                           "h_mm": [1.0, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0]}  # fmt: skip
    assert [r["rev"] for r in d["revisions"]] == [1] and d["changes"] == []
    assert d["form"] == d["start_form"]
    assert studio.get(f"/api/drafts/{d['id']}").json() == d


def test_an_opened_file(studio):
    text = (ROOT / "problems/scenes/cantilever.yaml").read_text().replace("h_mm: 2.5", "h_mm: 0.4")
    d = studio.post("/api/drafts", {"name": "cantilever", "text": text}, 201)
    # called like an example, but not one; its own cells are too many, so it starts at finer's limit
    assert (d["example"], d["template"], d["own_h_mm"]) == (None, "cantilever", 0.4)
    assert d["start_h_mm"] == 0.8
    studio.preview(d["id"], d["start_h_mm"])


def named(line: str) -> str:
    """The cantilever with `line` in place of its name."""
    text = (ROOT / "problems/scenes/cantilever.yaml").read_text()
    return text.replace("name: cantilever\n", line)


@pytest.mark.parametrize(
    "line, title",
    [("name: my hook\n", "my hook"), ('name: " a\\nb "\n', "a b"),
     ("name: heat_sink\n", "heat_sink"), ("", "File 3"),
     ("name:\n", "File 3"), ('name: ""\n', "File 3"), ('name: " \\u200b"\n', "File 3")],
)  # fmt: skip
def test_an_opened_part_has_one_name(studio, line, title):
    """The scene's own; the file's when the scene has none."""
    d = studio.post("/api/drafts", {"name": "File 3.YAML", "text": named(line)}, 201)
    assert (d["title"], d["example"]) == (title, None)
    assert studio.get(f"/api/drafts/{d['id']}").json()["title"] == title
    studio.preview(d["id"])
    token = studio.post(f"/api/drafts/{d['id']}/revisions/1/confirm", {"run": RUN})["token"]
    run = studio.post("/api/runs", {"token": token, "title": None}, 201)
    assert run["title"] == title
    assert studio.get("/api/runs").json()["runs"][0]["title"] == title
    url = studio.until(run["id"], "done")["result"]["stl_url"]
    said = studio.get(url + "&download=1").headers["content-disposition"]
    assert f'"{title.replace(" ", "-")}-{run["id"]}.stl"' in said
    assert studio.post(f"/api/runs/{run['id']}/draft", {}, 201)["title"] == title


@pytest.mark.parametrize("line, title", [("name: my hook\n", "my hook"), ("", "File 3")])
def test_the_engine_calls_an_opened_part_by_that_name(repo, line, title):
    with client_of(create_app(repo, REAL)) as client:
        studio = Studio(repo, client)
        d = studio.post("/api/drafts", {"name": "File 3.yaml", "text": named(line)}, 201)["id"]
        studio.preview(d)
        asked = studio.post(f"/api/drafts/{d}/revisions/1/confirm", {"run": RUN})
    assert asked["summary"].startswith(f"scene {title}: ")


def test_a_name_the_engine_refuses_is_left_to_it(studio):
    text = named("name: 3\n")
    d = studio.post("/api/drafts", {"name": "File 3.yaml", "text": text}, 201)
    assert d["title"] == "File 3"
    r1 = studio.repo / "build/studio/drafts" / d["id"] / "r1.yaml"
    assert yaml.safe_load(r1.read_text())["name"] == 3


@pytest.mark.parametrize("example", list(CARDS))
def test_an_example_is_called_as_its_card(studio, example):
    scene = yaml.safe_load((ROOT / f"problems/scenes/{example}.yaml").read_text())
    assert studio.draft(example)["title"] == example == scene["name"]  # a run has the scene's


@pytest.mark.parametrize(
    "body, field",
    [
        ({}, "example"),
        ({"example": "nowhere"}, "example"),
        ({"example": "../scenes/cantilever"}, "example"),
        ({"example": ["cantilever"]}, "example"),
        ({"example": "cantilever", "more": 1}, "more"),
        ({"name": "x.yaml"}, "text"),
        ({"name": 3, "text": "a: 1"}, "name"),
        ({"name": "x.yaml", "text": 3}, "text"),
        ({"name": "x.yaml", "text": "a: 1"}, "file"),
    ],
)
def test_a_draft_that_cannot_be_made(studio, body, field):
    studio.error(studio.post("/api/drafts", body, 422), field)


@pytest.mark.parametrize("own_h", ["0.01", "1.0e-300"])
def test_a_file_with_very_fine_cells_opens_and_is_asked_for_at_a_coarser_h(studio, own_h):
    text = (ROOT / "problems/scenes/cantilever.yaml").read_text()
    text = text.replace("h_mm: 2.5", f"h_mm: {own_h}")
    d = studio.post("/api/drafts", {"name": "x.yaml", "text": text}, 201)
    studio.error(studio.preview(d["id"], float(own_h), status=422), "h_mm")
    assert not (studio.repo / "scenes.jsonl").exists()  # the engine never saw its own h
    assert studio.preview(d["id"], d["start_h_mm"])["grid"]["cells"] <= 200_000
    studio.preview(d["id"])
    asked = studio.post(f"/api/drafts/{d['id']}/revisions/1/confirm", {"run": RUN})
    assert "grid at h 2.5 mm" in asked["summary"]


def _cantilever(length: str = "60.0", h: str = "2.5") -> dict:
    text = (ROOT / "problems/scenes/cantilever.yaml").read_text()
    source = "source: {kind: box, min_mm: [0.0, 0.0, 0.0], max_mm: [60.0,"
    assert source in text
    text = text.replace(source, source.replace("60.0", length)).replace("h_mm: 2.5", f"h_mm: {h}")
    return {"name": "x.yaml", "text": text}


def _drafts(studio) -> list[str]:
    base = studio.repo / "build/studio/drafts"
    return [p.name for p in base.iterdir()] if base.exists() else []


@pytest.mark.parametrize(
    "length, h", [("1.0e+300", "1.0e-300"), ("1.7e+308", "0.5"), ("1.0e+10", "1.0e-300")]
)
def test_a_grid_that_cannot_be_counted_is_refused(studio, length, h):
    err = studio.error(studio.post("/api/drafts", _cantilever(length, h), 422), "file")
    assert "cells" in err["en"]
    assert _drafts(studio) == []


@pytest.mark.parametrize("length, h", [("1.0e+300", "2.5"), ("60.0", "1.0e-300")])
def test_a_grid_that_can_be_counted_opens_at_a_size_that_fits(studio, length, h):
    d = studio.post("/api/drafts", _cantilever(length, h), 201)
    assert studio.get(f"/api/drafts/{d['id']}").json() == d
    studio.preview(d["id"], d["start_h_mm"])  # no refusal: at most 200,000 cells
    studio.error(studio.preview(d["id"], float(h), status=422), "h_mm")


@pytest.mark.parametrize("where", ["the store", "the studio"])
def test_a_draft_whose_answer_fails_is_removed(studio, monkeypatch, where):
    id = studio.ended()["id"]
    before = _drafts(studio)

    def fail(*_):
        raise RuntimeError("forced")

    if where == "the store":
        monkeypatch.setattr(studio_app.DraftStore, "get", fail)
    else:
        monkeypatch.setattr(studio_app.parts, "apply_form", fail)
    studio.error(studio.post("/api/drafts", {"example": "cantilever"}, 500), None)
    studio.error(studio.post("/api/drafts", _cantilever(), 500), None)
    studio.error(studio.post(f"/api/runs/{id}/draft", {}, 500), None)
    assert _drafts(studio) == before


def test_a_revision_says_its_changes_in_both_languages(studio):
    d = studio.draft("heated_bracket")
    form = {**d["form"], "physics": "elasticity"}
    url = f"/api/drafts/{d['id']}"
    rev = studio.post(f"{url}/revisions", {"base_rev": 1, "form": form}, 201)
    assert rev["rev"] == 2 and rev["changes"][0]["field"] == "physics"
    for c in rev["changes"]:
        assert c.keys() == {"field", "ko", "en"}
        assert HANGUL.search(c["ko"]) and not HANGUL.search(c["en"])
    assert studio.get(url).json()["changes"] == rev["changes"]  # read back from the disk

    err = studio.post(f"{url}/revisions", {"base_rev": 1, "form": form}, 409)["error"]
    assert (err["field"], err["latest"]) == ("base_rev", 2)
    bad = {**form, "physics": "magic"}
    studio.error(studio.post(f"{url}/revisions", {"base_rev": 2, "form": bad}, 422), "physics")
    studio.error(studio.post(f"{url}/revisions", {"base_rev": 2}, 422), "form")
    studio.error(studio.post(f"{url}/revisions", {"base_rev": "2", "form": form}, 422), "base_rev")


def test_locked_conditions_are_said_in_both_languages(studio):
    locked = studio.draft("drone_frame")["locked"]
    assert locked
    for c in locked:
        assert c.keys() == {"field", "ko", "en"} and not HANGUL.search(c["en"])


def test_unknown_drafts_are_404(studio):
    d = studio.draft()["id"]
    studio.error(studio.get("/api/drafts/nothing", 404).json(), None)
    studio.error(studio.get("/api/drafts/..%2f..%2fruns", 404).json(), None)
    for where in (
        "nothing/revisions/1",
        f"{d}/revisions/2",
        f"{d}/revisions/0",
        f"{d}/revisions/x",
    ):
        studio.post(f"/api/drafts/{where}/preview", {"h_mm": 2.5}, 404)
        studio.post(f"/api/drafts/{where}/confirm", {"run": RUN}, 404)
    studio.post("/api/drafts/nothing/revisions", {"base_rev": 1, "form": {}}, 404)


def test_a_preview(studio):
    got = studio.preview(studio.draft()["id"])
    assert got["ok"] is True and got["is_result"] is False
    assert got["grid"]["cells"] == 1536
    assert HANGUL.search(got["label"]["ko"]) and "not computed" in got["label"]["en"]
    assert got["scene_url"].startswith("/files/studio/build/studio/previews/")
    assert studio.get(got["scene_url"]).json()["grid"]["shape"] == [24, 8, 8]


def test_a_refused_preview_keeps_the_engines_words(studio):
    studio.plan(preview="refuse")
    d = studio.draft()["id"]
    for _ in range(2):  # the second one from the cache
        err = studio.error(studio.preview(d, status=422), "loads.tip")
        assert err["detail"] == "loads.tip: the engine's own words"


def test_a_preview_without_an_answer_is_a_500(studio):
    studio.plan(preview="nonsense")
    studio.error(studio.preview(studio.draft()["id"], status=500), None)


def test_a_grid_over_the_limit_never_reaches_the_engine(studio):
    d = studio.draft()["id"]
    err = studio.error(studio.preview(d, 0.1, status=422), "h_mm")
    assert "24,000,000 cells" in err["en"]
    for h in (1e-300, 10**400, 0, -1, True, "2.5", None):
        studio.error(studio.preview(d, h, status=422), "h_mm")
    assert not (studio.repo / "scenes.jsonl").exists()


# ---- running ---------------------------------------------------------------------------------


def test_from_an_example_to_a_finished_run(studio):
    d = studio.draft()
    form = d["form"]
    form["loads"]["tip"]["force"]["magnitude_N"] = 150.0
    url = f"/api/drafts/{d['id']}/revisions"
    assert studio.post(url, {"base_rev": 1, "form": form}, 201)["changes"]
    assert studio.preview(d["id"], rev=2)["ok"]
    asked = studio.post(f"{url}/2/confirm", {"run": RUN})
    assert asked.keys() == {"token", "summary", "digest", "run", "expires"}
    assert "the conditions" in asked["summary"]

    run = studio.post("/api/runs", {"token": asked["token"], "title": None}, 201)
    assert (run["title"], run["cells"]) == ("cantilever", 1536)
    assert (run["h_mm"], run["max_iter"]) == (2.5, 300)
    id = run["id"]
    done = studio.until(id, *ENDED)
    assert done["state"] == "done"
    result = done["result"]
    assert result["is_result"] is True and result["cases"]["down"]["mean"] == 5.0
    assert result["stl_raw"] is False and result["stl_note"] is None
    assert result["shape_url"] is None
    assert result["stl_url"].startswith(f"/files/studio/build/studio/runs/{id}/run/design_smooth")

    seen = studio.get(result["stl_url"])
    assert seen.text == "solid smooth" and "content-disposition" not in seen.headers
    saved = studio.get(result["stl_url"] + "&download=1")
    assert saved.text == "solid smooth"
    assert saved.headers["content-disposition"] == f'attachment; filename="cantilever-{id}.stl"'

    listed = studio.get("/api/runs").json()["runs"]
    assert [r["id"] for r in listed] == [id] and "result" not in listed[0]
    # the same confirmation cannot start a second run, and the refusal leaves no folder
    again = studio.post("/api/runs", {"token": asked["token"], "title": None}, 409)
    studio.error(again, "token")
    assert [p.name for p in (studio.repo / "build/studio/runs").iterdir()] == [id]


def test_a_confirmation_needs_a_preview_and_good_settings(studio):
    d = studio.draft()["id"]
    url = f"/api/drafts/{d}/revisions/1/confirm"
    studio.error(studio.post(url, {"run": RUN}, 409), "h_mm")
    studio.error(studio.post(url, {"run": {**RUN, "max_iter": 0}}, 422), "max_iter")
    studio.error(studio.post(url, {"run": {"h_mm": 2.5}}, 422), "max_iter")
    studio.error(studio.post(url, {}, 422), "run")
    token = studio.token()
    studio.error(studio.post("/api/runs", {"token": token, "title": "a\nb"}, 422), "title")
    studio.error(studio.post("/api/runs", {"token": token}, 422), "title")
    studio.error(studio.post("/api/runs", {"token": 3, "title": None}, 409), "token")
    assert list((studio.repo / "build/studio/runs").iterdir()) == []
    studio.post("/api/runs", {"token": token, "title": None}, 201)  # a bad name spends nothing


@pytest.mark.parametrize(
    "plan, state",
    [({"converged": False}, "not_converged"), ({"refused": "two pieces"}, "refused"),
     ({"exit": 1}, "failed")],
)  # fmt: skip
def test_no_other_end_has_numbers_or_an_stl_to_keep(studio, plan, state):
    run = studio.ended(**plan)
    assert run["state"] == state
    result = run["result"]
    assert result["is_result"] is False
    assert [result[k] for k in ("cases", "stress", "stl_url", "stl_note")] == [None] * 4
    assert result["stl_raw"] is False
    assert studio.get(result["shape_url"]).text == "solid design"  # the picture
    studio.error(studio.get(result["shape_url"] + "&download=1", 409).json(), None)


def test_the_raw_design_is_offered_when_the_smoothing_fails(studio):
    result = studio.ended(export="refuse")["result"]
    assert result["is_result"] and result["stl_raw"] is True and result["stl_note"] == "not closed"
    r = studio.get(result["stl_url"] + "&download=1")
    assert r.text == "solid design"


def test_a_number_that_is_none_does_not_break_the_answer(studio):
    id = studio.ended()["id"]
    final = studio.folder(id) / "run/final.json"
    final.write_text(final.read_text().replace("0.5", "NaN"))
    assert studio.get(f"/api/runs/{id}").json()["result"]["cases"]["down"]["std"] is None


@pytest.mark.parametrize(
    "name, saved",
    [('a "b"; \\ c/../d\n', "a-b-c-d"), ("받침대 2", "받침대-2"), ("x" * 500, "x" * 60), (3, "part"),  # noqa: E501
     (".hidden", "hidden")],
)  # fmt: skip
def test_the_name_of_a_download_is_safe(studio, name, saved):
    text = (ROOT / "problems/scenes/cantilever.yaml").read_text()
    text = text.replace("name: cantilever", f"name: {json.dumps(name)}")
    d = studio.post("/api/drafts", {"name": "x.yaml", "text": text}, 201)["id"]
    studio.preview(d)
    token = studio.post(f"/api/drafts/{d}/revisions/1/confirm", {"run": RUN})["token"]
    run = studio.post("/api/runs", {"token": token, "title": None}, 201)
    assert run["title"] and "\n" not in run["title"] and len(run["title"]) <= 80
    url = studio.until(run["id"], "done")["result"]["stl_url"]
    said = studio.get(url + "&download=1").headers["content-disposition"]
    whole = f"{saved}-{run['id']}.stl"
    assert said in (
        f'attachment; filename="{whole}"',
        f"attachment; filename*=utf-8''{quote(whole)}",
    )  # noqa: E501


def test_stop_resume_and_requeue(studio):
    id = studio.run(hold=True)
    running = studio.until(id, "running")
    assert running["result"]["shape_url"] is None
    studio.error(studio.post(f"/api/runs/{id}/resume", status=409), None)
    studio.error(studio.post(f"/api/runs/{id}/requeue", status=409), None)
    assert studio.post(f"/api/runs/{id}/stop")["state"] == "cancelled"
    assert studio.post(f"/api/runs/{id}/stop")["state"] == "cancelled"  # twice is no error
    studio.error(studio.post(f"/api/runs/{id}/resume", status=409), None)

    id = studio.ended(converged=False)["id"]
    assert studio.post(f"/api/runs/{id}/resume")["max_iter"] == 600
    studio.until(id, "not_converged")


def test_a_run_waits_for_a_click_after_a_restart(repo):
    with client_of(create_app(repo, ENGINE)) as client:
        one = Studio(repo, client)
        id = one.run(hold=True)
        one.until(id, "running")
    with client_of(create_app(repo, ENGINE)) as client:  # the first one's end stopped the run
        two = Studio(repo, client)
        assert two.get(f"/api/runs/{id}").json()["state"] == "interrupted"
        (two.folder(id) / "plan.json").write_text("{}")
        assert two.post(f"/api/runs/{id}/requeue")["state"] in ("queued", "running")
        assert two.until(id, *ENDED)["state"] == "done"


def _files(folder: Path) -> dict:
    return {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in folder.rglob("*") if p.is_file()}


def _digest(repo: Path, path: Path) -> str | None:
    raw = yaml.safe_load(path.read_text())
    return conditions_digest(raw, path.parent, repo, Guard())


@pytest.mark.parametrize("state", ["done", "refused"])
def test_a_past_run_gives_a_new_draft(repo, state):
    with client_of(create_app(repo, ENGINE)) as client:
        one = Studio(repo, client)
        one.plan(**({"refused": "two pieces"} if state == "refused" else {}))
        d = one.draft()
        d["form"]["loads"]["tip"]["force"]["magnitude_N"] = 150.0
        one.post(f"/api/drafts/{d['id']}/revisions", {"base_rev": 1, "form": d["form"]}, 201)
        one.preview(d["id"], 5.0, rev=2)
        body = {"run": {"h_mm": 5.0, "max_iter": 120}}
        token = one.post(f"/api/drafts/{d['id']}/revisions/2/confirm", body)["token"]
        id = one.post("/api/runs", {"token": token, "title": None}, 201)["id"]
        run = one.until(id, *ENDED)
    shutil.rmtree(repo / "build/studio/drafts")  # the first draft may be long gone
    with client_of(create_app(repo, ENGINE)) as client:
        studio = Studio(repo, client)
        before = _files(studio.folder(id))
        new = studio.post(f"/api/runs/{id}/draft", {}, 201)
        assert (new["h_mm"], new["max_iter"]) == (5.0, 120)
        got = studio.get(f"/api/drafts/{new['id']}").json()
        assert {**got, "h_mm": 5.0, "max_iter": 120} == new  # else as any other draft
        assert new["form"]["loads"]["tip"]["force"]["magnitude_N"] == 150.0
        assert new["changes"] == [] and new["own_h_mm"] == 2.5 and new["start_h_mm"] == 5.0

        path = repo / f"build/studio/drafts/{new['id']}/r1.yaml"
        assert "confirm" not in path.read_text() and "Kim" not in path.read_text()
        assert _digest(repo, path) == run["digest"]
        # it runs only after a preview, a new question and a new answer
        studio.error(studio.post("/api/runs", {"token": token, "title": None}, 409), "token")
        url = f"/api/drafts/{new['id']}/revisions/1/confirm"
        studio.error(studio.post(url, body, 409), "h_mm")
        assert [r["id"] for r in studio.get("/api/runs").json()["runs"]] == [id]
        assert studio.get(f"/api/runs/{id}").json() == run
        assert _files(studio.folder(id)) == before
        studio.preview(new["id"], 5.0)
        token = studio.post(url, body)["token"]
        assert studio.post("/api/runs", {"token": token, "title": None}, 201)["id"] != id


def test_the_draft_of_a_run_starts_at_the_runs_cell_size(repo):
    """The wall bracket's file says 5 mm, which its card does not use, since that is refused."""
    with client_of(create_app(repo, ENGINE)) as client:
        studio = Studio(repo, client)
        studio.plan()
        d = studio.draft("wall_bracket")
        studio.preview(d["id"], 4.0)
        body = {"run": {"h_mm": 4.0, "max_iter": 120}}
        token = studio.post(f"/api/drafts/{d['id']}/revisions/1/confirm", body)["token"]
        id = studio.post("/api/runs", {"token": token, "title": None}, 201)["id"]
        studio.until(id, *ENDED)
        new = studio.post(f"/api/runs/{id}/draft", {}, 201)
        assert (new["own_h_mm"], new["start_h_mm"]) == (5.0, 4.0)
        new["form"]["constraint"]["volume_fraction"] = 0.2
        url = f"/api/drafts/{new['id']}/revisions"
        studio.post(url, {"base_rev": 1, "form": new["form"]}, 201)
    with client_of(create_app(repo, ENGINE)) as client:  # another day, another browser
        assert Studio(repo, client).get(f"/api/drafts/{new['id']}").json()["start_h_mm"] == 4.0


def test_a_run_tells_its_material_and_whether_its_part_is_held(studio):
    def told(example: str) -> tuple:
        studio.plan()
        d = studio.draft(example)
        h = d["start_h_mm"]
        studio.preview(d["id"], h)
        url = f"/api/drafts/{d['id']}/revisions/1/confirm"
        token = studio.post(url, {"run": {"h_mm": h, "max_iter": 9}})["token"]
        run = studio.post("/api/runs", {"token": token, "title": None}, 201)
        listed = next(r for r in studio.get("/api/runs").json()["runs"] if r["id"] == run["id"])
        assert all(listed[k] == run[k] for k in ("h_mm", "material", "inertia_relief"))
        return run["material"], run["inertia_relief"]

    assert told("cantilever") == ({"volume_fraction": 0.3}, False)
    assert told("shelf_bracket") == ({"mass_g": 60.0}, False)
    assert told("drone_frame") == ({"volume_fraction": 0.082}, True)


@pytest.mark.parametrize("constraint", [None, {}, {"mass_g": "a lot"}, {"mass_g": float("nan")}])
def test_a_run_whose_material_cannot_be_read_is_still_listed(repo, constraint):
    with client_of(create_app(repo, ENGINE)) as client:
        studio = Studio(repo, client)
        scene = studio.folder(studio.ended()["id"]) / "scene.yaml"
    raw = yaml.safe_load(scene.read_text())
    raw["constraint"] = constraint
    scene.chmod(0o644)
    scene.write_text(yaml.safe_dump(raw))
    with client_of(create_app(repo, ENGINE)) as client:
        (run,) = client.get("/api/runs").json()["runs"]
    assert run["material"] is None and run["h_mm"] == 2.5


def test_a_draft_of_a_longer_run_presets_what_a_new_run_may_have(studio):
    id = studio.ended(converged=False)["id"]
    studio.post(f"/api/runs/{id}/resume")
    assert studio.until(id, "not_converged")["max_iter"] == 600
    assert studio.post(f"/api/runs/{id}/draft", {}, 201)["max_iter"] == 300


@pytest.mark.parametrize("name", CARDS)
def test_the_draft_of_a_run_has_the_runs_conditions(studio, name):
    """For every example: the frozen scene, read as a start again, keeps its digest."""
    d = studio.draft(name)
    r1 = studio.repo / f"build/studio/drafts/{d['id']}/r1.yaml"
    folder = studio.client.app.state.runner.new_folder()
    digest = _digest(studio.repo, r1)
    block = {"by": "Kim", "at": "2026-12-28T00:00:00+00:00", "digest": digest, "via": "studio"}
    (folder / "scene.yaml").write_text(confirmation_text(r1.read_text(), block))
    accepted = {"scene": folder / "scene.yaml", "digest": digest, "by": "Kim", "run": RUN}
    (folder / "plan.json").write_text("{}")
    studio.client.app.state.runner.add(accepted, name)
    new = studio.post(f"/api/runs/{folder.name}/draft", {}, 201)
    assert _digest(studio.repo, studio.repo / f"build/studio/drafts/{new['id']}/r1.yaml") == digest


@pytest.mark.parametrize("text", [None, "a: [", "- 1", "schema: trabec.scene/1", "force"])
def test_a_run_whose_scene_was_damaged_gives_no_draft(studio, text):
    id = studio.ended()["id"]
    scene = studio.folder(id) / "scene.yaml"
    scene.chmod(0o644)
    if text is None:
        scene.unlink()
    elif text == "force":  # other conditions than those that were confirmed
        scene.write_text(scene.read_text().replace("-100.0", "-900.0"))
    else:
        scene.write_text(text)
    drafts = len(list((studio.repo / "build/studio/drafts").iterdir()))
    studio.error(studio.post(f"/api/runs/{id}/draft", {}, 409), None)
    assert len(list((studio.repo / "build/studio/drafts").iterdir())) == drafts


def test_unknown_runs_are_404(studio):
    studio.error(studio.get("/api/runs/nothing", 404).json(), None)
    for what in ("stop", "resume", "requeue", "draft"):
        studio.error(studio.post(f"/api/runs/nothing/{what}", status=404), None)


# ---- files and live frames -------------------------------------------------------------------


def test_the_live_routes(studio):
    id = studio.run(hold=True)
    run = studio.until(id, "running")
    assert run["live"] == f"studio/build/studio/runs/{id}/run/live"
    end = time.monotonic() + 60
    while not (studio.folder(id) / "run/live/frame.json").exists():
        assert time.monotonic() < end
        time.sleep(0.01)
    shutil.rmtree(studio.folder(id) / "run/live")
    studio.error(studio.get("/api/live/frame", 404, params={"run": run["live"]}).json(), "run")
    write_live(studio.folder(id) / "run")
    frame = studio.get("/api/live/frame", params={"run": run["live"]}).json()
    assert frame["is_result"] is False and frame["grid"]["shape"] == [4, 3, 2]
    assert len(studio.get(frame["rho_url"]).content) == 4 * 3 * 2
    assert studio.get(frame["steps_url"]).json()["last_step"] == 1
    assert studio.get(frame["scene"]["url"]).json()["cases"] == ["swing", "either"]
    assert studio.get(f"/api/runs/{id}").json()["result"]["scene_url"].endswith(
        frame["scene"]["url"].split("?")[1])  # fmt: skip
    studio.post(f"/api/runs/{id}/stop")
    assert studio.get(f"/api/runs/{id}").json()["live"] == run["live"]  # it has frames


def test_live_folders_outside_the_runs_are_refused(studio):
    write_live(studio.repo / "build/other")
    write_live(studio.repo / "build/studio/other")
    runs = studio.repo / "build/studio/runs"
    runs.mkdir(parents=True, exist_ok=True)
    (runs / "link").symlink_to(studio.repo / "build/other")
    rho = next((studio.repo / "build/other/live").glob("rho-*")).name
    for where in ("build/other", "build/studio/other", "build/studio/runs/link",
                  "build/studio/runs/../other"):  # fmt: skip
        for what in ("frame", "steps", "rho"):
            params = {"run": f"studio/{where}/live", "file": rho}
            studio.error(studio.get(f"/api/live/{what}", 404, params=params).json(), "run")


def test_files_outside_the_studios_folder_are_refused(studio):
    base = studio.repo / "build/studio"
    base.mkdir(parents=True, exist_ok=True)
    for name in ("build/design.stl", "design.stl", "build/studio/ok.stl", "build/studio/.env",
                 "build/studio/run.json"):  # fmt: skip
        (studio.repo / name).write_text("solid")
    (base / "link.stl").symlink_to(studio.repo / "design.stl")
    studio.get("/files/studio/build/studio/ok.stl")
    for path in ("studio/build/design.stl", "studio/design.stl", "studio/build/studio/link.stl",
                 "studio/build/studio/%2e%2e/design.stl", "studio/build/studio/run.json",
                 "studio/build/studio/.env", "checkout/build/studio/ok.stl",
                 "studio//etc/passwd"):  # fmt: skip
        studio.error(studio.get(f"/files/{path}", 404).json(), None)
    # only a run's result can be kept as a file
    studio.get("/files/studio/build/studio/ok.stl?download=1", 409)


def test_a_damaged_scene_view_is_refused(studio):
    id = studio.ended()["id"]
    scene = studio.folder(id) / "run/scene.json"
    url = studio.get(f"/api/runs/{id}").json()["result"]["scene_url"]
    studio.error(studio.get(url, 422).json(), None)  # the stand-in writes {}
    scene.write_text(json.dumps(scene_doc()))
    assert studio.get(url).json() == scene_doc()


def test_an_stl_over_its_cap_is_refused(studio, monkeypatch):
    base = studio.repo / "build/studio"
    base.mkdir(parents=True, exist_ok=True)
    (base / "x.stl").write_text("solid")
    monkeypatch.setattr("dashboard.files.MAX_STL_BYTES", 3)
    studio.error(studio.get("/files/studio/build/studio/x.stl", 413).json(), None)


# ---- the real engine -------------------------------------------------------------------------


def test_the_real_engine_previews_and_shows_the_conditions(repo):
    with client_of(create_app(repo, REAL)) as client:
        studio = Studio(repo, client)
        d = studio.draft()["id"]
        got = studio.preview(d)
        assert got["grid"]["cells"] == 1536
        assert studio.get(got["scene_url"]).json()["grid"]["shape"] == [24, 8, 8]
        asked = studio.post(f"/api/drafts/{d}/revisions/1/confirm", {"run": RUN})
        assert "tip: force" in asked["summary"]


def test_the_real_engine_never_builds_the_grid_of_a_very_fine_file(repo):
    with client_of(create_app(repo, REAL)) as client:
        studio = Studio(repo, client)
        # 1.5 million cells at its own h: over the limit, and harmless should this ever fail
        d = studio.post("/api/drafts", _cantilever(h="0.25"), 201)["id"]
        studio.preview(d)
        summary = studio.post(f"/api/drafts/{d}/revisions/1/confirm", {"run": RUN})["summary"]
        assert "grid 24 x 8 x 8 cells at h 2.5 mm" in summary


# ---- what the page of a run needs ------------------------------------------------------------


def test_a_run_says_whether_it_can_continue(studio):
    """`can_resume` is what POST resume accepts, `goes_on` that a run again keeps its steps."""

    def said(run: dict) -> tuple:
        listed = next(r for r in studio.get("/api/runs").json()["runs"] if r["id"] == run["id"])
        assert [listed[k] for k in ("can_resume", "goes_on")] == [run["can_resume"], run["goes_on"]]
        return run["can_resume"], run["goes_on"]

    assert said(studio.ended()) == (False, False)
    assert said(studio.ended(refused="two pieces")) == (False, False)
    id = studio.run(hold=True)
    assert said(studio.until(id, "running")) == (False, False)
    assert said(studio.post(f"/api/runs/{id}/stop")) == (False, False)  # never a continuation

    id = studio.ended(converged=False)["id"]
    assert said(studio.get(f"/api/runs/{id}").json()) == (True, False)
    (studio.folder(id) / "plan.json").write_text('{"hold": true}')
    studio.post(f"/api/runs/{id}/resume")
    assert said(studio.until(id, "running")) == (False, True)
    assert said(studio.post(f"/api/runs/{id}/stop")) == (True, True)
    session = studio.folder(id) / "run/session.pt"
    session.unlink()
    assert said(studio.get(f"/api/runs/{id}").json()) == (False, False)
    refused = studio.error(studio.post(f"/api/runs/{id}/resume", status=409), None)
    assert "converging" in refused["en"] and "stopped while it was being continued" in refused["en"]
    assert "수렴" in refused["ko"] and "이어서 하다가 멈춘" in refused["ko"]
    session.write_text("steps so far")
    assert studio.post(f"/api/runs/{id}/resume")["state"] in ("queued", "running")


def test_a_waiting_run_says_how_many_go_first(studio):
    first = studio.run(hold=True)
    assert studio.until(first, "running")["ahead"] is None
    end = time.monotonic() + 60
    while not (studio.folder(first) / "plan.json").exists():  # the next run's plan is another
        assert time.monotonic() < end
        time.sleep(0.01)
    second, third = studio.run(), studio.run()
    assert [studio.get(f"/api/runs/{i}").json()["ahead"] for i in (second, third)] == [1, 2]
    studio.post(f"/api/runs/{second}/stop")
    assert studio.get(f"/api/runs/{third}").json()["ahead"] == 1
    (studio.folder(first) / "go").touch()
    assert studio.until(third, *ENDED)["ahead"] is None


@pytest.mark.parametrize("name, physics", [("cantilever", "elasticity"), ("heat_sink", "conduction")])  # fmt: skip  # noqa: E501
def test_a_run_says_its_physics(studio, name, physics):
    d = studio.draft(name)
    studio.preview(d["id"], d["start_h_mm"])
    body = {"run": {"h_mm": d["start_h_mm"], "max_iter": 300}}
    token = studio.post(f"/api/drafts/{d['id']}/revisions/1/confirm", body)["token"]
    assert studio.post("/api/runs", {"token": token, "title": None}, 201)["physics"] == physics


@pytest.mark.parametrize("h, finer", [(2.5, 2.0), (4.0, 3.0), (1.0, 0.5), (0.6, None)])
def test_a_refused_run_offers_the_next_finer_size_that_fits(studio, h, finer):
    """The cantilever's 24,000 cubic mm: 192,000 cells at 0.5 mm, 888,000 at 0.3 mm."""
    d = studio.draft()["id"]
    studio.preview(d, h)
    studio.plan(refused="two pieces")
    body = {"run": {"h_mm": h, "max_iter": 300}}
    token = studio.post(f"/api/drafts/{d}/revisions/1/confirm", body)["token"]
    id = studio.post("/api/runs", {"token": token, "title": None}, 201)["id"]
    run = studio.until(id, *ENDED)
    assert run["state"] == "refused" and run["finer_h_mm"] == finer
    if finer:
        new = studio.post(f"/api/runs/{id}/draft", {}, 201)["id"]
        assert studio.preview(new, finer)["ok"]


def test_only_a_refused_run_offers_a_finer_size(studio):
    assert studio.ended(converged=False)["finer_h_mm"] is None


def test_a_run_says_whether_it_was_continued(studio):
    id = studio.ended(converged=False)["id"]
    assert studio.get(f"/api/runs/{id}").json()["continued"] is False
    studio.post(f"/api/runs/{id}/resume")
    assert studio.until(id, "not_converged")["continued"] is True


def test_a_run_that_was_queued_is_named_even_when_its_answer_cannot_be_built(studio, monkeypatch):
    token = studio.token()
    monkeypatch.setattr(studio.client.app.state.runner, "ways_on", lambda view: 1 / 0)
    got = studio.post("/api/runs", {"token": token, "title": None}, 201)
    monkeypatch.undo()
    (run,) = studio.get("/api/runs").json()["runs"]
    assert got == {"id": run["id"]}


# ---- a part of the reader's own ----------------------------------------------------------------


def _stl_body(name: str = "bracket v2.stl", data: bytes | None = None) -> dict:
    return {
        "name": name,
        "stl": base64.b64encode(cube(3.0, 43.0) if data is None else data).decode(),
    }


def test_a_blank_box_becomes_a_draft_whose_size_can_change(studio):
    made = studio.post("/api/drafts", {"size_mm": [80, 40, 20]}, 201)
    assert made["form"]["size_mm"] == [80, 40, 20] and made["example"] is None
    form = {**made["form"], "size_mm": [90, 40, 20]}
    got = studio.post(f"/api/drafts/{made['id']}/revisions", {"base_rev": 1, "form": form}, 201)
    assert [c["field"] for c in got["changes"]] == ["size_mm"]
    assert studio.get(f"/api/drafts/{made['id']}").json()["form"] == form
    studio.error(studio.post("/api/drafts", {"size_mm": [0, 1, 1]}, 422), "size_mm[0]")


def test_an_stl_becomes_a_draft_and_its_shape_goes_with_every_copy(repo):
    with client_of(create_app(repo, REAL)) as client:
        studio = Studio(repo, client)
        made = studio.post("/api/stl", _stl_body(), 201)
        assert made["title"] == "bracket v2" and made["form"]["scale"] == 1.0
        id, h = made["id"], made["start_h_mm"]
        shown = studio.preview(id, h)
        assert shown["ok"] and shown["grid"]["bounds_mm"][1] == [40, 40, 40]
        run = {"h_mm": h, "max_iter": 300}
        got = studio.post(f"/api/drafts/{id}/revisions/1/confirm", {"run": run})
        assert "mesh part.stl" in got["summary"]
        assert not list((repo / "build/studio/confirm").iterdir())


def test_the_run_of_an_stl_and_a_draft_made_of_it_have_the_shape(studio):
    studio.plan()
    made = studio.post("/api/stl", _stl_body(), 201)
    id, h = made["id"], made["start_h_mm"]
    studio.preview(id, h)
    run = {"h_mm": h, "max_iter": 300}
    token = studio.post(f"/api/drafts/{id}/revisions/1/confirm", {"run": run})["token"]
    r = studio.post("/api/runs", {"token": token, "title": None}, 201)
    assert r["cells"] == round(40 / h) ** 3
    shape = (studio.folder(r["id"]) / "part.stl").read_bytes()
    assert shape == (studio.repo / "build/studio/drafts" / id / "part.stl").read_bytes()
    again = studio.post(f"/api/runs/{r['id']}/draft", status=201)
    assert again["form"]["scale"] == 1.0 and again["start_h_mm"] == h
    assert (studio.repo / "build/studio/drafts" / again["id"] / "part.stl").read_bytes() == shape


@pytest.mark.parametrize("body", [_stl_body(data=b"no stl"), {"name": "x", "stl": "§"}])
def test_what_is_no_stl_leaves_no_draft(studio, body):
    studio.error(studio.post("/api/stl", body, 422), "file")
    drafts = studio.repo / "build/studio/drafts"
    assert not drafts.exists() or not list(drafts.iterdir())


def test_only_an_stl_may_be_large(studio):
    big = "x" * (600 * 1024)
    studio.error(studio.post("/api/drafts", {"name": "a", "text": big}, 413), None)
    studio.error(studio.post("/api/stl", {"name": "a", "stl": big}, 422), "file")
