"""Build a `Problem` from a scene file (`schema: trabec.scene/1`): data only, no code per shape.

The format, its conventions and its JSON Schema live in `trabec.problem.scene_schema`; this
module reads a file strictly (a key given twice is an error), checks everything the schema cannot
(names, physics-dependent keys, empty regions, loads on solid, mesh paths and units) and builds
the same `Problem` an example module builds. Every refusal is a `SceneError` whose message
starts with the offending field.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from dataclasses import dataclass, fields, replace
from datetime import date
from pathlib import Path

import numpy as np
import torch
import yaml

from trabec.problem.domain import Domain, cell_centres, node_coords
from trabec.problem.loads import (
    LoadBasis,
    ThermalLoads,
    couple_about_axis,
    inertia_relief,
    nodes_of,
    three_node_clamp,
)
from trabec.problem.problem import Problem, require_loads_on_solid
from trabec.problem.scene_schema import (
    AUTHORS,
    AXES,
    BUILTIN_REGIONS,
    CREDENTIAL_PATTERN,
    DIGEST_PATTERN,
    FACES,
    LOAD_KINDS,
    MATERIAL_NEEDS,
    MESH_SUFFIXES,
    MESH_UNITS,
    PHYSICS,
    PLANES,
    SCHEMA,
    SELECTORS,
    SHAPES,
    SPREADS,
    SUPPORT_NODES,
    TOP_OPTIONAL,
    TOP_REQUIRED,
    UNITS,
    VIAS,
    scene_json_schema,
)
from trabec.problem.spec import (
    Case,
    Material,
    RunSettings,
    ThermalMaterial,
    ThermoElasticMaterial,
    direction_case,
    discrete_case,
)
from trabec.problem.voxelise import inside_mesh, read_triangles

__all__ = ["SceneBuild", "SceneError", "build_scene", "is_scene", "load_scene", "parse_yaml",
           "read_yaml", "scene_json_schema"]  # fmt: skip


class SceneError(ValueError):
    """A scene that cannot be built; the message starts with the offending field."""

    def __init__(self, field: str, message: str):
        super().__init__(f"{field}: {message}")
        self.field = field


@dataclass(frozen=True)
class Region:
    cells: torch.Tensor  # (nx, ny, nz) bool
    nodes: torch.Tensor  # (nx+1, ny+1, nz+1) bool, the nodes supports and loads use
    face: str | None = None  # a `face` selector's grid face ("+z", ...); None for other regions
    nodes_only: bool = False  # a `shared_nodes` region: no cell, only nodes for loads/supports


@dataclass(frozen=True)
class SceneBuild:
    """A built scene: the problem plus what a summary shows (`tools/scene_check.py`)."""

    problem: Problem
    physics: str
    regions: dict[str, Region]
    load_nodes: dict[str, int]  # loaded nodes per load (a uniform delta_T_K load has none)
    density_g_cm3: float | None
    provenance: dict
    temperature_K: float | None  # the held supports' temperature, T = 0 in the solve
    source_bounds_mm: tuple[tuple[float, ...], tuple[float, ...]]  # source and envelope box
    source: str  # what the geometry source is, with a mesh's unit, scale and offset
    support_nodes: tuple[int, ...] = ()  # nodes each support fixes or holds, in file order


def is_scene(raw: object) -> bool:
    """True for a parsed problem file that is a scene (it has a top-level `schema` key)."""
    return isinstance(raw, dict) and "schema" in raw


def read_yaml(path: str | Path) -> object:
    """The parsed YAML (or JSON) file; SceneError naming the key path for a mapping key given
    twice (PyYAML would keep the last one silently)."""
    return parse_yaml(Path(path).read_text())


def parse_yaml(text: str) -> object:
    """`read_yaml` of text already read, so a caller can parse and keep the very same bytes."""
    node = yaml.compose(text, Loader=yaml.SafeLoader)
    if node is not None:
        _no_duplicate_keys(node, "")
    return yaml.safe_load(text)


def _no_duplicate_keys(node: yaml.Node, field: str) -> None:
    if isinstance(node, yaml.MappingNode):
        seen: dict[str, int] = {}
        for k, v in node.value:
            key = str(k.value)
            f = f"{field}.{key}" if field else key
            line = k.start_mark.line + 1
            if key in seen and key != "<<":
                raise SceneError(f, f"given twice (lines {seen[key]} and {line})")
            seen[key] = line
            _no_duplicate_keys(v, f)
    elif isinstance(node, yaml.SequenceNode):
        for i, v in enumerate(node.value):
            _no_duplicate_keys(v, f"{field}[{i}]")


def load_scene(source: str | Path | dict, base_dir: Path | None = None, **overrides) -> Problem:
    """Problem from a scene file (YAML or JSON) or an already parsed scene.

    Mesh paths are relative to the file's directory (`base_dir`, default the current directory,
    for a dict). `overrides` replace RunSettings fields as for an example: `h_mm` rebuilds the
    grid, `direction_sigma_deg` sets the sigma of every direction-uncertain case and
    `volume_fraction` replaces the constraint; an unknown name is a TypeError."""
    return build_scene(source, base_dir, **overrides).problem


def build_scene(
    source: str | Path | dict,
    base_dir: Path | None = None,
    *,
    max_cells: int | None = None,
    **overrides,
) -> SceneBuild:
    """`load_scene` with the regions and provenance kept for a summary. A grid of more than
    `max_cells` cells is refused before anything is allocated."""
    known = {f.name for f in fields(RunSettings)}
    if unknown := set(overrides) - known:
        raise TypeError(f"unknown RunSettings override(s) {sorted(unknown)}; known {sorted(known)}")
    if isinstance(source, dict):
        raw, default_name = source, "scene"
        base = Path.cwd() if base_dir is None else Path(base_dir)
    else:
        path = Path(source)
        raw, default_name = read_yaml(path), path.stem
        base = path.parent if base_dir is None else Path(base_dir)
    return _Builder(raw, default_name, base, overrides, max_cells).build()


# small checks


def _mapping(v: object, field: str) -> dict:
    if not isinstance(v, dict):
        raise SceneError(field, f"expected a mapping, got {v!r}")
    return v


def _keys(v: object, field: str, required: tuple[str, ...], optional: tuple[str, ...] = ()):
    m = _mapping(v, field)
    if missing := [k for k in required if k not in m]:
        raise SceneError(f"{field}.{missing[0]}" if field else missing[0], "required")
    if extra := sorted(set(m) - set(required) - set(optional)):
        raise SceneError(f"{field}.{extra[0]}" if field else str(extra[0]), "unknown key")
    return m


# a plain decimal or scientific number; YAML 1.1 reads 2.1e5 (no dot or no signed exponent) as text
_DECIMAL = re.compile(r"[+-]?([0-9]+(\.[0-9]*)?|\.[0-9]+)([eE][+-]?[0-9]+)?")


def _number(v: object, field: str, *, positive: bool = False, nonneg: bool = False) -> float:
    if isinstance(v, str) and _DECIMAL.fullmatch(v) and math.isfinite(float(v)):
        v = float(v)
    if isinstance(v, bool) or not isinstance(v, int | float) or not math.isfinite(float(v)):
        raise SceneError(field, f"expected a finite number, got {v!r}")
    x = float(v)
    if positive and not x > 0.0:
        raise SceneError(field, f"must be positive, got {v!r}")
    if nonneg and x < 0.0:
        raise SceneError(field, f"must not be negative, got {v!r}")
    return x


def _vec3(v: object, field: str) -> tuple[float, float, float]:
    if not (isinstance(v, list | tuple) and len(v) == 3):
        raise SceneError(field, f"expected three numbers (x, y, z), got {v!r}")
    return tuple(_number(c, f"{field}[{i}]") for i, c in enumerate(v))  # type: ignore[return-value]


def _name(v: object, field: str) -> str:
    if not isinstance(v, str) or not v:
        raise SceneError(field, f"expected a name, got {v!r}")
    return v


def _names(v: object, field: str) -> list[str]:
    """A name or a list of names."""
    items = [v] if isinstance(v, str) else v
    if not isinstance(items, list):
        raise SceneError(field, f"expected a name or a list of names, got {v!r}")
    return [_name(s, f"{field}[{i}]") for i, s in enumerate(items)]


def _nodes_only(name: object) -> str:
    """The message for a nodes-only region where cells are needed."""
    return (
        f"region {name!r} selects nodes only (shared_nodes); use it for loads, supports or masses"
    )


# shapes


@dataclass(frozen=True)
class _Shape:
    kind: str
    spec: dict

    def bounds(self, field: str) -> tuple[np.ndarray, np.ndarray]:
        s = self.spec
        if self.kind == "box":
            return np.array(s["min_mm"]), np.array(s["max_mm"])
        if self.kind == "slot":
            if s["length_mm"] is None:
                raise SceneError(f"{field}.slot.length_mm", "required where the slot sets the grid")
            a, b, r, k = np.array(s["a_mm"]), np.array(s["b_mm"]), s["r_mm"], AXES.index(s["axis"])
            lo, hi = np.minimum(a, b) - r, np.maximum(a, b) + r
            lo[k], hi[k] = a[k] - s["length_mm"] / 2, a[k] + s["length_mm"] / 2
            return lo, hi
        c, r = np.array(s["centre_mm"]), s["r_mm"]
        if self.kind == "sphere":
            return c - r, c + r
        if s["length_mm"] is None:
            raise SceneError(
                f"{field}.cylinder.length_mm", "required where the cylinder sets the grid"
            )
        half = np.full(3, r)
        half[AXES.index(s["axis"])] = s["length_mm"] / 2
        return c - half, c + half

    def contains(self, X: torch.Tensor, Y: torch.Tensor, Z: torch.Tensor, eps: float):
        s, P = self.spec, (X, Y, Z)
        if self.kind == "box":
            out = torch.ones_like(X, dtype=torch.bool)
            for a in range(3):
                out &= (P[a] >= s["min_mm"][a] - eps) & (P[a] <= s["max_mm"][a] + eps)
            return out
        if self.kind == "slot":  # (b, c): the two axes across the slot's axis k, in axis order
            k = AXES.index(s["axis"])
            ib, ic = (i for i in range(3) if i != k)
            a, b, r = s["a_mm"], s["b_mm"], s["r_mm"]
            L = math.hypot(b[ib] - a[ib], b[ic] - a[ic])
            ub, uc = (b[ib] - a[ib]) / L, (b[ic] - a[ic]) / L
            db, dc = P[ib] - a[ib], P[ic] - a[ic]
            t = (db * ub + dc * uc).clamp(0.0, L)  # the nearest point of the segment, in plan
            out = torch.hypot(db - t * ub, dc - t * uc) <= r + eps
            if s["length_mm"] is not None:
                out &= (P[k] - a[k]).abs() <= s["length_mm"] / 2 + eps
            return out
        c, r = s["centre_mm"], s["r_mm"]
        if self.kind == "sphere":
            return sum((P[a] - c[a]) ** 2 for a in range(3)) <= (r + eps) ** 2
        k = AXES.index(s["axis"])
        out = sum((P[a] - c[a]) ** 2 for a in range(3) if a != k) <= (r + eps) ** 2
        if s["length_mm"] is not None:
            out &= (P[k] - c[k]).abs() <= s["length_mm"] / 2 + eps
        return out


def _shape(kind: str, spec: object, field: str) -> _Shape:
    f = f"{field}.{kind}"
    if kind == "box":
        m = _keys(spec, f, ("min_mm", "max_mm"))
        lo, hi = _vec3(m["min_mm"], f"{f}.min_mm"), _vec3(m["max_mm"], f"{f}.max_mm")
        if not all(b > a for a, b in zip(lo, hi, strict=True)):
            raise SceneError(f"{f}.max_mm", f"must exceed min_mm on every axis, got {lo} / {hi}")
        return _Shape("box", {"min_mm": lo, "max_mm": hi})
    if kind == "sphere":
        m = _keys(spec, f, ("centre_mm", "r_mm"))
        return _Shape(
            "sphere",
            {
                "centre_mm": _vec3(m["centre_mm"], f"{f}.centre_mm"),
                "r_mm": _number(m["r_mm"], f"{f}.r_mm", positive=True),
            },
        )
    if kind == "cylinder":
        m = _keys(spec, f, ("axis", "centre_mm", "r_mm"), ("length_mm",))
        if m["axis"] not in AXES:
            raise SceneError(f"{f}.axis", f"must be one of {list(AXES)}, got {m['axis']!r}")
        length = m.get("length_mm")
        return _Shape(
            "cylinder",
            {
                "axis": m["axis"],
                "centre_mm": _vec3(m["centre_mm"], f"{f}.centre_mm"),
                "r_mm": _number(m["r_mm"], f"{f}.r_mm", positive=True),
                "length_mm": None
                if length is None
                else _number(length, f"{f}.length_mm", positive=True),
            },
        )
    if kind == "slot":
        m = _keys(spec, f, ("axis", "a_mm", "b_mm", "r_mm"), ("length_mm",))
        if m["axis"] not in AXES:
            raise SceneError(f"{f}.axis", f"must be one of {list(AXES)}, got {m['axis']!r}")
        a, b = _vec3(m["a_mm"], f"{f}.a_mm"), _vec3(m["b_mm"], f"{f}.b_mm")
        k = AXES.index(m["axis"])
        if b[k] != a[k]:
            raise SceneError(
                f"{f}.b_mm", f"must share a_mm's {m['axis']} coordinate {a[k]}, got {b[k]}"
            )
        if a == b:
            raise SceneError(f"{f}.b_mm", "equals a_mm: use a cylinder")
        length = m.get("length_mm")
        return _Shape(
            "slot",
            {
                "axis": m["axis"],
                "a_mm": a,
                "b_mm": b,
                "r_mm": _number(m["r_mm"], f"{f}.r_mm", positive=True),
                "length_mm": None
                if length is None
                else _number(length, f"{f}.length_mm", positive=True),
            },
        )
    raise SceneError(field, f"unknown shape {kind!r}; one of {list(SHAPES)}")


def _one_shape(spec: object, field: str, extra: tuple[str, ...] = ()) -> _Shape:
    """The single shape of a mapping like {box: {...}} (plus the keys `extra`)."""
    m = _mapping(spec, field)
    kinds = [k for k in m if k in SHAPES]
    if len(kinds) != 1 or set(m) - set(kinds) - set(extra):
        raise SceneError(field, f"expected exactly one of {list(SHAPES)}, got keys {sorted(m)}")
    return _shape(kinds[0], m[kinds[0]], field)


# the builder


class _Builder:
    def __init__(
        self,
        raw: object,
        default_name: str,
        base: Path,
        overrides: dict,
        max_cells: int | None = None,
    ):
        self.max_cells = max_cells
        self.raw = _keys(raw, "", TOP_REQUIRED, TOP_OPTIONAL)
        self.base = base
        self.overrides = overrides
        name = self.raw.get("name", default_name)
        self.name = _name(name, "name")

    def build(self) -> SceneBuild:
        r = self.raw
        if r["schema"] != SCHEMA:
            raise SceneError("schema", f"this engine reads {SCHEMA!r}, got {r['schema']!r}")
        self.physics = self._physics()
        provenance = self._provenance()
        self._confirmation()
        self._units()
        material, density = self._material()
        self._grid()
        self.regions = self._regions()
        domain, anchors = self._roles()
        loads = self._loads()
        fixed, held = self._supports(domain)
        F, names, rows, thermal = self._basis(loads, held)
        F = self._inertia_relief(domain, F)
        cases, sigma_deg = self._cases(loads, rows, len(names))
        basis = LoadBasis(F=F, names=names, fixed=fixed, thermal=thermal)
        load_nodes = {}
        for load, spec in loads.items():  # every loaded node touches a solid cell, named per load
            if spec["kind"] == "delta_T_K":  # a uniform temperature change: no loaded node
                continue
            if spec["kind"] == "moment_Nmm":  # the parts' nodes, each counted once
                nodes = torch.zeros(tuple(n + 1 for n in self.shape), dtype=torch.bool)
                for region, _ in spec["parts"]:
                    nodes = nodes | self.regions[region].nodes
                where = f"parts {[region for region, _ in spec['parts']]}"
            else:
                nodes, where = self.regions[spec["region"]].nodes, f"region {spec['region']!r}"
            try:
                require_loads_on_solid(self.name, domain, basis.only(list(rows[load].values())))
            except ValueError as e:
                raise SceneError(f"loads.{load}", f"{where}: {e}") from None
            load_nodes[load] = int(nodes.sum())
        settings = RunSettings(
            h_mm=self.h,
            volume_fraction=self._volume_fraction(domain, density),
            k=self._objective(),
            direction_sigma_deg=sigma_deg,
            material=material,
            penalties={},
        )
        settings = replace(settings, **self._checked_overrides())
        problem = Problem(
            name=self.name,
            settings=settings,
            domain=domain,
            basis=basis,
            cases=cases,
            anchors=anchors,
            reference=self._reference(domain),
        )
        return SceneBuild(
            problem,
            self.physics,
            self.regions,
            load_nodes,
            density,
            provenance,
            self.temperature_K,
            self.bounds_mm,
            self.source_desc,
            support_nodes=self.support_nodes,
        )

    # blocks, in file order

    def _physics(self) -> str:
        p = self.raw["physics"]
        if not (isinstance(p, list) and p):
            raise SceneError("physics", f"expected a non-empty list of {list(PHYSICS)}, got {p!r}")
        for i, name in enumerate(p):
            if name not in PHYSICS:
                raise SceneError(f"physics[{i}]", f"must be one of {list(PHYSICS)}, got {name!r}")
        if len(set(p)) != len(p):
            raise SceneError("physics", f"lists a physics twice: {p}")
        self.physics_list = list(p)
        return p[0]

    def _units(self) -> None:
        u = _mapping(self.raw["units"], "units")
        allowed = {k: v for phys in PHYSICS for k, v in UNITS[phys].items()}
        for key in u:
            if key not in allowed:
                raise SceneError(f"units.{key}", f"unknown unit; known {sorted(allowed)}")
        for phys in self.physics_list:
            for key, want in UNITS[phys].items():
                if key not in u:
                    raise SceneError(f"units.{key}", f"required by physics {phys} (use {want!r})")
        for key, got in u.items():
            if got != allowed[key]:
                raise SceneError(
                    f"units.{key}", f"the engine works in {allowed[key]!r}, got {got!r}"
                )

    def _material(
        self,
    ) -> tuple[Material | ThermalMaterial | ThermoElasticMaterial, float | None]:
        m = _keys(
            self.raw["material"],
            "material",
            ("source",),
            ("E0", "nu", "alpha", "k0", "density_g_cm3"),
        )
        if not isinstance(m["source"], str) or not m["source"].strip():
            raise SceneError(
                "material.source", "say where the values come from (or that they are assumed)"
            )
        for phys in self.physics_list:
            for key in MATERIAL_NEEDS[phys]:
                if key not in m:
                    raise SceneError(f"material.{key}", f"required by physics {phys}")
        constraint = _mapping(self.raw["constraint"], "constraint")
        if "mass_g" in constraint and "density_g_cm3" not in m:
            raise SceneError("material.density_g_cm3", "required by constraint.mass_g")
        density = None
        if "density_g_cm3" in m:
            density = _number(m["density_g_cm3"], "material.density_g_cm3", positive=True)
        alpha = None
        if "alpha" in m:  # 1 / K; optional (and unused) outside thermoelastic
            alpha = _number(m["alpha"], "material.alpha", positive=True)
        if len(self.physics_list) > 1:
            raise SceneError(
                "physics", f"{self.physics_list}: coupled physics is not supported yet; list one"
            )
        if self.physics == "conduction":
            k0 = _number(m["k0"], "material.k0", positive=True)
            return ThermalMaterial(k0=k0, source=m["source"]), density
        E0 = _number(m["E0"], "material.E0", positive=True)
        nu = _number(m["nu"], "material.nu")
        if not -1.0 < nu < 0.5:
            raise SceneError("material.nu", f"must be in (-1, 0.5), got {nu}")
        if self.physics == "thermoelastic":
            k0 = _number(m["k0"], "material.k0", positive=True)
            material = ThermoElasticMaterial(E0=E0, nu=nu, alpha=alpha, k0=k0, source=m["source"])
            return material, density  # type: ignore[return-value]
        return Material(E0=E0, nu=nu, source=m["source"]), density

    def _grid(self) -> None:
        g = _keys(self.raw["geometry"], "geometry", ("source", "h_mm"), ("envelope",))
        h = self.overrides.get("h_mm", g["h_mm"])
        self.h = _number(h, "geometry.h_mm", positive=True)
        src = _mapping(g["source"], "geometry.source")
        kind = src.get("kind")
        self.items: dict[str, _Shape] = {}
        source_shapes: list[_Shape] = []
        tri = None
        desc = str(kind)
        if kind == "box":
            m = _keys(src, "geometry.source", ("kind", "min_mm", "max_mm"))
            source_shapes = [
                _shape("box", {k: m[k] for k in ("min_mm", "max_mm")}, "geometry.source")
            ]
            bounds = [source_shapes[0].bounds("geometry.source")]
        elif kind == "primitives":
            m = _keys(src, "geometry.source", ("kind", "items"))
            if not (isinstance(m["items"], list) and m["items"]):
                raise SceneError("geometry.source.items", "expected a non-empty list of shapes")
            bounds = []
            for i, item in enumerate(m["items"]):
                f = f"geometry.source.items[{i}]"
                name = _name(_mapping(item, f).get("name"), f"{f}.name")
                if name in self.items or name in BUILTIN_REGIONS:
                    raise SceneError(f"{f}.name", f"{name!r} is used twice or is reserved")
                shape = _one_shape(item, f, extra=("name",))
                self.items[name] = shape
                source_shapes.append(shape)
                bounds.append(shape.bounds(f))
            desc = f"primitives {list(self.items)}"
        elif kind == "mesh":
            tri, desc = self._mesh(src)
            bounds = [(tri.reshape(-1, 3).min(axis=0), tri.reshape(-1, 3).max(axis=0))]
        else:
            raise SceneError(
                "geometry.source.kind", f"must be box, primitives or mesh, got {kind!r}"
            )
        envelope = None
        if "envelope" in g:
            envelope = _one_shape(g["envelope"], "geometry.envelope")
            bounds.append(envelope.bounds("geometry.envelope"))
        lo = np.min([b[0] for b in bounds], axis=0)
        hi = np.max([b[1] for b in bounds], axis=0)
        self.bounds_mm = (tuple(float(v) for v in lo), tuple(float(v) for v in hi))
        self.source_desc = desc
        if not all(math.isfinite(float(e) / self.h) for e in hi - lo):  # a subnormal h
            raise SceneError("geometry.h_mm", f"{self.h!r} is too small for this geometry")
        self.shape = tuple(max(1, round(float(e) / self.h)) for e in hi - lo)
        cells = math.prod(self.shape)
        if self.max_cells is not None and cells > self.max_cells:
            raise SceneError("geometry.h_mm", f"{cells} cells exceed the limit {self.max_cells}")
        self.origin = tuple(float(v) for v in lo)
        self.centres = cell_centres(self.shape, self.h, self.origin)  # type: ignore[arg-type]
        eps = 1e-9 * self.h
        inside = torch.zeros(self.shape, dtype=torch.bool)
        for s in source_shapes:
            inside |= s.contains(*self.centres, eps)
        if tri is not None:
            inside |= inside_mesh(tri, self.shape, self.h, self.origin)
        self.source_cells = inside
        self.envelope_cells = (
            envelope.contains(*self.centres, eps)
            if envelope is not None
            else torch.zeros(self.shape, dtype=torch.bool)
        )
        if not inside.any():
            raise SceneError("geometry.source", f"holds no cell centre at h {self.h}")
        if envelope is not None and not self.envelope_cells.any():
            raise SceneError("geometry.envelope", f"holds no cell centre at h {self.h}")
        for i, (name, shape) in enumerate(self.items.items()):
            if not shape.contains(*self.centres, eps).any():
                raise SceneError(
                    f"geometry.source.items[{i}]", f"{name!r} holds no cell centre at h {self.h}"
                )
        self.has_envelope = envelope is not None

    def _mesh(self, src: dict) -> tuple[np.ndarray, str]:
        """Triangles in mm of a mesh source, and its description; the path must stay inside the
        scene's directory, and the unit is required (OBJ and STL files carry none)."""
        f = "geometry.source"
        m = _keys(src, f, ("kind", "path", "unit"), ("scale", "offset_mm"))
        rel = Path(_name(m["path"], f"{f}.path"))
        if rel.is_absolute():
            raise SceneError(
                f"{f}.path", f"{rel} is absolute; give a path inside the scene's directory"
            )
        base = self.base.resolve()
        path = (base / rel).resolve()  # symlinks and .. resolved
        if not path.is_relative_to(base):
            raise SceneError(f"{f}.path", f"{rel} leaves the scene's directory {base}")
        if path.suffix.lower() not in MESH_SUFFIXES:
            raise SceneError(f"{f}.path", f"{rel}: only {list(MESH_SUFFIXES)} meshes are read")
        if not path.is_file():
            raise SceneError(f"{f}.path", f"no mesh file at {rel}")
        if m["unit"] not in MESH_UNITS:
            raise SceneError(f"{f}.unit", f"must be one of {list(MESH_UNITS)}, got {m['unit']!r}")
        scale = _number(m.get("scale", 1.0), f"{f}.scale", positive=True)
        offset = _vec3(m.get("offset_mm", [0.0, 0.0, 0.0]), f"{f}.offset_mm")
        try:
            tri = read_triangles(path)
        except ValueError as e:
            raise SceneError(f"{f}.path", str(e)) from None
        tri = tri * (MESH_UNITS[m["unit"]] * scale) + np.asarray(offset)
        desc = f"mesh {rel} in {m['unit']} x scale {scale:g}, offset {offset} mm"
        return tri, desc

    def _region_of_cells(self, cells: torch.Tensor) -> Region:
        return Region(cells, nodes_of(cells))

    def _regions(self) -> dict[str, Region]:
        specs = _mapping(self.raw["regions"], "regions")
        for name in specs:
            if name in self.items or name in BUILTIN_REGIONS:
                raise SceneError(
                    f"regions.{name}", "clashes with a source item or a built-in region"
                )
        done: dict[str, Region] = {
            n: self._region_of_cells(s.contains(*self.centres, 1e-9 * self.h))
            for n, s in self.items.items()
        }
        done["source"] = self._region_of_cells(self.source_cells)
        if self.has_envelope:  # without geometry.envelope the name is unknown, not empty
            done["envelope"] = self._region_of_cells(self.envelope_cells)
        visiting: list[str] = []

        def ref(name: object, field: str) -> Region:
            name = _name(name, field)
            if name in done:
                return done[name]
            if name not in specs:
                raise SceneError(field, f"unknown region {name!r}")
            if name in visiting:
                raise SceneError(f"regions.{name}", f"refers to itself via {visiting}")
            visiting.append(name)
            done[name] = make(name, specs[name], f"regions.{name}")
            visiting.pop()
            return done[name]

        def make(name: str, spec: object, field: str) -> Region:
            m = _mapping(spec, field)
            sel = [k for k in m if k in SELECTORS]
            if len(sel) != 1:
                raise SceneError(
                    field, f"expected exactly one selector of {list(SELECTORS)}, got {sorted(m)}"
                )
            kind = sel[0]
            if kind == "face":
                _keys(m, field, ("face",), ("within",))
                face = m["face"]
                if face not in FACES:
                    raise SceneError(f"{field}.face", f"must be one of {list(FACES)}, got {face!r}")
                a, end = AXES.index(face[1]), face[0] == "+"
                cells = torch.zeros(self.shape, dtype=torch.bool)
                index = [slice(None)] * 3
                index[a] = -1 if end else 0
                cells[tuple(index)] = True
                if "within" in m:
                    cells &= cells_of(m["within"], f"{field}.within")
                nodes = nodes_of(cells)
                plane = torch.zeros_like(nodes)
                plane[tuple(index)] = True  # the same layer index: the face's node plane
                region = Region(cells, nodes & plane, face)
            elif kind in SHAPES:
                region = self._region_of_cells(
                    _one_shape(m, field).contains(*self.centres, 1e-9 * self.h)
                )
            else:
                _keys(m, field, (kind,))
                parts = m[kind]
                if not (isinstance(parts, list) and len(parts) >= 2):
                    raise SceneError(
                        f"{field}.{kind}",
                        f"expected a list of two or more region names, got {parts!r}",
                    )
                rs = [ref(p, f"{field}.{kind}[{i}]") for i, p in enumerate(parts)]
                for i, (p, q) in enumerate(zip(parts, rs, strict=True)):
                    if q.nodes_only and kind != "shared_nodes":  # only shared_nodes takes them
                        raise SceneError(f"{field}.{kind}[{i}]", _nodes_only(p))
                if kind == "union":
                    cells, nodes = rs[0].cells.clone(), rs[0].nodes.clone()
                    for q in rs[1:]:
                        cells |= q.cells
                        nodes |= q.nodes
                    region = Region(cells, nodes)
                elif kind == "difference":  # the first minus the others; it keeps its nodes
                    cells = rs[0].cells.clone()  # that a kept cell touches
                    for q in rs[1:]:
                        cells &= ~q.cells
                    region = Region(cells, rs[0].nodes & nodes_of(cells))
                elif kind == "intersection":  # the common cells; the nodes all offer that a
                    cells, nodes = rs[0].cells.clone(), rs[0].nodes.clone()  # common cell touches
                    for q in rs[1:]:
                        cells &= q.cells
                        nodes &= q.nodes
                    region = Region(cells, nodes & nodes_of(cells))
                else:  # shared_nodes: no cell, the nodes every operand offers
                    nodes = rs[0].nodes.clone()
                    for q in rs[1:]:
                        nodes &= q.nodes
                    region = Region(torch.zeros(self.shape, dtype=torch.bool), nodes, None, True)
            if region.nodes_only:
                if not region.nodes.any():
                    raise SceneError(field, f"region {name!r} selects no node at h {self.h}")
            elif not region.cells.any() or not region.nodes.any():
                raise SceneError(field, f"region {name!r} selects no cell at h {self.h}")
            return region

        def cells_of(name: object, field: str) -> torch.Tensor:
            q = ref(name, field)
            if q.nodes_only:
                raise SceneError(field, _nodes_only(name))
            return q.cells

        for name in specs:
            ref(name, f"regions.{name}")
        return {n: done[n] for n in [*self.items, *BUILTIN_REGIONS, *specs] if n in done}

    def _role(self, roles: dict, key: str) -> list[str]:
        names = _names(roles.get(key, []), f"roles.{key}")
        for i, n in enumerate(names):
            if n not in self.regions:
                raise SceneError(f"roles.{key}[{i}]", f"unknown region {n!r}")
            if self.regions[n].nodes_only:
                raise SceneError(f"roles.{key}[{i}]", _nodes_only(n))
        return names

    def _roles(self) -> tuple[Domain, dict[str, torch.Tensor]]:
        roles = _keys(self.raw.get("roles", {}), "roles", (), ("design", "keep_solid", "keep_out"))
        empty = torch.zeros(self.shape, dtype=torch.bool)
        solid, out = empty.clone(), empty.clone()
        keep_solid, keep_out = self._role(roles, "keep_solid"), self._role(roles, "keep_out")
        for n in keep_solid:
            solid |= self.regions[n].cells
        for n in keep_out:
            out |= self.regions[n].cells
        for a in keep_solid:
            for b in keep_out:
                both = int((self.regions[a].cells & self.regions[b].cells).sum())
                if both:
                    raise SceneError(
                        "roles",
                        f"keep_solid region {a!r} and keep_out region {b!r} "
                        f"overlap in {both} cell(s); cut one from the other with a difference",
                    )
        if "design" in roles:
            design = empty.clone()
            for n in self._role(roles, "design"):
                design |= self.regions[n].cells
        else:
            design = self.source_cells | self.envelope_cells
        design = design & ~solid & ~out
        if not design.any():
            raise SceneError("roles.design", "leaves no design cell")
        domain = Domain(
            design=design, solid=solid, void=~(design | solid), h_mm=self.h, origin_mm=self.origin
        )  # type: ignore[arg-type]
        return domain, {n: self.regions[n].cells & solid for n in keep_solid}

    def _reference(self, domain: Domain) -> Callable[[float], torch.Tensor] | None:
        """The existing design a scene names: the region's cells the optimiser may use plus every
        solid cell. One fixed layout, whatever volume fraction is asked for."""
        if "reference" not in self.raw:
            return None
        name = _name(self.raw["reference"], "reference")
        if name not in self.regions:
            raise SceneError("reference", f"unknown region {name!r}")
        if self.regions[name].nodes_only:
            raise SceneError("reference", _nodes_only(name))
        material = (self.regions[name].cells & domain.design) | domain.solid
        if not (material & domain.design).any():
            raise SceneError("reference", f"region {name!r} has no design cell")
        return lambda volume_fraction: material.clone()

    def _loads(self) -> dict[str, dict]:
        """{load: {kind, region, value, spread}}: kind one of LOAD_KINDS[physics], value a
        tuple (three components for force_N, else one number), region None for delta_T_K and
        moment_Nmm (which has `parts` [(region, about)] and `axis` (0, 1, 2) instead)."""
        loads = _mapping(self.raw["loads"], "loads")
        if not loads:
            raise SceneError("loads", "needs at least one load")
        kinds = LOAD_KINDS[self.physics]
        plain = [k for k in kinds if k != "moment_Nmm"]  # the kind a load names by default
        out: dict[str, dict] = {}
        uniform = None
        for name, spec in loads.items():
            f = f"loads.{name}"
            m = _mapping(spec, f)
            if "moment_Nmm" in m and "moment_Nmm" not in kinds:
                raise SceneError(f"{f}.moment_Nmm", f"not a {self.physics} load")
            given = [k for k in kinds if k in m]
            if len(given) == 1:
                kind = given[0]
            elif not given and len(plain) == 1:
                kind = plain[0]  # its keys are then named as required
            else:
                raise SceneError(f, f"expected exactly one of {list(kinds)}, got {sorted(m)}")
            if kind == "moment_Nmm":
                out[str(name)] = self._couple_load(m, f)
                continue
            if kind == "delta_T_K":
                _keys(m, f, ("delta_T_K",))
                dT = _number(m["delta_T_K"], f"{f}.delta_T_K")
                if dT == 0.0:
                    raise SceneError(
                        f"{f}.delta_T_K", "is zero; give the uniform temperature change"
                    )
                if uniform is not None:
                    raise SceneError(
                        f, f"a second uniform delta_T_K load after {uniform!r}; give at most one"
                    )
                uniform = name
                out[str(name)] = {"kind": kind, "region": None, "value": (dT,), "spread": None}
                continue
            m = _keys(spec, f, ("region", kind), ("spread",) if kind == "power_W" else ())
            region = _name(m["region"], f"{f}.region")
            if region not in self.regions:
                raise SceneError(f"{f}.region", f"unknown region {region!r}")
            if not self.regions[region].nodes.any():
                raise SceneError(f"{f}.region", f"region {region!r} has no node")
            spread = None
            if kind == "force_N":
                v = _vec3(m["force_N"], f"{f}.force_N")
                if not any(v):
                    raise SceneError(f"{f}.force_N", "is zero; give the load's resultant")
            else:
                v = (_number(m["power_W"], f"{f}.power_W", positive=True),)
                spread = m.get("spread", "nodes")
                if spread not in SPREADS:
                    raise SceneError(
                        f"{f}.spread", f"must be one of {list(SPREADS)}, got {spread!r}"
                    )
                if spread == "face_area" and self.regions[region].face is None:
                    raise SceneError(
                        f"{f}.spread",
                        f"face_area needs a face region (a `face` selector); {region!r} is not one",
                    )
            out[str(name)] = {"kind": kind, "region": region, "value": v, "spread": spread}
        return out

    def _couple_load(self, m: dict, f: str) -> dict:
        """The spec of a moment_Nmm load {moment_Nmm, axis, parts: [{region, about_mm}, ...]}."""
        _keys(m, f, ("moment_Nmm", "axis", "parts"))
        M = _number(m["moment_Nmm"], f"{f}.moment_Nmm")
        if M == 0.0:
            raise SceneError(f"{f}.moment_Nmm", "is zero; give the couple's moment")
        if m["axis"] not in AXES:
            raise SceneError(f"{f}.axis", f"must be one of {list(AXES)}, got {m['axis']!r}")
        parts = m["parts"]
        if not (isinstance(parts, list) and parts):
            raise SceneError(f"{f}.parts", f"expected a non-empty list of {{region, about_mm}}, "
                             f"got {parts!r}")  # fmt: skip
        out = []
        for i, part in enumerate(parts):
            g = f"{f}.parts[{i}]"
            pm = _keys(part, g, ("region", "about_mm"))
            region = _name(pm["region"], f"{g}.region")
            if region not in self.regions:
                raise SceneError(f"{g}.region", f"unknown region {region!r}")
            if not self.regions[region].nodes.any():
                raise SceneError(f"{g}.region", f"region {region!r} has no node")
            out.append((region, _vec3(pm["about_mm"], f"{g}.about_mm")))
        return {"kind": "moment_Nmm", "region": None, "parts": out,
                "axis": AXES.index(m["axis"]), "value": (M,), "spread": None}  # fmt: skip

    def _couple(self, load: str, spec: dict) -> torch.Tensor:
        """(3, nx+1, ny+1, nz+1): the sum over the parts of a 1 N mm couple each, in file order."""
        coords = node_coords(self.shape, self.h, self.origin)  # type: ignore[arg-type]
        total = torch.zeros(3, *(n + 1 for n in self.shape), dtype=torch.float64)
        for i, (region, about) in enumerate(spec["parts"]):
            try:
                part = couple_about_axis(self.regions[region].nodes, coords, about, spec["axis"])
            except ValueError as e:
                raise SceneError(
                    f"loads.{load}.parts[{i}].region",
                    f"region {region!r} carries no moment about its axis ({e})",
                ) from None
            total = total + part
        return total

    def _supports(self, domain: Domain) -> tuple[torch.Tensor, torch.Tensor | None]:
        """(LoadBasis.fixed, the held nodes of a thermoelastic scene or None). Elasticity fixes
        the `fix` nodes, conduction the `temperature_K` ones (T = 0 there); thermoelastic both,
        as the elastic and the thermal halves' fixed nodes. A `fix` support's `nodes` picks which
        of the region's nodes it fixes (`all`, or `three_node_clamp` from the cells of a region
        that is not a face, every one of its nodes on material);
        `self.support_nodes` keeps how many nodes each support fixes or holds."""
        sup = self.raw["supports"]
        if not (isinstance(sup, list) and sup):
            raise SceneError("supports", "needs at least one support")
        N = tuple(n + 1 for n in self.shape)
        clamped = torch.zeros(N, dtype=torch.bool)
        held = torch.zeros(N, dtype=torch.bool)
        active = nodes_of(domain.active)
        temps = []
        n_fix = 0
        counts: list[int] = []
        for i, spec in enumerate(sup):
            f = f"supports[{i}]"
            if self.physics == "elasticity":
                m = _keys(spec, f, ("region", "fix"), ("nodes",))
            elif self.physics == "conduction":
                m = _keys(spec, f, ("region", "temperature_K"))
            else:
                m = _keys(spec, f, ("region",), ("fix", "temperature_K", "nodes"))
                if "fix" not in m and "temperature_K" not in m:
                    raise SceneError(f, "give fix, temperature_K or both")
                if "nodes" in m and ("fix" not in m or "temperature_K" in m):
                    raise SceneError(
                        f"{f}.nodes",
                        "only a support that fixes and holds no temperature picks its nodes; "
                        "a held temperature takes the whole region",
                    )
            if "fix" in m:
                fix = m["fix"]
                if not (
                    isinstance(fix, list)
                    and fix
                    and set(fix) <= set(AXES)
                    and len(set(fix)) == len(fix)
                ):
                    raise SceneError(f"{f}.fix", f"expected a subset of {list(AXES)}, got {fix!r}")
                if set(fix) != set(AXES):
                    raise SceneError(
                        f"{f}.fix",
                        f"{fix}: fixing only some axes is not supported yet "
                        "(the FEM fixes whole nodes); use [x, y, z]",
                    )
            if "temperature_K" in m:
                temps.append((f, _number(m["temperature_K"], f"{f}.temperature_K", positive=True)))
            region = _name(m["region"], f"{f}.region")
            if region not in self.regions:
                raise SceneError(f"{f}.region", f"unknown region {region!r}")
            nodes = self.regions[region].nodes
            subset = m.get("nodes", "all")
            if subset not in SUPPORT_NODES:
                raise SceneError(
                    f"{f}.nodes", f"must be one of {list(SUPPORT_NODES)}, got {subset!r}"
                )
            if subset == "three_node_clamp":
                cells = self.regions[region].cells
                if self.regions[region].nodes_only:  # no cell to pick a face from
                    raise SceneError(
                        f"{f}.nodes",
                        f"three_node_clamp picks from the region's cells; {region!r} selects "
                        "nodes only",
                    )
                if self.regions[region].face is not None:  # its nodes are a face's, its cells not
                    raise SceneError(
                        f"{f}.nodes",
                        f"three_node_clamp picks from the region's cells, but {region!r} is a "
                        f"{self.regions[region].face} face whose nodes are on that face only; "
                        "use a box region",
                    )
                nodes = three_node_clamp(cells)
                if stray := int((nodes & ~self.regions[region].nodes).sum()):  # e.g. off a face
                    raise SceneError(
                        f"{f}.nodes",
                        f"three_node_clamp on {region!r}: {stray} of its 3 nodes are not among the "
                        "nodes the region offers (its nodes are a face's or a cut's, its cells "
                        "reach further); use a box region",
                    )
                if off := int((nodes & ~active).sum()):  # each node must hold: no free pivot
                    raise SceneError(
                        f"{f}.nodes",
                        f"three_node_clamp on {region!r}: {off} of its 3 nodes touch no design or "
                        "solid cell (the region's top-layer cell nearest its centroid is void "
                        "there); every clamp node must be on material",
                    )
            if not (nodes & active).any():
                raise SceneError(
                    f"{f}.region", f"region {region!r} has no node on design or solid cells"
                )
            if "fix" in m:
                clamped |= nodes
                n_fix += 1
            if "temperature_K" in m:
                held |= nodes
            counts.append(int(nodes.sum()))
        self.support_nodes = tuple(counts)
        for f, t in temps[1:]:
            if t != temps[0][1]:
                raise SceneError(
                    f"{f}.temperature_K",
                    f"{t} K differs from {temps[0][0]}'s "
                    f"{temps[0][1]} K; temperatures are solved relative to one fixed value",
                )
        self.temperature_K = temps[0][1] if temps else None
        if self.physics == "elasticity":
            return clamped, None
        if self.physics == "conduction":
            return held, None
        if not n_fix:
            raise SceneError("supports", "thermoelastic needs a support with fix (none clamps)")
        if not temps:
            raise SceneError(
                "supports", "thermoelastic needs a support with temperature_K (none is held)"
            )
        return clamped, held

    def _unit(self, spec: dict) -> torch.Tensor:
        """(nx+1, ny+1, nz+1) float64: a unit resultant over the load's region, spread evenly
        over its nodes, or with `face_area` 1 / (4 cells) to each corner of each cell's face."""
        region = self.regions[spec["region"]]
        out = torch.zeros(tuple(n + 1 for n in self.shape), dtype=torch.float64)
        if spec["spread"] != "face_area":
            out[region.nodes] = 1.0 / int(region.nodes.sum())
            return out
        a, end = AXES.index(region.face[1]), region.face[0] == "+"  # type: ignore[index]
        layer = region.cells.select(a, -1 if end else 0).to(torch.float64)
        share = layer / (4 * int(region.cells.sum()))
        plane = out.select(a, self.shape[a] if end else 0)  # a view: writes land in `out`
        nb, nc = layer.shape
        for db in (0, 1):
            for dc in (0, 1):
                plane[db : db + nb, dc : dc + nc] += share
        return out

    def _basis(
        self, loads: dict, held: torch.Tensor | None
    ) -> tuple[torch.Tensor, tuple[str, ...], dict[str, dict], ThermalLoads | None]:
        """F (R, d, N...), row names, {load: {axis or "": row}} and the thermal half (Q, the
        held nodes and the offsets; thermoelastic only): one unit row per force_N load and axis
        its force or a direction case on it needs, one per power_W or delta_T_K load."""
        planes: dict[str, set[str]] = {n: set() for n in loads}
        cases = _mapping(self.raw["cases"], "cases")
        for spec in cases.values():
            d = spec.get("direction") if isinstance(spec, dict) else None
            if isinstance(d, dict) and d.get("load") in planes and d.get("plane") in PLANES:
                planes[d["load"]] |= set(d["plane"])
        names: list[str] = []
        cols: list[tuple[str, int]] = []
        rows: dict[str, dict] = {}
        for load, spec in loads.items():
            rows[load] = {}
            if spec["kind"] != "force_N":
                rows[load][""] = len(names)
                names.append(load)
                cols.append((load, 0))
                continue
            axes = [a for i, a in enumerate(AXES) if spec["value"][i] != 0.0 or a in planes[load]]
            for a in axes:
                rows[load][a] = len(names)
                names.append(f"{load}_{a}")
                cols.append((load, AXES.index(a)))
        R, N = len(names), tuple(n + 1 for n in self.shape)
        d = 1 if self.physics == "conduction" else 3
        F = torch.zeros(R, d, *N, dtype=torch.float64)
        thermo = self.physics == "thermoelastic"
        Q = torch.zeros(R, 1, *N, dtype=torch.float64)
        offset = torch.zeros(R, dtype=torch.float64)
        for r, (load, axis) in enumerate(cols):
            spec = loads[load]
            if spec["kind"] == "delta_T_K":
                offset[r] = 1.0  # a uniform 1 K
            elif spec["kind"] == "power_W" and thermo:
                Q[r, 0] = self._unit(spec)  # 1 W of heat; no force
            elif spec["kind"] == "moment_Nmm":
                F[r] = self._couple(load, spec)  # 1 N mm on every part; no net force
            else:
                F[r, axis] = self._unit(spec)
        thermal = ThermalLoads(Q=Q, fixed=held, offset=offset) if thermo else None  # type: ignore[arg-type]
        return F, tuple(names), rows, thermal

    def _inertia_relief(self, domain: Domain, F: torch.Tensor) -> torch.Tensor:
        """F unchanged without an `inertia_relief` block; with one (elasticity only) every row
        made self-equilibrated by the inertia of its lumped masses, in file order. Each mass
        region must have nodes, all on solid cells (else its relief forces would sit on design
        cells); masses on one line are refused."""
        if "inertia_relief" not in self.raw:
            return F
        f = "inertia_relief"
        if self.physics != "elasticity":
            raise SceneError(f, f"elasticity only (a free body's rigid modes); not {self.physics}")
        m = _keys(self.raw[f], f, ("masses",))
        masses = m["masses"]
        if not (isinstance(masses, list) and masses):
            raise SceneError(f"{f}.masses", f"expected a non-empty list of {{region, mass_g}}, "
                             f"got {masses!r}")  # fmt: skip
        solid = nodes_of(domain.solid)
        nodes, grams = [], []
        for i, item in enumerate(masses):
            g = f"{f}.masses[{i}]"
            mm = _keys(item, g, ("region", "mass_g"))
            region = _name(mm["region"], f"{g}.region")
            if region not in self.regions:
                raise SceneError(f"{g}.region", f"unknown region {region!r}")
            n = self.regions[region].nodes
            if not n.any():
                raise SceneError(f"{g}.region", f"region {region!r} has no node")
            if off := int((n & ~solid).sum()):
                raise SceneError(
                    f"{g}.region",
                    f"region {region!r} has {off} of its {int(n.sum())} nodes off solid cells; a "
                    "lumped mass sits on solid (keep_solid) cells",
                )
            grams.append(_number(mm["mass_g"], f"{g}.mass_g", positive=True))
            nodes.append(n)
        coords = node_coords(self.shape, self.h, self.origin)  # type: ignore[arg-type]
        try:
            return inertia_relief(F, nodes, grams, coords)
        except ValueError as e:
            raise SceneError(f"{f}.masses", str(e)) from None

    def _coeffs(self, mean: object, field: str, loads: dict, rows: dict, R: int) -> torch.Tensor:
        m = _mapping(mean, field)
        if not m:
            raise SceneError(field, "names no load")
        a = torch.zeros(R, dtype=torch.float64)
        for load, c in m.items():
            if load not in loads:
                raise SceneError(f"{field}.{load}", f"unknown load {load!r}")
            c = _number(c, f"{field}.{load}")
            v = loads[load]["value"]
            for axis, r in rows[load].items():
                a[r] += c * (v[AXES.index(axis)] if axis else v[0])
        return a

    def _cases(self, loads: dict, rows: dict, R: int) -> tuple[list[Case], float]:
        cases = _mapping(self.raw["cases"], "cases")
        if not cases:
            raise SceneError("cases", "needs at least one case")
        sigma_override = self.overrides.get("direction_sigma_deg")
        out, sigmas = [], []
        for cname, spec in cases.items():
            f = f"cases.{cname}"
            m = _mapping(spec, f)
            kinds = [k for k in ("mean", "direction", "scenarios") if k in m]
            if len(kinds) != 1:
                raise SceneError(
                    f, f"expected exactly one of mean, direction, scenarios, got {sorted(m)}"
                )
            kind = kinds[0]
            _keys(m, f, (kind, "weight"))
            w = _number(m["weight"], f"{f}.weight", nonneg=True)
            if kind == "mean":
                a = self._coeffs(m["mean"], f"{f}.mean", loads, rows, R)
                out.append(Case(str(cname), a, torch.zeros(R, R, dtype=torch.float64), w))
            elif kind == "direction":
                g = f"{f}.direction"
                d = _keys(m["direction"], g, ("load", "plane", "sigma_deg"))
                load = _name(d["load"], f"{g}.load")
                if load not in loads:
                    raise SceneError(f"{g}.load", f"unknown load {load!r}")
                if loads[load]["kind"] != "force_N":
                    raise SceneError(
                        g, f"direction-uncertain loads need a force_N load, not {load!r}"
                    )
                if d["plane"] not in PLANES:
                    raise SceneError(
                        f"{g}.plane", f"must be one of {list(PLANES)}, got {d['plane']!r}"
                    )
                sigma_deg = _number(d["sigma_deg"], f"{g}.sigma_deg", nonneg=True)
                if sigma_override is not None:
                    sigma_deg = float(sigma_override)
                sigmas.append((g, sigma_deg))
                ax, ay = d["plane"]
                v = loads[load]["value"]
                (off,) = set(AXES) - {ax, ay}
                if v[AXES.index(off)] != 0.0:
                    raise SceneError(
                        f"{g}.plane",
                        f"load {load!r} has a {off} component "
                        f"({v[AXES.index(off)]} N) outside plane {d['plane']}",
                    )
                fx, fy = v[AXES.index(ax)], v[AXES.index(ay)]
                out.append(
                    direction_case(
                        str(cname),
                        R,
                        rows[load][ax],
                        rows[load][ay],
                        math.hypot(fx, fy),
                        math.atan2(fy, fx),
                        math.radians(sigma_deg),
                        w,
                    )
                )
            else:
                s = m["scenarios"]
                if not (isinstance(s, list) and s):
                    raise SceneError(f"{f}.scenarios", "expected a non-empty list of {p, mean}")
                probs, coeffs = [], []
                for i, item in enumerate(s):
                    g = f"{f}.scenarios[{i}]"
                    sm = _keys(item, g, ("p", "mean"))
                    probs.append(_number(sm["p"], f"{g}.p", nonneg=True))
                    coeffs.append(self._coeffs(sm["mean"], f"{g}.mean", loads, rows, R))
                total = sum(probs)
                if abs(total - 1.0) > 1e-6:
                    raise SceneError(f"{f}.scenarios", f"probabilities p sum to {total}, not 1")
                p = torch.tensor(probs, dtype=torch.float64) / total
                out.append(discrete_case(str(cname), p, torch.stack(coeffs), w))
        if not any(c.weight > 0 for c in out):
            raise SceneError("cases", "every case weight is 0; give at least one a positive weight")
        if len({s for _, s in sigmas}) > 1:
            raise SceneError(
                sigmas[1][0] + ".sigma_deg",
                "every direction case must share one "
                f"sigma_deg (RunSettings holds one), got {[s for _, s in sigmas]}",
            )
        return out, sigmas[0][1] if sigmas else 0.0

    def _checked_overrides(self) -> dict:
        """The RunSettings overrides other than h_mm (applied to the grid), range-checked like
        the scene's own values."""
        out = {key: v for key, v in self.overrides.items() if key != "h_mm"}
        if "volume_fraction" in out:
            vf = _number(out["volume_fraction"], "overrides.volume_fraction")
            if not 0.0 < vf < 1.0:
                raise SceneError("overrides.volume_fraction", f"must be in (0, 1), got {vf}")
        for key in ("k", "direction_sigma_deg"):
            if key in out:
                _number(out[key], f"overrides.{key}", nonneg=True)
        return out

    def _objective(self) -> float:
        o = _keys(self.raw["objective"], "objective", ("kind", "k", "normalise"))
        if o["kind"] != "robust_compliance":
            raise SceneError(
                "objective.kind", f"only 'robust_compliance' exists, got {o['kind']!r}"
            )
        if o["normalise"] != "uniform":
            raise SceneError(
                "objective.normalise", f"only 'uniform' exists, got {o['normalise']!r}"
            )
        return _number(o["k"], "objective.k", nonneg=True)

    def _volume_fraction(self, domain: Domain, density: float | None) -> float:
        c = _mapping(self.raw["constraint"], "constraint")
        if len(c) != 1 or next(iter(c)) not in ("volume_fraction", "mass_g"):
            raise SceneError(
                "constraint", f"expected exactly one of volume_fraction, mass_g, got {sorted(c)}"
            )
        if "volume_fraction" in c:
            vf = _number(c["volume_fraction"], "constraint.volume_fraction")
        else:
            mass = _number(c["mass_g"], "constraint.mass_g", positive=True)
            g_per_cell = self.h**3 * 1e-3 * float(density)  # type: ignore[arg-type]
            solid_g = int(domain.solid.sum()) * g_per_cell
            design_g = int(domain.design.sum()) * g_per_cell
            vf = (mass - solid_g) / design_g
            if not 0.0 < vf < 1.0:
                raise SceneError(
                    "constraint.mass_g",
                    f"{mass} g is not between the solid cells' "
                    f"{solid_g:.2f} g and solid plus full design {solid_g + design_g:.2f} g",
                )
        if not 0.0 < vf < 1.0:
            raise SceneError("constraint.volume_fraction", f"must be in (0, 1), got {vf}")
        return vf

    def _provenance(self) -> dict:
        p = _keys(self.raw["provenance"], "provenance", ("author",), ("said", "photo", "assumed"))
        if p["author"] not in AUTHORS:
            raise SceneError(
                "provenance.author", f"must be one of {', '.join(AUTHORS)}, got {p['author']!r}"
            )
        if p["author"] == "agent" and "assumed" not in p:
            raise SceneError(
                "provenance.assumed",
                "required when the author is an agent: list every value it assumed",
            )
        assumed = p.get("assumed", [])
        if not (isinstance(assumed, list) and all(isinstance(a, str) for a in assumed)):
            raise SceneError("provenance.assumed", f"expected a list of strings, got {assumed!r}")
        if any(not a.strip() for a in assumed):
            raise SceneError("provenance.assumed", "has a blank entry")
        if p["author"] == "agent" and not assumed:
            raise SceneError(
                "provenance.assumed",
                "is empty; an agent author lists every value it assumed (at least one)",
            )
        for key in ("said", "photo"):
            if p.get(key) is not None and not isinstance(p[key], str):
                raise SceneError(f"provenance.{key}", f"expected a string, got {p[key]!r}")
        return dict(p)

    def _confirmation(self) -> None:
        """The shape of a confirmation block; whether its digest still matches is
        `trabec.problem.scene_confirm.confirmation_state`, checked by `load_problem`."""
        if "confirmation" not in self.raw:
            return
        c = _keys(
            self.raw["confirmation"], "confirmation", ("by", "at", "digest"), ("via", "credential")
        )
        if not isinstance(c["by"], str) or not c["by"].strip():
            raise SceneError("confirmation.by", f"expected the confirming person, got {c['by']!r}")
        at_ok = isinstance(c["at"], date) or (isinstance(c["at"], str) and c["at"].strip())
        if not at_ok:
            raise SceneError("confirmation.at", f"expected a time, got {c['at']!r}")
        if not (isinstance(c["digest"], str) and re.fullmatch(DIGEST_PATTERN, c["digest"])):
            raise SceneError(
                "confirmation.digest", f"expected sha256:<64 hex digits>, got {c['digest']!r}"
            )
        if "via" in c and c["via"] not in VIAS:
            raise SceneError(
                "confirmation.via", f"must be one of {', '.join(VIAS)}, got {c['via']!r}"
            )
        if c.get("via") == "dashboard-passkey" and "credential" not in c:
            raise SceneError("confirmation.credential", "required when via is dashboard-passkey")
        if "credential" in c and not (
            isinstance(c["credential"], str) and re.fullmatch(CREDENTIAL_PATTERN, c["credential"])
        ):
            raise SceneError(
                "confirmation.credential",
                f"expected the passkey id's first 16 characters (A-Z a-z 0-9 _ -), "
                f"got {c['credential']!r}",
            )
