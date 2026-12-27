"""The `trabec.scene/1` file format: its vocabulary, its conventions and its JSON Schema.

A scene describes a problem by data only (`trabec.problem.scene.load_scene` builds the
`Problem`): the physics, the units, a geometry source (a box, named primitives or a closed OBJ/STL
mesh) with an optional design envelope and the voxel size, named regions (voxel sets picked by
grid faces, boxes, cylinders, spheres, slots and set operations), the roles of those regions
(design, keep_solid, keep_out), supports, named loads, load cases, the objective, the constraint,
the material and where the values came from (provenance). `scene_json_schema()` is the shape of
the file for an agent to read; the loader checks everything the schema cannot and fails loudly,
naming the field, before any solve.

Conventions (mm, N, MPa; conduction mm, W, K, W / (mm K); thermoelastic all of them):
- The grid spans the bounding box of the source and the envelope: origin at its low corner,
  round(extent / h) cells per axis. A cell belongs to a shape when its centre lies in it
  (boundaries inclusive).
- A `slot` is a cylinder swept along a segment in plan: the cells whose centre lies within
  `r_mm` of the segment a_mm -> b_mm, measured in the plane across its `axis`, and (with
  `length_mm`) within `length_mm / 2` of a_mm along the axis. a_mm and b_mm share the axis
  coordinate and differ in plan. Without `length_mm` it is unbounded along its axis, like a
  cylinder, and then cannot set the grid.
- A mesh source names its length unit (mm, m or in); its vertices times the unit, times an
  optional `scale` (a size correction), plus an optional `offset_mm` give mm. Its path is
  relative to the scene file and must stay inside the scene's directory.
- A region is a set of cells and the nodes it offers to supports and loads: the nodes of its
  cells, or for a `face` selector only those on that face of the grid (a face inside the grid,
  such as a plate's top below the grid's top, needs a box region, which offers all its nodes).
  A `difference` or an `intersection` keeps the operands' nodes that a kept cell touches.
  `shared_nodes` is a nodes-only region: no cell, the nodes every operand offers (where two
  bodies meet, e.g. a bore's surface in a ring); it serves loads, supports, masses and other
  `shared_nodes` only, never roles, `face.within` or the other set selectors.
  Every region a scene names must hold at least one cell (a nodes-only region one node);
  `envelope` exists only when the geometry gives one.
- Roles: keep_solid cells are always material, keep_out cells never; design cells are the
  `design` regions (default: the source and the envelope) minus both. Everything else is void.
- A load's `force_N` (or `power_W`) is its non-zero resultant, spread evenly over the region's
  nodes. A `power_W` load on a `face` region may instead say `spread: face_area`: each of its
  cells takes an equal share, split over the four corner nodes of the cell's face (so edge and
  corner nodes of the face take less); `spread: nodes` is the default. The basis has one unit row
  per load and axis it needs (`<load>_<axis>`; a `power_W` or `delta_T_K` load `<load>`), so a
  case's coefficients are multiples of the loads.
- A `moment_Nmm` load (elasticity, thermoelastic) is a couple: on each of its `parts` (a region
  and a point `about_mm`) exactly that moment about the line through the point along `axis`, with
  no net force (unit tangential forces on the part's nodes off that line, their mean removed,
  scaled to the moment; `about_mm`'s own axis component is not used). It has one basis row
  `<load>`, carrying 1 N mm on every part, so a case's coefficient multiplies `moment_Nmm`; a
  direction-uncertain case needs a `force_N` load.
- `inertia_relief: {masses: [{region, mass_g}, ...]}` (elasticity only) makes the body free:
  every basis row is balanced by the d'Alembert forces of the lumped masses (each spread evenly
  over its region's nodes, in file order; the design's own mass is left out), so its force and
  moment resultants are zero and a minimal support carries next to no reaction. Mass regions must
  have nodes, all on solid cells, and the masses must not lie on one line.
- A support with `fix` (and no `temperature_K`) may say which of the region's nodes it fixes:
  `nodes: all` (the default) or `nodes: three_node_clamp`, a minimal clamp of three corners, in
  an L, of the top (+z) face of the region's top-layer cell nearest that layer's centroid
  (`trabec.problem.loads.three_node_clamp`). It picks from the region's cells, so not on a
  `face` region (a face's nodes are on the face only, the clamp's need not be) nor on one that
  selects nodes only, and each of its three nodes must touch a design or solid cell. It stops
  every rigid motion and, with self-equilibrated loads, carries next to no reaction.
- Conduction supports hold the region at `temperature_K`; temperatures are solved relative to it,
  so every support must give the same value.
- Thermoelastic (one-way: steady conduction for the temperature, then elasticity loaded by the
  thermal strain alpha (T - T_ref)): a support has `fix`, `temperature_K` or both, at least one
  support fixes and at least one holds a temperature (all the same one). A load is exactly one
  of `force_N`, `power_W` (a heat input) or `delta_T_K`: a non-zero uniform temperature change of
  the whole body above the stress-free reference (no region; at most one per scene), e.g. the
  held temperature above the mounting temperature. Physics lists one name; two or more (a
  coupling the file would spell out) are not supported.
- `reference` names the region an existing design fills. That design is the region's design cells
  plus every solid cell; `trabec p0 run --init reference` starts from it, at its mass, and
  reports the gain over it.
- Names are mapping keys; a key given twice is an error, never a silent overwrite.
- `provenance.author` is agent, human or editor (the dashboard's problem editor). An agent author
  lists at least one assumption in `provenance.assumed`; for the others it is optional.
- A scene not written by a human is not run until a human has confirmed its conditions once
  (`trabec scene confirm <file> --by <name> --yes`, the dashboard with a passkey, or the studio):
  `confirmation: {by, at, digest, via, credential}`, where `digest` is the canonical sha256 of
  the conditions (`CONFIRMED_BLOCKS`: physics, units, geometry without `h_mm`, regions, roles,
  supports, loads, cases, and a mesh source's file bytes; `CONFIRMED_IF_GIVEN`:
  inertia_relief and reference when the scene has them), `via` (optional) says how it was made
  (terminal, dashboard-passkey or studio) and `credential` (16 characters of the passkey's id) is
  required with dashboard-passkey. Any later edit to the conditions leaves the digest stale, and
  the scene unconfirmed again; comments and other blocks do not.
"""

from __future__ import annotations

SCHEMA = "trabec.scene/1"
PHYSICS = ("elasticity", "conduction", "thermoelastic")
AXES = ("x", "y", "z")
FACES = ("-x", "+x", "-y", "+y", "-z", "+z")
PLANES = ("xy", "yz", "xz")
SHAPES = ("box", "cylinder", "sphere", "slot")
SELECTORS = ("face", *SHAPES, "union", "difference", "intersection", "shared_nodes")
# the engine's units; a scene must state the ones its physics uses, with these values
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
# what a load may be under each physics (thermoelastic: exactly one per load)
LOAD_KINDS: dict[str, tuple[str, ...]] = {
    "elasticity": ("force_N", "moment_Nmm"),
    "conduction": ("power_W",),
    "thermoelastic": ("force_N", "power_W", "delta_T_K", "moment_Nmm"),
}
SPREADS = ("nodes", "face_area")  # how a power_W load is spread over its region (default nodes)
SUPPORT_NODES = ("all", "three_node_clamp")  # which of its region's nodes a fix support fixes
MESH_UNITS: dict[str, float] = {"mm": 1.0, "m": 1000.0, "in": 25.4}  # mm per unit
MESH_SUFFIXES = (".obj", ".stl")
TOP_REQUIRED = (
    "schema",
    "physics",
    "units",
    "geometry",
    "regions",
    "supports",
    "loads",
    "cases",
    "objective",
    "constraint",
    "material",
    "provenance",
)
TOP_OPTIONAL = ("name", "roles", "confirmation", "inertia_relief", "reference")
BUILTIN_REGIONS = ("source", "envelope")
# the blocks a human confirmation covers (`trabec.problem.scene_confirm.conditions_digest`);
# geometry's h_mm is left out: `--h` changes the resolution of a run without the file changing
CONFIRMED_BLOCKS = (
    "physics",
    "units",
    "geometry",
    "regions",
    "roles",
    "supports",
    "loads",
    "cases",
)
# optional blocks a confirmation covers only when the scene gives them, so the digest of a scene
# without them is the one it had before they existed (a confirmed scene stays confirmed)
CONFIRMED_IF_GIVEN = ("inertia_relief", "reference")
DIGEST_PATTERN = r"^sha256:[0-9a-f]{64}$"
AUTHORS = ("agent", "human", "editor")  # every author but a human needs a confirmation
VIAS = ("terminal", "dashboard-passkey", "studio")  # how a confirmation was made
CREDENTIAL_PATTERN = r"^[A-Za-z0-9_-]{16}$"  # the first 16 characters of a passkey's id


def scene_json_schema() -> dict:
    """JSON Schema (draft 2020-12) of a `trabec.scene/1` file.

    It fixes the blocks, keys, types and enums. What it cannot express is checked by
    `load_scene` and named there: references between names (regions, loads), the units and
    material keys each listed physics needs, `fix` / `temperature_K` and `force_N` / `power_W` /
    `delta_T_K` by physics, `spread: face_area` on face regions only, density for `mass_g`,
    empty regions, loads off solid cells, overlapping keep_solid / keep_out, duplicate keys and
    mesh paths outside the scene's directory."""
    num = {"type": "number"}
    pos = {"type": "number", "exclusiveMinimum": 0}
    nonneg = {"type": "number", "minimum": 0}
    name = {"type": "string", "minLength": 1}
    vec3 = {"type": "array", "items": num, "minItems": 3, "maxItems": 3}

    def obj(props: dict, required: list[str], description: str = "") -> dict:
        out = {"type": "object", "properties": props, "required": required}
        out["additionalProperties"] = False
        if description:
            out["description"] = description
        return out

    shapes = {
        "box": obj({"min_mm": vec3, "max_mm": vec3}, ["min_mm", "max_mm"], "cell centres in it"),
        "cylinder": obj(
            {"axis": {"enum": list(AXES)}, "centre_mm": vec3, "r_mm": pos, "length_mm": pos},
            ["axis", "centre_mm", "r_mm"],
            "centred on centre_mm; infinite along its axis without length_mm",
        ),
        "sphere": obj({"centre_mm": vec3, "r_mm": pos}, ["centre_mm", "r_mm"]),
        "slot": obj(
            {
                "axis": {"enum": list(AXES)},
                "a_mm": vec3,
                "b_mm": vec3,
                "r_mm": pos,
                "length_mm": pos,
            },
            ["axis", "a_mm", "b_mm", "r_mm"],
            "within r_mm of the segment a_mm -> b_mm in the plane across axis (a and b share the "
            "axis coordinate); length_mm centred on a_mm along the axis, infinite without it",
        ),  # fmt: skip
    }
    shape = {"oneOf": [obj({k: {"$ref": f"#/$defs/{k}"}}, [k]) for k in SHAPES]}
    names_list = {"type": "array", "items": name, "minItems": 2}
    region = {
        "oneOf": [
            obj(
                {"face": {"enum": list(FACES)}, "within": name},
                ["face"],
                "the grid's boundary layer on that face (within a region); nodes on the face only",
            ),
            *[obj({k: {"$ref": f"#/$defs/{k}"}}, [k]) for k in SHAPES],
            obj({"union": names_list}, ["union"]),
            obj({"difference": names_list}, ["difference"], "the first minus the others"),
            obj(
                {"intersection": names_list},
                ["intersection"],
                "the common cells; the nodes all offer that a common cell touches",
            ),
            obj(
                {"shared_nodes": names_list},
                ["shared_nodes"],
                "nodes only: the nodes all offer (where bodies meet); for loads, supports and "
                "masses",
            ),
        ]
    }
    item = {
        "oneOf": [obj({"name": name, k: {"$ref": f"#/$defs/{k}"}}, ["name", k]) for k in SHAPES]
    }
    source = {
        "oneOf": [
            obj({"kind": {"const": "box"}, "min_mm": vec3, "max_mm": vec3},
                ["kind", "min_mm", "max_mm"]),
            obj({"kind": {"const": "primitives"},
                 "items": {"type": "array", "items": item, "minItems": 1}},
                ["kind", "items"], "named shapes; each name is also a region"),
            obj({"kind": {"const": "mesh"}, "path": name, "unit": {"enum": list(MESH_UNITS)},
                 "scale": pos, "offset_mm": vec3}, ["kind", "path", "unit"],
                "a closed .obj or .stl file inside the scene's directory; vertices x unit x "
                "scale + offset_mm give mm"),
        ]
    }  # fmt: skip
    roles = {"oneOf": [name, {"type": "array", "items": name}]}
    coeffs = {
        "type": "object",
        "additionalProperties": num,
        "minProperties": 1,
        "description": "load name -> multiple of its force_N, power_W or delta_T_K",
    }
    case = {
        "oneOf": [
            obj({"mean": coeffs, "weight": nonneg}, ["mean", "weight"], "fixed combination"),
            obj(
                {
                    "direction": obj(
                        {"load": name, "plane": {"enum": list(PLANES)}, "sigma_deg": nonneg},
                        ["load", "plane", "sigma_deg"],
                        "the load's magnitude at an angle ~ N(its own angle, sigma) in the plane",
                    ),
                    "weight": nonneg,
                },
                ["direction", "weight"],
            ),
            obj(
                {
                    "scenarios": {
                        "type": "array",
                        "minItems": 1,
                        "items": obj({"p": nonneg, "mean": coeffs}, ["p", "mean"]),
                    },
                    "weight": nonneg,
                },
                ["scenarios", "weight"],
                "discrete scenarios; the p sum to 1",
            ),
        ]
    }
    units = {k: {"const": v} for phys in PHYSICS for k, v in UNITS[phys].items()}
    fix = {"type": "array", "items": {"enum": list(AXES)}, "minItems": 1, "maxItems": 3,
           "uniqueItems": True}  # fmt: skip
    support = {
        "oneOf": [
            obj({"region": name, "fix": fix, "nodes": {"enum": list(SUPPORT_NODES)}},
                ["region", "fix"], "elasticity or thermoelastic; only [x, y, z] is supported so "
                "far; nodes all (default) or three_node_clamp (not on a face region)"),
            obj({"region": name, "temperature_K": num}, ["region", "temperature_K"],
                "conduction or thermoelastic; all supports share one temperature"),
            obj({"region": name, "fix": fix, "temperature_K": num},
                ["region", "fix", "temperature_K"], "thermoelastic: fixed and held"),
        ]
    }  # fmt: skip
    load = {
        "oneOf": [
            obj({"region": name, "force_N": vec3}, ["region", "force_N"],
                "elasticity or thermoelastic resultant"),
            obj({"region": name, "power_W": num, "spread": {"enum": list(SPREADS)}},
                ["region", "power_W"], "conduction or thermoelastic heat input; spread face_area "
                "on face regions only"),
            obj({"delta_T_K": num}, ["delta_T_K"],
                "thermoelastic: a uniform temperature change of the whole body; one per scene"),
            obj({"moment_Nmm": num, "axis": {"enum": list(AXES)},
                 "parts": {"type": "array", "minItems": 1,
                           "items": obj({"region": name, "about_mm": vec3},
                                        ["region", "about_mm"])}},
                ["moment_Nmm", "axis", "parts"],
                "elasticity or thermoelastic couple: moment_Nmm about the axis through each "
                "part's about_mm, no net force"),
        ]
    }  # fmt: skip
    top = {
        "schema": {"const": SCHEMA},
        "name": name,
        "physics": {
            "type": "array",
            "items": {"enum": list(PHYSICS)},
            "minItems": 1,
            "uniqueItems": True,
        },
        "units": obj(units, ["length"], "the engine's units, stated for every listed physics"),
        "geometry": obj(
            {"source": source, "envelope": shape, "h_mm": pos},
            ["source", "h_mm"],
            "the grid spans source and envelope; cells by centre",
        ),
        "regions": {"type": "object", "additionalProperties": {"$ref": "#/$defs/region"}},
        "roles": obj({"design": roles, "keep_solid": roles, "keep_out": roles}, []),
        "supports": {"type": "array", "items": support, "minItems": 1},
        "loads": {"type": "object", "additionalProperties": load, "minProperties": 1},
        "cases": {"type": "object", "additionalProperties": case, "minProperties": 1},
        "objective": obj(
            {
                "kind": {"const": "robust_compliance"},
                "k": nonneg,
                "normalise": {"const": "uniform"},
            },
            ["kind", "k", "normalise"],
        ),
        "constraint": {
            "oneOf": [
                obj(
                    {
                        "volume_fraction": {
                            "type": "number",
                            "exclusiveMinimum": 0,
                            "exclusiveMaximum": 1,
                        }
                    },
                    ["volume_fraction"],
                ),
                obj({"mass_g": pos}, ["mass_g"], "needs material.density_g_cm3"),
            ]
        },  # fmt: skip
        "material": obj(
            {"E0": pos, "nu": num, "alpha": pos, "k0": pos, "density_g_cm3": pos, "source": name},
            ["source"],
            "E0 (MPa) and nu for elasticity, k0 (W/(mm K)) for conduction, all of them and alpha "
            "(1/K, thermal expansion) for thermoelastic",
        ),
        "inertia_relief": obj(
            {
                "masses": {
                    "type": "array",
                    "minItems": 1,
                    "items": obj({"region": name, "mass_g": pos}, ["region", "mass_g"]),
                }
            },
            ["masses"],
            "elasticity only: every load balanced by the inertia of these lumped masses (a free "
            "body); each spread evenly over its region's nodes",
        ),  # fmt: skip
        "reference": {
            **name,
            "description": "the region an existing design fills, to start from and compare with",
        },
        "provenance": {
            **obj(
                {
                    "author": {"enum": list(AUTHORS)},
                    "said": {"type": ["string", "null"]},
                    "photo": {"type": ["string", "null"]},
                    "assumed": {"type": "array", "items": {"type": "string"}},
                },
                ["author"],
            ),
            "if": {"properties": {"author": {"const": "agent"}}},
            "then": {
                "required": ["assumed"],
                "properties": {"assumed": {"minItems": 1, "items": {"pattern": "\\S"}}},
            },
        },
        "confirmation": {
            **obj(
                {
                    "by": {"type": "string", "pattern": "\\S"},
                    "at": {"type": "string", "pattern": "\\S"},
                    "digest": {"type": "string", "pattern": DIGEST_PATTERN},
                    "via": {"enum": list(VIAS)},
                    "credential": {"type": "string", "pattern": CREDENTIAL_PATTERN},
                },
                ["by", "at", "digest"],
                "a human's confirmation of conditions not written by a human (`trabec scene "
                "confirm`, or the dashboard with a passkey); written by those, never by the "
                "author",
            ),
            "if": {"properties": {"via": {"const": "dashboard-passkey"}}, "required": ["via"]},
            "then": {"required": ["credential"]},
        },
    }
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "https://trabec.invalid/schema/trabec.scene-1.json",
        "title": SCHEMA,
        "description": __doc__,  # this module's docstring: the file's conventions
        **obj(top, list(TOP_REQUIRED)),
        "$defs": {**shapes, "region": region},
    }
