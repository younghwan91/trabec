"""Drone-frame example: a 5-inch quad frame on a 3D voxel grid, with an aero proxy penalty and
a real X frame as the reference design."""

from __future__ import annotations

from functools import partial
from pathlib import Path

import torch

from trabec.examples.drone_frame.aero import _disc_columns, aero_penalty
from trabec.examples.drone_frame.cases import build_cases, parse_params
from trabec.examples.drone_frame.geometry import build_frame, frame_anchors
from trabec.examples.drone_frame.loads import load_basis
from trabec.examples.drone_frame.reference import load_outline, outline_credit, reference_design
from trabec.problem.problem import Penalty, Problem
from trabec.problem.spec import RunSettings


def build(params: dict, settings: RunSettings, base_dir: Path) -> Problem:
    p = parse_params(params, base_dir)
    frame = build_frame(p.frame, settings.h_mm)
    _disc_columns(frame, torch.zeros(1, dtype=torch.float64))  # a disc without a column: at load
    basis = load_basis(frame, p.masses_g)
    anchors = frame_anchors(frame)
    outline = load_outline(p.reference_outline, frame)
    return Problem(
        name="drone_frame",
        settings=settings,
        domain=frame.domain,
        basis=basis,
        cases=build_cases(p, settings, basis),
        anchors=anchors,
        penalties=(Penalty("aero", partial(aero_penalty, frame=frame)),),
        reference=partial(reference_design, frame, outline, anchors),
        credits=(outline_credit(p.reference_outline),),
    )
