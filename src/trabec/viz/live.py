"""Live frames of a running optimisation, for the dashboard's 실시간 view (any regular grid).

`LiveWriter(out, run, grid)` is called by a run's per-step callback when `--live` is on (nothing
is created otherwise). It keeps, in `<out>/live/`:

- `steps.jsonl`: one scalar row per step, appended: {step, J, f, beta, change, volume, seconds,
  t_wall} (`seconds` the step's own wall seconds, `t_wall` the epoch second it was written; a
  non-finite number is written as null).
- `frame.json`: the latest frame, throttled by wall time (at most one per `min_interval`, default
  0.25 s, i.e. 4 frames/s; a step that falls inside the interval is skipped and its density never
  computed; `close` always writes the last step): the row's scalars, `grid` {shape, h_mm,
  origin_mm} to place the cells (cell (i, j, k) is centred at origin + (i + 0.5, j + 0.5, k + 0.5)
  h), `final` (true once the optimisation loop ended), `is_result: false` (an unfinished shape is
  never a result) and `rho` {file, dtype "uint8", scale 255, order "C", encoding "gzip", bytes}.
- `rho-<step>.u8.gz`: the physical density of every grid cell quantised to uint8
  (round(255 rho), clipped to [0, 1] first), C order (x slowest), gzip-compressed. The frame names
  its file; the files of the last KEEP_DENSITIES (4) frames are kept (a reader that read an older
  frame.json a moment ago, or a relay that delivered in a burst, still finds its file), older ones
  are removed. Computing a written frame's density re-runs the density filter and projection
  (`session.rho`), at most 4 times a second: `--live` costs that, off costs nothing.
- `scene.json` (optional, `scene`): the conditions overlay of the run, the same document the run
  writes beside design.stl at its end.

Every file is written beside its target under a dot name and renamed over it (`os.replace`), the
density before the frame that names it, so a reader never sees a partial file or a frame without
its density. A new writer empties the folder first (a reused output folder never mixes two runs).
The writer never fails its caller: the first error (a full disk) is reported once through `warn`
and every later call returns False.
"""

from __future__ import annotations

import contextlib
import gzip
import json
import math
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from trabec.viz.grid import GridMeta

SCHEMA = "trabec.live/1"
LIVE_DIR = "live"
FRAME = "frame.json"
STEPS = "steps.jsonl"
SCENE = "scene.json"
RHO_PREFIX, RHO_SUFFIX = "rho-", ".u8.gz"
MIN_INTERVAL_S = 0.25  # 4 frames/s at most
KEEP_DENSITIES = 4  # the latest frames' density files kept (a reader a few frames behind)
SCALARS = {"J": "J", "f": "f", "beta": "beta", "change": "change", "volume": "volume",
           "seconds": "seconds_total"}  # frame key -> history row key  # fmt: skip


def _num(v: Any) -> float | None:
    if isinstance(v, bool) or not isinstance(v, int | float):
        return None
    v = float(v)
    return v if math.isfinite(v) else None


def _array(t: Any) -> np.ndarray:
    if hasattr(t, "detach"):  # a torch tensor, without importing torch
        t = t.detach().cpu().numpy()
    return np.asarray(t, dtype=np.float64)


def quantise(rho: Any) -> bytes:
    """uint8 bytes (C order) of round(255 rho), rho clipped to [0, 1]."""
    a = np.clip(np.nan_to_num(_array(rho), nan=0.0), 0.0, 1.0)
    return np.ascontiguousarray(np.rint(a * 255.0).astype(np.uint8)).tobytes()


def _atomic(path: Path, data: bytes) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _say(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def remove_live(out: Path) -> None:
    """Remove the live frames an earlier run left in `<out>/live/`, and the folder once empty."""
    folder = Path(out) / LIVE_DIR
    if folder.is_symlink() or not folder.is_dir():
        return
    for p in folder.iterdir():
        density = p.name.startswith(RHO_PREFIX) and p.name.endswith(RHO_SUFFIX)
        if density or p.name in (FRAME, STEPS, SCENE):
            p.unlink()
    with contextlib.suppress(OSError):  # something else is in it: it stays
        folder.rmdir()


class LiveWriter:
    """The live frames of one run in `<out>/live/` (see the module docstring)."""

    def __init__(
        self,
        out: Path,
        run: str,
        grid: GridMeta,
        *,
        min_interval: float = MIN_INTERVAL_S,
        clock: Callable[[], float] = time.time,
        warn: Callable[[str], None] = _say,
    ):
        if not (math.isfinite(min_interval) and min_interval >= 0):
            raise ValueError(f"min_interval must be a finite number >= 0, got {min_interval!r}")
        self.dir = Path(out) / LIVE_DIR
        self.run, self.grid = run, grid
        self.min_interval, self.clock, self.warn = min_interval, clock, warn
        self.broken: str | None = None
        self._last_t: float | None = None  # wall time of the last frame written
        self._pending: dict | None = None  # the latest row with no frame yet
        self._meta: dict | None = None  # the latest frame written
        self._files: list[str] = []  # density files on disk, oldest first
        self._guard(self._reset)

    # -- public ----------------------------------------------------------------------------------
    def scene(self, doc: dict) -> bool:
        """Write the run's conditions overlay as live/scene.json."""
        return self._guard(lambda: _atomic(self.dir / SCENE, self._dumps(doc)))

    def step(self, row: dict, rho: Callable[[], Any]) -> bool:
        """Record one step (`row`: a history row) and write its frame unless throttled; `rho`
        is called only when a frame is written. True when a frame was written."""

        def go() -> bool:
            now = self.clock()
            scalars = self._scalars(row, now)
            with (self.dir / STEPS).open("a", encoding="utf-8") as f:
                f.write(json.dumps(scalars, allow_nan=False) + "\n")
            if self._last_t is not None and now - self._last_t < self.min_interval:
                self._pending = scalars
                return False
            self._frame(scalars, rho, final=False)
            return True

        return bool(self._guard(go))

    def close(self, rho: Callable[[], Any]) -> bool:
        """The optimisation ended: write the last step's frame if it was throttled (else mark the
        written one final). True when frame.json now holds the last step."""

        def go() -> bool:
            if self._pending is not None:
                self._frame(self._pending, rho, final=True)
            elif self._meta is not None:
                self._meta["final"] = True
                _atomic(self.dir / FRAME, self._dumps(self._meta))
            else:
                return False
            return True

        return bool(self._guard(go))

    # -- internals -------------------------------------------------------------------------------
    def _guard(self, fn: Callable[[], Any]) -> Any:
        if self.broken is not None:
            return False
        try:
            return fn()
        except Exception as err:  # noqa: BLE001 - a view-only side file never fails the run
            self.broken = f"{type(err).__name__}: {err}"
            self.warn(f"trabec: live frames stopped ({self.broken})")
            return False

    def _reset(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        for p in self.dir.iterdir():
            if p.is_file() or p.is_symlink():
                p.unlink()

    def _scalars(self, row: dict, now: float) -> dict:
        out = {"step": int(row["iteration"])}
        out.update({k: _num(row.get(src)) for k, src in SCALARS.items()})
        out["t_wall"] = now
        return out

    def _dumps(self, doc: dict) -> bytes:
        return (json.dumps(doc, allow_nan=False) + "\n").encode("utf-8")

    def _frame(self, scalars: dict, rho: Callable[[], Any], final: bool) -> None:
        data = quantise(rho())
        n = int(np.prod(self.grid.shape))
        if len(data) != n:
            raise ValueError(f"density has {len(data)} cells, the grid {n}")
        name = f"{RHO_PREFIX}{scalars['step']:06d}{RHO_SUFFIX}"
        packed = gzip.compress(data, compresslevel=1, mtime=0)
        _atomic(self.dir / name, packed)
        g = self.grid
        meta = {
            "schema": SCHEMA,
            "run": self.run,
            **scalars,
            "final": final,
            "is_result": False,
            "grid": {"shape": list(g.shape), "h_mm": g.h, "origin_mm": list(g.origin)},
            "rho": {
                "file": name,
                "dtype": "uint8",
                "scale": 255,
                "order": "C",
                "encoding": "gzip",
                "bytes": len(packed),
            },  # fmt: skip
            "steps_file": STEPS,
        }
        _atomic(self.dir / FRAME, self._dumps(meta))
        self._meta, self._pending, self._last_t = meta, None, scalars["t_wall"]
        if name not in self._files:
            self._files.append(name)
        while len(self._files) > KEEP_DENSITIES:
            (self.dir / self._files.pop(0)).unlink(missing_ok=True)


def read_rho(live_dir: Path) -> np.ndarray:
    """The latest frame's density in [0, 1] as a float array of the grid's shape."""
    live_dir = Path(live_dir)
    meta = json.loads((live_dir / FRAME).read_text())
    data = gzip.decompress((live_dir / meta["rho"]["file"]).read_bytes())
    shape = tuple(meta["grid"]["shape"])
    return np.frombuffer(data, dtype=np.uint8).reshape(shape).astype(np.float64) / 255.0
