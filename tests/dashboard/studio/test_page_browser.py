"""The studio's page in a real browser: a part is picked and its conditions are set. Each test has
its own studio on a free port with a scratch checkout; the engine is played by studio_engine.py
except where a test says so. No test confirms or starts a run. Skipped without Chromium, Node or
the `studio` extra."""

from __future__ import annotations

import base64
import importlib.util
import json
import re
import shutil
import sys
from pathlib import Path

import pytest
import yaml

pytest.importorskip("starlette")
pytest.importorskip("uvicorn")

from tests.dashboard.studio.page_server import ROOT, checkout, serve  # noqa: E402
from tests.dashboard.studio.test_parts import cube  # noqa: E402

_spec = importlib.util.spec_from_file_location("dashboard_shots", ROOT / "tools/dashboard_shots.py")
shots = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(shots)
CHROME = shots.find_chrome()  # looked for here: in a test, ~ is an empty folder (conftest.py)
pytestmark = [
    pytest.mark.skipif(CHROME is None, reason="needs Chromium (TRABEC_CHROMIUM)"),
    pytest.mark.skipif(shutil.which("node") is None, reason="needs node (drives Chromium)"),
]

ENGINE = (sys.executable, str(Path(__file__).with_name("studio_engine.py")))
REAL = (sys.executable, "-m", "trabec.cli")
PC = {"width": 1280, "height": 900, "scale": 1, "phone": False}
PHONE = {"width": 390, "height": 844, "scale": 1, "phone": True}
# answers a test asks for on purpose
REFUSED = {"HTTP 404", "HTTP 409", "HTTP 422", "HTTP 500"}
# read by the driver when a step fails; and what the steps are written with
START = """window.HIST = {};
window.q = s => document.querySelector(s);
window.at = place => q(`[data-field="${place}"]`);
window.val = place => at(place).querySelector("select, input").value;
window.ready = n => state() === "ready" && rev() === String(n);
window.said = (place, words) => { const e = at(place)?.querySelector(".ferr"); return !!e && !e.hidden && e.textContent.includes(words); };
window.state = () => q("#conditions")?.dataset.state;
window.rev = () => q("#conditions")?.dataset.rev;
window.put = (place, v) => { const e = at(place).querySelector("select, input"); e.value = v;
  e.dispatchEvent(new Event(e.localName === "select" ? "change" : "input", { bubbles: true })); };
window.press = words => [...document.querySelectorAll("button")].find(b => b.textContent === words).click();
"""  # noqa: E501
OPEN = [["start", START, "document.readyState === 'complete'"]]
CANTILEVER = [
    *OPEN,
    ["the cards", "", "q('[data-example=cantilever]')"],
    ["the conditions", "q('[data-example=cantilever]').click()", "state() === 'ready'"],
]


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("TRABEC_CHROMIUM", CHROME)
    return checkout(tmp_path)


def walk(base: str, steps: list, *, hash: str = "#/", allow: set[str] = REFUSED,
         timeout: float | None = None, **job) -> None:  # fmt: skip
    """The steps, each true in its turn, with nothing on the console and no failed request.
    `timeout`: of the whole walk, start-up included; by default the driver's own."""
    assert all(len(step) == 3 for step in steps), "what, what to do, what must come true"
    whole = {"key": "walk", "hash": hash, "scenario": "none", "dark": False, "focus": False,
             "wait": None, **PC, "steps": steps, **job}  # fmt: skip
    (page,) = shots.visit(base, [whole], {"none": {"bodies": {}}}, None, browsers=1, tabs=1,
                          timeout=timeout)  # fmt: skip
    found = [f for f in page["findings"] if f["detail"] not in allow]
    assert not found, json.dumps(found, indent=1, ensure_ascii=False)
    assert page["steps"] == len(steps)


def drafts(repo: Path) -> dict[str, list[str]]:
    folder = repo / "build/studio/drafts"
    return {d.name: sorted(p.name for p in d.glob("r*.yaml")) for d in folder.iterdir()}


def previews(repo: Path) -> int:
    """How often the engine was asked to draw; the window that confirms asks it for a summary."""
    calls = [json.loads(line) for line in (repo / "scenes.jsonl").read_text().splitlines()]
    return sum(argv[1] == "preview" for argv in calls)


def past_run(repo: Path, id: str, title: str, state: str, created_at: float) -> None:
    folder = repo / "build/studio/runs" / id
    folder.mkdir(parents=True)
    rec = {"id": id, "title": title, "digest": "sha256:0", "by": "someone", "resume": False,
           "run": {"h_mm": 2.5, "max_iter": 300}, "state": state, "reason": None, "held": False,
           "created_at": created_at, "started_at": created_at, "ended_at": created_at + 40,
           "export": {"ok": True, "reason": None}, "process": None}  # fmt: skip
    (folder / "run.json").write_text(json.dumps(rec))


# ---- the first screen ------------------------------------------------------------------------


def test_the_first_screen_offers_the_examples_and_the_past_runs(repo):
    past_run(repo, "r20261226T100000Zaaaaaa", "cantilever", "done", 1_798_279_200)
    past_run(repo, "r20261227T100000Zbbbbbb", "own part", "not_converged", 1_798_365_600)
    order = ["cantilever", "wall_bracket", "heat_sink", "chip_cooler", "heated_bracket",
             "bridge_deck", "shelf_bracket", "drone_frame"]  # fmt: skip
    ids = "[...document.querySelectorAll('[data-example]')].map(e => e.dataset.example).join()"
    first = "document.querySelectorAll('.runs a')[0]"
    steps = [
        *OPEN,
        ["eight cards", "", f"{ids} === '{','.join(order)}'"],
        ["a time",
         "",
         "q('[data-example=cantilever]').innerText.includes('44 s on a 4-core cloud CPU')"],
        ["no time", "", "q('[data-example=shelf_bracket]').innerText.includes('not timed yet')"],
        ["a long run", "", "q('[data-example=drone_frame]').innerText.includes('long run')"],
        ["its own computer", "", "q('.lead p').textContent.includes('on your own computer')"],
        ["the newest run first", "", f"{first}.innerText.includes('own part')"],
        ["not a result", "", f"{first}.innerText.includes('no result')"],
        ["a date", "", f"/2026/.test({first}.querySelector('time').textContent)"],
        ["Korean", "q('[lang=ko]').click()", "document.documentElement.lang === 'ko' "
         "&& q('h1').textContent.includes('부품') && q('[data-example=cantilever]').innerText.includes('44초')"],  # noqa: E501
        ["its address", f"{first}.click()", "location.hash === '#/run/r20261227T100000Zbbbbbb' "
         "&& q('#main').innerText.includes('결과 아님')"],
        ["back", "q('#main a').click()", "q('[data-example]')"],
        ["Korean is kept", "location.reload()", "document.documentElement.lang === 'ko' "
         "&& document.querySelectorAll('[data-example]').length === 8"],
    ]  # fmt: skip
    with serve(repo, ENGINE) as base:
        walk(base, steps)


def test_no_list_of_past_runs_when_there_are_none(repo):
    with serve(repo, ENGINE) as base:
        walk(base, [*OPEN, ["cards alone", "", "q('[data-example]') && !q('.runs a') "
                            "&& !q('#main').innerText.includes('Past runs')"]])  # fmt: skip


def choose_file(name: str, text: str) -> str:
    return (
        f"const d = new DataTransfer(); d.items.add(new File([{json.dumps(text)}], {json.dumps(name)}));"  # noqa: E501
        "const f = q('#scene-file'); f.files = d.files; f.dispatchEvent(new Event('change'));"
    )


def test_a_file_leads_to_its_conditions_or_to_why_not(repo):
    text = (ROOT / "problems/scenes/heat_sink.yaml").read_text()
    text = re.sub(r"^name: .*$", "name: my_sink", text, flags=re.M)
    steps = [
        *OPEN,
        ["the button", "", "q('#open-file')"],
        ["not a scene", choose_file("x.yaml", "{"), "q('#pick .ferr').innerText.length > 10"],
        ["still here", "", "location.hash === '#/' || location.hash === ''"],
        ["a scene", choose_file("my_sink.yaml", text), "state() === 'ready'"],
        [
            "its name",
            "",
            "q('h1').textContent === 'my_sink' && location.hash.startsWith('#/draft/')",
        ],
    ]
    with serve(repo, ENGINE) as base:
        walk(base, steps)


@pytest.mark.parametrize("hash", ["#/draft/d-none", "#/run/none", "#/other"])
def test_an_unknown_address_leads_back(repo, hash):
    steps = [
        *OPEN,
        ["said", "", "q('#main .gone h1') && q('#main a[href=\"#/\"]')"],
        [
            "back",
            "q('#main a').click()",
            "document.querySelectorAll('[data-example]').length === 8",
        ],
    ]
    with serve(repo, ENGINE) as base:
        walk(base, steps, hash=hash)


# ---- one screen after another ----------------------------------------------------------------

# The first answer of `address` comes 2.5 s late; `after`: true once it has been there for a while.
LATE = """const real = window.fetch; window.fetch = async (u, o) => {
  const r = await real(u, o);
  if (String(u) !== ADDRESS || window.held) return r;
  window.held = true;
  await new Promise(ok => setTimeout(ok, 2500));
  setTimeout(() => { window.after = true; }, 500);
  return r; };"""


def late(address: str) -> str:
    return LATE.replace("ADDRESS", json.dumps(address))


def left_behind(first: str, then: str, there: str, still: str) -> list:
    """`first` is opened, its answer is late, and `then` is opened meanwhile: `still` holds after
    the late answer as well."""
    return [
        *OPEN,
        ["the cards", "", "q('[data-example]')"],
        ["the first", late(f"/api/{first}") + f"location.hash = {json.dumps(address(first))}",
         "window.held"],
        ["the second", f"location.hash = {json.dumps(then)}", there],
        ["the late answer changes nothing", "", f"window.after && {there} && {still}"],
    ]  # fmt: skip


def address(route: str) -> str:
    kind, id = route.split("/")
    return f"#/{kind.removesuffix('s')}/{id}"


@pytest.mark.parametrize("first", ["draft", "run"])
def test_a_screen_that_was_left_does_not_touch_the_next_draft(repo, first):
    past_run(repo, "r20261226T100000Zaaaaaa", "heat_sink", "done", 1_798_279_200)
    with serve(repo, ENGINE) as base:
        b = new_draft(base, "wall_bracket")
        a = new_draft(base, "heat_sink").replace("#/draft/", "drafts/")
        a = a if first == "draft" else "runs/r20261226T100000Zaaaaaa"
        there = f"ready(1) && q('#conditions').dataset.draft === {json.dumps(b.split('/')[-1])}"
        still = (
            "document.title.startsWith('Wall bracket') && q('#main #stage canvas') "
            "&& q('#stage canvas').getAttribute('aria-label').includes('Wall bracket') "
            "&& document.activeElement === q('h1')"
        )
        walk(base, left_behind(a, b, there, still), allow=set())


@pytest.mark.parametrize("first", ["draft", "run"])
def test_a_screen_that_was_left_does_not_touch_the_first_screen(repo, first):
    past_run(repo, "r20261226T100000Zaaaaaa", "heat_sink", "done", 1_798_279_200)
    with serve(repo, ENGINE) as base:
        a = new_draft(base, "heat_sink").replace("#/draft/", "drafts/")
        a = a if first == "draft" else "runs/r20261226T100000Zaaaaaa"
        there = "document.querySelectorAll('[data-example]').length === 8"
        still = "document.title === 'trabec studio' && !q('#stage') && !q('#conditions')"
        walk(base, left_behind(a, "#/", there, still), allow=set())
    assert not (repo / "scenes.jsonl").exists()  # nor does it ask the engine for anything


def test_past_runs_of_one_part_are_told_apart(repo):
    """By their cell size and their material, also where the row has the width of a phone."""
    made = [("a", "cantilever", 2.5, None), ("b", "cantilever", 1, "volume_fraction: 0.125"),
            ("c", "shelf_bracket", 2, None)]  # fmt: skip
    for i, (id, scene, h, amount) in enumerate(made):
        past_run(repo, f"r{id}", scene, "done", 1_798_279_200 + i)
        folder = repo / "build/studio/runs" / f"r{id}"
        text = (repo / f"problems/scenes/{scene}.yaml").read_text()
        text = text.replace("volume_fraction: 0.3", amount) if amount else text
        (folder / "scene.yaml").write_text(text)
        record = json.loads((folder / "run.json").read_text())
        record["run"]["h_mm"] = h
        (folder / "run.json").write_text(json.dumps(record))
    past_run(repo, "rd", "own part", "failed", 1_798_279_300)  # its scene file is gone
    row = "document.querySelectorAll('.runs a')"

    def says(*texts: str) -> str:
        seen = f"[...{row}].map(a => a.querySelector('.settings').innerText)"
        return f"JSON.stringify({seen}) === {json.dumps(json.dumps(texts, ensure_ascii=False, separators=(',', ':')))}"  # noqa: E501

    whole = (
        f"[...{row}].every(a => [...a.children].every(e => e.scrollWidth <= e.clientWidth + 1 "
        "&& e.getBoundingClientRect().right <= innerWidth && e.offsetHeight < 24))"
    )  # noqa: E501
    steps = [
        *OPEN,
        ["told apart", "", says("2.5 mm cells", "2 mm cells, 60 g of material",
                                "1 mm cells, 12.5% material", "2.5 mm cells, 30% material")],
        ["in one line each", "", whole],
        ["Korean", "q('[lang=ko]').click()", says("셀 2.5 mm", "셀 2 mm, 재료 60 g",
                                                  "셀 1 mm, 재료 12.5%", "셀 2.5 mm, 재료 30%")],
        ["in one line each", "", whole],
    ]  # fmt: skip
    with serve(repo, ENGINE) as base:
        for size in (PC, PHONE):
            walk(base, steps, allow=set(), **size)


# ---- the conditions --------------------------------------------------------------------------


# Everything of the picture's card is in the window as the page opens, nothing scrolled.
ABOVE_THE_FOLD = """scrollY === 0 && q('#stage canvas') && [q('.picture'),
  ...document.querySelectorAll('.bench :is(.strip, .under, .tick)')]
  .filter(e => e.checkVisibility()).map(e => e.getBoundingClientRect())
  .every(r => r.top >= 0 && r.bottom <= innerHeight)"""
LOW = [{**PC, "height": 720}, {**PC, "height": 800}]


@pytest.mark.parametrize("size", LOW, ids=["720", "800"])
@pytest.mark.parametrize("example", ["cantilever", "drone_frame"])
def test_the_switches_under_the_picture_are_seen_without_scrolling(repo, size, example):
    there = f"{ABOVE_THE_FOLD} && document.querySelectorAll('.foot .tick').length === 2"
    with serve(repo, ENGINE) as base:
        steps = [
            *opened(base, example),
            ["seen", "", there],
            ["Korean", "q('[lang=ko]').click()", there],
            ["still large", "", "q('#stage').offsetHeight >= 380"],
        ]
        walk(base, steps, allow=set(), **size)


def test_a_change_is_one_revision_and_a_new_picture(repo):
    steps = [
        *CANTILEVER,
        ["the picture", "", "q('#stage canvas') && !q('.strip:not([hidden])')"],
        ["two quick edits", "put('loads.tip.size', '12'); put('loads.tip.size', '120')",
         "state() === 'busy' && q('#review').disabled && q('.status').textContent.length > 5"],
        ["saved", "", "ready(2) && !q('#review').disabled"],
        ["reload", "location.reload()", "document.readyState === 'complete' && !window.HIST"],
        ["the same", START, "ready(2) "
         "&& val('loads.tip.size') === '120'"],
        ["review", "q('#review').click()", "q('dialog[open]')"],
        ["Korean",
         "press('Close'); q('[lang=ko]').click()",
         "at('loads.tip.size').innerText.includes('힘') "
         "&& val('loads.tip.size') === '120' && /[가-힣]/.test(q('#stage canvas').getAttribute('aria-label'))"],  # noqa: E501
    ]  # fmt: skip
    with serve(repo, ENGINE) as base:
        walk(base, steps)
    (revisions,) = drafts(repo).values()
    assert len(revisions) == 2
    assert previews(repo) == 2
    assert not (repo / "build/studio/runs").exists() or not list(
        (repo / "build/studio/runs").glob("*/run.json")
    )


def test_an_older_answer_never_takes_the_place_of_a_newer_one(repo):
    slow = """const real = window.fetch; let n = 0; window.fetch = async (u, o) => {
      const mine = String(u).endsWith("/revisions") ? ++n : 0, r = await real(u, o);
      if (mine === 1) await new Promise(ok => setTimeout(ok, 2500));
      return r; };"""
    steps = [
        *CANTILEVER,
        ["the first is on its way", slow + "put('loads.tip.size', '50')",
         "q('.status').textContent.startsWith('Saving')"],
        ["another",
         "setTimeout(() => put('loads.tip.size', '70'), 1000)",
         "val('loads.tip.size') === '70'"],
        ["the newer one stands", "", "ready(3) "
         "&& val('loads.tip.size') === '70'"],
    ]  # fmt: skip
    with serve(repo, ENGINE) as base:
        walk(base, steps, allow=set())
    ((id, revisions),) = drafts(repo).items()
    assert len(revisions) == 3
    assert "-70" in (repo / "build/studio/drafts" / id / revisions[-1]).read_text()


def test_a_refusal_of_the_engine_stands_at_its_field(repo):
    (repo / "plan.json").write_text('{"preview": "refuse"}')
    bad = "said('loads.tip', \"the engine's own words\")"
    steps = [
        *CANTILEVER[:-1],
        ["refused", "q('[data-example=cantilever]').click()", f"state() === 'refused' && {bad}"],
        ["its words are English",
         "",
         "at('loads.tip').querySelector('.ferr .detail').lang === 'en'"],
        ["announced",
         "",
         "at('loads.tip').querySelector('.ferr').getAttribute('role') === 'alert'"],
        ["no run", "", "q('#review').disabled"],
        ["shown", "press('Show the field')", "at('loads.tip').contains(document.activeElement)"],
        ["Korean above them",
         "q('[lang=ko]').click()",
         f"{bad} && /[가-힣]/.test(at('loads.tip').querySelector('.ferr').textContent)"],
    ]  # fmt: skip
    with serve(repo, ENGINE) as base:
        walk(base, steps)


def test_a_cell_size_over_the_limit_offers_one_that_fits(repo):
    steps = [
        *CANTILEVER,
        ["too many", "put('h', '0.1')", "state() === 'refused' && said('h', '24,000,000')"],
        ["tied to its input",
         "",
         "(() => { const i = at('h').querySelector('input'); return i.getAttribute('aria-invalid') === 'true' "  # noqa: E501
         "&& i.getAttribute('aria-describedby').split(' ').includes(at('h').querySelector('.ferr').id); })()"],  # noqa: E501
        ["taken", "press('Use 1 mm')", "state() === 'ready' && val('h') === '1'"],
        ["no revision for it", "", "rev() === '1'"],
        ["kept", "location.reload()", "document.readyState === 'complete' && !window.HIST"],
        ["the same size", START, "state() === 'ready' && val('h') === '1'"],
    ]  # fmt: skip
    with serve(repo, ENGINE) as base:
        walk(base, steps)


def test_a_missing_number_is_not_sent(repo):
    steps = [
        *CANTILEVER,
        ["empty",
         "put('loads.tip.size', '')",
         "state() === 'refused' && said('loads.tip.size', 'Enter a number')"],
        ["out of range",
         "put('loads.tip.size', '5'); put('amount', '90')",
         "state() === 'refused' && said('amount', '60') && !said('loads.tip.size', '')"],
        ["right", "put('amount', '25')", "ready(2)"],
    ]  # fmt: skip
    with serve(repo, ENGINE) as base:
        walk(base, steps, allow=set())


def test_a_failed_save_and_a_lost_studio_keep_what_was_typed(repo):
    gone = "window.real = window.fetch; window.fetch = () => Promise.reject(new TypeError('gone'));"
    broken = "window.fetch = async (u, o) => String(u).endsWith('/revisions') ? new Response('{}', { status: 500 }) : real(u, o);"  # noqa: E501
    typed = "val('loads.tip.size')"
    steps = [
        *CANTILEVER,
        ["gone", gone + "put('loads.tip.size', '55')", "state() === 'error' && !q('#lost').hidden"],
        ["how to start it",
         "",
         "q('#lost').textContent.includes('uv run --extra studio trabec studio')"],
        ["kept", "", f"{typed} === '55' && q('#review').disabled"],
        ["by itself", "window.fetch = window.real", "ready(2) && q('#lost').hidden"],
        ["a failure", broken + "put('loads.tip.size', '66')",
         f"state() === 'error' && {typed} === '66' && q('#lost').hidden"],
        ["again",
         "window.fetch = window.real; press('Try again')",
         f"ready(3) && {typed} === '66'"],
    ]  # fmt: skip
    with serve(repo, ENGINE) as base:
        walk(base, steps, allow=set())


@pytest.mark.parametrize(("choice", "size", "rev"), [("Keep mine", "33", "3"),
                                                     ("Take the other window's", "44", "2")])  # fmt: skip  # noqa: E501
def test_another_window_changed_the_same_conditions(repo, choice, size, rev):
    other = """const url = "/api/drafts/" + location.hash.split("/")[2];
      fetch(url).then(r => r.json()).then(d => { d.form.loads.tip.force.magnitude_N = 44;
        return fetch(url + "/revisions", { method: "POST", headers: { "content-type": "application/json" },
          body: JSON.stringify({ base_rev: 1, form: d.form }) }); }).then(() => { window.other = true; });"""  # noqa: E501
    steps = [
        *CANTILEVER,
        ["the other window", other, "window.other"],
        ["said",
         "put('loads.tip.size', '33')",
         "state() === 'error' && q('.status').textContent.includes('another window')"],
        ["chosen",
         f"press({json.dumps(choice)})",
         f"ready({rev}) && val('loads.tip.size') === '{size}'"],
    ]  # fmt: skip
    with serve(repo, ENGINE) as base:
        walk(base, steps)


def test_leaving_at_once_loses_nothing(repo):
    steps = [
        *CANTILEVER,
        ["left",
         "put('loads.tip.size', '81'); window.was = location.hash; location.hash = '#/'",
         "q('[data-example]')"],
        ["back", "location.hash = window.was", "ready(2) && val('loads.tip.size') === '81'"],
    ]  # fmt: skip
    with serve(repo, ENGINE) as base:
        walk(base, steps, allow=set())
    (revisions,) = drafts(repo).values()
    assert len(revisions) == 2


def test_loads_and_supports_are_added_and_removed(repo):
    steps = [
        *CANTILEVER,
        ["a force", "press('Add a force')", "ready(2) && at('loads.load1') "
         "&& at('loads.load1.region').contains(document.activeElement)"],
        ["a direction",
         "put('loads.load1.dir', 'other'); put('loads.load1.az', '45'); put('loads.load1.el', '10')",  # noqa: E501
         "ready(3)"],
        ["a support", "press('Add a support')", "ready(4) && at('supports[1]')"],
        ["away",
         "at('supports[1]').querySelector('.end button').click()",
         "ready(5) && !at('supports[1]')"],
        ["heat",
         "put('physics', 'conduction')",
         "at('loads').textContent.includes('Not used') && !at('loads.tip')"],
        ["the start",
         "q('#reset').click()",
         "state() === 'ready' && at('loads.tip') && !at('loads.load1')"],
    ]  # fmt: skip
    with serve(repo, ENGINE) as base:
        walk(base, steps)


def test_what_the_file_fixes_is_listed_and_not_offered(repo):
    steps = [
        *OPEN,
        ["the drone", "", "q('[data-example=drone_frame]')"],
        ["open", "q('[data-example=drone_frame]').click()", "state() === 'ready'"],
        ["listed",
         "",
         "q('#locked li') && !q('#locked input') && !at('supports[0]') "
         "&& at('physics').querySelector('select').disabled"],
        ["another value is saved", "put('amount', '10')", "ready(2)"],
    ]  # fmt: skip
    with serve(repo, ENGINE) as base:
        walk(base, steps, allow=set())


def test_the_form_works_without_the_3d_view(repo):
    none = "HTMLCanvasElement.prototype.getContext = () => null; console.error = () => {};"
    steps = [
        *CANTILEVER[:-1],
        ["the form alone", none + "q('[data-example=cantilever]').click()",
         "state() === 'ready' && q('#main').innerText.includes('cannot show the 3D view')"],
        ["it saves", "put('loads.tip.size', '9')", "ready(2)"],
    ]  # fmt: skip
    with serve(repo, ENGINE) as base:
        walk(base, steps)


def test_the_keyboard_is_enough(repo):
    on = "document.activeElement"
    size = f"{on}.closest('[data-field=\"loads.tip.size\"]')"
    # Tab until the focus is where `there` is true: the driver's keys, one step each
    steps = [
        *OPEN,
        ["the cards", "", "q('[data-example]')"],
        ["the first card", "q('#pick h1').focus()", f"{on}.localName === 'h1'"],
        ["on it",
         "key:Tab",
         f"{on}.dataset.example === 'cantilever' && {on}.matches(':focus-visible')"],
        ["opened", "key:Enter", f"state() === 'ready' && {on}.localName === 'h1'"],
        ["into the form",
         "at('loads.tip.region').querySelector('select').focus()",
         f"{on}.localName === 'select'"],
        ["marking it on the part", "key:Tab", f"{on}.matches('.pick')"],
        ["the next field", "key:Tab", size],
        ["all of it is chosen", f"{on}.select()", size],
        ["typed", "key:7", f"{on}.value === '7'"],
        ["saved", "", "ready(2)"],
        ["the button", "q('#review').focus()", f"{on}.id === 'review'"],
        ["pressed", "key:Enter", "q('dialog[open]')"],
        ["closed", "key:Escape", f"!q('dialog') && {on}.id === 'review'"],
    ]  # fmt: skip
    with serve(repo, ENGINE) as base:
        walk(base, steps, allow=set())


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_screens_fit_and_read_well(repo, lang):
    """Sideways scrolling, names, contrast, focus, sizes for a finger: the dashboard's own checks."""  # noqa: E501
    past_run(repo, "r20261226T100000Zaaaaaa", "cantilever", "done", 1_798_279_200)
    with serve(repo, ENGINE, lang) as base:
        jobs = [{"key": f"{name}-{size['width']}-{dark}", "hash": hash, "scenario": "none",
                 "dark": dark, "focus": not dark, "wait": wait, **size}
                for name, hash, wait in (("pick", "#/", None), ("draft", new_draft(base, "wall_bracket"), "conditions"))  # noqa: E501
                for size in (PC, PHONE) for dark in (False, True)]  # fmt: skip
        pages = shots.visit(base, jobs, {"none": {"bodies": {}}}, None, browsers=1, tabs=2)
    found = {p["key"]: p["findings"] for p in pages if p["findings"]}
    assert not found, json.dumps(found, indent=1, ensure_ascii=False)


@pytest.mark.parametrize("size", [PC, PHONE], ids=["pc", "phone"])
def test_no_stop_of_the_keyboard_is_covered(repo, size):
    """The picture and the foot stay in place while the form scrolls: neither hides the focus."""
    clear = "!window.__t.stop().findings.length"
    steps = [
        *CANTILEVER,
        ["the top", "q('#conditions h1').focus()", "document.activeElement.localName === 'h1'"],
        *([f"stop {i + 1}", "key:Tab", clear] for i in range(24)),
    ]
    with serve(repo, ENGINE) as base:
        walk(base, steps, allow=set(), **size)


def new_draft(base: str, example: str) -> str:
    import urllib.request

    ask = urllib.request.Request(f"{base}/api/drafts", json.dumps({"example": example}).encode(),
                                 {"content-type": "application/json", "origin": base})  # fmt: skip
    with urllib.request.urlopen(ask, timeout=30) as answer:
        return f"#/draft/{json.load(answer)['id']}"


def test_the_engine_itself_draws_and_refuses(repo):
    steps = [
        *CANTILEVER,
        ["drawn", "", "q('#stage canvas') && !q('.strip:not([hidden])')"],
        ["out of its plane",
         "put('loads.tip.dir', '+x')",
         "state() === 'refused' "
         "&& [...document.querySelectorAll('.ferr .detail')].some(e => e.textContent.includes('plane'))"],  # noqa: E501
        ["at the plane", "", "at('loads.tip.plane').querySelector('.ferr .detail')"],
        ["the old picture", "", "q('.strip:not([hidden])')"],
        ["in it again",
         "put('loads.tip.dir', '+y')",
         "state() === 'ready' && !q('.ferr .detail') && !q('.strip:not([hidden])')"],
    ]  # fmt: skip
    with serve(repo, REAL) as base:
        walk(base, steps)


# ---- the review of the first round -----------------------------------------------------------


def opened(base: str, example: str) -> list:
    """The conditions of a new draft of `example`, on a page that starts elsewhere."""
    there = new_draft(base, example)
    return [
        *OPEN,
        ["the conditions", f"location.hash = {json.dumps(there)}", "state() === 'ready'"],
    ]


def test_a_load_says_how_its_cases_multiply_it(repo):
    thrust, short = "at('loads.thrust_0')", "at('loads.thrust_0').querySelector('.sum').textContent"
    with serve(repo, ENGINE) as base:
        steps = [
            *opened(base, "drone_frame"),
            ["the factors", "",
             f"{thrust}.textContent.includes('1.6 and 15 times this force: 1.6 N and 15 N')"],
            ["shut", "", f"{short}.includes('×1.6') && {short}.includes('×15')"],
            ["while typing", "put('loads.thrust_0.size', '15')",
             f"state() === 'busy' && {thrust}.textContent.includes('24 N and 225 N')"],
            ["no number", "put('loads.thrust_0.size', '')",
             f"{thrust}.textContent.includes('1.6 and 15 times this force.')"],
            ["read with the field", "", "(() => { const i = at('loads.thrust_0.size')"
             ".querySelector('input'); return i.getAttribute('aria-describedby').split(' ')"
             ".some(n => document.getElementById(n).textContent.includes('15 times')); })()"],
            ["the couple", "",
             "q('#locked').textContent.includes('150 times this couple: 150 N·mm on each part.')"],
            ["a load used as it is", "", "!at('loads.crash_0').textContent.includes('times')"],
            ["Korean", "q('[lang=ko]').click()",
             f"{thrust}.textContent.includes('1.6배') && q('#locked').textContent.includes('150배')"
             " && q('#locked').textContent.includes('부위마다 150 N·mm')"],
        ]  # fmt: skip
        walk(base, steps, allow=set())


def test_the_arrows_are_spoken_of_only_beside_a_picture(repo):
    note = "q('#balance')?.checkVisibility()"
    slow = """window.real = window.fetch; window.fetch = async (u, o) => {
      if (/scene[.]json|preview/.test(String(u))) await new Promise(ok => { window.go = ok; });
      return real(u, o); };"""
    none = "HTMLCanvasElement.prototype.getContext = () => null; console.error = () => {};"
    with serve(repo, ENGINE) as base:
        there = json.dumps(new_draft(base, "drone_frame"))
        steps = [
            *OPEN,
            ["nothing drawn yet", f"{slow} location.hash = {there}",
             f"window.go && q('#stage canvas') && state() === 'busy' && !{note}"],
            ["drawn", "window.fetch = real; go()", f"state() === 'ready' && {note}"],
        ]  # fmt: skip
        walk(base, steps, allow=set())
        steps = [*OPEN, ["no 3D view", f"{none} location.hash = {there}",
                         f"state() === 'ready' && !{note}"]]  # fmt: skip
        walk(base, steps, allow=set())


@pytest.mark.parametrize("size", [PC, PHONE], ids=["pc", "phone"])
def test_a_free_body_says_why_its_arrows_differ(repo, size):
    note = "[...document.querySelectorAll('#balance')].filter(e => e.checkVisibility())"
    beside = (
        "(() => { const a = q('.outline #balance').getBoundingClientRect(); "
        "return a.top > 0 && a.bottom <= innerHeight; })()"
    )
    with serve(repo, ENGINE) as base:
        held = new_draft(base, "wall_bracket")
        steps = [
            *opened(base, "drone_frame"),
            ["said", "", f"{note}.length === 1 && {note}[0].innerText === "
             "'This part is not held, so its own inertia balances the loads. The arrows show each "
             "load together with that inertia, so their numbers differ from the ones you enter.'"],
            ["next to the picture", "scrollTo(0, 0)", beside],
            ["Korean", "q('[lang=ko]').click()", f"{note}[0].innerText.includes('관성을 더한 값')"],
            ["a part that is held", f"location.hash = {json.dumps(held)}",
             f"ready(1) && q('#conditions').dataset.draft === {json.dumps(held.split('/')[-1])} "
             f"&& !{note}.length"],
        ]  # fmt: skip
        walk(base, steps, allow=set(), **size)


@pytest.mark.parametrize("example", ["cantilever", "heat_sink"])
def test_the_loads_say_what_a_load_case_is(repo, example):
    said = "Load cases, named in the legend and in the result, combine these loads."
    with serve(repo, ENGINE) as base:
        steps = [
            *opened(base, example),
            ["all of the loads", "q('[data-key=loads]').click()", "at('loads').checkVisibility()"],
            ["said once", "", f"at('loads').innerText.split({json.dumps(said)}).length === 2"],
            ["Korean", "q('[lang=ko]').click()", "at('loads').innerText.includes('하중 조건은')"],
        ]
        walk(base, steps, allow=set())


def test_the_legend_uses_the_words_of_the_page(repo):
    """The research dashboard keeps its own (tests/dashboard/test_viewer_words_js.py)."""
    legend = "q('#stage .v3d-legend').innerText"
    both = "for (const e of document.querySelectorAll('.under input')) e.click()"
    with serve(repo, REAL) as base:
        steps = [
            *opened(base, "wall_bracket"),
            ["the layers", both, "/solid/.test(q('#stage').dataset.layers)"],
            ["a swing is no limit", "", f"/usually swings/.test({legend}) && !/may swing/.test({legend})"],  # noqa: E501
            ["Korean", "q('[lang=ko]').click()", f"/보통/.test({legend}) "
             f"&& /채우는 곳/.test({legend}) && !/고체/.test({legend}) "
             "&& /채우는 곳/.test(q('.under').innerText)"],
        ]  # fmt: skip
        walk(base, steps, allow=set())


def test_a_load_also_used_as_it_is_names_that_too(repo):
    with serve(repo, ENGINE) as base:
        said = "0.5, 1 and 2 times this heat: 1 W, 2 W and 4 W."
        steps = [
            *opened(base, "heated_bracket"),
            ["all three", "", f"at('loads.heat').textContent.includes('{said}')"],
        ]
        walk(base, steps, allow=set())


# Everything the page says, folded or not, and what a screen reader is told; the engine's own words
# (.detail under a refusal) are not the page's.
JARGON = (
    r"/voxel|SIMP|sigma|\u03c3|volume fraction|elasticity|conduction"
    r"|(?<![A-Za-z])h(?![A-Za-z])|복셀|시그마|부피 분율/i"
)
SAID = """window.HIST.said = () => {
  const own = document.body.cloneNode(true), told = [];
  for (const e of own.querySelectorAll(".detail, script, style")) e.remove();
  const walk = document.createTreeWalker(own, NodeFilter.SHOW_TEXT);
  while (walk.nextNode()) told.push(walk.currentNode.data);
  for (const e of own.querySelectorAll("[aria-label], [title]"))
    told.push(e.getAttribute("aria-label") || "", e.getAttribute("title") || "");
  return told;
};
window.jargon = () => HIST.said().filter(s => JARGON.test(s));
window.plain = () => HIST.said().length > 50 && !jargon().length;""".replace("JARGON", JARGON)


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize(("example", "said"), [("wall_bracket", "30°"), ("heat_sink", "W")])
def test_the_page_and_its_legend_use_plain_words(repo, lang, example, said):
    legend = "q('#stage .v3d-legend')"
    with serve(repo, REAL, lang) as base:
        steps = [
            *opened(base, example),
            ["the legend", "", f"{legend} && {legend}.textContent.includes('{said}')"],
            [
                "it is looked for",
                SAID + "document.body.append(h1 = document.createElement('h1')); "
                "h1.id = 'bad'; h1.textContent = 'the h of it, σ'",
                "jargon().join() === 'the h of it, σ'",
            ],
            ["plain", "q('#bad').remove()", "plain()"],
            ["too fine", "put('h', '0.1')", "state() === 'refused' && said('h', '200,000')"],
            ["plain as well", "", "plain()"],
            ["not on offer", "put('h', '5.3')", "state() === 'refused' && said('h', '4')"],
            ["and plain", "", "plain()"],
        ]
        walk(base, steps)


FAILING = """window.real = window.fetch; window.failing = true;
window.fetch = async (u, o) => String(u) === "/api/runs" && window.failing
  ? new Response("{}", { status: 500 }) : real(u, o);"""


def test_past_runs_that_cannot_be_read_say_so_and_come_back(repo):
    past_run(repo, "r20261226T100000Zaaaaaa", "cantilever", "done", 1_798_279_200)
    elsewhere = [*OPEN, ["away", "location.hash = '#/other'", "q('.gone')"]]
    error = "q('#past [role=alert]') && !q('#past').hidden && !q('.runs a')"
    steps = [
        *elsewhere,
        ["they fail", FAILING + "location.hash = '#/'", f"q('[data-example]') && {error}"],
        ["again, still not", "press('Try again')", error],
        ["again", "window.failing = false; press('Try again')",
         "q('.runs a') && !q('#past [role=alert]')"],
    ]  # fmt: skip
    alone = [*steps[:-2], ["by itself", "window.failing = false",
                           "q('.runs a') && !q('#past [role=alert]')"]]  # fmt: skip
    with serve(repo, ENGINE) as base:
        walk(base, steps)
        walk(base, alone)


def test_a_save_whose_answer_was_lost_is_not_another_windows(repo):
    lost = """window.real = window.fetch; window.lost = 0; window.fetch = async (u, o) => {
      const r = await real(u, o);
      if (String(u).endsWith("/revisions") && !window.lost++) throw new TypeError("cut off");
      return r; };"""
    steps = [
        *CANTILEVER,
        ["it landed", lost + "put('loads.tip.size', '50')", "state() === 'error' && window.lost"],
        ["the next", "put('loads.tip.size', '90')", "ready(3) && val('loads.tip.size') === '90'"],
    ]
    with serve(repo, ENGINE) as base:
        walk(base, steps)


def test_edits_wait_for_a_rest_of_600_ms(repo):
    typed = "".join(f"setTimeout(() => put('loads.tip.size', '{v}'), {ms});"
                    for v, ms in (("12", 1), ("13", 300), ("14", 600), ("15", 900)))  # fmt: skip
    steps = [
        *CANTILEVER,
        ["still typing", typed, "val('loads.tip.size') === '15'"],
        ["one revision", "", "ready(2)"],
    ]
    with serve(repo, ENGINE) as base:
        walk(base, steps, allow=set())
    ((id, revisions),) = drafts(repo).items()
    assert len(revisions) == 2
    assert "-15" in (repo / "build/studio/drafts" / id / revisions[-1]).read_text()


def test_a_late_preview_does_not_replace_a_newer_one(repo):
    """The late answer comes even though its request was given up: as from a slow server."""
    slow = """const real = window.fetch; window.fetch = async (u, o) => {
      if (!String(u).endsWith("/preview") || JSON.parse(o.body).h_mm !== 2) return real(u, o);
      const r = await real(u, { ...o, signal: undefined });
      window.held = true;
      await new Promise(ok => setTimeout(ok, 2500));
      setTimeout(() => { window.after = true; }, 500);
      return r; };"""
    now = "state() === 'ready' && q('.status').textContent.includes('192 cells')"
    steps = [
        *CANTILEVER,
        ["the first is late", slow + "put('h', '2')", "window.held"],
        ["another", "put('h', '5')", now],
        ["it stands", "", f"window.after && {now}"],
    ]
    with serve(repo, ENGINE) as base:
        walk(base, steps, allow=set())


def test_conditions_that_are_gone_say_so_and_keep_what_was_typed(repo):
    """The studio keeps the newest drafts only: another window may have made this one the oldest."""
    gone = """const real = window.fetch, id = q("#conditions").dataset.draft;
      window.fetch = (u, o) => real(String(u).replace(id, "d20200101T000000-000000"), o);"""
    foot = "q('.foot')"
    said = (
        "state() === 'error' && val('loads.tip.size') === '77' "
        f"&& {foot}.textContent.includes('These conditions are not here') "
        f"&& {foot}.querySelector('a[href=\"#/\"]') && !{foot}.textContent.includes('Try again')"
    )
    steps = [
        *CANTILEVER,
        ["a save", gone + "put('loads.tip.size', '77')", said],
        ["back", f"{foot}.querySelector('a').click()", "q('[data-example]')"],
    ]
    with serve(repo, ENGINE) as base:
        walk(base, steps)
        walk(base, [*CANTILEVER, ["a check", gone + "put('h', '5')",
                                  f"state() === 'error' && {foot}.querySelector('a') "
                                  f"&& {foot}.textContent.includes('not here')"]])  # fmt: skip


@pytest.mark.parametrize("size", [PC, PHONE], ids=["pc", "phone"])
def test_the_preview_is_always_called_one(repo, size):
    with serve(repo, ENGINE) as base:
        walk(base, [*CANTILEVER, ["said", "", "/preview/i.test(q('.under').innerText)"]], **size)


def test_a_refused_change_keeps_the_last_picture_dimmed(repo):
    dim = "Number(getComputedStyle(q('.v3d-stage canvas')).opacity)"
    steps = [
        *CANTILEVER,
        ["drawn", "import('/stage.js').then(m => m.viewer()).then(v => { window.view = v; })",
         f"window.view && view.sceneDoc && {dim} === 1"],
        ["refused", "put('loads.tip.dir', '+x')", "state() === 'refused' && view.sceneDoc "
         f"&& {dim} < 0.7 && q('.strip').innerText === 'Picture of the last conditions that passed'"],  # noqa: E501
        ["right again", "put('loads.tip.dir', '+y')",
         f"state() === 'ready' && {dim} === 1 && !q('.strip:not([hidden])')"],
        ["refused at once", "put('loads.tip.dir', '+x')", "state() === 'refused'"],
        ["opened anew", "location.reload()", "document.readyState === 'complete' && !window.HIST"],
        ["never one", START, "state() === 'refused' "
         "&& q('.strip').innerText.includes('once the conditions pass')"],
    ]  # fmt: skip
    with serve(repo, REAL) as base:
        walk(base, steps)


def test_the_policy_lets_the_whole_page_work(repo):
    """The driver hears of every violation as an error of the console (the test below)."""
    save = """q("#stage canvas").toBlob(b => { const a = document.createElement("a");
      a.href = URL.createObjectURL(b); a.download = "x.png"; a.click(); window.saved = true; });"""
    has = "fetch('/').then(r => { window.policy = r.headers.get('content-security-policy'); })"
    steps = [
        *OPEN,
        ["the policy", has, "(window.policy || '').includes('sha256-')"],
        ["the typeface", "", "document.fonts.check('14px \"Pretendard Variable\"')"],
        ["the first script ran", "localStorage.setItem('trabec-theme', 'dark'); location.reload()",
         "document.documentElement.dataset.theme === 'dark' && !window.HIST"],
        *CANTILEVER,
        ["drawn", "", "q('#stage canvas') && !q('.strip:not([hidden])')"],
        ["the picture is saved", save, "window.saved"],
    ]  # fmt: skip
    with serve(repo, REAL) as base:
        walk(base, steps, allow=set())


def test_the_policy_stops_a_script_that_is_not_the_pages(repo):
    put = """const s = document.createElement("script"); s.textContent = "window.bad = true";
      document.body.append(s); window.tried = true;"""
    job = {"key": "walk", "hash": "#/", "scenario": "none", "dark": False, "focus": False,
           "wait": None, **PC, "steps": [*OPEN, ["tried", put, "window.tried && !window.bad"]]}  # fmt: skip  # noqa: E501
    with serve(repo, ENGINE) as base:
        (page,) = shots.visit(base, [job], {"none": {"bodies": {}}}, None, browsers=1, tabs=1)
    (found,) = page["findings"]
    assert found["check"] == "console" and "Content Security Policy" in found["detail"]


# ---- a part of the reader's own --------------------------------------------------------------

# presses the mouse on the picture at shares of its size, drags to another point and lets go
DRAG = """window.drag = (...at) => { const c = q('#stage canvas'), r = c.getBoundingClientRect();
  const say = (what, [x, y], buttons) => c.dispatchEvent(new PointerEvent(what, { bubbles: true, cancelable: true,
    pointerId: 1, isPrimary: true, pointerType: 'mouse', button: 0, buttons, clientX: r.left + x * r.width, clientY: r.top + y * r.height }));
  say('pointerdown', at[0], 1); for (const p of at.slice(1)) say('pointermove', p, 1); say('pointerup', at.at(-1), 0); };
window.tap = (place, words) => [...at(place).querySelectorAll('button')].find(b => b.textContent === words).click();
"""  # noqa: E501
BOX = [
    *OPEN,
    ["the ways", DRAG, "q('#new-box') && q('#open-stl') && q('#open-file')"],
    [
        "no size",
        "q('#box-x').value = ''; q('#new-box').click()",
        "q('#pick .ferr').innerText.includes('three sizes')",
    ],  # noqa: E501
    [
        "a box",
        "q('#box-x').value = '80'; q('#new-box').click()",
        "ready(1) && val('size.0') === '80'",
    ],  # noqa: E501
]


def newest(repo: Path) -> dict:
    (folder,) = (repo / "build/studio/drafts").iterdir()
    last = max(folder.glob("r*.yaml"), key=lambda p: int(p.stem[1:]))
    return yaml.safe_load(last.read_text())


def test_a_box_of_the_readers_own_from_its_size_to_its_loads(repo):
    steps = [
        *BOX,
        ["larger", "put('size.2', '50')", "ready(2)"],
        ["mark", "tap('loads.load1.region', 'Mark it on the part')",
         "!q('.hint').hidden && 'picking' in q('#stage').dataset"],
        ["not beside it", "drag([.02, .02], [.03, .03])", "!q('.hint').hidden"],
        ["dragged", "drag([.45, .45], [.5, .5])",
         "ready(3) && q('.hint').hidden && val('loads.load1.region') === 'area1' "
         "&& val('roles.face_+x') === 'design' && val('roles.area1') === 'keep_solid'"],  # noqa: E501
        ["again", "tap('loads.load1.region', 'Mark it on the part')", "!q('.hint').hidden"],
        ["the same place moves", "drag([.5, .5])",
         "ready(4) && val('loads.load1.region') === 'area1' && !at('areas.area2')"],
        ["escape", "tap('areas', 'Mark a place on the part')", "!q('.hint').hidden"],
        ["gone", "dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))",
         "q('.hint').hidden && !('picking' in q('#stage').dataset)"],
        ["in numbers", "tap('areas', 'Enter a place in numbers')", "ready(5) && at('areas.area2')"],
        ["empty", "put('roles.area2', 'keep_out')", "ready(6)"],
        ["a second load", "press('Add a force')", "ready(7) && at('loads.load2') && at('cases.case2')"],  # noqa: E501
        ["both at once", "put('cases.case2.of.load1', '0.5')", "ready(8)"],
        ["steel", "put('material.which', 'steel')", "ready(9) && val('material.E0') === '200000'"],
        ["none", "put('cases.case2.of.load1', '0'); put('cases.case2.of.load2', '0')",
         "state() === 'refused' && said('cases.case2', 'factor other than 0')"],
        ["one", "put('cases.case2.of.load2', '2')", "ready(10)"],
        ["Korean", "q('[lang=ko]').click()", "at('size').innerText.includes('부품의 크기') "
         "&& at('areas.area2').innerText.includes('위치 2') && at('cases').innerText.includes('하중 조건')"],  # noqa: E501
        ["reload", "location.reload()", "document.readyState === 'complete' && !window.HIST"],
        ["the same", START, "ready(10) && val('size.2') === '50' && val('cases.case2.of.load2') === '2'"],  # noqa: E501
    ]  # fmt: skip
    with serve(repo, REAL) as base:
        walk(base, steps)
    raw = newest(repo)
    assert raw["geometry"]["source"]["max_mm"] == [80, 40, 50]
    assert (
        raw["roles"]["keep_out"] == ["area2"]
        and "face_+x" not in raw["roles"]["keep_solid"]
        and "area1" in raw["roles"]["keep_solid"]
    )
    assert raw["cases"]["case2"] == {"mean": {"load2": 2}, "weight": 1}


def test_an_stl_is_opened_and_marked(repo):
    text = base64.b64encode(cube(0.0, 40.0)).decode()
    choose = (f"const d = new DataTransfer(); d.items.add(new File([Uint8Array.from(atob('{text}'), c => c.charCodeAt(0))], 'my cube.stl'));"  # noqa: E501
              "const f = q('#stl-file'); f.files = d.files; f.dispatchEvent(new Event('change'));")  # fmt: skip  # noqa: E501
    steps = [
        *OPEN,
        ["the ways", DRAG, "q('#open-stl')"],
        ["opened", choose, "ready(1) && q('h1').textContent === 'my cube' "
         "&& val('scale') === '1' && at('scale').innerText.includes('40 × 40 × 40')"],
        ["no plates beside it", "", "![...document.querySelectorAll('option')].some(o => o.value.startsWith('face_'))"],  # noqa: E501
        ["mark", "tap('supports[0].region', 'Mark it on the part')", "!q('.hint').hidden"],
        ["marked", "drag([.4, .5])", "ready(2) && val('supports[0].region') === 'area1'"],
        ["no marking while it grows", "window.was = [val('h'), val('areas.area1.y')]; put('scale', '2')",  # noqa: E501
         "document.querySelector('.pick').disabled"],
        ["all of it is larger", "", "ready(3) && at('scale').innerText.includes('80 × 80 × 80') "
         "&& Number(val('h')) === 2 * was[0] && Number(val('areas.area1.y')) === 2 * was[1] && !q('.pick').disabled"],  # noqa: E501
        ["inches", "put('scale', '25.4')", "ready(4) && at('scale').innerText.includes('1,016')"],
        ["back", "put('scale', '1')", "ready(5) && val('h') === was[0] && val('areas.area1.y') === was[1]"],  # noqa: E501
    ]  # fmt: skip
    with serve(repo, REAL) as base:
        walk(base, steps)


def test_another_finger_does_not_end_the_marking(repo):
    other = """const c = q('#stage canvas'), r = c.getBoundingClientRect(), say = window.say = (what, id, x, y, buttons) =>
      c.dispatchEvent(new PointerEvent(what, { bubbles: true, pointerId: id, isPrimary: id === 1, pointerType: 'touch',
        button: 0, buttons, clientX: r.left + x * r.width, clientY: r.top + y * r.height }));
      say('pointerdown', 1, .5, .5, 1); say('pointermove', 2, .02, .02, 1); say('pointerup', 2, .02, .02, 0);"""  # noqa: E501
    steps = [
        *BOX,
        ["mark", "tap('loads.load1.region', 'Mark it on the part')", "!q('.hint').hidden"],
        ["a second finger", other, "!q('.hint').hidden"],
        ["the first lets go", "say('pointerup', 1, .5, .5, 0)", "ready(2) && at('areas.area1')"],
    ]
    with serve(repo, REAL) as base:
        walk(base, steps)


def test_the_ways_to_begin_fit_a_phone(repo):
    fits = "document.documentElement.scrollWidth <= innerWidth"
    with serve(repo, REAL) as base:
        walk(base, [*BOX, ["fits", "", fits], ["the first screen", "location.hash = '#/'",
                    f"q('#new-box') && {fits}"]], **PHONE)  # fmt: skip


# ---- the bench: tools, the tree, the card and the tags ---------------------------------------

SHOWN = "[...document.querySelectorAll('.conditions .fld')].filter(e => e.checkVisibility()).map(e => e.dataset.field)"  # noqa: E501


def test_a_tool_and_a_press_place_each_kind_of_condition(repo):
    tool = "q('[data-tool={}]').click()"
    held = "!q('.hint').hidden && q('[data-tool={}]').ariaPressed === 'true'"
    steps = [
        *BOX,
        ["the heat tool waits", "", "q('[data-tool=heat]').disabled && !q('[data-tool=force]').disabled"],  # noqa: E501
        ["empty", tool.format("empty"), held.format("empty")],
        ["a hole all the way through", "drag([.5, .35])",
         "ready(2) && val('roles.area1') === 'keep_out' && val('areas.area1.z') === '0'"],
        ["support", tool.format("support"), held.format("support")],
        ["the whole side", "drag([.45, .6])",
         "ready(3) && val('supports[1].region') === 'face_-y' && q('.hint').hidden"],
        ["its fields alone", "", f"{SHOWN}.every(f => f.startsWith('supports[1]'))"],
        ["force", tool.format("force"), held.format("force")],
        ["put down again", tool.format("force"), "q('.hint').hidden"],
        ["taken again", tool.format("force"), held.format("force")],
        ["a patch", "drag([.55, .45], [.58, .46])", "ready(4) && val('loads.load2.region') === 'area2'"],  # noqa: E501
        ["in the tree", "", "q('[data-key=\"areas.area1\"] .chip.empty') && q('[data-key=\"loads.load2\"]')"],  # noqa: E501
        ["a setting", tool.format("amounts"), f"{SHOWN}.join() === 'amount,h,device'"],
    ]  # fmt: skip
    with serve(repo, REAL) as base:
        walk(base, steps)


def test_the_tree_the_picture_and_the_card_show_one_choice(repo):
    now = "(q('.node[aria-current]')?.dataset.key ?? null)"
    steps = [
        *BOX,
        ["a load first", "", f"{now} === 'loads.load1' && q('.tag.force[data-on]')"],
        ["from the tree", "q('[data-key=\"supports[0]\"]').click()",
         f"{now} === 'supports[0]' && at('supports[0]').contains(document.activeElement)"],
        ["from the picture", "drag([.6, .5]); drag([.62, .3])", f"{now} !== 'supports[0]'"],
        ["from a tag", "q('.tag.held').click()", f"{now} === 'supports[0]'"],
        ["closed", "q('.shut').click()", f"{now} === null && q('.conditions').hidden "
         "&& document.activeElement.dataset.key === 'supports[0]'"],
        ["wrong", "put('h', '')", "state() === 'refused' && q('[data-key=amounts] .need')"],
        ["led there", "press('Show the field')",
         f"{now} === 'amounts' && at('h').contains(document.activeElement)"],
        ["right", "put('h', '5')", "state() === 'ready' && !q('.need')"],
    ]  # fmt: skip
    with serve(repo, REAL) as base:
        walk(base, steps)


def test_a_force_is_typed_on_the_part(repo):
    typed = "const i = q('.tag.force input'); i.focus(); i.value = '250'; i.dispatchEvent(new Event('input', { bubbles: true }))"  # noqa: E501
    steps = [
        *BOX,
        ["typed", typed, "ready(2) && val('loads.load1.size') === '250'"],
        ["in the tree", "", "q('[data-key=\"loads.load1\"] .sum').textContent === '250 N'"],
        ["and back", "document.activeElement.blur(); put('loads.load1.size', '70')",
         "ready(3) && q('.tag.force input').value === '70'"],
        ["it stands by its arrow", "", "(() => { const a = q('.tag.force').getBoundingClientRect(), "  # noqa: E501
         "b = q('#stage').getBoundingClientRect(); return a.left > b.left && a.right < b.right && a.top > b.top; })()"],  # noqa: E501
        ["one number", "", "getComputedStyle(q('.v3d-labels')).visibility === 'hidden'"],
    ]  # fmt: skip
    with serve(repo, REAL) as base:
        walk(base, steps)


@pytest.mark.parametrize("size", [PC, {**PC, "width": 1024, "height": 720}], ids=["1280", "1024"])
def test_no_panel_lies_over_another(repo, size):
    apart = """(() => { const r = ['.outline', '.views', '.conditions', '.v3d-legend'].map(s => q(s).getBoundingClientRect());
      return r.every((a, i) => r.every((b, j) => i >= j || a.right <= b.left || b.right <= a.left || a.bottom <= b.top || b.bottom <= a.top))
        && document.documentElement.scrollHeight <= innerHeight; })()"""  # noqa: E501
    with serve(repo, ENGINE) as base:
        for example in ("cantilever", "drone_frame"):
            steps = [*opened(base, example), ["apart", "", apart]]
            if example == "cantilever":  # the window that confirms stands in the middle
                steps += [["asked", "q('#review').click()", "q('#confirm')?.open"],
                          ["in the middle", "", "(() => { const r = q('#confirm').getBoundingClientRect(); "  # noqa: E501
                           "return Math.abs(r.left - (innerWidth - r.right)) < 20; })()"]]  # fmt: skip  # noqa: E501
            walk(base, steps, allow=set(), **size)


def test_the_card_says_what_a_run_computes_on(repo):
    shown = "at('device').innerText"
    tool = "q('[data-tool=amounts]').click()"
    with serve(repo, ENGINE) as base:
        steps = [*opened(base, "cantilever"), ["no GPU", tool, f"{shown}.includes('No NVIDIA GPU')"],  # noqa: E501
                 ["nothing to choose", "", "at('device').querySelector('select').disabled"]]  # fmt: skip  # noqa: E501
        walk(base, steps, allow=set())
    gpu = {"torch": "2.16.0+cu132", "gpus": [{"id": "cuda:0", "name": "NVIDIA Test 9000"}]}
    (repo / "plan.json").write_text(json.dumps({"devices": gpu}))
    asked = (
        "q('#confirm')?.dataset.state === 'ready' && q('#confirm').innerText.includes('on the GPU')"  # noqa: E501
    )
    with serve(repo, ENGINE) as base:
        steps = [
            *opened(base, "cantilever"),
            ["a GPU", tool, f"{shown}.includes('NVIDIA Test 9000') && val('device') === 'cpu'"],
            ["chosen", "put('device', 'cuda:0')", "val('device') === 'cuda:0' && state() === 'ready'"],  # noqa: E501
            ["said before the run", "q('#review').click()", asked],
            ["kept", "location.reload()", "document.readyState === 'complete' && !window.HIST"],
            ["for the next part", START, "state() === 'ready' && val('device') === 'cuda:0'"],
        ]  # fmt: skip
        walk(base, steps, allow=set())


def test_two_forces_at_one_place_have_a_number_each_at_their_own_arrow(repo):
    tag = "q('[data-tag=\"loads.load{}\"]').getBoundingClientRect()"
    steps = [
        *BOX,
        ["another force", "press('Add a force')", "ready(2)"],
        ["at the same place", "put('loads.load2.region', 'face_+x')", "ready(3)"],
        ["both seen", "", f"(() => {{ const a = {tag.format(1)}, b = {tag.format(2)}; return a.bottom <= b.top || b.bottom <= a.top || a.right <= b.left || b.right <= a.left; }})()"],  # noqa: E501
        ["to the side", "put('loads.load2.dir', '+x')", "ready(4)"],
        ["at its own arrow", "", f"{tag.format(2)}.left > {tag.format(1)}.left + 40"],
    ]  # fmt: skip
    with serve(repo, REAL) as base:
        walk(base, steps)


def test_a_tool_waits_for_the_picture(repo):
    """Pressed before there is anything to press on, it would place something by itself."""
    slow = """const real = window.fetch; window.fetch = async (u, o) => { const r = await real(u, o);
      if (String(u).endsWith("/preview")) await new Promise(ok => setTimeout(ok, 2500)); return r; };"""  # noqa: E501
    force = "q('[data-tool=force]')"
    steps = [
        *OPEN,
        ["the cards", slow, "q('[data-example=cantilever]')"],
        ["before the picture", "q('[data-example=cantilever]').click()", f"{force}?.disabled"],
        ["pressed in vain", f"{force}.click(); {force}.click()", "!at('loads.load1')"],
        ["with the picture", "", f"state() === 'ready' && !{force}.disabled && rev() === '1'"],
    ]  # fmt: skip
    with serve(repo, ENGINE) as base:
        walk(base, steps)


def test_a_hole_goes_through_an_opened_shape(repo):
    text = base64.b64encode(cube(0.0, 40.0)).decode()
    choose = (f"const d = new DataTransfer(); d.items.add(new File([Uint8Array.from(atob('{text}'), c => c.charCodeAt(0))], 'cube.stl'));"  # noqa: E501
              "const f = q('#stl-file'); f.files = d.files; f.dispatchEvent(new Event('change'));")  # fmt: skip  # noqa: E501
    steps = [
        *OPEN,
        ["the ways", DRAG, "q('#open-stl')"],
        ["opened", choose, "ready(1)"],
        ["empty", "q('[data-tool=empty]').click()", "!q('.hint').hidden"],
        ["through", "drag([.45, .5])", "!q('.hint') || q('.hint').hidden"],
        ["from one side to the other", "", "(() => { const spans = [...at('areas.area3').querySelectorAll('.span')].map(s => [...s.querySelectorAll('input')].map(i => i.value).join()); return spans.includes('0,40'); })()"],  # noqa: E501
    ]  # fmt: skip
    with serve(repo, REAL) as base:
        walk(base, steps)
