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


@needs_node
def test_the_button_does_what_the_refusal_advises():
    """A refusal that says to close the window stands over [창 닫기]; any other asks again."""
    close = ("max_usd", "max_iter", "h_mm", "digest", "rev", "draft", "run")
    got = _js(*[("adviceCloses", [f]) for f in (*close, "typed", "assertion", None, "other")])
    assert got == [True] * len(close) + [False] * 4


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
def test_a_timeline_shows_only_the_stages_a_job_entered():
    jobs = [{"state": "queued"}, {"state": "submitting"}, {"state": "running", "live": "x"},
            {"state": "done", "out_dir": "editor-1"}, {"state": "failed", "out_dir": "editor-1"},
            {"state": "failed", "files": {}}, {"state": "budget_refused"},
            {"state": "cancelled"}]  # fmt: skip
    ran = ["done", "done", "done", "end"]
    assert _js(*[("jobStages", [j]) for j in jobs]) == [
        ["now", "skip", "skip", "skip"],
        ["done", "now", "skip", "skip"],
        ["done", "done", "now", "skip"],
        ran,
        ran,
        ["done", "done", "skip", "end"],  # it failed while preparing: it never ran
        ["done", "skip", "skip", "end"],
        ["done", "skip", "skip", "end"],
    ]


@needs_node
def test_the_cost_meter_tells_reserved_from_spent():
    run = {"max_usd": 0.05}
    held, spent, over, none = _js(
        ("jobCost", [{"run": run, "usd": None, "reserved_usd": 0.05}]),
        ("jobCost", [{"run": run, "usd": 0.025, "reserved_usd": 0}]),
        ("jobCost", [{"run": run, "usd": 0.06}]),
        ("jobCost", [{"run": run, "usd": None, "reserved_usd": 0}]),
    )
    assert held["held"] and held["percent"] == 100
    assert not spent["held"] and spent["percent"] == 50 and not spent["over"]
    assert over["over"] and over["percent"] == 100 and none is None


@needs_node
def test_only_a_verified_design_is_green_and_no_non_result_is_neutral():
    states = jobs.STATE_KO
    tones = dict(zip(states, _js(*[("jobTone", [{"state": s}]) for s in states]), strict=True))
    assert "good" not in tones.values()
    assert all(tones[s] for s, text in states.items() if "결과 아님" in text), tones
    labels = ["fem", "fem_final", "unconverged", "supplementary", "synthetic", "unknown", None]
    got = _js(*[("jobTone", [{"state": "done", "label": x}]) for x in labels])
    assert got == ["good", "good", "warn", "warn", "warn", "", ""]
    assert _js(("jobTone", [{"state": "refused", "label": "fem"}])) == ["warn"]


@needs_node
def test_the_slots_joined_are_the_status_line():
    parts = ["진행 중 — 결과 아님", "반복 41", "J/J0 0.620", "예약 0.043 USD"]
    slots = _js(("statusSlots", [parts]))[0]
    assert [s for s, _ in slots] == ["state", "facts", "cost"]
    assert " · ".join(" · ".join(texts) for _, texts in slots) == " · ".join(parts)


@needs_node
def test_a_curve_needs_two_steps_and_a_j0():
    ok, one, no_j0 = _js(
        ("curveShape", [{"steps": [[0, 2.0], [1, None], [4, 1.0]], "j0": 2.0}, 100, 20]),
        ("curveShape", [{"steps": [[0, 2.0]], "j0": 2.0}, 100, 20]),
        ("curveShape", [{"steps": [[0, 2.0], [1, 1.0]], "j0": None}, 100, 20]),
    )
    assert (ok["first"], ok["last"], ok["now"], ok["points"]) == (0, 4, 0.5, 2)
    assert ok["d"] == "M0.0 3.0L100.0 17.0" and one is None and no_j0 is None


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
