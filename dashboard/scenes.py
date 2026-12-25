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
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path

from .ended import run_over
from .files import MAX_YAML_BYTES, Guard, Refused, Root, TooLarge, version
from .records import Lines, Unreadable, fit, read_yaml, reason_of, settled, shown
from .state import mtime_iso
from .walk import EDITOR_DIR, find_files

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
MAX_MESH_BYTES = 64 * 1024 * 1024
MAX_NODES = 200_000  # values canonicalised per scene (aliases could expand a small file)
# Characters of its names and texts, all together: without aliases never more than the file has.
MAX_TEXT = MAX_YAML_BYTES
CONFIRM_WRITE_S = 5  # a confirmation names its second and is written right after
MAX_SAID = 4000  # characters of `provenance.said` sent; a longer one says so (`said_cut`)
# = trabec.agent.draft.ENGINE (the test keeps them equal): starts each line of `assumed` that the
# engine wrote itself (the grid, the sizes of the regions, warnings), beside what the agent assumed
ENGINE = "[engine] "
ENGINE_WARNING = ENGINE + "warning: "  # = trabec.agent.edit.WARNING
MAX_ASSUMED = 40  # the agent's lines sent per scene; `assumed` counts all of them
MAX_ASSUMED_LINE = 600  # characters of one; a longer one is shortened between two words


class _TooBig(Exception):
    pass


def _charged(text: str, budget: list[int]) -> str:
    budget[1] -= len(text)
    if budget[1] < 0:
        raise _TooBig
    return text


def _canonical(v: object, budget: list[int]) -> object:
    """`budget`: the values and the characters still allowed (MAX_NODES, MAX_TEXT)."""
    budget[0] -= 1
    if budget[0] < 0:
        raise _TooBig
    if v is None or isinstance(v, bool):
        return v
    if isinstance(v, str):
        return _charged(v, budget)
    if isinstance(v, int | float):
        return float(v)
    if isinstance(v, dict):
        return {_charged(str(k), budget): _canonical(x, budget) for k, x in v.items()}
    if isinstance(v, list | tuple):
        return [_canonical(x, budget) for x in v]
    if isinstance(v, date):
        return v.isoformat()
    return _charged(str(v), budget)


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
    budget = [MAX_NODES, MAX_TEXT]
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
    author = prov.get("author") if isinstance(prov, dict) else None
    return _judged(
        author, raw.get("confirmation"), lambda: conditions_digest(raw, scene_dir, root, guard)
    )


def _judged(author: object, confirmation: object, digest: Callable[[], str | None]) -> str:
    if author == "human":
        return "not needed"
    if not isinstance(confirmation, dict):
        return "unconfirmed"
    now = digest()
    if now is None:
        return "unknown"
    return "confirmed" if confirmation.get("digest") == now else "stale"


def _moment(at: object) -> datetime | None:
    """A confirmation's `at` (text, or a time YAML has read already), or None without a zone."""
    try:
        t = at if isinstance(at, datetime) else datetime.fromisoformat(at)
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo is not None else None


def written_after(shape: str | None, path: Path, at: object) -> list[dict]:
    """[{"file", "kind": "scene" | "shape" | "missing", "at"}]: the files the digest covers that
    were written after the confirmation `at`, by their file times, and a shape file that is gone.
    `shape`: the path of the scene's mesh."""
    files = [(path, "scene")]
    if shape is not None:
        base = path.parent.resolve()
        mesh = (base / shape).resolve()
        if mesh.is_relative_to(base):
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


def _as_text(v: object) -> str | None:
    """A line of `assumed` as it stands in the file: YAML reads `- wall: 3 mm` as a mapping (and
    `!!pairs` as tuples). None for what is no line (nested deeper, where aliases could make a small
    file large)."""
    if not isinstance(v, dict | list | tuple):
        return str(v).strip()
    parts = [(f"{k}: ", x) for k, x in v.items()] if isinstance(v, dict) else [("", x) for x in v]
    if len(parts) > 20 or any(isinstance(x, dict | list | tuple) for _, x in parts):
        return None
    return ", ".join(f"{k}{x}" for k, x in parts)


def _shortened(line: str) -> str | None:
    """The beginning of a line that is too long, with "…": it ends between two words of which
    neither has a digit, so no number, unit or size is parted. None without such a place."""
    words = re.finditer(r"\S+", line[: MAX_ASSUMED_LINE + 1])
    ends, last = None, None
    for w in words:
        if last and not re.search(r"\d", last.group() + w.group()):
            ends = last.end()
        last = w
    return line[:ends] + " …" if ends else None


def assumed_lines(assumed: object) -> dict:
    """What `provenance.assumed` holds, by who wrote it: `assumed` counts the agent's lines,
    `assumed_lines` are the first of them, `assumed_cut` says how many of these are shortened, and
    `engine_notes` counts the engine's, `engine_warnings` of which are warnings."""
    every = [
        a for a in (assumed if isinstance(assumed, list) else [assumed]) if a not in (None, "")
    ]
    own = [a for a in every if not (isinstance(a, str) and a.startswith(ENGINE))]
    warned = sum(isinstance(a, str) and a.startswith(ENGINE_WARNING) for a in every)
    lines, cut = [], 0
    for line in map(_as_text, own[:MAX_ASSUMED]):
        whole = line is None or len(line) <= MAX_ASSUMED_LINE
        line = line if whole else _shortened(line)
        if line is None:
            continue  # counted, not sent: the page says that it is not all
        cut += not whole
        lines.append(shown(line))
    return {"assumed": len(own), "assumed_lines": lines, "assumed_cut": cut,
            "engine_notes": len(every) - len(own), "engine_warnings": warned}  # fmt: skip


def _str(v: object) -> str | None:
    return shown(v) if isinstance(v, str) else None


@dataclass(frozen=True)
class _Scene:
    """What is kept of a scene file: `key` names its bytes, `wrong` says why it is no YAML."""

    key: str
    wrong: str | None = None
    name: str | None = None
    author: str | None = None
    said: str | None = None
    assumed: dict = field(default_factory=lambda: assumed_lines(None))
    confirmation: dict | None = None  # its digest, by and at
    shape: str | None = None  # the path of its mesh, on which its digest depends as well


def _read_scene(text: str) -> _Scene | None:
    """None for a file that is no scene."""
    if SCHEMA not in text:
        return None
    key = hashlib.sha256(text.encode("utf-8")).hexdigest()
    try:
        raw = read_yaml(text)
    except Unreadable as err:
        return _Scene(key, wrong=str(err))
    if not (isinstance(raw, dict) and raw.get("schema") == SCHEMA):
        return None
    prov = raw.get("provenance") if isinstance(raw.get("provenance"), dict) else {}
    conf = raw.get("confirmation") if isinstance(raw.get("confirmation"), dict) else None
    geometry = raw.get("geometry") if isinstance(raw.get("geometry"), dict) else {}
    source = geometry.get("source") if isinstance(geometry.get("source"), dict) else {}
    shape = source.get("path") if source.get("kind") == "mesh" else None
    return _Scene(
        key,
        name=_str(raw.get("name")),
        author=_str(prov.get("author")),
        said=_str(prov.get("said")),
        assumed=assumed_lines(prov.get("assumed")),
        confirmation={k: conf[k] for k in ("digest", "by", "at") if k in conf}
        if conf is not None
        else None,
        shape=shape if isinstance(shape, str) and shape else None,
    )


def _digest_now(scene: _Scene, real: Path, root: Root, guard: Guard) -> str | None:
    """`conditions_digest` of a scene file, kept under the versions of the file and of its mesh
    (None: no mesh there), so both are read again only when one of them has changed."""
    stats = [real.stat()]
    if scene.shape is not None:
        try:
            stats.append((real.parent / scene.shape).stat())
        except OSError:
            stats.append(None)

    def digest() -> str | None:
        raw = read_yaml(guard.read_text(real, MAX_YAML_BYTES))
        return conditions_digest(raw, real.parent, root.path, guard)

    of = tuple(version(st) if st else None for st in stats)
    key = ("digest", str(real), of, MAX_MESH_BYTES)
    return guard.kept.get(key, digest, all(settled(st) for st in stats if st))


def _speaks_of_a_scene(real: Path, guard: Guard) -> bool:
    """Whether a file too large to read may be a scene: its beginning names the schema."""
    st = real.stat()

    def look() -> bool:
        with real.open("rb") as f:
            return SCHEMA.encode() in f.read(65536)

    return guard.kept.get(("scene's head", str(real), version(st)), look, settled(st))


def collect_scenes(roots: list[Root], guard: Guard, exclude_dirs: list[str]) -> dict:
    """{"scenes": [...], "pending": n, "errors": [], "warnings": [...]}: every scene once, those
    that wait for a person first, the inputs of runs that are over last. `warnings`: one
    "<root>/<path>: <why>" for each file that may be a scene and could not be read, and for each
    folder that could not be looked into."""
    with guard.kept.scan("scenes"):
        return _collect(roots, guard, exclude_dirs)


def _collect(roots: list[Root], guard: Guard, exclude_dirs: list[str]) -> dict:
    by_bytes: dict[str, dict] = {}
    over: dict[Path, bool] = {}
    lines = Lines()
    unread: dict[str, list[str]] = {}  # the same broken bytes in several roots are one file
    keep = lambda name: name.lower().endswith(SUFFIXES)  # noqa: E731

    def one(root: Root, path: Path, real: Path, rel: str) -> None:
        where = f"{root.id}/{rel}"
        try:
            scene = guard.made(real, "scene", _read_scene, MAX_YAML_BYTES)
        except TooLarge as err:
            if _speaks_of_a_scene(real, guard):
                lines.add(where, str(err))
            return
        if scene is None or lines.misnamed(where):
            return
        if scene.wrong is not None:
            unread.setdefault(scene.key, [scene.wrong]).append(where)
            return
        place = {"root": root.id, "path": rel}
        key, folder, also = scene.key, path.parent, []
        if folder not in over:
            over[folder] = run_over(folder, root, guard)
        if key in by_bytes:
            first = by_bytes[key]
            if over[folder] or not first["of_ended_run"]:
                first["also_in"].append(place)
                return
            # a copy that still waits stands before the one a run has kept
            also = [{"root": first["root"], "path": first["path"]}, *first["also_in"]]
        conf, said = scene.confirmation or {}, scene.said
        at = conf.get("at")  # only a text or a time is written out: aliases could expand a list
        state = _judged(
            scene.author, scene.confirmation, lambda: _digest_now(scene, real, root, guard)
        )
        needs = state in ("unconfirmed", "stale", "unknown")
        by_bytes[key] = {
            "name": scene.name or path.stem,
            **place,
            "also_in": also,
            "author": scene.author,
            "state": state,
            "needs_confirmation": needs,
            "of_ended_run": over[folder],
            "confirmed_by": _str(conf.get("by")) if state == "confirmed" else None,
            "confirmed_at": shown(str(at))
            if state == "confirmed" and isinstance(at, str | date)
            else None,
            "confirmation_says": {
                "by": _str(conf.get("by")),
                "at": t.isoformat() if (t := _moment(at)) else None,
            }
            if scene.confirmation
            else None,
            "written_after": written_after(scene.shape, path, at)
            if scene.confirmation and needs
            else [],
            "said": said[:MAX_SAID] if said else None,
            "said_cut": len(said or "") > MAX_SAID,
            **scene.assumed,
            "command": f"uv run trabec scene confirm {rel} --by <이름>" if needs else None,
            "modified_at": mtime_iso(path),
        }

    for root in roots:
        for top, skip in (("problems", ()), ("build", (EDITOR_DIR,))):
            for f in find_files(root, keep, exclude_dirs, lines, skip, top):
                where = f"{root.id}/{f.rel}"
                try:
                    one(root, f.path, f.inside(root), f.rel)
                except (Refused, FileNotFoundError):
                    continue  # a link out of the root, or gone since the folder was read
                except OSError as err:  # there, but closed to us: it may be a scene that waits
                    lines.add(
                        where, f"파일을 열지 못했습니다({err.strerror or type(err).__name__})"
                    )
                except Exception as err:  # one bad scene is one line
                    lines.add(where, reason_of(err))
    for wrong, first, *copies in unread.values():
        lines.add(first, wrong + (f", 사본 {len(copies)}곳" if copies else ""))
    waits = {k for k, s in by_bytes.items() if s["needs_confirmation"] and not s["of_ended_run"]}
    order = sorted(by_bytes, key=lambda k: (
        k not in waits, not by_bytes[k]["needs_confirmation"], by_bytes[k]["name"]))  # fmt: skip
    body = {"scenes": [by_bytes[k] for k in order], "pending": len(waits), "errors": [],
            "warnings": lines.out}  # fmt: skip
    return fit(body, {"scenes": lambda s: f"{s['root']}/{s['path']}"}, "warnings")
