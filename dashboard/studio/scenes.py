"""A visitor's own scene file, and the settings of a run.

A file is untrusted: `open_scene` does every check before the draft store writes anything, so a
refused file leaves nothing on disk, and every refusal is a `FormError("file", ...)`.
"""

from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path

import yaml

from ..editor.drafts import MAX_TEMPLATE_BYTES, DraftStore, _is_mesh
from ..editor.form import (
    H_CHOICES,
    MAX_ITER,
    FormError,
    _keys,
    _num_text,
    _out_of_range,
    dump_scene,
    grid_cells,
    locked_conditions,
    void_allowed,
)
from ..editor.words import say
from .devices import DEVICE
from .grid import bounds_mm, cells
from .parts import MAX_CELLS, apply_form, form_from_scene

MAX_DEPTH = 50  # nested lists and mappings; a scene needs about 6
MAX_NODES = 2500  # values, lists and mappings: the form code is quadratic; drone_frame has 1108
MAX_TITLE = 80
RUN_KEYS = (
    "h_mm",
    "max_iter",
)  # a run on the visitor's own machine costs no money; `device` may be added


def _one_line(text: object) -> str:
    text = text if isinstance(text, str) else ""
    text = "".join(c for c in text if c.isprintable() or c.isspace())
    return " ".join(text.split())[:MAX_TITLE].strip()


def title_of(name: object, file: str = "") -> str:
    """What a part is called on every screen: its scene's name as one line, else the name of its
    file without `.yaml`, else "part"."""
    return _one_line(name) or _one_line(re.sub(r"\.ya?ml$", "", file, flags=re.I)) or "part"


# opened files


def _refuse(message: str) -> FormError:
    return FormError("file", message)


def _load(data: bytes) -> object:
    """The document of an opened file. The events are scanned first: an alias (which can make a
    small file a huge document), deep nesting (a RecursionError) or too many items (seconds of
    form code) is refused before any document is built."""
    if len(data) > MAX_TEMPLATE_BYTES:
        raise _refuse(say("file_too_big", kb=MAX_TEMPLATE_BYTES // 1024))
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise _refuse(say("file_not_utf8")) from None
    try:
        depth = nodes = 0
        for event in yaml.parse(text, Loader=yaml.SafeLoader):
            if isinstance(event, yaml.AliasEvent):
                raise _refuse(say("file_has_alias"))
            if isinstance(event, yaml.ScalarEvent | yaml.CollectionStartEvent):
                nodes += 1
                if nodes > MAX_NODES:
                    raise _refuse(say("file_too_many_items", limit=MAX_NODES))
            if isinstance(event, yaml.CollectionStartEvent):
                depth += 1
                if depth > MAX_DEPTH:
                    raise _refuse(say("file_too_deep", limit=MAX_DEPTH))
            elif isinstance(event, yaml.CollectionEndEvent):
                depth -= 1
        return yaml.safe_load(text)
    except FormError:
        raise
    except Exception:  # the builder also raises ValueError, KeyError, ... on a bad value
        raise _refuse(say("file_not_yaml")) from None


def _usable_h(h: object) -> bool:
    """Whether `h` is a cell size: a finite number above 0. Compared, never converted, so NaN,
    infinity and a huge integer all fail."""
    return isinstance(h, int | float) and not isinstance(h, bool) and 0 < h <= sys.float_info.max


def _check_own_h(h: object) -> None:
    if not _usable_h(h):
        raise _refuse(say("bad_file_h"))


def _check_shown(raw: dict) -> None:
    """Everything the draft store does with a scene (`create_from`, then `get`), without the
    disk: the form, the revision, its text and the revision read back."""
    try:
        doc, changes = apply_form(raw, form_from_scene(raw))
        again = yaml.safe_load(dump_scene(doc, "check"))
        shown = [form_from_scene(again), locked_conditions(again), void_allowed(again), changes]
        # the answer is JSON in UTF-8: no date, no NaN, no lone surrogate (`"\ud800"` in YAML)
        json.dumps(shown, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except FormError as e:
        raise FormError("file", e.message) from None
    except Exception:  # any shape of a document: KeyError, TypeError, RecursionError, ...
        raise _refuse(say("scene_not_shown")) from None


def open_scene(drafts: DraftStore, name: str, data: bytes) -> dict:
    """A new draft from the opened file `name`, as `DraftStore.get` gives it; it carries no
    confirmation and its author is the editor. A scene without a name gets the file's, so the
    engine and every screen call it the same; a name that is no text is left for the engine to
    refuse."""
    raw = _load(data)
    if not (isinstance(raw, dict) and raw.get("schema") == "trabec.scene/1"):
        raise _refuse(say("not_a_scene"))
    if _is_mesh(raw):  # a mesh path is relative to the scene; a draft lives elsewhere
        raise _refuse(say("mesh_scene"))
    geometry = raw.get("geometry")  # the form never reads h_mm, but every run needs it
    _check_own_h(geometry.get("h_mm") if isinstance(geometry, dict) else None)
    start_h(raw)
    _check_shown(raw)
    own = raw.get("name")
    if own is None or (isinstance(own, str) and not _one_line(own)):
        raw["name"] = title_of(None, name)
        data = yaml.safe_dump(raw, sort_keys=False, allow_unicode=True).encode()
    return drafts.create_from(name, data, login="local")


# the cases


def case_factors(raw: dict) -> dict[str, list[float]]:
    """How the cases multiply what the form shows: for each load or couple (`loads.<name>`, the
    temperature difference as `delta_T_K`) every factor a case or one of its scenarios uses it at,
    sorted; a direction case uses its load at 1. A load only ever used at 1 has no entry. (0 leaves
    a load out.) Cases that cannot be read give none: the engine says what is wrong with them."""
    found: dict[str, set[float]] = {}
    loads = raw.get("loads") or {}
    cases = raw.get("cases")
    for case in cases.values() if isinstance(cases, dict) else ():
        case = case if isinstance(case, dict) else {}
        scenarios, swing = case.get("scenarios"), case.get("direction")
        load = swing.get("load") if isinstance(swing, dict) else None
        if isinstance(load, str):
            found.setdefault(f"loads.{load}", set()).add(1.0)
        for part in (case, *(scenarios if isinstance(scenarios, list) else ())):
            mean = part.get("mean") if isinstance(part, dict) else None
            for name, factor in mean.items() if isinstance(mean, dict) else ():
                try:
                    value = float(factor)
                except (TypeError, ValueError, OverflowError):
                    continue
                if math.isfinite(value) and value:
                    delta = "delta_T_K" in (loads.get(name) or {})
                    found.setdefault("delta_T_K" if delta else f"loads.{name}", set()).add(value)
    return {field: sorted(factors) for field, factors in found.items() if factors != {1.0}}


# run settings


def _multiple(h: float, own_h: float) -> bool:
    k = h / own_h  # infinite for an absurdly fine own_h: every size is then a multiple
    return math.isinf(k) or math.isclose(k, round(k), rel_tol=1e-9)


def _fitting_h(bounds_mm: list, own_h: float, max_cells: int) -> float:
    """The smallest of H_CHOICES and the multiples of `own_h` whose grid stays within
    `max_cells`."""

    step = max(own_h, 1e-9)  # a finer own_h would overflow the search

    def fits(h: float) -> bool:
        return grid_cells(bounds_mm, h) <= max_cells

    def multiple(k: int) -> float:
        return float(f"{k * step:.12g}")  # exactly the number the message names

    lo, hi = 0, 1  # cells never grow with h, so bisect for the first k that fits
    while not fits(multiple(hi)):
        lo, hi = hi, hi * 2
    while hi - lo > 1:
        mid = (lo + hi) // 2
        lo, hi = (lo, mid) if fits(multiple(mid)) else (mid, hi)
    return min([multiple(hi), *(h for h in H_CHOICES if fits(h))])


def finer_h(raw: dict, h_mm: float, folder: Path | None = None) -> float | None:
    """The next finer cell size than `h_mm` that a run of `raw` may use: one of H_CHOICES, the
    file's own or, below those, half of `h_mm`. None when none fits."""
    try:
        own_h, bounds = float(raw["geometry"]["h_mm"]), bounds_mm(raw, folder)
    except (LookupError, TypeError, ValueError):
        return None
    if bounds is None:
        return None
    for h in sorted({*H_CHOICES, own_h, h_mm / 2}, reverse=True):
        if h < h_mm:
            try:
                return check_run({"h_mm": h, "max_iter": 1}, bounds, own_h)["h_mm"]
            except FormError:
                continue
    return None


def start_h(raw: dict, folder: Path | None = None) -> float:
    """The cell size the studio starts an opened scene at: its own, or the smallest that fits when
    that gives more than MAX_CELLS. FormError("file") for a grid that cannot be counted at its own
    size or that no size fits. (Without a readable geometry its own: the engine says why.)"""
    own_h = float(raw["geometry"]["h_mm"])
    count = cells(raw, own_h, folder)
    if count is None or count <= MAX_CELLS:
        return own_h
    try:
        h = math.inf if count == math.inf else _fitting_h(bounds_mm(raw, folder), own_h, MAX_CELLS)
    except OverflowError:
        h = math.inf
    if math.isinf(h):
        raise _refuse(say("file_grid_uncountable"))
    return h


def check_run(run: dict, bounds_mm: list, own_h: float, max_cells: int = MAX_CELLS) -> dict:
    """`{h_mm, max_iter}` and, for a GPU, `device`, checked: h the file's own `own_h` or finer, a
    multiple of it or one of H_CHOICES, with a grid within `max_cells`; 1 <= max_iter <= 300 (an
    integer)."""
    _check_own_h(own_h)
    device = run.get("device", "cpu") if isinstance(run, dict) else "cpu"
    _keys({k: v for k, v in run.items() if k != "device"} if isinstance(run, dict) else run,
          "", RUN_KEYS)  # fmt: skip
    if not (isinstance(device, str) and DEVICE.fullmatch(device)):
        raise FormError("device", say("unknown_device"))
    h = run["h_mm"]
    lo, hi = bounds_mm
    if not (
        isinstance(h, int | float)
        and not isinstance(h, bool)
        and h <= sys.float_info.max  # a huge JSON integer cannot be divided
        and (h in H_CHOICES or 0 < h <= own_h or (h > own_h and _multiple(h, own_h)))
        and all(math.isfinite((b - a) / h) for a, b in zip(lo, hi, strict=True))  # not 5e-324
    ):
        choices = tuple(_num_text(x) for x in H_CHOICES)
        raise FormError("h_mm", say("bad_studio_h", own=_num_text(own_h), choices=choices))
    cells = grid_cells(bounds_mm, float(h))
    if cells > max_cells:
        fits = f"{_fitting_h(bounds_mm, own_h, max_cells):.12g}"
        said = say("too_many_cells_fits", h=_num_text(h), cells=cells, limit=max_cells, fits=fits)
        raise FormError("h_mm", said)
    it = run["max_iter"]
    if isinstance(it, bool) or not isinstance(it, int):
        raise FormError("max_iter", say("not_an_integer"))
    if not 1 <= it <= MAX_ITER:
        raise FormError("max_iter", _out_of_range(1, MAX_ITER))
    more = {} if device == "cpu" else {"device": device}
    return {"h_mm": float(h), "max_iter": it, **more}
