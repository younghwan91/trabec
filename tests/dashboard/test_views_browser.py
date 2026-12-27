"""Every dashboard view in a real browser, at a PC's and a phone's size: no console error, no
sideways scroll, no control without a name, no id used twice. The pages and the checks are those of
tools/dashboard_shots.py (which also takes pictures and checks more), over its made-up site; the
checks themselves are proven here on pages with planted defects. Skipped without Chromium, Node or
the `dashboard` extra."""

import contextlib
import functools
import http.server
import importlib.util
import json
import os
import shutil
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import unquote

import pytest

pytest.importorskip("starlette")
pytest.importorskip("uvicorn")

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "dashboard_shots", ROOT / "tools" / "dashboard_shots.py"
)
shots = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(shots)
pytestmark = [
    pytest.mark.skipif(shots.find_chrome() is None, reason="needs Chromium (TRABEC_CHROMIUM)"),
    pytest.mark.skipif(shutil.which("node") is None, reason="needs node (drives Chromium)"),
    pytest.mark.xdist_group("views"),  # its fixture visits every page: once, not once per worker
]
# What fails here; the tool's other checks are for the design review.
HARD = {"broken", "unsettled", "console", "request", "sideways", "nameless", "duplicate-id"}
HARD |= {"touch", "field"}  # measured on the phone only
HARD |= {"spoken"}


# Opens every run's drawer in turn: what lies outside the window, a J/J0 on two lines, and what
# is too small for a finger.
EVERY_RUN = """(() => {
  const found = [], drawer = document.getElementById("drawer");
  const boxes = [drawer, document.getElementById("drawer-body")];
  const say = (check, r, el, detail) => found.push({ check, element: el.localName, text: r.id,
    detail: `${el.className} ${detail}`, value: 0, count: 1 });
  for (const r of D.runs.runs) {
    openRun(r);
    document.getAnimations().forEach(a => a.finish());  // the drawer slides in
    const wide = boxes.find(e => e.scrollWidth > e.clientWidth);
    if (wide) say("sideways", r, wide, `is ${wide.scrollWidth - wide.clientWidth} px too wide`);
    const out = [...drawer.querySelectorAll("*")].find(e => {
      const b = e.getBoundingClientRect();
      return b.width > 1 && (b.left < -1 || b.right > innerWidth + 1);
    });
    if (out) say("outside", r, out, "outside the window");
    const range = document.createRange(), fig = drawer.querySelector(".fig b");
    if (fig) range.selectNodeContents(fig);
    if (fig && range.getClientRects().length !== 1) say("broken-figure", r, fig, fig.textContent);
    for (const f of __t.touch()) found.push({ ...f, text: `${r.id}: ${f.element} "${f.text}"` });
  }
  closeDrawer();
  return [...found, { check: "opened", element: "", value: D.runs.runs.length, count: 1 }];
})()"""


# A phone on its side, with a notch at the left or the right and a home bar: what lies under them,
# on every view and with each layer open.
INSETS = {"top": 0, "right": 47, "bottom": 21, "left": 47}
UNDER_THE_NOTCH = """(async () => {
  const box = INSETS, all = [], frame = () => new Promise(r => requestAnimationFrame(() => r()));
  const look = async what => {
    await frame(); await frame();
    all.push(...__t.insets(box).map(f => ({ ...f, text: `${what}: ${f.element} "${f.text}"` })));
  };
  for (const v of ["overview", "inbox", "runs", "gallery", "spend", "research"]) {
    goTo(v); toast("word"); await look(v);
  }
  goTo("runs");
  const open = OPEN;
  for (const [name, act] of open) {
    await act();
    const shut = !document.querySelector("dialog[open]");
    if (shut) all.push({ check: "closed", text: name, detail: "did not open" });
    await look(name);
    layersDown(0); histSync();
  }
  return [...all, { check: "looked", element: "", value: 6 + open.length, count: 1 }];
})()"""


# ---- layers and the browser's Back ---------------------------------------------------------------
# What opens over a view: {name: (its view, the control that opens it, the dialog)}.
LAYERS = {
    "run": ("runs", ".runs-row .ttl", "drawer"),
    "comparison": ("runs", ".runs-bar .btn.primary", "drawer"),
    "3d": ("runs", ".runs-row .way3d", "v3d"),
    "picture": ("gallery", "#media .g-pic", "lb"),
    "palette": ("runs", "#palette-open", "palette"),
    "shortcuts": ("runs", "#keys-open", "keys"),
    "more": ("runs", "#tab-runs", "more"),  # its own button shows on a phone only
}
# Forward, and the browser has landed: what follows may be true before it moves at all.
FORWARD = (
    "window.landed = 0; addEventListener('popstate', () => landed = 1, { once: true });"
    "history.forward()"
)
LANDED = "landed && !HIST.moving"
SHUT = "!document.querySelector('dialog[open]')"
# A busy browser sends a dialog's "close" event late: whoever closes a layer must not wait for it,
# or the next Back only takes away the entry of what is closed already.
LATE = (
    "document.addEventListener('close', e => { e.stopImmediatePropagation(); "
    "const d = e.target; "
    "setTimeout(() => d.dispatchEvent(new Event('close')), 1500) }, { capture: true, once: true });"
)
# Dialogs of the test's own: every rule is checked whatever the views do. #t=<name> opens one.
OWN = """
for (const k of ["a", "b", "c"]) {
  const d = document.createElement("dialog"); d.id = "t-" + k; d.append(h("button", {}, k)); document.body.append(d);
}
window.own = (k, more = {}) => layer({ dialog: $("t-" + k), address: "#t=" + k, again: () => own(k, more), ...more });
window.up = () => HIST.open.map(l => l.dialog.id.slice(2)).join("") + "|" + [...document.querySelectorAll("dialog[open]")].map(d => d.id.slice(2)).sort().join("");
layerAddress(/^#t=[abc]$/, x => own(x.slice(3)));
layerAddress(/^#t=late$/, x => window.here ? own("a", { address: x }) : null);
layerAddress(/^#t=gone$/, x => false);
"""  # noqa: E501


def flows() -> dict[str, list[list[str]]]:
    """{name: [[what, js to do, js that must come true], ...]}, each on a page of its own."""
    out = {}
    for name, (view, opener, dialog) in LAYERS.items():
        at = f"location.hash === '#/{view}' && VIEW === '{view}'"
        still = f"{at} && {SHUT} && Math.abs(scrollY - window.y) < 2"
        shown = f"$('{dialog}').open"
        pick = "for (const r of D.runs.runs.slice(0, 2)) runsPick(r.id);" * (name == "comparison")
        back = f"document.activeElement.matches('{opener}')"
        act = f"document.querySelector('{opener}').focus({{ preventScroll: true }}); "
        act += "openMore();" if name == "more" else "document.activeElement.click();"
        go = f"scrollTo(0, 60); window.y = scrollY; {act}"
        out[name] = [
            ["the view", f"document.body.style.minHeight = '2000px'; goTo('{view}'); {pick}", at],
            ["it opens", go, shown],
            ["Back closes it and nothing else", "history.back()", f"{still} && {back}"],
            ["Forward leaves a whole page", FORWARD, f"{LANDED} && ({shown} || {SHUT})"],
            ["its X closes it", f"{LATE} if (!{shown}) {{ {act} }} "
             f"setTimeout(() => {{ $('{dialog}').querySelector('[aria-label=\"닫기\"]').click(); "
             "window.had = document.activeElement }, 50)",
             f"{at} && {SHUT} && had.matches('{opener}') && {back}"],
            ["the late event changes nothing", "window.t0 = Date.now()",
             f"Date.now() - t0 > 1600 && {at} && {SHUT} && {back}"],
            ["open again", f"{LATE} {act}", shown],
            ["Esc, and the focus is back at once", "addEventListener('keyup', () => "
             "window.had = document.activeElement, { capture: true, once: true })", shown],
            ["", "key:Escape", f"{at} && {SHUT} && had.matches('{opener}') && {back}"],
            ["Back then leaves the view: no dead entry", "history.back()", "VIEW === 'overview'"],
        ]  # fmt: skip
    base = "location.hash === '#/runs' && VIEW === 'runs' && up() === '|'"
    out["own"] = [
        ["the view", OWN + "goTo('runs'); $('view-title').focus()", base],
        ["three, one over the other", "own('a'); own('b'); own('c')",
         "up() === 'abc|abc' && location.hash === '#t=c'"],
        ["Back closes the top one", "history.back()",
         "up() === 'ab|ab' && location.hash === '#t=b'"],
        ["a double Back", "history.back(); history.back()", base],
        ["the focus is where it was", "", "document.activeElement === $('view-title')"],
        ["Forward opens it again", "history.forward()",
         "up() === 'a|a' && location.hash === '#t=a'"],
        ["a long way forward", "history.go(2)", "up() === 'abc|abc' && location.hash === '#t=c'"],
        ["one closed under the others takes them along", "HIST.open[0].close()", base],
        ["one replaces another in its entry",
         "own('a'); window.n = history.length; $('t-a').close(); own('b')",
         "up() === 'b|b' && history.length === n && location.hash === '#t=b'"],
        ["two closed, a view chosen", "own('c'); $('t-c').close(); $('t-b').close(); goTo('spend')",
         "VIEW === 'spend' && location.hash === '#/spend' && up() === '|'"],
        ["no dead entry between the views", "history.back()", base],
        ["a view chosen over an open layer", "own('a'); goTo('spend')",
         "VIEW === 'spend' && up() === '|'"],
        ["Back leads to that layer", "history.back()", "VIEW === 'runs' && up() === 'a|a'"],
        ["Esc", "$('t-a').close()", base],
        ["a layer that nothing opens again", "own('a', { address: null, again: null })",
         "up() === 'a|a' && location.hash === '#/runs'"],
        ["is closed", "history.back()", base],
        ["and Forward passes it over", FORWARD, f"{LANDED} && {base}"],
        ["Back still works", "history.back()", "VIEW === 'overview' && up() === '|'"],
        ["a typed address", "location.hash = '#t=a'", "up() === 'a|a' && location.hash === '#t=a'"],
        ["closes to its view", "history.back()", "location.hash === '' && up() === '|'"],
        ["a dead address becomes the view's", "location.hash = '#t=gone'",
         "location.hash === '' && up() === '|'"],
        ["an address whose data is late waits", "location.hash = '#t=late'", "up() === '|'"],
        ["and opens with the data", "window.here = true; layerFollow()",
         "up() === 'a|a' && location.hash === '#t=late'"],
        ["a reload draws two layers again", "own('b'); const s = history.state.trabec; "
         "for (const l of HIST.open) l.dialog.close(); HIST.open = []; HIST.past.clear(); "
         "HIST.page.v = ''; histEnter(s, true)", "up() === 'ab|ab' && location.hash === '#t=b'"],
        ["Back goes through them", "history.back()", "up() === 'a|a'"],
        ["what a view keeps", "HIST.open[0].close(); setTimeout(() => { goTo('runs'); "
         "viewKeep('q', 'beam'); own('a'); viewKeep('q', 'arch') }, 200)", "up() === 'a|a'"],
        ["outlives a layer", "history.back()", base + " && viewKept('q') === 'arch'"],
        ["and stays with its entry", "goTo('spend')", "viewKept('q') === null"],
        ["comes back with it", "history.back()", base + " && viewKept('q') === 'arch'"],
    ]  # fmt: skip
    step = ("openDrawer('one', h('div', { style: 'height:3000px' }, 'one'), null, "
            "{ address: '#t=1', again: () => one() })")  # fmt: skip
    title = "$('drawer-title').textContent"
    out["a step inside the drawer"] = [
        ["open", f"window.one = () => {step}; one(); $('drawer-body').scrollTop = 700",
         f"{title} === 'one' && $('drawer-body').scrollTop === 700"],
        ["the step", "openDrawer('two', 'two', null, { address: '#t=2', over: true })",
         f"{title} === 'two' && location.hash === '#t=2'"],
        ["Back draws the first again, where it was", "history.back()",
         f"{title} === 'one' && location.hash === '#t=1' && $('drawer-body').scrollTop === 700"],
        ["its X closes the drawer", "$('drawer-close').click()", f"{SHUT} && location.hash === ''"],
    ]  # fmt: skip
    shape = "window.r = D.runs.runs.find(x => x.design && !x.design.too_large)"
    freed = "document.querySelectorAll('#v3d canvas').length === 1 && VIEWER.renderer.info.memory.geometries === 0"  # noqa: E501
    out["a shape and what it was opened from"] = [
        ["a picture", "goTo('gallery'); document.querySelector('#media .g-pic').click()",
         "$('lb').open"],
        ["its run, then the shape", f"{shape}; window.was = location.hash; openRun(r); open3d(r)",
         "$('v3d').open && $('drawer').open && location.hash.startsWith('#3d=') && VIEWER"],
        ["Back leads to the run", "history.back()", "!$('v3d').open && $('drawer').open"],
        ["and to the picture", "history.back()",
         "!$('drawer').open && $('lb').open && location.hash === was"],
        ["X leads there too", "open3d(r); setTimeout(() => $('v3d-close').click(), 50)",
         "!$('v3d').open && $('lb').open && location.hash === was"],
        ["the picture's 더보기", "document.querySelector('.lb-more').click()",
         "$('tools').open && HIST.open.length === 2"],
        ["Back closes only that", "history.back()",
         "!$('tools').open && $('lb').open && location.hash === was"],
        ["자세히 from it", "document.querySelector('.lb-more').click(); "
         "[...$('tools').querySelectorAll('.lb-more-list button')].at(-1).click()",
         "!$('tools').open && $('lb').open && location.hash === was && HIST.open.length === 1"],
        ["a closed shape is freed", "", freed],
        ["a link", "location.hash = '#3d=' + encodeURIComponent(r.id)", "$('v3d').open"],
        ["leads to its run", "history.back()",
         "!$('v3d').open && $('drawer').open && VIEW === 'runs'"],
        ["then to the list", "history.back()", f"{SHUT} && location.hash === '#/runs'"],
        ["a link to a run that is gone", "location.hash = '#3d=lab%2Fnone'",
         f"{SHUT} && location.hash === '#/runs' && $('v3d-gone').textContent.includes('lab/none')"],
    ]  # fmt: skip
    kept = (
        "RUNS_UI.q === 'beam' && RUNS_UI.picked.length === 2 && "
        "document.querySelector('#runs .search input').value === 'beam'"
    )
    out["addresses of runs"] = [
        ["a search and two picks", "goTo('runs'); runsFind('beam'); "
         "for (const r of D.runs.runs.slice(0, 2)) runsPick(r.id)",
         kept],
        ["the comparison has an address", "openCompare()", "/^#compare=.+,.+/.test(location.hash)"],
        ["a compared run opens from its name", "document.querySelector('.runs-open').click()",
         "/^#run=/.test(location.hash) && !document.querySelector('.runs-legend')"],
        ["Back returns to the comparison", "history.back()",
         "/^#compare=/.test(location.hash) && !!document.querySelector('.runs-legend')"],
        ["and then to the list as it was", "history.back()",
         f"location.hash === '#/runs' && {SHUT} && {kept}"],
        ["a shape over a compared run", "openCompare(); "
         f"document.querySelector('.runs-open').click(); {shape}; open3d(r)",
         "$('v3d').open && HIST.open.length === 3"],
        ["is there again after a reload", "layersDown(0); HIST.past.clear(); "
         "histEnter(history.state.trabec, true)",
         "$('v3d').open && $('drawer').open && HIST.open.length === 3 && "
         "/^#3d=/.test(location.hash)"],
        ["with its way back", "history.go(-2)",
         "/^#compare=/.test(location.hash) && !!document.querySelector('.runs-legend')"],
        ["to the list", "history.back()", f"location.hash === '#/runs' && {SHUT} && {kept}"],
        ["another search, from another view", "goTo('spend'); runsFind('t8')",
         "RUNS_UI.q === 't8'"],
        ["leaves the first one alone", "history.go(-2)", kept],
        ["a run answers to its copy's id", "D.runs.runs[0].copies = ['other/copy']; "
         "location.hash = runsHash('run', ['other/copy'])",
         "$('drawer').open && location.hash === runsHash('run', [D.runs.runs[0].id])"],
        ["a link to two runs", "location.hash = runsHash('compare', D.runs.runs.slice(0, 2)"
         ".map(r => r.id))", "$('drawer').open && !!document.querySelector('.runs-legend')"],
        ["a run that is gone is said to be", "location.hash = '#run=gone'",
         f"location.hash === '#/runs' && {SHUT} && "
         "$('runs').textContent.includes('이 주소의 실행을 찾지 못했습니다')"],
    ]  # fmt: skip
    # pointer-events is off on a toast, so that it never takes a press: on for the look
    top = """(() => {
      const t = document.querySelector(".toast");
      if (!t) return false;
      t.style.pointerEvents = "auto";
      const r = t.getBoundingClientRect();
      return r.width > 0 && document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2) === t;
    })()"""
    # Its 2.6 s are held here: a busy page once froze for longer, and the toast had gone unseen.
    held = (
        "{ const wait = window.setTimeout; "
        "window.setTimeout = (f, ms, ...a) => ms === 2600 ? 0 : wait(f, ms, ...a); } "
    )
    word = "document.querySelectorAll('.toast').forEach(t => t.remove()); toast('word')"
    out["toast"] = [
        ["over the page", held + word, top],
        ["over an open drawer", f"openDrawer('t', 'b'); {word}", f"$('drawer').open && {top}"],
        ["and once it is closed", "$('drawer-close').click()", f"{SHUT} && {top}"],
        ["under a drawer opened after it", f"{word}; openDrawer('t', 'b')", top],
    ]  # fmt: skip
    return out


def focus_flows() -> dict[str, list[list[str]]]:
    """Like flows(): where the keyboard's focus stands after an act, and after a refresh took away
    what it was on. Never on the page's body, from which the next Tab starts at the top."""
    draw = "render()"  # the refresh, with other data
    ask = "D.state.data.decisions_pending"
    asks = "[1, 2].map(i => ({ id: 'q' + i, title: 'Q' + i, options: ['a', 'b'] }))"
    scenes = (
        "D.scenes = { scenes: ['a', 'b'].map(n => ({ name: n, root: 'lab', path: n + '.yaml', "
        "state: 'unconfirmed', needs_confirmation: true, command: 'confirm ' + n })) }"
    )
    on = "document.activeElement"
    silent = "!document.querySelector(':is([role=status], [aria-live=polite]) .ago')"
    title = f"{on} === $('view-title')"
    press = (
        "window.press = (...keys) => { for (const key of keys) document.activeElement"
        ".dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true })) }; "
        "window.shown = () => [...document.querySelectorAll('nav [aria-current=page]')]"
        ".map(b => b.id.slice(4)).join(); window.stops = () => stopsIn($('tabs').parentElement)"
        ".map(b => b.id.slice(4)).join()"
    )
    return {
        "the views as a nav": [
            ["one stop, the shown view", f"{press}; goTo('runs'); goTo('overview')",
             "shown() === 'overview' && stops() === 'overview'"],
            ["three arrows open nothing and add no history entry",
             "window.n = history.length; $('tab-overview').focus(); "
             "press('ArrowDown', 'ArrowDown', 'ArrowDown')",
             f"{on} === $('tab-gallery') && stops() === 'gallery' && VIEW === 'overview' && "
             "shown() === 'overview' && history.length === n && !HIST.moving"],
            ["the stop is the shown view again once the focus has left", "$('refresh').focus()",
             "stops() === 'overview'"],
            ["Home and End", "$('tab-runs').focus(); press('Home'); window.first = "
             "document.activeElement.id; press('End')",
             f"first === 'tab-overview' && {on} === $('tab-research') && VIEW === 'overview'"],
            ["a press opens it, one entry", f"{on}.click()",
             "VIEW === 'research' && shown() === 'research' && history.length === n + 1"],
            ["one Back undoes it", "history.back()",
             f"VIEW === 'overview' && shown() === 'overview' && stops() === {on}.id.slice(4)"],
        ],
        "the focus in the shell and the overview": [
            ["two questions wait", f"goTo('overview'); {ask} = {asks}; {draw}",
             f"document.querySelectorAll('[data-f^=\"wait:q\"]').length === 2 && {silent}"],
            ["the counts say what they count", "",
             "$('say-inbox').textContent.startsWith('질문 2건') && !$('tab-inbox').title"],
            ["the skip link leads into the view", "document.querySelector('.skip').click()",
             f"$('view-overview').contains({on}) && {on}.tabIndex === 0"],
            ["a question answered elsewhere: its neighbour",
             "document.querySelector('[data-f=\"wait:q2\"]').focus(); "
             f"{ask} = {asks}.slice(0, 1); {draw}",
             f"$('health').contains({on})"],
            ["a title leads to its view", "const b = document.querySelector('.ov-h button'); "
             "b.focus(); b.click()", f"VIEW !== 'overview' && {title}"],
        ],
        "the focus in the inbox": [
            ["two questions wait", f"goTo('inbox'); {ask} = {asks}; {scenes}; {draw}",
             "document.querySelectorAll('[data-ask]').length === 2"],
            ["a copied answer keeps no age where it is said",
             f"inboxMark({ask}[1], 'a'); INBOX.drawn.asks = null; {draw}",
             f"!!document.querySelector('.inbox-copied .ago') && {silent}"],
            ["a question answered elsewhere: the one in its place",
             "document.querySelector('[data-ask=q2] button').focus(); "
             f"{ask} = {asks}.slice(0, 1); {draw}", f"{on}.dataset.ask === 'q1'"],
            ["the last one: the words that none is left",
             f"document.querySelector('[data-ask=q1] button').focus(); {ask} = []; {draw}",
             f"{on}.matches('.inbox-noask')"],
            ["a scene confirmed while its drawer is open",
             "const b = document.querySelector('.inbox-row'); b.focus(); b.click(); "
             "D.scenes.scenes = D.scenes.scenes.filter(s => inboxKey(s) !== INBOX.key); "
             f"{ask} = {asks}; {draw}; closeDrawer()",
             f"{SHUT} && $('decide').contains({on})"],
            ["no scene left", "INBOX.el.search.querySelector('input').focus(); "
             f"D.scenes.scenes = []; {draw}", f"{on}.dataset.ask === 'q1'"],
        ],
    }  # fmt: skip


# The names of the runs that are cut, whatever columns the width leaves.
NAMES_WHOLE = (
    "document.querySelectorAll('.runs-row .ttl').length > 3 && "
    "![...document.querySelectorAll('.runs-row .run-id b')]"
    ".some(b => b.scrollWidth > b.clientWidth + 1)"
)
NAME_WIDTHS = (720, 768, 844, 901, 1024, 1181, 1301, 1440)


def phone_flows() -> dict[str, list[list[str]]]:
    """Like flows(), on a phone. `press` is what a tap does: a click on whatever lies on top."""
    press = (
        "window.press = (el, dx = .5) => { el.scrollIntoView({ block: 'center' }); "
        "const b = el.getBoundingClientRect(), x = b.x + b.width * dx, y = b.y + b.height / 2; "
        "document.elementFromPoint(x, y).dispatchEvent("
        "new MouseEvent('click', { bubbles: true, cancelable: true, detail: 1 })) }; "
        "window.row = n => document.querySelectorAll('.runs-row:not(.fold)')[n]; "
    )
    many = "document.querySelector('.runs-diff.many')"
    letter = f"{many}.querySelector('.runs-key').getBoundingClientRect()"
    return {
        "choosing runs": [
            ["the view", f"{press} goTo('runs')", "!!row(0)"],
            ["a name opens its run", "press(row(0).querySelector('.ttl'))", "$('drawer').open"],
            ["choosing", "closeDrawer(); runsChoosing(true)",
             f"{SHUT} && !!document.querySelector('.runs-table.choosing')"],
            ["the name picks", "press(row(0).querySelector('.ttl'))",
             f"RUNS_UI.picked.length === 1 && {SHUT}"],
            ["so does the state", "press(row(1).querySelector('.state'))",
             f"RUNS_UI.picked.length === 2 && {SHUT}"],
            ["and the tick", "press(row(2).querySelector('.pick input'))",
             f"RUNS_UI.picked.length === 3 && {SHUT}"],
            ["nothing in the row is a button", "",
             "!document.querySelector('.choosing .runs-row:not(.fold) button')"],
            ["three compared fit the drawer", "openCompare()",
             f"{many} && {many}.scrollWidth <= $('drawer-body').clientWidth && "
             "$('drawer-body').scrollWidth <= $('drawer-body').clientWidth"],
            ["the letters stay in sight", "$('drawer-body').scrollTop = 1e6",
             f"{letter}.top >= $('drawer-body').getBoundingClientRect().top - 1 && "
             f"{letter}.bottom < innerHeight"],
        ],
        "a menu of the run list": [
            ["the view, with filters however few its runs", f"{press} goTo('runs'); "
             "RUNS_UI.tools.find = true; RUNS_UI.drawn = null; renderRuns()", "!!row(3)"],
            ["the filters unfold", "press(document.querySelector('.runs-more'))",
             "!!document.querySelector('.runs-filters.open')"],
            ["a menu", "press(document.querySelector('.runs-menu > summary')); "
             "document.querySelector('.runs-menu').open = true",
             "!!document.querySelector('.runs-menu[open]')"],
            ["a press beside it closes it, no more", "press(row(3), .9)",
             f"!document.querySelector('.runs-menu[open]') && {SHUT}"],
            ["the next one opens the run", "press(row(3), .9)", "$('drawer').open"],
        ],
        "the order's value": [
            ["by cost", "goTo('runs'); runsSortBy('usd')",
             "/^\\d+\\.\\d{3} USD/.test(document.querySelector('.runs-row .by').innerText)"],
            ["the J/J0 has its name", "runsSortBy('j')",
             "/^J\\/J0 0\\.\\d{3}/.test(document.querySelector('.runs-row .by').innerText)"],
        ],
    }  # fmt: skip


def key_flows() -> dict[str, list[list[str]]]:
    """Like flows(), with real keys: "key:PageDown" is what a keyboard sends."""
    still = "scrollY === 60"
    out = {}
    for name, act, box in (
        ("run", "openRun(D.runs.runs.find(r => r.design))", "drawer-body"),
        ("comparison", "for (const r of D.runs.runs.slice(0, 3)) runsPick(r.id); openCompare()",
         "drawer-body"),
        ("shortcuts", "openKeys()", "keys-body"),
        ("a layer to come", "const d = document.createElement('dialog'); "
         "d.append(h('button', {}, 'x'), h('div', { id: 'own', style: "
         "'height:100px;overflow:auto' }, h('p', { style: 'height:900px' }, 'long'))); "
         "document.body.append(d); layer({ dialog: d })", "own"),
    ):  # fmt: skip
        top = f"Math.round($('{box}').scrollTop)"
        out[f"the scroll keys: {name}"] = [
            ["the page is scrolled", "goTo('runs'); document.body.style.minHeight = '3000px'; "
             "scrollTo(0, 60)", still],
            ["it opens", act, "!!document.querySelector('dialog[open]')"],
            ["Page Down moves it and not the page", "key:PageDown", f"{top} > 40 && {still}"],
            ["again, past its end", "key:PageDown*40", f"{top} > 40 && {still}"],
            ["Home", "key:Home", f"{top} === 0 && {still}"],
            ["Down", "key:ArrowDown", f"{top} > 0 && {still}"],
            ["End", "key:End", f"{top} > 40 && {still}"],
            ["Esc leaves the page where it was", "key:Escape", f"{SHUT} && {still}"],
        ]  # fmt: skip
    kept = "document.activeElement !== document.body"
    button = "[...document.querySelectorAll('{} button')].find(b => b.textContent.includes('{}'))"
    many = ("const more = n => Array.from({ length: n }, (_, i) => ({ ...D.runs.runs[0], "
            "id: 'x' + i, out_dir: 'x' + i, copies: [] })); "
            "D.runs = { ...D.runs, runs: [...D.runs.runs, ...more(60)] }; "
            "renderRuns(); ")  # fmt: skip
    row = "document.activeElement.closest('.runs-row')"
    out["the focus after a press in 실행"] = [
        ["a long list, whole up to its button", f"goTo('runs'); {many}",
         "document.querySelector('#runs [data-f=rest]') "
         "&& document.querySelectorAll('.runs-row').length >= RUNS_PAGE"],
        ["", "window.n = "
         "document.querySelectorAll('.runs-row').length; "
         + button.format("#runs", "나머지") + ".focus()", "n > 5"],
        ["more rows: the first new one", "key:Enter",
         f"{row} && [...document.querySelectorAll('.runs-row')].indexOf({row}) === n"],
        ["a filter and its token", "const box = "
         "document.querySelector('.runs-menu input[type=checkbox]'); box.click(); "
         "document.querySelector('#runs .runs-token').focus()",
         "document.activeElement.matches('.runs-token')"],
        ["the token goes away", "key:Enter",
         f"!document.querySelector('.runs-tokens .runs-token') && {kept}"],
        ["two picked", "for (const r of D.runs.runs.slice(0, 2)) runsPick(r.id); "
         "document.querySelector('.runs-bar .runs-token').focus()",
         "document.activeElement.matches('.runs-bar .runs-token')"],
        ["one taken out", "key:Enter", f"RUNS_UI.picked.length === 1 && {kept}"],
        ["all taken out", button.format(".runs-bar", "비우기") + ".focus()",
         "document.activeElement.textContent === '비우기'"],
        ["the bar is gone", "key:Enter", f"RUNS_UI.picked.length === 0 && {kept}"],
        ["nothing found", "runsFind('no such run'); "
         + button.format("#runs", "찾는 말") + ".focus()",
         "document.activeElement.textContent === '찾는 말 지우기'"],
        ["the search cleared", "key:Enter", f"RUNS_UI.q === '' && {kept}"],
    ]  # fmt: skip
    # `kept(sel)`: how many of the elements that stood there before are gone; `one(k, f)`: the next
    # answer of source k, in which f changed one record
    spy = ("window.kept = sel => { const now = new Set(document.querySelectorAll(sel)); "
           "return was[sel].filter(x => !now.has(x)).length; }; window.was = {}; "
           "window.stand = sel => { was[sel] = [...document.querySelectorAll(sel)]; }; "
           "window.one = (k, f) => { const c = structuredClone(D[k]); f(c); D[k] = c; "
           "render(new Set([k])); }; ")  # fmt: skip
    rows, lis = "#runs tr[data-id]", "#decide .inbox-list > li"
    j = "one('runs', c => { c.runs.find(r => r.id === 'x7').j_ratio = 0.123; })"
    out["one record of many changed"] = [
        ["a long list", f"{spy} goTo('runs'); {many}",
         "document.querySelector('#runs [data-f=rest]') "
         "&& document.querySelectorAll('.runs-row').length >= RUNS_PAGE"],
        ["all of it, in slices", ""
         + button.format("#runs", "나머지") + ".click(); window.first = "
         "document.querySelectorAll('.runs-row').length",
         "first < D.runs.runs.length && "
         f"document.querySelectorAll('{rows}').length >= 61"],
        ["one row is drawn again, the focus stays", f"stand('{rows}'); window.at = "
         "document.querySelector('[data-f=\"x40|open\"]'); at.focus({ preventScroll: true }); "
         + j, f"kept('{rows}') === 1 && document.activeElement === at"],
        ["the same answer again draws none", f"stand('{rows}'); one('runs', () => {{}})",
         f"kept('{rows}') === 0 && document.activeElement === at"],
        ["a tick draws none", "runsPick('x3')", f"kept('{rows}') === 0 && "
         "document.querySelector('tr[data-id=x3]').matches('.on:has(input:checked)')"],
        ["the open run stays", "openRun(D.runs.runs.find(r => r.id === 'x9')); window.body0 = "
         "$('drawer-body').firstChild; " + j.replace("0.123", "0.456"),
         f"$('drawer').open && $('drawer-body').firstChild === body0 && kept('{rows}') === 1"],
        ["지출: the batch of the run", "history.back(); goTo('spend'); "
         "stand('.spend-table tbody tr'); one('runs', c => { "
         "c.runs.find(r => SPEND.rows.some(e => e.out_dir === r.out_dir)).status = 'failed'; })",
         "was['.spend-table tbody tr'].length > 1 && kept('.spend-table tbody tr') === 1"],
        ["정할 것: the scene", "goTo('inbox'); one('scenes', c => { c.scenes = [1, 2, 3].map(n => "
         "({ name: 's' + n, root: 'r', path: `p/s${n}.yaml`, state: 'unconfirmed', said: 'x', "
         "needs_confirmation: true, assumed: n, modified_at: '2026-12-20T10:00:00Z' })); }); "
         f"stand('{lis}'); one('scenes', c => {{ c.scenes[1].assumed = 77; }})",
         f"was['{lis}'].length === 3 && kept('{lis}') === 1"],
        ["연구: the lane", "goTo('research'); stand('#lanes .rs-lane'); one('state', c => { "
         "c.data.lanes[0].summary = 'other'; })",
         "was['#lanes .rs-lane'].length > 1 && kept('#lanes .rs-lane') === 1"],
    ]  # fmt: skip
    out["what is still to come has its place"] = [
        ["실행 waits in one line", "goTo('runs'); window.runs0 = D.runs; delete D.runs; "
         "renderRuns()", "$('runs').hidden && $('runs-best').hidden && !$('runs-wait').hidden"],
        ["a loss is told", "FAILED.runs = 'HTTP 500'; renderRuns()",
         "!$('runs').hidden && $('runs-wait').hidden && $('runs').textContent.includes('못했')"],
        ["the list is back", "delete FAILED.runs; D.runs = runs0; renderRuns()",
         "!$('runs').hidden && $('runs-wait').hidden && document.querySelector('.runs-row') "
         "&& !document.querySelector('#view-runs [data-wait]')"],
        ["연구: the lanes start under the window", "goTo('research'); "
         "$('verdicts').style.minHeight = ''; window.v0 = D.verdicts; "
         "delete D.verdicts; renderVerdicts(); window.low = $('lanes').getBoundingClientRect().top",
         "low >= innerHeight"],
        ["and come up when it takes long", "$('verdicts').getAnimations()[0].finish()",
         "$('lanes').getBoundingClientRect().top < innerHeight"],
        ["개요: plates stand for the designs", "D.verdicts = v0; render(); goTo('overview'); "
         "window.top1 = document.querySelector('.ov-figures').getBoundingClientRect().top; "
         "window.m0 = D.media; delete D.media; renderHome()",
         "document.querySelectorAll('.ov-coming li').length === 3 && Math.abs(top1 - "
         "document.querySelector('.ov-figures').getBoundingClientRect().top) < 60"],
        ["", "D.media = m0; render()", "!document.querySelector('.ov-coming')"],
    ]  # fmt: skip
    # R10-27: the record of a listed run opens it, found by its place alone; any other does not
    ev, past = (f"document.querySelector('.rs-{t} tbody tr')" for t in ("ev", "past"))
    record = ("{ status: 'pass', root: 'r', example: 'e', h_mm: 2, at: '2026-12-20T10:00:00Z', "
              "at_from: 'stamp', supplementary: false, sigmas: {} }")  # fmt: skip
    out["연구: a record opens its run"] = [
        ["one known, one not", "goTo('research'); window.v0 = D.verdicts; "
         "window.r0 = D.runs.runs.find(r => r.source === 'modal'); "
         f"window.rec = path => ({{ ...{record}, root: r0.root, path }}); "
         "D.verdicts = { errors: [], verdicts: [{ question: 'Q4', status: 'pass', results: "
         "[rec(`build/modal/${r0.out_dir}/${r0.case}/q4/q4.json`), rec('build/other/q4.json'), "
         "rec(`build/modal/${r0.out_dir}/${r0.case}/q4b/q4.json`)], "
         "examples: [{ example: 'e', status: 'pass', record: 1, records: [0, 1, 2] }] }] }; "
         "renderVerdicts(); document.querySelector('.rs-old').open = true",
         f"!{ev}.matches('.opens') && !{ev}.querySelector('button, .chev') && "
         "document.querySelectorAll('.rs-past tr.opens .chev').length === 2"],
        ["by the pointer, anywhere in the row", f"{past}.querySelector('td').click()",
         "$('drawer').open && location.hash.startsWith('#run=')"],
        ["Back returns to the row", "history.back()", "!$('drawer').open && VIEW === 'research' "
         f"&& document.activeElement === {past}.querySelector('button')"],
        ["by its button", f"window.b0 = {past}.querySelector('button'); b0.focus(); b0.click()",
         "$('drawer').open"],
        ["and Back to the row", "history.back()",
         "!$('drawer').open && document.activeElement === b0"],
        ["a run the list lost opens nothing", "window.runs1 = D.runs; "
         "D.runs = { ...runs1, runs: [] }; renderVerdicts()",
         "!document.querySelector('.rs-past .opens, .rs-past button')"],
        ["", "D.runs = runs1; D.verdicts = v0; renderVerdicts()", "!$('drawer').open"],
    ]  # fmt: skip
    note, band = "$('lanes').querySelector('.quiet')", "$('offline')"
    out["a lost load in 연구"] = [  # the PR list is GitHub's: 주의 in 개요 too
        ["the PR list is a caution", "goTo('research'); D.prs = { ...D.prs, error: 'x' }; render()",
         "$('rs-noprs') && !$('rs-noprs').matches('.lost')"],
        ["our own record is a fault, told over the view, which stays as it was",
         "D.prs = { ...D.prs, error: null }; render(); window.top0 = "
         "$('lanes').getBoundingClientRect().top; FAILED.state = 'HTTP 500'; render()",
         f"!{note} && {band}.dataset.state === 'lost' "
         f"&& {band}.textContent.includes('진행 기록을') "
         "&& $('lanes').getBoundingClientRect().top === top0"],
        ["", "delete FAILED.state; render()", f"!{note} && {band}.hidden"],
    ]  # fmt: skip
    say = "$('said').textContent"
    out["a search box"] = [
        ["over the page", "window.hits = [1, 2].map(n => h('button', { onclick: () => "
         "window.hit = n }, 'hit' + n)); const box = searchBox('t', '', v => { window.q = v; "
         "said(v ? 'left ' + v.length : 'all') }, () => hits); "
         "$('runs').prepend(box, ...hits); goTo('runs'); box.querySelector('input').focus()",
         "document.activeElement.type === 'search'"],
        ["typed", "key:a", "q === 'a'"],
        ["said once it pauses", "", f"{say} === 'left 1'"],
        ["Enter opens none of two", "key:Enter", "!window.hit"],
        ["Down goes to the first", "key:ArrowDown", "document.activeElement === hits[0]"],
        ["Enter opens the only one", "hits.pop(); document.querySelector('#runs input').focus()",
         "document.activeElement.type === 'search'"],
        ["", "key:Enter", "window.hit === 1"],
        ["Esc clears and stays", "key:Escape", "q === '' && document.activeElement.value === ''"],
        ["the refresh says nothing", "SAID.mute = true; said('poll'); SAID.mute = false; "
         "window.t0 = Date.now()", f"Date.now() - t0 > 900 && {say} === 'all'"],
        ["a layer has the region", "openDrawer('t', 'b'); said('in it')",
         f"$('said').parentNode === $('drawer') && {say} === 'in it'"],
        ["? lists the keys over it", "key:?", "$('keys').open && $('drawer').open"],
        ["and closes again", "key:?", "!$('keys').open && $('drawer').open"],
        ["the keys of a view rest under it", "key:/",
         "$('drawer').contains(document.activeElement)"],
    ]  # fmt: skip
    on = "document.activeElement"
    title = f"{on} === $('view-title')"
    out["from the title into the list"] = [
        ["runs", "goTo('runs'); $('view-title').focus()", title],
        ["Down is the first run", "key:ArrowDown",
         f"{on} === document.querySelector('.runs-table tbody .ttl')"],
        ["a view without a list", "goTo('overview'); document.body.style.minHeight = '3000px'; "
         "$('view-title').focus(); addEventListener('keydown', () => setTimeout(() => "
         "{ window.y0 = scrollY; }), { once: true })", title],
        ["scrolls", "key:ArrowDown", f"{title} && scrollY > 0"],
        # an animated scroll starts at 0, and is lost when the next frame is late (views_cdp.mjs)
        ["at once, not with a later frame", "", "y0 > 0 && y0 === scrollY"],
        ["the palette knows a state", "window.word = RUN_ST[runVerdict(D.runs.runs[0])][3]; "
         "$('palette-open').click(); $('pal-q').value = word; "
         "$('pal-q').dispatchEvent(new Event('input', { bubbles: true }))",
         "palShown.some(e => e.id === 'run:' + D.runs.runs[0].id || e.id === 'find:runs')"],
        ["and hands many runs to their list", "layerShut($('palette')); runsFind(word)",
         "VIEW === 'runs' && document.querySelector('#runs .search input').value === word"],
    ]  # fmt: skip
    return out


TINY = "a picture at 400 % zoom"


def tiny_flow() -> list[list[str]]:
    """The picture has the room; what else its window can do is in 더보기, in words."""
    sheet = "[...$('tools').querySelectorAll('.lb-more-list button')].map(b => b.textContent)"
    return [
        ["a picture", "goTo('gallery'); document.querySelector('#media .g-pic').click()",
         "$('lb').open && !!document.querySelector('.lb-view')"],
        ["it has the width", "", "$('lb-media').clientWidth > 320 && "
         "$('lb-media').clientHeight > 170"],
        ["whose it is stays in sight", "",
         "$('lb-cap').querySelector('.ver').getBoundingClientRect().bottom <= "
         "$('lb-media').getBoundingClientRect().top"],
        ["the rest in 더보기", "document.querySelector('.lb-more').click()",
         f"$('tools').open && "
         f"['실행 기록', '다음 그림', '자세히'].every(w => {sheet}.includes(w))"],
    ]  # fmt: skip


# Every size at which something stands at the page's foot or top: 200 % and 400 % zoom.
STOP_VIEWS = ("overview", "inbox", "runs", "gallery", "spend", "research")
STOP_SIZES = ((720, 500), (360, 250))


# The server has been silent for a while: its band stands over the page's top.
# A stable gutter keeps the scroll bar's place, also in headless Chromium, which draws no bar.
EDGE = [
    ["the page before", "goTo('runs'); window.wide = () => "
     "document.querySelector('.main').getBoundingClientRect().right; scrollTo(0, 40); "
     "window.was = [wide(), scrollY]", "wide() < innerWidth && scrollY === was[1]"],
    ["a layer reaches the window's edge, the page keeps its place", "$('palette-open').click(); "
     "openRun(D.runs.runs[0].id ? D.runs.runs[0] : null)",
     "Math.abs($('drawer').getBoundingClientRect().right - innerWidth) < 1 && "
     "wide() === was[0] && scrollY === was[1]"],
    ["closed, nothing moved", "while (HIST.open.length) HIST.open.at(-1).close()",
     "!document.querySelector('dialog[open]') && wide() === was[0] && scrollY === was[1]"],
]  # fmt: skip
# The files do not come, then the server is back: every picture returns without a reload (R8-08).
LOST = "[...document.querySelectorAll('#media [data-lost]')]"
PLATES = [
    ["a picture says it did not come", "goTo('gallery')",
     f"{LOST}.length > 0 && document.querySelector('#media .g-none').textContent"
     ".includes('불러오지 못했습니다')"],
    ["nothing is called deleted", "", "!$('media').textContent.includes('지워졌습니다')"],
    ["the server is back", "serve", "true"],
    ["the pictures are, too", "serverBack('back')",
     f"{LOST}.length === 0 && !document.querySelector('#media .g-none')"],
]  # fmt: skip
# The browser takes the graphics away and gives them back: the same view, no label alone (R8-10).
LABELS = (
    "[...document.querySelectorAll('#v3d .v3d-label')].filter(e => e.style.display !== 'none' "
    "&& getComputedStyle(e).visibility !== 'hidden').length"
)
CONTEXT = [
    ["a shape", "open3d(D.runs.runs.find(r => r.design && r.scene))",
     "$('v3d').dataset.state === 'ready' && $('v3d').dataset.scene === 'drawn'"],
    ["the graphics are gone", "window.pose = JSON.stringify(VIEWER.pose()); "
     "window.gl = VIEWER.renderer.getContext().getExtension('WEBGL_lose_context'); "
     "gl.loseContext()",
     f"document.querySelector('#v3d .v3d-msg').textContent.includes('끊겨') && {LABELS} === 0"],
    ["they are back", "gl.restoreContext()",
     "!document.querySelector('#v3d .v3d-msg').textContent && "
     "!document.querySelector('#v3d [data-lost]') && JSON.stringify(VIEWER.pose()) === pose"],
]  # fmt: skip
# A slow machine: shadow, smoothing and half the pixels go while the view turns, and all is back at
# rest: the same picture, in the one graphics context there is (R9-14).
DRESS = "[VIEWER.sun.castShadow, VIEWER.renderer.getPixelRatio() / VIEWER.ratio, !!VIEWER.plain]"
TURNED = [
    [*CONTEXT[0]],
    ["a picture of it", "VIEWER.stands(); window.ctxs = 0; "
     "const get = HTMLCanvasElement.prototype.getContext; "
     "HTMLCanvasElement.prototype.getContext = function (k, ...a) "
     "{ if (/webgl/.test(k)) ctxs++; return get.call(this, k, ...a); }; "
     "VIEWER.renderNow(); window.rest = VIEWER.renderer.domElement.toDataURL()",
     f"rest.length > 1e4 && JSON.stringify({DRESS}) === '[true,1,false]'"],
    ["turned on a quick machine", "VIEWER.pace.level = 0; VIEWER.turns(); VIEWER.renderNow(); "
     f"window.quick = JSON.stringify({DRESS})", "quick === '[true,1,false]'"],
    ["turned on a slow one", "VIEWER.pace.rested = () => {}; VIEWER.pace.level = 1; "
     f"VIEWER.turns(); VIEWER.renderNow(); window.slow = JSON.stringify({DRESS})",
     "slow === '[false,0.5,true]'"],
    ["at rest again", "", f"JSON.stringify({DRESS}.slice(0, 2)) === '[true,1]'"],
    ["the same picture", "VIEWER.renderNow(); "
     "window.after = VIEWER.renderer.domElement.toDataURL()", "after === rest && ctxs === 0"],
    ["closed, all is freed", "history.back()",
     "!VIEWER.plain && VIEWER.renderer.info.memory.geometries === 0"],
]  # fmt: skip
# Nothing of the 3D library before a press (a hand over a button is none), then all at once (R9-09).
ASKED = (
    "performance.getEntriesByType('resource').filter(e => "
    "/three|viewer3d|viewer-words|-geom|\\.stl|scene\\.json/.test(e.name))"
)
LIBRARY = [
    ["the list, a hand over its 3D buttons", "goTo('runs'); "
     "for (const b of document.querySelectorAll('button')) for (const t of "
     "['pointerover', 'pointerenter', 'mouseover', 'focus']) b.dispatchEvent(new Event(t))",
     f"VIEW === 'runs' && {ASKED}.length === 0"],
    ["a press", "const real = window.fetch; window.sent = []; "
     "window.fetch = (u, ...a) => { sent.push([String(u), !!VIEWER]); return real(u, ...a); }; "
     f"{CONTEXT[0][1]}; window.ahead = "
     "document.querySelectorAll('link[rel=modulepreload][data-v3d]').length", CONTEXT[0][2]],
    # nothing waited for another: all on their way before the first of the library was there
    ["all were asked for side by side", "",
     "ahead === V3D_PARTS.length && /design\\.stl/.test(sent) && /scene\\.json/.test(sent) "
     "&& sent.every(([u, late]) => !u.includes('/files/') || !late) "
     f"&& {ASKED}.filter(e => /\\.js$/.test(e.name)).length === ahead"],
]  # fmt: skip
# A picture and a shape written again under the same name, with the same size, in the same second
# (R9-01). `D` is asked for as the page's own refresh does it.
ONE = "D.runs.runs.find(r => r.design && r.id.includes('beam-a'))"
PIC = 'img[src*="beam-a/design.png"]'
KEPT = (
    "JSON.stringify([VIEWER.pose().map(x => x.toFixed(6)), VIEWER.cut, VIEWER.layers.loads, "
    "document.querySelector('#v3d-cut').getAttribute('aria-pressed')])"
)
SHAPE = "String(VIEWER.groups.shape.children[0].geometry.getAttribute('position').array)"
LOADS = "performance.getEntriesByType('resource').filter(e => e.name.includes('/files/')).length"
AGAIN_TILE = [
    ["the tile", "goTo('gallery'); "
     f"window.tile = () => document.querySelector('#media .g-pic {PIC}')",
     "tile() && tile().complete && tile().naturalWidth"],
    ["an answer without a change", f"window.old = tile(); window.src = old.src; "
     f"window.n = {LOADS}; tile().closest('button').focus(); load()",
     f"tile() === old && {LOADS} === n"],
    ["watched", "window.blank = 0; (function f() { const t = tile(); "
     "if (!t || !t.complete || !t.naturalWidth) blank++; requestAnimationFrame(f); })()", "true"],
    ["written again", "again", "true"],
    ["the new one", "load()",
     "tile() && tile().src !== src && tile().src.split('?')[0] === src.split('?')[0] "
     "&& tile().naturalWidth && blank === 0 "
     "&& document.activeElement === tile().closest('button')"],
]  # fmt: skip
AGAIN_LARGE = [
    ["the tile", *AGAIN_TILE[0][1:]],
    ["at full size, near", "tile().closest('button').click(); "
     "setTimeout(() => { lbZoomBy(3, 40, 20); window.big = () => "
     "document.querySelector('#lb-media img'); window.src = big().src; "
     "window.view = JSON.stringify(LB.view); window.count = LB.count.textContent }, 200)",
     "window.view && LB.view.s === 3 && big().naturalWidth"],
    ["written again", "again", "true"],
    ["the new one, as near", "load()",
     "big().src !== src && big().naturalWidth && JSON.stringify(LB.view) === view "
     "&& big().style.transform.includes('scale(3)') && LB.count.textContent === count "
     "&& document.querySelector('#lb-strip [aria-current] img, #lb-strip .on img, "
     f"#lb-strip {PIC}').src === big().src"],
]  # fmt: skip
AGAIN_SHAPE = [
    ["a shape", f"open3d({ONE})", CONTEXT[0][2]],
    ["turned and cut", "VIEWER.press('ArrowLeft'); VIEWER.press('+'); v3dCutOn(0); "
     f"VIEWER.setLayer('loads', false); window.kept = {KEPT}; window.was = {SHAPE}",
     f"{KEPT} === kept && VIEWER.cut"],
    ["written again", "again", "true"],
    ["the new one, seen as before", "load()", f"{SHAPE} !== was && {KEPT} === kept"],
    ["said in a sentence", "",
     "document.querySelector('#v3d .v3d-msg').textContent.includes('새로 쓰여') "
     "&& $('v3d').dataset.state === 'ready'"],
    ["and no more after that", f"window.n = {LOADS}; load()", f"{LOADS} === n"],
]  # fmt: skip
AGAIN = {
    "a tile written again": AGAIN_TILE,
    "a picture written again at full size": AGAIN_LARGE,
    "a shape written again": AGAIN_SHAPE,
}


def versioned(answers: dict, root: Path) -> dict:
    """`answers` with the version of every served file in its address."""
    from dashboard.files import version

    def walk_(x, key=None):
        if isinstance(x, dict):
            return {k: walk_(v, k) for k, v in x.items()}
        if isinstance(x, list):
            return [walk_(v) for v in x]
        if key != "url" or not isinstance(x, str) or not x.startswith("/files/"):
            return x
        path = x.split("?")[0]
        return f"{path}?v={version((root / unquote(path).split('/', 3)[3]).stat())}"

    return walk_(answers)


def rewritten(tmp: Path, name: str, steps: list) -> dict:
    """The page of one flow over a site of its own, one picture and one shape of which are written
    again on the way: turned by half a turn or mirrored, so of the same size to the byte."""
    from PIL import Image

    roots, state = shots.made_up_site(tmp / "a")
    root, run = Path(roots[0]), "build/local/beam-a/"
    new = tmp / "new"
    new.mkdir()
    cells = [(x, y, z) for x in range(24) for y in range(8) for z in range(8)]
    size = (root / run / "design.stl").stat().st_size
    count = (size - 84) // (50 * 12)
    (new / "design.stl").write_bytes(shots._voxel_stl([cells[0], *cells[1 - count :]], 2.5))
    pic = root / run / "design.png"
    with Image.open(pic) as im:
        im.convert("RGB").save(pic, compress_level=0)
        im.convert("RGB").rotate(180).save(new / "design.png", compress_level=0)
    files = {str(root / run / f): str(new / f) for f in ("design.stl", "design.png")}
    assert all(Path(a).stat().st_size == Path(b).stat().st_size for a, b in files.items())
    with shots.serve(roots, state) as base:
        first = versioned(shots.record(base), root)
        then = json.loads(json.dumps(first))
        for part in (then["/api/runs"], then["/api/media"]):
            renew(part)
        feed = {"bodies": shots.with_status(first), "fail": [],
                "then": {"bodies": shots.with_status(then), "files": files}}  # fmt: skip
        page = {"key": name, "steps": steps, "scenario": "again", "width": 1200, "height": 720}
        page |= {"scale": 1, "phone": False, "dark": False, "focus": False, "wait": None}
        (got,) = shots.visit(base, [{**page, "hash": ""}], {"again": feed}, None, browsers=1)
    return got


def renew(x) -> None:
    """The answer after the files of beam-a were written again: other versions, another digest."""
    if isinstance(x, dict):
        url = x.get("url")
        if isinstance(url, str) and "beam-a/design." in url:
            x["url"] = url[:-4] + "0000"
            if "id" in x:
                x["id"] = "0" * len(x["id"])
    for v in x.values() if isinstance(x, dict) else x if isinstance(x, list) else ():
        renew(v)


SILENT = "lastOk = Date.now() - 2e5; shellWoke = 0; renderFresh()"


# For one pass over the pages on a CI runner, which may take 20 s for one 3D frame (STEP_MS of
# views_cdp.mjs). The default of 170 s leaves the driver 100.
CI_LIMIT_S = 480.0


LOST_FIRST = "first answers past the page's limit"


def walk(base: str) -> dict[str, dict]:
    with tempfile.TemporaryDirectory(prefix="trabec-views-") as tmp:
        feeds = shots.scenarios(shots.record(base), ("normal", "long"), Path(tmp))
    page = {"scenario": "normal", "width": 1200, "height": 420, "scale": 1, "phone": False}
    page |= {"dark": False, "focus": False, "wait": None, "hash": ""}
    jobs = [{"key": name, "steps": steps, **page} for name, steps in flows().items()]
    keyed = {**page, "width": 1200, "height": 360}
    jobs += [{"key": name, "steps": steps, **keyed} for name, steps in key_flows().items()]
    jobs += [{**page, "key": f"stops of {v} at {w}", "stops": 80, "width": w, "height": h,
              "hash": "" if v == "overview" else f"#/{v}"}
             for w, h in STOP_SIZES for v in STOP_VIEWS]  # fmt: skip
    jobs += [{**page, "key": f"stops of {v}, no server", "stops": 80, "width": 720, "height": 500,
              "hash": f"#/{v}", "before": SILENT} for v in ("inbox", "runs")]  # fmt: skip
    jobs += [{"key": name, "steps": steps, **page} for name, steps in focus_flows().items()]
    small = {**page, "width": 390, "height": 844, "phone": True}
    jobs += [{"key": name, "steps": steps, **small} for name, steps in phone_flows().items()]
    names = [["every name whole", "goTo('runs'); RUNS_UI.all = true; renderRuns()", NAMES_WHOLE]]
    jobs += [{**page, "key": f"names at {w}", "steps": names, "width": w, "phone": w < 1100}
             for w in NAME_WIDTHS]  # fmt: skip
    jobs.append({**page, "key": "the edge of a layer", "steps": EDGE})
    feeds["no files"] = {**feeds["normal"], "fail": ["/files/"]}
    jobs.append({**page, "key": "pictures come back", "scenario": "no files", "steps": PLATES})
    jobs.append({**page, "key": "graphics come back", "steps": CONTEXT})
    jobs.append({**page, "key": "turned on a slow machine", "steps": TURNED})
    jobs.append({**page, "key": "the 3D library", "steps": LIBRARY})
    jobs.append({**page, "key": TINY, "steps": tiny_flow(), "width": 360, "height": 250})
    phone = shots.make_jobs(("runs",), ("normal", "long"), (390,), ("light",), None)
    jobs += [{**j, "key": f"every run, {j['situation']}", "probe": EVERY_RUN} for j in phone]
    acts = ["run", "compare", "cut", "palette", "more", "picture"]
    design = shots.pick_design(shots.record(base)["/api/runs"]["runs"])
    acts = [(n, shots.LAYERS[n][1].replace("DESIGN", json.dumps(design))) for n in acts]
    acts = "[" + ", ".join(f"[{json.dumps(n)}, async () => {{ {a} }}]" for n, a in acts) + "]"
    acts = acts.replace(
        "document.querySelector('#media", "goTo('gallery'); document.querySelector('#media"
    )
    probe = UNDER_THE_NOTCH.replace("INSETS", json.dumps(INSETS)).replace("OPEN", acts)
    late = {f"/api/{k}": 21000 for k in shots.API}  # past ASK_LIMIT_MS of ask.js
    feeds["first answers late"] = {**feeds["normal"], "first": late}
    jobs.append({**page, "key": LOST_FIRST, "scenario": "first answers late", "hash": "#/inbox"})
    side = {"width": 844, "height": 390, "phone": True, "insets": INSETS, "probe": probe}
    jobs.append({"key": "under the notch", **page, **side})
    limit = CI_LIMIT_S if os.environ.get("CI") else 170.0
    browsers = 1 if os.environ.get("CI") else 2
    pages = shots.visit(base, jobs, feeds, None, browsers=browsers, timeout=limit)
    return {p["key"]: p for p in pages}


OTHERS = (
    "own",
    "a step inside the drawer",
    "a shape and what it was opened from",
    "toast",
    "addresses of runs",
)


@pytest.mark.parametrize("name", [*phone_flows(), *(f"names at {w}" for w in NAME_WIDTHS)])
def test_the_run_list_under_a_finger_and_at_every_width(report, name):
    test_back_closes_the_top_layer_and_a_toast_lies_over_it(report, name)


@pytest.mark.parametrize("name", key_flows())
def test_the_keyboard(report, name):
    """With a layer open Page Down once ran the list under it away, and a pressed control that went
    away took the focus along to the top of the page."""
    test_back_closes_the_top_layer_and_a_toast_lies_over_it(report, name)


def test_an_open_layer_reaches_the_edge_and_the_page_stays(report):
    """A strip of 15 px stood undimmed at the right of every layer: the gutter of the page."""
    name = "the edge of a layer"
    test_back_closes_the_top_layer_and_a_toast_lies_over_it(report, name)


@pytest.mark.parametrize("name", ["pictures come back", "graphics come back"])
def test_a_loss_ends_without_a_reload(report, name):
    test_back_closes_the_top_layer_and_a_toast_lies_over_it(report, name)


@pytest.mark.parametrize("name", ["turned on a slow machine", "the 3D library"])
def test_what_the_3d_view_costs(report, name):
    test_back_closes_the_top_layer_and_a_toast_lies_over_it(report, name)


@pytest.fixture(scope="module")
def again(tmp_path_factory):
    with ThreadPoolExecutor(1 if os.environ.get("CI") else 3) as pool:
        made = {n: pool.submit(rewritten, tmp_path_factory.mktemp("again"), n, s)
                for n, s in AGAIN.items()}  # fmt: skip
        return {n: f.result() for n, f in made.items()}


@pytest.mark.parametrize("name", AGAIN)
def test_a_file_written_again_takes_the_place_of_the_old_one(again, name):
    """A new picture under an old name, size and second once stayed the old one until a reload, and
    an open shape for good (R9-01)."""
    test_back_closes_the_top_layer_and_a_toast_lies_over_it({"flows": again}, name)


def test_a_picture_at_400_percent_zoom_has_the_room(report):
    test_back_closes_the_top_layer_and_a_toast_lies_over_it(report, TINY)


STOP_PAGES = [f"{v} at {w}" for v in STOP_VIEWS for w, _ in STOP_SIZES]
STOP_PAGES += ["inbox, no server", "runs, no server"]


@pytest.mark.parametrize("name", STOP_PAGES)
def test_no_stop_is_covered(report, name):
    page = report["flows"][f"stops of {name}"]
    assert page["stops"] > 3
    assert not page["findings"], "\n".join(
        f'{f["element"]} "{f["text"]}": {f["detail"]}' for f in page["findings"]
    )


@pytest.mark.parametrize("name", [*LAYERS, *OTHERS])
def test_back_closes_the_top_layer_and_a_toast_lies_over_it(report, name):
    page = report["flows"][name]
    wrong = [f"{f['element']}: {f['detail']} ({f['text']})" for f in page["findings"]]
    assert page["steps"] and not wrong, "\n".join(wrong)


@pytest.mark.parametrize("name", list(focus_flows()))
def test_the_keyboard_never_loses_its_place(report, name):
    test_back_closes_the_top_layer_and_a_toast_lies_over_it(report, name)


def test_the_refresh_check_waits_until_the_page_is_connected(report):
    """On a starved machine every first request passed the page's limit. The page said that the
    server was lost, the check's own refresh brought it back, and the word of that was a finding."""
    page = report["flows"][LOST_FIRST]
    assert page["timers"] and not page.get("broken")
    assert [f for f in page["findings"] if f["check"] in HARD] == []


@pytest.fixture(scope="module")
def report(tmp_path_factory):
    roots, state = shots.made_up_site(tmp_path_factory.mktemp("views"))
    with shots.serve(roots, state) as base:
        # one theme per size is enough: none of these checks depends on colour
        feeds = ("normal", "empty", "failing")
        # three passes, each in browsers of its own over the same read-only server: side by side on
        # a PC, one after the other on a CI runner, whose few cores draw the 3D views, too
        n = shots.BROWSERS if os.environ.get("CI") else 1
        limit = CI_LIMIT_S if os.environ.get("CI") else None
        with ThreadPoolExecutor(1 if os.environ.get("CI") else 3) as pool:
            pc = pool.submit(
                shots.run, base, None, names=feeds, sizes=(1440,), themes=("light",), browsers=n,
                timeout=limit
            )  # fmt: skip
            small = {"sizes": (390,), "themes": ("dark",), "timeout": limit}
            phone = pool.submit(
                shots.run, base, None, names=("normal", "failing"), browsers=n, **small
            )
            flows = pool.submit(walk, base)
            pc, phone, flows = pc.result(), phone.result(), flows.result()
    return {
        "flows": flows,
        "pages": pc["pages"] + phone["pages"],
        "findings": pc["findings"] + phone["findings"],
    }


@pytest.mark.parametrize("view", [*shots.VIEWS, *shots.LAYERS])
def test_view_is_sound(report, view):
    pages = [p for p in report["pages"] if p["key"].startswith(view + "-")]
    # without a run there is no 3D view; a layer is opened once, on the phone
    assert len(pages) == (1 if view in shots.LAYERS else 4 if view == "3d" else 5)
    assert all(p["timers"] for p in pages), "the page's refresh was not found, so not checked"
    hard = [f for f in report["findings"] if f["view"] == view and f["check"] in HARD]
    assert not hard, "\n".join(shots.lines(hard))


def test_every_run_reads_whole_on_a_phone(report):
    """A long folder name or path once pushed the name, the verdict and the first digits of the J/J0
    out of the window, and broke other figures in two: `0.05` / `4`."""
    for page in (report["flows"][f"every run, {k}"] for k in ("normal", "long")):
        *bad, opened = page["findings"]
        assert opened["check"] == "opened" and opened["value"] > 3, page["key"]
        assert not bad, "\n".join(f"{f['text']}: {f['check']} {f['detail']}" for f in bad)


def test_nothing_lies_under_the_notch_or_the_home_bar(report):
    """The page is drawn to the phone's edges (viewport-fit=cover), so whatever is fixed there adds
    the inset itself."""
    *bad, looked = report["flows"]["under the notch"]["findings"]
    assert looked["check"] == "looked" and looked["value"] == 12
    assert not bad, "\n".join(f"{f['text']}: {f['detail']}" for f in bad)


# ---- the checks themselves -----------------------------------------------------------------------
STYLE = """<!doctype html><html lang="en"><meta charset="utf-8"><link rel="icon" href="data:,">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>t</title><style>
body { margin: 0; font: 16px/20px sans-serif; background: #fff; color: #111; }
button { min-width: 44px; min-height: 44px; background: #fff; color: #111; }
.none:focus { outline: 0; } .clip { width: 80px; overflow: hidden; white-space: nowrap; }
.sr { position: absolute; width: 1px; height: 1px; overflow: hidden; }
</style>"""
BAD = (
    STYLE
    + """<body>
<button id="nameless"><svg width="10" height="10"></svg></button>
<button id="unseen" class="none">focus</button>
<button id="small" style="min-width:0;min-height:0;width:30px;height:20px;padding:0">x</button>
<div style="display:flex;width:200px"><span style="flex:none;width:180px">a path</span>
<button id="squeezed" style="min-width:0;width:44px;padding:0">c</button></div>
<input id="tiny" aria-label="tiny" style="height:44px;font-size:13px">
<p id="pale" style="color:#999">pale words</p>
<p id="faded" style="opacity:.5">faded words</p>
<p id="mixed" style="background:color-mix(in srgb, #000 60%, transparent);color:#333">mixed</p>
<div id="cutoff" class="clip">words that go on and on and on</div>
<p id="twice">one</p><p id="twice">two</p>
<div style="display:flex;width:100px">
<span id="under" style="white-space:nowrap;width:40px">long words here</span>
<span>after</span></div>
<main><h2 id="odd" style="font:700 20px/1 sans-serif">odd</h2></main>
<div id="wide" style="width:1600px;height:4px"></div>
<p id="tells" role="status">all well</p>
<div id="grows">list</div><p id="after">after the list</p>
<script>
setInterval(() => { document.getElementById("grows").style.height = "90px"; }, 30000);
setInterval(() => { document.getElementById("tells").textContent = "all well"; }, 1000);
console.error("planted error"); fetch("/missing.json");
setTimeout(() => { throw new Error("planted throw"); });
</script>"""
)
# Each line is a near miss: right as it is, and easy to report by mistake.
GOOD = (
    STYLE
    + """<body>
<button aria-label="close"><svg width="10" height="10"></svg></button>
<label>name <input style="height:44px;font-size:16px"></label>
<label style="display:inline-block;min-width:44px;min-height:44px"><input type="checkbox">t</label>
<button class="none" onfocus="this.style.background='#cde'"
  onblur="this.style.background=''">fill</button>
<button class="none" id="slow" onfocus="setTimeout(() => this.style.background='#cde', 250)"
  onblur="this.style.background=''">a busy page shows it late</button>
<p>a sentence with <a href="#x">a link</a> in it</p>
<button class="grown">+</button>
<style>.grown { position: relative; min-width: 0; min-height: 0; width: 20px; height: 20px;
  padding: 0; margin: 20px; }
.grown::after { content: ""; position: absolute; inset: -14px; }</style>
<button disabled style="color:#ccc">off</button>
<p style="background:#000;color:#fff;opacity:.9">bright on black</p>
<p style="background:linear-gradient(#000,#111);color:#eee">on a gradient, unknown</p>
<div class="clip" title="words that go on and on and on">words that go on and on and on</div>
<div style="width:80px;overflow-x:auto;white-space:nowrap" tabindex="0">a box that scrolls</div>
<span class="sr">for screen readers, clipped on purpose</span>
<div style="overflow:hidden"><div style="width:1600px;height:4px"></div></div>
<div style="display:flex;width:100px">
<span class="clip" title="long words here" style="width:40px">long words here</span>
<span>after</span></div>
<main><h2 style="font-weight:600;font-size:16px;letter-spacing:-.01em">a section</h2>
<h2 class="headline">the one figure</h2></main>
<div id="same"></div>
<script>
const draw = () => {
  const p = document.createElement("p");
  p.textContent = "drawn";
  document.getElementById("same").replaceChildren(p);
};
draw(); setInterval(draw, 30000); console.warn("only a warning");
</script>"""
)
# The dashboard's own way to load, on a page whose answers are slow: its refresh moves the page and
# speaks 700 ms after it began. Whoever looks before that finds nothing.
SLOW = (
    STYLE
    + """<body>
<p id="tells" role="status">all well</p><div id="grows">list</div><p>after the list</p>
<script>
const ENDPOINTS = ["runs"], LOADED = {};
let loadRound = 0, drawTimer = 0;
const load = () => { const n = ++loadRound; setTimeout(() => {
  LOADED.runs = n;
  document.getElementById("grows").style.height = 50 * n + "px";
  if (n > 1) document.getElementById("tells").textContent = "all well";
}, 700); };
load(); setInterval(load, 30000);
</script>"""
)


# A connected page that loses its server in the refresh and gets it back: both are said, and heard.
LOSES = (
    STYLE
    + """<body>
<p id="tells" role="status"></p>
<script>
const ENDPOINTS = ["runs"], LOADED = {}, BAND = { key: "" };
let loadRound = 0, drawTimer = 0;
const serverLost = () => BAND.key === "lost";
const say = (key, text) => { BAND.key = key; document.getElementById("tells").textContent = text; };
const load = () => { const n = ++loadRound; setTimeout(() => {
  LOADED.runs = n;
  if (n > 1) { say("lost", "lost"); setTimeout(() => say("back", "back"), 300); }
}, 300); };
load(); setInterval(load, 30000);
</script>"""
)


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


@contextlib.contextmanager
def static(folder: Path, handler=Quiet):
    handler = functools.partial(handler, directory=str(folder))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture(scope="module")
def planted(tmp_path_factory):
    folder = tmp_path_factory.mktemp("planted")
    (folder / "bad.html").write_text(BAD)
    (folder / "good.html").write_text(GOOD)
    (folder / "slow.html").write_text(SLOW)
    (folder / "loses.html").write_text(LOSES)
    phone = {"scenario": "none", "width": 390, "height": 844, "scale": 1, "phone": True}
    phone |= {"dark": False, "focus": True, "wait": None}
    names = ("bad", "good", "slow", "loses")
    jobs = [{"key": name, "hash": f"{name}.html", **phone} for name in names]
    with static(folder) as base:
        pages = shots.visit(base, jobs, {"none": {"bodies": {}}}, None, browsers=1)
    return {p["key"]: p["findings"] for p in pages}


def test_planted_defects_are_found(planted):
    found = {(f["check"], f["element"]) for f in planted["bad"]}
    want = {
        ("nameless", "button#nameless"), ("focus", "button#unseen"), ("touch", "button#small"),
        ("touch", "button#squeezed"), ("field", "input#tiny"),
        ("contrast", "p#pale"), ("contrast", "p#faded"), ("contrast", "p#mixed"),
        ("cut", "div#cutoff"), ("duplicate-id", "p#twice"), ("overlap", "span#under"),
        ("sideways", "div#wide"), ("shift", "div#grows"), ("spoken", "p#tells"),
        ("request", "/missing.json"), ("title", "h2#odd"),
    }  # fmt: skip
    assert found - {f for f in found if f[0] == "console"} == want
    console = " ".join(f["detail"] for f in planted["bad"] if f["check"] == "console")
    assert "planted error" in console and "planted throw" in console
    pale = next(f for f in planted["bad"] if f["element"] == "p#pale")
    assert pale["detail"].startswith("2.85:1, #999999 on #ffffff")  # WCAG's own arithmetic


def test_near_misses_are_not_reported(planted):
    assert planted["good"] == []


def test_what_a_slow_refresh_does_is_seen(planted):
    found = {(f["check"], f["element"]) for f in planted["slow"]}
    assert found == {("shift", "div#grows"), ("spoken", "p#tells")}


def test_a_loss_during_the_refresh_of_a_connected_page_is_seen(planted):
    assert ("spoken", "p#tells") in {(f["check"], f["element"]) for f in planted["loses"]}


LIMIT_MS, STEP_S, STEPS = 5000, 1, 8


@pytest.fixture(scope="module")
def paced(tmp_path_factory):
    """Two pages under a limit of LIMIT_MS: one whose files come a second apart, for longer than
    the limit in all, and one that waits for an answer that never comes."""
    folder, over = tmp_path_factory.mktemp("paced"), threading.Event()

    class Slow(Quiet):
        def do_GET(self):
            if self.path.startswith("/step"):
                time.sleep(STEP_S)
            elif self.path == "/never":
                over.wait(120)
            super().do_GET()

    page = "<body><main>t</main><script>{}</script>"
    chain = f"(async () => {{ for (let i = 0; i < {STEPS}; i++) await fetch('/step' + i); }})()"
    (folder / "moves.html").write_text(STYLE + page.format(chain))
    (folder / "hangs.html").write_text(STYLE + page.format("fetch('/never')"))
    for i in range(STEPS):
        (folder / f"step{i}").write_text("")
    one = {"scenario": "none", "width": 390, "height": 844, "scale": 1, "phone": True}
    one |= {"dark": False, "focus": False, "wait": None, "probe": "[]"}
    jobs = [{"key": name, "hash": f"{name}.html", **one} for name in ("moves", "hangs")]
    with pytest.MonkeyPatch.context() as env, static(folder, Slow) as base:
        env.setenv("CDP_SETTLE_MS", str(LIMIT_MS))
        try:
            pages = shots.visit(base, jobs, {"none": {"bodies": {}}}, None, browsers=1)
        finally:
            over.set()
    return {p["key"]: p for p in pages}


def test_a_page_that_still_moves_is_waited_for_and_one_that_hangs_is_not(paced):
    """The limit counts from a page's last step. From the start of its load it was a speed limit,
    and a busy CI runner failed pages whose files were still coming in (2026-12-25)."""
    assert paced["moves"]["findings"] == [] and paced["moves"]["loaded_ms"] > LIMIT_MS
    (stuck,) = paced["hangs"]["findings"]
    assert stuck["check"] == "unsettled" and stuck["detail"].endswith("/never")


def test_one_state_in_two_forms_is_found():
    """The rarer form is reported, where it stands; the same word may differ between the themes."""

    def page(key, theme, form):
        return {"key": key, "theme": theme, "marks": {"고장": {form: "b"}}, "findings": []}

    pages = [page("a", "dark", "solid #ff8b80"), page("b", "dark", "solid #ff8b80")]
    pages += [page("c", "dark", "tint"), page("d", "light", "solid #c22f2f")]
    shots.two_forms(pages)
    assert [[f["detail"] for f in p["findings"]] for p in pages] == [
        [], [], ["tint, elsewhere solid #ff8b80"], []]  # fmt: skip


def test_the_report_names_each_problem_once():
    def page(key, check, value=0):
        found = {"check": check, "element": "p.x", "text": "t", "detail": f"{value}:1"}
        view = key.split("-")[0]
        return {"key": key, "view": view, "findings": [{**found, "value": value, "count": 1}]}

    pages = [page("runs-a", "contrast", 4.0), page("runs-b", "contrast", 3.0)]
    pages.append(page("spend-a", "console"))
    got = shots.merge(pages)
    assert [f["check"] for f in got] == ["console", "contrast"]  # the most serious first
    assert got[1]["detail"] == "3.0:1" and got[1]["worst"] == "runs-b"
    assert got[1]["seen_on"] == ["runs-a", "runs-b"]


def test_long_names_leave_ids_and_links_alone():
    row = {"id": "a", "url": "/files/a.png", "path": "a.png", "name": "n", "status": "done"}
    got = shots.lengthen({"runs": [row]})["runs"][0]
    assert (got["id"], got["url"], got["status"]) == ("a", "/files/a.png", "done")
    assert len(got["name"]) > 40 and got["path"].endswith(".png") and " " not in got["path"]
