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

from starlette.testclient import TestClient  # noqa: E402

from dashboard.app import build  # noqa: E402
from dashboard.config import PhaseRule, parse  # noqa: E402
from dashboard.prs import PrCache  # noqa: E402
from dashboard.service import Service  # noqa: E402
from dashboard.state import load_example  # noqa: E402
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
    return TestClient(build(Service(config, prs=PrCache(None, runner=lambda a: "[]"))))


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
        assert "generated_at" in body, name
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
    for word in (">하중<", ">지지<", ">불확실성<", ">고체<", ">비움<", ">열<", ">시점 초기화<"):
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
        "σ 45° 무효",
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
    assert "isStale(sd.updated_at)" in src  # wired into the 이상 여부 list


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_phase_rows_take_the_ledger_figure_with_its_source():
    """app.js `phaseRows`: a phase whose records fall short of the ledger header (or are empty,
    their worktrees removed) shows the ledger's figure and says so; the editor phase is named in
    Korean and a figure under 0.01 keeps 4 decimals."""
    src = page_js()
    consts = [re.search(rf"^const {n} = .*$", src, re.M).group(0)
              for n in ("isNum", "fmtUsd", "fmtSpend", "PHASE_KO")]  # fmt: skip
    fn = re.search(r"^function phaseRows\(.*?^\}", src, re.M | re.S).group(0)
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
    js += " [0.0044, 1.1311, 0, null].map(fmtSpend)]))"
    out = subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout
    rows, texts = json.loads(out)
    keep = ("phase", "used", "cap", "estimate", "from")
    assert [{k: r[k] for k in keep} for r in rows] == [
        {"phase": "P0", "used": 3.2375, "cap": 3.3, "estimate": False, "from": "원장"},
        {"phase": "P1", "used": 1.1311, "cap": 5.0, "estimate": False, "from": "원장"},
        {"phase": "P2", "used": 0.5, "cap": 3.0, "estimate": True, "from": "실행 기록"},
        {"phase": "예비", "used": 0, "cap": 0.75, "estimate": False, "from": None},
        {"phase": "편집기", "used": 0.0044, "cap": 0.5, "estimate": True, "from": "실행 기록"},
        {"phase": "P3", "used": 0.01, "cap": 1.0, "estimate": False, "from": "원장"},
    ]
    assert texts == ["0.0044", "1.13", "0.00", "—"]
    assert "spendSum(p.used)" in src  # the rows print with it (fmtMoney, a sum)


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
    consts = [re.search(rf"^const {n} = .*$", src, re.M).group(0) for n in ("isNum", "ledgerNotes")]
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
        False,
        4.4012,
        0.0044,
    )
    assert (b["used"], b["from"], b["estimate"], b["led"]) == (5.0, "실행 기록", True, 1.0)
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
    assert 'aria-selected="true"' in _tag(page, "tab-overview")
    editor = _tag(page, "editor")
    assert editor.startswith("<section") and "hidden" in editor and 'data-state="idle"' in editor
    assert 'id="research"' in page
    js = page_js()
    assert '"/api/editor/whoami"' in js and 'import("./editor.js")' in js
    assert re.search(r"\.status === 200", js)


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


def test_every_view_has_its_tab_and_panel():
    """shell.js VIEWS, the rail and the panels name the same views, in the same order."""
    page = INDEX.read_text()
    views = _views()
    assert re.findall(r'role="tab" id="tab-(\w+)"', page) == views
    for v in views:
        panel = "editor" if v == "editor" else f"view-{v}"
        assert f'aria-controls="{panel}"' in _tag(page, f"tab-{v}"), v
        assert f'aria-labelledby="tab-{v}"' in _tag(page, panel), v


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


def test_the_font_is_vendored_with_its_licence(client):
    """Pretendard (OFL 1.1) comes from dashboard/web/vendor with the checksums it was copied with;
    the page asks no other host for a font or a stylesheet."""
    import hashlib

    vendor = WEB / "vendor" / "pretendard"
    assert "SIL Open Font License, Version 1.1" in (vendor / "LICENSE").read_text()
    sums = re.findall(r"^([0-9a-f]{64})  (\S+)$", (vendor / "SOURCE.txt").read_text(), re.M)
    assert {n for _, n in sums} == {"LICENSE", "PretendardVariable.woff2"}
    for digest, name in sums:
        assert hashlib.sha256((vendor / name).read_bytes()).hexdigest() == digest, name
    urls = re.findall(r"""url\(["']?([^"')]+)""", page_css())
    assert "/vendor/pretendard/PretendardVariable.woff2" in urls
    for url in urls:
        assert url.startswith("/vendor/") and client.get(url).status_code == 200, url
    assert "@import" not in page_css()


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


def _resolve(value: str, theme: dict[str, str]) -> str:
    """A colour value with var() resolved: a token of the theme, else the var's own fallback
    (the host's --accent-color etc. are not set on the dashboard's own page)."""
    for _ in range(5):
        m = re.fullmatch(r"var\((--[\w-]+)(?:,\s*(.+))?\)", value.strip())
        if not m:
            return value.strip()
        value = theme.get(m.group(1)) or m.group(2) or ""
    raise AssertionError(value)


def _ratio(a: str, b: str) -> float:
    def lum(c: str) -> float:
        c = c.lstrip("#")
        if len(c) == 3:
            c = "".join(x * 2 for x in c)
        ch = [int(c[i : i + 2], 16) / 255 for i in (0, 2, 4)]
        f = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in ch]
        return 0.2126 * f[0] + 0.7152 * f[1] + 0.0722 * f[2]

    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_text_on_fills_meets_wcag_aa_in_both_themes():
    """White text on a filled badge, chip or button, and accent-coloured text on a card, is at
    least 4.5:1 in the light and the dark theme (the review measured 3.03 for .ver.fem, 3.45 for
    the 편집기 badge, 4.13 and 3.43 for the primary buttons)."""
    rules = _rules(page_css())
    light = rules[":root"]
    dark = {**light, **rules[':root[data-theme="dark"]']}
    filled = [".ver.fem", ".vchip.pass", ".vchip.fail", ".vbadge.unv", ".vbadge.ed", ".vbadge.syn",
              ".ed-run", '.tabs button[aria-selected="true"]',
              '.v3d-tools .tog[aria-pressed="true"]', ".ico.ok", ".ico.bad",
              ".ico.unk"]  # fmt: skip
    for theme_name, theme in (("light", light), ("dark", dark)):
        for sel in filled:
            r = rules[sel]
            base = ".ico" if sel.startswith(".ico") else ".vbadge"  # the white text they inherit
            fg = _resolve(r.get("color") or rules[base]["color"], theme)
            bg = _resolve(r["background"], theme)
            assert _ratio(fg, bg) >= 4.5, (theme_name, sel, fg, bg, round(_ratio(fg, bg), 2))
        for sel in (".ptab", ".ptab.zero", ".g-head"):  # the gallery's words lie on the page itself
            fg = _resolve(rules[sel]["color"], theme)
            assert _ratio(fg, theme["--bg"]) >= 4.5, (theme_name, sel, fg)
        card = _resolve(theme["--card"], theme)
        for sel in (".inbox-since .go", ".v3d-btn"):
            fg = _resolve(rules[sel]["color"], theme)
            assert _ratio(fg, card) >= 4.5, (theme_name, sel, fg, card, round(_ratio(fg, card), 2))


def test_every_page_names_its_icon():
    """Without one the browser asks for /favicon.ico and logs a 404 on every page."""
    assert (WEB / "icon.svg").read_text().startswith("<svg ")
    for page in ("index.html", "enroll.html"):
        assert re.search(r'<link rel="icon" href="/?icon\.svg"', (WEB / page).read_text()), page
