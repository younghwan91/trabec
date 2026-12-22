"""The pre-registered P0.5 decision table: the prereg file and `decide()`.

`experiments/p05/prereg.yaml` fixes the variants, the error grid, the seeds and the thresholds
before any run. `load_prereg` reads it with strict keys and, by default, refuses a file whose
`status` is not "frozen": a run may only start from a frozen pre-registration. Inspection
(tests, review) passes `frozen=False`. `frozen_by` names who froze it and when ("owner
2026-12-21"); it is null while the file is proposed and required once it is frozen. A value
still to be decided is written as a string starting with "TBD" (e.g. "TBD_after_P0"): a proposed
file may hold them, a frozen file may not, and a run refuses any file that still has one.
`controller_ruling` records, one line each, how cases the plan's table leaves open are decided.

Definitions (evaluation split, frozen cadence and FEM settings, realistic error preset, q = 0.05):

* `S(v) = T_base*(v) / T_hyb(v)`, the seed mean per variant; 0 if a run did not finish or missed
  the quality bar `J_bin <= (1 + quality_tol) J_ref` (failed runs are never dropped).
* A level passes when the median of S over variants is >= `speedup` and at least
  `quality_share` of the variants meet the quality bar.
* `cos*` (`required_cosine`): walking the levels from the highest cosine median down, the lowest
  cosine median reached while every level so far passes (monotone envelope); None if the highest
  level fails.
* The preview passes when the median of T_preview / T_base* is <= `preview_ratio`, at least
  `quality_share` of the variants have `J_bin <= (1 + preview_quality_tol) J_ref`, and the median
  IoU with the strongest baseline's design is >= `preview_iou`.

Tiers, first match wins:

1. RERUN_ONCE: reruns are still allowed, the operating level's 80 % interval of S contains
   `speedup` and its relative half-width (hi - lo) / (hi + lo) exceeds `rerun_band`.
2. GO: cos* <= cos_go, the preview passes and the speedup carried to the large grid is measured
   and >= `speedup`.
3. GO_RISK: cos* <= cos_stop otherwise (cos* in (cos_go, cos_stop], or the transfer is missing or
   below `speedup`, or the preview fails while the verified speedup holds; the last case is not a
   row of the plan's table and is flagged in `reasons`).
4. GO_PREVIEW_ONLY: no cos* or cos* > cos_stop, the preview passes.
5. STOP: both fail.

`reasons` always state the perfect-oracle speedup; below `speedup` it means no surrogate of any
accuracy reaches the target.
"""

from __future__ import annotations

import statistics
from collections.abc import Sequence
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Literal

import yaml

from trabec.problem.spec import RunSettings
from trabec.surrogate.oracle import ErrorModel

STATUSES = ("proposed", "frozen")
TBD_PREFIX = "TBD"
SPLITS = ("calibration", "evaluation")
_RUN_SETTINGS_FIELDS = {f.name for f in fields(RunSettings)}


@dataclass(frozen=True)
class Variant:
    key: str  # stable id, e.g. "cantilever/h2.5/sigma30/vf0.3"
    problem: Path  # problem yaml, relative to the repo root
    overrides: dict  # RunSettings overrides for load_problem (h_mm, volume_fraction, ...)
    # the prereg holds only the two held-out splits; "training" marks a variant of the tiny
    # ensemble's training list (trabec.surrogate.data), never one of the prereg
    split: Literal["calibration", "evaluation", "training"]


@dataclass(frozen=True)
class Thresholds:
    speedup: float = 2.0  # Q1
    preview_ratio: float = 0.1  # Q1
    quality_tol: float = 0.02  # Q2
    quality_share: float = 0.8  # Q2
    cos_go: float = 0.95
    cos_stop: float = 0.97
    preview_quality_tol: float = 0.10
    preview_iou: float = 0.8
    rerun_band: float = 0.25
    work_model_err_max: float = 0.15


@dataclass(frozen=True)
class Prereg:
    """One field per top-level key of the prereg file."""

    status: Literal["proposed", "frozen"]
    frozen_by: str | None  # who froze the file and when; None while proposed
    variants: tuple[Variant, ...]
    presets: dict[str, dict]
    levels: tuple[float, ...]
    cadences: tuple[int, ...]
    cos_min_grid: tuple[float, ...]
    signals: tuple[dict, ...]
    seeds: tuple[int, ...]
    rerun_seeds: tuple[int, ...]
    q_grid: tuple[float, ...]
    operating_point: dict
    hybrid: dict
    thresholds: Thresholds
    budget: dict
    freeze_rules: dict[str, str]
    controller_ruling: dict[str, str]


def is_tbd(value: object) -> bool:
    return isinstance(value, str) and value.startswith(TBD_PREFIX)


def tbd_paths(raw: object, where: str = "") -> list[str]:
    """Paths (e.g. "variants[12].overrides.h_mm") of every value still to be decided."""
    if is_tbd(raw):
        return [where or "<root>"]
    if isinstance(raw, dict):
        return [p for k, v in raw.items() for p in tbd_paths(v, f"{where}.{k}" if where else k)]
    if isinstance(raw, list):
        return [p for i, v in enumerate(raw) for p in tbd_paths(v, f"{where}[{i}]")]
    return []


_TOP_KEYS = {f.name for f in fields(Prereg)}
_VARIANT_KEYS = {f.name for f in fields(Variant)}
_THRESHOLD_KEYS = {f.name for f in fields(Thresholds)}
# nested blocks with fixed keys, so a typo cannot fall back to a default later
_BLOCK_KEYS = {
    "operating_point": {"preset", "q", "preview_cos", "perfect_oracle"},
    "hybrid": {"warmup_fem", "miss_limit", "reentry", "finish_streak", "finetune_cost",
               "finetune_gain", "finetune_gain_reference"},
    "budget": {"cpu_hours", "reduction_order", "active_reduction"},
}  # fmt: skip
_SIGNAL_KEYS = {"none": {"kind"}, "oracle": {"kind", "target_spearman"}}


def _exact(got: object, want: set[str], where: str) -> dict:
    if not isinstance(got, dict):
        raise ValueError(f"prereg {where}: expected a mapping, got {type(got).__name__}")
    missing, extra = want - got.keys(), got.keys() - want
    if missing or extra:
        raise ValueError(
            f"prereg {where}: missing keys {sorted(missing)}, unknown keys {sorted(extra)}"
        )
    return got


def _variant(raw: object, i: int) -> Variant:
    raw = _exact(raw, _VARIANT_KEYS, f"variants[{i}]")
    if raw["split"] not in SPLITS:
        raise ValueError(
            f"prereg variants[{i}]: split must be one of {SPLITS}, got {raw['split']!r}"
        )
    overrides = raw["overrides"]
    if not isinstance(overrides, dict):
        raise ValueError(f"prereg variants[{i}].overrides: expected a mapping")
    unknown = set(overrides) - _RUN_SETTINGS_FIELDS
    if unknown:
        raise ValueError(
            f"prereg variants[{i}].overrides: {sorted(unknown)} are not RunSettings fields "
            f"{sorted(_RUN_SETTINGS_FIELDS)}"
        )
    for k, val in overrides.items():
        if not (is_tbd(val) or isinstance(val, (int, float))) or isinstance(val, bool):
            raise ValueError(f"prereg variants[{i}].overrides.{k}: expected a number or TBD")
    return Variant(str(raw["key"]), Path(raw["problem"]), dict(overrides), raw["split"])


def _numbers(raw: object, where: str, kind=float) -> tuple:
    if not isinstance(raw, list) or not raw:
        raise ValueError(f"prereg {where}: expected a non-empty list")
    return tuple(kind(v) for v in raw)


def load_prereg(path: Path, *, frozen: bool = True) -> Prereg:
    """The prereg file, strictly: ValueError naming any unknown or missing key, a bad split or
    status, an override that is not a RunSettings field, or a duplicate variant (key or settings).

    `frozen=True` (the default, for every run) raises RuntimeError unless `status` is "frozen";
    a frozen file with any TBD value is a ValueError.
    """
    raw = _exact(yaml.safe_load(Path(path).read_text()), _TOP_KEYS, "top level")
    if raw["status"] not in STATUSES:
        raise ValueError(f"prereg status must be one of {STATUSES}, got {raw['status']!r}")
    by = raw["frozen_by"]
    if raw["status"] == "frozen" and not (isinstance(by, str) and by.strip()):
        raise ValueError("prereg status 'frozen' needs frozen_by (who froze it and when)")
    if raw["status"] == "proposed" and by is not None:
        raise ValueError(f"prereg status 'proposed' must have frozen_by null, got {by!r}")
    tbd = tbd_paths(raw)
    if raw["status"] == "frozen" and tbd:
        raise ValueError(f"prereg status 'frozen' with TBD values still to be decided: {tbd}")
    if frozen and raw["status"] != "frozen":
        raise RuntimeError(
            f"{path}: prereg status is {raw['status']!r}; a run needs status 'frozen' (set in its "
            "own PR after the owner confirms the thresholds)"
            + (f" and no TBD value (still TBD: {tbd})" if tbd else "")
        )
    if not isinstance(raw["variants"], list) or not raw["variants"]:
        raise ValueError("prereg variants: expected a non-empty list")
    variants = tuple(_variant(v, i) for i, v in enumerate(raw["variants"]))
    keys = [v.key for v in variants]
    # variants whose settings are still TBD can only be told apart by key until they are filled
    settings = [
        (v.problem, tuple(sorted(v.overrides.items())))
        for v in variants
        if not any(is_tbd(x) for x in v.overrides.values())
    ]
    if len(set(keys)) != len(keys) or len(set(settings)) != len(settings):
        raise ValueError("prereg variants: duplicate key or duplicate (problem, overrides)")
    th = _exact(raw["thresholds"], _THRESHOLD_KEYS, "thresholds")
    for name in ("presets", "operating_point", "hybrid", "budget", "freeze_rules",
                 "controller_ruling"):  # fmt: skip
        if not isinstance(raw[name], dict):
            raise ValueError(f"prereg {name}: expected a mapping")
    for name, keys in _BLOCK_KEYS.items():
        _exact(raw[name], keys, name)
    if not isinstance(raw["signals"], list) or not all(isinstance(s, dict) for s in raw["signals"]):
        raise ValueError("prereg signals: expected a list of mappings")
    for i, s in enumerate(raw["signals"]):
        if s.get("kind") not in _SIGNAL_KEYS:
            raise ValueError(f"prereg signals[{i}]: kind must be one of {sorted(_SIGNAL_KEYS)}")
        _exact(s, _SIGNAL_KEYS[s["kind"]], f"signals[{i}]")
    for name, spec in raw["presets"].items():
        try:  # the oracle's own key check (filter radius 1 mm only to resolve corr_len_radii)
            ErrorModel.preset(spec, 1.0, filter_radius_mm=1.0)
        except (TypeError, ValueError) as e:
            raise ValueError(f"prereg presets.{name}: {e}") from e
    if raw["operating_point"]["preset"] not in raw["presets"]:
        raise ValueError(
            f"prereg operating_point.preset {raw['operating_point']['preset']!r} is not a preset"
        )
    return Prereg(
        status=raw["status"],
        frozen_by=by,
        variants=variants,
        presets={k: dict(v) for k, v in raw["presets"].items()},
        levels=_numbers(raw["levels"], "levels"),
        cadences=_numbers(raw["cadences"], "cadences", int),
        cos_min_grid=_numbers(raw["cos_min_grid"], "cos_min_grid"),
        signals=tuple(dict(s) for s in raw["signals"]),
        seeds=_numbers(raw["seeds"], "seeds", int),
        rerun_seeds=_numbers(raw["rerun_seeds"], "rerun_seeds", int),
        q_grid=_numbers(raw["q_grid"], "q_grid"),
        operating_point=dict(raw["operating_point"]),
        hybrid=dict(raw["hybrid"]),
        thresholds=Thresholds(**{k: float(v) for k, v in th.items()}),
        budget=dict(raw["budget"]),
        freeze_rules={k: str(v) for k, v in raw["freeze_rules"].items()},
        controller_ruling={k: str(v) for k, v in raw["controller_ruling"].items()},
    )


@dataclass(frozen=True)
class LevelSummary:
    """One error level: evaluation split, frozen configuration, q at the operating point.

    Per variant v (Task 6 builds these by this rule): `speedup[v]` is the mean over its seeds of
    S = T_base* / T_hyb, where a seed that did not finish or missed the quality bar counts 0;
    `quality_ok[v]` is True only if every seed finished and met the quality bar. So a variant can
    have speedup > 0 and quality_ok False (some seeds missed).
    """

    level: float
    cos_median: float
    speedup: tuple[float, ...]  # per variant; 0.0 if unfinished or quality missed
    quality_ok: tuple[bool, ...]


@dataclass(frozen=True)
class PreviewSummary:
    ratio: tuple[float, ...]  # T_preview / T_base* per variant
    quality_ok: tuple[bool, ...]  # J_bin <= (1 + preview_quality_tol) * J_ref
    iou: tuple[float, ...]


def _share(flags: Sequence[bool]) -> float:
    return sum(bool(f) for f in flags) / len(flags)


def _check_lengths(what: str, *columns: Sequence) -> None:
    n = {len(c) for c in columns}
    if n == {0}:
        raise ValueError(f"{what}: no variants")
    if len(n) != 1:
        raise ValueError(f"{what}: every per-variant tuple needs the same number of entries")


def level_passes(s: LevelSummary, th: Thresholds) -> bool:
    _check_lengths(f"level {s.level}", s.speedup, s.quality_ok)
    return statistics.median(s.speedup) >= th.speedup and _share(s.quality_ok) >= th.quality_share


def required_cosine(levels: Sequence[LevelSummary], th: Thresholds) -> float | None:
    """Lowest cosine median of the monotone envelope of passing levels (module docstring)."""
    best = None
    for s in sorted(levels, key=lambda s: s.cos_median, reverse=True):
        if not level_passes(s, th):
            break
        best = s.cos_median
    return best


def preview_passes(p: PreviewSummary, th: Thresholds) -> bool:
    _check_lengths("preview", p.ratio, p.quality_ok, p.iou)
    return (
        statistics.median(p.ratio) <= th.preview_ratio
        and _share(p.quality_ok) >= th.quality_share
        and statistics.median(p.iou) >= th.preview_iou
    )


def decide(
    levels: Sequence[LevelSummary],
    perfect: LevelSummary,
    preview: PreviewSummary,
    th: Thresholds,
    *,
    transfer_speedup: float | None,
    op_interval: tuple[float, float],
    rerun_allowed: bool,
) -> dict:
    """The tier of the module docstring's table, with the numbers it rests on.

    `perfect` is the perfect oracle (error 0); `transfer_speedup` the speedup carried to the large
    grid (None if not measured); `op_interval` the 80 % bootstrap interval of the median S at the
    operating level (cosine median closest to 0.9).
    """
    cos_req = required_cosine(levels, th)
    _check_lengths("perfect oracle", perfect.speedup, perfect.quality_ok)
    perfect_s = float(statistics.median(perfect.speedup))
    verified_ok = cos_req is not None and cos_req <= th.cos_stop
    preview_ok = preview_passes(preview, th)
    reasons = []
    if perfect_s < th.speedup:
        reasons.append(
            f"perfect-oracle speedup {perfect_s:.3g} < {th.speedup}: no surrogate of any accuracy "
            "reaches the verified target"
        )
    else:
        reasons.append(f"perfect-oracle speedup {perfect_s:.3g}")
    if cos_req is None:
        reasons.append("no error level passes (cos* is None)")
    else:
        reasons.append(f"cos* = {cos_req:.4g}")
    reasons.append("preview passes" if preview_ok else "preview fails")

    lo, hi = op_interval
    half = (hi - lo) / (hi + lo) if hi + lo > 0 else float("inf")
    tier: str
    if rerun_allowed and lo <= th.speedup <= hi and half > th.rerun_band:
        tier = "RERUN_ONCE"
        reasons.append(
            f"operating-level interval [{lo:.3g}, {hi:.3g}] contains {th.speedup} with relative "
            f"half-width {half:.3g} > {th.rerun_band}: rerun once with the rerun seeds"
        )
    elif (
        verified_ok
        and cos_req <= th.cos_go
        and preview_ok
        and (transfer_speedup is not None and transfer_speedup >= th.speedup)
    ):
        tier = "GO"
    elif verified_ok:
        tier = "GO_RISK"
        if cos_req > th.cos_go:
            reasons.append(f"cos* in ({th.cos_go}, {th.cos_stop}]")
        if transfer_speedup is None:
            reasons.append("transfer speedup to the large grid not measured")
        elif transfer_speedup < th.speedup:
            reasons.append(f"transfer speedup {transfer_speedup:.3g} < {th.speedup}")
        if not preview_ok:
            reasons.append(
                "preview fails while the verified speedup holds (not a row of the plan's table)"
            )
    elif preview_ok:
        tier = "GO_PREVIEW_ONLY"
    else:
        tier = "STOP"
    return {
        "tier": tier,
        "cos_required": cos_req,
        "verified_ok": verified_ok,
        "preview_ok": preview_ok,
        "perfect_speedup": perfect_s,
        "reasons": reasons,
    }
