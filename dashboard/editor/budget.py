"""The editor's budget: what has been spent, what is reserved, and whether one more job fits.

Spec 2026-12-22 ("지출"), with one change approved by the controller (Task 9 review I1):

    floor = max(ledger header + unrecorded editor spend, de-duplicated spend files) + estimates

The ledger's "Modal spend so far" header and the total of every root's `build/modal/spend.jsonl`
each miss something: the ledger lags behind the runner, and the files lose the lines of worktrees
removed after merge. So the ledger side also counts the editor's spend lines the ledger does not
list yet (`unrecorded`), and neither a lagging ledger nor a deleted worktree lets the 10 USD stop
leak. If either cannot be read the editor refuses to run (fail closed). Reservations are the
worst cases of the editor's jobs that have not settled yet (`JobsView`, implemented by the job
queue). Estimates (Task 11 review I2) are the worst cases the queue recorded as the spend of jobs
that ended with no spend line (a runner killed by SIGTERM, a crash, a job aborted after a
restart): each counts, on both sides of the floor and in editor use, until a spend line with its
`out_dir` appears (which replaces it) or the ledger body names its `out_dir` (`editor-<job>` when
it has none). Editor use is the spend of lines whose `out_dir` starts with `editor-`, whatever
the phase rules say.

A job of worst case W and cap M runs only if W <= M, floor + reserved + W <= TOTAL_STOP_USD and
editor used + editor reserved + W <= the editor cap. Every check reads the files afresh (the spend
section's cache would hide a line that just appeared, after its job's reservation was released).
"""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Protocol

from ..config import EditorConfig
from ..files import Refused
from ..service import Service
from ..spend import EDITOR_PREFIX, collect_spend, recorded
from ..spend import floor as spend_floor

TOTAL_STOP_USD = 10.0  # the project's Modal stop line (CLAUDE.md); a constant, not configurable
JOB_MAX_USD = 0.25  # the largest cap one job may have
__all__ = ["EDITOR_PREFIX", "TOTAL_STOP_USD", "Budget", "recorded"]  # recorded: moved to spend


class JobsView(Protocol):
    def reserved(self) -> list[dict]:
        """`{job, worst_usd}` of every job submitted or running."""
        ...

    def estimates(self) -> list[dict]:
        """`{job, out_dir, usd}` of every ended job whose spend was recorded as its worst case
        (`estimate: true`, `usd` > 0) because no spend line was found; `out_dir` may be None.
        The budget counts each until a spend line or the ledger covers it."""
        ...


class NoJobs:
    """A JobsView with nothing reserved or estimated (before the job queue exists)."""

    def reserved(self) -> list[dict]:
        return []

    def estimates(self) -> list[dict]:
        return []


# The spend collector's messages are English (the spend panel shows them); the editor shows its
# own reasons in Korean, so the few it can produce are translated here.
LEDGER_KO = {
    "no ledger file found": "원장 파일을 찾지 못했습니다",
    "no 'Modal spend so far' line in the ledger header": (
        "원장 머리에 'Modal spend so far' 줄이 없습니다"
    ),
}
SPEND_ERROR = re.compile(r"^(?P<file>.*?spend\.jsonl)(?: line (?P<line>\d+))?: (?P<detail>.*)$")
SPEND_DETAIL_KO = [
    (re.compile(r"^not an object$"), "객체가 아닙니다"),
    (re.compile(r"^bad usd (?P<v>.*)$"), "usd 값이 올바르지 않습니다 ({v})"),
    (re.compile(r"^negative usd (?P<v>.*)$"), "usd가 음수입니다 ({v})"),
]


def ledger_error_ko(msg: str | None) -> str:
    if not msg:
        return "원장 합계가 없습니다"
    if msg.startswith("ledger unreadable: "):
        return f"원장을 읽지 못했습니다: {msg.removeprefix('ledger unreadable: ')}"
    return LEDGER_KO.get(msg, msg)


def spend_error_ko(msg: str) -> str:
    m = SPEND_ERROR.match(msg)
    if not m:
        return f"지출 기록: {msg}"
    if m["line"] is None:  # the file itself could not be read
        return f"지출 기록 {m['file']}: 읽지 못했습니다: {m['detail']}"
    for pattern, ko in SPEND_DETAIL_KO:
        if d := pattern.match(m["detail"]):
            return f"지출 기록 {m['file']} {m['line']}번째 줄: {ko.format(**d.groupdict())}"
    return f"지출 기록 {m['file']} {m['line']}번째 줄: JSON이 아닙니다"  # json.loads failed


def _finite(x) -> bool:
    return not isinstance(x, bool) and isinstance(x, int | float) and math.isfinite(x)


class Budget:
    def __init__(self, service: Service, cfg: EditorConfig, jobs: JobsView):
        self.service = service
        self.cfg = cfg
        self.jobs = jobs

    def _spend(self) -> dict:
        c = self.service.config
        return collect_spend(
            self.service.roots(), self.service.guard, c.budget_total_usd, c.budget_phases,
            c.phase_rules, c.ledger_paths(),
        )  # fmt: skip

    def snapshot(self) -> dict:
        # The queue first, then the files. A job that ends meanwhile writes its spend line (or
        # its estimate) before it lets its reservation go, so this order counts it twice for a
        # moment (the safe side) and never zero times; files first could miss both. reserved()
        # before estimates() for the same reason.
        reserved_rows = self.jobs.reserved()
        estimate_rows = self.jobs.estimates()
        try:
            spend = self._spend()
        except OSError as err:  # e.g. is_file() under a directory we may not search: refuse
            skipped = {"usd": None, "source": None, "error": "지출 파일 오류로 확인하지 않음"}
            spend = {"entries": [], "errors": [], "ledger": skipped,
                     "floor": {"unrecorded": [], "error": None}}  # fmt: skip
            spend_failed = f"지출 파일을 읽지 못했습니다: {err}"
        else:
            spend_failed = None
        errors = [spend_error_ko(e) for e in spend["errors"]]
        ledger = spend["ledger"]
        ledger_usd = ledger["usd"]
        if ledger_usd is None or ledger["error"]:
            errors.insert(0, f"원장: {ledger_error_ko(ledger['error'])}")
        if spend_failed:
            errors.insert(0, spend_failed)
        files_usd = sum((e["usd"] for e in spend["entries"]), 0.0)
        editor = [e for e in spend["entries"] if e["out_dir"].startswith(EDITOR_PREFIX)]
        editor_used = sum((e["usd"] for e in editor), 0.0)

        reserved = 0.0
        for row in reserved_rows:
            w = row.get("worst_usd") if isinstance(row, dict) else None
            if not _finite(w) or w < 0:
                errors.append(f"작업 {row.get('job') if isinstance(row, dict) else row!r}: "
                              f"예약 금액이 올바르지 않습니다 ({w!r})")  # fmt: skip
                continue
            reserved += float(w)

        # an estimate gives way to its job's spend line (the line is in the files already)
        lines = {e["out_dir"] for e in spend["entries"]}
        candidates = []
        for row in estimate_rows:
            usd = row.get("usd") if isinstance(row, dict) else None
            out_dir = row.get("out_dir") if isinstance(row, dict) else None
            if not _finite(usd) or usd < 0 or not (out_dir is None or isinstance(out_dir, str)):
                errors.append(f"작업 {row.get('job') if isinstance(row, dict) else row!r}: "
                              f"추정 지출이 올바르지 않습니다 ({usd!r})")  # fmt: skip
                continue
            if out_dir not in lines:
                candidates.append({"job": row.get("job"), "out_dir": out_dir, "usd": float(usd)})

        # the unrecorded editor lines and the floor's rule are the spend card's (spend.floor)
        unrecorded = spend["floor"]["unrecorded"]
        if spend["floor"]["error"]:
            errors.append(f"원장: {ledger_error_ko(spend['floor']['error'])}")
        estimates = []
        if candidates and ledger["source"]:
            try:
                body = self.service.guard.read_text(Path(ledger["source"]))
            except (OSError, Refused) as err:
                errors.append(f"원장: 원장을 읽지 못했습니다: {err}")
            else:
                estimates = [c for c in candidates
                             if not recorded(c["out_dir"] or f"{EDITOR_PREFIX}{c['job']}",
                                             body)]  # fmt: skip
        estimated = sum((c["usd"] for c in estimates), 0.0)
        editor_used += estimated

        ok = not errors
        floor = spend_floor(ledger_usd, unrecorded, files_usd)["usd"] + estimated if ok else None
        cap = self.cfg.budget_usd
        return {
            "ok": ok,
            "errors": errors,
            "ledger_usd": ledger_usd,
            "spend_files_usd": files_usd,
            "floor_usd": floor,
            "reserved_usd": reserved,
            "editor_cap_usd": cap,
            "editor_used_usd": editor_used,
            # every reservation is an editor job's, so the two sums are the same set
            "editor_reserved_usd": reserved,
            "remaining_total_usd": TOTAL_STOP_USD - floor - reserved if ok else None,
            "remaining_editor_usd": cap - editor_used - reserved if ok else None,
            "job_default_usd": self.cfg.job_default_usd,
            "job_max_usd": JOB_MAX_USD,
            "unrecorded": unrecorded,
            "estimates": estimates,
            "estimated_usd": estimated,
        }

    def refusal(self, worst: float, max_usd: float) -> str | None:
        """Why a job of worst case `worst` and cap `max_usd` may not run now (Korean), or None."""
        if not (_finite(worst) and worst >= 0 and _finite(max_usd) and max_usd > 0):
            return f"비용 값이 올바르지 않습니다 (최대 {worst!r}, 상한 {max_usd!r} USD)"
        s = self.snapshot()
        if not s["ok"]:
            return f"예산을 확인할 수 없어 실행하지 않습니다: {s['errors'][0]}"
        if worst > max_usd:
            return f"최대 비용 {worst:.4f} USD가 비용 상한 {max_usd:.4f} USD를 넘습니다"
        if s["floor_usd"] + s["reserved_usd"] + worst > TOTAL_STOP_USD:
            return (f"총 정지선 {TOTAL_STOP_USD:.2f} USD를 넘습니다: 지출 {s['floor_usd']:.4f} + "
                    f"예약 {s['reserved_usd']:.4f} + 최대 {worst:.4f} USD")  # fmt: skip
        if s["editor_used_usd"] + s["editor_reserved_usd"] + worst > s["editor_cap_usd"]:
            return (f"편집기 상한 {s['editor_cap_usd']:.2f} USD를 넘습니다: 사용 "
                    f"{s['editor_used_usd']:.4f} + 예약 {s['editor_reserved_usd']:.4f} + 최대 "
                    f"{worst:.4f} USD")  # fmt: skip
        return None
