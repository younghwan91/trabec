import torch

from trabec.examples.drone_frame.geometry import FrameParams, build_frame
from trabec.topopt.density import physical_density, simp, volume_fraction

R, BETA = 7.0, 4.0


def domain():
    return build_frame(FrameParams(), h_mm=6.0).domain


def test_solid_and_void_are_enforced():
    d = domain()
    for v in (0.0, 0.37, 1.0):
        rho = physical_density(torch.full(d.design.shape, v, dtype=torch.float64), d, R, BETA)
        assert (rho[d.solid] == 1).all()
        assert (rho[d.void] == 0).all()


def test_filter_preserves_a_constant():
    d = domain()
    x = torch.full(d.design.shape, 0.4, dtype=torch.float64)
    rho = physical_density(x, d, R, beta=1e-6)  # beta -> 0: projection is the identity
    # away from solid cells and the envelope boundary the filtered field is still 0.4
    k = int(R // d.h_mm)
    near = torch.nn.functional.max_pool3d(
        (d.solid | d.void).double()[None, None], 2 * k + 1, stride=1, padding=k
    )[0, 0]
    interior = d.design & (near == 0)
    assert interior.sum() > 0
    assert torch.allclose(rho[interior], torch.full_like(rho[interior], 0.4), atol=1e-6)


def test_projection_sharpens():
    d = domain()
    g = torch.Generator().manual_seed(0)
    x = torch.rand(d.design.shape, generator=g, dtype=torch.float64)

    def grey(beta):
        rho = physical_density(x, d, R, beta)[d.design]
        return ((rho > 0.1) & (rho < 0.9)).sum().item()

    assert grey(8.0) < grey(1.0)


def test_gradient_matches_finite_difference():
    d = domain()
    g = torch.Generator().manual_seed(1)
    x = torch.rand(d.design.shape, generator=g, dtype=torch.float64)
    w = torch.rand(d.design.shape, generator=g, dtype=torch.float64)
    x.requires_grad_(True)
    (grad,) = torch.autograd.grad((w * physical_density(x, d, R, 3.0)).sum(), x)

    idx = d.design.nonzero()
    cells = idx[torch.randperm(len(idx), generator=g)[:8]]
    eps = 1e-6
    for i, j, k in cells.tolist():
        xp, xm = x.detach().clone(), x.detach().clone()
        xp[i, j, k] += eps
        xm[i, j, k] -= eps
        fp = (w * physical_density(xp, d, R, 3.0)).sum()
        fm = (w * physical_density(xm, d, R, 3.0)).sum()
        fd = ((fp - fm) / (2 * eps)).item()
        assert abs(fd) > 1e-8, "finite difference is zero: the check would be vacuous"
        assert abs(grad[i, j, k].item() - fd) <= 1e-6 * abs(fd)


def test_simp_and_volume_fraction():
    d = domain()
    rho = torch.zeros(d.design.shape, dtype=torch.float64)
    rho[d.design] = 0.5
    assert abs(volume_fraction(rho, d).item() - 0.5) < 1e-12
    E = simp(torch.tensor([0.0, 1.0], dtype=torch.float64), 1900.0, 0.19)
    assert torch.allclose(E, torch.tensor([0.19, 1900.0], dtype=torch.float64))


def test_beta_zero_is_the_plain_filter():
    d = domain()
    x = torch.full(d.design.shape, 0.4, dtype=torch.float64)
    rho = physical_density(x, d, R, beta=0.0)
    assert torch.isfinite(rho).all()
    assert (rho[d.design] > 0).all() and (rho[d.design] <= 1).all()


def test_sparse_hat_filter_matches_conv3d_and_reach_zero():
    """The in-place sparse-tap filter matches F.conv3d in forward and backward to rounding,
    and reach == 0 (radius < h) returns the field unchanged."""
    from trabec.topopt.density import _hat_kernel, _hat_taps, _smooth

    d = domain()
    g = torch.Generator().manual_seed(7)
    x = torch.rand(d.design.shape, generator=g, dtype=torch.float64, requires_grad=True)
    w = torch.rand(d.design.shape, generator=g, dtype=torch.float64)
    reach, taps = _hat_taps(18.0, d.h_mm)
    y_new = _smooth(x, reach, taps)
    (g_new,) = torch.autograd.grad((w * y_new).sum(), x)

    ker = _hat_kernel(18.0, d.h_mm, x)
    y_ref = torch.nn.functional.conv3d(x[None, None], ker, padding=ker.shape[-1] // 2)[0, 0]
    (g_ref,) = torch.autograd.grad((w * y_ref).sum(), x)
    assert torch.allclose(y_new, y_ref, rtol=0, atol=1e-13)
    assert torch.allclose(g_new, g_ref, rtol=0, atol=1e-13)

    r0, t0 = _hat_taps(0.5 * d.h_mm, d.h_mm)
    assert r0 == 0
    assert torch.equal(_smooth(x.detach(), r0, t0), x.detach())
