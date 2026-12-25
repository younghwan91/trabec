"""Headless check of the 문제 편집 tab in a real browser (Chromium with SwiftShader WebGL): with the
editor on, `#editor=<template>` opens the tab, starts a draft, runs the engine's condition
preview (`trabec scene preview`, a few seconds locally, no Modal) and draws it labelled
"조건 미리보기 — 계산 전". The run button is off with its reason when the budget cannot be read.
The browser cannot send the Tailscale login header, so a small ASGI wrapper adds it and the
tailnet Origin, as `tailscale serve` would. Skipped without Chromium or the `dashboard` extra."""

import contextlib
import importlib.util
import json
import re
import shutil
import sys
import threading
import time
from pathlib import Path

import pytest

pytest.importorskip("starlette")
pytest.importorskip("uvicorn")

from tests.dashboard.cdp_run import run_driver  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("viewer_shot", ROOT / "tools" / "viewer_shot.py")
shot = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(shot)
CHROME = shot.find_chrome()
pytestmark = pytest.mark.skipif(CHROME is None, reason="needs Chromium (TRABEC_CHROMIUM)")

ORIGIN = "https://trabec.tail1234.ts.net"
LOGIN = "owner@github"
REAL = (sys.executable, "-m", "trabec.cli", "scene", "preview", "--json")


def tailnet(app, origin: str | None = ORIGIN):
    """The app as `tailscale serve` hands it requests: the login header and, for a POST, the
    tailnet Origin. `origin=None` keeps the browser's own Origin (a page opened at the editor's
    origin itself, as the end-to-end test's http://localhost is)."""
    drop = (b"tailscale-user-login",) + ((b"origin",) if origin else ())

    async def wrapped(scope, receive, send):
        if scope["type"] == "http":
            headers = [(k, v) for k, v in scope["headers"] if k not in drop]
            if origin and scope["method"] == "POST":
                headers.append((b"origin", origin.encode()))
            headers.append((b"tailscale-user-login", LOGIN.encode()))
            scope = {**scope, "headers": headers}
        await app(scope, receive, send)

    return wrapped


@contextlib.contextmanager
def serve_editor(repo: Path, ledger: Path | None, *, keys: Path | None = None,
                 modal: tuple[str, ...] | None = None, local: bool = False):  # fmt: skip
    """The dashboard with the editor on over `repo`, on a free local port. `keys`: the passkey
    folder (default: an empty one beside `repo`, never the user's); `modal`: the job queue's
    runner (tests' fake modal), else the queue is the app's own and nothing here submits to it.

    `local`: the editor's origin is `http://localhost:<port>` (rp id `localhost`), the base URL
    yielded, so a real browser's WebAuthn runs at the editor's own origin (a secure context, no
    flag that weakens its checks): an origin with a port, as `https://<host>.ts.net:8443` is on
    the owner's machine. The parser accepts only a tailnet https origin (and refuses localhost),
    so the parsed Config gets it by `dataclasses.replace`, a test-only override; the wrapper
    then adds only the login header."""
    from dataclasses import replace

    import uvicorn

    from dashboard.__main__ import bind
    from dashboard.app import _Headers, create_app
    from dashboard.config import parse
    from dashboard.editor import preview as pv
    from dashboard.prs import PrCache
    from dashboard.service import Service

    sock = bind(0)
    port = sock.getsockname()[1]
    data = {
        "paths": {"roots": [str(repo)], "state": str(ROOT / "dashboard" / "state.example.json"),
                  "ledger": [str(ledger)] if ledger else []},
        "editor": {"enabled": True, "origin": ORIGIN, "allowed_logins": [LOGIN], "repo": str(repo),
                   "passkey_dir": str(keys or repo.parent / "no-passkeys")},
    }  # fmt: skip
    cfg = parse(data)
    if local:  # tests only: the parser refuses this origin
        cfg = replace(cfg, editor=replace(cfg.editor, origin=f"http://localhost:{port}"))
    saved = pv.PREVIEW_COMMAND
    pv.PREVIEW_COMMAND = (
        REAL  # this interpreter's engine, not `uv run` (the test may run outside uv)
    )
    try:
        inner = create_app(Service(cfg, prs=PrCache(None, runner=lambda a: "[]")))
    finally:
        pv.PREVIEW_COMMAND = saved
    jobs = inner.state.editor_jobs
    if modal is not None:
        jobs.modal_command = modal  # never the real modal
        jobs.POLL_S = jobs.MANAGER_IDLE_S = 0.05
    app = tailnet(_Headers(inner), origin=None if local else ORIGIN)
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", proxy_headers=False))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.02)
    try:
        yield f"http://{'localhost' if local else '127.0.0.1'}:{port}"
    finally:
        server.should_exit = True
        thread.join(10)
        sock.close()


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "wt-ed"
    shutil.copytree(ROOT / "problems" / "scenes", r / "problems" / "scenes")
    return r.resolve()


def _editor(dom: str) -> dict:
    m = re.search(r'<section id="editor"[^>]*>', dom)
    assert m, dom[-2000:]
    return dict(re.findall(r'data-(state|rev|arrow)="([^"]*)"', m.group(0)))


def _tag(dom: str, element_id: str) -> str:
    m = re.search(rf'<[a-z]+\b[^>]*\bid="{re.escape(element_id)}"[^>]*>', dom)
    return m.group(0) if m else ""


def test_editor_tab_draws_the_conditions_preview(repo, tmp_path):
    with serve_editor(repo, ledger=None) as base:
        dom = shot.chrome(CHROME, f"{base}/#editor=cantilever", "--dump-dom", budget_ms=15000)
    attrs = _editor(dom)
    assert attrs.get("state") == "ready", (attrs, dom[-3000:])
    assert attrs["rev"] == "1" and json.loads(attrs["arrow"]) == [0, 0, -1]
    assert "hidden" not in _tag(dom, "tab-editor") and "hidden" not in _tag(dom, "editor")
    assert 'aria-current="page"' in _tag(dom, "tab-editor")
    assert "조건 미리보기 — 계산 전" in dom and 'class="v3d-canvas"' in dom
    assert (
        "격자 24×8×8 = 1,536셀" in dom and "하중 절점 tip 25" in dom and "지지 절점 root 81" in dom
    )
    assert "검사: 통과" in dom
    assert "최대 비용 0.050 USD · 남은 예산" in dom
    run = _tag(dom, "ed-run")
    assert "disabled" in run  # no ledger here: the budget cannot be read, so the stop line holds
    assert "예산을 확인할 수 없어 실행하지 않습니다" in dom
    assert (
        "등록된 패스키가 없습니다" in dom and "등록된 패스키 없음" in dom
    )  # the stop line, the head
    assert "검증됨" not in dom and "FEM 확인" not in dom.split('id="editor"', 1)[1]
    assert (repo / "build" / "editor" / "drafts").is_dir()  # the draft lives in the editor's repo


def test_editor_tab_stays_hidden_when_the_editor_is_off(tmp_path):
    root = tmp_path / "wt"
    (root / "build").mkdir(parents=True)
    with shot.serve([str(root)]) as base:
        dom = shot.chrome(CHROME, f"{base}/#editor", "--dump-dom")
    assert "hidden" in _tag(dom, "tab-editor") and "hidden" in _tag(dom, "editor")
    assert _editor(dom).get("state") == "idle" and "최근 실행" in dom


def _post(base: str, path: str, body: dict) -> dict:
    import urllib.request

    req = urllib.request.Request(base + path, data=json.dumps(body).encode(), method="POST",
                                 headers={"content-type": "application/json"})  # fmt: skip
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def test_a_reopened_draft_shows_its_latest_direction(repo, tmp_path):
    """`#editor=<draft id>` reopens a draft at its latest revision: the tip force turned to +y
    (azimuth 90, elevation 0) is the arrow drawn, and the head says r2 with its change."""
    ledger = tmp_path / "ledger.md"
    ledger.write_text("# Ledger\n\nModal spend so far: 0.0000 USD of 10.00 (P0: 0.00 of 2.50).\n")
    keys = tmp_path / "keys"
    _enrolled(keys)
    with serve_editor(repo, ledger, keys=keys) as base:
        d = _post(base, "/api/editor/drafts", {"template": "cantilever"})
        form = d["form"]
        form["loads"]["tip"]["force"].update(azimuth_deg=90.0, elevation_deg=0.0)
        rev = _post(base, f"/api/editor/drafts/{d['id']}/revisions", {"base_rev": 1, "form": form})
        assert rev["rev"] == 2
        dom = shot.chrome(CHROME, f"{base}/#editor={d['id']}", "--dump-dom", budget_ms=15000)
    attrs = _editor(dom)
    assert attrs.get("state") == "ready", (attrs, dom[-3000:])
    assert attrs["rev"] == "2" and json.loads(attrs["arrow"]) == [0, 1, 0]
    assert re.search(r'id="ed-rev"[^>]*>r2<', dom)
    assert "출발점과 다른 곳 1개" in dom and "loads.tip.force_N" in dom
    # a passing preview, a readable budget and an enrolled passkey: it may run
    assert "disabled" not in _tag(dom, "ed-run")


needs_node = pytest.mark.skipif(
    shutil.which("node") is None, reason="needs node (drives Chromium over CDP)"
)


def _drive(repo: Path, tmp_path: Path, scenario: str) -> dict:
    """The steps tests/dashboard/editor_cdp.mjs saw in `scenario`, on cantilever, with a
    readable ledger (so only the network can stop the screen)."""
    with serve_editor(repo, _ledger(tmp_path)) as base:
        run = run_driver([CHROME, f"{base}/#editor=cantilever", scenario], timeout=240)
    assert run.returncode == 0, run.stderr
    seen = json.loads(run.stdout)
    assert "error" not in seen, (seen.get("error"), seen)  # pytest cuts the long one
    for name, step in seen["steps"].items():
        assert not (isinstance(step, dict) and step.get("timedOut")), (name, seen)
    return seen["steps"]


def _drafts(repo: Path) -> dict[str, tuple[str, list[str]]]:
    """{draft id: (template, revision files)} on disk."""
    out = {}
    for d in sorted((repo / "build" / "editor" / "drafts").iterdir()):
        meta = json.loads((d / "meta.json").read_text())
        out[d.name] = (meta["template"], sorted(p.name for p in d.glob("r*.yaml")))
    return out


OFFLINE_KO = "서버가 응답하지 않습니다. 3초마다 다시 시도합니다."


@needs_node
def test_edit_loop_and_a_lost_connection(repo, tmp_path):
    """Typing in the form: two quick edits are one revision (the 600 ms debounce) and its preview
    turns the arrow; a request that never reaches the dashboard ends in state error with the
    message shown (no silent "갱신 중", no unhandled rejection), and the screen retries by itself
    once the dashboard answers again."""
    s = _drive(repo, tmp_path, "loop")
    assert s["start"]["state"] == "ready" and s["start"]["rev"] == "1", s
    assert s["typed"]["state"] == "updating" and s["typed"]["rev"] == "1"  # waits, then writes
    edited = s["edited"]
    assert json.loads(edited["arrow"]) == [0, 1, 0], s
    assert edited["head"] == "출발점과 다른 곳 1개" and edited["errors"] == []
    assert OFFLINE_KO in s["offline"]["errors"], s
    recovered = s["recovered"]
    assert recovered["errors"] == [] and recovered["rev"] == "3", s
    assert json.loads(recovered["arrow"]) == [0, 1, 0]
    assert recovered["rejections"] == 0  # every failure was handled, none left to the console


@needs_node
def test_a_money_field_edit_does_not_cancel_the_retry(repo, tmp_path):
    """Offline, a force edit fails; editing the job cap (no revision of its own) must not cancel
    the pending retry: once the dashboard is back, the edit is written and previewed."""
    s = _drive(repo, tmp_path, "run-field")
    assert OFFLINE_KO in s["offline"]["errors"], s
    assert s["runEdited"]["state"] == "error"  # still waiting for the retry, not "갱신 중"
    assert s["recovered"]["state"] == "ready" and s["recovered"]["errors"] == [], s
    (draft,) = _drafts(repo).values()
    assert draft == ("cantilever", ["r1.yaml", "r2.yaml"])


@needs_node
def test_a_new_start_while_offline_leaves_the_old_draft_alone(repo, tmp_path):
    """Offline: a force edit fails, then the start is switched (which fails too). The old draft's
    form is taken away at once and its commit retry dropped; once the dashboard is back the new
    start's draft comes up by itself, and the next edit is written to it, never to the old one."""
    s = _drive(repo, tmp_path, "switch")
    assert OFFLINE_KO in s["switching"]["errors"], s
    assert s["newStart"]["template"] == "heated_bracket", s
    assert s["edited"]["state"] == "ready" and s["edited"]["errors"] == [], s
    old = s["startHash"].removeprefix("#editor=")
    new = s["edited"]["hash"].removeprefix("#editor=")
    drafts = _drafts(repo)
    assert drafts[old] == ("cantilever", ["r1.yaml"])  # the edit made before leaving: dropped
    assert drafts[new] == ("heated_bracket", ["r1.yaml", "r2.yaml"])
    assert set(drafts) == {old, new}
    assert s["formGone"] is True  # no field of the left draft stayed editable meanwhile
    left = s["leftHead"]  # UX-10: an offline start prints no "null" and offers no revert
    assert "null" not in left["form"] and "불러오지 못했습니다" in left["form"], left
    assert left["revert"] is True and left["show"] is True, left


@needs_node
def test_a_refused_new_start_says_so_and_offers_a_retry(repo, tmp_path):
    """The dashboard refusing a new draft (a 500, not a lost connection) never leaves
    "불러오는 중" for good: the form gives the reason and [다시 시도], the view and summary are
    marked stale (they still show the start left), the next try by itself is 30 s away (each may
    leave a draft behind), and the button brings the new start up."""
    s = _drive(repo, tmp_path, "refused-start")
    page = s["refusedPage"]
    assert page["stale"] == "true" and page["again"] is True, s
    assert "불러오지 못했습니다" in page["note"] and "시험의 거절" in page["note"]
    assert "30초마다 다시 시도합니다" in page["note"], page
    # the 3D view says it too, never "불러오는 중" for good
    assert "불러오는 중" not in page["view"] and "불러오지 못했습니다" in page["view"], page
    assert s["stillRefused"]["state"] == "error" and s["stillRefused"]["hash"] == s["start"]["hash"]
    assert s["started"]["errors"] == [] and s["startedPage"] == {"stale": None, "switching": False}


@needs_node
def test_editor_usability_and_access(repo, tmp_path):
    """WP4 (UX review 2026-12-22) in one browser run on cantilever:
    - UX-09: opening the tab again (a bare #editor on a fresh page load) reopens the draft shown
      last; no new draft is written by a visit.
    - UX-08: with the form at its top, the cost line and the run button are in sight (not under
      the fold of a nested scroll box), and stay in sight as the form scrolls; on a phone they
      come after the preview, and a swipe that begins on a dial, a slider or the preview scrolls
      the page and changes no value.
    - UX-19, UX-20: a start an agent wrote is marked in the start list; the volume fraction, step
      and σ fields carry the server's bounds and say them, and a value outside stays local.
    - UX-18 (3D) and UX-14: the canvas is focusable, has a text alternative and turns with the
      keyboard; on a start with many arrows (drone_frame) no two force labels overlap, and on a
      phone the legend folds into a [범례] button.
    - UX-18 (tabs): arrow keys move along the page's tabs and the media library's project tabs
      (one tab stop per list), and those tabs name the panel they control.
    - UX-22: an agent scene's confirm command in 내가 정할 것 has a [복사] button.
    - UX-23: on the editor tab the research header folds to one line and the 7-day passkey
      band is compact, so the form starts higher; phone tab labels do not wrap."""
    for name in ("cantilever", "heat_sink"):  # two media projects for the library's tabs
        (repo / "build" / "examples").mkdir(parents=True, exist_ok=True)
        (repo / "build" / "examples" / f"{name}.png").write_bytes(
            b"\x89PNG fixture " + name.encode()
        )
        (repo / "problems" / f"{name}.yaml").write_text(
            "name: x\n"
        )  # a project name media.py knows
    s = _drive(repo, tmp_path, "ux")
    assert s["reopened"]["hash"] == s["firstHash"], s
    # one cantilever draft: the visit wrote none (the drone_frame one is the start picked later)
    assert [t for t, _ in _drafts(repo).values()].count("cantilever") == 1
    assert s["desk"]["run"]["hit"] and s["desk"]["cost"]["hit"], s["desk"]
    assert s["deskScrolled"]["run"]["hit"], s["deskScrolled"]
    order = s["phoneOrder"]
    # a phone shows the preview over the fields it answers, then the run button
    assert order["stage"] < order["form"] < order["run"], order
    assert order["domOrder"] and s["deskOrder"], order  # the keyboard's order is the one seen
    stops = s[
        "formStops"
    ]  # each control can be found again after a redraw, and told from the others
    for kind in ("keys", "names"):
        assert all(stops[kind]) and len(set(stops[kind])) == len(stops[kind]), stops[kind]
    swipes = s["swipes"]  # the preview, two dials and four sliders: scrolled over, never changed
    assert len(swipes) == 7 and all(w["same"] and abs(w["moved"]) > 60 for w in swipes), swipes
    end = s["viewEnd"]  # 900 px high, summary open: the view's last line can be reached
    assert end["open"] and end["overflow"] == "auto" and end["hit"], end.get("debug")
    assert "형상도, 계산 결과도 아닙니다" in end["text"], end
    f = s["fields"]
    assert "에이전트 작성" in f["options"]["shelf_bracket"], f["options"]
    assert "에이전트" not in f["options"]["cantilever"]
    assert f["vf"] == {"min": "0.05", "max": "0.6", "unit": "0.05–0.6"}, f
    assert f["iter"] == {"min": "1", "max": "300", "unit": "1–300"}, f
    assert f["sigma"]["max"] == "60" and "0–60" in f["sigma"]["unit"], f
    assert any("0.05–0.6 사이로" in e for e in s["vfOut"]["errors"]), s["vfOut"]
    c, turned = s["canvas"], s["turned"]
    assert c["tabIndex"] == 0 and c["role"] == "application" and c["focused"], c
    assert "조건:" in c["label"] and "down 100 N" in c["label"] and "화살표 키" in c["label"], c
    assert turned["labels"] != c["labels"], (c, turned)  # the keys turned the view
    assert s["drone"].get("timedOut") is None, s["drone"]
    for key in ("droneLabels", "phoneLabels"):
        got = s[key]
        assert got["shown"] > 0 and got["overlaps"] == 0, (key, got)
    shown, total = map(int, s["droneLabels"]["data"].split("/"))
    assert shown < total, s["droneLabels"]  # some labels were left out rather than stacked
    note = s["droneLabels"]["note"]  # and the legend says so
    assert "하중마다" not in note, note  # every load is to be checked here, not one number of each
    assert note and "숨겼습니다" in note and int(re.search(r"(\d+)개", note).group(1)) > 0, note
    folded, opened = s["phoneLegend"], s["phoneLegendOpen"]
    assert folded["tog"] and not folded["body"] and folded["expanded"] == "false", folded
    assert folded["share"] < 0.15, folded  # the folded legend no longer covers the stage
    assert opened["body"] and opened["expanded"] == "true", opened
    desk_head, phone_head = s["deskHead"], s["phoneHead"]
    assert desk_head["header"] <= 60 and desk_head["tab"] <= 44, desk_head  # one line
    assert desk_head["banner"] <= 40, desk_head  # the passkey warning, kept but compact
    assert desk_head["form"] <= 260, desk_head  # was 330 px down the page
    assert phone_head["tab"] <= 60, phone_head  # an icon over one line of words, never wrapped
    copy = s["copy"]
    assert copy["button"] and copy["copied"] == copy["code"] and "scene confirm" in copy["code"], (
        copy
    )
    assert copy["text"] == "복사했습니다", copy
    moved, left, right = s["navMoved"], s["tabLeft"], s["tabRight"]
    assert moved["focus"] == "tab-research" and not moved["editorHidden"], moved  # not opened yet
    assert (
        left["research"] == "page" and left["editorHidden"] and left["focus"] == "tab-research"
    ), left
    assert left["tabIndex"] == [0, -1], left  # one tab stop in the rail
    assert (
        right["research"] is None and not right["editorHidden"] and right["focus"] == "tab-editor"
    )
    m = s["media"]
    assert m["n"] > 0 and set(m["controls"]) == {"media-panel"} and m["panelRole"] == "tabpanel", m
    assert m["labelledBy"] == m["selected"], m
    assert m["n"] >= 2, m  # the two seeded projects
    assert s["mediaFocused"]["focus"] == m["selected"], s["mediaFocused"]  # the keys go there
    moved = s["mediaMoved"]
    assert moved["selected"] != m["selected"] and moved["focus"] == moved["selected"], moved


FAKE_MODAL = (sys.executable, str(Path(__file__).with_name("fake_modal.py")))


def _git(repo: Path, *args: str) -> None:
    import os
    import subprocess

    # a throwaway test repository: its own identity, no user hooks
    env = {**os.environ, "GIT_AUTHOR_NAME": "test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
           "GIT_COMMITTER_NAME": "test", "GIT_COMMITTER_EMAIL": "test@example.invalid"}  # fmt: skip
    subprocess.run(["git", "-c", "core.hooksPath=/dev/null", *args], cwd=repo, env=env, check=True,
                   capture_output=True)  # fmt: skip


def _ledger(tmp_path: Path) -> Path:
    ledger = tmp_path / "ledger.md"
    ledger.write_text("# Ledger\n\nModal spend so far: 0.0000 USD of 10.00 (P0: 0.00 of 2.50).\n")
    return ledger


def _run_repo(tmp_path: Path) -> Path:
    """An editor repo jobs can run in: a git checkout (the queue freezes a commit) with the
    sample scenes and an empty cloud/modal_p0.py (the fake modal stands in for the runner)."""
    if shutil.which("git") is None:
        pytest.skip("needs git")
    repo = (tmp_path / "wt-run").resolve()
    shutil.copytree(ROOT / "problems" / "scenes", repo / "problems" / "scenes")
    (repo / "cloud").mkdir()
    (repo / "cloud" / "modal_p0.py").write_text("")
    (repo / ".gitignore").write_text("build/\n")
    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "init")
    return repo


def _stop_jobs(repo: Path) -> None:
    """Kill the process group of every job this test's queue recorded (the fake modal only):
    nothing outlives the test, and nothing it did not start is touched."""
    import os
    import signal

    record = repo / "build" / "editor" / "jobs.jsonl"
    for line in record.read_text().splitlines() if record.exists() else []:
        pid = json.loads(line).get("pid")
        if isinstance(pid, int):
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(pid, signal.SIGKILL)


def _enrolled(keys: Path) -> dict:
    """A software passkey written straight into the store (no enrolment route): what the page's
    stand-in for navigator.credentials.get signs with. Tests only."""
    pytest.importorskip("webauthn")
    pytest.importorskip("cryptography")
    pytest.importorskip("cbor2")
    import base64
    import os
    from datetime import UTC, datetime

    from cryptography.hazmat.primitives import serialization

    from dashboard.editor.passkey import PasskeyStore

    from .softauthn import SoftAuthenticator, b64url

    soft = SoftAuthenticator(ORIGIN.removeprefix("https://"), ORIGIN)
    cred = b64url(os.urandom(16))
    at = datetime.now(UTC).isoformat(timespec="seconds")
    PasskeyStore(keys).add({"id": cred, "public_key": b64url(soft._cose_key()), "sign_count": 0,
                            "name": "Test PC", "login": LOGIN, "created_at": at})  # fmt: skip
    der = soft._key.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8,
                                  serialization.NoEncryption())  # fmt: skip
    return {"key": base64.b64encode(der).decode(), "id": cred, "origin": ORIGIN}


@needs_node
def test_the_run_path_confirm_window_job_list_and_views(tmp_path, monkeypatch):
    """The whole run path in the page, on the fake modal with a software passkey (no Modal, no
    spend): [확인하고 실행] opens the window locked, paste and drop are refused, reading it to its
    end unlocks the typing box, a wrong 8 digits keep [실행] off and the right ones (any case)
    with the passkey queue a job. The list shows it running ("진행 중 — 결과 아님 · 반복 · J/J0 ·
    경과 · 예약"), the 3D view follows its live frames, [중지] stops it (its state text first);
    a second job runs to its end and shows its label in media.js's words (SYNTHETIC for the fake)
    with its spend, and its result opens in the 3D view. Screenshots go to tmp_path."""
    import os

    pytest.importorskip("webauthn")
    pytest.importorskip("cryptography")
    pytest.importorskip("cbor2")  # softauthn
    repo = _run_repo(tmp_path)
    ledger = _ledger(tmp_path)
    keys = tmp_path / "keys"
    passkey = _enrolled(keys)
    monkeypatch.setenv("FAKE_MODAL_MODE", "ok")
    # the driver ends the job once the page showed it running: no race with a slow page's polls
    monkeypatch.setenv("FAKE_MODAL_UNTIL", str(tmp_path / "job-may-end"))
    shots = tmp_path / "shots"
    shots.mkdir()
    try:
        with serve_editor(repo, ledger, keys=keys, modal=FAKE_MODAL) as base:
            run = run_driver(
                [CHROME, f"{base}/#editor=cantilever", "confirm", str(shots)],
                env={**os.environ, "CDP_PASSKEY": json.dumps(passkey)},
            )
    finally:
        _stop_jobs(repo)
    assert run.returncode == 0, run.stderr
    seen = json.loads(run.stdout)
    assert "error" not in seen, (seen.get("error"), seen)  # pytest cuts the long one
    s = seen["steps"]
    for name, step in s.items():
        assert not (isinstance(step, dict) and step.get("timedOut")), (name, step)

    first = s["first"]
    opened = first["opened"]
    assert opened["summary"].startswith("scene cantilever") and opened["digest"].startswith(
        "sha256:"
    )
    assert opened["digest"] in opened["summary"]  # the engine's summary, as is
    assert "셀 크기 h2.5 mm" in opened["run"] and "최대 반복150" in opened["run"]
    # UX-13: the money and time limit stay in sight above the conditions, said once; the
    # title is the start's name
    assert (
        "제한 시간" in opened["sum"]
        and "최대 비용" in opened["sum"]
        and "비용 상한" in opened["sum"]
    )
    assert opened["what"].startswith("cantilever · 판 r") and "d2026" not in opened["what"], opened
    assert "출발점 그대로" in opened["changes"] and opened["canvas"]
    assert opened["scrollable"]  # the driver keeps the box shorter than its content
    assert opened["unlocked"] == "false" and opened["typedDisabled"]  # locked until read to its end
    assert (
        first["blocked"]["paste"] and first["blocked"]["drop"] and first["blocked"]["value"] == ""
    )
    assert "붙여넣기" in first["blocked"]["msg"]
    assert first["unlocked"]["unlocked"] == "true" and not first["unlocked"]["typedDisabled"]
    assert first["wrong"]["goDisabled"] and not first["typed"]["goDisabled"]
    assert first["closed"]["open"] is False, first["closed"]
    assert first["pk"]["calls"] == 1 and first["pk"]["options"]["uv"] == "required"
    assert first["pk"]["options"]["rpId"] == "trabec.tail1234.ts.net"
    assert first["pk"]["options"]["allow"] == [passkey["id"]]

    (running,) = [r for r in s["running"] if r["state"] == "running"]
    assert running["title"].startswith("작업 #1 · 판 r1cantilever ·\u00a0h\u00a0"), running
    assert running["text"].startswith("진행 중 — 결과 아님 · 반복 1 · J/J0 0.500 · 경과 "), running
    assert "예약 0.050 USD" in running["text"] and "중지" in running["buttons"]
    live = s["live"]
    assert live["label"] == "진행 중 — 결과 아님" and live["back"] and live["step"] == "1"
    assert live["mode"] == "live"
    assert "J/J0" in live["curve"] and "지금 0.500" in live["curve"]
    assert live["note"] == "편집기 실행은 연구 판정의 근거가 아닙니다"
    assert "Test PC" in live["passkey"]
    (stopped,) = [r for r in s["stopped"] if r["id"] == running["id"]]
    assert stopped["text"].startswith("중지됨 — 결과 아님 · "), stopped  # its state first
    assert s["afterStop"]["label"] == "중지됨 — 결과 아님"  # the view says so too
    assert s["afterStop"]["mode"] == "last-frame"  # no longer followed, and no design.stl
    # UX-11: while a job is on the view the run button is off and says why; back on the draft
    # it follows the draft again
    assert live["run"] is True and "작업 #" in live["stop"], live
    assert live["thr"] is True and "밀도 0.50 이상" in live["foot"], live  # UX-21
    assert "밀도 0.30 이상" in s["thrMoved"]["foot"], s["thrMoved"]
    live2 = s["live2"]  # the next live view draws at the slider's 0.30, as its footer says
    assert "기준 0.30" in live2["canvas"] and "밀도 0.30 이상" in live2["foot"], live2
    assert s["draftAgain"]["run"] is False and "작업 #" not in s["draftAgain"]["stop"], s[
        "draftAgain"
    ]
    assert s["cancels"] == 1  # a second click while the first request was in flight sent nothing

    assert s["second"]["closed"]["open"] is False and s["second"]["pk"]["calls"] == 2
    (done,) = [r for r in s["done"] if r["state"] == "done"]
    assert done["label"] == "synthetic" and done["text"] == "SYNTHETIC · 0.012 USD", done
    assert "3D" in done["buttons"]
    result = s["result"]
    assert result["label"] == "SYNTHETIC" and result["step"] is None, result
    assert result["mode"] == "result"
    assert "loads" in result["layers"] and result["msg"] == "", (
        result
    )  # design.stl and its conditions
    assert s["back"]["label"] == "조건 미리보기 — 계산 전" and not s["back"]["back"]
    assert s["back"]["mode"] is None  # the draft again: no job mode left on the section
    # a refused start switch, a job opened meanwhile, back to the draft: the left start is not
    # redrawn as the preview (its cached scene was dropped) and the view stays marked stale
    back = s["detourBack"]
    assert back["stale"] == "true" and back["layers"] == "", back
    assert back["label"] == "조건 미리보기 — 계산 전" and "새 출발점" in back["msg"], back
    assert "불러오지 못했습니다" in back["msg"] and "기다리는 중" not in back["msg"], back
    assert s["rejections"] == 0
    jobs = sorted(p.name for p in (repo / "build" / "editor" / "jobs").iterdir())
    assert jobs == [running["id"], done["id"]]  # one frozen copy per confirmed job, no other
    for shot_name in ("confirm.png", "jobs-running.png", "jobs-done.png"):
        assert (shots / shot_name).stat().st_size > 10_000, shot_name
    keep = os.environ.get("TRABEC_EDITOR_SHOTS")  # where the report's screenshots are kept
    if keep:
        Path(keep).mkdir(parents=True, exist_ok=True)
        for p in shots.iterdir():
            shutil.copy(p, Path(keep) / p.name)


SHOT = ROOT / "build" / "dashboard" / "editor.png"
ENROL_NAME = "시험 가상 인증기"


def _failed_editor_run(repo: Path) -> str:
    """A failed editor run already in the repo's build/modal (the fake modal's `fail` mode, tag
    `editor-9001`): the kind of run that, were it a research run, would put a 주의 line in 이상
    여부. Its folder holds id 9001, so the queue's next id is 9002 (an id is never given again
    while a folder of it is left). Returns its out_dir name."""
    import os
    import subprocess

    args = ["run", "cloud/modal_p0.py", "--entry", "-m trabec.cli", "--common", "p0 run x.yaml",
            "--gpu", "none", "--cpu", "8", "--timeout", "60", "--max-usd", "0.05",
            "--budget-usd", "0.5", "--spent-usd", "0", "--tag", "editor-9001"]  # fmt: skip
    subprocess.run([*FAKE_MODAL, *args], cwd=repo, check=True, capture_output=True, timeout=60,
                   env={**os.environ, "FAKE_MODAL_MODE": "fail"})  # fmt: skip
    (out,) = (repo / "build" / "modal").glob("editor-9001-*")
    return out.name


@needs_node
def test_editor_end_to_end(tmp_path, monkeypatch):
    """The whole editor in a real Chromium, its own WebAuthn stack answered by a CDP virtual
    authenticator (ctap2, internal, resident key, user verification), at the editor's origin
    http://localhost:<port> (rp id localhost; no flag weakens WebAuthn's checks). The passkey is
    enrolled through the enrolment routes in the page with a code from make_enroll_code; then:
    start cantilever, the tip force's elevation -90 -> -45 (its swing plane yz -> xz, where the
    tilted force lies; else the engine refuses it) turns the arrow from [0,0,-1] to
    [0.707,0,-0.707], [확인하고 실행] shows the preview's engine summary and the digest, read to
    its end and the 8 digits typed, [패스키로 실행] (navigator.credentials.get) queues a job on the
    fake modal (no Modal, no spend); it runs live in the 3D view ("진행 중 — 결과 아님") and ends
    done with media.js's word for its label (synthetic: fake runs are marked so). The research
    run list keeps editor runs in their own 편집기 group and out of the 주의 rows. The page at
    the end is build/dashboard/editor.png."""
    import os
    from datetime import UTC, datetime

    pytest.importorskip("webauthn")
    pytest.importorskip("cbor2")
    from dashboard.editor.passkey import PasskeyStore, make_enroll_code

    repo = _run_repo(tmp_path)
    failed = _failed_editor_run(repo)
    keys = tmp_path / "keys"
    code = make_enroll_code(keys, datetime.now(UTC))  # the test's own folder, never the user's
    monkeypatch.setenv("FAKE_MODAL_MODE", "ok")
    # the driver ends the job once the page showed it running: no race with a slow page's polls
    monkeypatch.setenv("FAKE_MODAL_UNTIL", str(tmp_path / "job-may-end"))
    SHOT.unlink(missing_ok=True)
    SHOT.parent.mkdir(parents=True, exist_ok=True)
    try:
        with serve_editor(repo, _ledger(tmp_path), keys=keys, modal=FAKE_MODAL, local=True) as base:
            run = run_driver(
                [CHROME, f"{base}/#editor=cantilever", "e2e", str(SHOT.parent)],
                env={**os.environ, "CDP_ENROLL": json.dumps({"code": code, "name": ENROL_NAME})},
            )
    finally:
        _stop_jobs(repo)
    assert run.returncode == 0, run.stderr
    seen = json.loads(run.stdout)
    assert "error" not in seen, (seen.get("error"), seen)  # pytest cuts the long one
    s = seen["steps"]
    for name, step in s.items():
        assert not (isinstance(step, dict) and step.get("timedOut")), (name, step)
    port = base.rsplit(":", 1)[1]

    # enrolment: Chrome's own create() at the editor's origin, verified by the server
    e = s["enrolled"]
    assert e["origin"] == f"http://localhost:{port}" and e["secure"] is True, e
    assert e["begin"] == {"status": 200, "rpId": "localhost", "uv": "required",
                          "attachment": "platform"}, e  # fmt: skip
    assert e["finish"]["status"] == 201 and e["finish"]["body"]["device"]["name"] == ENROL_NAME, e
    cred = e["credential"]
    assert cred["attachment"] == "platform" and "internal" in cred["transports"], cred
    (stored,) = PasskeyStore(keys).list()
    assert stored["id"] == e["credential"]["id"] and stored["login"] == LOGIN
    assert ENROL_NAME in s["head"]["passkey"] and ENROL_NAME in s["head"]["banner"]  # 7-day band

    # start, then the edit
    assert s["start"]["state"] == "ready" and s["start"]["rev"] == "1"
    assert json.loads(s["start"]["arrow"]) == [0, 0, -1]
    assert float(s["startForce"]["el"]) == -90.0 and s["startForce"]["plane"] == "yz"
    edited = s["edited"]
    assert edited["rev"] == "2" and edited["errors"] == [], edited  # two quick edits, one revision
    assert edited["head"] == "출발점과 다른 곳 2개", edited
    assert any("loads.tip.force_N" in c for c in edited["changes"]), edited
    assert any("plane" in c for c in edited["changes"]), edited
    assert json.loads(edited["arrow"]) == pytest.approx([0.707, 0, -0.707], abs=1e-3)
    assert s["runOn"] is True

    # the confirm window: the engine's summary as the preview showed it, and the digest
    opened = s["opened"]
    assert opened["summary"] == opened["preview"], opened  # the same engine text, as is
    assert opened["summary"].startswith("scene cantilever")
    assert opened["digest"].startswith("sha256:") and opened["digestShown"] is True
    assert opened["digest"] in opened["summary"]
    assert "loads.tip.force_N" in opened["changes"]
    assert s["unlocked"]["unlocked"] == "true" and not s["typed"]["goDisabled"]
    assert s["closed"]["open"] is False, s["closed"]

    # the job: running live, then done with its label in media.js's words
    (running,) = [r for r in s["running"] if r["state"] == "running"]
    # past editor-9001
    assert running["title"].startswith("작업 #9002 · 판 r2cantilever ·\u00a0h\u00a0"), running
    assert running["text"].startswith("진행 중 — 결과 아님"), running
    live = s["live"]
    assert live["mode"] == "live" and live["label"] == "진행 중 — 결과 아님" and live["step"], live
    assert live["labelClass"] == "vbadge live", live
    (done,) = [r for r in s["done"] if r["state"] == "done"]
    assert done["id"] == running["id"]
    assert done["label"] == "synthetic" and done["text"].startswith("SYNTHETIC"), done
    assert "FEM 확인" not in done["text"]
    result = s["result"]
    assert result["mode"] == "result" and result["label"] == "SYNTHETIC" and result["msg"] == ""
    assert result["labelClass"] == "ver synthetic", result  # the gallery's chip colour, not grey
    assert s["rejections"] == 0

    # the passkey that signed: the authenticator's resident credential for localhost, counted
    (cred,) = s["credentials"]
    assert cred["rpId"] == "localhost" and cred["resident"] is True
    (stored,) = PasskeyStore(keys).list()
    assert cred["id"].rstrip("=").replace("+", "-").replace("/", "_") == stored["id"]
    assert stored["sign_count"] == cred["signCount"] > 0  # the server took the assertion's count

    # the research run list: the editor run in its own group, no 주의 for its failure
    rl = s["runList"]
    assert rl["groupHead"] and rl["groupHead"].startswith("편집기"), rl
    assert any(i and failed in i for i in rl["editor"]), rl
    assert not any(i and "editor-" in i for i in rl["research"]), rl
    assert not any("실행이 실패" in w or "editor-" in w for w in rl["warnings"]), rl

    assert SHOT.stat().st_size > 10_000


ENROL_SHOT = ROOT / "build" / "dashboard" / "enroll.png"


def _enrol_run(base: str, scenario: str, enrol: dict, shots: Path) -> dict:
    import os

    run = run_driver([CHROME, f"{base}/editor/enroll", scenario, str(shots)],
                     env={**os.environ, "CDP_ENROLL": json.dumps(enrol)})  # fmt: skip
    assert run.returncode == 0, run.stderr
    seen = json.loads(run.stdout)
    assert "error" not in seen, (seen.get("error"), seen["steps"])
    for name, step in seen["steps"].items():
        assert not (isinstance(step, dict) and step.get("timedOut")), (name, step)
    return seen["steps"]


@needs_node
def test_enroll_page_registers_a_passkey(tmp_path):
    """/editor/enroll in a real Chromium, Chrome's own WebAuthn answered by a CDP virtual
    authenticator (tests only), at the editor's origin http://localhost:<port> (the harness's
    test-only override; an origin with a port, rp id the host alone, as
    https://<host>.ts.net:8443 is on the owner's machine; no flag weakens WebAuthn's checks).
    The first device: a malformed code is refused on the page, then the code from
    make_enroll_code and a device name register a platform passkey with user verification, and
    the device list shows it. Reopened, the page puts "등록된 패스키로 먼저 확인"
    first and keeps [Windows Hello로 등록] off until it is done; the spent code then answers the
    server's 403 words beside the code field. A second device (a second run: the first passkey
    carried over to its authenticator, a fresh authenticator for the new one) registers only
    after that confirmation; the server refuses a registration without it."""
    pytest.importorskip("webauthn")
    pytest.importorskip("cbor2")
    from datetime import UTC, datetime

    from dashboard.editor import passkey as pk
    from dashboard.editor.passkey import PasskeyStore, make_enroll_code

    repo = (tmp_path / "wt-en").resolve()
    (repo / "problems" / "scenes").mkdir(parents=True)
    keys = tmp_path / "keys"
    shots = tmp_path / "shots"
    shots.mkdir()
    with serve_editor(repo, None, keys=keys, local=True) as base:
        port = base.rsplit(":", 1)[1]
        code = make_enroll_code(keys, datetime.now(UTC))  # the test's own folder, never the user's
        first = _enrol_run(base, "enroll-first", {"code": code, "name": ENROL_NAME}, shots)
        (stored,) = PasskeyStore(keys).list()
        code2 = make_enroll_code(keys, datetime.now(UTC))
        carry = {"code": code2, "name": "두 번째 기기", "carry": first["credentials"]}
        second = _enrol_run(base, "enroll-second", carry, shots)
        after = PasskeyStore(keys).list()
        (keys / "passkeys.json").write_text('[{"id": "a"}]')  # a hand-corrupted store
        broken = _enrol_run(base, "enroll-broken", {}, shots)

    # the first device
    o = first["opened"]
    assert o["state"] == "first" and o["confirmHidden"] and not o["goDisabled"], o
    assert o["origin"] == f"http://localhost:{port}" and o["secure"] is True, o
    assert o["devices"] == [] and "python -m dashboard enroll" in o["intro"], o
    assert "XXXX-XXXX" in first["malformed"]["codeErr"], first["malformed"]
    assert first["malformed"]["state"] == "first" and first["malformed"]["requests"] == 0
    e = first["enrolled"]
    assert e["state"] == "done" and ENROL_NAME in e["msg"], e
    assert len(e["devices"]) == 1 and e["devices"][0].startswith(ENROL_NAME), e
    assert e["banner"] and ENROL_NAME in e["banner"], e  # the 7-day band
    assert e["code"] == "", e  # the spent code is cleared from the form
    assert stored["name"] == ENROL_NAME and stored["login"] == LOGIN
    (cred,) = first["credentials"]
    assert cred["rpId"] == "localhost" and cred["isResidentCredential"] is True
    assert cred["credentialId"].rstrip("=").replace("+", "-").replace("/", "_") == stored["id"]
    # reopened: the confirmation comes first; the spent code is the server's 403 words
    a = first["again"]
    assert a["state"] == "confirm" and not a["confirmHidden"] and a["goDisabled"], a
    assert "등록된 패스키로 먼저 확인" in a["confirmText"], a
    c = first["confirmed"]
    assert c["state"] == "confirmed" and not c["goDisabled"], c
    r = first["reused"]
    assert r["codeErr"] == pk.BAD_CODE and r["state"] == "confirmed", r  # the confirmation kept

    # the second device: only after the existing passkey's confirmation
    s2 = second
    assert s2["opened"]["state"] == "confirm" and s2["opened"]["goDisabled"], s2["opened"]
    assert s2["opened"]["postsAfterClick"] == 1  # the direct one only: the off button sent nothing
    assert s2["direct"] == {"status": 403, "error": pk.NEED_ASSERTION}, s2["direct"]
    assert s2["confirmed"]["state"] == "confirmed", s2["confirmed"]
    e2 = s2["enrolled"]
    assert e2["state"] == "done" and "두 번째 기기" in e2["msg"], e2
    assert [d.split(" — ")[0] for d in e2["devices"]] == [ENROL_NAME, "두 번째 기기"], e2
    assert [x["name"] for x in after] == [ENROL_NAME, "두 번째 기기"]
    (new,) = s2["newCredentials"]  # made by the new device's authenticator, not the carried one
    assert new["credentialId"].rstrip("=").replace("+", "-").replace("/", "_") == after[1]["id"]
    assert after[0]["sign_count"] > stored["sign_count"]  # the confirmation's assertion counted

    # a hand-corrupted store: the page says so in Korean, and offers nothing to press
    b = broken["opened"]
    assert b["state"] == "broken" and pk.STORE_BROKEN in b["msg"] and b["goDisabled"], b
    for step in (first, second, broken):
        assert step["rejections"] == 0, step
    ENROL_SHOT.parent.mkdir(parents=True, exist_ok=True)
    for name in ("enroll.png", "enroll-confirm.png"):  # the page at the end, and at step 1
        assert (shots / name).stat().st_size > 10_000, name
        shutil.copy(shots / name, ENROL_SHOT.with_name(name))
