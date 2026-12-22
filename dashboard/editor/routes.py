"""The editor's routes under `/api/editor/` (registered by app.create_app when it is enabled).

`GET whoami` answers who the Tailscale header says is asking and whether that login may POST
(the front end shows the editor tab only when this is 200; the builder uses it to see that
`tailscale serve` sets the header). `GET budget` is `Budget.snapshot()` (budget.py) over the
job queue's reservations. `GET jobs`, `GET jobs/{id}` and `POST jobs/{id}/cancel` are the queue's
(jobs.py; app.create_app makes it and starts it with the server); cancelling needs no passkey,
since it only ever lowers the spend. A POST to a path with no handler still passes
every check of `guard.checked_post` before its 404, so a refused request learns nothing about the
routes; a GET to such a path is the same Korean JSON 404 (not the static front end's). Handlers
added by later tasks go before the two catch-alls.

Drafts (drafts.py) and previews (preview.py): `GET templates`, `POST drafts {template}` 201,
`GET drafts/{id}`, `POST drafts/{id}/revisions {base_rev, form}` 201 (409 when `base_rev` is not
the latest), `POST drafts/{id}/revisions/{rev}/preview {h_mm?}`. A draft id or revision number
that does not match its pattern is the same 404 as an unknown one, after the POST checks. A
refusal is `{"error": <Korean>, "field": <the form's or the engine's field>}`.

Confirmation (confirm.py): `POST drafts/{id}/revisions/{rev}/challenge {run}` gives the confirm
window's passkey request, `POST jobs {draft, rev, file_sha256, digest, typed, run, assertion}`
checks it, freezes a confirmed copy and queues it (201 `{job}`). Both exist only with the job
queue.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from starlette.background import BackgroundTask
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from ..service import Service
from . import preview as preview_mod
from .budget import Budget, JobsView, NoJobs
from .confirm import Confirmations, Refusal
from .drafts import DRAFT_ID, MAX_REV, REV, Conflict, DraftStore, NotFound
from .form import H_CHOICES, FormError
from .guard import Denied, checked_post
from .jobs import JOB_ID, QUEUE_MAX, Jobs, NotCancellable, UnknownJob
from .passkey import PasskeyStore, passkey_routes
from .preview import Previewer


def not_found(request: Request) -> Response:
    return JSONResponse({"error": "편집기 경로를 찾지 못했습니다.", "field": None}, status_code=404)


def _refused(status: int, message: str, field: str | None, **extra) -> Response:
    return JSONResponse({"error": message, "field": field, **extra}, status_code=status)


def _only(body: dict, allowed: tuple[str, ...]) -> None:
    """FormError naming the first key of `body` not in `allowed`."""
    for key in body:
        if key not in allowed:
            raise FormError(str(key)[:40], "모르는 칸입니다")


def _missing() -> Response:
    return _refused(404, "초안이나 판을 찾지 못했습니다.", None)


def _drafts_of(
    service: Service, store: DraftStore | None, previewer: Previewer | None
) -> tuple[DraftStore, Previewer] | None:
    """The draft store and previewer over `editor.repo`, the given ones when set; None without a
    repo (config.py requires it when the editor is on; nowhere to write without)."""
    cfg = service.config.editor
    if cfg.repo is None:
        return None
    repo = Path(cfg.repo)

    def root_id() -> str:
        return next((r.id for r in service.roots() if r.path == repo), repo.name)

    store = store or DraftStore(repo)
    previewer = previewer or Previewer(repo, preview_mod.PREVIEW_COMMAND, root_id=root_id)
    return store, previewer


def _draft_routes(service: Service, store: DraftStore, previewer: Previewer):
    cfg = service.config.editor
    missing = _missing

    async def templates(request: Request) -> Response:
        cold: list[tuple[Path, float | None]] = []

        def cells(path: Path, h: float | None) -> int | None:
            doc = previewer.cached(path, h)
            if doc is None:
                cold.append((path, h))
                return None
            return (
                doc["grid"]["cells"]
                if doc.get("ok") and isinstance(doc.get("grid"), dict)
                else None
            )

        listed = store.templates(cells=cells)

        async def warm() -> None:  # after the answer: the next listing has their cells
            await asyncio.gather(*(previewer.preview(p, h) for p, h in cold))

        return JSONResponse(  # max_cells: the screen offers only the h choices under it
            {"templates": listed, "max_cells": cfg.max_cells},
            background=BackgroundTask(warm) if cold else None,
        )

    async def create(request: Request) -> Response:
        try:
            login, body = await checked_post(request, cfg)
            _only(body, ("template",))
            if "template" not in body:
                raise FormError("template", "출발점을 골라야 합니다")
            return JSONResponse(store.create(body["template"], login), status_code=201)
        except Denied as err:
            return err.response()
        except FormError as err:
            return _refused(422, err.message, err.field)

    def get_draft(request: Request) -> Response:
        try:
            return JSONResponse(store.get(request.path_params["draft"]))
        except NotFound:
            return missing()

    async def revise(request: Request) -> Response:
        try:
            _, body = await checked_post(request, cfg)
            draft = request.path_params["draft"]
            if not DRAFT_ID.fullmatch(draft):
                return missing()
            store.get(draft)  # 404 before the body is judged
            _only(body, ("base_rev", "form"))
            base = body.get("base_rev")
            if isinstance(base, bool) or not isinstance(base, int) or not 1 <= base <= MAX_REV:
                raise FormError("base_rev", f"1 이상 {MAX_REV} 이하의 정수여야 합니다")
            if "form" not in body:
                raise FormError("form", "폼이 빠졌습니다")
            return JSONResponse(store.add_revision(draft, base, body["form"]), status_code=201)
        except Denied as err:
            return err.response()
        except NotFound:
            return missing()
        except Conflict as err:
            message = (
                f"초안이 그사이 바뀌었습니다(최신 판 r{err.latest}). 최신 판에서 다시 고쳐 주세요."
            )
            return _refused(409, message, "base_rev", latest=err.latest)
        except FormError as err:
            return _refused(422, err.message, err.field)

    async def preview(request: Request) -> Response:
        try:
            _, body = await checked_post(request, cfg)
            draft, rev = request.path_params["draft"], request.path_params["rev"]
            if not (DRAFT_ID.fullmatch(draft) and REV.fullmatch(rev)):
                return missing()
            path = store.revision_path(draft, int(rev))
            _only(body, ("h_mm",))
            h = body.get("h_mm")
            if h is not None and (
                isinstance(h, bool) or not isinstance(h, int | float) or h not in H_CHOICES
            ):  # compared, never float()ed: a huge integer is just not one of them
                choices = ", ".join(f"{x:g}" for x in H_CHOICES)
                raise FormError("h_mm", f"h는 {choices} mm 중 하나여야 합니다")
        except Denied as err:
            return err.response()
        except NotFound:
            return missing()
        except FormError as err:
            return _refused(422, err.message, err.field)
        return JSONResponse(await previewer.preview(path, None if h is None else float(h)))

    return [
        Route("/api/editor/templates", templates, methods=["GET"]),
        Route("/api/editor/drafts", create, methods=["POST"]),
        Route("/api/editor/drafts/{draft}", get_draft, methods=["GET"]),
        Route("/api/editor/drafts/{draft}/revisions", revise, methods=["POST"]),
        Route("/api/editor/drafts/{draft}/revisions/{rev}/preview", preview, methods=["POST"]),
    ]


def confirm_routes(cfg, confirmations: Confirmations) -> list[Route]:
    """`POST drafts/{id}/revisions/{rev}/challenge {run}` and `POST jobs` (confirm.py)."""

    async def challenge(request: Request) -> Response:
        try:
            login, body = await checked_post(request, cfg)
            draft, rev = request.path_params["draft"], request.path_params["rev"]
            if not (DRAFT_ID.fullmatch(draft) and REV.fullmatch(rev)):
                return _missing()
            confirmations.drafts.revision_path(draft, int(rev))  # 404 before the body is judged
            _only(body, ("run",))
            if "run" not in body:
                raise FormError("run", "실행 설정이 빠졌습니다")
            return JSONResponse(await confirmations.challenge(draft, int(rev), body["run"], login))
        except Denied as err:
            return err.response()
        except NotFound:
            return _missing()
        except FormError as err:
            return _refused(422, err.message, err.field)
        except Refusal as err:
            return err.response()

    async def submit(request: Request) -> Response:
        try:
            login, body = await checked_post(request, cfg)
            return JSONResponse(await confirmations.submit(body, login), status_code=201)
        except Denied as err:
            return err.response()
        except FormError as err:
            return _refused(422, err.message, err.field)
        except Refusal as err:
            return err.response()

    return [
        Route("/api/editor/drafts/{draft}/revisions/{rev}/challenge", challenge, methods=["POST"]),
        Route("/api/editor/jobs", submit, methods=["POST"]),
    ]


def _no_job(job_id: str) -> Response:
    return JSONResponse({"error": f"작업({job_id!r})을 찾지 못했습니다.", "field": None},
                        status_code=404)  # fmt: skip


def job_routes(cfg, jobs: Jobs) -> list[Route]:
    async def list_jobs(request: Request) -> Response:  # async: the queue lives on the loop
        return JSONResponse({"jobs": jobs.list(), "errors": list(jobs.errors),
                             "queue_max": QUEUE_MAX, "max_running": jobs.max_running})  # fmt: skip

    async def get_job(request: Request) -> Response:
        job_id = request.path_params["job"]
        if not JOB_ID.fullmatch(job_id):
            return _no_job(job_id)
        try:
            return JSONResponse(jobs.get(job_id))
        except UnknownJob:
            return _no_job(job_id)

    async def cancel_job(request: Request) -> Response:
        try:
            await checked_post(request, cfg)
        except Denied as err:
            return err.response()
        job_id = request.path_params["job"]
        if not JOB_ID.fullmatch(job_id):
            return _no_job(job_id)
        try:
            return JSONResponse({"job": await jobs.cancel(job_id)})
        except UnknownJob:
            return _no_job(job_id)
        except NotCancellable as err:
            return JSONResponse({"error": str(err), "field": None}, status_code=409)

    return [
        Route("/api/editor/jobs", list_jobs, methods=["GET"]),
        Route("/api/editor/jobs/{job}", get_job, methods=["GET"]),
        Route("/api/editor/jobs/{job}/cancel", cancel_job, methods=["POST"]),
    ]


def editor_routes(
    service: Service,
    jobs: JobsView | None = None,
    *,
    store: DraftStore | None = None,
    previewer: Previewer | None = None,
) -> list[Route]:
    cfg = service.config.editor
    budget = Budget(service, cfg, jobs if jobs is not None else NoJobs())

    def get_budget(request: Request) -> Response:  # sync: Starlette runs it in a thread
        return JSONResponse(budget.snapshot())

    def whoami(request: Request) -> Response:
        login = request.headers.get("tailscale-user-login")
        return JSONResponse({"login": login, "allowed": login in cfg.allowed_logins})

    async def unknown_post(request: Request) -> Response:
        try:
            await checked_post(request, cfg)
        except Denied as err:
            return err.response()
        return not_found(request)

    drafts = _drafts_of(service, store, previewer)
    confirming: list[Route] = []
    if drafts is not None and isinstance(jobs, Jobs):
        confirmations = Confirmations(*drafts, PasskeyStore(Path(cfg.passkey_dir)), budget, jobs,
                                      cfg)  # fmt: skip
        confirming = confirm_routes(cfg, confirmations)
    return [
        Route("/api/editor/whoami", whoami, methods=["GET"]),
        Route("/api/editor/budget", get_budget, methods=["GET"]),
        *passkey_routes(cfg),
        *(_draft_routes(service, *drafts) if drafts is not None else []),
        *confirming,
        *(job_routes(cfg, jobs) if isinstance(jobs, Jobs) else []),
        Route("/api/editor/{rest:path}", unknown_post, methods=["POST"]),
        Route("/api/editor/{rest:path}", not_found, methods=["GET"]),
    ]
