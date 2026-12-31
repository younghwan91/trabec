"""Density filter, Heaviside projection, SIMP interpolation and volume fraction."""

from __future__ import annotations

from functools import lru_cache

import torch
import torch.nn.functional as F

from trabec.problem.domain import Domain


@lru_cache(maxsize=64)
def _hat_taps(radius_mm: float, h_mm: float) -> tuple[int, tuple[tuple[int, int, int, float], ...]]:
    """Reach in cells and nonzero (dx, dy, dz, weight) taps of the radial hat kernel.

    Only taps with ``1 - d / radius > 0`` are kept (e.g. 93 of 343 at ``radius = 3 h``), and the
    tuple is cached across steps.
    """
    reach = int(radius_mm // h_mm)
    if reach <= 0:
        return 0, ((0, 0, 0, 1.0),)
    offs = torch.arange(-reach, reach + 1, dtype=torch.float64) * h_mm
    d = torch.sqrt(offs[:, None, None] ** 2 + offs[None, :, None] ** 2 + offs[None, None, :] ** 2)
    w3 = (1.0 - d / radius_mm).clamp(min=0.0)
    taps = tuple(
        (ix - reach, iy - reach, iz - reach, float(w3[ix, iy, iz]))
        for ix in range(w3.shape[0])
        for iy in range(w3.shape[1])
        for iz in range(w3.shape[2])
        if float(w3[ix, iy, iz]) > 0.0
    )
    return reach, taps


def _shift_sum(
    field: torch.Tensor, reach: int, taps: tuple[tuple[int, int, int, float], ...]
) -> torch.Tensor:
    """Apply the symmetric radial hat filter with zero-padding and in-place accumulation."""
    if reach <= 0:
        return field.clone()
    nx, ny, nz = field.shape
    padded = F.pad(field, (reach, reach, reach, reach, reach, reach))
    out = torch.zeros_like(field)
    for dx, dy, dz, w in taps:
        out.add_(
            padded[
                reach + dx : reach + dx + nx,
                reach + dy : reach + dy + ny,
                reach + dz : reach + dz + nz,
            ],
            alpha=w,
        )
    return out


class _HatFilterFn(torch.autograd.Function):
    """Self-adjoint hat convolution without keeping every shifted copy on the autograd tape."""

    @staticmethod
    def forward(
        ctx, field: torch.Tensor, reach: int, taps: tuple[tuple[int, int, int, float], ...]
    ) -> torch.Tensor:
        ctx.reach = reach
        ctx.taps = taps
        return _shift_sum(field, reach, taps)

    @staticmethod
    def backward(ctx, grad_output: torch.Tensor):
        # The radial hat kernel is symmetric about 0, so its adjoint equals itself.
        return _shift_sum(grad_output, ctx.reach, ctx.taps), None, None


def _hat_kernel(radius_mm: float, h_mm: float, like: torch.Tensor) -> torch.Tensor:
    """Linear hat weights max(0, 1 - d / radius) on the cell grid, shape (1, 1, k, k, k)."""
    reach = int(radius_mm // h_mm)
    offs = torch.arange(-reach, reach + 1, dtype=like.dtype, device=like.device) * h_mm
    d = torch.sqrt(offs[:, None, None] ** 2 + offs[None, :, None] ** 2 + offs[None, None, :] ** 2)
    return (1.0 - d / radius_mm).clamp(min=0.0)[None, None]


def _smooth(field: torch.Tensor, reach: int, taps: tuple[tuple[int, int, int, float], ...]):
    return _HatFilterFn.apply(field, reach, taps)


def physical_density(
    x: torch.Tensor, domain: Domain, radius_mm: float, beta: float, eta: float = 0.5
) -> torch.Tensor:
    """Filtered and projected density; solid cells are 1 and void cells 0.

    The hat filter is normalised over active (design or solid) cells, so void cells carry no
    weight and a constant design field stays constant. Solid cells enter the filter as 1.
    """
    design, solid, void = (m.to(x.device) for m in (domain.design, domain.solid, domain.void))
    active = (design | solid).to(x.dtype)
    source = torch.where(design, x, solid.to(x.dtype))
    reach, taps = _hat_taps(float(radius_mm), float(domain.h_mm))
    num = _smooth(source * active, reach, taps)
    with torch.no_grad():
        den = _shift_sum(active, reach, taps).clamp(min=1e-12)
    xf = (num / den).clamp(0.0, 1.0)

    if beta < 1e-9:  # the projection tends to the identity as beta -> 0 (and is 0/0 at 0)
        rho = xf
    else:
        t_eta = torch.tanh(torch.tensor(beta * eta, dtype=x.dtype, device=x.device))
        t_one = torch.tanh(torch.tensor(beta * (1.0 - eta), dtype=x.dtype, device=x.device))
        rho = (t_eta + torch.tanh(beta * (xf - eta))) / (t_eta + t_one)

    rho = torch.where(solid, torch.ones_like(rho), rho)
    return torch.where(void, torch.zeros_like(rho), rho)


def simp(rho: torch.Tensor, E0: float, Emin: float, p: float = 3.0) -> torch.Tensor:
    """SIMP modulus E(rho) = Emin + rho^p (E0 - Emin)."""
    return Emin + rho**p * (E0 - Emin)


def volume_fraction(rho: torch.Tensor, domain: Domain) -> torch.Tensor:
    """Mean density over the design cells."""
    return rho[domain.design].mean()
