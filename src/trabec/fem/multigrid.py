"""Geometric multigrid V-cycle preconditioner for the voxel stiffness operator.

Any number d of dofs per node (3 for elasticity, 1 for heat conduction), read from the element
matrix (8 d, 8 d): transfers act on each dof component alike, so the scalar case uses the same
trilinear 1-dof prolongation and restriction, and the coarse matrices are 8 d x 8 d per cell.

Hierarchy: each coarse cell is 2 x 2 x 2 fine cells. A grid with an odd cell count along an axis is
padded with one layer of zero-stiffness cells whose extra nodes are fixed, so any size coarsens
(66 x 66 x 14 -> 33 x 33 x 7 -> 17 x 17 x 4 -> ...). Prolongation P is trilinear interpolation of
the coarse nodal field, set to zero on fixed fine dofs; restriction is P^T.

Coarse operators are Galerkin, A_c = P^T A P, built cell by cell: every fine cell lies in exactly
one coarse cell and P inside a coarse cell only uses that cell's 8 corners, so A_c is the sum over
coarse cells of Q_s^T K_s Q_s over their 8 sub-cells s, with Q_s the local interpolation masked by
the fine free nodes. This is exact (tested against P^T A P), so coarse grids see voids, inactive
regions and supports as they are. Rediscretising with an averaged modulus would not: a coarse cell
half void, half solid would be given a stiffness it does not have. TOF3D reports its multigrid
degrading on irregular domains (research doc section 3: 214 vs 26 CG iterations; why is not
documented there), which is the failure this choice is meant to avoid. The price is a stored
8d x 8d matrix per coarse cell (24 x 24 for elasticity: 35 MB at level 1 of a 66x66x14 grid,
float64). A coarse node whose interpolation column vanishes (it only feeds fixed fine dofs) has a
zero row in A_c and is fixed on that grid.

Smoother: damped Jacobi, `SWEEPS` sweeps before and after the coarse correction, with omega chosen
per grid (see `_smoother`) so that omega * rho(D^-1 A) < 2 is guaranteed. With the same symmetric
smoother before and after, restriction = P^T and an exact coarse solve, the V-cycle B is symmetric
and eig(B A) lies in (0, 1], i.e. B is positive definite, which PCG needs. The coarsest grid is
solved by a dense Cholesky factorisation in float64 (a pseudo-inverse if A_c is singular, which
keeps B positive definite because the smoother term already is).

Precision: the hierarchy is built in float64; a V-cycle runs in the dtype of the residual it is
handed (float32 on the GPU), with the coarsest solve done in float64 and cast back. The finest grid
applies K through `apply_K` (nodal-difference form, TOF3D's single-precision fix); coarse grids
use their stored matrices directly, which only affects the preconditioner, not the solution.

Cost (`Multigrid.cost`, in fine `apply_K` units per right-hand side and V-cycle): every grid above
the coarsest does 2 * `SWEEPS` operator applies (`SWEEPS` - 1 smoothing sweeps before the
restriction, one residual for it, `SWEEPS` sweeps after the coarse correction), and an apply on a
grid of C cells counts C / C_0 units (C_0 the fine cell count): each is one 8d x 8d product per
cell, 2 (8 d)^2 flops per cell (1152 for elasticity). The coarsest dense solve (two triangular
solves or one pseudo-inverse product, 2 n^2 flops for n free dofs) counts 2 n^2 / (2 (8 d)^2 C_0).
Transfers, smoother scaling and vector updates are O(dofs) and not counted, so the counter
measures arithmetic, not wall time (a V-cycle measured 7-9 fine applies of wall time on the CPU
on a 66x66x14 grid, against 4.6 units).
The one-off hierarchy build (Galerkin products, power iterations, factorisation; 2.3-7.3 s on that
grid) is not in the counter either: time it.
"""

from __future__ import annotations

import functools
import inspect
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

import torch

from trabec.fem.element import LOCAL_OFFSETS
from trabec.fem.operator import apply_K_prepared, diag_K, solver_fixed_nodes

if TYPE_CHECKING:
    from trabec.fem.solve import SolveResult

_HI = torch.float64
COARSE_DOFS = 2000  # automatic depth: coarsen until the free dofs fit a dense solve this size
MAX_DENSE_DOFS = 6000  # a coarsest grid with more free dofs is refused (dense 288 MB in float64)
SWEEPS = 2  # damped Jacobi sweeps before and after the coarse correction
SMOOTH = 1.2  # target omega * rho(D^-1 A) of the damped Jacobi smoother
GERSHGORIN_CAP = 1.9  # omega * (Gershgorin bound on rho(D^-1 A)) never exceeds this (< 2)
POWER_ITERS = 15  # power iterations estimating rho(D^-1 A) on each grid
_TINY = 1e-13  # a coarse diagonal below this times the largest one is a vanished column
_SINGULAR_PIVOT = 1e-12  # coarsest (min / max Cholesky pivot)^2 below this: treat as singular


def _shape(n: tuple[int, int, int]) -> tuple[int, int, int]:
    return n[0] + 1, n[1] + 1, n[2] + 1


def _sub_weights(device) -> torch.Tensor:
    """W[s, a, b]: weight of coarse corner b at local node a of sub-cell s (8 x 8 x 8)."""
    off = torch.tensor(LOCAL_OFFSETS, dtype=_HI, device=device)  # (8, 3)
    x = (off[:, None, :] + off[None, :, :]) / 2  # (s, a, 3): position in the coarse cell
    corner = off[None, None, :, :]  # (1, 1, b, 3)
    phi = torch.where(corner == 1, x[:, :, None, :], 1 - x[:, :, None, :])
    return phi.prod(dim=-1)


def _gather(u: torch.Tensor, n: tuple[int, int, int]) -> torch.Tensor:
    """(B, d, N...) nodal -> (B, 8 d, cells) element dofs d a + c."""
    corners = [
        u[:, :, ix : ix + n[0], iy : iy + n[1], iz : iz + n[2]] for ix, iy, iz in LOCAL_OFFSETS
    ]
    return torch.stack(corners, dim=1).reshape(u.shape[0], 8 * u.shape[1], -1)


def _scatter(fe: torch.Tensor, n: tuple[int, int, int]) -> torch.Tensor:
    """(B, 8 d, cells) element dofs -> (B, d, N...) nodal sums."""
    d = fe.shape[1] // 8
    fe = fe.reshape(fe.shape[0], 8, d, *n)
    out = torch.zeros(fe.shape[0], d, *_shape(n), dtype=fe.dtype, device=fe.device)
    for a, (ix, iy, iz) in enumerate(LOCAL_OFFSETS):
        out[:, :, ix : ix + n[0], iy : iy + n[1], iz : iz + n[2]] += fe[:, a]
    return out


def _cell_apply(Ke: torch.Tensor, u: torch.Tensor, n: tuple[int, int, int]) -> torch.Tensor:
    """sum_e Ke[e] u_e for per-cell matrices Ke (cells, 8 d, 8 d); no masking."""
    ue = _gather(u, n).permute(2, 1, 0)  # (cells, 8 d, B)
    return _scatter(torch.bmm(Ke, ue).permute(2, 1, 0), n)


def _prolong(xc: torch.Tensor, fine_nodes: tuple[int, int, int]) -> torch.Tensor:
    """Trilinear interpolation (B, d, Nc...) -> (B, d, N...), axis by axis; no masking."""
    x = xc
    for axis, nf in zip((2, 3, 4), fine_nodes, strict=True):
        x = x.movedim(axis, -1)
        out = x.new_empty(*x.shape[:-1], 2 * x.shape[-1] - 1)
        out[..., 0::2] = x
        out[..., 1::2] = 0.5 * (x[..., :-1] + x[..., 1:])
        x = out[..., :nf].movedim(-1, axis)
    return x


def _restrict(f: torch.Tensor, coarse_nodes: tuple[int, int, int]) -> torch.Tensor:
    """Transpose of `_prolong` (B, d, N...) -> (B, d, Nc...); no masking."""
    x = f
    for axis, nc in zip((2, 3, 4), coarse_nodes, strict=True):
        x = x.movedim(axis, -1)
        pad = 2 * nc - 1 - x.shape[-1]
        if pad:
            x = torch.cat([x, x.new_zeros(*x.shape[:-1], pad)], dim=-1)
        c = x[..., 0::2].clone()
        c[..., :-1] += 0.5 * x[..., 1::2]
        c[..., 1:] += 0.5 * x[..., 1::2]
        x = c.movedim(-1, axis)
    return x


@dataclass
class _Level:
    n: tuple[int, int, int]  # cells
    free: torch.Tensor  # (N...) bool nodes
    Ke: torch.Tensor | None  # (cells, 8 d, 8 d) float64; None on the finest grid (E h ke)
    E: torch.Tensor | None = None  # finest grid only
    ke: torch.Tensor | None = None
    h: float = 1.0
    conv: object | None = None  # optional FaceConvection on the finest grid
    conv_cells: torch.Tensor | None = None  # (nx, ny, nz, 8, 8) float64 if conv is set
    smooth: torch.Tensor | None = None  # (d, N...) omega / diag, 0 on fixed dofs

    @property
    def nodes(self) -> tuple[int, int, int]:
        return _shape(self.n)

    @property
    def dofs(self) -> int:
        """d, the dofs per node."""
        return (self.ke if self.Ke is None else self.Ke).shape[-1] // 8

    def cell_matrices(self, cells: torch.Tensor | None = None) -> torch.Tensor:
        """(cells, 8 d, 8 d) float64 element matrices of this grid, unmasked; a mask selects
        cells."""
        if self.Ke is not None:
            return self.Ke if cells is None else self.Ke[cells]
        scale = (self.E * self.h).reshape(-1)
        out = (scale if cells is None else scale[cells]).reshape(-1, 1, 1) * self.ke
        if self.conv_cells is not None:
            cc = self.conv_cells.reshape(-1, *self.ke.shape)
            out = out + (cc if cells is None else cc[cells])
        return out

    def abs_apply(self, u: torch.Tensor) -> torch.Tensor:
        """sum_e |K_e| u_e (entrywise absolute element matrices), u (B, d, N...)."""
        if self.Ke is not None:
            return _cell_apply(self.Ke.abs(), u, self.n)
        if self.conv_cells is not None:
            return _cell_apply(self.cell_matrices().abs(), u, self.n)
        fe = self.ke.abs() @ _gather(u, self.n) * (self.E * self.h).reshape(1, 1, -1)
        return _scatter(fe, self.n)


def _coarsen(fine: _Level, W: torch.Tensor) -> _Level:
    """Galerkin coarse grid: Kc = sum over sub-cells s of Q_s^T K_s Q_s (see module docstring)."""
    n, dofs = fine.n, fine.dofs
    nc = tuple((k + 1) // 2 for k in n)
    C = nc[0] * nc[1] * nc[2]
    dev = fine.free.device
    free = torch.zeros(*(2 * k + 1 for k in nc), dtype=torch.bool, device=dev)
    N = fine.nodes
    free[: N[0], : N[1], : N[2]] = fine.free  # padding nodes stay fixed
    pairs = 8 * dofs * dofs  # rows (a, x, y): local node a, dof pair (x, y)
    if fine.Ke is None and fine.conv_cells is None:  # finest grid: E h ke, one shared ke
        scale = torch.zeros(*(2 * k for k in nc), dtype=_HI, device=dev)
        scale[: n[0], : n[1], : n[2]] = fine.E * fine.h
        shared = fine.ke.reshape(8, dofs, 8, dofs).permute(0, 1, 3, 2).reshape(pairs, 8)
    else:
        Ke_src = fine.Ke if fine.Ke is not None else fine.cell_matrices()
        cells = torch.zeros(*(2 * k for k in nc), 8, dofs, 8, dofs, dtype=_HI, device=dev)
        cells[: n[0], : n[1], : n[2]] = Ke_src.reshape(*n, 8, dofs, 8, dofs)
    Kc = torch.zeros(C, 8, pairs, dtype=_HI, device=dev)
    for s, (sx, sy, sz) in enumerate(LOCAL_OFFSETS):
        m = torch.stack(
            [
                free[
                    sx + ax : sx + ax + 2 * nc[0] : 2,
                    sy + ay : sy + ay + 2 * nc[1] : 2,
                    sz + az : sz + az + 2 * nc[2] : 2,
                ].reshape(-1)
                for ax, ay, az in LOCAL_OFFSETS
            ],
            dim=1,
        )  # (C, 8) free flags of the sub-cell's nodes
        Q = m.to(_HI)[:, :, None] * W[s]  # (C, 8 fine a, 8 coarse j)
        if fine.Ke is None and fine.conv_cells is None:
            T = (shared @ Q) * scale[sx::2, sy::2, sz::2].reshape(C, 1, 1)
        else:
            Ks = cells[sx::2, sy::2, sz::2].reshape(C, 8, dofs, 8, dofs).permute(0, 1, 2, 4, 3)
            T = torch.bmm(Ks.reshape(C, pairs, 8), Q)  # (C, a x y, j)
        Kc += torch.bmm(Q.transpose(1, 2), T.reshape(C, 8, pairs))  # (C, i, x y j)
    Kc = Kc.reshape(C, 8, dofs, dofs, 8).permute(0, 1, 2, 4, 3).reshape(C, 8 * dofs, 8 * dofs)
    coarse = _Level(n=nc, free=torch.ones(_shape(nc), dtype=torch.bool, device=dev), Ke=Kc)
    d = _assembled_diag(coarse)
    coarse.free = (d > _TINY * d.max()).all(dim=0) if d.numel() else coarse.free
    return coarse


def _assembled_diag(level: _Level) -> torch.Tensor:
    """(d, N...) diagonal of the assembled operator (unmasked)."""
    if level.Ke is None:
        no_fixed = torch.zeros_like(level.free)
        return diag_K(level.E, level.ke, level.h, no_fixed, conv=level.conv)
    dk = torch.diagonal(level.Ke, dim1=1, dim2=2).T.unsqueeze(0)  # (1, 8 d, cells)
    return _scatter(dk, level.n)[0]


def _level_data(level: _Level, dtype: torch.dtype) -> dict[str, torch.Tensor]:
    d = {"free": level.free.to(dtype)}
    if level.smooth is not None:
        d["smooth"] = level.smooth.to(dtype)
    if level.Ke is None:  # the finest grid's `apply_K_prepared` arguments, converted once
        d["Eh"], d["ke"] = level.E.to(dtype) * level.h, level.ke.to(dtype)
        d["fixed"] = ~level.free
        d["conv"] = (
            None if level.conv is None else level.conv.to(device=d["Eh"].device, dtype=dtype)
        )
    else:
        d["Ke"] = level.Ke.to(dtype)
    return d


def _level_apply(level: _Level, u: torch.Tensor, d: dict[str, torch.Tensor]) -> torch.Tensor:
    """A u on the free dofs of `level` for u that is 0 on its fixed dofs; 0 on fixed dofs."""
    if level.Ke is None:
        return apply_K_prepared(u, d["Eh"], d["ke"], d["free"], d["fixed"], conv=d["conv"])
    return _cell_apply(d["Ke"], u * d["free"], level.n) * d["free"]


def _smoother(level: _Level) -> torch.Tensor:
    """omega / diag on free dofs, 0 on fixed ones.

    omega = SMOOTH / lambda, with lambda a power-iteration estimate of rho(D^-1 A), capped at
    GERSHGORIN_CAP / g, g a Gershgorin bound on rho(D^-1 A) from the element matrices. The cap
    is what guarantees omega * rho < 2 (so the V-cycle stays definite) even if the estimate is
    low; the estimate is what keeps coarse grids smoothed: there a few rows near fixed or void
    dofs inflate g (on a 66x66x14 grid omega = 1 / g gives omega * rho = 0.63, 0.34, 0.09 on
    levels 0-2).
    """
    free = level.free.to(_HI).expand(1, level.dofs, *level.nodes)
    row_abs = level.abs_apply(free)[0] * free[0]  # >= sum_j |A_ij| over free j
    d = _assembled_diag(level) * free[0]
    inv_d = torch.where(d > 0, 1.0 / torch.where(d > 0, d, 1.0), 0.0)
    if not bool((inv_d > 0).any()):
        return inv_d
    g = float((row_abs * inv_d).max())
    data = _level_data(level, _HI)
    gen = torch.Generator(device=d.device).manual_seed(0)
    x = torch.randn(free.shape, generator=gen, dtype=_HI, device=d.device) * free
    lam = 0.0
    for _ in range(POWER_ITERS):
        y = inv_d * _level_apply(level, x, data)
        lam = float(y.norm() / x.norm())
        x = y / y.norm()
    omega = min(SMOOTH / lam, GERSHGORIN_CAP / g)
    return omega * inv_d


class _DenseSolve:
    """Exact solve on the free dofs of the coarsest grid (float64 Cholesky, eigh if singular)."""

    def __init__(self, level: _Level):
        # Assembled over the free dofs only (n_free^2 float64, at most MAX_DENSE_DOFS^2 = 288 MB),
        # from the cells that touch a free node.
        N, dev, d = level.nodes, level.free.device, level.dofs
        nn = N[0] * N[1] * N[2]
        self.idx = level.free.reshape(-1).repeat(d).nonzero().squeeze(1)
        self.L = self.pinv = None
        if self.idx.numel() == 0:  # every dof fixed: the solve is the zero map
            return
        node = torch.arange(nn, device=dev).reshape(1, 1, *N)
        corner = _gather(node, level.n)[0]  # (8, cells): node of each corner
        dof = (corner.T[:, :, None] + nn * torch.arange(d, device=dev)).reshape(-1, 8 * d)
        pos = torch.full((d * nn,), -1, dtype=torch.long, device=dev)
        pos[self.idx] = torch.arange(self.idx.numel(), device=dev)
        loc = pos[dof]  # (cells, 8 d) index among free dofs, -1 if fixed
        keep = (loc >= 0).any(dim=1)
        loc, Ke = loc[keep], level.cell_matrices(keep)
        pair = (loc[:, :, None] >= 0) & (loc[:, None, :] >= 0)
        rows = loc[:, :, None].expand(-1, 8 * d, 8 * d)[pair]
        cols = loc[:, None, :].expand(-1, 8 * d, 8 * d)[pair]
        A = torch.zeros(self.idx.numel(), self.idx.numel(), dtype=_HI, device=dev)
        A.index_put_((rows, cols), Ke[pair], accumulate=True)
        self.L, info = torch.linalg.cholesky_ex(A)
        pivots = torch.diagonal(self.L) if int(info) == 0 else None
        nearly_singular = pivots is not None and bool(
            (pivots.min() / pivots.max()) ** 2 < _SINGULAR_PIVOT
        )
        # Dependent interpolation columns make A_c singular; rounding may leave it barely
        # positive, and its inverse would then add a huge spurious mode to B. Use the PSD
        # pseudo-inverse in both cases.
        if int(info) != 0 or nearly_singular:
            w, V = torch.linalg.eigh(A)
            keep = w > _TINY * w.max()
            self.pinv = (V[:, keep] / w[keep]) @ V[:, keep].T

    def __call__(self, r: torch.Tensor) -> torch.Tensor:
        flat = r.reshape(r.shape[0], -1).to(_HI)
        out = torch.zeros_like(flat)
        if self.idx.numel():
            rhs = flat[:, self.idx].T
            if self.pinv is not None:
                sol = self.pinv @ rhs
            else:
                sol = torch.cholesky_solve(rhs, self.L)
            out[:, self.idx] = sol.T
        return out.reshape(r.shape).to(r.dtype)


class Multigrid:
    """V-cycle preconditioner z = B r; identity on fixed dofs, SPD on the free ones."""

    def __init__(self, levels: list[_Level]):
        self.levels = levels
        self.coarse = _DenseSolve(levels[-1])
        self._cache: dict[torch.dtype, list[dict[str, torch.Tensor]]] = {}
        # Fine apply_K units per right-hand side and V-cycle (see the module docstring).
        cells = [lv.n[0] * lv.n[1] * lv.n[2] for lv in levels]
        n = self.coarse.idx.numel()
        self.cost = sum(2 * SWEEPS * c / cells[0] for c in cells[:-1])
        cell_flops = 2 * (8 * levels[0].dofs) ** 2  # one 8d x 8d product: 1152 for elasticity
        self.cost += 2 * n**2 / (cell_flops * cells[0])

    def _data(self, dtype: torch.dtype) -> list[dict[str, torch.Tensor]]:
        if dtype not in self._cache:
            self._cache[dtype] = [_level_data(lv, dtype) for lv in self.levels]
        return self._cache[dtype]

    def _A(self, i: int, u: torch.Tensor, d: dict[str, torch.Tensor]) -> torch.Tensor:
        return _level_apply(self.levels[i], u, d)

    def _vcycle(self, i: int, r: torch.Tensor, data: list[dict[str, torch.Tensor]]) -> torch.Tensor:
        if i == len(self.levels) - 1:
            return self.coarse(r) * data[i]["free"]
        d, S = data[i], data[i]["smooth"]
        z = S * r
        for _ in range(SWEEPS - 1):
            z = z + S * (r - self._A(i, z, d))
        rc = _restrict(r - self._A(i, z, d), self.levels[i + 1].nodes) * data[i + 1]["free"]
        zc = self._vcycle(i + 1, rc, data)
        z = z + _prolong(zc, self.levels[i].nodes) * d["free"]
        for _ in range(SWEEPS):
            z = z + S * (r - self._A(i, z, d))
        return z

    def __call__(self, r: torch.Tensor) -> torch.Tensor:
        batched = r.ndim == 5
        rb = r if batched else r.unsqueeze(0)
        data = self._data(rb.dtype)
        z = self._vcycle(0, rb * data[0]["free"], data)
        z = torch.where(self.levels[0].free, z, rb)
        return z if batched else z[0]


@torch.no_grad()
def build_mg(
    E: torch.Tensor,
    fixed: torch.Tensor,
    ke: torch.Tensor,
    h: float,
    active: torch.Tensor | None,
    levels: int | None = None,
    conv=None,
) -> Multigrid:
    """Geometric multigrid preconditioner for K(E) (see the module docstring).

    `fixed` and `active` are those of `trabec.fem.solve.solve`; the nodes actually fixed come
    from the same `trabec.fem.operator.solver_fixed_nodes`. `levels` counts grids including the
    finest one (1 = a dense direct solve of the whole system); None coarsens until the coarsest
    grid has at most `COARSE_DOFS` free dofs or cannot shrink. The coarsest grid is factorised
    as a dense matrix over its free dofs, so a `levels` that leaves more than `MAX_DENSE_DOFS`
    free dofs there (288 MB, seconds to factorise) raises ValueError before that matrix is formed.
    The hierarchy lives on E's device (ke, `fixed` and `active` are moved there) and carries no
    autograd graph.
    """
    if levels is not None and levels < 1:
        raise ValueError(f"levels must be >= 1, got {levels}")
    E64, ke64 = E.to(_HI), ke.to(dtype=_HI, device=E.device)
    conv64 = None if conv is None else conv.to(device=E.device, dtype=_HI)
    conv_cells = None
    if conv64 is not None:
        from trabec.physics.convection import convection_cell_matrices

        conv_cells = convection_cell_matrices(conv64, active)
    fixed, _ = solver_fixed_nodes(E64, ke64, h, fixed, active, conv=conv64)
    n = tuple(E.shape)
    hierarchy = [
        _Level(n=n, free=~fixed, Ke=None, E=E64, ke=ke64, h=h, conv=conv64, conv_cells=conv_cells)
    ]
    W = _sub_weights(E.device)
    while True:
        top = hierarchy[-1]
        free_dofs = top.dofs * int(top.free.sum())
        if levels is not None and len(hierarchy) == levels:
            break
        if levels is None and free_dofs <= COARSE_DOFS:
            break
        if top.n == (1, 1, 1):
            break
        hierarchy.append(_coarsen(top, W))
    free_dofs = hierarchy[-1].dofs * int(hierarchy[-1].free.sum())
    if free_dofs > MAX_DENSE_DOFS:
        raise ValueError(
            f"coarsest multigrid grid {hierarchy[-1].n} has {free_dofs} free dofs, more than "
            f"MAX_DENSE_DOFS={MAX_DENSE_DOFS}; allow more levels"
        )
    for lv in hierarchy[:-1]:
        lv.smooth = _smoother(lv)
    return Multigrid(hierarchy)


class MultigridBuildError(RuntimeError):
    """`solve` could not build the multigrid hierarchy; `jacobi_fallback` then uses Jacobi."""


def jacobi_fallback(solve_fn: Callable[..., SolveResult]) -> Callable[..., SolveResult]:
    """Wrap `solve` so precond="mg" falls back to Jacobi on the right-hand sides it cannot do.

    Multigrid gets `mg_max_iter` iterations (keyword-only; default a quarter of `max_iter`, at
    least 1). Right-hand sides whose true residual has not reached `tol` by then are solved again
    with Jacobi, warm-started from the multigrid result, for what multigrid left of `max_iter`
    (`max_iter` minus the most multigrid iterations any of them took), so `iters` never exceeds
    `max_iter`. `solve` returns its best checked iterate, whose residual never exceeds that of its
    start (the caller's `x0`, or zero), so the caller's `x0` reaches the Jacobi run through it and
    the fallback never starts from something worse; a non-finite iterate (only possible from a
    non-finite `x0`) is replaced by zero. If building the hierarchy fails (`MultigridBuildError`:
    out of memory, a failed factorisation), every right-hand side is solved by Jacobi with the full
    `max_iter`. Either way the result reports preconditioner "jacobi-fallback", `fell_back` per
    right-hand side and `fallback_reason`; `iters`, `true_res_evals` and `work` of re-solved
    right-hand sides are the SUMS of both attempts (the wasted multigrid work stays in the cost),
    `iters_mg` and `iters_jacobi` split `iters`, and u / rel_res / stop_reason are the Jacobi run's.
    """

    defaults = inspect.signature(solve_fn).parameters

    @functools.wraps(solve_fn)
    def solve(E, F, fixed, ke, h, **kw):
        mg_max_iter = kw.pop("mg_max_iter", None)
        if kw.get("precond", defaults["precond"].default) != "mg":
            return solve_fn(E, F, fixed, ke, h, **kw)
        max_iter = kw.pop("max_iter", defaults["max_iter"].default)
        if mg_max_iter is None:
            mg_max_iter = min(max_iter, max(1, max_iter // 4))
        elif not 1 <= mg_max_iter <= max_iter:
            raise ValueError(f"mg_max_iter must be in [1, max_iter={max_iter}], got {mg_max_iter}")
        tol = kw.get("tol", defaults["tol"].default)
        x0 = kw.pop("x0", None)
        try:
            first = solve_fn(E, F, fixed, ke, h, max_iter=mg_max_iter, x0=x0, **kw)
        except MultigridBuildError as err:
            kw["precond"] = "jacobi"
            again = solve_fn(E, F, fixed, ke, h, max_iter=max_iter, x0=x0, **kw)
            return replace(
                again,
                preconditioner="jacobi-fallback",
                precond="mg",
                fell_back=torch.ones_like(again.fell_back),
                fallback_reason=f"multigrid build failed: {err}",
            )
        redo = (~(first.rel_res <= tol)).nonzero().squeeze(1)
        if redo.numel() == 0:
            return first
        why = sorted({first.stop_reason[i] for i in redo.tolist()})
        above = (
            f"{redo.numel()} of {F.shape[0]} right-hand side(s) above tol after "
            f"{mg_max_iter} multigrid iteration(s) (stopped by: {', '.join(why)})"
        )
        budget = max_iter - int(first.iters[redo].max())
        if budget <= 0:  # multigrid used all of max_iter: no fallback, but say why
            return replace(first, fallback_reason=f"{above}; no iterations left for Jacobi")
        start = first.u[redo]
        start[~torch.isfinite(start).flatten(1).all(dim=1)] = 0.0
        kw["precond"] = "jacobi"
        again = solve_fn(E, F[redo], fixed, ke, h, max_iter=budget, x0=start, **kw)
        u, rel = first.u.clone(), first.rel_res.clone()
        iters, evals, work = first.iters.clone(), first.true_res_evals.clone(), first.work.clone()
        iters_jacobi, fell_back = first.iters_jacobi.clone(), first.fell_back.clone()
        stagnant = first.stagnant_restarts.clone()
        u[redo] = again.u
        rel[redo] = again.rel_res
        iters[redo] += again.iters
        evals[redo] += again.true_res_evals
        work[redo] += again.work
        iters_jacobi[redo] += again.iters_jacobi
        stagnant[redo] += again.stagnant_restarts
        fell_back[redo] = True
        reasons = list(first.stop_reason)
        for k, i in enumerate(redo.tolist()):
            reasons[i] = again.stop_reason[k]
        return replace(
            first,
            u=u,
            rel_res=rel,
            iters=iters,
            true_res_evals=evals,
            work=work,
            iters_jacobi=iters_jacobi,
            fell_back=fell_back,
            stagnant_restarts=stagnant,
            stop_reason=tuple(reasons),
            converged=bool((rel <= tol).all()),
            preconditioner="jacobi-fallback",
            fallback_reason=above,
        )

    return solve
