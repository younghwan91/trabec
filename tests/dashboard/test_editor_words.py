"""The editor's messages (`dashboard/editor/words.py`): Korean as before, each with a code and an
English twin. The cases here provoke every message, so none can lack a translation."""

import ast
import asyncio
import copy
import inspect
import json
import pickle
import re
import shutil
import sys
from pathlib import Path

import pytest

from dashboard.editor import drafts, form, preview
from dashboard.editor.form import FormError, apply_form, check_run, form_from_scene
from dashboard.editor.words import EN, KO, Said, render, say
from tests.dashboard import test_editor_form as tf
from tests.dashboard.test_editor_form import CANT, CHIP, HEAT, LOCKED

EDITOR = Path(form.__file__).parent
HANGUL = re.compile(r"[ㄱ-ㆎ가-힣]")


def _studio_codes() -> set[str]:
    """The codes the studio's modules name: every string that is the first argument of `say`."""
    codes = set()
    for path in (EDITOR.parent / "studio").glob("*.py"):
        for n in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "say":
                codes.add(ast.literal_eval(n.args[0]))
    return codes


def _params(test) -> list[tuple]:
    (mark,) = (m for m in test.pytestmark if m.name == "parametrize")
    return mark.args[1]


def _with(start: dict, edit) -> dict:
    out = copy.deepcopy(start)
    edit(out)
    return out


def _only_cooled(start: dict) -> None:
    del start["supports"][1]["fix"]


ONE_COOLED = _with(HEAT, lambda s: s.update(
    supports=[{"region": "wall_lo_face", "temperature_K": 293.15}]))  # fmt: skip
OWN_FACE = _with(CANT, lambda s: s["regions"].update(
    {"face_+z": {"face": "+z", "within": "tip_pad"}}))  # fmt: skip
NO_CASE = _with(CANT, lambda s: s["loads"].update(
    spare={"region": "tip", "force_N": [0.0, 0.0, -1.0]}))  # fmt: skip
ALL_NODES = _with(LOCKED, lambda s: s["supports"][0].update(nodes="all"))


def _nothing(f):
    pass


# (start, edit of its form): what test_editor_form.py provokes, and the messages it does not
FORMS = [
    *((CANT, edit) for edit, _ in _params(tf.test_bad_forms_name_the_field)),
    *((HEAT, edit) for edit, _ in _params(tf.test_bad_thermal_forms_name_the_field)),
    *((start, edit) for start, edit, *_ in tf.FIELD_EDITS),
    *((CANT, edit) for edit, _ in _params(tf.test_a_changed_force_is_told_as_size_and_direction)),
    (CANT, lambda f: f["roles"].update(tip_pad="keep_out")),
    (CANT, lambda f: f["roles"].update(tip_pad="void")),
    (CANT, lambda f: f["roles"].update(root="keep_out")),
    (CANT, lambda f: f["loads"].pop("tip") and tf._new_load(f)),
    (CANT, lambda f: f["loads"]["tip"]["force"].update(magnitude_N=float("inf"))),
    (CANT, lambda f: f.update(loads=[])),
    (CANT, lambda f: f.update(roles=[])),
    (CANT, lambda f: f.update(supports="x")),
    (CANT, lambda f: f["supports"].append({"region": "tip", "fix": ["x"], "cooled": False})),
    (tf._listed_design(), lambda f: f["roles"].update(tip_pad="design")),
    (OWN_FACE, lambda f: f["loads"]["tip"].update(region="face_+z")),
    (NO_CASE, lambda f: f["loads"].pop("tip")),
    (HEAT, lambda f: f.update(physics="conduction")),
    (HEAT, lambda f: f["supports"].pop()),
    (HEAT, lambda f: f.update(constraint={"mass_g": 1.0})),
    (HEAT, lambda f: f["loads"]["heat"].update(
        power_W=None, force={"magnitude_N": 5.0, "azimuth_deg": 0.0, "elevation_deg": 0.0})),
    (_with(HEAT, _only_cooled), lambda f: f.update(physics="elasticity")),
    (ONE_COOLED, lambda f: f.update(physics="elasticity")),
    (tf.SHELF, lambda f: f.update(constraint={"volume_fraction": 0.3})),
    (CHIP, lambda f: tf._new_load(f)),
    (CHIP, lambda f: f["supports"][0].update(fix=["x"])),
    (LOCKED, _nothing),
    (ALL_NODES, _nothing),
    (LOCKED, lambda f: f["supports"][0].update(region="tip")),
    (LOCKED, lambda f: f["loads"].update(twist=f["loads"]["tip"])),
    (LOCKED, lambda f: f.update(physics="thermoelastic")),
    (LOCKED, lambda f: f["roles"].update(seam="keep_solid")),
    (LOCKED, lambda f: f["roles"].update(tip="keep_out")),
    (LOCKED, lambda f: f["roles"].update(root="keep_out")),
]  # fmt: skip


def _form_answers(start: dict, edit) -> list[str]:
    """The refusal of the edited form, or its changes; and the start's locked conditions."""
    out = [x["text"] for x in form.locked_conditions(start)]
    f = json.loads(json.dumps(form_from_scene(start)))
    edit(f)
    try:
        return out + [c["what"] for c in apply_form(start, f)[1]]
    except FormError as e:
        return [*out, e.message]


def _refusal(call) -> str:
    with pytest.raises(FormError) as e:
        call()
    return e.value.message


def _run_refusals() -> list[str]:
    good = {"h_mm": 2.5, "max_iter": 150, "max_usd": 0.05}
    bad = [{"h_mm": 2.4}, {"h_mm": 1.0}, {"max_iter": 301}, {"max_iter": 1.5}, {"max_usd": 0.26}]
    return [_refusal(lambda b=b: check_run({**good, **b}, tf.CANT_BOUNDS, 20_000)) for b in bad]


def _draft_refusals(repo: Path, monkeypatch) -> list[str]:
    (repo / "problems/scenes/broken.yaml").write_text("schema: other\n")
    store = drafts.DraftStore(repo)
    out = [_refusal(lambda t=t: store.create(t, "me")) for t in ("nowhere", "broken")]
    monkeypatch.setattr(drafts, "MAX_REV", 1)
    d = store.create("cantilever", "me")
    return [*out, _refusal(lambda: store.add_revision(d["id"], 1, d["form"]))]


def _preview_answers(repo: Path) -> list[str]:
    def answer(command: tuple[str, ...], scene: str = "cantilever") -> dict:
        path = repo / f"problems/scenes/{scene}.yaml"
        return asyncio.run(preview.Previewer(repo, command=command).preview(path, 2.5))

    def prints(doc: dict, code: int) -> tuple[str, ...]:
        doc = {"schema": preview.PREVIEW_SCHEMA, **doc}
        return (sys.executable, "-c", f"print({json.dumps(doc)!r}); raise SystemExit({code})")

    refused = prints({"ok": False, "error": {"field": "roles", "message": "no"}}, 2)
    answers = [
        answer(("/no/such/command",)),
        answer((sys.executable, "-c", "print('x')")),
        answer(prints({"ok": True}, 3)),
        answer((), "gone"),
        answer(refused),
        answer(("/no/such/command",)),  # the refusal again, now from the cache
    ]
    assert answers[-1] == answers[-2]
    said = [m for a in answers for m in (a["label"], a["error"]["message"])]
    return [*said, preview.Previewer(repo).timeout_message]


@pytest.fixture
def answers(tmp_path, monkeypatch) -> list[str]:
    """Every message of the three modules, at least once."""
    repo = (tmp_path / "wt-ed").resolve()
    shutil.copytree(tf.SCENES, repo / "problems/scenes")
    return [
        *(m for case in FORMS for m in _form_answers(*case)),
        *form.PHYSICS_KO.values(),
        *form.ROLE_KO.values(),
        *_run_refusals(),
        *_draft_refusals(repo, monkeypatch),
        *_preview_answers(repo),
    ]


def _codes(v: object) -> set[str]:
    if isinstance(v, tuple):
        return set().union(*map(_codes, v))
    return {v.code}.union(*map(_codes, v.values.values())) if isinstance(v, Said) else set()


def test_a_said_is_its_korean_text():
    m = say("not_a_number")
    assert m == "숫자여야 합니다" and json.dumps(m, ensure_ascii=False) == '"숫자여야 합니다"'
    assert render(m, "en") == "must be a number" and render(m, "ko") == m
    assert (m.code, m.values) == ("not_a_number", {})


def test_a_said_inside_a_said_is_rendered_too():
    m = say("change", was=say("role_design"), now=say("role_keep_out"))
    assert m == "설계 → 비움" and render(m, "en") == "design → empty"
    m = say("carrying_region_kept", kinds=(say("load"), say("support"), say("mass")))
    assert m == "하중·지지·질량이 걸린 영역은 비울 수 없습니다"
    assert render(m, "en") == (
        "a region that carries a load, a support and a mass cannot be left empty"
    )


def test_a_plain_text_comes_back_unchanged():
    assert render("서버의 글", "en") == "서버의 글"


def test_a_copied_said_can_still_be_rendered():
    m = say("too_many_revisions", limit=9999)
    for again in (copy.deepcopy(m), pickle.loads(pickle.dumps(m))):
        assert again == m and render(again, "en") == "a draft can have at most 9999 revisions"


def test_both_languages_have_the_same_codes():
    assert KO.keys() == EN.keys()
    for code in KO:
        assert inspect.signature(KO[code]) == inspect.signature(EN[code]), code


@pytest.mark.parametrize("start, edit", FORMS)
def test_every_answer_to_a_form_is_said(start, edit):
    for m in _form_answers(start, edit):
        assert isinstance(m, Said), m


def test_every_message_is_said_in_both_languages(answers):
    assert [m for m in answers if not isinstance(m, Said)] == []
    # the cases reach every message but the studio's own (dashboard/studio), which its tests reach
    assert set().union(*map(_codes, answers)) | _studio_codes() == KO.keys()
    for m in answers:
        en = render(m, "en")
        assert en and not HANGUL.search(en), (m.code, en)
        assert render(m, "ko") == m


@pytest.mark.parametrize("name", ["form.py", "drafts.py", "preview.py"])
def test_the_modules_say_no_korean_themselves(name):
    tree = ast.parse((EDITOR / name).read_text(encoding="utf-8"))
    docs = {
        id(n.body[0].value)
        for n in ast.walk(tree)
        if isinstance(n, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
        and ast.get_docstring(n) is not None
    }
    said = [
        (n.lineno, n.value)
        for n in ast.walk(tree)
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs
    ]
    assert [x for x in said if HANGUL.search(x[1])] == []


def test_one_of_two_is_said_plainly():
    said = say("force_or_heat")
    assert render(said, "en") == "must have either a force or a heat source, not both"
    assert render(said, "ko") == "힘과 열원 가운데 하나만 있어야 합니다"
