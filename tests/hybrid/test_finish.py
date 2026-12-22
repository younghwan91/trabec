"""A hybrid run stops only on FEM-evaluated steps (P0.5 review I1)."""

from pathlib import Path

import pytest

from trabec.examples import load_problem
from trabec.hybrid.finish import FemFinish
from trabec.surrogate.oracle import ErrorModel, OracleSurrogate, truth_evaluator
from trabec.topopt.optimize import FemEvaluator, OptConfig, OptSession

CANTILEVER = Path(__file__).resolve().parents[2] / "problems" / "cantilever.yaml"
CFG = OptConfig()
FINAL = CFG.beta_schedule[-1][1]


def row(i, *, change=0.001, f=1.0, beta=FINAL, charge=None):
    info = {} if charge is None else {"charge": charge}
    return {"iteration": i, "change": change, "f": f, "beta": beta, "info": info}


def test_surrogate_steps_never_finish_however_converged_they_look():
    fin = FemFinish(CFG)
    for i in range(50):  # flat f and tiny change: both rules would fire at once
        assert not fin.observe(row(i, charge="surrogate"), fem_evaluated=False)
    assert not fin.done


def test_change_rule_needs_consecutive_fem_steps_at_the_final_beta():
    fin = FemFinish(CFG)
    flags = [True, False, True, True, False, True, True]  # never three FEM steps in a row
    for i, fem in enumerate(flags):
        assert not fin.observe(row(i), fem_evaluated=fem)
    assert not fin.observe(row(7, beta=FINAL / 2), fem_evaluated=True)  # not the final beta
    assert [fin.observe(row(8 + k), fem_evaluated=True) for k in range(3)] == [False, False, True]
    assert (fin.done_at, fin.done_by) == (10, "change")


def test_objective_rule_compares_fem_f_only():
    fin = FemFinish(CFG)
    w = CFG.obj_window
    # moving cells (change above change_tol, below the cap) and flat f, as at beta 8
    for i in range(w):
        assert not fin.observe(row(i, change=0.03), fem_evaluated=True)
    fin.observe(row(w, change=0.03, charge="surrogate"), fem_evaluated=False)  # restarts the window
    for k in range(w):
        assert not fin.observe(row(w + 1 + k, change=0.03), fem_evaluated=True)
    assert fin.observe(row(2 * w + 1, change=0.03), fem_evaluated=True)
    assert (fin.done_at, fin.done_by) == (2 * w + 1, "objective")


def test_a_fem_flag_on_a_surrogate_row_is_refused():
    with pytest.raises(ValueError, match="surrogate"):
        FemFinish(CFG).observe(row(0, charge="surrogate"), fem_evaluated=True)


def test_a_hybrid_run_never_stops_on_a_surrogate_step():
    """Cantilever: oracle steps first, where the session itself converges, then FEM steps; the
    run stops on the third FEM step at the final beta, never on a surrogate step."""
    p = load_problem(CANTILEVER)
    cfg = OptConfig(beta_schedule=((0, 1.0),), change_tol=0.5)  # loose: converges at once
    oracle = OracleSurrogate(truth_evaluator(p, "jacobi"), ErrorModel(white=0.2), p.domain, seed=0)
    fem = FemEvaluator(p.domain, p.basis, p.cases, p.settings, precond="jacobi")
    s = OptSession(p.domain, p.settings, oracle, cfg, penalties=p.penalties)
    fin = FemFinish(cfg)
    stopped_at = None
    for i in range(12):
        if i == 6:
            s.set_evaluator(fem)
        r = s.step()
        if fin.observe(r, fem_evaluated=s.evaluator is fem):
            stopped_at = i
            break
    assert s.converged_at is not None and s.converged_at < 6  # the session alone would stop here
    assert stopped_at == 8 and fin.done_at == 8 and fin.done_by == "change"
    assert s.history[stopped_at]["info"].get("charge") != "surrogate"
