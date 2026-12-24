"""내가 정할 것 (dashboard/web/inbox.js, its pure helpers run under node): scenes grouped by problem
name, newest first; the search and the filters; the request in the agent's words; and the confirm
command's placeholder, which no page fills in. Skipped without node."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parents[2] / "dashboard" / "web"
SRC = (WEB / "inbox.js").read_text()
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="needs node")
HELPERS = SRC[SRC.index("// ---- scenes: pure helpers") : SRC.index("// ---- copy ----")]


def _js(expr: str):
    code = f"{HELPERS}\nconsole.log(JSON.stringify({expr}));"
    out = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def _scene(name: str, path: str, hour: int, **more) -> dict:
    return {"name": name, "root": "wt", "path": path, "also_in": [], "state": "unconfirmed",
            "said": None, "modified_at": f"2026-12-20T{hour:02d}:00:00+00:00", **more}  # fmt: skip


SCENES = [
    _scene("bracket", "build/edits/a.yaml", 1, said="edit: 볼트 구멍을 5 mm 아래로"),
    _scene("hook", "problems/hook.yaml", 5, state="stale", said="Hold a Bike"),
    _scene("bracket", "build/edits/b.yaml", 9,
           also_in=[{"root": "other", "path": "problems/b.yaml"}]),
    _scene("bracket", "build/edits/c.yaml", 4),
]  # fmt: skip


@needs_node
def test_a_changed_scene_comes_first_then_the_newest_group():
    """A batch of edits is one group. The scene whose conditions changed after a person confirmed
    them leads although it is older; a group's date is its newest scene's."""
    got = _js(
        f"inboxGroups({json.dumps(SCENES)}).map(g => [g.name, g.items.map(s => s.path), g.at])"
    )
    edits = ["build/edits/b.yaml", "build/edits/c.yaml", "build/edits/a.yaml"]
    day = "2026-12-20T{:02d}:00:00+00:00".format
    assert got == [["hook", ["problems/hook.yaml"], day(5)], ["bracket", edits, day(9)]]
    old = [{**SCENES[0], "state": "stale"}, *SCENES[2:]]
    [g] = _js(f"inboxGroups({json.dumps(old)}).map(g => [g.items[0].path, g.at])")
    assert g == ["build/edits/a.yaml", day(9)]


@needs_node
@pytest.mark.parametrize(
    ("chosen", "want"),
    [
        ({}, "abch"),
        ({"q": "bike"}, "h"),  # the request, any case
        ({"q": "bracket  볼트"}, "a"),  # every word, over name and request
        ({"q": "other/problems"}, "b"),  # a copy's place
        ({"state": "stale"}, "h"),
        ({"state": "unknown"}, ""),
        ({"folder": "wt/build/edits"}, "abc"),
        ({"folder": "other/problems"}, "b"),
        ({"folder": "wt/build"}, ""),  # a folder, not a prefix
    ],
)
def test_search_and_filters(chosen, want):
    f = {"q": "", "state": "all", "folder": "all", **chosen}
    got = _js(f"{json.dumps(SCENES)}.filter(s => inboxMatch(s, {json.dumps(f)})).map(s => s.path)")
    assert "".join(sorted(Path(p).name[0] for p in got)) == want


@needs_node
def test_the_request_is_the_recorded_text():
    said = [["edit: 더 가볍게"], ["벽 선반"], [None], ["x" * 200], ["x" * 200, True]]
    got = _js(f"{json.dumps(said)}.map(([said, said_cut]) => inboxSaid({{ said, said_cut }}))")
    assert [g["label"] for g in got] == ["수정 요청", "요청", "요청", "요청", "요청"]
    assert [g["text"] for g in got[:3]] == ["더 가볍게", "벽 선반", None]
    assert got[3]["text"] == "x" * 200  # whole, whatever its length
    assert got[4]["text"].startswith("x" * 200 + "…")  # cut by the server: the page says so


@needs_node
def test_a_copied_answer_names_its_question():
    d = {"id": "d-h", "title": "격자를 2 mm로 줄일까요?"}
    assert _js(f"inboxAnswer({json.dumps(d)}, '3 mm 유지')") == (
        "질문: 격자를 2 mm로 줄일까요? (d-h)\n답: 3 mm 유지"
    )


@needs_node
def test_a_copied_answer_marks_this_question_until_it_changes():
    """The mark belongs to the question's id and words: a changed question starts fresh, and a new
    mark drops those of questions that no longer wait."""
    d = {
        "id": "d-h",
        "title": "격자를 2 mm로 줄일까요?",
        "detail": "0.55 USD",
        "options": ["a", "b"],
    }
    others = [{**d, "id": "d-x"}, {**d, "title": "?"}, {**d, "detail": ""}, {**d, "options": ["a"]}]
    keys = _js(f"{json.dumps([d, *others, d])}.map(inboxAskKey)")
    assert keys[0] == keys[-1] and len(set(keys)) == 1 + len(others)
    old = {keys[1]: {"option": "a", "at": "t0"}, "gone:1": {"option": "b", "at": "t0"}}
    marks = (
        f"inboxMarked({json.dumps(old)}, {json.dumps([d, others[0]])}, {json.dumps(d)}, 'b', 't1')"
    )
    assert _js(marks) == {keys[1]: old[keys[1]], keys[0]: {"option": "b", "at": "t1"}}


def test_a_copied_answer_is_never_called_an_answer_given():
    note = SRC[SRC.index("function inboxCopiedNote(") : SRC.index("// The text to the clipboard")]
    assert "답을 복사했습니다" in note and "기록이 바뀔 때" in note
    counts = (WEB / "shell.js").read_text()
    assert "inboxCopied" not in counts[counts.index("function renderCounts(") :]  # still waiting


def test_an_answer_is_text_and_its_button_says_it_copies():
    """An option never looks like a choice the page makes: the only control copies the words."""
    option = SRC[SRC.index("function inboxOption(") : SRC.index("function askItem(")]
    assert '"답 복사"' in option and "inboxAnswer(d, o)" in option
    assert option.count("inboxCopy(") == 1 and "onclick" not in option and "btn(" not in option


def test_the_page_never_fills_in_who_confirms_or_posts():
    assert not re.search(r"\.replace\([^)]*이름", SRC)
    assert "fetch(" not in SRC and "copyButton(s.command)" in SRC


@needs_node
def test_a_long_request_folds_and_a_tap_never_hides_two_lines_only():
    fn = re.search(r"^const SAID_LINES = .*?^const inboxLong = .*?$", SRC, re.M | re.S).group(0)
    code = f"{fn}\nconsole.log(JSON.stringify([1, 6, 8, 9, 30].map(n => inboxLong(n * 22, 22))));"
    out = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=60)
    assert json.loads(out.stdout) == [False, False, False, True, True]
    css = (WEB / "css" / "inbox.css").read_text()
    lines = re.search(r"SAID_LINES = (\d+)", SRC).group(1)
    assert f"-webkit-line-clamp: {lines};" in css
