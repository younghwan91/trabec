"""The connected 0/1 cut: the plain top-k cut, joined into one body where it falls apart.

Why: the optimiser sees a structure through SIMP densities with Emin on empty cells, so a solid
cell can hang on grey cells (the density filter feeds solid cells in as 1, which gives the
design cells next to them partial density for free) or on nothing at all when it is held on its
own (a solid piece that carries its own supports needs no link). The plain cut
(`optimize.binarize`) drops those links, and `evaluate_binary` refuses the part: every solid
cell, load and support must lie in one face-connected body.

`connect_cut` keeps the plain cut where it already is one body (returned unchanged) and
otherwise joins each detached piece along the cheapest path of design cells, cost 1 - rho per
cell, so the grey cells the optimiser already half-filled are taken first. To keep the plain
cut's design-cell count (equal mass), it then drops as many of the lowest-density cut cells as
it added, each only if the body stays whole and no new fragment appears. Every added and
dropped cell is recorded. Pieces no design path reaches are reported and left as they are, so
`evaluate_binary` still refuses them.

Limits, each a refusal (the record's "refused" names the numbers; the plain cut is returned and
nothing is trimmed): a join may add at most `max_join_cells` cells (`join_cap`: the grey halo the
density filter can leave next to a solid cell, ceil(filter radius / h)); the cells added in all
may be at most `max_swap_fraction` (default 5 %) of the plain cut's design-cell count; and the
count must come out exact (a cut that cannot drop as many cells as it added is not equal mass).
A joined cut is a repair of the optimiser's design, so callers must label anything made from it
as supplementary.
"""

from __future__ import annotations

import math

import numpy as np
import torch
from scipy import ndimage
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra

from trabec.problem.domain import Domain
from trabec.problem.loads import LoadBasis
from trabec.topopt.optimize import _cells_touching

_FACE = ndimage.generate_binary_structure(3, 1)
_IN_BODY = 1e-9  # path cost of a cell already in the cut (positive: csgraph needs edges > 0)
_PER_CELL = 1e-6  # added to 1 - rho, so of equal-density paths the shorter one wins
MAX_SWAP_FRACTION = 0.05


def join_cap(radius_mm: float, h_mm: float) -> int:
    """Most cells one join may add: ceil(r / h) for the radius the optimiser filters with
    (`OptSession`: the configured radius, raised to 2 h if smaller)."""
    return math.ceil(max(radius_mm, 2.0 * h_mm) / h_mm - 1e-9)


def _groups(domain: Domain, basis: LoadBasis, used: list[int]) -> list[tuple[str, np.ndarray]]:
    """(name, active cells touching its nodes) for each used load and for the supports."""
    active = (domain.design | domain.solid).cpu()
    nodes = [(f"load {basis.names[i]!r}", basis.F[i].ne(0).any(dim=0)) for i in used]
    nodes.append(("supports", basis.fixed))
    return [(name, (_cells_touching(n.cpu()) & active).numpy()) for name, n in nodes]


def _graph(active: np.ndarray, cost: np.ndarray) -> csr_matrix:
    """Directed face-neighbour graph over the flat cells; an edge into cell v weighs cost[v]."""
    idx = np.arange(active.size).reshape(active.shape)
    src, dst = [], []
    for axis in range(3):
        lo = [slice(None)] * 3
        hi = [slice(None)] * 3
        lo[axis], hi[axis] = slice(0, -1), slice(1, None)
        both = active[tuple(lo)] & active[tuple(hi)]
        a, b = idx[tuple(lo)][both], idx[tuple(hi)][both]
        src += [a, b]
        dst += [b, a]
    s, d = np.concatenate(src), np.concatenate(dst)
    flat = cost.ravel()
    return csr_matrix((flat[d], (s, d)), shape=(active.size, active.size))


class _Body:
    """The face components of a material layout and which of them is the body."""

    def __init__(self, material: np.ndarray, terminals: np.ndarray, groups):
        self.labels, self.n = ndimage.label(material, structure=_FACE)
        lab = self.labels
        counts = np.bincount(lab[terminals], minlength=self.n + 1)
        counts[0] = 0
        sizes = np.bincount(lab.ravel(), minlength=self.n + 1)
        sizes[0] = 0
        # most terminal cells, then the largest, then the lowest label
        self.main = int(np.lexsort((-np.arange(self.n + 1), sizes, counts))[-1]) if self.n else 0
        self.cells = lab == self.main if self.main else np.zeros_like(material)
        detached = sorted(set(lab[terminals].tolist()) - {0, self.main})
        self.targets = [(f"component {c}", lab == c) for c in detached]
        # a group with no material cell at all needs a path to any of its cells
        self.targets += [(name, cells) for name, cells in groups if not (cells & material).any()]

    def whole(self) -> bool:
        return self.main != 0 and not self.targets


def connect_cut(
    design: torch.Tensor,
    rho: torch.Tensor,
    domain: Domain,
    basis: LoadBasis,
    used: list[int] | None = None,
    *,
    max_join_cells: int,
    max_swap_fraction: float = MAX_SWAP_FRACTION,
) -> tuple[torch.Tensor, dict]:
    """(0/1 design, record): the plain cut `design` (bool, design cells only count) joined so
    that the solid cells, the material cells touching the supports and those touching each load
    in `used` (default: every basis load; pass `optimize.used_loads(basis, cases)` to require
    exactly what `evaluate_binary` does) lie in one face-connected body.

    Returns `design` unchanged (same values) when it already is one body. The record (JSON-ready):
    "cut" "connect", "plain_connected", "joined" (pieces joined), "added_cells",
    "dropped_cells", "extra_cells" (added - dropped), "dropped_floating" (dropped cells outside
    the body, which `evaluate_binary` would have removed anyway), "max_join_added", "design_cells"
    (the plain cut's), "swap_fraction" (added / design_cells), "limits", "added" and "dropped"
    ([i, j, k, rho] per cell, in the order taken), "unreachable" (pieces no design path reaches:
    names) and "refused" (None, or why a limit refused the join; the plain cut is then returned).
    """
    if design.shape != domain.design.shape:
        raise ValueError(
            f"design shape {tuple(design.shape)} != domain shape {tuple(domain.design.shape)}"
        )
    used = list(range(len(basis.names))) if used is None else list(used)
    solid = domain.solid.cpu().numpy()
    dcells = domain.design.cpu().numpy()
    active = solid | dcells
    r = rho.detach().cpu().to(torch.float64).numpy()
    plain = design.detach().cpu().to(torch.bool)
    material = (plain.numpy() & dcells) | solid
    groups = _groups(domain, basis, used)
    touching = np.zeros_like(material)
    for _, cells in groups:
        touching |= cells

    def terminals_of(mat: np.ndarray) -> np.ndarray:
        return solid | (touching & mat)

    k = int((plain.numpy() & dcells).sum())
    record = {"cut": "connect", "plain_connected": True, "joined": 0, "added_cells": 0,
              "dropped_cells": 0, "extra_cells": 0, "dropped_floating": 0, "max_join_added": 0,
              "design_cells": k, "swap_fraction": 0.0,
              "limits": {"max_join_cells": int(max_join_cells),
                         "max_swap_fraction": float(max_swap_fraction)},
              "added": [], "dropped": [], "unreachable": [], "refused": None}  # fmt: skip
    body = _Body(material, terminals_of(material), groups)
    if body.whole():
        return design, record
    record["plain_connected"] = False

    added: list[int] = []
    while not body.whole():
        if body.main == 0:  # no material at all: nothing to grow from
            record["unreachable"] = [name for name, _ in body.targets]
            break
        cost = np.where(material, _IN_BODY, np.clip(1.0 - r, 0.0, None) + _PER_CELL)
        dist, pred, _ = dijkstra(_graph(active, cost), directed=True,
                                 indices=np.flatnonzero(body.cells), min_only=True,
                                 return_predecessors=True)  # fmt: skip
        best = None
        for _, cells in body.targets:
            flat = np.flatnonzero(cells)
            i = int(flat[np.argmin(dist[flat])])
            if np.isfinite(dist[i]) and (best is None or dist[i] < best[0]):
                best = (dist[i], i)
        if best is None:
            record["unreachable"] = [name for name, _ in body.targets]
            break
        cell, path = best[1], []
        while cell >= 0:
            if not material.flat[cell]:
                path.append(cell)
            cell = int(pred[cell])
        record["max_join_added"] = max(record["max_join_added"], len(path))
        if len(path) > max_join_cells:
            record["refused"] = (
                f"connect_cut: join {record['joined'] + 1} needs {len(path)} design cells, more "
                f"than the cap of {max_join_cells} (ceil(filter radius / h))"
            )
            break
        for c in path:
            material.flat[c] = True
        added += path
        record["joined"] += 1
        body = _Body(material, terminals_of(material), groups)

    dropped: list[int] = []
    if added:
        keep = set(added)
        cand = np.flatnonzero(material & dcells & ~terminals_of(material))
        cand = [int(c) for c in cand[np.argsort(r.ravel()[cand], kind="stable")] if c not in keep]
        n_now = body.n
        whole = body.whole()
        for c in cand:
            if len(dropped) == len(added):
                break
            material.flat[c] = False
            trial = _Body(material, terminals_of(material), groups)
            ok = trial.n <= n_now and (trial.whole() or not whole) and trial.main != 0
            if ok and not whole:  # an unreachable piece stays: keep the body's own pieces
                ok = len(trial.targets) <= len(body.targets)
            if ok:
                dropped.append(c)
                record["dropped_floating"] += int(not body.cells.flat[c])
                body, n_now = trial, trial.n
            else:
                material.flat[c] = True

    def cells(flat: list[int]) -> list[list]:
        out = []
        for c in flat:
            i, j, k = (int(v) for v in np.unravel_index(c, material.shape))
            out.append([i, j, k, float(r[i, j, k])])
        return out

    record.update(added_cells=len(added), dropped_cells=len(dropped),
                  extra_cells=len(added) - len(dropped), added=cells(added),
                  dropped=cells(dropped), swap_fraction=len(added) / max(k, 1))  # fmt: skip
    if record["refused"] is None and record["extra_cells"]:
        record["refused"] = (
            f"connect_cut: {len(added)} cells added but only {len(dropped)} could be dropped, so "
            f"the cut would keep {record['extra_cells']} cells beyond the plain cut's {k}: not "
            "equal mass"
        )
    if record["refused"] is None and len(added) > max_swap_fraction * k:
        record["refused"] = (
            f"connect_cut: the joins add {len(added)} cells, {record['swap_fraction']:.1%} of the "
            f"{k} design cells, more than the cap of {max_swap_fraction:.0%}"
        )
    if record["refused"] is not None or not added:
        return design, record
    out = torch.from_numpy(material & dcells) | domain.solid.cpu()
    return out.to(design.device), record
