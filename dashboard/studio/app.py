"""The studio's web app: the page, and the JSON it works with, over one checkout.

`create_app(repo, engine)` ties the parts together: drafts (editor/drafts.py), previews
(editor/preview.py), opened files (scenes.py), the confirmation (confirm.py), the queue (runner.py)
and results (results.py). Everything it writes lies in `<repo>/build/studio/`, and that is all it
serves besides the page (`web/`) and the few modules of the research dashboard's page in `SHARED`.
gate.py says who may ask. The engine only ever runs as a subprocess, `engine` plus its arguments.

Numbers and an STL to keep come only with a run that is `done`; any other end may show its shape
(`shape_url`), never as a result.

The app starts the queue, which stops an engine left over from the last studio: whoever serves it
holds the lock of the checkout first (`__main__.take_lock`).
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
import math
import os
import re
import shutil
import time
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path

import yaml
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from .. import files, live
from ..editor.drafts import REV, Conflict, DraftStore, NotFound
from ..editor.form import H_CHOICES, MAX_ITER, FormError
from ..editor.preview import PREVIEW_SCHEMA, Previewer
from ..editor.words import say
from ..records import load_json
from ..scene import SceneError, validate_scene
from ..scenes import conditions_digest
from . import parts, results, stl, vibration
from .assistant import Assistant
from .confirm import Confirmer, Refused, run_title
from .devices import Devices
from .examples import CARDS
from .gate import Gate, body_of, both, exactly, read_body, refusal, text_of
from .grid import bounds_mm, cells
from .runner import RUNS_DIR, NotAllowed, Runner, UnknownRun
from .scenes import MAX_CELLS, case_factors, check_run, finer_h, open_scene, start_h, title_of
from .slicers import Slicers
from .updates import Updates, by_hand

log = logging.getLogger(__name__)

APP = "trabec-studio"
STUDIO = "build/studio"
ROOT_ID = "studio"  # /files/studio/build/studio/...
WEB = Path(__file__).with_name("web")
DASHBOARD_WEB = Path(__file__).parents[1] / "web"
# the modules of the research dashboard's page that the studio's page uses, and vendor/
SHARED = frozenset({"viewer3d.js", "scene-geom.js", "live-geom.js", "viewer-words.js", "cut.js",
                    "editor-form.js", "ask.js", "css/view3d.css"})  # fmt: skip
SHARED_FOLDER = "vendor/"
MAX_STL_BODY = stl.MAX_BYTES * 4 // 3 + 64 * 1024  # base64, and a name
_NO_BOX = [[0.0, 0.0, 0.0], [0.0, 0.0, 0.0]]  # one cell at every h


class _Shared(StaticFiles):
    async def get_response(self, path: str, scope) -> Response:  # `path` is normalised
        if path not in SHARED and not path.startswith(SHARED_FOLDER):
            raise HTTPException(404)
        return await super().get_response(path, scope)


def _yaml(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _file_name(title: str) -> str:
    return re.sub(r"[^\w-]+", "-", title)[:60].strip("-_") or "part"


def _material(raw: dict) -> dict | None:
    """How much material a scene may use, `{"volume_fraction": x}` or `{"mass_g": x}`."""
    constraint = raw.get("constraint")
    for key in ("volume_fraction", "mass_g") if isinstance(constraint, dict) else ():
        amount = constraint.get(key)
        if isinstance(amount, int | float) and 0 < amount < math.inf:
            return {key: amount}
    return None


class _Studio:
    """The routes' work. All of it but `preview` and `ask` blocks on the disk and runs in a
    thread."""

    def __init__(self, repo: Path, engine: tuple[str, ...]):
        self.repo = Path(repo).resolve()
        self.runs_dir = self.repo / RUNS_DIR
        self.roots = [files.Root(ROOT_ID, self.repo)]
        self.guard = files.Guard()
        self.drafts = DraftStore(self.repo, drafts=Path(STUDIO) / "drafts", model=parts)
        self.previewer = Previewer(self.repo, (*engine, "scene", "preview", "--json"),
                                   root_id=ROOT_ID, previews=Path(STUDIO) / "previews")  # fmt: skip
        self.confirmer = Confirmer(self.repo, self.drafts, self.previewer, engine)
        self.runner = Runner(self.repo, engine)
        self.devices = Devices(self.repo, engine)
        self.slicers = Slicers(self.repo, engine)
        self.updates = Updates(self.repo)
        self.assistant = Assistant()
        self.vibration = vibration.Vibration(self.repo, engine)
        self._run_facts: dict[str, dict] = {}  # a run's scene never changes

    # drafts

    def examples(self) -> list[dict]:
        def count(path: Path, _h: float | None):
            return cells(_yaml(path), CARDS[path.stem].h_mm) if path.stem in CARDS else None

        found = {t["id"]: t for t in self.drafts.templates(cells=count)}
        return [
            {**{k: found[id][k] for k in ("id", "name", "physics")}, "h_mm": card.h_mm,
             "cells": found[id]["cells"], "seconds": card.seconds, "long_run": card.long_run}
            for id, card in CARDS.items() if id in found
        ]  # fmt: skip

    def _start(self, id: str) -> dict:
        return _yaml(self.drafts.revision_path(id, 1))

    def draft(self, id: str) -> dict:
        got = self.drafts.get(id)
        start = self._start(id)
        # the stored changes are Korean text without their codes
        changes = parts.apply_form(start, got["form"])[1]
        folder = self.drafts.base / id
        meta = self.drafts._meta(folder)
        newest = _yaml(self.drafts.revision_path(id, got["revisions"][-1]["rev"]))
        example = got["template"] if not meta.get("opened") and got["template"] in CARDS else None
        return {
            **got,
            "changes": _changes(changes),
            "locked": [{"field": c["field"], **both(c["text"])} for c in got["locked"]],
            "factors": case_factors(newest),
            "moments_Nmm": {f"loads.{n}": float(load["moment_Nmm"])
                            for n, load in newest["loads"].items() if "moment_Nmm" in load},
            "example": example,
            "title": example or title_of(start.get("name"), got["template"]),
            "part": start["geometry"]["source"]["kind"],
            "bounds_mm": bounds_mm(start, folder),
            "own_h_mm": float(start["geometry"]["h_mm"]),
            "start_h_mm": meta.get("start_h_mm")
            or (CARDS[example].h_mm if example else start_h(start, folder)),
            "limits": {"h_mm": list(H_CHOICES), "max_cells": MAX_CELLS, "max_iter": MAX_ITER},
        }  # fmt: skip

    def new_draft(self, id: str) -> dict:
        """The answer for a draft just made; without an answer the draft does not stay."""
        try:
            return self.draft(id)
        except BaseException:
            shutil.rmtree(self.drafts.base / id, ignore_errors=True)
            raise

    def from_example(self, example: object) -> dict:
        if not isinstance(example, str) or example not in CARDS:
            raise FormError("example", say("unknown_template"))
        try:
            return self.new_draft(self.drafts.create(example, "local")["id"])
        except FormError as err:
            raise FormError("example", err.message) from None

    def from_file(self, name: str, text: str) -> dict:
        return self.new_draft(open_scene(self.drafts, name, text.encode())["id"])

    def from_size(self, size: object) -> dict:
        return self._own(parts.blank(size), "a box")

    def from_stl(self, name: str, text: str) -> dict:
        try:
            data = base64.b64decode(text, validate=True)
        except (ValueError, binascii.Error):
            raise FormError("file", say("stl_unreadable")) from None
        data, size = stl.read(data)
        title = title_of(re.sub(r"\.stl$", "", name, flags=re.I))
        return self._own(parts.of_stl(title, size), name, {parts.MESH: data})

    def _own(self, raw: dict, source: str, beside: dict | None = None) -> dict:
        text = yaml.safe_dump(raw, sort_keys=False, allow_unicode=True).encode()
        return self.new_draft(self.drafts.create_from(source, text, "local", beside=beside)["id"])

    def revise(self, id: str, base_rev: object, form: object) -> dict:
        self.drafts.revision_path(id, 1)  # 404 before the body is judged
        if isinstance(base_rev, bool) or not isinstance(base_rev, int):
            raise FormError("base_rev", say("not_an_integer"))
        got = self.drafts.add_revision(id, base_rev, form)
        return {**got, "changes": _changes(got["changes"])}

    def ask_assistant(self, id: str, prompt: object, current_form: object) -> dict:
        got = self.drafts.get(id)  # 404 before anything is sent
        start = self._start(id)
        folder = self.drafts.base / id
        return self.assistant.ask(
            start,
            current_form,
            prompt,
            part=start["geometry"]["source"]["kind"],
            bounds_mm=bounds_mm(start, folder),
            locked=[{"field": c["field"], "text": both(c["text"])["en"]} for c in got["locked"]],
            design_list=bool(got.get("design_list")),
        )

    def revision(self, request: Request) -> tuple[str, int, Path]:
        id, rev = request.path_params["draft"], request.path_params["rev"]
        if not REV.fullmatch(rev):
            raise NotFound(rev)
        return id, int(rev), self.drafts.revision_path(id, int(rev))

    def checked_h(self, path: Path, h: object) -> float:
        """`h` if a run may use it, judged before any engine starts."""
        raw = _yaml(path)
        run = {"h_mm": h, "max_iter": 1}
        return check_run(run, bounds_mm(raw, path.parent) or _NO_BOX, raw["geometry"]["h_mm"])[
            "h_mm"
        ]

    # runs

    # a newer version

    def _unfinished(self) -> int:
        """Runs that could still go on, which another version of the engine will not take."""
        views = self.runner.list()
        ways = [(v["state"], self.runner.ways_on(v)) for v in views]
        return sum(w["can_resume"] or (s == "interrupted" and w["goes_on"]) for s, w in ways)

    def check_update(self) -> dict:
        got = self.updates.check()
        why = got["why"]
        return {**got, "why": both(why) if why else None, "unfinished": self._unfinished(),
                "by_hand": by_hand(self.devices.torch())}  # fmt: skip

    def update(self, version: object, done: Callable[[], None]) -> None:
        """Begins it; nothing may run meanwhile, nor start before the studio is back."""

        def busy() -> bool:
            return any(v["state"] in ("running", "queued") for v in self.runner.list())

        self.updates.start(version, self.devices.torch(), busy, done)

    def update_state(self) -> dict:
        u = self.updates
        return {"version": u.version, "working": u.working,
                "error": both(u.error) if u.error else None}  # fmt: skip

    def add_run(self, token: object, title: object) -> dict:
        with self.updates.using():
            return self._add_run(token, title)

    def _add_run(self, token: object, title: object) -> dict:
        title = run_title(title)  # a refused one spends no token
        folder = self.runner.new_folder()
        try:
            accepted = self.confirmer.accept(token, folder)
            title = title or title_of(_yaml(folder / "scene.yaml").get("name"))
            view = self.runner.add(accepted, title)
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        try:
            return self.run_json(view)
        except Exception:  # the run is queued whatever becomes of this answer
            log.exception("the answer about the new run %s cannot be built", view["id"])
            return {"id": view["id"]}

    def draft_of_run(self, id: str) -> dict:
        """A new draft that starts from the conditions of a run, with the run's settings to preset.
        It starts at the run's cell size, since the file's own may be one that was refused. It
        carries no confirmation; the run is only read."""
        view = self.runner.get(id)
        path = self.runs_dir / id / "scene.yaml"
        try:
            raw = _yaml(path)
        except (OSError, ValueError, yaml.YAMLError):
            raw = None
        # only the very conditions a person confirmed for this run
        same = isinstance(raw, dict) and view["digest"] == conditions_digest(
            raw, path.parent, self.repo, self.guard
        )
        if not same:
            raise Refused(409, "", say("run_scene_unusable"))
        raw.pop("confirmation", None)
        text = yaml.safe_dump(raw, sort_keys=False, allow_unicode=True)
        mesh = path.parent / parts.MESH
        beside = {parts.MESH: mesh.read_bytes()} if mesh.is_file() else None
        made = self.drafts.create_from(view["title"], text.encode(), "local", beside=beside,
                                       start_h_mm=view["run"]["h_mm"])  # fmt: skip
        # a resumed run has more steps than a new one may ask for
        run = {**view["run"], "max_iter": min(view["run"]["max_iter"], MAX_ITER)}
        return {**self.new_draft(made["id"]), **run}

    def _url(self, path: Path) -> str | None:
        """The address of a file in the studio's folder, None when there is none."""
        try:
            return files.file_url(ROOT_ID, path.relative_to(self.repo).as_posix(), path.stat())
        except OSError:
            return None

    def _facts(self, view: dict) -> dict:
        """{cells, physics, finer_h_mm, material, inertia_relief} of the run's scene at the run's
        cell size, None for what cannot be read."""
        id, h = view["id"], view["run"]["h_mm"]
        if id not in self._run_facts:
            try:
                folder = self.runs_dir / id
                raw = _yaml(folder / "scene.yaml")
                physics = raw["physics"][0]
            except (OSError, ValueError, LookupError, TypeError, yaml.YAMLError):
                return dict.fromkeys(("cells", "physics", "finer_h_mm", "material",
                                      "inertia_relief", "vibrates"))  # fmt: skip
            self._run_facts[id] = {"cells": cells(raw, h, folder), "physics": physics,
                                   "finer_h_mm": finer_h(raw, h, folder),
                                   "material": _material(raw),
                                   "inertia_relief": "inertia_relief" in raw,
                                   "vibrates": vibration.offered(raw)}  # fmt: skip
        return self._run_facts[id]

    def run_json(self, view: dict) -> dict:
        frames = self.runs_dir / view["id"] / results.RUN_DIR / live.LIVE_DIR
        shown = view["state"] == "running" or (frames / "frame.json").is_file()
        rel = frames.relative_to(self.repo).as_posix()
        facts = self._facts(view)
        return {**view, **view["run"], **self.runner.ways_on(view), **facts,
                "finer_h_mm": facts["finer_h_mm"] if view["state"] == "refused" else None,
                "live": f"{ROOT_ID}/{rel}" if shown else None}  # fmt: skip

    def result(self, view: dict) -> dict:
        """What a run may show. Its folder is read after `view`: a finished run has its result."""
        folder = self.runs_dir / view["id"]
        out = folder / results.RUN_DIR
        got = results.read(folder)
        good = view["state"] == "done" and got["is_result"]
        shape = view["state"] not in ("queued", "running") and not good
        doc = {
            "is_result": good,
            **{k: got[k] if good else None for k in ("cases", "stress")},
            "stl_url": self._url(out / got["stl"]) if good and got["stl"] else None,
            "stl_raw": good and got["stl"] == results.DESIGN,
            "stl_note": got["stl_note"] if good else None,
            "shape_url": self._url(out / results.DESIGN) if shape else None,
            "scene_url": self._url(out / "scene.json")
            or self._url(out / live.LIVE_DIR / "scene.json"),
        }
        return load_json(json.dumps(doc))[0]  # a NaN of the engine's becomes null

    def run(self, id: str) -> dict:
        view = self.runner.get(id)
        result = self.result(view)
        if result["is_result"]:
            result |= {"vibrates": self._facts(view)["vibrates"],
                       "modes": vibration.read(self.runs_dir / id)}  # fmt: skip
        return {**self.run_json(view), "result": result}

    def on_its_device(self, id: str) -> None:
        """Refused while the GPU of a run is not there: started without it, the run would fail and
        could not go on any more."""
        if not self.devices.known(self.runner.get(id)["run"].get("device", "cpu")):
            raise Refused(409, "device", say("device_gone"))

    def goes_on(self, id: str, again: Callable[[str], dict]) -> dict:
        """`again`: the runner's `resume` or `requeue`."""
        with self.updates.using():
            self.on_its_device(id)
            return again(id)

    def modes(self, id: str, density: object, masses: object) -> dict:
        view, folder = self.runner.get(id), self.runs_dir / id
        if not self.result(view)["is_result"]:
            raise Refused(409, "", say("modes_need_a_result"))
        with self.updates.using():
            return self.vibration.compute(folder, _yaml(folder / "scene.yaml"), density, masses)

    def printable(self, id: str) -> tuple[dict, Path]:
        """(the run, its folder) of a result with a smoothed surface; else Refused."""
        view = self.runner.get(id)
        result = self.result(view)
        if not result["is_result"] or result["stl_raw"] or not result["stl_url"]:
            raise Refused(409, "", say("stl_not_a_result"))
        return view, self.runs_dir / id

    def print_file(self, id: str) -> Response:
        view, folder = self.printable(id)
        name = f"{_file_name(view['title'])}-{view['id']}.3mf"
        with self.updates.using():
            path = self.slicers.file(folder)
        return FileResponse(path, media_type="model/3mf", filename=name)

    def open_slicer(self, id: str, slicer: object) -> None:
        with self.updates.using():
            self.slicers.open(self.printable(id)[1], slicer)

    def modes_shape(self, id: str) -> Path:
        self.runner.get(id)
        path = self.runs_dir / id / results.RUN_DIR / vibration.BIN
        if not path.is_file():
            raise files.Refused("no modes yet")
        return path

    # files

    def served(self, root: str, rel: str, download: bool) -> Response:
        path = files.resolve_served(self.roots, root, rel, self.guard, under=STUDIO)
        if path.name == "scene.json":
            return self._scene(path)
        if not download:
            return FileResponse(path, media_type=files.media_type(path))
        folder = path.parent.parent
        if folder.parent != self.runs_dir or results.read(folder)["stl"] != path.name:
            return refusal(409, None, say("stl_not_a_result"))
        run = self.runner.get(folder.name)
        name = f"{_file_name(run['title'])}-{run['id']}.stl"
        return FileResponse(path, media_type=files.media_type(path), filename=name)

    def _scene(self, path: Path) -> Response:
        """A scene view, checked before the viewer draws it."""
        try:
            text = self.guard.read_text(path, files.MAX_SCENE_BYTES)
            return JSONResponse(validate_scene(json.loads(text)))
        except (SceneError, files.Refused, ValueError, RecursionError):
            return refusal(422, None, say("scene_view_unusable"))

    def live_folder(self, run_id: str) -> None:
        """Refused unless `run_id` is a live folder of one of the studio's runs."""
        _, folder = live.resolve_live(self.roots, run_id, self.guard)
        if not files.under(folder, self.runs_dir):
            raise files.Refused("not a run of the studio")


def _changes(changes: list[dict]) -> list[dict]:
    return [{"field": c["field"], **both(c["what"])} for c in changes]


def _routes(studio: _Studio) -> list:
    runner = studio.runner

    def about(request: Request) -> Response:
        """Tells a second start that this is the studio of its checkout (`__main__.answers`)."""
        return JSONResponse({"app": APP, "pid": os.getpid(), "checkout": str(studio.repo),
                             "version": studio.updates.version})  # fmt: skip

    def assistant_status(request: Request) -> Response:
        return JSONResponse(studio.assistant.status())

    async def ask_assistant(request: Request) -> Response:
        body = await body_of(request, "prompt", "form")
        got = await run_in_threadpool(
            studio.ask_assistant, request.path_params["draft"], body["prompt"], body["form"]
        )
        return JSONResponse(got)

    def devices(request: Request) -> Response:
        return JSONResponse(studio.devices.get())

    def examples(request: Request) -> Response:
        return JSONResponse({"examples": studio.examples()})

    async def create(request: Request) -> Response:
        if {"name", "text"} & (body := await read_body(request)).keys():
            body = exactly(body, "name", "text")
            made = studio.from_file, text_of(body, "name"), text_of(body, "text")
        elif "size_mm" in body:
            made = studio.from_size, exactly(body, "size_mm")["size_mm"]
        else:
            made = studio.from_example, exactly(body, "example")["example"]
        return JSONResponse(await run_in_threadpool(*made), status_code=201)

    async def open_stl(request: Request) -> Response:
        body = await body_of(request, "name", "stl", limit=MAX_STL_BODY)
        made = studio.from_stl, text_of(body, "name"), text_of(body, "stl")
        return JSONResponse(await run_in_threadpool(*made), status_code=201)

    def draft(request: Request) -> Response:
        return JSONResponse(studio.draft(request.path_params["draft"]))

    async def revise(request: Request) -> Response:
        body = await body_of(request, "base_rev", "form")
        id = request.path_params["draft"]
        got = await run_in_threadpool(studio.revise, id, body["base_rev"], body["form"])
        return JSONResponse(got, status_code=201)

    async def preview(request: Request) -> Response:
        body = await body_of(request, "h_mm")
        _, _, path = studio.revision(request)
        h = await run_in_threadpool(studio.checked_h, path, body["h_mm"])
        doc = await studio.previewer.preview(path, h)
        if doc["ok"]:
            return JSONResponse({**doc, "label": both(doc["label"])})
        err = doc["error"]
        # without the schema it is not the engine's refusal: it gave no answer
        status = 422 if doc.get("schema") == PREVIEW_SCHEMA else 500
        return refusal(status, err["field"], err["message"], detail=err.get("detail"))

    async def confirm(request: Request) -> Response:
        body = await body_of(request, "run")
        id, rev, _ = studio.revision(request)
        device = body["run"].get("device", "cpu") if isinstance(body["run"], dict) else "cpu"
        if not (isinstance(device, str) and await run_in_threadpool(studio.devices.known, device)):
            raise FormError("device", say("unknown_device"))
        return JSONResponse(await studio.confirmer.ask(id, rev, body["run"]))

    async def add(request: Request) -> Response:
        body = await body_of(request, "token", "title")
        got = await run_in_threadpool(studio.add_run, body["token"], body["title"])
        return JSONResponse(got, status_code=201)

    def runs(request: Request) -> Response:
        return JSONResponse({"runs": [studio.run_json(view) for view in runner.list()]})

    def run(request: Request) -> Response:
        return JSONResponse(studio.run(request.path_params["run"]))

    async def modes(request: Request) -> Response:
        body = await body_of(request, "density_g_cm3", "masses")
        id = request.path_params["run"]
        got = await run_in_threadpool(studio.modes, id, body["density_g_cm3"], body["masses"])
        return JSONResponse(got)

    async def check_update(request: Request) -> Response:  # a POST: only the page may ask
        await body_of(request)
        return JSONResponse(await run_in_threadpool(studio.check_update))

    async def update(request: Request) -> Response:
        body = await body_of(request, "version")
        restart = getattr(request.app.state, "restart", lambda: None)
        await run_in_threadpool(studio.update, body["version"], restart)
        return JSONResponse(studio.update_state(), status_code=202)

    def update_state(request: Request) -> Response:
        return JSONResponse(studio.update_state())

    def slicers(request: Request) -> Response:
        return JSONResponse({"slicers": studio.slicers.list()})

    def print_file(request: Request) -> Response:
        return studio.print_file(request.path_params["run"])

    async def open_slicer(request: Request) -> Response:
        body = await body_of(request, "slicer")
        await run_in_threadpool(studio.open_slicer, request.path_params["run"], body["slicer"])
        return JSONResponse({"opened": body["slicer"]})

    def modes_shape(request: Request) -> Response:
        path = studio.modes_shape(request.path_params["run"])
        return FileResponse(path, media_type="application/octet-stream")

    async def stop(request: Request) -> Response:
        await body_of(request)
        id = request.path_params["run"]
        await runner.stop(id)
        return JSONResponse(await run_in_threadpool(studio.run, id))

    async def resume(request: Request) -> Response:
        await body_of(request)
        try:
            view = await run_in_threadpool(
                studio.goes_on, request.path_params["run"], runner.resume
            )
        except NotAllowed:
            return refusal(409, None, say("run_cannot_resume"))
        return JSONResponse(await run_in_threadpool(studio.run, view["id"]))

    async def requeue(request: Request) -> Response:
        await body_of(request)
        try:
            id = request.path_params["run"]
            view = await run_in_threadpool(studio.goes_on, id, runner.requeue)
        except NotAllowed:
            return refusal(409, None, say("run_cannot_requeue"))
        return JSONResponse(await run_in_threadpool(studio.run, view["id"]))

    async def draft_of_run(request: Request) -> Response:
        await body_of(request)
        got = await run_in_threadpool(studio.draft_of_run, request.path_params["run"])
        return JSONResponse(got, status_code=201)

    def live_part(answer):
        def endpoint(request: Request) -> Response:
            q = request.query_params
            try:
                studio.live_folder(q.get("run", ""))
                return answer(q.get("run", ""), q)
            except (files.Refused, OSError):  # no frame yet, or it was replaced meanwhile
                return refusal(404, "run", say("live_not_found"))

        return endpoint

    def frame(run_id: str, q) -> Response:
        return JSONResponse(live.live_frame(studio.roots, studio.guard, run_id, time.time()))

    def rho(run_id: str, q) -> Response:
        path = live.live_rho(studio.roots, studio.guard, run_id, q.get("file", ""))
        # gzip of the uint8 cells: the browser undoes it
        return Response(path.read_bytes(), media_type="application/octet-stream",
                        headers={"content-encoding": "gzip"})  # fmt: skip

    def steps(run_id: str, q) -> Response:
        return JSONResponse(live.live_steps(studio.roots, studio.guard, run_id))

    def served(request: Request) -> Response:
        p = request.path_params
        return studio.served(p["root"], p["path"], request.query_params.get("download") == "1")

    revision = "/drafts/{draft}/revisions/{rev}"
    api = [
        Route("/studio", about),
        Route("/assistant", assistant_status),
        Route("/devices", devices),
        Route("/examples", examples),
        Route("/drafts", create, methods=["POST"]),
        Route("/stl", open_stl, methods=["POST"]),
        Route("/drafts/{draft}", draft),
        Route("/drafts/{draft}/ask", ask_assistant, methods=["POST"]),
        Route("/drafts/{draft}/revisions", revise, methods=["POST"]),
        Route(f"{revision}/preview", preview, methods=["POST"]),
        Route(f"{revision}/confirm", confirm, methods=["POST"]),
        Route("/runs", add, methods=["POST"]),
        Route("/runs", runs),
        Route("/runs/{run}", run),
        Route("/update/check", check_update, methods=["POST"]),
        Route("/update", update, methods=["POST"]),
        Route("/update", update_state),
        Route("/slicers", slicers),
        Route("/runs/{run}/3mf", print_file),
        Route("/runs/{run}/open", open_slicer, methods=["POST"]),
        Route("/runs/{run}/modes", modes, methods=["POST"]),
        Route("/runs/{run}/modes/shape", modes_shape),
        Route("/runs/{run}/stop", stop, methods=["POST"]),
        Route("/runs/{run}/resume", resume, methods=["POST"]),
        Route("/runs/{run}/requeue", requeue, methods=["POST"]),
        Route("/runs/{run}/draft", draft_of_run, methods=["POST"]),
        Route("/live/frame", live_part(frame)),
        Route("/live/rho", live_part(rho)),
        Route("/live/steps", live_part(steps)),
    ]
    return [
        # a group of its own: under "/" the page's files would answer for a wrong method
        Mount("/api", routes=api),
        Route("/files/{root}/{path:path}", served),
        Mount("/shared", _Shared(directory=DASHBOARD_WEB)),
        Mount("/", StaticFiles(directory=WEB, html=True)),
    ]


def _http_error(_: Request, e: HTTPException) -> Response:
    said = say("wrong_method") if e.status_code == 405 else say("no_such_address")
    answer = refusal(e.status_code, None, said)
    answer.headers.update(e.headers or {})  # Allow
    return answer


def _form_error(_: Request, e: FormError) -> Response:
    more = {}
    if getattr(e.message, "code", "") == "too_many_cells_fits":  # the page says it in its own words
        said = e.message.values
        more = {"cells": said["cells"], "limit": said["limit"], "fits_mm": float(said["fits"])}
    return refusal(422, e.field, e.message, **more)


# what the parts raise, as answers
_ANSWERS = {
    FormError: _form_error,
    Refused: lambda _, e: refusal(e.status, e.field, e.message),
    NotFound: lambda _, e: refusal(404, None, say("draft_not_found")),
    Conflict: lambda _, e: refusal(409, "base_rev", say("draft_moved", latest=e.latest),
                                   latest=e.latest),
    UnknownRun: lambda _, e: refusal(404, None, say("run_not_found")),
    files.TooLarge: lambda _, e: refusal(413, None, say("stl_too_big",
                                                        mb=files.MAX_STL_BYTES >> 20)),
    files.Refused: lambda _, e: refusal(404, None, say("file_not_found")),
    HTTPException: _http_error,
}  # fmt: skip


def create_app(repo: Path, engine: tuple[str, ...]) -> Starlette:
    """The studio of the checkout `repo`; the caller holds the checkout's lock."""
    studio = _Studio(repo, engine)

    @asynccontextmanager
    async def lifespan(app):
        await studio.runner.start()
        try:
            yield
        finally:
            await studio.runner.close()

    gate = Middleware(Gate, page=WEB / "index.html")
    app = Starlette(routes=_routes(studio), middleware=[gate], lifespan=lifespan,
                    exception_handlers=_ANSWERS)  # fmt: skip
    app.state.runner, app.state.previewer = studio.runner, studio.previewer
    app.state.vibration, app.state.devices = studio.vibration, studio.devices
    app.state.updates = studio.updates
    app.state.assistant = studio.assistant
    return app
