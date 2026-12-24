"""Scene files (`schema: trabec.scene/1`) under every root's `problems/` and `build/`, with their
confirmation state, so the page can mark a scene not written by a human (an agent's, the problem
editor's) that no person has confirmed yet ("확인 필요"). Read-only: confirming stays a CLI
action (`trabec scene confirm <file> --by <name> --yes`), and the page only shows that command.

State per scene, as `trabec.problem.scene_confirm.confirmation_state` judges it:
- "not needed": written by a human (`provenance.author` is "human"; an agent's or the problem
  editor's scene needs a person's confirmation);
- "confirmed": its `confirmation.digest` equals the digest of its conditions now;
- "stale": it has a confirmation, but the digest no longer matches: the scene file or its shape
  file changed since. Who or what changed it is not known: a run that writes its own
  `reference.stl` over the scene's does it, too. `written_after` names the files written after the
  confirmation, by their file times, and `confirmation_says` repeats who confirmed and when;
- "unconfirmed": no confirmation;
- "unknown": the digest could not be computed here (a mesh file outside the root or too big, a
  document too large to canonicalise); shown as needing confirmation, never as confirmed.

A scene in the folder of a run that is over (`ended.run_over`, every copy of it) is the input of the
past: `of_ended_run`. Its state stays what it is and it keeps its command, but it does not wait
for a person: `pending` leaves it out and it is listed last.

The dashboard never imports trabec, so the digest is repeated here in plain Python;
tests/dashboard/test_scenes.py checks it equals the engine's on the samples and on edits. Files
with the same bytes in several roots (one sample in every worktree) are listed once, with the
other places.
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import UTC, date, datetime
from fnmatch import fnmatch
from pathlib import Path

import yaml

from .ended import run_over
from .files import Guard, Refused, Root, inside
from .state import mtime_iso
from .walk import EDITOR_DIR, MAX_FILES_VISITED, build_files

SCHEMA = "trabec.scene/1"
# = trabec.problem.scene_schema.CONFIRMED_BLOCKS (the test keeps them equal)
CONFIRMED_BLOCKS = (
    "physics",
    "units",
    "geometry",
    "regions",
    "roles",
    "supports",
    "loads",
    "cases",
)
# = trabec.problem.scene_schema.CONFIRMED_IF_GIVEN: covered only when the scene has them
CONFIRMED_IF_GIVEN = ("inertia_relief", "reference")
SUFFIXES = (".yaml", ".yml")
MAX_SCENE_BYTES = 1024 * 1024  # a scene is a few kB
MAX_MESH_BYTES = 64 * 1024 * 1024
MAX_NODES = 200_000  # values canonicalised per scene (aliases could expand a small file)
CONFIRM_WRITE_S = 5  # a confirmation names its second and is written right after
MAX_SAID = 4000  # characters of `provenance.said` sent; a longer one says so (`said_cut`)


class _TooBig(Exception):
    pass


def _canonical(v: object, budget: list[int]) -> object:
    budget[0] -= 1
    if budget[0] < 0:
        raise _TooBig
    if v is None or isinstance(v, bool | str):
        return v
    if isinstance(v, int | float):
        return float(v)
    if isinstance(v, dict):
        return {str(k): _canonical(x, budget) for k, x in v.items()}
    if isinstance(v, list | tuple):
        return [_canonical(x, budget) for x in v]
    if isinstance(v, date):
        return v.isoformat()
    return str(v)


def _mesh_sha256(raw: dict, scene_dir: Path, root: Path, guard: Guard) -> str | None:
    """sha256 of a mesh source inside the scene's directory; None when there is none or the
    path leaves the directory (the engine refuses those). _TooBig when it cannot be read here."""
    geometry = raw.get("geometry")
    source = geometry.get("source") if isinstance(geometry, dict) else None
    if not (isinstance(source, dict) and source.get("kind") == "mesh"):
        return None
    rel = source.get("path")
    if not isinstance(rel, str) or not rel or Path(rel).is_absolute():
        return None
    base = scene_dir.resolve()
    path = (base / rel).resolve()
    if not (path.is_relative_to(base) and path.is_file()):
        return None
    try:
        guard.check(path, within=root)
        if path.stat().st_size > MAX_MESH_BYTES:
            raise _TooBig
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except (OSError, Refused) as err:
        raise _TooBig from err


def conditions_digest(raw: dict, scene_dir: Path, root: Path, guard: Guard) -> str | None:
    """The engine's `conditions_digest`, or None when it cannot be computed here."""
    budget = [MAX_NODES]
    try:
        conditions = {}
        for block in CONFIRMED_BLOCKS:
            value = raw.get(block)
            if block == "geometry" and isinstance(value, dict):
                value = {k: v for k, v in value.items() if k != "h_mm"}
            conditions[block] = _canonical(value, budget)
        for block in CONFIRMED_IF_GIVEN:
            if block in raw:
                conditions[block] = _canonical(raw[block], budget)
        payload: dict = {"schema": _canonical(raw.get("schema"), budget), "conditions": conditions}
        mesh = _mesh_sha256(raw, scene_dir, root, guard)
    except (_TooBig, RecursionError):
        return None
    if mesh is not None:
        payload["mesh_sha256"] = mesh
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def scene_state(raw: dict, scene_dir: Path, root: Path, guard: Guard) -> str:
    prov = raw.get("provenance")
    if isinstance(prov, dict) and prov.get("author") == "human":
        return "not needed"
    c = raw.get("confirmation")
    if not isinstance(c, dict):
        return "unconfirmed"
    digest = conditions_digest(raw, scene_dir, root, guard)
    if digest is None:
        return "unknown"
    return "confirmed" if c.get("digest") == digest else "stale"


def _moment(at: object) -> datetime | None:
    """A confirmation's `at` (text, or a time YAML has read already), or None without a zone."""
    try:
        t = at if isinstance(at, datetime) else datetime.fromisoformat(at)
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo is not None else None


def written_after(raw: dict, path: Path, at: object) -> list[dict]:
    """[{"file", "kind": "scene" | "shape" | "missing", "at"}]: the files the digest covers that
    were written after the confirmation `at`, by their file times, and a shape file that is gone."""
    source = raw["geometry"].get("source") if isinstance(raw.get("geometry"), dict) else None
    files = [(path, "scene")]
    if isinstance(source, dict) and source.get("kind") == "mesh":
        rel = source.get("path")
        base = path.parent.resolve()
        mesh = (base / rel).resolve() if isinstance(rel, str) and rel else None
        if mesh is not None and mesh.is_relative_to(base):
            files.append((mesh, "shape"))
    since, out = _moment(at), []
    for f, kind in files:
        try:
            t = f.stat().st_mtime
        except OSError:
            out.append({"file": f.name, "kind": "missing", "at": None})
            continue
        if since is not None and t > since.timestamp() + CONFIRM_WRITE_S:
            when = datetime.fromtimestamp(t, UTC).isoformat()
            out.append({"file": f.name, "kind": kind, "at": when})
    return out


def _problems_files(root: Path, exclude_dirs: list[str]):
    base = root / "problems"
    if not base.is_dir():
        return
    visited = 0
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = sorted(d for d in dirnames if not any(fnmatch(d, p) for p in exclude_dirs))
        for name in sorted(filenames):
            visited += 1
            if visited > MAX_FILES_VISITED:
                return
            if name.lower().endswith(SUFFIXES):
                yield Path(dirpath) / name


def _str(v: object) -> str | None:
    return v if isinstance(v, str) else None


def collect_scenes(roots: list[Root], guard: Guard, exclude_dirs: list[str]) -> dict:
    """{"scenes": [...], "pending": n, "errors": [], "warnings": [...]}: every scene once, those
    that wait for a person first, the inputs of runs that are over last. `warnings`: one
    "<root>/<path>: <why>" for each file that may be a scene and could not be read."""
    by_bytes: dict[str, dict] = {}
    over: dict[Path, bool] = {}
    warnings: list[str] = []
    unread: dict[str, list[str]] = {}  # the same broken bytes in several roots are one file

    def left_out(key: str, where: str, why: str) -> None:
        unread.setdefault(key, [why]).append(where)

    for root in roots:
        built = build_files(
            root.path, lambda n: n.lower().endswith(SUFFIXES), exclude_dirs, (EDITOR_DIR,)
        )
        files = [*_problems_files(root.path, exclude_dirs), *built]
        for path in files:
            rel = path.relative_to(root.path).as_posix()
            try:
                inside(path, root.path)
                text = guard.read_text(path, MAX_SCENE_BYTES)
            except (Refused, FileNotFoundError):
                continue  # too big, a link out of the root, or gone since the walk
            except OSError as err:  # there, but closed to us: it may be a scene that waits
                why = f"파일을 열지 못했습니다({err.strerror or type(err).__name__})"
                left_out(f"{root.id}/{rel}", f"{root.id}/{rel}", why)
                continue
            if SCHEMA not in text:
                continue
            key = hashlib.sha256(text.encode("utf-8")).hexdigest()
            try:
                raw = yaml.safe_load(text)
            except (yaml.YAMLError, RecursionError, ValueError) as err:
                mark = getattr(err, "problem_mark", None)
                line = f"{mark.line + 1}번째 줄에서 " if mark else ""
                left_out(key, f"{root.id}/{rel}", f"{line}YAML 문법이 틀렸습니다")
                continue
            if not (isinstance(raw, dict) and raw.get("schema") == SCHEMA):
                continue
            place = {"root": root.id, "path": rel}
            folder, also = path.parent, []
            if folder not in over:
                over[folder] = run_over(folder, root, guard)
            if key in by_bytes:
                first = by_bytes[key]
                if over[folder] or not first["of_ended_run"]:
                    first["also_in"].append(place)
                    continue
                # a copy that still waits stands before the one a run has kept
                also = [{"root": first["root"], "path": first["path"]}, *first["also_in"]]
            state = scene_state(raw, path.parent, root.path, guard)
            prov = raw.get("provenance") if isinstance(raw.get("provenance"), dict) else {}
            conf = raw.get("confirmation") if isinstance(raw.get("confirmation"), dict) else {}
            assumed = prov.get("assumed")
            said = _str(prov.get("said"))
            needs = state in ("unconfirmed", "stale", "unknown")
            by_bytes[key] = {
                "name": _str(raw.get("name")) or path.stem,
                **place,
                "also_in": also,
                "author": _str(prov.get("author")),
                "state": state,
                "needs_confirmation": needs,
                "of_ended_run": over[folder],
                "confirmed_by": _str(conf.get("by")) if state == "confirmed" else None,
                "confirmed_at": str(conf["at"]) if state == "confirmed" and "at" in conf else None,
                "confirmation_says": {
                    "by": _str(conf.get("by")),
                    "at": t.isoformat() if (t := _moment(conf.get("at"))) else None,
                }
                if conf
                else None,
                "written_after": written_after(raw, path, conf.get("at")) if conf and needs else [],
                "said": said[:MAX_SAID] if said else None,
                "said_cut": len(said or "") > MAX_SAID,
                "assumed": len(assumed) if isinstance(assumed, list) else 0,
                "command": f"uv run trabec scene confirm {rel} --by <이름>" if needs else None,
                "modified_at": mtime_iso(path),
            }
    for why, first, *copies in unread.values():
        warnings.append(f"{first}: {why}" + (f", 사본 {len(copies)}곳" if copies else ""))
    waits = {k for k, s in by_bytes.items() if s["needs_confirmation"] and not s["of_ended_run"]}
    order = sorted(by_bytes, key=lambda k: (
        k not in waits, not by_bytes[k]["needs_confirmation"], by_bytes[k]["name"]))  # fmt: skip
    scenes, pending = [by_bytes[k] for k in order], len(waits)
    return {"scenes": scenes, "pending": pending, "errors": [], "warnings": warnings}
