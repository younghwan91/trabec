"""How much of the drone frame's gain is depth: simple ribbed frames at the reference's mass.

    uv run python tools/drone_ribbed.py [out.json]

Every frame has the problem's solid anchors, a rib along both diagonals (motor to motor) and a 3 mm
bottom plate along the arms, as wide as the remaining mass allows. The sweep varies the rib's height
and width, a top flange, and a rib around the electronics bay; under the bay the ribs stop at its
floor. Nothing here is optimized. Frequencies are solved as in `tools/drone_modes.py`; the
compliances are the comparison's own (void removed), by a direct solve of the filled cells.
"""

from __future__ import annotations

import json
import os
import sys
from itertools import product
from multiprocessing import get_context
from pathlib import Path

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla
import torch
from drone_modes import mass_points, refined
from scipy import ndimage

from trabec.examples import load_problem
from trabec.examples.drone_frame.loads import MassParams
from trabec.fem.element import LOCAL_OFFSETS, hex8_ke
from trabec.fem.modal import natural_modes
from trabec.problem.reference import design_volume_fraction
from trabec.topopt.density import simp
from trabec.topopt.robust import case_moments, case_scales, uniform_density

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "docs/results/p0/drone_h3_v3"
H = 3.0
DENSITY = 1.27  # g/cm3 (PETG), as in modes.json
REFINED = ("rib 24 mm", "rib 15 mm, top flange, bay rib")  # also solved with every cell split
P = load_problem(ROOT / "problems/drone_frame.yaml", h_mm=H)
D = P.domain
MAT = P.settings.material


def ribbed(target: int, height: float, wide: bool, flange: bool, bay_rib: bool):
    """Material of one ribbed frame with `target` cells, or None if its ribs alone weigh more."""
    solid, design = D.solid.numpy(), D.design.numpy()
    axes = [(np.arange(n) + 0.5) * H + o for n, o in zip(solid.shape, D.origin_mm, strict=True)]
    x, y, z = np.meshgrid(*axes, indexing="ij")
    c = solid.shape[0] * H / 2
    u, v = abs(x - c), abs(y - c)
    off, out = abs(u - v) / 2**0.5, np.maximum(u, v)  # from the diagonal, from the middle
    top = np.where(out < 24, 12.0, height)
    rib = off < (4.3 if wide else 2.2)  # 5 or 3 cells across, about 11 or 6 mm
    if flange:
        rib |= (off < 9) & (z > top - H)
    m = solid | (design & (z > 0) & (z < top) & (out < 78) & rib)
    if bay_rib:
        m |= design & (z > 0) & (z < height) & (out > 24) & (out < 24 + H)
    left = target - int(m.sum())
    if left < 0:
        return None
    # the plate grows from the centre lines outwards, its last strip from the middle of the frame
    free = design & ~m & (z > 0) & (z < H) & (out < 78)
    key = np.round(off * 1e3) * 1e4 + np.round(u + v, 1)
    keys, counts = np.unique(key[free], return_counts=True)
    k = int(np.argmin([abs(n - left) for n in (0, *np.cumsum(counts))]))
    return m | (free & (key <= keys[k - 1])) if k else m


def first_mode(material: np.ndarray, split: int) -> float:
    fine, points = refined(material, mass_points(P, MassParams()), split)
    node_g = np.zeros([n + 1 for n in fine.shape])
    for mask, g in points:
        node_g[mask] += g / mask.sum()
    m = natural_modes(fine, H / split, MAT.E0, MAT.nu, DENSITY, node_mass_g=node_g, count=10)
    return round(float(m.hz[6]), 2)


def gram(E: np.ndarray) -> torch.Tensor:
    """Gram matrix of the load basis for cell moduli E (MPa); cells with E = 0 are absent."""
    nodes = tuple(n + 1 for n in E.shape)
    n = 3 * int(np.prod(nodes))
    cells = np.argwhere(E > 0)
    corner = np.stack([np.ravel_multi_index((cells + o).T, nodes) for o in LOCAL_OFFSETS], 1)
    dofs = (3 * corner[:, :, None] + np.arange(3)).reshape(len(cells), 24)
    ke = H * hex8_ke(MAT.nu, dtype=torch.float64).numpy()
    data = np.multiply.outer(E[E > 0], ke.ravel()).ravel()
    rows, cols = np.repeat(dofs, 24, 1).ravel(), np.tile(dofs, (1, 24)).ravel()
    K = sp.coo_matrix((data, (rows, cols)), shape=(n, n)).tocsc()
    F = P.basis.F.to(torch.float64).numpy()
    F = F.reshape(len(F), 3, -1).transpose(0, 2, 1).reshape(len(F), n)
    held = np.broadcast_to(P.basis.fixed.numpy(), (3, *nodes)).reshape(3, -1).T.ravel()
    used = np.zeros(n, dtype=bool)
    used[dofs.ravel()] = True
    if F[:, ~used & ~held].any():
        raise ValueError("a load acts on an absent cell")
    keep = np.flatnonzero(used & ~held)
    lu = spla.splu(K[keep][:, keep], permc_spec="MMD_AT_PLUS_A", diag_pivot_thresh=0.0,
                   options={"SymmetricMode": True})  # fmt: skip
    return torch.from_numpy(F[:, keep] @ lu.solve(F[:, keep].T))


def moments(E: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    G = gram(E)
    mean, var = zip(*((float(a), float(b)) for a, b in (case_moments(G, c) for c in P.cases)),
                    strict=True)  # fmt: skip
    return np.array(mean), np.sqrt(var)


def work(job):
    what, name, arg = job
    if what == "hz":
        return what, name, first_mode(arg, 1)
    if what == "hz split":
        return what, name, first_mode(arg, 2)
    if what == "scales":
        E = simp(uniform_density(D, arg), MAT.E0, MAT.Emin)
        return what, name, case_scales(gram(torch.where(D.void, 0.0, E).numpy()), P.cases).numpy()
    return what, name, moments(np.where(arg, MAT.E0, 0.0))


def main(argv: list[str]) -> int:
    published = json.loads((RESULTS / "recorded_repeat.json").read_text())["comparison"]
    modes, split = (
        json.loads((RESULTS / f).read_text()) for f in ("modes.json", "modes_h1.5.json")
    )
    reference = P.reference(published["volume_fraction"]["reference"])
    target = int(reference.sum())
    frames = {"flat reference": reference.numpy()}
    for height, wide, flange, bay_rib in product((12, 15, 18, 21, 24), *[(False, True)] * 3):
        m = ribbed(target, height, wide, flange, bay_rib)
        if m is None or ndimage.label(m)[1] != 1 or abs(int(m.sum()) / target - 1) > 0.003:
            continue
        parts = [f"rib {height} mm", "wide" * wide, "top flange" * flange, "bay rib" * bay_rib]
        frames[", ".join(p for p in parts if p)] = m
    jobs = [("scales", "", design_volume_fraction(reference, D))]
    jobs += [("hz split", n, frames[n]) for n in ("flat reference", *REFINED)]
    jobs += [(what, n, m) for n, m in frames.items() for what in ("hz", "compliance")]
    got: dict[str, dict] = {"hz": {}, "hz split": {}, "compliance": {}, "scales": {}}
    for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ.setdefault(name, "1")  # read by the spawned processes
    with get_context("spawn").Pool(min(6, os.cpu_count() or 1)) as pool:
        for what, name, value in pool.imap_unordered(work, jobs):
            got[what][name] = value
    weight = np.array([c.weight for c in P.cases]) / got["scales"][""]
    rows = {}
    for n, m in frames.items():
        mean, std = got["compliance"][n]
        rows[n] = {"cells": int(m.sum()), "hz": got["hz"][n], "hz_h1.5": got["hz split"].get(n),
                   "mean": round(float(weight @ mean), 4), "std": round(float(weight @ std), 4),
                   "case_mean": {c.name: float(f"{v:.5g}")
                                 for c, v in zip(P.cases, mean, strict=True)}}  # fmt: skip
    ours, theirs = rows["flat reference"], published["overall"]["reference"]
    checks = ((ours["mean"], theirs["mean"]), (ours["std"], theirs["std"]),
              (ours["hz"], modes["reference"]["hz"][6]),
              (ours["hz_h1.5"], split["reference"]["hz"][6]))  # fmt: skip
    if any(abs(a / b - 1) > 1e-3 for a, b in checks):
        raise SystemExit(f"the flat reference does not reproduce its published numbers: {checks}")
    design = published["overall"]["optimised"]
    rows["optimized (published)"] = {
        "cells": target, "hz": modes["design"]["hz"][6], "hz_h1.5": split["design"]["hz"][6],
        "mean": round(design["mean"], 4), "std": round(design["std"], 4),
        "case_mean": {k: float(f"{v['optimised']['mean']:.5g}")
                      for k, v in published["cases"].items()}}  # fmt: skip
    doc = {"h_mm": H, "target_cells": target, "density_g_cm3": DENSITY, "frames": rows}
    out = Path(argv[0]) if argv else RESULTS / "ribbed_baseline.json"
    out.write_text(json.dumps(doc, indent=1) + "\n")
    for n, r in sorted(rows.items(), key=lambda q: q[1]["mean"]):
        hz = f"{r['hz']:6.2f} {r['hz_h1.5'] or '':>6} Hz"
        print(f"{n:36s} {hz}  {r['mean']:.3f} ± {r['std']:.3f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
