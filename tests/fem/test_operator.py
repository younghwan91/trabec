import pytest
import torch

from trabec.fem.element import LOCAL_OFFSETS, hex8_ke
from trabec.fem.operator import apply_K, cross_energy, diag_K

NU = 0.35


def no_fixed(shape):
    return torch.zeros(*(s + 1 for s in shape), dtype=torch.bool)


def coords(shape, h, offset, dtype):
    axes = [offset + h * torch.arange(s + 1, dtype=torch.float64) for s in shape]
    return torch.stack(torch.meshgrid(*axes, indexing="ij")).to(dtype)  # (3, ...)


def rigid_modes(shape, offset, dtype, h=3.0, theta=1e-3):
    x = coords(shape, h, offset, torch.float64)
    modes = []
    for c in range(3):
        u = torch.zeros_like(x)
        u[c] = 1.0
        modes.append(u)
    for c in range(3):
        axis = torch.zeros(3, 1, 1, 1, dtype=torch.float64)
        axis[c] = theta
        modes.append(torch.cross(axis.expand_as(x), x, dim=0))
    return [m.to(dtype) for m in modes]


def test_ke_is_symmetric_with_six_rigid_modes():
    ke = hex8_ke(NU)
    assert torch.allclose(ke, ke.T, atol=1e-14)
    ev = torch.linalg.eigvalsh(ke)
    assert (ev < 1e-12).sum() == 6
    assert ev[6] > 1e-3


@pytest.mark.parametrize("dtype,tol", [(torch.float64, 1e-12), (torch.float32, 1e-5)])
def test_rigid_body_modes_give_no_force(dtype, tol):
    shape = (24, 16, 8)
    ke = hex8_ke(NU, dtype)
    for u in rigid_modes(shape, 1e3, dtype):
        f = apply_K(u, torch.ones(shape, dtype=dtype), ke, 3.0, no_fixed(shape))
        assert f.abs().max() <= tol * u.abs().max()


def test_operator_is_symmetric():
    g = torch.Generator().manual_seed(0)
    shape = (5, 4, 3)
    ke = hex8_ke(NU)
    E = 1e-4 + (1 - 1e-4) * torch.rand(shape, generator=g, dtype=torch.float64)
    fixed = torch.rand(*(s + 1 for s in shape), generator=g) < 0.2
    u = torch.randn(3, 6, 5, 4, generator=g, dtype=torch.float64)
    v = torch.randn(3, 6, 5, 4, generator=g, dtype=torch.float64)
    a = (u * apply_K(v, E, ke, 2.0, fixed)).sum()
    b = (v * apply_K(u, E, ke, 2.0, fixed)).sum()
    assert abs(a - b) <= 1e-10 * abs(a)


def test_fixed_dofs_are_identity_and_decoupled():
    g = torch.Generator().manual_seed(1)
    shape = (4, 3, 3)
    ke = hex8_ke(NU)
    E = torch.rand(shape, generator=g, dtype=torch.float64) + 0.1
    fixed = torch.zeros(5, 4, 4, dtype=torch.bool)
    fixed[0] = True
    u = torch.randn(3, 5, 4, 4, generator=g, dtype=torch.float64)
    f = apply_K(u, E, ke, 1.5, fixed)
    assert torch.equal(f[:, fixed], u[:, fixed])
    u2 = u.clone()
    u2[:, fixed] += 5.0
    f2 = apply_K(u2, E, ke, 1.5, fixed)
    assert torch.allclose(f2[:, ~fixed], f[:, ~fixed], atol=1e-12)


def test_uniform_strain_patch():
    shape, h = (6, 5, 4), 2.0
    ke = hex8_ke(NU)
    x = coords(shape, h, 0.0, torch.float64)
    eps = torch.tensor([[1e-3, 2e-4, -3e-4], [2e-4, -5e-4, 4e-4], [-3e-4, 4e-4, 7e-4]])
    u = torch.einsum("ij,j...->i...", eps.double(), x)
    f = apply_K(u, torch.full(shape, 0.7, dtype=torch.float64), ke, h, no_fixed(shape))
    interior = f[:, 1:-1, 1:-1, 1:-1]
    assert interior.abs().max() <= 1e-10 * f.abs().max()


def test_energy_matches_operator():
    g = torch.Generator().manual_seed(2)
    shape, h = (5, 4, 3), 2.5
    ke = hex8_ke(NU)
    E = torch.rand(shape, generator=g, dtype=torch.float64) + 0.1
    u = torch.randn(3, 6, 5, 4, generator=g, dtype=torch.float64)
    e = (E * cross_energy(u, u, ke, h)).sum()
    w = (u * apply_K(u, E, ke, h, no_fixed(shape))).sum()
    assert abs(e - w) <= 1e-10 * abs(w)


def test_batch_matches_single():
    g = torch.Generator().manual_seed(3)
    shape = (4, 3, 3)
    ke = hex8_ke(NU)
    E = torch.rand(shape, generator=g, dtype=torch.float64) + 0.1
    fixed = torch.rand(5, 4, 4, generator=g) < 0.2
    u = torch.randn(5, 3, 5, 4, 4, generator=g, dtype=torch.float64)
    fb = apply_K(u, E, ke, 1.0, fixed)
    for i in range(5):
        assert torch.allclose(fb[i], apply_K(u[i], E, ke, 1.0, fixed), atol=1e-13)


def test_diag_matches_operator_columns():
    g = torch.Generator().manual_seed(4)
    shape = (3, 2, 2)
    ke = hex8_ke(NU)
    E = torch.rand(shape, generator=g, dtype=torch.float64) + 0.1
    fixed = torch.zeros(4, 3, 3, dtype=torch.bool)
    fixed[0, 0, 0] = True
    d = diag_K(E, ke, 2.0, fixed)
    for idx in [(0, 1, 1, 1), (2, 3, 2, 2), (1, 0, 0, 0), (1, 2, 1, 0)]:
        e = torch.zeros(3, 4, 3, 3, dtype=torch.float64)
        e[idx] = 1.0
        assert abs(apply_K(e, E, ke, 2.0, fixed)[idx] - d[idx]) < 1e-12


# --- known-value tests -------------------------------------------------------------------------


def lame(E, nu):
    return E * nu / ((1 + nu) * (1 - 2 * nu)), E / (2 * (1 + nu))


def strain_field(eps_voigt, shape, h):
    """u = eps . x for engineering voigt strain (xx, yy, zz, yz, xz, xy)."""
    exx, eyy, ezz, gyz, gxz, gxy = eps_voigt
    eps = torch.tensor(
        [[exx, gxy / 2, gxz / 2], [gxy / 2, eyy, gyz / 2], [gxz / 2, gyz / 2, ezz]],
        dtype=torch.float64,
    )
    x = coords(shape, h, 0.0, torch.float64)
    return torch.einsum("ij,j...->i...", eps, x)


def voigt_D(E, nu):
    lam, mu = lame(E, nu)
    D = torch.zeros(6, 6, dtype=torch.float64)
    D[:3, :3] = lam
    for i in range(3):
        D[i, i] = lam + 2 * mu
        D[3 + i, 3 + i] = mu
    return D


@pytest.mark.parametrize(
    "eps_voigt", [(1e-3, 0, 0, 0, 0, 0), (0, 0, 0, 0, 0, 2e-3), (1e-3, -2e-4, 5e-4, 1e-3, 0, 4e-4)]
)
def test_uniform_strain_energy_absolute_value(eps_voigt):
    shape, h, E0 = (3, 4, 2), 3.0, 1900.0
    ke = hex8_ke(NU)
    u = strain_field(eps_voigt, shape, h)
    E = torch.full(shape, E0, dtype=torch.float64)
    total = (E * cross_energy(u, u, ke, h)).sum()
    eps = torch.tensor(eps_voigt, dtype=torch.float64)
    volume = (shape[0] * shape[1] * shape[2]) * h**3
    assert abs(total - eps @ voigt_D(E0, NU) @ eps * volume) <= 1e-10 * abs(total)
    w = (u * apply_K(u, E, ke, h, no_fixed(shape))).sum()
    assert abs(w - total) <= 1e-10 * abs(total)


def test_single_element_ke_known_values():
    ke = hex8_ke(NU)
    lam, mu = lame(1.0, NU)
    unit = (1, 1, 1)

    # node field (3, 2, 2, 2) -> local dof 3*a + c with a = ix + 2*iy + 4*iz
    def local(u):
        return torch.stack([u[:, ix, iy, iz] for ix, iy, iz in LOCAL_OFFSETS]).reshape(24)

    uxx = local(strain_field((1, 0, 0, 0, 0, 0), unit, 1.0))
    uxy = local(strain_field((0, 0, 0, 0, 0, 1), unit, 1.0))  # u_x = y
    assert abs(uxx @ ke @ uxx - (lam + 2 * mu)) <= 1e-12
    assert abs(uxy @ ke @ uxy - mu) <= 1e-12


def test_local_offsets_order():
    assert len(LOCAL_OFFSETS) == 8
    for a, (ix, iy, iz) in enumerate(LOCAL_OFFSETS):
        assert a == ix + 2 * iy + 4 * iz


def test_patch_boundary_forces_match_traction():
    shape, h, E0 = (4, 3, 5), 3.0, 1900.0
    ke = hex8_ke(NU)
    lam, mu = lame(E0, NU)
    e = 1e-3
    u = strain_field((e, 0, 0, 0, 0, 0), shape, h)
    f = apply_K(u, torch.full(shape, E0, dtype=torch.float64), ke, h, no_fixed(shape))
    assert f[:, 1:-1, 1:-1, 1:-1].abs().max() <= 1e-10 * f.abs().max()
    ly, lz = shape[1] * h, shape[2] * h
    lx = shape[0] * h
    sxx, syy = (lam + 2 * mu) * e, lam * e
    assert abs(f[0, -1].sum() - sxx * ly * lz) <= 1e-9 * sxx * ly * lz
    assert abs(f[0, 0].sum() + sxx * ly * lz) <= 1e-9 * sxx * ly * lz
    assert abs(f[1, :, -1].sum() - syy * lx * lz) <= 1e-9 * syy * lx * lz
    assert abs(f[2, :, :, -1].sum() - syy * lx * ly) <= 1e-9 * syy * lx * ly


def test_patch_boundary_forces_match_shear_traction():
    """Pure shear gamma_xy: interior forces vanish and each face carries tau = mu gamma along the
    other axis (x faces along y, y faces along x), and nothing normal to it."""
    shape, h, E0 = (4, 3, 5), 3.0, 1900.0
    ke = hex8_ke(NU)
    _, mu = lame(E0, NU)
    g = 2e-3
    u = strain_field((0, 0, 0, 0, 0, g), shape, h)
    f = apply_K(u, torch.full(shape, E0, dtype=torch.float64), ke, h, no_fixed(shape))
    assert f[:, 1:-1, 1:-1, 1:-1].abs().max() <= 1e-10 * f.abs().max()
    lx, ly, lz = (n * h for n in shape)
    tau = mu * g
    for face, area in ((f[1, -1], ly * lz), (f[0, :, -1], lx * lz)):
        assert abs(face.sum() - tau * area) <= 1e-9 * tau * area
    for face, area in ((f[1, 0], ly * lz), (f[0, :, 0], lx * lz)):
        assert abs(face.sum() + tau * area) <= 1e-9 * tau * area
    # no normal traction on any face, no shear on the z faces
    assert abs(f[0, -1].sum()) <= 1e-9 * tau * ly * lz
    assert abs(f[2, :, :, -1].sum()) <= 1e-9 * tau * lx * ly


def test_cross_energy_rejects_batched_input():
    ke = hex8_ke(NU)
    u = torch.zeros(2, 3, 3, 3, 3, dtype=torch.float64)
    with pytest.raises(ValueError, match="unbatched"):
        cross_energy(u, u, ke, 1.0)


def test_touched_nodes_matches_the_load_rule():
    # L6: `touched_nodes` and `trabec.problem.loads.nodes_of` are two copies of one rule (loads
    # cannot import it yet: trabec.problem is edited elsewhere). Pin that they agree.
    from trabec.fem.operator import touched_nodes
    from trabec.problem.loads import nodes_of

    g = torch.Generator().manual_seed(0)
    for shape in ((5, 4, 3), (1, 1, 1), (7, 2, 6)):
        active = torch.rand(shape, generator=g) < 0.3
        assert torch.equal(touched_nodes(active), nodes_of(active))
