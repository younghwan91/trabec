import numpy as np
import pytest
import torch

from trabec.topopt.mma import mma_update

N = 200


def analytic_optimum(a, cap):
    """min sum((x-a)^2) s.t. mean(x) <= cap, x in [0, 1]: x = clip(a - lam, 0, 1)."""
    if a.clamp(0, 1).mean() <= cap:
        return a.clamp(0, 1)
    lo, hi = 0.0, 2.0
    for _ in range(100):
        lam = (lo + hi) / 2
        if (a - lam).clamp(0, 1).mean() > cap:
            lo = lam
        else:
            hi = lam
    return (a - hi).clamp(0, 1)


def run(a, cap, x0, updates=60, mask=None):
    x, state = x0.clone(), None
    for _ in range(updates):
        # objective is normalised by N so that it is order one
        f0_grad = 2 * (x - a) / N
        g = (x.mean() - cap).reshape(1)
        g_grad = (torch.ones_like(x) / N)[None]
        x, state = mma_update(x, f0_grad, g, g_grad, state, mask=mask)
    return x


def test_mma_solves_a_constrained_quadratic():
    gen = torch.Generator().manual_seed(0)
    a = torch.rand(N, generator=gen, dtype=torch.float64)
    x = run(a, 0.3, torch.full((N,), 0.5, dtype=torch.float64))
    assert (x - analytic_optimum(a, 0.3)).abs().max() < 1e-3


def test_mma_handles_mixed_sign_gradients():
    gen = torch.Generator().manual_seed(2)
    a = torch.rand(N, generator=gen, dtype=torch.float64) * 1.6 - 0.3
    x0 = torch.rand(N, generator=gen, dtype=torch.float64)  # gradients of both signs
    x = run(a, 0.5, x0)
    assert (x - analytic_optimum(a, 0.5)).abs().max() < 1e-3


def test_mma_leaves_masked_cells_alone():
    gen = torch.Generator().manual_seed(3)
    a = torch.rand(N, generator=gen, dtype=torch.float64)
    x0 = torch.full((N,), 0.5, dtype=torch.float64)
    mask = torch.arange(N) % 2 == 0
    x = run(a, 0.3, x0, updates=10, mask=mask)
    assert (x[~mask] == 0.5).all()
    assert (x[mask] != 0.5).any()


def test_output_matches_input_dtype_and_device():
    x = torch.full((N,), 0.5, dtype=torch.float32)
    out, _ = mma_update(x, torch.ones(N) / N, torch.tensor([0.1]), torch.ones(1, N) / N, None)
    assert out.dtype == x.dtype and out.device == x.device


def test_float32_mixed_sign_gradient():
    gen = torch.Generator().manual_seed(4)
    a = torch.rand(N, generator=gen, dtype=torch.float64) * 1.6 - 0.3
    x0 = torch.rand(N, generator=gen, dtype=torch.float32)
    f0_grad0 = 2 * (x0.double() - a)
    assert (f0_grad0 > 0).any() and (f0_grad0 < 0).any()
    x = run(a.float(), 0.5, x0).double()
    assert (x - analytic_optimum(a, 0.5)).abs().max() < 2e-3


def test_float32_infeasible_start():
    gen = torch.Generator().manual_seed(5)
    a = torch.rand(N, generator=gen, dtype=torch.float64)
    x0 = torch.full((N,), 0.9, dtype=torch.float32)  # mean 0.9 > cap 0.3
    x = run(a.float(), 0.3, x0)
    assert x.dtype == torch.float32
    assert (x.double() - analytic_optimum(a, 0.3)).abs().max() < 2e-3


@pytest.mark.parametrize("same_count", [False, True])
def test_changed_mask_resets_history(same_count):
    gen = torch.Generator().manual_seed(6)
    a = torch.rand(N, generator=gen, dtype=torch.float64)
    x = torch.full((N,), 0.5, dtype=torch.float64)
    mask1 = torch.arange(N) % 2 == 0
    mask2 = ~mask1 if same_count else torch.arange(N) % 3 == 0
    state = None
    for m in (mask1, mask1):
        x, state = mma_update(
            x, 2 * (x - a) / N, (x.mean() - 0.3).reshape(1), torch.ones(1, N) / N, state, mask=m
        )
    frozen = x[~mask2].clone()
    with pytest.warns(UserWarning, match="mask changed"):
        x2, state2 = mma_update(
            x, 2 * (x - a) / N, (x.mean() - 0.3).reshape(1), torch.ones(1, N) / N, state, mask=mask2
        )
    assert (x2[~mask2] == frozen).all()
    assert state2.iteration == 1 and torch.isfinite(x2).all()


def filtered_compliance_run(n=1000, radius=2, steps=150, vf=0.3):
    """1-D toy: J = sum c / (1e-4 + rho^3), rho a hat-filtered x, mean(rho) <= vf.

    The filter couples neighbouring cells, as in topology optimisation; returns f = J / J0 per
    step and the max |x_new - x| per step.
    """
    g = torch.Generator().manual_seed(1)
    c = torch.rand(n, generator=g, dtype=torch.float64) + 0.1
    w = 1 - torch.arange(-radius, radius + 1, dtype=torch.float64).abs() / (radius + 1)
    w = (w / w.sum())[None, None]

    def smooth(v):
        return torch.nn.functional.conv1d(v[None, None], w, padding=radius)[0, 0]

    norm = smooth(torch.ones(n, dtype=torch.float64))
    x, state, fs, changes, J0 = torch.full((n,), vf, dtype=torch.float64), None, [], [], None
    for _ in range(steps):
        xv = x.clone().requires_grad_(True)
        rho = smooth(xv) / norm
        J = (c / (1e-4 + rho**3)).sum()
        (dJ,) = torch.autograd.grad(J, xv, retain_graph=True)
        (dv,) = torch.autograd.grad(rho.mean(), xv)
        J0 = float(J.detach()) if J0 is None else J0
        fs.append(float(J.detach()) / J0)
        g_val = (rho.detach().mean() / vf - 1).reshape(1)
        x_new, state = mma_update(x, dJ / J0, g_val, (dv / vf)[None], state, move=0.2)
        changes.append(float((x_new - x).abs().max()))
        x = x_new
    return fs, changes


def test_asymptote_cap_keeps_a_filtered_problem_descending(monkeypatch):
    import trabec.topopt.mma as mma

    # Control of the OLD behaviour (Svanberg's 10-span clip bursts: the objective rises again and
    # again). It pins that version, not a requirement: delete it, do not "fix" it, if a later MMA
    # change (GCMMA, other p/q terms) no longer bursts at 10 spans.
    monkeypatch.setattr(mma, "_ASY_MAX", 10.0)
    fs, _ = filtered_compliance_run()
    rises = [b - a for a, b in zip(fs[10:], fs[11:], strict=False)]
    assert sum(r > 1e-3 for r in rises) >= 10

    monkeypatch.undo()
    fs, changes = filtered_compliance_run()
    rises = [b - a for a, b in zip(fs[10:], fs[11:], strict=False)]
    assert max(rises) < 1e-6  # monotone descent after the first steps
    streaks = [max(changes[i - 2 : i + 1]) < 0.01 for i in range(2, len(changes))]
    assert any(streaks)  # a 0.01 change rule is met


def test_failed_dual_solve_raises(monkeypatch):
    import scipy.optimize

    import trabec.topopt.mma as mma

    def gives_up(fun, x0, **kw):  # stops at lam = 0 although the constraint is violated
        return scipy.optimize.OptimizeResult(x=np.zeros_like(x0), success=False, message="forced")

    monkeypatch.setattr(mma, "minimize", gives_up)
    x = torch.full((N,), 0.5, dtype=torch.float64)
    g = torch.tensor([1.0], dtype=torch.float64)  # mean 0.5 against a cap of 0.25: infeasible
    with pytest.raises(RuntimeError, match="dual solve failed"):
        mma_update(x, torch.ones_like(x) / N, g, (torch.ones_like(x) / N)[None], None)
