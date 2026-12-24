"""Fixture roots for the dashboard tests, assembled from the flat files in fixtures/ (build/ is
git-ignored, so the tree is laid out at test time). Two roots, like two worktrees:

    wt-a: two Modal batches (an opt_run on T4 with history, a pytest run), a local CLI history,
          a passing q4.json, media (incl. excluded and partial files), spend_a.jsonl, a ledger
    wt-b: a Modal CLI batch with history, an incomplete q4.json, spend_b.jsonl (a billed duplicate
          of a wt-a line, a seeded line, a bad line, a negative line)

`lives` adds live folders (trabec.viz.live): a fresh local one and a relayed Modal one in wt-a,
a stale one in wt-b.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import numpy as np
import pytest

from dashboard.files import Guard, Root
from trabec.viz.grid import GridMeta
from trabec.viz.live import LiveWriter

FIX = Path(__file__).parent / "fixtures"
T0 = 1_766_000_000  # a fixed epoch second for mtimes


def _put(dst: Path, src: str | None = None, text: str | None = None, mtime: int | None = None):
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src is not None:
        shutil.copyfile(FIX / src, dst)
    else:
        dst.write_text(text or "")
    if mtime is not None:
        os.utime(dst, (mtime, mtime))
    return dst


@pytest.fixture(autouse=True)
def _a_home_of_its_own(tmp_path_factory, monkeypatch):
    """`~` is an empty folder in every dashboard test: the editor's default state folder
    (`~/.config/trabec-dashboard`: the owner's passkeys and the editor's spend log) is never read
    or written by a test that leaves `editor.passkey_dir` at its default."""
    monkeypatch.setenv("HOME", str(tmp_path_factory.mktemp("home")))


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    a, b = tmp_path / "roots" / "wt-a", tmp_path / "roots" / "wt-b"
    gpu = a / "build/modal/t8r5-drone-h6-gpu-20261220T150126Z"
    _put(gpu / "summary.json", "summary_gpu.json")
    _put(gpu / "case-00.json", "case_opt_run.json")
    _put(gpu / "case-00/run/history.json", "history_rows.json")
    slow = a / "build/modal/t8-slow-20261220T140836Z"
    _put(slow / "summary.json", "summary_cpu.json")
    _put(slow / "case-00.json", "case_pytest.json")
    _put(a / "build/modal/spend.jsonl", "spend_a.jsonl")
    _put(a / "build/local/run1/history.json", "history_cli.json", mtime=T0 + 500)
    _put(a / "build/examples/cantilever/q4.json", "q4_pass.json", mtime=T0 + 100)
    _put(a / "build/examples/design.png", text="png", mtime=T0 + 10)
    _put(a / "build/video/demo.webm", text="webm", mtime=T0 + 30)
    _put(a / "build/video/demo.partial.mp4", text="partial", mtime=T0 + 40)
    _put(a / "build/video/SYNTHETIC_still.png", text="png", mtime=T0 + 20)
    _put(a / "build/.venv/lib/site.png", text="png", mtime=T0 + 99)
    _put(a / "build/pt/test_render0/fig.png", text="png", mtime=T0 + 99)
    _put(a / "build/scratch/q2/still.png", text="png", mtime=T0 + 99)
    _put(a / "build/notes.txt", text="not media")
    _put(a / "docs/ledger.md", "ledger.md", mtime=T0 + 1000)

    cli = b / "build/modal/t10-drone-h6-20261220T140636Z"
    _put(cli / "summary.json", "summary_cpu.json")
    _put(cli / "case-00.json", "case_cli.json")
    _put(cli / "case-00/drone_h6/history.json", "history_cli.json")
    _put(b / "build/modal/spend.jsonl", "spend_b.jsonl")
    _put(b / "build/q/q4.json", "q4_incomplete.json", mtime=T0 + 200)
    _put(b / "build/clip.mp4", text="mp4", mtime=T0 + 50)
    _put(b / "docs/ledger.md", text="# Ledger\n\nModal spend so far: 0.03 USD of 10.00.\n",
         mtime=T0)  # fmt: skip

    _put(tmp_path / "outside" / "secret.png", text="outside")
    _put(tmp_path / "home" / ".modal.toml", text="token_id = 'x'")
    _put(tmp_path / "home" / ".env", text="KEY=x")
    _put(tmp_path / "home" / "other.toml", text="x = 1")
    return tmp_path


LIVE_GRID = GridMeta((4, 3, 2), 2.5, (0.0, 0.0, 0.0))
LIVE_NOW = 1_800_000_000.0  # "now" of the live tests


def write_live(run_dir: Path, steps: int = 2, t: float = LIVE_NOW, scene: bool = True) -> Path:
    """A finished --live folder in `run_dir` (`steps` frames, the files' mtime `t`)."""
    from tests.dashboard.test_viewer import scene_doc

    clock = [t]
    w = LiveWriter(run_dir, "cantilever h 2.5 mm", LIVE_GRID, clock=lambda: clock[0])
    if scene:
        w.scene(scene_doc())
    for i in range(steps):
        row = {"iteration": i, "J": 2.0 - i, "f": 1.0 - i / 2, "beta": 1.0 + i, "change": 0.2,
               "volume": 0.3, "seconds_total": 0.1}  # fmt: skip
        w.step(row, lambda i=i: np.full(LIVE_GRID.shape, 0.25 * (i + 1)))
        clock[0] += 1.0
    w.close(lambda: np.full(LIVE_GRID.shape, 0.25 * steps))
    for p in w.dir.iterdir():
        os.utime(p, (t, t))
    return w.dir


@pytest.fixture
def lives(roots):
    a, b = roots[0].path, roots[1].path
    fresh = write_live(a / "build/local/live-run", t=LIVE_NOW - 5)
    batch = a / "build/modal/x-20261221T000000Z"
    modal = write_live(batch / "case-00/run", t=LIVE_NOW - 30, scene=False)
    stale = write_live(b / "build/old-run", t=LIVE_NOW - 600)
    return {"fresh": fresh, "modal": modal, "stale": stale}


@pytest.fixture
def roots(tree: Path) -> list[Root]:
    return [Root("wt-a", (tree / "roots/wt-a").resolve()),
            Root("wt-b", (tree / "roots/wt-b").resolve())]  # fmt: skip


@pytest.fixture
def guard(tree: Path) -> Guard:
    return Guard(config_path=tree / "home" / "dashboard.toml", home=tree / "home")
