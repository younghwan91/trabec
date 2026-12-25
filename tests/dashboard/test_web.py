"""Smoke test of the shipped front end (dashboard/web), without running any JavaScript: the app is
built in-process on the fixture roots, `/` serves index.html with its script and stylesheet, and
every endpoint the page polls answers. Needs the `dashboard` extra; skipped without it."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

# Skip only when the extra is absent. With starlette installed, its TestClient's own client
# (httpx2, in the same extra) must import: a missing one fails here instead of skipping.
pytest.importorskip("starlette")


from dashboard.app import build  # noqa: E402
from dashboard.config import PhaseRule, parse  # noqa: E402
from dashboard.prs import PrCache  # noqa: E402
from dashboard.service import Service  # noqa: E402
from dashboard.state import load_example  # noqa: E402
from tests.dashboard.client import client_of  # noqa: E402
from tests.dashboard.page_src import page_css, page_js, scripts, styles  # noqa: E402

WEB = Path(__file__).resolve().parents[2] / "dashboard" / "web"
# The endpoints app.js polls (its ENDPOINTS list); the page judges health from these alone.
POLLED = ("state", "runs", "spend", "verdicts", "media", "prs", "scenes")


@pytest.fixture
def client(tree, tmp_path):
    doc = load_example()
    doc["decisions_pending"] = [
        {
            "id": "d1",
            "title": "연결 조건을 어떻게 넣을까요?",
            "options": ["최적화 안에 벌점", "최적화 뒤 정리"],
            "link": "https://github.com/younghwan91/trabec/pull/1",
            "since": "2026-12-20T13:10:00+00:00",
        }
    ]
    state = tmp_path / "state.json"
    state.write_text(json.dumps(doc))
    config = parse(
        {
            "paths": {
                "roots": [str(tree / "roots" / "*")],
                "state": str(state),
                "ledger": [str(tree / "roots" / "*" / "docs" / "ledger.md")],
            },  # no "web": the real dashboard/web is served
            "budget": {"phases": {"P0": 1.25}},
        }
    )
    config = type(config)(**{**config.__dict__, "phase_rules": [PhaseRule("*", "P0")]})
    assert config.web_path.resolve() == WEB
    return client_of(build(Service(config, prs=PrCache(None, runner=lambda a: "[]"))))


def test_index_loads_with_its_assets(client):
    r = client.get("/")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    page = r.text
    assert "<title>trabec 연구 현황</title>" in page
    for section in ("progress", "fresh", "decide", "health", "lanes", "spend", "runs",
                    "verdicts", "media", "lb"):  # fmt: skip
        assert f'id="{section}"' in page, section
    assert "app.js" in scripts() and "media.js" in scripts() and "app.css" in styles()
    assets = [(n, "javascript") for n in scripts()] + [(n, "text/css") for n in styles()]
    for asset, kind in assets:
        assert f'"{asset}"' in page
        a = client.get("/" + asset)
        assert a.status_code == 200 and kind in a.headers["content-type"], asset


def test_every_polled_endpoint_is_ok(client):
    js = page_js()
    listed = re.search(r"const ENDPOINTS = \[([^\]]*)\]", js).group(1)
    assert tuple(re.findall(r'"(\w+)"', listed)) == POLLED
    for name in POLLED:
        r = client.get(f"/api/{name}")
        assert r.status_code == 200, name
        body = r.json()
        assert "generated_at" not in body and r.headers["x-trabec-at"], name
        # the fixture's spend_b.jsonl has bad lines on purpose; the page lists them as 고장
        assert isinstance(body.get("errors", []), list), name
    state = client.get("/api/state").json()
    assert state["ok"] is True
    assert state["data"]["decisions_pending"][0]["link"].startswith("https://")
    assert client.get("/api/prs").json()["ok"] is True
    media = client.get("/api/media").json()
    items = [i for p in media["projects"] for r in p["runs"] for i in r["items"] + r["older_items"]]
    copies = [c for i in items for c in i["copies"]]
    assert items and all(client.get(m["url"]).status_code == 200 for m in items + copies)


def test_front_end_never_parses_values_as_html():
    """Every API value must reach the page as text (textContent / text nodes)."""
    for name in (*scripts(), "index.html"):
        src = (WEB / name).read_text()
        hits = re.findall(r"\.(?:innerHTML|outerHTML)\b|insertAdjacentHTML|document\.write", src)
        assert hits == [], (name, hits)


def test_scripts_never_parse_values_as_html():
    """The same rule for every script of the page (the 3D view's too), vendored three.js aside."""
    for path in sorted(WEB.glob("*.js")):
        hits = re.findall(
            r"\.(?:innerHTML|outerHTML)\b|insertAdjacentHTML|document\.write", path.read_text()
        )
        assert hits == [], (path.name, hits)


def test_no_name_is_declared_twice_in_the_page():
    """The scripts share one scope: a second `const` of a name stops its whole script, and a second
    `function` silently takes the place of the first. Two branches can each add one without a
    conflict in the merge (2026-12-25: OV_TILES, and the page stayed empty)."""
    first: dict[str, str] = {}
    top = re.compile(r"^(?:(?:async )?function\*? *|(?:const|let|var|class) +)([\w$]+)", re.M)
    for name in scripts():
        for word in top.findall((WEB / name).read_text()):
            assert word not in first, (word, first[word], name)
            first[word] = name
    assert len(first) > 500
    if node := shutil.which("node"):  # and `B` of `const A = 1, B = 2`
        page = "\n".join((WEB / n).read_text() for n in scripts())
        out = subprocess.run([node, "--check", "-"], input=page, capture_output=True, text=True)
        assert out.returncode == 0, out.stderr[:600]


def test_three_is_vendored_and_pinned(client):
    """three.js comes from dashboard/web/vendor (no CDN: the dashboard works with the tailnet only),
    at the pinned version, with its MIT licence and the checksums it was copied with."""
    import hashlib

    vendor = WEB / "vendor" / "three"
    lic = (vendor / "LICENSE").read_text()
    assert lic.startswith("The MIT License") and "three.js authors" in lic
    assert "REVISION = '187'" in (vendor / "three.core.js").read_text()
    source = (vendor / "SOURCE.txt").read_text()
    assert "three.js 0.187.0 (MIT)" in source
    sums = re.findall(r"^([0-9a-f]{64})  (\S+)$", source, re.M)
    assert {name for _, name in sums} == {
        "LICENSE",
        "three.core.js",
        "three.module.js",
        "addons/STLLoader.js",
        "addons/OrbitControls.js",
    }
    for digest, name in sums:
        assert hashlib.sha256((vendor / name).read_bytes()).hexdigest() == digest, name
    page = client.get("/").text
    imports = json.loads(re.search(r'<script type="importmap">(.*?)</script>', page, re.S).group(1))
    assert imports == {"imports": {"three": "/vendor/three/three.module.js"}}
    for url in ("/vendor/three/three.module.js", "/vendor/three/three.core.js",
                "/vendor/three/addons/STLLoader.js", "/vendor/three/addons/OrbitControls.js",
                "/viewer3d.js", "/scene-geom.js"):  # fmt: skip
        r = client.get(url)
        assert r.status_code == 200 and "javascript" in r.headers["content-type"], url
    for path in [WEB / "index.html", *WEB.glob("*.js")]:
        text = path.read_text()
        remote = re.findall(
            r"""(?:\bfrom\s*|\bimport\s*\(\s*|\bsrc\s*=\s*)["'](?:https?:)?//""", text
        )
        assert remote == [], (path.name, remote)


def test_viewer_dialog_is_in_the_page(client):
    page = client.get("/").text
    for el in ("v3d", "v3d-stage", "v3d-loads", "v3d-supports", "v3d-uncertainty", "v3d-solid",
               "v3d-void", "v3d-heat", "v3d-reset", "v3d-close", "v3d-badges"):  # fmt: skip
        assert f'id="{el}"' in page, el
    for word in (">하중<", ">지지<", ">불확실성<", ">고체<", ">비움<", ">열<", ">처음 시점으로<"):
        assert word in page, word


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_verdict_evidence_shows_each_sigmas_numbers():
    """app.js `sigmaEvidence` (run under node, with the `isNum` it uses): the numbers the
    verdicts endpoint returns per sigma reach the page (spec goal 4: 근거 수치)."""
    src = page_js()
    is_num = re.search(r"^const isNum = .*$", src, re.M).group(0)
    fn = re.search(r"^function sigmaEvidence\(sigmas\) \{.*?^\}", src, re.M | re.S).group(0)
    sigmas = {"30": {"iou": 0.6234, "gain": 0.18, "scatter": 0.0312, "pass": True},
              "45": {"invalid": {"reason": "refused"}, "pass": False}, "60": {}}  # fmt: skip
    js = f"{is_num}\n{fn}\nconsole.log(JSON.stringify(sigmaEvidence({json.dumps(sigmas)})))"
    out = subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout
    assert json.loads(out) == [
        "σ 30° IoU 0.62 · 이득 0.180 · 산포 0.031",
        "σ 45° 0/1 거부",
        "σ 60° IoU — · 이득 — · 산포 —",
    ]


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_a_stale_state_file_is_flagged():
    """app.js `isStale`: state.json older than STALE_H hours is a 주의 (a stalled controller)."""
    src = page_js()
    lines = [re.search(rf"^const {n} = .*$", src, re.M).group(0) for n in ("STALE_H", "isStale")]
    probe = "[new Date(Date.now() - 7 * 3600e3).toISOString(), new Date().toISOString(), null, 'x']"
    js = "\n".join(lines) + f"\nconsole.log(JSON.stringify({probe}.map(isStale)))"
    out = subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout
    assert json.loads(out) == [True, False, False, False]
    assert "isStale(sd.updated_at)" in src  # wired into the 고장 and 주의 rows


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_phase_rows_take_the_ledger_figure_with_its_source():
    """app.js `phaseRows`: a phase whose records fall short of the ledger header (or are empty,
    their worktrees removed) shows the ledger's figure and says so; the editor phase is named in
    Korean and a figure under 0.01 never reads as nothing."""
    src = page_js()
    consts = [re.search(rf"^const {n} = .*$", src, re.M).group(0)
              for n in ("isNum", "PHASE_KO", "spendLost", "spendNoLedger")]  # fmt: skip
    fn = "\n".join(re.search(rf"^function {n}\(.*?^\}}", src, re.M | re.S).group(0)
                   for n in ("fmtMoney", "phaseRows"))  # fmt: skip
    spend = {"phases": [
        {"phase": "P0", "spent_usd": 1.27, "cap_usd": 3.3, "estimate": True, "runs": 17,
         "ledger_usd": 3.2375, "ledger_cap_usd": 3.3},
        {"phase": "P1", "spent_usd": 0, "cap_usd": 5.0, "estimate": False, "runs": 0,
         "ledger_usd": 1.1311, "ledger_cap_usd": 5.0},
        {"phase": "P2", "spent_usd": 0.5, "cap_usd": 3.0, "estimate": True, "runs": 2,
         "ledger_usd": 0.0326, "ledger_cap_usd": 3.0},
        {"phase": "reserve", "spent_usd": 0, "cap_usd": 0.75, "estimate": False, "runs": 0,
         "ledger_usd": None, "ledger_cap_usd": None},
        {"phase": "editor", "spent_usd": 0.0044, "cap_usd": 0.5, "estimate": True, "runs": 1,
         "ledger_usd": None, "ledger_cap_usd": None},
        {"phase": "P3", "spent_usd": 0, "cap_usd": None, "estimate": False, "runs": 0,
         "ledger_usd": 0.01, "ledger_cap_usd": 1.0}]}  # fmt: skip
    js = "\n".join(consts) + f"\n{fn}\nconsole.log(JSON.stringify([phaseRows({json.dumps(spend)}),"
    js += " [0.0044, 1.1311, 0, null].map(v => fmtMoney(v, { total: true }))]))"
    out = subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout
    rows, texts = json.loads(out)
    keep = ("phase", "used", "cap", "estimate", "from")
    assert [{k: r[k] for k in keep} for r in rows] == [
        {"phase": "P0", "used": 3.2375, "cap": 3.3, "estimate": False, "from": "원장"},
        {"phase": "P1", "used": 1.1311, "cap": 5.0, "estimate": False, "from": "원장"},
        {"phase": "P2", "used": 0.5, "cap": 3.0, "estimate": True, "from": "지출 기록"},
        {"phase": "예비", "used": 0, "cap": 0.75, "estimate": False, "from": None},
        {"phase": "편집기", "used": 0.0044, "cap": 0.5, "estimate": True, "from": "지출 기록"},
        {"phase": "P3", "used": 0.01, "cap": 1.0, "estimate": False, "from": "원장"},
    ]
    assert texts == ["<0.01", "1.13", "0.00", "—"]
    assert "fmtMoney(p.used, { total: true })" in src and "spendSum(p.used)" in src  # the rows


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_a_run_answers_to_its_copies_ids():
    """runs.py lists a batch's worktree copies once (`copies`); app.js `runIds` keeps a shared
    #3d= link to a dropped copy opening the kept row, and the row's tooltip names the copies."""
    src = page_js()
    fn = re.search(r"^const runIds = .*$", src, re.M).group(0)
    probe = "[runIds({id: 'a', copies: ['b', 'c']}), runIds({id: 'x'})]"
    js = f"{fn}\nconsole.log(JSON.stringify({probe}))"
    out = subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout
    assert json.loads(out) == [["a", "b", "c"], ["x"]]
    assert "runIds(x).includes(v.id)" in src and "runIds(r).join(" in src


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_spend_headline_is_the_floor_the_editor_budget_uses():
    """app.js `spendTotal` shows spend.py's `floor` (ledger header + editor lines it does not
    list yet, or the run records when they lead), not its own max of the two; and the spend card
    names the ledger header's unread phase parts (`ledgerNotes`)."""
    src = page_js()
    consts = [
        re.search(rf"^const {n} = .*$", src, re.M).group(0)
        for n in ("isNum", "ledgerNotes", "spendLost", "spendUnread")
    ]
    fn = re.search(r"^function spendTotal\(.*?^\}", src, re.M | re.S).group(0)
    unrec = [{"out_dir": "editor-0001", "usd": 0.0044}]
    led = {
        "phases": [],
        "total": {"spent_usd": 3.24, "cap_usd": 10.0, "estimate": True},
        "ledger": {"usd": 4.4012, "warnings": ["phase list: part not read: 'P1 about 1'"]},
        "floor": {"usd": 4.4056, "from": "ledger", "ledger_usd": 4.4056, "unrecorded": unrec},
    }
    rec = {"phases": [], "total": {"spent_usd": 5.0, "cap_usd": 10.0, "estimate": True},
           "ledger": {"usd": 1.0}, "floor": {"usd": 5.0, "from": "records", "ledger_usd": 1.0,
                                             "unrecorded": []}}  # fmt: skip
    probe = f"[spendTotal({json.dumps(led)}), spendTotal({json.dumps(rec)}),"
    probe += f" ledgerNotes({json.dumps(led)}), ledgerNotes({json.dumps(rec)})]"
    js = "\n".join(consts) + f"\n{fn}\nconsole.log(JSON.stringify({probe}))"
    out = subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout
    a, b, notes, none = json.loads(out)
    assert (a["used"], a["from"], a["estimate"], a["led"], a["unrec"]) == (
        4.4056,
        "원장",
        True,  # the editor's part is the runner's estimate, so the total is one
        4.4012,
        0.0044,
    )
    assert (b["used"], b["from"], b["estimate"], b["led"]) == (5.0, "지출 기록", True, 1.0)
    assert notes == ["원장 머리말 일부를 읽지 못했습니다: phase list: part not read: 'P1 about 1'"]
    assert none == []
    assert "ledgerNotes(s)" in src  # shown in the spend card


INDEX = WEB / "index.html"


def _tag(page: str, element_id: str) -> str:
    """The opening tag of the element with this id."""
    m = re.search(rf'<[a-z]+\b[^>]*\bid="{re.escape(element_id)}"[^>]*>', page)
    assert m, element_id
    return m.group(0)


def test_page_has_the_tab_hidden_by_default():
    """The 문제 편집 tab is hidden until `GET /api/editor/whoami` answers 200 (app.js shows it and
    loads editor.js only then); the editor's area starts idle and hidden."""
    page = INDEX.read_text()
    assert 'id="tab-editor"' in page and "hidden" in _tag(page, "tab-editor")
    assert ">문제 편집<" in page and ">연구 현황<" in page
    assert 'aria-current="page"' in _tag(page, "tab-overview")
    editor = _tag(page, "editor")
    assert editor.startswith("<section") and "hidden" in editor and 'data-state="idle"' in editor
    assert 'id="research"' in page
    js = page_js()
    assert '"/api/editor/whoami"' in js and 'import("./editor.js")' in js
    assert 'status === 200 ? "on" : status === 404 ? "off" : "lost"' in js


def _node(code: str) -> object:
    out = subprocess.run(
        [shutil.which("node"), "-e", code], capture_output=True, text=True, timeout=60
    )
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def _views() -> list[str]:
    return re.findall(
        r"(\w+): \"", re.search(r"^const VIEWS = \{(.*?)\};$", page_js(), re.M).group(1)
    )


def test_every_view_has_its_button_and_section():
    """shell.js VIEWS, the rail and the sections name the same views, in the same order. The rail is
    a nav, not a tab list: a view has an address, and what is shown carries the view's title."""
    page = INDEX.read_text()
    views = _views()
    assert re.findall(r'<button type="button" id="tab-(\w+)"', page) == views
    assert re.findall(r'class="view" id="view-(\w+)"', page) == [v for v in views if v != "editor"]
    assert page.count('aria-current="page"') == 1
    assert not re.search(r'role="tab(list|panel)?"', page)
    for shown in ("research", "editor"):  # one of the two is hidden
        assert 'aria-labelledby="view-title"' in _tag(page, shown)


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_an_address_opens_its_view():
    """`#/<view>` is a view's address; the editor and a run's 3D view keep their own, and an
    address the page does not know is 개요."""
    src = page_js()
    code = "\n".join(re.search(rf"^{k}.*?^\}}?;?$" if k.startswith("function") else rf"^{k}.*$",
                               src, re.M | re.S if k.startswith("function") else re.M).group(0)
                     for k in ("const VIEWS", "function viewOf"))  # fmt: skip
    hashes = ["", "#/runs", "#/spend", "#editor", "#editor=cantilever", "#3d=a%2Fb&layers=loads",
              "#live=x", "#/nope", "#/editor", "#/toString"]  # fmt: skip
    got = _node(f"{code}\nconsole.log(JSON.stringify({json.dumps(hashes)}.map(viewOf)));")
    assert got == ["overview", "runs", "spend", "editor", "editor", "runs", "runs", "overview",
                   "overview", "overview"]  # fmt: skip


def test_no_script_writes_null_on_the_page():
    """`replaceChildren(null)` writes the word "null" (the freshness line did, without a
    state.json): the page's scripts give it no `cond ? node : null` argument; `fill` skips them."""
    for name in scripts():
        for m in re.finditer(
            r"\.replaceChildren\((?!\.\.\.)(.*?)\);$", (WEB / name).read_text(), re.M | re.S
        ):
            depth, top = 0, ""
            for ch in m.group(1):  # the call's own arguments, without what nested calls hold
                depth += ch in "([{"
                top += ch if depth == 0 else ""
                depth -= ch in ")]}"
            assert ": null" not in top and "&&" not in top, (name, m.group(0)[:120])


def _font_parts(css: str) -> dict[str, list[tuple[int, int]]]:
    """The file of each @font-face of a maker's stylesheet -> the characters it is asked for."""
    out = {}
    for url, ranges in re.findall(r"url\(\./([^)]+)\).*?unicode-range: ([^;]+);", css, re.S):
        ends = [r.strip()[2:].split("-") for r in ranges.split(",")]
        out[url] = [(int(e[0], 16), int(e[-1], 16)) for e in ends]
    return out


def test_the_font_is_vendored_with_its_licence(client):
    """Pretendard (OFL 1.1) comes from dashboard/web/vendor in the maker's own parts, each file with
    the checksum it was copied with; the page asks no other host for a font or a stylesheet."""
    import hashlib

    vendor, base = WEB / "vendor" / "pretendard", "/vendor/pretendard/v1.3.9/"
    for name in ("LICENSE", "LICENSE-std"):
        assert "SIL Open Font License, Version 1.1" in (vendor / name).read_text()
    sums = re.findall(r"^([0-9a-f]{64})  (\S+)$", (vendor / "SOURCE.txt").read_text(), re.M)
    held = {p.relative_to(vendor).as_posix() for p in vendor.rglob("*") if p.is_file()}
    assert {n for _, n in sums} == held - {"SOURCE.txt"}
    for digest, name in sums:
        assert hashlib.sha256((vendor / name).read_bytes()).hexdigest() == digest, name
    parts = {}
    for name in ("pretendardvariable", "pretendardvariable-std"):
        sheet = f"{name}-dynamic-subset.css"
        for page in ("index.html", "enroll.html"):
            link = f'<link rel="stylesheet" href="{base}{sheet}">'
            assert link in (WEB / page).read_text(), page
        r = client.get(base + sheet)
        assert r.status_code == 200 and "immutable" in r.headers["cache-control"]
        parts[name] = _font_parts(r.text)
        assert all((vendor / "v1.3.9" / f).is_file() for f in parts[name])
    assert "url(" not in page_css() and "@import" not in page_css()

    def has(name, ch):
        return any(a <= ord(ch) <= b for r in parts[name].values() for a, b in r)

    assert has("pretendardvariable", "가") and has("pretendardvariable", "7")
    assert not has("pretendardvariable", "\u2212") and has("pretendardvariable-std", "\u2212")


def test_a_late_font_part_moves_nothing():
    """The parts the frame needs are asked for in advance, and until a part is here the computer's
    own typeface stands in at Pretendard's widths and height (index.html measures it)."""
    page, app = (WEB / "index.html").read_text(), (WEB / "app.css").read_text()
    early = re.findall(
        r'<link rel="preload" href="(/[^"]+)" as="font" type="font/woff2" crosso', page
    )
    assert early and all((WEB / u[1:]).is_file() for u in early)
    css = WEB / "vendor/pretendard/v1.3.9/pretendardvariable-dynamic-subset.css"
    parts = _font_parts(css.read_text())
    ranges = [r for u in early for r in parts[u.split("v1.3.9/")[1]]]
    for ch in "0123456789trabec개요정할것실행그림영상지출연구":
        assert any(a <= ord(ch) <= b for a, b in ranges), ch
    stack = re.search(r'font: var\(--fw-text\)[^;]*"Pretendard Variable"[^;]*;', app).group(0)
    fitted = re.findall(r'\["(Fitted \w+)", "', page)
    assert fitted and all(f'"{n}"' in stack for n in fitted)
    # Std behind the stand-ins: else every letter would fetch it while its own part is on the way
    assert stack.index(f'"{fitted[-1]}"') < stack.index('"Pretendard Std Variable"')
    if shutil.which("node") is None:
        return
    fn = re.search(r"  function fitFace\(.*?\n  }\n", page, re.S).group(0)
    code = fn + 'console.log(fitFace("F", "Malgun Gothic", 400, "U+30-39", .6, .5))'
    rule = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=30).stdout
    # a letter a fifth too narrow is drawn a fifth larger; the line keeps Pretendard's height
    assert "size-adjust:120.00%" in rule and 'src:local("Malgun Gothic")' in rule
    up, down = (
        float(re.search(rf"{k}-override:([\d.]+)%", rule)[1]) for k in ("ascent", "descent")
    )
    assert abs(up * 1.2 - 95.21) < 0.02 and abs(down * 1.2 - 24.12) < 0.02


def test_the_sources_are_asked_for_by_the_first_script():
    """ask.js runs before the page's other scripts are here and asks for every source; load() takes
    these answers over, so a visit asks once for each."""
    page = (WEB / "index.html").read_text()
    tag = re.search(r'<script src="ask.js" data-early="([^"]*)"></script>', page)
    assert sorted(tag[1].split()) == sorted(POLLED) and tag.start() < page.index("</head>")
    assert scripts()[0] == "ask.js"
    assert "await askEarly(" in (WEB / "app.js").read_text()
    if shutil.which("node") is None:
        return
    src = json.dumps((WEB / "ask.js").read_text())
    code = f"""
      const asked = []; let now = 1000; Date.now = () => now;
      globalThis.fetch = async url => {{
        const n = asked.push(url), headers = {{ "x-trabec-page": "p" + n, etag: "t" }};
        return new Response('{{"n": ' + n + '}}', {{ headers }});
      }};
      globalThis.document = {{ currentScript: {{ dataset: {{ early: "state runs" }} }} }};
      const page = new Function({src} + "; return {{ askEarly, PAGE_ID }};")();
      const {{ askEarly, PAGE_ID }} = page;
      (async () => {{
        const first = await askEarly("/api/state"), again = await askEarly("/api/state");
        now += 60000;
        const late = await askEarly("/api/runs");
        const got = [first.body.n, first.tag, again.body.n, late.body.n, asked, PAGE_ID];
        console.log(JSON.stringify(got));
      }})();"""
    out = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    # taken over once; asked anew after that, and when the early answer is an old one by now
    assert json.loads(out.stdout) == [
        1, "t", 3, 4, ["/api/state", "/api/runs", "/api/state", "/api/runs"],
        {"first": "p1", "now": "p4"},
    ]  # fmt: skip


def test_editor_scripts_are_served(client):
    for name in ("editor.js", "editor-form.js"):
        r = client.get("/" + name)
        assert r.status_code == 200 and "javascript" in r.headers["content-type"], name
    # the editor is off in this config: the tab stays hidden because whoami is 404
    assert client.get("/api/editor/whoami").status_code == 404


def test_the_enrolment_page_is_served(client):
    """/editor/enroll is the passkey enrolment page (enroll.html) with its script, whether or not
    the editor is on: off, its API is 404 and the page says so (enroll.js)."""
    r = client.get("/editor/enroll")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"]
    assert '<script type="module" src="/enroll.js">' in r.text and 'href="/app.css"' in r.text
    js = client.get("/enroll.js")
    assert js.status_code == 200 and "javascript" in js.headers["content-type"]
    assert r.headers["x-frame-options"] == "DENY"  # the security headers, as every page
    assert client.get("/api/editor/passkey").status_code == 404  # the editor is off here


# ---- contrast (UX-15): white text on the dashboard's fills, accent text on cards ---------------


def _rules(css: str) -> dict[str, dict[str, str]]:
    """{selector: {property: value}} of every innermost rule (a later rule adds to an earlier)."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    out: dict[str, dict[str, str]] = {}
    for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        props = dict(
            (k.strip(), v.strip())
            for k, v in (d.split(":", 1) for d in body.split(";") if ":" in d)
        )
        for one in sel.split(","):
            out.setdefault(one.strip(), {}).update(props)
    return out


def _args(s: str) -> list[str]:
    """What stands between a function's commas, not those of the functions in it."""
    out, depth = [""], 0
    for c in s:
        depth += {"(": 1, ")": -1}.get(c, 0)
        if c == "," and not depth:
            out.append("")
        else:
            out[-1] += c
    return [x.strip() for x in out]


def _colour(value: str, tokens: dict[str, str], dark: bool) -> tuple[float, ...]:
    """(r, g, b, alpha) of a colour as the stylesheets write one: hex, rgb(r g b / a), var(),
    light-dark() and color-mix(in srgb, a N%, b)."""
    value = value.strip()
    if value == "transparent":
        return (0, 0, 0, 0)
    if m := re.fullmatch(r"#([0-9a-f]{6})", value):
        return (*(int(m[1][i : i + 2], 16) for i in (0, 2, 4)), 1)
    m = re.fullmatch(r"([\w-]+)\((.*)\)", value, re.S)
    assert m, value
    name, args = m[1], _args(m[2])
    if name == "var":
        return _colour(tokens.get(args[0]) or args[1], tokens, dark)
    if name == "light-dark":
        return _colour(args[dark], tokens, dark)
    if name == "rgb":
        n = [float(x) for x in re.findall(r"[\d.]+", m[2])]
        return (*n[:3], n[3] if len(n) > 3 else 1)
    assert name == "color-mix" and args[0] == "in srgb", value
    share = float(re.search(r"([\d.]+)%$", args[1])[1]) / 100
    one = _colour(re.sub(r"\s*[\d.]+%$", "", args[1]), tokens, dark)
    two = _colour(args[2], tokens, dark)
    assert one[3] == two[3] == 1, value  # nothing here mixes with a clear colour
    return (*(x * share + y * (1 - share) for x, y in zip(one[:3], two[:3], strict=True)), 1)


def _over(top: tuple[float, ...], ground: tuple[float, ...]) -> tuple[float, ...]:
    a = top[3]
    return (*(x * a + y * (1 - a) for x, y in zip(top[:3], ground[:3], strict=True)), 1)


def _ratio(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    def lum(c: tuple[float, ...]) -> float:
        f = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
             for v in (x / 255 for x in c[:3])]  # fmt: skip
        return 0.2126 * f[0] + 0.7152 * f[1] + 0.0722 * f[2]

    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


THEMES = {"light": False, "dark": True}
LAYER = "dialog"  # the rule that makes a layer a ground of its own


def _palette(dark: bool, *, layer: bool = False):
    """name or value -> its colour in one theme, on the page or inside a layer."""
    rules = _rules((WEB / "app.css").read_text())
    tokens = {**rules[":root"], **(rules[LAYER] if layer else {})}
    return lambda v: _colour(f"var({v})" if v.startswith("--") else v, tokens, dark)


@pytest.mark.parametrize("theme", THEMES)
def test_text_on_fills_meets_wcag_aa_in_both_themes(theme):
    """Whatever fills a mark, a badge or a button with a state's colour writes on it in that
    colour's own ink, at least 4.5:1; so does text in an accent or a state's colour on every ground
    it stands on, tints too (3.03 was measured for .ver.fem before)."""
    page, layer = _palette(THEMES[theme]), _palette(THEMES[theme], layer=True)
    for x in ("accent", "bad", "warn", "good", "syn", "done"):
        assert _ratio(page(f"--{x}-fill"), page(f"--{x}-on")) >= 4.5, x
    texts = ["--fg", "--muted", "--accent", "--good-ink", "--warn-ink", "--bad-ink"]
    for at, grounds in ((page, ("--sunken", "--bg", "--card")), (layer, ("--card",))):
        low = {(t, g): round(_ratio(at(t), at(g)), 2) for t in texts for g in grounds}
        low |= {(t, g): round(_ratio(at(t), at(g)), 2) for t, g in (
            ("--accent", "--accent-soft"), ("--fg", "--accent-soft"),
            ("--warn-ink", "--warn-soft"), ("--bad-ink", "--bad-soft"))}  # fmt: skip
        assert {k: v for k, v in low.items() if v < 4.5} == {}


def test_a_fill_is_written_on_in_its_own_ink():
    """The fills change sides with the theme (white ink in the light, dark ink in the dark), so a
    rule that fills and writes takes both from the same pair."""
    wrong = []
    for name in styles():
        css = re.sub(r"/\*.*?\*/", "", (WEB / name).read_text(), flags=re.S)
        for sel, body in re.findall(r"([^{};]+)\{([^{}]*)\}", css):
            fill = re.search(r"background(?:-color)?:\s*var\(--(\w+)-fill\)", body)
            ink = re.search(r"(?<![\w-])color:\s*([^;]+)", body)
            if fill and ink and ink[1].strip() != f"var(--{fill[1]}-on)":
                wrong.append(f"{name}: {sel.strip()} {ink[1].strip()}")
    assert not wrong, "\n".join(wrong)


@pytest.mark.parametrize("theme", THEMES)
def test_a_fault_is_never_weaker_than_a_caution(theme):
    """In the dark 고장 was the dimmest solid mark and 주의 the brightest (3.33 and 9.25)."""
    at = _palette(THEMES[theme])
    for ground in ("--bg", "--card"):
        seen = {x: _ratio(at(f"--{x}-fill"), at(ground)) for x in ("bad", "warn", "good", "accent")}
        assert seen["bad"] >= seen["warn"], (ground, seen)
        assert not THEMES[theme] or min(seen.values()) >= 6, (ground, seen)


def test_the_ladder_of_surfaces_has_steps_one_can_see():
    """Well, page, panel, layer: in the dark each is lighter than the one below. Black ends the
    ladder, so the well is one short step under the page. In the light a layer is a panel."""
    dark, light = _palette(True), _palette(False)
    ladder = ("--sunken", "--bg", "--card", "--layer")
    assert [sum(dark(x)[:3]) for x in ladder] == sorted(sum(dark(x)[:3]) for x in ladder)
    steps = [_ratio(dark(a), dark(b)) for a, b in zip(ladder, ladder[1:], strict=False)]
    assert steps[0] >= 1.08 and all(1.14 <= x <= 1.25 for x in steps[1:]), steps
    assert light("--layer") == light("--card") and _ratio(light("--sunken"), light("--bg")) >= 1.08
    for name, at in (
        ("dark", dark),
        ("light", light),
    ):  # a menu has no scrim: its edge or the page tells
        assert (
            max(_ratio(at("--line-layer"), at("--bg")), _ratio(at("--layer"), at("--bg"))) >= 1.12
        ), name
    assert _ratio(dark("--line-layer"), dark("--layer")) >= 2


@pytest.mark.parametrize("theme", THEMES)
def test_hover_is_seen_and_weaker_than_chosen(theme):
    """A hover was 1.04 in the dark, and darker, like a hole."""
    for layer in (False, True):
        at = _palette(THEMES[theme], layer=layer)
        for ground in ("--card",) if layer else ("--bg", "--card"):
            under = at(ground)
            for veil in ("--hover", "--hover-row"):
                over = _over(at(veil), under)
                assert _ratio(over, under) >= 1.1, (veil, ground)
                assert (sum(over) > sum(under)) == THEMES[theme], (veil, ground)
        row = _over(at("--hover-row"), at("--card"))
        assert _ratio(at("--accent-soft"), at("--card")) > _ratio(row, at("--card"))


def test_what_marks_a_control_is_seen_in_both_themes():
    """The border is the only sign of a field: 3:1 on every ground under it (WCAG 1.4.11); it was
    1.96 in the light theme. A rule may be paler, so a control never takes a rule's colour."""
    for dark in (False, True):
        at = _palette(dark)
        for ground in ("--bg", "--card", "--sunken", "--layer"):
            assert _ratio(at("--line-control"), at(ground)) >= 3, (dark, ground)
    rules = _rules(page_css())
    for sel in (".btn", ".seg", ".search", ":root select:not([multiple])", ".en-input"):
        edge = rules[sel].get("border") or rules[sel]["outline"]
        assert "var(--line-control)" in edge, sel


def test_a_colour_a_script_reads_is_registered():
    """getComputedStyle gives an unregistered property back as written, "light-dark(...)", which
    neither three.js nor a canvas understands. --v3d-bg is made of registered ones."""
    css = (WEB / "app.css").read_text()
    registered = set(re.findall(r"@property (--[\w-]+)", css))
    read = set()
    for p in WEB.glob("*.js"):
        js = p.read_text()
        read |= set(re.findall(r"""(?:getPropertyValue|\btoken)\(["'](--[\w-]+)""", js))
    assert "--bg" in registered and "--line-strong" in read
    assert read - registered - {"--v3d-bg"} == set()
    root = _rules(css)[":root"]
    for name, first in re.findall(r"@property (--[\w-]+) \{[^}]*initial-value: (#\w+)", css):
        assert root[name].startswith(f"light-dark({first}, "), name


def test_the_dark_theme_is_written_once():
    """Every colour is light-dark(light, dark) at one place; the reader's choice only turns
    color-scheme. A second block of dark values, in any stylesheet, would drift from the first."""
    twice = [n for n in styles() if "prefers-color-scheme" in re.sub(
        r"/\*.*?\*/", "", (WEB / n).read_text(), flags=re.S)]  # fmt: skip
    assert twice == []


# A raw value that is right where it stands: [part of the declaration, why].
RAW_OK = [
    ("mask", "a mask's black is no colour"),
    ("font-size: 0", "hides the words of a box that draws its own"),
]


def _raw(css: str) -> list[str]:
    """The declarations of a view's stylesheet with a value that has a token: a colour, a text
    size, a weight, a corner."""
    css, out = re.sub(r"/\*.*?\*/", "", css, flags=re.S), []
    for sel, body in re.findall(r"([^{};]+)\{([^{}]*)\}", css):
        for prop, value in re.findall(r"([\w-]+)\s*:\s*([^;]*[^;\s])", body):
            raw = (
                re.search(r"#[0-9a-fA-F]{3,8}\b|\b(?:rgb|hsl)a?\(", value)
                or (
                    prop == "font-size"
                    and re.search(r"\d(?:px|rem|pt)?$", value)
                    and "var(" not in value
                )
                or (prop == "font" and re.search(r"^\d|(?<![/\d.])\d+(?:px|rem)\b", value))
                or (prop == "font-weight" and re.match(r"\d|bold", value))
                or (
                    prop.startswith("border")
                    and prop.endswith("radius")
                    and re.search(r"[1-9]\d*px", value)
                )
            )
            if raw and not any(ok in f"{prop}: {value}" for ok, _ in RAW_OK):
                out.append(f"{sel.strip()} {{ {prop}: {value.strip()} }}")
    return out


def test_a_view_takes_its_values_from_the_tokens():
    found = [f"{n}: {x}" for n in styles() if n != "app.css" for x in _raw((WEB / n).read_text())]
    assert not found, f"{len(found)} raw values:\n" + "\n".join(found)


def test_the_check_of_raw_values_finds_one():
    css = """.a { color: #fff; font-size: 12px } .b { font: 650 var(--fs-5)/1 x;
        border-radius: 0 5px }
      .c { mask: repeating-linear-gradient(90deg, #000 0 1px); font-size: 0; border-radius: 0 }
      .d { font-weight: 650; font-size: var(--fs-1); border-radius: var(--r-1); margin: 5px }
      #fade { font: var(--fw-text) var(--fs-1)/36px var(--mono) }"""
    assert [x.split(" {")[0] for x in _raw(css)] == [".a", ".a", ".b", ".b", ".d"]


def test_every_page_names_its_icon():
    """Without one the browser asks for /favicon.ico and logs a 404 on every page."""
    assert (WEB / "icon.svg").read_text().startswith("<svg ")
    for page in ("index.html", "enroll.html"):
        assert re.search(r'<link rel="icon" href="/?icon\.svg"', (WEB / page).read_text()), page


def test_the_browsers_bar_has_the_ground_of_the_page():
    """theme-color cannot read a token: each page names --bg of both themes, and the theme picked by
    hand (index.html's headTheme) leaves one of the two in force."""
    app = (WEB / "app.css").read_text()
    grounds = re.search(r"--bg: light-dark\((#\w{6}), (#\w{6})\)", app).groups()
    for page in ("index.html", "enroll.html"):
        src = (WEB / page).read_text()
        said = dict(
            re.findall(r'<meta name="theme-color" content="(#\w{6})"[^>]* data-t="(\w+)">', src)
        )
        light, dark = (next(c for c, t in said.items() if t == x) for x in ("light", "dark"))
        assert (light, dark) == grounds, page
        assert 'name="color-scheme" content="light dark"' in src and "headTheme(t)" in src
    assert "headTheme(t);" in (WEB / "shell.js").read_text()


def test_a_limit_keeps_its_colour_when_the_system_sets_the_colours():
    """Forced colours paint a plain element's ground away: without this the line that marks a cap
    (지출) or a limit (연구) is gone, and the bar beside it says nothing."""
    css = (WEB / "app.css").read_text()
    kept = re.search(r"^  ([^{}\n]*)\{ forced-color-adjust: none; \}", css, re.M).group(1)
    assert {".cap-line", ".rs-limit"} <= {x.strip() for x in kept.split(",")}
    assert "cap-line" in (WEB / "spend.js").read_text()
    assert "rs-limit" in (WEB / "research.js").read_text()


def test_the_native_parts_and_signs_are_drawn_once():
    """css/parts.css has the check box, the slider, the select, the scroll bar and the chevrons:
    the enrolment page loads it too, and with forced colours the native look stays."""
    css = (WEB / "css" / "parts.css").read_text()
    assert '<link rel="stylesheet" href="/css/parts.css">' in (WEB / "enroll.html").read_text()
    native, rest = css.split("/* ---- icons", 1)
    assert native.count("@media (forced-colors: none)") == 1
    assert "appearance: none" in native and "appearance: none" not in rest
    for sign in ("\u25b8", "\u25be"):  # the text triangles
        assert sign not in css, sign


# ---- a view's stylesheet stays in its view -------------------------------------------------------

# The stylesheets of the parts every view shares, first in the page.
SHARED = ("app.css", "css/parts.css")
# css/<name>.css -> [the scripts that draw what it styles, the parts of index.html it styles, the
# prefixes of its class names]. live.js draws the overview's strip as well as its own dialog.
STYLED = {
    "shell": (["shell.js", "palette.js", "main.js"], [None, "palette", "keys", "more"], ["pal-"]),
    "overview": (["overview.js", "live.js"], ["view-overview"], ["ov-"]),
    "inbox": (["inbox.js"], ["view-inbox"], ["inbox-"]),
    "runs": (["runs.js", "run-detail.js"], ["view-runs"], ["runs-"]),
    "gallery": (["media.js", "lightbox.js"], ["view-gallery", "lb"], ["g-", "lb-"]),
    "spend": (["spend.js"], ["view-spend"], ["spend-"]),
    "research": (["research.js"], ["view-research"], ["rs-"]),
    "view3d": (["view3d.js", "viewer3d.js", "live.js"], ["v3d"], ["v3d-"]),
    "editor": (["editor.js", "editor-form.js", "editor-run.js", "enroll.js"],
               ["editor", "enroll"], ["ed-"]),
    "confirm": (["editor.js", "editor-form.js", "editor-run.js", "enroll.js"],
                ["confirm", "enroll"], ["cf-", "en-"]),
}  # fmt: skip


def _drawn_by(js: str) -> set[str]:
    """The class names a script gives to what it draws: the strings of its `class:`, `className =`,
    `classList` and table `cell(` expressions, up to the end of each expression."""
    js = re.sub(r"^\s*//.*$", "", js, flags=re.M)
    out: set[str] = set()
    for m in re.finditer(r"\bclass:\s*|\bclassName\s*=\s*|\bclassList\.\w+\(|\bcell\(", js):
        depth, i, start = 0, m.end(), m.end()
        while i < len(js) and not (depth == 0 and js[i] in ",;})\n"):
            if js[i] in "\"'`":  # a string: skip to its end (a template may hold strings itself)
                q, i = js[i], i + 1
                while js[i] != q:
                    i += 2 if js[i] == "\\" else 1
            depth += {"(": 1, "[": 1, "{": 1, ")": -1, "]": -1, "}": -1}.get(js[i], 0)
            i += 1
        for text in re.findall(r"\"([^\"]*)\"|'([^']*)'|`([^`]*)`", js[start:i]):
            out |= set(re.findall(r"[A-Za-z][\w-]*", " ".join(text)))
    return out


def _classes_in(page: str, part_ids: set[str]) -> dict[str | None, set[str]]:
    """{the part's id, None for the frame around them: the class names in it} of an HTML page."""
    from html.parser import HTMLParser

    out: dict[str | None, set[str]] = {}

    class Read(HTMLParser):
        stack: list[tuple[str, str | None]] = []

        def handle_starttag(self, tag, attrs):
            a = dict(attrs)
            part = self.stack[-1][1] if self.stack else None
            part = a["id"] if a.get("id") in part_ids else part
            out.setdefault(part, set()).update((a.get("class") or "").split())
            if tag not in ("meta", "link", "input", "path", "img", "br"):
                self.stack.append((tag, part))

        def handle_endtag(self, tag):
            while self.stack and self.stack.pop()[0] != tag:
                pass

    reader = Read()
    reader.stack = []
    reader.feed(page)
    return out


def _split(selectors: str) -> list[str]:
    """A selector list split at its own commas, not at those inside `:is()`."""
    depth, out = 0, [""]
    for ch in selectors:
        depth += {"(": 1, ")": -1}.get(ch, 0)
        if ch == "," and not depth:
            out.append("")
        else:
            out[-1] += ch
    return [s.strip() for s in out]


def _selectors(css: str) -> list[str]:
    """Every selector of a stylesheet, one by one."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    css = re.sub(r"@keyframes[^{]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}", "", css)
    out = []
    for block in re.findall(r"([^{};]+)\{", css):
        if not block.strip().startswith("@"):
            out += _split(block)
    return out


def _leaks(name: str, css: str, elsewhere: set[str]) -> list[str]:
    """The selectors that can match outside the view: no id, no class with the view's prefix and no
    class that only this view draws. A `:not()` and one arm of an `:is()` confine nothing."""
    prefixes = tuple(STYLED[name][2])

    def confined(sel: str) -> bool:
        plain, nested = re.sub(r"\[[^\]]*\]", "", sel), r"\((?:[^()]|\([^()]*\))*\)"
        found = re.findall(rf":(?:is|where){nested}", plain)
        arms = [_split(m[m.index("(") + 1 : -1]) for m in found]
        plain = re.sub(rf":[\w-]+{nested}", "", plain)
        own = re.findall(r"\.([A-Za-z][\w-]*)", plain)
        return (
            "#" in plain
            or any(c.startswith(prefixes) or c not in elsewhere for c in own)
            or any(all(confined(a) for a in arm) for arm in arms)
        )

    return [s for s in _selectors(css) if not confined(s)]


def test_the_height_of_the_bar_of_views_is_told_where_it_stands():
    """app.css gives --views-foot (what stands above the bar adds it) at the widths where shell.css
    puts the bar at the foot, and nothing else guesses those widths: a phone on its side has no bar
    there, and kept an empty gap for one."""
    at = re.search(r"@media ([^{]+)\{ :root \{ --views-foot: calc", (WEB / "app.css").read_text())
    shell = (WEB / "css" / "shell.css").read_text()
    bar = re.search(r"@media ([^{]+)\{(?:(?!@media).)*?\.rail \{ position: fixed", shell, re.S)
    assert at and bar and at[1] == bar[1], (at and at[1], bar and bar[1])


def test_a_views_stylesheet_stays_in_its_view():
    """All stylesheets are loaded at once, so a bare `.key` of the run list's squeezed the key of
    the spend chart into an 18 px box, and the inbox's `.opts` broke the run list's menus. A view's
    css names its own things: a class with its prefix, one that no other view draws, or what is in
    one; a part that two views share belongs in app.css or css/parts.css."""
    ids = {i for _, parts, _ in STYLED.values() for i in parts if i}
    page = _classes_in(INDEX.read_text(), ids)
    page["enroll"] = set().union(*_classes_in((WEB / "enroll.html").read_text(), set()).values())
    scripts_of = {n: _drawn_by((WEB / n).read_text()) for n in {p.name for p in WEB.glob("*.js")}}
    app = " ".join(s for n in SHARED for s in _selectors((WEB / n).read_text()))
    shared = set(re.findall(r"\.([A-Za-z][\w-]*)", app))
    assert styles()[: len(SHARED)] == list(SHARED)
    assert {f"css/{n}.css" for n in STYLED} == set(styles()) - set(SHARED)
    leaks = {}
    for name, (js, parts, _) in STYLED.items():
        others = [c for n, c in scripts_of.items() if n not in js]
        others += [c for part, c in page.items() if part not in parts]
        css = (WEB / "css" / f"{name}.css").read_text()
        leaks[name] = _leaks(name, css, shared.union(*others))
    found = [f"css/{n}.css: {sel}" for n, x in leaks.items() for sel in x]
    assert not found, "these can match in another view:\n" + "\n".join(found)


def test_the_leak_check_finds_a_leak():
    """The rule on made-up sheets: what confines a selector and what does not."""
    css = """/* .x { } */ .key { a: b }
      .runs-table .key, .key:not(.runs-x) { a: b }
      @media (max-width: 9px) { .token { a: b } h2 { a: b } #runs .key { a: b } }
      .key:is(.runs-a, .btn) { a: b }
      .runs-a :is(th, td:nth-child(2)), .key:is(.runs-a, .runs-b) { a: b }
      [data-v=".runs-a"] { a: b }"""
    assert _leaks("runs", css, {"key", "btn"}) == [
        ".key", ".key:not(.runs-x)", "h2", ".key:is(.runs-a, .btn)",
        '[data-v=".runs-a"]']  # fmt: skip
    js = 'h("i", { class: "a b" + (on ? " c" : `d-${x}`), title: "no" }, "word")'
    assert _drawn_by(js) == {"a", "b", "c", "d-", "x"}


def test_no_text_is_smaller_than_the_type_scale():
    """10 px Hangul is hard to read on a Windows screen (R1-04: "not a result" was the smallest text
    of the page). The scale starts at --fs-1, 12 px."""
    small = [
        f"{name}: {size}px"
        for name in styles()
        for size in re.findall(
            r"\bfont(?:-size)?:[^;}]*?\b(\d+(?:\.\d+)?)px", (WEB / name).read_text()
        )
        if float(size) < 12
    ]
    assert small == []


def _asked_for(js: str) -> set[str]:
    """The `.class` and `#id` names in a script's querySelector, querySelectorAll and closest."""
    out: set[str] = set()
    for _, sel in re.findall(r"\b(?:querySelector(?:All)?|closest)\(\s*(['\"`])(.*?)\1", js, re.S):
        sel = re.sub(r"\[[^\]]*\]", "", re.sub(r"\$\{[^}]*\}", "", sel))  # not in attribute values
        out |= set(re.findall(r"[.#][A-Za-z][\w-]*", sel))
    return out


def test_the_browser_scripts_look_for_what_the_page_draws():
    """The scripts that drive the page in a browser take minutes and run in CI; a class renamed in
    the page leaves them clicking on nothing. Every class and id they look for is drawn."""
    sources = {p.name: p.read_text() for p in [*WEB.glob("*.js"), *WEB.glob("*.html")]}
    classes = set().union(*(_drawn_by(t) for n, t in sources.items() if n.endswith(".js")))
    for given in re.findall(r'\bel\("\w+", "([^"]+)"', sources["viewer3d.js"]):  # its own maker
        classes |= set(given.split())
    for name, text in sources.items():
        if name.endswith(".html"):
            classes |= set().union(*_classes_in(text, set()).values())
    all_text = "\n".join(sources.values())
    found: set[str] = set()
    for script in sorted(Path(__file__).parent.glob("*.mjs")):
        asked = _asked_for(script.read_text())
        found |= asked
        gone = {a for a in asked if a[0] == "." and a[1:] not in classes}
        gone |= {a for a in asked if a[0] == "#" and f'"{a[1:]}"' not in all_text}
        assert not gone, (script.name, sorted(gone))
    assert len(found) > 20, found  # the pattern still reads the scripts
    assert _asked_for("""q.querySelector('#a .b[data-x="c.d"] i.e').closest(".f")""") == {
        "#a", ".b", ".e", ".f"}  # fmt: skip


def test_only_the_layers_write_history():
    """ui.js alone writes the browser's history, and opens and closes the dialogs. A dialog opened
    past layer() stays when Back changes the view behind it; one closed past layerShut() keeps its
    entry until its "close" event comes, and the next Back goes nowhere."""
    past = re.compile(
        r"history\.(?:pushState|replaceState|back|forward|go)\(|\.showModal\("
        r"|(?:\$\([^()]*\)|\b(?:d|dlg|dialog|lb))\.close\("
    )
    found = {p.name: past.findall(p.read_text()) for p in WEB.glob("*.js") if p.name != "ui.js"}
    assert not {n: f for n, f in found.items() if f}
    assert len(past.findall("d.close(); $(id).close(); LAYER.close(); $('v3d').showModal()")) == 3


def _rules_in(css: str, media: tuple[str, ...] = ()) -> list[tuple[str, tuple[str, ...]]]:
    """[(selector list, the @ rules around it), ...] of a stylesheet."""
    css, out, i = re.sub(r"/\*.*?\*/", "", css, flags=re.S), [], 0
    while (at := css.find("{", i)) >= 0:
        head, depth, end = css[i:at].rsplit(";", 1)[-1].strip(), 1, at + 1
        while depth:
            depth += {"{": 1, "}": -1}.get(css[end], 0)
            end += 1
        if head.startswith(("@media", "@supports", "@container", "@layer")):
            out += _rules_in(css[at + 1 : end - 1], (*media, head))
        elif not head.startswith("@"):
            out.append((head, media))
        i = end
    return out


def _hover_everywhere(css: str) -> list[str]:
    """The :hover rules that a touch screen applies too."""
    return [sel for sel, media in _rules_in(css)
            if ":hover" in sel and not any("(hover: hover)" in m for m in media)]  # fmt: skip


def test_hover_styles_are_for_devices_that_hover():
    """After a tap :hover stays on what was touched, so a switch that was just turned off looked on.
    Hover rules stand in `@media (hover: hover)`; `:active` answers a finger."""
    found = {f"{n}: {s}" for n in styles() for s in _hover_everywhere((WEB / n).read_text())}
    assert not found, "\n".join(sorted(found))
    css = """/* a:hover { } */ .a:hover, .b { x: y } @media (hover: hover) { .c:hover { x: y } }
      @media (max-width: 9px) { .d { x: y } .e:hover { x: y }
        @media (hover: hover) { .f:hover { x: y } } } .g { x: y }"""
    assert _hover_everywhere(css) == [".a:hover, .b", ".e:hover"]


def test_the_pages_are_drawn_under_the_notch_and_keep_clear_of_it():
    """Without viewport-fit=cover iOS reports every inset as 0; with it, whatever is fixed to an
    edge has to add its inset (test_views_browser.py measures that)."""
    for page in (INDEX, WEB / "enroll.html"):
        assert "viewport-fit=cover" in re.search(r'name="viewport" content="([^"]*)"',
                                                 page.read_text()).group(1)  # fmt: skip


def _small_fields(css: str) -> list[str]:
    """The rules that size a text field or a select by anything but --fs-field or 16 px and more."""
    css, out = re.sub(r"/\*.*?\*/", "", css, flags=re.S), []
    field = re.compile(r"(input|select|textarea)\b|\.(inp|en-input|en-code|g-select)\b")
    fine = re.compile(r"--fs-field|--fs-[4-7]\b|inherit|\b(1[6-9]|[2-9]\d)px")
    for sel, body in re.findall(r"([^{};]+)\{([^{}]*)\}", css):
        size = re.search(r"\bfont(?:-size)?:\s*([^;}]+)", body)
        last = [re.split(r"[\s>+~]+", s)[-1] for s in _split(sel)]  # what the rule styles
        if size and "::" not in sel and any(map(field.match, last)) and not fine.search(size[1]):
            out.append(sel.strip())
    return out


def test_every_field_takes_its_size_from_the_token():
    """--fs-field is 16 px on touch. The browser test measures the views; the editor, which it
    cannot open, is held to the token here."""
    found = {f"{n}: {s}" for n in styles() for s in _small_fields((WEB / n).read_text())}
    assert not found, "\n".join(sorted(found))
    css = """.a input { font-size: var(--fs-2) } .b select { font-size: var(--fs-field) }
      .c input::placeholder { font-size: 13px } .d .inp, .e { font: 600 14px/1 x }
      .f input { font-size: 20px } .search { font-size: 13px }"""
    assert _small_fields(css) == [".a input", ".d .inp, .e"]
    app = (WEB / "app.css").read_text()
    assert re.search(r"@media \(pointer: coarse\) \{ :root \{[^}]*--fs-field: 16px;", app)
