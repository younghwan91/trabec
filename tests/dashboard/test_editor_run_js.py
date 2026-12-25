"""editor-run.js under node: what the confirm window and the job list word and measure. None of it
is a check of the run path; the lock, the typed digits and the requests are editor-form.js's."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from dashboard.editor import jobs

WEB = Path(__file__).resolve().parents[2] / "dashboard" / "web"
RUN_JS = WEB / "editor-run.js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="needs node")

SCRIPT = """
(async () => {
  const [url, json] = process.argv.slice(-2);
  const R = await import(url);
  console.log(JSON.stringify(JSON.parse(json).map(([fn, args]) => R[fn](...args))));
})();
"""


def _js(*calls):
    out = subprocess.run([NODE, "-e", SCRIPT, "--", RUN_JS.as_uri(), json.dumps(calls)],
                         capture_output=True, text=True, timeout=60)  # fmt: skip
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@needs_node
def test_the_meter_says_read_only_when_the_lock_opened():
    """100 % is the lock's own answer: a window seen to within a pixel still reads 99."""
    calls = [(500, 2000, False), (1999.9, 2000, False), (2000, 2000, False), (300, 2000, True),
             (0, 0, False)]  # fmt: skip
    assert _js(*[("readPercent", list(c)) for c in calls]) == [25, 99, 99, 100, 0]


@needs_node
def test_the_digest_is_split_and_never_changed():
    digest = "sha256:" + "cb2ea5dd" + "e4" * 28
    good, odd = _js(("digestParts", [digest]), ("digestParts", ["md5:xyz"]))
    assert good["digits"] == digest[7:15]
    assert good["prefix"] + good["digits"] + good["rest"] == digest
    assert odd == {"prefix": "", "digits": "", "rest": "md5:xyz"}
    got = _js(*[("firstWrong", [t, "cb2ea5dd"]) for t in ("", "CB2E", "cb3e", "00000000")])
    assert got == [None, None, 3, 1]


def _refused(status, field=None, error="이유"):
    return {"status": status, "ok": False, "body": {"error": error, "field": field}}


@needs_node
def test_each_refusal_has_the_button_that_helps():
    """Asking again is offered only where it can succeed; each button does what the words advise."""
    want = [
        (_refused(409, "passkey"), "enroll"), (_refused(409, "queue"), "jobs"),
        (_refused(409, "max_usd"), "spend"), (_refused(409, "budget"), "spend"),
        (_refused(422, "max_usd"), "close"), (_refused(422, "max_iter"), "close"),
        (_refused(403), "again"), (_refused(403, "login"), "again"),
        (_refused(403, "assertion"), "again"), (_refused(403, "typed"), "again"),
        (_refused(429), "again"), (_refused(500), "again"),
        ({"status": 0, "ok": False, "body": None, "offline": True}, "again"),
        *((_refused(409, f), "close") for f in ("h_mm", "digest", "rev", None)),
        (_refused(403, "draft"), "close"), (_refused(403, "run"), "close"),
        (_refused(404), "close"), (_refused(409, "geometry.source"), "close"),
    ]  # fmt: skip
    got = _js(*[("nextStep", [r]) for r, _ in want])
    assert [g["act"] for g in got] == [act for _, act in want]
    assert "Tailscale" in got[6]["text"]
    assert all("창을 닫고" in g["text"] for g in got if g["act"] == "close" and g["text"])


@needs_node
def test_a_device_error_is_told_in_the_readers_words():
    raw = "The relying party ID is not a registrable domain suffix of the current domain."
    names = ("NotAllowedError", "SecurityError", "OperationError", "NotSupportedError", "Odd")
    got = _js(*[("deviceWords", [{"name": n, "message": raw}]) for n in names])
    assert not any("relying" in g["text"] for g in got)
    assert [g["raw"] for g in got] == ["", *[raw] * 4]
    assert [g["act"] for g in got] == [None, "close", None, "close", None]
    assert all("[패스키로 실행]" in g["text"] for g in got if g["act"] is None)


@needs_node
def test_only_a_clear_refusal_says_that_nothing_was_queued():
    answers = [
        {"status": 0, "body": None, "offline": True}, _refused(500), _refused(502),
        {"status": 502, "body": None}, {"status": 201, "body": None}, {"status": 404, "body": None},
        _refused(409, "max_usd"), _refused(403), _refused(422, "run"),
    ]  # fmt: skip
    got = _js(*[("outcomeUnknown", [a]) for a in answers])
    assert got == [True] * 6 + [False] * 3


@needs_node
def test_the_job_of_an_unanswered_press_is_looked_for():
    """Found only when it was not listed before the press; "none" only at the second look; a list
    that cannot be read never says none; an older twin is no proof when the list was unknown."""
    run = {"h_mm": 2.5, "max_iter": 150, "max_usd": 0.05}
    asked = {"draft": "d1", "rev": 2, "digest": "sha256:a", "run": run, "known": ["0012"]}

    def job(i, **k):
        return {"id": f"{i:04d}", "state": "queued", "draft": "d1", "rev": 2, "digest": "sha256:a",
                "run": run, **k}  # fmt: skip

    old, new = job(12, state="done"), job(13)
    others = [job(14, rev=1), job(15, draft="d2"), job(16, digest="sha256:b"),
              job(17, run={**run, "h_mm": 2.0})]  # fmt: skip
    blind = {**asked, "known": None}
    cases = [
        ([new, old], asked, 0, "found", "0013"),
        ([job(13, state="failed")], asked, 0, "found", "0013"),
        ([old], asked, 0, "looking", None), ([old], asked, 4000, "none", None),
        ([*others, old], asked, 4000, "none", None), ([], asked, 4000, "none", None),
        (None, asked, 0, "looking", None), (None, asked, 4000, "unknown", None),
        ([old], blind, 0, "looking", None), ([old], blind, 4000, "maybe", "0012"),
        (others, blind, 4000, "none", None),
    ]  # fmt: skip
    got = _js(*[("jobAfterPress", [j, a, w]) for j, a, w, *_ in cases])
    assert [(g["state"], g["job"] and g["job"]["id"]) for g in got] == [c[3:] for c in cases]


@needs_node
def test_a_reason_says_the_limit_or_that_no_error_was_kept():
    reasons = ["제한 시간 214초를 넘겨 멈췄습니다", "케이스별 종료 코드 [None]",
               "케이스별 종료 코드 [None, 1]", "케이스별 종료 코드 [1]",
               "케이스별 종료 코드 [1] · ValueError: x", None]  # fmt: skip
    got = _js(*[("whyEnded", [{"reason": r, "timeout_s": 214}]) for r in reasons])
    assert got == [{"limit": 214}, {"limit": 214}, {"bare": True}, {"bare": True}, {}, {}]


@needs_node
def test_an_empty_stage_says_the_true_reason():
    """Deleted: only after a 404; what may still come is asked for again."""
    errs = [{"message": "설계 파일을 불러오지 못했습니다(HTTP 404)."}, {"message": "x(HTTP 503)."},
            {"name": "TypeError", "message": "Failed to fetch"},
            {"message": "STL 파일에 삼각형이 없습니다."}]  # fmt: skip
    got = _js(*[("stageWords", [e]) for e in errs])
    assert [g["retry"] for g in got] == [False, True, True, False]
    assert ["지워졌" in g["text"] for g in got] == [True, False, False, False]
    assert "fetch" not in got[2]["text"]


@needs_node
def test_the_run_box_knows_these_conditions_are_a_job():
    """The same draft, revision and run settings; a job still going counts before a finished one, a
    failed or cancelled one never does."""
    run = {"h_mm": 2.5, "max_iter": 150, "max_usd": 0.05}

    def job(i, state, **k):
        return {"id": f"{i:04d}", "state": state, "draft": "d1", "rev": 2, "run": run, **k}

    jobs_ = [job(16, "done"), job(13, "running"), job(12, "queued", rev=1)]
    calls = [("sameRun", [jobs_, "d1", 2, run]), ("sameRun", [jobs_[:1], "d1", 2, run]),
             ("sameRun", [jobs_, "d1", 2, {**run, "max_usd": 0.06}]),
             ("sameRun", [jobs_, "d2", 2, run]),
             ("sameRun", [[job(9, "failed"), job(8, "cancelled")], "d1", 2, run])]  # fmt: skip
    going, done, *others = _js(*calls)
    assert going["id"] == "0013" and done["id"] == "0016" and others == [None] * 3
    words = _js(*[("sameRunText", [j]) for j in (job(14, "queued"), going, done)])
    assert words == [
        "이 조건은 작업 #14로 대기열에 있습니다.",
        "이 조건은 작업 #13으로 실행 중입니다.",
        "이 조건은 작업 #16으로 이미 끝까지 실행했습니다.",
    ]


@needs_node
def test_only_a_job_that_waits_or_runs_shows_its_stages():
    """An ended job's mark says how it ended: no stages, and it stands under those going."""
    going = [{"state": s} for s in ("queued", "submitting", "running")]
    ended = [{"state": s} for s in sorted(jobs.ENDED)]
    assert _js(*[("jobStages", [j]) for j in (*going, *ended)]) == [
        ["now", "next", "next", "next"],
        ["done", "now", "next", "next"],
        ["done", "done", "now", "next"],
        *[None] * len(ended),
    ]
    mixed = [{"id": 5, "state": "done"}, {"id": 4, "state": "running"},
             {"id": 3, "state": "failed"}, {"id": 2, "state": "queued"}]  # fmt: skip
    assert [j["id"] for j in _js(("jobOrder", [mixed]))[0]] == [4, 2, 5, 3]


@needs_node
def test_the_cost_of_an_ended_job_is_red_only_over_its_cap():
    run = {"max_usd": 0.05}
    spent, over, held, uncapped = _js(
        ("jobSpent", [{"run": run, "usd": 0.025}]),
        ("jobSpent", [{"run": run, "usd": 0.06}]),
        ("jobSpent", [{"run": run, "usd": None, "reserved_usd": 0.05}]),
        ("jobSpent", [{"usd": 0.05}]),
    )
    assert spent == {"percent": 50, "over": False} and over == {"percent": 120, "over": True}
    assert held is None and uncapped is None


@needs_node
def test_only_a_label_is_green_and_no_non_result_is_neutral():
    """The list and the head of the 3D view take the same class, so one job has one mark."""
    states = {s: t for s, t in jobs.STATE_KO.items() if s != "done"}
    marks = dict(zip(states, _js(*[("jobMark", [{"state": s}]) for s in states]), strict=True))
    assert not any("good" in m for m in marks.values())
    assert all(m != "st-mark" for s, m in marks.items() if "결과 아님" in states[s]), marks
    assert marks["running"] == "st-mark solid warn" and marks["refused"] == "st-mark bad"
    labels = ["fem", "unconverged", "synthetic", "running", None, "x y"]
    got = _js(*[("jobMark", [{"state": "done", "label": x}]) for x in labels])
    assert got == ["ver fem", "ver unconverged", "ver synthetic", *["ver unknown"] * 3]
    assert _js(("jobMark", [{"state": "refused", "label": "fem"}])) == ["st-mark bad"]


@needs_node
def test_the_slots_joined_are_the_status_line():
    parts = ["진행 중 — 결과 아님", "반복 41", "J/J0 0.620", "예약 0.043 USD"]
    slots = _js(("statusSlots", [parts]))[0]
    assert [s for s, _ in slots] == ["state", "facts", "cost"]
    assert " · ".join(" · ".join(texts) for _, texts in slots) == " · ".join(parts)


@needs_node
def test_a_curve_needs_two_steps_and_says_its_base():
    """J/J0 only where the live file holds J0; else the figure is of the first step and says so."""
    ok, one, no_j0, later = _js(
        ("curveShape", [{"steps": [[0, 2.0], [1, None], [4, 1.0]], "j0": 2.0}, 100, 20]),
        ("curveShape", [{"steps": [[0, 2.0]], "j0": 2.0}, 100, 20]),
        ("curveShape", [{"steps": [[0, 2.0], [1, 1.0]], "j0": None}, 100, 20]),
        ("curveShape", [{"steps": [[167, 2.0], [168, 1.0]], "j0": None}, 100, 20]),
    )
    assert (ok["first"], ok["last"], ok["now"], ok["points"]) == (0, 4, 0.5, 2)
    assert ok["d"] == "M0.0 3.0L100.0 17.0" and one is None
    assert ok["name"] == "J/J0" and no_j0["now"] == 0.5
    assert no_j0["name"] == "J, 첫 반복 = 1" and later["name"] == "J, 반복 167회 = 1"


def test_the_window_still_locks_blocks_and_signs():
    """The redesign's hooks only look: the step shown is set in cfPaint, which enables nothing,
    and this module names no request and no credential."""
    src = (WEB / "editor.js").read_text()
    paint = re.search(r"^function cfPaint\(\) \{.*?^\}", src, re.M | re.S).group(0)
    assert "disabled" not in paint and "unlocked = " not in paint
    assert "F.confirmUnlocked(box.scrollTop, box.clientHeight, box.scrollHeight)" in src
    pure = RUN_JS.read_text()
    assert "fetch(" not in pure and "navigator" not in pure and "document" not in pure
    for word in ("FEM 확인", "SYNTHETIC", "미수렴", "미상"):
        assert word not in pure, word


@needs_node
def test_a_theme_change_reaches_every_open_stage():
    """The confirm window's stage stayed light when the system went dark under it."""
    src = (WEB / "editor.js").read_text()
    made = set(re.findall(r"(S\.\w+) = new Viewer\(", src))
    fn = re.search(r"^function rethemeStages\(\) \{.*\}$", src, re.M).group(0)
    assert made == {"S.viewer", "S.cfViewer"} and all(v in fn for v in made)
    assert src.count("rethemeStages)") == 2  # the page's own theme button and the system's change
    js = f"""{fn}
      let n = 0; const v = {{ theme: () => n++ }}; let S = {{ viewer: v, cfViewer: null }};
      rethemeStages(); S = {{ viewer: v, cfViewer: v }}; rethemeStages(); console.log(n);"""
    out = subprocess.run([NODE, "-e", js], capture_output=True, text=True, timeout=60)
    assert out.stdout.strip() == "3", out.stderr
