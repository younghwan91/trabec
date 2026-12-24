"""The 지출 view's pure helpers (dashboard/web/spend.js, run under node): which caps get a sentence,
what has a place on the time axis, and what the run list keeps and in which order."""

import json
import re
import shutil
import subprocess

import pytest

from tests.dashboard.page_src import page_js

NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="needs node")

NAMES = ("isNum", "fmtUsd", "fmtMoney", "spendSum", "runTitle", "ratio",
         "PHASE_KO", "SPEND_WARN", "spendLevel",
         "spendAlerts", "spendRoom",
         "spendStep", "spendDate", "spendTimeline", "phaseRows", "SPEND_NONE",
         "spendParts", "spendIn", "spendRun", "spendDevice", "spendPhase", "SPEND_SORT",
         "spendRows", "spendGaps", "spendFind")  # fmt: skip


def _js(expr: str):
    src, decls = page_js(), []
    for n in NAMES:
        m = re.search(rf"^function {n}\(.*?^\}}$", src, re.M | re.S) or re.search(
            rf"^const {n} = .*;(?:  //.*)?$", src, re.M
        )
        assert m, n
        decls.append(m.group(0))
    code = "\n".join(decls) + f"\nconsole.log(JSON.stringify({expr}));"
    out = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def _alerts(total: dict, rows: list[dict]) -> list[dict]:
    return _js(f"spendAlerts({json.dumps(total)}, {json.dumps(rows)})")


def test_a_cap_gets_a_sentence_from_80_percent():
    """79.9 % says nothing; just under the cap never reads as 100 %; over comes before nearly; at
    the cap is not over; an estimate says so; a ledger that names another cap is quoted."""
    total = {"used": 7.99, "cap": 10.0, "estimate": False}
    rows = [
        {"key": "P1", "phase": "P1", "used": 4.97, "cap": 5.0, "estimate": True, "ledgerCap": 5.0},
        {"key": "P0", "phase": "P0", "used": 5.58, "cap": 3.3, "estimate": False, "ledgerCap": 5.6},
        {"key": "P2", "phase": "P2", "used": 3.0, "cap": 3.0, "estimate": False},
        {"key": "P3", "phase": "P3", "used": 1.0, "cap": None, "estimate": False},
        {"phase": "예비", "used": None, "cap": 0.75, "estimate": False},
    ]
    assert _alerts(total, rows) == [
        {"key": "P0", "level": "bad", "text": "P0 지출이 상한 3.30 USD를 2.28 USD 넘었습니다. "
                                 "원장에는 상한이 5.60 USD로 적혀 있습니다."},
        {"key": "P1", "level": "warn", "text": "P1 지출이 상한의 99%입니다. "
                                                "상한까지 0.03 USD 남았습니다 (추정)."},
        {"key": "P2", "level": "warn", "text": "P2 지출이 상한 3.00 USD에 닿았습니다."},
    ]  # fmt: skip
    assert _alerts({**total, "used": 8.0}, [])[0]["text"].startswith("전체 지출이 상한의 80%")


def test_the_rooms_under_the_caps_are_not_money_to_spend():
    """P1 alone has more room under its cap than the total leaves: the page says once what is left.
    A phase over its cap takes nothing off the others' room; rooms that fit the total say
    nothing."""
    rows = [{"used": 5.58, "cap": 3.3}, {"used": 2.23, "cap": 5.0}, {"used": 0.03, "cap": 3.0}]

    def said(used, cap, phases=rows):
        total = {"used": used, "cap": cap}
        return _js(f"spendRoom({json.dumps(total)}, {json.dumps(phases)})")

    assert "모든 단계를 합해 2.15 USD" in said(7.85, 10.0)
    assert "더 쓸 수 있는 돈은 없습니다" in said(10.4, 10.0)
    assert said(7.85, 20.0) is None and said(7.85, None) is None
    assert said(7.85, 10.0, [{"used": 0, "cap": None}]) is None


def test_dates_the_runner_and_people_write():
    got = _js('["20261220T150126Z", "2026-12-20", "2026-12-20T15:01:26Z", null, "x", "20261399T0"]'
              ".map(spendDate)")  # fmt: skip
    assert got[0] == {"t": 1797778886000, "day": False} and got[2] == got[0]
    assert got[1] == {"t": 1797692400000, "day": True}  # midnight in Korea
    assert got[3:] == [None, None, None]


def test_money_without_a_date_is_the_base_and_never_a_point():
    entries = [
        {"out_dir": "b", "date": "20261221T000000Z", "usd": 0.5, "estimate": True},
        {"out_dir": "a", "date": "20261220T000000Z", "usd": 0.25, "estimate": False},
        {"out_dir": "c", "date": None, "usd": 0.25, "estimate": True},
    ]
    line = _js(f"spendTimeline({json.dumps(entries)}, 5)")
    assert (line["undated"], line["dateless"], line["sum"]) == (4.25, 0.25, 0.75)
    assert [(p["e"]["out_dir"], p["total"]) for p in line["points"]] == [("a", 4.5), ("b", 5.0)]
    assert line["estimate"] and line["undatedEstimate"]
    none = _js("spendTimeline([], 2.2)")
    assert none["points"] == [] and none["undated"] == 2.2 and none["dateless"] == 0


def test_the_run_list_filters_and_sorts():
    entries = [
        {"out_dir": "run-h10-20261220T000000Z", "date": "20261220T000000Z", "gpu": "T4",
         "usd": 0.1, "phase": "P0"},
        {"out_dir": "run-h2-20261221T000000Z", "date": "20261221T000000Z", "gpu": "none",
         "cpu": 8, "usd": 0.3, "phase": "editor"},
        {"out_dir": "old", "date": None, "gpu": "T4", "usd": 0.2, "phase": None},
    ]  # fmt: skip
    opts = ['{by: "date", dir: -1}', '{by: "run", dir: 1}', '{by: "usd", dir: -1}',
            '{q: "T4 run"}', '{q: "편집기 cpu"}', '{phase: "P0"}', '{phase: "?"}']  # fmt: skip
    got = _js(f"[{', '.join(opts)}].map(o => spendFind({json.dumps(entries)}, o).map(spendRun))")
    assert got == [["run-h2", "run-h10", "old"], ["old", "run-h2", "run-h10"],
                   ["run-h2", "old", "run-h10"], ["run-h10"], ["run-h2"], ["run-h10"],
                   ["old"]]  # fmt: skip


def test_a_cell_is_worth_a_round_amount():
    assert _js("[10, 12.4, 0.5].map(v => +spendStep(v, 60).toFixed(4))") == [0.2, 0.5, 0.01]


def test_runs_without_a_phase_are_a_row():
    s = {"phases": [], "unassigned": {"spent_usd": 0.4, "estimate": True, "runs": 2}}
    row = _js(f"spendParts({json.dumps(s)})")[0]
    assert (row["phase"], row["used"], row["cap"], row["estimate"]) == ("미지정", 0.4, None, True)
    assert _js("spendParts({phases: [], unassigned: {spent_usd: 0}})") == []


def test_every_paid_batch_is_one_row_under_its_runs_name():
    """A spend line and a batch without one each give one row, whatever number of cases the run list
    has for them; the row takes the runs' name, and the search finds both names."""
    s = {"entries": [{"out_dir": "a-1", "usd": 0.25}], "unlisted": [{"out_dir": "b-2", "usd": 0.5}]}
    case = {"source": "modal", "out_dir": "b-2", "example": "drone_frame", "h_mm": 3}
    runs = [case, {**case, "h_mm": 6}, {**case, "source": "local"}]
    rows = f"spendRows({json.dumps(s)}, {json.dumps(runs)})"
    got = _js(f"{rows}.map(e => [e.out_dir, e.title, e.runs.length, !!e.unlisted])")
    title = "drone_frame ·\u00a0h\u00a03\u00a0mm 외 1가지"
    assert got == [["a-1", None, 0, False], ["b-2", title, 2, True]]
    assert _js(f"['drone', 'b-2', 'a-1'].map(q => spendFind({rows}, {{q}}).length)") == [1, 1, 1]
    few, over = _js(f"[spendGaps({rows}, 5), spendGaps({rows}, 0.25)]")
    assert len(few) == 1 and "1건 0.50 USD" in few[0]
    assert len(over) == 2 and "0.25 USD보다 큽니다" in over[1]
    assert _js("spendGaps([{usd: 1}], 1)") == []
