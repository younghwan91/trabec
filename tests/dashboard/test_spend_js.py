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

NAMES = ("isNum", "fmtUsd", "fmtMoney", "spendSum", "runTitle", "ratio", "KST", "SPEND_DAY",
         "spendWhen", "spendLost", "spendNoLedger", "spendUnread",
         "spendUnknown", "spendLedgerWhy", "spendListed", "spendPhaseOf", "spendTotal", "spendAsOf",
         "spendRest",
         "PHASE_KO", "SPEND_WARN", "spendLevel",
         "spendAlerts", "spendRoom",
         "spendStep", "spendDate", "spendTimeline", "phaseRows", "SPEND_NONE",
         "spendParts", "spendIn", "spendRun", "spendDevice", "spendPhase", "SPEND_SORT",
         "spendRows", "spendCost", "spendFrom", "spendGap", "spendFind")  # fmt: skip


def _js(expr: str):
    src, decls = page_js(), []
    for n in NAMES:
        m = re.search(rf"^function {n}\(.*?^\}}$", src, re.M | re.S) or re.search(
            rf"^const {n} = .*?;(?:  //[^\n]*)?$", src, re.M | re.S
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
    """79.9 % says nothing; just under the cap never reads as 100 %; at the cap is not over; a
    ledger that names another cap is quoted. R10-08: by how much a cap is passed stands in the row
    (or is the headline), so the sentence does not say it again."""
    total = {"used": 7.99, "cap": 10.0, "estimate": False}
    rows = [
        {"key": "P1", "phase": "P1", "used": 4.97, "cap": 5.0, "estimate": True, "ledgerCap": 5.0},
        {"key": "P0", "phase": "P0", "used": 5.58, "cap": 3.3, "estimate": False, "ledgerCap": 5.6},
        {"key": "P2", "phase": "P2", "used": 3.0, "cap": 3.0, "estimate": False},
        {"key": "P3", "phase": "P3", "used": 1.0, "cap": None, "estimate": False},
        {"phase": "예비", "used": None, "cap": 0.75, "estimate": False},
    ]
    assert _alerts(total, rows) == [
        {"key": "P1", "level": "warn", "text": "상한의 99%를 썼습니다."},
        {"key": "P0", "level": "bad", "text": "원장에는 상한이 5.60 USD로 적혀 있습니다."},
        {"key": "P2", "level": "warn", "text": "상한에 닿았습니다."},
    ]  # fmt: skip
    assert _alerts({**total, "used": 8.0}, []) == [
        {"key": "", "level": "warn", "text": "상한의 80%를 썼습니다."}
    ]
    least = _alerts({**total, "used": 8.0, "least": True}, [])
    assert least[0]["text"] == "적어도 상한의 80%를 썼습니다."
    assert _alerts({**total, "used": 12.0}, []) == []  # the headline is what is over


def test_the_rooms_under_the_caps_are_not_money_to_spend():
    """P1 alone has more room under its cap than the total leaves: the page says that the headline
    holds. A phase over its cap takes nothing off the others' room; rooms that fit the total say
    nothing."""
    rows = [{"used": 5.58, "cap": 3.3}, {"used": 2.23, "cap": 5.0}, {"used": 0.03, "cap": 3.0}]

    def said(used, cap, phases=rows):
        total = {"used": used, "cap": cap}
        return _js(f"spendRoom({json.dumps(total)}, {json.dumps(phases)})")

    assert "모든 단계를 합해 [남은 돈]까지만" in said(7.85, 10.0)
    assert "더 쓸 수 없습니다" in said(10.4, 10.0)
    assert said(7.85, 20.0) is None and said(7.85, None) is None
    assert said(7.85, 10.0, [{"used": 0, "cap": None}]) is None


def test_dates_the_runner_and_people_write():
    got = _js('["20261220T150126Z", "2026-12-20", "2026-12-20T15:01:26Z", null, "x", "20261399T0"]'
              ".map(spendDate)")  # fmt: skip
    assert got[0] == {"t": 1797778886000, "day": False} and got[2] == got[0]
    assert got[1] == {"t": 1797692400000, "day": True}  # midnight in Korea
    assert got[3:] == [None, None, None]


def test_the_line_holds_dated_money_only_and_starts_at_zero():
    """R7-06: the sum at a point is that of the runs up to it; the rest is an amount of its own."""
    entries = [
        {"out_dir": "b", "date": "20261221T000000Z", "usd": 0.5, "estimate": True},
        {"out_dir": "a", "date": "20261220T000000Z", "usd": 0.25, "estimate": False},
        {"out_dir": "c", "date": None, "usd": 0.25, "estimate": True},
    ]
    line = _js(f"spendTimeline({json.dumps(entries)}, 5)")
    assert (line["rest"], line["sum"], line["estimate"]) == (4.0, 0.75, True)
    assert line["bare"] == {"n": 1, "usd": 0.25, "estimate": True}
    assert [(p["e"]["out_dir"], p["total"]) for p in line["points"]] == [("a", 0.25), ("b", 0.75)]
    none = _js("spendTimeline([], 2.2)")
    assert none["points"] == [] and none["rest"] == 2.2 and none["bare"]["n"] == 0
    assert _js(f"spendTimeline({json.dumps(entries)}, null)")["rest"] == 0


LED = {"usd": 7.0, "as_of": "2026-12-23T03:02:00+09:00", "estimate": True, "error": None,
       "file_mtime": "2026-12-24T12:33:00+00:00"}  # fmt: skip
RUN = {"out_dir": "a", "date": "20261222T082504Z", "usd": 0.5, "estimate": True, "phase": "P0"}


def test_the_undated_money_says_that_later_spending_is_in_it():
    """The reader learns that spending after the last listed run is in the ledger alone. Without
    the ledger's own time, or with a run after it, the page does not say so."""

    def rest(ledger, runs=(RUN,), phase=""):
        s = {"ledger": ledger, "entries": list(runs)}
        used = 7.0
        line = f"spendTimeline({json.dumps(list(runs))}, {used})"
        return _js(f"spendRest({json.dumps(s)}, {line}, {json.dumps(phase)}, true)")

    (all_,) = rest(LED)
    assert (all_["usd"], all_["estimate"], all_["name"]) == (6.5, True, "날짜를 모르는 지출")
    assert "마지막 실행 뒤에 쓴 돈" in all_["text"]
    assert "뒤에 쓴" not in rest({**LED, "as_of": None})[0]["text"]
    assert "뒤에 쓴" not in rest(LED, [{**RUN, "date": "20261223T082504Z"}])[0]["text"]
    (p1,) = rest(LED, phase="P1")
    assert "P1" in p1["name"] and "미지정" not in p1["text"]
    guess = {**RUN, "phase_assumed": True}
    assert "[미지정]" in rest(LED, [guess], "P1")[0]["text"]
    bare = rest(LED, [{**RUN, "date": None}])
    assert [b["name"] for b in bare] == ["날짜를 모르는 지출", "날짜가 적히지 않은 실행 1건"]


def test_the_headline_says_as_of_when():
    def at(**over):
        return _js(f"spendAsOf({json.dumps({'ledger': {**LED, **over}})})")

    assert at() == "12월 23일 03:02 기준"
    assert at(as_of="2026-12-23") == "12월 23일 기준"
    assert at(as_of=None) == "원장 파일 시각 12월 24일 21:33 기준"
    assert at(usd=None) is None


def test_a_total_made_of_estimates_is_one():
    s = {"ledger": LED, "total": {"spent_usd": 1, "cap_usd": 10},
         "phases": [{"phase": "P0", "spent_usd": 0.5, "ledger_usd": 5.0, "cap_usd": 3.0}],
         "floor": {"usd": 7.0, "from": "ledger", "unrecorded": []}}  # fmt: skip

    def of(body):
        return _js(f"[spendTotal({json.dumps(body)}), phaseRows({json.dumps(body)})[0]]")

    assert [x["estimate"] for x in of(s)] == [True, True]
    assert [x["estimate"] for x in of({**s, "ledger": {**LED, "estimate": None}})] == [False, False]


LOST = {
    "ledger": {"usd": None, "error": "no 'Modal spend so far' line in the ledger header"},
    "total": {"spent_usd": 1.0, "cap_usd": 10.0, "estimate": True},
    "phases": [{"phase": "P0", "spent_usd": 1.0, "cap_usd": 3.0, "runs": 1},
               {"phase": "P1", "spent_usd": 0, "cap_usd": 5.0, "runs": 0},
               {"phase": "editor", "spent_usd": 0, "cap_usd": 0.5, "runs": 0}],
    "unassigned": {"spent_usd": 0},
    "floor": {"usd": 1.25, "from": "records",
              "unrecorded": [{"out_dir": "editor-3", "usd": 0.25, "logged": True}]},
    "entries": [{**RUN, "usd": 1.0, "phase_assumed": True}],
    "unlisted": [{**RUN, "out_dir": "b", "usd": 2.0, "phase": "P1"}],
}  # fmt: skip


def test_without_the_ledger_every_sum_is_what_the_page_lists():
    """R7-14: headline, phases and list agree, and the money left is an upper limit. An editor run
    only its log still knows counts once, too."""
    total, parts = _js(f"[spendTotal({json.dumps(LOST)}), spendParts({json.dumps(LOST)})]")
    assert (total["used"], total["least"], total["estimate"]) == (3.25, True, True)
    assert [(p["phase"], p["used"]) for p in parts] == [
        ("P0", None), ("P1", 2.0), ("편집기", 0.25), ("미지정", 1.0)]  # fmt: skip
    listed = {**LOST, "unlisted": [*LOST["unlisted"], {**RUN, "out_dir": "editor-3", "usd": 0.25}]}
    assert _js(f"spendTotal({json.dumps(listed)}).used") == 3.25
    nothing = {**LOST, "floor": {"usd": None, "from": None}, "entries": [], "unlisted": []}
    assert _js(f"spendTotal({json.dumps(nothing)}).used") is None
    part = {"used": 8.5, "cap": 10.0, "least": True}
    total, phase = _alerts(part, [{**part, "key": "P1"}])
    assert total["text"] == "적어도 상한의 85%를 썼습니다."  # the headline says what is left
    assert "적어도 상한의 85%" in phase["text"] and "많아야 1.50 USD" in phase["text"]


def test_no_ledger_yet_is_no_loss_and_no_amount_is_not_always_nothing_spent():
    """R8-18, R8-23: a ledger that never existed takes no phase its zero; what is there and cannot
    be read never reads as "nothing spent"."""
    led = {"usd": None, "missing": True, "error": "no ledger file found"}
    first = {"ledger": led, "total": {"cap_usd": 10.0}, "floor": {"usd": None}, "entries": []}
    unknown = lambda **over: _js(f"spendUnknown({json.dumps({**first, **over})})")  # noqa: E731
    assert unknown() is False
    assert unknown(ledger={**led, "missing": False}) is True
    assert unknown(errors=["x"]) is True and unknown(unpriced=["a"]) is True

    def used(run, **over):
        s = {**LOST, "ledger": led, "unlisted": [], "entries": [run], **over}
        return {p["key"]: p["used"] for p in _js(f"phaseRows({json.dumps(s)})")}

    assert used({**RUN, "usd": 1.0}) == {"P0": 1.0, "P1": 0, "editor": 0.25}
    assert used({**RUN, "usd": 1.0}, errors=["bad line"])["P1"] is None
    assert used({**RUN, "usd": 1.0, "phase_assumed": True})["P1"] is None
    why = [_js(f"spendLedgerWhy({json.dumps({'ledger': {'error': e}})})") for e in
           ("ledger gone: /x", "no 'Modal spend so far' line in the ledger header",
            "ledger unreadable: [Errno 13]")]  # fmt: skip
    assert [w.split(" 지출 합계")[0] for w in why] == [
        "있던 원장 파일이 없어져", "원장에 합계를 적은 줄(Modal spend so far)이 없어",
        "원장 파일을 읽지 못해"]  # fmt: skip


def test_records_that_could_not_be_read_make_the_sum_a_least_one():
    s = {"ledger": {"usd": 0.5}, "total": {"spent_usd": 1.0, "cap_usd": 10.0},
         "floor": {"usd": 1.0, "from": "records"}}  # fmt: skip
    assert _js(f"spendTotal({json.dumps(s)}).least") is False
    assert _js(f"spendTotal({json.dumps({**s, 'errors': ['line 2']})}).least") is True


def test_an_assumed_phase_is_not_given():
    """R7-12: the column, the filter and the search know it as 미지정."""
    rows = [{**RUN, "phase_assumed": True}, {**RUN, "out_dir": "b", "phase_assumed": False}]
    got = _js(f"""['{{phase: "P0"}}', '{{phase: "?"}}', '{{q: "미지정"}}'].map(o =>
        spendFind({json.dumps(rows)}, eval('(' + o + ')')).map(spendRun))""")
    assert got == [["b"], ["a"], ["a"]]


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
    few, over, tip = _js(f"[spendGap({rows}, 5), spendGap({rows}, 0.25), spendFrom({rows})]")
    assert few is None and "0.25 USD보다 큽니다" in over and "1건 0.50 USD" in tip
    assert _js("[spendGap([{usd: 1}], 1), spendFrom([{usd: 1}])]") == [None, None]
