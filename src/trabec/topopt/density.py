"""Density filter, Heaviside projection, SIMP interpolation and volume fraction."""

from __future__ import annotations

import torch
import torch.nn.functional as F

from trabec.problem.domain import Domain


def _hat_kernel(radius_mm: float, h_mm: float, like: torch.Tensor) -> torch.Tensor:
    """Linear hat weights max(0, 1 - d / radius) on the cell grid, shape (1, 1, k, k, k)."""
    reach = int(radius_mm // h_mm)
    offs = torch.arange(-reach, reach + 1, dtype=like.dtype, device=like.device) * h_mm
    d = torch.sqrt(offs[:, None, None] ** 2 + offs[None, :, None] ** 2 + offs[None, None, :] ** 2)
    return (1.0 - d / radius_mm).clamp(min=0.0)[None, None]


def _smooth(field: torch.Tensor, kernel: torch.Tensor) -> torch.Tensor:
    pad = kernel.shape[-1] // 2
    return F.conv3d(field[None, None], kernel, padding=pad)[0, 0]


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
    kernel = _hat_kernel(radius_mm, domain.h_mm, x)
    num = _smooth(source * active, kernel)
    den = _smooth(active, kernel).clamp(min=1e-12)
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
