"""The 실행 view's own logic (dashboard/web/runs.js and run-detail.js, run under node): what counts
as a problem's best run, the filters and their counts, the order, a verdict in words, and the
chart's axis. Skipped without node."""

import json
import re
import shutil

import pytest

from tests.dashboard.page_src import page_js
from tests.dashboard.test_shared_js import FAILURE_JS
from tests.dashboard.test_status_js import RUN, _js

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")

WORDS = (*RUN, "isNum", "fmtUsd", "failed", "STOP", "runTitle", "device", "refusedText",
         *FAILURE_JS, "isTest", "runTimeout", "testCounts", "runFailure", "runWhy",
         "runName", "runJ", "ofDesign",
         "jWhat", "jWords", "runAt", "runOthers")  # fmt: skip
LIST = (*WORDS, "RUN_DIMS", "RUN_PLACES", "RUN_KEYS", "runTrait", "runTraits",
        "RUN_TEXTS", "FLAG_WORD", "runStateWords", "runText", "runSays",
        "runMatches", "runCounts", "sortRuns")  # fmt: skip
BEST = (*LIST, "fmtPercent", "runVolume", "sameJ0", "runsBest")


def _run(rid: str, end: float | None = None, **over) -> dict:
    """A converged drone_frame run with FEM evidence whose 0/1 design has J/J0 `end`; its curve,
    of grey steps, ends 0.01 higher."""
    curve = (
        [{"iteration": 0, "j_ratio": 1.0}, {"iteration": 9, "j_ratio": end + 0.01}] if end else []
    )
    return {"id": rid, "source": "modal", "example": "drone_frame", "h_mm": 3, "J0": 7.666,
            "status": "ok", "returncode": 0, "converged": True, "verification": "fem",
            "design": {}, "j_ratio": end, "j_ratio_of": "design" if end else None,
            "curve": curve, "started_at": "2026-12-20T10:00:00Z", **over}  # fmt: skip


def _best(runs: list[dict]) -> list[dict]:
    expr = (
        f"runsBest({json.dumps(runs)}).map(g => ({{title: g.title, low: g.low, "
        "best: g.best.map(r => r.id), drawn: g.drawn.map(r => r.id), otherJ0: g.otherJ0}))"
    )
    return _js(BEST, expr)  # fmt: skip


ROWS = """
globalThis.innerHeight = 900;
const doc = { n: 0 };
class Row { constructor(name) { this.name = name; doc.n++; } remove() { const k = el.childNodes;
    k.splice(k.indexOf(this), 1); }
  get nextSibling() { return el.childNodes[el.childNodes.indexOf(this) + 1] || null; }
  getBoundingClientRect() { const top = el.childNodes.indexOf(this) * 50;
    return { top, bottom: top + 50, height: 50 }; } }
const el = { childNodes: [], get firstChild() { return this.childNodes[0] || null; },
  insertBefore(n, at) { const k = this.childNodes; if (k.includes(n)) k.splice(k.indexOf(n), 1);
    k.splice(at ? k.indexOf(at) : k.length, 0, n); } };
let later = null;
globalThis.setTimeout = f => { later = f; return 1; };
globalThis.clearTimeout = () => { later = null; };
globalThis.keepFocus = (_, draw) => draw();
const list = (n, change = {}) => Array.from({ length: n }, (_, i) => ({ key: "r" + i,
  sig: change[i] || "same", build: () => new Row("r" + i) }));
const run = f => { doc.n = 0; f(); const first = doc.n; let passes = 0;
  while (later) { const f = later; later = null; f(); passes++; }
  return [first, doc.n, passes, el.childNodes.length]; };
"""


def test_a_long_list_is_drawn_in_slices_and_one_change_costs_one_row():
    """[rows made at once, rows made, further passes, rows that stand]. Counts, no times."""
    got = _js(
        ("keptRows",),
        "(() => {"
        + ROWS
        + """
      const s = { slice: 30 }, out = {};
      out.first = run(() => keptRows(el, list(1000), s));
      out.same = run(() => keptRows(el, list(1000), s));
      out.one = run(() => keptRows(el, list(1000, { 700: "x" }), s));
      const before = [...el.childNodes];
      out.back = run(() => keptRows(el, list(1000).reverse(), s));
      out.order = el.childNodes[0].name + el.childNodes[999].name;
      out.moved = before.filter(n => !el.childNodes.includes(n)).length;
      out.few = run(() => keptRows(el, list(5), s));
      out.twins = run(() => keptRows(el, [...list(2), ...list(2)], s));
      return out; })()""",
    )
    assert got["first"] == [30, 1000, 33, 1000]
    assert got["same"] == [0, 0, 0, 1000]
    assert got["one"] == [1, 1, 0, 1000]
    assert got["back"][:2] == [1, 1] and got["order"] == "r999r0" and got["moved"] == 1
    assert got["few"] == [0, 0, 0, 5] and got["twins"][3] == 4


def test_a_changed_row_that_is_seen_never_waits_for_its_slice():
    got = _js(
        ("keptRows",),
        "(() => {"
        + ROWS
        + """
      run(() => keptRows(el, list(200)));
      const all = Object.fromEntries(list(200).map((_, i) => [i, "new"]));
      return run(() => keptRows(el, list(200, all), { slice: 10 })); })()""",
    )
    seen = 2 * 900 // 50  # the rows of this and the next window
    assert got[0] == seen and got[1] == 200 and got[2] > 1


def test_only_a_result_can_be_the_best_run():
    """A lower J/J0 of a failed, refused, unconverged, synthetic, unverified, supplementary or
    linked run, or of one without FEM evidence, never becomes its problem's best."""
    lower = [
        _run("unconverged", 0.01, converged=False, stopped_by="max_seconds"),
        _run("failed", 0.01, status="failed", returncode=3),
        _run("refused", 0.01, refused="evaluate_binary: x"),
        _run("no-fem", 0.01, verification="unknown"),
        *(_run(k, 0.01, **{k: True})
          for k in ("synthetic", "unverified", "supplementary", "linked")),
    ]  # fmt: skip
    (group,) = _best([*lower, _run("a", 0.05), _run("b", 0.06)])
    assert group["best"] == ["a"] and group["low"] == 0.05
    (group,) = _best(lower)
    assert group["best"] == [] and group["low"] is None


def test_the_best_compares_one_problem_one_h_one_j0():
    runs = [_run("a", 0.05), _run("tie", 0.0502), _run("h6", 0.01, h_mm=6),
            _run("other-j0", 0.01, J0=5.8, started_at="2026-12-19T10:00:00Z")]  # fmt: skip
    drone3, drone6 = _best(runs)
    title = "drone_frame ·\u00a0h\u00a03\u00a0mm"  # never parted
    assert drone3 == {"title": title, "low": 0.05, "best": ["a", "tie"],
                      "drawn": ["a", "tie"], "otherJ0": 1}  # fmt: skip
    assert drone6["best"] == ["h6"]


def test_a_figure_holds_one_volume_and_one_j0():
    """Two wrenches of one name, one allowed almost twice the material, are two groups; a figure
    draws the runs of its result's J0 and counts the others, whatever their state. A run whose
    volume is not on record stands with the runs of its J0."""
    lost = {"converged": False, "stopped_by": "max_iter"}
    runs = [_run("thin", 0.010, volume_fraction=0.0873, J0=2.611),
            _run("thick", 0.029, volume_fraction=0.1642, J0=2.407, **lost),
            _run("unsaid", 0.03, J0=2.611, **lost), _run("alone", 0.03, J0=9.0, **lost),
            _run("j0", 0.2, volume_fraction=0.0873, J0=7.2, **lost)]  # fmt: skip
    got = [(g["low"], g["drawn"], g["otherJ0"]) for g in _best(runs)]
    assert got == [(0.010, ["thin", "unsaid"], 1), (None, ["thick"], 0), (None, ["alone"], 0)]


def test_the_volume_stands_with_the_name_only_where_it_differs():
    runs = [_run("a", volume_fraction=0.0873), _run("b", volume_fraction=0.1642), _run("c"),
            _run("d", volume_fraction=0.3, h_mm=6),
            _run("e", volume_fraction=0.30001, h_mm=6)]  # fmt: skip
    names = ("isNum", "fmtPercent", "runTitle", "runVolume", "VOLUMES", "runVolumeTold")
    expr = "((rs) => { globalThis.D = { runs: { runs: rs } }; return rs.map(runVolumeTold); })"
    assert _js(names, f"{expr}({json.dumps(runs)})") == [
        "부피\u00a08.7%", "부피\u00a016.4%", None, None, None]  # fmt: skip


def test_two_groups_of_one_name_are_told_apart():
    """Also when no record says the volume of one of them; a name that stands alone says nothing."""
    runs = [_run("a", 0.1, volume_fraction=0.1), _run("b", 0.1, J0=287.0),
            _run("c", 0.1, h_mm=6, volume_fraction=0.1)]  # fmt: skip
    expr = f"(gs => gs.map(g => groupVolume(g, gs)))(runsBest({json.dumps(runs)}))"
    assert _js((*BEST, "groupVolume"), expr) == [
        "부피\u00a010.0%", "부피\u00a0기록 없음", None]  # fmt: skip


def test_the_small_curves_say_their_scale_without_a_pointer():
    """Log scale, its lines and the length of a curve are visible words; no line marks the lower
    edge, which is 0.005 and would read as zero."""
    src = page_js()
    assert "로그 곡선" in src and "로그 눈금, 가로줄" in src and 'class: "len num"' in src
    assert 'class: "base"' not in src
    names = ("CURVE_FLOOR", "curveHeight", "CURVE_DECADES")
    assert _js(names, "CURVE_DECADES.every(v => curveHeight(v) > 0.1)") is True


def test_filters_count_under_the_other_filters():
    """Each filter's counts follow the search and the other filters, never its own choice; a
    chosen value stays listed at 0."""
    runs = [_run("a", 0.05), _run("b", status="failed", returncode=1),
            _run("c", source="local", example="cantilever"),
            _run("t", example=None, kind="tests", args=["-m", "pytest"])]  # fmt: skip
    f = {"q": "", "state": ["failed"], "problem": ["drone_frame"], "place": []}
    expr = (f"((rs, f) => [rs.filter(r => runMatches(r, f)).map(r => r.id), "
            "runCounts(rs, f, 'state'), runCounts(rs, {...f, state: ['refused']}, 'state'), "
            "runCounts(rs, {...f, problem: [], state: []}, 'problem'), "
            "rs.filter(r => runMatches(r, {...f, state: [], problem: [], q: 'CANT 확인'}))"
            f".map(r => r.id)])({json.dumps(runs)}, {json.dumps(f)})")  # fmt: skip
    hits, state, zero, problem, found = _js(LIST, expr)
    assert hits == ["b"]
    assert dict(state) == {"result": 1, "failed": 1}
    assert dict(zero)["refused"] == 0
    assert dict(problem) == {"drone_frame": 2, "cantilever": 1, "테스트": 1}
    assert found == ["c"]


def test_runs_without_a_value_sort_last_either_way():
    runs = [_run("none"), _run("hi", 0.4), _run("lo", 0.1)]
    expr = (f"[1, -1].map(dir => sortRuns({json.dumps(runs)}, {{key: 'j', dir}})"
            ".map(r => r.id))")  # fmt: skip
    assert _js(LIST, expr) == [["lo", "hi", "none"], ["hi", "lo", "none"]]


def test_a_step_value_never_ranks_against_a_design_value():
    """The last step's J/J0 is of a grey density: never a problem's best, and sorted after every
    design value whichever way the list runs, though it may read lower."""
    runs = [_run("step", 0.01, j_ratio_of="step"), _run("lo", 0.1),
            _run("old", 0.02, j_ratio_of=None), _run("hi", 0.4), _run("none")]  # fmt: skip
    expr = (f"[1, -1].map(dir => sortRuns({json.dumps(runs)}, {{key: 'j', dir}})"
            ".map(r => r.id))")  # fmt: skip
    assert _js(LIST, expr) == [
        ["lo", "hi", "step", "old", "none"],
        ["hi", "lo", "old", "step", "none"],
    ]
    (group,) = _best(runs)
    assert group["best"] == ["lo"] and group["low"] == 0.1
    (group,) = _best([runs[0]])
    assert group["best"] == [] and group["low"] is None
    pair = _js(("isNum", "fmtPercent", "runTitle", "runVolume", "ofDesign", "compareCaveat"),
               f"compareCaveat({json.dumps(runs[:2])})")  # fmt: skip
    assert "마지막 반복" in pair and "우열을 가릴 수 없습니다" in pair


def test_every_view_says_what_a_ratio_measures():
    runs = [_run("d", 0.041), _run("s", 0.054, j_ratio_of="step"), _run("none")]
    got = _js(WORDS, f"{json.dumps(runs)}.map(jWords)")
    assert got == ["0.041", "0.054 (마지막 반복, 설계 값 아님)", None]
    src = page_js()
    for view in ("runRow", "openRun", "ovFacts"):
        body = re.search(rf"^function {view}\(.*?^\}}", src, re.M | re.S).group(0)
        assert "ofDesign(" in body, view
    assert "runEnd" not in src  # the curve's end is no run's figure


def test_a_failure_gives_its_reason_in_a_few_words():
    fail = {"status": "failed", "returncode": 1}
    tails = [
        ("timed out after 520.0 s", None),
        (
            "FAILED a.py::b - x\n19 failed, 1054 passed, 19 skipped in 585.19s (0:09:45)",
            1,
        ),
        ("===== 1 failed, 2 passed, 320 deselected in 64.00s =====", 1),
        (
            "E   ModuleNotFoundError: No module named 'dashboard'\n8 deselected, 1 error in 7.18s",
            2,
        ),
        ("  raise ValueError(x)\nValueError: problem: missing keys ['a']", 1),
        ("torch.OutOfMemoryError: CUDA out of memory", 1),
        ("one line\ntrabec: it broke", 1),
        ("ValueError: " + "x" * 200, 1),
        (None, 1),
        (None, None),
    ]
    runs = [_run("f", **{**fail, "returncode": code, "error_tail": t}) for t, code in tails]
    got = _js(WORDS, f"{json.dumps(runs)}.map(runWhy)")
    assert got[:7] == [
        "제한 시간 520초 초과", "테스트 19개 실패, 1054개 통과",
        "테스트 1개 실패, 2개 통과",
        "테스트 1개 오류", "계산이 오류로 멈췄습니다", "GPU 메모리 부족",
        "종료 코드 1"]  # fmt: skip
    assert got[7:] == ["계산이 오류로 멈췄습니다", "종료 코드 1", "종료 코드 없음"]
    # without an exit code the last words of the output are not known to have ended the run
    cut = _run("cut", **{**fail, "returncode": None, "error_tail": "MemoryError: x"})
    assert _js(WORDS, f"runWhy({json.dumps(cut)})") == "종료 코드 없음"
    ok = _run("ok", 0.05, error_tail="timed out after 1 s", converged_by="objective")
    assert _js(WORDS, f"runWhy({json.dumps(ok)})") == "목적함수 수렴"


def test_the_drawer_gives_the_reason_of_the_row_in_a_sentence():
    """R10-23. A test run says how many failed, never the exit code; only a run without any cause
    on record opens its raw output by itself (`known`)."""
    fail = {"status": "failed", "returncode": 1, "converged": None, "design": None,
            "verification": None}  # fmt: skip
    tests = {**fail, "example": None, "kind": "tests"}
    runs = [
        _run("oom", **{**fail, "error_tail": "torch.OutOfMemoryError: CUDA out of memory"}),
        _run("bug", **{**fail, "error_tail": "ValueError: x"}),
        _run("mute", **fail),
        _run("t", **{**tests, "error_tail": "2 failed, 9 passed in 5.0s"}),
        _run("e", **{**tests, "error_tail": "1 failed, 2 errors in 5.0s"}),
        _run("i", **{**tests, "error_tail": "ImportError: x"}),
        _run("p", **{**tests, "error_tail": "9 passed in 5.0s"}),
    ]
    got = _js((*WORDS, "runSay"),
              f"{json.dumps(runs)}.map(r => [runSay(r), runFailure(r).known])")  # fmt: skip
    end = " 결과가 아닙니다."
    assert got == [
        ["GPU 메모리가 모자라 멈췄습니다." + end, True],
        ["계산이 오류로 멈췄습니다." + end, True],
        ["오류로 끝났습니다(종료 코드 1)." + end, False],
        ["테스트 2개가 실패했습니다(9개 통과)." + end, True],
        ["테스트 1개가 실패하고 2개가 오류로 중단되었습니다." + end, True],
        ["테스트가 오류로 멈췄습니다." + end, True],
        ["오류로 끝났습니다(종료 코드 1)." + end, False],
    ]


def test_a_stored_choice_is_checked():
    """What the browser stored may be stale or damaged: unknown states, places and orders go."""
    stored = {"runs.filter": {"state": ["failed", "gone", 3], "place": "modal", "problem": ["x"]},
              "runs.sort": {"key": "constructor", "dir": 1}}  # fmt: skip
    code = "((s) => { globalThis.pref = (k, d) => s[k] ?? d; return savedChoice(); })"
    code += f"({json.dumps(stored)})"
    got = _js((*LIST, "savedChoice"), code)
    assert got == {"q": "", "state": ["failed"], "problem": ["x"], "place": [],
                   "sort": {"key": "at", "dir": -1}}  # fmt: skip


def test_a_kept_entry_is_checked_and_an_empty_one_is_the_plain_list():
    """Two picks never share a letter or a run; what an older page kept cannot break this one."""
    keep = {"q": 3, "state": ["failed", "gone"], "sort": {"key": "j", "dir": 1}, "choosing": 1,
            "picked": [{"id": "a", "slot": 1}, {"id": "b", "slot": 1}, {"id": "a", "slot": 2},
                       {"id": "c", "slot": 9}, None, {"id": "d", "slot": 0}]}  # fmt: skip
    plain, got = _js(
        (*LIST, "savedChoice", "runsKept"), f"[null, {json.dumps(keep)}].map(runsKept)"
    )
    assert plain == {"q": "", "state": [], "problem": [], "place": [], "picked": [], "all": False,
                     "sort": {"key": "at", "dir": -1}, "choosing": False}  # fmt: skip
    assert (got["q"], got["state"], got["sort"]["key"]) == ("", ["failed"], "j")
    assert got["picked"] == [{"id": "a", "slot": 1}, {"id": "d", "slot": 0}]


def test_an_address_finds_a_run_by_the_id_of_any_copy():
    runs = [_run("x/a", copies=["y/a"]), _run("x/b,c")]
    names = ("runIds", "runsHash", "runsOfHash")
    ask = "['#compare=y%2Fa,x%2Fa,x%2Fb%2Cc,gone', '#run=%', runsHash('compare', ['x/a', 'x/b,c'])]"
    got = _js(names, f"{ask}.map(a => runsOfHash(a, {json.dumps(runs)}).map(r => r && r.id))")
    assert got == [["x/a", "x/b,c", None], [None], ["x/a", "x/b,c"]]


def test_the_verdict_in_words_never_softens():
    """The sentence of every run that is no result says so; only a result reads as one."""
    split = (
        "evaluate_binary: design is not connected: loads and supports lie in 2 different components"
    )
    runs = [
        _run("ok", 0.05),
        _run("limit", 0.05, converged=False, stopped_by="max_seconds"),
        _run("killed", status="failed", returncode=None),
        _run("code", status="failed", returncode=2),
        _run("split", 0.2, status="failed", returncode=3, refused=split, converged=False,
             stopped_by="max_iter"),
        _run("refused", 0.2, refused="other words"),
        _run("sup", 0.05, supplementary=True),
        _run("syn", 0.05, synthetic=True),
        _run("unv", 0.05, unverified=True),
        _run("nofem", 0.05, verification="unknown"),
        _run("nodesign", design=None, verification=None),
    ]  # fmt: skip
    ok, *rest = _js((*WORDS, "runSay"), f"{json.dumps(runs)}.map(runSay)")
    assert "통과했습니다" in ok and "아닙니다" not in ok
    for text in rest[:-1]:
        assert re.search("결과가 아닙니다|결과로 보지 않습니다", text), text
        assert "통과했습니다" not in text
    assert "시간 상한" in rest[0] and "종료 코드 2" in rest[2]
    assert "2조각에 나뉘어 있습니다" in rest[3] and "반복 상한" in rest[3]
    assert "남긴 설계는 없습니다" in rest[-1]


def test_a_q4_study_without_an_answer_is_no_crash():
    """Exit code 3 of a study: the row's reason and the drawer's sentence say what was not
    measured, never an error, an exit code or the engine's own line."""
    study = _run("q4", returncode=3, converged=None, design=None, verification=None, refused="x",
                 sigmas=["15", "30"], refused_sigmas=["15", "30"])  # fmt: skip
    some = {**study, "refused": None, "sigmas": ["15", "30", "45"]}
    got = _js((*WORDS, "runSay"),
              f"{json.dumps([study, some])}.map(r => [runWhy(r), runSay(r)])")  # fmt: skip
    assert [why for why, _ in got] == [
        "모든 방향 오차에서 0/1 거부",
        "방향 오차 15°, 30°에서 0/1 거부",
    ]
    for _, say in got:
        assert "답을 재지 못했습니다." in say and "오류" not in say and "종료 코드" not in say


def test_run_numbers_in_words():
    got = _js(("isNum", "fmtSecs"), "[8.2, 59.7, 688, 780, 3600, 3725, null].map(fmtSecs)")
    assert got == ["8초", "1분", "11분 28초", "13분", "1시간", "1시간 2분", "—"]
    curve = [{"iteration": i, "j_ratio": 1 - i / 100} for i in range(51)]
    tail = _js(("isNum", "runTail"), f"[runTail({json.dumps(curve)}), runTail([])]")
    assert tail[0] == pytest.approx((0.5 / 0.55 - 1) * 100) and tail[1] is None


def test_command_flags_are_read_for_the_comparison():
    args = ["-m", "x", "--h", "3", "--live", "--tol", "-1e-5", "--a=b=c", "--p", "1", "--p", "2"]
    got = _js(("runFlags",), f"runFlags({json.dumps(args)})")
    assert got == {"--h": "3", "--live": "켬", "--tol": "-1e-5", "--a": "b=c", "--p": "1, 2"}


def test_a_comparison_says_when_j_over_j0_cannot_rank():
    runs = [_run("a", 0.05), _run("b", 0.06)]
    pairs = [runs, [runs[0], _run("h", 0.1, h_mm=6)], [runs[0], _run("j", 0.1, J0=5.8)],
             [runs[0], _run("n", 0.1, J0=None)],
             [_run("v", 0.1, volume_fraction=0.0873),
              _run("w", 0.1, volume_fraction=0.1642)]]  # fmt: skip
    got = _js(
        ("isNum", "fmtPercent", "runTitle", "runVolume", "ofDesign", "compareCaveat"),
        f"{json.dumps(pairs)}.map(compareCaveat)",
    )
    assert got[0] is None and all("우열을 가릴 수 없" in t for t in got[1:])
    assert "8.7%, 16.4%" in got[-1]  # the reason, not only that J0 differs


def test_the_chart_axis_holds_the_data_and_reads_round():
    expr = "[[0.029, 0.83, true], [0.216, 1, true], [0.3, 0.3, true], [1e-6, 1, true], "
    expr += "[0.05, 0.83, false]]"
    got = _js(("curveAxis",), f"{expr}.map(a => curveAxis(...a))")
    assert got[0] == {"lo": 0.02, "hi": 1, "ticks": [0.02, 0.05, 0.1, 0.2, 0.5, 1]}
    assert got[1]["ticks"] == [0.2, 0.5, 1]
    assert got[2]["lo"] < 0.3 < got[2]["hi"]  # a flat curve still has an axis
    assert len(got[3]["ticks"]) <= 8
    assert got[4]["lo"] == 0 and got[4]["hi"] >= 0.83


def test_end_letters_keep_apart_inside_the_plot():
    got = _js(("spreadLabels",), "spreadLabels([100, 101, 99, 240], 16, 10, 240)")
    ys = sorted(got)
    assert all(b - a >= 16 for a, b in zip(ys, ys[1:], strict=False)) and ys[-1] <= 240
    pts = [{"iteration": 0, "j_ratio": 1}, {"iteration": 5, "j_ratio": 0.5}]
    read = _js(("curvePoint",), f"[0, 3, 5, 6].map(i => curvePoint({json.dumps(pts)}, i))")
    assert [p and p["iteration"] for p in read] == [0, 0, 5, None]  # nothing past a curve's end


def test_a_run_that_is_no_result_is_drawn_as_none():
    """The list's curve, the chart's line, the legend and the comparison all ask runVerdict."""
    src = page_js()
    assert 'spark(runCurve(r), { result: v === "result", ' in src
    assert 'runVerdict(l.r) === "result" ? "" : " no"' in src
    assert src.count('"결과 아님"') >= 2


def test_neighbours_with_nothing_to_compare_take_one_row():
    """Test runs side by side are one row whatever their names and outcomes, others only with the
    same of both; a run with a J/J0, a flag or another run between them ends the row. A batch is
    billed once, however many of its cases are in the fold."""

    def bare(rid, batch, kind="tests", **over):
        over = {"status": "failed", "kind": kind, "task": kind, "args": [rid], **over}
        return _run(rid, example=None, design=None, out_dir=batch, batch_usd=0.1, **over)

    def slow(rid, **over):
        return bare(rid, "m", "measurement", args=["bench.py"], **over)

    runs = [
        bare("a", "x"),
        bare("b", "x", status="ok"),
        bare("c", "y"),
        _run("d", 0.05),
        _run("e", 0.05),
        bare("f", "z"),
        bare("g", "z", synthetic=True),
        slow("h"),
        slow("i"),
        slow("j", status="ok"),
    ]
    names = (*LIST, "runsFold", "runsCost")
    got = _js(names, f"runsFold({json.dumps(runs)})")
    assert ["".join(r["id"] for r in g["runs"]) for g in got] == [
        "abc", "d", "e", "f", "g", "hi", "j"]  # fmt: skip
    assert [g["key"] for g in got] == ["fold|c", "d", "e", "f", "g", "fold|i", "j"]
    assert [g["tests"] for g in got] == [True, False, False, True, True, False, False]
    # a newer run that joins leaves the fold its key, so an open one stays open
    newer = _js(names, f"runsFold({json.dumps([bare('n', 'w'), *runs])})")
    assert newer[0]["key"] == "fold|c" and len(newer[0]["runs"]) == 4
    assert _js(names, f"runsCost({json.dumps(runs[:3])})") == pytest.approx(0.2)
    assert _js(names, f"runsCost({json.dumps(runs[3:4])})") is None


def test_a_fold_is_told_by_its_count_its_failures_and_its_worst_state():
    def told(*runs):
        names = (*WORDS, "runsWhy", "FOLD_WORST", "foldTold")
        return _js(names, f"(t => [t.title, t.note, t.worst.id])(foldTold({json.dumps(runs)}))")

    def test(rid, status, **over):
        return _run(rid, example=None, kind="tests", design=None, status=status, **over)

    ok, bad, silent = test("ok", "ok"), test("bad", "failed"), test("silent", "unknown")
    assert told(ok, bad, silent, {**bad, "id": "older"}) == ["테스트 4회", "실패 2", "bad"]
    assert told(ok, ok) == ["테스트 2회", "실패 없음", "ok"]
    assert told(ok, silent) == ["테스트 2회", None, "silent"]  # nothing says how it ended
    slow = _run("m", example=None, task="measurement", args=["bench.py"], design=None,
                status="failed", returncode=None, error_tail="timed out after 130.0 s")  # fmt: skip
    assert told(slow, slow) == ["측정 bench.py 2회", "제한 시간 130초 초과", "m"]


def test_a_sum_says_for_how_many_runs_it_stands():
    """R7-21: a batch of three costs what it costs, whichever of its cases the row holds."""

    def words(*runs):
        rs = [{"out_dir": d, "batch_usd": usd, "batch_cases": n} for d, usd, n in runs]
        return _js(("isNum", "runsCostOf"), f"runsCostOf({json.dumps(rs)})")

    a, b = ("a", 0.058, 3), ("b", 0.1, 1)
    assert words(a, a, a) == words(b, ("c", 0.1, 1)) == words(a, a, a, b) == "합계"
    assert words(a, a) == "3건 합계" and words(a, a, b) == "4건 합계"
    assert words(b, ("c", 0.2, None), ("d", None, 1)) == "2건 합계"  # one has no cost on record
    assert words(("d", None, 1), ("e", None, 1)) is None


def test_an_unconverged_run_has_one_mark_and_it_is_the_full_one():
    """Never two marks for one fact, and never the short one alone; other chips stay beside."""
    runs = [
        _run("a", 0.05, converged=False),
        _run("b", 0.05, verification="unknown"),
        _run("c", 0.05),
    ]
    stub = "globalThis.verChip = k => 'chip ' + k; globalThis.runState = r => 'state';"
    got = _js(
        (*WORDS, "runMarkPair"),
        f"(() => {{ {stub} return {json.dumps(runs)}.map(r => runMarkPair(r)); }})()",
    )
    assert got == [["chip unconverged", None], ["state", "chip unknown"], ["state", None]]


def test_a_fold_says_why_its_runs_ended():
    """The reason they share, else the most frequent one and how many more there are; test runs
    share theirs whatever the number of failures; without a reason the row lists its folders."""

    def why(*tails):
        rs = [_run("f", status="failed", returncode=1, error_tail=t) for t in tails]
        return _js((*WORDS, "runsWhy"), f"runsWhy({json.dumps(rs)})")

    slow, other = "timed out after 130.0 s", "ValueError: x"
    assert why(slow, slow) == "제한 시간 130초 초과"
    assert why(slow, other, slow) == "제한 시간 130초 초과 2회, 다른 이유 1가지"
    assert why("19 failed, 5 passed in 5.0s", "9 failed, 7 passed in 5.0s") == "테스트 9~19개 실패"
    ok = _run("ok", converged_by=None)
    assert _js((*WORDS, "runsWhy"), f"runsWhy([{json.dumps(ok)}])") is None


def test_what_an_agent_needs_is_copied_in_one_go():
    """Path, state, reason and the raw output; it never reads as a result."""
    failed = _run("lab/x/case-00", root="lab", out_dir="x", case="case-00", status="failed",
                  returncode=None, error_tail="timed out after 220.0 s\n")  # fmt: skip
    local = _run("l", source="local", root="lab", history="build/a/history.json", converged=False,
                 stopped_by="max_iter")  # fmt: skip
    a, b = _js((*WORDS, "runRecord", "runBrief"), f"{json.dumps([failed, local])}.map(runBrief)")
    assert a.split("\n") == [
        "실행: drone_frame · h 3 mm (lab/x/case-00)",
        "기록: lab/build/modal/x/case-00.json",
        "상태: 실패, 종료 코드 없음, 결과 아님",
        "이유: 제한 시간 220초 초과",
        "로그 끝부분:",
        "timed out after 220.0 s",
    ]
    assert "기록: lab/build/a/history.json" in b and "상태: 미수렴, 결과 아님" in b


def test_a_curve_counts_iterations_as_the_record_does():
    """534 iterations are steps 0 to 533: the page says 534 in both places, and leaves alone a
    curve that already counts from 1 or whose record says nothing."""
    curve = [{"iteration": 0, "j_ratio": 1.0}, {"iteration": 533, "j_ratio": 0.1}]
    rows = [{"curve": curve, "iterations": n} for n in (534, 533, None)] + [{}]
    got = _js(
        ("isNum", "runCurve"), f"{json.dumps(rows)}.map(r => runCurve(r).map(p => p.iteration))"
    )
    assert got == [[1, 534], [0, 533], [0, 533], []]


def test_a_scroll_over_a_chart_reads_nothing_and_a_reading_ends_with_the_finger():
    """A finger that goes up or down, or only taps, never changes a figure. One that moves
    sideways or rests reads, until it is lifted or the browser takes it for a scroll. A mouse
    reads on hover, and its click opens the run (R10-30); what was dragged opens nothing."""
    code = """(() => {
      const run = (type, ...events) => {
        const on = {}, seen = []; let timer = null;
        globalThis.setTimeout = f => { timer = f; return 1; };
        globalThis.clearTimeout = () => { timer = null; };
        readCurve({ addEventListener: (t, f) => { on[t] = f; } }, x => seen.push(x), () => seen.push("end"));
        for (const [t, x, y] of events) {
          if (t === "rest") { if (timer) timer(); }
          else if (t === "click") { let opens = true;
            on.click({ stopPropagation: () => { opens = false; } }); seen.push(opens ? "opens" : "stays"); }
          else on["pointer" + t]({ pointerType: type, clientX: x, clientY: y, buttons: t === "move" && events.some(e => e[0] === "down") ? 1 : 0 });
        }
        return seen;
      };
      return {
        scroll: run("touch", ["down", 50, 50], ["move", 52, 70], ["rest"], ["cancel", 52, 70]),
        tap: run("touch", ["down", 50, 50], ["up", 50, 50], ["rest"]),
        side: run("touch", ["down", 50, 50], ["move", 60, 51], ["move", 80, 90], ["up", 80, 90], ["leave", 80, 90]),
        rest: run("touch", ["down", 50, 50], ["rest"], ["cancel", 50, 50]),
        click: run("mouse", ["move", 5, 5], ["down", 6, 5], ["up", 6, 5], ["click"]),
        drag: run("mouse", ["down", 5, 5], ["move", 60, 5], ["up", 60, 5], ["click"]),
        finger: run("touch", ["down", 50, 50], ["move", 60, 51], ["up", 60, 51], ["click"]),
        tapped: run("touch", ["down", 50, 50], ["up", 50, 50], ["click"]),
        mouse: run("mouse", ["move", 5, 5], ["down", 6, 5], ["up", 6, 5], ["move", 7, 5], ["leave", 9, 5]),
      };
    })()"""  # noqa: E501
    got = _js(("READ_REST_MS", "readCurve"), code)
    assert got == {"scroll": [], "tap": [], "side": [60, 80, "end"], "rest": [50, "end"],
                   "click": [5, 6, "opens"], "drag": [5, 60, "stays"],
                   "finger": [60, "end", "stays"], "tapped": ["opens"],
                   "mouse": [5, 6, 7, "end"]}  # fmt: skip
    src = page_js()
    for chart in ("readCurve(s, ", "readCurve(box, ", "readCurve(plot, "):
        assert chart in src  # the small curves, a run's chart and the spend over time


TOLD = ("fmtPercent", "runVolume", "VOLUMES", "runVolumeTold")
HEARD = (*WORDS, *TOLD, "FLAG_WORD", "runCalled", "runStateWords", "runHeard")


def test_a_run_is_heard_with_its_folder_and_never_as_a_result_it_is_not():
    """A row's header, a curve and the button that opens the run say what the marks beside them
    show. A run that left no shape has nothing to mistake for a result: its state is enough."""
    runs = [
        _run("ok", 0.04, out_dir="rec-c2"),
        _run("limit", 0.05, out_dir="rec-c1", converged=False, stopped_by="max_seconds"),
        _run("sup", 0.05, out_dir="q4", supplementary=True),
        _run("nofem", 0.05, out_dir="a", verification="unknown"),
        _run("broken", out_dir="b", status="failed", returncode=1, design=None),
        _run("late", 0.2, out_dir="c", status="failed", returncode=1, design=None),
    ]
    heard, opens = _js(
        HEARD,
        "(globalThis.D = {}, "
        f"[false, true].map(all => {json.dumps(runs)}.map(r => runHeard(r, all))))",
    )
    name = "drone_frame ·\u00a0h\u00a03\u00a0mm "
    assert heard[0] == name + "rec-c2" and opens[0] == name + "rec-c2, FEM 확인"
    assert heard[1:] == opens[1:] == [
        name + "rec-c1, 미수렴, 결과 아님",
        name + "q4, 실행 끝, 보조 결과(연결 보정), 결과 아님",
        name + "a, 실행 끝, 결과 아님",
        name + "b, 실패",
        name + "c, 실패, 결과 아님",
    ]  # fmt: skip


def test_every_row_of_runs_has_a_header_and_every_curve_a_name():
    src = page_js()
    assert src.count('role: "rowheader", scope: "row", "aria-label"') == 3  # run, fold, spend
    assert "of: runHeard(r)" in src and "수렴 곡선`" in src
    for body in ("runsGroup", "runRow", "spendRow"):
        text = re.search(rf"^function {body}\(.*?^\}}", src, re.M | re.S).group(0)
        assert 'cell("what"' not in text and 'cell("c-run"' not in text, body


def test_the_arrows_go_from_row_to_row_and_up_to_the_search():
    """Down and Up keep to the same kind of control; above the first name is the search box, and
    a control that is not shown is passed over. Other keys and Ctrl are left alone."""
    code = """(() => {
      const seen = [], at = (id, q, shown = true) => ({ id, matches: s => s === q, focus: () => seen.push(id),
        closest: () => ({}), getClientRects: () => shown ? [1] : [] });
      const [name, tick] = RUNS_STOPS, all = { [name]: [at("a", name), at("b", name, false), at("c", name)],
        [tick]: [at("ta", tick), at("tc", tick)] };
      let on; runsArrows({ addEventListener: (_, f) => { on = f; }, querySelectorAll: q => all[q] || [] },
        () => ({ focus: () => seen.push("search") }));
      const press = (target, key, more = {}) => { let took = false; on({ key, target, preventDefault: () => { took = true; }, ...more }); return took; };
      const took = [press(all[name][0], "ArrowDown"), press(all[name][2], "ArrowUp"), press(all[name][0], "ArrowUp"),
        press(all[name][2], "ArrowDown"), press(all[tick][0], "ArrowDown"), press(all[tick][0], "ArrowUp"),
        press(all[name][0], "End"), press(all[name][0], "ArrowDown", { ctrlKey: true })];
      return { seen, took };
    })()"""  # noqa: E501
    got = _js(("runsShown", "RUNS_STOPS", "runsArrows"), code)
    assert got == {"seen": ["c", "a", "search", "tc"], "took": [True] * 6 + [False] * 2}


def test_only_a_confirmed_design_is_set_beside_its_reference():
    """R7-10: `gain` is the reference's mean compliance over the design's, minus 1, so a gain
    of 4.88 is a reference of 5.9 times the compliance, not 4.9."""
    rows = [_run("a", 0.01, gain=4.8827), _run("b", 0.05), _run("c", 0.05, gain=-0.1),
            _run("d", 0.01, gain=4.88, converged=False, verification="unconverged"),
            _run("e", 0.01, gain=4.88, refused="cut"),
            _run("f", 0.01, gain=4.88, synthetic=True)]  # fmt: skip
    got = _js((*LIST, "runGain"), f"{json.dumps(rows)}.map(runGain)")
    line = "같은 질량의 참조 설계는 평균 컴플라이언스가 이 설계의 {}배입니다."
    assert got == [line.format("5.9"), None, line.format("0.9"), None, None, None]


def test_a_tool_appears_with_enough_runs_to_use_it_on_and_stays():
    """R8-23: search and filters from 9 runs on or while one is active, comparing from 2 curves."""
    names = (*LIST, "RUNS_FEW", "runsComparable", "runsTools", "runsHave", "runsBy")
    ui = {"q": "", "state": [], "problem": [], "place": [], "picked": [], "choosing": False}

    def tools(n: int, had: dict | None = None, curve: bool = True, **over) -> str:
        rs = [_run(str(i), 0.1 if curve else None) for i in range(n)]
        args = ", ".join(json.dumps(x) for x in (rs, {**ui, **over}, had))
        return " ".join(k for k, on in _js(names, f"runsTools({args})").items() if on)

    assert [tools(n) for n in (0, 1, 2, 8, 9)] == [
        "", "", "sort pick", "sort pick", "find sort pick"]  # fmt: skip
    assert tools(9, curve=False) == "find sort"
    assert tools(2, state=["failed"]) == "find sort pick" and tools(0, q="x") == ""
    assert tools(0, {"find": True, "sort": True, "pick": True}) == "find sort pick"


def test_an_order_by_a_value_nobody_has_is_the_newest_first():
    names = (*LIST, "runsHave", "runsBy")
    rs, by = [_run("a", 0.1)], {"key": "usd", "dir": -1}
    assert _js(names, f"runsBy({json.dumps(rs)}, {json.dumps(by)})") == {"key": "at", "dir": -1}
    rs[0]["batch_usd"] = 0
    assert _js(names, f"runsBy({json.dumps(rs)}, {json.dumps(by)})") == by
