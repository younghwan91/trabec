"""Bringing a checkout to a newer release (`dashboard/studio/updates.py`): with real git repositories
in tmp_path, a file for GitHub's answer and a script for uv, which writes down how it was called."""  # noqa: E501

import json
import shutil
import signal
import subprocess
import sys
import time

import pytest

pytest.importorskip("uvicorn")

from dashboard.studio import updates
from dashboard.studio.app import create_app
from dashboard.studio.confirm import Refused
from dashboard.studio.gate import both
from tests.dashboard.client import client_of
from tests.dashboard.studio import test_page_browser as page
from tests.dashboard.studio.test_app import ENGINE, ROOT, Studio
from tests.dashboard.studio.test_main import Process, ask, free_port, until

NOTES = "Hello\n\n```bash\ngit pull\n```\n\n**A new button**\n- See the [guide](https://x.example) `<i>`\n"  # noqa: E501


def git(repo, *args):
    who = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "core.hooksPath=/dev/null"]
    got = subprocess.run(["git", *who, *args], cwd=repo, capture_output=True, text=True)
    assert got.returncode == 0, got.stderr
    return got.stdout.strip()


def release(repo, version):
    (repo / "pyproject.toml").write_text(f'[project]\nname = "trabec"\nversion = "{version}"\n')
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", version)
    git(repo, "tag", f"v{version}")


class World:
    """The official repository with 0.3.0 and 0.4.0, and a clone of it that is at 0.3.0."""

    def __init__(self, tmp_path):
        self.official, self.repo = tmp_path / "official", (tmp_path / "checkout").resolve()
        self.official.mkdir()
        git(self.official, "init", "-qb", "main")
        shutil.copytree(ROOT / "problems/scenes", self.official / "problems/scenes")
        (self.official / ".gitignore").write_text("build/\n*.npz\n")
        (self.official / "README.md").write_text("read me\n")
        (self.official / "locked").mkdir()
        (self.official / "locked/a.txt").write_text("0.3.0")
        release(self.official, "0.3.0")
        git(tmp_path, "clone", "-q", str(self.official), str(self.repo))
        for name in ("added.txt", "added.npz", "locked/a.txt"):
            (self.official / name).write_text("0.4.0")
        git(self.official, "add", "-f", "added.npz")
        release(self.official, "0.4.0")
        self.latest, self.synced = tmp_path / "latest.json", tmp_path / "synced.txt"
        self.says("v0.4.0")
        self.uv = tmp_path / "uv"
        self.uv_ends(0)

    def says(self, tag):
        self.latest.write_text(json.dumps({"tag_name": tag, "body": NOTES}))

    def uv_ends(self, code, first=""):
        self.uv.write_text(f'#!/bin/sh\necho "$@" >> {self.synced}\n{first}\nexit {code}\n')
        self.uv.chmod(0o755)

    def version(self):
        return updates.version_of(self.repo)


@pytest.fixture
def world(tmp_path, monkeypatch):
    w = World(tmp_path)
    monkeypatch.setattr(updates, "REPO", str(w.official))
    monkeypatch.setattr(updates, "LATEST", w.latest.as_uri())
    monkeypatch.setenv("UV", str(w.uv))
    return w


def bring(world, version="0.4.0", torch="2.16.0+cpu", u=None):
    """The update of a page that waits for its end: (what it says went wrong, whether it is done)."""  # noqa: E501
    u, done = u or updates.Updates(world.repo), []
    u.start(version, torch, lambda: False, lambda: done.append(1))
    u._thread.join(60)
    assert u.working is (u.error is None) is bool(done)
    return both(u.error)["en"] if u.error else None


def whole(world, version="0.3.0"):
    """The checkout is exactly at `version`, with nothing left over."""
    assert git(world.repo, "rev-parse", "HEAD") == git(world.official, "rev-parse", f"v{version}")
    assert git(world.repo, "status", "--porcelain") == "" and world.version() == version
    return True


def refused(act, *args):
    with pytest.raises(Refused) as e:
        act(*args)
    return e.value


def test_a_clone_moves_to_the_release_and_keeps_its_results(world):
    kept = world.repo / "build/studio/runs/mine.txt"
    kept.parent.mkdir(parents=True)
    kept.write_text("mine")
    u = updates.Updates(world.repo)
    got = u.check()
    assert (got["current"], got["latest"], got["newer"], got["why"]) == (
        "0.3.0", "0.4.0", True, None)  # fmt: skip
    assert bring(world, u=u) is None
    assert whole(world, "0.4.0") and kept.read_text() == "mine"
    assert git(world.repo, "symbolic-ref", "--short", "HEAD") == "main"
    assert world.synced.read_text() == (
        f"sync --locked --inexact --extra studio --python {sys.executable}\n"
    )


@pytest.mark.parametrize("torch", ["2.16.0+cu130", ""])
def test_a_cuda_build_of_pytorch_stays(world, torch):
    bring(world, torch=torch)
    assert "--no-install-package torch" in world.synced.read_text()


@pytest.mark.parametrize("tag, newer", [("v0.3.0", False), ("v0.2.9", False), ("v0.10.0", True)])
def test_versions_are_compared_as_numbers(world, tag, newer):
    world.says(tag)
    assert updates.Updates(world.repo).check()["newer"] is newer


def test_without_packages_the_version_of_before_is_back(world):
    world.uv_ends(1, "case $* in *--offline*) exit 0;; esac")
    assert "Your version was put back" in bring(world)
    assert whole(world) and "--offline" in world.synced.read_text()


def test_it_says_so_when_the_packages_of_before_are_not_back(world):
    world.uv_ends(1)
    assert "could not be put back" in bring(world)
    assert whole(world)


def test_a_merge_cut_short_leaves_nothing_of_the_new_version(world):
    """One folder cannot be written: git stops with half of the files replaced."""
    locked = world.repo / "locked"
    locked.chmod(0o555)
    try:
        assert "You keep the version you have" in bring(world)
        assert whole(world) and not (world.repo / "added.txt").exists()
    finally:
        locked.chmod(0o755)
    assert bring(world) is None and whole(world, "0.4.0")  # and the next try works


@pytest.mark.parametrize("name", ["added.txt", "added.npz"])
@pytest.mark.parametrize("ends", [0, 1])
def test_a_file_of_ones_own_is_not_written_over(world, name, ends):
    """`*.npz` is ignored: git by itself would replace it without a word."""
    world.uv_ends(ends)
    (world.repo / name).write_text("mine")
    assert name in bring(world)
    assert (world.repo / name).read_text() == "mine" and world.version() == "0.3.0"


def test_a_change_made_meanwhile_is_kept(world):
    """Somebody edits a file while the packages are fetched, and then those fail."""
    world.uv_ends(1, f"[ -e {world.synced}.once ] || echo mine > {world.repo}/README.md; "
                     f"touch {world.synced}.once; case $* in *--offline*) exit 0;; esac")  # fmt: skip  # noqa: E501
    assert "put back" in bring(world)
    assert whole(world) and git(world.repo, "show", "stash@{0}:README.md") == "mine"


def test_the_end_of_the_studio_gives_the_update_up(world):
    world.uv_ends(0, "case $* in *--offline*) exit 0;; esac; exec sleep 60")
    u = updates.Updates(world.repo)
    u.start("0.4.0", "", lambda: False, lambda: pytest.fail("it was given up"))
    until(world.synced.exists)
    began = time.monotonic()
    u.stop()
    assert time.monotonic() - began < 20 and not u._thread.is_alive() and whole(world)


def test_the_environment_is_never_made_anew(tmp_path, monkeypatch):
    """With uv itself, in an environment of another Python than the one the project names."""
    uv = shutil.which("uv")
    if uv is None:
        pytest.fail("the tests are run with uv")
    monkeypatch.setenv("UV", uv)
    monkeypatch.setenv("UV_OFFLINE", "1")
    text = '[project]\nname = "x"\nversion = "0"\nrequires-python = ">=3.8"\ndependencies = []\n'
    (tmp_path / "pyproject.toml").write_text(
        text + "[project.optional-dependencies]\nstudio = []\n"
    )  # noqa: E501
    env = tmp_path / "env"
    for command in (
        ["lock", "--python", sys.executable],
        ["venv", "--no-project", "--python", sys.executable, str(env)],
    ):
        subprocess.run([uv, "-q", *command], cwd=tmp_path, check=True)
    (env / "mine").write_text("mine")
    (tmp_path / ".python-version").write_text("3.99\n")  # not the one of the environment
    monkeypatch.setattr(sys, "prefix", str(env))
    monkeypatch.setattr(sys, "executable", str(env / "bin/python"))
    assert updates.Updates(tmp_path)._sync("", 60)
    assert (env / "mine").exists()


def changed(w):
    (w.repo / "pyproject.toml").write_text("mine")


def another_branch(w):
    git(w.repo, "switch", "-qc", "mine")


def no_git(w):
    shutil.rmtree(w.repo / ".git")


def inside_another(w):
    no_git(w)
    git(w.repo.parent, "init", "-qb", "main")


@pytest.mark.parametrize("make", [changed, another_branch, no_git, inside_another])
def test_a_checkout_of_ones_own_is_left_alone(world, make):
    u = updates.Updates(world.repo)
    make(world)
    was = (world.repo / "pyproject.toml").read_text()
    assert u.check()["why"] is not None
    assert refused(bring, world, "0.4.0", "", u).status == 409
    assert (world.repo / "pyproject.toml").read_text() == was and not world.synced.exists()


def test_own_commits_on_main_are_left_alone(world):
    (world.repo / "mine.txt").write_text("mine")
    git(world.repo, "add", "-A")
    git(world.repo, "commit", "-qm", "mine")
    at = git(world.repo, "rev-parse", "HEAD")
    assert "commits of your own" in bring(world)
    assert git(world.repo, "rev-parse", "HEAD") == at


@pytest.mark.parametrize("version", ["0.3.0", "0.2.0", "main", "--upload-pack=x", "", None, 4])
def test_only_a_newer_version_is_taken(world, version):
    assert refused(bring, world, version).status in (409, 422)
    assert world.version() == "0.3.0" and not world.synced.exists()


@pytest.mark.parametrize("answer", ["", "[]", '{"tag_name": "nightly"}', '{"tag_name": 3}'])
def test_an_answer_that_is_none(world, answer):
    world.latest.write_text(answer)
    assert refused(updates.Updates(world.repo).check).status == 502


def test_not_while_a_run_is_under_way(world):
    with client_of(create_app(world.repo, ENGINE)) as client:
        studio = Studio(world.repo, client)
        assert studio.get("/api/studio").json()["version"] == "0.3.0"
        id = studio.run(steps=[200, 0.05])
        said = studio.post("/api/update", {"version": "0.4.0"}, 409)
        assert "computed" in studio.error(said, None)["en"] and world.version() == "0.3.0"
        studio.post(f"/api/runs/{id}/stop", {})
        studio.until(id, "cancelled")
        assert studio.post("/api/update/check", {})["unfinished"] in (0, 1)
        with studio.client.app.state.updates.using():  # such as the frequencies of a result
            studio.post("/api/update", {"version": "0.4.0"}, 409)
        got = studio.post("/api/update", {"version": "0.4.0"}, 202)
        assert got == {"version": "0.3.0", "working": True, "error": None}
        # nothing starts with an engine that is another one now, nor a second update
        studio.post("/api/update", {"version": "0.4.0"}, 409)
        studio.post(f"/api/runs/{id}/resume", {}, 409)


# the studio as a process of its own, which becomes the new one
START = """
import sys
from dashboard.studio import updates
from dashboard.studio.__main__ import main
from pathlib import Path
repo, *argv = sys.argv[1:]
updates.REPO, updates.LATEST = {official!r}, {latest!r}
raise SystemExit(main(argv, repo=Path(repo), engine={engine!r},
                      again=(sys.executable, "-c", {text}, repo)))
"""


SIGNALS = [(signal.SIGINT, False), (signal.SIGINT, True), (signal.SIGTERM, False),
           (signal.SIGHUP, False)]  # fmt: skip
SLOW_END = """
import asyncio
from dashboard.studio.runner import Runner
close = Runner.close
async def slow(self):
    first = Path(repo) / "ending1"
    (Path(repo) / "ending2" if first.exists() else first).touch()
    await asyncio.sleep(1.5)
    await close(self)
Runner.close = slow
"""


def start(world, *argv, slow_end=False, behind=False):
    text = START.replace("{official!r}", repr(str(world.official)))
    text = text.replace("{latest!r}", repr(world.latest.as_uri()))
    text = text.replace("{engine!r}", repr(ENGINE)).replace("{text}", "open(repo + '.py').read()")
    if slow_end:
        text = text.replace("\nraise SystemExit", SLOW_END + "raise SystemExit")
    (world.repo.parent / "checkout.py").write_text(text)
    # Process runs `before` first; it never gets to its own start
    return Process(world.repo, *argv, before=text, behind=behind)


def test_the_studio_comes_back_as_the_new_version(world):
    port = free_port()
    p = start(world, "--port", str(port), "--no-browser")
    try:
        assert p.port() == port
        first = ask(port, "GET", "/api/studio")[1]
        assert ask(port, "POST", "/api/update", {"version": "0.4.0"})[0] == 202

        def back():
            try:
                now = ask(port, "GET", "/api/studio")[1]
            except OSError:
                return None
            return now if now["version"] == "0.4.0" else None

        assert until(back)["pid"] == first["pid"]  # the same process: the terminal still has it
    finally:
        code, out, err = p.end(2)
    assert "starting again" in out and out.count(f"http://127.0.0.1:{port}/") == 1, out + err
    assert code == 0, err


@pytest.mark.parametrize("ending", ["ending1", "ending2"])  # of the server, then of the studio
@pytest.mark.parametrize("sig, behind", SIGNALS)
def test_who_ends_the_studio_as_it_starts_again_ends_it(world, sig, behind, ending):
    p = start(world, "--port", str(free_port()), "--no-browser", slow_end=True, behind=behind)
    port = p.port()
    ask(port, "POST", "/api/update", {"version": "0.4.0"})
    until((world.repo / ending).exists)
    code, out, err = p.end(sig)
    assert code == 0 and "starting again" not in out, out + err


@pytest.mark.parametrize("sig, behind", SIGNALS)
def test_an_update_that_is_done_as_the_studio_ends_does_not_start_it_again(world, sig, behind):
    world.uv_ends(0, "trap '' TERM; sleep 1")
    p = start(world, "--port", str(free_port()), "--no-browser", behind=behind)
    ask(p.port(), "POST", "/api/update", {"version": "0.4.0"})
    until(world.synced.exists)
    time.sleep(0.2)  # the script has got as far as its trap
    code, out, err = p.end(sig)
    assert code == 0 and "starting again" not in out, out + err
    assert world.version() == "0.4.0"


@pytest.mark.skipif(page.CHROME is None or shutil.which("node") is None, reason="needs Chromium")
def test_the_button_brings_the_new_version(world, monkeypatch):
    monkeypatch.setenv("TRABEC_CHROMIUM", page.CHROME)
    p = start(world, "--port", str(free_port()), "--no-browser")
    try:
        steps = [
            *page.OPEN,
            ["the version", "", "q('#update .ver')?.textContent === '0.3.0'"],
            ["not asked by itself", "", "q('#update').textContent.includes('Updates')"],
            ["asked", "q('#update').click()",
             "q('#updates [role=status]')?.textContent === 'Version 0.4.0 is out. You have 0.3.0.'"],  # noqa: E501
            ["what is new", "", "q('#updates .notes').textContent === 'Hello\\n\\nA new button\\n• See the guide <i>'"],  # noqa: E501
            ["updated", "press('Update')",
             "typeof q === 'undefined' && document.querySelector('#update .ver')?.textContent === '0.4.0'"],  # noqa: E501
        ]  # fmt: skip
        # the page was opened anew, so `q` is gone; while the studio starts again nobody answers
        page.walk(f"http://127.0.0.1:{p.port()}", steps, allow={"net::ERR_CONNECTION_REFUSED"})
    finally:
        p.end(2)
    assert world.version() == "0.4.0"


@pytest.mark.skipif(page.CHROME is None or shutil.which("node") is None, reason="needs Chromium")
def test_the_page_gives_the_commands_for_a_checkout_of_ones_own(world, monkeypatch):
    monkeypatch.setenv("TRABEC_CHROMIUM", page.CHROME)
    another_branch(world)
    with page.serve(world.repo, ENGINE) as base:
        steps = [
            *page.OPEN,
            ["the version", "", "q('#update .ver')?.textContent === '0.3.0'"],
            ["the commands", "q('#update').click()",
             "q('#updates pre')?.textContent.includes('git pull')"],
            ["no button", "",
             "[...q('#updates').querySelectorAll('button')].filter(b => !b.hidden).length === 1"],
        ]  # fmt: skip
        page.walk(base, steps, allow=set())
