"""The hybrid loop (P0.5 plan, Task 4): warm-up, cadence, trust checks with misses and re-entry,
the signal, the FEM finish, the preview, truth isolation and the cost counts."""

from dataclasses import replace
from pathlib import Path

import pytest
import torch

from tests.hybrid.fakes import (
    FEM_J,
    FEM_SECONDS,
    SURROGATE_J,
    WORK,
    FakeFem,
    RaisingEvaluator,
    ScriptedSignal,
    ScriptedSurrogate,
    fem_gradient,
)
from trabec.examples import load_problem
from trabec.hybrid.cost import WorkModel, fem_seconds
from trabec.hybrid.loop import (
    HybridConfig,
    HybridEvaluator,
    design_cosine,
    make_session,
    run_hybrid,
)
from trabec.surrogate.oracle import ErrorModel, OracleSurrogate, truth_evaluator
from trabec.topopt.optimize import (
    CONVERGED_STREAK,
    FemEvaluator,
    OptConfig,
    binarize,
    evaluate_binary,
    optimize,
)

CANTILEVER = Path(__file__).resolve().parents[2] / "problems" / "cantilever.yaml"
# the final beta (2) is never reached in these short runs, so nothing converges early
LONG = OptConfig(beta_schedule=((0, 1.0), (1000, 2.0)))
# one beta stage and a loose change rule: a fake run converges in a few dozen steps
SHORT = OptConfig(beta_schedule=((0, 1.0),), change_tol=0.02)


@pytest.fixture(scope="module")
def P():
    return load_problem(CANTILEVER)


def fem_steps(r):
    return [i for i, row in enumerate(r.rows) if row["info"]["fem_called"]]


def test_fem_steps_follow_warmup_and_cadence(P):
    r = run_hybrid(P, FakeFem(), ScriptedSurrogate(), HybridConfig(warmup_fem=5, cadence=4,
                   max_steps=20), LONG, WORK)  # fmt: skip
    assert fem_steps(r)[:8] == [0, 1, 2, 3, 4, 9, 14, 19]
    assert [r.rows[i]["info"]["trigger"] for i in (0, 4, 9)] == ["warmup", "warmup", "cadence"]
    assert r.triggers["warmup"] == 5 and r.triggers["cadence"] == 3
    assert not r.finished and not r.verified and len(r.rows) == 20


def test_zero_cadence_never_calls_fem_after_the_warmup(P):
    r = run_hybrid(P, FakeFem(), ScriptedSurrogate(), HybridConfig(warmup_fem=3, cadence=0,
                   max_steps=15), LONG, WORK)  # fmt: skip
    assert fem_steps(r) == [0, 1, 2]


def test_one_miss_does_not_switch_two_do_and_good_checks_bring_it_back(P):
    sur = ScriptedSurrogate(script={9: -1.0, 14: -1.0})  # opposite gradient: cosine -1
    r = run_hybrid(P, FakeFem(), sur, HybridConfig(warmup_fem=5, cadence=4, max_steps=24),
                   LONG, WORK)  # fmt: skip
    modes = [row["info"]["mode"] for row in r.rows]
    checks = {i: r.rows[i]["info"]["cos_check"] for i in fem_steps(r)}
    assert checks[9] == pytest.approx(-1.0) and checks[14] == pytest.approx(-1.0)
    assert modes[10] == "surrogate" and modes[15] == "fem"  # one miss at 9; second miss at 14
    assert modes[16] == "fem" and modes[17] == "surrogate"  # good checks at 15 and 16 (reentry 2)
    assert r.rows[15]["info"]["trigger"] == "fem_mode"
    assert fem_steps(r) == [0, 1, 2, 3, 4, 9, 14, 15, 16, 21]  # cadence restarts after re-entry


def test_a_good_check_resets_the_miss_count(P):
    sur = ScriptedSurrogate(script={9: -1.0, 19: -1.0})  # misses at 9 and 19, good check at 14
    r = run_hybrid(P, FakeFem(), sur, HybridConfig(warmup_fem=5, cadence=4, max_steps=24),
                   LONG, WORK)  # fmt: skip
    assert all(row["info"]["mode"] == "surrogate" for row in r.rows)


def test_signal_calls_fem_and_its_gradient_is_used(P):
    fem, sur = FakeFem(), ScriptedSurrogate(script={7: 0.5})
    cfg = HybridConfig(warmup_fem=5, cadence=0, signal_threshold=1.0, max_steps=10)
    r = run_hybrid(P, fem, sur, cfg, LONG, WORK, signal=ScriptedSignal({7: 2.0}))
    assert fem_steps(r) == [0, 1, 2, 3, 4, 7]
    row7, row6 = r.rows[7], r.rows[6]
    assert row7["info"]["trigger"] == "signal" and row7["info"]["signal"] == 2.0
    assert row7["info"]["source"] == "fem" and row7["J"] == FEM_J  # the session got the FEM's
    assert row6["info"]["source"] == "surrogate" and row6["J"] == SURROGATE_J
    assert row7["info"]["surrogate_info"]["source"] == "surrogate"
    assert [a[0] for a in sur.anchors] == [0, 1, 2, 3, 4, 7]  # on_fem at every FEM step
    assert all(J == FEM_J for _, J in sur.anchors)


def test_the_returned_gradient_is_the_fems_at_fem_steps(P):
    hyb = HybridEvaluator(FakeFem(), ScriptedSurrogate(script={0: 3.0, 1: 3.0}),
                          HybridConfig(warmup_fem=1, cadence=0), design=P.domain.design,
                          opt=LONG)  # fmt: skip
    rho = torch.full(P.domain.design.shape, 0.3, dtype=torch.float64)
    assert torch.equal(hyb.evaluate(rho, 0).dJ_drho, fem_gradient(rho))  # warm-up: FEM
    assert torch.equal(hyb.evaluate(rho, 1).dJ_drho, 3.0 * fem_gradient(rho))  # surrogate


def test_run_never_ends_on_a_surrogate_step(P):
    r = run_hybrid(P, FakeFem(), ScriptedSurrogate(), HybridConfig(warmup_fem=2, cadence=4,
                   max_steps=200), SHORT, WORK)  # fmt: skip
    assert r.finished and r.verified and r.finished_by == "change"
    assert r.finished_at == len(r.rows) - 1
    first = r.finishing_from
    assert r.finishing_by in ("session", "fem_flat") and r.unfinished_reason is None
    if r.finishing_by == "session":
        assert first == next(i for i, row in enumerate(r.rows) if row["converged"])
    assert r.finished_at > first  # entry only starts the FEM finish
    assert all(row["info"]["trigger"] == "finish" for row in r.rows[first + 1 :])
    last = r.rows[-CONVERGED_STREAK:]
    assert all(x["info"]["fem_called"] and x["change"] < SHORT.change_tol for x in last)
    assert all(x["beta"] == SHORT.beta_schedule[-1][1] for x in last)


def test_preview_never_calls_fem(P):
    cfg = HybridConfig(preview=True, warmup_fem=0, max_steps=200)
    r = run_hybrid(P, RaisingEvaluator(), ScriptedSurrogate(), cfg, SHORT, WORK)
    assert r.cost.n_fem == 0 and r.cost.n_finetune == 0 and r.cost.fem_seconds == 0.0
    assert r.finished and r.preview and not r.verified
    assert r.finished_at == len(r.rows) - 1 and r.finished_by in ("change", "objective")


def test_preview_needs_no_warmup():
    with pytest.raises(ValueError, match="warmup_fem=0"):
        HybridConfig(preview=True)


def test_the_preview_stop_reads_the_truths_J_not_the_surrogates(P):
    """The surrogate's J saws up and down (its f never looks flat), the J it reports as the
    truth's is constant: the preview stops by the objective rule on the truth's f."""
    sur = ScriptedSurrogate(J_of=lambda k: SURROGATE_J + 0.1 * (k % 9))
    opt = OptConfig(beta_schedule=((0, 1.0),), change_tol=1e-9)  # change rule never fires
    r = run_hybrid(P, RaisingEvaluator(), sur, HybridConfig(preview=True, warmup_fem=0,
                   max_steps=200), opt, WORK)  # fmt: skip
    assert r.finished and r.finished_by == "objective" and r.finishing_from is None
    assert not any(row["converged"] for row in r.rows)  # the session's rule on its J: never


def test_a_preview_without_a_truth_J_is_refused(P):
    cfg = HybridConfig(preview=True, warmup_fem=0, max_steps=5)
    with pytest.raises(ValueError, match="J_true"):
        run_hybrid(P, RaisingEvaluator(), ScriptedSurrogate(report_truth=False), cfg, SHORT, WORK)


def test_the_change_only_preview_stop_ignores_f(P):
    sur = ScriptedSurrogate(report_truth=False)  # the change rule needs no J at all
    cfg = HybridConfig(preview=True, warmup_fem=0, max_steps=200, preview_stop="change")
    r = run_hybrid(P, RaisingEvaluator(), sur, cfg, SHORT, WORK)
    assert r.finished and r.finished_by == "change"
    assert all(x["change"] < SHORT.change_tol for x in r.rows[-CONVERGED_STREAK:])
    never = OptConfig(beta_schedule=((0, 1.0),), change_tol=1e-9)
    r = run_hybrid(P, RaisingEvaluator(), sur, replace(cfg, max_steps=60), never, WORK)
    assert not r.finished and r.unfinished_reason == "preview_stop_not_met"


# change rule never fires, so the session's own flag can only come from its objective rule
SAW_OPT = OptConfig(beta_schedule=((0, 1.0),), change_tol=1e-9)


# one warm-up FEM step and cadence 8: FEM at 0, 9, 18, ..., never two FEM steps 10 apart
SAW_CFG = HybridConfig(warmup_fem=1, cadence=8, max_steps=300)


def saw():
    """Surrogate J saws with period 9 (cadence 8 + 1), FEM J is constant: before finishing, the
    session's objective window (10) never compares two equal f, so `session.converged` cannot
    fire (in finishing every step is FEM and it does)."""
    return ScriptedSurrogate(J_of=lambda k: SURROGATE_J + 0.1 * (k % 9))


def test_finishing_starts_even_if_the_session_never_converges(P):
    r = run_hybrid(P, FakeFem(), saw(), SAW_CFG, SAW_OPT, WORK)
    assert not any(row["converged"] for row in r.rows[: r.finishing_from + 1])
    assert r.finishing_by == "fem_flat" and r.finishing_from is not None
    entry = r.rows[r.finishing_from]  # FEM, and the FEM f obj_window+ steps back is the same
    assert entry["info"]["fem_called"] and entry["change"] < SAW_OPT.obj_change_cap
    assert r.finishing_from == 18  # FEM at 0, 9, 18: 18 is the first with an FEM step 10+ back
    assert r.finished and r.verified and r.finished_by == "objective"
    assert all(x["info"]["fem_called"] for x in r.rows[r.finishing_from + 1 :])


def test_unfinished_runs_record_why(P):
    cfg = SAW_CFG
    r = run_hybrid(P, FakeFem(), saw(), replace(cfg, max_steps=8), SAW_OPT, WORK)
    assert not r.finished and r.unfinished_reason == "never_entered_finishing"
    assert r.finishing_from is None and not r.verified
    full = run_hybrid(P, FakeFem(), saw(), cfg, SAW_OPT, WORK)
    cut = full.finishing_from + 3  # entered, but the objective window needs 11 FEM steps
    r = run_hybrid(P, FakeFem(), saw(), replace(cfg, max_steps=cut), SAW_OPT, WORK)
    assert not r.finished and r.unfinished_reason == "finish_not_met"
    assert r.finishing_from == full.finishing_from


def test_the_finish_and_the_warmup_follow_the_baseline():
    with pytest.raises(ValueError, match="CONVERGED_STREAK"):
        HybridConfig(finish_streak=CONVERGED_STREAK - 1)
    with pytest.raises(ValueError, match="warmup_fem >= 1"):
        HybridConfig(warmup_fem=0)


def test_the_charged_fem_must_report_scales_and_a_surrogate_may_not(P):
    class NoScalesFem(FakeFem):
        def evaluate(self, rho, iteration):
            ev = super().evaluate(rho, iteration)
            del ev.info["scales"]
            return ev

    cfg = HybridConfig(warmup_fem=1, max_steps=2)
    with pytest.raises(ValueError, match="no per-case scales"):
        run_hybrid(P, NoScalesFem(), ScriptedSurrogate(), cfg, LONG, WORK)
    r = run_hybrid(P, FakeFem(), ScriptedSurrogate(scales=None), cfg, LONG, WORK)
    assert r.rows[0]["info"]["scales_checked"] is False
    r = run_hybrid(P, FakeFem(), ScriptedSurrogate(), cfg, LONG, WORK)
    assert r.rows[0]["info"]["scales_checked"] is True


def test_counts_add_up(P):
    sur = ScriptedSurrogate(script={9: -1.0, 14: -1.0})
    r = run_hybrid(P, FakeFem(), sur, HybridConfig(warmup_fem=5, cadence=4, max_steps=24),
                   LONG, WORK)  # fmt: skip
    c = r.cost
    assert c.n_steps == len(r.rows) == 24
    assert c.n_surrogate == c.n_steps == sur.calls and c.n_finetune == c.n_fem == 10
    assert c.fem_seconds == pytest.approx(10 * FEM_SECONDS)
    assert c.overhead_seconds == pytest.approx(24 * WORK.overhead_s)
    assert sum(r.triggers.values()) == c.n_fem


def test_the_truth_cannot_be_the_charged_evaluator(P):
    truth = truth_evaluator(P, "jacobi")
    oracle = OracleSurrogate(truth, ErrorModel(), P.domain, seed=0)
    with pytest.raises(ValueError, match="own instance"):
        HybridEvaluator(truth, oracle, HybridConfig(), design=P.domain.design, opt=LONG)


def test_the_hybrid_evaluator_offers_no_state_to_warm_start_from(P):
    hyb = HybridEvaluator(FakeFem(), ScriptedSurrogate(), HybridConfig(), design=P.domain.design,
                          opt=LONG)  # fmt: skip
    assert not hasattr(hyb, "u") and not hasattr(hyb, "warm_start_from")


def test_an_aside_evaluation_is_refused(P):
    hyb = HybridEvaluator(FakeFem(), ScriptedSurrogate(), HybridConfig(), design=P.domain.design,
                          opt=LONG)  # fmt: skip
    s = make_session(P, hyb, LONG, x_init=torch.where(P.domain.design, 0.3, 0.0).double())
    row = s.step()  # x_init without J0: the session evaluates the uniform design aside
    with pytest.raises(RuntimeError, match="aside"):
        hyb.observe(row, s)


def test_design_cosine():
    d = torch.tensor([[[True, True, False]]])
    a = torch.tensor([[[1.0, 0.0, 5.0]]])
    assert design_cosine(a, torch.tensor([[[2.0, 0.0, -9.0]]]), d) == pytest.approx(1.0)
    assert design_cosine(a, torch.tensor([[[0.0, 1.0, 5.0]]]), d) == pytest.approx(0.0)
    assert design_cosine(0 * a, 0 * a, d) == 1.0


def test_truth_never_warm_starts_the_charged_fem(P):
    """Real cantilever FEM and oracle: the charged evaluator's state field is untouched by
    surrogate steps, the truth is a different object, and only FEM rows are charged."""
    fem = FemEvaluator(P.domain, P.basis, P.cases, P.settings, precond="mg")
    truth = truth_evaluator(P, "mg")
    oracle = OracleSurrogate(truth, ErrorModel(white=0.2), P.domain, seed=0)
    seen = []
    r = run_hybrid(P, fem, oracle, HybridConfig(warmup_fem=2, cadence=4, max_steps=10), LONG,
                   WORK, callback=lambda s, row: seen.append((row["info"]["fem_called"], fem.u,
                                                              truth.u)))  # fmt: skip
    assert truth is not fem and fem_steps(r) == [0, 1, 6]
    for (called, u, tu), (_, u_prev, _) in zip(seen[1:], seen[:-1], strict=True):
        if not called:
            assert u is u_prev  # a surrogate step leaves the charged FEM's guess alone
        assert u is not tu
    assert r.cost.fem_seconds == pytest.approx(
        sum(fem_seconds(r.rows[i]["info"], WORK) for i in fem_steps(r))
    )
    assert all("charge" not in r.rows[i]["info"] for i in fem_steps(r))
    assert all(r.rows[i]["info"]["charge"] == "surrogate" for i in (2, 3, 4, 5, 7))
    assert len(r.cos_true) == 7 and all(0.9 < c < 1.0 for c in r.cos_true)


def test_mismatched_scales_are_refused(P):
    fem = FemEvaluator(P.domain, P.basis, P.cases, P.settings, precond="mg",
                       scales=[1.0, 1.0])  # fmt: skip
    oracle = OracleSurrogate(truth_evaluator(P, "mg"), ErrorModel(), P.domain, seed=0)
    with pytest.raises(ValueError, match="scales"):
        run_hybrid(P, fem, oracle, HybridConfig(warmup_fem=1, max_steps=2), LONG, WORK)


# Full cantilever runs (h = 2.5, the default OptConfig): ~15-60 s each on one thread.
WORK_ZERO = WorkModel("cantilever", "mg", 1, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)


@pytest.mark.slow
def test_perfect_oracle_matches_the_fem_baseline(P):
    opt = OptConfig()
    base = optimize(P.domain, P.settings,
                    FemEvaluator(P.domain, P.basis, P.cases, P.settings, precond="mg"), opt,
                    penalties=P.penalties)  # fmt: skip
    fem = FemEvaluator(P.domain, P.basis, P.cases, P.settings, precond="mg")
    oracle = OracleSurrogate(truth_evaluator(P, "mg"), ErrorModel(), P.domain, seed=0)
    r = run_hybrid(P, fem, oracle, HybridConfig(), opt, WORK_ZERO)
    vf = P.settings.volume_fraction

    def J_bin(rho):
        d = binarize(rho, P.domain, vf)
        return evaluate_binary(d, P.domain, P.basis, P.cases, P.settings,
                               scales=base.scales)["overall"]["J"]  # fmt: skip

    jb, jh = J_bin(base.rho), J_bin(r.rho)
    assert r.verified
    assert abs(jh - jb) / jb < 0.005, (jh, jb)
    assert abs(len(r.rows) - len(base.history)) / len(base.history) < 0.10, (
        len(r.rows), len(base.history))  # fmt: skip
    assert r.cost.n_fem < len(r.rows)


@pytest.mark.slow
def test_a_noisy_oracle_run_finishes_on_fem_steps(P):
    opt = OptConfig()
    fem = FemEvaluator(P.domain, P.basis, P.cases, P.settings, precond="mg")
    oracle = OracleSurrogate(truth_evaluator(P, "mg"), ErrorModel(white=0.3), P.domain, seed=0)
    r = run_hybrid(P, fem, oracle, HybridConfig(cadence=8), opt, WORK_ZERO)
    assert r.verified and r.finished_at == len(r.rows) - 1
    final = opt.beta_schedule[-1][1]
    if r.finished_by == "change":
        tail = r.rows[-3:]
        assert all(x["change"] < opt.change_tol for x in tail)
    else:
        tail = r.rows[-(opt.obj_window + 1) :]
        f = [x["f"] for x in tail]
        assert abs(f[-1] - f[0]) < opt.obj_tol * abs(f[-1])
    assert all(x["info"]["fem_called"] and x["beta"] == final for x in tail)


def baseline_stop(rows, opt, f_of):
    """`OptSession`'s two rules, re-implemented here, on the f that `f_of(row)` gives."""
    final, streak, fs = opt.beta_schedule[-1][1], 0, []
    for row in rows:
        at_final = row["beta"] == final
        streak = streak + 1 if (at_final and row["change"] < opt.change_tol) else 0
        flat = False
        if at_final:
            fs.append(f_of(row))
            if len(fs) > opt.obj_window:
                flat = abs(fs[-1] - fs[-1 - opt.obj_window]) < opt.obj_tol * abs(fs[-1])
                flat = flat and row["change"] < opt.obj_change_cap
        if streak >= CONVERGED_STREAK or flat:
            return row["iteration"]
    return None


@pytest.mark.slow
def test_a_perfect_oracle_preview_stops_no_earlier_than_the_baseline(P):
    """Review C1: the preview stops by the baseline's rules on the truth's f, not on the oracle's
    J extrapolated from the uniform design (which stopped this preview at step 139)."""
    opt = OptConfig()
    base = optimize(P.domain, P.settings,
                    FemEvaluator(P.domain, P.basis, P.cases, P.settings, precond="mg"), opt,
                    penalties=P.penalties)  # fmt: skip
    oracle = OracleSurrogate(truth_evaluator(P, "mg"), ErrorModel(), P.domain, seed=0)
    cfg = HybridConfig(preview=True, warmup_fem=0)
    r = run_hybrid(P, RaisingEvaluator(), oracle, cfg, opt, WORK_ZERO)
    assert r.finished and not r.verified and r.cost.n_fem == 0

    def true_f(row):
        return row["f"] + (row["info"]["J_true"] - row["J"]) / row["J0"]

    assert r.finished_at == baseline_stop(r.rows, opt, true_f)  # the same trajectory
    assert r.finished_at >= base.converged_at, (r.finished_at, base.converged_at)
    # the rule on the oracle's own J would have stopped this trajectory well before
    assert baseline_stop(r.rows, opt, lambda row: row["f"]) < 0.8 * r.finished_at
