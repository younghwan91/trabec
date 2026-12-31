"""2D stabilized Q1-Q1 Stokes-Brinkman CFD and SUPG advection-diffusion CHT solver.

Implements the regularized Borrvall-Petersson (2003) Stokes-Brinkman model for steady laminar
incompressible flow coupled one-way into a SUPG-stabilized steady advection-diffusion thermal
equation for conjugate heat transfer (CHT) topology optimization on a uniform grid of square
cells (SI units: m, s, kg, Pa, W, K).

Design variable `gamma` in [0, 1] per cell:
    gamma = 1 -> fluid (low Darcy drag alpha_min, fluid conductivity k_f)
    gamma = 0 -> solid (high Darcy drag alpha_max, solid conductivity k_s)

Strong form:
    -mu * laplacian(u) + alpha(gamma) * u + grad(p) = 0,   -div(u) = 0
    rho_cp * (u . grad(T)) - div(k(gamma) * grad(T)) = q

Caveat: steady, laminar, constant-property Stokes-Brinkman flow (no turbulence, inertia term,
buoyancy, or boiling). For 2.5D flat-channel plates, out-of-plane friction can be included via
`alpha_min` (e.g. 12 * mu / H^2).
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass

import numpy as np
from scipy import sparse
from scipy.sparse.linalg import splu

# Local Q1 node order: 0=(0,0), 1=(1,0), 2=(0,1), 3=(1,1) -> x runs fastest.
_LOCAL_2D: tuple[tuple[int, int], ...] = ((0, 0), (1, 0), (0, 1), (1, 1))
_SIGNS = np.array([[-1.0, -1.0], [1.0, -1.0], [-1.0, 1.0], [1.0, 1.0]])
_GAUSS = np.array([-1.0 / np.sqrt(3.0), 1.0 / np.sqrt(3.0)])


def _q1_shape_data(h: float) -> tuple[np.ndarray, np.ndarray, float]:
    """2x2 Gauss shape values N (4, 4), physical gradients dN (4, 4, 2), and weight detJ."""
    Ns, dNs = [], []
    for xi, eta in itertools.product(_GAUSS, repeat=2):
        N = 0.25 * (1.0 + _SIGNS[:, 0] * xi) * (1.0 + _SIGNS[:, 1] * eta)
        dN_dxi = 0.25 * _SIGNS[:, 0] * (1.0 + _SIGNS[:, 1] * eta)
        dN_deta = 0.25 * _SIGNS[:, 1] * (1.0 + _SIGNS[:, 0] * xi)
        dN = np.stack([dN_dxi, dN_deta], axis=1) * (2.0 / h)
        Ns.append(N)
        dNs.append(dN)
    det_j = (h * h) / 4.0  # each Gauss point has weight 1 * detJ
    return np.stack(Ns), np.stack(dNs), det_j


def _unit_matrices(h: float) -> dict[str, np.ndarray]:
    """Precomputed 4x4 element matrices for a square Q1 cell of edge h."""
    N, dN, w = _q1_shape_data(h)
    K_lap = np.zeros((4, 4))
    M = np.zeros((4, 4))
    Gx = np.zeros((4, 4))
    Gy = np.zeros((4, 4))
    for g in range(4):
        K_lap += w * (dN[g] @ dN[g].T)
        M += w * np.outer(N[g], N[g])
        # -int (dN_a/dx) N_b dOmega so [K, G; G^T, -S] is symmetric
        Gx -= w * np.outer(dN[g, :, 0], N[g])
        Gy -= w * np.outer(dN[g, :, 1], N[g])
    return {"K_lap": K_lap, "M": M, "Gx": Gx, "Gy": Gy, "N": N, "dN": dN, "w": w}


@dataclass(frozen=True)
class FluidProps:
    """Steady laminar fluid + solid conductor properties (SI units)."""

    mu: float = 1.0e-3  # dynamic viscosity, Pa s (water ~20 C)
    rho_cp: float = 4.18e6  # volumetric heat capacity, J / (m^3 K) (water)
    k_fluid: float = 0.6  # W / (m K) (water)
    k_solid: float = 167.0  # W / (m K) (aluminium 6061-T6)
    alpha_min: float = 0.0  # Pa s / m^2 (fluid drag; set 12*mu/H^2 for 2.5D plate)
    alpha_max: float = 2.5e5  # Pa s / m^2 (solid impermeability penalty)
    q_alpha: float = 0.1  # RAMP convexity parameter for alpha(gamma)
    p_k: float = 3.0  # conductivity interpolation exponent


@dataclass(frozen=True)
class FlowSolution:
    """Nodal solution of the stabilized Stokes-Brinkman system."""

    u: np.ndarray  # (nx+1, ny+1) m/s
    v: np.ndarray  # (nx+1, ny+1) m/s
    p: np.ndarray  # (nx+1, ny+1) Pa
    dissipation: float  # 0.5 * int (mu |grad u|^2 + alpha |u|^2) dOmega, W/m
    alpha: np.ndarray  # (nx, ny)
    tau_pspg: np.ndarray  # (nx, ny)
    _lu: object
    _free: np.ndarray
    _w: np.ndarray
    _vec: np.ndarray


@dataclass(frozen=True)
class ThermalSolution:
    """Nodal solution of the SUPG-stabilized steady advection-diffusion equation."""

    T: np.ndarray  # (nx+1, ny+1) K above inlet fluid temperature
    compliance: float  # int q * T dOmega, W K / m
    k_cell: np.ndarray  # (nx, ny)
    tau_supg: np.ndarray  # (nx, ny)
    _lu: object
    _free: np.ndarray
    _rhs: np.ndarray
    _vec: np.ndarray


def interpolate_alpha(
    gamma: np.ndarray, props: FluidProps, q_alpha: float | None = None
) -> tuple[np.ndarray, np.ndarray]:
    """RAMP Darcy drag alpha(gamma) and its derivative dalpha/dgamma."""
    q = props.q_alpha if q_alpha is None else float(q_alpha)
    a0, a1 = props.alpha_max, props.alpha_min
    alpha = a0 + (a1 - a0) * gamma * (1.0 + q) / (gamma + q)
    dalpha = (a1 - a0) * q * (1.0 + q) / (gamma + q) ** 2
    return alpha, dalpha


def interpolate_k(gamma: np.ndarray, props: FluidProps) -> tuple[np.ndarray, np.ndarray]:
    """Conductivity k(gamma) = k_f + (k_s - k_f) * (1 - gamma)^p and dk/dgamma."""
    p = props.p_k
    s = np.clip(1.0 - gamma, 0.0, 1.0)
    k = props.k_fluid + (props.k_solid - props.k_fluid) * s**p
    dk = -p * (props.k_solid - props.k_fluid) * np.maximum(s, 0.0) ** (p - 1.0)
    return k, dk


def _node_indices(nx: int, ny: int) -> np.ndarray:
    """(nc, 4) global node index (i * (ny+1) + j) of each cell's 4 local corners."""
    ii, jj = np.meshgrid(np.arange(nx), np.arange(ny), indexing="ij")
    ii, jj = ii.ravel(), jj.ravel()
    stride = ny + 1
    return np.stack(
        [(ii + dx) * stride + (jj + dy) for dx, dy in _LOCAL_2D],
        axis=1,
    )


def _assemble_block_12(nx: int, ny: int, mats: np.ndarray, nn: int) -> sparse.csc_matrix:
    """Assemble (nc, 12, 12) element matrices into a (3*nn, 3*nn) CSC matrix."""
    nodes = _node_indices(nx, ny)  # (nc, 4)
    dofs = np.concatenate([nodes, nodes + nn, nodes + 2 * nn], axis=1)  # (nc, 12)
    rows = np.repeat(dofs, 12, axis=1).ravel()
    cols = np.tile(dofs, (1, 12)).ravel()
    return sparse.coo_matrix((mats.ravel(), (rows, cols)), shape=(3 * nn, 3 * nn)).tocsc()


def _assemble_scalar_4(nx: int, ny: int, mats: np.ndarray, nn: int) -> sparse.csc_matrix:
    """Assemble (nc, 4, 4) element matrices into a (nn, nn) CSC matrix."""
    dofs = _node_indices(nx, ny)  # (nc, 4)
    rows = np.repeat(dofs, 4, axis=1).ravel()
    cols = np.tile(dofs, (1, 4)).ravel()
    return sparse.coo_matrix((mats.ravel(), (rows, cols)), shape=(nn, nn)).tocsc()


def _apply_dirichlet_csc(
    A: sparse.csc_matrix, rhs: np.ndarray, fixed_mask: np.ndarray, fixed_vals: np.ndarray
) -> tuple[sparse.csc_matrix, np.ndarray, np.ndarray]:
    """Symmetric Dirichlet elimination preserving free-dof structure cleanly."""
    free = ~fixed_mask
    rhs_mod = rhs.copy()
    if np.any(fixed_mask):
        rhs_mod[free] -= A[free][:, fixed_mask] @ fixed_vals[fixed_mask]
    A_ff = A[free][:, free].tocsc()
    return A_ff, rhs_mod[free], free


def solve_stokes_brinkman(
    gamma: np.ndarray,
    h: float,
    props: FluidProps,
    *,
    u_fixed: np.ndarray,
    u_val: np.ndarray,
    v_fixed: np.ndarray,
    v_val: np.ndarray,
    p_fixed: np.ndarray,
    p_val: np.ndarray,
    q_alpha: float | None = None,
) -> FlowSolution:
    """Solve stabilized Q1-Q1 Stokes-Brinkman flow for design field `gamma` (nx, ny)."""
    nx, ny = gamma.shape
    nn = (nx + 1) * (ny + 1)
    nc = nx * ny
    em = _unit_matrices(h)
    alpha, _ = interpolate_alpha(gamma, props, q_alpha=q_alpha)
    a_flat = alpha.ravel()
    tau = 1.0 / (4.0 * props.mu / (h * h) + a_flat)  # (nc,)

    Ke = np.zeros((nc, 12, 12), dtype=np.float64)
    Kv = props.mu * em["K_lap"][None] + a_flat[:, None, None] * em["M"][None]
    Ke[:, 0:4, 0:4] = Kv
    Ke[:, 4:8, 4:8] = Kv
    Ke[:, 0:4, 8:12] = em["Gx"][None]
    Ke[:, 8:12, 0:4] = em["Gx"].T[None]
    Ke[:, 4:8, 8:12] = em["Gy"][None]
    Ke[:, 8:12, 4:8] = em["Gy"].T[None]
    Ke[:, 8:12, 8:12] = -tau[:, None, None] * em["K_lap"][None]

    A = _assemble_block_12(nx, ny, Ke, nn)
    fixed_mask = np.concatenate([u_fixed.ravel(), v_fixed.ravel(), p_fixed.ravel()])
    fixed_vals = np.concatenate([u_val.ravel(), v_val.ravel(), p_val.ravel()])
    rhs = np.zeros(3 * nn, dtype=np.float64)

    A_ff, rhs_f, free = _apply_dirichlet_csc(A, rhs, fixed_mask, fixed_vals)
    lu = splu(A_ff)
    w = fixed_vals.copy()
    w[free] = lu.solve(rhs_f)

    u = w[:nn].reshape(nx + 1, ny + 1)
    v = w[nn : 2 * nn].reshape(nx + 1, ny + 1)
    p = w[2 * nn :].reshape(nx + 1, ny + 1)

    # Exact discrete viscous + Darcy dissipation: 0.5 * sum_e (u_e^T Kv_e u_e + v_e^T Kv_e v_e)
    nodes = _node_indices(nx, ny)
    ue = u.ravel()[nodes]
    ve = v.ravel()[nodes]
    phi = 0.5 * float(np.einsum("ei,eij,ej->", ue, Kv, ue) + np.einsum("ei,eij,ej->", ve, Kv, ve))
    return FlowSolution(
        u=u,
        v=v,
        p=p,
        dissipation=phi,
        alpha=alpha,
        tau_pspg=tau.reshape(nx, ny),
        _lu=lu,
        _free=free,
        _w=w,
        _vec=np.zeros(3 * nn),
    )


def dissipation_sensitivity(
    gamma: np.ndarray,
    h: float,
    props: FluidProps,
    flow: FlowSolution,
    *,
    q_alpha: float | None = None,
) -> np.ndarray:
    """Exact discrete adjoint d(dissipation)/dgamma (nx, ny) reusing the flow LU factorization."""
    nx, ny = gamma.shape
    nn = (nx + 1) * (ny + 1)
    em = _unit_matrices(h)
    alpha, dalpha = interpolate_alpha(gamma, props, q_alpha=q_alpha)
    a_flat = alpha.ravel()
    tau = 1.0 / (4.0 * props.mu / (h * h) + a_flat)
    dtau_da = -(tau**2)

    nodes = _node_indices(nx, ny)
    ue = flow.u.ravel()[nodes]
    ve = flow.v.ravel()[nodes]
    pe = flow.p.ravel()[nodes]
    Kv = props.mu * em["K_lap"][None] + a_flat[:, None, None] * em["M"][None]

    # Explicit gradient d(Phi)/dw: [Kv u, Kv v, 0]
    g_w = np.zeros(3 * nn, dtype=np.float64)
    gu_e = np.einsum("eij,ej->ei", Kv, ue)
    gv_e = np.einsum("eij,ej->ei", Kv, ve)
    np.add.at(g_w[:nn], nodes, gu_e)
    np.add.at(g_w[nn : 2 * nn], nodes, gv_e)

    # Symmetric system -> transpose solve reuses the exact same LU factorization
    lam = np.zeros(3 * nn, dtype=np.float64)
    lam[flow._free] = flow._lu.solve(-g_w[flow._free])
    lu_e = lam[:nn][nodes]
    lv_e = lam[nn : 2 * nn][nodes]
    lp_e = lam[2 * nn :][nodes]

    # Explicit dPhi/dgamma + lam^T (dA/dgamma) w
    dphi_da = 0.5 * (
        np.einsum("ei,ij,ej->e", ue, em["M"], ue) + np.einsum("ei,ij,ej->e", ve, em["M"], ve)
    )
    dad_da = (
        np.einsum("ei,ij,ej->e", lu_e, em["M"], ue)
        + np.einsum("ei,ij,ej->e", lv_e, em["M"], ve)
        - dtau_da * np.einsum("ei,ij,ej->e", lp_e, em["K_lap"], pe)
    )
    return ((dphi_da + dad_da) * dalpha.ravel()).reshape(nx, ny)


def _thermal_element_matrices(
    ue: np.ndarray,
    ve: np.ndarray,
    k_flat: np.ndarray,
    h: float,
    props: FluidProps,
    em: dict[str, np.ndarray],
) -> tuple[np.ndarray, np.ndarray]:
    """(nc, 4, 4) SUPG advection-diffusion element matrices and (nc,) tau_supg."""
    N, dN, w = em["N"], em["dN"], em["w"]
    # Average velocity per element for smooth element stabilization parameter
    u_bar = ue.mean(axis=1)
    v_bar = ve.mean(axis=1)
    speed2 = u_bar * u_bar + v_bar * v_bar
    diff_term = 4.0 * k_flat / (props.rho_cp * h * h)
    eps = 1e-16
    tau = 1.0 / np.sqrt(4.0 * speed2 / (h * h) + diff_term * diff_term + eps)

    Ke = k_flat[:, None, None] * em["K_lap"][None]  # (nc, 4, 4)
    rcp = props.rho_cp
    for g in range(4):
        ug = ue @ N[g]  # (nc,)
        vg = ve @ N[g]  # (nc,)
        u_gradN = ug[:, None] * dN[g, :, 0][None] + vg[:, None] * dN[g, :, 1][None]  # (nc, 4)
        Ke += w * rcp * (N[g][None, :, None] * u_gradN[:, None, :])
        Ke += w * rcp * tau[:, None, None] * (u_gradN[:, :, None] * u_gradN[:, None, :])
    return Ke, tau


def solve_thermal_cht(
    gamma: np.ndarray,
    flow: FlowSolution,
    h: float,
    props: FluidProps,
    *,
    q_cell: np.ndarray,
    t_fixed: np.ndarray,
    t_val: np.ndarray,
) -> ThermalSolution:
    """Solve SUPG-stabilized steady advection-diffusion for the coupled CHT temperature field."""
    nx, ny = gamma.shape
    nn = (nx + 1) * (ny + 1)
    em = _unit_matrices(h)
    k_cell, _ = interpolate_k(gamma, props)
    k_flat = k_cell.ravel()
    nodes = _node_indices(nx, ny)
    ue = flow.u.ravel()[nodes]
    ve = flow.v.ravel()[nodes]

    Ke, tau = _thermal_element_matrices(ue, ve, k_flat, h, props, em)
    A = _assemble_scalar_4(nx, ny, Ke, nn)

    rhs = np.zeros(nn, dtype=np.float64)
    # Consistent uniform cell heat source: q * h^2 / 4 at each corner node
    fe = q_cell.ravel()[:, None] * (0.25 * h * h)
    np.add.at(rhs, nodes, np.broadcast_to(fe, nodes.shape))

    A_ff, rhs_f, free = _apply_dirichlet_csc(A, rhs, t_fixed.ravel(), t_val.ravel())
    lu = splu(A_ff)
    T_vec = t_val.ravel().copy()
    T_vec[free] = lu.solve(rhs_f)
    T = T_vec.reshape(nx + 1, ny + 1)
    compliance = float(np.dot(rhs, T_vec))
    return ThermalSolution(
        T=T,
        compliance=compliance,
        k_cell=k_cell,
        tau_supg=tau.reshape(nx, ny),
        _lu=lu,
        _free=free,
        _rhs=rhs,
        _vec=T_vec,
    )


def thermal_cht_sensitivity(
    gamma: np.ndarray,
    flow: FlowSolution,
    thermal: ThermalSolution,
    h: float,
    props: FluidProps,
    *,
    q_alpha: float | None = None,
) -> np.ndarray:
    """Exact discrete coupled adjoint d(thermal.compliance)/dgamma (nx, ny).

    Includes both the direct thermal conductivity derivative AND the one-way flow-to-thermal
    coupling term propagated back through the Stokes-Brinkman adjoint.
    """
    nx, ny = gamma.shape
    nn = (nx + 1) * (ny + 1)
    nc = nx * ny
    em = _unit_matrices(h)
    alpha, dalpha = interpolate_alpha(gamma, props, q_alpha=q_alpha)
    k_cell, dk_cell = interpolate_k(gamma, props)
    k_flat = k_cell.ravel()
    a_flat = alpha.ravel()
    nodes = _node_indices(nx, ny)
    ue = flow.u.ravel()[nodes]
    ve = flow.v.ravel()[nodes]
    pe = flow.p.ravel()[nodes]
    Te = thermal.T.ravel()[nodes]

    # 1. Thermal adjoint: A_T^T lam_T = -dJ/dT = -rhs
    lam_T_vec = np.zeros(nn, dtype=np.float64)
    lam_T_vec[thermal._free] = thermal._lu.solve(-thermal._rhs[thermal._free], trans="T")
    lam_Te = lam_T_vec[nodes]

    # 2. Direct d(lam_T^T A_T T)/dk * dk/dgamma + velocity derivatives d(lam_T^T A_T T)/d(ue, ve)
    #    via exact scalar analytic differentiation of the SUPG element bilinear form.
    N, dN, w = em["N"], em["dN"], em["w"]
    rcp = props.rho_cp
    u_bar = ue.mean(axis=1)
    v_bar = ve.mean(axis=1)
    speed2 = u_bar * u_bar + v_bar * v_bar
    diff_term = 4.0 * k_flat / (rcp * h * h)
    denom = np.sqrt(4.0 * speed2 / (h * h) + diff_term * diff_term + 1e-16)
    tau = 1.0 / denom
    dtau_dk = -(tau**3) * diff_term * (4.0 / (rcp * h * h))
    dtau_dubar = -(tau**3) * (4.0 * u_bar / (h * h))
    dtau_dvbar = -(tau**3) * (4.0 * v_bar / (h * h))

    d_k = np.einsum("ei,ij,ej->e", lam_Te, em["K_lap"], Te)
    d_ue = np.zeros_like(ue)
    d_ve = np.zeros_like(ve)
    supg_sum = np.zeros(nc, dtype=np.float64)

    for g in range(4):
        Ng = N[g]
        dNx = dN[g, :, 0]
        dNy = dN[g, :, 1]
        ug = ue @ Ng
        vg = ve @ Ng
        gradT_x = Te @ dNx
        gradT_y = Te @ dNy
        u_gradT = ug * gradT_x + vg * gradT_y
        lam_g = lam_Te @ Ng
        gradL_x = lam_Te @ dNx
        gradL_y = lam_Te @ dNy
        u_gradL = ug * gradL_x + vg * gradL_y

        # Advection term: w * rcp * lam_g * u_gradT
        c_adv = w * rcp * lam_g
        d_ue += (c_adv * gradT_x)[:, None] * Ng[None]
        d_ve += (c_adv * gradT_y)[:, None] * Ng[None]

        # SUPG term: w * rcp * tau * u_gradL * u_gradT
        supg_g = w * rcp * u_gradL * u_gradT
        supg_sum += supg_g
        c_supg = w * rcp * tau
        d_ue += (c_supg * (gradL_x * u_gradT + u_gradL * gradT_x))[:, None] * Ng[None]
        d_ve += (c_supg * (gradL_y * u_gradT + u_gradL * gradT_y))[:, None] * Ng[None]

    # Contribution of tau(k, u_bar, v_bar)
    d_k += supg_sum * dtau_dk
    d_ue += (supg_sum * dtau_dubar * 0.25)[:, None]
    d_ve += (supg_sum * dtau_dvbar * 0.25)[:, None]

    # 3. Propagate g_w = [d_u, d_v, 0] back through the symmetric Stokes-Brinkman adjoint
    g_w = np.zeros(3 * nn, dtype=np.float64)
    np.add.at(g_w[:nn], nodes, d_ue)
    np.add.at(g_w[nn : 2 * nn], nodes, d_ve)

    lam_f = np.zeros(3 * nn, dtype=np.float64)
    lam_f[flow._free] = flow._lu.solve(-g_w[flow._free])
    lu_e = lam_f[:nn][nodes]
    lv_e = lam_f[nn : 2 * nn][nodes]
    lp_e = lam_f[2 * nn :][nodes]

    tau_f = 1.0 / (4.0 * props.mu / (h * h) + a_flat)
    dtau_f_da = -(tau_f**2)
    d_alpha = (
        np.einsum("ei,ij,ej->e", lu_e, em["M"], ue)
        + np.einsum("ei,ij,ej->e", lv_e, em["M"], ve)
        - dtau_f_da * np.einsum("ei,ij,ej->e", lp_e, em["K_lap"], pe)
    )
    return (d_k * dk_cell.ravel() + d_alpha * dalpha.ravel()).reshape(nx, ny)


@dataclass(frozen=True)
class TwoLayerProps:
    """2.5D baseplate-plus-channel CHT coupling parameters (SI units).

    Models a solid baseplate of thickness ``base_thickness_m`` carrying heat flux ``q_flux``
    (W/m^2) underneath a microchannel layer of height ``channel_height_m`` containing either
    fluid (``gamma = 1``) or extruded solid fins (``gamma = 0``):

        -div(k_s * t_b * grad(T_b)) + h_c(gamma) * (T_b - T_f) = q_flux
        rho_cp * H_ch * (u . grad(T_f)) - div(k_eff(gamma) * H_ch * grad(T_f))
            - h_c(gamma) * (T_b - T_f) = 0

    Summing the two equations cancels the coupling identically, conserving energy globally.
    """

    base_thickness_m: float = 0.0015  # m (1.5 mm baseplate)
    channel_height_m: float = 0.0020  # m (2.0 mm channel height)
    h_floor: float = 808.0  # W/(m^2 K) laminar bottom-wall Nu*k_f/(2*H_ch) (assumed)
    h_solid: float = 9.54e4  # W/(m^2 K) conduction 1/((t_b/2 + H_ch/2)/k_s)
    p_h: float = 1.0  # interpolation exponent for h_c(gamma)


@dataclass(frozen=True)
class TwoLayerThermalSolution:
    """Coupled nodal temperatures for the 2.5D baseplate + microchannel CHT system."""

    T_base: np.ndarray  # (nx+1, ny+1) K above inlet coolant temperature
    T_fluid: np.ndarray  # (nx+1, ny+1) K above inlet coolant temperature
    compliance: float  # int q_flux * T_base dOmega, W K
    k_cell: np.ndarray  # (nx, ny)
    h_cell: np.ndarray  # (nx, ny)
    tau_supg: np.ndarray  # (nx, ny)
    _lu: object
    _free: np.ndarray
    _rhs: np.ndarray
    _vec: np.ndarray


def interpolate_h(gamma: np.ndarray, plate: TwoLayerProps) -> tuple[np.ndarray, np.ndarray]:
    """Inter-layer conductance h_c(gamma) = h_floor + (h_solid - h_floor) * (1 - gamma)^p_h."""
    p = plate.p_h
    s = np.clip(1.0 - gamma, 0.0, 1.0)
    hc = plate.h_floor + (plate.h_solid - plate.h_floor) * s**p
    dh = -p * (plate.h_solid - plate.h_floor) * np.maximum(s, 0.0) ** (p - 1.0)
    return hc, dh


def _assemble_block_8(nx: int, ny: int, mats: np.ndarray, nn: int) -> sparse.csc_matrix:
    """Assemble (nc, 8, 8) element matrices into a (2*nn, 2*nn) CSC matrix."""
    nodes = _node_indices(nx, ny)  # (nc, 4)
    dofs = np.concatenate([nodes, nodes + nn], axis=1)  # (nc, 8)
    rows = np.repeat(dofs, 8, axis=1).ravel()
    cols = np.tile(dofs, (1, 8)).ravel()
    return sparse.coo_matrix((mats.ravel(), (rows, cols)), shape=(2 * nn, 2 * nn)).tocsc()


def solve_two_layer_cht(
    gamma: np.ndarray,
    flow: FlowSolution,
    h: float,
    props: FluidProps,
    plate: TwoLayerProps,
    *,
    q_flux: np.ndarray,
    t_fixed: np.ndarray,
    t_val: np.ndarray,
) -> TwoLayerThermalSolution:
    """Solve coupled 2.5D baseplate (T_b) and SUPG channel (T_f) heat transfer."""
    nx, ny = gamma.shape
    nn = (nx + 1) * (ny + 1)
    nc = nx * ny
    em = _unit_matrices(h)
    k_cell, _ = interpolate_k(gamma, props)
    h_cell, _ = interpolate_h(gamma, plate)
    k_flat = k_cell.ravel()
    h_flat = h_cell.ravel()
    nodes = _node_indices(nx, ny)
    ue = flow.u.ravel()[nodes]
    ve = flow.v.ravel()[nodes]

    H_ch = plate.channel_height_m
    t_b = plate.base_thickness_m
    Kf, tau = _thermal_element_matrices(ue, ve, k_flat, h, props, em)
    C_e = h_flat[:, None, None] * em["M"][None]

    Ke = np.zeros((nc, 8, 8), dtype=np.float64)
    Ke[:, 0:4, 0:4] = (props.k_solid * t_b) * em["K_lap"][None] + C_e
    Ke[:, 0:4, 4:8] = -C_e
    Ke[:, 4:8, 0:4] = -C_e
    Ke[:, 4:8, 4:8] = H_ch * Kf + C_e

    A = _assemble_block_8(nx, ny, Ke, nn)

    rhs = np.zeros(2 * nn, dtype=np.float64)
    fe = q_flux.ravel()[:, None] * (0.25 * h * h)
    np.add.at(rhs[:nn], nodes, np.broadcast_to(fe, nodes.shape))

    fixed_mask = np.concatenate([np.zeros(nn, dtype=bool), t_fixed.ravel()])
    fixed_vals = np.concatenate([np.zeros(nn, dtype=np.float64), t_val.ravel()])
    A_ff, rhs_f, free = _apply_dirichlet_csc(A, rhs, fixed_mask, fixed_vals)
    lu = splu(A_ff)
    vec = fixed_vals.copy()
    vec[free] = lu.solve(rhs_f)

    T_base = vec[:nn].reshape(nx + 1, ny + 1)
    T_fluid = vec[nn:].reshape(nx + 1, ny + 1)
    compliance = float(np.dot(rhs[:nn], vec[:nn]))
    return TwoLayerThermalSolution(
        T_base=T_base,
        T_fluid=T_fluid,
        compliance=compliance,
        k_cell=k_cell,
        h_cell=h_cell,
        tau_supg=tau.reshape(nx, ny),
        _lu=lu,
        _free=free,
        _rhs=rhs,
        _vec=vec,
    )


def two_layer_cht_sensitivity(
    gamma: np.ndarray,
    flow: FlowSolution,
    thermal: TwoLayerThermalSolution,
    h: float,
    props: FluidProps,
    plate: TwoLayerProps,
    *,
    q_alpha: float | None = None,
) -> np.ndarray:
    """Exact discrete coupled adjoint d(thermal.compliance)/dgamma (nx, ny) for 2.5D CHT."""
    nx, ny = gamma.shape
    nn = (nx + 1) * (ny + 1)
    nc = nx * ny
    em = _unit_matrices(h)
    alpha, dalpha = interpolate_alpha(gamma, props, q_alpha=q_alpha)
    k_cell, dk_cell = interpolate_k(gamma, props)
    _, dh_cell = interpolate_h(gamma, plate)
    k_flat = k_cell.ravel()
    a_flat = alpha.ravel()
    H_ch = plate.channel_height_m
    nodes = _node_indices(nx, ny)

    ue = flow.u.ravel()[nodes]
    ve = flow.v.ravel()[nodes]
    pe = flow.p.ravel()[nodes]
    Tbe = thermal.T_base.ravel()[nodes]
    Tfe = thermal.T_fluid.ravel()[nodes]

    # 1. Thermal adjoint: A_T^T lam = -dJ/dT = [-rhs_b, 0]
    lam_vec = np.zeros(2 * nn, dtype=np.float64)
    lam_vec[thermal._free] = thermal._lu.solve(-thermal._rhs[thermal._free], trans="T")
    lam_be = lam_vec[:nn][nodes]
    lam_fe = lam_vec[nn:][nodes]

    # 2. Inter-layer conductance term: (lam_b - lam_f)^T M (T_b - T_f)
    d_h = np.einsum("ei,ij,ej->e", lam_be - lam_fe, em["M"], Tbe - Tfe)

    # 3. Channel-layer conductivity + velocity derivatives (scaled by H_ch)
    N, dN, w = em["N"], em["dN"], em["w"]
    rcp = props.rho_cp
    u_bar = ue.mean(axis=1)
    v_bar = ve.mean(axis=1)
    speed2 = u_bar * u_bar + v_bar * v_bar
    diff_term = 4.0 * k_flat / (rcp * h * h)
    denom = np.sqrt(4.0 * speed2 / (h * h) + diff_term * diff_term + 1e-16)
    tau = 1.0 / denom
    dtau_dk = -(tau**3) * diff_term * (4.0 / (rcp * h * h))
    dtau_dubar = -(tau**3) * (4.0 * u_bar / (h * h))
    dtau_dvbar = -(tau**3) * (4.0 * v_bar / (h * h))

    d_k = H_ch * np.einsum("ei,ij,ej->e", lam_fe, em["K_lap"], Tfe)
    d_ue = np.zeros_like(ue)
    d_ve = np.zeros_like(ve)
    supg_sum = np.zeros(nc, dtype=np.float64)

    for g in range(4):
        Ng = N[g]
        dNx = dN[g, :, 0]
        dNy = dN[g, :, 1]
        ug = ue @ Ng
        vg = ve @ Ng
        gradT_x = Tfe @ dNx
        gradT_y = Tfe @ dNy
        u_gradT = ug * gradT_x + vg * gradT_y
        lam_g = lam_fe @ Ng
        gradL_x = lam_fe @ dNx
        gradL_y = lam_fe @ dNy
        u_gradL = ug * gradL_x + vg * gradL_y

        c_adv = H_ch * w * rcp * lam_g
        d_ue += (c_adv * gradT_x)[:, None] * Ng[None]
        d_ve += (c_adv * gradT_y)[:, None] * Ng[None]

        supg_g = H_ch * w * rcp * u_gradL * u_gradT
        supg_sum += supg_g
        c_supg = H_ch * w * rcp * tau
        d_ue += (c_supg * (gradL_x * u_gradT + u_gradL * gradT_x))[:, None] * Ng[None]
        d_ve += (c_supg * (gradL_y * u_gradT + u_gradL * gradT_y))[:, None] * Ng[None]

    d_k += supg_sum * dtau_dk
    d_ue += (supg_sum * dtau_dubar * 0.25)[:, None]
    d_ve += (supg_sum * dtau_dvbar * 0.25)[:, None]

    # 4. Back-propagate velocity sensitivities through the symmetric Stokes-Brinkman adjoint
    g_w = np.zeros(3 * nn, dtype=np.float64)
    np.add.at(g_w[:nn], nodes, d_ue)
    np.add.at(g_w[nn : 2 * nn], nodes, d_ve)

    lam_f = np.zeros(3 * nn, dtype=np.float64)
    lam_f[flow._free] = flow._lu.solve(-g_w[flow._free])
    lu_e = lam_f[:nn][nodes]
    lv_e = lam_f[nn : 2 * nn][nodes]
    lp_e = lam_f[2 * nn :][nodes]

    tau_f = 1.0 / (4.0 * props.mu / (h * h) + a_flat)
    dtau_f_da = -(tau_f**2)
    d_alpha = (
        np.einsum("ei,ij,ej->e", lu_e, em["M"], ue)
        + np.einsum("ei,ij,ej->e", lv_e, em["M"], ve)
        - dtau_f_da * np.einsum("ei,ij,ej->e", lp_e, em["K_lap"], pe)
    )
    return (d_k * dk_cell.ravel() + d_h * dh_cell.ravel() + d_alpha * dalpha.ravel()).reshape(
        nx, ny
    )


def _resolve_diagonal_pinches(solid: np.ndarray) -> np.ndarray:
    """Close 2x2 diagonal checkerboard pinches so the extruded voxel mesh is 2-manifold."""
    out = np.asarray(solid, dtype=bool).copy()
    nx, ny = out.shape
    for _ in range(10):
        changed = False
        for i in range(nx - 1):
            for j in range(ny - 1):
                patch = out[i : i + 2, j : j + 2]
                if (patch[0, 0] and patch[1, 1] and not patch[0, 1] and not patch[1, 0]) or (
                    patch[0, 1] and patch[1, 0] and not patch[0, 0] and not patch[1, 1]
                ):
                    patch[:] = True
                    changed = True
        if not changed:
            break
    return out


def extrude_plate_mesh(
    gamma_solid: np.ndarray,
    h_m: float,
    *,
    base_thickness_m: float,
    channel_height_m: float,
    fix_pinches: bool = True,
) -> tuple[np.ndarray, np.ndarray]:
    """Extrude a 2.5D solid mask (nx, ny) on top of a solid baseplate into a closed 3D mesh.

    Returns ``(vertices, faces)`` in metres with outward-oriented triangles and shared grid
    vertices across both layers (z = 0, ``t_b``, ``t_b + H_ch``).
    Only exposed boundary faces are emitted (zero internal triangles). When ``fix_pinches`` is
    True, 2x2 diagonal checkerboard edges are closed so the mesh is strictly watertight 2-manifold.
    """
    solid_top = (
        _resolve_diagonal_pinches(gamma_solid)
        if fix_pinches
        else np.asarray(gamma_solid, dtype=bool)
    )
    nx, ny = solid_top.shape
    occ = np.zeros((nx, ny, 2), dtype=bool)
    occ[:, :, 0] = True  # continuous solid baseplate
    occ[:, :, 1] = solid_top

    z_levels = np.array(
        [0.0, float(base_thickness_m), float(base_thickness_m + channel_height_m)],
        dtype=np.float64,
    )
    # Build coordinate grid in mm? Keep SI metres here; callers scale if exporting mm STL.
    xs = np.arange(nx + 1, dtype=np.float64) * h_m
    ys = np.arange(ny + 1, dtype=np.float64) * h_m
    gx, gy, gz = np.meshgrid(xs, ys, z_levels, indexing="ij")
    verts_all = np.stack([gx, gy, gz], axis=-1).reshape(-1, 3)

    def vid(i: int, j: int, k: int) -> int:
        return (i * (ny + 1) + j) * 3 + k

    tris: list[tuple[int, int, int]] = []

    def add_quad(a: int, b: int, c: int, d: int) -> None:
        tris.append((a, b, c))
        tris.append((a, c, d))

    # Each exposed face is emitted with right-hand outward winding:
    for i in range(nx):
        for j in range(ny):
            for k in range(2):
                if not occ[i, j, k]:
                    continue
                if i == 0 or not occ[i - 1, j, k]:  # -x
                    add_quad(vid(i, j, k), vid(i, j, k + 1), vid(i, j + 1, k + 1), vid(i, j + 1, k))
                if i == nx - 1 or not occ[i + 1, j, k]:  # +x
                    add_quad(
                        vid(i + 1, j, k),
                        vid(i + 1, j + 1, k),
                        vid(i + 1, j + 1, k + 1),
                        vid(i + 1, j, k + 1),
                    )
                if j == 0 or not occ[i, j - 1, k]:  # -y
                    add_quad(vid(i, j, k), vid(i + 1, j, k), vid(i + 1, j, k + 1), vid(i, j, k + 1))
                if j == ny - 1 or not occ[i, j + 1, k]:  # +y
                    add_quad(
                        vid(i, j + 1, k),
                        vid(i, j + 1, k + 1),
                        vid(i + 1, j + 1, k + 1),
                        vid(i + 1, j + 1, k),
                    )
                if k == 0 or not occ[i, j, k - 1]:  # -z
                    add_quad(vid(i, j, k), vid(i, j + 1, k), vid(i + 1, j + 1, k), vid(i + 1, j, k))
                if k == 1 or not occ[i, j, k + 1]:  # +z
                    add_quad(
                        vid(i, j, k + 1),
                        vid(i + 1, j, k + 1),
                        vid(i + 1, j + 1, k + 1),
                        vid(i, j + 1, k + 1),
                    )

    faces_all = np.asarray(tris, dtype=np.int64)
    used, inv = np.unique(faces_all.ravel(), return_inverse=True)
    return verts_all[used], inv.reshape(-1, 3)
