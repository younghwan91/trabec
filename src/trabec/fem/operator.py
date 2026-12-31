"""Matrix-free stiffness operator on a voxel grid, for any number of dofs per node.

Nodal fields have shape (..., d, nx+1, ny+1, nz+1) with d dofs per node (3 for elasticity, 1 for
heat conduction); element fields (nx, ny, nz). The element matrix ke is (8 d, 8 d) with local dof
d * a + c, and K_e = E_e * h * ke for the per-cell coefficient E (a modulus or a conductivity);
d is read from the field and must match ke. Element and dof ordering are documented in
`trabec.fem.element`. "Stiffness", "displacement" and "load" below stand for the operator, the
state field and the right-hand side of either physics.
"""

from __future__ import annotations

import torch

from trabec.fem.element import LOCAL_OFFSETS


def dofs_per_node(ke: torch.Tensor) -> int:
    """d for an element matrix ke of shape (8 d, 8 d); ValueError for any other shape."""
    if ke.ndim != 2 or ke.shape[0] != ke.shape[1] or ke.shape[0] % 8 or ke.shape[0] == 0:
        raise ValueError(f"ke must be (8 d, 8 d) for d dofs per node, got {tuple(ke.shape)}")
    return ke.shape[0] // 8


def _grid(E: torch.Tensor) -> tuple[int, int, int]:
    nx, ny, nz = E.shape
    return nx, ny, nz


def _corner(x: torch.Tensor, off: tuple[int, int, int], n: tuple[int, int, int]) -> torch.Tensor:
    ix, iy, iz = off
    return x[..., ix : ix + n[0], iy : iy + n[1], iz : iz + n[2]]


def _element_disp(u: torch.Tensor, n: tuple[int, int, int]) -> torch.Tensor:
    """Element displacements (..., 8, d, nx, ny, nz), relative to the element's first node.

    Subtracting node 0 makes rigid translations exactly zero, which matters in float32 when the
    coordinates (and so the displacements of a rotation) are large.
    """
    corners = [_corner(u, off, n) for off in LOCAL_OFFSETS]
    base = corners[0]
    if torch.is_grad_enabled() and u.requires_grad:  # out= does not record autograd
        return torch.stack([c - base for c in corners], dim=-5)
    out = u.new_empty(*u.shape[:-4], 8, u.shape[-4], *n)  # the same differences, no stack copy
    for a, c in enumerate(corners):
        torch.sub(c, base, out=out[..., a, :, :, :, :])
    return out


def apply_K(
    u: torch.Tensor,
    E: torch.Tensor,
    ke: torch.Tensor,
    h: float,
    fixed: torch.Tensor,
    conv=None,
) -> torch.Tensor:
    """K u for u (..., d, nx+1, ny+1, nz+1) and E (nx, ny, nz); ke is (8 d, 8 d).

    `fixed` is a boolean node array (nx+1, ny+1, nz+1); a fixed node has all its dofs fixed. The
    output equals the input on fixed dofs, and fixed dofs do not couple into free ones, so the
    operator is symmetric positive definite on the full vector. E, ke and fixed are moved to u's
    device (and E, ke to its dtype). Optional `conv` adds surface convection (`FaceConvection`).
    """
    fixed = fixed.to(u.device)
    Eh = (E.to(u.device) * h).to(u.dtype)
    ke = ke.to(dtype=u.dtype, device=u.device)
    if conv is not None:
        conv = conv.to(device=u.device, dtype=u.dtype)
    return apply_K_prepared(u, Eh, ke, (~fixed).to(u.dtype), fixed, conv=conv)


def apply_K_prepared(
    u: torch.Tensor,
    Eh: torch.Tensor,
    ke: torch.Tensor,
    free: torch.Tensor,
    fixed: torch.Tensor,
    conv=None,
) -> torch.Tensor:
    """`apply_K` with its per-call conversions done once by the caller (the solver's hot loop).

    Eh = E * h and ke in u's dtype, free = (~fixed) in u's dtype, all on u's device.
    """
    n = _grid(Eh)
    nc = n[0] * n[1] * n[2]
    d = u.shape[-4]
    uf = u * free
    ue = _element_disp(uf, n)  # (..., 8, d, nx, ny, nz)
    ue = ue.reshape(*ue.shape[:-5], 8 * d, nc)  # dof = d * a + c
    fe = torch.matmul(ke, ue)  # (..., 8 d, nc), avoids movedim copies
    grad = torch.is_grad_enabled() and (u.requires_grad or Eh.requires_grad or ke.requires_grad)
    if grad:
        fe = fe * Eh.reshape(1, nc)
    else:
        fe.mul_(Eh.reshape(1, nc))
    fe = fe.reshape(*fe.shape[:-2], 8, d, *n)
    f = torch.zeros_like(u)
    for a, (ix, iy, iz) in enumerate(LOCAL_OFFSETS):
        if grad:
            f[..., ix : ix + n[0], iy : iy + n[1], iz : iz + n[2]] = (
                f[..., ix : ix + n[0], iy : iy + n[1], iz : iz + n[2]] + fe[..., a, :, :, :, :]
            )
        else:
            f[..., ix : ix + n[0], iy : iy + n[1], iz : iz + n[2]].add_(fe[..., a, :, :, :, :])
    if conv is not None:
        from trabec.physics.convection import apply_convection

        f = f + apply_convection(uf, conv)
    return torch.where(fixed, u, f)  # f on fixed dofs is discarded, so it needs no masking


def cross_energy(u: torch.Tensor, v: torch.Tensor, ke: torch.Tensor, h: float) -> torch.Tensor:
    """Per-element h * u_e^T ke v_e (unit coefficient) for nodal fields (d, nx+1, ny+1, nz+1).

    ke is moved to u's device and dtype.
    """
    if u.ndim != 4 or v.shape != u.shape:
        raise ValueError(
            f"cross_energy takes unbatched (d, nx+1, ny+1, nz+1) fields, got {tuple(u.shape)}"
        )
    n = tuple(s - 1 for s in u.shape[-3:])
    ue = _element_disp(u, n).reshape(8 * u.shape[0], *n)
    ve = _element_disp(v, n).reshape(8 * u.shape[0], *n)
    ke = ke.to(dtype=u.dtype, device=u.device)
    return h * torch.einsum("p...,pq,q...->...", ue, ke, ve)


def diag_K(
    E: torch.Tensor, ke: torch.Tensor, h: float, fixed: torch.Tensor, conv=None
) -> torch.Tensor:
    """Diagonal of K as a nodal field (d, nx+1, ny+1, nz+1), d = ke rows / 8; 1 on fixed dofs
    (for Jacobi).

    ke and fixed are moved to E's device (ke to its dtype). Optional `conv` adds the surface
    convection diagonal (`FaceConvection`).
    """
    n = _grid(E)
    dofs = dofs_per_node(ke)
    fixed = fixed.to(E.device)
    dk = torch.diagonal(ke).to(dtype=E.dtype, device=E.device).reshape(8, dofs)
    d = torch.zeros(dofs, n[0] + 1, n[1] + 1, n[2] + 1, dtype=E.dtype, device=E.device)
    for a, (ix, iy, iz) in enumerate(LOCAL_OFFSETS):
        d[:, ix : ix + n[0], iy : iy + n[1], iz : iz + n[2]] += dk[a].view(dofs, 1, 1, 1) * E * h
    if conv is not None:
        from trabec.physics.convection import diag_convection

        d = d + diag_convection(conv.to(device=E.device, dtype=E.dtype))
    return torch.where(fixed, torch.ones_like(d), d)


def touched_nodes(active: torch.Tensor) -> torch.Tensor:
    """Nodes touched by at least one active cell (same rule as `trabec.problem.loads.nodes_of`)."""
    nx, ny, nz = active.shape
    out = torch.zeros(nx + 1, ny + 1, nz + 1, dtype=torch.bool, device=active.device)
    for ix, iy, iz in LOCAL_OFFSETS:
        out[ix : ix + nx, iy : iy + ny, iz : iz + nz] |= active
    return out


def solver_fixed_nodes(
    E: torch.Tensor,
    ke: torch.Tensor,
    h: float,
    fixed: torch.Tensor,
    active: torch.Tensor | None = None,
    conv=None,
) -> tuple[torch.Tensor, torch.Tensor]:
    """The node set the solvers fix, so K stays definite: (all fixed nodes, the added ones).

    All fixed nodes are the caller's `fixed`, nodes touched by no `active` cell, and nodes whose
    stiffness diagonal is not positive (only E <= 0 cells around them). The second mask is the
    nodes in that set that the caller did not fix (inactive-only or stiffless): a load there
    would be dropped, so `solve` refuses it. A load on a caller-fixed node is not lost: u is 0
    there, and the load goes into the support reaction. `solve`, the multigrid preconditioner and
    `tools/calculix_check.py` all use this, so they can never fix different nodes.

    With `active` given, E must be 0 on every inactive cell (ValueError otherwise): an inactive
    cell with E > 0 between a free node and a node fixed here would be a spring to ground, a
    support the caller never asked for. A caller that wants
    soft void cells to carry load passes `active=None`.
    """
    caller = fixed.to(E.device)
    fixed = caller
    if active is not None:
        active = active.to(E.device)
        stray = (E > 0) & ~active
        if bool(stray.any()):
            raise ValueError(
                f"coefficient (E or k) > 0 on {int(stray.sum())} cell(s) outside `active`: the "
                "solver fixes the nodes only inactive cells touch, so these cells would ground "
                "the body; give inactive cells 0 (e.g. `Physics.coefficient(rho, active)`) or "
                "pass active=None"
            )
        fixed = fixed | ~touched_nodes(active)
    fixed = fixed | (diag_K(E, ke, h, fixed, conv=conv) <= 0).any(dim=0)
    return fixed, fixed & ~caller


def refuse_dropped_loads(F: torch.Tensor, added: torch.Tensor) -> None:
    """Raise if F (R, d, N...) loads a node of `added` (see `solver_fixed_nodes`): it is lost.

    `solve` and `tools/calculix_check.py` both call this, so they refuse the same inputs.
    """
    if not bool(added.any()):
        return
    counts = (F[..., added] != 0).any(dim=1).sum(dim=1).tolist()  # (R,) loaded such nodes
    rows = "; ".join(f"row {i}: {c} node(s)" for i, c in enumerate(counts) if c)
    if rows:
        raise ValueError(
            f"F loads nodes that the solver must fix ({rows}): no active cell touches them, or "
            "only E <= 0 cells touch them; the load would be dropped"
        )
