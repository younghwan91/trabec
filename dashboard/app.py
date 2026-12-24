"""The web app (needs the `dashboard` extra): JSON API, media files and the static UI.

The research routes are GET (HEAD) only; nothing there writes, starts or stops anything. The only
POST routes are the problem editor's under `/api/editor/` (dashboard/editor), registered only
when `[editor] enabled = true` and each passing `editor.guard.checked_post` (content type, size,
Origin, Sec-Fetch-Site, the Tailscale login) first; with the editor off every `/api/editor/*`
path is 404. With the editor on, the server also runs the editor's job queue (editor/jobs.py)
from startup to shutdown. No route sends CORS headers. Every /api answer names the
page it belongs to (`x-trabec-page`: a hash of web/ at the server's start), so a page left open
over an update can say that it is old. Files are served only by
`files.resolve_served` (allowlisted roots, resolved paths, served types only): an STL over its cap
is answered 413 and a run's scene.json is validated first (`scene.validate_scene`), 422 with the
reason when it is malformed. Live runs (dashboard/live.py): `/api/live` lists them, `/api/live/frame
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
from contextlib import asynccontextmanager
from pathlib import Path

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from .editor.budget import Budget, NoJobs
from .editor.jobs import Jobs
from .editor.routes import editor_routes
from .files import MAX_SCENE_BYTES, Refused, TooLarge, media_type, resolve_served
from .live import live_rho
from .scene import SceneError, validate_scene
from .service import SECTIONS, Service

SECURITY_HEADERS = {
    b"x-content-type-options": b"nosniff",
    b"referrer-policy": b"no-referrer",
    b"x-frame-options": b"DENY",
}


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


class _Headers:
    """Adds security headers to every response, `no-store` and the id of the server's page to the
    API, and `no-cache` to the page's own files: a browser asks for them again at each load, so a
    reload after an update never mixes old scripts with new ones."""

    def __init__(self, app, page: str = ""):
        self.app = app
        self.page = page.encode()

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        api = scope["path"].startswith("/api/")
        own = not api and not scope["path"].startswith("/files/")

        async def wrapped(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                names = {k.lower() for k, _ in headers}
                headers += [(k, v) for k, v in SECURITY_HEADERS.items() if k not in names]
                if api:
                    headers.append((b"cache-control", b"no-store"))
                    headers.append((b"x-trabec-page", self.page))
                elif own and b"cache-control" not in names:
                    headers.append((b"cache-control", b"no-cache"))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, wrapped)


def _editor_off(request: Request) -> Response:
    return JSONResponse({"error": "편집기가 꺼져 있습니다.", "field": None}, status_code=404)


def create_app(service: Service, web_dir: Path | None = None) -> Starlette:
    web_dir = web_dir or service.config.web_path

    def section(name: str):
        def endpoint(request: Request) -> Response:
            return JSONResponse(getattr(service, name)())

        return endpoint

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
        if path.name == "scene.json":
            return _scene(path)
        return FileResponse(path, media_type=media_type(path))

    def _scene(path: Path) -> Response:
        size = path.stat().st_size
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
        return JSONResponse(doc)

    def _bad(message: str) -> Response:
        return JSONResponse({"error": message}, status_code=422)

    def _missing(message: str) -> Response:
        return JSONResponse({"error": message}, status_code=404)

    def live_list(request: Request) -> Response:
        return JSONResponse(service.live())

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

    routes = [Route(f"/api/{name}", section(name)) for name in SECTIONS]
    routes += [
        Route("/api/all", section("all")),
        Route("/api/roots", section("roots_info")),
        Route("/api/live", live_list),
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
            routes.append(Route("/editor/enroll", lambda r: FileResponse(enroll_page)))
        routes.append(Mount("/", StaticFiles(directory=web_dir, html=True)))
    else:
        routes.append(
            Route("/", lambda r: PlainTextResponse(f"no front end at {web_dir}; API at /api/all"))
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
    return _Headers(create_app(service, web_dir), page_id(web_dir or service.config.web_path))
