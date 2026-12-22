import pytest
import torch

from trabec.topopt.extrude import extrude, extrude_adjoint


def _x2d(shape, seed=0):
    return torch.rand(shape, generator=torch.Generator().manual_seed(seed), dtype=torch.float64)


@pytest.mark.parametrize("axis", [0, 1, 2])
def test_extrude_repeats_the_field_along_the_axis(axis):
    x2d = _x2d((4, 5))
    x3d = extrude(x2d, axis, 3)
    shape = [4, 5]
    shape.insert(axis, 3)
    assert x3d.shape == tuple(shape) and x3d.dtype == x2d.dtype
    for i in range(3):
        assert torch.equal(x3d.select(axis, i), x2d)


@pytest.mark.parametrize("axis", [0, 1, 2])
def test_adjoint_is_the_sum_along_the_axis_and_passes_the_dot_product_test(axis):
    x2d = _x2d((4, 5), seed=1)
    y3d = torch.randn(extrude(x2d, axis, 6).shape, generator=torch.Generator().manual_seed(2),
                      dtype=torch.float64)  # fmt: skip
    g2d = extrude_adjoint(y3d, axis)
    assert torch.allclose(g2d, y3d.sum(dim=axis), rtol=0, atol=0)
    # <E x, y> = <x, E^T y>
    lhs = (extrude(x2d, axis, 6) * y3d).sum()
    rhs = (x2d * g2d).sum()
    assert torch.allclose(lhs, rhs, rtol=1e-13, atol=0)


@pytest.mark.parametrize("axis", [0, 1, 2])
def test_chain_rule_through_extrude_matches_finite_differences(axis):
    """d f(extrude(x)) / dx = extrude_adjoint(df/dx3d), checked against central differences."""
    x2d = _x2d((3, 4), seed=3)
    w = torch.rand(extrude(x2d, axis, 5).shape, generator=torch.Generator().manual_seed(4),
                   dtype=torch.float64)  # fmt: skip

    def f3(x3d):
        return (w * x3d**3).sum()

    x3d = extrude(x2d, axis, 5)
    grad3 = 3 * w * x3d**2  # df/dx3d, as an FEM sensitivity would be given
    grad2 = extrude_adjoint(grad3, axis)
    delta = 1e-4  # central differences of a cubic: truncation error w * delta^2 <= 1e-8
    for flat in range(x2d.numel()):
        e = torch.zeros_like(x2d).flatten()
        e[flat] = delta
        e = e.view_as(x2d)
        fd = (f3(extrude(x2d + e, axis, 5)) - f3(extrude(x2d - e, axis, 5))) / (2 * delta)
        assert abs(float(fd - grad2.flatten()[flat])) <= 1e-7
    # autograd through extrude gives the same
    xg = x2d.clone().requires_grad_(True)
    (auto,) = torch.autograd.grad(f3(extrude(xg, axis, 5)), xg)
    assert torch.allclose(auto, grad2, rtol=1e-14, atol=0)
    assert torch.autograd.gradcheck(lambda x: extrude(x, axis, 5), (xg,))


@pytest.mark.parametrize(("ndim", "axis", "n", "match"), [
    (2, 3, 2, "axis"), (2, -1, 2, "axis"), (2, 0, 0, "n"), (3, 0, 2, "2D"),
])  # fmt: skip
def test_bad_arguments_are_rejected(ndim, axis, n, match):
    x = torch.zeros((2,) * ndim, dtype=torch.float64)
    with pytest.raises(ValueError, match=match):
        extrude(x, axis, n)


def test_adjoint_rejects_a_bad_axis():
    with pytest.raises(ValueError, match="axis"):
        extrude_adjoint(torch.zeros(2, 2, 2), 3)
