"""Example problems. This registry is the only place that knows example names; each example
module exposes `build(params, settings, base_dir) -> Problem` and validates its own params.

`load_problem` also reads scene files (`trabec.problem.scene`, a top-level `schema:` key): the
one place where a problem file is told apart from a scene, and so where a scene an agent wrote is
refused until a person has confirmed its conditions (`trabec.problem.scene_confirm`)."""

from __future__ import annotations

import importlib
from dataclasses import replace
from pathlib import Path

from trabec.problem.problem import Problem
from trabec.problem.scene import is_scene, load_scene, read_yaml
from trabec.problem.scene_confirm import require_confirmed
from trabec.problem.spec import RunSettings, load_run

EXAMPLES: dict[str, str] = {
    "drone_frame": "trabec.examples.drone_frame",
    "cantilever": "trabec.examples.cantilever",
    "wall_bracket": "trabec.examples.wall_bracket",
    "bridge_deck": "trabec.examples.bridge_deck",
    "heat_sink": "trabec.examples.heat_sink",
    "fin_sink": "trabec.examples.fin_sink",
    "heated_bracket": "trabec.examples.heated_bracket",
}


def build_problem(name: str, params: dict, settings: RunSettings, base_dir: Path) -> Problem:
    if name not in EXAMPLES:
        raise ValueError(f"unknown problem {name!r}; known: {sorted(EXAMPLES)}")
    return importlib.import_module(EXAMPLES[name]).build(params, settings, Path(base_dir))


def load_problem(path: Path, **overrides) -> Problem:
    """Problem from a problem file or a scene file; `overrides` replace RunSettings fields
    (e.g. h_mm). A scene not written by a human (`provenance.author` agent or editor) raises
    `SceneUnconfirmed` (naming the command to run) unless a person has confirmed its current
    conditions; it is built first, so a broken scene still names its own field."""
    path = Path(path)
    raw = read_yaml(path)  # strict: a key given twice raises, in either kind of file
    if is_scene(raw):
        problem = load_scene(path, **overrides)
        require_confirmed(raw, path)
        return problem
    name, params, settings = load_run(path)
    return build_problem(name, params, replace(settings, **overrides), path.parent)
