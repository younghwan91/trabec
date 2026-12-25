"""The parts every view shares (dashboard/web/app.js, ui.js and app.css, the pure helpers run under
node): one format for money, percent and time, one name for a run, the run a file belongs to, one
mark per state, and the one message of a view whose data did not come. Skipped without node."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.dashboard.page_src import page_js

WEB = Path(__file__).resolve().parents[2] / "dashboard" / "web"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="needs node")

# A document that keeps tags, classes and words: enough to read what a helper draws.
DOM = """
class Node {}
class El extends Node {
  constructor(tag) { super(); Object.assign(this, { tag, kids: [], className: "", attrs: {} }); }
  setAttribute(k, v) { this.attrs[k] = v; } addEventListener(k, f) { this["on" + k] = f; }
  append(...k) { this.kids.push(...k); }
  get text() { return this.kids.map(k => k instanceof El ? k.text : k).join(""); }
}
const document = { createElement: t => new El(t), createElementNS: (_, t) => new El(t) };
const D = {}, FAILED = {}, FAILED_AT = {}, GOT_AT = {}, HELD = {};
"""
BASE = ("h", "add", "isNum", "REFRESH_MS", "KST")


def _decl(src: str, name: str) -> str:
    """The top-level `function name(...) {...}` or `const name = ...;` of the page's scripts."""
    m = re.search(rf"^function {name}\(.*?^\}}$", src, re.M | re.S) or re.search(
        rf"^const {name} = .*?;(?:  //[^\n]*)?$", src, re.M | re.S
    )
    assert m, name
    return m.group(0)


def _js(names: tuple[str, ...], body: str):
    src = page_js()
    code = "\n".join([DOM, *(_decl(src, n) for n in (*BASE, *names)), body])
    out = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_money_and_percent_have_one_format():
    """A run or a job has 3 decimals, a total 2; a small amount never reads as nothing spent; the
    minus is U+2212 and the percent sign stands at its number."""
    got = _js(
        ("fmtMoney", "fmtPercent"),
        """const one = [0.14096, 0.0004, 0.0044, 0, -0.5, null, NaN];
        console.log(JSON.stringify([one.map(v => fmtMoney(v)),
          [2.149, 0.004, 0, -0.001].map(v => fmtMoney(v, { total: true })),
          [fmtPercent(80.4), fmtPercent(-1.14, { digits: 1 }), fmtPercent(2, { signed: true }),
           fmtPercent(-0.01, { digits: 1, signed: true }), fmtPercent(null)]]))""",
    )
    assert got == [
        ["0.141", "<0.001", "0.004", "0.000", "\u22120.500", "—", "—"],
        ["2.15", "<0.01", "0.00", "\u2212<0.01"],
        ["80%", "\u22121.1%", "+2%", "0.0%", "—"],
    ]


def test_a_time_in_full():
    got = _js(
        ("fullTime",),
        """console.log(JSON.stringify(["2026-12-22T01:55:00Z", "2026-12-21T15:05:00Z", null, "x"]
          .map(fullTime)))""",
    )
    assert got == ["12월 22일 10:55", "12월 22일 00:05", "—", "—"]


MODAL = {"source": "modal", "root": "lab", "out_dir": "drone-c2-20261222T082504Z",
         "case": "case-00", "batch_cases": 1, "example": "drone_frame", "h_mm": 3.0}  # fmt: skip
LOCAL = {"source": "local", "root": "lab", "out_dir": "build/photo/wrench/run", "case": None,
         "history": "build/photo/wrench/run/history.json"}  # fmt: skip


def test_the_run_a_file_belongs_to():
    """A Modal case owns its folder and, alone in it, its batch's; a local run owns the files right
    in its folder. A file of no known run, of another worktree or of one case among several is null:
    a picture never takes the name of a run that did not make it."""
    twin = [
        {**MODAL, "out_dir": "two", "batch_cases": 2, "case": c} for c in ("case-00", "case-01")
    ]
    runs = [MODAL, LOCAL, *twin, {**MODAL, "out_dir": "kept", "copies": ["wt/kept/case-00"]}]
    b = "build/modal/drone-c2-20261222T082504Z"
    asked = [
        ("lab", f"{b}/case-00/run/design.png", 0),
        ("lab", f"{b}/case-00/run/", 0),
        ("lab", f"{b}/case-00.json", 0),
        ("lab", b, 0),
        ("other", f"{b}/case-00/run/design.png", None),
        ("lab", f"{b}/case-001/x.png", None),
        ("lab", "build/photo/wrench/run/comparison.png", 1),
        ("lab", "build/photo/wrench/run", 1),
        ("lab", "build/photo/wrench/run/later/design.png", None),
        ("lab", "build/photo/wrench", None),
        ("lab", "build/modal/two", None),
        ("lab", "build/modal/two/case-01/x.png", 3),
        ("wt", "build/modal/kept/case-00/x.png", 4),
        ("lab", "", None),
        ("lab", None, None),
    ]
    got = _js(
        ("dirOf", "runOf"),
        f"""const runs = {json.dumps(runs)};
          const at = r => r && runs.indexOf(r);
          console.log(JSON.stringify({json.dumps([a[:2] for a in asked])}
            .map(([root, path]) => at(runOf(root, path, runs)))))""",
    )
    assert got == [a[2] for a in asked]


def test_a_runs_name_is_its_problem_h_and_folder():
    """The folder is second and quiet; the h is a part of its own, which app.css never cuts."""
    names = ("runTitle", "runName", "runVolume", "VOLUMES", "runVolumeTold", "runHeight",
             "runLabel")  # fmt: skip
    got = _js(
        names,
        f"""const el = runLabel({json.dumps(MODAL)});
        const kids = el.kids.map(k => [k.tag, k.className, k.text]);
        console.log(JSON.stringify([el.className, kids]))""",
    )
    assert got == ["run-id", [["b", "", "drone_frame"], ["b", "h", " ·\u00a0h\u00a03\u00a0mm"],
                              ["span", "dir", "drone-c2"]]]  # fmt: skip
    css = (WEB / "app.css").read_text()
    assert re.search(r"\.run-id b\.h \{ flex: none;", css)


LOADING = ("ENDPOINTS", "NO_ANSWER", "SOURCE_KO", "RETRY_KO", "clockOf", "serverLost", "waiting",
           "WAIT_LONG_MS", "waitText", "waitLine", "quiet", "quietKey", "lostData")  # fmt: skip
NO_BOX = "const ASKED_AT = {}, againBox = (label, k) => h('div', {}, `[${label}] ${k}`);\n"


def test_a_part_without_its_data_says_what_it_waits_for_or_what_failed():
    """Not here yet: a line that names the source, and after 4 s that it takes long. Lost: a message
    of its own with the fault's start, the raw error and the way to try again. With the whole server
    lost not a word of it: the band says it. Older data: nothing; the band dates it."""
    got = _js(
        LOADING,
        NO_BOX
        + """const at = Date.parse("2026-12-22T01:55:00Z"), out = [], keys = [];
        const see = () => { const q = quiet("runs"); keys.push(quietKey("runs")); out.push(q && [q.className, q.kids.map(k => k.text ?? k)]); };
        see(); ASKED_AT.runs = Date.now() - 5000; see();
        FAILED.runs = "HTTP 500"; FAILED_AT.runs = at; see();
        for (const k of ENDPOINTS) FAILED[k] = NO_ANSWER; see();
        D.runs = {}; see();
        console.log(JSON.stringify([out, new Set(keys).size]));""",  # noqa: E501
    )
    assert got == [
        [
            ["empty small", ["실행 기록을 불러오는 중입니다."]],
            ["empty small", ["실행 기록을 기다리는 중입니다. 평소보다 오래 걸립니다."]],
            [
                "empty lost",
                [
                    "실행 기록을 불러오지 못했습니다",
                    "12월 22일 10:55부터 받지 못했습니다. 30초마다 다시 시도합니다.",
                    "받은 오류: HTTP 500",
                    "[다시 시도] runs",
                ],
            ],
            ["empty small", ["서버와 연결되면 실행 기록을 보여 줍니다."]],
            None,
        ],
        4,
    ]


def test_each_source_is_drawn_when_it_answers_and_an_older_answer_never_wins():
    """The run list is here while the PR list is still awaited; an answer of an earlier round that
    comes late changes nothing; a body this page does not know is a loss, the older data stays."""
    got = _js(
        ("ENDPOINTS", "NO_ANSWER", "SHAPE", "waiting", "loadTake"),
        """const ASKED_AT = {}, LOADED = {}, drawn = [], drawSoon = k => drawn.push(k); let lastOk = null;
        const good = n => ({ ok: true, body: { runs: [n] } }), out = [];
        for (const k of ENDPOINTS) ASKED_AT[k] = 1;
        loadTake("runs", 2, good("new")); loadTake("runs", 1, good("old")); loadTake("runs", 1, { offline: true });
        out.push(D.runs.runs, FAILED.runs || null, waiting("runs"), waiting("prs"), [...drawn]);
        loadTake("runs", 3, { ok: true, body: { items: [] } }); out.push(D.runs.runs, FAILED.runs);
        loadTake("runs", 4, { why: "http", status: 503 }); out.push(FAILED.runs);
        loadTake("runs", 5, good("back")); out.push(D.runs.runs, FAILED.runs || null, FAILED_AT.runs || null);
        console.log(JSON.stringify(out))""",  # noqa: E501
    )
    assert got == [["new"], None, None, 1, ["runs"], ["new"], "알 수 없는 형식", "HTTP 503",
                   ["back"], None, None]  # fmt: skip


def test_the_same_answer_counts_as_answered_and_draws_nothing():
    """R9-06: GOT_AT and `연결됨` move on, nothing is read or drawn; a loss that ends with the same
    answer leaves no trace; "the same" as something another round has replaced changes nothing."""
    got = _js(
        ("ENDPOINTS", "NO_ANSWER", "SHAPE", "waiting", "loadTake"),
        """const ASKED_AT = {}, LOADED = {}, drawn = [], drawSoon = k => drawn.push(k); let lastOk = null;
        const out = [], see = r => out.push([r, D.runs.runs, HELD.runs, drawn.length, !!FAILED.runs, !!FAILED_AT.runs, GOT_AT.runs > 5, lastOk > 5, waiting("runs")]);
        const full = (x, tag) => ({ ok: true, body: { runs: [x] }, tag, same: false }), same = tag => ({ ok: true, body: null, tag, same: true });
        see(loadTake("runs", 1, full("a", "A")));
        GOT_AT.runs = lastOk = 1; ASKED_AT.runs = 1;
        see(loadTake("runs", 2, same("A")));
        loadTake("runs", 3, { ok: false, offline: true, why: "silent" });
        see(loadTake("runs", 4, same("A")));
        FAILED_AT.runs = 1;  // load() took the word away already, when the server came back
        see(loadTake("runs", 5, same("A")));
        loadTake("runs", 6, full("b", "B")); GOT_AT.runs = lastOk = 1;
        see(loadTake("runs", 7, same("A")));
        console.log(JSON.stringify(out))""",  # noqa: E501
    )
    assert got == [
        [True, ["a"], "A", 1, False, False, True, True, None],
        [True, ["a"], "A", 1, False, False, True, True, None],
        [True, ["a"], "A", 3, False, False, True, True, None],
        [True, ["a"], "A", 4, False, False, True, True, None],
        [False, ["b"], "B", 5, False, False, False, False, None],
    ]


def test_an_answer_that_is_held_already_is_not_parsed():
    """askServer: the tag tells the same answer from a new one; the page's id is read in any case,
    and an answer cut off on its way is none, whatever its tag says."""
    src = """
    const reply = (text, tag, id) => ({ status: 200, ok: true, text, headers: new Map([["etag", tag], ["x-trabec-page", id]]) });
    (async () => {
      const out = [], run = async (r, have) => { globalThis.fetch = async () => r; const g = await askServer("/api/x", { have }); out.push([g.ok, g.why, g.same, g.tag, g.body, PAGE_ID.now]); };
      await run(reply(async () => '{"a": 1}', '"A"', "p1"), undefined);
      await run(reply(async () => "not parsed", '"A"', "p2"), '"A"');
      await run(reply(async () => '{"a": 2}', '"B"', "p2"), '"A"');
      await run(reply(async () => { throw new TypeError("network"); }, '"B"', "p2"), '"B"');
      console.log(JSON.stringify(out));
    })();
    """  # noqa: E501
    code = (WEB / "ask.js").read_text() + src
    out = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == [
        [True, None, False, '"A"', {"a": 1}, "p1"],
        [True, None, True, '"A"', None, "p2"],
        [True, None, False, '"B"', {"a": 2}, "p2"],
        [False, "silent", False, None, None, "p2"],
    ]


def test_a_list_says_what_it_left_out():
    """How many, which file and why in the reader's words; the parser's own text is the tooltip."""
    names = ("LEFT", "LEFT_EMPTIED", "LEFT_WHY", "leftWhy", "leftOut")
    got = _js(
        names,
        """const OPEN = new Set();
        D.scenes = { errors: [], warnings: ["lab/build/shelf.yaml: YAML을 읽지 못했습니다 (ScannerError)"] };
        D.runs = { errors: ["lab/a/history.json: Expecting value: line 1 column 1 (char 0)", "lab/b/case.json: not an object"], warnings: [] };
        D.media = { errors: [] };
        const nan = "s.jsonl line 4: cases 값이 유한한 숫자가 아니어서 비워 두었습니다";
        D.spend = { errors: ["s.jsonl line 3: bad usd nan", nan] };
        D.state = { warnings: [nan] };
        const see = (...a) => { const d = leftOut(...a); return d && [d.kids[0].text, d.kids[1].kids.map(l => [l.text, l.attrs.title])]; };
        console.log(JSON.stringify([see("scenes"), see("runs"), see("media"), see("verdicts"),
          see("runs", { only: l => /b\\/case/.test(l), says: "해 뺐습니다." }),
          see("spend", { says: "해 합계와 목록에서 뺐습니다." }), see("state")]))""",  # noqa: E501
    )
    assert got[0] == ["장면 파일 1건을 읽지 못해 이 목록에서 뺐습니다.",
                      [["lab/build/shelf.yaml YAML 형식이 맞지 않습니다",
                        "lab/build/shelf.yaml: YAML을 읽지 못했습니다 (ScannerError)"]]]  # noqa: E501  # fmt: skip
    assert got[1][0].startswith("실행 기록 파일 2건을 읽지 못했습니다. ")
    assert [row[0] for row in got[1][1]] == [
        "lab/a/history.json JSON 형식이 맞지 않습니다",
        "lab/b/case.json 내용의 형식이 맞지 않습니다",
    ]
    assert got[2:4] == [None, None] and got[4][0] == "실행 기록 파일 1건을 읽지 못해 뺐습니다."
    # a record that only lost a value is in the list, so it is not called left out
    assert got[5][0] == ("지출 기록 1건을 읽지 못해 합계와 목록에서 뺐습니다. "
                         "다른 1건은 숫자가 아닌 값을 비워 두었습니다.")  # fmt: skip
    assert got[5][1][0][0] == "s.jsonl line 3 금액이 0 이상의 숫자가 아닙니다"
    assert got[6][0] == "진행 기록의 항목 1건은 숫자가 아닌 값을 비워 두었습니다."


def test_every_request_ends_and_says_how():
    """askServer: a limit reads as no answer, a proxy's bare 502 too; the server's own words come
    first; what is no JSON is not understood; what is sent is what the caller gave."""
    src = """
    const reply = (status, text, id = "p1") => ({ status, ok: status < 300, headers: new Map([["x-trabec-page", id]]),
      text: async () => text, arrayBuffer: async () => new ArrayBuffer(3) });
    const say = r => [r.why, r.status, r.ok, r.offline, r.text];
    (async () => {
      const out = [], sent = [];
      const run = async (f, init) => { globalThis.fetch = async (u, i) => { sent.push(i); return f(i); }; const r = await askServer("/api/x", init); out.push(say(r)); return r; };
      await run(() => reply(200, '{"a": 1}'), { method: "POST", body: "b", keepalive: true });
      await run(() => { throw new TypeError("Failed to fetch"); });
      await run(i => new Promise((_, no) => i.signal.addEventListener("abort", () => no(new Error("aborted")))), { limit: 30 });
      await run(() => reply(502, "Bad Gateway"));
      await run(() => reply(500, '{"error": "디스크가 가득 찼습니다."}'));
      await run(() => reply(503, "x"));
      await run(() => reply(200, "<html>"));
      const own = new AbortController(); own.abort();
      await run(i => { if (i.signal.aborted) throw new Error("aborted"); }, { signal: own.signal });
      const bytes = await run(() => reply(200, "", "p2"), { as: "bytes" });
      const { signal, ...first } = sent[0];
      console.log(JSON.stringify([out, first, bytes.body.byteLength, PAGE_ID]));
    })();
    """  # noqa: E501
    code = (WEB / "ask.js").read_text() + src
    out = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    got, sent, size, page = json.loads(out.stdout)
    silent = "서버가 응답하지 않습니다."
    assert got == [
        [None, 200, True, False, ""],
        ["silent", 0, False, True, silent],
        ["silent", 0, False, True, silent],
        ["silent", 502, False, True, silent],
        ["http", 500, False, False, "디스크가 가득 찼습니다."],
        ["http", 503, False, False, "서버가 오류로 답했습니다(HTTP 503)."],
        ["unread", 200, False, False, "서버의 답을 이해하지 못했습니다."],
        ["stopped", 0, False, False, ""],
        [None, 200, True, False, ""],
    ]
    assert sent == {"cache": "no-cache", "method": "POST", "body": "b", "keepalive": True}
    assert size == 3 and page == {"first": "p1", "now": "p2"}  # the server has another page now


def test_a_server_that_answers_with_an_error_is_not_silent():
    """serverLost: null while one endpoint gives data; an HTTP error is an answer, but the proxy's
    502 and 504 speak for a server that gives none."""
    got = _js(
        ("ENDPOINTS", "NO_ANSWER", "serverLost"),
        """const all = (...t) => { ENDPOINTS.forEach((k, i) => { FAILED[k] = t[i % t.length]; }); return serverLost(); };
        const out = [serverLost(), all("Failed to fetch"), all("HTTP 500"), all("Failed to fetch", "HTTP 404", "HTTP 503"), all("HTTP 502"), all(NOT_READ)];
        delete FAILED.runs; out.push(serverLost());
        console.log(JSON.stringify(out));""",  # noqa: E501
    )
    silent = {"silent": True, "code": None, "text": "서버가 응답하지 않습니다."}
    error = {"silent": False, "code": 500, "text": "서버가 오류로 답했습니다(HTTP 500)."}
    other = {"silent": False, "code": 503, "text": "서버가 오류로 답했습니다(HTTP 503)."}
    unread = {"silent": False, "code": None, "text": "서버의 답을 이해하지 못했습니다."}
    assert got == [None, silent, error, other, silent, unread, None]


def test_a_verified_run_is_the_only_green_mark():
    """runState: one word and one tone per state, no icon; the green one is FEM evidence alone, and
    a run that only ended is neutral, without a tick."""
    names = ("mark", "runStatus", "LIMIT_STOPS", "unconverged", "NOT_RESULT_FLAGS", "flagged",
             "NO_DESIGN", "runStates", "runVerdict", "RUN_ST", "RUN_TONE", "runState")  # fmt: skip
    ok = {"status": "ok", "converged": True, "verification": "fem"}
    runs = [ok, {**ok, "verification": "unknown"}, {**ok, "converged": False}, {"status": "failed"},
            {"status": "unknown"}, {**ok, "synthetic": True}]  # fmt: skip
    got = _js(
        names,
        f"""const verTip = () => null;
        const marks = {json.dumps(runs)}.map(r => runState(r, true));
        console.log(JSON.stringify(marks.map(m => [m.className, m.text])))""",
    )
    assert got == [
        ["st-mark good sm", "FEM 확인"],
        ["st-mark sm", "실행 끝"],
        ["st-mark warn sm", "미수렴"],
        ["st-mark bad sm", "실패"],
        ["st-mark sm", "기록만"],
        ["st-mark sm", "실행 끝"],
    ]


def test_every_dialog_closes_with_the_same_button():
    """closeButton is an X with the accessible name 닫기."""
    got = _js(
        ("SVG", "svg", "GLYPHS", "glyph", "onceSaid", "btn", "closeButton"),
        """let n = 0; const b = closeButton(() => n++); b.onclick();
        console.log(JSON.stringify([b.attrs["aria-label"], b.className, b.text, n]))""",
    )
    assert got == ["닫기", "btn quiet-btn icon", "", 1]


FAILURE_JS = ("failureError", "failureMemory", "FAILURE_ERROR", "FAILURE_MEMORY",
              "memoryAdvice", "limitAdvice", "refusedAdvice", "q4Refused", "q4Where", "q4Words",
              "FAILURE_REFUSED", "FAILURES", "failureWords")  # fmt: skip


def test_a_failure_reads_the_same_wherever_it_is_shown():
    """failureWords: what happened, what to do next and the record's own words, for the reasons the
    job queue writes and for the end of a run's own output. An unknown reason is its own text."""
    known = [
        "편집기 상한 0.50 USD를 넘습니다: 사용 0.46", "총 정지선 10.00 USD를 넘습니다: 지출 9.98",
        "예산을 확인할 수 없어 실행하지 않습니다: x",
        "실행기가 거절했습니다: x; not started",  # as written until 2026-12-25
        "실행기가 거부했습니다: x; not started",
        "얼린 장면 파일(scene.yaml)이 없습니다", "실행기를 띄우지 못했습니다: x",
        "src/·cloud/에 커밋하지 않은 변경이 있어 실행하지 않습니다: src/a.py",
        "editor.repo의 커밋을 읽지 못했습니다(git rev-parse HEAD)", "git을 실행하지 못했습니다: x",
        "끝을 기록하지 못했습니다: x",
        "시간 초과로 멈췄습니다(제한 201 초 + 300 초)",  # as written until 2026-12-25
        "제한 시간 201초에 여유 300초를 더해도 끝나지 않아 멈췄습니다",
        "step 12: J 0.4\ntimed out after 220.0 s",
        "대시보드 재시작 뒤 실행기가 없고 summary.json도 없습니다",
        "케이스별 종료 코드 [3]: 실행은 끝났지만 0/1 형상이 거부되었습니다(연결되지 않음 등)",
        "케이스별 종료 코드 [3]: 계산은 끝났지만 FEM 확인에서 0/1 설계가 거부되었습니다"
        "(하중과 지지가 이어지지 않는 등). 결과가 아닙니다",
        "evaluate_binary: design is not connected: loads lie in 2 different components",
        "케이스별 종료 코드 [1] · ValueError: x",
        "실행기가 종료 코드(1)로 끝났습니다(summary.json 없음)",
    ]  # fmt: skip
    asked = [*known, "처음 보는 이유", None]
    got = _js(
        FAILURE_JS,
        f"console.log(JSON.stringify({json.dumps(asked)}.map(r => failureWords(r))))",
    )
    for raw, g in zip(known, got, strict=False):
        assert g["raw"] == raw and g["text"].endswith(".") and g["next"].endswith("."), raw
    of = dict(zip(known, got, strict=False))
    limit = [
        g for r, g in of.items() if any(w in r for w in ("시간 초과", "제한 시간", "timed out"))
    ]
    assert [(g["text"], g["next"]) for g in limit] == [
        ("제한 시간을 넘겨 멈췄습니다.", "최대 반복을 줄이거나 h를 키워 다시 실행하세요.")
    ] * 3
    cut = [g for r, g in of.items() if "0/1" in r or "not connected" in r]
    assert [(g["text"], g["next"]) for g in cut] == [
        ("FEM 확인에서 0/1 설계가 거부되었습니다.", "설계를 보고 조건을 고치세요.")
    ] * 3  # both generations and the run's own output
    assert "오류" in of["케이스별 종료 코드 [1] · ValueError: x"]["text"]  # crashed, not refused
    assert got[-2:] == [{"text": "처음 보는 이유", "next": "", "raw": None},
                        {"text": "", "next": "", "raw": None}]  # fmt: skip


def test_memory_is_named_only_where_the_last_error_says_so():
    """R10-23: out of memory has its own words and next step, for the GPU or without one; any other
    exception is an error of the calculation. An error that was caught before is no cause."""
    asked = [
        "Traceback\ntorch.OutOfMemoryError: CUDA out of memory. Tried to allocate 2.41 GiB.",
        "RuntimeError: CUDA out of memory",
        "MemoryError",
        "numpy._core._exceptions._ArrayMemoryError: Unable to allocate 12.0 GiB",
        "케이스별 종료 코드 [1] · torch.cuda.OutOfMemoryError: CUDA out of memory",
        "torch.OutOfMemoryError: CUDA out of memory\nValueError: x",
        "ValueError: problem: missing keys",
        "warning: OutOfMemoryError: caught, on the CPU instead",
        "summary.json을 읽지 못했습니다: JSONDecodeError: x",
    ]
    got = _js(
        FAILURE_JS,
        f"console.log(JSON.stringify({json.dumps(asked)}.map(t => failureWords(t))))",
    )
    assert [g.get("short") for g in got] == [
        "GPU 메모리 부족", "GPU 메모리 부족", "메모리 부족", "메모리 부족", "GPU 메모리 부족",
        "계산이 오류로 멈췄습니다", "계산이 오류로 멈췄습니다", None, None]  # fmt: skip
    assert got[0]["text"] == "GPU 메모리가 모자라 멈췄습니다." and "h를 키우거나" in got[0]["next"]
    assert got[5]["text"] == "계산이 오류로 멈췄습니다." and "[원문]" in got[5]["next"]


def test_the_advice_for_a_run_over_its_limit_fits_what_ran():
    """최대 반복 is the editor's: a research run or a command without --max-iter is not told to
    lower it; without a run (the job list) the job is the editor's."""
    runs = [
        None,
        {"editor": True, "args": ["-m", "trabec.cli", "--max-iter", "80"]},
        {"editor": True, "args": ["--max-iter=80"]},
        {"editor": True, "args": None},
        {"editor": False, "args": ["tools/bench_solve.py", "--repeats", "3"]},
        {"editor": False, "args": ["--max-iter", "80"]},
    ]
    got = _js(
        FAILURE_JS,
        f"""const say = r => failureWords("timed out after 220.0 s", r);
        console.log(JSON.stringify({json.dumps(runs)}.map(r => [say(r).text, say(r).next])))""",
    )
    assert {t for t, _ in got} == {"제한 시간을 넘겨 멈췄습니다."}
    assert ["최대 반복" in n for _, n in got] == [True, True, True, False, False, False]
    assert got[-1][1] == "제한 시간을 늘리거나 계산을 줄여 다시 실행하세요."


def test_a_time_limit_is_said_with_its_seconds_and_ends_as_no_answer():
    said = _js(
        FAILURE_JS,
        'console.log(JSON.stringify(failureWords("제한 시간 214초를 넘겨 멈췄습니다").text))',
    )
    assert said == "제한 시간 214초를 넘겨 멈췄습니다."
    # a signal of the caller's ends a request as "stopped", which no caller of the editor tells
    # apart from an error of the server: a time limit goes in as {limit: ms}
    for line in (WEB / "editor.js").read_text(encoding="utf-8").splitlines():
        if "F.request(" in line or "postJson(" in line or "getJson(" in line:
            assert "signal" not in line, line


def test_exit_code_3_says_what_was_refused_and_never_sells_the_same_run_again():
    """The CLI ends with 3 when the FEM check refuses a 0/1 design (cli.py): a Q4 study says for
    which direction errors nothing was measured, all or some of them as its record says, and is
    not told to run again. A refusal named only in the log of a run that crashed is not its end."""
    q4 = {"returncode": 3, "sigmas": ["15", "30", "45"]}
    split = "evaluate_binary: design is not connected: loads and supports lie in 2 components"
    asked = [
        ["split", {**q4, "refused": "split", "refused_sigmas": ["15", "30", "45"]}],
        [None, {**q4, "refused": None, "refused_sigmas": ["15"]}],
        [split, {"returncode": 3, "refused": split, "converged": False}],
        ["solid cells float", {"returncode": None, "refused": "solid cells float"}],
        [f"{split}\nValueError: x", {"returncode": 1, "refused": None}],
    ]  # fmt: skip
    got = _js(
        FAILURE_JS, f"console.log(JSON.stringify({json.dumps(asked)}.map(a => failureWords(...a))))"
    )
    assert [g["text"] for g in got[:4]] == [
        "모든 방향 오차에서 0/1 설계가 거부되어 답을 재지 못했습니다.",
        "방향 오차 15°에서 0/1 설계가 거부되어 답을 재지 못했습니다. 30°, 45°에서는 쟀습니다.",
        "FEM 확인에서 0/1 설계가 거부되었습니다.",
        "FEM 확인에서 0/1 설계가 거부되었습니다.",
    ]
    assert not any("다시 실행" in g["next"] for g in got)
    assert "더 오래" in got[2]["next"] and "더 오래" not in got[3]["next"]  # it had not converged
    assert got[4]["text"] == "계산이 오류로 멈췄습니다."  # crashed: an error, no refusal
