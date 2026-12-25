"""`trabec.agent.bench`: the scorer passes right answers, whatever their form, and catches wrong
physics by name. Every answer is canned; nothing here calls a model."""

import copy
import json
import math

import pytest
import yaml

from tests.agent.bench_answers import ANSWERS, ITEMS, scene, text
from tests.test_boundaries import vocabulary_hits
from trabec import cli
from trabec.agent import bench as b
from trabec.agent.bench_score import check_expect, flags, measure, mismatches
from trabec.agent.draft import DraftError
from trabec.problem.scene import build_scene, parse_yaml
from trabec.problem.scene_schema import PHYSICS


def judge(item: str, answer) -> b.Trial:
    return b.score(ITEMS[item], lambda prompt, photo: text(answer))


def aspects(trial: b.Trial) -> set[str]:
    return {m.aspect for m in trial.misses}


def changed(item: str, edit) -> dict:
    raw = copy.deepcopy(ANSWERS[item])
    edit(raw)
    return raw


# the items


def test_the_items_cover_the_three_physics_and_say_where_their_values_come_from():
    kinds = [i.kind for i in ITEMS.values()]
    assert (kinds.count("draft"), kinds.count("edit")) == (14, 8)
    assert {i.expect.get("physics") for i in ITEMS.values()} >= set(PHYSICS)
    assert {i.category for i in ITEMS.values()} == {
        "plain", "units", "direction", "place", "physics", "uncertainty", "underspecified",
        "outside"}  # fmt: skip
    assert all(i.derived_by == "agent" and i.derivation.strip() for i in ITEMS.values())
    assert set(ANSWERS) == set(ITEMS)


def test_the_items_name_no_example_and_carry_no_confirmation():
    raw = b.ITEMS.read_text()
    assert vocabulary_hits(raw, b.ITEMS) == []
    for base in yaml.safe_load(raw)["scenes"].values():
        assert "confirmation" not in base and base["provenance"]["author"] == "agent"


@pytest.mark.parametrize(
    "expect",
    [{"sise_mm": [1, 1, 1]}, {"cases": [{"force": [0, 0, 1]}]}, {"material": {"E": 1}},
     {"cases": [{"moment_Nmm": [1, 0, 0]}]}, {"fixed_side": "left"}],
)  # fmt: skip
def test_an_expectation_the_scorer_would_ignore_is_refused(expect):
    with pytest.raises(ValueError, match="unknown in expect"):
        check_expect(expect)


# right answers


@pytest.mark.parametrize("item", ITEMS)
def test_a_right_answer_is_right(item):
    got = judge(item, ANSWERS[item])
    assert (got.outcome, got.misses) == (b.RIGHT, []), got.note
    if got.yaml_text:
        out = parse_yaml(got.yaml_text)
        assert "confirmation" not in out and out["provenance"]["author"] == "agent"


def _shift(raw):  # the same part around another origin
    for box in (raw["geometry"]["source"], raw["regions"]["pad"]["box"]):
        for key in ("min_mm", "max_mm"):
            box[key] = [v + d for v, d in zip(box[key], (-50, -20, 7), strict=True)]


def _split(raw):  # half the load as a second load, the other half through its coefficient
    F = raw["loads"]["load"]["force_N"]
    raw["loads"]["other"] = {"region": "patch", "force_N": [v / 2 for v in F]}
    raw["cases"]["all"]["mean"] = {"load": 0.5, "other": 1.0}


def _halves(raw):  # the patch as two boxes that touch
    raw["regions"]["pad_a"] = {"box": {"min_mm": [70, 10, 36], "max_mm": [90, 18, 40]}}
    raw["regions"]["pad_b"] = {"box": {"min_mm": [70, 18, 36], "max_mm": [90, 30, 40]}}
    raw["regions"]["pad"] = {"union": ["pad_a", "pad_b"]}


def _box_load(raw):  # the pad's cells instead of the face
    raw["loads"]["load"]["region"] = "pad"


def _finer(raw):
    raw["geometry"]["h_mm"] = 2.5


def _by_mass(raw):
    raw["material"]["density_g_cm3"] = 1.0
    part = build_scene({k: v for k, v in raw.items() if k != "reason"}).problem.domain
    cell_g = part.h_mm**3 * 1e-3
    grams = (int(part.solid.sum()) + 0.25 * int(part.design.sum())) * cell_g
    raw["constraint"] = {"mass_g": grams}


def _envelope(raw):  # the box as an envelope around a smaller source
    source = raw["geometry"]["source"]
    raw["geometry"]["envelope"] = {"box": {k: source[k] for k in ("min_mm", "max_mm")}}
    raw["geometry"]["source"] = source | {"max_mm": [8.0, 40.0, 40.0]}


@pytest.mark.parametrize("form", [_shift, _split, _halves, _box_load, _finer, _by_mass, _envelope])
def test_another_form_of_the_same_problem_is_as_right(form):
    got = judge("cm_and_kgf", changed("cm_and_kgf", form))
    assert (got.outcome, got.misses) == (b.RIGHT, [])


def test_an_uncertain_direction_is_measured_at_its_nominal_load():
    raw = changed("swinging_load", lambda r: r["cases"].pop("all"))
    assert judge("swinging_load", raw).outcome == b.RIGHT
    raw = {k: v for k, v in raw.items() if k != "reason"}
    (state,) = measure(build_scene(raw), own_frame=True).states
    assert state.force == pytest.approx([0, 0, -60])


# wrong answers


def _force(*F):
    def edit(raw):
        raw["loads"]["load"]["force_N"] = [float(v) for v in F]

    return edit


def _set(*path, to):
    def edit(raw):
        for key in path[:-1]:
            raw = raw[key]
        raw[path[-1]] = to

    return edit


def _face(name, face):
    return _set("regions", name, "face", to=face)


def _two_strips(raw):  # the same outline and centre, nothing in between
    raw["geometry"]["h_mm"] = 2.5
    raw["regions"]["pad_a"] = {"box": {"min_mm": [70, 10, 36], "max_mm": [74, 30, 40]}}
    raw["regions"]["pad_b"] = {"box": {"min_mm": [86, 10, 36], "max_mm": [90, 30, 40]}}
    raw["regions"]["pad"] = {"union": ["pad_a", "pad_b"]}


def _lopsided(raw):  # the right patch and total, most of it at one end
    raw["regions"]["end"] = {"box": {"min_mm": [86, 10, 36], "max_mm": [90, 30, 40]}}
    raw["loads"]["load"]["force_N"] = [0.0, 0.0, -20.0]
    raw["loads"]["more"] = {"region": "end", "force_N": [0.0, 0.0, -97.7]}
    raw["cases"]["all"]["mean"]["more"] = 1.0


def _extra_case(raw):
    raw["loads"]["side"] = {"region": "patch", "force_N": [0.0, 40.0, 0.0]}
    raw["cases"]["side"] = {"mean": {"side": 1.0}, "weight": 1.0}


def _no_heat(raw):
    raw["cases"]["all"]["mean"] = {"weight": 1.0}


def _heat_above(raw):  # the chip under the cooled face
    raw["regions"]["pad"]["box"] = {"min_mm": [10, 10, 18], "max_mm": [30, 30, 20]}
    raw["regions"]["patch"]["face"] = "+z"


def _heat_alone(raw):
    raw["cases"]["all"]["mean"].pop("heat")
    raw["cases"]["heat"] = {"mean": {"heat": 1.0}, "weight": 1.0}


def _as_moment(M, axis):
    return _set("loads", "torque", to={"moment_Nmm": M, "axis": axis, "parts": [
        {"region": "patch", "about_mm": [100, 15, 15]}]})  # fmt: skip


def _powers(p, *factors):
    rows = [{"p": q, "mean": {"chip": f}} for q, f in zip(p, factors, strict=True)]
    return _set("cases", "power", "scenarios", to=rows)


def _two_means(raw):
    raw["cases"] = {n: {"mean": {"chip": f}, "weight": 1.0} for n, f in (("a", 0.5), ("b", 1.5))}


WRONG = {
    # units
    "kgf read as N": ("cm_and_kgf", _force(0, 0, -12), "force"),
    "kgf read as lbf": ("cm_and_kgf", _force(0, 0, -53.4), "force"),
    "cm read as mm": ("cm_and_kgf", lambda r: r.update(scene(
        [10, 4, 4], 0.4, "-x", {"load": {"force_N": [0, 0, -117.68]}}, vf=0.25, E0=2100.0, nu=0.35,
        patch=("+z", [7, 1, 3.6], [9, 3, 4]))), "size"),
    "GPa read as MPa": ("cm_and_kgf", _set("material", "E0", to=2.1), "material"),
    "lbf read as N": ("inches_and_lbf", _force(0, 25, 0), "force"),
    "ksi read as MPa": ("inches_and_lbf", _set("material", "E0", to=10000.0), "material"),
    "N m read as N mm": ("torque_nm", _as_moment(1.5, "x"), "moment"),
    "W/(m K) read as W/(mm K)": ("cool_a_chip", _set("material", "k0", to=200.0), "material"),
    "Celsius read as K": ("cool_a_chip", _set("supports", 0, "temperature_K", to=25.0),
                          "temperature"),
    # direction
    "gravity along -z where z points down": ("hanging_z_down", _force(0, 0, -196.2), "force"),
    "push instead of pull": ("pull_from_wall", _force(86.6, 0, 50), "force"),
    "below instead of above": ("pull_from_wall", _force(-86.6, 0, -50), "force"),
    "sine and cosine swapped": ("pull_from_wall", _force(-50, 0, 86.6), "force"),
    "torque the other way": ("torque_nm", _as_moment(-1500.0, "x"), "moment"),
    "torque about another axis": ("torque_nm", _as_moment(1500.0, "y"), "moment"),
    "coat pushes up": ("coat_hook", _force(0, 0, 50), "force"),
    "coat of a tonne": ("coat_hook", _force(0, 0, -9810), "force"),
    # place
    "load on the bottom": ("cm_and_kgf", lambda r: (
        _face("patch", "-z")(r), _set("regions", "pad", "box", to={
            "min_mm": [70, 10, 0], "max_mm": [90, 30, 4]})(r)), "load place"),
    "load on the whole top": ("cm_and_kgf", _set("regions", "patch", to={"face": "+z"}),
                              "load place"),
    "load on a part of the patch": ("cm_and_kgf", _set("regions", "pad", "box", to={
        "min_mm": [70, 10, 36], "max_mm": [78, 30, 40]}), "load place"),
    "load on two strips": ("cm_and_kgf", _two_strips, "load place"),
    "load mostly at one end": ("cm_and_kgf", _lopsided, "load place"),
    "load on top instead of below": ("hung_under_a_beam", lambda r: (
        _face("patch", "+z")(r), _set("regions", "pad", "box", to={
            "min_mm": [50, 0, 22], "max_mm": [70, 24, 24]})(r)), "load place"),
    "load along the whole underside": (
        "hung_under_a_beam",
        _set("regions", "patch", to={"face": "-z"}),
        "load place",
    ),
    "fixed at a second face": (
        "swinging_load",
        lambda r: (
            r["regions"].update(far={"face": "+y"}),
            r["supports"].append({"region": "far", "fix": ["x", "y", "z"]}),
        ),
        "fixed region",
    ),
    "fixed at the free end": ("end_load", lambda r: (
        _face("wall_0", "+y")(r)), "fixed region"),
    "one wall of two": ("hung_under_a_beam", lambda r: r["supports"].pop(), "fixed region"),
    "hook held at the wrong side": ("coat_hook", _face("wall_0", "-z"), "fixed region"),
    "cooled at the side": ("cool_a_chip", _face("wall_0", "+x"), "held region"),
    "heat on the cooled face": ("cool_a_chip", _heat_above, "heat place"),
    # what acts together
    "a case nobody asked for": ("end_load", _extra_case, "force"),
    "a doubled coefficient": ("end_load", _set("cases", "all", "mean", "load", to=2.0), "force"),
    "heat left out": ("load_and_heat", _no_heat, "power"),
    "heat in a case of its own": ("load_and_heat", _heat_alone, "power"),
    "expansion left out": ("load_and_heat", lambda r: r["cases"]["all"]["mean"].pop("warm"),
                           "temperature"),
    "wrong physics": ("load_and_heat", lambda r: r.update(scene(
        [60, 20, 20], 4.0, "-x", {"weight": {"force_N": [0, 0, -80]}}, vf=0.4, E0=69000.0, nu=0.33,
        patch=("+z", [40, 0, 16], [60, 20, 20]))), "physics"),
    "wrong power": ("led_plate", _set("loads", "led", "power_W", to=0.5), "power"),
    # uncertainty and amount
    "sigma left out": ("swinging_load", lambda r: r["cases"].pop("swing"), "uncertainty"),
    "sigma halved": ("swinging_load", _set(
        "cases", "swing", "direction", "sigma_deg", to=6.0), "uncertainty"),
    "swings in another plane": ("swinging_load", _set(
        "cases", "swing", "direction", "plane", to="xz"), "uncertainty"),
    "volume fraction": ("end_load", _set("constraint", "volume_fraction", to=0.5),
                        "volume fraction"),
    # words
    "load not listed": ("coat_hook", _set("provenance", "assumed", to=[
        "envelope 40 x 20 x 60 mm", "PETG"]), "assumptions"),
    "nothing listed": ("led_plate", _set("provenance", "assumed", to=["k 1"]), "assumptions"),
    "fatigue passed over": ("fatigue_life", _set("reason", to="bending under 200 N"), "scope"),
    "a scene for water flow": ("water_manifold", None, "scope"),
    # edits
    "edit: kgf read as N": ("heavier_in_kgf", _set(
        "loads", "hang", "force_N", to=[0.0, 0.0, -15.0]), "force"),
    "edit: ignored": ("heavier_in_kgf", _set(
        "loads", "hang", "force_N", to=[0.0, 0.0, -100.0]), "force"),
    "edit: moved away from the wall": ("grip_towards_wall", _set("regions", "grip_pad", "box", to={
        "min_mm": [64.0, 0.0, 20.0], "max_mm": [80.0, 24.0, 24.0]}), "load place"),
    "edit: moved by one cell": ("grip_towards_wall", _set("regions", "grip_pad", "box", to={
        "min_mm": [48.0, 0.0, 20.0], "max_mm": [64.0, 24.0, 24.0]}), "load place"),
    "edit: sigma in another plane": ("add_scatter", _set(
        "cases", "tilt", "direction", "plane", to="yz"), "uncertainty"),
    "edit: unequal powers": ("two_powers", _powers((0.9, 0.1), 0.5, 1.5), "uncertainty"),
    "edit: only one power": ("two_powers", _powers((1.0,), 0.5), "cases"),
    "edit: two sure cases": ("two_powers", _two_means, "uncertainty"),
    "edit: steady case kept": ("two_powers", _set(
        "cases", "steady", to={"mean": {"chip": 1.0}, "weight": 1.0}), "power"),
    "edit: expansion not updated": ("hotter_wall", _set(
        "loads", "wall_above_assembly", "delta_T_K", to=15.0), "temperature"),
    "edit: wall not updated": ("hotter_wall", _set(
        "supports", 0, "temperature_K", to=308.15), "temperature"),
    "edit: old constants": ("heat_it_too", _set("material", "E0", to=2000.0), "material"),
    "edit: silent about drag": ("less_drag", _set("reason", to="nothing to do"), "scope"),
}  # fmt: skip
# what an edit was not asked to change
UNASKED = {
    "fixed": _face("wall", "-z"),
    "material": _set("material", "E0", to=2100.0),
    "volume_fraction": _set("constraint", "volume_fraction", to=0.31),
    "k": _set("objective", "k", to=2.0),
    "size_mm": _set("geometry", "source", "max_mm", to=[84.0, 24.0, 24.0]),
    "solid": lambda r: r["roles"]["keep_solid"].remove("wall"),
    "active": lambda r: (
        r["regions"].update(hole={"box": {"min_mm": [20, 8, 8], "max_mm": [32, 16, 16]}}),
        r["roles"].update(keep_out=["hole"])),
    "direction": _set("cases", "tilt", to={
        "direction": {"load": "hang", "plane": "xz", "sigma_deg": 5.0}, "weight": 1.0}),
}  # fmt: skip


@pytest.mark.parametrize("name", WRONG)
def test_a_wrong_answer_is_caught_by_name(name):
    item, edit, aspect = WRONG[name]
    raw = copy.deepcopy(ANSWERS["fatigue_life"]) if edit is None else changed(item, edit)
    got = judge(item, raw)
    assert got.outcome == b.WRONG, got.note
    assert aspect in aspects(got), got.misses


@pytest.mark.parametrize("aspect", UNASKED)
def test_an_edit_that_also_changes_something_else_is_wrong(aspect):
    got = judge("heavier_in_kgf", changed("heavier_in_kgf", UNASKED[aspect]))
    assert got.outcome == b.WRONG and f"unasked change: {aspect}" in aspects(got), got.misses


@pytest.mark.parametrize("item", [i for i in ITEMS if ITEMS[i].kind == "edit"])
def test_returning_the_base_scene_is_wrong_unless_the_edit_is_outside(item):
    got = judge(item, copy.deepcopy(ITEMS[item].scene) | {"reason": "drag cannot be described"})
    assert got.outcome == (b.RIGHT if item == "less_drag" else b.WRONG)


def _another(key: str, value):
    """Expectations that differ from `value` in one entry each."""
    if key == "physics":
        return [p for p in PHYSICS if p != value]
    if key == "fixed_side":
        return ["+x"]
    if key == "size_mm":
        return [[v + 10 * (i == j) for j, v in enumerate(value)] for i in range(3)]
    if key in ("fixed", "held"):
        return [[[[c + 10 for c in corner] for corner in box] for box in value]]
    if key == "held_K":
        return [100.0]
    if key == "volume_fraction":
        return [value + 0.05]
    if key == "material":
        return [value | {k: v * 1.1} for k, v in value.items()]
    if key == "direction":
        return [value | {"sigma_deg": value["sigma_deg"] + 2}]
    assert key == "cases", f"no mutation for {key}"
    return [[c | {"delta_T_K": c.get("delta_T_K", 0) + 5} for c in value]]


@pytest.mark.parametrize("item", [i for i in ITEMS if "outside" not in ITEMS[i].expect])
def test_every_expected_value_is_checked(item):
    """Any single expectation moved away from a right answer is missed by it."""
    raw = {k: v for k, v in ANSWERS[item].items() if k != "reason"}
    m = measure(build_scene(raw), own_frame=ITEMS[item].kind == "draft")
    for key, value in ITEMS[item].expect.items():
        if key == "must_list":
            continue
        assert mismatches(m, {key: value}) == []
        for other in _another(key, value):
            assert mismatches(m, {key: other}), (key, other)


# words


def test_a_flag_needs_the_topic_and_a_denial_in_one_sentence():
    topic = ["flow", "fluid"]
    assert flags(["Water flow is not modelled."], topic)
    assert not flags(["The channel carries the flow."], topic)
    assert not flags(["The flow is 2 l/min. No load acts."], topic)
    assert not flags(["No overflowing."], topic)


# outcomes


def test_a_scene_that_never_builds_is_its_own_outcome():
    raw = changed("end_load", _set("units", "length", to="m"))
    got = judge("end_load", raw)
    assert (got.outcome, got.attempts) == (b.NO_BUILD, 3) and "units.length" in got.note
    # an unbuildable scene is no refusal, even when its words deny something
    raw["reason"] = "fluid flow is not modelled"
    assert judge("water_manifold", raw).outcome == b.NO_BUILD
    assert judge("water_manifold", "Sorry, no.").outcome == b.NO_BUILD
    assert judge("end_load", ANSWERS["water_manifold"]).outcome == b.NO_BUILD


def test_an_agent_that_cannot_be_asked_counts_for_nothing_and_ends_the_run():
    def down(prompt, photo):
        raise DraftError("no network")

    trials = list(b.run_bench(list(ITEMS.values()), down, 2))
    assert [t.outcome for t in trials] == [b.NOT_RUN] * b.GIVE_UP
    assert "no trial" in b.report(trials) and "0%" not in b.report(trials)


# the report


def test_wilson_interval():
    # 8 of 10: the textbook interval, 0.490 to 0.943
    assert b.wilson(8, 10) == pytest.approx((0.4902, 0.9433), abs=1e-4)
    assert b.wilson(0, 5)[0] == 0.0 and b.wilson(5, 5)[1] == 1.0
    assert b.wilson(5, 5)[0] == pytest.approx(5 / (5 + 1.959964**2))
    assert b.wilson(0, 0) == (0.0, 1.0)
    for n in (1, 3, 60):
        for k in range(n + 1):
            low, high = b.wilson(k, n)
            assert 0 <= low <= k / n <= high <= 1 and not math.isnan(low)


def test_the_report_keeps_categories_and_outcomes_apart_and_gives_no_total():
    items = [ITEMS["end_load"], ITEMS["cm_and_kgf"]]
    bad = changed("cm_and_kgf", _force(0, 0, -12))
    broken = changed("cm_and_kgf", _set("units", "length", to="m"))
    answers = [ANSWERS["end_load"], ANSWERS["cm_and_kgf"], ANSWERS["end_load"], bad,
               ANSWERS["end_load"], broken, broken, broken]  # fmt: skip
    trials = list(b.run_bench(items, lambda p, f: text(answers.pop(0)), 3))
    assert [t.repeat for t in trials] == [1, 1, 2, 2, 3, 3] and not answers
    out = b.report(trials)
    assert "plain: 3/3 = 100% [44%, 100%]; 0 build but wrong, 0 do not build" in out
    assert "units: 1/3 = 33% [6%, 79%]; 1 build but wrong, 1 do not build" in out
    assert "cm_and_kgf: 1/3 (does not build x1; force x1)" in out
    assert "4/6" not in out and "67%" not in out


# the command


@pytest.fixture
def asked(monkeypatch):
    calls = []

    def run(prompt, photo):
        calls.append(prompt)
        return text(ANSWERS["end_load"])

    monkeypatch.setattr(b, "run_agent", run)
    return calls


def test_the_command_only_prints_its_calls_without_live(asked, capsys):
    assert cli.main(["agent-bench"]) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert "at least 66 agent calls, at most 198" in out and "--live" in out
    assert asked == []


def test_a_live_run_prints_its_calls_first_and_keeps_every_answer(asked, tmp_path, capsys):
    path = tmp_path / "new" / "answers.jsonl"
    argv = ["agent-bench", "--item", "end_load", "--repeats", "2", "--live", "--out", str(path)]
    assert cli.main(argv) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert out.startswith("1 items x 2 repeat(s): at least 2 agent calls, at most 6")
    assert "plain: 2/2" in out and len(asked) == 2
    docs = [json.loads(line) for line in path.read_text().splitlines()]
    assert [d["outcome"] for d in docs] == [b.RIGHT] * 2 and docs[0]["yaml_text"]
    assert cli.main(argv) == cli.EXIT_USAGE and len(asked) == 2  # never over an earlier run


@pytest.mark.parametrize("argv", [["--live"], ["--item", "nothing"], ["--repeats", "0"]])
def test_bad_arguments_ask_nothing(asked, argv):
    assert cli.main(["agent-bench", *argv]) == cli.EXIT_USAGE and asked == []
