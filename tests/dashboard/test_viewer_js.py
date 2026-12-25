"""The viewer's overlay geometry (dashboard/web/scene-geom.js, run under node) matches the videos'
(trabec.viz.overlays, Task 17) on the same scene: arrow ends and sizes, enlarged (dashed) arrows
and their parts, fans, cones, edge rays, couple rings, support pads and the legend. Skipped
without node."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from trabec.viz.grid import GridMeta
from trabec.viz.overlays import (
    CASE_COLOURS,
    KEEP_IN,
    KEEP_OUT,
    LENGTH_NOTE,
    _overlay_items,
    dashed,
    legend_notes,
    legend_rows,
)
from trabec.viz.scene import LoadGroup, SceneFrame, SceneSpec, SupportPatch, scene_from_problem

ROOT = Path(__file__).resolve().parents[2]
GEOM = ROOT / "dashboard" / "web" / "scene-geom.js"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="needs node")

RUNNER = """
const G = await import(process.argv[2]);
const doc = JSON.parse(require("fs").readFileSync(process.argv[3], "utf8"));
G.validateScene(doc);
const it = G.sceneItems(doc);
it.arrows = it.arrows.map(a => ({ ...a, parts: a.enlarged ? G.dashed(a) : null }));
const all = { loads: true, supports: true, uncertainty: true };
console.log(JSON.stringify({ items: it, legend: G.legend(doc, all),
  noLoads: G.legend(doc, { loads: false, supports: true, uncertainty: true }) }));
"""


def run_js(doc: dict, tmp_path: Path) -> dict:
    path = tmp_path / "scene.json"
    path.write_text(json.dumps(doc))
    script = tmp_path / "run.cjs"  # CommonJS for require; the module comes in by dynamic import
    script.write_text(f"(async () => {{ {RUNNER} }})();")
    out = subprocess.run(
        [NODE, str(script), GEOM.as_uri(), str(path)], capture_output=True, text=True, timeout=60
    )
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def view_doc(spec: SceneSpec) -> dict:
    return {"schema": "trabec-scene-view/1", "units": {"length": "mm", "force": "N"},
            **spec.to_json()}  # fmt: skip


def mixed_scene() -> SceneSpec:
    """Every kind of item: two arrows side by side, an enlarged arrow, a pull arrow, a planar
    band without a stored normal, a band of 180 degrees, a cone, scenarios and a couple."""
    shape = (24, 8, 8)
    loads = (
        LoadGroup("down", 0, (60.0, 10.0, 10.0), (0.0, 0.0, -100.0), 25),
        LoadGroup("swing", 0, (60.0, 10.0, 10.0), (0.0, 1e-9, -100.0), 25, band_deg=30.0,
                  band_edges=((0.0, -50.0, -86.6), (0.0, 50.0, -86.6)), band_k=1.0,
                  sigma_deg=30.0),
        LoadGroup("small", 0, (40.0, 10.0, 20.0), (0.0, 0.0, -12.0), 9),
        LoadGroup("pull", 0, (30.0, 20.0, 10.0), (0.0, 40.0, 0.0), 9, push=False),
        LoadGroup("round", 0, (50.0, 0.0, 10.0), (0.0, -60.0, 0.0), 9, band_deg=180.0,
                  band_edges=((0.0, 60.0, 0.0), (0.0, 60.0, 0.0)), band_k=2.0, sigma_deg=120.0,
                  band_normal=(1.0, 0.0, 0.0)),
        LoadGroup("cone", 0, (20.0, 0.0, 10.0), (0.0, -50.0, 0.0), 9, band_deg=20.0,
                  band_edges=((0.0, -47.0, 17.1), (0.0, -47.0, -17.1)), band_k=2.0,
                  sigma_deg=10.0, band_planar=False),
        LoadGroup("either", 0, (60.0, 20.0, 15.0), (0.0, 30.0, 0.0), 9, push=False,
                  scenarios=((0.0, 60.0, 0.0), (0.0, 0.0, 0.0), (0.0, 20.0, 5.0)),
                  probs=(0.5, 0.25, 0.25)),
        LoadGroup("twist", 0, (30.0, 10.0, 0.0), (0.0, 0.0, 0.0), 9, moment=(500.0, 0.0, 0.0)),
    )  # fmt: skip
    supports = (
        SupportPatch((0.0, 10.0, 10.0), (0.0, 0.0, 0.0), (0.0, 20.0, 20.0), 0, -1, 81),
        SupportPatch((30.0, 10.0, 0.0), (25.0, 5.0, 0.0), (35.0, 15.0, 0.0), 2, -1, 25),
    )
    zeros = np.zeros(shape, bool)
    return SceneSpec(GridMeta(shape, 2.5, (0.0, 0.0, 0.0)), loads, supports, zeros, zeros, k=1.0)


def cantilever_scene() -> SceneSpec:
    from trabec.examples import load_problem

    return scene_from_problem(load_problem(ROOT / "problems" / "cantilever.yaml"))


def korean(text: str) -> str:
    """The video legend's English words as the viewer writes them."""
    text = text.replace(LENGTH_NOTE, "길이 ∝ 힘, 점선 = 보이도록 늘림")
    text = text.replace("length ∝ force", "길이 ∝ 힘").replace("longest arrow", "가장 긴 화살표")
    text = text.replace(" fan (", " 부채꼴 (").replace(" cone (", " 원뿔 (")
    text = text.replace("  couple ", "  짝힘 ").replace("(some dashed)", "(일부 점선)")
    text = re.sub(r"  (\d+) scenarios", r"  시나리오 \1개", text)
    return text.replace("fixed support", "고정 지지")


def close(a, b, what):
    np.testing.assert_allclose(np.asarray(a, float), np.asarray(b, float), rtol=1e-9, atol=1e-9,
                               err_msg=what)  # fmt: skip


@pytest.mark.parametrize("make", [cantilever_scene, mixed_scene])
def test_geometry_matches_the_videos(make, tmp_path):
    spec = make()
    js = run_js(view_doc(spec), tmp_path)
    py = _overlay_items(SceneFrame(spec), spec.grid)
    it = js["items"]
    assert len(it["arrows"]) == len(py.arrows) > 0
    for k, (a, b) in enumerate(zip(it["arrows"], py.arrows, strict=True)):
        close(a["start"], b.start, f"arrow {k} start")
        close(a["end"], b.end, f"arrow {k} end")
        close([a["tipLen"], a["tipR"], a["shaftR"]], [b.tip_len, b.tip_r, b.shaft_r], f"arrow {k}")
        close(a["colour"], b.colour, f"arrow {k} colour")
        assert a["enlarged"] is b.enlarged, k
        if b.enlarged:
            p, q = a["parts"], dashed(b)
            close(p["dashes"], q.dashes, f"arrow {k} dashes")
            close(p["base"], q.base, f"arrow {k} head base")
            close([p["headLen"], p["headR"], p["shaftR"]], [q.head_len, q.head_r, q.shaft_r], k)
    assert len(it["fans"]) == len(py.fans)
    for a, b in zip(it["fans"], py.fans, strict=True):
        close(a["apex"], b.apex, "fan apex")
        close(a["dirs"], b.dirs, "fan dirs")
        close([a["length"], a["opacity"]], [b.length, b.opacity], "fan")
    assert len(it["cones"]) == len(py.cones)
    for a, b in zip(it["cones"], py.cones, strict=True):
        close([*a["apex"], *a["opening"], a["height"], a["halfDeg"], a["opacity"]],
              [*b.apex, *b.opening, b.height, b.half_deg, b.opacity], "cone")  # fmt: skip
    assert len(it["lines"]) == len(py.lines)
    for a, b in zip(it["lines"], py.lines, strict=True):
        close(
            [*a["a"], *a["b"], a["radius"], a["opacity"]], [*b.a, *b.b, b.radius, b.opacity], "ray"
        )
    assert len(it["rings"]) == len(py.rings)
    for a, b in zip(it["rings"], py.rings, strict=True):
        close([*a["centre"], *a["axis"], a["radius"], a["tubeR"]],
              [*b.centre, *b.axis, b.radius, b.tube_r], "ring")  # fmt: skip
    pads = [b for b in py.boxes if b.hatch]
    assert len(it["boxes"]) == len(pads) == len(spec.supports)
    for a, b in zip(it["boxes"], pads, strict=True):
        close([*a["lo"], *a["hi"]], [*b.lo, *b.hi], "support pad")
        close(a["colour"], b.colour, "support colour")


@pytest.mark.parametrize("make", [cantilever_scene, mixed_scene])
def test_legend_matches_the_videos(make, tmp_path):
    spec = make()
    js = run_js(view_doc(spec), tmp_path)
    rows = [r for r in legend_rows(spec) if r.kind not in ("solid", "void")]  # regions: not drawn
    assert [(r["kind"], r["text"]) for r in js["legend"]["rows"]] == [
        (r.kind, korean(r.text)) for r in rows
    ]
    for r, p in zip(js["legend"]["rows"], rows, strict=True):
        close(r["colour"], p.colour, r["text"])
    assert js["legend"]["notes"] == [korean(t) for t in legend_notes(spec)]
    # loads hidden: no arrow rows and no length notes; a band still drawn keeps its own row
    assert not any(r["kind"] in ("arrow", "dashed", "ring") for r in js["noLoads"]["rows"])
    assert js["noLoads"]["notes"] == []
    bands = [g.case for g in spec.loads if g.band_deg is not None]
    assert [r["text"].split()[0] for r in js["noLoads"]["rows"] if r["kind"] == "band"] == bands


def test_a_case_shows_the_spread_of_the_load_that_carries_it(tmp_path):
    """R7-18: a crash is one large force and the small reactions to it, in any order. A reaction
    turns by far more than was assumed; the legend gives the spread of the largest
    force, so mirrored cases read alike."""

    def group(case, force, deg):
        d = np.array(force) / np.linalg.norm(force)
        edge = tuple(float(x) for x in d * np.linalg.norm(force))
        return LoadGroup(case, 0, (60.0, 10.0, 10.0), force, 9, band_deg=deg,
                         sigma_deg=30.0, band_edges=(edge, edge), band_k=1.0,
                         band_normal=(0.0, 0.0, 1.0))  # fmt: skip

    hit, back = (300.0, 0.0, 0.0), (-18.9, 0.0, 0.0)
    loads = (
        group("crash_0", hit, 30.0), group("crash_0", back, 157.7),
        group("crash_1", back, 157.7), group("crash_1", hit, 30.0),
        LoadGroup("crash_2", 0, (60.0, 10.0, 10.0), back, 9), group("crash_2", hit, 30.0),
    )  # fmt: skip
    zeros = np.zeros((24, 8, 8), bool)
    spec = SceneSpec(GridMeta((24, 8, 8), 2.5, (0.0, 0.0, 0.0)), loads, (), zeros, zeros, k=1.0)
    js = run_js(view_doc(spec), tmp_path)
    for rows in (js["legend"]["rows"], js["noLoads"]["rows"]):
        said = [r["text"].split("  ", 1)[1] for r in rows if r["text"].startswith("crash")]
        assert len(said) == 3 and len(set(said)) == 1, said
        assert "±30° 부채꼴 (1σ, σ=30°)" in said[0]


def test_bad_scene_is_rejected_by_the_viewer(tmp_path):
    doc = view_doc(mixed_scene())
    doc["loads"][0]["force"] = [0, 0]
    with pytest.raises(AssertionError, match="force"):
        run_js(doc, tmp_path)


HEAT_RUNNER = """
const G = await import(process.argv[2]);
const doc = JSON.parse(require("fs").readFileSync(process.argv[3], "utf8"));
G.validateScene(doc);
const it = G.sceneItems(doc);
const all = { loads: true, supports: true, uncertainty: true, heat: true, solid: true, void: true };
console.log(JSON.stringify({ heat: it.heat, cooled: it.cooled, boxes: it.boxes,
  solid: Array.from(G.maskCells(doc, "solid")), void: Array.from(G.maskCells(doc, "void")),
  counts: { solid: G.maskCount(doc, "solid"), void: G.maskCount(doc, "void") },
  legend: G.legend(doc, all), noHeat: G.legend(doc, { ...all, heat: false }),
  withHas: G.legend(doc, all, G.hasLayers(doc)),
  noMasks: G.legend(doc, all, { ...G.hasLayers(doc), solid: false, void: false }),
  layers: G.hasLayers(doc) }));
"""


def run_heat_js(doc: dict, tmp_path: Path) -> dict:
    path = tmp_path / "scene.json"
    path.write_text(json.dumps(doc))
    script = tmp_path / "heat.cjs"
    script.write_text(f"(async () => {{ {HEAT_RUNNER} }})();")
    out = subprocess.run(
        [NODE, str(script), GEOM.as_uri(), str(path)], capture_output=True, text=True, timeout=60
    )
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@pytest.mark.parametrize("name", ["heated_bracket", "heat_sink"])
def test_heat_items_and_masks_match_python(name, tmp_path):
    from trabec.examples import load_problem
    from trabec.viz.overlays import _support_box

    spec = scene_from_problem(load_problem(ROOT / "problems" / f"{name}.yaml"))
    js = run_heat_js(view_doc(spec), tmp_path)
    h = spec.grid.h
    assert len(js["heat"]) == len(spec.heat) > 0
    for a, b in zip(js["heat"], spec.heat, strict=True):
        close(a["lo"], np.subtract(b.lo, 0.5 * h), "heat lo")
        close(a["hi"], np.add(b.hi, 0.5 * h), "heat hi")
        close(a["colour"], [0.90, 0.22, 0.10], "heat colour")
        assert a["layer"] == "heat" and a["power_W"] == pytest.approx(b.power_W)
        assert a["area_mm2"] == (None if b.area_mm2 is None else pytest.approx(b.area_mm2))
    size = float(np.max(spec.grid.extent[1] - spec.grid.extent[0]))
    assert len(js["cooled"]) == len(spec.cooled) > 0
    for a, s in zip(js["cooled"], spec.cooled, strict=True):
        pad = _support_box(s, h, size, (0.0, 0.0, 0.0), 1.0)
        close([*a["lo"], *a["hi"]], [*pad.lo, *pad.hi], "cooled pad")
        close(a["colour"], [0.10, 0.45, 0.85], "cooled colour")
        assert a["layer"] == "heat"
    assert len(js["boxes"]) == len(spec.supports)  # the cooled faces are not support pads
    assert js["solid"] == np.flatnonzero(spec.solid).tolist()
    assert js["void"] == np.flatnonzero(spec.void).tolist()
    texts = [r["text"] for r in js["legend"]["rows"]]
    assert "냉각면" in texts
    if name == "heated_bracket":
        assert "service  열원 2 W" in texts and "고정 지지" in texts
        assert "power  열원 1–4 W  시나리오 3개" in texts
    assert ("고체" in texts) is bool(spec.solid.any())
    assert ("비움" in texts) is bool(spec.void.any())
    assert {r["kind"] for r in js["legend"]["rows"]} >= {"heat", "cooled"}
    no_heat = js["noHeat"]["rows"]  # the heat layer off: no heat or cooled rows at all
    assert not any(r["kind"] in ("heat", "cooled") or "열원" in r["text"] or r["text"] == "냉각면"
                   for r in no_heat)  # fmt: skip
    # the viewer hands its precomputed `has` (masks decoded once): the same rows, and the mask
    # rows follow `has` rather than decoding the masks again
    assert js["withHas"] == js["legend"]
    assert not {"고체", "비움"} & {r["text"] for r in js["noMasks"]["rows"]}
    assert js["layers"]["heat"] is True
    assert js["layers"]["solid"] is bool(spec.solid.any())
    assert js["layers"]["void"] is bool(spec.void.any())


def test_elastic_scene_has_no_heat_layer(tmp_path):
    js = run_heat_js(view_doc(cantilever_scene()), tmp_path)
    assert js["heat"] == [] and js["cooled"] == [] and js["layers"]["heat"] is False
    assert not any(r["kind"] in ("heat", "cooled") or "열원" in r["text"] or r["text"] == "냉각면"
                   for r in js["legend"]["rows"])  # fmt: skip


def test_bad_heat_entry_is_rejected_by_the_viewer(tmp_path):
    from trabec.examples import load_problem

    doc = view_doc(scene_from_problem(load_problem(ROOT / "problems" / "heated_bracket.yaml")))
    doc["heat"][0]["power_W"] = "x"
    with pytest.raises(AssertionError, match=r"heat\[0\].power_W"):
        run_heat_js(doc, tmp_path)


def test_mask_cells_decode_packed_bits(tmp_path):
    """A cell count that is not a multiple of 8: the padding bits of the last byte are not cells."""
    rng = np.random.default_rng(3)
    shape = (5, 3, 3)
    solid = rng.random(shape) < 0.3
    void = ~solid & (rng.random(shape) < 0.5)
    void.flat[-1] = True
    spec = SceneSpec(GridMeta(shape, 2.0, (0.0, 0.0, 0.0)), (), (), solid, void)
    js = run_heat_js(view_doc(spec), tmp_path)
    assert js["solid"] == np.flatnonzero(solid).tolist()
    assert js["void"] == np.flatnonzero(void).tolist()
    # maskCount (the viewer's cap check, before any index array) agrees with maskCells
    assert js["counts"] == {"solid": int(solid.sum()), "void": int(void.sum())}
    assert js["layers"] == {"loads": False, "supports": False, "uncertainty": False,
                            "heat": False, "solid": True, "void": True}  # fmt: skip
    assert [r["text"] for r in js["legend"]["rows"]] == ["고체", "비움"]
    # the viewer's KEEP_IN / KEEP_OUT are twins of the videos' (trabec.viz.overlays)
    colours = {r["kind"]: r["colour"] for r in js["legend"]["rows"]}
    close(colours["solid"], KEEP_IN, "keep-in colour")
    close(colours["void"], KEEP_OUT, "keep-out colour")


def _bracket_doc() -> dict:
    from trabec.examples import load_problem

    return view_doc(scene_from_problem(load_problem(ROOT / "problems" / "heated_bracket.yaml")))


def _set(path: str, value):
    """A change to the bracket's scene.json at `path`, e.g. "heat.0.probs" (indices as numbers)."""

    def change(doc):
        *head, last = [int(k) if k.isdigit() else k for k in path.split(".")]
        node = doc
        for k in head:
            node = node[k]
        node[last] = value
        return doc

    return change


def _scenarios(sc, probs):
    def change(doc):
        doc["heat"][0].update(scenarios_W=sc, probs=probs)
        return doc

    return change


def _many(key):
    def change(doc):
        doc[key] = doc[key][:1] * 10_001
        return doc

    return change


INF, NAN = float("inf"), float("nan")
BAD_HEAT_RECORDS = {
    "heat null": (_set("heat", None), "heat"),
    "heat not a list": (_set("heat", "hot"), "heat"),
    "heat too many": (_many("heat"), "heat"),
    "heat entry null": (_set("heat.0", None), "heat[0]"),
    "heat entry a number": (_set("heat.0", 5), "heat[0]"),
    "case a number": (_set("heat.0.case", 3), "heat[0].case"),
    "centroid short": (_set("heat.0.centroid", [0.0, 0.0]), "heat[0].centroid"),
    "lo missing": (lambda d: d["heat"][0].pop("lo") and d, "heat[0].lo"),
    "hi has text": (_set("heat.0.hi", [0.0, "x", 0.0]), "heat[0].hi[1]"),
    "hi infinite": (_set("heat.0.hi", [0.0, 0.0, INF]), "heat[0].hi[2]"),
    "power text": (_set("heat.0.power_W", "x"), "heat[0].power_W"),
    "power bool": (_set("heat.0.power_W", True), "heat[0].power_W"),
    "power nan": (_set("heat.0.power_W", NAN), "heat[0].power_W"),
    "power null": (_set("heat.0.power_W", None), "heat[0].power_W"),
    "area text": (_set("heat.0.area_mm2", "a"), "heat[0].area_mm2"),
    "area infinite": (_set("heat.0.area_mm2", INF), "heat[0].area_mm2"),
    "scenarios null": (_set("heat.0.scenarios_W", None), "heat[0].scenarios_W"),
    "scenarios text": (_scenarios([1.0, "x"], [0.5, 0.5]), "heat[0].scenarios_W[1]"),
    "scenarios nan": (_scenarios([NAN], [1.0]), "heat[0].scenarios_W[0]"),
    "probs null": (_set("heat.0.probs", None), "heat[0].probs"),
    "probs too few": (_scenarios([1.0], []), "heat[0].probs"),
    "probs text": (_scenarios([1.0], ["x"]), "heat[0].probs[0]"),
    "probs infinite": (_scenarios([1.0], [INF]), "heat[0].probs[0]"),
    "probs nan": (_scenarios([1.0, 2.0], [0.5, NAN]), "heat[0].probs[1]"),
    "cooled null": (_set("cooled", None), "cooled"),
    "cooled not a list": (_set("cooled", {}), "cooled"),
    "cooled too many": (_many("cooled"), "cooled"),
    "cooled entry null": (_set("cooled.0", None), "cooled[0]"),
    "cooled lo short": (_set("cooled.0.lo", [0.0]), "cooled[0].lo"),
    "cooled hi nan": (_set("cooled.0.hi", [NAN, 0.0, 0.0]), "cooled[0].hi[0]"),
    "cooled axis 3": (_set("cooled.0.normal_axis", 3), "cooled[0].normal_axis"),
    "cooled axis bool": (_set("cooled.0.normal_axis", True), "cooled[0].normal_axis"),
    "cooled side 0": (_set("cooled.0.side", 0), "cooled[0].side"),
    "cooled side bool": (_set("cooled.0.side", True), "cooled[0].side"),
}

VALIDATE_RUNNER = """
const G = await import(process.argv[2]);
const docs = require(process.argv[3]);
console.log(JSON.stringify(docs.map(d => {
  try { G.validateScene(d); return null; } catch (e) { return e.message; }
})));
"""


def run_js_validate(docs: list[dict], tmp_path: Path) -> list[str | None]:
    """validateScene on each doc. The docs go in as a JavaScript literal, not JSON, so NaN and
    Infinity reach the validator as numbers, as they would from a lenient parser."""
    path = tmp_path / "docs.js"
    path.write_text(f"module.exports = {json.dumps(docs, allow_nan=True)};")
    script = tmp_path / "validate.cjs"
    script.write_text(f"(async () => {{ {VALIDATE_RUNNER} }})();")
    out = subprocess.run(
        [NODE, str(script), GEOM.as_uri(), str(path)], capture_output=True, text=True, timeout=60
    )
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_bad_heat_and_cooled_records_are_refused_alike(tmp_path):
    """One table of bad heat and cooled records through both validators: the backend's
    validate_scene and the viewer's validateScene refuse each one, naming the same field."""
    from dashboard.scene import SceneError, validate_scene

    good = _bracket_doc()
    validate_scene(good)
    names = list(BAD_HEAT_RECORDS)
    docs = [BAD_HEAT_RECORDS[n][0](json.loads(json.dumps(good))) for n in names]
    js = run_js_validate([good, *docs], tmp_path)
    assert js[0] is None, js[0]
    for name, doc, message in zip(names, docs, js[1:], strict=True):
        field = BAD_HEAT_RECORDS[name][1]
        with pytest.raises(SceneError) as err:
            validate_scene(doc)
        py_field = str(err.value).split(": ", 1)[0]
        assert py_field == field, (name, str(err.value))
        assert message is not None, f"{name}: the viewer accepted it"
        assert message.split(": ", 1)[0] == field, (name, message)


MASK_RUNNER = """
const G = await import(process.argv[2]);
const doc = JSON.parse(require("fs").readFileSync(process.argv[3], "utf8"));
const cells = name => {
  try { return Array.from(G.maskCells(doc, name)); } catch (e) { return e.message; }
};
const out = { solid: cells("solid"), void: cells("void"), layers: G.hasLayers(doc) };
console.log(JSON.stringify(out));
"""


def run_mask_js(doc: dict, tmp_path: Path) -> dict:
    path = tmp_path / "scene.json"
    path.write_text(json.dumps(doc))
    script = tmp_path / "mask.cjs"
    script.write_text(f"(async () => {{ {MASK_RUNNER} }})();")
    out = subprocess.run(
        [NODE, str(script), GEOM.as_uri(), str(path)], capture_output=True, text=True, timeout=60
    )
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_mask_cells_refuse_a_wrong_byte_count_and_skip_padding(tmp_path):
    """45 cells need 6 bytes. A short or long mask is refused (as SceneSpec.from_json refuses it)
    and reads as no layer; bits set only in the last byte's padding are no cells."""
    import base64

    shape = (5, 3, 3)
    zeros = np.zeros(shape, bool)
    doc = view_doc(SceneSpec(GridMeta(shape, 2.0, (0.0, 0.0, 0.0)), (), (), zeros, zeros))
    b64 = lambda raw: base64.b64encode(bytes(raw)).decode("ascii")  # noqa: E731
    doc["masks"]["solid"] = b64([0xFF] * 5)  # one byte short
    doc["masks"]["void"] = b64([0, 0, 0, 0, 0, 0x07])  # only the 3 padding bits of byte 5
    js = run_mask_js(doc, tmp_path)
    assert "masks.solid" in js["solid"] and "6" in js["solid"]
    assert js["void"] == [] and js["layers"]["solid"] is False and js["layers"]["void"] is False
    doc["masks"]["solid"] = b64([0] * 6 + [0xFF])  # one byte long
    doc["masks"]["void"] = b64([0, 0, 0, 0, 0, 0x08])  # cell 44, the last real one
    js = run_mask_js(doc, tmp_path)
    assert isinstance(js["solid"], str) and js["layers"]["solid"] is False
    assert js["void"] == [44] and js["layers"]["void"] is True


def test_overlapping_labels_are_left_out(tmp_path):
    """UX-14: dozens of force labels at one place became one unreadable blot. declutter keeps a
    label only when it clears every label kept before it; labels not shown stay out."""
    script = tmp_path / "d.cjs"
    boxes = [{"x": 100, "y": 100, "w": 40, "h": 16}, {"x": 110, "y": 104, "w": 40, "h": 16},
             None, {"x": 100, "y": 125, "w": 40, "h": 16}, {"x": 300, "y": 100, "w": 40, "h": 16},
             {"x": 141, "y": 100, "w": 40, "h": 16}]  # fmt: skip
    script.write_text(
        "(async () => { const G = await import(process.argv[2]);"
        f" console.log(JSON.stringify(G.declutter({json.dumps(boxes)}))); }})();"
    )
    out = subprocess.run([NODE, str(script), GEOM.as_uri()], capture_output=True, text=True,
                         timeout=60)  # fmt: skip
    assert out.returncode == 0, out.stderr
    # the 2nd overlaps the 1st; the 4th sits 25 px below (clear); the 6th touches within the pad
    assert json.loads(out.stdout) == [True, False, False, True, True, False]


def test_every_load_stands_out_from_the_stage_and_the_plates_in_both_themes(tmp_path):
    """The videos' palette stays the scene's (CASE_COLOURS); the page redraws the ones that fade
    into a theme's ground, in the same hue and never as another load's colour."""
    import colorsys

    def ratio(a, b):
        def lum(c):
            f = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in c]
            return 0.2126 * f[0] + 0.7152 * f[1] + 0.0722 * f[2]

        hi, lo = sorted((lum(a), lum(b)), reverse=True)
        return (hi + 0.05) / (lo + 0.05)

    script = tmp_path / "ink.cjs"
    script.write_text(
        "(async () => { const G = await import(process.argv[2]);"
        "const all = [...G.CASE_COLOURS, G.HEAT, G.COOLED, G.KEEP_IN, G.KEEP_OUT];"
        "console.log(JSON.stringify([false, true].map(d => all.map(c => G.onTheme(c, d))))); })();"
    )
    out = subprocess.run([NODE, str(script), GEOM.as_uri()], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    themes = json.loads(out.stdout)
    css = (GEOM.parent / "app.css").read_text()
    tokens = [re.search(rf"--{t}:\s*light-dark\((#\w{{6}}), (#\w{{6}})\)", css).groups()
              for t in ("bg", "card", "layer")]  # fmt: skip
    grounds = [
        [[int(t[k][i : i + 2], 16) / 255 for i in (1, 3, 5)] for t in tokens] for k in (0, 1)
    ]
    engine = [*CASE_COLOURS, (0.90, 0.22, 0.10), (0.10, 0.45, 0.85), KEEP_IN, KEEP_OUT]
    for name, colours, under in zip(("light", "dark"), themes, grounds, strict=True):
        for was, c in zip(engine, colours, strict=True):
            for ground in under:
                assert ratio(c, ground) >= 3, (name, was, c, round(ratio(c, ground), 2))
            turn = abs(colorsys.rgb_to_hls(*was)[0] - colorsys.rgb_to_hls(*c)[0])
            assert min(turn, 1 - turn) * 360 < 6, (name, was, c)
        loads = colours[: len(CASE_COLOURS)]
        gaps = [max(abs(a - b) for a, b in zip(p, q, strict=True))
                for i, p in enumerate(loads) for q in loads[:i]]  # fmt: skip
        assert min(gaps) > 0.12, (name, min(gaps))
