import math
from dataclasses import replace
from pathlib import Path

import pytest
import torch
import yaml

from trabec.examples import load_problem
from trabec.fem.element import hex8_ke
from trabec.fem.operator import cross_energy
from trabec.fem.solve import solve
from trabec.problem.loads import direction_moments
from trabec.problem.spec import Case, Direction, discrete_case
from trabec.topopt.robust import (
    case_moments,
    case_scales,
    gram,
    objective_and_sensitivity,
    robust_objective,
    uniform_case_scales,
    uniform_density,
    void_removed_gram,
)

NU = 0.35
E0 = 1900.0
EMIN = 1e-4 * E0
P = 3.0
DEFAULT = Path(__file__).resolve().parents[2] / "problems" / "drone_frame.yaml"
CANTILEVER = DEFAULT.parent / "cantilever.yaml"


def simp(rho):
    return EMIN + rho**P * (E0 - EMIN)


def simp_dE(rho):
    return P * rho ** (P - 1) * (E0 - EMIN)


def block_problem(seed=0, shape=(10, 6, 4), R=3, h=3.0):
    """Block clamped at x = 0 with R random basis loads and a random density field."""
    g = torch.Generator().manual_seed(seed)
    rho = 0.3 + 0.7 * torch.rand(shape, generator=g, dtype=torch.float64)
    fixed = torch.zeros(*(s + 1 for s in shape), dtype=torch.bool)
    fixed[0] = True
    F = torch.randn(R, 3, *(s + 1 for s in shape), generator=g, dtype=torch.float64)
    return rho, F, fixed, h, g


def solve_tight(rho, F, fixed, ke, h):
    r = solve(simp(rho), F, fixed, ke, h, tol=1e-12, max_iter=20000)
    assert r.converged
    return r.u


def random_case(g, R, name, weight, scale=1.0):
    m = torch.randn(R, generator=g, dtype=torch.float64)
    A = torch.randn(R, R, generator=g, dtype=torch.float64)
    return Case(name, m, scale * A @ A.T / R, weight)


def random_discrete_case(g, R, S, weight=1.0, name="discrete"):
    """S scenarios with unequal probabilities and random coefficient vectors."""
    p = torch.rand(S, generator=g, dtype=torch.float64) + 0.2
    return discrete_case(name, p / p.sum(), torch.randn(S, R, generator=g, dtype=torch.float64),
                         weight)  # fmt: skip


def direction_case(R, ix, iy, L, theta0, sigma, weight=1.0, name="dir"):
    """A direction-uncertain case with its moment-matched Gaussian mean and cov, as build_cases."""
    m2, c2 = direction_moments(theta0, sigma)
    mean = torch.zeros(R, dtype=torch.float64)
    cov = torch.zeros(R, R, dtype=torch.float64)
    mean[[ix, iy]] = L * m2
    cov[torch.tensor([ix, iy])[:, None], torch.tensor([ix, iy])[None, :]] = L**2 * c2
    return Case(name, mean, cov, weight, Direction(ix, iy, L, theta0, sigma))


def test_gram_is_symmetric_load_times_displacement():
    rho, F, fixed, h, _ = block_problem()
    ke = hex8_ke(NU)
    U = solve_tight(rho, F, fixed, ke, h)
    G = gram(F, U)
    assert G.shape == (3, 3)
    assert torch.equal(G, G.T)
    raw = torch.einsum("i...,j...->ij", F, U)
    assert torch.allclose(G, 0.5 * (raw + raw.T), rtol=1e-14, atol=0)
    assert torch.allclose(raw, raw.T, rtol=1e-9, atol=0)  # Betti: symmetric up to solver error
    assert torch.linalg.eigvalsh(G).min() > 0


def test_moments_match_sampling_for_gaussian_coefficients():
    rho, F, fixed, h, g = block_problem(seed=1)
    ke = hex8_ke(NU)
    G = gram(F, solve_tight(rho, F, fixed, ke, h))
    case = random_case(g, 3, "gauss", 1.0)
    mean, var = case_moments(G, case)

    n = 200_000
    z = torch.randn(n, 3, generator=g, dtype=torch.float64)
    a = case.mean + z @ torch.linalg.cholesky(case.cov).T
    c = torch.einsum("ni,ij,nj->n", a, G, a)
    se = c.std() / math.sqrt(n)
    print(
        f"\ngaussian moments: mean rel err {abs(mean - c.mean()) / c.mean():.2e} "
        f"({abs(mean - c.mean()) / se:.2f} SE), var rel err {abs(var - c.var()) / c.var():.2e}"
    )
    assert abs(mean - c.mean()) <= 3 * se
    assert abs(var - c.var()) <= 0.02 * c.var()


def test_zero_covariance_reduces_to_weighted_compliance():
    rho, F, fixed, h, g = block_problem(seed=2)
    ke = hex8_ke(NU)
    U = solve_tight(rho, F, fixed, ke, h)
    G = gram(F, U)
    zero = torch.zeros(3, 3, dtype=torch.float64)
    cases = [
        Case("a", torch.randn(3, generator=g, dtype=torch.float64), zero, 1.0),
        Case("b", torch.randn(3, generator=g, dtype=torch.float64), zero, 0.5),
    ]
    k = 2.0
    plain = sum(c.weight * c.mean @ G @ c.mean for c in cases)
    J = robust_objective(G, cases, k)
    # the only std left is sqrt(eps) = 1e-6 * mean, a relative bias of k * 1e-6
    assert torch.allclose(J, plain * (1 + k * 1e-6), rtol=1e-12, atol=0)
    assert torch.allclose(J, plain, rtol=1e-5, atol=0)

    dE = simp_dE(rho)
    J2, dJ = objective_and_sensitivity(G, U, cases, k, dE, ke, h)
    assert torch.isfinite(dJ).all()
    # plain compliance sensitivity: -dE * sum_c w_c u_c^T k0 u_c with u_c = sum_i m_ci U_i
    expect = torch.zeros_like(rho)
    for c in cases:
        u = torch.einsum("i,i...->...", c.mean, U)
        expect = expect - c.weight * dE * cross_energy(u, u, ke, h)
    assert torch.allclose(J2, J, rtol=1e-14, atol=0)
    assert torch.allclose(dJ, expect * (1 + k * 1e-6), rtol=1e-9, atol=0)


def test_load_free_case_has_finite_sensitivity():
    rho, F, fixed, h, _ = block_problem(seed=3)
    ke = hex8_ke(NU)
    U = solve_tight(rho, F, fixed, ke, h)
    zero = torch.zeros(3, 3, dtype=torch.float64)
    cases = [Case("none", torch.zeros(3, dtype=torch.float64), zero, 1.0)]
    J, dJ = objective_and_sensitivity(gram(F, U), U, cases, 1.0, simp_dE(rho), ke, h)
    assert 0 <= J <= 1e-150  # sqrt of the dtype's smallest normal number
    assert torch.isfinite(dJ).all() and (dJ == 0).all()


def test_case_size_must_match_gram():
    G = torch.eye(3, dtype=torch.float64)
    case = Case(
        "x", torch.zeros(4, dtype=torch.float64), torch.zeros(4, 4, dtype=torch.float64), 1.0
    )
    with pytest.raises(ValueError, match="R = 3"):
        case_moments(G, case)


@pytest.mark.parametrize("kind", ["gaussian", "direction", "discrete"])
def test_sensitivity_matches_finite_difference(kind):
    rho, F, fixed, h, g = block_problem(seed=4)
    ke = hex8_ke(NU)
    if kind == "gaussian":
        cases = [
            random_case(g, 3, "gauss", 1.0),
            random_case(g, 3, "wide", 0.7, scale=4.0),
            Case(
                "det",
                torch.randn(3, generator=g, dtype=torch.float64),
                torch.zeros(3, 3, dtype=torch.float64),
                0.5,
            ),
        ]
    elif kind == "direction":
        cases = [direction_case(3, 0, 2, 2.0, 0.4, math.radians(45.0))]
    else:
        cases = [random_discrete_case(g, 3, 5)]
    k = 1.5

    def J_of(r):
        return robust_objective(gram(F, solve_tight(r, F, fixed, ke, h)), cases, k)

    U = solve_tight(rho, F, fixed, ke, h)
    G = gram(F, U)
    J, dJ = objective_and_sensitivity(G, U, cases, k, simp_dE(rho), ke, h)
    assert torch.allclose(J, J_of(rho), rtol=1e-14, atol=0)
    Gv = G.clone().requires_grad_(True)
    (W,) = torch.autograd.grad(robust_objective(Gv, cases, k), Gv)
    assert (W < 0).any() and (W > 0).any()  # mixed signs: a single energy field would be wrong

    cells = torch.randperm(rho.numel(), generator=g)[:8]
    delta = 1e-4
    errs = []
    for flat in cells.tolist():
        e = torch.unravel_index(torch.tensor(flat), rho.shape)
        rp, rm = rho.clone(), rho.clone()
        rp[e] += delta
        rm[e] -= delta
        fd = (J_of(rp) - J_of(rm)) / (2 * delta)
        errs.append(float(abs(fd - dJ[e]) / abs(fd)))
    print(
        f"\nFD sensitivity ({kind}) rel err per cell: max {max(errs):.2e}, "
        f"all {[f'{x:.1e}' for x in errs]}"
    )
    assert max(errs) <= 1e-5


def exact_direction_moments(Gb, L, theta0, sigma):
    """Exact mean and variance of c = a^T Gb a for a = L (cos t, sin t), t ~ N(theta0, sigma^2).

    c = A + D cos(2 t - phi), and 2 t is Gaussian, so both moments are closed-form.
    """
    g11, g12, g22 = float(Gb[0, 0]), float(Gb[0, 1]), float(Gb[1, 1])
    A = L**2 * (g11 + g22) / 2
    D = L**2 * math.hypot((g11 - g22) / 2, g12)
    phi = math.atan2(g12, (g11 - g22) / 2)
    mu = 2 * theta0 - phi
    s2 = 4 * sigma**2  # variance of 2 t
    e_cos = math.cos(mu) * math.exp(-s2 / 2)
    e_cos2 = 0.5 * (1 + math.cos(2 * mu) * math.exp(-2 * s2))
    return A + D * e_cos, D**2 * (e_cos2 - e_cos**2)


@pytest.fixture(scope="module")
def crash_gram():
    """2x2 Gram block of the crash_0 x/y loads on the solid frame at h = 6."""
    problem = load_problem(DEFAULT, h_mm=6.0)
    domain, basis = problem.domain, problem.basis
    sl = [basis.names.index("crash_0_x"), basis.names.index("crash_0_y")]
    F = basis.F[sl]
    E = torch.where(domain.active, simp(domain.active.to(torch.float64)), 0.0)  # void: nothing
    r = solve(E, F, basis.fixed, hex8_ke(NU), 6.0, tol=1e-9, max_iter=20000, active=domain.active)
    assert r.converged
    G = torch.zeros(len(basis.names), len(basis.names), dtype=torch.float64)
    G[torch.tensor(sl)[:, None], torch.tensor(sl)[None, :]] = gram(F, r.u)
    return basis, sl, G


def sample_direction_compliance(Gb, L, theta0, sigma, n, seed):
    g = torch.Generator().manual_seed(seed)
    t = theta0 + sigma * torch.randn(n, generator=g, dtype=torch.float64)
    a = L * torch.stack([t.cos(), t.sin()], dim=1)
    return torch.einsum("ni,ij,nj->n", a, Gb, a)


@pytest.mark.parametrize("sigma_deg", [15.0, 30.0, 45.0])
def test_direction_moments_match_sampling_over_angle(sigma_deg):
    # 4 basis loads, direction on (1, 3); the 2x2 block has a sizeable off-diagonal and theta0 is
    # not along one of its eigenvectors, so the term linear in the angle does not cancel
    g = torch.Generator().manual_seed(6)
    A = torch.randn(4, 4, generator=g, dtype=torch.float64)
    G = A @ A.T + torch.eye(4, dtype=torch.float64)
    G[1, 3] = G[3, 1] = 0.6 * (G[1, 1] * G[3, 3]).sqrt()
    ix, iy, L, theta0, sigma = 1, 3, 3.0, 1.2, math.radians(sigma_deg)
    Gb = G[[ix, iy]][:, [ix, iy]]
    e0 = torch.tensor([math.cos(theta0), math.sin(theta0)], dtype=torch.float64)
    e1 = torch.tensor([-math.sin(theta0), math.cos(theta0)], dtype=torch.float64)
    assert abs(e0 @ Gb @ e1) > 0.1 * torch.linalg.eigvalsh(Gb).max()

    case = direction_case(4, ix, iy, L, theta0, sigma)
    mean, var = case_moments(G, case)
    ref_mean, ref_var = exact_direction_moments(Gb, L, theta0, sigma)
    assert abs(mean - ref_mean) <= 1e-12 * ref_mean and abs(var - ref_var) <= 1e-10 * ref_var

    n = 200_000
    c = sample_direction_compliance(Gb, L, theta0, sigma, n, seed=8)
    se = c.std() / math.sqrt(n)
    print(
        f"\ndirection sigma {sigma_deg:.0f} deg: mean {abs(mean - c.mean()) / se:.2f} SE, "
        f"var rel err {float((var - c.var()) / c.var()):+.2e} vs {n} samples"
    )
    assert abs(mean - c.mean()) <= 3 * se
    assert abs(var - c.var()) <= 0.02 * c.var()


def test_direction_gradient_is_symmetric():
    G = torch.tensor([[2.0, 0.7, 0.1], [0.7, 1.0, 0.3], [0.1, 0.3, 1.5]], dtype=torch.float64)
    G.requires_grad_(True)
    case = direction_case(3, 0, 1, 2.0, 0.4, math.radians(30.0))
    (W,) = torch.autograd.grad(robust_objective(G, [case], 1.0), G)
    assert torch.equal(W, W.T)
    assert W[2].abs().max() == 0  # only the direction block enters


def test_direction_with_zero_sigma_is_deterministic_compliance():
    G = torch.tensor([[2.0, 0.7, 0.1], [0.7, 1.0, 0.3], [0.1, 0.3, 1.5]], dtype=torch.float64)
    L, theta0 = 2.0, 0.4
    case = direction_case(3, 0, 2, L, theta0, 0.0)
    a = L * torch.tensor([math.cos(theta0), 0.0, math.sin(theta0)], dtype=torch.float64)
    mean, var = case_moments(G, case)
    assert torch.allclose(mean, a @ G @ a, rtol=1e-14, atol=0)
    assert var == 0
    k = 2.0
    assert torch.allclose(robust_objective(G, [case], k), (a @ G @ a) * (1 + k * 1e-6), rtol=1e-12)
    Gv = G.clone().requires_grad_(True)
    (W,) = torch.autograd.grad(robust_objective(Gv, [case], k), Gv)
    assert torch.allclose(W, torch.outer(a, a) * (1 + k * 1e-6), rtol=1e-9, atol=1e-15)


@pytest.mark.parametrize("where", ["mean", "cov"])
def test_direction_case_rejects_other_coefficients(where):
    case = direction_case(3, 0, 1, 2.0, 0.4, 0.5)
    mean, cov = case.mean.clone(), case.cov.clone()
    if where == "mean":
        mean[2] = 1.0
    else:
        cov[0, 2] = cov[2, 0] = 0.1
    with pytest.raises(ValueError, match="direction"):
        case_moments(torch.eye(3, dtype=torch.float64), replace(case, mean=mean, cov=cov))


# loose brackets around the recorded Gaussian-formula variance error on the h = 6 frame; problem v3
# (inertia relief, docs/ledger.md) measured +403 / +608 / +957 % (problem v2: +80 / +153 / +279 %)
GAUSSIAN_VAR_ERR = {15.0: (3.0, 5.0), 30.0: (4.5, 7.5), 45.0: (7.5, 12.0)}


@pytest.mark.parametrize("sigma_deg", [15.0, 30.0, 45.0])
def test_crash_direction_moments(crash_gram, sigma_deg):
    basis, sl, G = crash_gram
    problem = load_problem(DEFAULT, h_mm=6.0, direction_sigma_deg=sigma_deg)
    assert problem.basis.names == basis.names
    crash = next(c for c in problem.cases if c.name == "crash_0")
    assert crash.direction is not None
    mean, var = case_moments(G, crash)  # exact
    g_mean, g_var = case_moments(G, replace(crash, direction=None))  # moment-matched Gaussian

    L = yaml.safe_load(DEFAULT.read_text())["params"]["loads_N"]["crash"]
    theta0 = math.atan2(1.0, 1.0)  # corner (-, -) towards the centre
    Gb = G[torch.tensor(sl)[:, None], torch.tensor(sl)[None, :]]
    n = 20_000
    c = sample_direction_compliance(Gb, L, theta0, math.radians(sigma_deg), n, seed=5)

    mean_err = float(abs(mean - c.mean()) / c.mean())
    var_err = float((var - c.var()) / c.var())
    g_err = float((g_var - var) / var)
    g_err_samples = float((g_var - c.var()) / c.var())
    print(
        f"\ncrash_0 sigma {sigma_deg:.0f} deg: exact mean rel err {mean_err:.2e}, exact var rel "
        f"err {var_err:+.2e} vs {n} samples; Gaussian-formula var rel err {g_err:+.3e} vs exact, "
        f"{g_err_samples:+.3e} vs samples"
    )
    assert mean_err <= 0.01
    assert abs(var_err) <= 0.05
    # the mean needs only first and second moments of a, so the Gaussian mean is exact too
    assert abs(g_mean - mean) <= 1e-12 * mean
    lo, hi = GAUSSIAN_VAR_ERR[sigma_deg]
    assert lo <= g_err <= hi


def test_discrete_moments_are_exact_and_match_sampling():
    # unequal probabilities and a G whose entries all differ, so swapping two scenarios, two
    # basis indices or probabilities and coefficients changes the moments
    g = torch.Generator().manual_seed(11)
    A = torch.randn(4, 4, generator=g, dtype=torch.float64)
    G = A @ A.T + torch.diag(torch.tensor([0.5, 1.0, 2.0, 4.0], dtype=torch.float64))
    case = random_discrete_case(g, 4, 3)
    p, a = case.scenarios.probs, case.scenarios.coeffs
    mean, var = case_moments(G, case)

    c = torch.stack([a[s] @ G @ a[s] for s in range(3)])  # enumeration
    assert torch.allclose(mean, p @ c, rtol=1e-14, atol=0)
    assert torch.allclose(var, p @ c**2 - (p @ c) ** 2, rtol=1e-12, atol=0)
    for swapped in (G[[1, 0, 2, 3]][:, [1, 0, 2, 3]], G.flip(0).flip(1)):
        assert not torch.allclose(case_moments(swapped, case)[0], mean, rtol=1e-3)
    flipped = discrete_case("flipped", p.flip(0), a, 1.0)
    assert not torch.allclose(case_moments(G, flipped)[1], var, rtol=1e-3)

    n = 20_000
    idx = torch.multinomial(p, n, replacement=True, generator=torch.Generator().manual_seed(12))
    samples = c[idx]
    se = samples.std() / math.sqrt(n)
    var_err = float((var - samples.var()) / samples.var())
    print(f"\ndiscrete moments: mean {abs(mean - samples.mean()) / se:.2f} SE, var rel err "
          f"{var_err:+.2e} vs {n} samples")  # fmt: skip
    assert abs(mean - samples.mean()) <= 3 * se
    assert abs(var_err) <= 0.05


def test_discrete_case_with_equal_scenario_compliances_has_zero_std():
    # one foot of four takes the whole load and the four are alike: no spread at all (the
    # Gaussian formula with the same mean and cov reported a std of 0.66 * mean here)
    G = torch.eye(4, dtype=torch.float64) * 2.0 + 0.3
    L = 26.0
    case = discrete_case("landing", torch.full((4,), 0.25, dtype=torch.float64),
                         L * torch.eye(4, dtype=torch.float64), 1.0)  # fmt: skip
    mean, var = case_moments(G, case)
    assert torch.allclose(mean, torch.tensor(L * L * 2.3, dtype=torch.float64), rtol=1e-14)
    assert var.abs() <= 1e-24 * mean**2
    _, g_var = case_moments(G, replace(case, scenarios=None))  # moment-matched Gaussian
    assert g_var.sqrt() > 0.3 * mean


def test_discrete_case_rejects_moments_that_do_not_match_its_scenarios():
    case = discrete_case("d", torch.tensor([0.5, 0.5], dtype=torch.float64),
                         torch.eye(2, dtype=torch.float64), 1.0)  # fmt: skip
    with pytest.raises(ValueError, match="scenarios"):
        case_moments(torch.eye(2, dtype=torch.float64), replace(case, mean=case.mean * 2))


# per-case normalisation (problem v2, R3): J = sum_c w_c (mean_c + k std_c) / scale_c


def _mixed_cases(g, R=3):
    zero = torch.zeros(R, R, dtype=torch.float64)
    return [
        random_case(g, R, "gauss", 1.0),
        direction_case(R, 0, 2, 2.0, 0.4, math.radians(30.0), weight=0.5),
        Case("det", 10.0 * torch.randn(R, generator=g, dtype=torch.float64), zero, 2.0),
    ]


def test_scales_divide_each_case_and_default_to_one():
    g = torch.Generator().manual_seed(21)
    A = torch.randn(3, 3, generator=g, dtype=torch.float64)
    G = A @ A.T + torch.eye(3, dtype=torch.float64)
    cases, k = _mixed_cases(g), 1.5
    scales = torch.tensor([2.0, 0.5, 40.0], dtype=torch.float64)
    terms = []
    for c in cases:
        mean, var = case_moments(G, c)
        terms.append(c.weight * (mean + k * torch.sqrt(var + 1e-12 * mean**2)))
    assert torch.allclose(robust_objective(G, cases, k), sum(terms), rtol=1e-14, atol=0)
    assert torch.allclose(robust_objective(G, cases, k, scales=torch.ones(3)), sum(terms),
                          rtol=1e-14, atol=0)  # fmt: skip
    want = sum(t / s for t, s in zip(terms, scales, strict=True))
    assert torch.allclose(robust_objective(G, cases, k, scales=scales), want, rtol=1e-14, atol=0)
    assert torch.allclose(robust_objective(G, cases, k, scales=scales.tolist()), want, rtol=1e-14)


def test_normalised_objective_does_not_depend_on_load_magnitudes():
    """With scales from the same G (case_scales), each case contributes w (1 + k std/mean): a
    10x larger load in one case no longer outweighs the others."""
    g = torch.Generator().manual_seed(22)
    A = torch.randn(3, 3, generator=g, dtype=torch.float64)
    G = A @ A.T + torch.eye(3, dtype=torch.float64)
    cases, k = _mixed_cases(g), 1.0
    J = robust_objective(G, cases, k, scales=case_scales(G, cases))
    louder = [replace(cases[2], mean=10.0 * cases[2].mean), *cases[:2]]
    J_louder = robust_objective(G, louder, k, scales=case_scales(G, louder))
    assert torch.allclose(J, J_louder, rtol=1e-12, atol=0)
    want = 0.0
    for c in cases:
        mean, var = case_moments(G, c)
        want += c.weight * (1 + k * float(torch.sqrt(var + 1e-12 * mean**2) / mean))
    assert math.isclose(float(J), want, rel_tol=1e-12)


def test_scaled_sensitivity_equals_reweighted_cases():
    rho, F, fixed, h, g = block_problem(seed=23)
    ke = hex8_ke(NU)
    U = solve_tight(rho, F, fixed, ke, h)
    G = gram(F, U)
    cases, k = _mixed_cases(g), 1.5
    scales = torch.tensor([3.0, 0.25, 7.0], dtype=torch.float64)
    J, dJ = objective_and_sensitivity(G, U, cases, k, simp_dE(rho), ke, h, scales=scales)
    reweighted = [
        replace(c, weight=c.weight / s) for c, s in zip(cases, scales.tolist(), strict=True)
    ]
    J2, dJ2 = objective_and_sensitivity(G, U, reweighted, k, simp_dE(rho), ke, h)
    assert torch.allclose(J, J2, rtol=1e-14, atol=0)
    assert torch.allclose(dJ, dJ2, rtol=1e-12, atol=1e-12 * float(dJ2.abs().max()))


@pytest.mark.parametrize(
    ("scales", "match"),
    [([1.0, 1.0], "3 cases"), ([1.0, 0.0, 1.0], "'dir'"), ([1.0, 1.0, float("inf")], "'det'")],
)
def test_bad_scales_are_rejected(scales, match):
    g = torch.Generator().manual_seed(24)
    cases = _mixed_cases(g)
    cases[1] = replace(cases[1], name="dir")
    with pytest.raises(ValueError, match=match):
        robust_objective(torch.eye(3, dtype=torch.float64), cases, 1.0, scales=scales)


def test_uniform_density_is_the_volume_fraction_on_design_cells():
    p = load_problem(CANTILEVER, h_mm=5.0)
    d = p.domain
    rho = uniform_density(d, 0.3)
    assert rho.dtype == torch.float64 and rho.shape == d.design.shape
    assert (rho[d.design] == 0.3).all() and (rho[d.solid] == 1.0).all()
    assert (rho[d.void] == 0.0).all()


def test_uniform_case_scales_are_each_cases_mean_on_the_uniform_design():
    p = load_problem(CANTILEVER, h_mm=5.0)
    d, m = p.domain, p.settings.material
    vf = 0.27  # explicit, not the problem file's: an equal-mass run passes the reference's
    scales = uniform_case_scales(p.domain, p.basis, p.cases, p.settings, vf)
    rho = torch.zeros(d.design.shape, dtype=torch.float64)
    rho[d.design], rho[d.solid] = vf, 1.0
    E = m.Emin + rho**m.penal * (m.E0 - m.Emin)
    U = solve(E, p.basis.F, p.basis.fixed, hex8_ke(m.nu), d.h_mm, tol=1e-10, max_iter=20000,
              active=d.active).u  # fmt: skip
    G = gram(p.basis.F, U)
    want = torch.stack([case_moments(G, c)[0] for c in p.cases])
    assert scales.shape == (len(p.cases),)
    assert torch.allclose(scales, want, rtol=1e-6, atol=0)
    # on the uniform design itself every deterministic case then contributes its weight
    J = robust_objective(G, p.cases, p.settings.k, scales=scales)
    down, swing = p.cases
    _, swing_var = case_moments(G, swing)
    expect = down.weight * (1 + 1e-6 * p.settings.k) + swing.weight * (
        1 + p.settings.k * float(swing_var.sqrt()) / float(want[1])
    )
    assert math.isclose(float(J), expect, rel_tol=1e-5)


def test_uniform_case_scales_follow_the_volume_fraction_they_are_given():
    p = load_problem(CANTILEVER, h_mm=5.0)
    a = uniform_case_scales(p.domain, p.basis, p.cases, p.settings, 0.2)
    b = uniform_case_scales(p.domain, p.basis, p.cases, p.settings, 0.4)
    assert (a > b).all()  # less material, more compliant
    with pytest.raises(ValueError, match="volume_fraction"):
        uniform_case_scales(p.domain, p.basis, p.cases, p.settings, 1.0)


def _cantilever_material(p):
    """A 0/1 design: the lower half of the design cells plus every solid cell."""
    d = p.domain
    m = d.design.clone()
    m[:, :, d.design.shape[2] // 2 :] = False
    return (m | d.solid) & ~d.void


def test_void_removed_gram_solves_the_material_alone():
    p = load_problem(CANTILEVER, h_mm=5.0)
    d, mat = p.domain, p.settings.material
    material = _cantilever_material(p)
    G = void_removed_gram(material, d, p.basis, mat)
    E = torch.where(material, mat.E0, 0.0).to(torch.float64)
    U = solve(E, p.basis.F.double(), p.basis.fixed, hex8_ke(mat.nu), d.h_mm, tol=1e-10,
              max_iter=20000, active=material).u  # fmt: skip
    assert G.dtype == torch.float64
    assert torch.allclose(G, gram(p.basis.F.double(), U), rtol=1e-6, atol=1e-9 * float(G.max()))


def test_void_removed_gram_ignores_a_near_void_slab():
    """The cells outside the material never enter K: a stiff 'near-void' filling (emin_ratio
    0.1) leaves G unchanged, while a solve that keeps it as Emin cells is visibly stiffer."""
    p = load_problem(CANTILEVER, h_mm=5.0)
    d, mat = p.domain, p.settings.material
    material = _cantilever_material(p)
    stiff_void = replace(mat, emin_ratio=0.1)
    G = void_removed_gram(material, d, p.basis, mat)
    assert torch.equal(G, void_removed_gram(material, d, p.basis, stiff_void))
    E = torch.where(material, mat.E0, stiff_void.Emin).to(torch.float64)
    U = solve(E, p.basis.F.double(), p.basis.fixed, hex8_ke(mat.nu), d.h_mm, tol=1e-10,
              max_iter=20000, active=d.active).u  # fmt: skip
    with_void = gram(p.basis.F.double(), U)
    assert (with_void.diagonal() < 0.95 * G.diagonal()).all()


def test_void_removed_gram_checks_its_input():
    p = load_problem(CANTILEVER, h_mm=5.0)
    d, mat = p.domain, p.settings.material
    with pytest.raises(ValueError, match="bool"):
        void_removed_gram(d.design.double(), d, p.basis, mat)
    with pytest.raises(ValueError, match="shape"):
        void_removed_gram(d.design[:-1], d, p.basis, mat)
    with pytest.raises(RuntimeError, match="did not converge"):
        void_removed_gram(_cantilever_material(p), d, p.basis, mat, tol=1e-30, max_iter=1)
