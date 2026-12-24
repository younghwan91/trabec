"""How the server answers: one scan for all who ask, no source behind another, nothing sent twice,
what goes out compressed, and which file a browser may keep. Counted, never timed: whatever has to
be slow here waits for an event. Needs the `dashboard` extra."""

import asyncio
import gzip
import json
import os
import threading

import pytest

pytest.importorskip("starlette")

from starlette.testclient import TestClient  # noqa: E402

from dashboard import app as app_module  # noqa: E402
from dashboard.app import build  # noqa: E402
from dashboard.config import parse  # noqa: E402
from dashboard.files import file_url, version  # noqa: E402
from dashboard.prs import PrCache  # noqa: E402
from dashboard.service import SOURCES, Service  # noqa: E402

LONG_S = 30  # nothing here takes this long: a wait that reaches it has failed


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


def make_service(root, **more) -> Service:
    config = parse({"paths": {"roots": [str(root)], "ledger": []}})
    return Service(config, prs=PrCache(None, runner=lambda a: "[]"), **more)


@pytest.fixture
def lab(tmp_path):
    (tmp_path / "wt" / "build").mkdir(parents=True)
    return tmp_path / "wt"


def counted(service, name, value=None, gate=None, begun=None):
    """The source's scan replaced: it counts, says that it has begun and waits for `gate`."""
    calls = []

    def make():
        calls.append(threading.current_thread().name)
        if begun:
            begun.set()
        if gate:
            assert gate.wait(LONG_S)
        return value if value is not None else {"n": len(calls)}

    setattr(service, f"_make_{name}", make)
    return calls


def ask(url, headers=None, app=None):
    """One GET without the client undoing anything: (status, headers, body)."""
    with TestClient(app).stream(
        "GET", url, headers={"accept-encoding": "identity", **(headers or {})}
    ) as r:
        return r.status_code, r.headers, b"".join(r.iter_raw())


# ---- scans ---------------------------------------------------------------------------------------


def test_all_who_ask_a_source_share_one_scan_and_hold_no_thread(lab):
    s, gate, begun = make_service(lab), threading.Event(), threading.Event()
    calls = counted(s, "scenes", gate=gate, begun=begun)

    async def main():
        asked = [asyncio.create_task(s.answer("scenes")) for _ in range(60)]
        while not begun.is_set():
            await asyncio.sleep(0)
        given_up = asked.pop()
        given_up.cancel()  # takes nothing from the others
        others = threading.active_count()
        gate.set()
        return await asyncio.gather(*asked), others

    before = threading.active_count()
    answers, during = asyncio.run(main())
    assert len(calls) == 1 and calls[0].startswith("scan")
    assert during - before == 1  # the scan's own
    assert {a.tag for a in answers} == {answers[0].tag} and len(answers) == 59


def test_the_methods_and_the_answers_share_the_scan(lab):
    s, gate, begun = make_service(lab), threading.Event(), threading.Event()
    calls = counted(s, "spend", gate=gate, begun=begun)
    got = []
    by_method = threading.Thread(target=lambda: got.append(s.spend()))
    by_method.start()
    assert begun.wait(LONG_S)

    async def main():
        task = asyncio.create_task(s.answer("spend"))
        await asyncio.sleep(0)
        gate.set()
        return await task

    answer = asyncio.run(main())
    by_method.join(LONG_S)
    assert len(calls) == 1 and json.loads(answer.body) == got[0] == {"n": 1}


def test_a_slow_source_holds_nobody_up(lab):
    """While the scenes are being scanned, every other source, a page file and a picture answer."""
    s, gate, begun = make_service(lab), threading.Event(), threading.Event()
    counted(s, "scenes", gate=gate, begun=begun)
    (lab / "build" / "a.png").write_bytes(b"png")
    with TestClient(build(s)) as client:
        slow = threading.Thread(target=lambda: client.get("/api/scenes"))
        slow.start()
        try:
            assert begun.wait(LONG_S)
            for url in [f"/api/{n}" for n in SOURCES if n != "scenes"] + [
                "/app.js", "/files/wt/build/a.png"]:  # fmt: skip
                assert client.get(url).status_code == 200, url
            assert slow.is_alive() and not gate.is_set()
        finally:
            gate.set()
            slow.join(LONG_S)


def test_how_long_a_value_is_kept_does_not_follow_the_time_of_day(lab):
    day, mono = Clock(), Clock()
    s = make_service(lab, clock=day, monotonic=mono)
    calls = counted(s, "runs")
    s.runs()
    day.now -= 3600  # the host's clock is set back an hour
    mono.now += s.config.scan_ttl_seconds - 1
    s.runs()
    assert len(calls) == 1
    mono.now += 2
    s.runs()
    assert len(calls) == 2
    import time

    assert Service(s.config).monotonic is time.monotonic
    assert PrCache(None).clock is time.monotonic


def test_a_scan_that_fails_is_told_to_all_and_tried_again(lab):
    s = make_service(lab)
    calls = []

    def broken():
        calls.append(1)
        if len(calls) == 1:
            raise ValueError("no")
        return {"ok": 1}

    s._make_runs = broken
    client = TestClient(build(s), raise_server_exceptions=False)
    r = client.get("/api/runs")
    assert r.status_code == 500 and "etag" not in r.headers
    assert client.get("/api/runs").json() == {"ok": 1}


# ---- the same costs nothing ----------------------------------------------------------------------


def test_an_unchanged_source_is_a_304_without_a_body_and_made_once(lab, monkeypatch):
    mono, packs = Clock(), []
    from dashboard import service as service_module

    real = service_module.pack
    monkeypatch.setattr(service_module, "pack", lambda b: packs.append(1) or real(b))
    s = make_service(lab, monotonic=mono)
    value = {"runs": ["x" * 40] * 100}
    calls = counted(s, "runs", value=value)
    app = build(s)
    for form in ("identity", "gzip"):
        took = {"accept-encoding": form}
        _, first, body = ask("/api/runs", took, app)
        assert body and first["vary"] == "Accept-Encoding"
        mono.now += 60  # scanned again, and found the same
        status, again, body = ask("/api/runs", {**took, "if-none-match": first["etag"]}, app)
        assert (status, body) == (304, b"") and again["etag"] == first["etag"]
        assert again["x-trabec-page"] == first["x-trabec-page"] and again["x-trabec-at"]
        assert again["cache-control"] == "private, no-cache"
        assert sum(len(k) + len(v) + 4 for k, v in again.items()) < 500
    assert len(calls) == 3 and len(packs) == 1  # four askers, three scans, compressed once
    value["runs"].append("new")
    mono.now += 60
    status, new, _ = ask("/api/runs", {"if-none-match": first["etag"]}, app)
    assert status == 200 and new["etag"] != first["etag"]


def test_real_sources_say_the_same_twice(tree, tmp_path):
    """No source carries the time it was made at: two scans of an unchanged lab have one tag."""
    mono = Clock()
    s = make_service(tree / "roots" / "*", monotonic=mono)
    app = build(s)
    first = {n: ask(f"/api/{n}", app=app)[1]["etag"] for n in SOURCES}
    mono.now += 3600
    for n in SOURCES:
        assert ask(f"/api/{n}", {"if-none-match": first[n]}, app)[0] == 304, n


# ---- compression ---------------------------------------------------------------------------------


def test_what_is_compressed_and_what_not(lab, tmp_path):
    web, build_dir = tmp_path / "web", lab / "build"
    web.mkdir()
    text = b"const a = 1;\n" * 400
    for name, body in {"index.html": text, "a.js": text, "a.css": text, "small.js": b"1",
                       "f.woff2": text}.items():  # fmt: skip
        (web / name).write_bytes(body)
    for name in ("a.stl", "a.png", "a.webm"):
        (build_dir / name).write_bytes(text)
    s = make_service(lab)
    counted(s, "runs", value={"runs": ["x"] * 1000})
    counted(s, "prs", value={"prs": []})
    app = build(s, web)
    files = "/files/wt/build/"
    want = {"/": True, "/a.js": True, "/a.css": True, "/small.js": False, "/f.woff2": False,
            files + "a.stl": True, files + "a.png": False, files + "a.webm": False,
            "/api/runs": True, "/api/prs": False}  # fmt: skip
    for url, packed in want.items():
        status, plain, body = ask(url, app=app)
        assert status == 200 and "content-encoding" not in plain, url
        status, h, got = ask(url, {"accept-encoding": "gzip"}, app)
        assert (h.get("content-encoding") == "gzip") is packed, url
        assert int(h["content-length"]) == len(got), url
        assert (gzip.decompress(got) if packed else got) == body, url
        assert (h["etag"] != plain["etag"]) is packed, url  # another form, another tag
        assert h["content-type"] == plain["content-type"], url
        if packed:
            assert len(got) < len(body) and h["vary"] == plain["vary"] == "Accept-Encoding", url
        again = ask(url, {"accept-encoding": "gzip", "if-none-match": h["etag"]}, app)
        assert (again[0], again[2]) == (304, b""), url


def test_a_page_file_is_compressed_once_and_again_when_it_changed(lab, tmp_path, monkeypatch):
    made, real = [], app_module.pack
    monkeypatch.setattr(app_module, "pack", lambda b: made.append(1) or real(b))
    web = tmp_path / "web"
    web.mkdir()
    (web / "a.js").write_bytes(b"1;" * 2000)
    app = build(make_service(lab), web)
    took = {"accept-encoding": "gzip"}
    first = [ask("/a.js", took, app) for _ in range(3)][0]
    assert len(made) == 1
    (web / "a.js").write_bytes(b"2;" * 2000)
    _, h, body = ask("/a.js", {**took, "if-none-match": first[1]["etag"]}, app)
    assert len(made) == 2 and gzip.decompress(body) == b"2;" * 2000


def test_a_part_of_a_file_is_never_compressed(lab):
    data = bytes(range(256)) * 20
    for name in ("film.webm", "shape.stl"):
        (lab / "build" / name).write_bytes(data)
        app = build(make_service(lab))
        took = {"accept-encoding": "gzip", "range": "bytes=100-299"}
        status, h, body = ask(f"/files/wt/build/{name}", took, app)
        assert status == 206 and body == data[100:300], name
        assert h["content-range"] == f"bytes 100-299/{len(data)}"
        assert "content-encoding" not in h and h["accept-ranges"] == "bytes"
        same = ask(f"/files/wt/build/{name}", {**took, "if-range": h["etag"]}, app)
        assert same[0] == 206
        # written again since: the whole new file, never a part of it behind a part of the old one
        (lab / "build" / name).write_bytes(data[::-1])
        status, h2, body = ask(f"/files/wt/build/{name}", {**took, "if-range": h["etag"]}, app)
        assert status == 200 and body == data[::-1] and "content-encoding" not in h2


# ---- the file beside its record ------------------------------------------------------------------


@pytest.mark.parametrize("name", ["a.png", "a.stl", "scene.json"])
@pytest.mark.parametrize("form", ["identity", "gzip"])
def test_only_the_version_that_is_there_may_be_kept_for_good(lab, name, form):
    from tests.dashboard.test_viewer import scene_doc

    def body(i):
        if name == "scene.json":
            return json.dumps({**scene_doc(), "name": f"n{i}"}).encode()
        return bytes([65 + i]) * 3000

    p, took = lab / "build" / name, {"accept-encoding": form}
    p.write_bytes(body(0))
    os.utime(p, ns=(10**18, 10**18))
    app = build(make_service(lab))
    old = file_url("wt", f"build/{name}", p.stat())
    _, h, first = ask(old, took, app)
    assert h["cache-control"] == "private, max-age=31536000, immutable"
    assert ask(old, {**took, "if-none-match": h["etag"]}, app)[0] == 304
    for url in (old.split("?")[0], old + "x", old.split("?")[0] + "?v=../../etc/passwd"):
        _, other, got = ask(url, took, app)
        assert other["cache-control"] == "private, no-cache" and got == first, url
        assert other["etag"] == h["etag"], url
    # another content of the same name, size and time
    new = p.with_name("new")
    new.write_bytes(body(1))
    os.utime(new, ns=(10**18, 10**18))
    os.replace(new, p)
    status, h2, second = ask(old, {**took, "if-none-match": h["etag"]}, app)
    assert status == 200 and second != first and h2["etag"] != h["etag"]
    assert h2["cache-control"] == "private, no-cache"  # the new file under the old address
    now = file_url("wt", f"build/{name}", p.stat())
    assert now != old and ask(now, took, app)[1]["cache-control"].endswith("immutable")
    assert version(p.stat()) in now


def test_a_vendored_release_is_kept_by_its_folder(lab, tmp_path):
    web = tmp_path / "web"
    for d in ("vendor/type/v1.3.9/parts", "vendor/three", "vendor/type/v2x"):
        (web / d).mkdir(parents=True)
        (web / d / "a.woff2").write_bytes(b"f" * 2000)
        (web / d / "a.css").write_bytes(b"f" * 2000)
    app = build(make_service(lab), web)
    release = "/vendor/type/v1.3.9/parts/"
    for took in ({}, {"accept-encoding": "gzip"}):
        for name in ("a.woff2", "a.css"):
            _, h, _ = ask(release + name, took, app)
            assert h["cache-control"].endswith("immutable")
            status, again, _ = ask(release + name, {**took, "if-none-match": h["etag"]}, app)
            assert status == 304 and again["cache-control"].endswith("immutable")
            for other in ("/vendor/three/", "/vendor/type/v2x/", release + "../../v2x/"):
                assert ask(other + name, took, app)[1]["cache-control"] == "private, no-cache"
        status, h, _ = ask(release + "none.woff2", took, app)
        assert status == 404 and "immutable" not in h["cache-control"]


def test_a_refusal_is_never_kept_and_a_version_opens_no_way_in(lab, tmp_path):
    (tmp_path / "secret.png").write_bytes(b"x")
    (lab / "build" / "scene.json").write_text("{")
    app = build(make_service(lab))
    v = version((tmp_path / "secret.png").stat())
    for url, status in {f"/files/wt/build/..%2f..%2fsecret.png?v={v}": 404,
                        "/files/wt/build/none.png?v=1": 404,
                        "/files/wt/build/scene.json": 422}.items():  # fmt: skip
        got, h, _ = ask(url, {"if-none-match": "*"}, app)
        assert got == status and h["cache-control"] == "no-store" and "etag" not in h, url
