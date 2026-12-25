"""The editor's form model: a start scene (`trabec.scene/1`) to a form, a form back to a scene.

Plain Python (the dashboard never imports the engine); `tests/dashboard/test_editor_form.py`
feeds what this writes through the engine's loader. The browser sends only the form's fields
(spec 2026-12-22 "1단계에서 바꿀 수 있는 것"):

    {"physics": "elasticity" | "conduction" | "thermoelastic",
     "loads": {<name>: {"region", "force": {magnitude_N, azimuth_deg, elevation_deg} | null,
                        "power_W": number | null, "plane": "xy" | "yz" | "xz" | null}},
     "delta_T_K": number | null, "supports": [{"region", "fix": [axes], "cooled": bool}],
     "temperature_K": number | null,
     "roles": {<region>: "design" | "keep_solid" | "keep_out" | "void"},
     "sigma_deg": number | null, "constraint": {"volume_fraction" | "mass_g": number}}

`apply_form(start, form)` always applies to the start scene, so a revision is the start plus
the form, and its changes are against the start. Unknown keys, values out of range, non-finite
numbers and names the start does not have are a `FormError` naming the field (422 for the
route); range checks compare before any `float()`, so a huge JSON integer cannot overflow.
What the form cannot see (whether a force lies in its swing plane, overlapping roles, a region
empty at some h) is left to the engine's preview, which names the field the same way.

Read-only blocks (spec 2026-12-22 scene features, D8): a `moment_Nmm` couple, a support that says
`nodes:` and an `inertia_relief` block are listed by `locked_conditions`, never in the form's
fields to edit, and carried into every revision unchanged; a start with any of them keeps its
physics. A nodes-only region (`shared_nodes`) has no cell, so it has no role in the form and is
never made solid.

Directions, z up: the azimuth is the angle in the x-y plane from +x towards +y, the elevation the
angle from the x-y plane towards +z.
"""

from __future__ import annotations

import copy
import math
import re
from decimal import Decimal

import yaml

# copies of the engine's values (trabec.problem.scene_schema); the tests keep them equal
SCHEMA = "trabec.scene/1"
PHYSICS = ("elasticity", "conduction", "thermoelastic")
AXES = ("x", "y", "z")
FACES = ("-x", "+x", "-y", "+y", "-z", "+z")
PLANES = ("xy", "yz", "xz")
UNITS: dict[str, dict[str, str]] = {
    "elasticity": {"length": "mm", "force": "N", "stress": "MPa"},
    "conduction": {"length": "mm", "power": "W", "temperature": "K", "conductivity": "W/(mm K)"},
}
UNITS["thermoelastic"] = {**UNITS["elasticity"], **UNITS["conduction"]}
MATERIAL_NEEDS: dict[str, tuple[str, ...]] = {
    "elasticity": ("E0", "nu"),
    "conduction": ("k0",),
    "thermoelastic": ("E0", "nu", "alpha", "k0"),
}
LOAD_KINDS: dict[str, tuple[str, ...]] = {
    "elasticity": ("force_N", "moment_Nmm"),
    "conduction": ("power_W",),
    "thermoelastic": ("force_N", "power_W", "delta_T_K", "moment_Nmm"),
}

ROLES = ("design", "keep_solid", "keep_out")
# the form's roles: the scene's three, and `void` for a region a start with an explicit
# `roles.design` list names nowhere (the engine's design is then only the listed regions)
FORM_ROLES = (*ROLES, "void")
# the grid's six faces as regions a load or support may pick; added to the revision's regions
FACE_REGIONS: dict[str, dict[str, str]] = {f"face_{f}": {"face": f} for f in FACES}
H_CHOICES = (1.0, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0)

# ranges (plan 2026-12-22 "숫자 범위"); the bounds without a plan value only keep numbers sane
MAX_FORCE_N = 1e6
MAX_POWER_W = 1e6
MAX_SIGMA_DEG = 60.0
MAX_DELTA_T_K = 200.0
MAX_TEMPERATURE_K = 1e4
VF_RANGE = (0.05, 0.6)
MAX_MASS_G = 1e6
MAX_ITER = 300
MAX_USD = 0.25

FORM_KEYS = ("physics", "loads", "delta_T_K", "supports", "temperature_K", "roles", "sigma_deg",
             "constraint")  # fmt: skip
LOAD_KEYS = ("region", "force", "power_W", "plane")
FORCE_KEYS = ("magnitude_N", "azimuth_deg", "elevation_deg")
SUPPORT_KEYS = ("region", "fix", "cooled")
RUN_KEYS = ("h_mm", "max_iter", "max_usd")
NEW_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,39}")  # a load the form adds

PHYSICS_KO = {"elasticity": "탄성", "conduction": "열전도", "thermoelastic": "열-탄성"}
ROLE_KO = {"design": "설계", "keep_solid": "고체", "keep_out": "비움", "void": "설계 밖"}
AUTO_SOLID = "하중이나 지지가 걸려 고체로 바꿨습니다"


class FormError(ValueError):
    """A form the editor refuses: `field` names the form's field, `message` is Korean."""

    def __init__(self, field: str, message: str):
        super().__init__(f"{field}: {message}")
        self.field = field
        self.message = message


# directions


def force_from_angles(magnitude: float, azimuth_deg: float, elevation_deg: float) -> list[float]:
    """[x, y, z] of a force of `magnitude` along the azimuth and elevation; each component
    rounded to 9 decimals and one below 1e-9 |F| set to 0.0, so an axis is exactly that axis."""
    a, e = math.radians(azimuth_deg), math.radians(elevation_deg)
    raw = (
        magnitude * math.cos(e) * math.cos(a),
        magnitude * math.cos(e) * math.sin(a),
        magnitude * math.sin(e),
    )
    tiny = 1e-9 * abs(magnitude)
    return [0.0 if abs(c) < tiny else round(c, 9) + 0.0 for c in raw]


def angles_from_force(v: list) -> tuple[float, float, float]:
    """(magnitude, azimuth_deg, elevation_deg) of a force; angles to 0.001 deg, the azimuth in
    (-180, 180] and 0 when the force is vertical."""
    x, y, z = (float(c) for c in v)
    m = math.sqrt(x * x + y * y + z * z)
    if m == 0.0:
        raise ValueError("a zero force has no direction")
    el = round(math.degrees(math.atan2(z, math.hypot(x, y))), 3) + 0.0
    az = round(math.degrees(math.atan2(y, x)), 3) + 0.0
    if abs(el) == 90.0:
        az = 0.0
    if az == -180.0:
        az = 180.0
    return round(m, 9), az, el


# small checks


CLIP = 40  # characters of client text a refusal repeats


def _clip(text: object) -> str:
    """Client text as a refusal repeats it: at most CLIP characters, then an ellipsis, so the
    422 answer stays small whatever the request held."""
    s = str(text)
    return s if len(s) <= CLIP else s[:CLIP] + "…"


def _join(field: str, key: object) -> str:
    return f"{field}.{_clip(key)}" if field else _clip(key)


def _keys(obj: object, field: str, keys: tuple[str, ...]) -> dict:
    if not isinstance(obj, dict):
        raise FormError(field, "객체여야 합니다")
    for k in obj:
        if k not in keys:
            raise FormError(_join(field, k), "모르는 칸입니다")
    for k in keys:
        if k not in obj:
            raise FormError(_join(field, k), "빠졌습니다")
    return obj


def _num_text(x: float) -> str:
    return f"{x:g}"


def _number(
    v: object, field: str, lo: float, hi: float, *, lo_open: bool = False, hi_open: bool = False
) -> float:
    """`v` as a float in [lo, hi] (open where asked). Compared before `float()`: Python compares
    an int with a float exactly, so `10**400` is out of range rather than an OverflowError."""
    if isinstance(v, bool) or not isinstance(v, int | float):
        raise FormError(field, "숫자여야 합니다")
    if isinstance(v, float) and not math.isfinite(v):
        raise FormError(field, "유한한 숫자여야 합니다")
    if (v <= lo if lo_open else v < lo) or (v >= hi if hi_open else v > hi):
        low = f"{_num_text(lo)} {'초과' if lo_open else '이상'}"
        high = f"{_num_text(hi)} {'미만' if hi_open else '이하'}"
        raise FormError(field, f"{low} {high}여야 합니다")
    return float(v)


def _optional(v: object, field: str, lo: float, hi: float, **kw) -> float | None:
    return None if v is None else _number(v, field, lo, hi, **kw)


def _as_list(v: object) -> list:
    if v is None:
        return []
    return [v] if isinstance(v, str) else list(v)


MINUS = "\u2212"  # as wide as the plus
# the units of the values a change names; the others are words
UNIT = {"power_W": " W", "temperature_K": " K", "delta_T_K": " K", "sigma_deg": "°", "mass_g": " g"}


def _plain(text: str) -> str:
    """A number's digits written out: no exponent, no `.0`, no minus zero, a real minus sign."""
    s = format(Decimal(text), "f")
    s = s.rstrip("0").rstrip(".") if "." in s else s
    return "0" if s in ("", "-0") else s.replace("-", MINUS)


def _fmt(v: object, key: str = "") -> str:
    """The value of the field `key` in the reader's words, its number to the last digit."""
    if v is None:
        return "없음"
    if key == "region":
        return f"격자 면 {str(v)[5:]}" if str(v).startswith("face_") else str(v)
    if isinstance(v, list | tuple):
        return " ".join(_fmt(x) for x in v)
    if isinstance(v, int | float) and not isinstance(v, bool) and math.isfinite(v):
        return _plain(repr(v)) + UNIT.get(key, "")
    return str(v)


def _force_words(v: list, more: int) -> str:
    """`100 N, −z`; on no axis `150 N, x 106.1 y 0 z −106.1` (newtons), which always shows two
    parts. The size to 6 digits, the parts to 4 of the size's; `more` adds digits to both."""
    parts = [float(c) for c in v]
    size = math.hypot(*parts)
    text = f"{_plain(f'{size:.{6 + more}g}')} N"
    on = [i for i, c in enumerate(parts) if c != 0.0]
    if len(on) < 2:
        return text + "".join(f", {'+' if parts[i] > 0 else MINUS}{AXES[i]}" for i in on)
    first = 3 - math.floor(math.log10(size)) + more
    for places in range(max(0, first), max(0, first) + 330):
        said = [_plain(f"{c:.{places}f}") for c in parts]
        if sum(c != "0" for c in said) > 1:
            break
    return f"{text}, " + " ".join(f"{a} {c}" for a, c in zip(AXES, said, strict=True))


def _force_change(a: list | None, b: list | None) -> str:
    """`100 N, −z → 150 N, −z`, with as many digits as it takes to tell the two apart."""
    if a is None or b is None:
        return " → ".join("없음" if v is None else _force_words(v, 0) for v in (a, b))
    if not all(math.isfinite(float(c)) for c in (*a, *b)):  # a start can hold anything
        return f"{_fmt(a)} → {_fmt(b)}"
    for more in range(13):
        was, now = _force_words(a, more), _force_words(b, more)
        if was != now:
            return f"{was} → {now}"
    return f"{_fmt(a)} → {_fmt(b)}"  # the last bit of a number


# reading a scene


def _region_names(raw: dict) -> list[str]:
    """The regions a scene names, in a fixed order: primitives, `regions`, then any other name
    its roles list (such as the built-in `source`)."""
    names: list[str] = []
    source = (raw.get("geometry") or {}).get("source") or {}
    if source.get("kind") == "primitives":
        names += [item["name"] for item in source.get("items") or []]
    names += [n for n in raw.get("regions") or {} if n not in names]
    roles = raw.get("roles") or {}
    for key in ROLES:
        names += [n for n in _as_list(roles.get(key)) if n not in names]
    return names


def _unlisted(raw: dict) -> str:
    """The role of a region named in no list: design by default, void when the scene lists its
    design regions (`roles.design`), since its design is then only those."""
    return "void" if "design" in (raw.get("roles") or {}) else "design"


def void_allowed(raw: dict) -> bool:
    """Whether the form may give a region of this scene the role `void`: only when the scene
    lists its design regions (`roles.design`)."""
    return _unlisted(raw) == "void"


def _nodes_only(raw: dict) -> set[str]:
    """The scene's nodes-only regions (`shared_nodes`): nodes, no cell."""
    regions = raw.get("regions") or {}
    return {n for n, s in regions.items() if isinstance(s, dict) and "shared_nodes" in s}


def _role_of(raw: dict) -> dict[str, str]:
    """Each named region's role as the form shows it: keep_out, keep_solid, design, else the
    unlisted role (`_unlisted`); a nodes-only region has none."""
    roles = raw.get("roles") or {}
    skip = _nodes_only(raw)
    out = {}
    for name in _region_names(raw):
        if name in skip:
            continue  # no cell: the engine takes no role for it
        out[name] = next(
            (k for k in ("keep_out", "keep_solid", "design") if name in _as_list(roles.get(k))),
            _unlisted(raw),
        )
    return out


def _direction_cases(raw: dict) -> list[dict]:
    return [c["direction"] for c in raw["cases"].values() if "direction" in c]


def _used_regions(raw: dict) -> list[str]:
    """The regions a load (a couple's parts too), a support or a lumped mass sits on, in file
    order; a nodes-only region left out (no cell to keep solid)."""
    used = []
    for s in raw["loads"].values():
        if "region" in s:
            used.append(s["region"])
        used += [p["region"] for p in s.get("parts") or []]
    used += [s["region"] for s in raw["supports"]]
    used += [m["region"] for m in (raw.get("inertia_relief") or {}).get("masses") or []]
    skip = _nodes_only(raw)
    return [n for n in dict.fromkeys(used) if n not in skip]


def _region_kinds(raw: dict) -> dict[str, list[str]]:
    """What sits on each used region, in Korean (하중, 지지, 질량), for a refusal that names it."""
    kinds: dict[str, list[str]] = {}

    def add(name: str, kind: str) -> None:
        if kind not in kinds.setdefault(name, []):
            kinds[name].append(kind)

    for s in raw["loads"].values():
        for name in ([s["region"]] if "region" in s else []) + [
            p["region"] for p in s.get("parts") or []
        ]:
            add(name, "하중")
    for s in raw["supports"]:
        add(s["region"], "지지")
    for m in (raw.get("inertia_relief") or {}).get("masses") or []:
        add(m["region"], "질량")
    return kinds


def locked_conditions(raw: dict) -> list[dict]:
    """`[{"field", "text"}]`: the scene's conditions the form shows but cannot edit, in the
    file's order, each one Korean line: a support that says `nodes:` (`supports[i]`), a couple
    (`loads.<n>`) and a free body's masses (`inertia_relief`)."""
    out: list[dict] = []
    for key in raw:
        if key == "supports":
            for i, s in enumerate(raw["supports"]):
                if "nodes" not in s:
                    continue
                how = "세 점" if s["nodes"] == "three_node_clamp" else "모든 절점"
                out.append({"field": f"supports[{i}]", "text": f"{s['region']} {how} 고정"})
        elif key == "loads":
            for name, spec in raw["loads"].items():
                if "moment_Nmm" in spec:
                    text = (
                        f"{name}: 짝힘 {_num_text(spec['moment_Nmm'])} N·mm, {spec['axis']}축, "
                        f"부분 {len(spec['parts'])}개"
                    )
                    out.append({"field": f"loads.{name}", "text": text})
        elif key == "inertia_relief":
            masses = raw["inertia_relief"]["masses"]
            total = _num_text(sum(m["mass_g"] for m in masses))
            text = f"자유 물체: 질량 {len(masses)}곳, 모두 {total} g"
            out.append({"field": "inertia_relief", "text": text})
    return out


def form_from_scene(raw: dict) -> dict:
    """The form of a scene (a start or a revision), JSON-ready."""
    dirs = _direction_cases(raw)
    loads, delta = {}, None
    for name, spec in raw["loads"].items():
        if "delta_T_K" in spec:
            delta = spec["delta_T_K"]
            continue
        if "moment_Nmm" in spec:
            continue  # a couple is read-only (locked_conditions)
        force = None
        if "force_N" in spec:
            m, az, el = angles_from_force(spec["force_N"])
            force = {"magnitude_N": m, "azimuth_deg": az, "elevation_deg": el}
        loads[name] = {
            "region": spec["region"],
            "force": force,
            "power_W": spec.get("power_W"),
            "plane": next((d["plane"] for d in dirs if d["load"] == name), None),
        }
    supports = [
        {
            "region": s["region"],
            "fix": [a for a in AXES if a in s.get("fix", [])],
            "cooled": "temperature_K" in s,
        }
        for s in raw["supports"]
    ]
    return {
        "physics": raw["physics"][0],
        "loads": loads,
        "delta_T_K": delta,
        "supports": supports,
        "temperature_K": next(
            (s["temperature_K"] for s in raw["supports"] if "temperature_K" in s), None
        ),
        "roles": _role_of(raw),
        "sigma_deg": dirs[0]["sigma_deg"] if dirs else None,
        "constraint": dict(raw["constraint"]),
    }


# checking a form


def _check_form(start: dict, form: object) -> dict:
    """The form with its numbers as floats, or FormError at the first bad field."""
    form = _keys(form, "", FORM_KEYS)
    physics = form["physics"]
    if not isinstance(physics, str) or physics not in PHYSICS:
        raise FormError("physics", "물리는 탄성, 열전도, 열-탄성 가운데 하나여야 합니다")
    names = _region_names(start)
    known = set(names) | set(FACE_REGIONS)
    start_loads = start["loads"]
    delta_name = next((n for n, s in start_loads.items() if "delta_T_K" in s), None)

    def region(v: object, field: str) -> str:
        if not isinstance(v, str) or v not in known:
            raise FormError(field, f"모르는 영역입니다: {_clip(repr(v))}")
        return v

    loads = form["loads"]
    if not isinstance(loads, dict):
        raise FormError("loads", "객체여야 합니다")
    out_loads = {}
    for name, load in loads.items():
        f = f"loads.{name if name in start_loads else _clip(name)}"
        if name == delta_name:
            raise FormError(f, "균일 온도 차와 이름이 같습니다")
        if name not in start_loads and not NEW_NAME.fullmatch(name):
            raise FormError(
                f, "새 하중의 이름은 영문자로 시작하는 40자 이하의 영문·숫자·밑줄이어야 합니다"
            )
        _keys(load, f, LOAD_KEYS)
        if (load["force"] is None) == (load["power_W"] is None):
            raise FormError(f, "힘과 열원 가운데 하나만 있어야 합니다")
        force = None
        if load["force"] is not None:
            g = _keys(load["force"], f"{f}.force", FORCE_KEYS)
            force = (
                _number(g["magnitude_N"], f"{f}.force.magnitude_N", 0, MAX_FORCE_N, lo_open=True),
                _number(g["azimuth_deg"], f"{f}.force.azimuth_deg", -360, 360),
                _number(g["elevation_deg"], f"{f}.force.elevation_deg", -90, 90),
            )
        power = _optional(load["power_W"], f"{f}.power_W", 0, MAX_POWER_W, lo_open=True)
        plane = load["plane"]
        if plane is not None and (not isinstance(plane, str) or plane not in PLANES):
            raise FormError(f"{f}.plane", "흔들림 평면은 xy, yz, xz 가운데 하나여야 합니다")
        if plane is not None and force is None:
            raise FormError(f"{f}.plane", "열원에는 방향 불확실성을 둘 수 없습니다")
        out_loads[name] = {
            "region": region(load["region"], f"{f}.region"),
            "force": force,
            "power_W": power,
            "plane": plane,
        }

    delta = form["delta_T_K"]
    if delta is not None:
        if delta_name is None:
            raise FormError("delta_T_K", "출발점에 균일 온도 차가 없어 값을 줄 수 없습니다")
        delta = _number(delta, "delta_T_K", -MAX_DELTA_T_K, MAX_DELTA_T_K)
        if delta == 0.0:
            raise FormError("delta_T_K", "0은 쓸 수 없습니다. 없애려면 비워 두세요")

    supports = form["supports"]
    if not isinstance(supports, list):
        raise FormError("supports", "목록이어야 합니다")
    if not supports:
        raise FormError("supports", "지지가 하나도 없습니다")
    out_supports = []
    for i, s in enumerate(supports):
        f = f"supports[{i}]"
        _keys(s, f, SUPPORT_KEYS)
        fix = s["fix"]
        if not (
            isinstance(fix, list)
            and all(isinstance(a, str) and a in AXES for a in fix)
            and len(set(fix)) == len(fix)
        ):
            raise FormError(f"{f}.fix", "고정 축은 x, y, z 가운데 겹치지 않게 골라야 합니다")
        if not isinstance(s["cooled"], bool):
            raise FormError(f"{f}.cooled", "true 또는 false여야 합니다")
        out_supports.append(
            {
                "region": region(s["region"], f"{f}.region"),
                "fix": [a for a in AXES if a in fix],
                "cooled": s["cooled"],
            }
        )

    temperature = _optional(
        form["temperature_K"], "temperature_K", 0, MAX_TEMPERATURE_K, lo_open=True
    )

    roles = form["roles"]
    if not isinstance(roles, dict):
        raise FormError("roles", "객체여야 합니다")
    nodes_only = _nodes_only(start)
    for name, role in roles.items():
        if name not in known:
            raise FormError(f"roles.{_clip(name)}", "모르는 영역입니다")
        if name in nodes_only:
            raise FormError(f"roles.{name}", "절점만 있는 영역이라 역할을 줄 수 없습니다")
        if not isinstance(role, str) or role not in FORM_ROLES:
            raise FormError(
                f"roles.{name}", "역할은 설계, 고체, 비움, 설계 밖 가운데 하나여야 합니다"
            )
        if role == "void" and not void_allowed(start):
            raise FormError(
                f"roles.{name}",
                "이 출발점은 형상 전체가 설계 영역이라 [설계 밖]을 고를 수 없습니다",
            )
    for name in names:
        if name not in roles and name not in nodes_only:
            raise FormError(f"roles.{name}", "역할이 빠졌습니다")

    sigma = _optional(form["sigma_deg"], "sigma_deg", 0, MAX_SIGMA_DEG)

    constraint = form["constraint"]
    (key,) = start["constraint"]
    if not isinstance(constraint, dict) or list(constraint) != [key]:
        what = "부피 분율" if key == "volume_fraction" else "질량"
        raise FormError("constraint", f"출발점이 쓰는 {what}만 바꿀 수 있습니다")
    if key == "volume_fraction":
        value = _number(constraint[key], "constraint.volume_fraction", *VF_RANGE)
    else:
        value = _number(constraint[key], f"constraint.{key}", 0, MAX_MASS_G, lo_open=True)

    return {
        "physics": physics,
        "loads": out_loads,
        "delta_T_K": delta,
        "supports": out_supports,
        "temperature_K": temperature,
        "roles": dict(roles),
        "sigma_deg": sigma,
        "constraint": {key: value},
    }


# applying a form


def _unique(name: str, taken: dict) -> str:
    if name not in taken:
        return name
    i = 2
    while f"{name}_{i}" in taken:
        i += 1
    return f"{name}_{i}"


def _kind(spec: dict) -> str:
    return next(k for k in ("force_N", "power_W", "delta_T_K", "moment_Nmm") if k in spec)


def _same_force(old: object, force: tuple[float, float, float]) -> bool:
    try:
        return angles_from_force(old) == force  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False


class _Apply:
    """One `apply_form` call: the start, the checked form and the revision being built."""

    def __init__(self, start: dict, form: dict):
        self.start = start
        self.f = form
        # the start's own form: a single-valued field (sigma_deg, temperature_K, a load's plane)
        # the user left as it shows keeps each case's or support's own value
        self.shown = form_from_scene(start)
        self.doc = copy.deepcopy(start)
        self.doc.pop("confirmation", None)
        self.target = form["physics"]
        self.switched = self.target != start["physics"][0]
        self.kinds = LOAD_KINDS[self.target]
        self.ko = PHYSICS_KO[self.target]
        self.regions = dict(self.doc["regions"] or {})
        self.faces: list[str] = []  # grid faces the revision adds to its regions

    def use_region(self, name: str, field: str, start_name: str | None) -> None:
        if name not in FACE_REGIONS:
            return
        have = self.regions.get(name)
        if have is None:
            if name not in self.faces:
                self.faces.append(name)
        elif have != FACE_REGIONS[name] and name != start_name:
            raise FormError(
                field,
                f"출발점의 {name} 영역은 격자 면({FACE_REGIONS[name]['face']})과 정의가 달라 "
                "고를 수 없습니다",
            )

    def is_face(self, name: str) -> bool:
        spec = self.regions.get(name, FACE_REGIONS.get(name))
        return isinstance(spec, dict) and "face" in spec

    # loads

    def load(self, name: str, form: dict, old: dict | None) -> dict | None:
        kind = "force_N" if form["force"] is not None else "power_W"
        if kind not in self.kinds:
            if self.switched and old is not None:
                return None  # the physics change drops it (said in the changes)
            what = "힘" if kind == "force_N" else "열원"
            field = f"loads.{name}.{'force' if kind == 'force_N' else 'power_W'}"
            raise FormError(field, f"{self.ko}에는 {what}을 둘 수 없습니다")
        old_region = old.get("region") if old else None
        self.use_region(form["region"], f"loads.{name}.region", old_region)
        spec: dict = {"region": form["region"]}
        if kind == "force_N":
            keep = (
                old is not None and "force_N" in old and _same_force(old["force_N"], form["force"])
            )
            spec["force_N"] = old["force_N"] if keep else force_from_angles(*form["force"])  # type: ignore[index]
        else:
            spec["power_W"] = form["power_W"]
            if old is not None and "spread" in old and "power_W" in old:
                if form["region"] == old_region or self.is_face(form["region"]):
                    spec["spread"] = old["spread"]
        return old if old == spec else spec

    def loads(self) -> dict:
        out = {}
        old_loads = self.doc["loads"]
        for name, old in old_loads.items():
            if "moment_Nmm" in old:  # read-only: carried as it is
                if name in self.f["loads"]:
                    raise FormError(f"loads.{name}", "출발점의 짝힘과 이름이 같습니다")
                out[name] = old
            elif "delta_T_K" in old:
                value = self.f["delta_T_K"]
                if "delta_T_K" in self.kinds and value is not None:
                    out[name] = old if old["delta_T_K"] == value else {"delta_T_K": value}
            elif name in self.f["loads"]:
                spec = self.load(name, self.f["loads"][name], old)
                if spec is not None:
                    out[name] = spec
        for name, form in self.f["loads"].items():
            if name not in old_loads:
                out[name] = self.load(name, form, None)
        if not out:
            raise FormError("loads", "하중이 하나도 남지 않습니다")
        return out

    # supports

    def supports(self) -> list[tuple[int, dict]]:
        """[(the form's index, the support)]: a support the physics change empties is left out."""
        old_list = self.doc["supports"]
        fix_ok, temp_ok = self.target != "conduction", self.target != "elasticity"
        out = []
        for i, old in enumerate(old_list):
            if "nodes" in old and (
                i >= len(self.f["supports"]) or self.f["supports"][i] != self.shown["supports"][i]
            ):
                raise FormError(f"supports[{i}]", "이 지지는 여기서 바꾸거나 지울 수 없습니다")
        for i, s in enumerate(self.f["supports"]):
            f = f"supports[{i}]"
            old = old_list[i] if i < len(old_list) else None
            if old is not None and "nodes" in old:
                out.append((i, old))  # read-only, unchanged (checked above)
                continue
            self.use_region(s["region"], f"{f}.region", old["region"] if old else None)
            spec: dict = {"region": s["region"]}
            dropped = False
            if s["fix"]:
                if fix_ok:
                    same = old is not None and set(old.get("fix", [])) == set(s["fix"])
                    spec["fix"] = old["fix"] if same else list(s["fix"])  # type: ignore[index]
                elif self.switched:
                    dropped = True
                else:
                    raise FormError(f"{f}.fix", f"{self.ko}에는 고정 축을 둘 수 없습니다")
            if s["cooled"]:
                if temp_ok:
                    if self.f["temperature_K"] is None:
                        raise FormError(
                            "temperature_K", "냉각하는 지지가 있으면 냉각면 온도를 적어야 합니다"
                        )
                    t = self.f["temperature_K"]
                    if (
                        old is not None
                        and "temperature_K" in old
                        and t == self.shown["temperature_K"]
                    ):
                        t = old["temperature_K"]  # the field unchanged: this support's own value
                    spec["temperature_K"] = t
                elif self.switched:
                    dropped = True
                else:
                    raise FormError(f"{f}.cooled", f"{self.ko}에는 냉각 지지를 둘 수 없습니다")
            if len(spec) == 1:
                if dropped:
                    continue
                raise FormError(f, "고정 축이나 냉각 중 하나는 있어야 합니다")
            out.append((i, old if old == spec else spec))
        if not out:
            raise FormError("supports", "지지가 하나도 남지 않습니다")
        return out

    # roles

    def roles(
        self, used: list[str], kinds: dict[str, list[str]] | None = None
    ) -> tuple[dict, list[str]]:
        """(the revision's roles block, the regions made solid because a load or support sits on
        them while the form did not keep them solid). `kinds`: what sits on each used region,
        named in the refusal of a keep_out one."""
        start_role = _role_of(self.start)
        start_used = set(_used_regions(self.start))
        unlisted = _unlisted(self.start)
        final = dict(self.f["roles"])
        auto = []
        for name in used:
            role = final.get(name, unlisted)
            if role == "keep_out":
                what = "·".join((kinds or {}).get(name) or ["하중", "지지"])
                josa = "이" if (ord(what[-1]) - 0xAC00) % 28 else "가"  # after a final consonant
                raise FormError(f"roles.{name}", f"{what}{josa} 걸린 영역은 비울 수 없습니다")
            if role != "keep_solid" and (
                name not in start_used or role != start_role.get(name, unlisted)
            ):
                final[name] = "keep_solid"
                auto.append(name)
        for name, role in final.items():
            if role != unlisted and name in FACE_REGIONS and name not in self.regions:
                if name not in self.faces:
                    self.faces.append(name)
        old = self.doc.get("roles") or {}
        lists = {k: _as_list(v) for k, v in old.items()}
        order = [*_region_names(self.start), *(n for n in FACE_REGIONS if n in final)]
        for name in dict.fromkeys(order):
            a, b = start_role.get(name, unlisted), final.get(name, unlisted)
            if a == b:
                continue  # unchanged: exactly the start's membership
            for members in lists.values():
                if name in members:
                    members.remove(name)
            if b == unlisted:
                continue  # named nowhere: the default design domain, or void under roles.design
            lists.setdefault(b, []).append(name)
        out = {}
        for k in [*old, *(k for k in ROLES if k not in old)]:
            if k not in lists:
                continue
            if k in old and lists[k] == _as_list(old[k]):
                out[k] = old[k]
            elif lists[k] or k == "design":  # an empty design list means no design cell
                out[k] = lists[k]
        return out, auto

    # cases

    def cases(self, loads: dict) -> dict:
        removed = set(self.doc["loads"]) - set(loads)
        planes = {n: self.f["loads"][n]["plane"] for n in loads if n in self.f["loads"]}
        sigma = self.f["sigma_deg"]

        def need_sigma() -> float:
            if sigma is None:
                raise FormError("sigma_deg", "흔들리는 하중이 있으면 방향 σ를 적어야 합니다")
            return sigma

        def kept(mean: dict) -> dict:
            return {k: v for k, v in mean.items() if k not in removed}

        out: dict = {}
        for name, spec in self.doc["cases"].items():
            if "mean" in spec:
                mean = kept(spec["mean"])
                if mean:
                    out[name] = spec if mean == spec["mean"] else {**spec, "mean": mean}
            elif "direction" in spec:
                d = spec["direction"]
                if d["load"] in removed or planes.get(d["load"]) is None:
                    continue
                shown = self.shown["loads"].get(d["load"])
                same_plane = shown is not None and planes[d["load"]] == shown["plane"]
                same_sigma = sigma == self.shown["sigma_deg"]
                nd = {
                    **d,
                    "plane": d["plane"] if same_plane else planes[d["load"]],
                    "sigma_deg": d["sigma_deg"] if same_sigma else need_sigma(),
                }
                out[name] = spec if nd == d else {**spec, "direction": nd}
            elif "scenarios" in spec:
                scenarios = [{**s, "mean": kept(s["mean"])} for s in spec["scenarios"]]
                if all(s["mean"] for s in scenarios):
                    same = scenarios == spec["scenarios"]
                    out[name] = spec if same else {**spec, "scenarios": scenarios}
            else:
                out[name] = spec
        for load in loads:
            if load not in self.doc["loads"]:
                out[_unique(load, out)] = {"mean": {load: 1.0}, "weight": 1.0}
            plane = planes.get(load)
            if plane is not None and not any(
                "direction" in c and c["direction"]["load"] == load for c in out.values()
            ):
                out[_unique(f"{load}_swing", out)] = {
                    "direction": {"load": load, "plane": plane, "sigma_deg": need_sigma()},
                    "weight": 1.0,
                }
        if not out:
            raise FormError("loads", "하중 경우가 하나도 남지 않습니다")
        return out

    def build(self) -> tuple[dict, list[str], list[tuple[int, dict]]]:
        doc = self.doc
        if self.switched and locked_conditions(self.start):
            raise FormError(
                "physics",
                "이 출발점에는 지금 물리에서만 쓸 수 있는 조건이 있어 물리를 바꿀 수 없습니다",
            )
        if self.switched:
            needs = [k for k in MATERIAL_NEEDS[self.target] if k not in self.start["material"]]
            if needs:
                josa = "로" if (ord(self.ko[-1]) - 0xAC00) % 28 in (0, 8) else "으로"
                raise FormError(
                    "physics",
                    f"출발점의 재료에 {needs[0]} 값이 없어 {self.ko}{josa} 바꿀 수 없습니다",
                )
            doc["physics"] = [self.target]
            doc["units"] = dict(UNITS[self.target])
        loads = self.loads()
        supports = self.supports()
        sited = {**doc, "loads": loads, "supports": [s for _, s in supports]}
        roles, auto = self.roles(_used_regions(sited), _region_kinds(sited))
        cases = self.cases(loads)
        (key,) = self.start["constraint"]
        value = self.f["constraint"][key]
        if doc["constraint"][key] != value:
            doc["constraint"] = {key: value}
        for name in (n for n in FACE_REGIONS if n in self.faces):
            doc["regions"][name] = dict(FACE_REGIONS[name])
        doc["loads"], doc["cases"] = loads, cases
        doc["supports"] = [s for _, s in supports]
        if isinstance(doc.get("provenance"), dict):
            doc["provenance"]["author"] = "editor"
        else:
            doc["provenance"] = {"author": "editor"}
        if not roles:
            doc.pop("roles", None)
        elif "roles" in doc:
            doc["roles"] = roles
        else:  # a new roles block goes after the regions it names
            items = list(doc.items())
            at = next((i + 1 for i, (k, _) in enumerate(items) if k == "regions"), len(items))
            doc = dict([*items[:at], ("roles", roles), *items[at:]])
        return doc, auto, supports


def _changes(
    start: dict, doc: dict, auto: list[str], supports: list[tuple[int, dict]], target: str
) -> list[dict]:
    """What the revision changes against the start, in the file's order, each in Korean."""
    out: list[dict] = []
    ko = PHYSICS_KO[target]
    kinds = LOAD_KINDS[target]

    def add(field: str, what: str) -> None:
        out.append({"field": field, "what": what})

    a, b = start["physics"][0], doc["physics"][0]
    if a != b:
        add("physics", f"{PHYSICS_KO[a]} → {PHYSICS_KO[b]} (단위도 맞췄습니다)")
    for name in doc["regions"]:
        if name not in start["regions"]:
            add(f"regions.{name}", "격자 면 영역을 추가했습니다")

    sr, dr = _role_of(start), _role_of(doc)
    unlisted = _unlisted(start)
    for name in dict.fromkeys([*sr, *dr]):
        ra, rb = sr.get(name, unlisted), dr.get(name, unlisted)
        if ra == rb:
            continue  # the file is as the start: no change, even where a load undid the form's
        # the server's doing only where it made the region solid; a user's choice in its words
        add(f"roles.{name}", AUTO_SOLID if name in auto else f"{ROLE_KO[ra]} → {ROLE_KO[rb]}")

    allowed = {"fix": target != "conduction", "temperature_K": target != "elasticity"}
    by_index = dict(supports)
    for i, sa in enumerate(start["supports"]):
        f = f"supports[{i}]"
        sb = by_index.get(i)
        if sb is None:
            gone = not any(allowed[k] for k in ("fix", "temperature_K") if k in sa)
            add(f, f"{ko}에서 쓰지 않는 지지라 뺐습니다" if gone else "지웠습니다")
            continue
        for k in ("region", "fix", "temperature_K"):
            va, vb = sa.get(k), sb.get(k)
            if k == "fix" and va is not None and vb is not None and set(va) == set(vb):
                continue
            if va != vb:
                dropped = vb is None and not allowed.get(k, True)
                add(
                    f"{f}.{k}",
                    f"{ko}에서 쓰지 않아 뺐습니다" if dropped else f"{_fmt(va, k)} → {_fmt(vb, k)}",
                )
    for i in by_index:
        if i >= len(start["supports"]):
            add(f"supports[{i}]", "추가했습니다")

    for name, la in start["loads"].items():
        lb = doc["loads"].get(name)
        if lb is None:
            gone = _kind(la) not in kinds
            add(f"loads.{name}", f"{ko}에서 쓰지 않는 하중이라 뺐습니다" if gone else "지웠습니다")
            continue
        for k in ("region", "force_N", "power_W", "spread", "delta_T_K"):
            if la.get(k) != lb.get(k):
                va, vb = la.get(k), lb.get(k)
                words = _force_change(va, vb) if k == "force_N" else None
                add(f"loads.{name}.{k}", words or f"{_fmt(va, k)} → {_fmt(vb, k)}")
    for name in doc["loads"]:
        if name not in start["loads"]:
            add(f"loads.{name}", "추가했습니다")

    for name, ca in start["cases"].items():
        cb = doc["cases"].get(name)
        if cb is None:
            if "direction" in ca and ca["direction"]["load"] in doc["loads"]:
                add(f"cases.{name}", "방향 불확실성을 껐습니다")
            else:
                add(f"cases.{name}", "남은 하중이 없어 지웠습니다")
            continue
        if "direction" in ca:
            for k in ("plane", "sigma_deg"):
                va, vb = ca["direction"][k], cb["direction"][k]
                if va != vb:
                    add(f"cases.{name}.direction.{k}", f"{_fmt(va, k)} → {_fmt(vb, k)}")
        else:
            for k in ("mean", "scenarios"):
                if k in ca and ca[k] != cb[k]:
                    add(f"cases.{name}.{k}", "빠진 하중의 계수를 뺐습니다")
    for name in doc["cases"]:
        if name not in start["cases"]:
            add(f"cases.{name}", "추가했습니다")

    (key,) = start["constraint"]
    if start["constraint"][key] != doc["constraint"][key]:
        add(
            f"constraint.{key}",
            f"{_fmt(start['constraint'][key], key)} → {_fmt(doc['constraint'][key], key)}",
        )
    return out


def apply_form(start: dict, form: dict) -> tuple[dict, list[dict]]:
    """(the revision: the start with the form applied, `provenance.author: editor` and no
    confirmation; its changes against the start `[{"field", "what"}]`). The start is not
    modified; the same start and form give the same revision."""
    checked = _check_form(start, form)
    doc, auto, supports = _Apply(start, checked).build()
    return doc, _changes(start, doc, auto, supports, checked["physics"])


# the file


class _Dumper(yaml.SafeDumper):
    """safe_dump that never writes an anchor or alias, even for a value used twice."""

    def ignore_aliases(self, data: object) -> bool:
        return True


def dump_scene(doc: dict, header: str) -> str:
    """The revision's YAML: one comment line (`header`, whitespace folded so it stays one line)
    and the document in its own key order. Only plain data is written (SafeDumper refuses any
    other type), as one document with no anchors; strings are quoted wherever YAML needs it."""
    prov = doc.get("provenance")
    if "confirmation" in doc or not isinstance(prov, dict) or prov.get("author") != "editor":
        raise ValueError("a revision is written by the editor and carries no confirmation")
    body = yaml.dump(
        doc,
        Dumper=_Dumper,
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=None,
        width=100,
    )
    return f"# {' '.join(str(header).split())}\n{body}"


# run settings


def grid_cells(bounds_mm: list, h: float) -> int:
    """Cells of the grid over `[[x0, y0, z0], [x1, y1, z1]]` at `h`, as the engine counts them:
    max(1, round(extent / h)) per axis (Python's round, half to even)."""
    lo, hi = bounds_mm
    n = 1
    for a, b in zip(lo, hi, strict=True):
        n *= max(1, round((float(b) - float(a)) / h))
    return n


def check_run(run: dict, bounds_mm: list, max_cells: int) -> dict:
    """`{h_mm, max_iter, max_usd}` checked: h one of H_CHOICES whose grid stays within
    `max_cells`, 1 <= max_iter <= 300 (an integer), 0 < max_usd <= 0.25."""
    _keys(run, "", RUN_KEYS)
    h = run["h_mm"]
    if isinstance(h, bool) or not isinstance(h, int | float) or h not in H_CHOICES:
        raise FormError(
            "h_mm", f"h는 {', '.join(_num_text(x) for x in H_CHOICES)} mm 중 하나여야 합니다"
        )
    cells = grid_cells(bounds_mm, float(h))
    if cells > max_cells:
        raise FormError(
            "h_mm", f"h {_num_text(h)} mm에서는 셀이 {cells:,}개로 상한 {max_cells:,}개를 넘습니다"
        )
    it = run["max_iter"]
    if isinstance(it, bool) or not isinstance(it, int):
        raise FormError("max_iter", "정수여야 합니다")
    if not 1 <= it <= MAX_ITER:
        raise FormError("max_iter", f"1 이상 {MAX_ITER} 이하여야 합니다")
    usd = _number(run["max_usd"], "max_usd", 0, MAX_USD, lo_open=True)
    return {"h_mm": float(h), "max_iter": it, "max_usd": usd}
