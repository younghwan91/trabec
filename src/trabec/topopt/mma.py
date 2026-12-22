"""Method of Moving Asymptotes (Svanberg, 1987) for one objective and m constraints g <= 0.

Written from the published method. Each step builds the convex separable approximation, solves
its dual over the multipliers with bounded L-BFGS, and recovers the primal point in closed form.
Constraint violation is relaxed through an elastic variable with linear price ``c``, so keep f0
and g normalised to order one (a price of 1000 then means "nearly hard").

Asymptotes: Svanberg's update (widen x1.2 where a cell keeps moving the same way, narrow x0.7 where
it oscillates), but kept within ``_ASY_MAX`` = 1 span of x instead of the usual 10 spans. Far
asymptotes make the approximation nearly linear over the whole box, so the subproblem becomes a
linear program bounded only by the move limit; on a filtered (non-separable) objective the cells
that drifted monotonically for ~12 steps then all jump at the move limit together and the
objective rises. Measured on a 1-D filtered compliance toy (tests/topopt/test_mma.py): 40+ rises
above 1e-3 at 10 spans; capped at 1 span it descends monotonically after the first steps and meets
a 0.01 change rule. On the h = 6 example problem with the cap, f did not rise in 200 steps, but
the change there stays at 0.03-0.04 at beta 8, so the toy's convergence claim does not carry
over.
"""

from __future__ import annotations

import warnings
from dataclasses import dataclass

import numpy as np
import torch
from scipy.optimize import minimize

_ASY_MAX = 1.0  # outer bound on |x - asymptote| in spans (Svanberg's default is 10)
_ASY_MIN = 0.01  # inner bound
_DUAL_TOL = 1e-6  # accepted KKT violation of an "abnormal" dual solve (g is order one)


@dataclass
class MMAState:
    """History MMA needs between iterations (moving cells only, flattened).

    ``sel`` records which cells moved. If the next call uses a different mask, the history no
    longer lines up with the cells, so it is discarded (with a warning) and MMA restarts from
    its initial asymptotes.
    """

    iteration: int
    sel: np.ndarray
    x_prev1: np.ndarray | None
    x_prev2: np.ndarray | None
    low: np.ndarray
    upp: np.ndarray


def _asymptotes(x, span, state, init=0.5):
    if state is None or state.iteration < 2:
        return x - init * span, x + init * span
    zzz = (x - state.x_prev1) * (state.x_prev1 - state.x_prev2)
    factor = np.where(zzz > 0, 1.2, np.where(zzz < 0, 0.7, 1.0))
    low = x - factor * (state.x_prev1 - state.low)
    upp = x + factor * (state.upp - state.x_prev1)
    low = np.clip(low, x - _ASY_MAX * span, x - _ASY_MIN * span)
    upp = np.clip(upp, x + _ASY_MIN * span, x + _ASY_MAX * span)
    return low, upp


def mma_update(
    x: torch.Tensor,
    f0_grad: torch.Tensor,
    g: torch.Tensor,
    g_grad: torch.Tensor,
    state: MMAState | None,
    *,
    lower: float = 0.0,
    upper: float = 1.0,
    move: float = 0.2,
    mask: torch.Tensor | None = None,
    c: float = 1000.0,
) -> tuple[torch.Tensor, MMAState]:
    """One MMA step. ``g`` has shape (m,), ``g_grad`` (m, *x.shape); constraints are g <= 0.

    Only cells where ``mask`` is True move (all cells when it is None); the others keep their value.
    """
    shape, dtype, device = x.shape, x.dtype, x.device
    if mask is None:
        sel_np = np.ones(x.numel(), dtype=bool)
    else:
        sel_np = mask.detach().to(torch.bool).reshape(-1).cpu().numpy()
    if state is not None and not np.array_equal(state.sel, sel_np):
        warnings.warn("MMA mask changed; resetting the asymptote history", stacklevel=2)
        state = None

    x_all = x.detach().reshape(-1).cpu().numpy().astype(np.float64)
    x0 = x_all[sel_np]
    df0 = f0_grad.detach().reshape(-1).cpu().numpy().astype(np.float64)[sel_np]
    g_np = np.atleast_1d(g.detach().cpu().numpy().astype(np.float64))
    m = g_np.size
    dg = g_grad.detach().reshape(m, -1).cpu().numpy().astype(np.float64)[:, sel_np]

    span = upper - lower
    low, upp = _asymptotes(x0, span, state)
    alpha = np.maximum.reduce([np.full_like(x0, lower), low + 0.1 * (x0 - low), x0 - move * span])
    beta = np.minimum.reduce([np.full_like(x0, upper), upp - 0.1 * (upp - x0), x0 + move * span])

    ux, xl = upp - x0, x0 - low
    reg = 1e-5 / span

    def split(d):
        pos, neg = np.maximum(d, 0.0), np.maximum(-d, 0.0)
        return pos, neg

    pos, neg = split(df0)
    p0 = ux**2 * (1.001 * pos + 0.001 * neg + reg)
    q0 = xl**2 * (0.001 * pos + 1.001 * neg + reg)
    pos, neg = split(dg)
    P = ux**2 * (1.001 * pos + 0.001 * neg + reg)
    Q = xl**2 * (0.001 * pos + 1.001 * neg + reg)
    r = g_np - (P / ux + Q / xl).sum(axis=1)

    def primal(lam):
        sp = np.sqrt(p0 + lam @ P)
        sq = np.sqrt(q0 + lam @ Q)
        return np.clip((sp * low + sq * upp) / (sp + sq), alpha, beta)

    def neg_dual(lam):
        xs = primal(lam)
        iu, il = 1.0 / (upp - xs), 1.0 / (xs - low)
        w = lam @ r + ((p0 + lam @ P) * iu).sum() + ((q0 + lam @ Q) * il).sum()
        grad = r + P @ iu + Q @ il
        return -w, -grad

    res = minimize(
        neg_dual,
        np.zeros(m),
        jac=True,
        method="L-BFGS-B",
        bounds=[(0.0, c)] * m,
        options={"maxiter": 500, "ftol": 1e-15, "gtol": 1e-12},
    )
    if not res.success:
        # L-BFGS-B also stops "abnormally" when its line search cannot improve a dual that is
        # already optimal to rounding (6 of ~300 steps in the tests); accept those, refuse the rest.
        # Optimality of the bounded concave dual: the gradient (the subproblem's constraint value)
        # is ~0 for 0 < lam < c, <= 0 at lam = 0 and >= 0 at lam = c.
        lam = res.x
        grad = -neg_dual(lam)[1]
        viol = np.where(
            lam <= 0.0,
            np.maximum(grad, 0.0),
            np.where(lam >= c, np.maximum(-grad, 0.0), np.abs(grad)),
        )
        if float(viol.max()) > _DUAL_TOL:
            raise RuntimeError(
                f"MMA dual solve failed ({res.message}); KKT violation {float(viol.max()):.3g}"
            )
    x_new = primal(res.x)

    out = x_all.copy()
    out[sel_np] = x_new
    new_state = MMAState(
        iteration=1 if state is None else state.iteration + 1,
        sel=sel_np,
        x_prev1=x0,
        x_prev2=None if state is None else state.x_prev1,
        low=low,
        upp=upp,
    )
    return torch.from_numpy(out).reshape(shape).to(device=device, dtype=dtype), new_state
