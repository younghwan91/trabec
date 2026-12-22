"""Record an optimisation run step by step for a later video.

`RunRecorder` is a callback `recorder(session, row)`: it keeps the physical density of every
step (float16, or quantised to uint8, optionally block-averaged), the history row and event
markers, and saves them to one compressed `.npz` with JSON metadata. It only needs
`session.rho` (a tensor or array on a regular grid) and a row dict, so it works with any
optimiser that offers those. The conditions of each period (`viz.scene.SceneSpec`: loads,
supports, regions) and an optional per-cell field per step (e.g. strain-energy density) ride
along for the overlays.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from trabec.viz.grid import GridMeta
from trabec.viz.scene import SceneSpec

# 2: required "synthetic", verified needs FEM evidence; 3: scenes (conditions per period) and
# per-step fields. Version 2 files still load, without overlays.
FORMAT = "trabec.viz.recording/3"
READABLE = ("trabec.viz.recording/2", FORMAT)

# event kinds the video knows; any other kind is kept and shown with its label
CONDITIONS = "conditions"  # loads, supports or weights changed
EVALUATOR = "evaluator"  # label "surrogate" or "fem": who computes the numbers from now on
VERIFIED = "verified"  # FEM evaluated a design of the run; the event carries the evidence


@dataclass(frozen=True)
class Event:
    """`at` counts the steps recorded before the mark: the event sits between step at-1 and at."""

    at: int
    kind: str
    label: str
    data: dict = field(default_factory=dict)


def _to_numpy(rho: Any) -> np.ndarray:
    if hasattr(rho, "detach"):  # torch tensor, without importing torch
        rho = rho.detach().cpu().numpy()
    return np.asarray(rho, dtype=np.float32)


def block_mean(a: np.ndarray, factor: int) -> np.ndarray:
    """Average non-overlapping factor^3 blocks; partial blocks at the far edges average the
    cells they hold."""
    if factor == 1:
        return a
    pad = [(0, -n % factor) for n in a.shape]
    padded = np.pad(a.astype(np.float64), pad, constant_values=np.nan)
    shape = []
    for n in padded.shape:
        shape += [n // factor, factor]
    return np.nanmean(padded.reshape(shape), axis=(1, 3, 5)).astype(np.float32)


def _jsonable(x: Any) -> Any:
    """Rows may hold tensors, numpy scalars or arrays; JSON keeps their values."""
    if isinstance(x, dict):
        return {str(k): _jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_jsonable(v) for v in x]
    if hasattr(x, "detach"):
        x = x.detach().cpu().numpy()
    if isinstance(x, np.ndarray):
        return _jsonable(x.tolist())
    if isinstance(x, np.generic):
        return _jsonable(x.item())
    if isinstance(x, float) and not math.isfinite(x):
        return None
    if x is None or isinstance(x, (bool, int, float, str)):
        return x
    return str(x)


@dataclass
class Recording:
    grid: GridMeta
    densities: np.ndarray  # (steps, nx, ny, nz) float16 or uint8
    rows: list[dict]
    events: list[Event]
    synthetic: bool  # made-up data (demos, tests): never shown as a result or as verified
    initial_evaluator: str = "unknown"
    meta: dict = field(default_factory=dict)  # free-form, e.g. a title
    # (first step, conditions): each scene holds from its step until the next one
    scenes: list[tuple[int, SceneSpec]] = field(default_factory=list)
    fields: np.ndarray | None = None  # (steps, nx, ny, nz) float32, NaN where a step has none

    def __post_init__(self):
        if not isinstance(self.synthetic, bool):
            raise ValueError(f"synthetic must be a bool, got {self.synthetic!r}")

    @property
    def steps(self) -> int:
        return int(self.densities.shape[0])

    def density(self, i: int) -> np.ndarray:
        """Step i as float32 in [0, 1]."""
        d = self.densities[i]
        if d.dtype == np.uint8:
            return d.astype(np.float32) / 255.0
        return d.astype(np.float32)

    def scene_at(self, i: int) -> SceneSpec | None:
        """The conditions step i ran under: the last scene starting at or before it."""
        found = None
        for at, spec in self.scenes:
            if at <= i:
                found = spec
        return found

    def field(self, i: int) -> np.ndarray | None:
        """Step i's per-cell field as float32, None if the step has none."""
        if self.fields is None:
            return None
        f = self.fields[i].astype(np.float32)
        return None if np.isnan(f).all() else f

    def evaluator_at(self, i: int) -> str:
        """Who computed the numbers of step i: the last evaluator event before it."""
        who = self.initial_evaluator
        for e in self.events:
            if e.kind == EVALUATOR and e.at <= i:
                who = e.label
        return who

    def verification_of(self, i: int) -> Event | None:
        """The FEM verification of step i, if there is one that counts.

        This is the single rule the video uses for the "FEM verified" badge: the recording is
        not synthetic, a "verified" event sits right after step i (i >= 0) and it carries FEM
        evidence (see `fem_evidence`)."""
        if self.synthetic or i < 0:
            return None
        found = None
        for e in self.events:
            if e.kind == VERIFIED and e.at - 1 == i and _has_fem_evidence(e.data):
                found = e
        return found


def fem_evidence(result: dict) -> dict:
    """Normalise an FEM evaluation of one design to {"J", "std", "evaluator": "fem", ...}.

    Accepts the dict of `topopt.optimize.evaluate_binary` ({"overall": {"mean", "std", "J"},
    "volume_fraction", ...}: J is the mean, "J_robust" its mean + k std) or a dict that already
    has "J", "std" and "evaluator": "fem" (optional "volume"). Raises ValueError otherwise."""
    if not isinstance(result, dict):
        raise ValueError("FEM evidence must be a dict")
    conn = result.get("connectivity")
    conn = conn if isinstance(conn, dict) else {}
    if result.get("connected") is False or conn.get("connected") is False:
        why = conn.get("reason", "")
        raise ValueError(f"the evaluated design is not connected ({why}); it cannot be verified")
    if "overall" in result:
        o = result["overall"]
        out = {"J": o.get("mean"), "std": o.get("std"), "evaluator": "fem"}
        if o.get("J") is not None:
            out["J_robust"] = o["J"]
        if result.get("volume_fraction") is not None:
            out["volume"] = result["volume_fraction"]
    else:
        if result.get("evaluator") != "fem":
            who = result.get("evaluator")
            raise ValueError(f"verification needs an FEM evaluation ('fem'), got {who!r}")
        out = {k: result[k] for k in ("J", "std", "evaluator", "J_robust", "volume") if k in result}
    out = _jsonable(out)
    for k in ("J", "std"):
        v = out.get(k)
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v):
            raise ValueError(f"FEM evidence needs a finite {k!r}, got {v!r}")
    if out["std"] < 0:
        raise ValueError(f"FEM evidence std must be >= 0, got {out['std']}")
    v = out.get("volume")
    if v is not None and not (
        isinstance(v, (int, float)) and not isinstance(v, bool) and 0.0 <= v <= 1.0
    ):
        raise ValueError(f"FEM evidence volume must be a fraction in [0, 1], got {v!r}")
    return out


def _has_fem_evidence(data: Any) -> bool:
    if not isinstance(data, dict):
        return False
    try:
        fem_evidence(data.get("evidence"))
    except ValueError:
        return False
    return True


class RunRecorder:
    """Callback for `optimize(..., callback=recorder)`, or feed it with `record(rho, row)`.

    Pairing: an optimiser row's numbers are computed on the density the step *started* from,
    while `session.rho` read in the callback is the density *after* the update. So the
    callback keeps the density back by one call and stores row k with the density step k
    evaluated (the one seen at call k-1). Call `start(session)` before the first step to have
    the true first density; otherwise the first frame uses the density after step 0. `flush()`
    (also run by a "verified" mark and by `save`) stores the last density with a row that has no
    numbers. The density of a step right after a beta change or `update_conditions` is the
    one at the previous beta (the optimiser does not expose the projected density it used).

    `grid` describes the cells of `session.rho`; when omitted it is read from
    `session.domain` (`h_mm`, `origin_mm`) on the first call, else unit cells at the origin.
    `downsample` block-averages by an integer factor (the stored grid then has h * factor and
    may reach past the source grid by a partial block); `quantize` stores uint8 instead of
    float16. `evaluator` is who computes the numbers before any `mark("evaluator", ...)`:
    "surrogate", "fem" or "unknown". `synthetic=True` marks made-up data: the video then
    labels every frame as synthetic and never shows it as verified.

    Overlays: `set_scene(spec)` gives the conditions from the next recorded step on (call it
    before the first step with `scene_from_problem(problem)`), and `mark("conditions", ...,
    scene=spec)` records a change of them together with its event. `record(..., field=f)`
    keeps a per-cell scalar of that step (same grid as the density), named `field_label`.

    Memory: `every` keeps only the callback rows whose "iteration" (else the call count) is a
    multiple of it, still each with the density its step evaluated; the density is read from the
    session only for kept steps (and once more by `flush`, which must then run before the session
    steps again). `snapshot()` is the recording so far without ending the pairing (for a
    checkpoint), and `continuing(recording, step)` goes on from a saved one (a resumed run).
    """

    def __init__(
        self,
        grid: GridMeta | None = None,
        *,
        downsample: int = 1,
        quantize: bool = False,
        evaluator: str = "unknown",
        synthetic: bool = False,
        meta: dict | None = None,
        field_label: str = "strain-energy density",
        every: int = 1,
    ):
        if downsample < 1:
            raise ValueError(f"downsample must be >= 1, got {downsample}")
        if every < 1:
            raise ValueError(f"every must be >= 1, got {every}")
        self.every = int(every)
        self._calls = 0
        self._next: int | None = None  # the iteration after the last callback row
        self.grid = grid
        self.downsample = int(downsample)
        self.quantize = bool(quantize)
        self.initial_evaluator = evaluator
        self.synthetic = bool(synthetic)
        self.meta = dict(meta or {})
        self.field_label = str(field_label)
        self.frames: list[np.ndarray] = []
        self.fields: list[np.ndarray | None] = []
        self.scenes: list[tuple[int, SceneSpec]] = []
        self.rows: list[dict] = []
        self.events: list[Event] = []
        # density not yet paired with a row; None as the array: read from the session when needed
        self._pending: tuple[np.ndarray | None, Any] | None = None

    def start(self, session: Any) -> None:
        """Keep the density before the first step (call before `session.step()`)."""
        self._pending = (_to_numpy(session.rho), session)

    def set_scene(self, spec: SceneSpec) -> None:
        """The conditions from the next recorded step on (replaces a scene set at that step)."""
        if not isinstance(spec, SceneSpec):
            raise ValueError(f"a scene must be a SceneSpec, got {type(spec).__name__}")
        at = len(self.frames)
        self.scenes = [(a, s) for a, s in self.scenes if a != at] + [(at, spec)]

    def _kept(self, it: int) -> bool:
        return it % self.every == 0

    def __call__(self, session: Any, row: dict) -> None:
        it = row.get("iteration")
        it = it if isinstance(it, int) and not isinstance(it, bool) else self._calls
        self._calls += 1
        if self._pending is None or (self._pending[0] is None and self._kept(it)):
            # no density from before this step: the first frame shows the one after it
            self._pending = (_to_numpy(session.rho), session)
        before, sess = self._pending
        if self._kept(it):
            self.record(before, row, session=sess)
        # the density after this step is the one the next step evaluates: read it only if that
        # step is kept
        self._pending = (_to_numpy(session.rho) if self._kept(it + 1) else None, session)
        self._next = it + 1

    def _left_over(self) -> tuple[np.ndarray, dict, Any] | None:
        """The density the pairing still holds (after the last step) and its row, or None."""
        if self._pending is None:
            return None
        rho, sess = self._pending
        if rho is None:
            rho = _to_numpy(sess.rho)
        last = self.rows[-1] if self.rows else {}
        it = self._next if self._next is not None else last.get("iteration")
        it = it + 1 if self._next is None and isinstance(it, int) else it
        row = {"after_last_step": True}
        if isinstance(it, int):
            row["iteration"] = it
        return rho, row, sess

    def flush(self) -> None:
        """Store the density left over by the callback pairing (after the last step)."""
        left = self._left_over()
        self._pending = None
        if left is not None:
            rho, row, sess = left
            self.record(rho, row, session=sess)

    def record(self, rho: Any, row: dict, session: Any = None, field: Any = None) -> None:
        """Store one step: `rho` is the density the numbers in `row` were computed on; `field`
        an optional per-cell scalar of the same step and shape."""
        frame, f, row = self._entry(rho, row, session, field)
        self.frames.append(frame)
        self.fields.append(f)
        self.rows.append(row)

    def _entry(self, rho: Any, row: dict, session: Any, field: Any):
        """(stored density, stored field or None, JSON row) of one step, not yet stored."""
        a = _to_numpy(rho)
        if a.ndim != 3:
            raise ValueError(f"density must be 3-D, got shape {a.shape}")
        if self.grid is None:
            self.grid = _grid_from(session, a.shape)
        if tuple(a.shape) != tuple(self.grid.shape):
            raise ValueError(f"density shape {a.shape} does not match grid {self.grid.shape}")
        a = np.clip(block_mean(a, self.downsample), 0.0, 1.0)
        if field is not None:
            f = _to_numpy(field)
            if f.shape != tuple(self.grid.shape):
                raise ValueError(f"field shape {f.shape} does not match grid {self.grid.shape}")
            # float32: a strain-energy density can sit far below float16's smallest normal
            f = block_mean(f, self.downsample).astype(np.float32)
        else:
            f = None
        if self.quantize:
            frame = np.round(a * 255.0).astype(np.uint8)
        else:
            frame = a.astype(np.float16)
        return frame, f, _jsonable(dict(row))

    def mark(
        self,
        kind: str,
        label: str = "",
        *,
        rho: Any = None,
        evidence: dict | None = None,
        step: int | None = None,
        scene: SceneSpec | None = None,
        **data: Any,
    ) -> Event:
        """Note an event between the last recorded step and the next one.

        "verified" needs proof: `rho`, the design FEM evaluated (e.g. the thresholded one),
        `evidence`, that FEM evaluation (see `fem_evidence`), and `step`, the recorded step
        whose design it came from. An evaluation that reports the design as not connected is
        refused. Mark "verified" at the end of a run: it stores the callback's pending density
        first, so steps recorded after it lose the one-step pairing. The design is stored as one
        more step whose row holds the evidence's own volume and no optimiser objective, so the
        video shows what was checked with its own numbers. A "caption" in `data` replaces the
        default caption of the video (not for "verified" or "evaluator" events). `scene` (for
        "conditions" only) holds the new conditions from this mark on (`set_scene`); the video
        then highlights what changed and captions it from the data.
        """
        data = dict(data)
        if scene is not None:
            if kind != CONDITIONS:
                raise ValueError(f"scene belongs to a '{CONDITIONS}' mark only, not {kind!r}")
            self.set_scene(scene)
        if kind == VERIFIED:
            self.flush()  # the design after the last step is the one usually thresholded
            if not self.frames:
                raise ValueError("'verified' before anything was recorded")
            if rho is None or evidence is None or step is None:
                raise ValueError("'verified' needs rho (the evaluated design), evidence and step")
            if not 0 <= int(step) < len(self.frames):
                raise ValueError(f"step {step} is not a recorded step (0..{len(self.frames) - 1})")
            ev = fem_evidence(evidence)
            source = self.rows[int(step)]
            row = {"verified": True, "marked": VERIFIED, "verified_step": int(step)}
            if source.get("iteration") is not None:
                row["iteration"] = source["iteration"]
            if "volume" in ev:
                row["volume"] = ev["volume"]
            self.record(rho, row)
            data.update(evidence=ev, step=int(step))
        elif rho is not None or evidence is not None or step is not None:
            raise ValueError("rho, evidence and step belong to a 'verified' mark only")
        e = Event(at=len(self.frames), kind=str(kind), label=str(label), data=_jsonable(data))
        self.events.append(e)
        return e

    def recording(self) -> Recording:
        self.flush()
        return self._build(self.frames, self.fields, self.rows)

    def snapshot(self) -> Recording:
        """The recording so far, the density the pairing holds included as the last step (as
        `recording()` would store it), without ending the pairing: the run records on."""
        frames, fields, rows = list(self.frames), list(self.fields), list(self.rows)
        left = self._left_over()
        if left is not None:
            frame, f, row = self._entry(left[0], left[1], left[2], None)
            frames.append(frame)
            fields.append(f)
            rows.append(row)
        return self._build(frames, fields, rows)

    @classmethod
    def continuing(cls, rec: Recording, step: int, **kwargs: Any) -> RunRecorder:
        """A recorder that goes on, at optimiser step `step`, from a saved recording of the same
        run: it keeps the leading recorded steps whose rows are optimiser steps before `step`
        (not the density after the last step, nor a verified design) and the events between
        them (not those marked after the last of them, which end the earlier call). Grid,
        downsampling, storage, evaluator, synthetic flag, meta and scenes come from the
        recording; `kwargs` (e.g. `every`) go to the constructor. Call `start(session)` at the
        restored session next, as for a new run."""
        meta = dict(rec.meta)
        grid = GridMeta.from_json(meta.pop("source_grid")) if "source_grid" in meta else rec.grid
        factor = int(meta.pop("downsample", 1))
        label = meta.pop("field_label", "strain-energy density")
        self = cls(
            grid,
            downsample=factor,
            quantize=rec.densities.dtype == np.uint8,
            evaluator=rec.initial_evaluator,
            synthetic=rec.synthetic,
            meta=meta,
            field_label=label,
            **kwargs,
        )
        kept = 0
        for r in rec.rows:
            it = r.get("iteration")
            if r.get("after_last_step") or r.get("verified") or not isinstance(it, int):
                break
            if it >= step:
                break
            kept += 1
        self.frames = [rec.densities[i] for i in range(kept)]
        self.fields = [rec.field(i) for i in range(kept)]
        self.rows = [dict(r) for r in rec.rows[:kept]]
        # an event at `kept` was marked after the last kept step: it ends the earlier call
        self.events = [e for e in rec.events if e.at < kept and e.kind != VERIFIED]
        self.scenes = [(a, s) for a, s in rec.scenes if a <= kept]
        self._calls = int(step)
        self._next = int(step)
        return self

    def _build(self, frames, fields, rows) -> Recording:
        if not frames:
            raise ValueError("nothing recorded")
        g = self.grid
        f = self.downsample
        fields_in = fields
        fields = None
        if any(x is not None for x in fields_in):
            nan = np.full(frames[0].shape, np.nan, dtype=np.float32)
            fields = np.stack([nan if x is None else x for x in fields_in])
        meta = {**self.meta, "source_grid": g.to_json(), "downsample": f}
        if fields is not None:
            meta["field_label"] = self.field_label
        stored = GridMeta(
            shape=tuple(int(n) for n in frames[0].shape),
            h=g.h * f,
            origin=g.origin,
            units=g.units,
        )
        return Recording(
            grid=stored,
            densities=np.stack(frames),
            rows=list(rows),
            events=list(self.events),
            synthetic=self.synthetic,
            initial_evaluator=self.initial_evaluator,
            meta=meta,
            scenes=sorted(self.scenes, key=lambda x: x[0]),
            fields=fields,
        )

    def save(self, path: str | Path) -> Path:
        return save(self.recording(), path)


def _grid_from(session: Any, shape: tuple[int, ...]) -> GridMeta:
    dom = getattr(session, "domain", None)
    h = getattr(dom, "h_mm", None)
    origin = getattr(dom, "origin_mm", None)
    if h is None or origin is None:
        return GridMeta(shape=tuple(shape))
    return GridMeta(shape=tuple(shape), h=float(h), origin=tuple(float(o) for o in origin))


def save(rec: Recording, path: str | Path) -> Path:
    path = Path(path)
    if path.suffix != ".npz":
        path = path.with_suffix(".npz")
    path.parent.mkdir(parents=True, exist_ok=True)
    meta = {
        "format": FORMAT,
        "synthetic": bool(rec.synthetic),
        "grid": rec.grid.to_json(),
        "rows": rec.rows,
        "events": [
            {"at": e.at, "kind": e.kind, "label": e.label, "data": e.data} for e in rec.events
        ],
        "initial_evaluator": rec.initial_evaluator,
        "meta": rec.meta,
        "scenes": [],
    }
    arrays = {"densities": rec.densities}
    for i, (at, spec) in enumerate(rec.scenes):
        smeta, sarrays = spec.to_record()
        meta["scenes"].append({"at": int(at), "spec": smeta})
        arrays.update({f"scene{i}_{k}": v for k, v in sarrays.items()})
    if rec.fields is not None:
        arrays["fields"] = rec.fields
    np.savez_compressed(path, **arrays, meta=np.array(json.dumps(meta)))
    return path


def load(path: str | Path) -> Recording:
    with np.load(Path(path), allow_pickle=False) as z:
        densities = z["densities"]
        meta = json.loads(str(z["meta"]))
        arrays = {k: z[k] for k in z.files if k.startswith("scene") or k == "fields"}
    if meta.get("format") not in READABLE:
        raise ValueError(f"{path}: not a {FORMAT} file (format {meta.get('format')!r})")
    if not isinstance(meta.get("synthetic"), bool):
        raise ValueError(f"{path}: the recording does not say whether it is synthetic")
    scenes = []
    for i, s in enumerate(meta.get("scenes", [])):
        prefix = f"scene{i}_"
        own = {k[len(prefix) :]: v for k, v in arrays.items() if k.startswith(prefix)}
        scenes.append((int(s["at"]), SceneSpec.from_record(s["spec"], own)))
    return Recording(
        grid=GridMeta.from_json(meta["grid"]),
        densities=densities,
        rows=meta["rows"],
        events=[Event(e["at"], e["kind"], e["label"], e.get("data", {})) for e in meta["events"]],
        synthetic=meta["synthetic"],
        initial_evaluator=meta.get("initial_evaluator", "unknown"),
        meta=meta.get("meta", {}),
        scenes=scenes,
        fields=arrays.get("fields"),
    )
