"""The 3D view takes its words from a table (dashboard/web/viewer-words.js): Korean unless the
page calls setWords. Run under node; skipped without it."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.dashboard.page_src import WEB
from tests.dashboard.test_editor_js import SPACED_PARTICLE

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="needs node")
HANGUL = re.compile("[ᄀ-ᇿ㄰-㆏가-힣]")
MODULES = ("viewer3d.js", "scene-geom.js", "live-geom.js")

BOX = {"centroid": [0, 0, 0], "lo": [0, 0, 0], "hi": [1, 1, 1]}
FACE = {**BOX, "normal_axis": 0, "side": 1}
BAND = {"band_deg": 30, "band_edges": [[0, 1, 0], [0, 0, 1]], "band_k": 2}


def load(case: str, force: list, **more) -> dict:
    return {"case": case, "centroid": [1, 1, 1], "force": force, **more}


DOC = {
    "schema": "trabec-scene-view/1",
    "units": {"length": "mm", "force": "N"},
    "grid": {"shape": [2, 2, 2], "h": 1, "origin": [0, 0, 0]},
    "loads": [
        load("fan", [0, 0, -100], **BAND, sigma_deg=15),
        load("cone", [0, 0, -100], **BAND, band_planar=False),
        load("some", [0, 0, -100], scenarios=[[0, 0, -100], [0, 0, -1]], probs=[0.5, 0.5]),
        load("turn", [0, 0, 0], moment=[0, 0, 5]),
    ],
    "supports": [FACE],
    "heat": [{"case": "hot", **BOX, "power_W": 5, "scenarios_W": [5, 6], "probs": [1, 0]}],
    "cooled": [FACE],
    "masks": {"encoding": "packbits-base64", "solid": "gA==", "void": "QA=="},
}

# every refusal of validateScene, maskBytes and surfaceCells
BROKEN = [
    None,
    {"schema": "old"},
    {"units": {}},
    {"grid": {"shape": [1], "h": 1}},
    {"grid": {"shape": [2, 2, 2], "h": 0}},
    {"grid": {"shape": [2, 2, 2], "h": 1, "origin": [0]}},
    {"loads": 1},
    {"loads": [{}]},
    {"loads": [load("a", [0, 0, 1], band_deg=200)]},
    {"loads": [load("a", [0, 0, 1], band_deg=10)]},
    {"loads": [load("a", [0, 0, 1], **{**BAND, "band_k": None})]},
    {"loads": [load("a", [0, 0, 1], probs=[1])]},
    {"supports": {}},
    {"supports": [1]},
    {"supports": [{**FACE, "lo": [0]}]},
    {"supports": [{**FACE, "lo": [0, 0, "x"]}]},
    {"supports": [{**FACE, "normal_axis": 3}]},
    {"supports": [{**FACE, "side": 0}]},
    {"supports": [FACE] * 10001},
    {"heat": [{**BOX}]},
    {"heat": [{"case": "h", **BOX, "power_W": 1, "scenarios_W": [1]}]},
    {"cases": [1]},
    {"credits": [1]},
]

RUNNER = """
const [, , words, geom, live, path, lang] = process.argv;
const { KO, EN, setWords } = await import(words);
const G = await import(geom), L = await import(live);
const { doc, broken } = JSON.parse(require("fs").readFileSync(path, "utf8"));
if (lang === "en") setWords(EN);  // after the modules are loaded: words are looked up when used
const layers = on => Object.fromEntries(
  ["loads", "supports", "uncertainty", "heat", "solid", "void"].map(k => [k, on.includes(k)]));
const said = f => { try { f(); return null; } catch (e) { return e.message; } };
console.log(JSON.stringify({
  all: G.legend(doc, layers(["loads", "supports", "uncertainty", "heat", "solid", "void"])),
  bandOnly: G.legend(doc, layers(["uncertainty"])),
  noBand: G.legend(doc, layers(["loads"])),
  errors: [
    ...broken.map(b => said(() => G.validateScene(b && { ...doc, ...b }))),
    said(() => G.maskCells({ ...doc, masks: {} }, "solid")),
    said(() => G.maskCells({ ...doc, grid: { ...doc.grid, shape: [3, 3, 3] } }, "solid")),
    said(() => L.surfaceCells(new Uint8Array(3), [2, 2, 2], 0.5)),
  ],
}));
"""


def node(script: str, args: list[str], tmp_path: Path):
    path = tmp_path / "m.cjs"
    path.write_text(f"(async () => {{ {script} }})();")
    out = subprocess.run([NODE, str(path), *args], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def rendered(lang: str, tmp_path: Path) -> dict:
    data = tmp_path / "in.json"
    data.write_text(json.dumps({"doc": DOC, "broken": BROKEN}))
    modules = [(WEB / n).as_uri() for n in ("viewer-words.js", "scene-geom.js", "live-geom.js")]
    return node(RUNNER, [*modules, str(data), lang], tmp_path)


def texts(legend: dict) -> list[str]:
    return [r["text"] for r in legend["rows"]] + legend["notes"]


def banded(legend: dict) -> list[str]:
    return [r["case"] for r in legend["rows"] if r.get("band")]


@needs_node
def test_korean_without_set_words(tmp_path):
    got = rendered("ko", tmp_path)
    assert texts(got["all"]) == [
        "fan  100 N  ±30° 부채꼴 (2σ, σ=15°)",
        "cone  100 N  ±30° 원뿔 (2σ)",
        "some  1–100 N  시나리오 2개  (일부 점선)",
        "turn  짝힘 5 N·mm",
        "고정 지지",
        "hot  열원 5–6 W  시나리오 1개",
        "냉각면",
        "고체",
        "비움",
        "길이 ∝ 힘, 점선 = 보이도록 늘림",
        "가장 긴 화살표 = 100 N",
    ]
    assert texts(got["noBand"])[-2:] == [
        "길이 ∝ 힘, 점선 = 보이도록 늘림",
        "가장 긴 화살표 = 100 N",
    ]
    assert banded(got["all"]) == banded(got["bandOnly"]) == ["fan", "cone"]
    assert banded(got["noBand"]) == []
    assert got["errors"] == [
        "scene.json: 객체가 아닙니다",
        "schema: trabec-scene-view/1이어야 합니다 (old)",
        "units: mm와 N이어야 합니다",
        "grid.shape: 양의 정수 3개가 아닙니다",
        "grid.h: 양수가 아닙니다",
        "grid.origin: 유한한 숫자 3개여야 합니다",
        "loads: 목록이어야 합니다",
        "loads[0].case: 문자열이 아닙니다",
        "loads[0].band_deg: 0–180 밖입니다",
        "loads[0].band_edges: 벡터 2개가 아닙니다",
        "loads[0].band_k: 숫자가 아닙니다",
        "loads[0].probs: 시나리오 수와 다릅니다",
        "supports: 목록이어야 합니다",
        "supports[0]: 객체여야 합니다",
        "supports[0].lo: 숫자 3개 목록이어야 합니다",
        "supports[0].lo[2]: 유한한 숫자여야 합니다",
        "supports[0].normal_axis: 0, 1, 2 중 하나여야 합니다",
        "supports[0].side: -1 또는 1이어야 합니다",
        "supports: 항목이 10001개로 상한 10000개를 넘습니다",
        "heat[0].case: 문자열이어야 합니다",
        "heat[0].probs: 시나리오마다 하나씩 있어야 합니다",
        "cases: 문자열이 아닌 값이 있습니다",
        "credits: 문자열이 아닌 값이 있습니다",
        "masks.solid: packbits-base64가 아닙니다",
        "masks.solid: 1바이트로 격자에 필요한 4바이트와 다릅니다",
        "밀도 값 3개가 격자 2×2×2의 셀 8개와 맞지 않습니다.",
    ]


@needs_node
def test_an_english_table_leaves_no_hangul(tmp_path):
    got = rendered("en", tmp_path)
    every = [t for k in ("all", "bandOnly", "noBand") for t in texts(got[k])] + got["errors"]
    assert all(every) and not [t for t in every if HANGUL.search(t)]
    assert banded(got["all"]) == ["fan", "cone"]  # what the note on fans and cones goes by
    assert "fan  100 N  ±30° fan (2σ, σ=15°)" in texts(got["all"])
    assert "rows.some(r => r.band)" in (WEB / "viewer3d.js").read_text()


@needs_node
def test_the_two_tables_say_the_same_things(tmp_path):
    got = node(
        """
        const { KO, EN } = await import(process.argv[2]);
        const all = t => Object.values(t).map(v =>
          typeof v === "function" ? v(...Array(v.length).fill(2)) : v);
        console.log(JSON.stringify({ ko: Object.keys(KO), en: Object.keys(EN), said: all(EN),
          kinds: [KO, EN].map(t => Object.values(t).map(v => typeof v + (v.length ?? ""))) }));
        """,
        [(WEB / "viewer-words.js").as_uri()],
        tmp_path,
    )
    assert got["ko"] == got["en"]
    assert not [t for t in got["said"] if HANGUL.search(t)]
    ko, en = got["kinds"]  # a string's length differs, a function's count of values does not
    assert [k for k in ko if k.startswith("function")] == [
        e for e in en if e.startswith("function")
    ]


@needs_node
@pytest.mark.parametrize("lang", ["KO", "EN"])
def test_a_shape_that_did_not_come_says_why_in_the_table(lang, tmp_path):
    src = (WEB / "viewer3d.js").read_text()  # needs three.js as a whole: its words alone
    src = src[src.index("export class Trouble") : src.index("// The bytes of")]
    got = node(
        f"""
        const words = await import(process.argv[2]);
        globalThis.W = words.{lang};
        {src.replace("export ", "")}
        console.log(JSON.stringify([404, 0, 500, 413].map(s =>
          troubleOf(W.theShape, W.theShapeFile, s).message)
          .concat([[0, NaN], [0, 2e6], [1e6, 2e6]].map(a => waitWords(W.theRecord, ...a)))));
        """,
        [(WEB / "viewer-words.js").as_uri()],
        tmp_path,
    )
    if lang == "EN":
        assert not [t for t in got if HANGUL.search(t)]
        assert "2.0 MB" in got[-1] and "1.0 MB" in got[-1]
        return
    assert got == [
        "설계 형상 파일이 지워졌습니다.",
        "설계 형상을 불러오지 못했습니다. 서버가 응답하지 않습니다.",
        "설계 형상을 불러오지 못했습니다. 서버가 오류로 답했습니다(HTTP 500).",
        "설계 형상을 불러오지 못했습니다(HTTP 413).",
        "조건 기록을 불러오는 중입니다. 서버의 응답을 기다립니다.",
        "조건 기록을 불러오는 중입니다. 서버의 응답을 기다립니다. 파일 크기는 2.0 MB입니다.",
        "조건 기록을 불러오는 중입니다. 2.0 MB 가운데 1.0 MB를 받았습니다.",
    ]


@pytest.mark.parametrize("name", MODULES)
def test_no_hangul_is_left_outside_comments(name):
    code = re.sub(r"(^|\s)//.*$", r"\1", (WEB / name).read_text(), flags=re.M)
    assert not [line for line in code.splitlines() if HANGUL.search(line)]


def test_the_tables_korean_attaches_particles():
    for line in (WEB / "viewer-words.js").read_text().splitlines():
        assert line.strip().startswith("//") or not SPACED_PARTICLE.search(line), line


def test_the_page_loads_the_words_with_the_viewer():
    parts = re.search(r"const V3D_PARTS = \[(.*?)\]", (WEB / "view3d.js").read_text()).group(1)
    assert '"viewer-words.js"' in parts
