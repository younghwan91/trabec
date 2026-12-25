"""Validation of a run's scene.json (schema `trabec-scene-view/1`) before the 3D viewer gets it.

`trabec p0 run` writes scene.json next to design.stl: `SceneSpec.to_json()` of the problem's
conditions plus a schema tag and units. The dashboard never imports trabec (it stays light and
read-only), so this module checks the shape of the fields the viewer draws (grid, loads, supports,
cases, credits, and the optional heat sources and cooled faces) with plain Python.
`validate_scene` returns the document unchanged (one from before the package was renamed gets
today's schema tag, the only thing that differs: `records.format_name`) or raises `SceneError`
naming the first bad field (in Korean: the reader sees it); the app answers 422 with that message
and the viewer shows it instead of drawing.
"""

from __future__ import annotations

import json

from .records import finite, format_name

SCHEMA = "trabec-scene-view/1"
UNITS = {"length": "mm", "force": "N"}
MAX_ITEMS = 10_000  # loads, supports, scenarios per load: far more than any problem has


class SceneError(ValueError):
    """scene.json does not have the shape the viewer draws."""


def _num(v, where: str) -> float:
    number = finite(v)
    if number is None:
        raise SceneError(f"{where}: 유한한 숫자여야 합니다")
    return number


def _vec(v, where: str) -> None:
    if not isinstance(v, list) or len(v) != 3:
        raise SceneError(f"{where}: 숫자 3개 목록이어야 합니다")
    for i, x in enumerate(v):
        _num(x, f"{where}[{i}]")


def _list(v, where: str) -> list:
    if not isinstance(v, list):
        raise SceneError(f"{where}: 목록이어야 합니다")
    if len(v) > MAX_ITEMS:
        raise SceneError(f"{where}: 항목이 {len(v)}개로 상한 {MAX_ITEMS}개를 넘습니다")
    return v


def _obj(v, where: str) -> dict:
    if not isinstance(v, dict):
        raise SceneError(f"{where}: 객체여야 합니다")
    return v


def _strings(v, where: str) -> None:
    for i, x in enumerate(_list(v, where)):
        if not isinstance(x, str):
            raise SceneError(f"{where}[{i}]: 문자열이어야 합니다")


def _load(g, where: str) -> None:
    g = _obj(g, where)
    if not isinstance(g.get("case"), str):
        raise SceneError(f"{where}.case: 문자열이어야 합니다")
    _vec(g.get("centroid"), f"{where}.centroid")
    _vec(g.get("force"), f"{where}.force")
    if "push" in g and not isinstance(g["push"], bool):
        raise SceneError(f"{where}.push: true 또는 false여야 합니다")
    if g.get("band_deg") is not None:
        deg = _num(g["band_deg"], f"{where}.band_deg")
        if not 0.0 <= deg <= 180.0:
            raise SceneError(f"{where}.band_deg: 0–180 사이여야 합니다")
        edges = g.get("band_edges")
        if not isinstance(edges, list) or len(edges) != 2:
            raise SceneError(f"{where}.band_edges: 벡터 2개여야 합니다")
        for i, e in enumerate(edges):
            _vec(e, f"{where}.band_edges[{i}]")
        _num(g.get("band_k"), f"{where}.band_k")
        if g.get("sigma_deg") is not None:
            _num(g["sigma_deg"], f"{where}.sigma_deg")
        if "band_planar" in g and not isinstance(g["band_planar"], bool):
            raise SceneError(f"{where}.band_planar: true 또는 false여야 합니다")
        if g.get("band_normal") is not None:
            _vec(g["band_normal"], f"{where}.band_normal")
    scenarios = g.get("scenarios", [])
    for i, s in enumerate(_list(scenarios, f"{where}.scenarios")):
        _vec(s, f"{where}.scenarios[{i}]")
    probs = _list(g.get("probs", []), f"{where}.probs")
    if len(probs) != len(scenarios):
        raise SceneError(f"{where}.probs: 시나리오마다 하나씩 있어야 합니다")
    for i, q in enumerate(probs):
        _num(q, f"{where}.probs[{i}]")
    if g.get("moment") is not None:
        _vec(g["moment"], f"{where}.moment")


def _support(s, where: str) -> None:
    s = _obj(s, where)
    for key in ("centroid", "lo", "hi"):
        _vec(s.get(key), f"{where}.{key}")
    if s.get("normal_axis") not in (0, 1, 2) or isinstance(s.get("normal_axis"), bool):
        raise SceneError(f"{where}.normal_axis: 0, 1, 2 중 하나여야 합니다")
    if s.get("side") not in (-1, 1) or isinstance(s.get("side"), bool):
        raise SceneError(f"{where}.side: -1 또는 1이어야 합니다")


def _heat(g, where: str) -> None:
    g = _obj(g, where)
    if not isinstance(g.get("case"), str):
        raise SceneError(f"{where}.case: 문자열이어야 합니다")
    for key in ("centroid", "lo", "hi"):
        _vec(g.get(key), f"{where}.{key}")
    _num(g.get("power_W"), f"{where}.power_W")
    if g.get("area_mm2") is not None:
        _num(g["area_mm2"], f"{where}.area_mm2")
    scenarios = _list(g.get("scenarios_W", []), f"{where}.scenarios_W")
    for i, w in enumerate(scenarios):
        _num(w, f"{where}.scenarios_W[{i}]")
    probs = _list(g.get("probs", []), f"{where}.probs")
    if len(probs) != len(scenarios):
        raise SceneError(f"{where}.probs: 시나리오마다 하나씩 있어야 합니다")
    for i, q in enumerate(probs):
        _num(q, f"{where}.probs[{i}]")


def validate_scene(doc) -> dict:
    """`doc` if it is a scene the viewer can draw, else SceneError naming the first bad field."""
    doc = _obj(doc, "scene.json")
    if format_name(doc.get("schema")) != SCHEMA:
        raise SceneError(f"schema: {SCHEMA!r}이어야 합니다 ({doc.get('schema')!r})")
    if doc["schema"] != SCHEMA:
        doc = {**doc, "schema": SCHEMA}
    if doc.get("units") != UNITS:
        raise SceneError(f"units: {UNITS}이어야 합니다")
    grid = _obj(doc.get("grid"), "grid")
    shape = grid.get("shape")
    if (
        not isinstance(shape, list)
        or len(shape) != 3
        or not all(isinstance(n, int) and not isinstance(n, bool) and n > 0 for n in shape)
    ):
        raise SceneError("grid.shape: 양의 정수 3개여야 합니다")
    if _num(grid.get("h"), "grid.h") <= 0:
        raise SceneError("grid.h: 양수여야 합니다")
    _vec(grid.get("origin"), "grid.origin")
    for i, g in enumerate(_list(doc.get("loads"), "loads")):
        _load(g, f"loads[{i}]")
    for i, s in enumerate(_list(doc.get("supports"), "supports")):
        _support(s, f"supports[{i}]")
    for i, g in enumerate(_list(doc.get("heat", []), "heat")):
        _heat(g, f"heat[{i}]")
    for i, s in enumerate(_list(doc.get("cooled", []), "cooled")):
        _support(s, f"cooled[{i}]")
    _num(doc.get("k", 0.0), "k")
    _strings(doc.get("cases", []), "cases")
    _strings(doc.get("credits", []), "credits")
    try:  # the document goes out as it is, with whatever else it holds
        json.dumps(doc, ensure_ascii=False, allow_nan=False).encode()
    except (ValueError, RecursionError) as err:  # NaN, half a character, lists in lists
        raise SceneError("답에 적을 수 없는 값이 있습니다") from err
    return doc
