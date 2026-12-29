"""The README's moving pictures of the studio and of the research dashboard, written as GIFs.

    uv run --extra studio python tools/studio_recording.py conditions
    uv run --extra studio python tools/studio_recording.py own
    uv run --extra dashboard python tools/studio_recording.py dashboard
    uv run --extra studio python tools/studio_recording.py keep --runs <checkout>/build/studio/runs --kept <folder>
    uv run --extra studio python tools/studio_recording.py runs --runs <checkout>/build/studio/runs --kept <folder>

`conditions` sets a load of the wall bracket in a scratch checkout, as far as the open window that
confirms. Nobody confirms anything here: every request that could start a run is refused (`Stage`).

`own` makes a box and marks a load on it, as far as its new picture.

`runs` shows runs that are done (studio-run, studio-result and studio-heat): a studio's own, or a
scene of a human author that was run from the command line and laid out like one. It reads them, works on copies in a scratch checkout and changes nothing in `--runs`.
A run keeps only its last four shapes, so its progress can be shown only when `keep` stood by while
it ran: `keep` copies each live frame to `--kept` as the run writes it, until Ctrl+C. A kept frame
counts only when the run's own `steps.jsonl` has the same step with the same numbers and time. The
frames are then given to the page in their order (`Replay`) while the page's clock stands at each
one's own time; the run's end is its real end. Only the waiting is shortened, evenly.

`dashboard` runs a few of the repository's examples from `problems/` in a scratch folder and shows
the dashboard over them alone; the page is refused when it holds a home folder, this computer's or
this user's name or an e-mail address.

The page does not say who confirmed a run. A GIF replaces the one in `--out` (docs/media) only when it lasts 8 to 15 s and has at most 2.5 MB,
and all of them together at most 10 MB. Needs Chromium (see viewer_shot.py), Node 22 and Pillow.
"""  # noqa: E501

from __future__ import annotations

import argparse
import contextlib
import getpass
import json
import math
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [p for p in (str(ROOT), str(ROOT / "tools")) if p not in sys.path]

import dashboard_shots  # noqa: E402
import viewer_shot  # noqa: E402

from dashboard.live import RHO_NAME  # noqa: E402
from dashboard.studio import results  # noqa: E402
from dashboard.studio.runner import RUNS_DIR  # noqa: E402
from tests.dashboard.studio import page_server  # noqa: E402

MEDIA = ROOT / "docs/media"
NAMES = (
    "studio-own",
    "studio-conditions",
    "studio-run",
    "studio-result",
    "studio-heat",
    "dashboard",
)
MB = 1_000_000
MAX_BYTES, MAX_TOTAL = int(2.5 * MB), 10 * MB
FAIR = MAX_TOTAL // 6  # what each may have if all six are as big; fewer colours are tried for it
COLOURS = (255, 192, 128, 96)
SHORTEST_S, LONGEST_S = 8.0, 15.0
TICK_MS = 80  # one picture of a movement
WINDOW = {"width": 640, "height": 680, "scale": 1.25, "phone": False}
BENCH = {"width": 1120, "height": 700, "scale": 1, "phone": False}  # the studio fills a window
ENGINE = (sys.executable, "-m", "trabec.cli")
NO_ENGINE = (sys.executable, "-c", "raise SystemExit('a recording runs no engine')")


class Refused(Exception):
    """Nothing is written, and why."""


# ---- a recording: steps, then pictures, then their times -----------------------------------------
@dataclass(frozen=True)
class Step:
    """`act` and `want` as in views_cdp.mjs; with `hold` (ms) the window is photographed once `want`
    is true, and that picture stands so long."""

    what: str
    act: str = ""
    want: str = "true"
    hold: int | None = None


@dataclass(frozen=True)
class Shot:
    file: Path
    hold: int
    at: tuple[float, float] | None  # the pointer, in pixels of the window; None: not seen yet
    down: bool = False
    clicked: bool = False  # the button went down since the last picture


@dataclass(frozen=True)
class Frame:
    file: Path
    ms: int
    at: tuple[float, float] | None
    pressed: bool = False


def driver_steps(steps: list[Step]) -> list[list[str]]:
    out = []
    for i, s in enumerate(steps):
        out.append([s.what, s.act, s.want])
        if s.hold:
            out.append([f"picture: {s.what}", f"shoot:{i:03d}", s.want])
    return out


def ease(t: float) -> float:
    return t * t * (3 - 2 * t)


def timeline(shots: list[Shot]) -> list[Frame]:
    """The pictures with their times. The pointer walks to where the next picture has it over the
    picture before; a click is seen there before what it does. While the button is held each picture
    has its own place."""
    out: list[Frame] = []
    last: Shot | None = None
    for s in shots:
        if last and last.at and s.at and not s.down:
            away = math.dist(last.at, s.at)
            n = 0 if away < 8 else round(min(900, 260 + 1.4 * away) / TICK_MS)
            for i in range(1, n):
                t = ease(i / n)
                x, y = (a + (b - a) * t for a, b in zip(last.at, s.at, strict=True))
                out.append(Frame(last.file, TICK_MS, (x, y)))
            if s.clicked and not last.down:
                out.append(Frame(last.file, 2 * TICK_MS, s.at, True))
        out.append(Frame(s.file, s.hold, s.at, s.down))
        last = s
    return out


def record(base: str, steps: list[Step], folder: Path, hash: str = "#/",
           window: dict = WINDOW) -> list[Shot]:  # fmt: skip
    """The steps on the page at `base`, in English and in light colours; Refused when one of them
    does not come true or the page reports an error."""
    plan = driver_steps(steps)
    job = {"key": "film", "hash": hash, "scenario": "none", "dark": False, "focus": False,
           "wait": None, **window, "steps": plan}  # fmt: skip
    feeds = {"none": {"bodies": dashboard_shots.WHOAMI}}
    (page,) = dashboard_shots.visit(base, [job], feeds, folder, browsers=1,
                                    tabs=1, timeout=150 + 2.5 * len(plan))  # fmt: skip
    if page["findings"] or page.get("steps") != len(plan):
        raise Refused(f"the page: {json.dumps(page['findings'][:3], ensure_ascii=False)}")
    holds = [s.hold for s in steps if s.hold]
    return [Shot(folder / f["file"], hold, (f["x"], f["y"]) if f["x"] or f["y"] else None,
                 f["down"], f["clicked"])
            for f, hold in zip(page["film"], holds, strict=True)]  # fmt: skip


# ---- the GIF -------------------------------------------------------------------------------------
ARROW = ((0, 0), (0, 17), (4, 13.2), (6.7, 19.4), (9.3, 18.3), (6.6, 12.2), (12, 12))


def with_pointer(im, at: tuple[float, float] | None, pressed: bool, scale: float):
    """`im` with the pointer drawn at `at`, and a ring around it while the button is down."""
    from PIL import Image, ImageDraw

    if at is None:
        return im
    (ink, edge, ring), fine, size = POINTER, 4, 64
    k = scale * fine * 1.25
    mark = Image.new("RGBA", (size * fine, size * fine))
    draw = ImageDraw.Draw(mark)
    mid = size * fine / 2
    if pressed:
        r = 13 * k / 1.25
        draw.ellipse((mid - r, mid - r, mid + r, mid + r), fill=(*ring, 70),
                     outline=ring, width=round(2 * k / 1.25))  # fmt: skip
    points = [(mid + x * k, mid + y * k) for x, y in ARROW]
    draw.line([*points, *points[:2]], fill=edge, width=round(3.2 * k), joint="curve")
    draw.polygon(points, fill=ink)
    mark = mark.resize((size, size), Image.Resampling.LANCZOS)
    out = im.copy()
    out.paste(mark, (round(at[0] * scale) - size // 2, round(at[1] * scale) - size // 2), mark)
    return out


def seconds(frames: list[Frame]) -> float:
    return sum(f.ms for f in frames) / 1000


def check_length(frames: list[Frame]) -> None:
    if not SHORTEST_S <= seconds(frames) <= LONGEST_S:
        raise Refused(f"{seconds(frames):.1f} s; a GIF lasts {SHORTEST_S:g} to {LONGEST_S:g} s")


def check_total(out: Path, name: str, size: int) -> None:
    """Refused when the GIFs of this tool in `out`, with `name` at `size` bytes, are too big."""
    others = [out / f"{n}.gif" for n in NAMES if n != name]
    total = size + sum(p.stat().st_size for p in others if p.is_file())
    if total > MAX_TOTAL:
        raise Refused(f"all GIFs together would have {total / MB:.1f} MB of {MAX_TOTAL / MB:g}")


POINTER = ((17, 24, 29), (255, 255, 255), (43, 74, 203))  # its arrow, its edge, its ring
COMMON, SPARE = 16, 32  # palette entries for the most frequent colours, and for missed flat ones
NEAR = 9
FLAT_PX = 60  # so many pixels of one colour in one picture are a mark or a word, not shading


def palette_of(pictures: list, colours: int):
    """One palette for all pictures (an image in mode P), so that colours do not flicker from one to
    the next. Median cut gives small marks of their own colour to a neighbour (the green "Done"
    came out black) and shifts the grounds, so the most frequent colours and the flat ones that it
    misses most get entries of their own."""
    import numpy as np
    from PIL import Image

    often: Counter = Counter()
    flat: set = set()
    for im in pictures:
        got = im.getcolors(im.width * im.height)
        often.update({c: n for n, c in got})
        flat.update(c for n, c in got if n >= FLAT_PX)
    # by the root of how often a colour is there: else white and grey crowd out all others
    line = b"".join(bytes(c) * math.isqrt(n // len(pictures) + 1) for c, n in often.items())
    cut = Image.frombytes("RGB", (len(line) // 3, 1), line).quantize(
        colours - COMMON - SPARE - len(POINTER),
        method=Image.Quantize.MEDIANCUT,
        dither=Image.Dither.NONE,
    )
    entries = np.array(cut.getpalette(), float).reshape(-1, 3)
    exact = np.array([*(c for c, _ in often.most_common(COMMON)), *POINTER], float)
    # Pillow looks colours up coarsely: a near neighbour would take the place of an exact white
    near = ((entries[:, None] - exact[None]) ** 2).sum(-1).min(axis=1) < NEAR**2
    entries = np.vstack([entries[~near], exact])
    wanted = np.array(sorted(flat) or [(0, 0, 0)], float)
    for _ in range(SPARE):
        off = np.min(((wanted[:, None] - entries[None]) ** 2).sum(-1), axis=1)
        entries = np.vstack([entries, wanted[off.argmax()]])
    out = Image.new("P", (1, 1))
    out.putpalette(entries.round().astype(int).ravel().tolist())
    return out


def encode(frames: list[Frame], path: Path, colours: int, scale: float) -> None:
    from PIL import Image

    opened = {}
    for f in frames:
        if f.file not in opened:
            with Image.open(f.file) as im:
                opened[f.file] = im.convert("RGB")
    palette = palette_of(list(opened.values()), colours)
    drawn = [with_pointer(opened[f.file], f.at, f.pressed, scale)
             .quantize(palette=palette, dither=Image.Dither.NONE) for f in frames]  # fmt: skip
    drawn[0].save(path, save_all=True, append_images=drawn[1:], duration=[f.ms for f in frames],
                  loop=0, optimize=False, disposal=1)  # fmt: skip


def write_gif(name: str, frames: list[Frame], out: Path,
              scale: float = WINDOW["scale"]) -> dict:  # fmt: skip
    """`<out>/<name>.gif` within the limits, with fewer colours when it needs them; else Refused and
    what was there stays."""
    check_length(frames)
    out.mkdir(parents=True, exist_ok=True)
    target = out / f"{name}.gif"
    part = target.with_name(f".{name}.part.gif")
    try:
        for colours in COLOURS:
            encode(frames, part, colours, scale)
            size = part.stat().st_size
            if size <= FAIR:
                break
        if size > MAX_BYTES:
            raise Refused(f"{name}.gif has {size / MB:.1f} MB, more than {MAX_BYTES / MB:g}")
        check_total(out, name, size)
        part.replace(target)
    finally:
        part.unlink(missing_ok=True)
    return {"gif": str(target), "bytes": size, "seconds": round(seconds(frames), 1),
            "frames": len(frames), "colours": colours}  # fmt: skip


# ---- the page's steps ----------------------------------------------------------------------------
# HIST: read by the driver when a step fails
START = """window.HIST = {};
window.q = s => document.querySelector(s);
window.at = place => q(`[data-field="${place}"]`);
window.state = () => q("#conditions")?.dataset.state;
window.run = () => q("#run")?.dataset.state;
window.top_ = e => scrollY + e.getBoundingClientRect().top;"""
OPEN = Step("start", START, "document.readyState === 'complete'")


def slide(what: str, to: str, n: int = 8, hold: int = 500) -> list[Step]:
    """The page scrolls so that `to` (js, a number of pixels from the top) is its first line."""
    out = [Step(what, f"window.y0 = scrollY; window.y1 = Math.max(0, {to})")]
    for i in range(1, n + 1):
        out.append(Step(what, f"scrollTo(0, y0 + (y1 - y0) * {ease(i / n):.4f})",
                        hold=hold if i == n else TICK_MS))  # fmt: skip
    return out


def click(what: str, selector: str, want: str, hold: int, *, pause: int = 300) -> list[Step]:
    """The pointer goes to the middle of `selector` and presses there."""
    spot = f".5 .5 {selector}"
    return [Step(f"to {what}", f"mouse:move {spot}", hold=pause),
            Step(f"press {what}", f"mouse:down {spot}"),
            Step(what, f"mouse:up {spot}", want, hold)]  # fmt: skip


def number_steps(place: str, text: str) -> list[Step]:
    """A number typed over the one in the field `place`, then its preview."""
    field = f'[data-field="{place}"] input'
    out = click(place, field, f"document.activeElement === q('{field}')", 120)
    out.append(Step("over the old one", f"q('{field}').select()", hold=350))
    out += [Step(f"type {c}", f"key:{c}", hold=170) for c in text]
    out.append(Step("typed", "", f"q('{field}').value === '{text}'", 500))
    return out


def conditions_steps() -> list[Step]:
    return [
        OPEN,
        Step("the cards", "", "document.querySelectorAll('[data-example]').length === 8"),
        Step("rest", "mouse:move .5 .8 #main .lead", hold=700),
        *click("the wall bracket", "[data-example=wall_bracket]", "state() === 'ready'", 800),
        *number_steps("loads.lug.size", "250"),
        Step(
            "its picture",
            "",
            "state() === 'ready' && q('.node[aria-current] .sum').textContent === '250 N'",
            900,
        ),
        *number_steps("sigma", "50"),
        Step("its picture", "", "state() === 'ready'", 1200),
        *click("the review", "#review", "q('#confirm')?.dataset.state === 'ready'", 900),
        Step(
            "the loads",
            "const p = q('#confirm pre'), text = p.firstChild, r = document.createRange();"
            "r.setStart(text, text.data.indexOf('\\nloads') + 1); r.collapse(true);"
            "p.scrollTop = 0;"
            "window.y1 = r.getBoundingClientRect().top - p.getBoundingClientRect().top - 30",
        ),
        *(
            Step(
                "the loads",
                f"q('#confirm pre').scrollTop = y1 * {ease(i / 8):.4f}",
                hold=TICK_MS if i < 8 else 1700,
            )
            for i in range(1, 9)
        ),
    ]


def drag(what: str, corner: tuple, end: tuple, want: str, hold: int) -> list[Step]:
    """The pointer goes over the picture from `corner` to `end` (shares of it), its button down."""
    canvas = "#stage canvas"
    spots = [tuple(a + (b - a) * i / 6 for a, b in zip(corner, end, strict=True))
             for i in range(1, 7)]  # fmt: skip
    return [
        Step(f"to {what}", f"mouse:move {corner[0]} {corner[1]} {canvas}", hold=350),
        Step(f"press {what}", f"mouse:down {corner[0]} {corner[1]} {canvas}", hold=200),
        *(Step(what, f"mouse:move {x:.3f} {y:.3f} {canvas}", hold=TICK_MS) for x, y in spots),
        Step(what, f"mouse:up {end[0]} {end[1]} {canvas}", want, hold),
    ]


def own_steps() -> list[Step]:
    ready = "state() === 'ready' && q('#conditions').dataset.rev === '{}'"
    typed = '[data-tag="loads.load2"] input'
    return [
        OPEN,
        Step("the ways to begin", "", "q('#new-box')"),
        *slide(
            "a part of one's own", "document.documentElement.scrollHeight - innerHeight", 1, 500
        ),
        *click("its length", "#box-x", "document.activeElement === q('#box-x')", 120),
        Step("over the old one", "q('#box-x').select()", hold=250),
        *(Step(f"type {c}", f"key:{c}", hold=150) for c in "120"),
        *click("the box", "#new-box", "state() === 'ready'", 900),
        *click("a force", "[data-tool=force]", "!q('.hint').hidden", 350),
        *drag("its place", (0.44, 0.4), (0.48, 0.42), ready.format(2), 700),
        *click("its size", typed, f"document.activeElement === q('{typed}')", 100),
        Step("over the old one", f"q('{typed}').select()", hold=200),
        *(Step(f"type {c}", f"key:{c}", hold=150) for c in "250"),
        Step("its picture", "", ready.format(3), 700),
        *click("a hole", "[data-tool=empty]", "!q('.hint').hidden", 350),
        *drag("where it goes", (0.4, 0.62), (0.44, 0.66), ready.format(4), 2300),
    ]


# ---- runs that a person confirmed ----------------------------------------------------------------
LIVE = Path(results.RUN_DIR) / "live"
FEWEST = 12  # frames that show a progress
KEEP_EVERY_S = 0.1  # a density file stays for at least a second (trabec/viz/live.py)
ROW = ("step", "J", "f", "beta", "change", "volume", "seconds", "t_wall")  # of steps.jsonl


def finished(folder: Path) -> dict:
    """The record of a run that is done and whose result the studio would show; else Refused."""
    record = results.load_dict(folder / results.RECORD)
    if record.get("state") != "done":
        raise Refused(f"{folder.name} is {record.get('state') or 'no run'}, not done")
    if not results.read(folder)["is_result"]:
        raise Refused(f"{folder.name} says it is done, but holds no accepted result")
    if not isinstance(record.get("export"), dict):
        raise Refused(f"{folder.name}: its STL is not made yet; start its studio once more")
    return record


def copy_run(folder: Path, repo: Path) -> Path:
    """A copy of the run `folder` in the scratch checkout `repo`; the original is only read."""
    finished(folder)
    to = repo / RUNS_DIR / folder.name
    if to.resolve().is_relative_to(folder.resolve().parent):
        raise Refused(f"{repo} is no scratch checkout: its runs are the originals")
    shutil.copytree(folder, to, ignore=shutil.ignore_patterns("session.pt", "*.tmp"))
    return to


def physics_of(folder: Path) -> str | None:
    import yaml

    try:
        return yaml.safe_load((folder / "scene.yaml").read_text(encoding="utf-8"))["physics"][0]
    except (OSError, LookupError, TypeError, yaml.YAMLError):
        return None


def newest(runs: Path, physics: str) -> Path:
    """The last run with this physics that is done; Refused when there is none."""
    found = []
    for path in runs.glob(f"*/{results.RECORD}"):
        with contextlib.suppress(Refused):
            record = finished(path.parent)
            if physics_of(path.parent) == physics:
                found.append((record["created_at"], path.parent))
    if not found:
        raise Refused(f"{runs} has no {physics} run that is done")
    return max(found)[1]


def keep(runs: Path, kept: Path) -> int:
    """Copies the frame that each run in `runs` shows now to `<kept>/<run>/`, once: how many were
    new. What is gone or half there is left for the next look."""
    new = 0
    for frame in runs.glob(f"*/{LIVE}/frame.json"):
        try:
            text = frame.read_bytes()
            doc = json.loads(text)
            step, rho = int(doc["step"]), str(doc["rho"]["file"])
            to = kept / frame.parents[2].name
            mine = to / f"frame-{step:06d}.json"
            if not RHO_NAME.match(rho) or (mine.is_file() and mine.read_bytes() == text):
                continue
            cells = (frame.parent / rho).read_bytes()
        except (OSError, ValueError, LookupError, TypeError):
            continue
        to.mkdir(parents=True, exist_ok=True)
        (to / rho).write_bytes(cells)
        mine.write_bytes(text)
        new += 1
    return new


@dataclass(frozen=True)
class Moment:
    """A live frame of a run: its row, its files, and the rows of steps.jsonl up to it."""

    doc: dict
    rho: Path
    rows: str

    @property
    def at(self) -> float:
        return self.doc["t_wall"]


def moments(run: Path, kept: Path) -> list[Moment]:
    """The kept frames that are this run's own, in order, from its first step to its last."""
    record = finished(run)
    if record.get("resume"):
        raise Refused(f"{run.name} was continued: its first part has left no steps")
    lines = (run / LIVE / "steps.jsonl").read_text(encoding="utf-8").splitlines(keepends=True)
    rows = [json.loads(line) for line in lines]
    index = {row["step"]: i for i, row in enumerate(rows)}
    out = []
    for path in sorted((kept / run.name).glob("frame-*.json")):
        doc = json.loads(path.read_text(encoding="utf-8"))
        i, rho = index.get(doc["step"]), path.with_name(doc["rho"]["file"])
        if i is None or not rho.is_file() or any(doc.get(k) != rows[i].get(k) for k in ROW):
            continue  # of an earlier start of the same run
        out.append(Moment(doc, rho, "".join(lines[: i + 1])))
    whole = out and (out[0].doc["step"], out[-1].doc["step"]) == (rows[0]["step"], rows[-1]["step"])
    if len(out) < FEWEST or not whole:
        raise Refused(f"{run.name}: {len(out)} of its frames were kept, not its progress from the "
                      "first step to the last. A finished run has only its last shapes: start "
                      "`keep` before the run")  # fmt: skip
    return out


def pick(times: list[float], n: int) -> list[tuple[int, int]]:
    """[(which, for how many of the n pictures)]: `n` looks at even times from the first to the
    last, each at the newest there was. So the time is shortened evenly, and a pause stays one."""
    out: list[tuple[int, int]] = []
    for k in range(n):
        t = times[0] + (times[-1] - times[0]) * k / (n - 1)
        i = max(j for j, at in enumerate(times) if at <= t + 1e-9)
        if out and out[-1][0] == i:
            out[-1] = (i, out[-1][1] + 1)
        else:
            out.append((i, 1))
    return out


class Replay:
    """The copy of a finished run, taken back to its moments: its live files are those of one
    moment, and its state is "running" until `end`."""

    def __init__(self, runner, run: Path, moments: list[Moment]):
        self.runner, self.run, self.moments = runner, run, moments
        self.last: dict | None = None  # the record of the run's end

    def show(self, i: int) -> None:
        now, live = self.moments[i], self.run / LIVE
        shutil.copyfile(now.rho, live / now.rho.name)
        for name, text in (("steps.jsonl", now.rows), ("frame.json", json.dumps(now.doc))):
            part = live / f".{name}.tmp"
            part.write_text(text, encoding="utf-8")
            os.replace(part, live / name)
        with self.runner._cond:
            record = self.runner._runs[self.run.name]
            if self.last is None:
                self.last = dict(record)
            record.update(state="running", ended_at=None)

    def end(self) -> None:
        with self.runner._cond:
            self.runner._runs[self.run.name].update(self.last)


class Stage:
    """The studio for a recording: it refuses whatever could start, continue or stop a run, so none
    is ever confirmed here, and takes `replay` to a moment on a POST to /recording/<i> or /end."""

    def __init__(self, app, replay: Replay | None = None):
        self.app, self.replay = app, replay

    async def __call__(self, scope, receive, send):
        from starlette.responses import Response

        if scope["type"] == "http" and scope["method"] not in ("GET", "HEAD"):
            path = scope["path"]
            if self.replay and (m := re.fullmatch(r"/recording/(\d+|end)", path)):
                self.replay.end() if m[1] == "end" else self.replay.show(int(m[1]))
                return await Response(status_code=204)(scope, receive, send)
            if path.rstrip("/") == "/api/runs" or path.startswith("/api/runs/"):
                return await Response(status_code=403)(scope, receive, send)
        return await self.app(scope, receive, send)


@contextlib.contextmanager
def studio_of(run: Path, work: Path, kept: Path | None = None):
    """(address, the moments of its progress or []) of a studio over a copy of `run`."""
    repo = page_server.checkout(work)
    seen = moments(run, kept) if kept else []
    copy = copy_run(run, repo)

    def around(app):
        return Stage(app, Replay(app.state.runner, copy, seen) if seen else None)

    with page_server.serve(repo, NO_ENGINE, around=around) as base:
        yield base, seen


PICTURES = 72  # looks at a run
# What stands above it names who confirmed the run. The page is made longer at its end, so that it
# can always be scrolled so far.


def run_steps(id: str, seen: list[Moment], n: int = PICTURES) -> list[Step]:
    """A run from its first frame to its end. The page's clock stands at the time of the frame, so
    the time and the pace that it shows are the run's own."""
    step = "q('[data-fact=step]').textContent"
    out = [
        OPEN,
        Step("the clock and the requests",
             "window.now_ = 0; Date.now = () => window.now_; window.flying = 0;"
             "const real = window.fetch; window.fetch = async (...a) => { flying++;"
             " try { return await real(...a); } finally { flying--; } };"
             "window.take = (i, at) => { now_ = at;"
             " fetch('/recording/' + i, { method: 'POST' }); }"),
    ]  # fmt: skip
    looks = pick([m.at for m in seen], n)
    for k, (i, times) in enumerate(looks):
        m, last = seen[i], k == len(looks) - 1
        shown = f"/^{m.doc['step']} /.test({step})" if not m.doc["final"] else (
            f"{step}.startsWith('All steps done')")  # fmt: skip
        take = f"take({i}, {1000 * m.at!r})"
        if k == 0:
            out += [Step("the first moment", take, "!flying"),
                    Step("the run", f"location.hash = '#/run/{id}'", "run() === 'running'"),
                    Step("the first shape", "", f"{shown} && q('#stage canvas')"),
]  # fmt: skip
            take = ""
        hold = 900 if k == 0 else 1000 if last else TICK_MS * times + 40 * times
        out.append(Step(f"step {m.doc['step']}", take, f"{shown} && !flying", hold))
    return out + [
        Step("the end", "take('end', now_)", f"{RESULT} && !flying"),
        Step("the result", "", f"{RESULT}", 2400),
    ]


# the 3D view may come after the numbers on a busy computer
RESULT = ("run() === 'done' && q('#download') && q('#stage canvas')"
          " && q('#run .strip').hidden")  # fmt: skip


def turn(stage: str = "#stage canvas", left: float = 0.12, right: float = 0.5,
         n: int = 36) -> list[Step]:  # fmt: skip
    """The shape turned with the pointer, from `left` to `right` of the picture's width; in the
    studio that is once around and clear of the legend."""
    out = [Step("to the shape", f"mouse:move {left} .55 {stage}", hold=200),
           Step("hold it", f"mouse:down {left} .55 {stage}", hold=100)]  # fmt: skip
    for i in range(1, n + 1):
        x = left + (right - left) * ease(i / n)
        out.append(Step("turn it", f"mouse:move {x:.4f} .55 {stage}", hold=TICK_MS))
    return [*out, Step("let go", f"mouse:up {right} .55 {stage}", hold=500)]


def result_steps(id: str, swings: bool = False) -> list[Step]:
    """The result turned and its numbers; with `swings` (`trabec modes` was run in its folder) the
    part in its first mode, too. The driver asks for no motion, which the page is told to forget."""
    state = "q('#run .state')"

    def down(what: str, to: str, hold: int) -> list[Step]:
        return [
            Step(what, f"window.y0 = {state}.scrollTop; window.y1 = {to}"),
            *(Step(what, f"{state}.scrollTop = y0 + (y1 - y0) * {ease(i / 8):.4f}",
                   hold=hold if i == 8 else TICK_MS) for i in range(1, 9)),
        ]  # fmt: skip

    mode = '[data-mode="0"]'
    pressed = f"q('{mode}')?.ariaPressed === 'true'"
    moving = [
        *down("the vibrations", "q('#vibration').offsetTop - 8", 1200),
        *click("the first mode", mode, pressed, 100),
        *(Step("it swings", "", pressed, TICK_MS) for _ in range(34)),
    ]
    return [
        OPEN,
        Step("motion", "const real = matchMedia; window.matchMedia = q => /motion/.test(q)"
             " ? { matches: false, addEventListener() {} } : real(q)"),
        Step("the run", f"location.hash = '#/run/{id}'", RESULT),
        Step("rest", "mouse:move .5 .85 #stage canvas", hold=500),
        *turn(left=0.3, right=0.62, n=28 if swings else 36),
        *(moving if swings else down("the numbers", "420", 2000)),
        Step("back up", f"{state}.scrollTop = 0", hold=200),
        Step("the button", "mouse:move .5 .5 #download", hold=1500),
    ]  # fmt: skip


# ---- the research dashboard ----------------------------------------------------------------------
EXAMPLES = {"cantilever": 2.5, "wall_bracket": 4, "heat_sink": 2, "heated_bracket": 3,
            "bridge_deck": 5}  # problems/<name>.yaml: its cell size, mm  # fmt: skip


def examples_run(site: Path) -> None:
    """The EXAMPLES, run by the engine in the folder `site`; one that is there is kept."""
    if not (site / "problems").is_dir():
        shutil.copytree(
            ROOT / "problems", site / "problems", ignore=shutil.ignore_patterns("scenes")
        )  # they would wait for a person
    for name, h in EXAMPLES.items():
        out = Path("build/examples") / name
        if (site / out / "final.json").is_file():
            continue
        print(f"studio_recording: running {name}", file=sys.stderr)
        got = subprocess.run([*ENGINE, "p0", "run", f"problems/{name}.yaml", "--out", str(out),
                              "--h", str(h), "--threads", "3"], cwd=site, capture_output=True,
                             text=True)  # fmt: skip
        if got.returncode:
            raise Refused(f"{name} did not run: {got.stderr[-400:]}")


def private() -> str:
    """A regular expression (js and Python) for what no public picture may show."""
    own = {getpass.getuser(), socket.gethostname(), Path.home().name}
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        for key in ("user.name", "user.email"):
            got = subprocess.run(["git", "config", key], cwd=ROOT, capture_output=True, text=True)
            own.add(got.stdout.strip())
    words = "|".join(re.escape(w).replace("/", "\\/") for w in sorted(own) if len(w) > 2)
    return rf"\/home\/|\/Users\/|\/tmp\/|[\w.+-]+@[\w-]+\.\w|{words}"


SHOWN = list(EXAMPLES)[-1]  # the newest stands first


def dashboard_steps() -> list[Step]:
    find = "document.querySelector('{}')".format
    clean = f"!/{private()}/i.test(document.body.innerText)"
    row = f'#runs [data-f="trabec/build/examples/{SHOWN}/history.json|open"]'
    rows = f"document.querySelectorAll('#runs tr.runs-row').length === {len(EXAMPLES)}"
    three = f"{find('#v3d')}.open && {find('#v3d')}.dataset.state === 'ready'"
    return [
        Step("the list", "", f"{rows} && {clean}"),
        Step("rest", "mouse:move .5 .95 #view-title", hold=1500),
        *click("the run", row, f"{find('#drawer')}.open && {clean}", 2600),
        *click("its shape", "#drawer .acts button", f"{three} && {clean}", 900),
        *turn("#v3d-stage canvas", 0.3, 0.7, 32),
    ]


# ---- main ----------------------------------------------------------------------------------------
def conditions(out: Path, work: Path) -> dict:
    repo = page_server.checkout(work)
    with page_server.serve(repo, ENGINE, around=Stage) as base:
        shots = record(base, conditions_steps(), work, window=BENCH)
    return write_gif("studio-conditions", timeline(shots), out, BENCH["scale"])


def own(out: Path, work: Path) -> dict:
    repo = page_server.checkout(work)
    with page_server.serve(repo, ENGINE, around=Stage) as base:
        shots = record(base, own_steps(), work, window=BENCH)
    return write_gif("studio-own", timeline(shots), out, BENCH["scale"])


def dashboard(out: Path, work: Path) -> dict:
    site = work / "trabec"
    examples_run(site)
    # no state file: the author's own plans are not shown
    with viewer_shot.serve([str(site)], state=work / "no-state.json") as base:
        shots = record(base, dashboard_steps(), work, "#/runs")
    return write_gif("dashboard", timeline(shots), out)


def of_run(name: str, run: Path, kept: Path | None, out: Path, work: Path) -> dict:
    """The GIF `name` of a run: with `kept` its progress, else its result."""
    with studio_of(run, work, kept) as (base, seen):
        swings = (run / results.RUN_DIR / "modes.bin").is_file()
        steps = run_steps(run.name, seen) if kept else result_steps(run.name, swings)
        shots = record(base, steps, work, window=BENCH)
    facts = write_gif(name, timeline(shots), out, BENCH["scale"])
    if seen:
        facts["run_seconds_shown"] = round(seen[-1].at - seen[0].at, 1)
    return {**facts, "run": run.name}


def of_runs(args) -> list[tuple[str, Path, Path | None]]:
    """[(name of the GIF, its run, where the frames are or None)]; Refused before any is made."""
    elastic = args.runs / args.run if args.run else newest(args.runs, "elasticity")
    heat = args.runs / args.heat if args.heat else newest(args.runs, "conduction")
    todo = [("studio-run", elastic, args.kept), ("studio-result", elastic, None),
            ("studio-heat", heat, None if args.heat_result else args.kept)]  # fmt: skip
    for _, run, kept in todo:
        moments(run, kept) if kept else finished(run)
    return todo


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    to = argparse.ArgumentParser(add_help=False)
    to.add_argument("--out", type=Path, default=MEDIA, help="folder of the GIFs (docs/media)")
    of = argparse.ArgumentParser(add_help=False)
    of.add_argument("--runs", type=Path, required=True, help="a studio's build/studio/runs; read")
    of.add_argument("--kept", type=Path, required=True, help="the frames that `keep` copied")
    sub = ap.add_subparsers(dest="what", required=True)
    sub.add_parser("conditions", parents=[to], help="studio-conditions.gif")
    sub.add_parser("own", parents=[to], help="studio-own.gif")
    sub.add_parser("dashboard", parents=[to], help="dashboard.gif")
    sub.add_parser("keep", parents=[of], help="copy the live frames of runs until Ctrl+C")
    runs = sub.add_parser("runs", parents=[to, of], help="studio-run, -result and -heat.gif")
    runs.add_argument("--run", help="id of the elastic run (default: the newest that is done)")
    runs.add_argument("--heat", help="id of the heat run (default: the newest that is done)")
    runs.add_argument("--heat-result", action="store_true", help="its result, not its progress")
    args = ap.parse_args(argv)
    if args.what == "keep":
        if args.kept.resolve().is_relative_to(args.runs.resolve()):
            ap.error("--kept lies in --runs, which stays as it is")
        print(f"studio_recording: keeping the frames of {args.runs}; Ctrl+C ends it", flush=True)
        n = 0
        with contextlib.suppress(KeyboardInterrupt):
            while True:
                n += keep(args.runs, args.kept)
                time.sleep(KEEP_EVERY_S)
        print(f"studio_recording: {n} frames in {args.kept}")
        return 0
    try:
        todo = of_runs(args) if args.what == "runs" else [(args.what, None, None)]
        for name, run, kept in todo:
            with tempfile.TemporaryDirectory(prefix="trabec-recording-") as tmp:
                work = Path(tmp).resolve()
                if run is None:
                    scenes = {"conditions": conditions, "own": own, "dashboard": dashboard}
                    made = scenes[name](args.out, work)
                else:
                    made = of_run(name, run, kept, args.out, work)
            print(json.dumps(made))
    except (Refused, OSError, subprocess.SubprocessError) as err:
        print(f"studio_recording: {err}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
