"""The editor's gate (needs the `dashboard` extra): 404 when it is off, the POST checks, whoami."""

import asyncio
import json

import pytest

pytest.importorskip("starlette")

from starlette.requests import Request  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402

from dashboard.app import build  # noqa: E402
from dashboard.config import EditorConfig, parse  # noqa: E402
from dashboard.editor.guard import MAX_BODY, Denied, checked_post  # noqa: E402
from dashboard.prs import PrCache  # noqa: E402
from dashboard.service import Service  # noqa: E402
from tests.dashboard.client import client_of  # noqa: E402

ORIGIN = "https://trabec.tail1234.ts.net"
LOGIN = "owner@github"
GOOD = {
    "content-type": "application/json",
    "origin": ORIGIN,
    "sec-fetch-site": "same-origin",
    "tailscale-user-login": LOGIN,
}
# No task adds this path: a POST to it that passes every check reaches the catch-all and is 404,
# so 404 there means "all checks passed". Rejections may use any path (the checks come first).
PROBE = "/api/editor/__probe__"
PASSED = 404


def _client(tree, editor: dict | None) -> TestClient:
    data = {"paths": {"roots": [str(tree / "roots" / "*")], "state": str(tree / "none.json")}}
    if editor is not None:
        data["editor"] = editor
    return client_of(build(Service(parse(data), prs=PrCache(None, runner=lambda a: "[]"))))


@pytest.fixture
def client_off(tree):
    return _client(tree, None)


@pytest.fixture
def client_on(tree):
    return _client(
        tree,
        {
            "enabled": True,
            "origin": ORIGIN,
            "allowed_logins": [LOGIN],
            "repo": str(tree / "roots" / "wt-a"),
        },
    )


def _post(client, headers=None, body="{}", url="/api/editor/drafts"):
    return client.post(url, content=body, headers={**GOOD, **(headers or {})})


def test_editor_is_404_when_disabled(client_off):
    for m, url in [("GET", "/api/editor/whoami"), ("POST", "/api/editor/drafts")]:
        assert client_off.request(m, url, json={}).status_code == 404
    # even a request that would pass every check of an enabled editor
    assert _post(client_off).status_code == 404


def test_explicitly_disabled_is_404(tree):
    c = _client(tree, {"enabled": False})
    assert c.get("/api/editor/whoami").status_code == 404


@pytest.mark.parametrize(
    "headers, body, status",
    [
        ({"content-type": "application/x-www-form-urlencoded"}, "a=1", 415),
        ({"content-type": "text/plain"}, "{}", 415),
        ({"content-type": "application/jsonx"}, "{}", 415),
        ({"origin": "https://evil.example"}, "{}", 403),
        ({"origin": ORIGIN + "/"}, "{}", 403),
        ({"origin": "http://trabec.tail1234.ts.net"}, "{}", 403),
        ({"sec-fetch-site": "cross-site"}, "{}", 403),
        ({"sec-fetch-site": "same-site"}, "{}", 403),
        ({"sec-fetch-site": "none"}, "{}", 403),
        ({"tailscale-user-login": "stranger@github"}, "{}", 403),
        ({}, "x" * (64 * 1024 + 1), 413),
        ({}, '{"a": NaN}', 422),
        ({}, '{"a": Infinity}', 422),
        ({}, '{"a": -Infinity}', 422),
        ({}, '{"a": 1e999}', 422),  # overflows to inf
        ({}, '{"a": -1e400}', 422),
        ({}, '{"a": [0.5, 1e309]}', 422),
        ({}, "[1, 2]", 422),
        ({}, '"text"', 422),
        ({}, "not json", 422),
        ({}, "", 422),
        ({}, b"\xff\xfe{}", 422),
        ({}, "[" * 10_000 + "]" * 10_000, 422),  # nested too deep (RecursionError)
    ],
)
def test_post_checks(client_on, headers, body, status):
    r = _post(client_on, headers, body)
    assert r.status_code == status, r.text
    assert r.json()["field"] is None and r.json()["error"]
    assert "access-control-allow-origin" not in r.headers


@pytest.mark.parametrize("name", ["origin", "tailscale-user-login", "content-type"])
def test_a_missing_header_is_refused(client_on, name):
    headers = {k: v for k, v in GOOD.items() if k != name}
    r = client_on.post("/api/editor/drafts", content="{}", headers=headers)
    assert r.status_code == (415 if name == "content-type" else 403)


def test_a_request_that_passes_every_check(client_on):
    r = _post(client_on, url=PROBE)
    assert r.status_code == PASSED and r.json()["field"] is None
    # Sec-Fetch-Site may be absent (older clients); a charset parameter is allowed
    headers = {k: v for k, v in GOOD.items() if k != "sec-fetch-site"}
    headers["content-type"] = "Application/JSON; charset=utf-8"
    r = client_on.post(PROBE, content='{"a": [1, 2.5, null]}', headers=headers)
    assert r.status_code == PASSED
    assert _post(client_on, body="{}" + " " * (MAX_BODY - 2), url=PROBE).status_code == PASSED


PORTED = "https://host.tail1234.ts.net:8443"  # `tailscale serve --https=8443`


def test_an_origin_with_a_port_is_compared_whole(tree):
    """With `origin` on port 8443, the Origin a browser sends there passes and the same host
    without the port (or with another one) is refused: the port is part of the origin."""
    c = _client(tree, {"enabled": True, "origin": PORTED, "allowed_logins": [LOGIN],
                       "repo": str(tree / "roots" / "wt-a")})  # fmt: skip
    assert _post(c, {"origin": PORTED}, url=PROBE).status_code == PASSED
    for other in ["https://host.tail1234.ts.net", "https://host.tail1234.ts.net:443",
                  "https://host.tail1234.ts.net:8444", "http://host.tail1234.ts.net:8443",
                  PORTED + "/"]:  # fmt: skip
        r = _post(c, {"origin": other}, url=PROBE)
        assert r.status_code == 403 and "Origin" in r.json()["error"], other


def test_the_checks_run_in_order(client_on):
    """415 before 413 before 403 (origin, then fetch site, then login) before 422."""
    big = "x" * (MAX_BODY + 1)
    evil = {"origin": "https://evil.example", "tailscale-user-login": "stranger@github"}
    assert _post(client_on, {"content-type": "text/plain", **evil}, big).status_code == 415
    assert _post(client_on, evil, big).status_code == 413
    assert _post(client_on, evil, "nan").status_code == 403
    assert _post(client_on, {"tailscale-user-login": "x"}, "nan").status_code == 403


def test_a_chunked_body_over_the_cap_is_413(client_on):
    """No Content-Length: the stream itself is cut at the cap."""
    chunks = iter([b"{" + b" " * 40_000, b" " * 40_000 + b"}"])
    r = client_on.post("/api/editor/drafts", content=chunks, headers=GOOD)
    assert r.status_code == 413


@pytest.mark.parametrize("value", [b"\xb2", b"1\xb9", b"-1", b"+2", b" 2", b"abc", b"", b"1_0"])
def test_a_malformed_content_length_is_413(value):
    """`²` passes str.isdigit but not int(), and `1_0` passes int(): neither may be a 500 or a
    size. The raw scope is used because the test client re-encodes header bytes."""
    cfg = EditorConfig(enabled=True, origin=ORIGIN, allowed_logins=(LOGIN,))
    headers = [(k.encode(), v.encode()) for k, v in GOOD.items()]
    scope = {"type": "http", "method": "POST", "path": "/api/editor/x",
             "headers": [*headers, (b"content-length", value)]}  # fmt: skip

    async def receive():
        return {"type": "http.request", "body": b"{}", "more_body": False}

    with pytest.raises(Denied) as err:
        asyncio.run(checked_post(Request(scope, receive), cfg))
    assert err.value.status == 413


def test_a_good_raw_request_passes():
    cfg = EditorConfig(enabled=True, origin=ORIGIN, allowed_logins=(LOGIN,))
    headers = [(k.encode(), v.encode()) for k, v in GOOD.items()]
    scope = {"type": "http", "method": "POST", "path": "/api/editor/x",
             "headers": [*headers, (b"content-length", b"8")]}  # fmt: skip

    async def receive():
        return {"type": "http.request", "body": b'{"a": 1}', "more_body": False}

    assert asyncio.run(checked_post(Request(scope, receive), cfg)) == (LOGIN, {"a": 1})


def test_a_lying_content_length_is_refused(client_on):
    headers = {**GOOD, "content-length": str(MAX_BODY + 10)}
    assert client_on.post("/api/editor/drafts", content="{}", headers=headers).status_code == 413


def test_the_denial_is_korean_json(client_on):
    r = _post(client_on, {"origin": "https://evil.example"})
    assert r.headers["content-type"].startswith("application/json")
    body = r.json()
    assert set(body) == {"error", "field"} and body["field"] is None
    assert any("가" <= ch <= "힣" for ch in body["error"])


@pytest.mark.parametrize("path", ["__probe__", "drafts/x/y", ""])
def test_an_unknown_get_is_a_korean_json_404(client_on, path):
    r = client_on.get(f"/api/editor/{path}")
    assert r.status_code == 404 and r.headers["content-type"].startswith("application/json")
    body = r.json()
    assert body["field"] is None and any("\uac00" <= ch <= "\ud7a3" for ch in body["error"])


def test_whoami(client_on):
    r = client_on.get("/api/editor/whoami", headers={"tailscale-user-login": LOGIN})
    assert r.status_code == 200 and r.json() == {"login": LOGIN, "allowed": True}
    r = client_on.get("/api/editor/whoami", headers={"tailscale-user-login": "stranger@github"})
    assert r.json() == {"login": "stranger@github", "allowed": False}
    assert client_on.get("/api/editor/whoami").json() == {"login": None, "allowed": False}
    assert r.headers["cache-control"] == "no-store"


def test_no_cors_headers(client_on):
    assert "access-control-allow-origin" not in client_on.get("/api/editor/whoami").headers
    preflight = {"origin": "https://evil.example", "access-control-request-method": "POST"}
    r = client_on.options("/api/editor/drafts", headers=preflight)
    assert not any(k.lower().startswith("access-control-") for k in r.headers)


def test_the_research_api_still_answers(client_on):
    assert client_on.get("/api/roots").status_code == 200
    assert json.loads(client_on.get("/api/roots").text)
