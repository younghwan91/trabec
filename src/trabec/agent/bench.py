"""A benchmark of `trabec draft` and `trabec edit`: is the physics a scene sets up what was asked?

The engine only proves that an agent's scene builds. Here each item (`bench_items.yaml`) is a brief,
or a base scene and an instruction, with what the built problem must then hold; the scorer
(`trabec.agent.bench_score`) compares assembled quantities. An answer ends as one of `OUTCOMES`:
right, builds but wrong, or does not build. A call that failed for another reason (no network, no
credentials) is `not run` and counts for nothing.

`run_bench` takes the agent as a callable, so the tests use canned answers. `trabec agent-bench`
asks the real one, which costs money or subscription usage: it prints the number of calls and stops
unless it is given `--live`. Nothing here optimises, confirms a scene or signs one as a person.
"""

from __future__ import annotations

import json
import math
import tempfile
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass, field
from pathlib import Path

import yaml

from trabec.agent.bench_score import (
    ASPECTS,
    Miss,
    changes,
    check_expect,
    flags,
    measure,
    mismatches,
    unlisted,
)
from trabec.agent.draft import ENGINE, DraftError, Runner, draft_scene, run_agent
from trabec.agent.edit import edit_scene
from trabec.problem.scene import build_scene, parse_yaml

__all__ = ["Item", "Trial", "load_items", "plan", "report", "run_bench", "score", "wilson"]

ITEMS = Path(__file__).with_name("bench_items.yaml")
ATTEMPTS = 3  # of `draft_scene` and `edit_scene`: calls an answer that never builds costs
RIGHT, WRONG, NO_BUILD, NOT_RUN = OUTCOMES = (
    "right",
    "builds but wrong",
    "does not build",
    "not run",
)
GIVE_UP = 3  # failed calls in a row: the agent is not there


@dataclass(frozen=True)
class Item:
    id: str
    kind: str  # draft or edit
    category: str
    brief: str
    derivation: str
    derived_by: str
    expect: dict
    scene: dict | None = None  # an edit's base scene
    may_change: tuple[str, ...] = ()  # aspects an edit may change besides the expected ones


@dataclass(frozen=True)
class Trial:
    """One answer to one item."""

    item: str
    category: str
    repeat: int
    outcome: str
    misses: list[Miss] = field(default_factory=list)
    attempts: int = 0  # calls made
    note: str = ""  # the agent's reason, or why there is no scene
    yaml_text: str = ""


def load_items(path: Path = ITEMS) -> list[Item]:
    """The items of a benchmark file; ValueError on anything the scorer would not check."""
    raw = parse_yaml(path.read_text(encoding="utf-8"))
    out = []
    for spec in raw["items"]:
        spec = dict(spec)
        scene = spec.pop("scene", None)
        try:
            item = Item(
                **spec | {"may_change": tuple(spec.get("may_change", ()))},
                scene=None if scene is None else raw["scenes"][scene],
            )
            check_expect(item.expect)
            if item.kind not in ("draft", "edit") or (item.kind == "edit") != (scene is not None):
                raise ValueError("a draft has no base scene, an edit has one")
            if unknown := set(item.may_change) - ASPECTS:
                raise ValueError(f"unknown in may_change: {sorted(unknown)}")
            if not item.expect or not item.derivation.strip():
                raise ValueError("needs an expectation and its derivation")
        except (TypeError, KeyError, ValueError) as err:
            raise ValueError(f"item {spec.get('id')}: {err}") from None
        out.append(item)
    if twice := [i for i, n in Counter(i.id for i in out).items() if n > 1]:
        raise ValueError(f"items given twice: {twice}")
    return out


class _Unavailable(Exception):
    """The agent could not be asked, which says nothing about its answers."""


class _Asked:
    """The runner, counting its calls and keeping the last answer."""

    def __init__(self, runner: Runner):
        self.runner, self.calls, self.last = runner, 0, ""

    def __call__(self, prompt: str, photo: Path | None) -> str:
        self.calls += 1
        try:
            self.last = self.runner(prompt, photo)
        except DraftError as err:
            raise _Unavailable(str(err)) from None
        return self.last


def _declined(answer: str, topic: list[str]) -> bool:
    """An answer that is no scene and says that the topic is out of reach."""
    try:
        raw = yaml.safe_load(answer)
    except yaml.YAMLError:
        raw = None
    if isinstance(raw, dict) and "geometry" in raw:
        return False  # a scene that did not build is no refusal
    return flags([answer], topic)


def score(item: Item, runner: Runner, repeat: int = 1) -> Trial:
    """Ask once (with the usual attempts) and judge what was built."""
    ask = _Asked(runner)

    def trial(outcome: str, misses=(), note: str = "", text: str = "") -> Trial:
        return Trial(item.id, item.category, repeat, outcome, list(misses), ask.calls, note, text)

    outside, before = item.expect.get("outside"), None
    try:
        if item.kind == "draft":
            got = draft_scene(item.brief, runner=ask, max_attempts=ATTEMPTS)
            build = build_scene(parse_yaml(got.yaml_text))
        else:
            with tempfile.TemporaryDirectory(prefix="trabec-bench-") as tmp:
                path = Path(tmp) / "scene.yaml"
                path.write_text(yaml.safe_dump(item.scene, sort_keys=False), encoding="utf-8")
                got = edit_scene(path, item.brief, runner=ask, max_attempts=ATTEMPTS)
            before, build = got.before, got.after
    except _Unavailable as err:
        return trial(NOT_RUN, note=str(err))
    except DraftError as err:
        if outside and _declined(ask.last, outside):
            return trial(RIGHT, note=f"declined: {' '.join(ask.last.split())[:400]}")
        return trial(NO_BUILD, note=str(err))

    m = measure(build, own_frame=item.kind == "draft")
    misses = mismatches(m, item.expect)
    if before is not None:
        free = set(item.expect) | set(item.may_change)
        found = changes(measure(before, own_frame=False), m)
        misses += [Miss(f"unasked change: {aspect}", how) for aspect, how in found.items()
                   if aspect not in free]  # fmt: skip
    own = [a for a in got.assumed if not a.startswith(ENGINE)]
    misses += unlisted(own, item.expect.get("must_list", {}))
    if outside and not flags([got.reason, *own], outside):
        misses.append(Miss("scope", "does not say that this is outside the engine's physics"))
    return trial(WRONG if misses else RIGHT, misses, got.reason, got.yaml_text)


def run_bench(items: list[Item], runner: Runner, repeats: int = 1) -> Iterator[Trial]:
    """Every item `repeats` times, a whole round of items at a time, each trial as it is judged.
    Stops after GIVE_UP trials in a row in which the agent could not be asked."""
    down = 0
    for repeat in range(1, repeats + 1):
        for item in items:
            trial = score(item, runner, repeat)
            yield trial
            down = down + 1 if trial.outcome == NOT_RUN else 0
            if down == GIVE_UP:
                return


# reporting


def wilson(right: int, n: int, z: float = 1.959964) -> tuple[float, float]:
    """Wilson's 95 % score interval of a proportion; (0, 1) without a trial."""
    if n == 0:
        return 0.0, 1.0
    p, zz = right / n, z * z / n
    half = z * math.sqrt(p * (1 - p) / n + zz / (4 * n))
    low, high = (p + zz / 2 - half) / (1 + zz), (p + zz / 2 + half) / (1 + zz)
    return (0.0 if right == 0 else low), (1.0 if right == n else high)


def _rate(right: int, n: int) -> str:
    if n == 0:
        return "no trial"
    low, high = wilson(right, n)
    return f"{right}/{n} = {right / n:.0%} [{low:.0%}, {high:.0%}]"


def report(trials: Iterable[Trial]) -> str:
    """Pass rates per category with their intervals, the outcomes apart, and what was wrong. There
    is no total on purpose: it would only reflect how many items each category happens to have."""
    trials = list(trials)
    out = ["right per category, of the trials that ran [95 % Wilson interval]:"]
    for category in dict.fromkeys(t.category for t in trials):
        n = Counter(t.outcome for t in trials if t.category == category)
        items = len({t.item for t in trials if t.category == category})
        ran = sum(n.values()) - n[NOT_RUN]
        out.append(
            f"  {category}: {_rate(n[RIGHT], ran)}; {n[WRONG]} build but wrong, "
            f"{n[NO_BUILD]} do not build, {n[NOT_RUN]} not run; {items} item(s)"
        )
    out.append("per item (right / trials that ran):")
    for name in dict.fromkeys(t.item for t in trials):
        ran = [t for t in trials if t.item == name and t.outcome != NOT_RUN]
        missed = Counter(a for t in ran for a in {m.aspect for m in t.misses})
        why = ", ".join(f"{a} x{n}" for a, n in missed.most_common())
        if failed := sum(t.outcome == NO_BUILD for t in ran):
            why = "; ".join(s for s in (f"does not build x{failed}", why) if s)
        right = sum(t.outcome == RIGHT for t in ran)
        out.append(f"  {name}: {right}/{len(ran)}{f' ({why})' if why else ''}")
    out += [
        "The intervals treat trials as independent. Repeats of one item are not, so for new",
        "briefs the uncertainty is larger. An AI agent derived the expected values; no person "
        "checked them.",
    ]
    return "\n".join(out)


def plan(items: list[Item], repeats: int) -> str:
    """How many calls a run makes."""
    n = len(items) * repeats
    return (
        f"{len(items)} items x {repeats} repeat(s): at least {n} agent calls, at most "
        f"{n * ATTEMPTS} (a refused answer is asked again, up to {ATTEMPTS} attempts)"
    )


def bench_command(repeats: int, only: list[str], out: Path | None, live: bool) -> str:
    """`trabec agent-bench`: the report, or without `live` the plan. ValueError on bad input."""
    items = load_items()
    if unknown := set(only) - {i.id for i in items}:
        raise ValueError(f"no item {sorted(unknown)}; known: {', '.join(i.id for i in items)}")
    items = [i for i in items if not only or i.id in only]
    if repeats < 1:
        raise ValueError("--repeats must be at least 1")
    print(plan(items, repeats), flush=True)
    if not live:
        return "nothing was asked; add --live --out <file> to spend these calls"
    if out is None:
        raise ValueError("--live needs --out, a new file for the answers")
    out.parent.mkdir(parents=True, exist_ok=True)
    trials = []
    try:
        with out.open("x", encoding="utf-8") as f:  # each answer is kept as soon as it is paid for
            for trial in run_bench(items, run_agent, repeats):
                trials.append(trial)
                doc = asdict(trial) | {"misses": [m._asdict() for m in trial.misses]}
                f.write(json.dumps(doc, ensure_ascii=False) + "\n")
                f.flush()
                print(f"{trial.item} #{trial.repeat}: {trial.outcome}", flush=True)
    except FileExistsError:
        raise ValueError(f"{out} exists; answers are written to a new file") from None
    short = len(items) * repeats - len(trials)
    stopped = f"STOPPED: the agent cannot be asked ({trials[-1].note}); {short} trials left\n"
    return (stopped if short else "") + report(trials)
