"""The collectors behind the API, with short-lived caches; no web framework needed.

Roots are re-expanded on every scan, so a worktree created while the server runs shows up within
one `scan_ttl_seconds`.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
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
LIVE_TTL_S = 2.0  # the live list is rescanned at most this often (a frame is read per request)


def now_iso() -> str:
    return datetime.now(UTC).isoformat()


class Service:
    def __init__(
        self, config: Config, prs: PrCache | None = None, clock: Callable[[], float] = time.time
    ):
        self.config = config
        self.guard = Guard(config.path)
        self.clock = clock
        self.prs_cache = prs or PrCache(config.prs_repo, config.prs_limit, config.prs_ttl_seconds)
        self._cache: dict[str, tuple[float, dict]] = {}
        self._ledger: str | None = None  # the ledger this server has read last
        self.media_hashes = HashCache()  # kept across scans: a rescan hashes only new files
        self._lock = threading.Lock()  # one scan at a time; requests run in a thread pool

    def roots(self) -> list[Root]:
        return expand_roots(self.config.roots)

    def _cached(self, key: str, make: Callable[[], dict], ttl: float | None = None) -> dict:
        ttl = self.config.scan_ttl_seconds if ttl is None else ttl
        with self._lock:
            now = self.clock()
            hit = self._cache.get(key)
            if hit and now - hit[0] < ttl:
                return hit[1]
            value = {"generated_at": now_iso(), **make()}
            self._cache[key] = (now, value)
            return value

    def state(self) -> dict:
        return self._cached("state", lambda: collect_state(self.config.state_path, self.guard))

    def runs(self) -> dict:
        c = self.config
        return self._cached(
            "runs",
            lambda: collect_runs(self.roots(), self.guard, c.curve_max_points, c.exclude_dirs),
        )

    def spend(self) -> dict:
        c = self.config

        def make() -> dict:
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

        return self._cached("spend", make)

    def verdicts(self) -> dict:
        c = self.config
        return self._cached(
            "verdicts",
            lambda: collect_verdicts(self.roots(), self.guard, c.verdict_files, c.exclude_dirs),
        )

    def media(self) -> dict:
        c = self.config
        return self._cached(
            "media",
            lambda: collect_media(
                self.roots(), self.guard, c.media_max_items, c.exclude_dirs, self.media_hashes
            ),
        )

    def scenes(self) -> dict:
        c = self.config
        return self._cached(
            "scenes", lambda: collect_scenes(self.roots(), self.guard, c.exclude_dirs)
        )

    def live(self) -> dict:
        """Runs writing live frames now (dashboard/live.py), rescanned every LIVE_TTL_S."""
        c = self.config
        return self._cached(
            "live",
            lambda: collect_live(
                self.roots(), self.guard, self.clock(), c.live_max_age_seconds, c.exclude_dirs
            ),
            ttl=min(LIVE_TTL_S, c.scan_ttl_seconds),
        )

    def live_frame(self, run_id: str) -> dict:
        """One run's latest frame by id (never cached: it changes up to 4 times a second)."""
        c = self.config
        return {"generated_at": now_iso(),
                **live_frame(self.roots(), self.guard, run_id, self.clock(),
                             c.live_max_age_seconds)}  # fmt: skip

    def live_steps(self, run_id: str) -> dict:
        """One run's convergence curve (steps.jsonl) by id, never cached."""
        return {"generated_at": now_iso(), **live_steps(self.roots(), self.guard, run_id)}

    def prs(self) -> dict:
        return {"generated_at": now_iso(), **self.prs_cache.get()}

    def roots_info(self) -> dict:
        return {
            "generated_at": now_iso(),
            "roots": [{"id": r.id, "path": str(r.path)} for r in self.roots()],
        }

    def all(self) -> dict:
        return {"generated_at": now_iso(), **{name: getattr(self, name)() for name in SECTIONS}}
