import math

import pytest
import torch

from trabec.problem.loads import direction_moments, nodes_of, plane_nodes, require_nodes


def gen(seed: int) -> torch.Generator:
    return torch.Generator().manual_seed(seed)


def test_direction_moments_match_sampling():
    m, c = direction_moments(0.7, math.radians(45))
    t = 0.7 + math.radians(45) * torch.randn(400_000, dtype=torch.float64, generator=gen(0))
    s = torch.stack([t.cos(), t.sin()], 1)
    assert (m - s.mean(0)).abs().max() < 5e-3 and (c - torch.cov(s.T)).abs().max() < 5e-3


def test_direction_moments_zero_sigma_is_deterministic():
    m, c = direction_moments(0.7, 0.0)
    assert torch.allclose(m, torch.tensor([math.cos(0.7), math.sin(0.7)], dtype=torch.float64))
    assert c.abs().max() < 1e-15


def test_plane_nodes_take_one_face_of_one_layer():
    cells = torch.zeros(4, 3, 5, dtype=torch.bool)
    cells[1, 1, 2] = True
    cells[2, 1, 3] = True  # another layer: ignored
    top = plane_nodes(cells, 2, "top")
    bottom = plane_nodes(cells, 2, "bottom")
    assert top.shape == (5, 4, 6)
    assert top.sum() == 4 and top[:, :, 3].sum() == 4 and top[1:3, 1:3, 3].all()
    assert bottom.sum() == 4 and bottom[1:3, 1:3, 2].all()
    assert not (top & ~nodes_of(cells)).any()


def test_require_nodes_names_the_empty_load():
    mask = torch.zeros(2, 2, 2, dtype=torch.bool)
    with pytest.raises(ValueError, match="'tip'"):
        require_nodes(mask, "tip")
    mask[0, 0, 0] = True
    assert require_nodes(mask, "tip") is mask


def _block(nx=8, ny=4, nz=2, h=2.0):
    from trabec.problem.domain import node_coords

    return node_coords((nx, ny, nz), h, (0.0, 0.0, 0.0)), (nx + 1, ny + 1, nz + 1)


def _mass_masks(shape):
    """Three lumped masses on the top face: two end corners and the middle of one side."""
    out = []
    for i, j in ((0, 0), (shape[0] - 1, 0), (shape[0] // 2, shape[1] - 1)):
        m = torch.zeros(shape, dtype=torch.bool)
        m[i, j, -1] = True
        out.append(m)
    return out


def test_inertia_relief_balances_force_and_moment():
    from trabec.problem.loads import inertia_relief, resultants

    coords, shape = _block()
    F = torch.randn(5, 3, *shape, generator=gen(3), dtype=torch.float64)
    F[0] = 0.0
    F[0, 2, 0, 0, 0] = 1.0  # one point load far from the masses
    out = inertia_relief(F, _mass_masks(shape), [1.0, 2.0, 0.5], coords)
    assert out.shape == F.shape and out.dtype == torch.float64
    scale = F.abs().sum(dim=(1, 2, 3, 4)) * (1.0 + max(float(c.abs().max()) for c in coords))
    for about in (torch.zeros(3, dtype=torch.float64), torch.tensor([3.0, -1.0, 7.0]).double()):
        res = resultants(out, coords, about)
        assert (res.abs().max(dim=1).values <= 1e-10 * scale).all()
    # only the mass nodes change
    changed = (out != F).any(dim=(0, 1))
    assert not (changed & ~torch.stack(_mass_masks(shape)).any(0)).any()


def test_inertia_relief_rejects_bad_masses():
    from trabec.problem.loads import inertia_relief

    coords, shape = _block()
    F = torch.zeros(1, 3, *shape, dtype=torch.float64)
    line = _mass_masks(shape)[:2]  # two point masses: a line, no unique rotation
    with pytest.raises(ValueError, match="one line"):
        inertia_relief(F, line, [1.0, 1.0], coords)
    with pytest.raises(ValueError, match="positive"):
        inertia_relief(F, _mass_masks(shape), [1.0, 0.0, 1.0], coords)
    with pytest.raises(ValueError, match="elastic"):
        inertia_relief(F[:, :1], _mass_masks(shape), [1.0, 1.0, 1.0], coords)


@pytest.mark.parametrize("axis", [0, 1, 2])
def test_couple_about_axis_is_a_pure_one_n_mm_couple(axis):
    from trabec.problem.loads import couple_about_axis, resultants

    coords, shape = _block()  # nodes 9 x 5 x 3 at h 2: x 0..16, y 0..8, z 0..4
    nodes = torch.zeros(shape, dtype=torch.bool)
    face = [slice(None)] * 3
    face[axis] = -1  # the face across the axis
    nodes[tuple(face)] = True
    about = (8.0, 4.0, 4.0)  # a node of every such face lies on the axis
    F = couple_about_axis(nodes, coords, about, axis)
    assert F.shape == (3, *shape) and F.dtype == torch.float64
    res = resultants(F[None], coords, torch.tensor(about, dtype=torch.float64))[0]
    assert res[:3].abs().max() < 1e-12 and abs(float(res[3 + axis]) - 1.0) < 1e-12
    assert not F[axis].any()  # tangential: nothing along the axis
    assert not (F.ne(0).any(dim=0) & ~nodes).any()
    on_axis = [4, 2, 2]
    on_axis[axis] = shape[axis] - 1
    assert not F[(slice(None), *on_axis)].any()  # the node on the axis takes nothing


def test_a_couple_without_moment_is_refused():
    from trabec.problem.loads import couple_about_axis

    coords, shape = _block()
    line = torch.zeros(shape, dtype=torch.bool)
    line[4, 2, :] = True  # every node on the z axis through (8, 4)
    with pytest.raises(ValueError, match="no moment"):
        couple_about_axis(line, coords, (8.0, 4.0, 0.0), 2)
    one = line.clone()
    one[0, 0, 0] = True  # one node off the line: its force is its own mean, nothing is left
    with pytest.raises(ValueError, match="no moment"):
        couple_about_axis(one, coords, (8.0, 4.0, 0.0), 2)


def test_three_node_clamp_is_an_l_on_the_top_face():
    from trabec.problem.loads import three_node_clamp

    cells = torch.zeros(5, 5, 4, dtype=torch.bool)
    cells[1:4, 1:4, 1:3] = True
    nodes = three_node_clamp(cells)
    assert nodes.shape == (6, 6, 5) and int(nodes.sum()) == 3
    ii, jj, kk = torch.nonzero(nodes, as_tuple=True)
    assert set(kk.tolist()) == {3}  # the top face of the top layer
    assert sorted(zip(ii.tolist(), jj.tolist(), strict=True)) == [(2, 2), (2, 3), (3, 2)]
    assert not (nodes & ~nodes_of(cells)).any()
    with pytest.raises(ValueError, match="clamp"):
        three_node_clamp(torch.zeros_like(cells))


def test_compliance_under_inertia_relief_does_not_depend_on_the_clamp():
    """A free beam: loads balanced by its lumped masses, held by a three-node clamp at one end
    or the other. The clamp carries next to no reaction, so f.u barely moves."""
    from trabec.fem.element import hex8_ke
    from trabec.fem.solve import solve
    from trabec.problem.loads import inertia_relief, three_node_clamp

    nx, ny, nz, h = 12, 4, 4, 2.0
    coords, shape = _block(nx, ny, nz, h)
    F = torch.zeros(2, 3, *shape, dtype=torch.float64)
    F[0, 2, nx // 2, :, -1] = 1.0 / (ny + 1)  # a line load across the middle of the top
    F[1, 1, nx, 0, 0] = 1.0  # a sideways point load at one end
    masses = torch.zeros(shape, dtype=torch.bool)
    masses[:, :, 0] = True  # mass spread over the whole bottom face
    Fb = inertia_relief(F, [masses], [1.0], coords)
    E = torch.full((nx, ny, nz), 1000.0, dtype=torch.float64)
    ke = hex8_ke(0.3)
    comp = []
    for end in (slice(0, 1), slice(nx - 1, nx)):
        cells = torch.zeros(nx, ny, nz, dtype=torch.bool)
        cells[end] = True
        fixed = three_node_clamp(cells)
        r = solve(E, Fb, fixed, ke, h, tol=1e-12, max_iter=20000)
        assert r.converged
        comp.append((Fb * r.u).sum(dim=(1, 2, 3, 4)))
    rel = ((comp[0] - comp[1]).abs() / comp[1].abs()).max()
    assert rel < 1e-3, float(rel)
