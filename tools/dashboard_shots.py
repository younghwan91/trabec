"""Every dashboard view in every size, theme and situation: pictures, contact sheets and a report.

    uv run --extra dashboard python tools/dashboard_shots.py --port 8811 --out build/dashboard/shots
    uv run --extra dashboard python tools/dashboard_shots.py --serve --out build/dashboard/shots

`--port` photographs a dashboard that already runs on 127.0.0.1 (read-only: GET requests);
`--serve` starts one from this checkout over a small made-up site. The API's answers are read once
and every page gets that copy, so all pictures show the same data. Scenarios are those answers
changed on their way to the browser (tests/dashboard/views_cdp.mjs); the server is not touched:

    normal   the answers as they are
    empty    a dashboard with no roots and no state file
    failing  HTTP 500 for the runs, media, spend and scenes (3D view: for the design's files)
    long     long Korean names and long paths without a space
    partial  (only when named) the PR list late, one unreadable record of each kind, no verdicts

What opens over a view (a run, the comparison, a picture, ...: LAYERS) is a view here too, on the
phone only and with the normal and the long data.

--out gets `<view>-<scenario>-<width>-<theme>.png` (the first screen; the phone at 2x),
`...-full.png` (the whole page, when it is longer), `sheet-<view>.png` (all of a view on one
picture) and `report.json`: `findings`, the most serious first, each once with every page it was
seen on, and `pages`, how long each took. Exit code: 0 nothing found, 1 findings, 2 a page could
not be checked.
Needs Chromium (see tools/viewer_shot.py) and Node 22.
"""

from __future__ import annotations

import argparse
import contextlib
import copy
import json
import os
import re
import struct
import sys
import tempfile
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [p for p in (str(ROOT), str(ROOT / "tools")) if p not in sys.path]

from viewer_shot import find_chrome, serve  # noqa: E402

from tests.dashboard.cdp_run import run_driver  # noqa: E402

DRIVER = ROOT / "tests" / "dashboard" / "views_cdp.mjs"
VIEWS = ("overview", "inbox", "runs", "gallery", "spend", "research", "3d")
# What opens over a view, on the phone: {name: (its view, js that opens it)}. The views alone never
# show these: every copy button of the run's drawer was 20 to 41 px wide, and nothing said so.
LAYERS = {
    "run": ("runs", "openRun(D.runs.runs.find(r => r.design) || D.runs.runs[0])"),
    "compare": ("runs", "for (const r of D.runs.runs.slice(0, 3)) runsPick(r.id); openCompare()"),
    "filter": ("runs", "document.querySelector('#runs details.runs-menu').open = true"),
    "picture": ("gallery", "document.querySelector('#media .g-pic').click()"),
    "cut": ("runs", "await open3d(D.runs.runs.find(r => r.id === DESIGN)); $('v3d-cut').click()"),
    "palette": ("runs", "$('palette-open').click()"),
    "more": ("overview", "openMore()"),
}
SCENARIOS = ("normal", "empty", "failing", "long")
MORE_SCENARIOS = ("partial",)  # asked for by name: its pages stand until the late source answers
SIZES = {1920: (1920, 1080), 1440: (1440, 900), 1024: (1024, 768), 390: (390, 844)}
PHONE = 390
ONE_THEME = {1920: "light"}  # what a wide window changes is the layout, not the colours
THEMES = ("light", "dark")
API = ("state", "runs", "spend", "verdicts", "media", "prs", "scenes", "live")
# The page asks this once to learn whether the editor is on; off, the answer is 404 by design.
WHOAMI = {"/api/editor/whoami": {"status": 404, "body": {"error": "off", "field": None}}}
FAILING = ("/api/runs", "/api/media", "/api/spend", "/api/scenes")
BROWSERS, TABS = 2, 5
PAGE_FACTS = ("key", "ms", "loaded_ms", "height", "full_cut_at", "timers")
# check -> what it means, the most serious first
CHECKS = {
    "broken": "the page could not be checked",
    "unsettled": "never stopped loading",
    "console": "console error",
    "request": "failed request",
    "sideways": "the page scrolls sideways",
    "nameless": "a control without an accessible name",
    "focus": "keyboard focus cannot be seen",
    "contrast": "text under 4.5:1",
    "mark": "one state in two forms (app.css, over .st-mark)",
    "title": "a section's title without the shared look (.sec-title)",
    "overlap": "words drawn over other words",
    "cut": "text cut off without a title",
    "touch": "touch target under 44 px on the phone",
    "field": "a field under 16 px on the phone (iOS zooms the page in)",
    "inset": "under the notch or the home bar",
    "duplicate-id": "an id used twice",
    "spoken": "a refresh writes into a live region (a screen reader speaks it)",
    "covered": "a control with the focus lies under a bar or outside the window",
    "shift": "a refresh moves the page",
}


# ---- what the pages are fed ----------------------------------------------------------------------
def record(base: str) -> dict[str, dict]:
    """{"/api/<name>": body}: the dashboard's answers now."""
    out = {}
    for name in API:
        with urllib.request.urlopen(f"{base}/api/{name}", timeout=60) as r:
            out[f"/api/{name}"] = json.load(r)
    return out


def empty_answers(tmp: Path) -> dict[str, dict]:
    """What a dashboard with no roots and no state file really answers."""
    with serve([], state=tmp / "no-state.json") as base:
        return record(base)


KO = "아주 긴 이름을 가진 드론 프레임 하중 불확실성 재검토 작업과 그 뒤에 이어지는 설명"
LATIN = "dronev3_h3_recovery_checkpoint_with_a_very_long_unbroken_identifier_20261224T093000Z"
# fields that hold prose, and fields that hold names or paths; ids and urls stay, links use them
PROSE = {"name", "title", "summary", "next", "detail", "note", "said", "headline_text", "label"}
PATHS = {"example", "out_dir", "folder", "worktree", "path", "branch", "head", "command", "gpu"}
STATE_WORDS = {"phase", "status"}  # never touched: the page reads them


def lengthen(body, key: str | None = None):
    """A copy of an answer with every shown name made long."""
    if isinstance(body, dict):
        return {k: lengthen(v, k) for k, v in body.items()}
    if isinstance(body, list):
        return [lengthen(v, key) for v in body]
    if not isinstance(body, str) or not body or key in STATE_WORDS:
        return body
    if key in PROSE:
        return f"{body} {KO}"
    if key == "options":
        return f"{body} ({KO[:24]})"
    if key in PATHS:
        head, dot, ext = body.rpartition(".")
        return f"{head}_{LATIN}.{ext}" if dot and "/" not in ext else f"{body}_{LATIN}"
    return body


LATE_MS = 15000  # longer than a page stands: it is photographed while it waits (views_cdp.mjs)
# a line as each collector writes it for a record it could not read: (endpoint, key, line)
LEFT_OUT = (
    ("runs", "errors", "site/build/local/beam-c/history.json: Expecting value: line 1 column 1"),
    ("runs", "warnings", "site/beam-d/case-00.json: 9 bytes, over the 4 byte read cap; skipped"),
    ("scenes", "warnings", "site/build/drafts/shelf.yaml: YAML을 읽지 못했습니다 (ScannerError)"),
    ("media", "errors", "site/build/local/beam-c/design.png: [Errno 13] Permission denied"),
    ("spend", "errors", "site/build/modal/spend.jsonl:3: Expecting value: line 1 column 1"),
    ("state", "warnings", "decisions_pending[1] dropped: title must be a non-empty string"),
)


def left_out(bodies: dict[str, dict]) -> dict[str, dict]:
    for source, key, line in LEFT_OUT:
        body = bodies[f"/api/{source}"]
        body[key] = [*(body.get(key) or []), line]
    return bodies


def with_status(bodies: dict[str, dict]) -> dict[str, dict]:
    return {**{k: {"status": 200, "body": v} for k, v in bodies.items()}, **WHOAMI}


def scenarios(normal: dict[str, dict], names, tmp: Path) -> dict[str, dict]:
    out = {}
    for name in names:
        bodies, fail = normal, []
        if name == "empty":
            bodies = empty_answers(tmp)
        elif name == "long":
            bodies = lengthen(copy.deepcopy(normal))
        elif name == "failing":
            fail = list(FAILING)
        elif name == "partial":
            bodies, fail = left_out(copy.deepcopy(normal)), ["/api/verdicts"]
        out[name] = {"bodies": with_status(bodies), "fail": fail}
        if name == "partial":
            out[name]["late"] = {"/api/prs": LATE_MS}
    if "failing" in out:  # the 3D view needs its run listed: there the design's files fail
        out["failing-3d"] = {"bodies": with_status(normal), "fail": ["/design.stl", "/scene.json"]}
    return out


def pick_design(runs: list[dict]) -> str | None:
    """The run whose 3D view is shown: one with its conditions, the smallest file."""
    have = [r for r in runs if (r.get("design") or {}).get("url") and not r["design"]["too_large"]]
    have.sort(key=lambda r: (not r.get("scene"), r["design"]["bytes"] or 0))
    return have[0]["id"] if have else None


# ---- the made-up site of --serve and of the tests ------------------------------------------------
def _voxel_stl(cells, h: float) -> bytes:
    """A binary STL of cubes (every face; good enough to look at)."""
    corners = [(x, y, z) for x in (0, 1) for y in (0, 1) for z in (0, 1)]
    quads = ((0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3))
    tris = []
    for c in cells:
        p = [tuple((c[i] + k[i]) * h for i in range(3)) for k in corners]
        tris += [t for a, b, d, e in quads for t in ((p[a], p[b], p[d]), (p[a], p[d], p[e]))]
    out = [b"\0" * 80, struct.pack("<I", len(tris))]
    for t in tris:
        out.append(struct.pack("<12fH", 0, 0, 0, *t[0], *t[1], *t[2], 0))
    return b"".join(out)


def _picture(path: Path, cells) -> None:
    from PIL import Image, ImageDraw

    im = Image.new("RGB", (640, 420), "#ffffff")
    draw = ImageDraw.Draw(im)
    for x, y, z in sorted(cells, key=lambda c: (c[0], -c[1], c[2])):
        u, v = 60 + 20 * x + 6 * y, 330 - 24 * z - 9 * y
        draw.rectangle((u, v, u + 18, v + 22), fill=(43, 74, 203 - 8 * y), outline="#c5cef2")
    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path)


def made_up_site(dst: Path) -> tuple[list[str], Path]:
    """(roots, state file) of a small site: runs that converged, stopped and failed, one design with
    its conditions, pictures, spend, a decision, a scene that waits. Nothing in it is a result."""
    from datetime import UTC, datetime, timedelta

    from tests.dashboard.test_viewer import scene_doc

    fix = ROOT / "tests" / "dashboard" / "fixtures"
    ago = lambda h: (datetime.now(UTC) - timedelta(hours=h)).isoformat(timespec="seconds")  # noqa: E731
    root = dst / "site"

    def put(rel: str, src: str | None = None, text: str | None = None):
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text if text is not None else (fix / src).read_text())

    cells = [(x, y, z) for x in range(24) for y in range(8) for z in range(8)
             if x < 2 or (z in (0, 7) and y in (0, 1, 6, 7))
             or (x % 8 in (z, 7 - z) and y in (1, 6))]  # fmt: skip
    for run, converged in (("beam-a", True), ("beam-b", False)):
        rows = [{"iteration": i, "J": 2.0 / (1 + i)} for i in range(12)]
        result = {"converged": converged, "stopped_by": "rule" if converged else "max_seconds"}
        put(f"build/local/{run}/history.json",
            text=json.dumps({"command": "run", "result": result, "rows": rows}))  # fmt: skip
        put(f"build/local/{run}/scene.json", text=json.dumps(scene_doc()))
        (root / f"build/local/{run}/design.stl").write_bytes(_voxel_stl(cells, 2.5))
        _picture(root / f"build/local/{run}/design.png", cells[:: 1 if converged else 2])
    gpu = "build/modal/t8r5-drone-h6-gpu-20261220T150126Z"
    for rel, src in (("summary.json", "summary_gpu.json"), ("case-00.json", "case_opt_run.json"),
                     ("case-00/run/history.json", "history_rows.json")):  # fmt: skip
        put(f"{gpu}/{rel}", src)
    put("build/modal/t8-slow-20261220T140836Z/summary.json", "summary_cpu.json")
    put("build/modal/t8-slow-20261220T140836Z/case-00.json", "case_pytest.json")
    put("build/modal/spend.jsonl", "spend_a.jsonl")
    put("build/examples/cantilever/q4.json", "q4_pass.json")
    put("docs/ledger.md", "ledger.md")
    scene = (ROOT / "problems" / "scenes" / "cantilever.yaml").read_text()
    put("build/drafts/cantilever.yaml", text=scene)

    doc = json.loads((ROOT / "dashboard" / "state.example.json").read_text())
    doc["updated_at"] = ago(0.4)
    for i, lane in enumerate(doc["lanes"]):
        lane["updated_at"] = ago(0.5 + 1.7 * i)
    doc["decisions_pending"] = [
        {"id": "d-material", "title": "브래킷 재료를 PLA로 둘까요, PETG로 바꿀까요?",
         "detail": "PETG는 열에 강하지만 강성이 낮아 두께가 늘어납니다.",
         "options": ["PLA 유지", "PETG로 변경"], "since": ago(20)}]  # fmt: skip
    state = dst / "state.json"
    state.write_text(json.dumps(doc, ensure_ascii=False))
    return [str(root)], state


# ---- the run -------------------------------------------------------------------------------------
def make_jobs(views, names, sizes, themes, design: str | None) -> list[dict]:
    jobs = []
    for view in views:
        for name in names:
            if view == "3d" and (name == "empty" or design is None):
                continue  # no run, no 3D view
            for size in sizes:
                for theme in themes:
                    if size in ONE_THEME and theme != ONE_THEME[size] and len(themes) > 1:
                        continue
                    width, height = SIZES[size]
                    three = view == "3d"
                    hash_ = f"#3d={quote(design, safe='')}" if three else f"#/{view}"
                    jobs.append({
                        "key": f"{view}-{name}-{size}-{theme}", "view": view, "size": size,
                        "theme": theme, "situation": name,
                        "scenario": "failing-3d" if three and name == "failing" else name,
                        "hash": "" if view == "overview" else hash_,
                        "width": width, "height": height, "scale": 2 if size == PHONE else 1,
                        "phone": size == PHONE, "dark": theme == "dark",
                        # the same controls in the same colours: once per theme, and in the
                        # other situations once for the controls only they have
                        "focus": name == "normal" or theme == "light",
                        "wait": "v3d" if three else None,
                    })  # fmt: skip
    return jobs


def layer_jobs(layers, names, themes, design: str | None) -> list[dict]:
    """LAYERS on the phone, over data that has something to open."""
    jobs = []
    for layer in layers:
        view, act = LAYERS[layer]
        if layer == "cut" and design is None:
            continue
        names_here = [n for n in names if n in ("normal", "long")]
        for j in make_jobs((view,), names_here, (PHONE,), themes, design):
            jobs.append({**j, "key": j["key"].replace(view, layer, 1), "view": layer,
                         "hash": f"#/{view}", "open": act.replace("DESIGN", json.dumps(design)),
                         "wait": "v3d" if layer == "cut" else None})  # fmt: skip
    return jobs


def visit(base: str, jobs: list[dict], feeds: dict, out: Path | None, *, browsers: int = BROWSERS,
          tabs: int = TABS, timeout: float | None = None) -> list[dict]:  # fmt: skip
    """The driver's answer for each job, in the jobs' order. `timeout` is by default what the pages
    need on a busy machine (190 pages took more than 100 s at a load of 60 on 16 cores)."""
    timeout = timeout or max(170.0, 70.0 + 2.5 * len(jobs) / browsers)
    chrome = find_chrome()
    if chrome is None:
        raise RuntimeError("no Chromium found (set TRABEC_CHROMIUM)")
    # the 3D views are the slowest: they go first, spread over the browsers
    queue = sorted(jobs, key=lambda j: j["wait"] is None)
    parts = [p for p in (queue[i::browsers] for i in range(browsers)) if p]

    def one(part: list[dict]) -> list[dict]:
        with tempfile.TemporaryDirectory(prefix="trabec-views-") as tmp:
            plan = Path(tmp) / "plan.json"
            doc = {"base": base, "out": str(out) if out else None, "tabs": tabs}
            plan.write_text(json.dumps({**doc, "scenarios": feeds, "jobs": part}))
            r = run_driver([chrome, str(plan)], timeout=timeout, startup_s=40, driver=DRIVER)
        try:
            answer = json.loads(r.stdout)
        except ValueError:
            answer = {"pages": [], "error": f"no answer (exit {r.returncode}): {r.stderr[-2000:]}"}
        if answer["error"]:
            print(f"dashboard_shots: {answer['error']}", file=sys.stderr)
        seen = {p["key"]: p for p in answer["pages"]}
        lost = {"findings": [], "shots": {}, "ms": 0, "broken": answer["error"] or "no answer"}
        return [{**j, **seen.get(j["key"], lost)} for j in part]

    with ThreadPoolExecutor(len(parts) or 1) as pool:
        pages = [p for part in pool.map(one, parts) for p in part]
    for p in pages:
        if p.get("broken"):
            p["findings"].append({"check": "broken", "element": "", "text": "",
                                  "detail": p["broken"], "value": 0, "count": 1})  # fmt: skip
    order = {j["key"]: i for i, j in enumerate(jobs)}
    return sorted(pages, key=lambda p: order[p["key"]])


def two_forms(pages: list[dict]) -> None:
    """A finding on each page where a state's mark has another form than on most pages of its theme:
    고장 solid here and a tint there reads as two states."""
    forms: dict[tuple[str, str], dict[str, list]] = {}
    for p in pages:
        for word, by in (p.get("marks") or {}).items():
            for form, element in by.items():
                forms.setdefault((p["theme"], word), {}).setdefault(form, []).append((p, element))
    for (_, word), by in forms.items():
        usual = max(by, key=lambda f: len(by[f]))
        for form in by.keys() - {usual}:
            for p, element in by[form]:
                p["findings"].append({"check": "mark", "element": element, "text": word,
                                      "detail": f"{form}, elsewhere {usual}",
                                      "value": 0, "count": 1})  # fmt: skip


def merge(pages: list[dict]) -> list[dict]:
    """One entry per problem and view, with its worst numbers and every page it was seen on."""
    by: dict[tuple, dict] = {}
    for p in pages:
        for f in p["findings"]:
            key = (f["check"], p["view"], f["element"])
            got = by.setdefault(key, {**f, "view": p["view"], "worst": p["key"], "seen_on": []})
            got["seen_on"].append(p["key"])
            got["count"] = max(got["count"], f["count"])
            if f["value"] < got["value"]:
                got.update({k: f[k] for k in ("text", "detail", "value")}, worst=p["key"])
    rank = {c: i for i, c in enumerate(CHECKS)}
    return sorted(by.values(), key=lambda f: (rank[f["check"]], -len(f["seen_on"]), f["value"]))


def lines(findings: list[dict]) -> list[str]:
    out = []
    for f in findings:
        text = f' "{f["text"]}"' if f["text"] else ""
        n = f" (x{f['count']})" if f["count"] > 1 else ""
        out.append(f"{f['check']:<12} {f['view']:<9} {f['element']}{text}: {f['detail']}{n}"
                   f" [{len(f['seen_on'])} pages, worst {f['worst']}]")  # fmt: skip
    return out


# ---- contact sheets ------------------------------------------------------------------------------
CELL = {1920: 640, 1440: 560, 1024: 400, 390: 210}  # picture widths on the sheet
FULL_CROP = 3.0  # a full page is shown down to this many times its width


def sheet(view: str, pages: list[dict], out: Path) -> Path:
    """One picture of a view: a column per size and theme; per situation a row of first screens,
    and for the normal data a row of whole pages under it."""
    from PIL import Image, ImageDraw, ImageFont

    font = ImageFont.load_default(15)
    taken = {(p["size"], p["theme"]) for p in pages}
    cols = [(s, t) for t in THEMES for s in SIZES if (s, t) in taken]
    rows = []
    for name in dict.fromkeys(p["situation"] for p in pages):
        for kind in ("first", "full") if name == "normal" else ("first",):
            cells = {}
            for p in pages:
                if p["situation"] != name or kind not in p["shots"]:
                    continue
                with Image.open(out / p["shots"][kind]) as im:
                    im = im.convert("RGB")
                if kind == "full":
                    im = im.crop((0, 0, im.width, min(im.height, int(im.width * FULL_CROP))))
                w = CELL[p["size"]]
                how = Image.Resampling.BOX if im.width > 2 * w else Image.Resampling.BILINEAR
                cells[p["size"], p["theme"]] = im.resize((w, round(im.height * w / im.width)), how)
            if cells:
                what = "first screen" if kind == "first" else "whole page"
                rows.append((f"{name}, {what}", cells))
    gap, head = 16, 26
    width = gap + sum(CELL[s] + gap for s, _ in cols)
    height = gap + sum(head + max(c.height for c in cells.values()) + gap for _, cells in rows)
    page = Image.new("RGB", (width, height), "#8b9399")
    draw = ImageDraw.Draw(page)
    y = gap
    for label, cells in rows:
        x = gap
        for i, (size, theme) in enumerate(cols):
            text = f"{view}: {label}  |  {size} {theme}" if i == 0 else f"{size} {theme}"
            draw.text((x, y + 4), text, fill="#0b0e10", font=font)
            if (size, theme) in cells:
                page.paste(cells[size, theme], (x, y + head))
            x += CELL[size] + gap
        y += head + max(c.height for c in cells.values()) + gap
    path = out / f"sheet-{view}.png"
    page.save(path, compress_level=1)
    return path


def run(base: str, out: Path | None, views=(*VIEWS, *LAYERS), names=SCENARIOS,
        sizes=tuple(SIZES), themes=THEMES, browsers: int = BROWSERS,
        timeout: float | None = None) -> dict:  # fmt: skip
    """Photograph (when `out` is given) and check; the report as a dict."""
    t0 = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="trabec-views-") as tmp:
        normal = record(base)
        feeds = scenarios(normal, names, Path(tmp))
    design = pick_design(normal["/api/runs"].get("runs") or [])
    jobs = make_jobs([v for v in views if v in VIEWS], names, sizes, themes, design)
    if PHONE in sizes:
        jobs += layer_jobs([v for v in views if v in LAYERS], names, themes, design)
    pages = visit(base, jobs, feeds, out, browsers=browsers, timeout=timeout)
    two_forms(pages)
    findings = merge(pages)
    if out:
        with ThreadPoolExecutor(4) as pool:
            shown = [v for v in views if any(p["view"] == v and p["shots"] for p in pages)]
            list(pool.map(lambda v: sheet(v, [p for p in pages if p["view"] == v], out), shown))
    return {
        "seconds": round(time.perf_counter() - t0, 1),
        "design": design,
        "counts": {c: n for c in CHECKS if (n := sum(f["check"] == c for f in findings))},
        "findings": findings,
        "pages": [{k: p.get(k) for k in PAGE_FACTS} for p in pages],
    }


def names(allowed):
    def parse(text: str) -> tuple[str, ...]:
        got = tuple(x for x in re.split(r"[,\s]+", text) if x)
        if bad := [x for x in got if x not in allowed]:
            raise argparse.ArgumentTypeError(f"{', '.join(bad)}: not one of {', '.join(allowed)}")
        return got

    return parse


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    where = ap.add_mutually_exclusive_group(required=True)
    where.add_argument("--port", type=int, help="a dashboard already running on 127.0.0.1")
    where.add_argument("--serve", action="store_true", help="start one over a made-up site")
    ap.add_argument("--out", type=Path, required=True, help="folder for pictures and report.json")
    for flag, allowed in (("--views", (*VIEWS, *LAYERS)), ("--scenarios", SCENARIOS)):
        known = (*allowed, *MORE_SCENARIOS) if allowed is SCENARIOS else allowed
        ap.add_argument(flag, type=names(known), default=allowed, metavar="A,B",
                        help="of " + ", ".join(known))  # fmt: skip
    args = ap.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=True)
    out = args.out.resolve()
    with contextlib.ExitStack() as stack:
        if args.serve:
            tmp = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="trabec-site-")))
            roots, state = made_up_site(tmp)
            base = stack.enter_context(serve(roots, state))
        else:
            base = f"http://127.0.0.1:{args.port}"
        try:
            report = run(base, out, args.views, args.scenarios)
        except (OSError, RuntimeError) as err:
            print(f"dashboard_shots: {err}", file=sys.stderr)
            return 2
    text = json.dumps(report, ensure_ascii=False, indent=1)
    tmp_file = out / f".report-{os.getpid()}.json"
    tmp_file.write_text(text + "\n")
    tmp_file.replace(out / "report.json")
    print("\n".join(lines(report["findings"])))
    counts = ", ".join(f"{c} {n}" for c, n in report["counts"].items()) or "nothing found"
    print(f"{len(report['pages'])} pages in {report['seconds']} s: {counts}; {out / 'report.json'}")
    return 2 if "broken" in report["counts"] else 1 if report["findings"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
