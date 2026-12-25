"""The web app (needs the `dashboard` extra): JSON API, media files and the static UI.

The research routes are GET (HEAD) only; nothing there writes, starts or stops anything. The only
POST routes are the problem editor's under `/api/editor/` (dashboard/editor), registered only
when `[editor] enabled = true` and each passing `editor.guard.checked_post` (content type, size,
Origin, Sec-Fetch-Site, the Tailscale login) first; with the editor off every `/api/editor/*`
path is 404. With the editor on, the server also runs the editor's job queue (editor/jobs.py)
from startup to shutdown. No route sends CORS headers, and a request whose Host is none of the
dashboard's own names is refused before any route (`_Headers`: DNS rebinding). Every /api answer
names the page it belongs to (`x-trabec-page`: a hash of web/ at the server's start), so a page left
open over an update can say that it is old. Files are served only by `files.resolve_served`
(allowlisted roots, resolved paths, served types only): an STL over its cap is answered 413 and a
run's scene.json is validated first (`scene.validate_scene`), 422 with the reason when it is
malformed.

What has not changed is not sent again. The sources and `/api/live` answer with a tag of their
content (`Service.answer`; `x-trabec-at` says when it was made) and a file with one of its version
(`files.version`); who has that tag already gets a 304 without a body. A browser asks each time
(`no-cache`), except for a file whose address names the version it has now (`?v=`): that one is
kept for good. JSON, the page's own files, STL and scene.json go out as gzip, each form with its own
tag; pictures, films, a part of a file and whatever is under 1 kB as they are. The rest of the API,
the editor's above all, is `no-store`.

Live runs (dashboard/live.py): `/api/live` lists them, `/api/live/frame
?run=<id>` is one run's latest frame, `/api/live/rho?run=<id>&file=<name>` its density (gzip of
uint8 cells, sent with `Content-Encoding: gzip`) and `/api/live/steps?run=<id>` its convergence
curve (steps.jsonl as [step, J] and J0); a short poll, not a stream, so every request is
an ordinary GET; 404 with a Korean reason for anything they do not serve. `/editor/enroll` is
the passkey enrolment page (web/enroll.html), served whether or not the editor is on: off, it
says so (its API answers 404).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
from collections import OrderedDict
from contextlib import asynccontextmanager
from pathlib import Path

from anyio.to_thread import run_sync
from starlette.applications import Starlette
from starlette.datastructures import Headers
from starlette.middleware.gzip import GZipMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from .config import host_ok
from .editor.budget import Budget, NoJobs
from .editor.jobs import Jobs
from .editor.routes import editor_routes
from .files import MAX_SCENE_BYTES, Refused, TooLarge, media_type, resolve_served, version
from .live import live_rho
from .scene import SceneError, validate_scene
from .service import PACK_LEVEL, PACK_MIN_BYTES, SOURCES, Service, pack

log = logging.getLogger(__name__)  # a warning goes to the server's stderr

SECURITY_HEADERS = {
    b"x-content-type-options": b"nosniff",
    b"referrer-policy": b"no-referrer",
    b"x-frame-options": b"DENY",
}
# For what a lab holds (/api, /files): no other site's page may embed it. The page's own files are
# public code, and a second visit asks for each of them again.
OWN_SITE_ONLY = (b"cross-origin-resource-policy", b"same-origin")
MOST_TOLD = 100  # refused Hosts logged, each once


ASK_AGAIN = "private, no-cache"  # keep it, and ask each time whether it is still the same
KEEP = "private, max-age=31536000, immutable"
OWN_FORMS = {f"/api/{name}" for name in SOURCES}  # compressed once per scan, not on the way out
# A vendored release in a folder named after it: another release gets another folder. Its own
# stylesheets name its files, so no `?v=` can be written there.
VERSIONED = re.compile(r"vendor/[^/]+/v[0-9.]+/")
PACKED_TYPES = {".js", ".css", ".html", ".svg", ".json", ".txt", ".md", ".stl"}
PACKS_BYTES = 64 * 1024 * 1024  # compressed files kept in memory, all together


def _no_constant(name: str):
    raise SceneError(f"{name}: 유한한 숫자가 아닙니다")


def page_id(web_dir: Path) -> str:
    """A hash of the page's files: another one after a restart means that an open page is old."""
    h = hashlib.sha256()
    for p in sorted(web_dir.rglob("*")) if web_dir.is_dir() else ():
        if p.is_file():
            body = p.read_bytes()
            h.update(f"{p.relative_to(web_dir).as_posix()}\0{len(body)}\0".encode() + body)
    return h.hexdigest()[:16]


def _keep(asked: str | bool | None, v: str) -> str:
    """How long a file of version `v` may be kept by who asked for version `asked` in the address;
    True: the address can never name another content (VERSIONED)."""
    return KEEP if asked is True or asked == v else ASK_AGAIN


def _takes_gzip(headers: Headers) -> bool:
    return "gzip" in headers.get("accept-encoding", "")  # as GZipMiddleware reads it


def _has(headers: Headers, tag: str) -> bool:
    """Whether the asker holds the form with this tag (If-None-Match)."""
    held = [t.strip().removeprefix("W/") for t in headers.get("if-none-match", "").split(",")]
    return tag in held or held == ["*"]


def _tagged(headers: Headers, body: bytes, packed: bytes | None, tag: str, media: str,
            **more: str) -> Response:  # fmt: skip
    """`body` in the form this asker takes, or 304 when they hold that form already."""
    gz = packed is not None and _takes_gzip(headers)
    etag = f'"{tag}-gz"' if gz else f'"{tag}"'
    out = {"etag": etag, "cache-control": ASK_AGAIN, "vary": "Accept-Encoding"}
    out |= {k.replace("_", "-"): v for k, v in more.items()}
    if _has(headers, etag):
        return Response(status_code=304, headers=out)
    if gz:
        out["content-encoding"] = "gzip"
    return Response(packed if gz else body, media_type=media, headers=out)


class _Packs:
    """Files as gzip, each compressed once and kept by its version, the least used dropped first."""

    def __init__(self, cap: int = PACKS_BYTES):
        self.cap, self.made = cap, 0
        self._kept: OrderedDict[tuple[str, str], bytes | None] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, path: str) -> tuple[str, bytes | None]:
        """(version, gzip or None when that is not worth it) of the file as it is now."""
        with open(path, "rb") as f:
            v = version(os.fstat(f.fileno()))
            with self._lock:
                if (path, v) in self._kept:
                    self._kept.move_to_end((path, v))
                    return v, self._kept[path, v]
            packed = pack(f.read())
            written = version(os.fstat(f.fileno())) != v  # while it was read: not to be kept
        with self._lock:
            self.made += 1
            if not written:
                for old in [k for k in self._kept if k[0] == path]:
                    del self._kept[old]
                self._kept[path, v] = packed
                while sum(len(b or b"") for b in self._kept.values()) > self.cap:
                    self._kept.popitem(last=False)
        return v, packed


class _File(FileResponse):
    """A file as it is, tagged by the version of what was opened, not of what lay there before."""

    def __init__(self, path, asked: str | bool | None = None, **more):
        self.asked = asked  # the version the address names
        super().__init__(path, **more)

    def set_stat_headers(self, stat_result: os.stat_result) -> None:
        v = version(stat_result)
        self.headers["etag"] = f'"{v}"'
        self.headers["cache-control"] = _keep(self.asked, v)
        super().set_stat_headers(stat_result)


def _send_file(path: Path, headers: Headers, packs: _Packs, asked: str | bool | None = None,
               media: str | None = None) -> Response:  # fmt: skip
    """The file, or 304. `asked` is the version in the address: only compared, so that the right one
    may be kept for good; the file sent is always the one that is there now."""
    if path.suffix.lower() in PACKED_TYPES and _takes_gzip(headers) and "range" not in headers:
        v, packed = packs.get(str(path))
        if packed is not None:
            return _tagged(headers, b"", packed, v, media or FileResponse(path).media_type,
                           cache_control=_keep(asked, v))  # fmt: skip
    forms = {"vary": "Accept-Encoding"} if path.suffix.lower() in PACKED_TYPES else {}
    if "if-none-match" in headers:
        v = version(path.stat())
        if _has(headers, f'"{v}"'):
            how = {"etag": f'"{v}"', "cache-control": _keep(asked, v)}
            return Response(status_code=304, headers={**how, **forms})
    return _File(path, asked, media_type=media, headers=forms)


class _Page(StaticFiles):
    """The page's own files: compressed once per start, and asked for again at each load, except for
    a vendored release (VERSIONED)."""

    def __init__(self, packs: _Packs, **more):
        super().__init__(**more)
        self.packs = packs

    async def get_response(self, path: str, scope) -> Response:
        found = await super().get_response(path, scope)
        if not isinstance(found, FileResponse) or found.status_code != 200:
            return found
        asked = True if VERSIONED.match(path) else None
        return await run_sync(_send_file, Path(found.path), Headers(scope=scope), self.packs, asked)

    def is_not_modified(self, response_headers, request_headers) -> bool:
        return False  # _send_file decides, by the version and not by a time in whole seconds


def _host_of(scope) -> str:
    """The Host a request names, in lower case; "" when it names none or more than one."""
    named = [v for k, v in scope["headers"] if k == b"host"]
    return named[0].decode("latin-1").lower() if len(named) == 1 else ""


class _Headers:
    """Answers only under the dashboard's own names: its address on this machine and `hosts`
    (`Config.hosts`). A website can point its own name at 127.0.0.1 (DNS rebinding) and is then of
    one origin with every answer here, but the browser still sends that name as Host.

    Adds security headers to every response, the id of the server's page to the API, and
    `no-store` to whatever does not say how it may be kept (the editor, a live run's frames, a
    refusal). The page's own files are asked for again at each load (`no-cache`), so a reload after
    an update never mixes old scripts with new ones. What the API makes anew for each asker (the
    editor's JSON, a live run's curve) is compressed on its way out."""

    def __init__(self, app, page: str = "", hosts: frozenset[str] = frozenset()):
        self.app = app
        self.hosts = hosts
        self.told: set[str] = set()
        self.packed = GZipMiddleware(app, PACK_MIN_BYTES, PACK_LEVEL)
        self.page = page.encode()

    def _refusal(self, scope) -> Response | None:
        """The answer to a Host that is none of the dashboard's names; None for one that is."""
        host, port = _host_of(scope), scope["server"][1]  # the port this socket listens on
        own = [n if port == 80 else f"{n}:{port}" for n in ("127.0.0.1", "localhost")]
        if host in own or host in self.hosts:
            return None
        if host.partition(":")[0].endswith(".ts.net"):
            # repeated only in the exact form the key takes, never as whoever asks wrote it
            name = host if host_ok(host) else "<host>.<tailnet>.ts.net"
            way = (f'설정 파일의 [server]에 allowed_hosts = ["{name}"]를 넣고 '
                   "대시보드를 다시 시작하세요.")  # fmt: skip
        else:
            way = f"http://{own[0]}/ 주소로 여세요."
        if host not in self.told and len(self.told) < MOST_TOLD:
            self.told.add(host)
            log.warning("dashboard: 허용하지 않은 Host %s의 요청을 거부했습니다. %s",
                        ascii(host[:100]), way)  # fmt: skip
        return PlainTextResponse(f"이 주소로는 대시보드를 열 수 없습니다. {way}", status_code=403,
                                 headers={"cache-control": "no-store"})  # fmt: skip

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        api = scope["path"].startswith("/api/")
        data = api or scope["path"].startswith("/files/")
        kept = b"no-store" if data else b"no-cache"

        async def wrapped(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                names = {k.lower() for k, _ in headers}
                headers += [(k, v) for k, v in SECURITY_HEADERS.items() if k not in names]
                if b"cache-control" not in names:
                    headers.append((b"cache-control", kept))
                if data:
                    headers.append(OWN_SITE_ONLY)
                if api:
                    headers.append((b"x-trabec-page", self.page))
                message = {**message, "headers": headers}
            await send(message)

        packs = api and scope["path"] not in OWN_FORMS
        app = self._refusal(scope) or (self.packed if packs else self.app)
        await app(scope, receive, wrapped)


def _editor_off(request: Request) -> Response:
    return JSONResponse({"error": "편집기가 꺼져 있습니다.", "field": None}, status_code=404)


def create_app(service: Service, web_dir: Path | None = None) -> Starlette:
    web_dir = web_dir or service.config.web_path
    packs = _Packs()

    def source(name: str):
        async def endpoint(request: Request) -> Response:  # async: it holds no thread as it waits
            a = await service.answer(name)
            return _tagged(
                request.headers, a.body, a.packed, a.tag, "application/json", x_trabec_at=a.at
            )

        return endpoint

    def roots(request: Request) -> Response:
        return JSONResponse(service.roots_info())

    def files(request: Request) -> Response:
        try:
            path = resolve_served(
                service.roots(),
                request.path_params["root"],
                request.path_params["path"],
                service.guard,
            )
        except TooLarge as err:
            return PlainTextResponse(str(err), status_code=413)
        except Refused as err:
            return PlainTextResponse(f"refused: {err}", status_code=404)
        asked = request.query_params.get("v")
        try:
            if path.name == "scene.json":
                return _scene(path, request.headers, asked)
            return _send_file(path, request.headers, packs, asked, media_type(path))
        except FileNotFoundError:  # deleted since it was looked up
            return PlainTextResponse(f"refused: no such file: {path.name}", status_code=404)

    def _scene(path: Path, headers: Headers, asked: str | None) -> Response:
        st = path.stat()
        size, v = st.st_size, version(st)
        if size > MAX_SCENE_BYTES:
            return _bad(f"scene.json이 {size / 1e6:.1f} MB로 상한 "
                        f"{MAX_SCENE_BYTES / 1e6:.0f} MB를 넘어 읽지 않았습니다.")  # fmt: skip
        try:
            # NaN / Infinity anywhere would make the response itself fail (strict JSON out)
            text = service.guard.read_text(path, MAX_SCENE_BYTES)
            doc = validate_scene(json.loads(text, parse_constant=_no_constant))
        except Refused:
            return _bad("scene.json을 읽지 못했습니다.")
        except SceneError as err:
            return _bad(f"scene.json 형식이 맞지 않습니다: {err}")
        except (ValueError, RecursionError) as err:  # not JSON, or nested too deep
            return _bad(f"scene.json이 올바른 JSON이 아닙니다: {type(err).__name__}")
        if version(path.stat()) != v:  # written while it was read: no version names what was read
            return JSONResponse(doc)
        body = JSONResponse(doc).body
        return _tagged(headers, body, pack(body), v, "application/json",
                       cache_control=_keep(asked, v))  # fmt: skip

    def _bad(message: str) -> Response:
        return JSONResponse({"error": message}, status_code=422)

    def _missing(message: str) -> Response:
        return JSONResponse({"error": message}, status_code=404)

    def live_frame(request: Request) -> Response:
        try:
            return JSONResponse(service.live_frame(request.query_params.get("run", "")))
        except Refused:  # the reason stays in the logs' English; the reader gets Korean only
            return _missing(
                "실시간 기록을 찾지 못했습니다. 경로가 틀렸거나 읽을 수 있는 폴더 밖이거나 "
                "형식이 맞지 않습니다."
            )

    def live_curve(request: Request) -> Response:
        try:
            return JSONResponse(service.live_steps(request.query_params.get("run", "")))
        except Refused:
            return _missing(
                "수렴 기록(steps.jsonl)을 찾지 못했습니다. "
                "경로가 틀렸거나 읽을 수 있는 폴더 밖입니다."
            )

    def live_density(request: Request) -> Response:
        q = request.query_params
        try:
            path = live_rho(service.roots(), service.guard, q.get("run", ""), q.get("file", ""))
            body = path.read_bytes()
        except (Refused, OSError):
            return _missing(
                "밀도 파일을 찾지 못했습니다. 그사이 새 프레임으로 바뀌었을 수 있습니다."
            )
        # the file is gzip of the uint8 cells: the browser undoes it (Content-Encoding)
        return Response(body, media_type="application/octet-stream",
                        headers={"content-encoding": "gzip"})  # fmt: skip

    routes = [Route(f"/api/{name}", source(name)) for name in SOURCES]
    routes += [
        Route("/api/roots", roots),
        Route("/api/live/frame", live_frame),
        Route("/api/live/rho", live_density),
        Route("/api/live/steps", live_curve),
        Route("/files/{root}/{path:path}", files),
    ]
    jobs = None
    if service.config.editor.enabled:
        cfg = service.config.editor
        jobs = Jobs(Path(cfg.repo), Budget(service, cfg, NoJobs()), max_running=cfg.max_running)
        routes += editor_routes(service, jobs=jobs)
    else:
        routes.append(Route("/api/editor/{rest:path}", _editor_off, methods=["GET", "POST"]))
    if web_dir.is_dir():
        if (web_dir / "enroll.html").is_file():
            enroll_page = web_dir / "enroll.html"
            routes.append(
                Route("/editor/enroll", lambda r: _send_file(enroll_page, r.headers, packs))
            )
        routes.append(Mount("/", _Page(packs, directory=web_dir, html=True)))
    else:
        routes.append(
            Route("/", lambda r: PlainTextResponse(f"no front end at {web_dir}; API at /api/state"))
        )

    @asynccontextmanager
    async def lifespan(app):
        if jobs is not None:  # the editor's one queue manager runs with the server
            await jobs.start()
        try:
            yield
        finally:
            if jobs is not None:
                await jobs.close()  # the runners go on; the next start adopts them

    app = Starlette(routes=routes, lifespan=lifespan)
    app.state.editor_jobs = jobs
    return app


def build(service: Service, web_dir: Path | None = None):
    """The ASGI app with the header middleware around it."""
    page = page_id(web_dir or service.config.web_path)
    return _Headers(create_app(service, web_dir), page, service.config.hosts)
