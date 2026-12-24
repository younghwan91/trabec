"""What the collectors read is fit to be written and kept while its file stays the same
(dashboard/records.py): strict JSON, the last net, names that are no text, kept values under two
scans at once, and a YAML reader that gives what `yaml.safe_load` gives."""

import json
import math
import os
import random
import threading
from pathlib import Path

import pytest
import yaml

from dashboard import records
from dashboard.files import Guard, Refused, TooLarge, version
from dashboard.records import Kept, Lines, Unreadable, fit, load_json, misnamed, shown

from .lab_files import opened, settle

REPO = Path(__file__).resolve().parents[2]


# ---- strict values ------------------------------------------------------------------------------
@pytest.mark.parametrize("number", ["NaN", "Infinity", "-Infinity", "1e999", "-1e999", "1" * 400])
def test_a_number_that_is_none_is_emptied_and_named(number):
    doc, bad = load_json('{"rows": [{"J": 1.0}, {"J": ' + number + ', "b": 2}], "n": 3}')
    assert doc == {"rows": [{"J": 1.0}, {"J": None, "b": 2}], "n": 3}
    assert bad == ("rows[1].J",)
    json.dumps(doc, allow_nan=False)


def test_half_a_character_is_shown_as_unknown_and_costs_nothing_else():
    doc, bad = load_json('{"name": "a\\ud800b", "\\udfff": 1, "pair": "\\ud83d\\ude00"}')
    assert doc == {"name": "a\ufffdb", "\ufffd": 1, "pair": "\U0001f600"} and bad == ()


@pytest.mark.parametrize(
    "text", ["[" * 100_000, "[" * 150 + "]" * 150, '{"a":' * 150 + "1" + "}" * 150]
)
def test_lists_in_lists_are_refused_with_a_reason(text):
    with pytest.raises(Unreadable) as err:
        load_json(text)
    assert "JSON" in str(err.value) or "겹" in str(err.value) or "Expecting" in str(err.value)


def test_a_document_that_is_fit_is_handed_over_as_it_is():
    text = '{"a": [1, 2.5, "x", null, true], "b": {"c": "한글"}}'
    assert load_json(text) == (json.loads(text), ())


def test_the_last_net_leaves_out_one_row_and_names_it():
    deep: list = []
    for _ in range(100_000):
        deep = [deep]
    body = {
        "rows": [{"id": "a", "v": 1}, {"id": "b", "v": math.nan}, {"id": "c", "v": deep},
                 {"id": "d", "v": object()}, {"id": "e", "v": "\udcb0"}],
        "errors": ["old"], "n": math.inf,
    }  # fmt: skip
    out = fit(body, {"rows": lambda r: r["id"]})
    assert [r["id"] for r in out["rows"]] == ["a", "b", "e"] and out["n"] is None
    assert out["rows"][1]["v"] is None and out["rows"][2]["v"] == "\ufffd"
    assert [e.split(":")[0] for e in out["errors"]] == ["old", "b", "c", "d", "n"]
    json.dumps(out, allow_nan=False, ensure_ascii=False).encode()
    while deep:  # an ordinary end would recurse as deep as the list
        deep = deep.pop()


def test_the_last_net_returns_a_fit_answer_untouched():
    body = {"rows": [{"id": "a"}], "errors": []}
    assert fit(body, {"rows": lambda r: r["id"]}) is body


# ---- names --------------------------------------------------------------------------------------
def test_a_name_that_is_no_text_is_shown_and_named_once():
    folder = os.fsdecode("설계".encode("euc-kr"))
    assert misnamed(f"wt/build/{folder}/a.png") == f"wt/build/{folder}"
    assert misnamed("wt/build/설계/a.png") is None and shown("설계") == "설계"
    lines = Lines(end="/")
    for k in range(3):
        assert lines.misnamed(f"wt/build/{folder}/{k}.png")
    assert len(lines.out) == 1 and "이름을 바꾸면" in lines.out[0]
    assert lines.out[0].startswith("wt/build/") and "\ufffd" in lines.out[0]
    lines.out[0].encode()


# ---- kept values --------------------------------------------------------------------------------
@pytest.fixture
def guard(tmp_path):
    return Guard(config_path=tmp_path / "home" / "d.toml", home=tmp_path / "home")


def test_a_file_is_opened_again_only_when_it_has_changed(tmp_path, guard):
    p = tmp_path / "a.json"
    p.write_text('{"n": 1}')
    os.utime(p, (1e9, 1e9))
    settle()

    def scan():
        with guard.kept.scan("test"), opened(tmp_path) as seen:
            doc = guard.record(p).doc
        return doc["n"], len(seen)

    assert scan() == (1, 1) and scan() == (1, 0)
    p.write_text('{"n": 2}')  # as long as before, and with the same time of change
    os.utime(p, (1e9, 1e9))
    settle()
    assert scan() == (2, 1) and scan() == (2, 0)
    other = tmp_path / "b.json"
    other.write_text('{"n": 3}')
    os.utime(other, (1e9, 1e9))
    settle()
    os.replace(other, p)
    settle()
    assert scan() == (3, 1) and scan() == (3, 0)


def test_what_was_written_this_moment_is_not_kept(tmp_path, guard, monkeypatch):
    """A second write within one tick of the file system's clock leaves the times as they are."""
    p = tmp_path / "a.json"
    p.write_text('{"n": 1}')
    st = p.stat()
    monkeypatch.setattr(records.time, "time_ns", lambda: st.st_ctime_ns + 1)
    with guard.kept.scan("test"):
        guard.record(p)
    assert len(guard.kept) == 0
    monkeypatch.setattr(records.time, "time_ns", lambda: st.st_ctime_ns + 10**9)
    with guard.kept.scan("test"):
        guard.record(p)
    assert len(guard.kept) == 1


def test_a_file_that_cannot_be_read_is_kept_too_and_says_the_same(tmp_path, guard):
    p = tmp_path / "a.json"
    p.write_text("{oops")
    settle()
    said = []
    for _ in range(2):
        with guard.kept.scan("test"), opened(tmp_path) as seen, pytest.raises(Unreadable) as err:
            guard.record(p)
        said.append((str(err.value), len(seen)))
    assert said[0][0] == said[1][0] and [n for _, n in said] == [1, 0]


def test_kept_values_are_not_a_way_round_the_rules(tmp_path, guard):
    root = tmp_path / "root"
    root.mkdir()
    (tmp_path / "out.json").write_text("{}")
    (root / "in.json").symlink_to(tmp_path / "out.json")
    (root / ".env").write_text("{}")
    (root / "big.json").write_text("[1, 2, 3]")
    settle()
    with guard.kept.scan("test"):
        guard.record(tmp_path / "out.json")
        guard.record(root / "big.json")
        with pytest.raises(Refused):
            guard.record(root / "in.json", within=root)
        with pytest.raises(Refused):
            guard.record(root / ".env", within=root)
        with pytest.raises(TooLarge, match="너무 큽니다"):
            guard.record(root / "big.json", max_bytes=3)


def test_what_no_source_uses_is_dropped():
    kept = Kept()

    def scan(source, *keys):
        with kept.scan(source):
            for k in keys:
                kept.get(k, lambda k=k: k)

    scan("a", 1, 2)
    scan("b", 2, 3)
    assert len(kept) == 3
    scan("a", 1)
    assert len(kept) == 3  # b still uses 2
    scan("b", 3)
    assert len(kept) == 2
    with pytest.raises(OSError), kept.scan("a"):  # a scan that broke off has not looked at all
        raise OSError
    assert len(kept) == 2
    assert kept.get(9, lambda: "x") == "x" and len(kept) == 2  # outside of a scan: nothing new


def test_two_scans_at_once_do_not_take_each_others_values():
    kept, half, go = Kept(), threading.Event(), threading.Event()
    made: list[str] = []

    def make(name):
        made.append(name)
        return name

    def slow():
        with kept.scan("a"):
            kept.get("x", lambda: make("x"))
            half.set()
            assert go.wait(30)
            kept.get("x", lambda: make("x again"))

    t = threading.Thread(target=slow)
    t.start()
    assert half.wait(30)
    with kept.scan("a"):  # a second scan of the same source, over before the first one is
        kept.get("y", lambda: make("y"))
    go.set()
    t.join(30)
    assert made == ["x", "y"]
    with kept.scan("b"):
        pass
    assert len(kept) == 1  # what the last scan of "a" used


def test_the_version_tells_a_file_from_one_put_in_its_place(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    for p in (a, b):
        p.write_text("same")
        os.utime(p, (1e9, 1e9))
    assert version(a.stat()) != version(b.stat())


# ---- YAML ---------------------------------------------------------------------------------------
def outcome(load, text):
    try:
        return "read", repr(load(text))  # repr: NaN is itself, 1 is not True, keys keep their order
    except RecursionError:
        return "refused", None
    except Exception:
        return "refused", None


def same(text: str) -> str:
    want, got = outcome(yaml.safe_load, text), outcome(records.load_yaml, text)
    assert got == want, text[:300]
    return got[0]


SCENE_FILES = sorted((REPO / "problems").rglob("*.y*ml"))
SCENE = (REPO / "problems" / "scenes" / "cantilever.yaml").read_text()


def test_every_scene_file_reads_the_same():
    assert len(SCENE_FILES) > 5
    for p in SCENE_FILES:
        assert same(p.read_text()) == "read", p


@pytest.mark.parametrize(
    "text",
    [
        "a:\tb", "a:\n\tb: 1", "a: 1\t# c", "- a\n-\tb", "a: [1,\t2]", "\ufeffa: 1",
        "a: 1\n\ufeffb: 2",
        "a: &x {k: 1}\nb: *x", "a: &x [*x]", "a: *none", "a: &x 1\na: *x",
        "b: &d {k: 1}\nc: {<<: *d, m: 2}", "<<: [1]",
        "a: 1\na: 2", "{a: 1, a: 2}", "? a\n: b", "[a?, b]", "[a ?]", "{a?: 1}", "[?a: b]",
        "a: |#\n  x", "a: |\n  x\n   y\n", "a: >-\n  x\n  y\n\n  z", "a: |2\n   x", "a: >#x\n  y",
        "a: 2026-12-25", "a: 2026-12-25T10:00:00+09:00", "a: 2026-13-45", "a: 1:30", "a: 0o17",
        "a: 017", "a: 0x1F", "a: 1_000", "a: .nan", "a: -.inf", "a: 1e3", "a: yes", "a: ~", "a:",
        "a: !!python/object:os.system x", "a: !x 1", "a: !!binary aGk=", "a: !!set {x, y}",
        "%YAML 1.1\n---\na: 1", "%YAML 3.0\n---\na: 1", "---\na: 1\n---\nb: 2", "a: 1\n...\nb",
        "a: 'it''s'", 'a: "\\ud800"', 'a: "\\x41\\u00e9"', "a: 'open", "a: b: c", "a: [1, 2",
        "a: }",
        "a: \x07", "a: \x85b", "a: \u2028b", "", "#", "---", "[]: 1", "{a: 1}: 2", "a: @x",
        "a: `x`",
        "[" * 90 + "]" * 90, "[" * 150 + "]" * 150, "[" * 5000 + "]" * 5000, "[" * 5000,
        "- " * 150 + "a", "{a: " * 3000 + "1" + "}" * 3000,
        "\n".join(" " * k + f"k{k}:" for k in range(150)),
    ],
)  # fmt: skip
def test_odd_yaml_reads_the_same_or_is_refused_by_both(text):
    same(text)


def test_a_scene_of_900_kb_reads_the_same():
    big = SCENE + "\nnotes:\n" + "  - {a: 1.0, b: [1, 2, 3], c: text}\n" * 2000
    assert same(big) == "read"
    # as large as a scene may be; the Python reader needs half a minute for it, and the parts of the
    # list are the same line again and again
    whole = SCENE + "\nnotes:\n" + "  - {a: 1.0, b: [1, 2, 3], c: text}\n" * 24_000
    doc = records.load_yaml(whole)
    assert len(whole) > 850_000 and len(doc["notes"]) == 24_000
    assert all(n == {"a": 1.0, "b": [1, 2, 3], "c": "text"} for n in doc["notes"])
    assert {k: v for k, v in doc.items() if k != "notes"} == yaml.safe_load(SCENE)


def test_scene_files_with_something_changed_read_the_same():
    rng = random.Random(9)
    bits = ["\t", " ", "\n", ":", "- ", "?", "#", "|", ">", "&a", "*a", "[", "]", "{", "}", ",",
            "'", '"', "!", "%", "@", "\ufeff", "~", "<<", "---", "...", "\x85", "가"]  # fmt: skip
    head = SCENE[:700]
    for _ in range(400):
        k = rng.randrange(len(head))
        same(head[:k] + rng.choice(bits) + head[k + rng.choice([0, 0, 1, 2]) :])


def test_short_documents_of_random_pieces_read_the_same():
    """The pieces that found every way the two readers differ (a million tried by hand)."""
    rng = random.Random(9)
    bits = ["a", "b", "1", "~", " ", " ", "  ", "\n", "\n  ", "\n- ", ": ", ":", "- ", "-", "? ",
            "?", ", ", "[", "]", "{", "}", "'", '"', " #", "|", "|\n  ", ">-\n  ", "&x ", "*x",
            "!t ",
            "!", "%", "---\n", "...\n", "\\", "\r", "\x85", "\u2028", "@", "<<: ", "\t",
            "::"]  # fmt: skip
    frames = ["%s", "{%s}", "[%s]", "k: [%s]\n", "- %s\n- b"]
    read = [
        same(rng.choice(frames) % "".join(rng.choices(bits, k=rng.randrange(2, 12))))
        for _ in range(1000)
    ]
    assert 100 < read.count("read") < 900  # both kinds were there


def test_yaml_is_refused_in_the_readers_words():
    with pytest.raises(Unreadable, match="2번째 줄의 문법"):
        records.read_yaml("a: 1\nb: [1, 2]]\n")
    with pytest.raises(Unreadable, match="깊이"):
        records.read_yaml("[" * 5000 + "]" * 5000)


def test_the_editor_keeps_the_python_reader():
    """What a person confirms is read by the reader the engine uses."""
    for p in (REPO / "dashboard" / "editor").rglob("*.py"):
        text = p.read_text()
        assert "CSafeLoader" not in text and "load_yaml" not in text, p
        assert "from ..records" not in text and "dashboard.records" not in text, p


def test_a_path_is_resolved_as_the_system_does(tmp_path):
    (tmp_path / "a/b/c").mkdir(parents=True)
    (tmp_path / "a/b/c/f").write_text("")
    (tmp_path / "link").symlink_to("a/b")
    (tmp_path / "a/b/up").symlink_to("../../a")
    (tmp_path / "a/loop").symlink_to("loop")
    (tmp_path / "a/b/out").symlink_to("/etc")
    ways = ["a/b/c/f", "link/c/f", "link/up/b/c/f", "link/../b", "a/./b/", "a/loop", "a/loop/x",
            "link/out/hosts", "a/none/x", "link/c/..", ".", ""]  # fmt: skip
    kept = Kept()
    with kept.scan("test"):
        for way in ways * 2:
            path = f"{tmp_path}/{way}"
            assert kept.real(path) == os.path.realpath(path), way
