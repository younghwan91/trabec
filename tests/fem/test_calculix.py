import importlib.util
from pathlib import Path

import pytest
import torch

from trabec.fem.element import hex8_ke
from trabec.fem.solve import solve

_spec = importlib.util.spec_from_file_location(
    "calculix_check", Path(__file__).resolve().parents[2] / "tools" / "calculix_check.py"
)
calculix_check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(calculix_check)

NU = 0.35

_MISSING = calculix_check.missing_ccx_reason()
pytestmark = [pytest.mark.fem, pytest.mark.skipif(_MISSING is not None, reason=str(_MISSING))]


def test_matches_calculix_on_the_same_mesh(tmp_path):
    shape, h = (12, 6, 6), 1.0
    i, j, k = torch.meshgrid(*(torch.arange(n) for n in shape), indexing="ij")
    checker = ((i // 2 + j // 2 + k // 2) % 2).bool()
    E = torch.where(checker, 1.0, 1e-2).to(torch.float64)
    fixed = torch.zeros(*(n + 1 for n in shape), dtype=torch.bool)
    fixed[0] = True
    F = torch.zeros(3, *(n + 1 for n in shape), dtype=torch.float64)
    F[2, -1] = -1.0 / F[2, -1].numel()
    F[1, -1, -1, -1] = 0.3  # an off-axis point load as well, so all three components matter

    u = solve(E, F[None], fixed, hex8_ke(NU), h, tol=1e-10, max_iter=20000)
    assert u.converged
    u_ref = calculix_check.run_ccx(E, F, fixed, NU, h, workdir=tmp_path)
    err = (u.u[0] - u_ref).abs().max() / u_ref.abs().max()
    print(f"max |u - u_ccx| / max |u_ccx| = {err:.3e}")
    # Measured 1.5e-7; 1e-3 was 7000x loose (review-main-fem L6). ccx prints 7 significant
    # digits, so the reference is rounded to ~5e-7 per value: 1e-6 is 2x above that print floor,
    # and the measured agreement is print-limited, not a solver-agreement figure.
    assert err <= 1e-6


@pytest.mark.parametrize("dtype", [torch.float64, torch.float32])
@pytest.mark.parametrize("precond", ["jacobi", "mg"])
def test_mg_float32_and_active_match_calculix(precond, dtype, tmp_path):
    # Test gap 2: the only CalculiX check was h = 1, Jacobi, float64. Here h = 2.5, a checker at
    # contrast 2^-13 (exact in float32, so one reference serves both dtypes), a partly inactive
    # block (E = 0 there since the void-grounding fix; ccx gets only the E > 0 elements) and two
    # loads; measured 3e-8 to 9.9e-8 for every combination (4e-8 to 1.1e-7 before, with the
    # inactive cells at E > 0; print-limited: ccx gives 7 significant digits, see above). run_ccx
    # gets the caller's `fixed` and `active` and must fix the nodes the solver fixes (L5).
    shape, h = (14, 7, 6), 2.5
    i, j, k = torch.meshgrid(*(torch.arange(n) for n in shape), indexing="ij")
    checker = ((i // 2 + j // 2 + k // 2) % 2).bool()
    E = torch.where(checker, 1900.0, 1900.0 / 8192).to(torch.float64)
    active = torch.ones(shape, dtype=torch.bool)
    active[10:, 4:, :] = False
    E = torch.where(active, E, 0.0)  # inactive cells carry nothing (solve refuses E > 0 there)
    fixed = torch.zeros(*(n + 1 for n in shape), dtype=torch.bool)
    fixed[0] = True
    F = torch.zeros(2, 3, *(n + 1 for n in shape), dtype=torch.float64)
    F[0, 2, -1, :4] = -1.0
    F[1, 1, 8, -1, -1] = 0.7
    F[1, 0, -1, 0, 0] = 0.4

    tol = 1e-10 if dtype == torch.float64 else 1e-6
    r = solve(
        E.to(dtype),
        F.to(dtype),
        fixed,
        hex8_ke(NU),
        h,
        tol=tol,
        max_iter=20000,
        precond=precond,
        active=active,
    )
    assert r.converged and r.preconditioner == precond
    for row in range(2):
        u_ref = calculix_check.run_ccx(E, F[row], fixed, NU, h, active=active, workdir=tmp_path)
        err = (r.u[row] - u_ref).abs().max() / u_ref.abs().max()
        assert err <= 1e-6
