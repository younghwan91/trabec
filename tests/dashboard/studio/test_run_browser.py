"""The studio's page from the confirmation to the result, in a real browser. Each test has its own
studio on a free port with a scratch checkout. Runs are confirmed only there, as "Test script"; the
engine is studio_engine.py except where a test says so. Skipped as test_page_browser.py is."""

from __future__ import annotations

import base64
import json
import re
import shutil
import threading
import time
import urllib.request
from pathlib import Path

import pytest

pytest.importorskip("starlette")
pytest.importorskip("uvicorn")

from tests.dashboard.studio import test_page_browser as page  # noqa: E402
from tests.dashboard.studio.page_server import checkout, serve  # noqa: E402
from tests.dashboard.studio.test_page_browser import (  # noqa: E402
    ABOVE_THE_FOLD,
    CANTILEVER,
    ENGINE,
    LOW,
    OPEN,
    PC,
    PHONE,
    REAL,
    past_run,
    shots,
    walk,
)

pytestmark = page.pytestmark
BY = "Test script"
RESULT = {
    "cases": {
        "down": {"mean": 88.88839, "std": 1e-14, "weight": 1.0, "scale": 968.9},
        "swing": {"mean": 96.25018, "std": 8.21752, "weight": 1.0, "scale": 968.9},
    },
    "stress": {
        "computed": True, "unit": "MPa", "measure": "what the engine measured",
        "caveat": "what it does not know", "strength_note": "no strength claim",
        "samples": 1000, "peak_case": "swing",
        "cases": {
            "down": {"sampled_peak": {"mean": 14.5965, "std": 1e-15}},
            "swing": {"sampled_peak": {"mean": 18.0003, "std": 2.25499}},
        },
    },
}  # fmt: skip
HEAT = {
    "cases": {"hot_spot": {"mean": 122.839, "std": 1.41468, "weight": 1.0, "scale": 3337.7}},
    "stress": {"computed": False, "reason": "not applicable: heat conduction has no stress"},
}
# what the stand-in draws, when a test asks for it: an arrow, a solid and an empty area (at 2.5 mm)
VIEW = {
    "loads": [{"case": "down", "centroid": [60.0, 10.0, 10.0], "force": [0.0, 0.0, -100.0]}],
    "masks": {
        "encoding": "packbits-base64",
        "solid": base64.b64encode(b"\xff" * 8 + b"\0" * 184).decode(),
        "void": base64.b64encode(b"\0" * 184 + b"\xff" * 8).decode(),
    },
}
LAYERS = "(q('#stage')?.dataset.layers || '')"
# what no screen but a result's may say
NUMBERS = (
    r"!/88[.]89|96[.]25|MPa|N·mm|W·K|STL/.test(q('#main').innerText) && !q('a[href*=\"stl\"]')"  # noqa: E501
)
# Frames for longer than a walk may take (170 s: `shots.visit`), in the 300 steps that a page shows.
STEP_S = 0.7
GROWS = [300, STEP_S]
STATE = "q('#run')?.dataset.state"
SAYS = "q('#main').innerText.includes"
NAMED = f"q('#by').value = '{BY}'; q('#by').dispatchEvent(new Event('input', {{ bubbles: true }}))"
WINDOW = [
    *CANTILEVER,
    ["the window", "q('#review').click()", "q('#confirm')?.dataset.state === 'ready'"],
]


@pytest.fixture
def repo(tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("TRABEC_CHROMIUM", page.CHROME)
    return checkout(tmp_path)


def plan(repo: Path, **what) -> None:
    (repo / "plan.json").write_text(json.dumps(what))


def post(base: str, url: str, body: dict) -> dict:
    ask = urllib.request.Request(base + url, json.dumps(body).encode(),
                                 {"content-type": "application/json", "origin": base})  # fmt: skip
    with urllib.request.urlopen(ask, timeout=90) as answer:
        return json.load(answer)


def get(base: str, url: str) -> dict:
    with urllib.request.urlopen(base + url, timeout=30) as answer:
        return json.load(answer)


def start(
    base: str, repo: Path, example: str = "cantilever", h: float | None = None, **what
) -> str:  # noqa: E501
    """The id of a run of a scratch checkout, confirmed by this script. Its engine reads its plan
    when it begins, so the next start waits for that (folder(...)/plan.json) or for its end."""
    plan(repo, **what)
    d = post(base, "/api/drafts", {"example": example})
    url, h = f"/api/drafts/{d['id']}/revisions/1", h or d["start_h_mm"]
    post(base, f"{url}/preview", {"h_mm": h})
    token = post(base, f"{url}/confirm", {"run": {"h_mm": h, "max_iter": 300}})["token"]
    return post(base, "/api/runs", {"token": token, "by": BY})["id"]


def folder(repo: Path, id: str) -> Path:
    return repo / "build/studio/runs" / id


def finished(base: str, repo: Path, **what) -> str:
    id = start(base, repo, **what)
    ended(base, id)
    return id


def until(true, seconds: float = 60.0):
    end = time.monotonic() + seconds
    while not (got := true()):
        assert time.monotonic() < end
        time.sleep(0.02)
    return got


def ended(base: str, id: str) -> dict:
    return until(lambda: r if (r := get(base, f"/api/runs/{id}"))["state"] not in
                 ("queued", "running") else None)  # fmt: skip


# What a page does to have the engine let go: a run that ended by the clock might be over before a
# slow page has seen it at work.
ANOTHER_DRAFT = """fetch('/api/drafts', { method: 'POST',
  headers: { 'content-type': 'application/json' }, body: '{"example": "cantilever"}' })"""


def let_go_at_a_draft(repo: Path, id: str | None = None, more: int = 1) -> None:
    """The engine that holds run `id`, by default the only one, ends once `more` drafts are made."""

    def drafts() -> int:
        return len(list((repo / "build/studio/drafts").glob("d*")))

    enough = drafts() + more

    def end():
        until(lambda: drafts() >= enough, 170)
        (folder(repo, id or runs(repo)[0].parent.name) / "go").touch()

    threading.Thread(target=end, daemon=True).start()


def runs(repo: Path) -> list[Path]:
    return sorted((repo / "build/studio/runs").glob("*/run.json"))


def look(id: str, what: str, *more: str) -> list:
    """The first steps on the page of a run."""
    return [*OPEN, ["the run", "", " && ".join([f"{STATE} === '{what}'", *more])]]


# ---- the confirmation ------------------------------------------------------------------------


def test_the_window_shows_the_engines_summary_and_waits_for_a_name(repo):
    keep = """const real = window.fetch; window.asked = 0; window.fetch = async (u, o) => {
      const r = await real(u, o);
      if (String(u).endsWith("/confirm")) { window.asked++; window.summary = (await r.clone().json()).summary; }
      return r; };"""  # noqa: E501
    go = "q('#confirm .go').disabled"
    steps = [
        *CANTILEVER,
        ["the window",
         keep + "q('#review').focus(); q('#review').click()",
         "q('#confirm[open]')?.dataset.state === 'ready'"],
        ["word for word", "", "q('#confirm pre').textContent === window.summary "
         "&& window.summary.includes('digest of these conditions') && q('#confirm pre').lang === 'en'"],  # noqa: E501
        ["the settings", "", "/2.5 mm/.test(q('#confirm').innerText) && /1,536/.test(q('#confirm').innerText) "  # noqa: E501
         "&& /300/.test(q('#confirm').innerText)"],
        ["no name", "", f"{go} && q('#by').value === '' && q('#by').autocomplete === 'off'"],
        ["a blank is no name",
         "q('#by').value = '  '; q('#by').dispatchEvent(new Event('input', { bubbles: true }))",
         go],
        ["a name", NAMED, f"!{go}"],
        ["the focus stays inside",
         "key:Tab*9",
         "q('#confirm').contains(document.activeElement) || document.activeElement === document.body"],  # noqa: E501
        ["Korean says whose words these are",
         "q('[lang=ko]').click()",
         "/엔진이 영어로/.test(q('#confirm').innerText) && q('#confirm pre').textContent === window.summary "  # noqa: E501
         f"&& q('#by').value === '{BY}'"],
        ["Esc", "key:Escape", "!q('#confirm') && document.activeElement.id === 'review'"],
        ["asked once", "", "window.asked === 1"],
    ]  # fmt: skip
    with serve(repo, ENGINE) as base:
        walk(base, steps, allow=set())
    assert not runs(repo)


def test_two_presses_start_one_run_and_the_browser_keeps_the_name(repo):
    plan(repo, hold=True, steps=[3, 0.05])
    go = "q('#confirm .go')"
    slow = """const real = window.fetch; window.sent = 0; window.fetch = async (u, o) => {
      if (o?.method === "POST" && String(u) === "/api/runs") { window.sent++; await new Promise(ok => setTimeout(ok, 700)); }
      return real(u, o); };"""  # noqa: E501
    steps = [
        *WINDOW,
        ["two presses", f"{slow}{NAMED}; {go}.click(); {go}.click()", f"{go}.disabled"],
        [
            "the run",
            "",
            f"location.hash.startsWith('#/run/') && {STATE} === 'running' && !q('dialog')",
        ],
        ["sent once", "", "window.sent === 1"],
        ["another part", "location.hash = '#/'", "q('[data-example=cantilever]')"],
        *WINDOW[-2:],
        ["the name", "", f"q('#by').value === '{BY}' && !q('#confirm .go').disabled"],
    ]
    with serve(repo, ENGINE) as base:
        walk(base, steps)
    (record,) = runs(repo)
    assert json.loads(record.read_text())["by"] == BY


def test_conditions_changed_in_another_window_start_nothing(repo):
    other = """const url = "/api/drafts/" + location.hash.split("/")[2];
      fetch(url).then(r => r.json()).then(d => { d.form.loads.tip.force.magnitude_N = 44;
        return fetch(url + "/revisions", { method: "POST", headers: { "content-type": "application/json" },
          body: JSON.stringify({ base_rev: 1, form: d.form }) }); }).then(() => { window.other = true; });"""  # noqa: E501
    steps = [
        *WINDOW,
        ["the other window", other, "window.other"],
        ["refused", NAMED + "; q('#confirm .go').click()", "q('#confirm').dataset.state === 'stale'"],  # noqa: E501
        ["said",
         "",
         "/changed/.test(q('#confirm').innerText) && /Nothing was started/.test(q('#confirm').innerText) "  # noqa: E501
         "&& !q('#confirm .go') && q('#confirm').contains(document.activeElement)"],
        ["looked at again",
         "press('Look again')",
         "!q('dialog') && ready(2) && val('loads.tip.size') === '44'"],
    ]  # fmt: skip
    with serve(repo, ENGINE) as base:
        walk(base, steps, allow={"HTTP 409"})
    assert not runs(repo)


def test_an_expired_confirmation_is_asked_for_again(repo):
    old = """const real = window.fetch; window.fetch = (u, o) => {
      if (o?.method === "POST" && String(u) === "/api/runs" && !window.old) { window.old = true;
        o = { ...o, body: JSON.stringify({ ...JSON.parse(o.body), token: "an old one" }) }; }
      return real(u, o); };"""
    steps = [
        *WINDOW,
        ["too late", f"{old}{NAMED}; q('#confirm .go').click()", "q('#confirm').dataset.state === 'stale'"],  # noqa: E501
        ["said", "", "/expired/.test(q('#confirm').innerText)"],
        ["again",
         "press('Look again')",
         f"q('#confirm').dataset.state === 'ready' && q('#by').value === '{BY}'"],
        ["now it starts", "q('#confirm .go').click()", "location.hash.startsWith('#/run/')"],
    ]  # fmt: skip
    with serve(repo, ENGINE) as base:
        walk(base, steps)
    assert len(runs(repo)) == 1


def test_a_refused_name_can_be_corrected(repo):
    bad = "q('#by').value = 'a\\u200bb'; q('#by').dispatchEvent(new Event('input', { bubbles: true })); q('#confirm .go').click()"  # noqa: E501
    steps = [
        *WINDOW,
        ["refused", bad, "q('#by').getAttribute('aria-invalid') === 'true' && !q('#confirm .ferr').hidden "  # noqa: E501
         "&& document.activeElement.id === 'by' && !q('#confirm .go').disabled"],
        ["corrected", NAMED + "; q('#confirm .go').click()", "location.hash.startsWith('#/run/')"],
    ]  # fmt: skip
    with serve(repo, ENGINE) as base:
        walk(base, steps)


def test_a_lost_answer_does_not_say_that_nothing_started(repo):
    lost = """const real = window.fetch; window.fetch = async (u, o) => { const r = await real(u, o);
      if (o?.method === "POST" && String(u) === "/api/runs") throw new TypeError("gone"); return r; };"""  # noqa: E501
    steps = [
        *WINDOW,
        ["lost", f"{lost}{NAMED}; q('#confirm .go').click()", "q('#confirm').dataset.state === 'unknown'"],  # noqa: E501
        ["said", "", "/may have started/.test(q('#confirm').innerText) "
         "&& !/Nothing was started/.test(q('#confirm').innerText)"],
        ["to the runs", "q('#confirm a').click()", "!q('dialog') && q('.runs a')"],
    ]  # fmt: skip
    with serve(repo, ENGINE) as base:
        walk(base, steps)


SLOW_START = """window.real = window.fetch; window.sent = 0; window.fetch = async (u, o) => {
  if (o?.method === "POST" && String(u) === "/api/runs") { window.sent++;
    await new Promise(ok => { window.letGo = ok; });
    if (window.instead) return window.instead(); }
  return real(u, o); };"""
GO = NAMED + "; q('#confirm .go').click()"
STARTING = "q('#confirm[open]')?.dataset.state === 'starting'"


def answer(status: int, body: str) -> str:
    return f"new Response({json.dumps(body)}, {{ status: {status} }})"


def refused(status: int, field: str, words: str = "why") -> str:
    return answer(status, json.dumps({"error": {"field": field, "en": words, "ko": words}}))


def test_the_window_stays_while_a_run_is_being_started(repo):
    plan(repo, hold=True)
    steps = [
        *WINDOW,
        ["on its way", SLOW_START + GO, f"{STARTING} && window.letGo"],
        ["no way to close", "[...document.querySelectorAll('#confirm button')].find(b => b.textContent === 'Close').click()",  # noqa: E501
         f"{STARTING} && [...document.querySelectorAll('#confirm button')].every(b => b.disabled)"],
        ["Esc", "key:Escape", STARTING],
        ["Esc again", "key:Escape*3", STARTING],
        ["watched", "setTimeout(() => { window.waited = true; }, 500)",
         f"window.waited && {STARTING} && q('#confirm').contains(document.activeElement)"],
        ["the run", "letGo()", f"{STATE} === 'running' && !q('dialog') && window.sent === 1"],
    ]  # fmt: skip
    with serve(repo, ENGINE) as base:
        walk(base, steps, allow={"HTTP 404"})  # no frame yet
    assert len(runs(repo)) == 1


def test_leaving_while_a_run_is_being_started_cannot_start_a_second(repo):
    plan(repo, hold=True)
    steps = [
        *WINDOW,
        ["on its way", SLOW_START + "window.draft = location.hash; " + GO, "window.letGo"],
        ["left by the address", "location.hash = '#/'", "q('[data-example]') && !q('dialog')"],
        ["the same part", "location.hash = window.draft", "state() === 'ready'"],
        ["the window waits", "q('#review').click()",
         "q('#confirm')?.dataset.state === 'waiting' && !q('#confirm .go') && window.sent === 1"],
        ["the first screen", "location.hash = '#/'", "q('[data-example]') && !q('.runs a')"],
        ["lists the run", "letGo()", "q('.runs a')"],
        ["once", "", "window.sent === 1 && document.querySelectorAll('.runs a').length === 1"],
    ]  # fmt: skip
    with serve(repo, ENGINE) as base:
        walk(base, steps, allow=set())
    assert len(runs(repo)) == 1


@pytest.mark.parametrize("ends", ["started", "failed"])
def test_a_window_opened_meanwhile_says_how_the_first_start_ended(repo, ends):
    plan(repo, hold=True)
    instead = "" if ends == "started" else f"window.instead = () => {refused(403, '', 'no room')};"
    after = (
        "q('#confirm a[href^=\"#/run/\"]') && /has started/.test(q('#confirm').innerText)"
        if ends == "started"
        else "/no room/.test(q('#confirm').innerText) && /Nothing was started/.test(q('#confirm').innerText)"  # noqa: E501
    )
    steps = [
        *WINDOW,
        ["on its way", SLOW_START + instead + "window.draft = location.hash; " + GO, "window.letGo"],  # noqa: E501
        ["left by the address", "location.hash = '#/'", "q('[data-example]')"],
        ["back", "location.hash = window.draft", "state() === 'ready'"],
        ["waits", "q('#review').click()", "q('#confirm')?.dataset.state === 'waiting'"],
        ["told", "letGo()", f"{after} && !q('#confirm .go')"],
        ["another may follow", "press('Look again')", "q('#confirm').dataset.state === 'ready'"],
    ]  # fmt: skip
    with serve(repo, ENGINE) as base:
        walk(base, steps, allow=set())


def test_a_refusal_of_another_parts_start_names_that_part(repo):
    """The first part's start is refused while the window of a second part is open."""
    plan(repo, hold=True)
    text = "q('#confirm').innerText"
    with serve(repo, ENGINE) as base:
        other = json.dumps(page.new_draft(base, "wall_bracket"))
        steps = [
            *WINDOW,
            ["on its way", f"{SLOW_START}window.instead = () => {refused(409, 'rev', 'too late')}; {GO}",  # noqa: E501
             "window.letGo"],
            ["another part", f"location.hash = {other}",
             "state() === 'ready' && q('h1').textContent === 'Wall bracket'"],
            ["waits", "q('#review').click()",
             f"q('#confirm')?.dataset.state === 'waiting' && {text}.includes('Cantilever')"],
            ["told whose it was", "letGo()",
             f"{text}.includes('Cantilever') && {text}.includes('too late') "
             f"&& {text}.includes('Nothing was started')"],
            ["not this part's", "", f"!{text}.includes('conditions have changed')"],
            ["its own window", "press('Look again')",
             f"q('#confirm').dataset.state === 'ready' && location.hash === {other}"],
            ["can start", f"window.fetch = real; {GO}", f"{STATE} === 'running'"],
        ]  # fmt: skip
        walk(base, steps, allow={"HTTP 404"})
    (record,) = runs(repo)
    assert json.loads(record.read_text())["title"] == "wall_bracket"


def test_a_run_that_appears_after_an_unclear_start_is_listed(repo):
    plan(repo, hold=True)
    late = f"""window.real = window.fetch; window.fetch = async (u, o) => {{
      if (o?.method !== "POST" || String(u) !== "/api/runs") return real(u, o);
      setTimeout(() => real(u, o).then(() => {{ window.begun = true; }}), 4000);
      return {answer(502, "no gateway")}; }};"""
    steps = [
        *WINDOW,
        ["unclear", late + GO, "q('#confirm').dataset.state === 'unknown'"],
        ["the list", "q('#confirm a').click()", "q('[data-example]') && !q('.runs a') && !window.begun"],  # noqa: E501
        ["there it is", "", "window.begun && q('.runs a')"],
    ]  # fmt: skip
    with serve(repo, ENGINE) as base:
        walk(base, steps, allow=set())


@pytest.mark.parametrize(
    ("reply", "state"),
    [
        (answer(201, '{"id": "r2026'), "unknown"),
        (refused(500, ""), "unknown"),
        (answer(502, "no gateway"), "unknown"),
        (refused(403, ""), "failed"),
    ],
    ids=["cut off", "500", "502", "403"],
)
def test_only_a_refusal_says_that_nothing_was_started(repo, reply, state):
    said = "/Nothing was started/.test(q('#confirm').innerText)"
    may = "/may have started/.test(q('#confirm').innerText) && q('#confirm a[href=\"#/\"]')"
    steps = [
        *WINDOW,
        ["answered", f"{SLOW_START}window.instead = () => {reply}; {GO}; setTimeout(() => letGo(), 50)",  # noqa: E501
         f"q('#confirm').dataset.state === '{state}'"],
        ["said", "", f"!{said} && {may}" if state == "unknown" else said],
        ["no second start", "", "!q('#confirm .go')"],
    ]  # fmt: skip
    with serve(repo, ENGINE) as base:
        walk(base, steps, allow=set())


@pytest.mark.parametrize(
    ("field", "title"),
    [
        ("rev", "The conditions have changed"),
        ("h_mm", "These conditions have not passed the check yet"),
        ("", "These conditions cannot be run"),
        ("digest", "These conditions cannot be run"),
    ],
)
def test_a_refused_window_is_named_after_its_reason(repo, field, title):
    refuse = f"""const real = window.fetch; window.fetch = async (u, o) =>
      String(u).endsWith("/confirm") ? {refused(409, field)} : real(u, o);"""
    steps = [
        *CANTILEVER,
        ["refused", refuse + "q('#review').click()", "q('#confirm')?.dataset.state === 'stale'"],
        ["its title", "", f"q('#confirm-title').textContent === {json.dumps(title)}"],
    ]
    with serve(repo, ENGINE) as base:
        walk(base, steps, allow=set())


# ---- a run under way -------------------------------------------------------------------------

STEP = "Number(q('[data-fact=step]')?.textContent.match(/\\d+/)?.[0] ?? -1)"


def test_a_run_shows_how_it_grows_and_a_reload_comes_back(repo):
    with serve(repo, ENGINE) as base:
        id = start(base, repo, hold=True, steps=GROWS)
        steps = [
            *look(id, "running"),
            ["steps", "", f"{STEP} > 2 && q('[data-fact=step]').textContent.includes('300')"],
            ["the shape", "", "q('#stage canvas') && /Not a result/i.test(q('.strip:not([hidden])').textContent) "  # noqa: E501
             "&& /not a result/i.test(q('#stage canvas').getAttribute('aria-label'))"],
            ["the curve", "", "q('.curve path').getAttribute('d').length > 20 "
             "&& /step/.test(q('.curve [role=img]').getAttribute('aria-label'))"],
            # no less than the engine sleeps; how much more is the machine's
            ["the pace", "", f"(s => s >= {STEP_S} && s < {10 * STEP_S})(Number("
             "/^about ([\\d.]+) s per step$/.exec(q('[data-fact=pace]').textContent)?.[1]))"],
            ["the time", "", "/\\d+ s/.test(q('[data-fact=elapsed]').textContent)"],
            ["it can be left", "", f"{SAYS}('close this page') && {NUMBERS}"],
            ["it goes on", f"window.was = {STEP}", f"{STEP} > window.was + 3"],
            ["steps are not read out", "", "!q('[data-fact=step]').closest('[aria-live], [role=status]') "  # noqa: E501
             "&& q('#run [role=status]').textContent.includes('Running')"],
            ["reload", "location.reload()", "document.readyState === 'complete' && !window.HIST"],
            ["the same run", page.START, f"{STATE} === 'running' && {STEP} > 5 && q('.curve path')"],  # noqa: E501
            ["Korean", "q('[lang=ko]').click()", f"/[가-힣]/.test(q('[data-fact=pace]').textContent) && {STATE} === 'running'"],  # noqa: E501
        ]  # fmt: skip
        walk(base, steps, hash=f"#/run/{id}")


def test_stop_asks_once(repo):
    with serve(repo, ENGINE) as base:
        id = start(base, repo, hold=True, steps=[3, 0.05])
        steps = [
            *look(id, "running", f"{STEP} >= 0"),
            ["asked", "press('Stop')", "q('#stop').contains(document.activeElement)"],
            ["it goes on", "press('Keep running')",
             f"{STATE} === 'running' && document.activeElement.textContent === 'Stop'"],
            ["asked again", "press('Stop')", "q('#stop').textContent.includes('Yes, stop it')"],
            ["stopped", "press('Yes, stop it')", f"{STATE} === 'cancelled'"],
            ["no result", "", f"{NUMBERS} && {SAYS}('Stopped') && !{SAYS}('Continue')"],
            ["the reader is told", "", "document.activeElement.closest('#run [role=status]')"],
            ["its shape is no result", "", "/not a result/i.test(q('.strip:not([hidden])').textContent)"],  # noqa: E501
        ]  # fmt: skip
        walk(base, steps, hash=f"#/run/{id}")


def test_an_older_answer_never_replaces_a_newer_one(repo):
    slow = """const real = window.fetch; window.fetch = async (u, o) => { const r = await real(u, o);
      if (!o?.method && /[/]api[/]runs[/][^/]+$/.test(String(u)) && !window.held) { window.held = true;
        await new Promise(ok => setTimeout(ok, 3000)); window.late = true; }
      return r; };"""  # noqa: E501
    with serve(repo, ENGINE) as base:
        id = start(base, repo, hold=True, steps=[3, 0.05])
        steps = [
            *look(id, "running"),
            ["an answer on its way", slow, "window.held && !window.late"],
            ["stopped", "press('Stop'); press('Yes, stop it')", f"{STATE} === 'cancelled'"],
            ["the late one", "", "window.late"],
            ["watched", "window.wrong = 0; setInterval(() => { if (q('#run').dataset.state !== 'cancelled') window.wrong++; }, 20);"  # noqa: E501
             " setTimeout(() => { window.seen = true; }, 1500)", "window.seen"],
            ["still stopped", "", "window.wrong === 0"],
        ]  # fmt: skip
        walk(base, steps, hash=f"#/run/{id}", allow=set())


def test_a_waiting_run_says_so_and_can_leave_the_queue(repo):
    with serve(repo, ENGINE) as base:
        first = start(base, repo, hold=True)
        until((folder(repo, first) / "plan.json").exists)
        id = start(base, repo)
        steps = [
            *look(id, "queued", f"{SAYS}('Runs that go first: 1')"),
            [
                "out of the queue",
                "press('Stop')",
                "q('#stop').textContent.includes('Yes, stop it')",
            ],  # noqa: E501
            ["stopped", "press('Yes, stop it')", f"{STATE} === 'cancelled' && {NUMBERS}"],
            ["the other one goes on", f"location.hash = '#/run/{first}'", f"{STATE} === 'running'"],
        ]
        walk(base, steps, hash=f"#/run/{id}")


def test_a_hidden_page_asks_for_no_frames(repo):
    hide = """let hidden = true; Object.defineProperty(document, "hidden", { get: () => hidden, configurable: true });
      window.showAgain = () => { hidden = false; document.dispatchEvent(new Event("visibilitychange")); };
      document.dispatchEvent(new Event("visibilitychange"));
      const real = window.fetch; window.n = { frame: 0, run: 0 };
      setTimeout(() => { window.fetch = (u, o) => { if (String(u).includes("/api/live/")) n.frame++; else n.run++; return real(u, o); }; }, 700);"""  # noqa: E501
    with serve(repo, ENGINE) as base:
        id = start(base, repo, hold=True, steps=[200, 0.05])
        steps = [
            *look(id, "running", f"{STEP} > 0"),
            ["hidden", hide, "window.n.run >= 3"],
            ["no frame", "", "window.n.frame === 0"],
            ["seen again", "showAgain()", "window.n.frame > 1"],
        ]
        walk(base, steps, hash=f"#/run/{id}")


def test_a_studio_that_stops_during_a_run_is_waited_for(repo):
    """The server itself ends and comes back on the same port."""
    gone = threading.Event()
    with serve(repo, ENGINE) as base:
        id = start(base, repo, hold=True, steps=[3, 0.05])
    # that run was only to have a scene; the one below is under way when the studio ends
    port = int(base.rsplit(":", 1)[1])
    seen = repo / "seen"

    def studio():
        with serve(repo, ENGINE, port=port) as again:
            post(again, f"/api/runs/{id}/requeue", {})
            gone.set()
            until(seen.exists, 120)
        time.sleep(1.5)
        with serve(repo, ENGINE, port=port):
            until((repo / "over").exists, 120)

    keeper = threading.Thread(target=studio, daemon=True)
    keeper.start()
    assert gone.wait(60)
    steps = [
        *look(id, "running", f"{STEP} >= 0"),
        ["the studio ends", "fetch('/api/drafts', { method: 'POST', headers: { 'content-type': 'application/json' }, body: '{\"example\": \"cantilever\"}' })",  # noqa: E501
         f"!q('#lost').hidden && {SAYS}('does not answer') && {STATE} === 'running'"],
        ["it is back", "", f"q('#lost').hidden && {STATE} === 'interrupted'"],
        ["the way on", "press('Start again')", f"{STATE} === 'running'"],
    ]  # fmt: skip

    # the page's own request says that it has seen the run: the studio ends then
    def watch():
        n = len(list((repo / "build/studio/drafts").iterdir()))
        until(lambda: len(list((repo / "build/studio/drafts").iterdir())) > n, 120)
        seen.touch()

    threading.Thread(target=watch, daemon=True).start()
    try:
        walk(base, steps, hash=f"#/run/{id}",
             allow={"HTTP 404", "net::ERR_CONNECTION_REFUSED", "net::ERR_CONNECTION_RESET",
                    "net::ERR_EMPTY_RESPONSE", "net::ERR_INCOMPLETE_CHUNKED_ENCODING"})  # fmt: skip
    finally:
        seen.touch()
        (repo / "over").touch()
        keeper.join(60)
    assert not keeper.is_alive()


# ---- the results -----------------------------------------------------------------------------


def test_a_result_of_forces(repo):
    row = "[...document.querySelectorAll('#compliance tbody tr')].map(r => r.innerText.replace(/\\s+/g, ' ').trim())"  # noqa: E501
    peak = row.replace("compliance", "stress")
    with serve(repo, ENGINE) as base:
        id = start(base, repo, shape=True, steps=[3, 0.05], final_json=RESULT)
        ended(base, id)
        until(lambda: get(base, f"/api/runs/{id}")["result"]["stl_url"])
        steps = [
            *look(id, "done", "q('.steps [aria-current]').textContent.includes('Result')"),
            ["each case", "", f"{row}.join('|') === 'down 88.89 none|swing 96.25 8.218'"],
            ["what it is", "", "/N·mm/.test(q('#compliance').innerText) && /stiffer/.test(q('#compliance').innerText)"],  # noqa: E501
            ["the stress", "", f"{peak}.join('|') === 'down 14.6 none|swing 18 2.255' && /MPa/.test(q('#stress').innerText)"],  # noqa: E501
            ["in the record's words", "", "['what the engine measured', 'what it does not know', 'no strength claim']"  # noqa: E501
             ".every(w => q('#stress [lang=en]').textContent.includes(w))"],
            ["its limits", "", f"{SAYS}('a proof of concept, not checked against a physical test') "
             f"&& {SAYS}('Stiffer does not mean stronger')"],
            ["the shape", "", "q('#stage canvas') && !q('.strip:not([hidden])')"],
            ["the file", "window.real = window.fetch; fetch(q('#download').href).then(async r => { window.file = [r.status, r.headers.get('content-disposition'), await r.text()]; })",  # noqa: E501
             "window.file?.[0] === 200 && /attachment; filename=.cantilever-/.test(window.file[1]) && window.file[2].startsWith('solid smooth')"],  # noqa: E501
            ["smoothed", "", f"!{SAYS}('not smoothed')"],
            ["Korean", "q('[lang=ko]').click()", f"{SAYS}('실물 시험으로 확인하지 않은 개념 증명') && /N·mm/.test(q('#compliance').innerText)"],  # noqa: E501
            ["again", "press('바꿔서 다시 실행')", "location.hash.startsWith('#/draft/') && ready(1)"],  # noqa: E501
        ]  # fmt: skip
        walk(base, steps, hash=f"#/run/{id}")


def test_a_result_of_heat_and_a_design_that_was_not_smoothed(repo):
    with serve(repo, ENGINE) as base:
        id = start(base, repo, "heat_sink", shape=True, final_json=HEAT, export="refuse")
        ended(base, id)
        steps = [
            *look(id, "done"),
            ["cooler", "", "/W·K/.test(q('#compliance').innerText) && /cooler/.test(q('#compliance').innerText) "  # noqa: E501
             "&& !/stiffer/.test(q('#compliance').innerText)"],
            ["no stress", "", f"!q('#stress') && !{SAYS}('MPa')"],
            ["not smoothed", "", f"{SAYS}('not smoothed') && {SAYS}('not closed') && q('#download')"],  # noqa: E501
        ]  # fmt: skip
        walk(base, steps, hash=f"#/run/{id}")


def test_a_bare_record_does_not_break_the_page(repo):
    """The stand-in's own stress has a unit and nothing else; a number may be missing."""
    with serve(repo, ENGINE) as base:
        id = start(base, repo)
        ended(base, id)
        final = folder(repo, id) / "run/final.json"
        final.write_text(final.read_text().replace("0.5", "NaN"))
        walk(base, look(id, "done", "/5 –/.test(q('#compliance tbody').innerText.replace(/\\s+/g, ' '))"),  # noqa: E501
             hash=f"#/run/{id}")  # fmt: skip


def test_a_run_that_is_not_finished_is_no_result_and_continues(repo):
    with serve(repo, ENGINE) as base:
        id = start(base, repo, converged=False, shape=True, steps=[3, 0.05], final_json=RESULT)
        ended(base, id)
        (folder(repo, id) / "plan.json").write_text(
            json.dumps({"shape": True, "steps": [5, 0.05], "final_json": RESULT, "hold": True})
        )
        let_go_at_a_draft(repo)
        steps = [
            *look(id, "not_converged", f"{SAYS}('Not finished: this is not a result')"),
            ["no numbers", "", NUMBERS],
            ["whose words", "", "q('#run .why [lang=en]').textContent.includes(\"the engine's own status\")"],  # noqa: E501
            ["its shape is no result", "", "/not a result/i.test(q('.strip:not([hidden])').textContent)"],  # noqa: E501
            ["on", "press('Continue')", f"{STATE} === 'running' && {STEP} > 3 "
             "&& q('[data-fact=step]').textContent.includes('600')"],
            ["to the result", ANOTHER_DRAFT, f"{STATE} === 'done' && q('#compliance')"],
        ]  # fmt: skip
        walk(base, steps, hash=f"#/run/{id}")


def test_a_stopped_continuation_continues(repo):
    with serve(repo, ENGINE) as base:
        id = start(base, repo, converged=False)
        ended(base, id)
        (folder(repo, id) / "plan.json").write_text('{"hold": true}')
        steps = [
            *look(id, "not_converged"),
            ["on", "press('Continue')", f"{STATE} === 'running'"],
            ["stopped", "press('Stop'); press('Yes, stop it')", f"{STATE} === 'cancelled'"],
            ["and on", "press('Continue')", f"{STATE} === 'running'"],
        ]
        walk(base, steps, hash=f"#/run/{id}")


def test_a_refused_run_offers_a_finer_size(repo):
    with serve(repo, ENGINE) as base:
        id = start(base, repo, h=4.0, refused="two pieces", shape=True, final_json=RESULT)
        ended(base, id)
        plan(repo)
        steps = [
            *look(id, "refused", f"{SAYS}('two pieces')", NUMBERS, f"!{SAYS}('Continue')"),
            ["finer", "press('Try with cells of 3 mm')", "ready(1) && val('h') === '3'"],
        ]
        walk(base, steps, hash=f"#/run/{id}")


def test_a_failed_run_says_why_and_starts_from_the_same_conditions(repo):
    with serve(repo, ENGINE) as base:
        id = start(base, repo, h=5.0, say=["made under other conditions"], final=False, exit=1)
        ended(base, id)
        plan(repo)
        steps = [
            *look(id, "failed", f"{SAYS}('made under other conditions')", NUMBERS),
            ["the same", "press('Change and run again')", "ready(1) && val('h') === '5'"],
        ]
        walk(base, steps, hash=f"#/run/{id}")


def test_a_continuation_the_engine_rejects_leads_to_a_new_start(repo):
    with serve(repo, ENGINE) as base:
        id = start(base, repo, converged=False)
        ended(base, id)
        other = {"say": ["made under other conditions"], "final": False, "exit": 2}
        (folder(repo, id) / "plan.json").write_text(json.dumps(other))
        plan(repo)
        steps = [
            *look(id, "not_converged"),
            [
                "rejected",
                "press('Continue')",
                f"{STATE} === 'failed' && {SAYS}('other conditions')",
            ],  # noqa: E501
            ["a new start", "press('Change and run again')", "ready(1)"],
        ]
        walk(base, steps, hash=f"#/run/{id}")


@pytest.mark.parametrize(
    ("resume", "says"),
    [(False, "starts from the beginning"), (True, "goes on from its last saved step")],
)
@pytest.mark.parametrize(
    ("state", "button"), [("queued", "Start it"), ("interrupted", "Start again")]
)
def test_a_run_from_before_the_studio_closed(repo, resume, says, state, button):
    id = "r20261226T100000Zaaaaaa"
    past_run(repo, id, "cantilever", state, 1_798_279_200)
    path = folder(repo, id) / "run.json"
    path.write_text(json.dumps(json.loads(path.read_text()) | {"resume": resume}))
    (folder(repo, id) / "plan.json").write_text('{"hold": true}')
    if resume:
        (folder(repo, id) / "run").mkdir()
        (folder(repo, id) / "run/session.pt").write_text("steps so far")
        button = "Go on" if state == "interrupted" else button
    with serve(repo, ENGINE) as base:
        steps = [
            *look(id, state, f"{SAYS}({json.dumps(says)})", NUMBERS),
            ["on", f"press({json.dumps(button)})", f"{STATE} === 'running'"],
        ]
        walk(base, steps, hash=f"#/run/{id}")


def test_a_screen_left_early_takes_nothing_from_the_next(repo):
    """A run's shape is on its way when the reader opens another part."""
    slow = """const real = window.fetch; window.fetch = async (u, o) => { const r = await real(u, o);
      if (String(u).includes("/api/live/rho")) { window.held = true; await new Promise(ok => setTimeout(ok, 2000)); window.late = true; }
      return r; };"""  # noqa: E501
    with serve(repo, ENGINE) as base:
        id = start(base, repo, hold=True, steps=GROWS)
        draft = page.new_draft(base, "wall_bracket")
        steps = [
            *look(id, "running", f"{STEP} > 0"),
            ["a shape on its way", slow, "window.held"],
            ["another part", f"location.hash = {json.dumps(draft)}", "ready(1)"],
            ["nothing taken", "setTimeout(() => { window.after = true; }, 2500)",
             "window.after && document.title.startsWith('Wall bracket') "
             "&& q('#main #stage canvas') "
             "&& q('#stage canvas').getAttribute('aria-label').includes('Wall bracket')"],
        ]  # fmt: skip
        walk(base, steps, hash=f"#/run/{id}")


def test_all_but_the_picture_works_without_the_3d_view(repo):
    none = "HTMLCanvasElement.prototype.getContext = () => null; console.error = () => {};"
    with serve(repo, ENGINE) as base:
        a = start(base, repo, shape=True, final_json=RESULT)
        ended(base, a)
        b = start(base, repo, hold=True, steps=[3, 0.05])
        steps = [
            *OPEN,
            ["the cards", "", "q('[data-example]')"],
            ["a run", f"{none} location.hash = '#/run/{b}'", f"{STATE} === 'running' && {STEP} >= 2 && q('.curve path')"],  # noqa: E501
            ["said", "", f"{SAYS}('cannot show the 3D view')"],
            ["a result", f"location.hash = '#/run/{a}'", f"{STATE} === 'done' && q('#compliance') && q('#download')"],  # noqa: E501
        ]  # fmt: skip
        walk(base, steps)


def test_a_run_begins_without_the_areas_shown_among_the_conditions(repo):
    """No switch of its own screen could turn them off."""
    plan(repo, steps=[3, 0.05], shape=True, hold=True, final_json=RESULT, view=VIEW)
    ticks = "[...document.querySelectorAll('.under input')]"
    bare = f"{LAYERS}.includes('loads') && !/solid|void/.test({LAYERS})"
    agree = (f"{LAYERS}.includes('loads') && {ticks}.length === 2 && {ticks}.every((e, i) => "
             f"!e.disabled && e.checked === {LAYERS}.split(',').includes(['solid', 'void'][i]))")  # fmt: skip  # noqa: E501
    with serve(repo, ENGINE) as base:
        steps = [
            *CANTILEVER,
            ["both on", f"window.was = location.hash; {ticks}.forEach(e => e.click())",
             f"/solid,void/.test({LAYERS}) && {agree}"],
            ["the window", "q('#review').click()", "q('#confirm')?.dataset.state === 'ready'"],
            ["the run", GO, f"{STATE} === 'running' && {STEP} >= 2 && {bare}"],
            ["back", "location.hash = window.was", f"state() === 'ready' && {agree}"],
            ["one on", f"{ticks}[0].click()", f"/solid/.test({LAYERS}) && {agree}"],
            ["the run again", "history.back()", f"{STATE} === 'running' && {bare}"],
            ["its result", ANOTHER_DRAFT, f"{STATE} === 'done' && {bare}"],
            ["change", "press('Change and run again')", f"state() === 'ready' && {agree}"],
        ]  # fmt: skip
        let_go_at_a_draft(repo, more=2)  # the first one is the part that the page opens
        walk(base, steps)


BALANCE = "q('#balance')?.checkVisibility()"


@pytest.mark.parametrize("size", [PC, PHONE], ids=["pc", "phone"])
def test_the_arrows_of_a_free_body_are_explained_beside_its_run(repo, size):
    said = "This part is not held, so its own inertia balances the loads."
    beside = ("(() => { const a = q('#balance').getBoundingClientRect(), b = q('.picture')"
              ".getBoundingClientRect(); return a.bottom <= b.top && b.top - a.bottom < 24; })()")  # fmt: skip  # noqa: E501
    with serve(repo, ENGINE) as base:
        more = {"steps": [3, 0.05], "shape": True, "final_json": RESULT, "view": VIEW}
        held = finished(base, repo, **more)
        done = finished(base, repo, example="drone_frame", **more)
        plain = finished(base, repo, example="drone_frame", **{**more, "view": {}})
        gone = finished(base, repo, example="drone_frame", **more)
        for file in (folder(repo, gone) / "run").glob("*.stl"):
            file.unlink()
        id = start(base, repo, example="drone_frame", hold=True, **more)
        until((folder(repo, id) / "plan.json").exists)
        waits = start(base, repo, example="drone_frame", **more)
        arrows = f"{LAYERS}.includes('loads')"
        rest = "setTimeout(() => { window.rested = true; }, 1500); window.rested = false"
        to = "location.hash = '#/run/{}'".format
        steps = [
            *look(id, "running", arrows, BALANCE, beside),
            ["said", "", f"q('#balance').innerText.startsWith({json.dumps(said)})"],
            ["Korean", "q('[lang=ko]').click()", "/관성을 더한 값/.test(q('#balance').innerText)"],
            ["the result", to(done), f"{STATE} === 'done' && {arrows} && {BALANCE} && {beside}"],
            ["a part that is held", to(held), f"{STATE} === 'done' && {arrows} && !{BALANCE}"],
            ["no arrows", to(plain), f"{STATE} === 'done' && q('#stage canvas') "
             f"&& /결과 형상/.test(q('#stage canvas').getAttribute('aria-label')) && !{BALANCE}"],
            ["no picture", f"{to(gone)}; {rest}",
             f"window.rested && {STATE} === 'done' && !q('.picture')?.checkVisibility() && !{BALANCE}"],  # noqa: E501
            ["not begun", f"{to(waits)}; {rest}", f"window.rested && {STATE} === 'queued' && !{BALANCE}"],  # noqa: E501
        ]  # fmt: skip
        walk(base, steps, hash=f"#/run/{id}", **size)


@pytest.mark.parametrize("size", LOW, ids=["720", "800"])
def test_what_a_picture_is_worth_is_seen_without_scrolling(repo, size):
    label = "/{}/.test(q('.strip:not([hidden])')?.textContent)".format
    with serve(repo, ENGINE) as base:
        many = [{**VIEW["loads"][0], "case": f"case {i}"} for i in range(24)]
        more = {"steps": [3, 0.05], "shape": True, "view": {**VIEW, "loads": many}}
        over = finished(base, repo, example="drone_frame", converged=False, **more)
        id = start(base, repo, hold=True, **more)
        steps = [
            *look(id, "running", label("Not a result: the shape so far"), ABOVE_THE_FOLD),
            ["Korean", "q('[lang=ko]').click()", f"{label('결과 아님')} && {ABOVE_THE_FOLD}"],
            ["with the arrows explained", f"location.hash = '#/run/{over}'",
             f"{STATE} === 'not_converged' && {BALANCE} && {label('결과가 아닙니다')} && {ABOVE_THE_FOLD}"],  # noqa: E501
            ["English", "q('[lang=en]').click()", f"{BALANCE} && {ABOVE_THE_FOLD}"],
            ["still large", "", "q('#stage').offsetHeight >= 380"],
            ["the legend ends above the label", "", "q('.v3d-legend').scrollHeight > 0 && "
             "q('.v3d-legend').getBoundingClientRect().bottom <= q('.strip').getBoundingClientRect().top"],  # noqa: E501
        ]  # fmt: skip
        walk(base, steps, hash=f"#/run/{id}", **size)


def test_a_changed_run_starts_at_its_own_cell_size(repo):
    """Also after a reset and in a browser that has kept nothing. The bracket's file says 5 mm."""
    same = "state() === 'ready' && val('h') === '4'"
    with serve(repo, ENGINE) as base:
        id = finished(base, repo, example="wall_bracket", h=4.0)
        steps = [
            *look(id, "done"),
            ["change", "press('Change and run again')", same],
            ["another", "put('h', '10')", "state() === 'ready' && val('h') === '10'"],
            ["reset", "q('#reset').click()", same],
            ["another browser", "localStorage.clear(); location.reload()",
             "document.readyState === 'complete' && !window.HIST"],
            ["the same", page.START, same],
        ]  # fmt: skip
        walk(base, steps, hash=f"#/run/{id}")


def test_a_continued_run_keeps_the_label_of_the_old_shape(repo):
    """No frame comes in the second part: what is seen is still the shape that was no result."""
    label = "/not a result/i.test(q('.strip:not([hidden])')?.textContent)"
    watch = (
        "window.bare = 0; window.looks = 0; setInterval(() => { if (q('#run').dataset.state !== "
        f"'running') return; window.looks++; if (!{label}) window.bare++; }}, 20);"
    )
    with serve(repo, ENGINE) as base:
        id = finished(base, repo, converged=False, shape=True)
        (folder(repo, id) / "plan.json").write_text('{"hold": true}')
        steps = [
            *look(id, "not_converged", label),
            ["on", f"{watch} press('Continue')", "window.looks > 60"],
            ["labelled all the time", "", "window.bare === 0"],
        ]
        walk(base, steps, hash=f"#/run/{id}")


@pytest.mark.parametrize("file", [".stl", "scene.json"])
def test_a_shape_still_loading_is_not_drawn_once_the_run_goes_on(repo, file):
    """[Continue] while the old shape is on its way: it must not arrive under the new words."""
    slow = f"""const real = window.fetch; window.fetch = async (u, o) => {{
      const mine = String(u?.url ?? u).split("?")[0].endsWith("{file}") && !window.letGo;
      if (mine) await new Promise(ok => {{ window.letGo = ok; }});
      const r = await real(u, o);
      if (mine) setTimeout(() => {{ window.arrived = true; }}, 1000);
      return r; }};"""
    # how much of the canvas has the shape's blue; the browser keeps what was drawn for this
    see = """const get = HTMLCanvasElement.prototype.getContext;
      HTMLCanvasElement.prototype.getContext = function (kind, o) {
        const keep = /webgl/.test(kind) ? { ...o, preserveDrawingBuffer: true } : o;
        return get.call(this, kind, keep); };
      window.blue = () => { const c = q('#stage canvas'), d = document.createElement('canvas');
        if (!c) return 0;
        [d.width, d.height] = [200, 200];
        const x = d.getContext('2d'); x.drawImage(c, 0, 0, 200, 200);
        const p = x.getImageData(0, 0, 200, 200).data; let n = 0;
        for (let i = 0; i < p.length; i += 4) if (p[i + 2] - p[i] > 60) n++;
        return n; };"""
    label = "q('.strip:not([hidden])')?.textContent"
    with serve(repo, ENGINE) as base:
        id = finished(base, repo, converged=False, shape=True)
        (folder(repo, id) / "plan.json").write_text('{"hold": true}')
        steps = [
            *OPEN,
            ["a shape can be seen", f"{see} location.hash = '#/run/{id}'",
             f"{STATE} === 'not_converged' && blue() > 300"],
            ["away", "location.hash = '#/'", "q('[data-example]')"],
            ["again, its shape on the way", f"{slow} location.hash = '#/run/{id}'",
             f"{STATE} === 'not_converged' && window.letGo"],
            ["on", f"window.labelled = {label}; press('Continue')", f"{STATE} === 'running'"],
            ["it arrives late", "letGo()", "window.arrived"],
            ["nothing is drawn", "", "blue() === 0"],
            ["and that is said", "", f"/first step/.test({label})"],
            ["what had shown of it was labelled", "", "/not a result/i.test(window.labelled)"],
        ]  # fmt: skip
        walk(base, steps)


def test_a_result_without_its_file_has_no_picture(repo):
    with serve(repo, ENGINE) as base:
        id = finished(base, repo, shape=True, steps=[3, 0.05], final_json=RESULT)
        for file in (folder(repo, id) / "run").glob("*.stl"):
            file.unlink()
        assert get(base, f"/api/runs/{id}")["result"]["stl_url"] is None
        steps = [
            *look(id, "done", "q('#compliance')"),
            ["said", "", f"{SAYS}('The file of the shape is missing') && !q('#download')"],
            ["looked at for a while", "setTimeout(() => { window.waited = true; }, 2500)",
             "window.waited && !q('#stage canvas')?.checkVisibility()"],
        ]  # fmt: skip
        walk(base, steps, hash=f"#/run/{id}")


def test_the_last_step_is_not_called_the_result_while_that_is_loading(repo):
    slow = """const real = window.fetch; window.fetch = async (u, o) => {
      if (/[.]stl/.test(String(u?.url ?? u))) await new Promise(ok => { window.letGo = ok; });
      return real(u, o); };"""
    name = "q('#stage canvas').getAttribute('aria-label')"
    with serve(repo, ENGINE) as base:
        id = start(base, repo, hold=True, shape=True, steps=[3, 0.05], final_json=RESULT)
        steps = [
            *look(id, "running", f"{STEP} >= 2", "/so far/.test(q('.strip').textContent)"),
            ["done", f"{slow} fetch('/api/drafts', {{ method: 'POST', headers: {{ 'content-type': 'application/json' }}, body: '{{\"example\": \"cantilever\"}}' }})",  # noqa: E501
             f"{STATE} === 'done' && window.letGo"],
            ["not yet", "", f"/not a result/i.test(q('.strip:not([hidden])')?.textContent) && /not a result/.test({name})"],  # noqa: E501
            ["the result", "letGo()", f"!q('.strip:not([hidden])') && /resulting shape/.test({name})"],  # noqa: E501
        ]  # fmt: skip
        let_go_at_a_draft(repo, id)
        walk(base, steps, hash=f"#/run/{id}", allow=set())


def test_an_error_goes_once_it_is_no_longer_true(repo):
    fail = """window.real = window.fetch; window.fetch = async (u, o) => {
      if (o?.method === "POST" && window.fails) return window.fails(); return real(u, o); };"""
    shown = "q('.side > .ferr:not([hidden])')"
    with serve(repo, ENGINE) as base:
        over = finished(base, repo, converged=False)
        id = start(base, repo, hold=True)
        steps = [
            *look(id, "running"),
            ["refused", f"{fail} window.fails = () => {refused(409, '', 'not now')}; press('Stop'); press('Yes, stop it')",  # noqa: E501
             f"{shown}?.textContent.includes('not now')"],
            ["it stays", "setTimeout(() => { window.waited = true; }, 2500)", f"window.waited && {shown}"],  # noqa: E501
            ["stopped elsewhere", f"real('/api/runs/{id}/stop', {{ method: 'POST', headers: {{ 'content-type': 'application/json' }}, body: '{{}}' }})",  # noqa: E501
             f"{STATE} === 'cancelled' && !{shown}"],
            ["another", f"location.hash = '#/run/{over}'", f"{STATE} === 'not_converged'"],
            ["no answer", "window.fails = () => { throw new TypeError('gone'); }; press('Continue')", shown],  # noqa: E501
            ["it answers again", "", f"!{shown} && {STATE} === 'not_converged'"],
        ]  # fmt: skip
        walk(base, steps, hash=f"#/run/{id}")


def test_the_question_stays_while_the_queue_moves(repo):
    with serve(repo, ENGINE) as base:
        first = start(base, repo, hold=True)
        until((folder(repo, first) / "plan.json").exists)
        second, third = start(base, repo), start(base, repo)
        steps = [
            *look(third, "queued", f"{SAYS}('Runs that go first: 2')"),
            ["asked", "press('Stop'); window.at = document.activeElement", "at.textContent === 'Keep running'"],  # noqa: E501
            ["the queue moves", f"fetch('/api/runs/{second}/stop', {{ method: 'POST', headers: {{ 'content-type': 'application/json' }}, body: '{{}}' }})",  # noqa: E501
             f"{SAYS}('Runs that go first: 1')"],
            ["still asked", "", "at.isConnected && document.activeElement === at"],
        ]  # fmt: skip
        walk(base, steps, hash=f"#/run/{third}")


def test_the_time_of_a_continued_run_is_that_of_its_last_part(repo):
    facts = "q('#run .lead').textContent"
    with serve(repo, ENGINE) as base:
        whole = finished(base, repo, shape=True, final_json=RESULT)
        id = finished(base, repo, converged=False, shape=True)
        (folder(repo, id) / "plan.json").write_text(
            json.dumps({"shape": True, "final_json": RESULT, "hold": True})
        )
        let_go_at_a_draft(repo, id)
        steps = [
            *look(whole, "done", f"/ took /.test({facts}) && !/last part/.test({facts})"),
            ["the other", f"location.hash = '#/run/{id}'", f"{STATE} === 'not_converged'"],
            ["on", "press('Continue')", f"{STATE} === 'running' && {SAYS}('Time in this part')"],
            ["said", ANOTHER_DRAFT, f"{STATE} === 'done' && /the last part took /.test({facts})"],
        ]
        walk(base, steps, hash=f"#/run/{whole}")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_screens_of_a_run_use_plain_words(repo, lang):
    """All but the engine's own text, which is English and shown as it is."""
    said = page.SAID.replace(".detail,", ".detail, pre, .engine,")
    assert said != page.SAID
    with serve(repo, ENGINE, lang) as base:
        ids = {
            "done": finished(base, repo, shape=True, final_json=RESULT, export="refuse"),
            "not_converged": finished(base, repo, converged=False, shape=True),
            "refused": finished(base, repo, refused="two pieces", shape=True),
            "failed": finished(base, repo, say=["Error: no"], final=False, exit=1),
        }
        ids["running"] = start(base, repo, hold=True, steps=[20, 0.02])
        until((folder(repo, ids["running"]) / "plan.json").exists)
        ids["queued"] = start(base, repo)
        steps = [*OPEN, ["cards", said, "q('[data-example]')"]]
        for state, id in ids.items():
            drawn = "q('.curve path')" if state == "running" else "true"
            steps.append(
                [state, f"location.hash = '#/run/{id}'", f"{STATE} === '{state}' && {drawn}"]
            )
            steps.append([f"{state} is plain", "", "HIST.said().length > 20 && !jargon().length"])
        steps += [
            ["a part", f"location.hash = {json.dumps(page.new_draft(base, 'cantilever'))}",
             "ready(1)"],
            ["the window", "q('#review').click()", "q('#confirm')?.dataset.state === 'ready'"],
            ["the window is plain", "", "plain()"],
        ]  # fmt: skip
        walk(base, steps)


# ---- how it looks ----------------------------------------------------------------------------


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_screens_of_a_run_fit_and_read_well(repo, lang):
    with serve(repo, ENGINE, lang) as base:
        ids = {
            "elastic": finished(base, repo, shape=True, final_json=RESULT, export="refuse"),
            "open": finished(base, repo, converged=False, shape=True),
            "refused": finished(base, repo, refused="evaluate_binary: design is not connected: loads and supports lie in 2 different components", shape=True),  # noqa: E501
            "failed": finished(base, repo, say=["x" * 200], final=False, exit=1),
        }  # fmt: skip
        ids["running"] = start(base, repo, hold=True, steps=[20, 0.02])
        until((folder(repo, ids["running"]) / "plan.json").exists)
        ids["waiting"] = start(base, repo)
        until(lambda: (folder(repo, ids["running"]) / "run/last_step").exists())
        time.sleep(1)
        draft = page.new_draft(base, "cantilever")
        jobs = [{"key": f"{name}-{size['width']}-{dark}", "hash": hash, "scenario": "none",
                 "dark": dark, "focus": not dark, "wait": wait, **size, **more}
                for name, hash, wait, more in (
                    *((n, f"#/run/{i}", None, {}) for n, i in ids.items()),
                    ("confirm", draft, "confirm", {"open": "for (let i = 0; i < 400 && document.querySelector('#review')?.disabled !== false; i++) await new Promise(r => setTimeout(r, 50)); document.querySelector('#review').click()"}))  # noqa: E501
                for size in (PC, PHONE) for dark in (False, True)]  # fmt: skip
        pages = shots.visit(base, jobs, {"none": {"bodies": {}}}, None, browsers=1, tabs=2)
    found = {
        p["key"]: f for p in pages if (f := [x for x in p["findings"] if x["detail"] != "HTTP 404"])
    }  # noqa: E501
    assert not found, json.dumps(found, indent=1, ensure_ascii=False)


# ---- the whole way, with the engine itself ---------------------------------------------------


def test_from_the_card_to_the_file_with_the_engine_itself(repo):
    """The cantilever as its card starts it: about 25 s of work here, 60 s on GitHub's runners and
    more than 100 s on a slow one of them (2026-12-30), hence three minutes for the walk."""
    more = "Date.now() > window.t0 + 15000"
    waits = [[f"wait {i}", "window.t0 = Date.now()", f"{STATE} === 'done' || ({STATE} === 'running' && {more})"]  # noqa: E501
             for i in range(12)]  # fmt: skip
    steps = [
        *CANTILEVER,
        ["the window", "q('#review').click()", "q('#confirm')?.dataset.state === 'ready'"],
        ["the engine's summary", "", "/support|fixed in x, y, z/.test(q('#confirm pre').textContent)"],  # noqa: E501
        ["confirmed", NAMED + "; q('#confirm .go').click()", f"{STATE} === 'running'"],
        ["it grows", "", f"{STEP} > 0 && q('#stage canvas')"],
        *waits,
        ["done", "", f"{STATE} === 'done' && document.querySelectorAll('#compliance tbody tr').length === 2"],  # noqa: E501
        ["the stress", "", "/MPa/.test(q('#stress').innerText) && /cell-centre stress/.test(q('#stress').innerText)"],  # noqa: E501
        ["the file", "fetch(q('#download').href).then(async r => { window.file = [r.status, (await r.arrayBuffer()).byteLength]; })",  # noqa: E501
         "window.file?.[0] === 200 && window.file[1] > 10000"],
    ]  # fmt: skip
    with serve(repo, REAL) as base:
        walk(base, steps, timeout=250)  # 70 s of it are start-up and the driver's margin
        (record,) = runs(repo)
        assert json.loads(record.read_text())["by"] == BY
    assert re.search(r"via.{0,4}studio", (record.parent / "scene.yaml").read_text())
    shutil.rmtree(repo / "build")
