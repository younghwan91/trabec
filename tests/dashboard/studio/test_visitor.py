"""The studio as someone finds it who has just cloned the repository: the tracked files in a folder
of their own, an empty home, the command from the README and a part of their own.

The clone gets a `.venv` as `uv sync` makes one. Its path names the clone's `src` and the installed
packages of this test's environment, never this checkout, so only the clone's code can run. A small
module in it (WATCH) writes down, for every Python process of the clone, which code it ran and
where it wrote, and refuses every address but this computer's.

The run is confirmed as "Test script", for a scene that exists only in the clone. Skipped as
test_page_browser.py is, and without git."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import sysconfig
from pathlib import Path

import pytest

pytest.importorskip("starlette")
pytest.importorskip("uvicorn")

import trimesh  # noqa: E402

from tests.dashboard.studio import test_page_browser as page  # noqa: E402
from tests.dashboard.studio.page_server import ROOT  # noqa: E402
from tests.dashboard.studio.test_run_browser import NAMED, STATE, STEP  # noqa: E402

pytestmark = [
    *page.pytestmark,
    pytest.mark.skipif(not (ROOT / ".git").exists(), reason="needs a git checkout"),
]

SIZE, H = (40.0, 15.0, 15.0), 2.5
SCENE = """\
schema: trabec.scene/1
name: my hook
physics: [elasticity]
units: {length: mm, force: N, stress: MPa}
geometry:
  source: {kind: box, min_mm: [0.0, 0.0, 0.0], max_mm: [40.0, 15.0, 15.0]}
  h_mm: 2.5
regions:
  wall: {face: -x}
  pad: {box: {min_mm: [0.0, 5.0, 5.0], max_mm: [40.0, 10.0, 10.0]}}
  tip: {face: +x, within: pad}
roles:
  keep_solid: [wall, tip]
supports:
  - {region: wall, fix: [x, y, z]}
loads:
  pull: {region: tip, force_N: [0.0, 0.0, -100.0]}
cases:
  down: {mean: {pull: 1.0}, weight: 1.0}
  swing:
    direction: {load: pull, plane: yz, sigma_deg: 20.0}
    weight: 1.0
objective: {kind: robust_compliance, k: 1.0, normalise: uniform}
constraint: {volume_fraction: 0.4}
material: {E0: 1900.0, nu: 0.35, source: "made up for a test"}
provenance:
  author: agent
  said: null
  photo: null
  assumed: [everything]
"""
CELLS = 16 * 6 * 6  # at most 1,000
# What the engine's libraries leave behind, to be expected by any visitor: matplotlib's list of the
# computer's fonts, and an empty folder that `import torch._dynamo` makes among the temporary files.
IN_HOME = re.compile(r"[.]config(/matplotlib)?|[.]cache(/matplotlib(/fontlist-[^/]*[.]json)?)?")
IN_TEMP = re.compile(r"torchinductor_[^/]*")

# ---- what the clone's processes do ---------------------------------------------------------------

# Installed by a developer or for the tests, not by `uv run --extra studio`.
NOT_THERE = ("anthropic", "cbor2", "cryptography", "httpx2", "jsonschema", "modal", "pytest", "vtk",
             "webauthn")  # fmt: skip
# Each line of the log: [what, ...]. An audit hook sees Python's own calls, not those of a library
# written in C; the folders are compared as well.
WATCH = """
import atexit, json, os, sys

log = os.open({log!r}, os.O_WRONLY | os.O_APPEND | os.O_CREAT)
for name in {not_there!r}:
    sys.modules[name] = None  # an import fails as if it were not installed
WRITES = os.O_WRONLY | os.O_RDWR | os.O_CREAT
# event: the places of (path, dir_fd) in its arguments
PATHS = {{"os.mkdir": [(0, 2)], "os.remove": [(0, 1)], "os.rmdir": [(0, 1)],
         "os.rename": [(0, 2), (1, 3)], "os.link": [(1, 3)], "os.symlink": [(1, 2)],
         "os.truncate": [(0, None)], "os.chmod": [(0, 2)], "os.utime": [(0, 3)]}}


def tell(*what):
    os.write(log, (json.dumps(what) + "\\n").encode())


def wrote(path, dir_fd=-1):
    if isinstance(path, int):
        return
    at = os.getcwd() if dir_fd in (-1, None) else os.readlink(f"/proc/self/fd/{{dir_fd}}")
    tell("wrote", os.path.normpath(os.path.join(at, os.fsdecode(path))))


def hook(event, args):
    if event == "open":
        path, _, flags = args
        if (flags or 0) & WRITES:
            wrote(path)
    elif event in PATHS:
        for path, fd in PATHS[event]:
            wrote(args[path], -1 if fd is None else args[fd])
    elif event in ("socket.connect", "socket.sendto", "socket.getaddrinfo"):
        to = args[0] if event == "socket.getaddrinfo" else args[1]
        host = to[0] if isinstance(to, tuple) else to
        if isinstance(to, tuple) or event == "socket.getaddrinfo":
            if host not in ("127.0.0.1", "localhost", "::1", None):
                tell("asked", str(host))
                raise PermissionError(f"no network in this test: {{host}}")


@atexit.register
def ran():
    with open("/proc/self/cmdline", "rb") as f:
        argv = [os.fsdecode(a) for a in f.read().split(b"\\0")[:-1]]
    code = [m.__file__ for n, m in list(sys.modules.items())
            if n.split(".")[0] in ("trabec", "dashboard") and getattr(m, "__file__", None)]
    tell("ran", argv, code)


sys.addaudithook(hook)
"""


def clone(folder: Path, log: Path) -> Path:
    """The tracked files of this working tree and a `.venv` with the `trabec` command."""
    listed = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, check=True, capture_output=True)
    for name in filter(None, os.fsdecode(listed.stdout).split("\0")):
        if (ROOT / name).exists():  # else deleted and not committed yet
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / name, folder / name, follow_symlinks=False)
    venv = folder / ".venv"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv)], check=True)
    (packages,) = venv.glob("lib/python*/site-packages")
    (packages / "watch.py").write_text(WATCH.format(log=str(log), not_there=NOT_THERE))
    # the .pth files of a folder named here are not read, so this checkout stays off the path
    (packages / "clone.pth").write_text(
        f"{folder / 'src'}\n{sysconfig.get_path('purelib')}\nimport watch\n"
    )
    command = venv / "bin/trabec"
    command.write_text(
        f"#!{venv / 'bin/python'}\nimport sys\nfrom trabec.cli import main\nsys.exit(main())\n"
    )
    command.chmod(0o755)
    return command


def contents(folder: Path) -> dict[str, str]:
    """{path: what it is} of everything in `folder` but Python's own cache."""
    found = {}
    for at, folders, files in os.walk(folder):
        folders[:] = [f for f in folders if f != "__pycache__"]
        for name in (*folders, *files):
            path = Path(at, name)
            if path.is_symlink():
                what = f"-> {path.readlink()}"
            elif path.is_dir():
                what = "folder"
            else:
                what = f"{path.stat().st_mode:o} {hashlib.sha256(path.read_bytes()).hexdigest()}"
            found[path.relative_to(folder).as_posix()] = what
    return found


def processes(home: Path) -> dict[int, str]:
    """{pid: command line} of the live processes whose home is `home`: the studio and whatever it
    started, in whatever session."""
    found, mark = {}, os.fsencode(f"HOME={home}")
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit():
            try:
                if mark in (entry / "environ").read_bytes().split(b"\0"):
                    said = (entry / "cmdline").read_bytes().replace(b"\0", b" ")
                    found[int(entry.name)] = os.fsdecode(said)
            except OSError:  # another user's, or gone
                continue
    return found


# ---- what a visitor reads ------------------------------------------------------------------------

# Every text that is on the page at any moment, and what a screen reader is told. The engine's own
# words (ENGINE) may use its terms and names (keep_solid), but hold no traceback. What is wrong goes
# to the console, which the driver reports.
READ = r"""
const ENGINE = ".detail, .engine, #confirm pre";
const CRASH = /Traceback|File ".*", line \d|Error:/;
const CODES = /\b[a-z]+(_[a-z0-9]+)+\b|\bundefined\b|\bNaN\b|\[object |\{\w+\}/;
const KEYS = KEYLIST;
window.wrong = (text, engine) => CRASH.test(text) || (!engine && (CODES.test(text) || KEYS.some(k => text.includes(k)) || JARGON.test(text)));
window.texts = new Set();
const hear = (text, e) => {
  if (!text?.trim() || !e || e.closest("script, style")) return;
  window.texts.add(text);
  if (wrong(text, !!e.closest(ENGINE))) console.error("not for a visitor: " + text.slice(0, 300));
};
const told = e => { for (const a of ["aria-label", "title", "alt", "placeholder"]) hear(e.getAttribute(a), e); };
const look = node => {
  if (node.nodeType === Node.TEXT_NODE) return hear(node.data, node.parentElement);
  if (node.nodeType !== Node.ELEMENT_NODE) return;
  told(node);
  const walk = document.createTreeWalker(node, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT);
  while (walk.nextNode()) {
    const n = walk.currentNode;
    if (n.nodeType === Node.TEXT_NODE) hear(n.data, n.parentElement); else told(n);
  }
};
new MutationObserver(all => {
  for (const m of all) {
    if (m.type === "childList") m.addedNodes.forEach(look);
    else if (m.type === "characterData") look(m.target);
    else told(m.target);
  }
}).observe(document, { subtree: true, childList: true, characterData: true, attributes: true });
look(document.documentElement);
""".replace("JARGON", page.JARGON)  # noqa: E501


def reading() -> str:
    words = (ROOT / "dashboard/studio/web/words.js").read_text(encoding="utf-8")
    keys = sorted(set(re.findall(r'^  "([\w.+-]+)": "', words, flags=re.M)))
    assert len(keys) > 200
    return READ.replace("KEYLIST", json.dumps(keys))


def walk_through(lang: str) -> list:
    """The whole way, from the first screen to the list of past runs after a reload."""
    en = lang == "en"
    first = [*page.OPEN[0][:1], page.START + reading(), "document.readyState === 'complete'"]
    says = "q('#main').innerText.includes"
    download = "Download STL" if en else "STL 내려받기"
    more = "Date.now() > window.t0 + 15000"
    waits = [[f"wait {i}", "window.t0 = Date.now()",
              f"{STATE} === 'done' || ({STATE} === 'running' && {more})"]
             for i in range(8)]  # fmt: skip
    caught = " && ".join(f"wrong({json.dumps(bad)}, false)" for bad in (
        "cells of h 2 mm", "sigma 30", "a voxel", "Traceback (most recent call last):",
        "draft_not_found", "see form.load"))  # fmt: skip
    named = "q('h1').textContent === 'my hook'"  # the scene's own name, not the file's
    listed = "q('.runs a') && q('.runs a').innerText"
    return [
        first,
        ["the reading finds what it looks for", "",
         f"{caught} && wrong('Traceback', true) && !wrong('keep_solid', true) "
         "&& !wrong('Load pull', false)"],
        ["the first screen", "", "document.querySelectorAll('[data-example]').length === 8"],
        ["the language", f"click:#top [lang={lang}]",
         f"document.documentElement.lang === '{lang}' && "
         f"{says}('{'Your own part' if en else '내 부품'}')"],
        ["the file", page.choose_file("part-3.yaml", SCENE), "ready(1)"],
        ["its conditions", "", f"{named} && q('#stage canvas') && val('loads.pull.size') === '100' "
         f"&& q('.status').textContent.includes('{CELLS}')"],
        ["a load", "put('loads.pull.size', '120')", "ready(2)"],
        ["the window", "click:#review", "q('#confirm')?.dataset.state === 'ready'"],
        ["the engine's summary", "", "q('#confirm pre').textContent.includes('120') "
         "&& q('#confirm pre').textContent.startsWith('scene my hook: ')"],
        ["a name", NAMED, "!q('#confirm .go').disabled"],
        ["confirmed", "click:#confirm .go", f"{STATE} === 'running'"],
        ["it grows", "", f"{STATE} === 'done' || ({STEP} > 0 && q('#stage canvas'))"],
        *waits,
        ["the result", "", f"{STATE} === 'done' && {named} "
         "&& document.querySelectorAll('#compliance tbody tr').length === 2 "
         "&& /MPa/.test(q('#stress').innerText) && q('#limits')"],
        ["the button", "", f"q('#download').innerText === '{download}'"],
        ["the file is saved", "click:#download", "window.__saved === 1"],
        ["back", "click:#run .lead a", "q('.runs a')"],
        ["enough was read", "", "texts.size > 150"],
        ["a reload", "location.reload()", "!window.texts && document.readyState === 'complete'"],
        first,
        ["the past runs", "", f"document.documentElement.lang === '{lang}' && {listed}"
         f".includes('{'Done' if en else '완료'}') && {listed}.includes('my hook')"],
        ["the run again", "click:.runs a", f"{STATE} === 'done' && {named} && q('#download')"],
    ]  # fmt: skip


def walk(base: str, steps: list, saved: Path) -> None:
    job = {"key": "visit", "hash": "", "scenario": "none", "dark": False, "focus": False,
           "wait": None, **page.PC, "steps": steps, "downloads": str(saved)}  # fmt: skip
    (seen,) = page.shots.visit(
        base, [job], {"none": {"bodies": {}}}, None, browsers=1, tabs=1, timeout=300
    )
    # a run has no frame until its first step: the page asks and is told so
    early = "/api/live/frame?", "HTTP 404"
    found = [f for f in seen["findings"] if (f["element"][:16], f["detail"]) != early]
    assert not found, json.dumps(found, indent=1, ensure_ascii=False)
    assert seen["steps"] == len(steps)


# ---- the visit -----------------------------------------------------------------------------------


@pytest.fixture
def visitor(tmp_path, monkeypatch):
    """(the clone, its command, an empty home, the log); no process is left afterwards."""
    monkeypatch.setenv("TRABEC_CHROMIUM", page.CHROME)
    base = tmp_path.resolve()
    folder, home, log = base / "anywhere/trabec", base / "home", base / "watched.jsonl"
    home.mkdir()
    yield folder, clone(folder, log), home, log
    for pid in processes(home):
        os.kill(pid, signal.SIGKILL)


def test_a_visitor_goes_from_the_clone_to_an_stl(visitor, tmp_path):
    folder, command, home, log = visitor
    temp = tmp_path / "temp"
    temp.mkdir()
    env = {
        "HOME": str(home), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8",
        "XDG_CONFIG_HOME": str(home / ".config"), "XDG_CACHE_HOME": str(home / ".cache"),
        "XDG_DATA_HOME": str(home / ".local/share"), "XDG_STATE_HOME": str(home / ".local/state"),
        "XDG_RUNTIME_DIR": str(home / ".run"), "TMPDIR": str(temp),
        "OMP_NUM_THREADS": "1",  # the one setting that is the test's: others work here, too
    }  # fmt: skip
    before = contents(folder)
    elsewhere = tmp_path / "terminal"  # the command finds its clone from anywhere
    elsewhere.mkdir()
    errors = tmp_path / "errors.txt"
    with errors.open("w") as err:
        studio = subprocess.Popen([command, "studio", "--no-browser"], env=env, cwd=elsewhere,
                                  stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=err,
                                  text=True, start_new_session=True)  # fmt: skip
    line = studio.stdout.readline()
    at = re.fullmatch(r"trabec studio: (http://127\.0\.0\.1:\d+)/\n", line)
    assert at, line + errors.read_text()
    assert "Ctrl+C" in studio.stdout.readline()

    for lang in ("en", "ko"):
        saved = tmp_path / f"downloads-{lang}"
        saved.mkdir()
        walk(at[1], walk_through(lang), saved)
        (stl,) = saved.iterdir()
        assert re.fullmatch(r"my-hook-r\w+\.stl", stl.name)
        mesh = trimesh.load_mesh(stl)
        assert mesh.is_watertight and mesh.volume > 0
        # smoothing moves a surface by half a cell at most
        assert all(-H / 2 <= lo and hi <= size + H / 2
                   for lo, hi, size in zip(*mesh.bounds, SIZE, strict=True))  # fmt: skip

    # Ctrl+C goes to the group in the foreground of the terminal
    assert studio.pid in processes(home)
    os.killpg(studio.pid, signal.SIGINT)
    code = studio.wait(60)
    assert processes(home) == {}  # looked at at once: what is still there outlived the studio
    assert (code, studio.stdout.read(), errors.read_text()) == (0, "", "")

    seen = [json.loads(row) for row in log.read_text().splitlines()]
    ran = [(argv, code) for what, *rest in seen if what == "ran" for argv, code in [rest]]
    for part in ("dashboard.studio", "preview", "confirm", "run", "export"):
        assert any(part in argv for argv, _ in ran), part
    assert {f for _, code in ran for f in code if not Path(f).is_relative_to(folder)} == set()
    assert [row for row in seen if row[0] == "asked"] == []

    after = contents(folder)
    changed = {p for p in before.keys() | after.keys() if before.get(p) != after.get(p)}
    assert {p for p in changed if p.split("/")[0] != "build"} == set()
    wrote = {Path(row[1]) for row in seen if row[0] == "wrote"}
    assert any(p.is_relative_to(folder / "build/studio/runs") for p in wrote)
    # the packages are this test environment's: in a real clone their cache lies in its .venv
    packages = [Path(sysconfig.get_path(k)).resolve() for k in ("purelib", "stdlib")]
    outside = {
        str(p) for p in wrote
        if not any(p.is_relative_to(own) for own in (folder, home, temp, "/dev/null"))
        and not ("__pycache__" in p.parts and any(p.resolve().is_relative_to(k) for k in packages))
    }  # fmt: skip
    assert outside == set()
    assert not any(elsewhere.iterdir())
    assert [p for p in contents(home) if not IN_HOME.fullmatch(p)] == []
    assert [p for p in contents(temp) if not IN_TEMP.fullmatch(p)] == []
