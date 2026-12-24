"""The collectors behind the API, with short-lived caches; no web framework needed.

Roots are re-expanded on every scan, so a worktree created while the server runs shows up within
one `scan_ttl_seconds`.

Each source is scanned by itself: one scan of it at a time, however many ask, and the sources
beside each other. A source has two doors: the methods (`state()`, `spend()`, ...) give its value
and wait in the caller's thread; `answer(name)` gives what goes over the line (the JSON, its gzip
and its tag, all made once per scan) and waits without holding a thread, the scan running in a
small pool of its own. How long a value is kept is measured by a clock that nobody can set.
"""

from __future__ import annotations

import asyncio
import gzip
import hashlib
import json
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime

from .config import Config
from .files import Guard, Root, expand_roots
from .live import collect_live, live_frame, live_steps
from .media import HashCache, collect_media
from .prs import PrCache
from .runs import collect_runs
from .scenes import collect_scenes
from .spend import collect_spend, editor_log_path, unlisted_batches
from .state import collect_state
from .verdicts import collect_verdicts

SECTIONS = ("state", "runs", "spend", "verdicts", "media", "prs", "scenes")
SOURCES = (*SECTIONS, "live")  # what answer() knows
LIVE_TTL_S = 2.0  # the live list is rescanned at most this often (a frame is read per request)
PACK_MIN_BYTES = 1000  # nothing smaller is compressed: it would not get smaller
PACK_LEVEL = 6
BIG_BYTES, BIG_LEVEL = 8_000_000, 4  # a 50 MB STL: 1 s and 17.6 MB, at level 6 8 s and 16.8 MB


def now_iso() -> str:
    return datetime.now(UTC).isoformat()


def pack(body: bytes) -> bytes | None:
    """`body` as gzip, or None when that is not worth it. The same bytes for the same content."""
    if len(body) < PACK_MIN_BYTES:
        return None
    packed = gzip.compress(body, PACK_LEVEL if len(body) < BIG_BYTES else BIG_LEVEL, mtime=0)
    return packed if len(packed) < len(body) else None


@dataclass(frozen=True)
class Answer:
    """One scan of a source as it goes over the line. `at`, when it was made, is no part of the
    content: two scans that found the same have the same `tag`."""

    body: bytes
    packed: bytes | None  # its gzip
    tag: str
    at: str


@dataclass
class _Source:
    """What is known of one source, and who is finding out more."""

    scanning: threading.Lock = field(default_factory=threading.Lock)  # held during its scan
    kept: tuple[float, float, dict, str] | None = None  # begun, ended, value, time of day
    answer: tuple[dict, Answer] | None = None  # the value it was made of, and it
    pending: Future | None = None  # the scan that all who wait in answer() share


class Service:
    """`clock` is the time of day, which files are compared with; `monotonic` only measures how
    long a value has been kept."""

    def __init__(
        self,
        config: Config,
        prs: PrCache | None = None,
        clock: Callable[[], float] = time.time,
        monotonic: Callable[[], float] = time.monotonic,
    ):
        self.config = config
        self.clock = clock
        self.monotonic = monotonic
        self.prs_cache = prs or PrCache(config.prs_repo, config.prs_limit, config.prs_ttl_seconds)
        self._sources = {name: _Source() for name in SOURCES}
        self._asking = threading.Lock()  # for the moment it takes to join or start a scan
        # A thread per source, so that none waits for another's scan; started when first needed.
        self._pool = ThreadPoolExecutor(len(SOURCES), thread_name_prefix="scan")
        # SHARED: scans of different sources run at the same time, and /files/ asks meanwhile.
        # Whatever hangs on the guard is used by several threads at once: a memory kept there needs
        # a lock or whole-value swaps, and nobody may change a value it has handed out.
        self.guard = Guard(config.path)
        # Of one source only (media, spend), whose scans never overlap: no lock needed. A second
        # source must not use this HashCache: its begin() and end() would drop the first one's.
        self.media_hashes = HashCache()  # kept across scans: a rescan hashes only new files
        self._ledger: str | None = None  # the ledger this server has read last

    def roots(self) -> list[Root]:
        return expand_roots(self.config.roots)

    # ---- one scan for all who ask --------------------------------------------------------------

    def _ttl(self, name: str) -> float:
        ttl = self.config.scan_ttl_seconds
        return min(LIVE_TTL_S, ttl) if name == "live" else ttl

    def _fresh(self, name: str, asked: float) -> bool:
        """Whether what is kept answers somebody who asked at `asked`: it is young enough, or its
        scan ended while they waited (a scan may take longer than its value is kept)."""
        kept = self._sources[name].kept
        if kept is None:
            return False
        begun, ended = kept[:2]
        return asked - begun < self._ttl(name) or ended > asked

    def _value(self, name: str) -> dict:
        source, asked = self._sources[name], self.monotonic()
        with source.scanning:
            return self._scan(name, asked)

    def _scan(self, name: str, asked: float) -> dict:  # with source.scanning held
        source = self._sources[name]
        if not self._fresh(name, asked):
            begun, at = self.monotonic(), now_iso()
            value = getattr(self, f"_make_{name}")()
            source.kept = (begun, self.monotonic(), value, at)
        return source.kept[2]

    def _answer(self, name: str) -> Answer:
        """The answer of what is kept, scanned first when it is too old. In the pool's thread."""
        source, asked = self._sources[name], self.monotonic()
        with source.scanning:
            value = self._scan(name, asked)
            was = source.answer
            if was is not None and was[0] is value:
                return was[1]
            body = json.dumps(
                value, ensure_ascii=False, allow_nan=False, separators=(",", ":")
            ).encode()
            if was is not None and was[1].body == body:  # found the same: nothing to make again
                answer = replace(was[1], at=source.kept[3])
            else:
                tag = hashlib.sha256(body).hexdigest()[:20]
                answer = Answer(body, pack(body), tag, source.kept[3])
            source.answer = (value, answer)
            return answer

    async def answer(self, name: str) -> Answer:
        """The source's answer. All who ask while it is scanned wait for that one scan, on no
        thread; one who gives up takes nothing from the others."""
        source = self._sources[name]
        made, kept = source.answer, source.kept
        if made and kept and made[0] is kept[2] and self._fresh(name, self.monotonic()):
            return made[1]
        with self._asking:
            if source.pending is None or source.pending.done():
                source.pending = self._pool.submit(self._answer, name)
            pending = source.pending
        return await asyncio.shield(asyncio.wrap_future(pending))

    # ---- the sources ---------------------------------------------------------------------------

    def state(self) -> dict:
        return self._value("state")

    def runs(self) -> dict:
        return self._value("runs")

    def spend(self) -> dict:
        return self._value("spend")

    def verdicts(self) -> dict:
        return self._value("verdicts")

    def media(self) -> dict:
        return self._value("media")

    def prs(self) -> dict:
        return self._value("prs")

    def scenes(self) -> dict:
        return self._value("scenes")

    def live(self) -> dict:
        """Runs writing live frames now (dashboard/live.py), rescanned every LIVE_TTL_S."""
        return self._value("live")

    def _make_state(self) -> dict:
        return collect_state(self.config.state_path, self.guard)

    def _make_runs(self) -> dict:
        c = self.config
        return collect_runs(self.roots(), self.guard, c.curve_max_points, c.exclude_dirs)

    def _make_spend(self) -> dict:
        c = self.config
        roots = self.roots()
        out = collect_spend(
            roots,
            self.guard,
            c.budget_total_usd,
            c.budget_phases,
            c.phase_rules,
            c.ledger_paths(),
            editor_log_path(c.editor.passkey_dir),  # also with the editor off: money spent
        )
        ledger = out["ledger"]
        if ledger["source"]:
            self._ledger = ledger["source"]
        elif self._ledger:  # it was there: lost, not "not yet"
            ledger.update(missing=False, error=f"ledger gone: {self._ledger}")
        listed = {e["out_dir"] for e in out["entries"]}
        return {**out, **unlisted_batches(roots, self.guard, c.phase_rules, listed)}

    def _make_verdicts(self) -> dict:
        c = self.config
        return collect_verdicts(self.roots(), self.guard, c.verdict_files, c.exclude_dirs)

    def _make_media(self) -> dict:
        c = self.config
        return collect_media(
            self.roots(), self.guard, c.media_max_items, c.exclude_dirs, self.media_hashes
        )

    def _make_prs(self) -> dict:
        got = self.prs_cache.get()  # when gh was asked is no news: the list is
        return {k: v for k, v in got.items() if k not in ("fetched_at", "cached")}

    def _make_scenes(self) -> dict:
        return collect_scenes(self.roots(), self.guard, self.config.exclude_dirs)

    def _make_live(self) -> dict:
        c = self.config
        return collect_live(
            self.roots(), self.guard, self.clock(), c.live_max_age_seconds, c.exclude_dirs
        )

    # ---- never kept ----------------------------------------------------------------------------

    def live_frame(self, run_id: str) -> dict:
        """One run's latest frame by id (never cached: it changes up to 4 times a second)."""
        c = self.config
        return {"generated_at": now_iso(),
                **live_frame(self.roots(), self.guard, run_id, self.clock(),
                             c.live_max_age_seconds)}  # fmt: skip

    def live_steps(self, run_id: str) -> dict:
        """One run's convergence curve (steps.jsonl) by id, never cached."""
        return {"generated_at": now_iso(), **live_steps(self.roots(), self.guard, run_id)}

    def roots_info(self) -> dict:
        return {
            "generated_at": now_iso(),
            "roots": [{"id": r.id, "path": str(r.path)} for r in self.roots()],
        }
