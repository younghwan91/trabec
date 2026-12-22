"""8-node trilinear hexahedron (unit coefficient, unit edge, full 2x2x2 Gauss integration).

Two element matrices share the grid: `hex8_ke` for linear elasticity (3 dofs per node) and
`hex8_conduction_ke` for steady heat conduction (1 dof per node, the temperature). The operator,
the solver and the multigrid read the dofs per node d from the matrix size 8 d.

Conventions (later code such as multigrid and the CalculiX export relies on them):

* Node (i, j, k) of the grid sits at position (i*h, j*h, k*h). Element (i, j, k) owns the 8 nodes
  (i..i+1, j..j+1, k..k+1).
* Local node a = ix + 2*iy + 4*iz with corner offsets (ix, iy, iz) in {0, 1}^3, so x runs fastest:
  a = 0 (0,0,0), 1 (1,0,0), 2 (0,1,0), 3 (1,1,0), 4 (0,0,1), 5 (1,0,1), 6 (0,1,1), 7 (1,1,1).
  `LOCAL_OFFSETS[a]` gives (ix, iy, iz).
* Local dof of `ke`: 3*a + c, with c = 0, 1, 2 for the x, y, z displacement of local node a.
* `ke` is for E = 1 and edge length 1. For modulus E and edge h the element stiffness is
  E * h * ke (stiffness scales as E * h^3 / h^2).
* The conduction matrix has local dof a (one per node) and is for conductivity k = 1 and edge 1;
  for k and h the element conductance is k * h * ke, the same scaling.
* The thermo-elastic coupling `hex8_thermal_coupling` (24, 8) maps nodal temperature changes to
  the element's consistent thermal-strain forces for E alpha = 1 and edge 1; for a thermal stress
  coefficient beta = E alpha and edge h the forces are beta * h^2 * C @ dT_e (B scales as 1 / h,
  the volume as h^3).
"""

from __future__ import annotations

import itertools

import torch

LOCAL_OFFSETS: tuple[tuple[int, int, int], ...] = tuple(
    (ix, iy, iz) for iz, iy, ix in itertools.product((0, 1), repeat=3)
)


def _shape_gradients(xi: torch.Tensor) -> torch.Tensor:
    """(8, 3) gradients dN_a/dx on the unit cube at natural point xi (3,), float64."""
    signs = torch.tensor(LOCAL_OFFSETS, dtype=torch.float64) * 2 - 1  # natural corner coords
    # dN_a/dxi_m = s_am / 8 * prod_{n != m} (1 + s_an xi_n)
    f = 1 + signs * xi
    dN = torch.stack(
        [signs[:, m] / 8 * f[:, (m + 1) % 3] * f[:, (m + 2) % 3] for m in range(3)], dim=1
    )
    return dN * 2.0  # x = (xi + 1) / 2 on the unit cube, so d/dx = 2 d/dxi; detJ = 1/8, w = 1


def _shape_values(xi: torch.Tensor) -> torch.Tensor:
    """(8,) shape functions N_a on the unit cube at natural point xi (3,), float64."""
    signs = torch.tensor(LOCAL_OFFSETS, dtype=torch.float64) * 2 - 1
    return (1 + signs * xi).prod(dim=1) / 8


def _strain_matrix(dN: torch.Tensor) -> torch.Tensor:
    """(6, 24) B for shape gradients dN (8, 3): rows xx, yy, zz and engineering xy, yz, xz."""
    B = torch.zeros(6, 24, dtype=dN.dtype)
    for a in range(8):
        gx, gy, gz = dN[a]
        B[0, 3 * a] = gx
        B[1, 3 * a + 1] = gy
        B[2, 3 * a + 2] = gz
        B[3, 3 * a], B[3, 3 * a + 1] = gy, gx
        B[4, 3 * a + 1], B[4, 3 * a + 2] = gz, gy
        B[5, 3 * a], B[5, 3 * a + 2] = gz, gx
    return B


def unit_elasticity_matrix(nu: float) -> torch.Tensor:
    """(6, 6) isotropic elasticity matrix for E = 1, engineering shear strains."""
    lam = nu / ((1 + nu) * (1 - 2 * nu))
    mu = 1.0 / (2 * (1 + nu))
    D = torch.zeros(6, 6, dtype=torch.float64)
    D[:3, :3] = lam
    D[range(3), range(3)] += 2 * mu
    D[range(3, 6), range(3, 6)] = mu
    return D


def hex8_thermal_coupling(nu: float, dtype=torch.float64) -> torch.Tensor:
    """C (24, 8) = int B^T D m N^T over the unit cube, m = (1, 1, 1, 0, 0, 0), for E alpha = 1.

    The element force of a nodal temperature change dT_e (8,) is beta h^2 C dT_e with the
    temperature interpolated trilinearly (consistent load). 2x2x2 Gauss is exact (the integrand
    is at most quadratic per axis). A uniform dT gives C @ 1 = int B^T D m: each node gets
    +-1 / (4 (1 - 2 nu)) per axis, outward.
    """
    g = 1.0 / 3.0**0.5
    Dm = unit_elasticity_matrix(nu) @ torch.tensor([1.0, 1, 1, 0, 0, 0], dtype=torch.float64)
    C = torch.zeros(24, 8, dtype=torch.float64)
    for gp in itertools.product((-g, g), repeat=3):
        xi = torch.tensor(gp, dtype=torch.float64)
        B = _strain_matrix(_shape_gradients(xi))
        C += torch.outer(B.T @ Dm, _shape_values(xi)) / 8.0
    return C.to(dtype)


def hex8_centre_strain(dtype=torch.float64) -> torch.Tensor:
    """B (6, 24) at the unit cube's centre: the centre strain for unit edge (divide by h)."""
    return _strain_matrix(_shape_gradients(torch.zeros(3, dtype=torch.float64))).to(dtype)


def hex8_conduction_ke(dtype=torch.float64) -> torch.Tensor:
    """Element conductance (8, 8) for unit conductivity and unit edge: int grad N_a . grad N_b.

    2x2x2 Gauss is exact here (the integrand is at most quadratic per axis). Built in float64,
    then cast. Rows sum to 0 (a uniform temperature carries no flux).
    """
    g = 1.0 / 3.0**0.5
    ke = torch.zeros(8, 8, dtype=torch.float64)
    for gp in itertools.product((-g, g), repeat=3):
        dN = _shape_gradients(torch.tensor(gp, dtype=torch.float64))
        ke += dN @ dN.T / 8.0
    return ke.to(dtype)


def hex8_ke(nu: float, dtype=torch.float64) -> torch.Tensor:
    """Element stiffness (24, 24) for unit modulus and unit edge. Built in float64, then cast."""
    D = unit_elasticity_matrix(nu)
    g = 1.0 / 3.0**0.5
    ke = torch.zeros(24, 24, dtype=torch.float64)
    for gp in itertools.product((-g, g), repeat=3):
        B = _strain_matrix(_shape_gradients(torch.tensor(gp, dtype=torch.float64)))
        ke += B.T @ D @ B / 8.0
    return ke.to(dtype)
