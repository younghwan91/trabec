"""Device handling on CUDA (L3): direct callers may hold `ke` on the CPU."""

import pytest
import torch

from tests.fem.test_multigrid import irregular_problem
from trabec.fem.element import hex8_ke
from trabec.fem.multigrid import build_mg
from trabec.fem.operator import apply_K, cross_energy, diag_K
from trabec.fem.solve import solve

NU = 0.35

pytestmark = [
    pytest.mark.gpu,
    pytest.mark.skipif(not torch.cuda.is_available(), reason="needs CUDA"),
]


def test_operators_accept_a_cpu_ke_with_cuda_fields():
    E, F, fixed, active = irregular_problem(seed=0)
    ke = hex8_ke(NU)  # stays on the CPU
    cuda = torch.device("cuda")
    Ec, Fc, fixedc = E.to(cuda), F.to(cuda), fixed.to(cuda)
    for dtype in (torch.float64, torch.float32):
        out = apply_K(Fc.to(dtype), Ec.to(dtype), ke, 3.0, fixedc)
        ref = apply_K(F.to(dtype), E.to(dtype), ke, 3.0, fixed)
        assert out.device.type == "cuda" and out.dtype == dtype
        assert torch.allclose(out.cpu(), ref, rtol=1e-5, atol=1e-5 * ref.abs().max())
    assert torch.allclose(diag_K(Ec, ke, 3.0, fixedc).cpu(), diag_K(E, ke, 3.0, fixed))
    ce = cross_energy(Fc[0], Fc[1], ke, 3.0)
    assert torch.allclose(ce.cpu(), cross_energy(F[0], F[1], ke, 3.0))
    M = build_mg(Ec, fixed, ke, 3.0, active)
    z = M(Fc.float())
    assert z.device.type == "cuda" and torch.isfinite(z).all()


@pytest.mark.parametrize("precond", ["jacobi", "mg"])
def test_float32_solve_on_cuda_matches_the_cpu(precond):
    E, F, fixed, active = irregular_problem(seed=1)
    ke = hex8_ke(NU)
    kw = dict(tol=1e-6, max_iter=20000, precond=precond, active=active)
    gpu = solve(E.cuda(), F.float().cuda(), fixed, ke, 3.0, **kw)
    cpu = solve(E, F.float(), fixed, ke, 3.0, **kw)
    assert gpu.converged and cpu.converged and gpu.preconditioner == precond
    assert gpu.device.type == "cuda" and gpu.dtype == torch.float32
    rel = (gpu.u.cpu() - cpu.u).flatten(1).norm(dim=1) / cpu.u.flatten(1).norm(dim=1)
    assert (rel <= 1e-4).all()
