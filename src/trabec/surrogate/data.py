"""Training trajectories for the tiny CPU ensemble (P0.5 plan, Task 9).

A trajectory is one tuned FEM optimisation (`FemEvaluator` with its defaults: multigrid, warm
start, loose-then-tight tolerance) on a training variant. Every `every`-th step keeps:

* rho: the physical density the evaluator saw, (nx, ny, nz), stored as float16 (in [0, 1]);
* target: the robust sensitivity dJ/drho / |J| at that density, float32 (the quantity the
  ensemble predicts; `trabec.surrogate.tiny`);
* J, the iteration and the solver tolerance of that step (an early step's label is only as good
  as its tolerance, 1e-2 by default).

Per trajectory, once: the static input fields (`input_fields`: design/solid/void masks, distances
to the supports and to the loads, the volume fraction), the design mask, the variant, the run's
wall and CPU seconds (data-generation cost per trajectory), and the `trabec.runtime.configure`
record of the process that ran it.

Training variants must be disjoint from the pre-registered calibration and evaluation splits
(`check_disjoint`). Variants are compared by what they resolve to, never by how a file is
written: each variant is built with the caller's `load` (defaults applied, overrides merged) and
identified by its effective `RunSettings` (every number as float) and a digest of the built
problem (`problem_digest`: grid, masks, loads, supports, cases, anchors, penalty names). A file
another file references (a mesh, an outline) therefore counts by what it builds, never by its
path, and a copy of a problem file, with defaults written out or omitted, is the same problem.
Provenance fields are excluded by name (`PROVENANCE`). The identity is not complete on its own:
the optimiser minimises J / J0 and the target is dJ/drho / |J|, so a problem scaled as a whole
(another E0 or k0, every load or every case weight times a constant, every length and h times
a constant) has another identity but the same trajectory. The behavioural fingerprint below
closes that class.

A training variant is refused when

1. it shares a key with a held-out one;
2. its settings are within `NEAR` of a held-out one's (volume fraction 1e-3, sigma 0.5 deg, k 1e-3,
   h 1e-3 relative; every other setting equal) and its own file, built with the held-out
   variant's exact settings, gives the held-out problem's digest;
3. a held-out variant with an undecided ("TBD...") override, built with the training variant's
   settings, gives the training variant's digest (disjointness cannot be shown then);
4. it behaves like a held-out variant (`fingerprint`): on the same grid (design shape), with
   its global optimiser scalars (`NEAR`: volume fraction, sigma, k) within reach of the held-out
   one's, its fingerprint has cosine >= `FINGERPRINT_COS` with the held-out fingerprint. A TBD
   held-out variant is fingerprinted as built with the training variant's settings, as in 3.

The fingerprint is the target of a recording's step 0: dJ/drho / |J| (`sensitivity_target`) of
the uniform design at the variant's volume fraction (filtered and projected as `optimize` does
at its first step), one tight FEM solve (`FINGERPRINT_TOL`) per variant, cached by identity. It
is blind to an overall scale, so it does what the identity cannot, but at the uniform design it
barely sees the scalars the optimiser applies later: measured on the toy problem, volume
fraction 0.25 against 0.3 gives cosine 0.9994, sigma 25 against 30 deg 0.99975, k 0.5 against
1 the same field. Those scalars are therefore compared by value (the gate above) and the
fingerprint only among variants whose scalars are near. h is not gated: it is not applied
later but sets the grid, and a file can rescale every length with it (every length and h times
s gives the same grid, masks and trajectory, since J scales by 1/s for every case). The
same-grid test separates one file's discretisations, and on the same grid the fingerprint sees
the filter radius in cells (lengths and h times 1.2 on the toy problem: cosine 0.9958). The
fingerprint does not see penalty weights (FEM only), so a variant that differs from a held-out
one only in a penalty weight is refused: the check errs towards refusing. It covers invariances
of the objective, not grid symmetries: a mirrored, rotated or padded copy compares cell by cell
with a low cosine or lands on another grid (no example param reaches one today).

A build that the loader refuses for its settings (`SettingsRefused`: this file cannot be built
with those settings) means "not that problem"; any other error, a plain ValueError included,
refuses.

Problems are built by the caller's `load` (the registry's `load_problem`): this module is generic
and never imports an example.

Layout of `out`: one `<key with "/" as "__">.pt` per variant (written atomically) and
`manifest.json` listing them in the order given, with each file's sha256. A call resumes: an
existing file is reused only if its variant, its resolved identity and its recording settings
(`every`, `max_iter`, `precond`, and the `smoke` flag and `prereg_sha256` of `meta`) equal the
current call's; any difference refuses (ValueError), so a smoke file is never certified by a
later committed run.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass, fields
from pathlib import Path

import numpy as np
import torch
import yaml
from scipy import ndimage

from trabec import runtime
from trabec.hybrid.verdict import Variant, is_tbd
from trabec.problem.problem import Problem
from trabec.problem.spec import RunSettings, SettingsRefused
from trabec.topopt.density import physical_density
from trabec.topopt.optimize import Evaluation, FemEvaluator, OptConfig, optimize

MANIFEST = "manifest.json"
FORMAT = "trabec.trajectories/1"
# channel order of `input_fields` (rho is prepended by the model inputs, see `model_input`)
STATIC_CHANNELS = ("design", "solid", "void", "dist_fixed", "dist_load", "volume_fraction")
IN_CHANNELS = 1 + len(STATIC_CHANNELS)

Loader = Callable[..., Problem]  # load(path, **overrides) -> Problem
# settings a training variant must keep this far from a held-out one (all others must differ):
# absolute tolerances, and relative ones in NEAR_REL (rule 2; the fingerprint gate, rule 4, uses
# NEAR only)
NEAR = {"volume_fraction": 1e-3, "direction_sigma_deg": 0.5, "k": 1e-3}
NEAR_REL = {"h_mm": 1e-3}
# what an identity leaves out: provenance and comparison data that do not change the optimisation
# (Problem.reference: a conventional design to compare against; Problem.credits: attribution;
# RunSettings.material.source: where the material values come from)
PROVENANCE = ("Problem.reference", "Problem.credits", "RunSettings.material.source")
# a training variant whose fingerprint has at least this cosine with a held-out variant's (same
# grid, settings within NEAR) behaves like it and is refused. Exact scale copies give
# 1 - 1e-8 or closer; genuinely different settings or loads lie below (module docstring)
FINGERPRINT_COS = 0.999
FINGERPRINT_TOL = 1e-8  # relative residual of the fingerprint's FEM solves


def _cells_touching(nodes: torch.Tensor) -> np.ndarray:
    """(nx, ny, nz) bool: cells with at least one of their 8 corner nodes in `nodes`."""
    n = nodes.numpy()
    out = np.zeros(tuple(s - 1 for s in n.shape), dtype=bool)
    for dx in (0, 1):
        for dy in (0, 1):
            for dz in (0, 1):
                out |= n[dx : dx + out.shape[0], dy : dy + out.shape[1], dz : dz + out.shape[2]]
    return out


def _distance(cells: np.ndarray, h_mm: float, diag_mm: float) -> np.ndarray:
    """Euclidean distance (mm) from each cell centre to the nearest marked cell, / grid diagonal."""
    if not cells.any():
        return np.ones(cells.shape)
    return ndimage.distance_transform_edt(~cells) * h_mm / diag_mm


def input_fields(problem: Problem) -> torch.Tensor:
    """(len(STATIC_CHANNELS), nx, ny, nz) float32 static inputs of a problem.

    The masks as 0/1; the distances from every cell to the cells touching a fixed node and to the
    cells touching a loaded node (any basis load), in units of the grid diagonal so that they lie
    in [0, 1] at any cell size; the volume fraction as a constant channel. No sparse load-point
    channel (spec, surrogate inputs)."""
    d = problem.domain
    shape = tuple(d.design.shape)
    diag = d.h_mm * math.sqrt(sum(n * n for n in shape))
    fixed = _cells_touching(problem.basis.fixed.cpu())
    loaded = _cells_touching((problem.basis.F.abs().sum(dim=(0, 1)) != 0).cpu())
    chans = [
        d.design.cpu().numpy(),
        d.solid.cpu().numpy(),
        d.void.cpu().numpy(),
        _distance(fixed, d.h_mm, diag),
        _distance(loaded, d.h_mm, diag),
        np.full(shape, problem.settings.volume_fraction),
    ]
    return torch.from_numpy(np.stack([c.astype(np.float32) for c in chans]))


def model_input(rho: torch.Tensor, static: torch.Tensor) -> torch.Tensor:
    """(B, IN_CHANNELS, nx, ny, nz) float32 from rho (B, nx, ny, nz) or (nx, ny, nz)."""
    rho = rho.detach().float()
    if rho.ndim == 3:
        rho = rho[None]
    s = static.float().to(rho.device).expand(rho.shape[0], *static.shape)
    return torch.cat([rho[:, None], s], dim=1)


def sensitivity_target(ev: Evaluation) -> torch.Tensor:
    """dJ/drho / |J| (float32), the ensemble's prediction target."""
    J = abs(float(ev.J))
    if not (math.isfinite(J) and J > 0.0):
        raise ValueError(f"cannot normalise the sensitivity by |J| = {J}")
    return (ev.dJ_drho.detach().double() / J).float().cpu()


def plain(obj):
    """JSON-normalised copy (e.g. the runtime record, whose torch version is a str subclass), so
    files load with `torch.load(weights_only=True)`."""
    return json.loads(json.dumps(obj, default=str))


def file_name(key: str) -> str:
    return key.replace("/", "__") + ".pt"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_training_list(path: Path) -> tuple[Variant, ...]:
    """Training variants from a yaml `variants: [{key, problem, overrides}, ...]` (strict keys;
    overrides are numeric RunSettings fields), each with split "training"."""
    raw = yaml.safe_load(Path(path).read_text())
    if not isinstance(raw, dict) or set(raw) != {"variants"}:
        raise ValueError(f"{path}: expected exactly the top-level key 'variants'")
    if not isinstance(raw["variants"], list) or not raw["variants"]:
        raise ValueError(f"{path}: 'variants' must be a non-empty list")
    fields_ok = {f.name for f in fields(RunSettings)}
    out = []
    for i, v in enumerate(raw["variants"]):
        if not isinstance(v, dict) or set(v) != {"key", "problem", "overrides"}:
            raise ValueError(f"{path}: variants[{i}] needs exactly key, problem, overrides")
        ov = v["overrides"]
        if not isinstance(ov, dict) or set(ov) - fields_ok:
            raise ValueError(f"{path}: variants[{i}].overrides must be RunSettings fields")
        for k, val in ov.items():
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                raise ValueError(f"{path}: variants[{i}].overrides.{k} must be a number")
        out.append(Variant(str(v["key"]), Path(v["problem"]), dict(ov), "training"))
    return tuple(out)


def _normal(obj):
    """Numbers as float (bools kept), mappings with sorted keys, recursively: one spelling."""
    if isinstance(obj, bool) or obj is None or isinstance(obj, str):
        return obj
    if isinstance(obj, (int, float)):
        return float(obj)
    if isinstance(obj, dict):
        return {str(k): _normal(obj[k]) for k in sorted(obj, key=str)}
    if isinstance(obj, (list, tuple)):
        return [_normal(v) for v in obj]
    return str(obj)


def _digest(obj) -> str:
    return hashlib.sha256(json.dumps(_normal(obj), sort_keys=True).encode()).hexdigest()


def _settings_key(settings: RunSettings) -> dict:
    d = _normal(asdict(settings))
    d["material"].pop("source", None)  # PROVENANCE
    return d


def _tensor_digest(h, t: torch.Tensor) -> None:
    t = t.detach().cpu().contiguous()
    t = t.to(torch.float64) if t.is_floating_point() else t
    h.update(f"{t.dtype}{tuple(t.shape)}".encode())
    h.update(t.numpy().tobytes())


def problem_digest(problem: Problem) -> str:
    """sha256 of everything of a built problem the optimisation sees: name, effective settings
    (without `PROVENANCE`), grid (masks, h, origin), basis loads and supports, cases, anchors and
    penalty names. Not `reference` or `credits`."""
    h = hashlib.sha256()
    d = problem.domain
    head = {"name": problem.name, "settings": _settings_key(problem.settings),
            "h_mm": d.h_mm, "origin_mm": list(d.origin_mm), "loads": list(problem.basis.names),
            "anchors": sorted(problem.anchors),
            "penalties": [p.name for p in problem.penalties]}  # fmt: skip
    h.update(json.dumps(_normal(head), sort_keys=True).encode())
    for t in (d.design, d.solid, d.void, problem.basis.F, problem.basis.fixed):
        _tensor_digest(h, t)
    for name in sorted(problem.anchors):
        _tensor_digest(h, problem.anchors[name])
    for c in problem.cases:
        h.update(json.dumps(_normal({"name": c.name, "weight": c.weight,
                                     "direction": None if c.direction is None
                                     else asdict(c.direction)})).encode())  # fmt: skip
        _tensor_digest(h, c.mean)
        _tensor_digest(h, c.cov)
        if c.scenarios is not None:
            _tensor_digest(h, c.scenarios.probs)
            _tensor_digest(h, c.scenarios.coeffs)
    return h.hexdigest()


@dataclass(frozen=True)
class Identity:
    name: str  # the problem's name (its example, or the scene's)
    settings: dict  # effective RunSettings, normalised, without PROVENANCE
    content: str  # problem_digest of the built variant

    @property
    def digest(self) -> str:
        return _digest({"name": self.name, "settings": self.settings, "content": self.content})


def _all_settings(settings: RunSettings) -> dict:
    """Every RunSettings field as an override (builds a file with exactly these settings)."""
    return {f.name: getattr(settings, f.name) for f in fields(RunSettings)}


class _Builds:
    """Built problems by (resolved path, overrides), so each is built once per check, and their
    fingerprints by identity (once per process)."""

    def __init__(self, load: Loader, root: Path):
        self.load, self.root = load, Path(root)
        self._cache: dict[tuple, Problem | None] = {}

    def path(self, v: Variant) -> Path:
        return (self.root / v.problem).resolve()

    def build(self, path: Path, overrides: dict, *, strict: bool = True) -> Problem | None:
        """The problem, or (not `strict`) None if the loader refuses these settings for this
        file (`SettingsRefused`). Any other error, a plain ValueError included, is a failed
        check and refuses (ValueError)."""
        key = (str(path), json.dumps(_normal(overrides), sort_keys=True, default=str))
        if key not in self._cache:
            try:
                self._cache[key] = self.load(path, **overrides)
            except SettingsRefused:
                if strict:
                    raise
                self._cache[key] = None  # this file cannot be built with these settings
            except Exception as err:
                raise ValueError(
                    f"disjointness check failed building {path} with {overrides} "
                    f"({type(err).__name__}: {err}); refusing"
                ) from err
        return self._cache[key]

    def identity(self, v: Variant) -> tuple[Identity, Problem]:
        p = self.build(self.path(v), dict(v.overrides))
        return identity_of(p), p

    @staticmethod
    def fingerprint(ident: Identity, problem: Problem) -> torch.Tensor:
        """`fingerprint(problem)`, cached in this process by identity (which covers everything
        the fingerprint depends on); any error refuses."""
        if ident.digest not in _PRINTS:
            try:
                f = fingerprint(problem)
            except Exception as err:
                raise ValueError(
                    f"disjointness check failed: no fingerprint for {problem.name} "
                    f"({type(err).__name__}: {err}); refusing"
                ) from err
            if len(_PRINTS) >= 256:
                _PRINTS.clear()
            _PRINTS[ident.digest] = f
        return _PRINTS[ident.digest]


_PRINTS: dict[str, torch.Tensor] = {}  # fingerprints by Identity.digest (`_Builds.fingerprint`)


def identity_of(problem: Problem) -> Identity:
    return Identity(problem.name, _settings_key(problem.settings), problem_digest(problem))


def variant_identity(v: Variant, root: Path, load: Loader) -> Identity:
    """What `v` resolves to (module docstring), built with `load`."""
    return _Builds(load, root).identity(v)[0]


def fingerprint(problem: Problem) -> torch.Tensor:
    """(nx, ny, nz) float64: dJ/drho / |J| of the uniform design at the problem's volume fraction,
    filtered and projected as `optimize`'s first step does (`OptConfig` defaults), from a cold
    FEM solve to `FINGERPRINT_TOL`. Invariant to an overall scale of stiffness, loads or case
    weights (module docstring)."""
    cfg, d = OptConfig(), problem.domain
    radius = max(cfg.radius_mm, 2.0 * d.h_mm)
    uniform = torch.where(d.design, problem.settings.volume_fraction, 0.0).to(torch.float64)
    with torch.no_grad():
        rho = physical_density(uniform, d, radius, cfg.beta_schedule[0][1])
    fem = FemEvaluator(d, problem.basis, problem.cases, problem.settings, warm_start=False,
                       tol_schedule=((0, FINGERPRINT_TOL),))  # fmt: skip
    ev = fem.evaluate(rho, 0)
    if not ev.info["converged"]:
        raise RuntimeError(f"fingerprint solve did not reach {FINGERPRINT_TOL}")
    return sensitivity_target(ev).double()


def fingerprint_cos(a: torch.Tensor, b: torch.Tensor) -> float:
    """Cosine of two fingerprints (raw, over every cell); NaN-free: two zero fields give 1, one
    zero field 0."""
    a, b = a.double().flatten(), b.double().flatten()
    na, nb = float(a.norm()), float(b.norm())
    if na == 0.0 or nb == 0.0:
        return 1.0 if na == nb else 0.0
    return float(a @ b) / (na * nb)


def _close(k: str, x: float, y: float) -> bool:
    if k in NEAR:
        return abs(x - y) < NEAR[k]
    return abs(x - y) < NEAR_REL[k] * max(abs(x), abs(y))


def _near(a: dict, b: dict) -> bool:
    """Settings within NEAR / NEAR_REL, every other setting equal."""
    if set(a) != set(b):
        return False
    return all(_close(k, a[k], b[k]) if k in NEAR or k in NEAR_REL else a[k] == b[k] for k in a)


def _near_explicit(a: dict, b: dict) -> bool:
    """The global optimiser scalars (`NEAR` keys: volume fraction, sigma, k) within reach; the
    rest is left to the fingerprint. Not h: a file can rescale every length with it, and the
    same-grid test already separates one file's discretisations (module docstring)."""
    return all(_close(k, a[k], b[k]) for k in NEAR)


def check_disjoint(train: Sequence[Variant], held_out: Sequence[Variant], root: Path,
                   load: Loader) -> None:  # fmt: skip
    """ValueError if a training variant shares a key with a held-out one, resolves to a held-out
    problem (settings within `NEAR` / `NEAR_REL` and the same built problem at the held-out
    settings), would be a held-out variant with TBD overrides (the held-out file built at the
    training settings gives the same problem), behaves like a held-out variant (`fingerprint`
    cosine >= `FINGERPRINT_COS` on the same grid with vf, sigma and k within `NEAR`), or if two
    training variants share a key (module docstring). Every problem is built with `load`; the
    identity tests run for every variant before the first fingerprint is solved."""
    keys = [v.key for v in train]
    dup = sorted({k for k in keys if keys.count(k) > 1})
    if dup:
        raise ValueError(f"training variants repeat keys {dup}")
    builds = _Builds(load, root)
    held_keys = {v.key for v in held_out}
    undecided, held = [], []
    for v in held_out:
        if any(is_tbd(x) for x in v.overrides.values()):
            undecided.append(v)
        else:
            held.append((v, *builds.identity(v)))
    # (training variant, its identity and problem, held-out key or TBD variant, its identity and
    # problem): compared by fingerprint once every identity test has passed
    pairs = []
    for v in train:
        if v.key in held_keys:
            raise ValueError(f"training variant {v.key!r} is a held-out (prereg) variant")
        ident, problem = builds.identity(v)
        shape = tuple(problem.domain.design.shape)
        path = builds.path(v)
        for h, h_ident, h_problem in held:
            if tuple(h_problem.domain.design.shape) == shape and _near_explicit(
                h_ident.settings, ident.settings
            ):
                pairs.append((v, ident, problem, h.key, h_ident, h_problem))
            if h_ident.name != ident.name or not _near(h_ident.settings, ident.settings):
                continue
            # this file at exactly the held-out settings: is it the held-out problem?
            p = builds.build(path, _all_settings(h_problem.settings), strict=False)
            if p is not None and problem_digest(p) == h_ident.content:
                raise ValueError(
                    f"training variant {v.key!r} is the held-out (prereg) variant {h.key!r} or "
                    f"within {NEAR} / relative {NEAR_REL} of it"
                )
        for h in undecided:
            p = builds.build(builds.path(h), _all_settings(problem.settings), strict=False)
            if p is None:
                continue
            if problem_digest(p) == ident.content:
                raise ValueError(_tbd_message(v, h))
            if tuple(p.domain.design.shape) == shape:
                pairs.append((v, ident, problem, h, identity_of(p), p))
    for v, ident, problem, h, h_ident, h_problem in pairs:
        c = fingerprint_cos(builds.fingerprint(ident, problem),
                            builds.fingerprint(h_ident, h_problem))  # fmt: skip
        if c < FINGERPRINT_COS:
            continue
        if isinstance(h, Variant):  # a TBD held-out variant built at the training settings
            raise ValueError(_tbd_message(v, h) + f" (fingerprint cosine {c:.9f})")
        raise ValueError(
            f"training variant {v.key!r} behaves like the held-out (prereg) variant {h!r}: "
            f"fingerprint cosine {c:.9f} >= {FINGERPRINT_COS} on the same grid with settings "
            f"within {NEAR} (a scaled copy of it?)"
        )


def _tbd_message(v: Variant, h: Variant) -> str:
    return (
        f"training variant {v.key!r}: a held-out variant of {h.problem} ({h.key!r}) still has a "
        "TBD override, so disjointness from the prereg splits cannot be shown; freeze the prereg "
        "first"
    )


class _Capture:
    """Evaluator wrapper that keeps the last (rho, Evaluation) for the recording callback."""

    def __init__(self, inner: FemEvaluator):
        self.inner, self.settings = inner, inner.settings
        self.last: tuple[torch.Tensor, Evaluation] | None = None

    def evaluate(self, rho: torch.Tensor, iteration: int) -> Evaluation:
        ev = self.inner.evaluate(rho, iteration)
        self.last = (rho.detach().clone(), ev)
        return ev


@dataclass(frozen=True)
class _Job:
    variant: Variant
    path: Path
    root: Path
    load: Loader
    every: int
    max_iter: int | None
    precond: str
    identity: Identity
    recording: dict  # what a resumed file must match (`_recording`)


def _recording(every: int, max_iter: int | None, precond: str, meta: dict | None) -> dict:
    meta = meta or {}
    keep = {"every": every, "max_iter": max_iter, "precond": precond,
            "smoke": meta.get("smoke"), "prereg_sha256": meta.get("prereg_sha256")}  # fmt: skip
    return _normal(keep)


def _variant_record(v: Variant) -> dict:
    return {"key": v.key, "problem": str(v.problem), "overrides": dict(v.overrides)}


def _check_reuse(path: Path, job: _Job) -> None:
    """ValueError unless the existing file at `path` was recorded for the same variant, identity
    and recording settings as `job`."""
    head = torch.load(path, weights_only=True)
    want = {"variant": _normal(_variant_record(job.variant)), "identity": job.identity.digest,
            "recording": job.recording}  # fmt: skip
    got = {"variant": _normal(head.get("variant")), "identity": head.get("identity"),
           "recording": head.get("recording")}  # fmt: skip
    diff = sorted(k for k in want if want[k] != got[k])
    if diff:
        raise ValueError(
            f"{path}: an existing trajectory differs from this call in {diff} (file "
            f"{ {k: got[k] for k in diff} }, now { {k: want[k] for k in diff} }); record into a "
            "fresh folder"
        )


def _record_one(job: _Job) -> str:
    """Run one variant and write its trajectory file; returns the file name."""
    record = plain(runtime.record())
    v = job.variant
    problem = job.load(job.root / v.problem, **v.overrides)
    fem = FemEvaluator(problem.domain, problem.basis, problem.cases, problem.settings,
                       precond=job.precond)  # fmt: skip
    cap = _Capture(fem)
    rho, target, J, its, tols = [], [], [], [], []

    def keep(session, row) -> None:
        it = row["iteration"]
        if it % job.every:
            return
        r, ev = cap.last
        rho.append(r.to(torch.float16).cpu())
        target.append(sensitivity_target(ev))
        J.append(float(ev.J))
        its.append(it)
        tols.append(float(ev.info["tol"]))

    cfg = OptConfig() if job.max_iter is None else OptConfig(max_iter=job.max_iter)
    wall0, cpu0 = time.perf_counter(), time.process_time()
    res = optimize(problem.domain, problem.settings, cap, cfg, callback=keep,
                   penalties=problem.penalties)  # fmt: skip
    wall, cpu = time.perf_counter() - wall0, time.process_time() - cpu0
    data = {
        "format": FORMAT,
        "key": v.key,
        "variant": _variant_record(v),
        "identity": job.identity.digest,
        "settings": job.identity.settings,
        "recording": job.recording,
        "static": input_fields(problem),
        "static_channels": list(STATIC_CHANNELS),
        "design": problem.domain.design.cpu().clone(),
        "rho": torch.stack(rho),
        "target": torch.stack(target),
        "J": torch.tensor(J, dtype=torch.float64),
        "iteration": torch.tensor(its, dtype=torch.int64),
        "tol": torch.tensor(tols, dtype=torch.float64),
        "every": job.every,
        "n_steps": len(res.history),
        "converged_at": res.converged_at,
        "converged_by": res.converged_by,
        "precond": job.precond,
        "seconds_wall": wall,
        "seconds_cpu": cpu,
        "runtime": record,
    }
    tmp = job.path.with_suffix(".tmp")
    torch.save(data, tmp)
    os.replace(tmp, job.path)
    return job.path.name


def _init_worker() -> None:
    runtime.configure(threads=1)


def record_trajectories(
    variants: Sequence[Variant],
    out: Path,
    *,
    every: int = 2,
    jobs: int = 1,
    load: Loader,
    held_out: Sequence[Variant] = (),
    root: Path = Path("."),
    max_iter: int | None = None,
    precond: str = "mg",
    meta: dict | None = None,
) -> None:
    """Tuned FEM runs on training variants; one trajectory file per variant (module docstring).

    `held_out` are the prereg variants (both splits); `check_disjoint` must pass. `root` is the
    directory problem paths are relative to. `jobs` > 1 runs variants in that many one-thread
    processes (`load` must then be picklable, e.g. the registry's `load_problem`). `max_iter`
    bounds each run (default: `OptConfig`'s). `meta` goes into the manifest unchanged (e.g. the
    sha256 of the training list and the prereg, and whether they were committed); its `smoke`
    and `prereg_sha256` also go into every file and must match on resume."""
    if every < 1 or jobs < 1:
        raise ValueError(f"every and jobs must be >= 1, got every={every}, jobs={jobs}")
    check_disjoint(variants, held_out, root, load)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    recording = _recording(every, max_iter, precond, meta)
    todo = []
    for v in variants:
        ident = variant_identity(v, root, load)
        job = _Job(v, out / file_name(v.key), Path(root), load, every, max_iter, precond, ident,
                   recording)  # fmt: skip
        if job.path.exists():
            _check_reuse(job.path, job)
        else:
            todo.append(job)
    if jobs == 1:
        for job in todo:
            _record_one(job)
    else:
        with ProcessPoolExecutor(max_workers=jobs, initializer=_init_worker) as pool:
            list(pool.map(_record_one, todo))
    entries = []
    for v in variants:
        path = out / file_name(v.key)
        head = torch.load(path, weights_only=True)
        entries.append({
            "key": v.key, "file": path.name, "sha256": sha256(path),
            "n_kept": int(head["rho"].shape[0]), "n_steps": head["n_steps"],
            "seconds_wall": head["seconds_wall"], "seconds_cpu": head["seconds_cpu"],
            "runtime": head["runtime"],
        })  # fmt: skip
    manifest = {"format": FORMAT, "every": every, "precond": precond, "max_iter": max_iter,
                "meta": meta or {}, "trajectories": entries}  # fmt: skip
    (out / MANIFEST).write_text(json.dumps(manifest, indent=2) + "\n")


def load_manifest(data: Path) -> dict:
    manifest = json.loads((Path(data) / MANIFEST).read_text())
    if manifest.get("format") != FORMAT:
        raise ValueError(f"{data}: not a trajectory folder (format {manifest.get('format')!r})")
    return manifest


def load_trajectory(data: Path, entry: dict, *, verify: bool = True) -> dict:
    """One trajectory file of a manifest entry; ValueError if its sha256 no longer matches."""
    path = Path(data) / entry["file"]
    if verify and sha256(path) != entry["sha256"]:
        raise ValueError(f"{path}: sha256 differs from the manifest")
    return torch.load(path, weights_only=True)
