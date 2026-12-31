"""Validation tests for 2D stabilized Q1-Q1 Stokes-Brinkman CFD and SUPG CHT solver."""

import numpy as np
import pytest

from trabec.physics.stokes_cht import (
    FluidProps,
    TwoLayerProps,
    dissipation_sensitivity,
    extrude_plate_mesh,
    solve_stokes_brinkman,
    solve_thermal_cht,
    solve_two_layer_cht,
    thermal_cht_sensitivity,
    two_layer_cht_sensitivity,
)


def _channel_bcs(nx: int, ny: int, h: float, u_avg: float = 0.05):
    """Parallel-plate channel: parabolic inlet (x=0), p=0 outlet (x=L), no-slip walls."""
    H = ny * h
    y = np.arange(ny + 1) * h
    u_par = 6.0 * u_avg * (y / H) * (1.0 - y / H)  # mean == u_avg, peak == 1.5 * u_avg

    u_fixed = np.zeros((nx + 1, ny + 1), dtype=bool)
    u_val = np.zeros((nx + 1, ny + 1))
    v_fixed = np.zeros((nx + 1, ny + 1), dtype=bool)
    v_val = np.zeros((nx + 1, ny + 1))
    p_fixed = np.zeros((nx + 1, ny + 1), dtype=bool)
    p_val = np.zeros((nx + 1, ny + 1))

    # Inlet (x = 0)
    u_fixed[0, :] = True
    u_val[0, :] = u_par
    v_fixed[0, :] = True
    # No-slip top/bottom walls (y = 0, y = H)
    u_fixed[:, 0] = True
    u_fixed[:, -1] = True
    v_fixed[:, 0] = True
    v_fixed[:, -1] = True
    # Outlet pressure p = 0 (x = L)
    p_fixed[-1, :] = True
    v_fixed[-1, :] = True
    return u_fixed, u_val, v_fixed, v_val, p_fixed, p_val, u_par


def test_poiseuille_channel_matches_analytical_velocity_and_pressure_drop():
    nx, ny, h = 40, 20, 0.6e-3
    L, H = nx * h, ny * h
    u_avg = 0.02
    props = FluidProps(mu=1.0e-3, alpha_min=0.0, alpha_max=1.0e5)
    gamma = np.ones((nx, ny))  # pure fluid
    bcs = _channel_bcs(nx, ny, h, u_avg=u_avg)
    u_par = bcs[-1]
    flow = solve_stokes_brinkman(
        gamma,
        h,
        props,
        **dict(
            zip(("u_fixed", "u_val", "v_fixed", "v_val", "p_fixed", "p_val"), bcs[:-1], strict=True)
        ),
    )

    # Mid-channel velocity profile matches exact parabola
    u_mid = flow.u[nx // 2, :]
    assert np.allclose(u_mid, u_par, rtol=2e-2, atol=1e-4)
    # Fully developed centre has zero cross-flow; tiny O(h^2) adjustment only at inlet
    assert float(np.abs(flow.v[nx // 2, :]).max()) < 1e-5 * u_avg
    assert float(np.abs(flow.v).max()) < 1e-2 * u_avg

    # Exact pressure drop: dp = 12 * mu * L * u_avg / H^2
    dp_exact = 12.0 * props.mu * L * u_avg / (H * H)
    dp_num = float(flow.p[0, :].mean() - flow.p[-1, :].mean())
    assert dp_num == pytest.approx(dp_exact, rel=3e-2)
    # Viscous dissipation Phi == 0.5 * dp * Q = 0.5 * dp * u_avg * H
    assert flow.dissipation == pytest.approx(0.5 * dp_exact * u_avg * H, rel=3e-2)


def test_brinkman_solid_obstacle_blocks_flow():
    nx, ny, h = 16, 12, 1.0e-3
    props = FluidProps(mu=1.0e-3, alpha_min=0.0, alpha_max=1.0e7)
    gamma = np.ones((nx, ny))
    gamma[6:10, 3:9] = 0.0  # solid square island in channel centre
    bcs = _channel_bcs(nx, ny, h, u_avg=0.02)
    flow = solve_stokes_brinkman(
        gamma,
        h,
        props,
        **dict(
            zip(("u_fixed", "u_val", "v_fixed", "v_val", "p_fixed", "p_val"), bcs[:-1], strict=True)
        ),
    )
    speed = np.hypot(flow.u, flow.v)
    inside = speed[7:10, 4:9]
    assert float(inside.max()) < 1e-3 * 0.02


def test_dissipation_sensitivity_matches_finite_differences():
    nx, ny, h = 8, 6, 1.0e-3
    rng = np.random.default_rng(42)
    gamma = 0.2 + 0.6 * rng.random((nx, ny))
    props = FluidProps(mu=1.0e-3, alpha_min=1.0, alpha_max=2.0e4, q_alpha=0.2)
    bcs = dict(
        zip(
            ("u_fixed", "u_val", "v_fixed", "v_val", "p_fixed", "p_val"),
            _channel_bcs(nx, ny, h, u_avg=0.01)[:-1],
            strict=True,
        )
    )
    flow = solve_stokes_brinkman(gamma, h, props, **bcs)
    grad = dissipation_sensitivity(gamma, h, props, flow)
    eps = 1e-6
    for i, j in [(0, 2), (3, 3), (5, 1), (7, 4), (4, 5)]:
        up, dn = gamma.copy(), gamma.copy()
        up[i, j] += eps
        dn[i, j] -= eps
        f_up = solve_stokes_brinkman(up, h, props, **bcs).dissipation
        f_dn = solve_stokes_brinkman(dn, h, props, **bcs).dissipation
        fd = (f_up - f_dn) / (2.0 * eps)
        assert float(grad[i, j]) == pytest.approx(fd, rel=1e-5, abs=1e-10)
    # Adding fluid everywhere reduces viscous/Darcy dissipation
    assert bool((grad < 0).all())


def test_coupled_cht_energy_conservation_and_adjoint_vs_fd():
    nx, ny, h = 10, 8, 1.0e-3
    rng = np.random.default_rng(7)
    gamma = 0.25 + 0.55 * rng.random((nx, ny))
    props = FluidProps(
        mu=1.0e-3,
        rho_cp=4.18e6,
        k_fluid=0.6,
        k_solid=167.0,
        alpha_min=10.0,
        alpha_max=5.0e4,
        q_alpha=0.1,
        p_k=3.0,
    )
    bcs = dict(
        zip(
            ("u_fixed", "u_val", "v_fixed", "v_val", "p_fixed", "p_val"),
            _channel_bcs(nx, ny, h, u_avg=0.02)[:-1],
            strict=True,
        )
    )
    q_cell = np.zeros((nx, ny))
    q_cell[3:7, 2:6] = 1.0e4  # W/m^2
    t_fixed = np.zeros((nx + 1, ny + 1), dtype=bool)
    t_fixed[0, :] = True  # coolant inlet T = 0
    t_val = np.zeros((nx + 1, ny + 1))

    # 1. Exact coupled adjoint vs central finite differences
    flow = solve_stokes_brinkman(gamma, h, props, **bcs)
    th = solve_thermal_cht(gamma, flow, h, props, q_cell=q_cell, t_fixed=t_fixed, t_val=t_val)
    grad = thermal_cht_sensitivity(gamma, flow, th, h, props)
    eps = 1e-6
    for i, j in [(1, 3), (4, 3), (5, 4), (6, 2), (8, 5)]:
        up, dn = gamma.copy(), gamma.copy()
        up[i, j] += eps
        dn[i, j] -= eps
        f_up = solve_stokes_brinkman(up, h, props, **bcs)
        t_up = solve_thermal_cht(up, f_up, h, props, q_cell=q_cell, t_fixed=t_fixed, t_val=t_val)
        f_dn = solve_stokes_brinkman(dn, h, props, **bcs)
        t_dn = solve_thermal_cht(dn, f_dn, h, props, q_cell=q_cell, t_fixed=t_fixed, t_val=t_val)
        fd = (t_up.compliance - t_dn.compliance) / (2.0 * eps)
        assert float(grad[i, j]) == pytest.approx(fd, rel=1e-4, abs=1e-9)

    # 2. Energy conservation on pure-fluid channel: Q_out == Q_in
    pure = np.ones((nx, ny))
    f_p = solve_stokes_brinkman(pure, h, props, **bcs)
    t_p = solve_thermal_cht(pure, f_p, h, props, q_cell=q_cell, t_fixed=t_fixed, t_val=t_val)
    q_in = float(q_cell.sum() * h * h)
    # Trapezoidal integral of rho_cp * u * T along outlet x = L
    q_out = float(np.trapezoid(props.rho_cp * f_p.u[-1, :] * t_p.T[-1, :], dx=h))
    assert q_out == pytest.approx(q_in, rel=3e-2)


def test_two_layer_cht_energy_conservation_and_adjoint_vs_fd():
    nx, ny, h = 10, 8, 1.0e-3
    rng = np.random.default_rng(13)
    gamma = 0.2 + 0.6 * rng.random((nx, ny))
    props = FluidProps(
        mu=1.0e-3,
        rho_cp=4.18e6,
        k_fluid=0.6,
        k_solid=167.0,
        alpha_min=3000.0,
        alpha_max=1.0e5,
        q_alpha=0.1,
        p_k=3.0,
    )
    plate = TwoLayerProps(
        base_thickness_m=0.0015,
        channel_height_m=0.002,
        h_floor=808.0,
        h_solid=9.54e4,
        p_h=1.5,
    )
    bcs = dict(
        zip(
            ("u_fixed", "u_val", "v_fixed", "v_val", "p_fixed", "p_val"),
            _channel_bcs(nx, ny, h, u_avg=0.05)[:-1],
            strict=True,
        )
    )
    q_flux = np.full((nx, ny), 2.5e4)  # W/m^2 uniform baseplate heat
    t_fixed = np.zeros((nx + 1, ny + 1), dtype=bool)
    t_fixed[0, :] = True
    t_val = np.zeros((nx + 1, ny + 1))

    # 1. Exact discrete coupled adjoint vs central finite differences
    flow = solve_stokes_brinkman(gamma, h, props, **bcs)
    th = solve_two_layer_cht(
        gamma, flow, h, props, plate, q_flux=q_flux, t_fixed=t_fixed, t_val=t_val
    )
    grad = two_layer_cht_sensitivity(gamma, flow, th, h, props, plate)
    eps = 1e-6
    for i, j in [(1, 2), (4, 3), (5, 5), (7, 1), (8, 6)]:
        up, dn = gamma.copy(), gamma.copy()
        up[i, j] += eps
        dn[i, j] -= eps
        f_up = solve_stokes_brinkman(up, h, props, **bcs)
        t_up = solve_two_layer_cht(
            up, f_up, h, props, plate, q_flux=q_flux, t_fixed=t_fixed, t_val=t_val
        )
        f_dn = solve_stokes_brinkman(dn, h, props, **bcs)
        t_dn = solve_two_layer_cht(
            dn, f_dn, h, props, plate, q_flux=q_flux, t_fixed=t_fixed, t_val=t_val
        )
        fd = (t_up.compliance - t_dn.compliance) / (2.0 * eps)
        assert float(grad[i, j]) == pytest.approx(fd, rel=1e-4, abs=1e-9)

    # 2. Global energy conservation on pure-fluid channel:
    #    (a) Exact baseplate integral of h_c * (T_b - T_f) equals Q_in to machine precision.
    #    (b) Outflow enthalpy plus inlet reaction equals Q_in (since high-k_s baseplate conducts
    #        heat upstream to the cold T_f = 0 inlet edge).
    q_inner = np.zeros((nx, ny))
    q_inner[3:8, 1:7] = 2.5e4
    pure = np.ones((nx, ny))
    f_p = solve_stokes_brinkman(pure, h, props, **bcs)
    t_p = solve_two_layer_cht(
        pure, f_p, h, props, plate, q_flux=q_inner, t_fixed=t_fixed, t_val=t_val
    )
    q_in = float(q_inner.sum() * h * h)
    q_coup = float(
        np.trapezoid(
            np.trapezoid(plate.h_floor * (t_p.T_base - t_p.T_fluid), dx=h, axis=1), dx=h, axis=0
        )
    )
    assert q_coup == pytest.approx(q_in, rel=1e-10)
    # With low baseplate k_s and downstream heat, nearly all heat exits via outlet advection
    nx2, ny2, h2 = 20, 12, 0.5e-3
    bcs2 = dict(
        zip(
            ("u_fixed", "u_val", "v_fixed", "v_val", "p_fixed", "p_val"),
            _channel_bcs(nx2, ny2, h2, u_avg=0.05)[:-1],
            strict=True,
        )
    )
    props_low = FluidProps(
        mu=1.0e-3, rho_cp=4.18e6, k_fluid=0.6, k_solid=0.1, alpha_min=3000.0, alpha_max=1.0e5
    )
    q_down = np.zeros((nx2, ny2))
    q_down[10:18, 2:10] = 2.5e4
    t_fix2 = np.zeros((nx2 + 1, ny2 + 1), dtype=bool)
    t_fix2[0, :] = True
    f_2 = solve_stokes_brinkman(np.ones((nx2, ny2)), h2, props_low, **bcs2)
    t_low = solve_two_layer_cht(
        np.ones((nx2, ny2)),
        f_2,
        h2,
        props_low,
        plate,
        q_flux=q_down,
        t_fixed=t_fix2,
        t_val=np.zeros((nx2 + 1, ny2 + 1)),
    )
    q_in_d = float(q_down.sum() * h2 * h2)
    q_out_d = float(
        np.trapezoid(
            props_low.rho_cp * plate.channel_height_m * f_2.u[-1, :] * t_low.T_fluid[-1, :], dx=h2
        )
    )
    assert q_out_d == pytest.approx(q_in_d, rel=3e-2)

    # 3. Physical sanity: parallel solid fins beat open cavity on baseplate temperature!
    finned = np.ones((nx, ny))
    finned[1 : nx - 1, [2, 5]] = 0.0
    f_f = solve_stokes_brinkman(finned, h, props, **bcs)
    t_f = solve_two_layer_cht(
        finned, f_f, h, props, plate, q_flux=q_flux, t_fixed=t_fixed, t_val=t_val
    )
    assert float(t_f.T_base.mean()) < float(t_p.T_base.mean())


def test_extrude_plate_mesh_is_watertight_with_exact_volume():
    trimesh = pytest.importorskip("trimesh")
    solid = np.zeros((10, 8), dtype=bool)
    solid[2:5, 1:7] = True
    solid[7:9, 2:6] = True
    h, t_b, H_ch = 0.002, 0.0015, 0.0025
    verts, faces = extrude_plate_mesh(solid, h, base_thickness_m=t_b, channel_height_m=H_ch)
    mesh = trimesh.Trimesh(vertices=verts, faces=faces, process=False)
    assert mesh.is_watertight
    assert mesh.is_volume
    expected_vol = (solid.size * t_b + int(solid.sum()) * H_ch) * h * h
    assert float(mesh.volume) == pytest.approx(expected_vol, rel=1e-9)

    # Diagonal checkerboard pinch is resolved automatically to remain 2-manifold watertight
    pinch = np.zeros((6, 6), dtype=bool)
    pinch[2, 2] = True
    pinch[3, 3] = True
    vp, fp = extrude_plate_mesh(pinch, h, base_thickness_m=t_b, channel_height_m=H_ch)
    mp = trimesh.Trimesh(vertices=vp, faces=fp, process=False)
    assert mp.is_watertight
    assert mp.is_volume
