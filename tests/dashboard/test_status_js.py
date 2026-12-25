"""The research page's status words (dashboard/web/app.js, its pure helpers run under node): an
unconverged run is never FEM 확인 and is no result, a live view's badge follows its frame (a run
that ended or stopped is never 진행 중) and stops reading frames after the last one, and the
headline of 개요 is amber while it lists 주의 lines. Skipped without node."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.dashboard.page_src import page_css, page_js

WEB = Path(__file__).resolve().parents[2] / "dashboard" / "web"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="needs node")


def _decl(src: str, name: str) -> str:
    """The top-level `function name(...) {...}` or `const name = ...;` of the page's scripts."""
    m = re.search(rf"^(?:async )?function {name}\(.*?^\}}$", src, re.M | re.S) or re.search(
        rf"^const {name} = .*?;$", src, re.M | re.S
    )
    assert m, name
    return m.group(0)


def _js(names: tuple[str, ...], expr: str):
    src = page_js()
    code = "\n".join(_decl(src, n) for n in names) + f"\nconsole.log(JSON.stringify({expr}));"
    out = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


RUN = ("runStatus", "LIMIT_STOPS", "unconverged", "NOT_RESULT_FLAGS", "flagged", "NO_DESIGN",
       "runStates", "runVerdict", "RUN_ST", "ownLabel", "VER_STATES", "runChip",
       "notResult")  # fmt: skip


def _verdicts(runs: list[dict]) -> list[list]:
    """[verdict, RUN_ST row, row chip, 3D chip] of each run."""
    expr = (f"{json.dumps(runs)}.map(r => [runVerdict(r), RUN_ST[runVerdict(r)], runChip(r), "
            "notResult(r)])")  # fmt: skip
    return _js(RUN, expr)


def test_a_run_is_green_only_when_its_own_folder_has_fem_evidence():
    """Only a run whose own folder's records media.py's rule calls "fem" (`verification`, set by
    runs.py per folder; that rule needs a converged run) reads green "FEM 확인". A run that stopped
    on its time or step limit reads amber "미수렴" with the gallery's chip; a supplementary,
    synthetic or unverified run, or one without FEM evidence, reads the neutral process state
    "실행 끝" (its flag badge, or the folder's own label, 미상 without one, says the rest)."""
    ok = {"status": "ok", "returncode": 0, "converged": True, "stopped_by": "rule",
          "design": {"path": "build/runs/a/design.stl"}, "verification": "fem"}  # fmt: skip
    runs = [
        ok,
        {**ok, "supplementary": True},
        {**ok, "synthetic": True},
        {**ok, "unverified": True},
        {**ok, "verification": "unknown"},
        {**ok, "verification": None},
        {**ok, "verification": "check_failed"},
        {**ok, "converged": None},  # the folder's "fem" already needs a converged record
        {**ok, "converged": False, "stopped_by": "max_seconds"},
        {**ok, "converged": None, "stopped_by": "max_iter"},
        {**ok, "converged": None, "verification": "unconverged"},
        {**ok, "status": "failed", "returncode": 3, "converged": False, "stopped_by": "max_iter"},
        {**ok, "refused": "evaluate_binary: not connected"},
        {"status": "ok", "returncode": 0, "converged": None, "args": ["-m", "pytest"]},  # no design
        {"status": "unknown", "source": "local", "design": {"path": "x/design.stl"}},
    ]
    got = _verdicts(runs)
    assert [g[0] for g in got] == ["result", "ended", "ended", "ended", "ended", "ended", "ended",
                                   "result", "unconverged", "unconverged", "unconverged", "failed",
                                   "refused", "ended", "unknown"]  # fmt: skip
    for (v, st, _, _), r in zip(got, runs, strict=True):
        if v != "result":
            assert "FEM 확인" not in st and st[0] != "good-ink", r
    assert got[0][1] == ["good-ink", "ok", "✓", "FEM 확인"]
    assert got[1][1] == [None, "unk", "–", "실행 끝"]
    assert got[8][1] == ["warn-ink", "warn", "!", "미수렴"]
    # the chips: the gallery's words; a flagged run carries its own badge instead
    u = "unconverged"
    assert [g[2] for g in got] == [None, None, None, None, "unknown", "unknown", "check_failed",
                                   None, u, u, u, None, "refused", None, None]  # fmt: skip
    assert [g[3] for g in got] == [None, None, None, None, "unknown", "unknown", "check_failed",
                                   None, u, u, u, "not_a_result", "refused", "unknown",
                                   "unknown"]  # fmt: skip


def test_a_linked_design_is_never_green():
    """runs.py flags a design reached through a link (`linked`, verification unknown): even with
    a stale "fem" it reads the neutral "실행 끝", and the row and 3D view badge it."""
    run = {"status": "ok", "returncode": 0, "converged": True, "verification": "fem",
           "linked": True, "design": {"path": "x/design.stl"}}  # fmt: skip
    assert _verdicts([run])[0][0] == "ended"
    src = page_js()
    assert "r.linked ?" in _decl(src, "flagBadges") and "링크된 형상" in src


def test_stop_reasons_are_korean():
    got = _js(("STOP",), '["max_seconds", "max_iter", "objective"].map(k => STOP[k])')
    assert got == ["시간 상한", "반복 상한", "목적함수 수렴"]


def test_an_editor_run_is_named_as_in_the_editor():
    """The problem and h, then its job number where another run's folder stands: the job list of the
    problem editor says the same. Without a recorded problem it is no module name ("trabec.cli")."""
    cli = ["-m", "trabec.cli", "p0", "run", "build/editor/jobs/0013/scene.yaml", "--h", "5"]
    folder = "editor-0013-20261222T015533Z"
    runs = [
        {"job": 13, "example": "cantilever", "h_mm": 2.5, "args": cli, "out_dir": folder},
        {"job": 13, "h_mm": 5.0, "args": cli, "out_dir": folder},
        {"example": "cantilever", "h_mm": 2.5, "out_dir": "t8-slow-20261220T140836Z"},
        {"args": ["-m", "spikes.scan2to.run", "--stage", "optimise"]},
    ]
    got = _js(("runTitle", "runName"), f"{json.dumps(runs)}.map(r => [runTitle(r), runName(r)])")
    assert got == [
        ["cantilever ·\u00a0h\u00a02.5\u00a0mm", "작업 #13"],
        ["편집기 실행 ·\u00a0h\u00a05\u00a0mm", "작업 #13"],
        ["cantilever ·\u00a0h\u00a02.5\u00a0mm", "t8-slow"],
        ["spikes.scan2to.run", ""],
    ]


LIVE = ("LIVE_LIST_MS", "LIVE_IDLE_MS", "LIVE_LABEL", "liveBadge", "liveDelay", "liveRetry",
        "liveEvery")  # fmt: skip


def test_a_live_state_is_as_old_as_its_last_answer():
    """R8-11: without answers the age goes on counting; after a minute the run is no longer called
    진행 중. A run that ended stays ended, and an old frame of a server that answers is its own."""
    names = ("LIVE_LIST_MS", "LIVE_UNHEARD_S", "liveAge", "liveUnheard", "liveAgeWords")
    f = "{ age_seconds: 1 }"
    at = "[0, 11, 70, 7300].map(s => liveAgeWords(F, 0, 1000 * s))".replace("F", f)
    assert _js(names, at) == [
        "1초 전 갱신", "12초 전 갱신",
        "1분째 소식이 없습니다", "2시간째 소식이 없습니다"]  # fmt: skip
    assert _js(names, "liveUnheard({ age_seconds: 300 }, 0, 2000)") is False
    badge = _js(LIVE, "[{ live: true }, { final: true }].map(f => liveBadge(f, true).text)")
    assert badge == ["소식 없음 — 결과 아님", "최적화 끝 — 결과 아님"]


def test_a_live_badge_follows_its_frame():
    """진행 중 only while the run writes frames; a final frame says the optimisation ended and a
    silent one that it stopped, each "결과 아님". Frames are read every 0.5 s while it runs,
    slowly while it is silent (it may go on), never again after its final frame."""
    frames = [{"live": True, "final": False}, {"live": True, "final": True},
              {"live": False, "final": True}, {"live": False, "final": False}]  # fmt: skip
    got = _js(LIVE, f"{json.dumps(frames)}.map(f => [liveBadge(f), liveDelay(f)])")
    (live, d_live), (final, d_final), (old, d_old), (stopped, d_stopped) = got
    assert live["text"] == "진행 중 — 결과 아님" and live["key"] == "live" and d_live == 500
    for b in (final, old, stopped):
        assert "진행 중" not in b["text"] and "결과 아님" in b["text"], b
    assert final["text"] == old["text"] == "최적화 끝 — 결과 아님"
    assert stopped["text"] == "멈춤 — 결과 아님"
    assert d_final is None and d_old is None and d_stopped >= 5000
    wait = _js(LIVE, "liveBadge(null)")  # no frame yet (a stopped run, too): neutral
    assert wait["key"] == "wait" and wait["text"] == "결과 아님" and "최적화 중" not in wait["tip"]


def test_live_reads_back_off_and_the_footer_says_how_often():
    """Failed frame reads wait longer each time (up to the idle wait), never 0.5 s forever; the
    footer names the wait actually used, or that no more frames are read."""
    got = _js(LIVE, "[1, 2, 3, 4, 5, 9].map(liveRetry)")
    assert got[0] > 500 and got == sorted(got) and got[-1] == 10000
    assert _js(LIVE, "[500, 10000, null].map(liveEvery)") == [
        "0.5초마다 확인", "10초마다 확인", "마지막 프레임 · 더 읽지 않음"]  # fmt: skip


def test_health_headline_is_amber_with_warnings():
    got = _js(("healthHead",), "[healthHead(2, 5), healthHead(0, 16), healthHead(0, 0)]")
    assert got == [["bad", "✕", "고장 2건"], ["warn", "!", "고장 없음 · 주의 16건"],
                   ["ok", "✓", "고장 없음"]]  # fmt: skip


def test_page_wiring():
    """The helpers are what the page draws with: the run row, the 3D badges, the live view, the
    headline and the freshness box (which names the age of state.json itself)."""
    src = page_js()
    row = _decl(src, "runRow")
    assert "runVerdict(r)" in row and "FEM 확인" not in row
    assert "runMarkPair(r, true)" in row and "runChip(r)" in _decl(src, "runMarkPair")
    assert "notResult(r)" in _decl(src, "v3dMarks") and "v3dMarks(r)" in _decl(src, "open3d")
    tick = _decl(src, "liveTick")
    # a density that cannot be read (replaced, an error status, a bad URL) backs off as a frame does
    miss = re.search(r"\} else \{(.*?)return schedule\(\);", tick, re.S)
    assert miss and "wait = liveRetry(misses)" in miss.group(1), tick
    assert "liveMark(f)" in tick and "liveBadgeEl(f" in _decl(src, "liveMark")
    assert "liveDelay(f)" in tick and "liveRetry(" in tick
    assert "liveEvery(" in tick and "liveEvery(" in _decl(src, "openLive")
    assert "flagBadges(r)" in _decl(src, "runRow") and "flagBadges(r)" in _decl(src, "v3dMarks")
    assert "화면을 30초마다 자동" in _decl(src, "renderFresh")
    assert "liveBadgeEl(" in _decl(src, "renderLive") and "liveBadge(f, " in _decl(
        src, "liveBadgeEl"
    )
    assert "healthHead(" in _decl(src, "renderHealth")
    assert "updated_at" in _decl(src, "renderFresh") and "진행 기록" in _decl(src, "renderFresh")
    html = (WEB / "index.html").read_text()
    assert 'id="v3d-live-badge"' in html
    assert ">진행 중 — 결과 아님<" not in html  # the live bar's badge comes from the frame


def test_a_supplementary_line_never_reads_as_a_verdict():
    """Q4's supplementary result (a connect_cut repair) says how it compares with the criterion as
    a reference only: never the verdict words "통과" / "실패" next to "판정 아님"."""
    rows = [{"example": "wall_bracket", "h_mm": 2.5, "status": "pass"}, {"status": "fail"},
            {"status": "running"}]  # fmt: skip
    got = _js(("VLAB", "SUP_VLAB", "supLine"), f"{json.dumps(rows)}.map(supLine)")
    assert got == ["wall_bracket h\u00a02.5\u00a0mm · 기준 충족(참고) · 판정에 쓰지 않음",
                   "기준 미달(참고) · 판정에 쓰지 않음", "진행 중 · 판정에 쓰지 않음"]  # fmt: skip
    for line in got:
        assert "통과" not in line and "실패" not in line
    src = page_js()
    card = _decl(src, "researchQuestion")
    assert "supLine(x)" in card and "researchShown(v)" in card
    results = [{"status": "pass", "h_mm": 5, "supplementary": x} for x in (True, False, False)]
    asked = {"results": results, "examples": [{"status": "pass", "record": 1, "records": [1, 2]}]}
    shown = _js(("researchShown",), f"researchShown({json.dumps(asked)})")
    assert shown["groups"][0]["rows"] == [1] and shown["rest"] == [2]  # the evidence is never one
    assert "vs.map(researchQuestion)" in _decl(src, "renderVerdicts")


def test_the_editor_row_and_the_chip_colours():
    """A job's reason is shown once, as the text line (no duplicate tooltip); the gallery's
    미수렴 chip is amber like the run list's 미수렴, not the red of a broken design."""
    editor = (WEB / "editor.js").read_text()
    tips = re.search(r"const titles = \{(.*?)\};", editor, re.S)
    assert tips and "why" not in tips[1] and "reason" not in tips[1], tips
    assert editor.count("title: titles[slot]") == 1
    assert editor.count("jobWhy(j, st.why)") == 1
    css = page_css()
    tint = re.search(r"[^{}]*\.ver\.unconverged[^{}]*\{([^}]*)\}", css)[1]
    assert "var(--warn-soft)" in tint and "color: var(--warn-ink)" in tint
    assert not re.search(r"\.ver\.unconverged,", css)


# ---- the overview (overview.js) ----------------------------------------------------------------

PROBLEMS = (
    *("REFRESH_MS", "RETRY_KO", "ENDPOINTS", "NO_ANSWER", "serverLost", "lostText", "serverAdvice"),
    *("OV_SOURCE", "OV_LACK", "ovFiles", "ovFileName", "ovUnread", "OV_STATE_PARTS"),
    *("ovStateParts", "stateMissing", "problems", "laneProblems", "ovRunAt", "runProblems"),
)
STUBS = "const D = {}, FAILED = {}; let lastOk = null; const runGroups = () => ({ research: [] });"


def _problems(setup: str):
    src = page_js()
    code = "\n".join([STUBS, *(_decl(src, n) for n in PROBLEMS)])
    code += f"\n{setup}\nconsole.log(JSON.stringify(problems()));"
    out = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_a_lost_server_is_one_fault():
    """No endpoint answers: one 고장 with the time of the last answer, not one per endpoint (the
    rail and the tab title count them). Some fail: each keeps its own line, prs only as 주의."""
    lost = "for (const k of ENDPOINTS) FAILED[k] = NO_ANSWER;"
    [p] = _problems(lost + " lastOk = Date.parse('2026-12-24T10:00:00Z');")
    assert (p["level"], p["title"]) == ("bad", "서버가 응답하지 않습니다")
    assert p["at"] == "2026-12-24T10:00:00.000Z"
    assert [p["at"] for p in _problems(lost)] == [None]  # it never answered
    assert "사설망" in p["sub"]
    # an answer with an error is no silence: the advice is the server's log, not the network
    [p] = _problems("for (const k of ENDPOINTS) FAILED[k] = 'HTTP 500';")
    assert p["title"] == "서버가 오류로 답했습니다(HTTP\u00a0500)"
    assert "로그" in p["sub"] and "사설망" not in p["sub"]
    some = _problems("FAILED.runs = 'HTTP 500'; FAILED.prs = 'HTTP 502';")
    assert [(p["level"], p["title"]) for p in some] == [
        ("bad", "실행 기록을 불러오지 못했습니다"),
        ("warn", "PR 목록을 불러오지 못했습니다"),
    ]


def test_faults_stand_by_what_they_cost_and_say_what_the_page_lacks():
    """Money over a cap first, then money unknown, results and records; one row per source with the
    parser's words behind it, never in it."""
    setup = """
    const spendTotal = () => ({ used: 1, cap: 10 }), ratio = (a, b) => a / b * 100;
    const isNum = v => typeof v === "number", fmtPercent = v => `${Math.round(v)}%`;
    const phaseRows = () => [{ phase: "P0", used: 5, cap: 3 }], ovCapWords = () => "5 / 3 USD";
    D.scenes = { warnings: ["r/build/x/shelf.yaml: 3번째 줄에서 YAML 문법이 틀렸습니다"] };
    D.runs = { runs: [], errors: ["r/a-20261221T173802Z/summary.json: Expecting value: line 1",
      "r/b/case-00.json, final.json: Unterminated string", "r/b/case-00.json, x.json: no"] };
    D.spend = { total: {}, errors: ["r/spend.jsonl line 3: Expecting ','"] };
    D.state = { ok: true, data: { lanes: [] },
      warnings: ["lanes[1] dropped: lanes[1].name must be a string",
      "decisions_pending[0] dropped: decisions_pending[0] must be an object"] };
    const isStale = () => false, isFuture = () => false;"""
    got = _problems(setup)
    assert [(p["level"], p["title"]) for p in got] == [
        ("bad", "P0 지출이 상한의 167%입니다"),
        ("bad", "지출 기록 1건을 읽지 못했습니다"),
        ("bad", "실행 기록 2건을 읽지 못했습니다"),
        ("bad", "장면 파일 1건을 읽지 못했습니다"),
        ("warn", "질문 1건을 읽지 못했습니다"),
        ("warn", "작업 갈래 1건을 뺐습니다"),
    ]
    assert got[2]["sub"].endswith(": a, b") and "Unterminated" in got[2]["raw"]
    assert not any(w in p["sub"] for p in got for w in ("Expecting", "must be", "YAML"))


def test_a_cap_that_is_not_reached_never_reads_as_reached():
    """5.58 of 5.60 USD is 99 % here as in 지출 (spendAlerts), not 100 %."""
    setup = """
    const spendTotal = () => ({ used: 7.85, cap: 10 }), ratio = (a, b) => a / b * 100;
    const isNum = v => typeof v === "number", fmtPercent = v => `${Math.round(v)}%`;
    const phaseRows = () => [{ phase: "P0", used: 5.5821, cap: 5.6 },
      { phase: "P1", used: 5, cap: 5 }];
    const ovCapWords = () => "";
    D.spend = { total: {} };"""
    assert [(p["level"], p["title"]) for p in _problems(setup)] == [
        ("warn", "P0 지출이 상한의 99%입니다"),
        ("warn", "P1 지출이 상한의 100%입니다"),
    ]


def test_a_record_that_never_was_is_no_fault():
    """state.py `missing`: a first day. A file that is broken, or that is gone, is a fault."""
    say = "D.state = { ok: false, missing: %s, data: null, warnings: [], errors: ['%s'] };"
    assert _problems(say % ("true", "state file not found: /x")) == []
    [gone] = _problems(say % ("false", "state file not found any more: /x"))
    [bad] = _problems(say % ("false", "state file unreadable: line 1"))
    assert (gone["level"], gone["title"]) == ("bad", "진행 기록 파일이 없어졌습니다")
    assert (bad["level"], bad["title"]) == ("bad", "진행 기록 파일을 읽지 못했습니다")


def test_an_unknown_count_never_reads_as_none():
    """Rule 49: a lost list is unknown, a list that left a file out is a least, a first day is
    "not yet"; only when all is known does the headline say that nothing waits."""
    names = ("OV_ROWS", "askTitle", "countWords", "ovWaits", "ovSentence", "healthHead")
    say = (
        "((d, s, asks, scenes) => ovSentence(ovWaits(d, s, { asks, scenes }), healthHead(0, 0))"
        ".map(x => x[0]).join(''))"
    )
    s = "[{name: 's'}]"
    got = _js(
        names,
        f"[{say}([], [], 'ok', 'unknown'), {say}([], {s}, 'ok', 'least'),"
        f" {say}([], [], 'least', 'least'), {say}(null, [], 'yet', 'ok'),"
        f" {say}([], [], 'ok', 'ok'),"
        " askTitle({ id: 'x', title: null })]",
    )
    assert got == [
        "질문 없음, 확인할 장면 알 수 없음, 고장 없음",
        "질문 없음, 확인할 장면 적어도 1건, 고장 없음",
        "질문 알 수 없음, 확인할 장면 알 수 없음, 고장 없음",
        "아직 질문 없음, 고장 없음",
        "정할 것도 고장도 없습니다",
        "제목 없는 질문 “x”",
    ]


def test_the_editor_is_off_only_when_the_server_says_so():
    assert _js(("editorState",), "[200, 404, 0, 500, 502, 403].map(editorState)") == [
        *("on", "off", "lost", "lost", "lost", "lost"),
    ]


def test_the_overview_sentence_and_its_rows():
    """Questions and scenes to confirm are counted apart, so a new question shows among dozens of
    scenes; the rows fold the rest, a changed scene is named, and an unreadable state.json never
    reads as "no question"."""
    names = ("OV_ROWS", "askTitle", "countWords", "ovWaits", "ovSentence", "healthHead")
    late = "ovSentence(ovWaits(null, [], {asks: 'wait', scenes: 'wait'}), healthHead(0, 0), true)"
    assert "".join(t for t, _ in _js(names, late)) == "질문 확인 중, 장면 확인 중, 고장 확인 중"
    say = "((d, s, b, w) => ovSentence(ovWaits(d, s), healthHead(b, w)).map(x => x[0]).join(''))"
    d = "[{title: 'a'}, {title: 'b'}, {title: 'c'}, {title: 'e'}]"
    got = _js(
        names,
        f"[{say}({d}, [], 1, 2), {say}([], [], 0, 0), {say}([], [], 0, 3), {say}(null, [], 1, 0),"
        f" {say}({d}, [{{name: 's'}}], 0, 0), {say}([], [{{name: 's'}}], 0, 0)]",
    )
    assert got == [
        "질문 4건, 고장 1건",
        "정할 것도 고장도 없습니다",
        "질문 없음, 고장 없음 · 주의 3건",
        "질문 알 수 없음, 고장 1건",
        "질문 4건, 확인할 장면 1건, 고장 없음",
        "질문 없음, 확인할 장면 1건, 고장 없음",
    ]
    rows = _js(names, f"ovWaits({d}, [{{name: 's'}}, {{name: 'late', state: 'stale'}}])")
    assert (rows["asks"], rows["scenes"]) == (4, 2)
    assert "late" in rows["rows"][-1]["sub"] and rows["rows"][-1]["scenes"] is True
    assert [r["title"] for r in rows["rows"]] == [
        "a",
        "질문이 3건 더 있습니다",
        "장면 2건의 조건을 확인해 주세요",
    ]


def test_the_newest_designs_are_the_runs_own_pictures():
    """Only a run's design.png is a new design (never its comparison, its reference or a picture of
    conditions), newest first, with the verification of the picture and the run that made it, also
    through a copy in another worktree."""
    names = ("OV_DESIGNS", "ovDir", "ovDesigns")

    def item(path, t, root="a", **kw):
        return {
            "root": root,
            "path": path,
            "kind": "design",
            "media": "image",
            "file_mtime": f"2026-12-2{t}T00:00:00Z",
            "verification": "unconverged",
            **kw,
        }

    items = [
        item("build/x/design.png", 1),
        item("build/x/comparison.png", 4),
        item("build/e/part.edit.png", 5),
        item("build/z/design.png", 3),
        item("build/y/design.png", 2, copies=[{"root": "b", "path": "build/y/design.png"}]),
    ]
    runs = [
        {"id": "rx", "root": "a", "design": {"path": "build/x/design.stl"}},
        {"id": "ry", "root": "b", "design": {"path": "build/y/design.stl"}},
        {"id": "none"},
    ]
    media = {"projects": [{"runs": [{"items": items}]}]}
    got = _js(
        names,
        f"ovDesigns({json.dumps(media)}, {json.dumps(runs)})"
        ".map(d => [d.m.path, d.run && d.run.id, d.ids])",
    )
    assert got == [
        ["build/z/design.png", None, []],
        ["build/y/design.png", "ry", ["ry"]],
        ["build/x/design.png", "rx", ["rx"]],
    ]
    tile = _decl(page_js(), "ovTileMade")
    assert "trabecVer.chipFor(m" in tile and "flagBadges(run)" in tile
    assert _js(names, "ovDesigns(undefined, null)") == []


def test_a_phase_over_its_cap_says_the_ledger_has_another():
    words = (
        "[{used: 5.58, cap: 3.3, ledgerCap: 5.6}, {used: 4, cap: 5, ledgerCap: 5, estimate: true}]"
    )
    assert _js(("isNum", "fmtUsd", "ovCapWords"), f"{words}.map(ovCapWords)") == [
        "5.58 / 3.30 USD · 원장에는 상한이 5.60 USD로 적혀 있습니다",
        "4.00 / 5.00 USD (추정)",
    ]


def test_the_part_is_cut_out_of_its_plot():
    """The tile shows the part (the coloured pixels of the left view) in its proportions. An axis
    line may show, its numbers never: the side is hidden from there on. No part: the whole."""
    draw = """(() => {
      const w = 200, h = 100, px = new Uint8ClampedArray(4 * w * h).fill(255);
      const rect = (x0, y0, x1, y1, c) => {
        for (let y = y0; y < y1; y++) for (let x = x0; x < x1; x++) px.set(c, 4 * (y * w + x));
      };
      rect(0, 0, 200, 100, [240, 240, 240, 255]);
      rect(10, 35, 90, 36, [176, 176, 176, 255]);   // a grid line
      rect(28, 10, 29, 80, [0, 0, 0, 255]);         // an axis, left of the part
      rect(71, 45, 74, 50, [20, 20, 20, 255]);      // a number beside the part
      if (PART) rect(30, 40, 70, 60, [60, 120, 190, 255]);
      rect(130, 40, 170, 60, [60, 120, 190, 255]);  // the second view
      return partCrop(px, w, h, 0.5, 4 / 3);
    })()"""
    names = ("partNumbers", "partCrop")
    got = _js(names, draw.replace("PART", "true"))
    box, clip = got["box"], got["clip"]
    assert abs(box["w"] / box["h"] - 4 / 3) < 1e-9 and 40 < box["w"] < 50
    assert (box["x"] + box["w"] / 2, box["y"] + box["h"] / 2) == (50, 50)
    assert 70 <= 200 - clip["r"] <= 71  # the number is hidden, the part is not
    assert clip["l"] <= box["x"] and clip["t"] <= box["y"]  # nothing else is
    assert 100 - clip["b"] >= box["y"] + box["h"]
    assert _js(names, draw.replace("PART", "false")) is None


def test_both_plots_of_a_wide_figure_fill_their_half():
    """partCuts (cut.js) on a picture 200 x 100 with a part in each half: "both" gives two cuts,
    each ending where the other half of the plate begins; "right" shows the second plot; a figure of
    another shape is one plot; a half without a part leaves the picture whole."""
    stub = """
      globalThis.OffscreenCanvas = class {
        constructor(w, h) { Object.assign(this, { w, h }); }
        getContext() {
          const px = new Uint8ClampedArray(4 * this.w * this.h).fill(255);
          return { drawImage: (pic, off) => {
            for (const [x0, y0, x1, y1] of pic.parts) for (let y = y0; y < y1; y++)
              for (let x = Math.max(0, x0 + off); x < Math.min(this.w, x1 + off); x++)
                px.set([60, 120, 190, 255], 4 * (y * this.w + x));
          }, getImageData: () => ({ data: px }) };
        }
      }"""
    left, right = [20, 40, 60, 60], [130, 30, 170, 70]
    ask = f"""(() => {{ {stub}
      const pic = (parts, height = 100) => ({{ width: 200, height, parts }});
      const two = pic([{left}, {right}]), square = pic([{left}, {right}], 150);
      return [partCuts(two, 2, "both"), partCuts(two, 1, "right"), partCuts(two, 1, "left"),
        partCuts(square, 2, "both"), partCuts(pic([{left}]), 2, "both")]; }})()"""
    names = ("partNumbers", "partCrop", "PART_WIDE", "partStyles", "partCut", "partCuts")
    both, second, first, tall, bare = _js(names, ask)
    share = lambda c, k: float(c[k].rstrip("%")) / 100  # noqa: E731
    # where the middle of the part (as a share of the picture's width) comes to stand on the plate
    at = lambda c, x: share(c, "left") + x * share(c, "width")  # noqa: E731
    assert [round(at(both[0], 0.2), 2), round(at(both[1], 0.75), 2)] == [0.25, 0.75]
    assert round(at(second[0], 0.75), 2) == round(at(first[0], 0.2), 2) == 0.5
    sides = [[float(v) / 100 for v in re.findall(r"([\d.]+)%", c["clipPath"])] for c in both]
    assert abs(at(both[0], 1 - sides[0][1]) - 0.5) < 0.01  # the first ends at the middle
    assert abs(at(both[1], sides[1][3]) - 0.5) < 0.01  # and the second begins there
    assert [len(both), len(second), len(first), len(tall), bare] == [2, 1, 1, 1, None]


def test_the_live_strip_keeps_its_rows():
    """Asked every 5 s: a run's row and its button are built once, so the focus stays on it."""
    src = page_js()
    draw = _decl(src, "renderLive")
    assert "LIVE_ROWS.has(r.id)" in draw and "btn(" not in draw and "section(" not in draw
    assert "openLive(row.r)" in _decl(src, "liveRow")


def test_a_local_refused_run_is_a_warning_and_the_refusal_comes_first():
    """A local run has no start on record: its last record's time counts. When it was refused
    and its process broke, the refusal is the title."""
    stubs = """const DAY = 864e5, runGroups = rs => ({ research: rs }),
      runTitle = r => r.id, runWhy = () => null;"""
    now = "Date.parse('2026-12-25T00:00:00Z')"
    runs = [
        {"id": "a", "refused": "cut", "status": "failed", "written_at": "2026-12-24T12:00:00Z"},
        {"id": "b", "status": "failed", "started_at": "2026-12-24T12:00:00Z"},
        {"id": "c", "refused": "cut", "ended_at": "2026-12-20T12:00:00Z"},
    ]
    src = page_js()
    code = "\n".join([stubs, *(_decl(src, n) for n in (*RUN, "ovRunAt", "runProblems"))])
    code += f"\nconsole.log(JSON.stringify(runProblems({json.dumps(runs)}, {now})))"
    out = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert [(p["run"], p["title"]) for p in json.loads(out.stdout)] == [
        ("a", "FEM 확인에서 0/1 설계가 거부되었습니다"),
        ("b", "실행이 실패했습니다"),
    ]


def test_failed_tests_are_one_row_after_the_design_runs():
    """A day of testing hides no failed design: the tests of the period are one row with their count
    and the newest time. A single one keeps its own row and leads to its run."""
    stubs = """const DAY = 864e5, runGroups = rs => ({ research: rs }), runTitle = r => r.id,
      runWhy = () => null, runsWhy = rs => rs.length + " reasons";"""
    now = "Date.parse('2026-12-25T00:00:00Z')"
    test = {"kind": "tests", "status": "failed"}
    runs = [
        {**test, "id": "t1", "started_at": "2026-12-24T20:00:00Z"},
        {**test, "id": "t2", "started_at": "2026-12-24T23:00:00Z"},
        {"id": "design", "status": "failed", "started_at": "2026-12-24T12:00:00Z"},
        {**test, "id": "old", "started_at": "2026-12-21T12:00:00Z"},
    ]
    src = page_js()
    code = "\n".join([stubs, *(_decl(src, n) for n in (*RUN, "ovRunAt", "runProblems"))])
    code += f"\nconst rs = {json.dumps(runs)};"
    code += f"\nconsole.log(JSON.stringify([rs, rs.slice(1)].map(x => runProblems(x, {now}))))"
    out = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    (design, tests), alone = json.loads(out.stdout)
    assert design["run"] == "design" and "run" not in tests
    assert (tests["title"], tests["at"]) == (
        "테스트 실행이 2회 실패했습니다",
        "2026-12-24T23:00:00Z",
    )
    assert tests["sub"] == "지난 24시간 · 2 reasons" and tests["find"] == "테스트 실패"
    assert [p["run"] for p in alone] == ["design", "t2"]


def test_a_blocked_lane_is_one_caution_and_an_unread_record_never_none():
    """개요 names what is stuck in 연구 and leads to its row; several are one row with their names.
    A record that cannot be read says that blocked lanes are unknown, too (rule 49)."""
    lane = "({ id, name: 'n' + id, status, next: 'x', updated_at: `2026-12-24T0${id}:00:00Z` })"
    say = f"""const isStale = () => false, isFuture = () => false, L = (id, status) => {lane};
    D.state = {{ ok: true, data: {{ lanes: [%s] }}, warnings: [] }};"""
    [one] = _problems(say % "L(1, 'blocked'), L(2, 'review'), L(3, 'done')")
    assert (one["level"], one["title"], one["lane"]) == ("warn", "작업 갈래가 막혔습니다", 1)
    assert one["sub"] == "1 n1 · 다음: x"
    [two] = _problems(say % "L(1, 'blocked'), L(4, 'blocked')")
    assert (two["title"], two["sub"]) == ("작업 갈래 2개가 막혔습니다", "4 n4, 1 n1")
    assert two["lane"] == 4  # the first of them in 연구
    assert _problems(say % "L(2, 'review')") == []
    [lost] = _problems("FAILED.state = 'HTTP 500';")
    assert lost["level"] == "bad" and "막힌 갈래" in lost["sub"]
    assert "막힌 작업 갈래" in _decl(page_js(), "ovLegend")


def test_a_running_run_and_a_dead_one_are_two_rows():
    runs = [{"id": f"r{i}", "t": "a", "verification": v}
            for i, v in enumerate(("running", "aborted", "aborted"))]  # fmt: skip
    assert [x["n"] for x in _ov_rows(runs)] == [1, 2]


def _ov_rows(runs: list[dict]) -> list[dict]:
    stubs = """const runTitle = r => r.t, runName = () => 'd', OV_RUNS = 5, runsWhy = () => null,
      runJ = () => null;"""
    src, need = page_js(), ("failed", "isTest", "runsFold", "FOLD_WORST", "foldTold", "ovRunRows")
    code = "\n".join([stubs, *(_decl(src, n) for n in dict.fromkeys((*RUN, *need)))])
    code += f"\nconsole.log(JSON.stringify(ovRunRows({json.dumps(runs)})))"
    out = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_neighbouring_tests_are_one_row_of_the_other_runs():
    """They take one of the five places, whatever their names and outcomes, with the worst mark and
    the newest time; a design between them parts them, as in the run list."""
    test = {"kind": "tests", "task": "tests"}
    runs = [{**test, "id": "a", "t": "x", "status": "ok"},
            {**test, "id": "b", "t": "y", "status": "failed"},
            {"id": "d", "t": "design", "status": "ok"},
            {**test, "id": "c", "t": "x", "status": "failed"}]  # fmt: skip
    fold, design, one = _ov_rows(runs)
    assert (fold["n"], fold["r"]["id"], fold["tests"]["newest"]["id"]) == (2, "b", "a")
    assert (fold["tests"]["title"], fold["tests"]["note"]) == ("테스트 2회", "실패 1")
    assert (design["r"]["id"], one["r"]["id"], one["n"]) == ("d", "c", 1)
