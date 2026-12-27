"""A human's one-time confirmation of the conditions in a scene not written by a human.

An agent (`provenance.author: agent`, e.g. from a photo or a sentence) or the dashboard's problem
editor (`provenance.author: editor`) can write a scene, but its supports, loads and cases are
guesses until a person has read them. A scene not written by a human stays unconfirmed, and the
registry's `load_problem` (so `trabec p0 run`, `q4`, `profile` and every tool that loads a problem
file) refuses it, until it carries `confirmation: {by, at, digest, via, credential}` with `digest`
equal to `conditions_digest` of the file as it is now: the canonical sha256 of the blocks in
`CONFIRMED_BLOCKS` (geometry without `h_mm`), those of `CONFIRMED_IF_GIVEN` the scene has (so a
scene without them keeps the digest it had before they existed) and a mesh source's file bytes.
Editing any of
those afterwards makes the digest stale, and the scene unconfirmed again; comments,
`provenance`, the material, the objective and the constraint can change without it.
The physics and the roles are covered: which regions stay solid or clear are as much a guess as a
load. Scenes a human wrote (`provenance.author: human`), and the example problem files, need no
confirmation.

A confirmation is written by `trabec scene confirm <file> --by <name> --yes` (`via: terminal`),
after the conditions were printed (`conditions_summary`), at an interactive terminal, once the
person has typed the digest's first 8 hex digits; by the dashboard after a passkey check
(`via: dashboard-passkey`, with `credential`), in the same one-line text form `_with_block`
writes; or by the studio, the local web app (`via: studio`, no `credential`). It is a record of who
read them, not a proof. The block is written only for the digest that was printed: a file changed
in between is refused. The dashboard repeats the digest in plain Python (`dashboard/scenes.py`, it
never imports trabec); tests/dashboard/test_scenes.py keeps the two equal.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from datetime import UTC, date, datetime
from pathlib import Path

import yaml

from trabec.problem.scene import SceneBuild, SceneError, parse_yaml, read_yaml
from trabec.problem.scene_schema import CONFIRMED_BLOCKS, CONFIRMED_IF_GIVEN, VIAS

__all__ = [
    "CONFIRMED_BLOCKS",
    "CONFIRMED_IF_GIVEN",
    "SceneUnconfirmed",
    "conditions_digest",
    "conditions_summary",
    "confirm_command",
    "content_digest",
    "confirmation_state",
    "needs_confirmation",
    "printable",
    "require_confirmed",
    "write_confirmation",
]

MARKER = "# confirmed by a person with `trabec scene confirm`; editing the conditions voids it"
STATES = ("not needed", "confirmed", "unconfirmed", "stale")
BLOCK_KEYS = ("by", "at", "digest", "via", "credential")  # the order a block is written in


class SceneUnconfirmed(SceneError):
    """A scene not written by a human without a valid human confirmation (field
    `confirmation`)."""


def confirm_command(path: str | Path, by: str = "<name>") -> str:
    return f"uv run trabec scene confirm {path} --by {by}"


def _canonical(v: object) -> object:
    """Plain JSON values: string keys, every number a float (49 and 49.0 are one value), dates
    as ISO strings."""
    if v is None or isinstance(v, bool | str):
        return v
    if isinstance(v, int | float):
        return float(v)
    if isinstance(v, dict):
        return {str(k): _canonical(x) for k, x in v.items()}
    if isinstance(v, list | tuple):
        return [_canonical(x) for x in v]
    if isinstance(v, date):
        return v.isoformat()
    return str(v)


def _mesh_sha256(raw: dict, base_dir: Path) -> str | None:
    """sha256 of a mesh source's file when it is a file inside the scene's directory, else None
    (the build refuses such a path anyway)."""
    geometry = raw.get("geometry")
    source = geometry.get("source") if isinstance(geometry, dict) else None
    if not (isinstance(source, dict) and source.get("kind") == "mesh"):
        return None
    rel = source.get("path")
    if not isinstance(rel, str) or not rel or Path(rel).is_absolute():
        return None
    base = Path(base_dir).resolve()
    path = (base / rel).resolve()
    if not (path.is_relative_to(base) and path.is_file()):
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def conditions_digest(raw: dict, base_dir: str | Path) -> str:
    """`sha256:<hex>` of the conditions a confirmation covers: the blocks in CONFIRMED_BLOCKS
    (geometry without h_mm) and those of CONFIRMED_IF_GIVEN that `raw` has, canonical JSON with
    sorted keys, plus a mesh source's bytes."""
    conditions = {}
    for block in CONFIRMED_BLOCKS:
        value = raw.get(block)
        if block == "geometry" and isinstance(value, dict):
            value = {k: v for k, v in value.items() if k != "h_mm"}
        conditions[block] = _canonical(value)
    for block in CONFIRMED_IF_GIVEN:  # absent: the digest is the one before the block existed
        if block in raw:
            conditions[block] = _canonical(raw[block])
    payload: dict = {"schema": _canonical(raw.get("schema")), "conditions": conditions}
    mesh = _mesh_sha256(raw, Path(base_dir))
    if mesh is not None:
        payload["mesh_sha256"] = mesh
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def content_digest(raw: dict, base_dir: str | Path) -> str:
    """`sha256:<hex>` of everything a scene says but its confirmation: every top-level block
    (canonical JSON with sorted keys, so comments and key order do not count) plus a mesh
    source's bytes. What fixes a run's identity (`trabec p0 run --resume`, q4's design reuse):
    unlike `conditions_digest` it covers h_mm, the material, the objective, the constraint and
    the provenance too, and a new confirmation of the same scene leaves it unchanged."""
    payload: dict = {"scene": _canonical({k: v for k, v in raw.items() if k != "confirmation"})}
    mesh = _mesh_sha256(raw, Path(base_dir))
    if mesh is not None:
        payload["mesh_sha256"] = mesh
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _author(raw: dict) -> object:
    p = raw.get("provenance")
    return p.get("author") if isinstance(p, dict) else None


def needs_confirmation(raw: dict) -> bool:
    """Every scene but one a human wrote needs a person's confirmation."""
    return _author(raw) != "human"


def confirmation_state(raw: dict, base_dir: str | Path, digest: str | None = None) -> str:
    """ "not needed" (written by a human), "confirmed" (the digest matches), "stale" (a
    confirmation whose digest no longer matches) or "unconfirmed" (none). `digest`: the
    conditions' digest if already computed from `raw`."""
    if not needs_confirmation(raw):
        return "not needed"
    c = raw.get("confirmation")
    if not isinstance(c, dict):
        return "unconfirmed"
    digest = digest or conditions_digest(raw, base_dir)
    return "confirmed" if c.get("digest") == digest else "stale"


def require_confirmed(raw: dict, path: str | Path) -> None:
    """SceneUnconfirmed, naming the command to run, unless the scene needs no confirmation or
    has a valid one."""
    path = Path(path)
    state = confirmation_state(raw, path.parent)
    if state in ("not needed", "confirmed"):
        return
    if state == "stale":
        c = raw["confirmation"]
        why = (
            f"{path} was confirmed by {c.get('by')} at {c.get('at')}, but its conditions "
            f"({', '.join((*CONFIRMED_BLOCKS, *CONFIRMED_IF_GIVEN))}) changed since"
        )
    else:
        why = (
            f"{path} was not written by a human (author: {_author(raw)}) and no person has "
            "confirmed its conditions yet"
        )
    raise SceneUnconfirmed(
        "confirmation",
        f"{why}; read them and confirm them once with: {confirm_command(path)} "
        "(it prints them; add --yes to confirm)",
    )


# the summary a person reads before confirming


def printable(text: str) -> str:
    """`text` on one line, every character that does not print (a newline, a terminal's control
    codes, a mark that reorders text) shown as its escape: what a scene file says can never look
    like a line the engine wrote. Letters of any script stay as they are."""
    return "".join(
        c if c.isprintable() else c.encode("unicode_escape").decode("ascii") for c in text
    )


def _flow(v: object) -> str:
    return json.dumps(_canonical(v), ensure_ascii=False).replace('"', "")


def _num(x: float) -> str:
    return f"{x:g}"


def conditions_summary(
    build: SceneBuild, raw: dict, path: str | Path, digest: str | None = None
) -> str:
    """Plain text of everything a person confirms: what was asked, the units, the geometry, every
    region (its definition and cells / nodes), the roles, the supports, the loads, the cases and
    what the author assumed; then the rest of the scene for context, the confirmation state and
    `digest` (default: computed from `raw`), the one a confirmation must then be written with.
    Each line goes through `printable`, so no value of the file can add or rewrite one."""
    path = Path(path)
    digest = digest or conditions_digest(raw, path.parent)
    p, d = build.problem, build.problem.domain
    s = p.settings
    prov = build.provenance
    author = {"agent": "an agent", "editor": "the problem editor"}.get(prov["author"], "a person")
    nx, ny, nz = d.design.shape
    lines = [
        f"scene {p.name} ({path}): {build.physics}, written by {author}",
        f"asked: {prov['said']!r}" if prov.get("said") else "asked: (not recorded)",
        f"photo: {prov['photo']}" if prov.get("photo") else "photo: none",
        "",
        "conditions (a confirmation covers these):",
        "units: " + ", ".join(f"{k} {v}" for k, v in raw["units"].items()),
        f"geometry: {build.source}; bounding box {build.source_bounds_mm[0]} - "
        f"{build.source_bounds_mm[1]} mm",
        f"  grid {nx} x {ny} x {nz} cells at h {_num(s.h_mm)} mm (h is not covered)",
    ]
    if "envelope" in raw["geometry"]:
        lines.append(f"  envelope: {_flow(raw['geometry']['envelope'])}")
    lines.append("regions (cells / nodes):")
    specs = raw.get("regions", {})
    for name, r in build.regions.items():
        if name in specs:
            what = _flow(specs[name])
        elif name in ("source", "envelope"):
            what = f"built-in: the {name}"
        else:
            what = "a source item"
        only = " (nodes only)" if r.nodes_only else ""
        lines.append(f"  {name}: {what} -- {int(r.cells.sum())} / {int(r.nodes.sum())}{only}")
    roles = raw.get("roles") or {}
    lines.append("roles:" if roles else "roles: (none; the defaults)")
    lines += [f"  {k}: {_flow(v)}" for k, v in roles.items()]
    if "reference" in raw:
        material = p.reference(s.volume_fraction)
        lines.append(
            f"reference (the existing design a run starts from and is compared with): "
            f"{raw['reference']} plus every solid cell -- {int(material.sum())} cells"
        )
    lines.append("supports:")
    for i, spec in enumerate(raw["supports"]):
        region = build.regions[spec["region"]]
        how = []
        if "fix" in spec:
            how.append("fixed in " + ", ".join(spec["fix"]))
        if "temperature_K" in spec:
            how.append(f"held at {_num(float(spec['temperature_K']))} K")
        if spec.get("nodes", "all") == "three_node_clamp":
            lines.append(
                f"  {spec['region']}: {' and '.join(how)} on {build.support_nodes[i]} nodes picked "
                f"from the region's {int(region.cells.sum())} cells (three_node_clamp: an L of "
                "three corners on the top face of one cell of the region's top layer)"
            )
            continue
        lines.append(f"  {spec['region']}: {' and '.join(how)} -- {int(region.nodes.sum())} nodes")
    lines.append("loads (spread evenly over the region's nodes unless said):")
    for name, spec in raw["loads"].items():
        if "delta_T_K" in spec:
            dT = _num(float(spec["delta_T_K"]))
            lines.append(f"  {name}: uniform {dT} K temperature change of the whole body")
            continue
        if "moment_Nmm" in spec:
            M, k = float(spec["moment_Nmm"]), len(spec["parts"])
            sense = (
                f"{'+' if M > 0 else '-'}{spec['axis']}"  # a negative moment turns the other way
            )
            lines.append(
                f"  {name}: couple {_num(abs(M))} N mm about {sense} (right-handed) on each of {k} "
                f"part{'' if k == 1 else 's'} ({_num(abs(M) * k)} N mm in total) -- "
                f"{build.load_nodes[str(name)]} nodes"
            )
            for part in spec["parts"]:
                x, y, z = (_num(float(c)) for c in part["about_mm"])
                n = int(build.regions[part["region"]].nodes.sum())
                lines.append(f"    {part['region']} about ({x}, {y}, {z}) mm -- {n} nodes")
            continue
        if "force_N" in spec:
            v = [float(c) for c in spec["force_N"]]
            what = f"force {tuple(v)} N, |F| = {_num(math.hypot(*v))} N"
        else:
            what = f"power {_num(float(spec['power_W']))} W"
            if spec.get("spread") == "face_area":
                what += ", spread by face area"
        lines.append(f"  {name}: {what} on {spec['region']} -- {build.load_nodes[str(name)]} nodes")
    if "inertia_relief" in raw:
        masses = raw["inertia_relief"]["masses"]
        total = sum(float(m["mass_g"]) for m in masses)
        fixed = build.problem.basis.fixed
        head = (
            f"free body (inertia relief): every load is balanced by the inertia of {_num(total)} g "
            "of lumped masses (the design's own mass is left out); "
        )
        mass_nodes = fixed.new_zeros(fixed.shape)
        for m in masses:
            mass_nodes |= build.regions[m["region"]].nodes
        # next to no reaction holds only for one minimal support: any other (two clamps far
        # apart, a clamped face) fixes more than the rigid modes and carries real reactions, and
        # forces on fixed nodes, relief or applied, go straight into the supports
        supports = raw["supports"]
        if len(supports) == 1 and supports[0].get("nodes") == "three_node_clamp":
            except_fixed = ", except the relief on fixed mass nodes"
            lines.append(
                head
                + "the supports then carry next to no reaction"
                + (except_fixed if (mass_nodes & fixed).any() else "")
            )
        else:
            lines.append(
                head
                + f"the supports fix {int(fixed.sum())} nodes (not a single three_node_clamp), "
                "so they can still carry reactions, and relief forces on fixed nodes go into the "
                "supports"
            )
        for m in masses:
            nodes = build.regions[m["region"]].nodes
            lines.append(
                f"  {m['region']}: {_num(float(m['mass_g']))} g on {int(nodes.sum())} nodes"
            )
            if on_fixed := int((nodes & fixed).sum()):
                lines.append(
                    f"    {on_fixed} mass nodes are fixed: their relief goes into the support"
                )
        loaded = fixed.new_zeros(fixed.shape)
        for spec in raw["loads"].values():
            for part in spec.get("parts", [{"region": spec.get("region")}]):
                if part["region"] is not None:
                    loaded |= build.regions[part["region"]].nodes
        if on_fixed := int((loaded & fixed).sum()):
            lines.append(
                f"  {on_fixed} loaded nodes are fixed: the applied loads on them go into the "
                "supports too"
            )
    lines.append("cases:")
    for name, spec in raw["cases"].items():
        body = {k: v for k, v in spec.items() if k != "weight"}
        lines.append(f"  {name} (weight {_num(float(spec['weight']))}): {_flow(body)}")
    assumed = prov.get("assumed", [])
    lines.append("assumed:" if assumed else "assumed: (nothing listed)")
    lines += [f"  - {a}" for a in assumed]
    lines += [
        "",
        "for context (not covered):",
        f"objective: {_flow(raw['objective'])}; constraint: {_flow(raw['constraint'])} "
        f"(volume fraction {s.volume_fraction:.4f})",
        f"material: {_flow(raw['material'])}",
        "",
    ]
    state = confirmation_state(raw, path.parent, digest)
    c = raw.get("confirmation") if isinstance(raw.get("confirmation"), dict) else {}
    lines.append(
        {
            "not needed": "confirmation: not needed (written by a person)",
            "confirmed": f"confirmation: confirmed by {c.get('by')} at {c.get('at')}",
            "stale": f"confirmation: STALE -- confirmed by {c.get('by')} at {c.get('at')}, "
            "but the conditions changed since",
            "unconfirmed": "confirmation: none yet",
        }[state]
    )
    lines.append(f"digest of these conditions: {digest}")
    return "\n".join(printable(line) for line in lines)


# writing the confirmation into the file


def _last_line(node: yaml.Node) -> int:
    """The last line (0-based) a node's text occupies."""
    if isinstance(node, yaml.ScalarNode) or getattr(node, "flow_style", False) or not node.value:
        end = node.end_mark
        return end.line if end.column > 0 else end.line - 1
    last = node.value[-1]
    return _last_line(last[1] if isinstance(node, yaml.MappingNode) else last)


def without_confirmation(text: str) -> str:
    """The YAML text without its confirmation block (if any); every other line, comments
    included, stays as it was."""
    node = yaml.compose(text, Loader=yaml.SafeLoader)
    if not isinstance(node, yaml.MappingNode) or node.flow_style:
        raise SceneError("confirmation", "the file's top level is not a block mapping")
    lines = text.splitlines(keepends=True)
    for k, v in node.value:
        if k.value == "confirmation":
            first, last = k.start_mark.line, _last_line(v)
            if first > 0 and lines[first - 1].strip() == MARKER:
                first -= 1
            del lines[first : last + 1]
            break
    return "".join(lines)


def _with_block(text: str, block: dict) -> str:
    """The YAML text with its confirmation block (if any) replaced by `block`, written as the
    last top-level key; every other line, comments included, stays as it was."""
    body = without_confirmation(text)
    if body and not body.endswith("\n"):
        body += "\n"
    if extra := sorted(set(block) - set(BLOCK_KEYS)):
        raise SceneError(f"confirmation.{extra[0]}", "unknown key")
    flow = ", ".join(
        f"{key}: {json.dumps(block[key], ensure_ascii=False)}" for key in BLOCK_KEYS if key in block
    )
    return body + f"{MARKER}\nconfirmation: {{{flow}}}\n"


def write_confirmation(
    path: str | Path,
    by: str,
    *,
    digest: str,
    raw: dict | None = None,
    at: str | None = None,
    via: str = "terminal",
) -> dict:
    """Write `confirmation: {by, at, digest, via}` into the file (a YAML file keeps its comments;
    the block goes last) and return the block. `via` is how the person confirmed; a
    dashboard-passkey block (which also needs the passkey's `credential`) is the dashboard's to
    write and a studio block the studio's, so here only `terminal` is accepted.

    `digest` is the one the person was shown (and `raw`, if given, the parsed content they read).
    The file is read once more here, and the block is written from that read only if its digest
    still equals `digest` (and its content `raw`): a file edited, or a mesh swapped, after it was
    printed is refused with nothing written. The file is re-read afterwards and restored if the
    result is not a confirmed scene."""
    path = Path(path)
    if not isinstance(by, str) or not by.strip() or "\n" in by:
        raise SceneError("confirmation.by", f"expected the confirming person's name, got {by!r}")
    if via not in VIAS:
        raise SceneError("confirmation.via", f"must be one of {', '.join(VIAS)}, got {via!r}")
    if via != "terminal":
        raise SceneError(
            "confirmation.credential" if via == "dashboard-passkey" else "confirmation.via",
            f"only via terminal is written here, got {via}; the dashboard or the studio writes "
            "that block",
        )
    text = path.read_text()
    now = parse_yaml(text)
    if not isinstance(now, dict) or not needs_confirmation(now):
        raise SceneError("provenance.author", "only a scene not written by a human is confirmed")
    current = conditions_digest(now, path.parent)
    if current != digest or (raw is not None and now != raw):
        raise SceneError(
            "confirmation",
            f"{path} changed since its conditions were printed (digest shown {digest}, now "
            f"{current}); nothing written. Run the command again and read them anew",
        )
    at = at or datetime.now(UTC).isoformat(timespec="seconds")
    block = {"by": by.strip(), "at": at, "digest": current, "via": via}
    if path.suffix.lower() == ".json":
        doc = {k: v for k, v in now.items() if k != "confirmation"} | {"confirmation": block}
        new = json.dumps(doc, indent=2, ensure_ascii=False) + "\n"
    else:
        new = _with_block(text, block)
    tmp = path.with_name(path.name + ".confirm-tmp")
    tmp.write_text(new)
    os.replace(tmp, path)
    check = read_yaml(path)
    if (
        not isinstance(check, dict)
        or check.get("confirmation") != block
        or confirmation_state(check, path.parent) != "confirmed"
        or {k: v for k, v in check.items() if k != "confirmation"}
        != {k: v for k, v in now.items() if k != "confirmation"}
    ):
        path.write_text(text)
        raise SceneError("confirmation", f"writing it into {path} failed; the file is unchanged")
    return block
