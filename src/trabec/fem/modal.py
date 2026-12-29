"""Natural frequencies and mode shapes of a voxel body: K phi = omega^2 M phi.

Only the material cells are assembled (a 0/1 design has no void stiffness, whose light and soft
cells would add spurious low modes), as sparse matrices on their own nodes: K from the element
matrix the optimisation uses, M the consistent mass of the cells plus lumped nodal masses. The
smallest eigenvalues come from ARPACK's Lanczos in shift-invert mode (`scipy.sparse.linalg.eigsh`,
SuperLU factors K + s M). The shift s > 0 keeps that matrix positive definite for a free body,
whose six rigid motions are then found as modes near 0 Hz.

Units: mm, N, and tonne for mass inside, so omega is in rad/s; the interface takes g and g/cm3.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla
import torch

from trabec.fem.element import LOCAL_OFFSETS, hex8_ke


@dataclass(frozen=True)
class Modes:
    hz: np.ndarray  # (m,) ascending; rigid motions of a free body are near 0
    shapes: np.ndarray  # (m, 3, nx+1, ny+1, nz+1) mass-normalised, NaN off the material
    # (m,) |K phi - w2 M phi| / |(K + s M) phi|; for a rigid motion both are rounding-sized
    rel_res: np.ndarray
    mass_g: float  # cells plus lumped masses


def unit_mass() -> np.ndarray:
    """(8, 8) int N N^T over the unit cube, in the element's node order."""
    line = np.array([[1 / 3, 1 / 6], [1 / 6, 1 / 3]])
    o = np.array(LOCAL_OFFSETS)
    return np.prod(line[o[:, None, :], o[None, :, :]], axis=2)


def natural_modes(
    material: np.ndarray,
    h_mm: float,
    E_mpa: float,
    nu: float,
    density_g_cm3: float,
    *,
    node_mass_g: np.ndarray | None = None,
    fixed: np.ndarray | None = None,
    count: int = 12,
    shift_hz: float = 20.0,
) -> Modes:
    """The `count` lowest modes of the cells in `material` (nx, ny, nz) bool.

    `node_mass_g` (nx+1, ny+1, nz+1) adds point masses at nodes; every loaded node must belong to
    a material cell. `fixed` (same shape, bool) holds nodes at rest; without it the body is free.
    """
    material = np.asarray(material, dtype=bool)
    nodes_shape = tuple(n + 1 for n in material.shape)
    cells = np.argwhere(material)
    if not len(cells):
        raise ValueError("no material cells")
    corner = np.stack([np.ravel_multi_index((cells + o).T, nodes_shape) for o in LOCAL_OFFSETS], 1)
    used, local = np.unique(corner, return_inverse=True)
    local = local.reshape(corner.shape)
    dofs = (3 * local[:, :, None] + np.arange(3)).reshape(len(cells), 24)
    rows, cols = np.repeat(dofs, 24, axis=1).ravel(), np.tile(dofs, (1, 24)).ravel()
    n = 3 * len(used)

    def assemble(element: np.ndarray) -> sp.csc_matrix:
        data = np.tile(element.ravel(), len(cells))
        return sp.coo_matrix((data, (rows, cols)), shape=(n, n)).tocsc()

    K = assemble(E_mpa * h_mm * hex8_ke(nu, dtype=torch.float64).numpy())
    cell_t = density_g_cm3 * 1e-9 * h_mm**3
    M = assemble(cell_t * np.kron(unit_mass(), np.eye(3)))
    mass_g = cell_t * 1e6 * len(cells)
    if node_mass_g is not None:
        point = np.asarray(node_mass_g, dtype=np.float64).ravel()
        if not math.isclose(point[used].sum(), point.sum(), rel_tol=1e-9):
            raise ValueError("a lumped mass sits on a node without material")
        M = M + sp.diags(np.repeat(point[used] * 1e-6, 3)).tocsc()
        mass_g += float(point.sum())
    keep = np.ones(n, dtype=bool)
    if fixed is not None:
        keep = ~np.repeat(np.asarray(fixed, dtype=bool).ravel()[used], 3)
        K, M = K[keep][:, keep], M[keep][:, keep]
    s = (2 * math.pi * shift_hz) ** 2
    # symmetric positive definite: an ordering of A + A^T without pivoting has far less fill
    lu = spla.splu((K + s * M).tocsc(), permc_spec="MMD_AT_PLUS_A", diag_pivot_thresh=0.0,
                   options={"SymmetricMode": True})  # fmt: skip
    solve = spla.LinearOperator(K.shape, matvec=lu.solve, dtype=np.float64)
    w2, phi = spla.eigsh(K, k=count, M=M, sigma=-s, which="LM", v0=np.ones(K.shape[0]), OPinv=solve)
    order = np.argsort(w2)
    w2, phi = w2[order], phi[:, order]
    Mphi = M @ phi
    r = np.linalg.norm(K @ phi - Mphi * w2, axis=0)
    rel = r / np.linalg.norm(K @ phi + s * Mphi, axis=0)
    full = np.zeros((n, count))
    full[keep] = phi
    shapes = np.full((count, 3, math.prod(nodes_shape)), np.nan)
    shapes[:, :, used] = full.reshape(len(used), 3, count).transpose(2, 1, 0)
    hz = np.sqrt(np.maximum(w2, 0.0)) / (2 * math.pi)
    return Modes(hz, shapes.reshape(count, 3, *nodes_shape), rel, mass_g)
