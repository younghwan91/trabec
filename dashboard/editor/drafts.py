"""The editor's drafts: a start scene (a template in `problems/scenes/`) and its revisions.

On disk, under the editor's repo (`editor.repo`):

    build/editor/drafts/<id>/meta.json      {template, template_sha256, created_at, login},
                                            for the studio opened, start_h_mm (`create_from`)
    build/editor/drafts/<id>/r<n>.yaml      revision n, written once and never changed
    build/editor/drafts/<id>/r<n>.json      {changes} of revision n against the start

A draft id is `d<UTC yyyymmddThhmmss>-<6 hex>`, a revision number 1-9999; the routes accept
nothing else, and a template is named only by its file stem, so the client never names a path.
r1 is the start as the editor writes it (`apply_form(start, form_from_scene(start))`: the same
conditions, `provenance.author: editor`, no confirmation). Every later revision is
`apply_form(r1, form)`: the form always applies to the start, never on top of the last revision,
and r1 is the start (a template edited later does not move a draft). A revision file is claimed
by a hard link of a fully written temporary file (`os.link` fails if the name exists, like
`O_EXCL`, and no reader sees a half-written file), then made read-only; a revision on a
`base_rev` that is not the latest is a `Conflict` (409). Creating draft `max_drafts + 1` removes
the oldest draft's folder.

Known limit: supports have no ids in the form and are matched by index (form.py), so deleting a
support that is not the last reads as "changed + removed" in the changes list.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import tempfile
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import yaml

from . import form as _form
from .form import (
    FormError,
    dump_scene,
    locked_conditions,
    void_allowed,
)
from .words import say

DRAFT_ID = re.compile(r"^d\d{8}T\d{6}-[0-9a-f]{6}$")
REV = re.compile(r"^[1-9]\d{0,3}$")
MAX_REV = 9999
TEMPLATE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
MAX_TEMPLATE_BYTES = 256 * 1024  # a sample scene is a few kB
DRAFTS = Path("build/editor/drafts")
TEMPLATES = Path("problems/scenes")


class Conflict(Exception):
    """A revision on a `base_rev` that is not the latest (409); `latest` is the latest rev."""

    def __init__(self, latest: int):
        super().__init__(f"the latest revision is {latest}")
        self.latest = latest


class NotFound(Exception):
    """No such draft or revision (404)."""


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, UTC).isoformat()


def _is_mesh(raw: dict) -> bool:
    geometry = raw.get("geometry")
    source = geometry.get("source") if isinstance(geometry, dict) else None
    return isinstance(source, dict) and source.get("kind") == "mesh"


def _write_once(path: Path, data: bytes) -> None:
    """Create `path` with `data`, read-only; FileExistsError if it exists (never overwritten)."""
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o444)
        os.link(tmp, path)
    finally:
        os.unlink(tmp)


class DraftStore:
    def __init__(
        self,
        repo: Path,
        max_drafts: int = 50,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        drafts: Path = DRAFTS,
        model=_form,
    ):
        self.repo = Path(repo).resolve()
        self.base = self.repo / drafts
        self.max_drafts = max_drafts
        self.now = now
        self.model = model  # whose form it is: `form_from_scene` and `apply_form` (studio/parts.py)
        self._lock = threading.Lock()  # creating and pruning drafts, one at a time

    # templates

    def _read_template(self, path: Path) -> tuple[bytes, dict] | None:
        """(the template's bytes, its scene), or None when it is not one the editor can start
        from: not a plain file, too big, not a scene, a mesh, or a scene the form cannot show."""
        try:
            if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_TEMPLATE_BYTES:
                return None
            data = path.read_bytes()
            raw = yaml.safe_load(data.decode("utf-8"))
            if not (isinstance(raw, dict) and raw.get("schema") == "trabec.scene/1"):
                return None
            if _is_mesh(raw):  # a mesh path is relative to the scene; a draft lives elsewhere
                return None
            self.model.form_from_scene(raw)  # the form must be able to show it
        except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError,
                yaml.YAMLError):  # fmt: skip
            return None
        return data, raw

    def _template_paths(self) -> dict[str, Path]:
        base = self.repo / TEMPLATES
        if not base.is_dir():
            return {}
        return {p.stem: p for p in sorted(base.glob("*.yaml")) if TEMPLATE_ID.fullmatch(p.stem)}

    def templates(
        self, cells: Callable[[Path, float | None], int | None] = lambda path, h: None
    ) -> list[dict]:
        """`[{id, name, physics, author, h_mm, cells}]`, `cells` from `cells(path, h)` (the
        preview cache) or None."""
        out = []
        for tid, path in self._template_paths().items():
            got = self._read_template(path)
            if got is None:
                continue
            raw = got[1]
            h = raw.get("geometry", {}).get("h_mm")
            h = float(h) if isinstance(h, int | float) and not isinstance(h, bool) else None
            prov = raw.get("provenance") if isinstance(raw.get("provenance"), dict) else {}
            name = raw.get("name")
            out.append(
                {
                    "id": tid,
                    "name": name if isinstance(name, str) else tid,
                    "physics": raw["physics"][0],
                    "author": prov.get("author") if isinstance(prov.get("author"), str) else None,
                    "h_mm": h,
                    "cells": cells(path, h),
                }
            )
        return out

    # drafts

    def _dir(self, draft_id: object) -> Path:
        if not isinstance(draft_id, str) or not DRAFT_ID.fullmatch(draft_id):
            raise NotFound(draft_id)
        d = self.base / draft_id
        if d.is_symlink() or not (d / "meta.json").is_file():
            raise NotFound(draft_id)
        return d

    def _meta(self, d: Path) -> dict:
        return json.loads((d / "meta.json").read_text(encoding="utf-8"))

    def _revs(self, d: Path) -> list[int]:
        revs = []
        for p in d.glob("r*.yaml"):
            n = p.name[1:-5]
            if REV.fullmatch(n):
                revs.append(int(n))
        return sorted(revs)

    def _header(self, draft_id: str, rev: int, template: str, opened: bool) -> str:
        source = template if opened else f"{TEMPLATES.as_posix()}/{template}.yaml"
        return f"problem editor draft {draft_id} revision {rev}, from {source}"

    def _write_revision(
        self, d: Path, draft_id: str, rev: int, meta: dict, doc: dict, changes: list
    ) -> str:
        header = self._header(draft_id, rev, meta["template"], meta.get("opened", False))
        text = dump_scene(doc, header).encode("utf-8")
        _write_once(d / f"r{rev}.yaml", text)  # FileExistsError: someone took this number
        sha = _sha256(text)
        try:
            body = json.dumps({"rev": rev, "sha256": sha, "changes": changes}, ensure_ascii=False)
            _write_once(d / f"r{rev}.json", body.encode("utf-8"))
        except OSError:
            pass  # the changes are recomputed from the revision when the sidecar is missing
        return sha

    def create(self, template: str, login: str) -> dict:
        """A new draft from `template` (a file stem in problems/scenes/) with r1 written; the
        draft as `get` gives it. FormError("template") for a name that is not a template."""
        path = self._template_paths().get(template) if isinstance(template, str) else None
        if path is None:
            raise FormError("template", say("unknown_template"))
        got = self._read_template(path)
        if got is None:
            raise FormError("template", say("unusable_template"))
        return self.create_from(template, got[0], login, opened=False)

    def create_from(self, name: str, data: bytes, login: str, *, opened: bool = True,
                    start_h_mm: float | None = None,
                    beside: dict[str, bytes] | None = None) -> dict:  # fmt: skip
        """A new draft from `data`, the already checked UTF-8 bytes of a scene called `name`: an
        opened file, or with `opened=False` the template of that stem (`create`). `start_h_mm` is
        kept in its meta.json for the studio: the cell size to start at, when not the file's.
        `beside`: files the scene names (its mesh), written into the draft's folder first."""
        # YAML refuses control characters even in the header comment, UTF-8 a lone surrogate
        name = "".join(c for c in name if c.isprintable() or c.isspace())
        if not name.strip():
            name = "scene"
        raw = yaml.safe_load(data.decode("utf-8"))
        doc, changes = self.model.apply_form(raw, self.model.form_from_scene(raw))
        with self._lock:
            self.base.mkdir(parents=True, exist_ok=True)
            now = self.now()
            while True:
                draft_id = f"d{now.strftime('%Y%m%dT%H%M%S')}-{secrets.token_hex(3)}"
                d = self.base / draft_id
                try:
                    d.mkdir()
                    break
                except FileExistsError:
                    continue
            try:
                meta = {
                    "template": name,
                    "template_sha256": _sha256(data),
                    "created_at": now.isoformat(),
                    "login": login,
                }
                if opened:
                    meta["opened"] = True  # later revisions name the file, not a template
                if start_h_mm is not None:
                    meta["start_h_mm"] = start_h_mm
                for file, content in (beside or {}).items():
                    _write_once(d / file, content)
                self._write_revision(d, draft_id, 1, meta, doc, changes)
                _write_once(d / "meta.json", json.dumps(meta, ensure_ascii=False).encode("utf-8"))
            except BaseException:  # no half-written draft stays
                shutil.rmtree(d, ignore_errors=True)
                raise
            self._prune(keep=draft_id)
        try:
            return self.get(draft_id)
        except BaseException:  # nobody learns its id: it must not stay
            shutil.rmtree(d, ignore_errors=True)
            raise

    def _prune(self, keep: str) -> None:
        """Remove the oldest drafts until at most `max_drafts` are left (never `keep`)."""
        drafts = []
        for d in self.base.iterdir():
            if d.is_symlink() or not d.is_dir() or not DRAFT_ID.fullmatch(d.name):
                continue
            try:
                created = self._meta(d)["created_at"]
            except (OSError, ValueError, KeyError, TypeError):
                created = ""  # a broken draft goes first
            drafts.append((str(created), d.name, d))
        drafts.sort()
        excess = len(drafts) - self.max_drafts
        for _, name, d in drafts:
            if excess <= 0:
                break
            if name == keep:
                continue
            shutil.rmtree(d)  # read-only files go too: unlinking needs only the folder's write
            excess -= 1

    def revision_path(self, draft_id: str, rev: int) -> Path:
        d = self._dir(draft_id)
        if isinstance(rev, bool) or not isinstance(rev, int) or not 1 <= rev <= MAX_REV:
            raise NotFound(rev)
        p = d / f"r{rev}.yaml"
        if not p.is_file():
            raise NotFound(rev)
        return p

    def _start(self, d: Path) -> dict:
        return yaml.safe_load((d / "r1.yaml").read_text(encoding="utf-8"))

    def _changes(self, d: Path, rev: int, start: dict, raw: dict) -> list[dict]:
        try:
            return json.loads((d / f"r{rev}.json").read_text(encoding="utf-8"))["changes"]
        except (OSError, ValueError, KeyError, TypeError):
            return self.model.apply_form(start, self.model.form_from_scene(raw))[1]

    def changes(self, draft_id: str, rev: int) -> list[dict]:
        """`[{field, what}]` of revision `rev` against the start; NotFound as `revision_path`."""
        path = self.revision_path(draft_id, rev)
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        return self._changes(path.parent, rev, self._start(path.parent), raw)

    def get(self, draft_id: str) -> dict:
        """`{id, template, revisions: [{rev, sha256, created_at}], form, changes, start_form,
        design_list, locked}`: the form and the changes (against the start) of the latest
        revision, the start's own form (r1's; the screen's [되돌리기] posts it), whether the start
        lists its design regions (only then may a region be `void`) and the conditions the form
        shows but cannot edit (`locked_conditions`, carried into every revision unchanged)."""
        d = self._dir(draft_id)
        meta = self._meta(d)
        revisions = []
        for n in self._revs(d):
            p = d / f"r{n}.yaml"
            revisions.append(
                {"rev": n, "sha256": _sha256(p.read_bytes()), "created_at": _iso(p.stat().st_mtime)}
            )
        if not revisions:
            raise NotFound(draft_id)
        latest = revisions[-1]["rev"]
        raw = yaml.safe_load((d / f"r{latest}.yaml").read_text(encoding="utf-8"))
        start = self._start(d)
        return {
            "id": draft_id,
            "template": meta["template"],
            "revisions": revisions,
            "form": self.model.form_from_scene(raw),
            "changes": self._changes(d, latest, start, raw),
            "start_form": self.model.form_from_scene(start),
            "design_list": void_allowed(start),
            "locked": locked_conditions(raw),
        }

    def add_revision(self, draft_id: str, base_rev: int, form: dict) -> dict:
        """`{rev, sha256, changes}` of the revision `apply_form(start, form)` written as
        `base_rev + 1`; Conflict when `base_rev` is not the latest, FormError for a bad form."""
        d = self._dir(draft_id)
        revs = self._revs(d)
        latest = revs[-1] if revs else 0
        if base_rev != latest:
            raise Conflict(latest)
        if latest >= MAX_REV:
            raise FormError("base_rev", say("too_many_revisions", limit=MAX_REV))
        doc, changes = self.model.apply_form(self._start(d), form)
        rev = latest + 1
        try:
            sha = self._write_revision(d, draft_id, rev, self._meta(d), doc, changes)
        except FileExistsError:
            raise Conflict(rev) from None
        return {"rev": rev, "sha256": sha, "changes": changes}
