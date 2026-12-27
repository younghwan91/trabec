"""The studio's example cards, opened scene files and run settings (`dashboard/studio/`)."""

import math
import re
import shutil
import time
from pathlib import Path

import pytest
import yaml

from dashboard.editor.drafts import MAX_TEMPLATE_BYTES, DraftStore
from dashboard.editor.form import H_CHOICES, FormError, grid_cells
from dashboard.editor.words import render
from dashboard.studio.examples import CARDS
from dashboard.studio.scenes import MAX_NODES, check_run, open_scene

SCENES = Path(__file__).resolve().parents[3] / "problems" / "scenes"
CANTILEVER = (SCENES / "cantilever.yaml").read_bytes()
BOUNDS = [[0.0, 0.0, 0.0], [60.0, 20.0, 20.0]]  # 192,000 cells at 0.5 mm
BIG = [[0.0, 0.0, 0.0], [60.0, 40.0, 40.0]]  # 768,000 cells at 0.5 mm, 96,000 at 1 mm


@pytest.fixture
def drafts(tmp_path: Path) -> DraftStore:
    return DraftStore(tmp_path)


def _edited(edit) -> bytes:
    raw = yaml.safe_load(CANTILEVER)
    edit(raw)
    return yaml.safe_dump(raw).encode()


def _said_in_both(message: str) -> None:
    assert not re.search("[가-힣]", render(message, "en"))
    assert render(message, "ko") == message and re.search("[가-힣]", message)


def _refused(drafts: DraftStore, data: bytes, code: str | None = None) -> FormError:
    with pytest.raises(FormError) as e:
        open_scene(drafts, "mine.yaml", data)
    assert e.value.field == "file"
    if code:
        assert e.value.message.code == code
    _said_in_both(e.value.message)
    assert not drafts.base.exists() or list(drafts.base.iterdir()) == []  # nothing on disk
    return e.value


# cards


def test_every_card_is_a_scene_file():
    for name in CARDS:
        assert (SCENES / f"{name}.yaml").is_file(), name


def test_the_cards_in_display_order():
    assert [(n, c.h_mm, c.seconds, c.long_run) for n, c in CARDS.items()] == [
        ("cantilever", 2.5, 44, False),
        ("wall_bracket", 4.0, 39, False),
        ("heat_sink", 2.0, 41, False),
        ("chip_cooler", 2.0, 40, False),
        ("heated_bracket", 3.0, 45, False),
        ("bridge_deck", 5.0, 53, False),
        ("shelf_bracket", 2.0, None, False),
        ("drone_frame", 3.0, None, True),
    ]


# opened files


def test_an_opened_file_loses_its_confirmation_and_is_the_editors(drafts):
    def confirmed(raw):
        raw["confirmation"] = {"by": "someone", "digest": "0" * 64}
        assert raw["provenance"]["author"] == "human"

    d = open_scene(drafts, "mine.yaml", _edited(confirmed))
    assert d["template"] == "mine.yaml"
    written = yaml.safe_load(drafts.revision_path(d["id"], 1).read_text(encoding="utf-8"))
    assert "confirmation" not in written and written["provenance"]["author"] == "editor"


@pytest.mark.parametrize("name", sorted(CARDS))
def test_every_example_opens_as_a_file(drafts, name):
    assert open_scene(drafts, name, (SCENES / f"{name}.yaml").read_bytes())["id"]


@pytest.mark.parametrize(
    "data, code",
    [
        (CANTILEVER + b"#" * MAX_TEMPLATE_BYTES, "file_too_big"),
        (b"name: \xff\xfe", "file_not_utf8"),
        (b"a: [1, 2", "file_not_yaml"),
        (b"a: 1\n---\nb: 2\n", "file_not_yaml"),
        (b"a: 2001-13-45", "file_not_yaml"),  # a bare ValueError from the builder
        (b"a: !!bool maybe", "file_not_yaml"),  # a bare KeyError
        (b"", "not_a_scene"),
        (b"- 1\n- 2\n", "not_a_scene"),
        (b"schema: other\n", "not_a_scene"),
        (b"[" * 100_000, "file_too_deep"),
        (b"a: " + b"[" * 50 + b"]" * 50, "file_too_deep"),
        (b"a: " + b"[" * 49 + b"]" * 49, "not_a_scene"),
    ],
)
def test_a_file_that_is_no_scene_is_refused(drafts, data, code):
    _refused(drafts, data, code)


def test_a_mesh_scene_has_its_own_message(drafts):
    def mesh(raw):
        raw["geometry"]["source"] = {"kind": "mesh", "path": "part.stl"}

    _refused(drafts, _edited(mesh), "mesh_scene")


def test_nested_aliases_are_refused_before_the_document_is_built(drafts):
    lines = ["a0: &a0 [x, x, x, x, x, x, x, x, x]"]
    for i in range(1, 12):
        lines.append(f"a{i}: &a{i} [{', '.join([f'*a{i - 1}'] * 9)}]")
    lines += ["schema: trabec.scene/1", "name: *a11"]
    start = time.monotonic()
    _refused(drafts, "\n".join(lines).encode(), "file_has_alias")
    assert time.monotonic() - start < 1.0


def _names(n: int) -> str:
    return ", ".join(f"q{i:x}" for i in range(n))  # short, so many fit within the size limit


def _added(after: str, text: str) -> bytes:
    """The cantilever with `text` put in after `after`."""
    assert after.encode() in CANTILEVER
    return CANTILEVER.replace(after.encode(), (after + text).encode(), 1)


# within the size limit, but the form code is quadratic in the number of items
CROWDED = {
    "keep_solid_6000": lambda: _added("keep_solid: [root, tip", ", " + _names(6000)),
    "keep_solid_12000": lambda: _added("keep_solid: [root, tip", ", " + _names(12_000)),
    "design_36000": lambda: _added("roles:\n", f"  design: [{_names(36_000)}]\n"),
    "loads_4000": lambda: _added(
        "loads:\n",
        "".join(f"  n{i}: {{region: tip, force_N: [0, 0, -1]}}\n" for i in range(4000)),
    ),
    "unused_30000": lambda: (
        CANTILEVER + f"unused: {{{_names(30_000)}}}\n".encode()
    ),  # a mapping of 30,000 keys
}


@pytest.mark.parametrize("kind", CROWDED)
def test_a_file_with_too_many_items_is_refused_at_once(drafts, kind):
    data = CROWDED[kind]()
    assert len(data) <= MAX_TEMPLATE_BYTES  # not the size limit's doing
    start = time.monotonic()
    _refused(drafts, data, "file_too_many_items")
    assert time.monotonic() - start < 1.0


def test_the_item_limit_counts_every_node(drafts):
    def nodes(data: bytes) -> int:
        events = yaml.parse(data, Loader=yaml.SafeLoader)
        return sum(isinstance(e, yaml.ScalarEvent | yaml.CollectionStartEvent) for e in events)

    room = MAX_NODES - nodes(CANTILEVER) - 2  # the added key and its list
    full = CANTILEVER + f"unused: [{_names(room)}]\n".encode()
    assert nodes(full) == MAX_NODES and open_scene(drafts, "mine.yaml", full)["id"]
    shutil.rmtree(drafts.base)
    _refused(drafts, full.replace(b"unused: [", b"unused: [one_more, "), "file_too_many_items")


def _recursive_name(raw):
    raw["supports"][0]["region"] = {"not": "a name"}


@pytest.mark.parametrize(
    "edit",
    [
        lambda raw: raw.pop("loads"),
        lambda raw: raw.update(loads=[1]),
        lambda raw: raw.update(cases={"down": 1}),
        lambda raw: raw.update(regions=3),
        lambda raw: raw.update(constraint=None),
        lambda raw: raw.update(physics=[]),
        lambda raw: raw["loads"]["tip"].update(force_N=[0.0, 0.0, 0.0]),
        _recursive_name,
        # only reading the written revision back fails on these
        lambda raw: raw["loads"].update(twist={"moment_Nmm": 1.0, "parts": []}),
        lambda raw: raw["loads"].update(twist={"moment_Nmm": "x", "axis": "z", "parts": []}),
        lambda raw: raw.update(inertia_relief={"masses": [{"region": "tip"}]}),
    ],
)
def test_a_scene_the_form_cannot_show_is_refused(drafts, edit):
    _refused(drafts, _edited(edit))


def test_a_lone_surrogate_is_refused(drafts):
    data = CANTILEVER.replace(b"tip_pad", b'"\\ud800"')  # a region the form would list
    assert data != CANTILEVER
    _refused(drafts, data, "scene_not_shown")


def test_a_refusal_of_the_scenes_content_keeps_its_message(drafts):
    e = _refused(drafts, _edited(lambda raw: raw.update(supports=[])), "no_supports")
    assert e.message == "지지가 하나도 없습니다"


# run settings


def _run(h, max_iter=300) -> dict:
    return {"h_mm": h, "max_iter": max_iter}


def _no(run, field, bounds=BOUNDS, own=2.5, **kw) -> str:
    with pytest.raises(FormError) as e:
        check_run(run, bounds, own, **kw)
    assert e.value.field == field
    _said_in_both(e.value.message)
    return e.value.message


def test_the_files_own_h_and_finer_are_allowed():
    assert check_run(_run(0.5, 1), BOUNDS, 0.5) == {"h_mm": 0.5, "max_iter": 1}
    small = [[0.0, 0.0, 0.0], [20.0, 20.0, 20.0]]
    assert check_run(_run(0.4), small, 0.5) == {"h_mm": 0.4, "max_iter": 300}


@pytest.mark.parametrize("h", H_CHOICES)
def test_every_listed_h_is_allowed(h):
    assert check_run(_run(h), BOUNDS, 0.7)["h_mm"] == h


@pytest.mark.parametrize("h", [0, -1.0, math.nan, math.inf, "2", None, True, 3.5, 10**400, 5e-324])
def test_other_h_is_refused(h):
    _no(_run(h), "h_mm")


@pytest.mark.parametrize(
    "bounds, own, h, fits",
    [
        (BIG, 2.0, 0.5, "1"),  # a listed size
        (BOUNDS, 0.3, 0.3, "0.6"),  # a multiple of the file's own h
        ([[0.0, 0.0, 0.0], [1000.0, 1000.0, 1000.0]], 4.0, 2.0, "20"),  # past the list
        (BOUNDS, 1e-9, 1e-9, "0.4938"),  # a very fine file: no endless search
    ],
)
def test_too_many_cells_names_a_size_that_fits(bounds, own, h, fits):
    m = _no(_run(h), "h_mm", bounds, own)
    assert m.code == "too_many_cells_fits"
    assert m.values["fits"].startswith(fits) and f"{m.values['fits']} mm" in render(m, "en")
    named = float(m.values["fits"])
    assert check_run(_run(named), bounds, own)["h_mm"] == named
    assert grid_cells(bounds, named) <= 200_000


def test_the_cell_limit_is_a_parameter():
    assert _no(_run(2.5), "h_mm", max_cells=1535).values["cells"] == 1536
    assert check_run(_run(2.5), BOUNDS, 2.5, max_cells=1536)


@pytest.mark.parametrize("it", [0, 301, 1.5, "9", True, None])
def test_max_iter_is_1_to_300(it):
    _no(_run(2.5, it), "max_iter")


@pytest.mark.parametrize(
    "run, field",
    [
        ({"h_mm": 2.5}, "max_iter"),
        ({"max_iter": 1}, "h_mm"),
        ({"h_mm": 2.5, "max_iter": 1, "max_usd": 0.1}, "max_usd"),
        ([], ""),
    ],
)
def test_unknown_and_missing_keys_are_refused(run, field):
    _no(run, field)


# the file's own cell size

NO_SIZE = [0, -2.5, "2.5", True, None, math.nan, math.inf, 10**400]


@pytest.mark.parametrize("own", ["missing", *NO_SIZE])
def test_a_file_without_a_usable_cell_size_is_refused(drafts, own):
    def edit(raw):
        if own == "missing":
            del raw["geometry"]["h_mm"]
        else:
            raw["geometry"]["h_mm"] = own

    e = _refused(drafts, _edited(edit), "bad_file_h")
    assert "geometry.h_mm" in e.message and "geometry.h_mm" in render(e.message, "en")


@pytest.mark.parametrize("own", NO_SIZE)
def test_check_run_refuses_a_cell_size_that_is_no_size(own):
    assert _no(_run(2.5), "file", own=own).code == "bad_file_h"


def test_an_absurdly_fine_file_still_gets_a_size_that_fits():
    m = _no(_run(1.0), "h_mm", BIG, 5e-324, max_cells=1000)
    named = float(m.values["fits"])
    assert check_run(_run(named), BIG, 5e-324, max_cells=1000)["h_mm"] == named
