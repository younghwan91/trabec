import math

import pytest
import torch

from tests.examples.drone_frame.helpers import DEFAULT, drone_params, gen, z_moment_about_centre
from trabec.examples import load_problem
from trabec.examples.drone_frame.geometry import (
    MOTOR_SIGNS,
    FrameParams,
    build_frame,
    frame_anchors,
)
from trabec.examples.drone_frame.loads import MassParams, applied_loads, load_basis
from trabec.problem.domain import cell_centres, node_coords
from trabec.problem.loads import (
    direction_moments,
    nodes_of,
    plane_nodes,
    resultants,
    three_node_clamp,
)


def test_basis_has_17_unit_loads():
    f = build_frame(FrameParams(), 3.0)
    b, F = load_basis(f), applied_loads(f)
    assert b.F.shape[0] == 17 and len(b.names) == 17 and F.shape == b.F.shape
    assert b.F.dtype == torch.float64 and F.dtype == torch.float64
    for n in ("thrust_0", "foot_3"):
        assert torch.isclose(F[b.names.index(n), 2].sum(), torch.tensor(1.0, dtype=F.dtype))
    fx = F[b.names.index("crash_2_x")]
    assert torch.isclose(fx[0].sum(), torch.tensor(1.0, dtype=fx.dtype)) and fx[1:].abs().sum() == 0


def _mass_nodes(frame):
    anchors = frame_anchors(frame)
    out = torch.zeros(tuple(s + 1 for s in frame.domain.design.shape), dtype=torch.bool)
    for part in ("pad", "post"):
        for i in range(4):
            cells = anchors[f"{part}_{i}"]
            k = int(torch.nonzero(cells.any(dim=(0, 1))).max())
            out |= plane_nodes(cells, k, "top")
    return out


@pytest.mark.parametrize("h", [6.0, 3.0])
def test_basis_loads_are_self_equilibrated(h):
    """Problem v3: inertia relief adds, to every applied load, the rigid-body inertia of the
    motors (pad tops) and the payload (post tops), so each basis load has zero force and moment
    resultant; nothing else changes."""
    f = build_frame(FrameParams(), h)
    d = f.domain
    b, F = load_basis(f), applied_loads(f)
    coords = node_coords(d.design.shape, d.h_mm, d.origin_mm)
    size = 1.0 + max(float(c.abs().max()) for c in coords)
    for about in ((0.0, 0.0, 0.0), (99.0, 99.0, 12.0)):
        res = resultants(b.F, coords, torch.tensor(about, dtype=torch.float64))
        scale = b.F.abs().sum(dim=(1, 2, 3, 4)) * size
        assert (res.abs().max(dim=1).values <= 1e-10 * scale).all()
    changed = (b.F != F).any(dim=(0, 1))
    assert changed.any() and not (changed & ~_mass_nodes(f)).any()
    # hover: four equal thrusts accelerate the 510 g straight up; each motor's inertia is its
    # mass share of the total thrust (the mass is spread evenly over the pad's nodes)
    m = MassParams()
    total = 4 * m.motor + m.payload
    pads = frame_anchors(f)
    hover = sum(b.F[b.names.index(f"thrust_{i}")] for i in range(4))
    for i in range(4):
        top = plane_nodes(pads[f"pad_{i}"], d.design.shape[2] - 1, "top")
        assert float(hover[2][top].sum()) == pytest.approx(1.0 - 4 * m.motor / total, rel=1e-9)


def test_masses_change_the_relief():
    f = build_frame(FrameParams(), 6.0)
    a, b = load_basis(f), load_basis(f, MassParams(motor=64.0, payload=382.0))
    assert not torch.equal(a.F, b.F)
    assert torch.equal(applied_loads(f), applied_loads(f))


@pytest.mark.parametrize("h", [3.0, 6.0, 1.5])
def test_yaw_is_a_pure_couple(h):
    f = build_frame(FrameParams(), h)
    b = load_basis(f)
    y = applied_loads(f)[b.names.index("yaw")]
    assert y.sum(dim=(1, 2, 3)).abs().max() < 1e-9  # no net force
    assert abs(z_moment_about_centre(y, f) - 4.0) < 1e-6  # 4 pads x 1 N mm


def test_loads_and_supports_sit_on_material():
    f = build_frame(FrameParams(), 3.0)
    d, b = f.domain, load_basis(f)
    touched = nodes_of(d.active)
    assert not (b.F.abs().sum(dim=(0, 1)) > 0)[~touched].any()
    assert not b.fixed[~touched].any() and b.fixed.sum() > 0


@pytest.mark.parametrize("h", [6.0, 3.0, 1.5])
def test_crash_nodes_are_the_outer_surface_of_the_corner_bumper(h):
    p = FrameParams()
    frame = build_frame(p, h)
    d, b, F = frame.domain, load_basis(frame), applied_loads(frame)
    anchors = frame_anchors(frame)
    c = p.slab_xy_mm / 2
    reach = p.slab_xy_mm / 2 - p.corner_r_mm + p.corner_r_mm / math.sqrt(2)
    _, _, Z = cell_centres(d.design.shape, h, d.origin_mm)
    outside = nodes_of(d.void & (Z > 0) & (Z < p.slab_t_mm))
    for i, (sx, sy) in enumerate(MOTOR_SIGNS):
        fx = F[b.names.index(f"crash_{i}_x")]
        fy = F[b.names.index(f"crash_{i}_y")]
        loaded = fx[0] != 0
        assert torch.equal(loaded, fy[1] != 0) and fx[1:].abs().sum() == 0
        # every loaded node is on the bumper and on the outer surface (touched by an outside
        # cell of the slab layers), so the load is a surface load on any grid, not a body load
        assert not (loaded & ~nodes_of(anchors[f"bumper_{i}"])).any()
        assert not (loaded & ~outside).any()
        ii, jj, kk = torch.nonzero(loaded, as_tuple=True)
        centroid = torch.stack([ii.double().mean(), jj.double().mean()]) * h
        expected = torch.tensor([c + sx * reach, c + sy * reach], dtype=torch.float64)
        assert torch.hypot(*(centroid - expected)) <= p.bumper_r_mm
        z = kk * h + d.origin_mm[2]
        assert z.min() == 6.0 and z.max() == 18.0


@pytest.mark.parametrize("h", [6.0, 3.0, 1.5])
def test_loads_and_supports_derive_from_the_anchor_masks(h):
    frame = build_frame(FrameParams(), h)
    b, F, anchors = load_basis(frame), applied_loads(frame), frame_anchors(frame)
    nz = frame.domain.design.shape[2]
    for i in range(4):
        assert torch.equal(
            F[b.names.index(f"thrust_{i}"), 2] != 0,
            plane_nodes(anchors[f"pad_{i}"], nz - 1, "top"),
        )
        assert torch.equal(
            F[b.names.index(f"foot_{i}"), 2] != 0, plane_nodes(anchors[f"foot_{i}"], 0, "bottom")
        )
    assert torch.equal(b.fixed, three_node_clamp(anchors["post_0"]))
    for i in range(4):
        assert torch.equal(load_basis(frame, clamp_post=i).fixed,
                           three_node_clamp(anchors[f"post_{i}"]))  # fmt: skip


def test_motor_signs_match_the_domain():
    f = build_frame(FrameParams(), 3.0)
    c = f.params.slab_xy_mm / 2
    for (sx, sy), (mx, my) in zip(MOTOR_SIGNS, f.motors_mm.tolist(), strict=True):
        assert (mx - c) * sx > 0 and (my - c) * sy > 0


@pytest.mark.parametrize("h", [6.0, 3.0, 1.5])
def test_fixed_nodes_are_three_on_one_post_top_at_the_same_height_on_every_grid(h):
    frame = build_frame(FrameParams(), h)
    b = load_basis(frame)
    ii, jj, kk = torch.nonzero(b.fixed, as_tuple=True)
    assert len(kk) == 3  # 9 fixed dofs: a minimal clamp, not ground
    assert set((kk * h - 18.0).tolist()) == {12.0}  # the bay floor's top surface
    assert not (b.fixed & ~nodes_of(frame_anchors(frame)["post_0"])).any()


def test_deterministic_crash_has_zero_covariance():
    cases = load_problem(DEFAULT, direction_sigma_deg=0.0).cases
    crash = [c for c in cases if c.name.startswith("crash")]
    assert len(crash) == 4
    assert all(c.cov.abs().max() == 0 for c in crash)


def test_crash_mean_points_from_corner_to_centre():
    problem = load_problem(DEFAULT)
    b = problem.basis
    cases = {c.name: c for c in problem.cases}
    mx = cases["crash_0"].mean[b.names.index("crash_0_x")]
    my = cases["crash_0"].mean[b.names.index("crash_0_y")]
    assert mx > 0 and my > 0  # corner (-,-) pushes towards +x, +y
    assert cases["crash_3"].mean[b.names.index("crash_3_x")] < 0


def test_crash_cases_carry_their_direction():
    problem = load_problem(DEFAULT, direction_sigma_deg=30.0)
    b, cases = problem.basis, problem.cases
    for c in cases:
        if not c.name.startswith("crash"):
            assert c.direction is None
    crash = [c for c in cases if c.name.startswith("crash")]
    assert len(crash) == 4
    for i, ((sx, sy), c) in enumerate(zip(MOTOR_SIGNS, crash, strict=True)):
        d = c.direction
        assert (d.ix, d.iy) == (b.names.index(f"crash_{i}_x"), b.names.index(f"crash_{i}_y"))
        assert d.magnitude == drone_params().loads_N["crash"]
        assert d.theta0 == math.atan2(-sy, -sx) and d.sigma == math.radians(30.0)
        # mean and cov stay the moment-matched Gaussian of the same direction distribution
        m2, c2 = direction_moments(d.theta0, d.sigma)
        sl = [d.ix, d.iy]
        assert torch.allclose(c.mean[sl], d.magnitude * m2, rtol=1e-15, atol=0)
        assert torch.allclose(c.cov[sl][:, sl], d.magnitude**2 * c2, rtol=1e-15, atol=0)
        others = [j for j in range(len(b.names)) if j not in sl]
        assert c.mean[others].abs().max() == 0 and c.cov[others].abs().max() == 0


def test_case_names_and_shapes():
    cases = load_problem(DEFAULT).cases
    assert [c.name for c in cases] == [
        "hover", "roll", "pitch", "yaw", "landing", "crash_0", "crash_1", "crash_2", "crash_3",
    ]  # fmt: skip
    for c in cases:
        assert c.mean.shape == (17,) and c.cov.shape == (17, 17) and c.weight > 0
        assert torch.equal(c.cov, c.cov.T)


def test_landing_covariance_from_single_foot_contacts():
    problem = load_problem(DEFAULT)
    b = problem.basis
    landing = next(c for c in problem.cases if c.name == "landing")
    L = drone_params().loads_N["landing_total"]
    feet = [b.names.index(f"foot_{i}") for i in range(4)]
    for i in feet:
        assert abs(landing.mean[i] - L / 4) < 1e-12
        assert abs(landing.cov[i, i] - 3 / 16 * L**2) < 1e-9
    assert abs(landing.cov[feet[0], feet[1]] + L**2 / 16) < 1e-9
    other = [i for i in range(len(b.names)) if i not in feet]
    assert landing.mean[other].abs().max() == 0 and landing.cov[other].abs().max() == 0
    # the exact distribution: four scenarios, one foot carries L, each with p = 1/4
    s = landing.scenarios
    assert s is not None and landing.direction is None
    assert torch.equal(s.probs, torch.full((4,), 0.25, dtype=torch.float64))
    expect = torch.zeros(4, len(b.names), dtype=torch.float64)
    expect[range(4), feet] = L
    assert torch.equal(s.coeffs, expect)
    # sampling check: one foot at random carries L
    idx = torch.randint(0, 4, (200_000,), generator=gen(1))
    s = torch.nn.functional.one_hot(idx, 4).to(torch.float64) * L
    assert (landing.cov[feet][:, feet] - torch.cov(s.T)).abs().max() < 0.02 * L**2


@pytest.mark.parametrize(
    ("empty", "name"),
    [
        ({"pad_r_mm": 0.0}, "thrust_0"),
        ({"leg_r_mm": 0.0}, "foot_0"),
        ({"bumper_r_mm": 0.0}, "crash_0_x"),
        ({"post_r_mm": 0.0}, "post_0"),
    ],
)
def test_load_on_void_is_rejected(empty, name):
    with pytest.raises(ValueError, match=f"'{name}' has no nodes"):
        load_basis(build_frame(FrameParams(**empty), 3.0))


def test_roll_and_pitch_load_the_motors_on_one_side():
    p = load_problem(DEFAULT, h_mm=6.0)
    b, motors = p.basis, build_frame(FrameParams(), 6.0).motors_mm
    centre = FrameParams().slab_xy_mm / 2
    cases = {c.name: c for c in p.cases}
    for name, axis in (("roll", 1), ("pitch", 0)):  # roll: the y- side, pitch: the x- side
        loaded = [i for i in range(4) if cases[name].mean[b.names.index(f"thrust_{i}")] > 0]
        assert loaded == [i for i in range(4) if motors[i, axis] < centre]
        assert len(loaded) == 2
