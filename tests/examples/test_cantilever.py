import math
import subprocess
import sys
from pathlib import Path

import pytest
import torch
import yaml

from trabec.examples import EXAMPLES, load_problem
from trabec.fem.element import hex8_ke
from trabec.fem.solve import solve
from trabec.problem.domain import cell_centres
from trabec.problem.loads import nodes_of
from trabec.problem.spec import direction_case
from trabec.topopt.density import simp
from trabec.topopt.robust import case_moments, gram

ROOT = Path(__file__).resolve().parents[2]
YAML = ROOT / "problems" / "cantilever.yaml"


@pytest.fixture(scope="module")
def problem():
    return load_problem(YAML)


def test_registered_and_built_from_its_problem_file(problem):
    assert "cantilever" in EXAMPLES
    assert problem.name == "cantilever"
    assert problem.penalties == () and problem.reference is None
    assert problem.settings.penalties == {}
    assert problem.domain.design.shape == (24, 8, 8)


# h = 3, 7 and 1.7 do not divide the 60 x 20 x 20 box (shape = round(L / h)): root, tip and the
# loaded face are chosen by grid layer, so they still exist there
@pytest.mark.parametrize(
    ("h", "shape", "pad_cells", "tip_nodes"),
    [
        (2.5, (24, 8, 8), 16, 25),
        (5.0, (12, 4, 4), 4, 9),
        (3.0, (20, 7, 7), 9, 16),
        (7.0, (9, 3, 3), 1, 4),
        (1.7, (35, 12, 12), 36, 49),
    ],
)
def test_masks_and_loads_at_any_h(h, shape, pad_cells, tip_nodes):
    p = load_problem(YAML, h_mm=h)
    d, b = p.domain, p.basis
    assert d.design.shape == shape and d.h_mm == h and d.origin_mm == (0.0, 0.0, 0.0)
    count = d.design.int() + d.solid.int() + d.void.int()
    assert bool((count == 1).all())
    assert not d.void.any()
    root, tip = p.anchors["root"], p.anchors["tip"]
    assert set(p.anchors) == {"root", "tip"}
    assert bool(root[0].all()) and not root[1:].any()
    assert int(tip.sum()) == pad_cells and not tip[:-1].any()
    assert torch.equal(d.solid, root | tip)
    # the pad is centred in the cross-section
    assert torch.equal(tip[-1], tip[-1].flip(0)) and torch.equal(tip[-1], tip[-1].flip(1))
    pad_face = nodes_of(tip)
    pad_face[:-1] = False
    for i, axis in enumerate((1, 2)):
        assert torch.equal(b.F[i, axis] != 0, pad_face) and int(pad_face.sum()) == tip_nodes
        assert math.isclose(float(b.F[i, axis].sum()), 1.0, rel_tol=1e-14)
    assert bool(b.fixed[0].all()) and not b.fixed[1:].any()


def test_loads_and_supports_on_material(problem):
    b, d = problem.basis, problem.domain
    nx = d.design.shape[0]
    assert b.names == ("tip_y", "tip_z") and b.F.shape == (2, 3, nx + 1, 9, 9)
    solid_nodes = nodes_of(d.solid)
    for i, axis in enumerate((1, 2)):  # tip_y loads only y, tip_z only z
        loaded = b.F[i].abs().sum(dim=0) != 0
        assert loaded.any() and not (loaded & ~solid_nodes).any()
        assert not loaded[:-1].any()  # only the x = L face
        assert torch.equal(b.F[i, axis] != 0, loaded)
        assert math.isclose(float(b.F[i, axis].sum()), 1.0, rel_tol=1e-15)
    assert torch.equal(b.F[0, 1], b.F[1, 2])
    assert bool(b.fixed[0].all()) and not b.fixed[1:].any()
    assert not (b.fixed & ~solid_nodes).any()


def test_cases(problem):
    down, swing = problem.cases
    assert (down.name, swing.name) == ("down", "swing")
    assert down.direction is None and down.weight == 1.0
    assert torch.equal(down.mean, torch.tensor([0.0, -100.0], dtype=torch.float64))
    assert not down.cov.any()
    d = swing.direction
    assert (d.ix, d.iy, d.magnitude, d.theta0) == (0, 1, 100.0, -math.pi / 2)
    assert d.sigma == math.radians(30.0) and swing.weight == 1.0


def _write(tmp_path, mutate):
    data = yaml.safe_load(YAML.read_text())
    mutate(data["params"])
    p = tmp_path / "p.yaml"
    p.write_text(yaml.safe_dump(data))
    return p


@pytest.mark.parametrize(
    ("mutate", "match"),
    [
        (lambda q: q.update(extra=1), "unknown keys"),
        (lambda q: q.pop("load_N"), "missing keys"),
        (lambda q: q["case_weights"].pop("swing"), "case_weights"),
        (lambda q: q.update(box_mm=[60.0, 20.0]), "box_mm"),
        (lambda q: q.update(box_mm=[60.0, -20.0, 20.0]), "box_mm"),
        (lambda q: q.update(box_mm=[60.0, 20.0, 2.0]), "fewer than 2 cells"),
        (lambda q: q.update(tip_pad_mm=0.0), "tip_pad_mm"),
        (lambda q: q.update(tip_pad_mm=1.0), "'tip' has no nodes"),
        (lambda q: q.update(load_N=-1.0), "load_N"),
        (lambda q: q["case_weights"].update(down=-1.0), "case_weights.down"),
    ],
)
def test_params_are_checked(tmp_path, mutate, match):
    with pytest.raises(ValueError, match=match):
        load_problem(_write(tmp_path, mutate))


@pytest.fixture(scope="module")
def solved(problem):
    """G from one batched FEM solve of both basis loads, on a sloped web
    |(y - 10) - 2 (z - 10)| < 5 mm in a soft box. The web is not symmetric under y <-> z, so
    g11 != g22 and an axis swap or a 90 deg rotation changes the moments; its principal axes are
    oblique, so g12 != 0 and the sign of the angle matters too. (A square section would give
    g11 = g22, g12 = 0 and the same moments for every direction.)"""
    d, m = problem.domain, problem.settings.material
    _, Y, Z = cell_centres(d.design.shape, d.h_mm, d.origin_mm)
    web = ((Y - 10.0) - 2.0 * (Z - 10.0)).abs() < 5.0
    rho = torch.where(d.solid | web, 1.0, 0.1).double()
    E = simp(rho, m.E0, m.Emin, m.penal)
    F = problem.basis.F
    r = solve(E, F, problem.basis.fixed, hex8_ke(m.nu), d.h_mm, tol=1e-8, active=d.active)
    assert r.converged
    G = gram(F, r.u)
    g11, g22, g12 = float(G[0, 0]), float(G[1, 1]), float(G[0, 1])
    assert abs(g11 - g22) > 0.2 * max(g11, g22)  # y and z differ
    assert abs(g12) > 0.2 * max(g11, g22)  # and couple
    return G


def _sampled(G, d, n=20_000):
    """Sample mean and variance of c = a^T G a over n seeded angles, and their standard errors;
    the coefficient of basis load d.ix is L cos t, that of d.iy is L sin t."""
    g = torch.Generator().manual_seed(0)
    t = d.theta0 + d.sigma * torch.randn(n, generator=g, dtype=torch.float64)
    a = torch.zeros(n, G.shape[0], dtype=torch.float64)
    a[:, d.ix] = d.magnitude * t.cos()
    a[:, d.iy] = d.magnitude * t.sin()
    c = torch.einsum("ni,ij,nj->n", a, G, a)
    s_mean, s_var = float(c.mean()), float(c.var())
    se_var = math.sqrt((float(((c - c.mean()) ** 4).mean()) - s_var**2) / n)
    return s_mean, s_var, math.sqrt(s_var / n), se_var


# (ix, iy, theta0): the swing case itself, then rotated and swapped variants of it
SWING = (0, 1, -math.pi / 2)
VARIANTS = [SWING, (0, 1, 0.0), (0, 1, math.pi / 4), (0, 1, -math.pi / 4), (1, 0, -math.pi / 2)]


def _variant(problem, ix, iy, theta0):
    d = problem.cases[1].direction
    if (ix, iy, theta0) == SWING:
        return problem.cases[1]
    return direction_case("variant", 2, ix, iy, d.magnitude, theta0, d.sigma, 1.0)


@pytest.mark.parametrize(("ix", "iy", "theta0"), VARIANTS, ids=["swing", "0", "+45", "-45", "swap"])
def test_direction_moments_match_angle_samples(problem, solved, ix, iy, theta0):
    case = _variant(problem, ix, iy, theta0)
    mean, var = case_moments(solved, case)
    s_mean, s_var, se_mean, se_var = _sampled(solved, case.direction)
    assert abs(float(mean) - s_mean) < 5 * se_mean
    assert abs(float(var) - s_var) < 5 * se_var


def test_swing_moments_tell_rotations_and_swaps_apart(problem, solved):
    G = solved
    down, swing = problem.cases
    mean, var = case_moments(G, swing)
    assert math.sqrt(float(var)) > 0.3 * float(mean)
    _, _, se_mean, _ = _sampled(G, swing.direction)
    for v in VARIANTS[1:]:
        other, _ = case_moments(G, _variant(problem, *v))
        assert abs(float(mean) - float(other)) > 20 * se_mean, v
    # c(t + pi) = c(t), so theta0 = +90 deg is the same distribution as -90 deg
    flipped, flipped_var = case_moments(G, _variant(problem, 0, 1, math.pi / 2))
    assert math.isclose(float(flipped), float(mean), rel_tol=1e-12)
    assert math.isclose(float(flipped_var), float(var), rel_tol=1e-12)

    # down loads tip_z (index 1) only: P^2 g22, which differs from P^2 g11 by the gap above
    m_down, v_down = case_moments(G, down)
    assert math.isclose(float(m_down), 100.0**2 * float(G[1, 1]), rel_tol=1e-14)
    assert not math.isclose(float(m_down), 100.0**2 * float(G[0, 0]), rel_tol=0.1)
    assert float(v_down) == 0.0


def test_generic_path_does_not_import_the_drone():
    """Build the cantilever and solve it through the generic modules only, in a fresh process."""
    script = f"""
import sys
from trabec.examples import load_problem
from trabec.fem.element import hex8_ke
from trabec.fem.solve import solve
from trabec.topopt.density import simp
from trabec.topopt.robust import gram, robust_objective
p = load_problem({str(YAML)!r}, h_mm=5.0)
m = p.settings.material
E = simp(p.domain.active.double(), m.E0, m.Emin, m.penal)
r = solve(E, p.basis.F, p.basis.fixed, hex8_ke(m.nu), p.domain.h_mm, tol=1e-8,
          active=p.domain.active)
assert r.converged
J = float(robust_objective(gram(p.basis.F, r.u), p.cases, p.settings.k))
assert J > 0
loaded = sorted(n for n in sys.modules if n.startswith("trabec.examples"))
assert "trabec.examples.drone_frame" not in sys.modules, loaded
assert "trabec.examples.cantilever" in sys.modules, loaded
print("ok")
"""
    out = subprocess.run(
        [sys.executable, "-c", script], cwd=ROOT, capture_output=True, text=True, timeout=300
    )
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "ok"
