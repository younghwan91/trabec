"""The web app (needs the `dashboard` extra; skipped without it)."""

import json
import re

import pytest

# Skip only when the extra is absent. With starlette installed, its TestClient's own client
# (httpx2, in the same extra) must import: a missing one fails here instead of skipping.
pytest.importorskip("starlette")

from starlette.testclient import TestClient  # noqa: E402

from dashboard.app import build, page_id  # noqa: E402
from dashboard.config import PhaseRule, parse  # noqa: E402
from dashboard.prs import PrCache  # noqa: E402
from dashboard.service import SECTIONS, Service  # noqa: E402
from dashboard.state import load_example  # noqa: E402


@pytest.fixture
def client(tree, tmp_path):
    state = tmp_path / "state.json"
    state.write_text(json.dumps(load_example()))
    web = tmp_path / "web"
    web.mkdir()
    (web / "index.html").write_text("<!doctype html><title>t</title>")
    config = parse(
        {
            "paths": {
                "roots": [str(tree / "roots" / "*")],
                "state": str(state),
                "ledger": [str(tree / "roots" / "*" / "docs" / "ledger.md")],
                "web": str(web),
            },
            "budget": {"phases": {"P0": 1.25}},
        }
    )
    config = type(config)(**{**config.__dict__, "phase_rules": [PhaseRule("*", "P0")]})
    prs = PrCache(None, runner=lambda a: "[]")
    return TestClient(build(Service(config, prs=prs)))


def test_every_section_answers(client):
    body = {}
    for name in (*SECTIONS, "live", "roots"):
        r = client.get(f"/api/{name}")
        assert r.status_code == 200, name
        kept = "no-store" if name == "roots" else "private, no-cache"
        assert r.headers["cache-control"] == kept, name
        assert r.headers["x-content-type-options"] == "nosniff"
        body[name] = r.json()
    assert client.get("/api/all").status_code == 404  # it made the quick sources wait for the slow
    assert body["state"]["ok"] is True
    assert body["spend"]["ledger"]["usd"] == 0.1373
    assert body["spend"]["phases"][0]["phase"] == "P0"
    assert {v["question"]: v["status"] for v in body["verdicts"]["verdicts"]}["Q1"] == "none"
    assert body["prs"]["ok"] is True and body["prs"]["prs"] == []
    assert [r["id"] for r in client.get("/api/roots").json()["roots"]] == ["wt-a", "wt-b"]


def test_an_open_page_can_tell_that_the_server_has_another_one(client, tmp_path):
    """Every /api answer, a refusal too, names the page the server started with; the page's own
    files are asked for again at each load, so a reload after an update mixes no old script in."""
    ids = {client.get(p).headers["x-trabec-page"] for p in ("/api/state", "/api/editor/whoami")}
    assert len(ids) == 1 and re.fullmatch(r"[0-9a-f]{16}", ids.pop())
    page = client.get("/")
    assert (
        page.headers["cache-control"] == "private, no-cache" and "x-trabec-page" not in page.headers
    )
    web = tmp_path / "page"
    web.mkdir()
    (web / "a.js").write_text("1")
    first = page_id(web)
    assert page_id(web) == first
    (web / "a.js").write_text("2")
    assert page_id(web) != first and page_id(tmp_path / "none")


def test_static_index(client):
    r = client.get("/")
    assert r.status_code == 200 and "<title>t</title>" in r.text


def test_media_url_from_the_api_is_served(client):
    body = client.get("/api/media").json()
    assert body["shape"] == 2 and "items" not in body  # the flat list is gone (no view uses it)
    items = [i for p in body["projects"] for r in p["runs"] for i in r["items"]]
    clip = next(i for i in items if i["path"] == "build/clip.mp4")
    r = client.get(clip["url"])
    assert r.status_code == 200 and r.headers["content-type"] == "video/mp4"
    assert r.content == b"mp4"


@pytest.mark.parametrize(
    "url",
    [
        "/files/wt-a/../../outside/secret.png",
        "/files/wt-a/..%2f..%2foutside%2fsecret.png",
        "/files/wt-a/build/..%2f..%2f..%2foutside/secret.png",
        "/files/wt-a/build/modal/spend.jsonl",
        "/files/wt-a/docs/ledger.md",
        "/files/nope/build/clip.mp4",
        "/files/wt-a/%2Fetc%2Fpasswd",
    ],
)
def test_traversal_is_refused(client, url):
    r = client.get(url)
    assert r.status_code == 404
    assert b"outside" not in r.content or r.text.startswith("refused")


def test_media_outside_build_is_not_served(client, tree):
    """Only build/ is served, as the gallery lists it: not a package image under .venv or docs."""
    for rel in (".venv/lib/pkg/logo.png", "docs/figure.png"):
        (tree / "roots" / "wt-a" / rel).parent.mkdir(parents=True, exist_ok=True)
        (tree / "roots" / "wt-a" / rel).write_bytes(b"png")
        r = client.get(f"/files/wt-a/{rel}")
        assert r.status_code == 404 and "build/" in r.text


def test_nothing_writes(client):
    for method in ("post", "put", "delete", "patch"):
        for url in ("/api/live", "/api/state", "/files/wt-b/build/clip.mp4", "/"):
            assert getattr(client, method)(url).status_code == 405, (method, url)
