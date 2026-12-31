"""Design-dependent surface convection (Robin BC) for steady heat conduction on a voxel grid.

On each face between two neighbouring cells (a, b) of density rho_a, rho_b, the exposed solid-to-
void interface indicator is the smooth quadratic form

    chi_f(rho) = (rho_a - rho_b)^2

which is exact at 0/1 designs (1 on solid-void faces, 0 on solid-solid and void-void faces), C^inf
smooth, and always nonnegative so the resulting surface operator K_conv is symmetric positive
semi-definite. Exterior domain faces are insulated by default (`exterior=False`) so the domain box
wall does not bias solid material toward forming a hollow shell; with `exterior=True`, exterior
faces contribute `chi_f = rho_a^2`.

Each active face carries the consistent bilinear quad4 surface integral

    M_f = (h^2 / 36) * [[4, 2, 2, 1], [2, 4, 1, 2], [2, 1, 4, 2], [1, 2, 2, 4]]

multiplied by `h_conv * chi_f`, where `h_conv` is an assumed constant convection coefficient in
W / (mm^2 K) and ambient temperature is the reference T_amb = 0. This is NOT conjugate heat
transfer (no fluid flow, pressure drop, buoyancy, or channel-spacing physics).
"""

from __future__ import annotations

from dataclasses import dataclass

import torch

# Corner offsets for a unit square face normal to axis 0 (x), 1 (y), and 2 (z), ordered so that
# (0,0), (1,0), (0,1), (1,1) match the quad4 mass matrix below.
_FACE_CORNERS: tuple[tuple[tuple[int, int, int], ...], ...] = (
    ((0, 0, 0), (0, 1, 0), (0, 0, 1), (0, 1, 1)),
    ((0, 0, 0), (1, 0, 0), (0, 0, 1), (1, 0, 1)),
    ((0, 0, 0), (1, 0, 0), (0, 1, 0), (1, 1, 0)),
)

# Which cell-local node indices (0..7) belong to the low (side=0) and high (side=1) face of each
# axis, in the same quad4 corner order as `_FACE_CORNERS`.
# LOCAL_OFFSETS: 0=(0,0,0), 1=(1,0,0), 2=(0,1,0), 3=(1,1,0),
#                4=(0,0,1), 5=(1,0,1), 6=(0,1,1), 7=(1,1,1)
_LOCAL_FACE_NODES: tuple[tuple[tuple[int, ...], tuple[int, ...]], ...] = (
    ((0, 2, 4, 6), (1, 3, 5, 7)),  # x-normal: side=0, side=1
    ((0, 1, 4, 5), (2, 3, 6, 7)),  # y-normal: side=0, side=1
    ((0, 1, 2, 3), (4, 5, 6, 7)),  # z-normal: side=0, side=1
)

_QUAD4_UNIT = (
    torch.tensor(
        [
            [4.0, 2.0, 2.0, 1.0],
            [2.0, 4.0, 1.0, 2.0],
            [2.0, 1.0, 4.0, 2.0],
            [1.0, 2.0, 2.0, 4.0],
        ],
        dtype=torch.float64,
    )
    / 36.0
)


def quad4_mass(dtype: torch.dtype = torch.float64, device=None) -> torch.Tensor:
    """Exact 4x4 consistent mass matrix of a unit square face (local order 00, 10, 01, 11)."""
    return _QUAD4_UNIT.to(dtype=dtype, device=device)


@dataclass(frozen=True)
class FaceConvection:
    """Per-face convection weights `h_conv * h^2 * chi_f` on x-, y-, and z-normal voxel faces."""

    wx: torch.Tensor  # (nx+1, ny, nz)
    wy: torch.Tensor  # (nx, ny+1, nz)
    wz: torch.Tensor  # (nx, ny, nz+1)
    active: torch.Tensor | None = None  # optional (nx, ny, nz) bool mask for MG ownership

    def to(self, device, dtype: torch.dtype | None = None) -> FaceConvection:
        kw = {"device": device}
        if dtype is not None:
            kw["dtype"] = dtype
        act = None if self.active is None else self.active.to(device=device)
        return FaceConvection(self.wx.to(**kw), self.wy.to(**kw), self.wz.to(**kw), act)

    def weights(self) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        return (self.wx, self.wy, self.wz)


def face_convection(
    rho: torch.Tensor,
    h_conv: float,
    h: float,
    *,
    exterior: bool = False,
    active: torch.Tensor | None = None,
) -> FaceConvection:
    """Build `FaceConvection` weights from cell density `rho` (nx, ny, nz).

    When `active` is given, faces that touch no active cell are zeroed so the operator never
    couples into nodes the solver fixes for being untouched by any active cell.
    """
    if h_conv < 0.0:
        raise ValueError(f"h_conv must not be negative, got {h_conv}")
    nx, ny, nz = rho.shape
    s = float(h_conv) * float(h) * float(h)
    r = rho.to(torch.float64)
    if active is not None:
        act = active.to(device=r.device, dtype=torch.bool)
        r = torch.where(act, r, torch.zeros((), dtype=r.dtype, device=r.device))
    else:
        act = None

    wx = torch.zeros(nx + 1, ny, nz, dtype=r.dtype, device=r.device)
    wy = torch.zeros(nx, ny + 1, nz, dtype=r.dtype, device=r.device)
    wz = torch.zeros(nx, ny, nz + 1, dtype=r.dtype, device=r.device)
    if nx > 1:
        wx[1:nx] = s * (r[:-1] - r[1:]) ** 2
    if ny > 1:
        wy[:, 1:ny] = s * (r[:, :-1] - r[:, 1:]) ** 2
    if nz > 1:
        wz[:, :, 1:nz] = s * (r[:, :, :-1] - r[:, :, 1:]) ** 2
    if exterior:
        wx[0] = s * r[0] ** 2
        wx[nx] = s * r[-1] ** 2
        wy[:, 0] = s * r[:, 0] ** 2
        wy[:, ny] = s * r[:, -1] ** 2
        wz[:, :, 0] = s * r[:, :, 0] ** 2
        wz[:, :, nz] = s * r[:, :, -1] ** 2
    if act is not None:
        wx[1:nx] = torch.where(act[:-1] | act[1:], wx[1:nx], 0.0)
        wy[:, 1:ny] = torch.where(act[:, :-1] | act[:, 1:], wy[:, 1:ny], 0.0)
        wz[:, :, 1:nz] = torch.where(act[:, :, :-1] | act[:, :, 1:], wz[:, :, 1:nz], 0.0)
        wx[0] = torch.where(act[0], wx[0], 0.0)
        wx[nx] = torch.where(act[-1], wx[nx], 0.0)
        wy[:, 0] = torch.where(act[:, 0], wy[:, 0], 0.0)
        wy[:, ny] = torch.where(act[:, -1], wy[:, ny], 0.0)
        wz[:, :, 0] = torch.where(act[:, :, 0], wz[:, :, 0], 0.0)
        wz[:, :, nz] = torch.where(act[:, :, -1], wz[:, :, nz], 0.0)
    return FaceConvection(wx, wy, wz, act)


def _face_slice(
    n: tuple[int, int, int], axis: int, off: tuple[int, int, int]
) -> tuple[slice, slice, slice]:
    return tuple(
        slice(0, n[k] + 1) if k == axis else slice(off[k], off[k] + n[k]) for k in range(3)
    )  # type: ignore[return-value]


def apply_convection(u: torch.Tensor, conv: FaceConvection) -> torch.Tensor:
    """Apply K_conv to a scalar nodal field u (..., 1, nx+1, ny+1, nz+1) with no masking."""
    if u.shape[-4] != 1:
        raise ValueError(f"surface convection expects 1 dof per node, got {u.shape[-4]}")
    n = (conv.wx.shape[0] - 1, conv.wx.shape[1], conv.wx.shape[2])
    M4 = _QUAD4_UNIT.to(dtype=u.dtype, device=u.device)
    out = torch.zeros_like(u)
    for axis, w_raw in enumerate(conv.weights()):
        w = w_raw.to(dtype=u.dtype, device=u.device)
        slices = [_face_slice(n, axis, off) for off in _FACE_CORNERS[axis]]
        us = [u[..., 0, s[0], s[1], s[2]] for s in slices]
        for a in range(4):
            acc = torch.zeros_like(us[0])
            for b in range(4):
                acc = acc + M4[a, b] * us[b]
            sa = slices[a]
            out[..., 0, sa[0], sa[1], sa[2]] = out[..., 0, sa[0], sa[1], sa[2]] + w * acc
    return out


def diag_convection(conv: FaceConvection, dtype: torch.dtype | None = None) -> torch.Tensor:
    """(1, nx+1, ny+1, nz+1) diagonal contribution of K_conv."""
    dt = dtype or conv.wx.dtype
    dev = conv.wx.device
    n = (conv.wx.shape[0] - 1, conv.wx.shape[1], conv.wx.shape[2])
    d = torch.zeros(1, n[0] + 1, n[1] + 1, n[2] + 1, dtype=dt, device=dev)
    diag_entry = 4.0 / 36.0
    for axis, w_raw in enumerate(conv.weights()):
        w = w_raw.to(dtype=dt, device=dev) * diag_entry
        for off in _FACE_CORNERS[axis]:
            s = _face_slice(n, axis, off)
            d[0, s[0], s[1], s[2]] += w
    return d


def _face_cross_energy(
    U: torch.Tensor, V: torch.Tensor, axis: int, n: tuple[int, int, int]
) -> torch.Tensor:
    """Per-face sum_i U_{i,f}^T M4 V_{i,f} for batched (R, 1, N...) fields U and V."""
    M4 = _QUAD4_UNIT.to(dtype=U.dtype, device=U.device)
    slices = [_face_slice(n, axis, off) for off in _FACE_CORNERS[axis]]
    us = torch.stack([U[:, 0, s[0], s[1], s[2]] for s in slices], dim=0)  # (4, R, ...)
    vs = torch.stack([V[:, 0, s[0], s[1], s[2]] for s in slices], dim=0)  # (4, R, ...)
    mv = torch.einsum("ab,br...->ar...", M4, vs)
    return (us * mv).sum(dim=(0, 1))


def convection_sensitivity(
    U: torch.Tensor,
    V: torch.Tensor,
    rho: torch.Tensor,
    h_conv: float,
    h: float,
    *,
    exterior: bool = False,
    active: torch.Tensor | None = None,
) -> torch.Tensor:
    """Per-cell d(sum_i U_i^T K_conv(rho) V_i) / drho_e for (R, 1, N...) fields U and V.

    With `J = J(G)` and `V_i = sum_j (dJ/dG_ij) U_j`, the convection term in `dJ / drho_e` is
    `-convection_sensitivity(U, V, ...)`.
    """
    n = tuple(int(s) for s in rho.shape)
    nx, ny, nz = n
    s = float(h_conv) * float(h) * float(h)
    r = rho.to(device=U.device, dtype=U.dtype)
    grad = torch.zeros_like(r)
    if active is not None:
        act = active.to(device=U.device, dtype=torch.bool)
        r = torch.where(act, r, torch.zeros((), dtype=r.dtype, device=r.device))
    else:
        act = None

    for axis in range(3):
        ef = _face_cross_energy(U, V, axis, n)
        if axis == 0:
            if nx > 1:
                g = 2.0 * (r[:-1] - r[1:]) * s * ef[1:nx]
                if act is not None:
                    g = torch.where(act[:-1] | act[1:], g, 0.0)
                grad[:-1] += g
                grad[1:] -= g
            if exterior:
                grad[0] += 2.0 * r[0] * s * ef[0]
                grad[-1] += 2.0 * r[-1] * s * ef[nx]
        elif axis == 1:
            if ny > 1:
                g = 2.0 * (r[:, :-1] - r[:, 1:]) * s * ef[:, 1:ny]
                if act is not None:
                    g = torch.where(act[:, :-1] | act[:, 1:], g, 0.0)
                grad[:, :-1] += g
                grad[:, 1:] -= g
            if exterior:
                grad[:, 0] += 2.0 * r[:, 0] * s * ef[:, 0]
                grad[:, -1] += 2.0 * r[:, -1] * s * ef[:, ny]
        else:
            if nz > 1:
                g = 2.0 * (r[:, :, :-1] - r[:, :, 1:]) * s * ef[:, :, 1:nz]
                if act is not None:
                    g = torch.where(act[:, :, :-1] | act[:, :, 1:], g, 0.0)
                grad[:, :, :-1] += g
                grad[:, :, 1:] -= g
            if exterior:
                grad[:, :, 0] += 2.0 * r[:, :, 0] * s * ef[:, :, 0]
                grad[:, :, -1] += 2.0 * r[:, :, -1] * s * ef[:, :, nz]

    if act is not None:
        grad = torch.where(act, grad, 0.0)
    return grad


def convection_cell_matrices(
    conv: FaceConvection, active: torch.Tensor | None = None
) -> torch.Tensor:
    """(nx, ny, nz, 8, 8) float64 per-cell matrices whose assembly equals K_conv exactly.

    Interior faces split their weight equally between active neighbours (1.0 on the single active
    side if only one neighbour is active), so Galerkin multigrid coarsening stays exact even on
    void-removed domains where inactive cells are dropped.
    """
    wx, wy, wz = conv.wx.to(torch.float64), conv.wy.to(torch.float64), conv.wz.to(torch.float64)
    nx, ny, nz = wx.shape[0] - 1, wx.shape[1], wx.shape[2]
    dev = wx.device
    act = conv.active if active is None else active.to(device=dev, dtype=torch.bool)
    if act is None:
        act = torch.ones(nx, ny, nz, dtype=torch.bool, device=dev)
    M4 = _QUAD4_UNIT.to(device=dev, dtype=torch.float64)
    out = torch.zeros(nx, ny, nz, 8, 8, dtype=torch.float64, device=dev)

    def add_face(cell_mask: torch.Tensor, w: torch.Tensor, local_nodes: tuple[int, ...]) -> None:
        if not bool(cell_mask.any()):
            return
        idx = torch.tensor(local_nodes, device=dev)
        # Scatter w[:, :, :] * M4 into out[cell_mask][:, idx][:, :, idx]
        sub = w.unsqueeze(-1).unsqueeze(-1) * M4  # (..., 4, 4)
        for a in range(4):
            na = int(idx[a])
            for b in range(4):
                nb = int(idx[b])
                out[..., na, nb] = torch.where(
                    cell_mask, out[..., na, nb] + sub[..., a, b], out[..., na, nb]
                )

    for axis, w in enumerate((wx, wy, wz)):
        lo_nodes, hi_nodes = _LOCAL_FACE_NODES[axis]
        # Low-side exterior face (index 0) belongs to cell 0
        m_lo = torch.zeros(nx, ny, nz, dtype=torch.bool, device=dev)
        m_hi = torch.zeros(nx, ny, nz, dtype=torch.bool, device=dev)
        w_lo = torch.zeros(nx, ny, nz, dtype=torch.float64, device=dev)
        w_hi = torch.zeros(nx, ny, nz, dtype=torch.float64, device=dev)
        if axis == 0:
            m_lo[0] = act[0]
            w_lo[0] = w[0]
            m_hi[-1] = act[-1]
            w_hi[-1] = w[nx]
            if nx > 1:
                both = act[:-1] & act[1:]
                share = torch.where(both, 0.5, 1.0)
                m_hi[:-1] = act[:-1]
                w_hi[:-1] = w[1:nx] * share
                m_lo[1:] = act[1:]
                w_lo[1:] = w[1:nx] * share
        elif axis == 1:
            m_lo[:, 0] = act[:, 0]
            w_lo[:, 0] = w[:, 0]
            m_hi[:, -1] = act[:, -1]
            w_hi[:, -1] = w[:, ny]
            if ny > 1:
                both = act[:, :-1] & act[:, 1:]
                share = torch.where(both, 0.5, 1.0)
                m_hi[:, :-1] = act[:, :-1]
                w_hi[:, :-1] = w[:, 1:ny] * share
                m_lo[:, 1:] = act[:, 1:]
                w_lo[:, 1:] = w[:, 1:ny] * share
        else:
            m_lo[:, :, 0] = act[:, :, 0]
            w_lo[:, :, 0] = w[:, :, 0]
            m_hi[:, :, -1] = act[:, :, -1]
            w_hi[:, :, -1] = w[:, :, nz]
            if nz > 1:
                both = act[:, :, :-1] & act[:, :, 1:]
                share = torch.where(both, 0.5, 1.0)
                m_hi[:, :, :-1] = act[:, :, :-1]
                w_hi[:, :, :-1] = w[:, :, 1:nz] * share
                m_lo[:, :, 1:] = act[:, :, 1:]
                w_lo[:, :, 1:] = w[:, :, 1:nz] * share
        add_face(m_lo, w_lo, lo_nodes)
        add_face(m_hi, w_hi, hi_nodes)
    return out
