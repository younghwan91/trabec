"""Confirming a studio run (`dashboard/studio/confirm.py`) on drafts of scenes copied into
tmp_path. A stand-in engine prints what `trabec scene confirm` does; one test runs the real one."""

from __future__ import annotations

import asyncio
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from shutil import copytree

import pytest
import yaml

from dashboard.editor.drafts import DraftStore, NotFound
from dashboard.editor.form import FormError
from dashboard.editor.preview import Previewer, file_sha256
from dashboard.editor.words import EN, KO, Said, render, say
from dashboard.studio import confirm as cf
from dashboard.studio.confirm import Confirmer, Refused
from trabec.problem import scene_confirm as sc
from trabec.problem.scene import read_yaml

REPO = Path(__file__).resolve().parents[3]
HANGUL = re.compile(r"[ㄱ-ㆎ가-힣]")
REAL = (sys.executable, "-m", "trabec.cli")
RUN = {"h_mm": 2.5, "max_iter": 80}
BOUNDS = [[0.0, 0.0, 0.0], [60.0, 20.0, 20.0]]
NEVER = "0" * 64

# prints as `trabec scene confirm` does; `mode` says how it goes wrong
FAKE = f"""
import json, subprocess, sys, time
from pathlib import Path
mode, args = sys.argv[1], sys.argv[2:]
Path(args[-1]).mkdir(parents=True, exist_ok=True)
(Path(args[-1]) / "scene.json").write_text("{{}}")
if mode == "hangs":
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    Path("pids.json").write_text(json.dumps([child.pid]))
    time.sleep(60)
sys.path.insert(0, {str(REPO)!r})
import yaml
from dashboard.files import Guard
from dashboard.scenes import conditions_digest
path = Path(args[2])
scene = yaml.safe_load(path.read_text())
Path("seen.json").write_text(json.dumps([args, scene["geometry"]["h_mm"]]))
if mode == "fails":
    sys.exit(2)
digest = conditions_digest(scene, path.parent, Path.cwd(), Guard())
if mode == "other":
    digest = "sha256:{NEVER}"
print(f"scene x ({{path}}): elasticity\\nloads:\\n  tip: force")
print(f"digest of these conditions: {{digest}}")
print(f"scene.json for the viewer: {{args[-1]}}/scene.json (written)")
print("not confirmed. If these conditions are right: uv run trabec scene confirm x --yes")
"""


class Clock:
    t = 1_800_000_000.0

    def __call__(self) -> float:
        return self.t


def stand_in(run: dict, bounds_mm: list, own_h: float, max_cells: int = 200_000) -> dict:
    """`dashboard.studio.scenes.check_run` as far as these tests need it."""
    if not 0 < run["h_mm"] <= own_h:
        raise FormError("h_mm", say("not_a_number"))
    return {"h_mm": float(run["h_mm"]), "max_iter": run["max_iter"]}


class Ctx:
    def __init__(self, tmp_path: Path):
        self.repo = (tmp_path / "checkout").resolve()
        copytree(REPO / "problems/scenes", self.repo / "problems/scenes")
        self.script = tmp_path / "engine.py"
        self.script.write_text(FAKE)
        self.clock = Clock()
        self.drafts = DraftStore(self.repo, drafts=Path("build/studio/drafts"))
        self.previewer = Previewer(self.repo, previews=Path("build/studio/previews"))
        d = self.drafts.create("cantilever", "local")
        self.draft, self.form = d["id"], d["form"]
        self.path = self.drafts.revision_path(self.draft, 1)
        self.runs = self.repo / "build/studio/runs"
        self.runs.mkdir(parents=True)
        self.confirmer = self.with_engine("works")
        self.preview()

    def with_engine(self, mode: str, check_run=stand_in) -> Confirmer:
        engine = (sys.executable, str(self.script), mode)
        return Confirmer(self.repo, self.drafts, self.previewer, engine, now=self.clock,
                         check_run=check_run)  # fmt: skip

    def preview(self, h: float = 2.5, **doc) -> None:
        doc = {"ok": True, "grid": {"bounds_mm": BOUNDS}, **doc}
        self.previewer._write_cache(f"{file_sha256(self.path)}-h{h:g}", doc)

    def ask(self, confirmer: Confirmer | None = None, rev: int = 1, **run) -> dict:
        return asyncio.run((confirmer or self.confirmer).ask(self.draft, rev, {**RUN, **run}))

    def left(self) -> list[Path]:
        """What the summaries left behind."""
        return list((self.repo / cf.SUMMARIES).glob("*"))

    def folder(self, name: str = "r1") -> Path:
        d = self.runs / name
        d.mkdir()
        return d

    def rewrite(self, old: str, new: str) -> None:
        text = self.path.read_text()
        assert old in text
        self.path.chmod(0o644)
        self.path.write_text(text.replace(old, new))


@pytest.fixture
def ctx(tmp_path) -> Ctx:
    return Ctx(tmp_path)


def refused(call, status: int, code: str) -> Refused:
    """The Refused of `call`, whose message is said in both languages."""
    with pytest.raises(Refused) as e:
        call()
    said = e.value.message
    assert (e.value.status, said.code) == (status, code)
    assert render(said, "ko") == said and HANGUL.search(said)
    en = render(said, "en")
    assert en and not HANGUL.search(en)
    return e.value


# asking


def test_ask_gives_what_the_engine_prints_and_the_checked_run(ctx):
    got = ctx.ask()
    assert got.keys() == {"token", "summary", "digest", "run", "expires"}
    assert got["digest"] == sc.conditions_digest(read_yaml(ctx.path), ctx.path.parent)
    assert got["run"] == RUN and got["expires"] == ctx.clock.t + 600
    assert "tip: force" in got["summary"] and got["summary"].endswith(got["digest"])
    assert "--yes" not in got["summary"]  # nothing sends the reader to a terminal


def test_the_engine_reads_a_temporary_copy_at_the_runs_h(ctx):
    before = ctx.path.read_bytes()
    ctx.preview(1.25)
    got = ctx.ask(h_mm=1.25)
    args, h = yaml.safe_load((ctx.repo / "seen.json").read_text())
    copy = Path(args[2])
    assert args == ["scene", "confirm", str(copy), "--by", "studio", "--out", str(copy.parent)]
    assert copy.parent.parent == cf.SUMMARIES and h == 1.25
    assert got["summary"].splitlines()[0] == "scene x: elasticity"
    assert copy.parent.name not in got["summary"] and "build/" not in got["summary"]
    assert ctx.left() == [] and ctx.path.read_bytes() == before
    folder = ctx.folder()
    ctx.confirmer.accept(got["token"], "Ann", folder)  # the token is of the revision itself
    assert (folder / "scene.yaml").read_bytes().startswith(before)


def test_the_run_is_checked_with_the_previews_bounds_and_the_first_revisions_h(ctx):
    ctx.form["constraint"] = {"volume_fraction": 0.31}
    rev = ctx.drafts.add_revision(ctx.draft, 1, ctx.form)["rev"]
    ctx.path = ctx.drafts.revision_path(ctx.draft, rev)
    ctx.preview()
    calls = []

    def check(run, bounds, own_h, max_cells=200_000):
        calls.append((bounds, own_h))
        return stand_in(run, bounds, own_h)

    ctx.ask(ctx.with_engine("works", check), rev=rev)
    own_h = read_yaml(ctx.drafts.revision_path(ctx.draft, 1))["geometry"]["h_mm"]
    assert calls[-1] == (BOUNDS, own_h)


def test_ask_refuses_a_bad_run_and_an_unknown_revision(ctx):
    with pytest.raises(FormError) as e:
        ctx.ask(h_mm=1000.0)
    assert e.value.field == "h_mm"
    with pytest.raises(NotFound):
        ctx.ask(rev=2)


def test_ask_needs_a_passing_preview_at_that_h(ctx):
    err = refused(lambda: ctx.ask(h_mm=2.0), 409, "confirm_needs_preview")
    assert err.field == "h_mm"
    ctx.preview(2.0, ok=False)
    refused(lambda: ctx.ask(h_mm=2.0), 409, "confirm_needs_preview")


def test_ask_refuses_a_revision_that_cannot_be_confirmed(ctx):
    with ctx.path.with_name("r2.yaml").open("w") as f:
        f.write(ctx.path.read_text() + "confirmation: {by: x}\n")
    refused(lambda: ctx.ask(rev=2), 409, "confirm_unusable")
    ctx.path.with_name("r3.yaml").write_text("a: [")
    refused(lambda: ctx.ask(rev=3), 409, "confirm_unusable")


def test_ask_refuses_when_the_engine_shows_other_conditions(ctx):
    err = refused(lambda: ctx.ask(ctx.with_engine("other")), 409, "confirm_digest_differs")
    assert err.field == "digest" and ctx.left() == []


def test_ask_refuses_when_the_engine_fails_or_does_not_start(ctx):
    refused(lambda: ctx.ask(ctx.with_engine("fails")), 500, "confirm_engine_failed")
    assert ctx.left() == []
    gone = Confirmer(ctx.repo, ctx.drafts, ctx.previewer, ("/no/such/engine",), check_run=stand_in)
    refused(lambda: ctx.ask(gone), 500, "confirm_not_started")
    assert ctx.left() == []


def _gone(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] == "Z"
    except OSError:
        return True


@pytest.mark.skipif(not os.path.isdir("/proc/self"), reason="reads /proc")
def test_an_engine_that_hangs_is_stopped_with_its_children(ctx, monkeypatch):
    monkeypatch.setattr(cf, "SUMMARY_TIMEOUT_S", 3.0)
    refused(lambda: ctx.ask(ctx.with_engine("hangs")), 500, "confirm_timeout")
    assert ctx.left() == []
    (child,) = yaml.safe_load((ctx.repo / "pids.json").read_text())
    until = time.monotonic() + 5
    while not _gone(child) and time.monotonic() < until:
        time.sleep(0.02)
    assert _gone(child)


# accepting


def test_the_accepted_copy_is_confirmed_by_the_engines_rules(ctx):
    asked, folder, before = ctx.ask(), ctx.folder(), ctx.path.read_bytes()
    got = ctx.confirmer.accept(asked["token"], "  김하늘 ", folder)
    assert got == {"scene": "build/studio/runs/r1/scene.yaml", "digest": asked["digest"],
                   "run": RUN, "by": "김하늘"}  # fmt: skip
    scene = ctx.repo / got["scene"]
    raw = read_yaml(scene)
    assert sc.confirmation_state(raw, folder) == "confirmed"
    assert raw["confirmation"] == {"by": "김하늘", "at": "2027-01-15T08:00:00+00:00",
                                   "digest": asked["digest"], "via": "studio"}  # fmt: skip
    assert scene.read_text() == sc._with_block(ctx.path.read_text(), raw["confirmation"])
    assert cf.MARKER == sc.MARKER
    assert ctx.path.read_bytes() == before  # the draft itself stays unconfirmed
    assert [p.name for p in folder.iterdir()] == ["scene.yaml"]


@pytest.mark.parametrize("by", ['a "b" \\ {c}: #d', "O'Neil, 1", "yes", "2027-01-15", "😀"])
def test_any_name_is_written_as_a_text(ctx, by):
    folder = ctx.folder()
    ctx.confirmer.accept(ctx.ask()["token"], by, folder)
    raw = read_yaml(folder / "scene.yaml")
    assert raw["confirmation"]["by"] == by
    assert (folder / "scene.yaml").read_text() == sc._with_block(
        ctx.path.read_text(), raw["confirmation"]
    )


def test_what_the_caller_does_to_the_asked_run_does_not_change_the_token(ctx):
    asked = ctx.ask()
    asked["run"]["max_iter"] = 300
    assert ctx.confirmer.accept(asked["token"], "Ann", ctx.folder())["run"] == RUN


def _conditions(ctx):
    ctx.rewrite("force_N: [", "force_N: [1")


def _not_covered(ctx):
    ctx.rewrite("# problem editor draft", "# another draft")


def _deleted(ctx):
    ctx.path.unlink()


def _broken(ctx):
    ctx.rewrite("schema:", "schema: [")


@pytest.mark.parametrize("change", [_conditions, _not_covered, _deleted, _broken])
def test_a_file_changed_after_ask_is_refused_and_the_token_spent(ctx, change):
    token, folder, before = ctx.ask()["token"], ctx.folder(), ctx.path.read_bytes()
    change(ctx)
    refused(lambda: ctx.confirmer.accept(token, "Ann", folder), 409, "confirm_changed")
    ctx.path.unlink(missing_ok=True)
    ctx.path.write_bytes(before)
    refused(lambda: ctx.confirmer.accept(token, "Ann", folder), 409, "confirm_expired")
    assert list(folder.iterdir()) == []


def test_a_new_revision_after_ask_is_refused(ctx):
    token, folder = ctx.ask()["token"], ctx.folder()
    ctx.drafts.add_revision(ctx.draft, 1, ctx.form)
    refused(lambda: ctx.confirmer.accept(token, "Ann", folder), 409, "confirm_changed")
    assert list(folder.iterdir()) == []


def test_an_expired_or_unknown_token_is_refused(ctx):
    token, folder = ctx.ask()["token"], ctx.folder()
    for unknown in ("x", "", None, ["x"]):
        refused(lambda u=unknown: ctx.confirmer.accept(u, "Ann", folder), 409, "confirm_expired")
    ctx.clock.t += 600
    refused(lambda: ctx.confirmer.accept(token, "Ann", folder), 409, "confirm_expired")
    assert list(folder.iterdir()) == []


def test_a_token_lives_ten_minutes(ctx):
    token = ctx.ask()["token"]
    ctx.clock.t += 599
    ctx.confirmer.accept(token, "Ann", ctx.folder())


def test_two_presses_at_once_make_one_copy(ctx):
    token, folders, gate = (
        ctx.ask()["token"],
        [ctx.folder("a"), ctx.folder("b")],
        threading.Barrier(2),
    )

    def press(folder: Path):
        gate.wait()
        try:
            return ctx.confirmer.accept(token, "Ann", folder)
        except Refused as e:
            return e.status

    with ThreadPoolExecutor(2) as pool:
        got = list(pool.map(press, folders))
    assert got.count(409) == 1
    assert sum((f / "scene.yaml").exists() for f in folders) == 1


@pytest.mark.parametrize("by, code", [
    ("", "confirm_name_missing"), ("  ", "confirm_name_missing"), (None, "confirm_name_missing"),
    ("a" * 81, "confirm_name_too_long"), ("Ann\nLee", "confirm_name_characters"),
    ("Ann\n", "confirm_name_characters"), ("Ann\x07", "confirm_name_characters"),
    ("Ann\u2028Lee", "confirm_name_characters"), ("Ann\u202eeeL", "confirm_name_characters"),
    ("Ann\ud800", "confirm_name_characters"),
])  # fmt: skip
def test_a_refused_name_leaves_the_token(ctx, by, code):
    token, folder = ctx.ask()["token"], ctx.folder()
    err = refused(lambda: ctx.confirmer.accept(token, by, folder), 422, code)
    assert err.field == "by" and list(folder.iterdir()) == []
    assert ctx.confirmer.accept(token, "a" * 80, folder)["by"] == "a" * 80


def test_a_copy_that_reads_back_otherwise_is_removed(ctx, monkeypatch):
    token, folder = ctx.ask()["token"], ctx.folder()
    whole = cf.confirmation_text
    monkeypatch.setattr(cf, "confirmation_text", lambda text, block: whole(text, block) + "x: 1\n")
    refused(lambda: ctx.confirmer.accept(token, "Ann", folder), 500, "confirm_copy_failed")
    assert list(folder.iterdir()) == []


def test_accept_makes_no_folder_and_replaces_no_copy(ctx):
    missing = ctx.runs / "none" / "r1"
    token = ctx.ask()["token"]
    refused(lambda: ctx.confirmer.accept(token, "Ann", missing), 500, "confirm_copy_failed")
    assert not missing.parent.exists()
    folder, token = ctx.folder(), ctx.ask()["token"]
    (folder / "scene.yaml").write_text("another run's\n")
    refused(lambda: ctx.confirmer.accept(token, "Ann", folder), 500, "confirm_copy_failed")
    assert (folder / "scene.yaml").read_text() == "another run's\n"


def test_at_most_32_tokens_are_kept_and_the_oldest_goes(ctx, monkeypatch):
    async def summary(self, *of):
        return "the conditions"

    monkeypatch.setattr(Confirmer, "_summary", summary)
    tokens = [ctx.ask()["token"] for _ in range(33)]
    assert len(set(tokens)) == 33
    folder = ctx.folder()
    refused(lambda: ctx.confirmer.accept(tokens[0], "Ann", folder), 409, "confirm_expired")
    ctx.confirmer.accept(tokens[1], "Ann", folder)


# words and the real engine


def test_every_message_is_said_in_both_languages():
    said = [
        *(say(c) for c in KO if c.startswith("confirm_") and not KO[c].__code__.co_argcount),
        say("confirm_name_too_long", limit=80),
        say("confirm_needs_preview", h="2.5"),
        say("confirm_timeout", seconds="60"),
        say("confirm_engine_failed", exit_code=2),
    ]
    assert {m.code for m in said} == {c for c in EN if c.startswith("confirm_")}
    for m in said:
        assert isinstance(m, Said) and HANGUL.search(m)
        assert render(m, "en") and not HANGUL.search(render(m, "en"))


def test_the_real_engine_shows_the_conditions_and_takes_the_copy(ctx):
    from trabec.examples import load_problem

    previewer = Previewer(ctx.repo, command=(*REAL, "scene", "preview", "--json"),
                          previews=Path("build/studio/real"))  # fmt: skip
    confirmer = Confirmer(ctx.repo, ctx.drafts, previewer, REAL, check_run=stand_in)

    async def ask():
        assert (await previewer.preview(ctx.path, 2.5))["ok"]
        return await confirmer.ask(ctx.draft, 1, RUN)

    asked, folder = asyncio.run(ask()), ctx.folder()
    raw = read_yaml(ctx.path)
    assert "supports:" in asked["summary"] and "loads (" in asked["summary"]
    assert f"digest of these conditions: {asked['digest']}" in asked["summary"].splitlines()
    assert "trabec scene confirm" not in asked["summary"] and "--yes" not in asked["summary"]
    assert "confirmation" not in raw and read_yaml(ctx.path) == raw
    confirmer.accept(asked["token"], "Ann", folder)
    load_problem(folder / "scene.yaml")  # a run would start: no SceneUnconfirmed


def test_ask_refuses_a_revision_that_is_not_the_latest(ctx):
    ctx.drafts.add_revision(ctx.draft, 1, ctx.form)
    refused(lambda: ctx.ask(), 409, "confirm_old_revision")


def test_the_real_summary_is_of_the_grid_that_runs(ctx):
    ctx.preview(5.0)
    confirmer = Confirmer(ctx.repo, ctx.drafts, ctx.previewer, REAL,
                          check_run=lambda run, bounds, own_h: dict(run))  # fmt: skip
    asked = ctx.ask(confirmer, h_mm=5.0)
    raw = read_yaml(ctx.path)
    assert raw["geometry"]["h_mm"] == 2.5
    assert asked["digest"] == sc.conditions_digest(raw, ctx.path.parent)
    lines = asked["summary"].splitlines()
    assert "  grid 12 x 4 x 4 cells at h 5 mm (h is not covered)" in lines
    nodes = [int(n) for n in re.findall(r"-- (\d+) nodes", asked["summary"])]
    assert nodes == [25, 9]  # the support's, the load's
    assert lines[0].startswith(f"scene {raw['name']}: elasticity")
    assert "build/" not in asked["summary"] and ctx.left() == []
