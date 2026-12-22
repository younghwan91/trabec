import importlib.util
import json
from pathlib import Path

import torch

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("bench_solve", ROOT / "tools" / "bench_solve.py")
bench_solve = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bench_solve)


def test_bench_reports_a_converged_cpu_solve(capsys):
    argv = [str(ROOT / "problems" / "drone_frame.yaml"), "--h", "6", "--tol", "1e-2"]
    assert bench_solve.main([*argv, "--precond", "jacobi", "--repeats", "1"]) == 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert out["device"] == "cpu" and out["dtype"] == "float32" and out["h"] == 6.0
    assert out["grid_cells"] == [33, 33, 7] and out["n_dof"] == 3 * 34 * 34 * 8
    assert out["n_rhs"] == 17
    assert out["converged"] and out["rel_res_max"] <= 1e-2
    assert out["precond_reported"] == "jacobi"
    assert 1 <= out["iters_max"] <= out["iters_sum"]
    assert out["true_res_evals_max"] >= 1
    assert len(out["seconds_solve"]) == 1
    assert out["seconds_solve_min"] == out["seconds_solve_median"] > 0
    assert out["peak_gpu_memory_bytes"] is None
    # every timing stores the record trabec.runtime.configure returns (CLAUDE.md)
    assert out["runtime"]["threads"] == out["threads"] and out["runtime"]["torch"] == out["torch"]


def test_density_is_seeded_and_solid_where_required():
    solid = torch.zeros(4, 5, 3, dtype=torch.bool)
    solid[0] = True
    a = bench_solve.simp_density((4, 5, 3), solid, seed=1)
    b = bench_solve.simp_density((4, 5, 3), solid, seed=1)
    assert (a == b).all() and (a[0] == 1).all()
    assert float(a.min()) >= 0 and float(a.max()) <= 1


def test_bench_row_records_every_per_solve_field(capsys):
    """A timing row says what ran: preconditioner, dtype, device, work counters, restarts."""
    argv = [str(ROOT / "problems" / "cantilever.yaml"), "--h", "5", "--tol", "1e-2"]
    assert bench_solve.main([*argv, "--precond", "mg", "--repeats", "1"]) == 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert out["grid_cells"] == [12, 4, 4] and out["converged"]
    assert out["precond_solve"] == "mg" and out["precond_reported"] in ("mg", "jacobi-fallback")
    assert out["dtype_solve"] == "float32" and out["device_solve"] == "cpu"
    assert out["stagnant_restarts_sum"] == out["stagnant_restarts_max"] == 0
    assert out["iters_mg_sum"] + out["iters_jacobi_sum"] == out["iters_sum"] >= 1
    assert out["work_sum"] >= out["work_max"] >= out["iters_max"]
    assert out["fell_back_rows"] == 0 and out["fallback_reason"] is None
    assert out["stop_reasons"] == {"converged": out["n_rhs"]}
