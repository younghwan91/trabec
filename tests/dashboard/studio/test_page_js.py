"""The studio page's words and its form's rules (dashboard/studio/web/), run under node, and what
its sources may hold. The page itself is opened in test_page_browser.py."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

pytest.importorskip("starlette")

from dashboard.studio.app import SHARED  # noqa: E402
from dashboard.studio.examples import CARDS  # noqa: E402
from tests.dashboard.test_editor_js import SPACED_PARTICLE  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
WEB = ROOT / "dashboard/studio/web"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="needs node")
HANGUL = re.compile("[ᄀ-ᇿ㄰-㆏가-힣]")
SLOT = re.compile(r"\{(\w+)\}")


def node(tmp_path: Path, script: str, given: object = None):
    """What `script` returns; it has the modules `words` and `fields`, and `given`."""
    path = tmp_path / "t.mjs"
    path.write_text(
        f"const words = await import({json.dumps((WEB / 'words.js').as_uri())});\n"
        f"const fields = await import({json.dumps((WEB / 'fields.js').as_uri())});\n"
        f"const given = {json.dumps(given)};\n"
        f"console.log(JSON.stringify(await (async () => {{ {script} }})()));\n"
    )
    out = subprocess.run([NODE, str(path)], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def code(name: str) -> str:
    return re.sub(r"(^|\s)//.*$", r"\1", (WEB / name).read_text(), flags=re.M)


SCRIPTS = sorted(p.name for p in WEB.glob("*.js"))


@pytest.fixture(scope="module")
def tables(tmp_path_factory):
    got = node(tmp_path_factory.mktemp("words"), "return { en: words.EN, ko: words.KO }")
    return got["en"], got["ko"]


# ---- words -----------------------------------------------------------------------------------


@needs_node
def test_the_two_tables_say_the_same_things(tables):
    en, ko = tables
    assert list(en) == list(ko)
    for key in en:
        assert en[key].strip() and ko[key].strip(), key
        assert sorted(SLOT.findall(en[key])) == sorted(SLOT.findall(ko[key])), key


@needs_node
def test_english_has_no_hangul_and_korean_is_polite(tables):
    en, ko = tables
    assert not {k: v for k, v in en.items() if HANGUL.search(v)}
    for key, text in ko.items():
        assert not SPACED_PARTICLE.search(text), (key, text)
        for sentence in re.findall(r"[^.?!]*[가-힣]\.(?=\s|$)", text):
            assert re.search(r"(니다|세요)\.$", sentence), (key, sentence)


@needs_node
def test_no_word_only_an_engineer_of_the_engine_knows(tables):
    jargon = re.compile(r"voxel|SIMP|sigma|σ|volume fraction|elasticity|conduction|\bh\b|복셀|시그마"  # noqa: E501
                        r"|부피 분율", re.I)  # fmt: skip
    for table in tables:
        assert not {k: v for k, v in table.items() if jargon.search(SLOT.sub("", v))}


@needs_node
def test_every_word_the_page_asks_for_is_there_and_every_one_there_is_asked_for(tables):
    en, _ = tables
    asked, starts = set(), set()
    for name in SCRIPTS:
        text = (WEB / name).read_text()
        if name == "words.js":  # its tables are not a use
            text = text[text.index("const KEPT") :]
        asked |= set(re.findall(r'"([a-z]+(?:\.[\w+-]+)+)"', text)) & set(en)
        asked |= set(re.findall(r'\bt\("([^"]+)"', text))
        starts |= set(re.findall(r"`([a-z]+\.(?:[a-z]+\.)?)\$\{", text))
    assert asked <= set(en)
    assert not [k for k in en if k not in asked and not k.startswith(tuple(starts))]


@needs_node
def test_every_example_has_a_name_and_a_sentence(tables):
    for table in tables:
        for id in CARDS:
            assert table[f"example.{id}"] and table[f"about.{id}"]


@needs_node
def test_the_language_is_english_until_another_is_chosen_and_is_kept(tmp_path):
    got = node(
        tmp_path,
        """
        const kept = new Map();
        globalThis.localStorage = { getItem: k => kept.get(k) ?? null, setItem: (k, v) => kept.set(k, v) };
        const out = [words.lang(), words.t("card.cells", { cells: "8", h: 2 })];
        let told = 0;
        words.onLang(() => told++);
        words.setLang("ko"); words.setLang("xx");
        out.push(words.lang(), words.t("card.cells", { cells: "8", h: 2 }), told, [...kept.values()]);
        const again = await import(given + "?again");
        out.push(again.lang());
        return out;
        """,  # noqa: E501
        (WEB / "words.js").as_uri(),
    )
    assert got[0] == "en" and "{" not in got[1] and not HANGUL.search(got[1])
    assert got[2] == "ko" and HANGUL.search(got[3]) and got[4:] == [1, ["ko"], "ko"]


# ---- the form's rules ------------------------------------------------------------------------

FORM = {
    "physics": "elasticity",
    "loads": {
        "tip": {"region": "tip", "power_W": None, "plane": "yz",
                "force": {"magnitude_N": 100, "azimuth_deg": 0, "elevation_deg": -90}},
        "a.b": {"region": "tip", "power_W": 3, "plane": None, "force": None},
    },
    "delta_T_K": None,
    "supports": [{"region": "root", "fix": ["x"], "cooled": False}],
    "temperature_K": None,
    "roles": {"tip": "keep_solid", "face_-x": "design"},
    "sigma_deg": 30,
    "constraint": {"volume_fraction": 0.3},
}  # fmt: skip


@needs_node
@pytest.mark.parametrize(
    ("field", "place"),
    [
        (None, None), ("", None), ("material.nu", None), ("no.such", None),
        ("physics", "physics"), ("physics[0]", "physics"), ("h_mm", "h"), ("geometry.h_mm", "h"),
        ("loads", "loads"), ("loads.tip", "loads.tip"), ("loads.tip.region", "loads.tip.region"),
        ("loads.tip.force", "loads.tip.size"), ("loads.tip.force_N", "loads.tip.size"),
        ("loads.tip.force.magnitude_N", "loads.tip.size"),
        ("loads.tip.force.azimuth_deg", "loads.tip.az"),
        ("loads.a.b.power_W", "loads.a.b.power"), ("loads.gone.region", "loads"),
        ("supports", "supports"), ("supports[0]", "supports[0]"), ("supports[7].fix", "supports"),
        ("supports[0].region", "supports[0].region"),
        ("supports[0].temperature_K", "supports[0].cooled"),
        ("temperature_K", "temperature"), ("delta_T_K", "delta"), ("sigma_deg", "sigma"),
        ("roles.tip", "roles.tip"), ("regions.face_-x", "roles.face_-x"),
        ("roles.design", "roles"), ("roles.keep_solid[1]", "roles"), ("regions.hole", "roles"),
        ("constraint", "amount"), ("constraint.volume_fraction", "amount"),
        ("cases.swing.direction.plane", "loads.tip.plane"),
        ("cases.swing.direction.sigma_deg", "sigma"), ("cases.down.mean.tip", "loads"),
    ],
)  # fmt: skip
def test_a_refusal_finds_its_field(tmp_path, field, place):
    assert node(tmp_path, "return fields.placeOf(given[0], given[1])", [field, FORM]) == place


@needs_node
def test_the_direction_of_a_force(tmp_path):
    got = node(tmp_path, "return given.map(a => fields.axisOf(...a))",
               [[0, 0], [180, 0], [-180, 0], [90, 0], [270, 0], [-90, 0], [33, 90], [0, -90],
                [45, 0], [0, 10], [None, 0]])  # fmt: skip
    assert got == ["+x", "-x", "-x", "+y", "-y", "-y", "+z", "-z", None, None, None]


@needs_node
def test_only_what_the_physics_uses_is_sent(tmp_path):
    form = json.loads(json.dumps(FORM))
    form["loads"]["new"] = form["loads"].pop("tip")
    got = node(
        tmp_path,
        """
        const heat = { ...given[0], physics: "conduction" };
        return [fields.toSend(given[0], given[1]).loads, fields.toSend(heat, given[1]).loads,
                fields.toSend(given[0], given[0])];
        """,
        [form, FORM],
    )
    # a load of the start stays for the server to drop, one added here would be refused
    assert [list(x) for x in got[:2]] == [["a.b", "new"], ["a.b"]]
    assert got[2] == form


@needs_node
def test_a_missing_number_is_found_before_anything_is_sent(tmp_path):
    got = node(
        tmp_path,
        """
        const at = change => { const f = structuredClone(given); change(f); return fields.missing(f, 2.5).map(x => x.key); };
        return [
          at(() => {}), at(f => { f.loads.tip.force.magnitude_N = null; }),
          at(f => { f.sigma_deg = null; }), at(f => { f.sigma_deg = null; f.loads.tip.plane = null; }),
          at(f => { f.constraint.volume_fraction = 0.9; }),
          at(f => { f.loads["a.b"].power_W = null; }),
          at(f => { f.physics = "thermoelastic"; f.supports[0].cooled = true; f.loads["a.b"].power_W = null; }),
          fields.missing(given, null).map(x => x.key),
        ];
        """,  # noqa: E501
        FORM,
    )
    assert got == [[], ["loads.tip.size"], ["sigma"], [], ["amount"], [],
                   ["loads.a.b.power", "temperature"], ["h"]]  # fmt: skip


@needs_node
def test_a_percent_is_shown_and_sent_without_noise(tmp_path):
    got = node(tmp_path, "return given.map(v => [fields.percent(v), fields.share(fields.percent(v))])",  # noqa: E501
               [0.3, 0.082, 0.07, 0.29, None])  # fmt: skip
    assert got == [[30, 0.3], [8.2, 0.082], [7, 0.07], [29, 0.29], [None, None]]


@needs_node
def test_the_same_conditions_are_known_again(tmp_path):
    """What the server gives back of a form it saved: a force from its vector, the regions under a
    load kept solid, its own order of the loads."""
    got = node(
        tmp_path,
        """
        const at = change => { const f = structuredClone(given); change(f); return fields.sameConditions(f, given); };
        return [
          at(f => { f.loads = Object.fromEntries(Object.entries(f.loads).reverse()); }),
          at(f => { f.loads.tip.force.azimuth_deg = 123; }),  // straight down has no angle around z
          at(f => { f.loads.tip.force.magnitude_N = 100.00000000001; }),
          at(f => { f.roles.tip = "design"; }),  // the load on it keeps it solid
          at(f => { f.roles["face_-x"] = "keep_solid"; }),
          at(f => { f.loads.tip.force.magnitude_N = 101; }),
          at(f => { f.loads.tip.force.elevation_deg = 90; }),
          at(f => { delete f.loads["a.b"]; }),
          at(f => { f.sigma_deg = null; }),
          at(f => { f.supports.push(f.supports[0]); }),
        ];
        """,  # noqa: E501
        FORM,
    )
    assert got == [True] * 4 + [False] * 6


@needs_node
def test_a_layer_has_one_name_in_the_switch_and_in_the_legend(tables):
    _, ko = tables
    for layer in ("solid", "void"):
        assert ko[f"stage.{layer}"].startswith(ko[f"view.{layer}"] + " ")


@needs_node
def test_a_swing_is_what_is_usual_and_no_limit(tables):
    """It is one standard deviation: one time out of three the direction lies outside."""
    en, ko = tables
    assert "usually swings" in en["view.spread"] and "보통" in ko["view.spread"]
    assert not re.search(r"\bmay\b|\bup to\b|at most", en["view.spread"])


@needs_node
def test_a_list_reads_as_words(tmp_path):
    got = node(tmp_path, """
        const l = [["1"], ["1", "2"], ["1", "2", "3"]], en = l.map(words.listOf);
        words.setLang("ko");
        return [en, l.map(words.listOf)];""")  # fmt: skip
    assert got == [["1", "1 and 2", "1, 2 and 3"], ["1", "1, 2", "1, 2, 3"]]


@needs_node
def test_the_heated_bracket_in_korean(tables):
    assert tables[1]["example.heated_bracket"] == "가열되는 브래킷"


@needs_node
def test_a_new_load_takes_a_free_name(tmp_path):
    start = {"loads": {"load1": {}}}
    locked = [{"field": "loads.load2"}, {"field": "supports[0]"}]
    got = node(
        tmp_path, "return fields.freeName(...given)", [{"loads": {"load3": {}}}, start, locked]
    )
    assert got == "load4"


# ---- the sources -----------------------------------------------------------------------------


@pytest.mark.parametrize("name", SCRIPTS)
def test_text_never_becomes_html(name):
    assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(|DOMParser",  # noqa: E501
                         code(name))  # fmt: skip


def test_the_page_asks_no_other_host_and_only_for_what_the_server_shares():
    text = "".join((WEB / n).read_text() for n in (*SCRIPTS, "index.html", "studio.css"))
    others = set(re.findall(r"https?://[^\s\"'`)]+", text))
    assert others <= {"http://www.w3.org/2000/svg"}
    shared = {re.sub(r"\?.*", "", s) for s in re.findall(r"/shared/([\w./-]+\.\w+)", text)}
    assert shared and all(s in SHARED or s.startswith("vendor/") for s in shared)
    assert all((ROOT / "dashboard/web" / s).is_file() for s in shared)


def test_the_colours_and_sizes_are_the_dashboards():
    token = re.compile(r"(?<![\w-])(--[\w-]+):\s*([^;}]+);")
    ours = token.findall((WEB / "studio.css").read_text())
    theirs = token.findall((ROOT / "dashboard/web/app.css").read_text())
    named = {k for k, _ in theirs}
    wrong = [(k, v) for k, v in ours if k in named and (k, v) not in theirs]
    assert len([k for k, _ in ours if k in named]) > 40 and not wrong
