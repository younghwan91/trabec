"""The same body, loads and supports on a finer mesh: every cell split into k x k x k.

Nothing is voxelised again, so the shape and every load and support patch keep their extent in mm
and only the element size changes. Every displacement field of the coarse mesh is also one of the
fine mesh (trilinear elements are nested), and the split loads do the same work in each of them:
force, moment and the balance of a free body are kept, and the compliance can only rise. What a
split changes in a solution is therefore the error of the coarse elements, for this stair-stepped
shape. It says nothing about the error of the stair steps themselves.
"""

from __future__ import annotations

import numpy as np
import scipy.sparse as sp
import torch
from scipy.sparse.linalg import splu

from trabec.problem.domain import Domain
from trabec.problem.loads import LoadBasis, ThermalLoads, nodes_of


def split(cells: torch.Tensor, k: int) -> torch.Tensor:
    """The same cells (nx, ny, nz) on a grid k times finer."""
    for axis in range(3):
        cells = cells.repeat_interleave(k, axis)
    return cells


def split_domain(domain: Domain, k: int) -> Domain:
    masks = (split(m, k) for m in (domain.design, domain.solid, domain.void))
    return Domain(*masks, domain.h_mm / k, domain.origin_mm)


def _interpolation(cells: tuple[int, ...], k: int) -> sp.csr_matrix:
    """Values at the fine nodes of a field given at the coarse nodes (flat x, y, z order)."""
    out = sp.identity(1, format="csr")
    for n in cells:
        fine = np.arange(k * n + 1)
        left = np.minimum(fine // k, n - 1)
        w = fine / k - left
        rows = np.concatenate([fine, fine])
        line = sp.coo_matrix(
            (np.concatenate([1 - w, w]), (rows, np.concatenate([left, left + 1]))),
            shape=(k * n + 1, n + 1),
        ).tocsr()
        line.eliminate_zeros()
        out = sp.kron(out, line, format="csr")
    return out


def _patch(P: sp.csr_matrix, nodes: torch.Tensor) -> np.ndarray:
    """Fine nodes on the coarse nodes `nodes` and on every edge, face or cell between them."""
    return P @ nodes.reshape(-1).numpy().astype(float) > 1 - 1e-9


def _split_nodal(F: torch.Tensor, P: sp.csr_matrix, solid: torch.Tensor) -> torch.Tensor:
    """Nodal loads (R, d, N...) on the fine nodes. Each load stays on its own patch: of all nodal
    loads there that do the coarse load's work in every coarse field, the smallest (least
    squares), which is the most even one."""
    fine = nodes_of(solid)
    out = torch.zeros(*F.shape[:2], *fine.shape, dtype=torch.float64)
    for i, f in enumerate(F.to(torch.float64).cpu()):
        nodes = f.ne(0).any(dim=0)
        if not bool(nodes.any()):
            continue
        on = _patch(P, nodes) & fine.reshape(-1).numpy()
        local = P[on][:, nodes.reshape(-1).numpy()]
        weights = splu((local.T @ local).tocsc()).solve(f[:, nodes].T.numpy())
        out[i].view(F.shape[1], -1)[:, torch.from_numpy(on)] = torch.from_numpy((local @ weights).T)
    return out


def split_basis(basis: LoadBasis, domain: Domain, k: int) -> LoadBasis:
    """`basis` of `domain` on `split_domain(domain, k)`; loads must sit on solid cells, as every
    `Problem` requires. A node is fixed where the coarse mesh already held all of the edge, face
    or cell it lies in."""
    if k == 1:
        return basis
    shape = tuple(domain.design.shape)
    P = _interpolation(shape, k)
    solid = split(domain.solid.cpu(), k)

    def held(nodes: torch.Tensor) -> torch.Tensor:
        return torch.from_numpy(_patch(P, nodes.cpu())).reshape([k * n + 1 for n in shape])

    thermal = basis.thermal
    if thermal is not None:
        thermal = ThermalLoads(
            _split_nodal(thermal.Q, P, solid), held(thermal.fixed), thermal.offset
        )
    return LoadBasis(_split_nodal(basis.F, P, solid), basis.names, held(basis.fixed), thermal)
