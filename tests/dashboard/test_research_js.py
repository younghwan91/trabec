"""The 연구 view's own logic (dashboard/web/research.js, its pure helpers run under node): the
evidence meters follow Q4's rule and the lanes are grouped with what is stuck first."""

import json
import shutil

import pytest

from tests.dashboard.test_status_js import _js

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
METERS = ("isNum", "ratio", "GAIN_OVER_SCATTER", "gainLimit", "gainTop", "sigmaMeters")
LANES = ("LANE", "NO_PHASE", "laneGroups")


def _meters(sigmas):
    return _js(METERS, f"sigmaMeters({json.dumps(sigmas)})")


def test_gains_and_their_limits_share_one_scale():
    """The limit's mark sits at 2 x scatter on the scale of the largest gain, so a filled part past
    the mark is exactly the rule `gain > 2 x scatter`."""
    a, b = _meters({"15": {"iou": 0.5, "gain": 0.1, "scatter": 0.08, "pass": False},
                    "30": {"iou": 0.2, "gain": 0.4, "scatter": 0.05, "pass": True}})  # fmt: skip
    assert (a["gainAt"], a["limitAt"]) == (pytest.approx(25), pytest.approx(40))
    assert (b["gainAt"], b["limitAt"]) == (pytest.approx(100), pytest.approx(25))


def test_a_missing_or_refused_number_draws_no_meter():
    neg, none, refused = _meters({"15": {"iou": 0.8, "gain": -0.05, "scatter": 0.04}, "30": None,
                                  "45": {"pass": False, "invalid": {"reason": "cut"}}})  # fmt: skip
    assert neg["gainAt"] == 0 and neg["gain"] == -0.05  # an empty meter, the number kept
    assert none["gainAt"] is None and none["limitAt"] is None
    assert refused == {"s": "45", "invalid": "cut"}
    assert _meters(None) == []


def test_a_small_scatter_never_reads_as_zero():
    got = _js(("isNum", "researchPct", "researchSpread"), "[0.0002, 0.026, 0].map(researchSpread)")
    assert got == ["<0.1", "2.6", "0.0"]
    got = _js(("isNum", "researchPct"), "[-0.052, -0.0001, null].map(researchPct)")
    assert got == ["\u22125.2", "0.0", "—"]


def test_unlike_answers_are_counted_never_joined():
    """R7-01: a pass and a failure never read as either; a question nothing was measured for is not
    judged, and one judged on unlike examples is."""

    def q(status, *examples):
        return {"status": status, "examples": [{"status": s} for s in examples]}

    asked = [q("mixed", "fail", "pass", "pass"), q("pass", "pass", "pass"), q("refused", "refused"),
             q("mixed", "aborted", "pass"), q("none")]  # fmt: skip
    names = ("VLAB", "questionWord", "questionJudged")
    got = _js(names, f"{json.dumps(asked)}.map(v => [questionWord(v), questionJudged(v)])")
    assert got == [["통과 2 · 실패 1", True], ["통과", True], ["0/1 거부", False],
                   ["통과 1 · 중단됨 1", True], ["아직 없음", False]]  # fmt: skip


def test_a_refused_grid_stays_under_its_example():
    """Each example shows the record that answers, then the newest at every other h and what still
    runs; the others are folded, a supplementary one is in neither."""

    def r(status, h, sup=False):
        return {"status": status, "h_mm": h, "supplementary": sup}

    results = [r("running", 2.5), r("pass", 5, True), r("pass", 2.5), r("refused", 5),
               r("pass", 2.5), r("refused", 5)]  # fmt: skip
    ex = {"example": "w", "status": "pass", "record": 2, "records": [0, 2, 3, 4, 5]}
    got = _js(
        ("researchShown",), f"researchShown({json.dumps({'results': results, 'examples': [ex]})})"
    )
    assert [g["rows"] for g in got["groups"]] == [[2, 0, 3]] and got["rest"] == [4, 5]


def _lane(i, status, phase, hour):
    return {"id": i, "status": status, "phase": phase, "updated_at": f"2026-12-20T{hour:02}:00:00Z"}


def _groups(by):
    lanes = [_lane("a", "done", "P0", 9), _lane("b", "in_progress", "P1", 8),
             _lane("c", "fixing", None, 7), _lane("d", "blocked", "P1", 1),
             _lane("e", "fixing", "P0", 8), _lane("f", "review", "P9", 2)]  # fmt: skip
    phases = [{"id": "P0", "name": "x"}, {"id": "P1", "name": "y"}, {"id": "P2", "name": "z"}]
    expr = f"laneGroups({json.dumps(lanes)}, {json.dumps(by)}, {json.dumps(phases)})"
    return [[g["key"], [x["id"] for x in g["lanes"]]] for g in _js(LANES, expr)]


def test_lanes_by_state_put_what_is_stuck_first():
    assert _groups("status") == [["blocked", ["d"]], ["fixing", ["e", "c"]], ["review", ["f"]],
                                 ["in_progress", ["b"]], ["done", ["a"]]]  # fmt: skip


def test_lanes_by_phase_keep_the_plan_and_lose_no_lane():
    """An empty phase stays in sight; an unknown phase gets its own group; no phase comes last."""
    assert _groups("phase") == [["P0", ["e", "a"]], ["P1", ["d", "b"]], ["P2", []], ["P9", ["f"]],
                                ["단계 없음", ["c"]]]  # fmt: skip
