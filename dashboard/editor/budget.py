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

Editor use outlives the spend files: when a job ends with a spend (`usd` > 0),
the queue appends `{job, repo, out_dir, usd, estimate}` to the editor's own spend log,
`editor-spend.jsonl` in the editor's state folder (`editor.passkey_dir`, outside every
repository, so removing a worktree or its build/ never takes it), and on start logs every ended
job not logged yet. Editor use counts every run once, wherever it is found: the live sum above
plus the logged runs with no spend line in any root (one log entry per `out_dir`, or per repo and
job when the job has none; a logged estimate gives way to its run's spend line while that line is
still there), so the log can only raise it. A log that
cannot be read refuses, like the files. The total floor reads it too: a logged run whose spend
line is in no root any more counts as that line did (in the files side, and in `unrecorded`
while the ledger body does not name it; a logged estimate on both sides, as a live one), so
removing a worktree never lowers the floor and the log only adds runs the files lack.

A job of worst case W and cap M runs only if W <= M, floor + reserved + W <= TOTAL_STOP_USD and
editor used + editor reserved + W <= the editor cap. Every check reads the files afresh (the spend
section's cache would hide a line that just appeared, after its job's reservation was released).
"""

from __future__ import annotations

import json
import math
import os
import re
import threading
from pathlib import Path
from typing import Protocol

from ..config import EditorConfig
from ..files import Refused
from ..service import Service
from ..spend import EDITOR_PREFIX, collect_spend, recorded
from ..spend import floor as spend_floor

TOTAL_STOP_USD = 10.0  # the project's Modal stop line (CLAUDE.md); a constant, not configurable
JOB_MAX_USD = 0.25  # the largest cap one job may have
SPEND_LOG = "editor-spend.jsonl"  # in the editor's state folder (editor.passkey_dir)
__all__ = ["EDITOR_PREFIX", "TOTAL_STOP_USD", "Budget", "recorded"]  # recorded: moved to spend
_LOG_LOCK = threading.Lock()


def default_spend_log(cfg: EditorConfig) -> Path | None:
    """The editor's spend log: in its state folder when the editor is on, else None."""
    return Path(cfg.passkey_dir).expanduser() / SPEND_LOG if cfg.enabled else None


def spend_log_key(repo: str, job: str, out_dir: str | None) -> str:
    """One log entry per run: its `out_dir` (unique across repos by its stamp), else the job in
    its repo (job ids are per repo)."""
    return out_dir if out_dir else f"{repo}#{EDITOR_PREFIX}{job}"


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
    def __init__(self, service: Service, cfg: EditorConfig, jobs: JobsView,
                 spend_log: Path | None = None):  # fmt: skip
        """`spend_log`: the editor's spend log; None is `default_spend_log(cfg)`."""
        self.service = service
        self.cfg = cfg
        self.jobs = jobs
        self.spend_log = spend_log if spend_log is not None else default_spend_log(cfg)

    # ---- the editor's spend log --------------------------------------------------------------

    def log_spend(self, row: dict) -> None:
        """Append `{job, repo, out_dir, usd, estimate}` (and any other fields) to the log."""
        if self.spend_log is None:
            return
        line = json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n"
        with _LOG_LOCK:
            self.spend_log.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            fd = os.open(self.spend_log, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as f:
                f.write(line)
                f.flush()
                os.fsync(f.fileno())

    def logged(self) -> tuple[dict[str, dict], list[str]]:
        """({key: entry} of the log, the larger `usd` where a key repeats; Korean errors)."""
        if self.spend_log is None:
            return {}, []
        try:
            text = self.spend_log.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}, []
        except (OSError, UnicodeDecodeError) as err:
            return {}, [f"편집기 지출 기록 {self.spend_log}: 읽지 못했습니다: {err}"]
        out: dict[str, dict] = {}
        errors = []
        for k, raw in enumerate(text.splitlines(), 1):
            if not raw.strip():
                continue
            try:
                e = json.loads(raw)
            except ValueError:
                errors.append(f"편집기 지출 기록 {self.spend_log} {k}번째 줄: JSON이 아닙니다")
                continue
            ok = (isinstance(e, dict) and isinstance(e.get("job"), str)
                  and isinstance(e.get("repo"), str)
                  and (e.get("out_dir") is None or isinstance(e.get("out_dir"), str))
                  and _finite(e.get("usd")) and e["usd"] >= 0
                  and isinstance(e.get("estimate"), bool))  # fmt: skip
            if not ok:
                errors.append(
                    f"편집기 지출 기록 {self.spend_log} {k}번째 줄: 항목이 올바르지 않습니다"
                )
                continue
            key = spend_log_key(e["repo"], e["job"], e["out_dir"])
            if key not in out or e["usd"] > out[key]["usd"]:
                out[key] = e
        return out, errors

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
        # the editor's own log: what its jobs spent, also once their spend files are gone
        log, log_errors = self.logged()
        errors += log_errors
        # the log's runs whose spend line is in no root any more (a worktree removed): each
        # counts in the total floor as its line did, so a removal never lowers it
        queue_repo = getattr(self.jobs, "repo", None)

        def same_run(c: dict, e: dict) -> bool:  # the queue's estimate `c` and the log's entry `e`
            if e["out_dir"] or c["out_dir"]:
                return c["out_dir"] == e["out_dir"]
            return c["job"] == e["job"] and (queue_repo is None or str(queue_repo) == e["repo"])

        def live_estimate(e: dict) -> bool:  # the queue still reports this job's estimate
            return any(same_run(c, e) for c in candidates)

        gone = [e for e in log.values() if e["out_dir"] not in lines and e["usd"] > 0
                and not (e["estimate"] and live_estimate(e))]  # fmt: skip

        estimates, body = [], None
        if (candidates or gone) and ledger["source"]:
            try:
                body = self.service.guard.read_text(Path(ledger["source"]))
            except (OSError, Refused) as err:
                errors.append(f"원장: 원장을 읽지 못했습니다: {err}")
        if body is not None:
            estimates = [c for c in candidates
                         if not recorded(c["out_dir"] or f"{EDITOR_PREFIX}{c['job']}",
                                         body)]  # fmt: skip
        estimated = sum((c["usd"] for c in estimates), 0.0)

        def named(e: dict) -> bool:
            return body is not None and recorded(e["out_dir"] or f"{EDITOR_PREFIX}{e['job']}", body)

        # a gone line: in the files side always, and on the ledger side while the ledger does not
        # name it (as `unrecorded` does for a live line); a gone estimate: on both sides until the
        # ledger names it (as a live estimate)
        gone_lines = [e for e in gone if not e["estimate"]]
        gone_files_usd = sum((e["usd"] for e in gone_lines), 0.0)
        gone_unrecorded = [{"out_dir": e["out_dir"] or f"{EDITOR_PREFIX}{e['job']}",
                            "usd": e["usd"], "logged": True}
                           for e in gone_lines if not named(e)]  # fmt: skip
        gone_estimated = sum((e["usd"] for e in gone if e["estimate"] and not named(e)), 0.0)

        live_lines = {e["out_dir"]: e["usd"] for e in editor}
        logged_usd = sum((live_lines[e["out_dir"]] if e["estimate"] and e["out_dir"] in live_lines
                          else e["usd"] for e in log.values()), 0.0)  # fmt: skip
        # every run once: its spend line (or its logged spend, if larger), else its log entry,
        # else the queue's estimate
        logged_final = {e["out_dir"]: e["usd"] for e in log.values() if not e["estimate"]}
        editor_used = (
            sum(max(usd, logged_final.get(d, 0.0)) for d, usd in live_lines.items())
            + sum(e["usd"] for e in log.values() if e["out_dir"] not in live_lines)
            + sum(c["usd"] for c in estimates if not any(same_run(c, e) for e in log.values()))
        )

        ok = not errors
        floor = (spend_floor(ledger_usd, unrecorded + gone_unrecorded,
                             files_usd + gone_files_usd)["usd"]
                 + estimated + gone_estimated) if ok else None  # fmt: skip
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
            "editor_logged_usd": logged_usd,
            # every reservation is an editor job's, so the two sums are the same set
            "editor_reserved_usd": reserved,
            "remaining_total_usd": TOTAL_STOP_USD - floor - reserved if ok else None,
            "remaining_editor_usd": cap - editor_used - reserved if ok else None,
            "job_default_usd": self.cfg.job_default_usd,
            "job_max_usd": JOB_MAX_USD,
            "unrecorded": unrecorded + gone_unrecorded,
            "estimates": estimates,
            "estimated_usd": estimated,
            "logged_gone_usd": gone_files_usd + gone_estimated,
        }

    def refusal(self, worst: float, max_usd: float, snap: dict | None = None) -> str | None:
        """Why a job of worst case `worst` and cap `max_usd` may not run now (Korean), or None.
        `snap`: the snapshot to judge by (a caller that also uses its figures passes the one it
        read, so the check and the figures are the same read); None reads one."""
        if not (_finite(worst) and worst >= 0 and _finite(max_usd) and max_usd > 0):
            return f"비용 값이 올바르지 않습니다 (최대 {worst!r}, 상한 {max_usd!r} USD)"
        s = self.snapshot() if snap is None else snap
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
