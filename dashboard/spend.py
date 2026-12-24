"""Modal spend: every root's `build/modal/spend.jsonl`, de-duplicated by `out_dir`, against the
configured budget caps, next to the ledger's "Modal spend so far" header (the record).

Each phase row carries the ledger header's own figure for it (`ledger_usd`, `ledger_cap_usd`;
null when the header does not name the phase): the spend files of worktrees removed after merge
are gone, so a phase's records can fall short of the ledger, or be empty. A part of the header's
phase list that does not read as `name: x of y` is named in the ledger's `warnings`, never
dropped in silence.

`floor` is the spend so far by the rule the editor's budget (editor/budget.py) uses: the larger
of the ledger header plus the editor's spend lines the ledger body does not name yet
(`unrecorded`), and the de-duplicated spend files. Runs that only the editor's own spend log
(`editor_log`) still knows, their worktree gone or their spend an estimate, count on both sides
(`gone_sides`), each run once. The research page's headline shows it. The editor's total adds
only an estimate its queue holds and the log does not (a log write that failed). `total`,
`phases` and `entries` stay the spend files' own.

The runner appends one line per invocation; worktrees made from each other carry copies of the
same lines, so a line counts once per `out_dir` (a billed, non-estimate line wins over an
estimate of the same run; otherwise the first seen in root order). A line's phase is its own
`phase` field, else the first `[[spend.phase_rule]]` whose `match` fits `<root id>/<out_dir>`,
else null (counted as unassigned, never guessed). `phase_assumed` is true when that rule fits
everything (`match = "*"`): the page calls such a phase 미지정, the totals here still count it.
Totals are estimates when any line in them is.

The ledger header also says when it was written (`as_of`) and that it is made of the runner's
estimates (`estimate`), each null when it does not.

A Modal batch may have a cost in its own summary.json and no spend line (its worktree's file is
gone, or it ran before the runner wrote one). `unlisted_batches` names those, so that a cost the
run list shows is found on the spend page too; `batch_cost` reads either form of a summary, for
runs.py as well. They are kept out of `entries` and of every total: the ledger usually holds them
already, and the editor's budget counts by its own rule. `unpriced` names the batches whose files
hold no cost at all.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Container
from datetime import datetime
from fnmatch import fnmatch
from pathlib import Path

from .config import PhaseRule
from .files import Guard, Refused, Root
from .state import mtime_iso
from .walk import STAMP

NUM = r"\d+(?:\.\d+)?"
# "Modal spend so far: 4.40 USD of 10.00 (P0: 3.24 of ~3.30; P1: 1.13 of 5.00; ...)": a cap may
# be approximate ("~3.30": the number counts); the parenthesis names any phases, in any order.
# A phase part may carry a remark after its cap, in parentheses ("P0: 3.2 of ~3.3 (raised)").
LEDGER_HEADER = re.compile(
    rf"Modal spend so far:\s*(?P<usd>{NUM})\s*USD\s+of\s+~?(?P<cap>{NUM})(?P<open>\s*\()?"
)
LEDGER_PHASE = re.compile(
    rf"\s*(?P<name>[A-Za-z][\w-]*):\s*(?P<usd>{NUM})\s+of\s+~?(?P<cap>{NUM})(?![\d.])"
)
# After the phases: ", as of 2026-12-23 ~03:02 KST; ...; source: runner estimates ..."
LEDGER_AS_OF = re.compile(
    r"\bas of (?P<day>\d{4}-\d\d-\d\d)(?:\s+~?(?P<time>\d\d:\d\d)\s+(?P<zone>KST|UTC))?"
)
LEDGER_ESTIMATES = re.compile(r"\bsource:[^;.]*\bestimates\b")
ZONES = {"KST": "+09:00", "UTC": "+00:00"}
EDITOR_PREFIX = "editor-"
EDITOR_LOG = "editor-spend.jsonl"  # in the editor's state folder (editor.passkey_dir)


def recorded(out_dir: str, ledger_body: str) -> bool:
    """Whether the ledger names this run: `out_dir` as a whole token (bare, in backticks or a
    table cell, or a path component), never as a prefix or part of a longer name."""
    token = rf"(?<![\w.-]){re.escape(out_dir)}(?![\w-]|\.\w)"  # a sentence's final "." is fine
    return re.search(token, ledger_body) is not None


def _phase_parts(text: str) -> tuple[list[str], bool]:
    """The `;`-separated parts of the parenthesis that starts `text`, nested parentheses kept
    inside their part; and whether the parenthesis closes."""
    parts, depth, cur = [], 1, []
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                parts.append("".join(cur))
                return parts, True
        elif ch == ";" and depth == 1:
            parts.append("".join(cur))
            cur = []
            continue
        cur.append(ch)
    return [], False


def _phases(text: str, out: dict) -> None:
    parts, closed = _phase_parts(text)
    if not closed:
        out["warnings"].append("phase list: unclosed '(' after the total; no phase read")
        return
    for part in parts:
        m = LEDGER_PHASE.match(part)
        if not m:
            out["warnings"].append(f"phase list: part not read: {part.strip()!r}")
        elif m["name"] in out["phases"]:
            out["warnings"].append(f"phase list: {m['name']} named twice; the first counts")
        else:
            out["phases"][m["name"]] = {"usd": float(m["usd"]), "cap_usd": float(m["cap"])}


def _as_of(text: str) -> str | None:
    """The header's own time: ISO with its zone, a bare day, or None (not said, or no date)."""
    m = LEDGER_AS_OF.search(text)
    if not m:
        return None
    iso = f"{m['day']}T{m['time']}:00{ZONES[m['zone']]}" if m["time"] else m["day"]
    try:
        datetime.fromisoformat(iso)
    except ValueError:
        return None
    return iso


def batch_cost(summary: dict) -> dict:
    """{usd, estimate, phase, error} of a batch's summary.json. `usd_estimate` is the runner's
    estimate; the remote test runs write `usd` with its own `estimate` (an estimate unless it
    says false). usd None: no cost on record, or one that is no amount (`error` says which)."""
    phase = summary.get("phase")
    out = {"usd": None, "estimate": False, "phase": phase if isinstance(phase, str) else None,
           "error": None}  # fmt: skip
    key = next((k for k in ("usd_estimate", "usd") if summary.get(k) is not None), None)
    if key is None:
        return out
    usd = summary[key]
    if isinstance(usd, bool) or not isinstance(usd, int | float) or not 0 <= usd < math.inf:
        return {**out, "error": f"bad {key} {usd!r}"}
    billed = key == "usd" and summary.get("estimate") is False
    return {**out, "usd": float(usd), "estimate": not billed}


def _line(raw: str) -> dict:
    doc = json.loads(raw)
    if not isinstance(doc, dict):
        raise ValueError("not an object")
    usd = doc.get("usd")
    if isinstance(usd, bool) or not isinstance(usd, int | float) or not math.isfinite(usd):
        raise ValueError(f"bad usd {usd!r}")
    if usd < 0:
        raise ValueError(f"negative usd {usd!r}")
    return doc


def _phase(doc: dict, root_id: str, rules: list[PhaseRule], own: str = "line") -> dict:
    """{phase, phase_from, phase_assumed}; `own`: what a phase in `doc` itself comes from."""
    if isinstance(doc.get("phase"), str):
        return {"phase": doc["phase"], "phase_from": own, "phase_assumed": False}
    key = f"{root_id}/{doc.get('out_dir', '')}"
    for r in rules:
        if fnmatch(key, r.match):
            fits_all = set(r.match) <= {"*", "/"}
            return {"phase": r.phase, "phase_from": f"rule {r.match}", "phase_assumed": fits_all}
    return {"phase": None, "phase_from": None, "phase_assumed": False}


def ledger_header(candidates: list[Path], guard: Guard) -> dict:
    """The header of the newest (by mtime) candidate ledger.

    {usd, cap_usd, phases: {name: {usd, cap_usd}}, p0_usd, p0_cap_usd (phases["P0"], kept for
    older readers), as_of, estimate, source, file_mtime, missing, error, warnings}; numbers null
    (phases empty) when not found, `as_of` and `estimate` when the header's paragraph does not
    say. `missing`: there is no candidate, a ledger was never written (service.py takes it back
    when this server has read one before).
    `error` means no total; `warnings` name phase parts that could not be read.
    """
    out = {"usd": None, "cap_usd": None, "phases": {}, "p0_usd": None, "p0_cap_usd": None,
           "as_of": None, "estimate": None,
           "source": None, "file_mtime": None, "missing": not candidates, "error": None,
           "warnings": []}  # fmt: skip
    stamped = []
    for p in candidates:  # a ledger may vanish between the glob and the stat
        try:
            stamped.append((p.stat().st_mtime, str(p), p))
        except OSError:
            continue
    if not stamped:
        out["error"] = "no ledger file found"
        return out
    path = max(stamped)[2]
    try:
        out.update(source=str(path), file_mtime=mtime_iso(path))
        head = guard.read_text(path)[:4000]
    except (OSError, Refused) as err:
        out["error"] = f"ledger unreadable: {err}"
        return out
    flat = " ".join(head.split())
    m = LEDGER_HEADER.search(flat)
    if not m:
        out["error"] = "no 'Modal spend so far' line in the ledger header"
        return out
    out.update(usd=float(m.group("usd")), cap_usd=float(m.group("cap")))
    blocks = (" ".join(b.split()) for b in re.split(r"\n\s*\n|\n(?=[-#*] )", head))
    said = next((b[at.end() :] for b in blocks if (at := LEDGER_HEADER.search(b))), "")
    out.update(as_of=_as_of(said), estimate=True if LEDGER_ESTIMATES.search(said) else None)
    if m.group("open"):
        _phases(flat[m.end() :], out)
    p0 = out["phases"].get("P0", {})
    out.update(p0_usd=p0.get("usd"), p0_cap_usd=p0.get("cap_usd"))
    return out


def floor(ledger_usd: float | None, unrecorded: list[dict], files_usd: float | None) -> dict:
    """{usd, from: "ledger" | "records" | None, ledger_usd}: the larger of the ledger header plus
    the unrecorded editor lines, and the spend files (module docstring). editor/budget.py adds
    its job estimates to `usd`."""
    side = ledger_usd + sum(u["usd"] for u in unrecorded) if ledger_usd is not None else None
    if side is None and files_usd is None:
        return {"usd": None, "from": None, "ledger_usd": None}
    if files_usd is None or (side is not None and side >= files_usd):
        return {"usd": side, "from": "ledger", "ledger_usd": side}
    return {"usd": files_usd, "from": "records", "ledger_usd": side}


def editor_log_path(state_dir: str) -> Path:
    """The editor's spend log in its state folder (`editor.passkey_dir`)."""
    return Path(state_dir).expanduser() / EDITOR_LOG


def spend_log_key(repo: str, job: str, out_dir: str | None) -> str:
    """One log entry per run: its `out_dir` (unique across repos by its stamp), else the job in
    its repo (job ids are per repo)."""
    return out_dir if out_dir else f"{repo}#{EDITOR_PREFIX}{job}"


def _log_entry_ok(e) -> bool:
    if not isinstance(e, dict):
        return False
    usd, out_dir = e.get("usd"), e.get("out_dir")
    return (isinstance(e.get("job"), str) and isinstance(e.get("repo"), str)
            and (out_dir is None or isinstance(out_dir, str))
            and not isinstance(usd, bool) and isinstance(usd, int | float)
            and math.isfinite(usd) and usd >= 0
            and isinstance(e.get("estimate"), bool))  # fmt: skip


def read_editor_log(path: Path) -> tuple[dict[str, dict], list[str]]:
    """({key: entry} of the editor's spend log, the larger `usd` where a key repeats; Korean
    errors). No file is an empty log."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}, []
    except (OSError, UnicodeDecodeError) as err:
        return {}, [f"편집기 지출 기록 {path}: 읽지 못했습니다: {err}"]
    out: dict[str, dict] = {}
    errors = []
    for k, raw in enumerate(text.splitlines(), 1):
        if not raw.strip():
            continue
        try:
            e = json.loads(raw)
        except ValueError:
            errors.append(f"편집기 지출 기록 {path} {k}번째 줄: JSON이 아닙니다")
            continue
        if not _log_entry_ok(e):
            errors.append(f"편집기 지출 기록 {path} {k}번째 줄: 항목이 올바르지 않습니다")
            continue
        key = spend_log_key(e["repo"], e["job"], e["out_dir"])
        if key not in out or e["usd"] > out[key]["usd"]:
            out[key] = e
    return out, errors


def gone_runs(log: dict[str, dict], lines: Container[str]) -> list[dict]:
    """The log's runs with a spend and no spend line in any root (`lines`: their out_dirs)."""
    return [e for e in log.values() if e["out_dir"] not in lines and e["usd"] > 0]


def gone_sides(gone: list[dict], body: str | None) -> tuple[list[dict], float, list[dict]]:
    """How `gone_runs` count in the floor: (rows for the ledger side, USD for the files side,
    estimates for both sides). A gone line counts as the line did: with the files always, with
    the ledger while its `body` does not name the run. A gone estimate counts on both sides until
    the ledger names it. `body` None (not read) names nothing."""

    def name(e: dict) -> str:
        return e["out_dir"] or f"{EDITOR_PREFIX}{e['job']}"

    unnamed = [e for e in gone if body is None or not recorded(name(e), body)]
    rows = [{"out_dir": name(e), "usd": e["usd"], "logged": True}
            for e in unnamed if not e["estimate"]]  # fmt: skip
    files_usd = sum((e["usd"] for e in gone if not e["estimate"]), 0.0)
    estimates = [{"out_dir": name(e), "usd": e["usd"], "logged": True}
                 for e in unnamed if e["estimate"]]  # fmt: skip
    return rows, files_usd, estimates


def unrecorded_editor(
    entries: list[dict], ledger: dict, guard: Guard
) -> tuple[list[dict], str | None]:
    """The editor's spend lines (`out_dir` starting `editor-`) the ledger body does not name yet,
    and an error when the body could not be read (then the list is empty)."""
    editor = [e for e in entries if e["out_dir"].startswith(EDITOR_PREFIX)]
    if not editor or not ledger["source"]:
        return [], None
    try:
        body = guard.read_text(Path(ledger["source"]))
    except (OSError, Refused) as err:
        return [], f"ledger unreadable: {err}"
    return [{"out_dir": e["out_dir"], "usd": e["usd"]}
            for e in editor if not recorded(e["out_dir"], body)], None  # fmt: skip


def collect_spend(
    roots: list[Root],
    guard: Guard,
    total_cap: float | None,
    phase_caps: dict[str, float],
    rules: list[PhaseRule],
    ledgers: list[Path] | None = None,
    editor_log: Path | None = None,
) -> dict:
    """`editor_log`: the editor's spend log, whose runs without a spend line count in `floor`;
    None leaves them out (editor/budget.py adds them itself, next to its queue's estimates)."""
    entries: dict[str, dict] = {}
    order: list[str] = []
    errors: list[str] = []
    duplicates = 0
    for root in roots:
        path = root.path / "build" / "modal" / "spend.jsonl"
        if not path.is_file():
            continue
        try:
            lines = guard.read_text(path, within=root.path).splitlines()
        except (OSError, Refused) as err:
            errors.append(f"{root.id}/build/modal/spend.jsonl: {err}")
            continue
        for k, raw in enumerate(lines):
            if not raw.strip():
                continue
            where = f"{root.id}/build/modal/spend.jsonl line {k + 1}"
            try:
                doc = _line(raw)
            except ValueError as err:
                errors.append(f"{where}: {err}")
                continue
            out_dir = str(doc.get("out_dir") or f"(no out_dir) {where}")
            estimate = doc.get("estimate", True) is not False
            row = {
                "out_dir": out_dir,
                "root": root.id,
                "date": doc.get("date"),
                "gpu": doc.get("gpu"),
                "cpu": doc.get("cpu"),
                "cases": doc.get("cases"),
                "usd": float(doc["usd"]),
                "estimate": estimate,
                "complete": doc.get("complete"),
                **_phase(doc, root.id, rules),
            }
            if out_dir in entries:
                duplicates += 1
                first = entries[out_dir]
                if first["estimate"] and not estimate:  # a billed figure replaces an estimate
                    if row["phase"] is None:  # the run's phase does not depend on the copy
                        row.update({k: v for k, v in first.items() if k.startswith("phase")})
                    entries[out_dir] = row
                continue
            entries[out_dir] = row
            order.append(out_dir)

    rows = [entries[o] for o in order]
    rows.sort(key=lambda r: str(r["date"] or ""), reverse=True)
    spent = sum(r["usd"] for r in rows)
    ledger = ledger_header(ledgers or [], guard)
    phases = []
    names = list(phase_caps) + sorted({r["phase"] for r in rows if r["phase"]} - set(phase_caps))
    names += [n for n in ledger["phases"] if n not in names]
    for name in names:
        mine = [r for r in rows if r["phase"] == name]
        used = sum(r["usd"] for r in mine)
        cap = phase_caps.get(name)
        phases.append({
            "phase": name,
            "spent_usd": used,
            "cap_usd": cap,
            "remaining_usd": cap - used if cap is not None else None,
            "estimate": any(r["estimate"] for r in mine),
            "runs": len(mine),
            "ledger_usd": ledger["phases"].get(name, {}).get("usd"),
            "ledger_cap_usd": ledger["phases"].get(name, {}).get("cap_usd"),
        })  # fmt: skip
    unassigned = [r for r in rows if r["phase"] is None]
    unrecorded, unrecorded_error = unrecorded_editor(rows, ledger, guard)
    files_usd = spent if rows else None
    log, log_errors = read_editor_log(editor_log) if editor_log is not None else ({}, [])
    errors += log_errors
    if gone := gone_runs(log, entries):
        body = None
        if ledger["source"]:
            try:
                body = guard.read_text(Path(ledger["source"]))
            except (OSError, Refused) as err:
                unrecorded_error = f"ledger unreadable: {err}"
        gone_rows, gone_files_usd, gone_estimates = gone_sides(gone, body)
        unrecorded = unrecorded + gone_rows + gone_estimates
        gone_files_usd += sum(e["usd"] for e in gone_estimates)
        if rows or gone_files_usd > 0:
            files_usd = spent + gone_files_usd
    return {
        "floor": {
            **floor(ledger["usd"], unrecorded, files_usd),
            "unrecorded": unrecorded,
            "error": unrecorded_error,
        },  # fmt: skip
        "total": {
            "spent_usd": spent if rows else None,
            "cap_usd": total_cap,
            "remaining_usd": total_cap - spent if total_cap is not None and rows else None,
            "estimate": any(r["estimate"] for r in rows),
            "runs": len(rows),
            "duplicates_dropped": duplicates,
        },
        "phases": phases,
        "unassigned": {
            "spent_usd": sum(r["usd"] for r in unassigned),
            "estimate": any(r["estimate"] for r in unassigned),
            "runs": len(unassigned),
        },
        "ledger": ledger,
        "entries": rows,
        "errors": errors,
    }


def unlisted_batches(
    roots: list[Root], guard: Guard, rules: list[PhaseRule], listed: set[str]
) -> dict:
    """{unlisted: [...] newest first, unlisted_errors: [...], unpriced: [out_dir, ...]}: the Modal
    batches with a cost in their summary.json and no spend line (`listed`: the `out_dir`s that
    have one), once per `out_dir` (the first in root order). Rows look like `entries`. `unpriced`:
    the batches that ran (a summary or a case file) and whose files hold no cost in any root."""
    found: dict[str, dict] = {}
    unpriced: set[str] = set()
    errors: list[str] = []
    for root in roots:
        for batch in sorted((root.path / "build" / "modal").glob("*/")):
            name, path = batch.name, batch / "summary.json"
            if name in listed or name in found:
                continue
            if not path.is_file():
                if any(batch.glob("case-*.json")):
                    unpriced.add(name)
                continue
            try:
                doc = guard.read_json(path, within=root.path)
            except (OSError, ValueError, Refused) as err:
                errors.append(f"{root.id}/{name}/summary.json: {err}")
                continue
            doc = doc if isinstance(doc, dict) else {}
            cost = batch_cost(doc)
            if cost["error"]:
                errors.append(f"{root.id}/{name}/summary.json: {cost['error']}")
                continue
            if cost["usd"] is None:
                unpriced.add(name)
                continue
            stamp = STAMP.search(name)
            found[name] = {
                "out_dir": name,
                "root": root.id,
                "date": stamp[1] if stamp else None,
                "gpu": doc.get("gpu"),
                "cpu": doc.get("cpu_cores", doc.get("cpu")),
                "cases": doc.get("cases"),
                "usd": cost["usd"],
                "estimate": cost["estimate"],
                "complete": doc.get("complete"),
                **_phase({"out_dir": name, "phase": cost["phase"]}, root.id, rules, "batch"),
            }
    rows = sorted(found.values(), key=lambda r: str(r["date"] or ""), reverse=True)
    return {
        "unlisted": rows,
        "unlisted_errors": errors,
        "unpriced": sorted(unpriced - set(found)),
    }
