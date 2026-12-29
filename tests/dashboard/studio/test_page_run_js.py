"""What the page of a run works out by itself (dashboard/studio/web/progress.js), under node."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

pytest.importorskip("starlette")

from dashboard.editor.words import EN, KO, render, say  # noqa: E402
from tests.dashboard.studio.test_page_js import NODE, WEB, needs_node  # noqa: E402


def node(tmp_path: Path, script: str, given: object = None):
    path = tmp_path / "t.mjs"
    path.write_text(
        f"const p = await import({json.dumps((WEB / 'progress.js').as_uri())});\n"
        f"const given = {json.dumps(given)};\n"
        f"console.log(JSON.stringify((() => {{ {script} }})()));\n"
    )
    out = subprocess.run([NODE, str(path)], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def frames(*pairs):
    return [{"step": s, "t_wall": t} for s, t in pairs]


@needs_node
@pytest.mark.parametrize(
    ("seen", "since", "pace"),
    [
        ([], 0, None),
        (frames((0, 100)), 0, None),
        (frames((0, 100), (10, 104)), 0, 0.4),
        # only the recent steps count: the first 100 took 1 s each
        (frames((0, 0), (100, 100), (150, 110), (200, 120)), 0, 0.2),
        # the wait between a run and its continuation is no step
        (frames((299, 100), (300, 900), (310, 905)), 800, 0.5),
        ([{"step": 1, "t_wall": None}, {"step": 2, "t_wall": 5}], 0, None),
    ],
)
def test_the_pace_is_what_the_last_steps_took(tmp_path, seen, since, pace):
    script = (
        """const w = new p.Pace(given[1]); for (const f of given[0]) w.saw(f); return w.now();"""
    )
    assert node(tmp_path, script, [seen, since]) == (None if pace is None else pytest.approx(pace))


@needs_node
def test_a_curve_is_told_against_its_first_step(tmp_path):
    got = node(tmp_path, "return p.curve(given)", [[0, 2.0], [50, 3.0], [100, 1.0]])
    assert (got["from"], got["to"], got["now"]) == (0, 100, 50)
    assert (got["high"], got["low"]) == (150, 50)
    assert [q["x"] for q in got["points"]] == [0, 0.5, 1]
    assert [q["y"] for q in got["points"]] == [0.5, 0, 1]  # y counts down from the top


@needs_node
@pytest.mark.parametrize("steps", [[], [[0, 2.0]], [[0, 0], [1, 2]], [[0, None], [1, 2.0]]])
def test_no_curve_without_two_steps_to_compare(tmp_path, steps):
    assert node(tmp_path, "return p.curve(given)", steps) is None


@needs_node
def test_a_flat_curve_lies_in_the_middle(tmp_path):
    got = node(tmp_path, "return p.curve(given)", [[3, 2.0], [4, 2.0]])
    assert [q["y"] for q in got["points"]] == [0.5, 0.5]


@needs_node
def test_a_time_is_said_in_its_two_largest_units(tmp_path):
    got = node(tmp_path, "return given.map(p.duration)", [0.4, 59.6, 61, 3599, 7325, -2])
    assert got == [
        ["time.s", {"s": 0}], ["time.min", {"min": 1, "s": 0}], ["time.min", {"min": 1, "s": 1}],
        ["time.min", {"min": 59, "s": 59}], ["time.hours", {"hours": 2, "min": 2}],
        ["time.s", {"s": 0}],
    ]  # fmt: skip


@needs_node
def test_a_figure_has_as_many_digits_as_it_is_worth(tmp_path):
    got = node(tmp_path, "return given.map(a => p.rounded(...a))",
               [[88.88839566, 4], [0.41234, 2], [12345.6, 4], [0, 4], [None, 4]])  # fmt: skip
    assert got == [88.89, 0.41, 12350, 0, None]


@needs_node
def test_a_spread_that_is_only_rounding_is_none(tmp_path):
    got = node(tmp_path, "return given.map(a => p.spread(...a))",
               [[14.6, 1.8e-15], [88.9, 0], [96.25, 8.2175], [1, None], [None, 1]])  # fmt: skip
    assert got == [0, 0, 8.2175, None, 1]


VALUES = {"limit": 80, "h": "2.5", "seconds": "60", "exit_code": 1}
SHOWN = sorted(c for c in EN if c.startswith(("confirm_", "run_")))


@pytest.mark.parametrize("code", SHOWN)
@pytest.mark.parametrize("lang", ["en", "ko"])
def test_what_the_server_says_to_these_screens_is_plain(code, lang):
    names = (EN if lang == "en" else KO)[code].__code__.co_varnames
    text = render(say(code, **{n: VALUES[n] for n in names}), lang)
    assert not re.search(r"\bh\b|voxel|sigma|σ|복셀|시그마|volume fraction", text, re.I), text


@needs_node
def test_the_file_of_the_modes_is_taken_apart(tmp_path):
    import base64
    import struct

    data = struct.pack("<6f", 0, 1, 2, 3, 4, 5) + struct.pack("<6f", *[0.5] * 6)
    data += struct.pack("<6f", *[1] * 6) + struct.pack("<4I", 0, 1, 1, 0)
    got = node(tmp_path, """
        const v = await import(given[0]), bytes = Uint8Array.from(atob(given[1]), c => c.charCodeAt(0));
        const p = v.unpack(bytes, { vertices: 2, modes: 2, quads: 1 });
        let refused = false; try { v.unpack(bytes, { vertices: 3, modes: 2, quads: 1 }); } catch (e) { refused = true; }
        return [[...p.position], p.shapes.map(s => s[0]), [...p.quads], refused];""",  # noqa: E501
        [(WEB / "vibration.js").as_uri(), base64.b64encode(data).decode()])  # fmt: skip  # noqa: E501
    assert got == [[0, 1, 2, 3, 4, 5], [0.5, 1], [0, 1, 1, 0], True]
