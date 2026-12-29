"""Confirming a studio run: a person reads the conditions and confirms, and the run gets a
frozen, confirmed copy of the scene.

`Confirmer.ask` shows what `trabec scene confirm <file> --by studio` prints (without `--yes` it
only prints) for the latest revision of a draft with a passing preview at the run's h, and gives a
token that holds the file's sha256, the conditions' digest and the run settings. The engine reads
a temporary copy of the revision at the run's h, so the cells and nodes it counts are the run's;
h is not covered by the digest, which stays the revision's. `accept` spends
the token on its first use, whatever comes of it, reads the revision again and refuses it if
anything changed. Then it writes `scene.yaml`: the revision's bytes plus the block
`{by, at, digest, via: studio}` in the engine's own text form. The copy is read back and removed
unless it is the revision plus that block with the same digest. The draft never changes.

The block records that a person read the conditions; it proves nothing. Agents never confirm here.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import os
import secrets
import shutil
import signal
import tempfile
import threading
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import yaml

from ..editor.drafts import DraftStore, NotFound
from ..editor.form import dump_scene
from ..editor.preview import Previewer
from ..editor.words import Said, say
from ..files import Guard
from ..scenes import conditions_digest
from .parts import MESH

TOKEN_TTL_S = 600
MAX_TOKENS = 32
MAX_NAME = 80
# who confirmed, in the engine's record: the page asks for the name of the run, not of the person
BY = "the person at this computer"
SUMMARY_TIMEOUT_S = 60.0
SUMMARIES = Path("build/studio/confirm")
# = trabec.problem.scene_confirm.MARKER (the test keeps it)
MARKER = "# confirmed by a person with `trabec scene confirm`; editing the conditions voids it"
DIGEST_LINE = "digest of these conditions: "
# lines left out of the summary: the command with --yes, and a file that is deleted again
LEFT_OUT = ("not confirmed. If these conditions are right: ", "scene.json for the viewer: ")
# the settings are checked before a preview is looked for: a zero box is one cell at every h
_NO_CELLS = [[0.0, 0.0, 0.0], [0.0, 0.0, 0.0]]


class Refused(Exception):
    """A refused request: the HTTP status, the field it is about and the message."""

    def __init__(self, status: int, field: str, message: Said):
        super().__init__(f"{status} {field}: {message}")
        self.status, self.field, self.message = status, field, message


@dataclass(frozen=True)
class _Asked:
    """What a token stands for."""

    draft: str
    rev: int
    sha256: str
    digest: str
    run: dict
    expires: float


def confirmation_text(text: str, block: dict) -> str:
    """`text` (a scene without a confirmation) and `block` as the engine's `_with_block` writes
    it: the marker line, then one flow mapping of JSON strings."""
    if text and not text.endswith("\n"):
        text += "\n"
    flow = ", ".join(f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in block.items())
    return f"{text}{MARKER}\nconfirmation: {{{flow}}}\n"


def run_title(title: object) -> str:
    """What the person calls the run, as one line; "" for none. Refused are control characters and
    marks that reorder text (Unicode's C* categories, Zl and Zp)."""
    if title is None:
        return ""
    if not isinstance(title, str):
        raise Refused(422, "title", say("not_text"))
    title = title.strip()
    # joiners belong to emoji and to some scripts; the others here look like nothing at all
    if not title.strip("\u200c\u200d\u115f\u1160\u2800\u3164\uffa0 "):
        return ""
    if any((unicodedata.category(c)[0] == "C" and c not in "\u200c\u200d")
           or c in "\u2028\u2029" for c in title):  # fmt: skip
        raise Refused(422, "title", say("run_title_characters"))
    if len(title) > MAX_NAME:
        raise Refused(422, "title", say("run_title_too_long", limit=MAX_NAME))
    return title


def _copy_mesh(draft: Path, folder: Path) -> None:
    """The part a draft was opened from, if it was an STL, beside the copy of its scene."""
    if (draft / MESH).is_file():
        shutil.copyfile(draft / MESH, folder / MESH)


class Confirmer:
    def __init__(
        self,
        repo: Path,
        drafts: DraftStore,
        previewer: Previewer,
        engine: tuple[str, ...],
        now: Callable[[], float] = time.time,
        check_run: Callable[..., dict] | None = None,
    ):
        self.repo = Path(repo).resolve()
        self.drafts, self.previewer, self.engine = drafts, previewer, tuple(engine)
        self.now = now
        self._check_run = check_run
        self._guard = Guard()
        self._asked: dict[str, _Asked] = {}  # the oldest first
        self._lock = threading.Lock()  # guards _asked: a token is taken out once

    def _checked(self, run: dict, bounds_mm: list, own_h: float) -> dict:
        if self._check_run is None:
            from .scenes import check_run

            self._check_run = check_run
        return self._check_run(run, bounds_mm, own_h)

    def _read(self, path: Path) -> tuple[bytes, dict, str] | None:
        """(bytes, scene, digest) of a revision file, or None when it is not a scene that can be
        confirmed."""
        try:
            data = path.read_bytes()
            raw = yaml.safe_load(data.decode("utf-8"))
        except (OSError, ValueError, yaml.YAMLError):
            return None
        if not isinstance(raw, dict) or "confirmation" in raw:
            return None
        digest = conditions_digest(raw, path.parent, self.repo, self._guard)
        return None if digest is None else (data, raw, digest)

    def _is_latest(self, draft: str, rev: int) -> bool:
        try:
            self.drafts.revision_path(draft, rev + 1)
        except NotFound:
            return True
        return False

    # asking

    async def ask(self, draft: str, rev: int, run: dict) -> dict:
        """`{token, summary, digest, run, expires}` (`expires` in epoch seconds). NotFound for an
        unknown draft or revision, FormError for bad run settings, else Refused."""
        path = self.drafts.revision_path(draft, rev)
        if not self._is_latest(draft, rev):
            raise Refused(409, "rev", say("confirm_old_revision"))
        got = self._read(path)
        first = self._read(self.drafts.revision_path(draft, 1))
        if got is None or first is None:
            raise Refused(409, "", say("confirm_unusable"))
        data, raw, digest = got
        own_h = first[1]["geometry"]["h_mm"]  # the form shows no scene without it
        h = self._checked(run, _NO_CELLS, own_h)["h_mm"]
        preview = await self.previewer.ok_preview(path, h)
        if preview is None:
            raise Refused(409, "h_mm", say("confirm_needs_preview", h=f"{h:g}"))
        run = self._checked(run, preview["grid"]["bounds_mm"], own_h)
        summary = await self._summary(raw, path, run["h_mm"], digest)
        token, expires = secrets.token_urlsafe(32), self.now() + TOKEN_TTL_S
        sha = hashlib.sha256(data).hexdigest()
        with self._lock:
            self._asked[token] = _Asked(draft, rev, sha, digest, dict(run), expires)
            while len(self._asked) > MAX_TOKENS:
                del self._asked[next(iter(self._asked))]
        return {"token": token, "summary": summary, "digest": digest, "run": run,
                "expires": expires}  # fmt: skip

    async def _summary(self, raw: dict, path: Path, h_mm: float, digest: str) -> str:
        """What the engine prints of the scene `raw` at `h_mm`, once its digest is `digest`. It
        reads a copy of `path` in a temporary folder, which is gone afterwards."""
        name = path.name
        copy = {**raw, "geometry": {**raw["geometry"], "h_mm": h_mm}}
        folder = None
        try:
            try:
                (self.repo / SUMMARIES).mkdir(parents=True, exist_ok=True)
                folder = Path(tempfile.mkdtemp(dir=self.repo / SUMMARIES))
                text = dump_scene(copy, "the conditions at the run's h, for the summary")
                (folder / name).write_text(text, encoding="utf-8")
                _copy_mesh(path.parent, folder)
            except OSError:
                raise Refused(500, "", say("confirm_not_started")) from None
            rel = (folder / name).relative_to(self.repo).as_posix()
            lines = await self._printed(rel)
        finally:
            if folder is not None:
                shutil.rmtree(folder, ignore_errors=True)
        # the engine escapes what a scene says, so no text of the file can be a line like this
        if [x for x in lines if x.startswith(DIGEST_LINE)] != [DIGEST_LINE + digest]:
            raise Refused(409, "digest", say("confirm_digest_differs"))
        lines[0] = lines[0].replace(f" ({rel})", "")  # "scene <name> (<file>): ..."
        return "\n".join(x for x in lines if not x.startswith(LEFT_OUT))

    async def _printed(self, rel: str) -> list[str]:
        """The lines `scene confirm` prints of the file `rel`; it writes beside that file."""
        out = Path(rel).parent.as_posix()
        args = [*self.engine, "scene", "confirm", rel, "--by", "studio", "--out", out]
        try:
            proc = await asyncio.create_subprocess_exec(
                *args,
                cwd=self.repo,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                start_new_session=True,  # its own process group: all of it can be stopped
            )
        except OSError:
            raise Refused(500, "", say("confirm_not_started")) from None
        try:
            stdout, _ = await asyncio.wait_for(proc.communicate(), SUMMARY_TIMEOUT_S)
        except BaseException as err:  # too slow, or the server is stopping
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(proc.pid, signal.SIGKILL)
            await proc.wait()
            if isinstance(err, TimeoutError):
                said = say("confirm_timeout", seconds=f"{SUMMARY_TIMEOUT_S:g}")
                raise Refused(500, "", said) from None
            raise
        if proc.returncode != 0:
            raise Refused(500, "", say("confirm_engine_failed", exit_code=proc.returncode))
        return stdout.decode("utf-8", errors="replace").splitlines()

    # accepting

    def accept(self, token: str, folder: Path) -> dict:
        """Write the confirmed copy into `folder`, which exists and is empty; `{scene, digest,
        run, by}`, `scene` relative to the repo. Refused leaves no file there, and the token is
        spent by any outcome."""
        with self._lock:
            asked = self._asked.pop(token, None) if isinstance(token, str) else None
        if asked is None or self.now() >= asked.expires:
            raise Refused(409, "token", say("confirm_expired"))
        try:
            path = self.drafts.revision_path(asked.draft, asked.rev)
        except NotFound:
            raise Refused(409, "rev", say("confirm_changed")) from None
        got = self._read(path)
        if (
            got is None
            or hashlib.sha256(got[0]).hexdigest() != asked.sha256
            or got[2] != asked.digest
            or not self._is_latest(asked.draft, asked.rev)
        ):
            raise Refused(409, "rev", say("confirm_changed"))
        data, raw, digest = got
        at = datetime.fromtimestamp(self.now(), UTC).isoformat(timespec="seconds")
        block = {"by": BY, "at": at, "digest": digest, "via": "studio"}
        scene = Path(folder).resolve() / "scene.yaml"
        rel = scene.relative_to(self.repo).as_posix()
        self._freeze(scene, confirmation_text(data.decode("utf-8"), block), raw, block, path.parent)
        return {"scene": rel, "digest": digest, "run": asked.run, "by": BY}

    def _freeze(self, scene: Path, text: str, raw: dict, block: dict, draft: Path) -> None:
        """Write the copy, with the mesh of the `draft` if it has one, and read it back: `raw`
        plus `block`, the same digest, or no file."""
        failed = Refused(500, "", say("confirm_copy_failed"))
        try:
            f = scene.open("xb")
        except OSError:  # no folder, or a copy that is not ours to remove
            raise failed from None
        try:
            with f:
                f.write(text.encode("utf-8"))
            _copy_mesh(draft, scene.parent)
            back = yaml.safe_load(scene.read_bytes().decode("utf-8"))
            if (
                back != {**raw, "confirmation": block}
                or conditions_digest(back, scene.parent, self.repo, self._guard) != block["digest"]
            ):
                raise failed
            scene.chmod(0o444)
        except BaseException as err:
            scene.unlink(missing_ok=True)
            (scene.parent / MESH).unlink(missing_ok=True)
            if isinstance(err, OSError | ValueError | yaml.YAMLError):
                raise failed from None
            raise
