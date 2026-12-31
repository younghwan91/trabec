"""2.5D liquid cold plate topology optimization (steady laminar Stokes-Brinkman + two-layer CHT).

Solves a continuous solid baseplate (thickness ``t_b``) carrying chip heat flux ``q''`` (W/m^2)
coupled vertically via ``h_c(gamma)`` to a microchannel layer (height ``H_ch``) containing water
(``gamma = 1``) and extruded aluminium fins (``gamma = 0``). Exports:
  - ``coldplate.npz`` (binary final fields, open/fin baselines, optimization history)
  - ``summary.json`` (metrics vs open cavity and matched-volume straight-fin baseline)
  - ``coldplate_3d.stl`` (watertight 3D extruded cold plate, units mm)

Caveat: steady, laminar, constant-property Stokes-Brinkman flow with Hele-Shaw friction
(12 * mu / H_ch^2) and an assumed laminar floor convection coefficient (h_floor = Nu*k_f/(2*H_ch),
Nu = 5.385). No turbulence, inertia, buoyancy, boiling, or thermal contact resistance. Every load
and material value is assumed; nothing here is checked against a physical test.

Run:
    uv run python -m trabec.examples.cold_plate --nx 96 --ny 96 --steps 100 --out build/coldplate
"""

from __future__ import annotations

import argparse
import json
import math
import time
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F

from trabec.physics.stokes_cht import (
    FluidProps,
    TwoLayerProps,
    dissipation_sensitivity,
    extrude_plate_mesh,
    solve_stokes_brinkman,
    solve_two_layer_cht,
    two_layer_cht_sensitivity,
)
from trabec.topopt.mma import mma_update


def _make_bcs(
    nx: int, ny: int, *, u_avg: float, port: str
) -> tuple[dict[str, np.ndarray], np.ndarray, np.ndarray, tuple[int, int, int, int]]:
    u_fixed = np.zeros((nx + 1, ny + 1), dtype=bool)
    u_val = np.zeros((nx + 1, ny + 1), dtype=np.float64)
    v_fixed = np.zeros((nx + 1, ny + 1), dtype=bool)
    v_val = np.zeros((nx + 1, ny + 1), dtype=np.float64)
    p_fixed = np.zeros((nx + 1, ny + 1), dtype=bool)
    p_val = np.zeros((nx + 1, ny + 1), dtype=np.float64)
    u_fixed[0, :] = u_fixed[-1, :] = u_fixed[:, 0] = u_fixed[:, -1] = True
    v_fixed[0, :] = v_fixed[-1, :] = v_fixed[:, 0] = v_fixed[:, -1] = True

    if port == "diag":
        in_lo, in_hi = int(ny * 0.08), int(ny * 0.24)
        out_lo, out_hi = int(ny * 0.76), int(ny * 0.92)
    else:
        in_lo, in_hi = int(ny * 0.40), int(ny * 0.60)
        out_lo, out_hi = int(ny * 0.40), int(ny * 0.60)

    y_in = np.arange(in_hi - in_lo + 1, dtype=np.float64) / (in_hi - in_lo)
    u_val[0, in_lo : in_hi + 1] = 6.0 * u_avg * y_in * (1.0 - y_in)
    u_fixed[-1, out_lo : out_hi + 1] = False
    p_fixed[-1, out_lo : out_hi + 1] = True

    t_fixed = np.zeros((nx + 1, ny + 1), dtype=bool)
    t_fixed[0, in_lo : in_hi + 1] = True
    t_val = np.zeros((nx + 1, ny + 1), dtype=np.float64)

    bcs = {
        "u_fixed": u_fixed,
        "u_val": u_val,
        "v_fixed": v_fixed,
        "v_val": v_val,
        "p_fixed": p_fixed,
        "p_val": p_val,
    }
    return bcs, t_fixed, t_val, (in_lo, in_hi, out_lo, out_hi)


def _chip_layout(
    nx: int, ny: int, h: float, mode: str
) -> tuple[np.ndarray, np.ndarray, list[tuple[str, int, int, int, int, float]], float]:
    if mode == "uniform":
        chips = [("PLATE", 2, nx - 2, 2, ny - 2, 80.0)]
    else:
        chips = [
            ("GPU", int(nx * 0.26), int(nx * 0.64), int(ny * 0.24), int(ny * 0.62), 60.0),
            ("HBM1", int(nx * 0.68), int(nx * 0.82), int(ny * 0.20), int(ny * 0.44), 18.0),
            ("HBM2", int(nx * 0.18), int(nx * 0.38), int(ny * 0.66), int(ny * 0.82), 16.0),
            ("VRM", int(nx * 0.56), int(nx * 0.84), int(ny * 0.64), int(ny * 0.76), 14.0),
            ("BASE", 2, nx - 2, 2, ny - 2, 12.0),
        ]
    q_flux = np.zeros((nx, ny), dtype=np.float64)
    chip_mask = np.zeros((nx, ny), dtype=bool)
    total_w = 0.0
    for name, x0, x1, y0, y1, power_w in chips:
        m = np.zeros((nx, ny), dtype=bool)
        m[x0:x1, y0:y1] = True
        if name != "BASE":
            chip_mask |= m
        q_flux[m] += power_w / float(m.sum() * h * h)
        total_w += power_w
    return q_flux, chip_mask, chips, total_w


def _best_straight_fin_baseline(
    nx: int,
    ny: int,
    h: float,
    props: FluidProps,
    plate: TwoLayerProps,
    bcs: dict[str, np.ndarray],
    q_flux: np.ndarray,
    t_fixed: np.ndarray,
    t_val: np.ndarray,
    design: np.ndarray,
    chip_mask: np.ndarray,
    in_lo: int,
    in_hi: int,
    *,
    max_dp_pa: float,
) -> tuple[np.ndarray, object, object, dict]:
    """Sweep straight parallel micro-fin counts; keep the coolest design under ``max_dp_pa``."""
    x0, x1 = int(nx * 0.14), int(nx * 0.86)
    y0, y1 = int(ny * 0.08), int(ny * 0.92)
    fin_w = max(1, round(ny / 32))
    span = y1 - y0
    max_fins = max(5, span // (2 * fin_w + 1))
    counts = sorted({n for n in (5, 7, 9, 11, 13, 15, 17, 19, 21) if n <= max_fins})
    best = None
    for n_fins in counts:
        g = np.ones((nx, ny), dtype=np.float64)
        ys = np.linspace(y0, y1 - fin_w, n_fins).round().astype(int)
        for y in ys:
            g[x0:x1, max(0, y) : min(ny, y + fin_w)] = 0.0
        g[~design] = 1.0
        fl = solve_stokes_brinkman(g, h, props, **bcs, q_alpha=1.0)
        dp_pa = float(fl.p[0, in_lo : in_hi + 1].mean())
        if dp_pa > max_dp_pa and best is not None:
            continue
        th = solve_two_layer_cht(
            g, fl, h, props, plate, q_flux=q_flux, t_fixed=t_fixed, t_val=t_val
        )
        tm = float(th.T_base[:-1, :-1][chip_mask].mean())
        if best is None or tm < best[3]["T_base_mean_K"]:
            info = {
                "n_fins": n_fins,
                "fin_w_cells": fin_w,
                "T_base_mean_K": tm,
                "T_base_max_K": float(th.T_base[:-1, :-1][chip_mask].max()),
                "dp_Pa": dp_pa,
                "vf_fluid": float(g[design].mean()),
            }
            best = (g, fl, th, info)
    assert best is not None
    return best


def _build_filter(nx: int, ny: int, r_cells: float):
    reach = int(math.ceil(r_cells))
    offs = np.arange(-reach, reach + 1)
    dx, dy = np.meshgrid(offs, offs, indexing="ij")
    ker = torch.tensor(np.maximum(0.0, 1.0 - np.hypot(dx, dy) / r_cells), dtype=torch.float64)[
        None, None
    ]
    denom = F.conv2d(torch.ones(1, 1, nx, ny, dtype=torch.float64), ker, padding=reach)[0, 0]

    def apply_fp(xt: torch.Tensor, beta: float) -> torch.Tensor:
        xf = (F.conv2d(xt[None, None], ker, padding=reach)[0, 0] / denom).clamp(0.0, 1.0)
        if beta < 1e-6:
            return xf
        tb = math.tanh(beta * 0.5)
        return (tb + torch.tanh(beta * (xf - 0.5))) / (2.0 * tb)

    return apply_fp


def _export_stl(path: Path, solid_mask: np.ndarray, h_m: float, plate: TwoLayerProps) -> dict:
    import trimesh

    verts_m, faces = extrude_plate_mesh(
        solid_mask,
        h_m,
        base_thickness_m=plate.base_thickness_m,
        channel_height_m=plate.channel_height_m,
    )
    mesh = trimesh.Trimesh(vertices=verts_m * 1000.0, faces=faces, process=False)
    path.parent.mkdir(parents=True, exist_ok=True)
    mesh.export(str(path))
    return {
        "path": str(path),
        "units": "mm",
        "watertight": bool(mesh.is_watertight),
        "is_volume": bool(mesh.is_volume),
        "triangles": int(len(mesh.faces)),
        "vertices": int(len(mesh.vertices)),
        "volume_mm3": float(mesh.volume),
        "bounds_mm": mesh.bounds.tolist(),
    }


def _schedule(it: int, n_steps: int) -> tuple[float, float]:
    frac = it / max(1, n_steps)
    if frac < 0.22:
        return 0.05, 1.0
    if frac < 0.44:
        return 0.15, 2.0
    if frac < 0.66:
        return 0.45, 4.0
    if frac < 0.84:
        return 0.85, 8.0
    return 1.0, 14.0


def run_cold_plate(
    out_dir: Path,
    *,
    nx: int = 96,
    ny: int = 96,
    length_m: float = 0.060,
    base_thickness_m: float = 0.0015,
    channel_height_m: float = 0.0020,
    u_avg: float = 0.08,
    vf_fluid: float = 0.52,
    dp_mult: float = 20.0,
    phi_w: float = 0.01,
    r_cells: float = 2.2,
    n_steps: int = 100,
    mode: str = "gpu_hbm",
    port: str = "center",
    p_h: float = 1.5,
    export_stl: bool = True,
    record_every: int = 2,
) -> dict:
    """Optimize a 2.5D two-layer cold plate and compare against open & straight-fin baselines."""
    t_start = time.time()
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    h = length_m / nx
    k_solid = 167.0
    k_fluid = 0.6
    # Laminar parallel-plate constant-flux Nu = 5.385, D_h = 2 * H_ch (assumed)
    h_floor = 5.385 * k_fluid / (2.0 * channel_height_m)
    h_solid = k_solid / (0.5 * base_thickness_m + 0.5 * channel_height_m)

    props = FluidProps(
        mu=1.0e-3,
        rho_cp=4.18e6,
        k_fluid=k_fluid,
        k_solid=k_solid,
        alpha_min=12.0 * 1.0e-3 / (channel_height_m**2),
        alpha_max=2.5e7,
        q_alpha=0.05,
        p_k=3.0,
    )
    plate = TwoLayerProps(
        base_thickness_m=base_thickness_m,
        channel_height_m=channel_height_m,
        h_floor=h_floor,
        h_solid=h_solid,
        p_h=p_h,
    )
    bcs, t_fixed, t_val, (in_lo, in_hi, out_lo, out_hi) = _make_bcs(nx, ny, u_avg=u_avg, port=port)
    design = np.ones((nx, ny), dtype=bool)
    port_pad = max(2, nx // 24)
    design[:port_pad, in_lo:in_hi] = False
    design[-port_pad:, out_lo:out_hi] = False

    q_flux, chip_mask, chips, total_w = _chip_layout(nx, ny, h, mode)
    fp = _build_filter(nx, ny, r_cells)

    # Baselines: (1) open cavity (vf = 1.0), (2) best thin straight parallel micro-fins
    f_open = solve_stokes_brinkman(np.ones((nx, ny)), h, props, **bcs, q_alpha=1.0)
    t_open = solve_two_layer_cht(
        np.ones((nx, ny)), f_open, h, props, plate, q_flux=q_flux, t_fixed=t_fixed, t_val=t_val
    )
    open_dp = float(f_open.p[0, in_lo : in_hi + 1].mean())
    g_fin, f_fin, t_fin, fin_info = _best_straight_fin_baseline(
        nx,
        ny,
        h,
        props,
        plate,
        bcs,
        q_flux,
        t_fixed,
        t_val,
        design,
        chip_mask,
        in_lo,
        in_hi,
        max_dp_pa=max(open_dp * 4.5, 16.0),
    )

    c0 = t_open.compliance
    phi0 = f_open.dissipation
    dp_cap = dp_mult * f_open.dissipation

    x = np.full((nx, ny), 0.76, dtype=np.float64)
    x[~design] = 1.0
    dt_t = torch.tensor(design)
    state = None
    frames: list[dict] = []
    metrics: list[dict] = []
    print(
        f"[cold_plate] {mode}/{port} {nx}x{ny} ({total_w:.0f} W) | "
        f"open: Tb={t_open.T_base[:-1, :-1][chip_mask].mean():.2f}/"
        f"{t_open.T_base[:-1, :-1][chip_mask].max():.2f} K dp={open_dp:.1f} Pa | "
        f"best fins (n={fin_info['n_fins']}, vf={fin_info['vf_fluid']:.2f}): "
        f"Tb={fin_info['T_base_mean_K']:.2f}/{fin_info['T_base_max_K']:.2f} K "
        f"dp={fin_info['dp_Pa']:.1f} Pa",
        flush=True,
    )

    gam = x.copy()
    for it in range(n_steps):
        qa, beta = _schedule(it, n_steps)
        xt = torch.tensor(x, dtype=torch.float64, requires_grad=True)
        gt = torch.where(dt_t, fp(xt, beta), torch.ones_like(xt))
        gam = gt.detach().numpy()

        fl = solve_stokes_brinkman(gam, h, props, **bcs, q_alpha=qa)
        th = solve_two_layer_cht(
            gam, fl, h, props, plate, q_flux=q_flux, t_fixed=t_fixed, t_val=t_val
        )
        dg_t = two_layer_cht_sensitivity(gam, fl, th, h, props, plate, q_alpha=qa)
        dg_f = dissipation_sensitivity(gam, h, props, fl, q_alpha=qa)
        dobj_dg = (1.0 - phi_w) * (dg_t / c0) + phi_w * (dg_f / phi0)
        (dobj_dx,) = torch.autograd.grad(
            gt, xt, grad_outputs=torch.tensor(dobj_dg, dtype=torch.float64), retain_graph=True
        )
        vol = gt[dt_t].mean()
        (dvol_dx,) = torch.autograd.grad(vol, xt, retain_graph=True)
        (dphi_dx,) = torch.autograd.grad(
            gt, xt, grad_outputs=torch.tensor(dg_f / dp_cap, dtype=torch.float64)
        )
        g_vec = torch.tensor(
            [float(vol.detach()) / vf_fluid - 1.0, fl.dissipation / dp_cap - 1.0],
            dtype=torch.float64,
        )
        dg_vec = torch.stack([dvol_dx / vf_fluid, dphi_dx], dim=0)
        x_new, state = mma_update(
            torch.tensor(x, dtype=torch.float64),
            dobj_dx,
            g_vec,
            dg_vec,
            state,
            mask=dt_t,
            move=0.14,
        )
        x = x_new.numpy()

        dp_pa = float(fl.p[0, in_lo : in_hi + 1].mean())
        tm = float(th.T_base[:-1, :-1][chip_mask].mean())
        tx = float(th.T_base[:-1, :-1][chip_mask].max())
        metrics.append(
            {
                "it": it,
                "T_base_mean_K": tm,
                "T_base_max_K": tx,
                "dp_Pa": dp_pa,
                "vf_fluid": float(gam[design].mean()),
            }
        )
        if it % record_every == 0 or it == n_steps - 1:
            frames.append(
                {
                    "it": it,
                    "gamma": gam.astype(np.float32),
                    "u": fl.u.astype(np.float32),
                    "v": fl.v.astype(np.float32),
                    "T_base": th.T_base.astype(np.float32),
                    "T_fluid": th.T_fluid.astype(np.float32),
                }
            )
        if it % 20 == 0 or it == n_steps - 1:
            print(
                f"  it={it:3d} Tb={tm:.2f}/{tx:.2f} K dp={dp_pa:.1f} Pa "
                f"vf={gam[design].mean():.2f} beta={beta:.0f} t={time.time() - t_start:.1f}s",
                flush=True,
            )

    # Re-solve on sharp 0/1 cut with impermeable solid alpha_max
    g_bin = (gam >= 0.5).astype(np.float64)
    g_bin[~design] = 1.0
    fb = solve_stokes_brinkman(g_bin, h, props, **bcs, q_alpha=1.0)
    tb = solve_two_layer_cht(
        g_bin, fb, h, props, plate, q_flux=q_flux, t_fixed=t_fixed, t_val=t_val
    )

    stl_info = None
    if export_stl:
        stl_info = _export_stl(out_dir / "coldplate_3d.stl", g_bin < 0.5, h, plate)

    # Reynolds estimate at inlet (D_h = 2 * H_ch)
    re_inlet = float(1000.0 * u_avg * (2.0 * channel_height_m) / props.mu)
    summary = {
        "mode": mode,
        "port": port,
        "nx": nx,
        "ny": ny,
        "L_m": length_m,
        "h_m": h,
        "base_thickness_m": base_thickness_m,
        "channel_height_m": channel_height_m,
        "u_avg_m_s": u_avg,
        "Re_inlet_est": re_inlet,
        "total_W": total_w,
        "h_floor_W_m2K": h_floor,
        "h_solid_W_m2K": h_solid,
        "vf_fluid_target": vf_fluid,
        "vf_fluid_final": float(g_bin[design].mean()),
        "vf_fluid_fin_baseline": float(g_fin[design].mean()),
        "open_dp_Pa": float(f_open.p[0, in_lo : in_hi + 1].mean()),
        "open_T_base_mean_K": float(t_open.T_base[:-1, :-1][chip_mask].mean()),
        "open_T_base_max_K": float(t_open.T_base[:-1, :-1][chip_mask].max()),
        "fin_baseline": fin_info,
        "fin_dp_Pa": fin_info["dp_Pa"],
        "fin_T_base_mean_K": fin_info["T_base_mean_K"],
        "fin_T_base_max_K": fin_info["T_base_max_K"],
        "final_dp_Pa": float(fb.p[0, in_lo : in_hi + 1].mean()),
        "final_T_base_mean_K": float(tb.T_base[:-1, :-1][chip_mask].mean()),
        "final_T_base_max_K": float(tb.T_base[:-1, :-1][chip_mask].max()),
        "in_lo": in_lo,
        "in_hi": in_hi,
        "out_lo": out_lo,
        "out_hi": out_hi,
        "chips": chips,
        "stl": stl_info,
        "total_s": time.time() - t_start,
        "caveat": (
            "Steady laminar Stokes-Brinkman 2.5D two-layer CHT (assumed h_floor, Nu=5.385). "
            "No turbulence, inertia, buoyancy, or boiling. Not checked against a physical test."
        ),
    }
    np.savez_compressed(
        out_dir / "coldplate.npz",
        gamma_bin=g_bin.astype(np.float32),
        u_bin=fb.u.astype(np.float32),
        v_bin=fb.v.astype(np.float32),
        p_bin=fb.p.astype(np.float32),
        T_base_bin=tb.T_base.astype(np.float32),
        T_fluid_bin=tb.T_fluid.astype(np.float32),
        gamma_fin=g_fin.astype(np.float32),
        T_base_fin=t_fin.T_base.astype(np.float32),
        u_open=f_open.u.astype(np.float32),
        v_open=f_open.v.astype(np.float32),
        T_base_open=t_open.T_base.astype(np.float32),
        it=np.array([fr["it"] for fr in frames], dtype=np.int32),
        gamma_hist=np.stack([fr["gamma"] for fr in frames]),
        u_hist=np.stack([fr["u"] for fr in frames]),
        v_hist=np.stack([fr["v"] for fr in frames]),
        T_base_hist=np.stack([fr["T_base"] for fr in frames]),
        T_fluid_hist=np.stack([fr["T_fluid"] for fr in frames]),
    )
    (out_dir / "summary.json").write_text(
        json.dumps({"summary": summary, "metrics": metrics}, indent=2)
    )
    print(
        f"[cold_plate] FINAL: Tb={summary['final_T_base_mean_K']:.2f}/"
        f"{summary['final_T_base_max_K']:.2f} K dp={summary['final_dp_Pa']:.1f} Pa "
        f"vf={summary['vf_fluid_final']:.2f} ({summary['total_s']:.1f} s)",
        flush=True,
    )
    return summary


def main() -> None:
    ap = argparse.ArgumentParser(description="2.5D Stokes-Brinkman liquid cold plate optimizer")
    ap.add_argument("--out", type=Path, default=Path("build/coldplate"))
    ap.add_argument("--nx", type=int, default=96)
    ap.add_argument("--ny", type=int, default=96)
    ap.add_argument("--steps", type=int, default=100)
    ap.add_argument("--mode", choices=["gpu_hbm", "uniform"], default="gpu_hbm")
    ap.add_argument("--port", choices=["center", "diag"], default="center")
    ap.add_argument("--vf-fluid", type=float, default=0.52)
    ap.add_argument("--dp-mult", type=float, default=20.0)
    ap.add_argument("--r-cells", type=float, default=2.2)
    ap.add_argument("--u-avg", type=float, default=0.08)
    ap.add_argument("--no-stl", action="store_true")
    args = ap.parse_args()
    run_cold_plate(
        args.out,
        nx=args.nx,
        ny=args.ny,
        n_steps=args.steps,
        mode=args.mode,
        port=args.port,
        vf_fluid=args.vf_fluid,
        dp_mult=args.dp_mult,
        r_cells=args.r_cells,
        u_avg=args.u_avg,
        export_stl=not args.no_stl,
    )


if __name__ == "__main__":
    main()
