"""The editor's money: the runner's worst-case formula (twin), the budget floor, reservations,
the 10 USD stop and the editor cap, and `GET /api/editor/budget`."""

import importlib.util
import json
import math
import os
import sys
from pathlib import Path

import pytest

from dashboard.config import EDITOR_PHASE_RULE, PhaseRule, parse
from dashboard.editor import cost
from dashboard.editor.budget import TOTAL_STOP_USD, Budget
from dashboard.prs import PrCache
from dashboard.service import Service

RUNNER = Path(__file__).resolve().parents[2] / "cloud" / "modal_p0.py"
W_DEFAULT = cost.worst_case_usd(cost.timeout_for_cap(0.05))  # ~0.04994


def _import_runner():
    saved = sys.modules.get("modal", "absent")
    sys.modules["modal"] = None  # `import modal` raises ImportError: the runner needs no Modal
    try:
        spec = importlib.util.spec_from_file_location("modal_p0_twin", RUNNER)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        if saved == "absent":
            del sys.modules["modal"]
        else:
            sys.modules["modal"] = saved
    return module


def test_worst_case_matches_the_runner():
    m = _import_runner()
    rate = m.usd_per_second(m.CPU_ONLY, *m.resources(m.CPU_ONLY, 8.0, 16.0))
    for t in (120, 214, 300, 540):
        assert cost.worst_case_usd(t) == pytest.approx(m.worst_case_usd(1, t, rate), abs=1e-12)
    assert (cost.MAX_OUT_BYTES, cost.IMAGE_BUILD_ALLOWANCE_USD) == (
        m.MAX_OUT_BYTES,
        m.IMAGE_BUILD_ALLOWANCE_USD,
    )
    same = ("CPU_USD_PER_CORE_H", "MEMORY_USD_PER_GIB_H", "EGRESS_USD_PER_GIB", "SCALEDOWN_S",
            "BOOT_ALLOWANCE_S")  # fmt: skip
    assert {k: getattr(cost, k) for k in same} == {k: getattr(m, k) for k in same}
    assert (cost.CORES, cost.MEMORY_GIB) == (m.DEFAULT_CPU_CORES, m.DEFAULT_CPU_MEMORY_GIB)
    assert cost.MAX_TIMEOUT_S <= m.MAX_TIMEOUT_S


def test_worst_case_values():
    assert cost.worst_case_usd(214) == pytest.approx(0.04994, abs=5e-6)
    assert cost.worst_case_usd(540) == pytest.approx(0.09580, abs=5e-6)
    assert cost.MIN_CAP_USD == 0.037


def test_timeout_for_cap():
    assert cost.timeout_for_cap(0.05) == 214 and cost.timeout_for_cap(0.25) == 540
    with pytest.raises(ValueError):
        cost.timeout_for_cap(0.03)


def test_timeout_for_cap_is_the_largest_that_fits():
    for cap in (0.037, 0.04, 0.05, 0.07, 0.0958):
        t = cost.timeout_for_cap(cap)
        assert cost.MIN_TIMEOUT_S <= t <= cost.MAX_TIMEOUT_S
        assert cost.worst_case_usd(t) <= cap
        assert t == cost.MAX_TIMEOUT_S or cost.worst_case_usd(t + 1) > cap
    exact = cost.worst_case_usd(300)
    assert cost.timeout_for_cap(exact) == 300  # W(T) == cap still fits


def test_timeout_for_cap_message_and_bad_values():
    with pytest.raises(ValueError, match=r"비용 상한이 너무 작습니다\(최소 0\.037 USD\)"):
        cost.timeout_for_cap(0.0367)
    for bad in (math.nan, math.inf, -1.0, 0, True, "0.05", None):
        with pytest.raises(ValueError):
            cost.timeout_for_cap(bad)
    assert cost.timeout_for_cap(10**400) == 540  # a huge JSON integer: no OverflowError


# --- the budget -------------------------------------------------------------------------------


class FakeJobs:
    def __init__(self, reserved=(), estimates=()):
        self.rows = list(reserved)
        self.estimated = list(estimates)

    def reserved(self):
        return list(self.rows)

    def estimates(self):
        return list(self.estimated)


@pytest.fixture
def budget_with(tmp_path):
    """A Budget over one root `wt` with these spend lines and this ledger total."""

    def make(spend=(), ledger_usd=0.0, ledger_body="", phase_rules=None, reserved=(), estimates=(),
             budget_usd=0.50, raw_spend=None, ledger=True, spend_log=None):  # fmt: skip
        root = tmp_path / "roots" / "wt"
        (root / "build" / "modal").mkdir(parents=True, exist_ok=True)
        lines = [json.dumps({"date": "20261222T000000Z", **s}) for s in spend]
        if raw_spend is not None:
            lines.append(raw_spend)
        spend_file = root / "build" / "modal" / "spend.jsonl"
        spend_file.unlink(missing_ok=True)  # each call is a fresh tree
        if lines:
            spend_file.write_text("\n".join(lines) + "\n")
        (root / "docs").mkdir(exist_ok=True)
        (root / "docs" / "ledger.md").unlink(missing_ok=True)
        if ledger:
            head = "no header here"
            if ledger_usd is not None:
                head = f"Modal spend so far: {ledger_usd:.4f} USD of 10.00 (P0: 1.00 of 2.50)."
            (root / "docs" / "ledger.md").write_text(f"# Ledger\n\n{head}\n\n{ledger_body}\n")
        data = {
            "paths": {"roots": [str(tmp_path / "roots" / "*")], "state": str(tmp_path / "s.json"),
                      "ledger": [str(root / "docs" / "ledger.md")]},
            "editor": {"budget_usd": budget_usd},
        }  # fmt: skip
        if phase_rules is not None:
            data["spend"] = {"phase_rule": [r.__dict__ for r in phase_rules]}
        service = Service(parse(data), prs=PrCache(None, runner=lambda a: "[]"))
        return Budget(service, service.config.editor, FakeJobs(reserved, estimates),
                      spend_log=spend_log)  # fmt: skip

    return make


def test_floor_is_the_larger_of_ledger_and_spend_files(budget_with):
    files = [{"out_dir": "a-1", "usd": 1.0}, {"out_dir": "b-2", "usd": 0.35}]
    s = budget_with(spend=files, ledger_usd=1.20).snapshot()
    assert s["ok"] and s["errors"] == []
    assert s["ledger_usd"] == pytest.approx(1.20) and s["spend_files_usd"] == pytest.approx(1.35)
    assert s["floor_usd"] == pytest.approx(1.35)
    assert s["remaining_total_usd"] == pytest.approx(10.0 - 1.35)
    s = budget_with(spend=files, ledger_usd=2.0).snapshot()
    assert s["floor_usd"] == pytest.approx(2.0)


def test_floor_adds_unrecorded_editor_spend_to_a_larger_ledger(budget_with):
    """Worktrees go after merge (with their spend files), so the ledger usually leads the files;
    a settled editor run the ledger does not list yet must still count toward the stop."""
    spend = [{"out_dir": "t8-old-1", "usd": 3.95},
             {"out_dir": "editor-0001-20261222T010203Z", "usd": 0.05}]  # fmt: skip
    s = budget_with(spend=spend, ledger_usd=5.0).snapshot()
    assert s["spend_files_usd"] == pytest.approx(4.0)
    assert s["unrecorded"] == [{"out_dir": "editor-0001-20261222T010203Z", "usd": 0.05}]
    assert s["floor_usd"] == pytest.approx(5.05)
    body = "| 2026-12-22 | editor | editor-0001-20261222T010203Z | 0.05 |"
    s = budget_with(spend=spend, ledger_usd=5.05, ledger_body=body).snapshot()
    assert s["unrecorded"] == [] and s["floor_usd"] == pytest.approx(5.05)


def test_spend_copies_count_once(budget_with):
    dup = {"out_dir": "a-1", "usd": 1.0}
    s = budget_with(spend=[dup, dup], ledger_usd=0.5).snapshot()
    assert s["spend_files_usd"] == pytest.approx(1.0)


def test_no_spend_files_is_zero_not_an_error(budget_with):
    s = budget_with(ledger_usd=0.25).snapshot()
    assert s["ok"] and s["spend_files_usd"] == 0.0 and s["floor_usd"] == pytest.approx(0.25)


@pytest.mark.parametrize(
    "kw",
    [
        {"ledger_usd": None},  # the header is missing
        {"ledger": False},  # no ledger file at all
        {"raw_spend": "not json"},  # one bad spend line
        {"raw_spend": json.dumps({"out_dir": "x", "usd": -1})},
        {"raw_spend": '{"out_dir": "x", "usd": NaN}'},  # Python's json reads NaN
        {"raw_spend": '{"out_dir": "x", "usd": 1e999}'},  # and this as inf
    ],
)
def test_unreadable_ledger_or_spend_file_refuses(budget_with, kw):
    b = budget_with(spend=[{"out_dir": "a-1", "usd": 0.1}], **kw)
    s = b.snapshot()
    assert s["ok"] is False and s["errors"]
    assert s["floor_usd"] is None and s["remaining_total_usd"] is None
    assert s["remaining_editor_usd"] is None
    why = b.refusal(0.01, 0.05)
    assert why is not None and "예산" in why


def test_worst_over_the_job_cap(budget_with):
    why = budget_with().refusal(0.06, 0.05)
    assert why is not None and "비용 상한" in why


def test_ten_usd_stop(budget_with):
    b = budget_with(ledger_usd=9.96)
    assert b.snapshot()["floor_usd"] == pytest.approx(9.96)
    why = b.refusal(0.04995, 0.05)
    assert why is not None and "10" in why
    assert budget_with(ledger_usd=9.95).refusal(0.04995, 0.05) is None
    assert TOTAL_STOP_USD == 10.0


def test_ten_usd_stop_counts_reservations(budget_with):
    b = budget_with(ledger_usd=9.92, reserved=[{"job": "0001", "worst_usd": 0.05}])
    assert b.snapshot()["reserved_usd"] == pytest.approx(0.05)
    why = b.refusal(0.04995, 0.05)
    assert why is not None and "10" in why


def test_editor_cap(budget_with):
    b = budget_with(spend=[{"out_dir": "editor-0001-20261222T010203Z", "usd": 0.47}])
    s = b.snapshot()
    assert s["editor_used_usd"] == pytest.approx(0.47) and s["editor_cap_usd"] == 0.50
    assert s["remaining_editor_usd"] == pytest.approx(0.03)
    why = b.refusal(0.04995, 0.05)
    assert why is not None and "편집기 상한" in why
    ok = budget_with(spend=[{"out_dir": "editor-0001-20261222T010203Z", "usd": 0.45}])
    assert ok.refusal(0.04995, 0.05) is None


def test_editor_cap_follows_the_config(budget_with):
    b = budget_with(spend=[{"out_dir": "editor-0001-x", "usd": 0.47}], budget_usd=1.0)
    assert b.snapshot()["editor_cap_usd"] == 1.0 and b.refusal(0.04995, 0.05) is None


def test_editor_use_ignores_custom_phase_rules(budget_with):
    b = budget_with(
        spend=[{"out_dir": "editor-0003-20261222T010203Z", "usd": 0.02}],
        phase_rules=[PhaseRule("*", "P0")],
    )
    assert b.snapshot()["editor_used_usd"] == pytest.approx(0.02)


def test_editor_use_counts_only_editor_out_dirs(budget_with):
    spend = [{"out_dir": "editor-0001-a", "usd": 0.02}, {"out_dir": "t8-editor-x", "usd": 0.3},
             {"out_dir": "p1-train", "usd": 0.4, "phase": "editor"}]  # fmt: skip
    assert budget_with(spend=spend).snapshot()["editor_used_usd"] == pytest.approx(0.02)


def test_reserved_counts_unsettled_jobs(budget_with):
    reserved = [{"job": "0001", "worst_usd": 0.04994}, {"job": "0002", "worst_usd": 0.06}]
    b = budget_with(spend=[{"out_dir": "editor-0000-a", "usd": 0.35}], reserved=reserved)
    s = b.snapshot()
    assert s["reserved_usd"] == pytest.approx(0.10994)
    assert s["editor_reserved_usd"] == pytest.approx(0.10994)
    assert s["remaining_editor_usd"] == pytest.approx(0.50 - 0.35 - 0.10994)
    assert s["remaining_total_usd"] == pytest.approx(10.0 - 0.35 - 0.10994)
    assert b.refusal(0.04995, 0.05) is not None  # 0.35 + 0.11 + 0.05 > 0.50
    assert budget_with(reserved=reserved).refusal(0.04995, 0.05) is None


def test_a_bad_reservation_refuses(budget_with):
    b = budget_with(reserved=[{"job": "0001", "worst_usd": math.nan}])
    assert b.snapshot()["ok"] is False and b.refusal(0.01, 0.05) is not None


def test_non_finite_worst_refuses(budget_with):
    b = budget_with()
    for worst, cap in ((math.nan, 0.05), (0.01, math.nan), (-0.01, 0.05)):
        assert b.refusal(worst, cap) is not None


def test_unrecorded_editor_lines(budget_with):
    spend = [{"out_dir": "editor-0001-20261222T010203Z", "usd": 0.04},
             {"out_dir": "editor-0002-20261222T020304Z", "usd": 0.03},
             {"out_dir": "t8-slow-1", "usd": 0.5}]  # fmt: skip
    body = "| 2026-12-22 | editor | editor-0001-20261222T010203Z | 0.04 |"
    s = budget_with(spend=spend, ledger_usd=0.54, ledger_body=body).snapshot()
    assert s["unrecorded"] == [{"out_dir": "editor-0002-20261222T020304Z", "usd": 0.03}]


def test_snapshot_shape(budget_with):
    s = budget_with().snapshot()
    assert set(s) == {"ok", "errors", "ledger_usd", "spend_files_usd", "floor_usd",
                      "reserved_usd", "editor_cap_usd", "editor_used_usd", "editor_reserved_usd",
                      "remaining_total_usd", "remaining_editor_usd", "job_default_usd",
                      "job_max_usd", "unrecorded", "estimates", "estimated_usd",
                      "editor_logged_usd", "logged_gone_usd"}  # fmt: skip
    assert s["job_max_usd"] == 0.25 and s["job_default_usd"] == 0.05


def test_snapshot_is_not_stale(budget_with, tmp_path):
    """A spend line written after the last read counts at once (the spend section's cache
    would hide it for scan_ttl_seconds, and a job's reservation is released by then)."""
    b = budget_with(ledger_usd=0.0)
    assert b.snapshot()["spend_files_usd"] == 0.0
    p = tmp_path / "roots" / "wt" / "build" / "modal" / "spend.jsonl"
    p.write_text(json.dumps({"out_dir": "editor-0001-a", "usd": 0.04}) + "\n")
    assert b.snapshot()["spend_files_usd"] == pytest.approx(0.04)


# --- config: the editor phase -----------------------------------------------------------------


def test_editor_phase_rule_comes_first():
    assert EDITOR_PHASE_RULE == PhaseRule("*/editor-*", "editor")
    assert parse({}).phase_rules[0] == EDITOR_PHASE_RULE
    assert parse({}).budget_phases["editor"] == 0.50
    custom = parse({"spend": {"phase_rule": [{"match": "*", "phase": "P0"}]}})
    assert custom.phase_rules == [EDITOR_PHASE_RULE, PhaseRule("*", "P0")]
    assert parse({"spend": {"phase_rule": []}}).phase_rules == [EDITOR_PHASE_RULE]


# --- the route ------------------------------------------------------------------------------


@pytest.fixture
def client(tree):
    pytest.importorskip("starlette")
    from starlette.testclient import TestClient

    from dashboard.app import build

    data = {
        "paths": {"roots": [str(tree / "roots" / "*")], "state": str(tree / "none.json"),
                  "ledger": [str(tree / "roots" / "wt-a" / "docs" / "ledger.md")]},
        "editor": {"enabled": True, "origin": "https://trabec.tail1234.ts.net",
                   "allowed_logins": ["owner@github"], "repo": str(tree / "roots" / "wt-a")},
    }  # fmt: skip
    return TestClient(build(Service(parse(data), prs=PrCache(None, runner=lambda a: "[]"))))


def test_api_budget_shape(client):
    r = client.get("/api/editor/budget")
    assert r.status_code == 200
    s = r.json()
    assert {"ok", "errors", "floor_usd", "reserved_usd", "editor_cap_usd", "editor_used_usd",
            "remaining_total_usd", "remaining_editor_usd", "job_default_usd", "job_max_usd",
            "unrecorded"} <= set(s)  # fmt: skip
    # the fixture's wt-b spend file has a bad line and a negative one: fail closed
    assert s["ok"] is False and s["errors"]
    assert s["ledger_usd"] == pytest.approx(0.1373) and s["reserved_usd"] == 0.0
    assert s["editor_cap_usd"] == 0.50 and s["job_max_usd"] == 0.25


def test_api_budget_is_404_when_disabled(tree):
    pytest.importorskip("starlette")
    from starlette.testclient import TestClient

    from dashboard.app import build

    data = {"paths": {"roots": [str(tree / "roots" / "*")], "state": str(tree / "none.json")}}
    c = TestClient(build(Service(parse(data), prs=PrCache(None, runner=lambda a: "[]"))))
    assert c.get("/api/editor/budget").status_code == 404


def test_an_empty_job_queue_is_kept(tree):
    """A queue with `__len__` is falsy while empty (at startup); the routes must still use it."""
    pytest.importorskip("starlette")
    from starlette.applications import Starlette
    from starlette.testclient import TestClient

    from dashboard.editor.routes import editor_routes

    class EmptyQueue:
        rows: list[dict] = []

        def __len__(self):
            return len(self.rows)

        def reserved(self):
            return list(self.rows)

        def estimates(self):
            return []

    data = {
        "paths": {"roots": [str(tree / "roots" / "wt-a")], "state": str(tree / "none.json"),
                  "ledger": [str(tree / "roots" / "wt-a" / "docs" / "ledger.md")]},
        "editor": {"enabled": True, "origin": "https://trabec.tail1234.ts.net",
                   "allowed_logins": ["owner@github"], "repo": str(tree / "roots" / "wt-a")},
    }  # fmt: skip
    queue = EmptyQueue()
    assert not queue
    service = Service(parse(data), prs=PrCache(None, runner=lambda a: "[]"))
    c = TestClient(Starlette(routes=editor_routes(service, jobs=queue)))
    assert c.get("/api/editor/budget").json()["reserved_usd"] == 0.0
    queue.rows = [{"job": "0001", "worst_usd": 0.04994}]  # reserved after the routes were built
    assert c.get("/api/editor/budget").json()["reserved_usd"] == pytest.approx(0.04994)


def test_an_os_error_while_reading_spend_fails_closed(budget_with, monkeypatch):
    """E.g. PermissionError from `Path.is_file()` under an unsearchable directory (3.12)."""
    import dashboard.editor.budget as budget_mod

    def boom(*a, **k):
        raise PermissionError(13, "Permission denied", "/x/build/modal/spend.jsonl")

    b = budget_with(spend=[{"out_dir": "a-1", "usd": 0.1}], ledger_usd=0.1)
    monkeypatch.setattr(budget_mod, "collect_spend", boom)
    s = b.snapshot()
    assert s["ok"] is False and s["floor_usd"] is None
    assert any("지출 파일을 읽지 못했습니다" in e for e in s["errors"])
    assert b.refusal(0.01, 0.05) is not None


@pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0,
    reason="root reads a chmod-0 folder anyway (Modal containers run as root)",
)
def test_an_unsearchable_root_fails_closed(budget_with, tmp_path):
    b = budget_with(spend=[{"out_dir": "a-1", "usd": 0.1}], ledger_usd=0.1)
    modal = tmp_path / "roots" / "wt" / "build"
    modal.chmod(0)
    try:
        s = b.snapshot()
    finally:
        modal.chmod(0o755)
    assert s["ok"] is False and s["errors"]


def test_unrecorded_matches_whole_run_ids_not_substrings(budget_with):
    """The floor counts unrecorded lines, so a run that only shares a prefix with a recorded one
    must stay unrecorded; a run named as an id, in backticks or as a path is recorded."""
    spend = [
        {"out_dir": "editor-0001-20261222T01", "usd": 0.01},  # a prefix of a recorded one
        {"out_dir": "editor-0002-20261222T020304Z", "usd": 0.02},  # recorded as a path
        {"out_dir": "editor-0003-20261222T030405Z", "usd": 0.03},  # in backticks
        {"out_dir": "editor-0004-20261222T040506Z", "usd": 0.04},  # only with a suffix
        {"out_dir": "editor-0005-20261222T050607Z", "usd": 0.05},  # a bare id in a cell
        {"out_dir": "editor-0006-20261222T060708Z", "usd": 0.06},  # ends a sentence
        {"out_dir": "editor-0007-20261222T070809Z", "usd": 0.07},  # only with ".json"
    ]
    body = "\n".join([
        "| editor | editor-0001-20261222T010203Z | 0.01 |",
        "evidence: build/modal/editor-0002-20261222T020304Z/case-00/run/history.json",
        "rerun of `editor-0003-20261222T030405Z`.",
        "| editor | editor-0004-20261222T040506Z-retry | 0.04 |",
        "| editor | editor-0005-20261222T050607Z | 0.05 |",
        "Ran editor-0006-20261222T060708Z.",
        "see editor-0007-20261222T070809Z.json",
    ])  # fmt: skip
    s = budget_with(spend=spend, ledger_usd=1.0, ledger_body=body).snapshot()
    assert [u["out_dir"] for u in s["unrecorded"]] == [
        "editor-0001-20261222T01",
        "editor-0004-20261222T040506Z",
        "editor-0007-20261222T070809Z",
    ]


@pytest.mark.parametrize(
    "kw, expected",
    [
        ({"ledger": False}, "원장: 원장 파일을 찾지 못했습니다"),
        ({"ledger_usd": None}, "원장: 원장 머리에 'Modal spend so far' 줄이 없습니다"),
        ({"raw_spend": "not json"},
         "지출 기록 wt/build/modal/spend.jsonl 2번째 줄: JSON이 아닙니다"),
        ({"raw_spend": '{"out_dir": "x", "usd": NaN}'},
         "지출 기록 wt/build/modal/spend.jsonl 2번째 줄: usd 값이 올바르지 않습니다 (nan)"),
        ({"raw_spend": json.dumps({"out_dir": "x", "usd": -1})},
         "지출 기록 wt/build/modal/spend.jsonl 2번째 줄: usd가 음수입니다 (-1)"),
        ({"raw_spend": "[1]"}, "지출 기록 wt/build/modal/spend.jsonl 2번째 줄: 객체가 아닙니다"),
    ],
)  # fmt: skip
def test_errors_are_korean(budget_with, kw, expected):
    b = budget_with(spend=[{"out_dir": "a-1", "usd": 0.1}], **kw)
    assert b.snapshot()["errors"] == [expected]
    assert b.refusal(0.01, 0.05) == f"예산을 확인할 수 없어 실행하지 않습니다: {expected}"


def test_a_spend_file_read_error_is_korean():
    from dashboard.editor.budget import spend_error_ko

    msg = spend_error_ko("wt/build/modal/spend.jsonl: too big")
    assert msg == "지출 기록 wt/build/modal/spend.jsonl: 읽지 못했습니다: too big"


# --- estimates: jobs that ended with no spend line (Task 11 review I2) ---------------------------

EST = {"job": "0003", "out_dir": "editor-0003-20261222T010203Z", "usd": 0.04994}


def test_an_estimate_counts_on_both_sides_of_the_floor_and_in_editor_use(budget_with):
    files = [{"out_dir": "a-1", "usd": 1.35}]
    s = budget_with(spend=files, ledger_usd=1.20, estimates=[EST]).snapshot()
    assert s["ok"] and s["estimated_usd"] == pytest.approx(0.04994)
    assert s["floor_usd"] == pytest.approx(1.35 + 0.04994)  # files side
    assert s["editor_used_usd"] == pytest.approx(0.04994)
    s = budget_with(spend=files, ledger_usd=2.0, estimates=[EST]).snapshot()
    assert s["floor_usd"] == pytest.approx(2.0 + 0.04994)  # ledger side
    b = budget_with(ledger_usd=9.96, estimates=[EST])
    assert "총 정지선" in b.refusal(0.01, 0.05)


def test_a_late_spend_line_replaces_the_estimate(budget_with):
    line = {"out_dir": EST["out_dir"], "usd": 0.02, "complete": False}
    s = budget_with(spend=[line], ledger_usd=1.0, estimates=[EST]).snapshot()
    assert s["estimates"] == [] and s["estimated_usd"] == 0.0
    assert s["floor_usd"] == pytest.approx(1.02) and s["editor_used_usd"] == pytest.approx(0.02)


def test_a_ledger_mention_removes_the_estimate(budget_with):
    body = f"| 2026-12-22 | editor | {EST['out_dir']} | 0.04994 (estimate) |"
    s = budget_with(ledger_usd=1.05, ledger_body=body, estimates=[EST]).snapshot()
    assert s["estimates"] == [] and s["floor_usd"] == pytest.approx(1.05)
    no_dir = {"job": "0004", "out_dir": None, "usd": 0.04994}
    s = budget_with(ledger_usd=1.0, estimates=[no_dir]).snapshot()
    assert s["floor_usd"] == pytest.approx(1.04994)
    s = budget_with(ledger_usd=1.05, ledger_body="editor-0004 crashed before Modal (0.05).",
                    estimates=[no_dir]).snapshot()  # fmt: skip
    assert s["estimates"] == [] and s["floor_usd"] == pytest.approx(1.05)


def test_a_bad_estimate_refuses(budget_with):
    s = budget_with(estimates=[{"job": "0005", "out_dir": None, "usd": float("nan")}]).snapshot()
    assert not s["ok"] and "추정 지출" in s["errors"][0]


def test_a_job_ending_during_a_snapshot_is_counted_at_least_once(budget_with, monkeypatch):
    """The job's spend line appears and its reservation goes while the files are being read:
    the snapshot read the queue first, so the job's money is still in it (Task 11 N3)."""
    b = budget_with(ledger_usd=1.0, reserved=[{"job": "0001", "worst_usd": 0.05}])
    spend_file = b.service.roots()[0].path / "build" / "modal" / "spend.jsonl"
    read = b._spend

    def files_then_the_job_ends():
        out = read()
        spend_file.write_text(json.dumps({"out_dir": "editor-0001-20261222T000000Z",
                                          "usd": 0.03, "date": "x"}) + "\n")  # fmt: skip
        b.jobs.rows = []  # released after its line was written
        return out

    monkeypatch.setattr(b, "_spend", files_then_the_job_ends)
    s = b.snapshot()
    assert s["floor_usd"] + s["reserved_usd"] >= 1.0 + 0.03
    assert s["reserved_usd"] == pytest.approx(0.05)


def test_the_spend_card_headline_is_the_budget_floor(budget_with):
    """The research page's headline and the editor's floor come from one rule (spend.floor), so
    the two cannot drift: with no job estimates they are the same number."""
    from dashboard.spend import collect_spend

    spend = [{"out_dir": "t8-old-1", "usd": 3.95},
             {"out_dir": "editor-0001-20261222T010203Z", "usd": 0.05}]  # fmt: skip
    for ledger_usd in (5.0, 1.0):
        b = budget_with(spend=spend, ledger_usd=ledger_usd)
        c = b.service.config
        page = collect_spend(b.service.roots(), b.service.guard, c.budget_total_usd,
                             c.budget_phases, c.phase_rules, c.ledger_paths())  # fmt: skip
        assert b.snapshot()["floor_usd"] == pytest.approx(page["floor"]["usd"])


# --- the editor's own spend log ------------------------------------------------------------------

ED = "editor-0003-20261222T010203Z"


def _logged(job="0003", out_dir=ED, usd=0.30, estimate=False, repo="/r/wt"):
    return {"job": job, "repo": repo, "out_dir": out_dir, "usd": usd, "estimate": estimate}


def test_editor_use_outlives_a_removed_worktree(budget_with, tmp_path):
    """The spend lines of a worktree removed after merge are gone; the editor's log of what its
    jobs spent is not, so the editor cap still counts them."""
    log = tmp_path / "state" / "editor-spend.jsonl"
    b = budget_with(spend=[{"out_dir": ED, "usd": 0.30}], ledger_usd=1.0, spend_log=log)
    b.log_spend(_logged())
    assert b.snapshot()["editor_used_usd"] == pytest.approx(0.30)
    b = budget_with(ledger_usd=1.0, spend_log=log)  # the worktree and its spend file are gone
    s = b.snapshot()
    assert s["ok"] and s["editor_used_usd"] == pytest.approx(0.30), s
    assert s["remaining_editor_usd"] == pytest.approx(0.20)
    assert "편집기 상한" in b.refusal(0.21, 0.25)


def test_the_log_never_lowers_what_the_files_say(budget_with, tmp_path):
    log = tmp_path / "editor-spend.jsonl"
    files = [{"out_dir": ED, "usd": 0.30}, {"out_dir": "editor-0004-20261222T020000Z", "usd": 0.1}]
    b = budget_with(spend=files, spend_log=log)
    b.log_spend(_logged(usd=0.20))  # less than its line says: the line wins
    assert b.snapshot()["editor_used_usd"] == pytest.approx(0.40)
    assert budget_with(spend=files).snapshot()["editor_used_usd"] == pytest.approx(0.40)


def test_runs_only_logged_and_runs_only_in_the_files_add_up(budget_with, tmp_path):
    """One run is only in the log (its worktree is gone), another only in the files, a third only
    an estimate of the queue (neither logged): different money, so editor use is their sum, not
    the larger of the log and the files."""
    log = tmp_path / "editor-spend.jsonl"
    b = budget_with(spend=[{"out_dir": "editor-0004-20261222T020000Z", "usd": 0.2}],
                    estimates=[{"job": "0005", "out_dir": None, "usd": 0.05}],
                    ledger_usd=1.0, spend_log=log)  # fmt: skip
    b.log_spend(_logged(usd=0.20))
    s = b.snapshot()
    assert s["editor_used_usd"] == pytest.approx(0.45), s
    assert s["floor_usd"] == pytest.approx(1.45)
    assert "편집기 상한" in b.refusal(0.06, 0.25)


def test_a_logged_estimate_gives_way_to_its_spend_line_while_there_is_one(budget_with, tmp_path):
    log = tmp_path / "editor-spend.jsonl"
    b = budget_with(spend=[{"out_dir": ED, "usd": 0.02}], spend_log=log)
    b.log_spend(_logged(usd=0.04994, estimate=True))
    assert b.snapshot()["editor_used_usd"] == pytest.approx(0.02)
    b = budget_with(spend_log=log)  # the line is gone with its worktree: the estimate counts
    assert b.snapshot()["editor_used_usd"] == pytest.approx(0.04994)
    b.log_spend(_logged(job="0009", out_dir=None, usd=0.05, estimate=True))  # never got a folder
    b.log_spend(_logged(job="0009", out_dir=None, usd=0.05, estimate=True))  # logged twice: once
    assert b.snapshot()["editor_used_usd"] == pytest.approx(0.04994 + 0.05)


def test_a_broken_spend_log_refuses(budget_with, tmp_path):
    log = tmp_path / "editor-spend.jsonl"
    b = budget_with(spend_log=log)
    assert b.snapshot()["ok"] and b.snapshot()["editor_used_usd"] == 0.0  # no log yet: nothing
    log.write_text('{"job": "0001", "usd": "x"}\nnot json\n')
    s = b.snapshot()
    assert s["ok"] is False and any("편집기 지출 기록" in e for e in s["errors"]), s
    assert b.refusal(0.01, 0.05) is not None


def test_the_log_is_the_editors_state_dir_when_the_editor_is_on(tmp_path):
    from dashboard.editor.budget import default_spend_log

    data = {"paths": {"roots": [str(tmp_path)], "state": str(tmp_path / "s.json")},
            "editor": {"enabled": True, "origin": "https://trabec.tail1234.ts.net",
                       "allowed_logins": ["owner@github"], "repo": str(tmp_path),
                       "passkey_dir": str(tmp_path / "k")}}  # fmt: skip
    cfg = parse(data).editor
    assert default_spend_log(cfg) == tmp_path / "k" / "editor-spend.jsonl"
    service = Service(parse(data), prs=PrCache(None, runner=lambda a: "[]"))
    assert Budget(service, cfg, FakeJobs()).spend_log == tmp_path / "k" / "editor-spend.jsonl"
    off = parse({"paths": data["paths"]}).editor
    assert default_spend_log(off) is None


@pytest.mark.parametrize("ledger_usd, body, files", [
    (1.0, "", [{"out_dir": "t8-slow-1", "usd": 1.0}]),  # the ledger side wins, ED unrecorded
    (1.30, f"| editor | {ED} | 0.30 |", [{"out_dir": "t8-slow-1", "usd": 1.0}]),  # ED recorded
    (1.0, "", [{"out_dir": "t8-slow-1", "usd": 2.0}]),  # the files side wins
])  # fmt: skip
def test_removing_the_worktree_never_lowers_the_total_floor(budget_with, tmp_path, ledger_usd,
                                                              body, files):  # fmt: skip
    """The 10 USD floor reads the editor's log too. The root holding
    an editor job's spend line is removed: the floor, the editor use and the refusals stay."""
    import shutil

    log = tmp_path / "state" / "editor-spend.jsonl"
    b = budget_with(spend=files, ledger_usd=ledger_usd, ledger_body=body, spend_log=log)
    ed = tmp_path / "roots" / "wt-ed" / "build" / "modal"
    ed.mkdir(parents=True)
    (ed / "spend.jsonl").write_text(json.dumps({"date": "x", "out_dir": ED, "usd": 0.30}) + "\n")
    before_log = b.snapshot()
    b.log_spend(_logged())
    before = b.snapshot()
    assert before["floor_usd"] == pytest.approx(before_log["floor_usd"])  # the log lowers nothing
    shutil.rmtree(tmp_path / "roots" / "wt-ed")
    after = b.snapshot()
    assert after["ok"], after
    assert after["floor_usd"] == pytest.approx(before["floor_usd"]), (before, after)
    assert after["editor_used_usd"] == pytest.approx(before["editor_used_usd"])
    assert after["remaining_total_usd"] == pytest.approx(before["remaining_total_usd"])


def test_a_gone_logged_estimate_counts_once_in_the_floor(budget_with, tmp_path):
    log = tmp_path / "editor-spend.jsonl"
    est = {"job": "0009", "out_dir": None, "usd": 0.05}
    b = budget_with(ledger_usd=1.0, estimates=[est], spend_log=log)
    b.log_spend(_logged(job="0009", out_dir=None, usd=0.05, estimate=True))
    assert b.snapshot()["floor_usd"] == pytest.approx(1.05)  # the queue's and the log's: once
    b = budget_with(ledger_usd=1.0, spend_log=log)  # the record went with the worktree
    assert b.snapshot()["floor_usd"] == pytest.approx(1.05)
    b = budget_with(ledger_usd=1.05, ledger_body="editor-0009 crashed (0.05).", spend_log=log)
    assert b.snapshot()["floor_usd"] == pytest.approx(1.05)  # named by the ledger: in its total


# --- the research page's headline reads the same log ---------------------------------------------

GONE_EST = "editor-0005-20261222T050607Z"


@pytest.mark.parametrize("ledger_usd, body, files", [
    (1.0, "", [{"out_dir": "t8-slow-1", "usd": 1.0}]),  # the ledger side wins
    (1.0, "", [{"out_dir": "t8-slow-1", "usd": 2.0}]),  # the files side wins
    (1.0, "", []),  # no spend file is left at all
    (1.35, f"| {ED} | 0.30 |\n| {GONE_EST} | 0.05 |", []),  # the ledger names both
    (1.0, "", [{"out_dir": ED, "usd": 0.30}]),  # ED's line is still there: once
    (1.0, "", [{"out_dir": GONE_EST, "usd": 0.02}]),  # an estimate gives way to its line
])  # fmt: skip
@pytest.mark.parametrize("enabled", [True, False])
def test_the_headline_counts_the_editor_log_as_the_budget_does(budget_with, tmp_path, ledger_usd,
                                                               body, files, enabled):  # fmt: skip
    """`Service.spend` (the page's headline) and the budget give the same total, whichever runs
    are only in the log; the log lies in passkey_dir, and money stays spent with the editor off."""
    import dataclasses

    log = tmp_path / "state" / "editor-spend.jsonl"
    b = budget_with(spend=files, ledger_usd=ledger_usd, ledger_body=body, spend_log=log)
    b.log_spend(_logged())
    b.log_spend(_logged())  # logged twice: once
    b.log_spend(_logged(job="0005", out_dir=GONE_EST, usd=0.05, estimate=True))
    cfg = b.service.config
    cfg = dataclasses.replace(cfg, editor=dataclasses.replace(
        cfg.editor, passkey_dir=str(log.parent), enabled=enabled))  # fmt: skip
    page = Service(cfg, prs=PrCache(None, runner=lambda a: "[]")).spend()
    s = b.snapshot()
    assert s["ok"] and page["errors"] == [], (s["errors"], page["errors"])
    assert page["floor"]["usd"] == pytest.approx(s["floor_usd"])
    gone = sum(u for d, u in ((ED, 0.30), (GONE_EST, 0.05))
               if d not in body and d not in [f["out_dir"] for f in files])  # fmt: skip
    side = ledger_usd + gone + sum(f["usd"] for f in files if f["out_dir"].startswith("editor-"))
    records = sum(f["usd"] for f in files) + gone
    assert page["floor"]["usd"] == pytest.approx(max(side, records))
    # the records' own total stays the spend files'
    assert (page["total"]["spent_usd"] or 0.0) == pytest.approx(sum(f["usd"] for f in files))


def test_a_broken_log_is_named_on_the_page(budget_with, tmp_path):
    import dataclasses

    b = budget_with(ledger_usd=1.0)
    (tmp_path / "editor-spend.jsonl").write_text("not json\n")
    cfg = b.service.config
    editor = dataclasses.replace(cfg.editor, passkey_dir=str(tmp_path))
    cfg = dataclasses.replace(cfg, editor=editor)
    page = Service(cfg, prs=PrCache(None, runner=lambda a: "[]")).spend()
    assert page["floor"]["usd"] == pytest.approx(1.0)
    assert len(page["errors"]) == 1 and "편집기 지출 기록" in page["errors"][0]
