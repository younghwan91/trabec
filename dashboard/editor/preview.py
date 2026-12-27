"""Condition previews: the engine's `trabec scene preview --json` run as a subprocess.

The dashboard never imports the engine, so the engine checks a scene (and names the field it
refuses, such as `cases.swing.direction.plane`) and writes its `scene.json`. The command runs from
the editor's repo with a repo-relative scene path and output folder, so no absolute path reaches
the client; arguments are a list, never a shell line, and the client sends none of them.

Each `(scene file sha256, h)` runs at most once: the answer is cached as
`build/editor/previews/<sha256>-h<h>/preview.json` next to its `scene.json`, and a second request
while one runs waits for it. A missing `h` is the file's own `geometry.h_mm`, so a preview at the
run's `h` is found by `ok_preview` (the confirm window needs a passing preview at that `h`). At
most `limit` previews run at once in total; one that takes longer than `timeout_s` has its whole
process group killed and answers a Korean timeout (not cached, so a later request tries again).
`warm` fills the cache for later, one at a time and only while nobody waits for a preview, so a
reader's own never queues behind it.

An engine refusal answers `error: {field, message, detail}`: `message` is Korean
(ENGINE_REFUSED_KO), `detail` the engine's own English text, kept for the second line.

Every answer carries `label` "조건 미리보기 — 계산 전" and `is_result: false`: a preview shows the
conditions, never a result. `scene_url` (`/files/<root>/<path>/scene.json`) is set only when the
engine says it wrote scene.json (`scene_json_status == "written"`; `ok: true` can come with an
"unavailable" one).
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import os
import signal
import tempfile
from collections.abc import Callable, Iterable
from pathlib import Path

import yaml

from .words import say

PREVIEW_COMMAND = ("uv", "run", "trabec", "scene", "preview", "--json")
PREVIEW_SCHEMA = "trabec.scene-preview/1"  # = trabec.cli.PREVIEW_SCHEMA (the test keeps it)
LABEL = say("preview_label")
# The engine names the field it refuses in English (trabec's own words): the reader gets this
# line, and the engine's text as `detail` (shown on a second line).
ENGINE_REFUSED_KO = say("engine_refused")
PREVIEWS = Path("build/editor/previews")
MAX_SCENE_BYTES = 1024 * 1024


def file_sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _failed(message: str, field: str | None = None) -> dict:
    return {"ok": False, "error": {"field": field, "message": message}}


def _file_h(path: Path) -> float | None:
    """The scene's own `geometry.h_mm`, or None when it has no usable one."""
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        h = raw["geometry"]["h_mm"]
    except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError):
        return None
    if isinstance(h, bool) or not isinstance(h, int | float) or not 0 < h < 1e6:
        return None
    return float(h)


def _h_text(h: float | None) -> str:
    return "file" if h is None else f"{h:g}"


class Previewer:
    def __init__(
        self,
        repo: Path,
        command: tuple[str, ...] = PREVIEW_COMMAND,
        limit: int = 2,
        timeout_s: float = 60.0,
        root_id: str | Callable[[], str] | None = None,
        previews: Path = PREVIEWS,
    ):
        self.repo = Path(repo).resolve()
        self.command = tuple(command)
        self.limit = limit
        self.timeout_s = timeout_s
        self.previews = Path(previews)
        self._root_id = root_id if root_id is not None else self.repo.name
        # asyncio primitives belong to one event loop; the server has one, a test may start
        # several in turn, so they are made again when the running loop changes
        self._loop: asyncio.AbstractEventLoop | None = None
        self._sem: asyncio.Semaphore | None = None
        self._inflight: dict[str, asyncio.Future] = {}
        self._asked = 0  # previews somebody waits for
        self._quiet: asyncio.Event | None = None  # set while there are none
        self._cold: dict[tuple[Path, float | None], None] = {}  # what `warm` has yet to run
        self._warming: asyncio.Task | None = None

    @property
    def timeout_message(self) -> str:
        return say("preview_timeout", seconds=f"{self.timeout_s:g}")

    def root_id(self) -> str:
        return self._root_id() if callable(self._root_id) else self._root_id

    # keys and the cache

    def _rel(self, scene: Path) -> str:
        p = Path(scene).resolve()
        if not p.is_relative_to(self.repo):
            raise ValueError(f"{scene} is not inside the editor's repo")
        return p.relative_to(self.repo).as_posix()

    def _key(self, scene: Path, h_mm: float | None) -> tuple[str, float | None]:
        if h_mm is None:
            h_mm = _file_h(scene)
        return f"{file_sha256(scene)}-h{_h_text(h_mm)}", h_mm

    def _out_rel(self, key: str) -> str:
        return (self.previews / key).as_posix()

    def _with_url(self, doc: dict, out_rel: str | None) -> dict:
        written = doc.get("ok") is True and doc.get("scene_json_status") == "written"
        url = f"/files/{self.root_id()}/{out_rel}/scene.json" if written and out_rel else None
        out = {**doc, "label": LABEL, "is_result": False, "scene_url": url}
        err = doc.get("error")
        if doc.get("ok") is False and doc.get("schema") == PREVIEW_SCHEMA and isinstance(err, dict):
            # the engine's refusal (the cache keeps its own words): Korean, its text as detail
            detail = err.get("message") if isinstance(err.get("message"), str) else ""
            out["error"] = {"field": err.get("field"), "message": ENGINE_REFUSED_KO,
                            "detail": detail or None}  # fmt: skip
        return out

    def _read_cache(self, key: str) -> dict | None:
        out = self.repo / self.previews / key
        try:
            doc = json.loads((out / "preview.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(doc, dict):
            return None
        if doc.get("scene_json_status") == "written" and not (out / "scene.json").is_file():
            return None  # its view is gone: run again
        return doc

    def _write_cache(self, key: str, doc: dict) -> None:
        out = self.repo / self.previews / key
        out.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=out)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(doc, f, ensure_ascii=False, allow_nan=False)
            os.replace(tmp, out / "preview.json")
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            raise

    def cached(self, scene: Path, h_mm: float | None) -> dict | None:
        """The cached answer for this file and `h`, or None (nothing runs)."""
        try:
            key, _ = self._key(scene, h_mm)
        except OSError:
            return None
        doc = self._read_cache(key)
        return None if doc is None else self._with_url(doc, self._out_rel(key))

    async def ok_preview(self, scene: Path, h_mm: float) -> dict | None:
        """The cached answer when it passed (`ok: true`), else None; never runs a preview."""
        doc = self.cached(scene, h_mm)
        return doc if doc is not None and doc.get("ok") is True else None

    # running

    def _scrub(self, v: object) -> object:
        """`v` with the repo's absolute path taken out of every string (the engine is given
        relative paths; this keeps any it resolves itself from reaching the client)."""
        if isinstance(v, str):
            return v.replace(f"{self.repo}/", "").replace(str(self.repo), ".")
        if isinstance(v, dict):
            return {k: self._scrub(x) for k, x in v.items()}
        if isinstance(v, list):
            return [self._scrub(x) for x in v]
        return v

    async def _run(self, args: list[str]) -> tuple[int | None, str]:
        """(exit code, stdout) of one preview process; exit code None when it timed out (its
        process group is killed)."""
        proc = await asyncio.create_subprocess_exec(
            *args,
            cwd=self.repo,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            start_new_session=True,  # its own process group: `uv run` and its python die together
        )
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), self.timeout_s)
        except TimeoutError:
            _kill_group(proc.pid)
            await proc.wait()
            return None, ""
        except BaseException:  # the server stopping: no preview outlives it
            _kill_group(proc.pid)
            await proc.wait()
            raise
        return proc.returncode, out.decode("utf-8", errors="replace")

    async def _compute(self, scene: Path, key: str, h_mm: float | None) -> dict:
        out_rel = self._out_rel(key)
        args = [*self.command, self._rel(scene), "--out", out_rel]
        if h_mm is not None:
            args += ["--h", repr(float(h_mm))]
        assert self._sem is not None
        async with self._sem:
            hit = self._read_cache(key)  # another run may have finished while this one waited
            if hit is not None:
                return hit
            (self.repo / out_rel).mkdir(parents=True, exist_ok=True)
            try:
                rc, stdout = await self._run(args)
            except OSError:
                return _failed(say("preview_not_started"))
        if rc is None:
            return _failed(self.timeout_message)
        lines = [line for line in stdout.splitlines() if line.strip()]
        try:
            doc = json.loads(lines[-1], parse_constant=_no_constant)
        except (IndexError, ValueError):
            doc = None
        if not (
            isinstance(doc, dict)
            and doc.get("schema") == PREVIEW_SCHEMA
            and isinstance(doc.get("ok"), bool)
            and (doc["ok"] or isinstance(doc.get("error"), dict))
        ):
            return _failed(say("preview_bad_answer", exit_code=rc))
        doc = self._scrub(doc)
        if doc["ok"]:
            if rc != 0:
                return _failed(say("preview_exit_code", exit_code=rc))
            doc["scene_json"] = f"{out_rel}/scene.json"
        else:
            err = doc["error"]
            field = err.get("field") if isinstance(err.get("field"), str) else None
            message = err.get("message") if isinstance(err.get("message"), str) else ""
            doc = {**doc, "error": {"field": field, "message": message}}
            if rc != 2:  # a scene error exits 2; anything else is not the scene's fault
                return doc
        self._write_cache(key, doc)
        return doc

    def _on_this_loop(self) -> None:
        loop = asyncio.get_running_loop()
        if self._loop is not loop:
            self._loop, self._sem, self._inflight = loop, asyncio.Semaphore(self.limit), {}
            self._asked, self._quiet = 0, asyncio.Event()
            self._quiet.set()
            self._cold, self._warming = {}, None

    async def preview(self, scene: Path, h_mm: float | None = None) -> dict:
        """The engine's preview of `scene` (a file inside the repo) at `h_mm` (None: the file's
        own h), with `label`, `is_result` and `scene_url`; cached per file sha256 and h."""
        self._on_this_loop()
        quiet = self._quiet
        assert quiet is not None
        self._asked += 1
        quiet.clear()
        try:
            return await self._answer(scene, h_mm)
        finally:
            self._asked -= 1
            if not self._asked:
                quiet.set()

    def warm(self, wanted: Iterable[tuple[Path, float | None]]) -> None:
        """Fills the cache with previews nobody waits for, in a task of its own: one process at a
        time, the next one started only while no `preview` is being answered (each costs seconds
        of a core, and started all at once they held every slot while the reader's own preview
        waited). The server's end cancels it."""
        self._on_this_loop()
        self._cold.update(dict.fromkeys(wanted))
        if self._cold and (self._warming is None or self._warming.done()):
            self._warming = asyncio.create_task(self._warm())

    async def _warm(self) -> None:
        assert self._quiet is not None
        while self._cold:
            await self._quiet.wait()
            scene, h_mm = next(iter(self._cold))
            del self._cold[scene, h_mm]
            await self._answer(scene, h_mm)

    async def _answer(self, scene: Path, h_mm: float | None) -> dict:
        try:
            key, h = self._key(scene, h_mm)
        except OSError:
            return self._with_url(_failed(say("scene_unreadable")), None)
        hit = self._read_cache(key)
        if hit is not None:
            return self._with_url(hit, self._out_rel(key))
        task = self._inflight.get(key)
        if task is None:
            task = asyncio.ensure_future(self._compute(scene, key, h))
            self._inflight[key] = task
            task.add_done_callback(lambda _t, k=key: self._inflight.pop(k, None))
        doc = await asyncio.shield(task)  # one caller going away does not stop the others'
        return self._with_url(doc, self._out_rel(key))


def _no_constant(name: str):
    raise ValueError(f"{name} is not finite")


def _kill_group(pid: int) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pid, signal.SIGKILL)
