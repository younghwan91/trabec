"""What the page says of a run's state and records (runs.js, run-detail.js, overview.js, ui.js under
node): one state in every view, every problem said and the refusal first, a start that is a start, a
duration that says what it covers, and a missing record told from one that cannot be read."""

import json
import shutil

import pytest

from tests.dashboard.page_src import page_js
from tests.dashboard.test_runs_js import HEARD, LIST, WORDS, _best, _run
from tests.dashboard.test_shared_js import _js as _dom_js
from tests.dashboard.test_status_js import _decl, _js

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")

SPLIT = "evaluate_binary: design is not connected: loads and supports lie in 2 different components"
LOOSE = (
    "evaluate_binary: solid cells float, unattached to the supported component; "
    "solid cells cannot be removed"
)
NOW = "globalThis.ago = iso => iso ? '3분 전' : '—';"


def _map(names, runs, expr):
    return _js(names, f"(() => {{ {NOW} return {json.dumps(runs)}.map(r => {expr}); }})()")


def _going(state, **over):
    return _run(state, 0.05, source="local", status="unknown", converged=None, returncode=None,
                verification=state, started_at=None, ended_at=None, fem_record=None,
                written_at="2026-12-25T10:00:00Z", j_ratio_of="step", **over)  # fmt: skip


BOTH = _run("both", 0.05, status="failed", returncode=1, refused=SPLIT, converged=False)
LIMIT = _run("limit", 0.05, refused=LOOSE, components=2, converged=False, stopped_by="max_iter",
             verification="refused")  # fmt: skip
BENCH = _run("bench", task="measurement", converged=None, solver_converged=False, design=None,
             verification=None, args=["tools/bench_solve.py"])  # fmt: skip


def test_every_problem_of_a_run_holds_and_the_refusal_is_first():
    lost = {"status": "failed", "returncode": None, "verification": "aborted"}
    runs = [BOTH, LIMIT, _going("running"), _going("aborted"), _run("ok", 0.05), BENCH,
            _run("t", task="tests", status="failed", returncode=1),
            _run("killed", 0.05, **lost)]  # fmt: skip
    assert _map(WORDS, runs, "[runVerdict(r), runStates(r), notResult(r)]") == [
        ["refused", ["refused", "failed", "unconverged"], "refused"],
        ["refused", ["refused", "unconverged"], "refused"],
        ["running", ["running"], "running"],
        ["aborted", ["aborted"], "aborted"],
        ["result", ["result"], None],
        ["ended", ["ended"], "unknown"],
        ["failed", ["failed"], "not_a_result"],
        ["failed", ["failed"], "aborted"],
    ]


def test_the_marks_of_a_run_are_all_its_problems():
    stub = (
        "globalThis.verChip = k => 'chip ' + k; globalThis.runState = (r, s, v) => 'state ' + v; "
    )
    runs = [BOTH, LIMIT, _going("running"), _going("aborted"), BENCH]
    expr = f"(() => {{ {stub} return {json.dumps(runs)}.map(r => runMarkPair(r)); }})()"
    assert _js((*WORDS, "runMarkPair"), expr) == [
        ["chip refused", ["state failed", "state unconverged"]],
        ["chip refused", ["state unconverged"]],
        ["chip running", None],
        ["chip aborted", None],
        ["state ended", None],
    ]


def test_a_filter_finds_a_run_under_each_of_its_problems():
    runs = [BOTH, LIMIT, _going("running"), BENCH]
    f = {"q": "", "state": [], "problem": [], "place": []}
    expr = (f"((rs, f) => [runCounts(rs, f, 'state'), ['unconverged', 'failed', 'running']"
            ".map(s => rs.filter(r => runMatches(r, {...f, state: [s]})).map(r => r.id)),"
            " rs.filter(r => runMatches(r, {...f, q: '미수렴'})).length])"
            f"({json.dumps(runs)}, {json.dumps(f)})")  # fmt: skip
    counts, found, words = _js(LIST, expr)
    assert dict(counts) == {"refused": 2, "unconverged": 2, "failed": 1, "running": 1, "ended": 1}
    assert found == [["both", "limit"], ["both"], ["running"]] and words == 2


def test_a_measurement_is_no_design():
    """Its solver's convergence never reads as a design's, and it is in no problem's best."""
    title, say = _map((*WORDS, "runSay"), [BENCH], "[runTitle(r), runSay(r)]")[0]
    assert title == "drone_frame ·\u00a0h\u00a03\u00a0mm ·\u00a0측정"
    assert (
        say == "측정이 끝났습니다. 방정식 풀이는 수렴하지 않았습니다. 설계를 만든 실행이 아닙니다."
    )
    curve = [{"iteration": 0, "j_ratio": 1.0}, {"iteration": 9, "j_ratio": 0.1}]
    assert _best([{**BENCH, "curve": curve}]) == []


def test_the_sentence_says_every_problem():
    a, b, live, dead, over = _map(
        (*WORDS, "runSay"),
        [BOTH, LIMIT, _going("running"), _going("aborted"), _going("running", stopped_by="rule")],
        "runSay(r)",
    )
    assert a == (
        "FEM 확인에서 0/1 설계가 거부되었습니다. "
        "설계가 끊어져 하중과 지지가 2조각에 나뉘어 있습니다. "
        "실행도 오류로 끝났습니다(종료 코드 1). 수렴하지도 못했습니다. 결과가 아닙니다."
    )
    assert "2조각으로 나뉘어, 지지에 붙지 않은 조각이 있습니다." in b
    assert "반복 상한에 걸려 수렴하지도 못했습니다. 결과가 아닙니다." in b
    assert live == "아직 돌고 있습니다. 마지막 기록은 3분 전입니다. 지금 값은 결과가 아닙니다."
    assert dead == "끝까지 가지 못하고 멈췄습니다. 마지막 기록은 3분 전입니다. 결과가 아닙니다."
    assert over.startswith("최적화는 끝났고, FEM 확인은 아직 기록되지 않았습니다.")
    for text in (live, dead, over):
        assert "끝났습니다" not in text and "결과가 아닙니다" in text


def test_a_missing_record_is_not_an_unreadable_one():
    gone = _run("gone", 0.05, verification="unknown", fem_record="missing", unreadable=[])
    cut = _run("cut", 0.05, verification="unknown", fem_record="unreadable",
               unreadable=["final.json"])  # fmt: skip
    hist = _run("h", source="local", status="unknown", design=None, verification="unknown",
                unreadable=["history.json"])  # fmt: skip
    (s1, w1), (s2, w2), (s3, _), (_, w4) = _map(
        (*WORDS, "runSay"), [gone, cut, hist, _run("ok", 0.05, fem_record="read")],
        "[runSay(r), jWhat(r)]")  # fmt: skip
    assert "기록이 없어" in s1 and "읽지 못" not in s1
    assert "final.json을 읽지 못해" in s2 and "기록이 없" not in s2
    assert "history.json을 읽지 못해" in s3
    assert w1 == "0/1 설계의 값(FEM 확인 기록 없음)"
    assert w2 == "0/1 설계의 값(FEM 확인 기록을 읽지 못함)" and w4 == "0/1 설계의 FEM 값"


def test_the_device_is_the_one_on_record():
    runs = [{"device": "cuda (Tesla T4)", "threads": 2, "source": "local"}, {"device": "Tesla T4"},
            {"device": "cpu", "threads": 10}, {"device": None, "threads": 2},
            {"gpu": "none", "threads": 8}, {"gpu": "T4"}]  # fmt: skip
    assert _map(("device",), runs, "device(r)") == [
        "T4", "T4", "CPU 10스레드", "장치 기록 없음", "CPU 8스레드", "T4"]  # fmt: skip


def test_a_time_says_which_one_it_is():
    """A start is a start; the end of a run or its last record are named as such. The order of the
    list follows whichever is known."""
    end = _run("end", started_at=None, ended_at="2026-12-22T10:00:00Z",
               written_at="2026-12-22T10:00:00Z")  # fmt: skip
    runs = [_run("start"), _going("running"), end, _run("none", started_at=None)]
    assert [x and x["word"] for x in _map((*LIST, "runAt"), runs, "runAt(r)")] == [
        "시작", "마지막 기록", "끝", None]  # fmt: skip
    order = f"sortRuns({json.dumps(runs)}, {{key: 'at', dir: -1}}).map(r => r.id)"
    assert _js(LIST, order) == ["running", "end", "start", "none"]


CHAIN = {"parts": 2, "iterations": 315, "seconds": 1485.0, "usd": 0.303, "usd_estimate": True}
SPAN = ("isNum", "fmtSecs", "fmtMoney", "RUN_TIMES", "partsWord", "runTook", "runCost")


def test_a_continued_run_counts_the_whole():
    """Iterations, time and cost of the drawer are one span: every part, or this part said so."""
    c = _run("c", 0.05, seconds=688, seconds_from="run", batch_usd=0.141, batch_usd_estimate=True,
             chain=CHAIN, resumed_from="x")  # fmt: skip
    lost = {"parts": None, "iterations": 315, "seconds": None, "usd": None, "usd_estimate": True}
    five = {**CHAIN, "parts": 5}
    wall = _run("w", seconds=70, seconds_from="wall")
    got = _js(SPAN, f"{json.dumps([c, {**c, 'chain': lost}, {**c, 'chain': five}, wall])}"
              ".map(r => [runTook(r), runCost(r)])")  # fmt: skip
    assert got == [
        ["24분 45초, 두 번에 나눠 실행", "0.303 USD (추정), 두 번에 나눠 실행"],
        ["11분 28초, 마지막 부분만", "0.141 USD (추정), 마지막 부분만"],
        ["24분 45초, 5번에 나눠 실행", "0.303 USD (추정), 5번에 나눠 실행"],
        ["1분 10초, 준비 포함", None],
    ]


def test_a_row_says_in_words_that_it_is_the_last_part():
    """R10-25: time and cost of a row are the last part's, its iterations the whole's."""
    c = _run("c", seconds=688, seconds_from="run", batch_usd=0.141, batch_usd_estimate=True,
             chain=CHAIN)  # fmt: skip
    rows = [c, {**c, "seconds_from": "wall", "batch_cases": 3}, {**c, "seconds": None},
            {**c, "chain": None}, {**c, "chain": None, "batch_usd_estimate": False}]  # fmt: skip
    got = _js(("isNum", "runSpan"),
              f"{json.dumps(rows)}.map(r => (s => [s.time, s.cost])(runSpan(r)))")  # fmt: skip
    assert got == [
        ["마지막 부분", "마지막 부분"],
        ["마지막 부분, 준비 포함", "마지막 부분, 3건 합계"],
        ["", "마지막 부분"],
        ["", ""],
        ["", "청구"],
    ]


def test_a_run_going_on_is_heard_as_no_result():
    heard = _map(HEARD, [_going("running", design=None, j_ratio=None), BOTH], "runStateWords(r)")
    assert heard == ["진행 중, 결과 아님", "0/1 거부, 실패, 미수렴, 결과 아님"]


def test_what_an_agent_copies_names_every_state():
    text = _map((*WORDS, "runRecord", "runBrief"), [BOTH], "runBrief(r)")[0]
    assert "상태: 0/1 거부, 실패, 미수렴, 종료 코드 1, 결과 아님" in text


def test_a_file_in_a_copied_folder_is_the_run_it_copies():
    runs = [{"id": "lab/b/case-00", "root": "lab", "source": "modal", "out_dir": "b",
             "case": "case-00", "copies": ["lab/build/print/drone/history.json"]}]  # fmt: skip
    asked = ["build/print/drone/design.png", "build/print/drone", "build/print/drone/x/y.png",
             "build/modal/b/case-00/z.png"]  # fmt: skip
    got = _dom_js(
        ("dirOf", "runOf"),
        f"""console.log(JSON.stringify({json.dumps(asked)}
        .map(p => !!runOf("lab", p, {json.dumps(runs)}))))""",
    )
    assert got == [True, True, False, True]


def test_the_overview_warns_of_the_refusal_first_and_of_a_run_that_stopped():
    old = {"started_at": "2026-12-20T00:00:00Z"}
    runs = [BOTH, _going("aborted"), _going("running"), _run("ok", 0.05), {**BOTH, **old}]
    now = "Date.parse('2026-12-25T12:00:00Z')"
    runs[0] = {**BOTH, "started_at": "2026-12-25T01:00:00Z"}
    names = tuple(
        dict.fromkeys((*LIST, "DAY", "isEditorRun", "runGroups", "ovRunAt", "runProblems"))
    )
    got = _js(names, f"runProblems({json.dumps(runs)}, {now}).map(p => [p.title, p.at])")
    assert got == [
        ["FEM 확인에서 0/1 설계가 거부되었습니다", "2026-12-25T01:00:00Z"],
        ["실행이 중단되었습니다", "2026-12-25T10:00:00Z"],
    ]


def test_the_3d_view_says_every_problem_too():
    assert "runOthers(r)" in _decl(page_js(), "v3dMarks")
    stub = "globalThis.runState = (r, s, v) => 'state ' + v;"
    runs = json.dumps([LIMIT, _run("ok", 0.05)])
    expr = f"(() => {{ {stub} return {runs}.map(r => runOthers(r)); }})()"
    assert _js(WORDS, expr) == [["state unconverged"], []]


def test_a_run_waiting_for_its_check_keeps_what_the_optimiser_said():
    """Stopped on its limit and not yet evaluated: still going, and already unconverged."""
    r = {**_going("running", stopped_by="max_seconds"), "converged": False}
    states, say = _map((*WORDS, "runSay"), [r], "[runStates(r), runSay(r)]")[0]
    assert states == ["running", "unconverged"]
    assert "시간 상한에 걸려 수렴하지 못했고" in say and say.endswith("결과가 아닙니다.")
