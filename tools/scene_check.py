"""Validate a scene file (`schema: trabec.scene/1`) and print what it builds, without solving.

Exit 0 and a summary (grid, cell counts, regions, supports, loads, cases, constraint,
provenance) when the scene builds a Problem; exit 1 and the offending field on stderr when not.

    uv run python tools/scene_check.py problems/scenes/shelf_bracket.yaml [--h 3]
"""

from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

import yaml

from trabec.problem.scene import build_scene, read_yaml
from trabec.problem.scene_confirm import confirm_command, confirmation_state


def summary(path: Path, **overrides) -> str:
    b = build_scene(path, **overrides)
    p, d = b.problem, b.problem.domain
    s = p.settings
    nx, ny, nz = d.design.shape
    lines = [
        f"scene {p.name} ({path}): {b.physics}",
        f"source: {b.source}; bounding box {b.source_bounds_mm[0]} - {b.source_bounds_mm[1]} mm",
        f"grid {nx} x {ny} x {nz} cells at h {s.h_mm} mm, origin {d.origin_mm} mm, extent "
        f"{tuple(round(n * s.h_mm, 6) for n in (nx, ny, nz))} mm",
        f"cells: design {int(d.design.sum())}, solid {int(d.solid.sum())}, "
        f"void {int(d.void.sum())}",
        "regions (cells / nodes):",
    ]
    for name, r in b.regions.items():
        lines.append(f"  {name}: {int(r.cells.sum())} / {int(r.nodes.sum())}")
    held = (
        "" if b.temperature_K is None else f", held at {b.temperature_K:g} K (T = 0 in the solve)"
    )
    lines.append(f"supports: {int(p.basis.fixed.sum())} fixed nodes{held}")
    lines.append("loads (loaded nodes): " + ", ".join(f"{k} {n}" for k, n in b.load_nodes.items()))
    lines.append(f"basis rows: {', '.join(p.basis.names)}")
    for c in p.cases:
        if c.direction is not None:
            dr = c.direction
            kind = (
                f"direction {dr.magnitude:g} at {math.degrees(dr.theta0):g} deg "
                f"+- sigma {math.degrees(dr.sigma):g} deg on rows "
                f"{p.basis.names[dr.ix]} / {p.basis.names[dr.iy]}"
            )
        elif c.scenarios is not None:
            kind = f"{c.scenarios.probs.numel()} scenarios"
        else:
            kind = "mean " + ", ".join(
                f"{n} {v:g}" for n, v in zip(p.basis.names, c.mean.tolist(), strict=True) if v
            )
        lines.append(f"case {c.name} (weight {c.weight:g}): {kind}")
    line = f"objective robust compliance, k {s.k:g}; volume fraction {s.volume_fraction:.4f}"
    if b.density_g_cm3 is not None:
        g = s.h_mm**3 * 1e-3 * b.density_g_cm3
        mass = g * (int(d.solid.sum()) + s.volume_fraction * int(d.design.sum()))
        line += f" = {mass:.1f} g at {b.density_g_cm3:g} g/cm^3"
    lines.append(line)
    lines.append(f"material: {s.material}")
    prov = b.provenance
    lines.append(
        f"provenance: {prov['author']}" + (f", said {prov['said']!r}" if prov.get("said") else "")
    )
    for a in prov.get("assumed", []):
        lines.append(f"  assumed: {a}")
    state = confirmation_state(read_yaml(path), path.parent)
    hint = f" (run: {confirm_command(path)})" if state in ("unconfirmed", "stale") else ""
    lines.append(f"confirmation: {state}{hint}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("scene", type=Path)
    ap.add_argument("--h", type=float, default=None, help="override geometry.h_mm")
    a = ap.parse_args(argv)
    try:
        print(summary(a.scene, **({} if a.h is None else {"h_mm": a.h})))
    except (ValueError, OSError, yaml.YAMLError) as e:  # SceneError names the field
        print(f"{a.scene}: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
