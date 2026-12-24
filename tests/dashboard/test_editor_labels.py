"""Honest labels for the editor's runs and their place on the page (Task 13, spec "표시 (정직성)").

A finished job's `label` is `media.run_label` of its `case-00/run/` records, nothing else (None →
"unknown", 미상); the editor package holds no label text and no second rule. Editor runs
(`editor-` in a path segment) are marked `editor: true` in runs, media and live, the gallery
puts them in their own group "editor" (편집기), and the Q1-Q4 collector never reads them. The
fake `modal` marks every record `synthetic`, so a fake run can never show as a real result."""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from dashboard import media
from dashboard.live import collect_live
from dashboard.media import collect_media
from dashboard.runs import collect_runs
from dashboard.verdicts import collect_verdicts
from tests.dashboard import test_editor_jobs as ej
from tests.dashboard.conftest import LIVE_NOW, write_live
from tests.dashboard.page_src import page_js

# the job tests' fixtures: a git repo in tmp_path, Jobs over it with the fake `modal`
repo, make_jobs, jobs_fake = ej.repo, ej.make_jobs, ej.jobs_fake

PKG = Path(__file__).resolve().parents[2] / "dashboard"
REAL_RUN_LABEL = media.run_label
EDITOR_BATCH = "build/modal/editor-0001-20261222T020304Z"


def _finish(jobs, mode: str = "ok") -> dict:
    """One job through the fake `modal` in `mode`, to its end; its view."""
    mp = pytest.MonkeyPatch()
    mp.setenv("FAKE_MODAL_MODE", mode)
    try:
        return asyncio.run(ej.finish(jobs))
    finally:
        mp.undo()


def _unmarked(docs: dict, ages=None):
    """`run_label` of the records with the fake's `synthetic` mark taken off: what the rule says
    about records of that shape from a real run."""
    docs = {n: {k: v for k, v in d.items() if k != "synthetic"} if isinstance(d, dict) else d
            for n, d in docs.items()}  # fmt: skip
    return REAL_RUN_LABEL(docs, ages)


# ---- the job's label --------------------------------------------------------------------------


def test_label_comes_from_run_label_only(jobs_fake, monkeypatch):
    seen = []

    def fake_label(docs, ages=None):
        seen.append(sorted(docs))
        return ("synthetic", "x")

    monkeypatch.setattr(media, "run_label", fake_label)
    v = _finish(jobs_fake, mode="ok")
    assert v["label"] == "synthetic" and v["label_from"] == "x"
    assert seen and {"history.json", "final.json", "check.json", "runtime.json"} <= set(seen[-1])
    last = json.loads(jobs_fake.record_path.read_text().splitlines()[-1])
    assert last["label"] == "synthetic" and last["label_from"] == "x"  # kept in the record


def test_run_label_none_is_unknown(jobs_fake, monkeypatch):
    monkeypatch.setattr(media, "run_label", lambda docs, ages=None: None)
    v = _finish(jobs_fake, mode="ok")
    assert v["label"] == "unknown" and v["label_from"] is None


def test_fake_runs_are_synthetic(jobs_fake):
    """The fake's records say synthetic: a fake run is never shown as a result."""
    v = _finish(jobs_fake, mode="ok")
    assert v["state"] == "done" and v["label"] == "synthetic"


@pytest.mark.parametrize("mode, label", [("ok", "fem"), ("unconverged", "unconverged")])
def test_fake_runs_get_honest_labels(jobs_fake, monkeypatch, mode, label):
    """Without its synthetic mark, the fake's records (the CLI's shapes) read as the rule says:
    FEM 확인 only for the converged, evaluated, checked run."""
    monkeypatch.setattr(media, "run_label", _unmarked)
    v = _finish(jobs_fake, mode=mode)
    assert v["state"] == "done" and v["label"] == label


def test_a_job_without_a_result_folder_has_no_label(jobs_fake):
    v = _finish(jobs_fake, mode="refuse")
    assert v["state"] == "budget_refused" and v["label"] is None and v["label_from"] is None


def test_no_editor_module_names_a_label():
    files = list((PKG / "editor").rglob("*.py"))
    assert files
    for p in files:
        t = p.read_text()
        if (
            p.name == "jobs.py"
        ):  # who refused a 0/1 design: a sentence, never the green mark's words
            refusal = "FEM 확인에서 0/1 설계가"
            assert t.count(refusal) == 1
            t = t.replace(refusal, "")
        assert "FEM 확인" not in t and "검증됨" not in t, p
        assert "def run_label" not in t and "RANK" not in t, p  # no second rule


def _all_web_text() -> str:
    return "\n".join(p.read_text(errors="ignore") for p in (PKG / "web").rglob("*")
                     if p.is_file() and p.suffix in (".js", ".html", ".css", ".md"))  # fmt: skip


def test_no_verified_string_in_the_web():
    text = _all_web_text()
    assert "FEM 확인" in text  # the scan reads the real files (media.js's label table)
    assert "검증됨" not in text


def test_no_verified_string_in_the_dashboard():
    for p in PKG.rglob("*.py"):
        assert "검증됨" not in p.read_text(), p


# ---- editor runs on the page ------------------------------------------------------------------


def _q4(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"q4_pass": True, "complete": True}))


def test_verdicts_skip_editor_folders(roots, guard):
    a = roots[0].path
    _q4(a / EDITOR_BATCH / "case-00/run/q4.json")
    _q4(a / "build/editor-local/q4.json")
    out = collect_verdicts(roots, guard)
    q4 = next(v for v in out["verdicts"] if v["question"] == "Q4")
    paths = [r["path"] for r in q4["results"]]
    assert paths and not any("editor-" in p for p in paths)
    assert "build/examples/cantilever/q4.json" in paths  # the others are still read
    assert out["errors"] == []


def _editor_run(root: Path) -> Path:
    batch = root / EDITOR_BATCH
    run = batch / "case-00/run"
    run.mkdir(parents=True)
    (batch / "summary.json").write_text(json.dumps({"cases": 1, "returncodes": [0],
                                                    "usd_estimate": 0.01}))  # fmt: skip
    (batch / "case-00.json").write_text(json.dumps({"args": ["p0", "run"], "returncode": 0}))
    (run / "history.json").write_text(json.dumps({"rows": [{"J": 2.0, "J0": 2.0}]}))
    (run / "design.png").write_text("editor png")
    write_live(run, t=LIVE_NOW - 5, scene=False)
    return run


def test_editor_runs_are_marked_and_grouped(roots, guard, lives):
    _editor_run(roots[0].path)

    rows = collect_runs(roots, guard)["runs"]
    editor = [r for r in rows if r["editor"]]
    assert [r["id"] for r in editor] == [f"wt-a/{EDITOR_BATCH.removeprefix('build/modal/')}"
                                         "/case-00"]  # fmt: skip
    assert all(r["editor"] is False for r in rows if r not in editor) and len(rows) > 1

    lib = collect_media(roots, guard)
    ed = [p for p in lib["projects"] if p["id"] == "editor"]
    assert len(ed) == 1 and ed[0]["name"] == "편집기"
    assert [r["folder"] for r in ed[0]["runs"]] == [f"{EDITOR_BATCH}/case-00/run"]
    assert all(r["editor"] is True and all(i["editor"] is True for i in r["items"])
               for r in ed[0]["runs"])  # fmt: skip
    for p in lib["projects"]:
        if p["id"] != "editor":
            for r in p["runs"]:
                assert "editor-" not in r["folder"] and r["editor"] is False
                assert all(i["editor"] is False for i in r["items"])
    ids = [p["id"] for p in lib["projects"]]  # after every example, before "other"
    assert all(ids.index("editor") > i for i, p in enumerate(ids) if p not in ("editor", "other"))
    assert "other" not in ids or ids.index("editor") < ids.index("other")

    live = collect_live(roots, guard, now=LIVE_NOW)["live"]
    marks = {r["path"]: r["editor"] for r in live}
    assert marks[f"{EDITOR_BATCH}/case-00/run/live"] is True
    assert marks["build/local/live-run/live"] is False


def test_no_editor_group_without_editor_media(roots, guard):
    assert "editor" not in [p["id"] for p in collect_media(roots, guard)["projects"]]


# ---- the run list (app.js, run under node with a minimal DOM) ---------------------------------

NODE = shutil.which("node")
# a DOM just big enough for app.js's `h`, `add` and `section`: elements with text, attributes and
# children; `document.getElementById` hands out one element per id
DOM = """
class Node { constructor() { this.childNodes = []; } append(...k) { this.childNodes.push(...k); }
  replaceChildren(...k) { this.childNodes = k; } get firstChild() { return this.childNodes[0]; }
  insertBefore(n) { this.childNodes.push(n); } get textContent() {
    return this.childNodes.map(c => c.textContent).join(""); } }
class Text extends Node { constructor(t) { super(); this.t = t; }
  get textContent() { return this.t; } }
class El extends Node {
  constructor(tag) { super(); this.tag = tag; this.attrs = {}; this.className = "";
    this.classList = { contains: c => this.className.split(" ").includes(c) }; }
  setAttribute(k, v) { this.attrs[k] = v; } addEventListener() {}
  append(...k) { super.append(...k.map(x => x instanceof Node ? x : new Text(String(x)))); } }
const ids = {};
const document = { createElement: t => new El(t),
  getElementById: i => ids[i] ||= new El("section") };
const quiet = () => null;
const runTitle = r => r.id;
const runRow = r => h("tr", { class: "run", "data-id": r.id }, r.id);
// the controls and the drawings around the rows, which this list does not test
El.prototype.querySelector = () => null;
El.prototype.querySelectorAll = () => [];
const btn = () => null, glyph = () => null, emptyState = () => null;
const keepFocus = (el, draw) => draw();
const renderRunsBest = () => {}, drawRunsTools = () => {}, drawRunsBar = () => {};
const leftOut = () => null, waitLine = () => null, runVolumeTold = () => null;
const runCalled = r => r.id, runsBy = (all, s) => s;
const runsTools = () => ({ find: true, sort: true, pick: true });
const runsKeep = () => {}, runsReadEnd = () => {};
const RUNS_UI = { q: "", state: [], problem: [], place: [], picked: [], open: new Set(),
  called: new Map(), best: new Set(), by: { key: "at", dir: -1 },
  sort: { key: "at", dir: -1 } };
const buildRuns = () => { const p = { quiet: new El("div"), head: new El("thead"),
  rows: new El("tbody"), editor: new El("tbody"), table: new El("table") };
  p.editor.setAttribute("data-group", "editor"); p.table.append(p.head, p.rows, p.editor);
  p.root = [p.quiet, p.table]; return p; };
const failureWords = t => ({ text: String(t || ""), next: "", raw: null }), innerWidth = 1440;
const D = {}, FAILED = {}, GOT_AT = {}, runsNear = null, runsHome = null;
"""


def _app_js(*names: str) -> str:
    """The top-level `const NAME = ...` lines and `function NAME(...) {...}` blocks of app.js."""
    src = page_js()
    out = []
    for n in names:
        m = re.search(rf"^const {re.escape(n)} = .*$", src, re.M) or re.search(
            rf"^function {re.escape(n)}\(.*?^\}}", src, re.M | re.S
        )
        assert m, n
        out.append(m.group(0))
    return "\n".join(out)


def _node(body: str) -> object:
    deps = _app_js("MAX", "DAY", "OPEN", "$", "h", "add", "fill", "isNum", "more", "section",
                   "secTitle", "runStatus", "failed", "isEditorRun", "runGroups", "runAt",
                   "lastDay", "dayCounts", "RUNS_PAGE", "RUNS_COLS", "CURVE_FLOOR",
                   "CURVE_DECADES", "runsHead",
                   "RUN_DIMS", "RUN_KEYS", "runsHave", "runJ", "ofDesign", "RUN_TEXTS",
                   "runText", "runSays", "runMatches", "sortRuns", "RUN_SIGS",
                   "runSig", "ROWS_SLICE",
                   "keptRows", "rowSig", "runsTicks", "runsCurveStop",
                   "isTest", "runsFold", "NOT_RESULT_FLAGS", "NO_DESIGN", "runStates", "runVerdict",
                   "runsGroup", "unconverged", "LIMIT_STOPS", "flagged", "renderRuns",
                   "ovRunAt", "runProblems", "q4Refused", "runWhy", "runFailure",
                   "testCounts", "runTimeout", "sparkWidth")  # fmt: skip
    js = f"{DOM}\n{deps}\n{body}"
    out = subprocess.run([NODE, "-e", js], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def _rows(now_iso: str) -> list[dict]:
    return [
        {"id": "research-ok", "status": "ok", "started_at": now_iso, "editor": False},
        {"id": "editor-failed", "status": "failed", "returncode": 1, "started_at": now_iso,
         "out_dir": "editor-0001-20261222T020304Z", "editor": True},
        {"id": "old-research", "status": "ok", "started_at": now_iso},  # an older body: no field
    ]  # fmt: skip


@pytest.mark.skipif(NODE is None, reason="needs node")
def test_editor_runs_render_in_their_own_group():
    probe = f"""
const now = new Date().toISOString();
D.runs = {{ runs: {json.dumps(_rows("NOW"))}.map(r => ({{ ...r, started_at: now }})) }};
renderRuns();
const sec = ids["runs"];
const walk = (n, inEd, acc) => {{
  if (n.attrs && n.attrs["data-id"]) acc.push([n.attrs["data-id"], inEd]);
  const ed = inEd || (n.attrs && n.attrs["data-group"] === "editor");
  for (const c of n.childNodes || []) walk(c, ed, acc);
  return acc;
}};
const group = (function find(n) {{ if (n.attrs && n.attrs["data-group"] === "editor") return n;
  for (const c of n.childNodes || []) {{ const f = find(c); if (f) return f; }}
  return null; }})(sec);
const head = group.childNodes[0].childNodes[0].childNodes[0];  // tr > td > h3
console.log(JSON.stringify({{ rows: walk(sec, false, []), title: sec.childNodes[0].textContent,
  group: head.textContent, groupTag: head.tag }}));
"""
    got = _node(probe)
    assert got["rows"] == [["research-ok", False], ["old-research", False], ["editor-failed", True]]
    # research only: the editor run's failure is not in the section's counts
    assert " ".join(got["title"].split()) == "최근 실행 지난 24시간 2건, 실패 0건"
    assert got["groupTag"] == "h3"
    assert " ".join(got["group"].split()) == "편집기 지난 24시간 1건, 실패 1건"


@pytest.mark.skipif(NODE is None, reason="needs node")
def test_a_failed_editor_run_is_not_a_research_warning():
    probe = f"""
const now = Date.now(), at = new Date(now - 3600e3).toISOString();
const rows = {json.dumps(_rows("NOW"))}.map(r => ({{ ...r, started_at: at }}));
const research = {{ id: "research-failed", status: "failed", returncode: 2, started_at: at,
  out_dir: "t8-x" }};
console.log(JSON.stringify({{ editorOnly: runProblems(rows, now),
  both: runProblems([...rows, research], now).map(p => [p.level, p.sub]) }}));
"""
    got = _node(probe)
    assert got["editorOnly"] == []
    assert got["both"] == [["warn", "research-failed · 종료 코드 2"]]  # which run, and why
    # wired into the 고장 and 주의 rows of 개요
    assert "...runProblems((D.runs && D.runs.runs) || []" in page_js()
