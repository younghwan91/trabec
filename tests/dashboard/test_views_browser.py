"""Every dashboard view in a real browser, at a PC's and a phone's size: no console error, no
sideways scroll, no control without a name, no id used twice. The pages and the checks are those of
tools/dashboard_shots.py (which also takes pictures and checks more), over its made-up site; the
checks themselves are proven here on pages with planted defects. Skipped without Chromium, Node or
the `dashboard` extra."""

import contextlib
import functools
import http.server
import importlib.util
import shutil
import threading
from pathlib import Path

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
]
# What fails here; the tool's other checks are for the design review.
HARD = {"broken", "unsettled", "console", "request", "sideways", "nameless", "duplicate-id"}


# Opens every run's drawer in turn: what lies outside the window, and a J/J0 on two lines.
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
  }
  closeDrawer();
  return [...found, { check: "opened", element: "", value: D.runs.runs.length, count: 1 }];
})()"""


@pytest.fixture(scope="module")
def report(tmp_path_factory):
    roots, state = shots.made_up_site(tmp_path_factory.mktemp("views"))
    with shots.serve(roots, state) as base:
        # one theme per size is enough: none of these checks depends on colour
        feeds = ("normal", "empty", "failing")
        pc = shots.run(base, None, names=feeds, sizes=(1440,), themes=("light",))
        phone = shots.run(base, None, names=("normal", "failing"), sizes=(390,), themes=("dark",))
        feeds = shots.scenarios(shots.record(base), ("normal", "long"), state.parent)
        jobs = shots.make_jobs(("runs",), ("normal", "long"), (390,), ("light",), None)
        jobs = [{**j, "probe": EVERY_RUN} for j in jobs]
        opened = shots.visit(base, jobs, feeds, None, browsers=1)
    return {"pages": pc["pages"] + phone["pages"], "findings": pc["findings"] + phone["findings"],
            "opened": opened}  # fmt: skip


@pytest.mark.parametrize("view", shots.VIEWS)
def test_view_is_sound(report, view):
    pages = [p for p in report["pages"] if p["key"].startswith(view + "-")]
    assert len(pages) == (4 if view == "3d" else 5)  # without a run there is no 3D view
    assert all(p["timers"] for p in pages), "the page's refresh was not found, so not checked"
    hard = [f for f in report["findings"] if f["view"] == view and f["check"] in HARD]
    assert not hard, "\n".join(shots.lines(hard))


def test_every_run_reads_whole_on_a_phone(report):
    """A long folder name or path once pushed the name, the verdict and the first digits of the J/J0
    out of the window, and broke other figures in two: `0.05` / `4`."""
    for page in report["opened"]:
        *bad, opened = page["findings"]
        assert opened["check"] == "opened" and opened["value"] > 3, page["key"]
        assert not bad, "\n".join(f"{f['text']}: {f['check']} {f['detail']}" for f in bad)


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
<p id="pale" style="color:#999">pale words</p>
<p id="faded" style="opacity:.5">faded words</p>
<p id="mixed" style="background:color-mix(in srgb, #000 60%, transparent);color:#333">mixed</p>
<div id="cutoff" class="clip">words that go on and on and on</div>
<p id="twice">one</p><p id="twice">two</p>
<div style="display:flex;width:100px">
<span id="under" style="white-space:nowrap;width:40px">long words here</span>
<span>after</span></div>
<div id="wide" style="width:1600px;height:4px"></div>
<div id="grows">list</div><p id="after">after the list</p>
<script>
setInterval(() => { document.getElementById("grows").style.height = "90px"; }, 30000);
console.error("planted error"); fetch("/missing.json");
setTimeout(() => { throw new Error("planted throw"); });
</script>"""
)
# Each line is a near miss: right as it is, and easy to report by mistake.
GOOD = (
    STYLE
    + """<body>
<button aria-label="close"><svg width="10" height="10"></svg></button>
<label>name <input style="height:44px"></label>
<button class="none" onfocus="this.style.background='#cde'"
  onblur="this.style.background=''">fill</button>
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


@contextlib.contextmanager
def static(folder: Path):
    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass

    handler = functools.partial(Quiet, directory=str(folder))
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
    phone = {"scenario": "none", "width": 390, "height": 844, "scale": 1, "phone": True}
    phone |= {"dark": False, "focus": True, "wait": None}
    jobs = [{"key": name, "hash": f"{name}.html", **phone} for name in ("bad", "good")]
    with static(folder) as base:
        pages = shots.visit(base, jobs, {"none": {"bodies": {}}}, None, browsers=1)
    return {p["key"]: p["findings"] for p in pages}


def test_planted_defects_are_found(planted):
    found = {(f["check"], f["element"]) for f in planted["bad"]}
    want = {
        ("nameless", "button#nameless"), ("focus", "button#unseen"), ("touch", "button#small"),
        ("contrast", "p#pale"), ("contrast", "p#faded"), ("contrast", "p#mixed"),
        ("cut", "div#cutoff"), ("duplicate-id", "p#twice"), ("overlap", "span#under"),
        ("sideways", "div#wide"), ("shift", "div#grows"), ("request", "/missing.json"),
    }  # fmt: skip
    assert found - {f for f in found if f[0] == "console"} == want
    console = " ".join(f["detail"] for f in planted["bad"] if f["check"] == "console")
    assert "planted error" in console and "planted throw" in console
    pale = next(f for f in planted["bad"] if f["element"] == "p#pale")
    assert pale["detail"].startswith("2.85:1, #999999 on #ffffff")  # WCAG's own arithmetic


def test_near_misses_are_not_reported(planted):
    assert planted["good"] == []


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
