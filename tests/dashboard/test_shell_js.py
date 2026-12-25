"""The page's frame (dashboard/web/shell.js and palette.js, their pure helpers run under node): how
current the page says it is, the browser tab's title, what the command palette finds for a Korean
or a Latin word, and which command a key runs. Skipped without node."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.dashboard.page_src import page_js, scripts

WEB = Path(__file__).resolve().parents[2] / "dashboard" / "web"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="needs node")


def _decl(src: str, name: str) -> str:
    """The top-level `function name(...) {...}` or `const name = ...;` of the page's scripts."""
    m = re.search(rf"^(?:async )?function {name}\(.*?^\}}$", src, re.M | re.S) or re.search(
        rf"^const {name} = .*?;(?:  //[^\n]*)?$", src, re.M | re.S
    )
    assert m, name
    return m.group(0)


def _js(names: tuple[str, ...], expr: str, pre: str = ""):
    src = page_js()
    jamo = re.search(r"^const PAL_CHO = .*?;$", src, re.M).group(0)  # with PAL_JUNG
    code = "\n".join([jamo, pre, *(_decl(src, n) for n in names)])
    code += f"\nconsole.log(JSON.stringify({expr}));"
    out = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_the_page_says_when_the_server_is_silent():
    """연결됨 needs an answer; a failed round reads 끊김 at once, the band comes after STALE_S
    (90 s) or when there is nothing to show at all; a computer that just woke gets time to ask."""
    base = {"now": 1_000_000, "lastOk": 990_000, "since": 0, "woke": 0, "failed": False}
    cases = [
        base,
        {**base, "failed": True},
        {**base, "lastOk": 900_000},  # 100 s without an answer, the requests still hanging
        {**base, "lastOk": 900_000, "woke": 995_000},
        {**base, "lastOk": None, "since": 999_000},
        {**base, "lastOk": None, "since": 999_000, "failed": True},
        {**base, "lastOk": None},
        {**base, "lastOk": 700_000, "every": 300_000},  # hidden: it asks every 5 min only
        {**base, "lastOk": 600_000, "every": 300_000},
    ]
    got = _js(("STALE_S", "SHELL_WAKE_S", "freshState"), f"{json.dumps(cases)}.map(freshState)")
    assert [(g["key"], g["band"]) for g in got] == [
        ("ok", False),
        ("lost", False),
        ("lost", True),
        ("wait", False),  # just woke: its content is old, so it is connecting and not connected
        ("wait", False),
        ("lost", True),
        ("lost", True),
        ("ok", False),
        ("lost", True),
    ]


BAND_NAMES = ("ENDPOINTS", "NO_ANSWER", "SOURCE_KO", "STALE_S", "VIEW_SOURCES",
              "serverLost", "AGAIN", "againWords", "bandNow")  # fmt: skip
BAND_STUBS = """(() => {
  globalThis.bandWide = t => t; globalThis.btn = label => label; globalThis.lostText = l => l.text;
  globalThis.serverAdvice = () => "advice"; globalThis.shellTime = () => "09:55";
  globalThis.D = {}; globalThis.FAILED = {}; globalThis.GOT_AT = {}; globalThis.lastOk = Date.now();
  globalThis.old = false; globalThis.pageOld = () => old;
  const calm = { band: false }, flat = x => [x].flat(9).join(""), lose = why => { for (const k of ENDPOINTS) FAILED[k] = why; };
  const band = (view, s = calm) => { const b = bandNow(s, view); return b && [flat(b.title), flat(b.rest()), b.again || b.act()]; };
"""  # noqa: E501


def test_one_loss_is_said_once_in_the_view_that_shows_it():
    """The band: the whole server, then an old page, then the shown view's own older data. A source
    of another view, or one with no data here (its part says it), is not the band's."""
    got = _js(
        BAND_NAMES,
        BAND_STUBS
        + """const out = [band("runs")];
  FAILED.runs = "HTTP 500"; out.push(band("runs")); D.runs = {}; out.push(band("runs"), band("spend"));
  old = true; out.push(band("runs")); lose(NO_ANSWER); out.push(band("runs", { band: true }));
  lastOk = null; out.push(band("runs"));
  return out; })()""",  # noqa: E501
    )
    lost = "서버가 응답하지 않습니다."
    assert got == [
        None,
        None,
        ["실행 기록을 새로 불러오지 못했습니다.", "화면은 09:55에 받은 내용입니다.", "다시 시도"],
        None,
        ["대시보드가 새로 바뀌었습니다.", "저장하지 않은 편집은 새로 고쳐도 남습니다.", "새로고침"],
        [lost, "화면은 09:55에 받은 내용입니다.", "다시 연결"],
        [lost, "advice", "다시 연결"],
    ]


def test_a_press_of_again_says_what_came_of_it():
    """Nothing before a press, while it runs, or once the source is back; then when it was tried
    and whether nothing answered or the answer was an error."""
    got = _js(
        BAND_NAMES,
        BAND_STUBS
        + """const out = []; FAILED.runs = "HTTP 500"; out.push(againWords("runs"));
  AGAIN.busy = true; AGAIN.at = 1; out.push(againWords("runs"));
  AGAIN.busy = false; out.push(againWords("runs"), againWords("all"), againWords("spend"));
  lose(NO_ANSWER); out.push(againWords("all")); for (const k of ENDPOINTS) delete FAILED[k]; out.push(againWords("all"));
  return out; })()""",  # noqa: E501
    )
    assert got == [
        "", "", "09:55에 다시 시도했지만 받지 못했습니다.", "", "",
        "09:55에 다시 시도했지만 응답이 없습니다.", "",
    ]  # fmt: skip


def test_the_title_counts_what_waits_or_is_broken():
    got = _js(
        ("pageTitle",),
        '[pageTitle("실행", 3, null), pageTitle("개요", 0, null), pageTitle("개요", 3, "끊김")]',
    )
    assert got == ["(3) 실행 · trabec", "개요 · trabec", "끊김 · 개요 · trabec"]


MATCH = ("PAL_JONG", "PAL_PAIR", "PAL_SEEN", "PAL_OWN", "palKeys", "palSpell", "palScore",
         "palRank")  # fmt: skip


def test_a_word_matches_while_it_is_typed():
    """Every state of the Hangul being composed on the way to 실행 finds it, first letters do too,
    and a Latin abbreviation starts at a word; what does not fit is left out."""
    on_the_way = ["ㅅ", "시", "실", "싫", "실해", "실행", "ㅅㅎ"]
    assert all(_js(MATCH, f'{json.dumps(on_the_way)}.map(w => palScore(w, "실행"))'))
    pairs = [["dfr", "drone_frame"], ["FRAME", "drone_frame"], ["rone", "drone_frame"],
             ["rfe", "drone_frame"], ["지출", "실행"], ["ㅈㅊ", "실행"],
             ["정할", "내가 정할 것"]]  # fmt: skip
    got = _js(MATCH, f"{json.dumps(pairs)}.map(([w, t]) => palScore(w, t))")
    assert [bool(x) for x in got] == [True, True, True, False, False, False, True]
    assert got[1] > got[2] > got[0]  # a word's start, inside a word, letters in order


def test_the_best_and_the_recent_come_first():
    entries = [
        {"id": "a", "label": "wall_bracket", "detail": "drone"},
        {"id": "b", "label": "drone_frame"},
        {"id": "c", "label": "drone_frame"},
        {"id": "d", "label": "지출", "names": ["비용"]},
    ]
    ids = _js(
        MATCH,
        f"(es => [palRank('drone', es), palRank('drone', es, ['c']), palRank('비용', es),"
        f" palRank('drone 지출', es)].map(r => r.map(e => e.id)))({json.dumps(entries)})",
    )
    assert ids == [["b", "c", "a"], ["c", "b", "a"], ["d"], []]


def test_a_run_is_found_by_its_record_and_buries_no_action():
    """The palette asks the search of 실행 itself (runSays). Of many runs the first five stand here,
    then the row that opens 실행 with this search and its count; what else fits stays."""
    out = _js(
        (*MATCH, "PAL_RECENT", "palFold"),
        """(() => {
          const run = (i, text) => ({ id: "run:" + i, label: "beam " + i, says: q => text.includes(q) });
          const act = { id: "act", label: "실패 알림" };
          palAll = [...Array.from({ length: 9 }, (_, i) => run(i, "제한 시간 실패")), run(9, "수렴"), act];
          const ids = q => palFold(palRank(q, palAll), q).map(e => e.detail ? [e.id, e.detail] : e.id);
          return [ids("실패"), ids("제한 시간"), ids("수렴"), ids("없는 말")];
        })()""",  # noqa: E501
        pre="let palAll;",
    )
    five, row = [f"run:{i}" for i in range(5)], ["find:runs", "9건"]
    assert out == [["act", *five, row], [*five, row], ["run:9"], []]
    src = page_js()
    assert "runSays(r, q)" in _decl(src, "palEntries") and "runSays(r, f.q)" in _decl(
        src, "runMatches"
    )


def test_a_key_runs_the_shown_views_command_first():
    """A Hangul layout and Caps Lock type another character; the key's letter counts."""
    keys = [{"key": "g", "code": "KeyG"}, {"key": "ㅎ", "code": "KeyG"},
            {"key": "G", "code": "KeyG"},
            {"key": "G", "code": "KeyG", "shiftKey": True},
            {"key": "?", "code": "Slash", "shiftKey": True},
            {"key": "Process", "code": "KeyC"}]  # fmt: skip
    assert _js(("keyName",), f"{json.dumps(keys)}.map(keyName)") == list("gggG?c")
    cmds = [{"id": "all", "key": "/"}, {"id": "keys", "key": "?"},
            {"id": "runs", "key": "/", "view": "runs"},
            {"id": "inbox", "key": "c", "view": "inbox"},
            {"id": "step", "key": ["ArrowLeft", "ArrowRight"], "layer": "lb"}]  # fmt: skip
    ask = [["/", "runs", None], ["/", "spend", None], ["c", "inbox", None], ["c", "runs", None],
           ["ArrowRight", "gallery", "lb"], ["ArrowRight", "gallery", None],
           ["?", "runs", "lb"], ["/", "runs", "lb"], ["Escape", "runs", None]]  # fmt: skip
    listed = '{ id: "close", key: "Escape" }'  # without run(): in the sheet only
    run = f"palCommand(k, v, [...{json.dumps(cmds)}.map(c => ({{ ...c, run: 1 }})), {listed}], l)"
    got = _js(("palCommand",), f"{json.dumps(ask)}.map(([k, v, l]) => ({run} || {{id: null}}).id)")
    assert got == ["runs", "all", "inbox", None, "step", None, "keys", None, None]


def test_every_view_has_its_own_letter_and_a_place_on_a_phone():
    src = page_js()
    views, keys, rest = _js(("VIEWS", "VIEW_KEYS"), "[Object.keys(VIEWS), VIEW_KEYS, 0]")
    assert (
        list(keys) == views and len(set(keys.values())) == len(views) and "g" not in keys.values()
    )
    rest = re.findall(r'"(\w+)"', re.search(r"^const SHELL_REST = \[(.*?)\]", src, re.M).group(1))
    assert len([v for v in views if v not in rest]) == 5
    css = (WEB / "css" / "shell.css").read_text()
    assert all(f"#tab-{v}" in css for v in rest)  # hidden in the bar, listed in the sheet
    # the page's own idea of a phone is the stylesheet's: else a view is in neither bar nor sheet
    phone = re.search(r'SHELL_PHONE = matchMedia\("(.*?)"\)', src).group(1)
    assert f"@media {phone} {{\n  #tab-research" in css


def test_a_number_keeps_its_unit():
    say = [
        "격자를 2 mm로 줄일까요?",
        "40 N·m about z",
        "18 % 낮아",
        "0.16 USD에서",
        "3 more",
        "h 2 wide",
        None,
    ]
    got = _js(("unparted",), f"{json.dumps(say)}.map(unparted)")
    assert got[0] == "격자를 2\u00a0mm로 줄일까요?" and got[1] == "40\u00a0N\u2060·\u2060m about z"
    assert got[2] == "18\u00a0% 낮아" and got[3] == "0.16\u00a0USD에서"
    assert got[4:] == ["3 more", "h 2 wide", ""]


def test_a_finger_that_scrolls_the_palette_chooses_nothing():
    assert 'pointerType === "mouse"' in _decl(page_js(), "palRow")


def test_a_run_in_the_palette_carries_its_status_words():
    """A run found by name shows the 3D view's own chips: no unfinished shape reads as a result."""
    entries = _decl(page_js(), "palEntries")
    assert "notResult(r)" in entries and "verChipOf(r, nr" in entries and "flagBadges(r)" in entries
    assert scripts().index("palette.js") == scripts().index("shell.js") + 1


def test_every_run_is_found_and_opens_as_a_run():
    """No run of the list is left out, with a shape or without; Enter opens its numbers."""
    entries = _decl(page_js(), "palEntries")
    runs = entries[entries.index("D.runs.runs") : entries.index("COMMANDS")]
    assert "continue" not in runs and "openRun(r)" in runs and "open3d" not in runs
    assert "r.out_dir" in runs and "r.case" in runs
    assert "PAL_MAX" not in entries  # every run can be found; only the drawing of the hits ends


def test_nothing_is_called_missing_before_the_data_is_here():
    src = _js(
        ("REFRESH_MS", "RETRY_KO", "palMiss"),
        '[palMiss("e1", [], false), palMiss("e1", ["runs"], false), palMiss("e1", ["runs"], true)]',
    )
    assert ["명령이 없습니다" in t for t in src] == [True, False, False]
    assert "불러오는 중" in src[1] and "30초마다" in src[2]


def test_the_scenes_that_wait_are_counted_at_every_width():
    css = (WEB / "css" / "shell.css").read_text()
    hidden = [r for r in re.findall(r"([^{}]*)\{[^{}]*display: none", css) if ".q" in r]
    assert all("[data-go]" in r for r in hidden), hidden  # only while "g" shows the letters


def test_no_part_of_the_overview_is_left_out_when_the_headline_s_time_runs_out():
    """진행 and the designs wait for the headline. The time may run out while the other parts are
    drawn: they come with that pass or the next, whatever answered, never a refresh later."""
    src = page_js()
    code = """
    let t = 990, drawn = [];
    const Date = { now: () => t }, SHELL_T0 = 0, OV_FIRST_MS = 1000, OV_DRAWN = {}, PLACED = {};
    const innerWidth = 390;
    const serverLost = () => null, renderFresh = () => {};
    const renderCounts = renderFresh, keepPlaces = renderFresh;
    const PARTS = ["health", "progress", "home", "decide", "lanes"].map(id => [id, "", () => {
      if (id === "health" && t < 1000) return;  // the headline still waits for a source
      drawn.push(id); OV_DRAWN[id] = 1; t += 5; }, id === "progress" ? ["state"] : ["runs"]]);
    const guarded = (id, title, fn) => fn();
    let drawnLost = "", held = true;
    """
    code += _decl(src, "holds") + _decl(src, "render")
    code += """
    render(new Set(["state", "runs"]));
    const first = drawn; drawn = []; t = 1050;
    render(new Set(["runs"]));
    const second = drawn; drawn = [];
    render(new Set(["runs"]));
    console.log(JSON.stringify([first, second, drawn]));"""
    out = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    every = ["health", "progress", "home", "decide", "lanes"]
    assert json.loads(out.stdout) == [["decide", "lanes"], every, ["health", "home", *every[3:]]]


def test_a_hidden_page_asks_seldom_and_only_for_its_title():
    """Twenty minutes in the background: state and scenes every 5 minutes, nothing else. Looked at
    again, the line says how old the other parts are until an answer comes."""
    names = ("QUIET_MS", "QUIET", "quietTurn", "shellSeen")
    out = _js(
        names,
        """(() => {
          const asked = [], old = [];
          const turn = s => { for (let i = 0; i < s / 30; i++) { now += 30000; quietTurn(now); } };
          load = o => { asked.push([(now - T) / 1000, o ? o.only : "all"]); lastOk = now; };
          turn(60); document.hidden = true; turn(1200);
          old.push(shellSeen() === lastOk);
          document.hidden = false; shellWoke = now; old.push((now - shellSeen()) / 1000);
          now += 100; lastOk = now; old.push(now - shellSeen());
          return [asked, old];
        })()""",
        pre="const T = 1e9, SHELL_T0 = T, document = { hidden: false };"
        " let now = T, lastOk = T, shellWoke = 0, load;",
    )
    quiet = ["state", "scenes"]
    assert out[0] == [[30, "all"], [60, "all"], *([60 + 300 * i, quiet] for i in (1, 2, 3, 4))]
    assert out[1] == [True, 1200, 0]


def test_a_long_search_draws_what_can_be_seen():
    """The hits beyond PAL_MAX are counted in the last line and in what is said."""
    src = page_js()
    assert "hits.slice(0, PAL_MAX)" in _decl(src, "palDraw")
    assert _js(("palRest",), "palRest(541)") == "541건이 더 있습니다. 더 입력하면 좁혀집니다."
