"""An agent edits an existing scene (`trabec.scene/1`) as an instruction in plain words asks.

`edit_scene` sends the current scene, the format's JSON Schema and the instruction (and, when
given, a photo and a summary of a finished run) to the agent, which answers with the whole edited
scene and a `reason`. As for a draft (`trabec.agent.draft`), only the engine's loader accepts an
answer. What changed is computed here from the two parsed scenes (`scene_diff`), never taken from
the agent, and so are the warnings (`consistency_warnings`): a load, support or mass that no longer
sits on kept material, or kept material that falls into more pieces than before. The result is
written by an agent and carries no confirmation, whatever the input had.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import yaml
from scipy import ndimage

from trabec.agent.draft import (
    ENGINE,
    FORMAT_RULES,
    MAX_CELLS,
    DraftError,
    Runner,
    _engine_lines,
    answered_scene,
    ask_until_accepted,
    geometry_source,
    physics_guide,
    readable_photo,
    require_one_physics,
    sample_scenes,
    schema_text,
    sign_as_agent,
    written_scene,
)
from trabec.agent.heat import HeatCheck
from trabec.problem.loads import nodes_of
from trabec.problem.scene import SceneBuild, SceneError, build_scene, is_scene, parse_yaml
from trabec.problem.scene_confirm import without_confirmation

__all__ = ["EditResult", "consistency_warnings", "edit_scene", "scene_diff"]

WARNING = f"{ENGINE}warning: "
NOT_CONDITIONS = ("provenance", "confirmation")  # a change of these alone is no edit


@dataclass(frozen=True)
class EditResult:
    yaml_text: str  # the edited scene, author agent, no confirmation; "" when nothing changed
    physics: str
    reason: str  # one line from the agent
    diff: list[str]  # by the engine, one line per field; empty when nothing changed
    warnings: list[str]  # by the engine, also in `assumed`
    assumed: list[str]
    attempts: int
    before: SceneBuild
    after: SceneBuild


# what changed


def _plain(v: object) -> object:
    """The value as compared and shown: 49 and 49.0 are one number, keys are strings."""
    if isinstance(v, float) and v.is_integer() and abs(v) < 1e15:
        return int(v)
    if isinstance(v, dict):
        return {str(k): _plain(x) for k, x in v.items()}
    if isinstance(v, list | tuple):
        return [_plain(x) for x in v]
    return v if v is None or isinstance(v, bool | int | float | str) else str(v)


def _show(v: object) -> str:
    return json.dumps(v, ensure_ascii=False).replace('"', "")


def _by_name(items: list[dict]) -> dict[str, dict]:
    """A list of mappings keyed by what a person calls each one: its name, else its region, else
    its place in the list."""
    out: dict[str, dict] = {}
    for i, item in enumerate(items):
        key = base = str(item.get("name") or item.get("region") or i)
        n = 1
        while key in out:
            n += 1
            key = f"{base} #{n}"
        out[key] = item
    return out


def _walk(old: object, new: object, path: str, lines: list[str]) -> None:
    if old == new:
        return
    names = path.startswith("roles.") or path == "provenance.assumed"
    if names:  # a set of names (one may stand without a list): say which came and went
        was, now = ([v] if isinstance(v, str) else v for v in (old, new))
        if isinstance(was, list) and isinstance(now, list):
            lines += [f"removed {path}: {_show(v)}" for v in was if v not in now]
            lines += [f"added {path}: {_show(v)}" for v in now if v not in was]
            return
    if isinstance(old, dict) and isinstance(new, dict):
        for key in dict.fromkeys([*old, *new]):
            at = f"{path}.{key}" if path else key
            _step(old, new, key, at, lines)
        return
    if isinstance(old, list) and isinstance(new, list):
        if all(isinstance(v, dict) for v in (*old, *new)):
            a, b = _by_name(old), _by_name(new)
            for key in dict.fromkeys([*a, *b]):
                _step(a, b, key, f"{path}[{key}]", lines)
            return
    lines.append(f"changed {path}: {_show(old)} -> {_show(new)}")


def _step(old: dict, new: dict, key: str, at: str, lines: list[str]) -> None:
    if key not in new:
        lines.append(f"removed {at}: {_show(old[key])}")
    elif key not in old:
        lines.append(f"added {at}: {_show(new[key])}")
    else:
        _walk(old[key], new[key], at, lines)


def _without_engine_lines(raw: dict) -> dict:
    prov = raw.get("provenance")
    if not isinstance(prov, dict) or not isinstance(prov.get("assumed"), list):
        return raw
    own = [a for a in prov["assumed"] if not str(a).startswith(ENGINE)]
    return raw | {"provenance": prov | {"assumed": own}}


def scene_diff(old: dict, new: dict) -> list[str]:
    """One line per field that differs between two parsed scenes: `added`, `removed` or
    `changed <field>: old -> new`. The engine's own lines in `assumed` are left out; the order of
    keys, and of names in a role, is no difference."""
    lines: list[str] = []
    _walk(_plain(_without_engine_lines(old)), _plain(_without_engine_lines(new)), "", lines)
    return lines


def _same_conditions(old: dict, new: dict) -> bool:
    a, b = ({k: v for k, v in raw.items() if k not in NOT_CONDITIONS} for raw in (old, new))
    return not scene_diff(a, b)


# what no longer fits together


def _uses(raw: dict) -> dict[str, str]:
    """What sits on a region -> that region: every load (and couple part), support and mass."""
    out = {}
    for name, load in raw["loads"].items():
        if load.get("region") is not None:
            out[f"load {name}"] = load["region"]
        for part in load.get("parts", []):
            out[f"load {name} on {part['region']}"] = part["region"]
    for support in raw["supports"]:
        out[f"support on {support['region']}"] = support["region"]
    for mass in raw.get("inertia_relief", {}).get("masses", []):
        out[f"mass on {mass['region']}"] = mass["region"]
    return out


def _off_solid(build: SceneBuild, raw: dict) -> list[str]:
    """The uses (`_uses`) whose region touches no keep_solid cell."""
    solid = build.problem.domain.solid
    nodes = nodes_of(solid)
    out = []
    for what, name in _uses(raw).items():
        region = build.regions[name]
        touches = (region.nodes & nodes) if region.nodes_only else (region.cells & solid)
        if not bool(touches.any()):
            out.append(what)
    return out


def _solid_pieces(build: SceneBuild) -> int:
    return int(ndimage.label(build.problem.domain.solid.numpy())[1])


def consistency_warnings(before: SceneBuild, old: dict, after: SceneBuild, new: dict) -> list[str]:
    """What an edit may have pulled apart, found from the voxels: a load, support or mass region
    that now touches no keep_solid cell, and keep_solid in more connected pieces than before. A
    warning an earlier edit left in `old` stays while what it names is still so."""
    assumed = (old.get("provenance") or {}).get("assumed") or []
    earlier = [a.removeprefix(WARNING) for a in assumed if str(a).startswith(WARNING)]
    was = _off_solid(before, old)
    out = []
    for what in _off_solid(after, new):
        text = f"{what}: its region touches no keep_solid cell"
        if what not in was or text in earlier:
            out.append(text)
    a, b = _solid_pieces(before), _solid_pieces(after)
    if b >= a:
        out += [t for t in earlier if t.startswith("keep_solid is in")]
    if b > a:
        out.append(
            f"keep_solid is in {b} separate pieces, {a} before the edit; regions that belong "
            "together may not all have moved"
        )
    return out


# asking


def _scene_text(text: str, raw: dict) -> str:
    """The scene as the agent sees it, comments included, without the confirmation."""
    if "confirmation" not in raw:
        return text
    try:
        return without_confirmation(text)
    except SceneError:  # a scene in flow style (JSON) has no lines to cut
        pass
    rest = {k: v for k, v in raw.items() if k != "confirmation"}
    return yaml.safe_dump(rest, sort_keys=False, allow_unicode=True, width=100)


def _prompt(
    scene: str, raw: dict, instruction: str, photo: Path | None, run: str | None, max_cells: int
) -> str:
    seen = "\nA photo that goes with the instruction is attached; read it first.\n" if photo else ""
    result = ""
    if run is not None:
        result = f"""
What the engine reported for an earlier run (it may be of an older version of this scene; if it
says NOT A RESULT, do not reason from its numbers as if they were findings):
<run>
{run}
</run>
"""
    source = geometry_source(raw)
    if source.get("kind") == "mesh":
        mesh = (
            f"- The geometry source is the mesh {source.get('path')!r}. You cannot see or change "
            "the file; keep its `path` and `unit` exactly, or replace the source by a box or "
            "primitives if the instruction asks for that. Never name another mesh file."
        )
    else:
        mesh = "- The geometry source is a box or primitives; never introduce a mesh."
    others = {k: v for k, v in sample_scenes().items() if [k] != raw["physics"]}
    samples = "\n".join(f"<example>\n{text}</example>" for text in others.values())
    return f"""Edit the scene below as the instruction asks. You may change the design side
(geometry, regions, roles, masses, h_mm, constraint), the boundary conditions (supports, loads,
cases and their uncertainty) and the physics itself.

<scene>
{scene}
</scene>

<instruction>
{instruction}
</instruction>
{seen}{result}
Answer:
- The whole edited scene as one YAML document and nothing else. Besides the schema's keys give a
  top-level `reason`: one line, in the instruction's language, on what you changed and why.
{FORMAT_RULES}
- `provenance.assumed` keeps every entry of the current scene that is still true, drops or corrects
  those that are not, and adds, in the instruction's language, every value you chose that the
  instruction did not state. If you chose none, say so in one entry.

What to change:
- Only what the instruction asks for and what follows from it. Keep everything else: names, order,
  values and digits.
- If the format cannot express what is asked, return the scene unchanged and say why in `reason`.
- Regions that describe one physical feature belong together and move together. Before moving or
  resizing something, find everything at that place: geometry items, the solid regions through its
  whole height, clearances, struts and discs that connect it, load faces, `about_mm` points, and
  supports or masses. They usually share an axis or a position, or a number in their names. Apply
  the same offset to all of them. Regions derived from others (`within`, set operations) follow by
  themselves. Then make the geometry, and any box that spans the whole part, large enough to hold
  the moved feature with at least the same margin as before.
- The grid starts at the low corner of the geometry's bounding box. When you enlarge the geometry,
  move its outer bounds by whole multiples of h_mm (rounding outwards), so that everything that
  stays keeps its cells and a symmetric part stays symmetric. The feature itself still moves by
  exactly what was asked.
- Say in `assumed` how you read an ambiguous direction or distance.

How to describe an interface (a component that bolts on, a bolt hole, a seat):
- keep_solid material around it, a few cells deep, not only its surface;
- keep_out clearance for the screw and also for the tool that has to reach it, from the side it
  comes from; cut the clearance out of the kept material (`difference`), roles must not overlap;
- its load, support or mass on the interface itself. Loads and supports sit only on kept material.

Physics (exactly one):
{physics_guide()}
- Changing the physics changes with it the units, the material constants, what supports hold
  (`fix`, `temperature_K`) and which loads are allowed. Keep the existing loads and cases that the
  new physics still allows, and add new ones as cases of their own, so each stays visible. State
  the temperature the part is free of stress at when it matters.

Limits:
{mesh}
- At most {max_cells} cells. Keep h_mm unless the instruction needs another one.

<schema>
{schema_text()}
</schema>

Examples of the format under the other physics (their values are not hints for this scene):
{samples}
"""


def edit_scene(
    path: str | Path,
    instruction: str,
    photo: Path | None = None,
    run: str | None = None,
    *,
    runner: Runner | None = None,
    max_attempts: int = 3,
    on_ready: Callable[[], None] = lambda: None,
) -> EditResult:
    """The scene file `path` edited by the agent as `instruction` says; the file is only read.

    `run` is the text of `trabec.agent.run_summary.summarise_run`. Paths in the scene stay relative
    to its folder. `on_ready` is called once the inputs are checked, before the agent is asked.
    DraftError when the inputs are unusable, the agent cannot be run or every answer is refused."""
    path, instruction = Path(path), instruction.strip()
    if not instruction:
        raise DraftError("the instruction is empty")
    try:
        text = path.read_text(encoding="utf-8")
        old = parse_yaml(text)
        if not is_scene(old):
            raise DraftError(f"{path} is not a scene file (no schema: key)")
        named = {"name": path.stem} | old  # the name a scene without one gets from its file
        before = build_scene(named, path.parent)
    except (ValueError, OSError, yaml.YAMLError) as err:  # SceneError names the field
        raise DraftError(f"{path}: {err}") from None
    if photo is not None:
        photo = readable_photo(photo)
    limit = max(MAX_CELLS, before.problem.domain.design.numel())
    limits = {"base_dir": path.parent, "max_cells": limit}
    source, prov = geometry_source(old), old["provenance"]
    said = "; ".join(s for s in (prov.get("said"), f"edit: {instruction}") if s)
    seen = prov.get("photo") if photo is None else str(photo)

    def check(answer: str, attempt: int) -> EditResult:
        raw, reason = answered_scene(answer, "what changed and why")
        if _same_conditions(old, raw):
            return EditResult("", before.physics, reason, [], [], [], attempt, before, before)
        own = sign_as_agent(raw, said, seen)
        require_one_physics(raw)
        mesh = geometry_source(raw)
        if mesh.get("kind") == "mesh" and (
            source.get("kind") != "mesh" or mesh.get("path") != source.get("path")
        ):
            raise SceneError("geometry.source", "an edit must not introduce a mesh file")
        after = build_scene(raw, **limits)
        facts, hot = heat.lines(after)
        warnings = consistency_warnings(before, old, after, raw) + hot
        assumed = [
            *own,
            *(WARNING + w for w in warnings),
            *(ENGINE + f for f in facts),
            *_engine_lines(after, raw),
        ]
        raw["provenance"]["assumed"] = assumed
        comment = f"edited by an agent from {json.dumps(path.name, ensure_ascii=False)} -- {reason}"
        body, after = written_scene(raw, comment, **limits)
        diff = scene_diff(old, parse_yaml(body))
        return EditResult(
            body, after.physics, reason, diff, warnings, assumed, attempt, before, after
        )

    heat = HeatCheck(before)
    on_ready()
    scene = _scene_text(text, old)
    prompt = _prompt(scene, old, instruction, photo, run, limit)
    return ask_until_accepted(prompt, photo, check, runner, max_attempts)
