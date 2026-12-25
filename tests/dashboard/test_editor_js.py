"""The editor screen's pure functions (dashboard/web/editor-form.js, run under node) give the same
numbers as the server's form model and cost twin (dashboard/editor/form.py, cost.py, budget.py),
and the screen script (editor.js) keeps the page's rules: text only, no CDN, the preview labelled
as conditions before any computation. Skipped without node."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from dashboard.editor import cost, form
from dashboard.editor.budget import TOTAL_STOP_USD, Budget

WEB = Path(__file__).resolve().parents[2] / "dashboard" / "web"
FORM_JS = WEB / "editor-form.js"
SCENES = Path(__file__).resolve().parents[2] / "problems" / "scenes"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="needs node")
CANT_BOUNDS = [[0.0, 0.0, 0.0], [60.0, 20.0, 20.0]]

RUNNER = """
(async () => {
  const url = process.argv.at(-1), json = require("fs").readFileSync(0, "utf8");
  const F = await import(url);
  const calls = JSON.parse(json);
  const out = calls.map(([fn, args]) => {
    try { return { ok: typeof F[fn] === "function" ? F[fn](...args) : F[fn] }; }
    catch (e) { return { error: String(e && e.message || e) }; }
  });
  console.log(JSON.stringify(out));
})();
"""


def _many(calls: list[tuple[str, list]]) -> list[dict]:
    """[{ok: value} | {error: message}] of each `fn(*args)` in editor-form.js, one node run."""
    out = subprocess.run(
        [NODE, "-e", RUNNER, "--", FORM_JS.as_uri()],
        input=json.dumps(calls), capture_output=True, text=True, timeout=60,
    )  # fmt: skip
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def _js(fn: str, *args):
    (got,) = _many([(fn, list(args))])
    assert "ok" in got, got
    return got["ok"]


@needs_node
def test_form_math_matches_python():
    triples = [(100, 0, -90), (100, 45, 0), (7.5, -120, 33.3), (100, 90, 0), (100, 180, 0),
               (100, -90, 0), (1e6, 270, 45), (0.001, 33.3, -12.5), (100, 0, 90),
               (250, 360, -45)]  # fmt: skip
    got = _many([("forceFromAngles", list(t)) for t in triples])
    assert [g["ok"] for g in got] == [form.force_from_angles(*t) for t in triples]
    vectors = [[0, 0, -100], [0, 100, 0], [-100, 0, 0], [70.7, 70.7, 1e-9], [-1, -1e-12, 0],
               [3, -4, 12], [0, 0, 5], [1e6, 0, 0]]  # fmt: skip
    got = _many([("anglesFromForce", [v]) for v in vectors])
    assert [g["ok"] for g in got] == [list(form.angles_from_force(v)) for v in vectors]
    # every start force round-trips: angles back to the same components (Review Focus 1)
    for v in vectors:
        m, az, el = form.angles_from_force(v)
        assert _js("forceFromAngles", m, az, el) == form.force_from_angles(m, az, el)
    assert _js("hOptions", CANT_BOUNDS, 200_000) == [
        h for h in form.H_CHOICES if form.grid_cells(CANT_BOUNDS, h) <= 200_000
    ]


@needs_node
def test_cells_round_half_to_even_like_python():
    """25 mm at h 10 is 2.5 cells: Python's round gives 2 (half to even), Math.round 3."""
    odd = [[0, 0, 0], [25, 15, 35]]
    calls = [("cellCount", [b, h]) for b in (CANT_BOUNDS, odd) for h in form.H_CHOICES]
    got = [g["ok"] for g in _many(calls)]
    assert got == [form.grid_cells(b, h) for b in (CANT_BOUNDS, odd) for h in form.H_CHOICES]
    for cap in (1, 192, 1536, 24_000, 10**9):
        assert _js("hOptions", odd, cap) == [
            h for h in form.H_CHOICES if form.grid_cells(odd, h) <= cap
        ]
    assert _js("H_CHOICES") == list(form.H_CHOICES)
    assert _js("FACE_REGIONS") == list(form.FACE_REGIONS)
    assert _js("PLANES") == list(form.PLANES) and _js("MAX_ITER") == form.MAX_ITER
    assert _js("VF_RANGE") == list(form.VF_RANGE) and _js("MAX_SIGMA_DEG") == form.MAX_SIGMA_DEG
    assert _js("MAX_USD") == form.MAX_USD


@needs_node
def test_cost_twin_matches_the_server():
    caps = [0.037, 0.04, 0.05, 0.08, 0.0958, 0.1, 0.25]
    got = _many([("timeoutForCap", [c]) for c in caps])
    assert [g["ok"] for g in got] == [cost.timeout_for_cap(c) for c in caps]
    ts = [0, 120, 214, 540]
    got = _many([("worstCaseUsd", [t]) for t in ts])
    assert got == [{"ok": pytest.approx(cost.worst_case_usd(t), abs=1e-15)} for t in ts]
    (small,) = _many([("timeoutForCap", [0.01])])
    assert small == {"error": cost.TOO_SMALL}
    assert _js("costLine", 0.05, None).startswith("최대 비용 0.050 USD · 남은 예산 ")
    assert _js("TOTAL_STOP") == TOTAL_STOP_USD


def _snap(**kw) -> dict:
    base = {"ok": True, "errors": [], "floor_usd": 1.0, "reserved_usd": 0.0,
            "editor_cap_usd": 0.5, "editor_used_usd": 0.0, "editor_reserved_usd": 0.0,
            "remaining_total_usd": 9.0, "remaining_editor_usd": 0.5}  # fmt: skip
    return {**base, **kw}


@needs_node
def test_stop_reason_is_the_budgets_refusal():
    """The page's reason the run button is off says exactly what the server would refuse with."""
    snaps = [
        _snap(),
        _snap(ok=False, errors=["원장: 원장 파일을 찾지 못했습니다"]),
        _snap(floor_usd=9.97),
        _snap(floor_usd=9.9, reserved_usd=0.06),
        _snap(editor_used_usd=0.46),
        _snap(editor_used_usd=0.4, editor_reserved_usd=0.06),
    ]
    worst = cost.worst_case_usd(cost.timeout_for_cap(0.05))
    b = Budget.__new__(Budget)
    expected = []
    for s in snaps:
        b.snapshot = lambda s=s: s
        expected.append(b.refusal(worst, 0.05))
    got = _many([("stopReason", [s, worst, 0.05]) for s in snaps])
    assert [g["ok"] for g in got] == expected
    assert expected[0] is None and all(expected[1:])
    b.snapshot = lambda: snaps[0]
    assert _js("stopReason", snaps[0], 0.06, 0.05) == b.refusal(0.06, 0.05)


@needs_node
def test_field_errors_land_on_form_fields():
    cases = {
        "physics": "f-physics",
        "physics[0]": "f-physics",
        "loads": "f-loads",
        "loads.tip": "f-load-tip",
        "loads.tip.region": "f-load-tip-region",
        "loads.tip.force": "f-load-tip-mag",
        "loads.tip.force_N": "f-load-tip-mag",
        "loads.tip.force.magnitude_N": "f-load-tip-mag",
        "loads.tip.force.azimuth_deg": "f-load-tip-az",
        "loads.tip.force.elevation_deg": "f-load-tip-el",
        "loads.heat.power_W": "f-load-heat-power",
        "loads.tip.plane": "f-load-tip-plane",
        "delta_T_K": "f-delta",
        "supports": "f-supports",
        "supports[1]": "f-sup-1",
        "supports[0].region": "f-sup-0-region",
        "supports[0].fix": "f-sup-0-fix",
        "supports[2].cooled": "f-sup-2-cooled",
        "supports[2].temperature_K": "f-sup-2-cooled",
        "temperature_K": "f-temp",
        "roles": "f-roles",
        "roles.tip_pad": "f-role-tip_pad",
        "roles.keep_solid[0]": "f-roles",
        "roles.design": "f-roles",
        "regions.tip": "f-role-tip",
        "sigma_deg": "f-sigma",
        "cases.swing.direction.sigma_deg": "f-sigma",
        "cases.swing.direction.plane": "f-uncertainty",
        "cases": "f-loads",
        "constraint": "f-constraint",
        "constraint.volume_fraction": "f-vf",
        "overrides.volume_fraction": "f-vf",
        "constraint.mass_g": "f-mass",
        "h_mm": "f-h",
        "max_iter": "f-iter",
        "max_usd": "f-usd",
        "base_rev": "f-rev",
        "template": "f-template",
        "material.E0": "f-general",
        None: "f-general",
        "": "f-general",
    }
    got = _many([("fieldErrorTarget", [k]) for k in cases])
    assert dict(zip(cases, [g["ok"] for g in got], strict=True)) == cases


@needs_node
def test_debounce_waits_and_calls_once_with_the_last_value():
    src = FORM_JS.read_text()
    assert re.search(r"export function debounce\(fn, ms = 600\)", src)
    script = f"""
    (async () => {{
      const F = await import({json.dumps(FORM_JS.as_uri())});
      // a clock of the test's own: a busy machine must not be able to put two calls apart
      let now = 0, id = 0;
      const due = new Map();
      globalThis.setTimeout = (f, ms) => {{ due.set(++id, [now + ms, f]); return id; }};
      globalThis.clearTimeout = i => due.delete(i);
      const pass = ms => {{ now += ms; for (const [i, [at, f]] of [...due]) if (at <= now) {{ due.delete(i); f(); }} }};
      const seen = [], d = F.debounce(v => seen.push(v), 40);
      d(1); d(2); pass(39); d(3); pass(39);
      const early = seen.length;
      pass(1); pass(100);
      const c = F.debounce(v => seen.push(v), 20); c(9); c.cancel(); pass(100);
      console.log(JSON.stringify({{ early, seen }}));
    }})();
    """  # noqa: E501
    out = subprocess.run([NODE, "-e", script], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == {"early": 0, "seen": [3]}


def _all(calls: list[tuple[str, list, object]]) -> None:
    """Each `fn(*args)` gives its expected value, all in one node run."""
    got = _many([(fn, args) for fn, args, _ in calls])
    for (fn, args, want), out in zip(calls, got, strict=True):
        assert out == {"ok": want}, (fn, args)


@needs_node
def test_the_direction_picker_reads_and_writes_the_servers_angles():
    """The six axis buttons are exactly those axes for the server; the dials snap to a step and
    keep the azimuth in (-180, 180] and the elevation in [-90, 90]."""
    dirs = _js("AXIS_DIRS")
    assert set(dirs) == {"+x", "-x", "+y", "-y", "+z", "-z"}
    for axis, (az, el) in dirs.items():
        want = [0.0, 0.0, 0.0]
        want["xyz".index(axis[1])] = 1.0 if axis[0] == "+" else -1.0
        assert form.force_from_angles(1.0, az, el) == want, axis
    _all([
        *(("axisOf", angles, axis) for axis, angles in dirs.items()),
        ("axisOf", [270, 0], "-y"), ("axisOf", [37, -90], "-z"),
        ("axisOf", [45, 0], None), ("axisOf", [None, 0], None),
        ("dirText", [0, -90], "\u2212z 방향"),
        ("dirText", [45, -30], "방위 45° 고도 \u221230°"),
        ("dialAzimuth", [10, 0.4, 5], 0), ("dialAzimuth", [-10, -0.01, 5], 180),
        ("dialAzimuth", [0, -10, 5], -90), ("dialAzimuth", [10, 9, 1], 42),
        ("dialElevation", [10, 10, 5], 45), ("dialElevation", [-10, 10, 5], 45),
        ("dialElevation", [0, -10, 5], -90),
    ])  # fmt: skip


@needs_node
def test_every_change_the_server_names_has_words():
    """A change's field in the reader's words; a field this file does not know stays as sent."""
    words = {"physics": "물리", "constraint.volume_fraction": "부피 분율", "roles.tip": "tip 역할",
             "supports[0]": "지지 1", "supports[1].fix": "지지 2 고정 축", "loads.tip": "하중 tip",
             "loads.tip.force_N": "하중 tip 힘",
             "cases.swing.direction.plane": "하중 경우 swing 흔들림 평면",
             "cases.swing": "하중 경우 swing", "other": "other"}  # fmt: skip
    _all([("changeName", [field], want) for field, want in words.items()])


@needs_node
def test_undo_and_redo_walk_the_drafts_forms():
    """Undo steps through what was written, an edit after an undo drops the undone forms, and a
    form not written yet can be undone too."""
    script = """
    (async () => {
      const F = await import(process.argv[process.argv.length - 1]);
      const H = F.formHistory({ v: 1 }), out = [];
      out.push([H.canUndo({ v: 1 }), H.canUndo({ v: 2 }), H.undo(), H.redo()]);
      H.record({ v: 1 }); H.record({ v: 2 }); H.record({ v: 2 }); H.record({ v: 3 });
      out.push([H.undo(), H.undo(), H.undo(), H.canRedo({ v: 1 }), H.redo()]);
      H.record({ v: 9 });
      out.push([H.redo(), H.canRedo({ v: 9 }), H.undo()]);
      for (let i = 0; i < 300; i++) H.record({ v: 100 + i });
      let n = 0; while (H.undo()) n++;
      out.push(n === F.HISTORY_MAX - 1);
      console.log(JSON.stringify(out));
    })();
    """
    out = subprocess.run([NODE, "-e", script, "--", FORM_JS.as_uri()],
                         capture_output=True, text=True, timeout=60)  # fmt: skip
    assert out.returncode == 0, out.stderr
    v = lambda n: {"v": n}  # noqa: E731
    assert json.loads(out.stdout) == [
        [False, True, None, None],
        [v(2), v(1), None, True, v(2)],
        [None, False, v(2)],
        True,
    ]


@needs_node
def test_undo_says_in_one_sentence_what_came_back():
    def form(loads, **more):
        base = {"physics": "elasticity", "constraint": {"volume_fraction": 0.3}, "roles": {},
                "supports": [{"region": "root", "fix": ["x"], "cooled": False}], "sigma_deg": 30,
                "delta_T_K": None, "temperature_K": None}  # fmt: skip
        return {**base, "loads": loads, **more}

    def load(mag, az, plane=None):
        force = {"magnitude_N": mag, "azimuth_deg": az, "elevation_deg": 0}
        return {"region": "tip", "force": force, "power_W": None, "plane": plane}

    a, turned = form({"1": load(100, 0)}), form({"1": load(100, 90)})
    two = form({"1": load(100, 0), "tip": load(5, 0, "xy")})  # its plane brings the σ along
    free = {**a, "supports": [{"region": "root", "fix": [], "cooled": False}]}
    both = {**turned, "constraint": {"volume_fraction": 0.4}}
    cases = {
        "하중 1 방향을 +x로 되돌렸습니다.": [turned, a],
        "하중 1 방향을 +y로 다시 바꿨습니다.": [a, turned, False],
        "하중 1 크기를 100 N으로 되돌렸습니다.": [form({"1": load(250, 0)}), a],
        "하중 tip을 되살렸습니다.": [a, two],
        "하중 tip 추가를 되돌렸습니다.": [two, a],
        "지지 1 고정 축을 x로 되돌렸습니다.": [free, a],
        "부피 분율 등 2곳을 되돌렸습니다.": [both, a],
    }
    got = _many([("stepText", args) for args in cases.values()])
    assert [g["ok"] for g in got] == list(cases)


def test_one_change_is_said_once_after_the_preview_answered():
    """The steps on the way are seen, not said: tell() says the outcome through ui.js's one region.
    What still speaks by itself: a new passkey's band and what a finger holds."""
    src = (WEB / "editor.js").read_text()
    assert "aria-live" not in src and 'role: "alert"' not in src
    spoken = [line for line in src.splitlines() if 'role: "status"' in line]
    assert len(spoken) == 2 and any("ed-banner" in x for x in spoken), spoken
    assert any("ed-hold" in x for x in spoken), spoken
    css = (WEB / "css" / "editor.css").read_text()
    assert not re.search(r"[{;]\s*order:|reading-flow", css)  # the page's order is the one seen


@needs_node
def test_a_form_row_finds_its_place_in_the_view():
    """A row's place comes from the preview's node count and the force's direction; equal places
    all come back (the screen says there are several), and nothing is guessed."""
    tip = {"force": {"magnitude_N": 100, "azimuth_deg": 0, "elevation_deg": -90}}
    at = lambda c, f, n: {"centroid": c, "force": f, "nodes": n}  # noqa: E731
    down, swing = at([60, 10, 10], [0, 0, -100], 25), at([60, 10, 10], [0, 1e-15, -100], 25)
    doc = {"loads": [down, swing, at([0, 0, 0], [0, 9, 0], 25), at([1, 1, 1], [0, 0, -9], 81)]}
    four = {"loads": [at([i, 0, 0], [0, 0, -1], 7) for i in range(4)]}
    heat = {"loads": [], "heat": [{"centroid": [1, 2, 3], "nodes": 9}]}
    pads = [{"centroid": [0, 0, 0], "nodes": 84}, {"centroid": [9, 0, 0], "nodes": 84}]
    _all([
        ("loadPlaces", [tip, {"nodes": 25}, doc], [swing]),
        ("loadPlaces", [tip, {"nodes": 7}, four], four["loads"]),
        ("loadPlaces", [tip, None, doc], []), ("loadPlaces", [tip, {"nodes": 3}, doc], []),
        ("loadPlaces", [{"force": None}, {"nodes": 9}, heat], heat["heat"]),
        ("supportPlaces", [{"nodes": 168}, 1, {"supports": [], "cooled": pads}], pads),
        ("supportPlaces", [{"nodes": 168}, 2, {"supports": pads}], []),
        ("supportPlaces", [{"nodes": 84}, 2, {"supports": pads[:1]}], pads[:1]),
    ])  # fmt: skip


def _imports(path: Path) -> list[str]:
    """The module specifiers a script imports (static `from "x"` and dynamic `import("x")`)."""
    text = path.read_text()
    return re.findall(
        r"""(?:\bfrom\s*|\bimport\s*\(\s*|^\s*import\s+)["']([^"']+)["']""", text, re.M
    )


@needs_node
def test_a_cap_too_low_is_said_once_and_plainly():
    """The field and the run bar say the same words; the cost line holds no error of its own."""
    got = _many([("capError", [v]) for v in (0.05, 0.02, 0, -1, None)])
    small = cost.TOO_SMALL
    assert [g["ok"] for g in got] == [None, small, small, small, "비용 상한을 적어 주세요"]
    assert _js("costLine", 0.02, None) == "최대 비용 — · 남은 예산 —"


def _edits(f: dict):
    """Forms a reader could leave behind, each a copy of `f` with one thing changed."""
    for change in ("vf", "force", "azimuth", "physics", "region", "added", "sigma", "fix"):
        g = json.loads(json.dumps(f))
        force = next((x for x in g["loads"].values() if x["force"]), None)
        if change == "vf":
            key = next(iter(g["constraint"]))
            g["constraint"][key] = 0.41 if key == "volume_fraction" else g["constraint"][key] * 1.1
        elif change == "force" and force:
            force["force"]["magnitude_N"] = 777.0
        elif change == "azimuth" and force and not force["plane"]:  # written back as -90
            force["force"].update(azimuth_deg=270.0, elevation_deg=12.3456)
        elif change == "physics":
            g["physics"] = "conduction" if f["physics"] != "conduction" else "elasticity"
        elif change == "region":  # the server makes the region under a load solid
            next(iter(g["loads"].values()))["region"] = "face_+x"
        elif change == "added" and f["physics"] != "conduction":
            down = {"magnitude_N": 50.0, "azimuth_deg": 0.0, "elevation_deg": -90.0}
            g["loads"]["load1"] = {"region": "face_+z", "force": down, "power_W": None,
                                   "plane": None}  # fmt: skip
        elif change == "sigma" and any(x["plane"] for x in g["loads"].values()):
            g["sigma_deg"] = 17.0
        elif change == "fix" and f["physics"] != "conduction":
            g["supports"][0]["fix"] = ["x"] if g["supports"][0]["fix"] != ["x"] else ["y"]
        if g != f:
            yield change, g


@needs_node
def test_an_edit_that_arrived_is_not_offered_again():
    """The page may be closed before the server's 201: whether the edit arrived is read from the
    draft. Every sample start with every kind of edit: the form the server gives back is the same
    conditions (however it rounds, turns or drops a value), the form before the edit is not."""
    calls, what = [], []
    for path in sorted(SCENES.glob("*.yaml")):
        start = yaml.safe_load(path.read_text())
        doc, _ = form.apply_form(start, form.form_from_scene(start))  # as the editor writes it
        start = yaml.safe_load(form.dump_scene(doc, "x"))
        before = form.form_from_scene(start)
        for change, edited in _edits(before):
            try:
                doc, _ = form.apply_form(start, edited)
            except form.FormError:
                continue  # refused: it never arrives
            after = form.form_from_scene(yaml.safe_load(form.dump_scene(doc, "x")))
            calls += [("formDiff", [after, edited]), ("formDiff", [before, edited])]
            what.append((path.stem, change))
    got = [g["ok"] for g in _many(calls)]
    assert len(what) > 25 and {c for _, c in what} >= {"vf", "force", "azimuth", "physics",
                                                      "region", "added", "sigma"}  # fmt: skip
    for at, arrived, lost in zip(what, got[::2], got[1::2], strict=True):
        assert arrived == [], (at, arrived)
        assert lost, at


@needs_node
def test_a_changed_force_reads_as_the_server_writes_it():
    """forceChange is form._force_change: the kept edit and the list of changes speak alike."""
    down, slanted = [0.0, 0.0, -100.0], [106.066017178, 0.0, -106.066017178]
    pairs = [
        (down, [0.0, 0.0, -150.0]), (down, slanted), (slanted, down),
        (down, [0.0, 0.0, -100.00001]), (slanted, [106.066017179, 0.0, -106.066017178]),
        (down, [1e-7, 0.0, -100.0]), ([1e6, 0.0, 0.0], [123456.7, 3.0, -0.002]),
        ([0.0, 2e-8, 0.0], [0.0, -3e-8, 4e-8]),
    ]  # fmt: skip
    got = _many([("forceChange", list(p)) for p in pairs])
    for (a, b), g in zip(pairs, got, strict=True):
        assert " → ".join(g["ok"]) == form._force_change(a, b)


@needs_node
def test_a_kept_edit_is_offered_only_on_the_revision_it_was_made_on():
    start = yaml.safe_load((SCENES / "cantilever.yaml").read_text())
    f = form.form_from_scene(start)
    edited, later = (dict(e[1]) for e in list(_edits(f))[:2])

    def draft(rev, at):
        return {"revisions": [{"rev": i + 1} for i in range(rev)], "form": at}

    same, newer, own, gone, junk = _many([
        ("keptEdit", [{"base": 2, "form": edited, "via": None}, draft(2, f)]),
        ("keptEdit", [{"base": 2, "form": edited, "via": None}, draft(3, later)]),
        # the revision after its base is the edit's own first half, on its way as the page closed
        ("keptEdit", [{"base": 2, "form": edited, "via": later}, draft(3, later)]),
        ("keptEdit", [{"base": 2, "form": edited, "via": None}, draft(3, edited)]),
        ("keptEdit", [{"base": 2, "form": {"x": 1}}, draft(2, f)]),
    ])  # fmt: skip
    assert same["ok"]["ok"] is True and same["ok"]["form"] == edited
    assert same["ok"]["changes"] == [{"name": "부피 분율", "from": "0.3", "to": "0.41"}]
    assert newer["ok"]["ok"] is False and own["ok"]["ok"] is True
    assert gone["ok"] is None and junk["ok"] is None


def _two(change_theirs, change_ours, base=None, sent=()):
    """mergeForms over drone-like conditions, each window's change a function on a copy."""
    f = base or {
        "physics": "elasticity", "constraint": {"volume_fraction": 0.3}, "sigma_deg": 30.0,
        "delta_T_K": None, "temperature_K": None, "roles": {"root": "keep_solid", "hub": "design"},
        "supports": [{"region": "root", "fix": ["x", "y", "z"], "cooled": False}],
        "loads": {n: {"region": n, "power_W": None, "plane": "yz" if n == "tip" else None,
                      "force": {"magnitude_N": 100.0, "azimuth_deg": 0.0, "elevation_deg": -90.0}}
                  for n in ("tip", "side")},
    }  # fmt: skip
    theirs, ours = json.loads(json.dumps(f)), json.loads(json.dumps(f))
    change_theirs(theirs)
    change_ours(ours)
    return ("mergeForms", [f, theirs, ours, list(sent)]), theirs, ours


def _new(size, region="face_+z"):
    return {"region": region, "power_W": None, "plane": None,
            "force": {"magnitude_N": size, "azimuth_deg": 0.0, "elevation_deg": -90.0}}  # fmt: skip


@needs_node
def test_changes_of_two_windows_to_different_fields_both_survive():
    def vf(v):
        return lambda f: f["constraint"].update(volume_fraction=v)

    def sigma(v):
        return lambda f: f.update(sigma_deg=v)

    def force(name, **parts):
        return lambda f: f["loads"][name]["force"].update(parts)

    cases = [
        # (theirs, ours, what the one revision must hold)
        (sigma(10.0), vf(0.4),
         lambda f: f["sigma_deg"] == 10.0 and f["constraint"] == {"volume_fraction": 0.4}),
        # the size and the direction of one force are two fields
        (force("tip", magnitude_N=50.0), force("tip", azimuth_deg=90.0, elevation_deg=0.0),
         lambda f: list(f["loads"]["tip"]["force"].values()) == [50.0, 90.0, 0.0]),
        # a load one window deleted and the other never touched stays deleted
        (lambda f: f["loads"].pop("side"), vf(0.4), lambda f: list(f["loads"]) == ["tip"]),
        (vf(0.4), lambda f: f["loads"].pop("side"), lambda f: list(f["loads"]) == ["tip"]),
        # one adds a load, the other deletes one
        (lambda f: f["loads"].update(load1=_new(5.0)), lambda f: f["loads"].pop("side"),
         lambda f: list(f["loads"]) == ["tip", "load1"] and f["loads"]["load1"] == _new(5.0)),
        # the list of supports: one adds a row, the other changes the first row's axes
        (lambda f: f["supports"].append({"region": "hub", "fix": ["x"], "cooled": False}),
         lambda f: f["supports"][0].update(fix=["z"]),
         lambda f: [s["region"] + s["fix"][0] for s in f["supports"]] == ["rootz", "hubx"]),
        # both did the same
        (vf(0.4), vf(0.4), lambda f: f["constraint"] == {"volume_fraction": 0.4}),
        (lambda f: f["loads"].pop("side"), lambda f: f["loads"].pop("side"),
         lambda f: list(f["loads"]) == ["tip"]),
        (lambda f: f["roles"].update(hub="keep_out"), vf(0.4),
         lambda f: f["roles"]["hub"] == "keep_out"),
        # theirs left no load that swings, ours makes one swing: it needs its σ again
        (lambda f: (f["loads"]["tip"].update(plane=None), f.update(sigma_deg=None)),
         lambda f: f["loads"]["side"].update(plane="xz"),
         lambda f: [f["sigma_deg"], f["loads"]["tip"]["plane"], f["loads"]["side"]["plane"]]
         == [30.0, None, "xz"]),
    ]  # fmt: skip
    got = _many([_two(a, b)[0] for a, b, _ in cases])
    for i, (g, (_, _, holds)) in enumerate(zip(got, cases, strict=True)):
        assert g["ok"]["clashes"] == [] and holds(g["ok"]["form"]), (i, g)


@needs_node
def test_two_windows_on_the_same_field_are_a_clash_that_keeps_both_values():
    def vf(v):
        return lambda f: f["constraint"].update(volume_fraction=v)

    cases = [
        (vf(0.35), vf(0.4), ("constraint.volume_fraction", "부피 분율", "0.35", "0.4")),
        (lambda f: f["loads"].pop("side"),
         lambda f: f["loads"]["side"]["force"].update(magnitude_N=7.0),
         ("loads.side", "하중 side", "없음", "7 N, −z 방향 (side)")),
        (lambda f: f["loads"]["side"]["force"].update(magnitude_N=7.0),
         lambda f: f["loads"].pop("side"),
         ("loads.side", "하중 side", "7 N, −z 방향 (side)", "없음")),
        (lambda f: f["loads"].update(load1=_new(5.0)),
         lambda f: f["loads"].update(load1=_new(6.0)),
         ("loads.load1", "하중 load1", "5 N, −z 방향 (격자 면 +z)", "6 N, −z 방향 (격자 면 +z)")),
        (lambda f: f["supports"][0].update(fix=["x"]), lambda f: f["supports"][0].update(fix=["y"]),
         ("supports[0].fix", "지지 1 고정 축", "x", "y")),
    ]  # fmt: skip
    made = [_two(a, b) for a, b, _ in cases]
    got = [g["ok"] for g in _many([m[0] for m in made])]
    more = []
    for g, (_, theirs, _), (_, _, want) in zip(got, made, cases, strict=True):
        (c,) = g["clashes"]
        assert (c["key"], c["name"], c["theirs"], c["mine"]) == want
        more += [("takeTheirs", [g["form"], theirs, c["key"]])]
    taken = [g["ok"] for g in _many(more)]
    calls = []
    for form_, (_, theirs, _), g in zip(taken, made, got, strict=True):
        calls += [("formDiff", [theirs, form_]),
                  ("openClashes", [[g["clashes"][0]["key"]], theirs, form_]),
                  ("formDiff", [theirs, g["form"]])]  # fmt: skip
    end = [g["ok"] for g in _many(calls)]
    assert all(d == [] for d in end[0::3] + end[1::3]), end  # theirs taken: nothing is left
    assert all(end[2::3])  # before that, the form still holds this window's value


@needs_node
def test_a_revision_of_this_windows_own_is_no_other_windows():
    """The answer to a save was lost, the save was not: what the server then has is this window's
    earlier value, and the newer one follows it without a question."""

    def vf(v):
        return lambda f: f["constraint"].update(volume_fraction=v)

    call, theirs, _ = _two(vf(0.4), vf(0.45))
    known = (call[0], [*call[1][:3], [theirs]])
    lost, own = (g["ok"] for g in _many([call, known]))
    assert [c["theirs"] for c in lost["clashes"]] == ["0.4"]
    assert own["clashes"] == [] and own["form"]["constraint"] == {"volume_fraction": 0.45}


@needs_node
def test_what_the_server_leaves_out_is_nobodys_change():
    """Every sample start: the form as the server gives it back after another window's edit, against
    this window's form as it was typed. No edit of one field turns up as another window's clash."""
    calls, what = [], []
    for path in sorted(SCENES.glob("*.yaml")):
        start = yaml.safe_load(path.read_text())
        doc, _ = form.apply_form(start, form.form_from_scene(start))
        start = yaml.safe_load(form.dump_scene(doc, "x"))
        base = form.form_from_scene(start)
        for change, edited in _edits(base):
            try:
                doc, _ = form.apply_form(start, edited)
            except form.FormError:
                continue
            after = form.form_from_scene(yaml.safe_load(form.dump_scene(doc, "x")))
            # it was this very edit, typed here; and this window, which did nothing, takes it over
            calls += [("mergeForms", [base, after, edited]), ("mergeForms", [base, after, base])]
            what.append((path.stem, change, after))
    got = [g["ok"] for g in _many(calls)]
    assert len(what) > 25
    assert all(g["clashes"] == [] for g in got), [
        w[:2] for w, g in zip(what, got[::2], strict=False) if g["clashes"]
    ]
    left = _many(
        [
            ("formDiff", [w[2], g["form"]])
            for w, pair in zip(what, zip(got[::2], got[1::2], strict=True), strict=True)
            for g in pair
        ]
    )
    assert all(x["ok"] == [] for x in left), left


@needs_node
def test_a_kept_edit_survives_what_another_window_did_meanwhile():
    start = yaml.safe_load((SCENES / "cantilever.yaml").read_text())
    f = form.form_from_scene(start)
    vf, sigma, both = (json.loads(json.dumps(f)) for _ in range(3))
    vf["constraint"]["volume_fraction"] = both["constraint"]["volume_fraction"] = 0.41
    sigma["sigma_deg"] = both["sigma_deg"] = 10.0
    draft = {"revisions": [{"rev": 1}, {"rev": 2}], "form": sigma}
    got = _js("keptEdit", {"base": 1, "from": f, "form": vf, "via": None}, draft)
    assert got["ok"] is True and got["moved"] is True and got["form"] == both
    assert got["changes"] == [{"name": "부피 분율", "from": "0.3", "to": "0.41"}]
    moved = [{"name": "방향 σ", "from": "30°", "to": "10°"},
             {"name": "하중 load1", "from": "없음", "to": "추가"}]  # fmt: skip
    want = "다른 창에서 바꾼 조건을 가져왔습니다: 방향 σ 30° → 10°, 하중 load1 추가."
    assert _js("movedText", moved) == want


@needs_node
def test_undo_never_takes_back_another_windows_change():
    script = """
    (async () => {
      const F = await import(process.argv[process.argv.length - 1]);
      const H = F.formHistory({ a: 1, b: 1 });
      H.record({ a: 2, b: 1 }); H.record({ a: 3, b: 1 });
      H.rebase(s => ({ ...s, b: 9 }));
      const out = [H.canUndo({ a: 3, b: 9 }), H.undo(), H.undo(), H.undo(), H.redo()];
      H.rebase(() => ({ a: 0, b: 0 }));
      out.push(H.undo(), H.redo());
      console.log(JSON.stringify(out));
    })();
    """
    out = subprocess.run([NODE, "-e", script, "--", FORM_JS.as_uri()],
                         capture_output=True, text=True, timeout=60)  # fmt: skip
    assert out.returncode == 0, out.stderr
    a = lambda n: {"a": n, "b": 9}  # noqa: E731
    assert json.loads(out.stdout) == [True, a(2), a(1), None, a(2), None, None]


@needs_node
def test_kept_run_settings_are_still_settings_and_never_above_the_cap():
    keep = {"h_mm": 2.0, "max_iter": 77, "max_usd": 0.08}
    none = dict.fromkeys(keep)
    assert _js("keptRun", keep, 0.25) == keep
    assert _js("keptRun", keep, 0.05) == {**keep, "max_usd": 0.05}
    assert _js("keptRun", {**keep, "max_usd": 9}, 9)["max_usd"] == form.MAX_USD
    for junk in (None, 3, "x", {"h_mm": -1, "max_iter": 9999, "max_usd": "1"}, {"max_iter": 1.5}):
        assert _js("keptRun", junk, 0.25) == none, junk


@needs_node
def test_a_finger_moves_a_slider_only_by_its_knob_and_sideways():
    assert _js("slidesKnob", 10, 12, 3) is True
    for off, dx, dy in ((40, 12, 3), (0, 4, 0), (0, 12, 60), (0, 12, 12)):
        assert _js("slidesKnob", off, dx, dy) is False, (off, dx, dy)
    assert _js("slideValue", 30, 100, 200, 0, 60, 1) == 60
    assert _js("slideValue", 30, -10, 200, 0, 60, 1) == 27
    assert _js("slideValue", 0.3, 20, 200, 0.05, 0.6, 0.01) == 0.36
    assert _js("slideValue", 0.3, -900, 200, 0.05, 0.6, 0.01) == 0.05


@needs_node
def test_the_enrolment_page_names_the_device_in_the_hand():
    mac = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Version/19.0 Safari/605.1.15"
    pc = _js("thisDevice", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/142", 10)
    assert pc == {"windows": True, "unlock": "Windows Hello", "name": "집 Windows PC"}
    for ua, touch, name in (("(iPhone; CPU iPhone OS 19_0)", 5, "내 iPhone"), (mac, 5, "내 iPad"),
                            (mac, 0, "내 Mac"), ("(Linux; Android 16) Mobile", 5, "내 Android 폰"),
                            ("(X11; Linux x86_64)", 0, "내 기기")):  # fmt: skip
        got = _js("thisDevice", ua, touch)
        assert got["name"] == name and not got["windows"] and "Windows" not in got["unlock"], got


def test_the_preview_is_never_transparent():
    """Out of date is a line on the picture: the fields scrolling under it never show through."""
    css = (WEB / "css" / "editor.css").read_text()
    for rule in re.findall(r"([^{}]*)\{([^{}]*)\}", css):
        assert not (".ed-stage" in rule[0] and "opacity" in rule[1]), rule


def test_the_browser_history_is_left_to_the_shared_layers():
    """Back on the confirm window is its close button: ui.js's layer() opens it, and nothing in the
    editor writes the browser's history."""
    src = (WEB / "editor.js").read_text()
    assert "layer({ dialog: dlg, onclose: cfClosed })" in src and "showModal" not in src
    assert not re.search(r"\bhistory\.", src)


def test_a_kept_edit_waits_for_the_reader():
    """Leaving sends what is pending and asks nothing; a kept edit is applied by its button only."""
    src = (WEB / "editor.js").read_text()
    assert "beforeunload" not in src and "keepalive: true" in src
    assert 'addEventListener("pagehide", sendNow)' in src
    assert src.count("k.form") == 1 and 'btn("되살리기", () => { S.form = clone(k.form)' in src


def test_editor_js_uses_text_content_only():
    for name in ("editor.js", "editor-form.js"):
        text = (WEB / name).read_text()
        assert "innerHTML" not in text and "outerHTML" not in text, name
        assert "insertAdjacentHTML" not in text and "document.write" not in text, name
        assert all("http" not in spec for spec in _imports(WEB / name)), name
        assert all(spec.startswith("./") for spec in _imports(WEB / name)), name
    assert set(_imports(WEB / "editor.js")) >= {"./editor-form.js", "./viewer3d.js"}


def test_editor_screen_words():
    """The preview is labelled as conditions before any computation; the editor never says a
    design is verified, and holds no verdict words of its own (labels come from media.js)."""
    src = (WEB / "editor.js").read_text()
    assert "조건 미리보기 — 계산 전" in src and "갱신 중" in src
    assert "확인하고 실행" in src
    for state in ("idle", "updating", "ready", "error"):
        assert f'"{state}"' in src, state
    for word in ("dataset.rev", "dataset.arrow", "dataset.state"):
        assert word in src, word
    for path in WEB.glob("*"):
        if path.is_file():
            assert "검증됨" not in path.read_text(errors="replace"), path.name
    assert "FEM 확인" not in src


# ---- Task 16: the confirm window, the job list -----------------------------------------------


@needs_node
def test_the_typing_box_opens_only_at_the_bottom_of_the_window():
    """`scrollTop + clientHeight >= scrollHeight - 2` (a 2 px slack for fractional zoom)."""
    cases = [(0, 400, 1000), (598, 400, 1000), (599, 400, 1000), (600, 400, 1000),
             (0, 400, 400), (0, 400, 300), (10.4, 389.7, 402)]  # fmt: skip
    got = [g["ok"] for g in _many([("confirmUnlocked", list(c)) for c in cases])]
    assert got == [t + c >= s - 2 for t, c, s in cases] == [False, True, True, True, True, True,
                                                              True]  # fmt: skip


@needs_node
def test_typed_digits_are_the_digests_first_eight_hex_digits():
    digest = "sha256:deadbeef" + "0" * 56
    cases = [("DEADBEEF", True), ("deadbeef", True), ("DeAdBeEf", True), ("deadbee", False),
             ("deadbeef0", False), ("deadbeeg", False), (" deadbeef", False), ("", False),
             ("sha256:d", False), ("00000000", False)]  # fmt: skip
    got = [g["ok"] for g in _many([("typedOk", [t, digest]) for t, _ in cases])]
    assert got == [want for _, want in cases]
    assert _js("typedOk", "deadbeef", "deadbeef" + "0" * 56) is False  # not a sha256: digest
    assert _js("typedOk", "deadbeef", None) is False


CREDENTIAL = """
(async () => {
  const F = await import(process.argv[process.argv.length - 1]);
  const bytes = (...b) => new Uint8Array(b).buffer;
  const fake = {
    id: "AQL-_w", rawId: bytes(1, 2, 254, 255), type: "public-key",
    authenticatorAttachment: "platform",
    response: { clientDataJSON: bytes(123, 34, 125), authenticatorData: bytes(251, 255, 0),
                signature: bytes(48, 69, 2, 32, 63), userHandle: null },
    getClientExtensionResults: () => ({}),
  };
  const own = { ...fake, toJSON: () => ({ id: "own", fromBrowser: true }) };
  const opts = F.requestOptions({ challenge: "AQL-_w", rpId: "x.ts.net", timeout: 120000,
    userVerification: "required", allowCredentials: [{ id: "-_8", type: "public-key" }] });
  console.log(JSON.stringify({
    plain: F.credentialToJSON(fake), own: F.credentialToJSON(own),
    challenge: [...new Uint8Array(opts.challenge)],
    allow: [...new Uint8Array(opts.allowCredentials[0].id)],
    rest: [opts.rpId, opts.timeout, opts.userVerification, opts.allowCredentials[0].type],
  }));
})();
"""


@needs_node
def test_a_credential_goes_to_the_server_as_base64url_json():
    """`PublicKeyCredential.toJSON()` when the browser has it, else the same shape by hand:
    every buffer as unpadded base64url (the server's `webauthn` reads exactly that); and the
    server's request options back to buffers for `navigator.credentials.get`."""
    pytest.importorskip("cbor2")  # softauthn needs it
    from .softauthn import b64url

    out = subprocess.run([NODE, "-e", CREDENTIAL, "--", FORM_JS.as_uri()],
                         capture_output=True, text=True, timeout=60)  # fmt: skip
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout)
    assert got["plain"] == {
        "id": "AQL-_w", "rawId": b64url(bytes([1, 2, 254, 255])), "type": "public-key",
        "authenticatorAttachment": "platform", "clientExtensionResults": {},
        "response": {"clientDataJSON": b64url(b'{"}'), "authenticatorData": b64url(b"\xfb\xff\x00"),
                     "signature": b64url(bytes([48, 69, 2, 32, 63])), "userHandle": None},
    }  # fmt: skip
    for v in json.dumps(got["plain"]).split('"'):
        assert "=" not in v and "+" not in v and "/" not in v
    assert got["own"] == {"id": "own", "fromBrowser": True}
    assert got["challenge"] == [1, 2, 254, 255] and got["allow"] == [251, 255]
    assert got["rest"] == ["x.ts.net", 120000, "required", "public-key"]


JOB_STATUS = """
(async () => {
  const F = await import(process.argv[process.argv.length - 2]);
  const jobs = JSON.parse(process.argv[process.argv.length - 1]);
  const word = k => k === "refused" ? "0/1 거부 — 결과 아님" : `<${k}>`;
  const curve = { steps: [[0, 2.0], [41, 1.24]], j0: 2.0, last_step: 41 };
  const now = Date.parse("2026-12-22T12:01:12Z");
  const status = j => F.jobStatus(j, word, j.state === "running" ? curve : null, now);
  console.log(JSON.stringify(jobs.map(status)));
})();
"""


@needs_node
def test_a_job_row_says_its_state_first_unless_it_is_done():
    """An amount says what it is only where it is not the runner's estimate, which the list's head
    says once: 최대 비용 (worst case) and 청구 (billed) are other words.
    Running: "진행 중 — 결과 아님 · 반복 · J/J0 · 경과 · 예약". Done: the label word (media.js's,
    passed in), then the spend. Any other end (refused, the 0/1 design refused, included): its
    state text first; a checkpoint-only folder's "running" or "unknown" label is not repeated
    after it, nor a refused design's label, which is its state; its reason comes as `why`."""
    base = {"created_at": "2026-12-22T12:00:00+00:00", "reserved_usd": 0.0, "usd": None,
            "estimate": None, "label": None}  # fmt: skip
    jobs = [
        {**base, "state": "running", "state_text": "진행 중 — 결과 아님", "reserved_usd": 0.043},
        {**base, "state": "done", "state_text": "끝남", "label": "synthetic", "usd": 0.0182,
         "usd_from": "runner"},
        {**base, "state": "stopped", "state_text": "중지됨 — 결과 아님", "label": "running",
         "usd": 0.05, "estimate": True, "usd_from": "worst"},
        {**base, "state": "failed", "state_text": "실패 — 결과 아님", "label": "unconverged",
         "usd": 0.051, "usd_from": "bill"},
        {**base, "state": "queued", "state_text": "대기"},
        {**base, "state": "done", "state_text": "끝남", "label": None, "usd": 0.01},
        {**base, "state": "stopped", "state_text": "중지됨 — 결과 아님", "label": "unknown",
         "usd": 0.0499, "complete": False, "estimate": False, "usd_from": "runner"},
        {**base, "state": "budget_refused", "state_text": "시작 안 함(예산)", "usd": 0.0,
         "complete": False, "estimate": False},
        {**base, "state": "refused", "state_text": "0/1 거부 — 결과 아님",
         "label": "refused", "usd": 0.0123, "complete": True, "estimate": False},
        {**base, "state": "failed", "state_text": "실패 — 결과 아님", "label": "unknown",
         "usd": 0.0044, "complete": True, "estimate": False,
         "reason": "케이스별 종료 코드 [1] · ValueError: problem: missing keys ['h_mm']"},
        {**base, "state": "queued", "state_text": "대기",
         "reason": "앞선 작업이 끝나기를 기다립니다"},
    ]  # fmt: skip
    out = subprocess.run([NODE, "-e", JOB_STATUS, "--", FORM_JS.as_uri(), json.dumps(jobs)],
                         capture_output=True, text=True, timeout=60)  # fmt: skip
    assert out.returncode == 0, out.stderr
    running, done, stopped, failed, queued, bare, cut, refused, cut_refused, crashed, waiting = (
        json.loads(out.stdout)
    )
    assert running == {"active": True, "parts": ["진행 중 — 결과 아님", "반복 41", "J/J0 0.620",
                                                  "경과 1분 12초", "예약 0.043 USD"]}  # fmt: skip
    assert done == {"active": False, "parts": ["<synthetic>", "0.018 USD"]}
    assert stopped == {
        "active": False,
        "parts": ["중지됨 — 결과 아님", "0.050 USD (최대 비용)"],
    }
    assert failed == {"active": False, "parts": ["실패 — 결과 아님", "<unconverged>",
                                                 "0.051 USD (청구)"]}  # fmt: skip
    assert queued == {"active": False, "parts": ["대기"]}
    assert bare == {"active": False, "parts": ["<unknown>", "0.010 USD"]}
    # an ended job's state text already says it is no result: no 미상 after it
    assert cut == {
        "active": False,
        "parts": ["중지됨 — 결과 아님", "0.050 USD (일부만 기록됨)"],
    }
    assert refused == {"active": False, "parts": ["시작 안 함(예산)", "0.000 USD"]}
    # a run whose 0/1 design was refused: its state text first, as every other non-result end
    assert cut_refused == {
        "active": False,
        "parts": ["0/1 거부 — 결과 아님", "0.012 USD"],
    }
    # a queued job's reason, too, is the one text line (no tooltip repeats it)
    assert waiting == {"active": False, "parts": ["대기"], "why": "앞선 작업이 끝나기를 기다립니다"}
    # a failed job says why as text (a phone has no hover for the tooltip)
    assert crashed == {
        "active": False,
        "parts": ["실패 — 결과 아님", "0.004 USD"],
        "why": "케이스별 종료 코드 [1] · ValueError: problem: missing keys ['h_mm']",
    }
    assert _js("spentHead", jobs) == "비용은 추정" and _js("spentHead", jobs[2:4]) == ""
    assert _many([("elapsedText", [s]) for s in (0, 59.6, 72, 3600, 3725)]) == [
        {"ok": "0초"},
        {"ok": "59초"},
        {"ok": "1분 12초"},
        {"ok": "1시간"},
        {"ok": "1시간 2분"},
    ]


@needs_node
@pytest.mark.parametrize("state", ["stopped", "failed", "done"])
def test_a_job_without_a_design_is_captioned_as_its_last_frame(state):
    """A job that ended without a design.stl stays on its last density frame: the caption says so
    and that it is no result, after each poll and after each move of the threshold. The view once
    named a "design.stl" that does not exist."""
    src = (WEB / "editor.js").read_text()
    view = re.search(
        r"^function viewHead\(.*?^function stopLiveView\(\) \{.*?^\}", src, re.M | re.S
    )
    follow = re.search(r"^function followShownJob\(\) \{.*?^\}", src, re.M | re.S)
    js = f"""(async () => {{
      const [F, R] = await Promise.all(process.argv.slice(-2).map(u => import(u)));
      const els = {{}}, $ = id => els[id] ??= {{ value: "0.5" }};
      const LIVE_FRAME_MS = 500, LIVE_LABEL = "live", PREVIEW_LABEL = "pre", PREVIEW_FOOT = "pre";
      const labelWord = l => l, labelTip = l => l, fileUrl = f => f && f.url, shown = [];
      const job = {{ id: "0012", state: "running", state_text: "", files: {{}} }};
      const viewer = {{ setThreshold() {{}}, message() {{}} }};
      const S = {{ jobs: [job], job: {{ id: "0012", token: 1, mode: "live" }}, viewer,
                  root: {{ dataset: {{ mode: "live" }} }} }};
      const showJob = id => shown.push(id);
      {view.group(0)}
      {follow.group(0)}
      const out = [], see = () => out.push([$("ed-view-foot").textContent, $("ed-thr-box").hidden]);
      viewHead(job, "live"); see();
      job.state = "{state}";
      followShownJob(); see();
      followShownJob(); see();  // the next poll
      $("ed-thr").value = "0.3"; setThreshold(); see();
      followShownJob(); see();
      job.files = {{ "design.stl": {{ url: "/files/a" }} }};  // written a moment later
      followShownJob();
      viewHead(job, "result"); see();
      console.log(JSON.stringify([out, shown]));
    }})();"""
    out = subprocess.run([NODE, "-e", js, "--", FORM_JS.as_uri(), (WEB / "editor-run.js").as_uri()],
                         capture_output=True, text=True, timeout=60)  # fmt: skip
    assert out.returncode == 0, out.stderr
    (live, *last, result), shown = json.loads(out.stdout)
    cells = "밀도 {} 이상인 셀의 겉면만 그립니다."
    said = "최적화의 마지막 프레임이며 결과가 아닙니다. " + cells
    assert live == [f"실시간 (0.5초마다 확인) · {cells.format('0.50')} "
                    "최적화 중인 모양이며 결과가 아닙니다.", False]  # fmt: skip
    assert last == [[said.format(t), False] for t in ("0.50", "0.50", "0.30", "0.30")]
    assert shown == ["0012"] and result == ["작업 #12의 design.stl과 조건입니다.", True]


def test_the_confirm_window_and_job_list_keep_the_pages_rules():
    """The window blocks pasting and dropping the digits, the page says an editor run is no
    research evidence, and the hooks the browser tests read are there; label words stay in
    media.js (the editor has none of its own)."""
    src = (WEB / "editor.js").read_text()
    html = (WEB / "index.html").read_text()
    assert re.search(r'<dialog id="confirm"[^>]*data-unlocked="false"', html)
    for word in ('"paste"', '"drop"', "preventDefault", "편집기 실행은 연구 판정의 근거가 아닙니다",
                 "dataset.unlocked", "dataset.state", "dataset.label", "/api/editor/jobs",
                 "/challenge", "/cancel", "/api/editor/passkey", "loadLive", ".load(",
                 "navigator.credentials.get", "credentialToJSON", "/api/live/steps"):  # fmt: skip
        assert word in src, word
    for word in ("FEM 확인", "SYNTHETIC", "미수렴", "미상"):
        assert word not in src and word not in (WEB / "editor-form.js").read_text(), word
    assert "window.trabecVer" in (WEB / "media.js").read_text()


@needs_node
def test_a_stop_or_cancel_note_is_the_servers_answer():
    """A queued job that started before [취소] reached the server was stopped, not cancelled: the
    note follows the job the server returned."""
    jobs = [{"state": "cancelled", "state_text": "취소됨", "stopping": False},
            {"state": "running", "state_text": "진행 중 — 결과 아님", "stopping": True},
            {"state": "done", "state_text": "끝남", "stopping": False}]  # fmt: skip
    got = [g["ok"] for g in _many([("cancelNote", [j]) for j in jobs])]
    assert got == [
        "취소했습니다.",
        "중지를 요청했습니다. 30초 안에 멈추지 않으면 강제로 끝냅니다.",
        "지금 상태: 끝남",
    ]


# ---- Task 18: the enrolment page -------------------------------------------------------------

REGISTRATION = """
(async () => {
  const [url, json] = process.argv.slice(-2);
  const F = await import(url);
  const { cred, options } = JSON.parse(json);
  const buf = s => F.fromB64url(s);
  // a browser's PublicKeyCredential from create(), without toJSON (older engines)
  const fake = { id: cred.id, rawId: buf(cred.rawId), type: cred.type,
    authenticatorAttachment: "platform",
    response: { clientDataJSON: buf(cred.response.clientDataJSON),
                attestationObject: buf(cred.response.attestationObject),
                getTransports: () => ["internal", "hybrid"] },
    getClientExtensionResults: () => ({ credProps: { rk: true } }) };
  const o = F.creationOptions(options);
  console.log(JSON.stringify({
    json: F.credentialToJSON(fake),
    challenge: F.b64url(o.challenge), user: F.b64url(o.user.id), name: o.user.name,
    exclude: o.excludeCredentials.map(c => [F.b64url(c.id), c.type]),
    rest: [o.rp.id, o.timeout, o.authenticatorSelection.userVerification, o.attestation],
  }));
})();
"""


@needs_node
def test_a_registration_goes_to_the_server_as_base64url_json():
    """The enrolment page's half of the WebAuthn JSON: the server's creation options back to
    buffers for navigator.credentials.create (challenge, user id, every excluded id), and a
    registration without toJSON() written by hand in the shape the server's `webauthn` verifies."""
    pytest.importorskip("webauthn")
    pytest.importorskip("cbor2")  # softauthn
    from dashboard.editor.passkey import registration_options, verify_registration

    from .softauthn import SoftAuthenticator

    rp, origin = "host.tail1234.ts.net", "https://host.tail1234.ts.net:8443"
    options, challenge = registration_options(rp, "owner@github", exclude=["AQL-_w", "-_8"])
    cred = SoftAuthenticator(rp, origin).register(options)
    out = subprocess.run(
        [NODE, "-e", REGISTRATION, "--", FORM_JS.as_uri(),
         json.dumps({"cred": cred, "options": options})],
        capture_output=True, text=True, timeout=60,
    )  # fmt: skip
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout)
    j = got["json"]
    assert j["response"]["transports"] == ["internal", "hybrid"]
    assert j["authenticatorAttachment"] == "platform"
    assert j["clientExtensionResults"] == {"credProps": {"rk": True}}
    for k in ("id", "rawId", "type"):
        assert j[k] == cred[k], k
    for k in ("clientDataJSON", "attestationObject"):
        assert j["response"][k] == cred["response"][k], k
    for v in json.dumps(j).split('"'):
        assert "=" not in v and "+" not in v and "/" not in v
    assert verify_registration(j, challenge, rp, origin)["id"] == cred["id"]
    assert got["challenge"] == options["challenge"] and got["user"] == options["user"]["id"]
    assert got["name"] == "owner@github"
    assert got["exclude"] == [["AQL-_w", "public-key"], ["-_8", "public-key"]]
    assert got["rest"] == [rp, 120000, "required", "none"]


@needs_node
def test_an_enrolment_code_is_read_as_the_server_reads_it():
    """`enrollCode` normalises as passkey._normal does (case, dashes and spaces ignored) and
    takes only CODE_LEN characters of CODE_ALPHABET, shown as XXXX-XXXX; anything else is null,
    so the page says so before sending."""
    pytest.importorskip("webauthn")
    from dashboard.editor.passkey import CODE_ALPHABET, CODE_LEN, _normal

    ok = ["ABCD-EFGH", "abcd-efgh", " ABCD EFGH ", "ABCDEFGH", "2345-6789", "abcd - efgh"]
    bad = ["ABCD-EFG", "ABCD-EFGHJ", "ABCD-EFG1", "ABCD-EFGO", "ABCD-EFGI", "ABCD_EFGH", "",
           "가나다라"]  # fmt: skip
    got = _many([("enrollCode", [t]) for t in ok + bad] + [("CODE_ALPHABET", [])])
    want = [f"{_normal(t)[:4]}-{_normal(t)[4:]}" for t in ok] + [None] * len(bad)
    assert [g["ok"] for g in got[:-1]] == want
    assert got[-1]["ok"] == CODE_ALPHABET and CODE_LEN == 8


@needs_node
def test_a_request_never_rejects_and_a_refusal_is_korean():
    """The editor and the enrolment page share one request helper: a network failure answers
    {status 0, offline}, a refusal shows the server's Korean `error`, else the HTTP status."""
    src = """
    (async () => {
      const F = await import(process.argv[process.argv.length - 1]);
      globalThis.fetch = async () => { throw new TypeError("Failed to fetch"); };
      const off = await F.postJson("/api/editor/passkey/enroll/begin", {});
      console.log(JSON.stringify({ off, offText: F.refusal(off),
        again: F.refusal(off, F.everyText(F.RETRY_MS)),
        refused: F.refusal({ status: 403, body: { error: "등록 코드가 맞지 않습니다" } }),
        bare: F.refusal({ status: 502, body: null }) }));
    })();
    """
    out = subprocess.run([NODE, "-e", src, "--", FORM_JS.as_uri()], capture_output=True,
                         text=True, timeout=60)  # fmt: skip
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout)
    off = {"status": 0, "ok": False, "body": None, "offline": True, "why": "silent"}
    assert {k: got["off"][k] for k in off} == off
    # who asks again, and when: the page after its interval, or the reader
    assert got["offText"] == "서버가 응답하지 않습니다. 연결을 확인하고 다시 눌러 주세요."
    assert got["again"] == "서버가 응답하지 않습니다. 3초마다 다시 시도합니다."
    assert got["refused"] == "등록 코드가 맞지 않습니다"
    assert got["bare"] == "서버가 오류로 답했습니다(HTTP 502)."


def test_the_enrolment_page_keeps_the_pages_rules():
    """enroll.js: text only, only local imports (the WebAuthn helpers from editor-form.js, no
    second copy), the steps' words; enroll.html loads no remote script."""
    js = (WEB / "enroll.js").read_text()
    for word in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert word not in js, word
    assert _imports(WEB / "enroll.js") == ["./editor-form.js"]
    for fn in ("b64url", "fromB64url", "credentialToJSON", "requestOptions", "creationOptions",
               "request", "refusal"):  # fmt: skip
        assert not re.search(rf"\bfunction {fn}\b|\b{fn} = ", js), fn
    for words in ("등록된 패스키로 먼저 확인", "Windows Hello로 등록", "등록된 기기",
                  "python -m dashboard enroll"):  # fmt: skip
        assert words in js + (WEB / "enroll.html").read_text(), words
    html = (WEB / "enroll.html").read_text()
    assert re.findall(r"""\bsrc\s*=\s*["'](?:https?:)?//""", html) == []
    assert '<script type="module" src="/enroll.js">' in html


# ---- read-only blocks (spec 2026-12-22 scene features, D8) ------------------------------------

LOCKED_SCRIPT = """
(async () => {
  const F = await import(process.argv[process.argv.length - 2]);
  const locked = JSON.parse(process.argv[process.argv.length - 1]);
  // a stand-in for editor.js's h(): the tree it was asked to build
  const h = (tag, props, ...kids) => ({ tag, props: props || {}, kids: kids.flat(Infinity) });
  const tags = [], texts = [];
  const walk = n => {
    if (n == null || n === false) return;
    if (typeof n !== "object") { texts.push(String(n)); return; }
    tags.push(n.tag); n.kids.forEach(walk);
  };
  const tree = F.lockedSection(h, locked);
  walk(tree);
  const none = F.lockedSection(h, []);
  const preview = { twist: { kind: "moment", region: null, nodes: 81, parts: ["tip"] },
                    tip: { kind: "force", region: "tip", nodes: 25 } };
  const lines = Object.entries(preview).map(([n, l]) => F.previewLoadText(n, l));
  console.log(JSON.stringify({ id: tree && tree.props.id, tags, texts, none, lines,
    kinds: ["force", "power", "uniform", "moment"].map(F.loadKindName) }));
})();
"""


@needs_node
def test_read_only_conditions_are_drawn_as_text_only():
    from tests.dashboard.test_editor_form import LOCKED

    locked = form.locked_conditions(LOCKED)
    out = subprocess.run(
        [NODE, "-e", LOCKED_SCRIPT, "--", FORM_JS.as_uri(), json.dumps(locked)],
        capture_output=True, text=True, timeout=60,
    )  # fmt: skip
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout)
    assert got["id"] == "f-locked" and got["none"] is None
    assert not {"input", "select", "textarea", "button"} & set(got["tags"])  # no input, only text
    for x in locked:
        assert x["text"] in got["texts"]
    assert "여기서 바꿀 수 없는 조건" in got["texts"]
    # the preview's couple is named as one; other kinds keep the summary's old wording
    assert got["lines"] == ["twist 짝힘 81", "tip 25"]
    assert got["kinds"] == ["힘", "열원", "균일 온도 차", "짝힘"]


def test_the_screen_shows_the_read_only_list():
    src = (WEB / "editor.js").read_text()
    assert "F.lockedSection(h, S.locked)" in src and "d.locked" in src
    assert "F.previewLoadText(" in src


@needs_node
def test_a_new_load_never_takes_a_couples_name():
    """T7 parked Minor: a couple has no form row, so its name is not in the form's loads, but the
    server refuses a form load of that name: the next free name skips it."""
    locked = [{"field": "loads.load1", "text": "짝힘"}, {"field": "supports[0]", "text": "x"}]
    assert _js("newLoadName", {"tip": {}}, {"tip": {}}, locked) == "load2"
    assert _js("newLoadName", {"load1": {}}, {}, []) == "load2"
    assert _js("newLoadName", {}, {"load1": {}, "load2": {}}, None) == "load3"
    assert _js("newLoadName", {}, {}, []) == "load1"


SPACED_PARTICLE = re.compile(
    r"[A-Za-z0-9_})\]σ`/>'] "
    r"(?:을|를|이|가|은|는|의|에|에서|로|으로|와|과|도|이어야|이\(가\))(?=[ .,:)\"`<]|$)"
)


def test_editor_copy_attaches_particles_and_avoids_translationese():
    """UX-16: Korean particles attach to the word before them ("digest의", never "digest 의"),
    and the editor says 최대 비용 / 비용 상한, not the translationese 최악 비용 / 작업 상한 /
    사례 반환 코드. Comments are code, not copy, and are skipped."""
    files = ["editor.js", "editor-form.js", "viewer3d.js", "index.html", "enroll.js", "enroll.html"]
    py = Path(__file__).resolve().parents[2] / "dashboard" / "editor"
    paths = [WEB / f for f in files] + sorted(py.glob("*.py"))
    for path in paths:
        for n, line in enumerate(path.read_text().splitlines(), 1):
            code = line.strip()
            if code.startswith(("//", "#", "*", "<!--")) or '"""' in code:
                continue
            assert not SPACED_PARTICLE.search(line), f"{path.name}:{n}: {code}"
            for word in ("최악 비용", "작업 상한", "사례 반환"):
                assert word not in line, f"{path.name}:{n}: {word}"


@needs_node
def test_an_engine_refusal_reads_korean_then_the_engines_words():
    """The preview's Korean line first, the engine's English on a second line."""
    got = _many([
        ("previewErrorText", [{"message": "엔진이 이 조건을 받아들이지 않았습니다.",
                               "detail": "direction must lie in the swing plane"}]),
        ("previewErrorText", [{"message": "미리보기가 60초 안에 끝나지 않았습니다",
                               "detail": None}]),
        ("previewErrorText", [{}]),
        ("previewErrorText", [None]),
    ])  # fmt: skip
    assert [g["ok"] for g in got] == [
        "엔진이 이 조건을 받아들이지 않았습니다.\ndirection must lie in the swing plane",
        "미리보기가 60초 안에 끝나지 않았습니다",
        "미리보기가 실패했습니다.",
        "미리보기가 실패했습니다.",
    ]
