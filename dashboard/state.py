"""The controller's `state.json`: schema, validation and the collector.

The SDD controller writes this file; it is the source for progress, lanes and pending owner
decisions (parsing the ledger's prose would be fragile). Schema `trabec-dashboard-state/1`:

    {
      "schema": "trabec-dashboard-state/1",
      "updated_at": "<ISO 8601>",
      "overall": {"percent": 0-100 | null, "estimate": bool?, "note": str?},
      "phases": [{"id": str, "name": str, "percent": 0-100 | null, "estimate": bool?,
                  "note": str?}],
      "lanes": [{"id": str, "name": str, "summary": str, "status": STATUS,
                 "updated_at": "<ISO 8601>", "next": str, "phase": str?, "worktree": str?,
                 "branch": str?, "pr": int?}],
      "decisions_pending": [{"id": str, "title": str, "detail": str?, "options": [str]?,
                             "since": "<ISO 8601>"?, "link": "http(s)://..."?}]
    }

Percentages are the controller's judgement, so `estimate` defaults to true; set it to false only
for a measured share. A missing or null percent stays null. Times need the extended ISO 8601
form with an explicit offset (`2026-12-21T01:00:00+00:00`); a naive time would be read in the
browser's zone. A decision's `link` (the PR, report or figure to look at) must be an absolute
http(s) URL, so the page can never be handed a `javascript:` link.

Validation degrades per item: a bad phase or lane is dropped and named in `warnings` (the page
lists it under 주의), and the rest is still shown. A decision waits for the owner, so it is kept
with what it has: a bad or missing field becomes null (an id is made up from its place), and only
one that is not an object is dropped. Only a document that cannot be read
as this schema at all (not an object, another schema, a section that is not a list) yields no
data and the list of `errors`. A value is never guessed: a bad overall percent or `updated_at`
becomes null and a warning.

A file that is not there is told apart from one that cannot be read: `missing` is true while no
file has been seen at the path. Nothing in this repository writes it by itself; the agent that
leads the work does (`dashboard/state.example.json` shows the form). A file that this process has
read before and that is gone now is no "not yet": `missing` stays false.
"""

from __future__ import annotations

import json
import os
import re
from datetime import UTC, datetime
from pathlib import Path

from .files import Guard, Refused
from .records import MAX_DEPTH, Unreadable, fit, too_deep

SCHEMA = "trabec-dashboard-state/1"
# 진행 / 검토 / 수정 / 머지 대기 / 대기 / 완료 / 막힘
LANE_STATUSES = ("in_progress", "review", "fixing", "waiting_merge", "queued", "done", "blocked")
_EXTENDED = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}")


def _iso(v) -> bool:
    """An ISO 8601 date-time in the extended form with an explicit offset."""
    if not isinstance(v, str) or not _EXTENDED.match(v):
        return False
    try:
        return datetime.fromisoformat(v).tzinfo is not None
    except ValueError:
        return False


def _percent(obj: dict, where: str, errors: list[str]) -> dict:
    p = obj.get("percent")
    if p is not None and (
        isinstance(p, bool) or not isinstance(p, int | float) or not 0 <= p <= 100
    ):
        errors.append(f"{where}.percent must be a number in 0..100 or null, got {p!r}")
    est = obj.get("estimate", True)
    if not isinstance(est, bool):
        errors.append(f"{where}.estimate must be true or false")
    out = {"percent": p, "estimate": est if p is not None else False}
    if "note" in obj:
        out["note"] = obj["note"] if isinstance(obj["note"], str) else None
    return out


def _str(obj: dict, key: str, where: str, errors: list[str], required: bool = True):
    v = obj.get(key)
    if v is None and not required:
        return None
    if not isinstance(v, str) or (required and not v.strip()):
        errors.append(f"{where}.{key} must be a non-empty string")
    return v


def _phase(ph, w: str, errors: list[str]) -> dict:
    if not isinstance(ph, dict):
        errors.append(f"{w} must be an object")
        return {}
    name = _str(ph, "name", w, errors)
    return {"id": _str(ph, "id", w, errors), "name": name, **_percent(ph, w, errors)}


def _lane(ln, w: str, errors: list[str]) -> dict:
    if not isinstance(ln, dict):
        errors.append(f"{w} must be an object")
        return {}
    lane = {key: _str(ln, key, w, errors) for key in ("id", "name", "summary", "next")}
    status = ln.get("status")
    if status not in LANE_STATUSES:
        errors.append(f"{w}.status must be one of {', '.join(LANE_STATUSES)}, got {status!r}")
    if not _iso(ln.get("updated_at")):
        errors.append(f"{w}.updated_at must be an ISO 8601 time with an offset")
    lane.update(status=status, updated_at=ln.get("updated_at"))
    for key in ("phase", "worktree", "branch"):
        lane[key] = _str(ln, key, w, errors, required=False)
    pr = ln.get("pr")
    if pr is not None and (isinstance(pr, bool) or not isinstance(pr, int)):
        errors.append(f"{w}.pr must be an integer or null")
    lane["pr"] = pr
    return lane


def _decision(d, k: int, warnings: list[str]) -> dict | None:
    """Decision `k` of the list with what can be shown of it: a bad field is null and named in
    `warnings`. A link that is no http(s) URL never reaches the page. None: not an object."""
    w = f"decisions_pending[{k}]"
    if not isinstance(d, dict):
        warnings.append(f"{w} dropped: {w} must be an object")
        return None
    bad: list[str] = []

    def text(key: str, required: bool = False) -> str | None:
        n = len(bad)
        v = _str(d, key, w, bad, required=required)
        return v if len(bad) == n else None

    item = {"id": text("id", True) or f"#{k + 1}", "title": text("title", True)}
    item["detail"] = text("detail")
    opts = d.get("options", [])
    if not isinstance(opts, list) or not all(isinstance(o, str) for o in opts):
        bad.append(f"{w}.options must be a list of strings")
        opts = [o for o in opts if isinstance(o, str)] if isinstance(opts, list) else []
    item["options"] = opts
    since = d.get("since")
    if since is not None and not _iso(since):
        bad.append(f"{w}.since must be an ISO 8601 time with an offset")
        since = None
    item["since"] = since
    link = d.get("link")
    if link is not None and (
        not isinstance(link, str) or not link.startswith(("https://", "http://"))
    ):
        bad.append(f"{w}.link must be an http(s) URL or absent, got {link!r}")
        link = None
    item["link"] = link
    if bad:
        warnings.append(f"{w} kept in part: " + "; ".join(bad))
    return item


def _decisions(data: dict, errors: list[str], warnings: list[str]) -> list[dict]:
    raw = data.get("decisions_pending")
    if not isinstance(raw, list):
        errors.append("decisions_pending must be a list (empty when there is nothing to decide)")
        return []
    out, ids = [], set()
    for k, d in enumerate(raw):
        item = _decision(d, k, warnings)
        if item is None:
            continue
        if item["id"] in ids:  # two questions under one id are still two questions
            warnings.append(f"decisions_pending[{k}] kept in part: id {item['id']!r} is repeated")
            item["id"] = f"{item['id']} #{k + 1}"
        ids.add(item["id"])
        out.append(item)
    return out


def _items(data: dict, key: str, check, errors: list[str], warnings: list[str]) -> list[dict]:
    """The valid items of list `key`; a bad item is dropped and its problems become warnings."""
    raw = data.get(key)
    if not isinstance(raw, list):
        errors.append(f"{key} must be a list")
        return []
    out, ids = [], set()
    for k, item in enumerate(raw):
        problems: list[str] = []
        got = check(item, f"{key}[{k}]", problems)
        if not problems and got.get("id") in ids:
            problems.append(f"{key}[{k}].id {got['id']!r} is repeated")
        if problems:
            warnings.append(f"{key}[{k}] dropped: " + "; ".join(problems))
            continue
        ids.add(got["id"])
        out.append(got)
    return out


def validate(data) -> tuple[dict | None, list[str], list[str]]:
    """(normalised state, errors, warnings). errors -> no data; warnings name dropped items."""
    errors: list[str] = []
    warnings: list[str] = []
    if not isinstance(data, dict):
        return None, ["state must be a JSON object"], []
    if data.get("schema") != SCHEMA:
        errors.append(f"schema must be {SCHEMA!r}, got {data.get('schema')!r}")
    updated_at = data.get("updated_at")
    if not _iso(updated_at):
        warnings.append(f"updated_at must be an ISO 8601 time with an offset, got {updated_at!r}")
        updated_at = None
    overall = data.get("overall", {})
    if not isinstance(overall, dict):
        warnings.append("overall must be an object")
        overall = {}
    problems: list[str] = []
    out_overall = _percent(overall, "overall", problems)
    if problems:
        warnings += problems
        out_overall = {"percent": None, "estimate": False}
    phases = _items(data, "phases", _phase, errors, warnings)
    lanes = _items(data, "lanes", _lane, errors, warnings)
    decisions = _decisions(data, errors, warnings)
    if errors:
        return None, errors, warnings
    return (
        {
            "updated_at": updated_at,
            "overall": out_overall,
            "phases": phases,
            "lanes": lanes,
            "decisions_pending": decisions,
        },
        [],
        warnings,
    )


def mtime_iso(path: Path) -> str:
    return datetime.fromtimestamp(os.stat(path).st_mtime, UTC).isoformat()


_SEEN: set[Path] = set()  # state files this process has found before


def collect_state(path: Path, guard: Guard) -> dict:
    """{ok, missing, source, file_mtime, errors, warnings, data}; data is None when the file is
    missing or cannot be read as the schema; `missing`: no file has been there yet; `warnings`
    name items that were dropped or kept in part."""
    out = {"ok": False, "missing": False, "source": str(path), "file_mtime": None}
    out.update(errors=[], warnings=[], data=None)

    def read(text: str) -> tuple:
        # with its NaN: `validate` says of each value what is wrong with it
        try:
            doc = json.loads(text)
        except (ValueError, RecursionError) as err:
            raise Unreadable(str(err)) from None
        if too_deep(doc):
            raise Unreadable(f"nested deeper than {MAX_DEPTH} levels")
        return validate(doc)

    try:
        with guard.kept.scan("state"):
            out["file_mtime"] = mtime_iso(path)
            _SEEN.add(path)
            data, errors, warnings = guard.made(guard.check(path), "state", read)
    except FileNotFoundError:
        out["missing"] = path not in _SEEN
        gone = "" if out["missing"] else " any more"
        out["errors"] = [f"state file not found{gone}: {path}"]
        return out
    except (OSError, ValueError, Refused) as err:
        out["errors"] = [f"state file unreadable: {err}"]
        return out
    out.update(ok=data is not None, errors=errors, warnings=warnings, data=data)
    return fit(out, {}, "warnings")


def load_example() -> dict:
    """The committed example (dashboard/state.example.json), parsed."""
    return json.loads((Path(__file__).parent / "state.example.json").read_text())
