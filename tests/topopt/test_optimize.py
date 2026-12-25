import math
import time
from dataclasses import replace
from pathlib import Path

import pytest
import torch

import trabec.topopt.robust as robust
from trabec.examples import load_problem
from trabec.examples.drone_frame.geometry import FrameParams, build_frame
from trabec.fem.element import hex8_ke
from trabec.fem.solve import solve
from trabec.problem.domain import Domain
from trabec.problem.loads import LoadBasis
from trabec.problem.problem import Penalty
from trabec.problem.reference import compare_to_reference
from trabec.problem.spec import Case, Material, RunSettings
from trabec.topopt.density import physical_density, volume_fraction
from trabec.topopt.optimize import (
    TOL_SCHEDULES,
    DesignRefused,
    Evaluation,
    FemEvaluator,
    OptConfig,
    OptSession,
    binarize,
    connectivity,
    evaluate_binary,
    optimize,
    prolong_design,
)
from trabec.topopt.robust import uniform_case_scales, void_removed_gram

DEFAULT = Path(__file__).resolve().parents[2] / "problems" / "drone_frame.yaml"
H = 6.0
STAGES = {"solve", "sensitivity", "density", "update"}
LOOSE = ((0, 1e-2),)


@pytest.fixture(scope="module")
def problem():
    return load_problem(DEFAULT, h_mm=H)


@pytest.fixture(scope="module")
def frame(problem):
    """Settings without penalties (loops that optimise J alone), the domain and the basis."""
    return replace(problem.settings, penalties={}), problem.domain, problem.basis


def fem(**changes):
    """The drone problem (settings overridden by `changes`) and its default (multigrid) FEM
    evaluator; mg is 3-5x faster than Jacobi here."""
    p = load_problem(DEFAULT, h_mm=H, **changes)
    return p, FemEvaluator(p.domain, p.basis, p.cases, p.settings)


def run_fem(cfg, x_init=None, **changes):
    p, ev = fem(**changes)
    return optimize(p.domain, p.settings, ev, cfg, x_init, penalties=p.penalties)


@pytest.fixture(scope="module")
def small(frame):
    """The frame with 4 of its 17 basis loads and two cases: FEM in seconds, for CI."""
    spec, domain, basis = frame
    keep = [basis.names.index(n) for n in ("thrust_0", "thrust_3", "crash_0_x", "crash_0_y")]
    sub = LoadBasis(F=basis.F[keep], names=tuple(basis.names[i] for i in keep), fixed=basis.fixed)
    z = torch.zeros(4, 4, dtype=torch.float64)
    lift = Case("lift", torch.tensor([15.0, 15.0, 0.0, 0.0], dtype=torch.float64), z, 1.0)
    cov = z.clone()
    cov[2:, 2:] = torch.tensor([[900.0, 0.0], [0.0, 900.0]], dtype=torch.float64)
    crash = Case("crash", torch.tensor([0.0, 0.0, 212.0, 212.0], dtype=torch.float64), cov, 1.0)
    return spec, domain, sub, [lift, crash]


def small_fem(small, precond="mg", **kw):
    spec, domain, basis, cases = small
    return FemEvaluator(domain, basis, cases, spec, precond=precond, tol_schedule=LOOSE, **kw)


@pytest.fixture(scope="module")
def small_run(small):
    spec, domain, _, _ = small
    return optimize(domain, spec, small_fem(small), OptConfig(max_iter=3))


# ---------------------------------------------------------------- real FEM loop, fast (CI)


def test_history_has_stage_timings(small_run):
    r = small_run
    assert STAGES <= set(r.history[0]["seconds"])
    for row in r.history:
        # the stages tile the step by construction; what can go wrong is the evaluator's own
        # bookkeeping: FemEvaluator attributes all but a sliver of evaluate() to its stages
        assert row["seconds_unattributed"] < 0.02 * row["seconds_evaluate"] + 1e-3
        info = row["info"]
        assert info["converged"] and info["preconditioner"] == "mg" and info["tol"] == 1e-2
        assert info["iters_max"] > 0 and info["true_res_evals_sum"] > 0
        assert len(info["iters"]) == 4
    assert not r.history[0]["info"]["warm_start"]
    assert r.history[1]["info"]["warm_start"]
    assert r.history[-1]["J"] < r.history[0]["J"]


def test_run_is_deterministic(small, small_run):
    spec, domain, _, _ = small
    again = optimize(domain, spec, small_fem(small), OptConfig(max_iter=3))
    assert torch.equal(again.x, small_run.x)


def test_a_restored_session_continues_as_one_run(small, tmp_path):
    """state() -> disk (weights_only) -> restore() into a new session with a fresh evaluator
    continues the run: without the evaluator's warm-start guess (warm_start=False on both sides)
    the steps, x, the MMA history, J0, beta, the stop-rule state and the history rows are those
    of one uninterrupted run, bit for bit, across a beta stage change into the final stage and the
    objective rule firing after the split."""
    spec, domain, _, _ = small
    cfg = OptConfig(
        max_iter=8,
        beta_schedule=((0, 1.0), (2, 2.0)),
        obj_window=1,
        obj_tol=0.5,
        obj_change_cap=1.0,
    )

    def session():
        return OptSession(domain, spec, small_fem(small, warm_start=False), cfg)

    whole = session()
    while whole.iteration < cfg.max_iter and not whole.converged:
        whole.step()
    assert whole.converged and whole.converged_at >= 3  # the rule fires after the split
    first = session()
    for _ in range(3):  # beta 1, 1, 2: the split is inside the final stage, f window started
        first.step()
    torch.save(first.state(), tmp_path / "state.pt")
    second = session()
    second.restore(torch.load(tmp_path / "state.pt", weights_only=True))  # no unpickling
    assert second.iteration == 3 and len(second.history) == 3
    while second.iteration < cfg.max_iter and not second.converged:
        second.step()
    assert torch.equal(second.x, whole.x)
    assert [r["J"] for r in second.history] == [r["J"] for r in whole.history]
    assert [r["beta"] for r in second.history] == [r["beta"] for r in whole.history]
    assert [r["J0"] for r in second.history] == [r["J0"] for r in whole.history]
    assert [r["schedule_step"] for r in second.history] == list(range(whole.iteration))
    assert (second.converged_at, second.converged_by) == (whole.converged_at, whole.converged_by)
    assert second.state()["f_final"] == whole.state()["f_final"]
    assert second.state()["streak"] == whole.state()["streak"]
    with pytest.raises(ValueError, match="state x must be"):
        session().restore({**whole.state(), "x": torch.zeros(2, 2, 2)})


def test_a_restored_session_keeps_the_change_streak(tmp_path):
    """The change rule's streak is part of the saved state: split two steps into a streak of
    three (change_tol 1 counts every final-stage step), the restored run stops by "change" at the
    same step as an uninterrupted one; a restore that dropped the streak would stop later. On the
    cantilever at h 5 (seconds)."""
    p = load_problem(CANTILEVER, h_mm=5.0)
    cfg = OptConfig(max_iter=8, beta_schedule=((0, 1.0),), change_tol=1.0, obj_window=50)

    def session():
        ev = FemEvaluator(p.domain, p.basis, p.cases, p.settings, warm_start=False)
        return OptSession(p.domain, p.settings, ev, cfg)

    whole = session()
    while whole.iteration < cfg.max_iter and not whole.converged:
        whole.step()
    assert (whole.converged_at, whole.converged_by) == (2, "change")
    first = session()
    first.step()
    first.step()
    assert first.state()["streak"] == 2 and not first.converged
    torch.save(first.state(), tmp_path / "state.pt")
    second = session()
    second.restore(torch.load(tmp_path / "state.pt", weights_only=True))
    second.step()
    assert (second.converged_at, second.converged_by) == (whole.converged_at, "change")
    assert torch.equal(second.x, whole.x)


def test_tolerance_schedule_switches(small):
    spec, domain, _, _ = small
    ev = small_fem(small, precond="jacobi")  # also covers the Jacobi path
    ev.tol_schedule = ((0, 1e-2), (1, 1e-4))
    s = OptSession(domain, spec, ev)
    rows = [s.step() for _ in range(2)]
    assert [r["info"]["tol"] for r in rows] == [1e-2, 1e-4]
    assert all(r["info"]["preconditioner"] == "jacobi" for r in rows)


QUICK = OptConfig(beta_schedule=((0, 1.0),), obj_tol=0.05, obj_window=4, obj_change_cap=1.0)


def _stop_tol_session(stop_tol):
    p = load_problem(CANTILEVER, h_mm=5.0)
    ev = FemEvaluator(p.domain, p.basis, p.cases, p.settings, tol_schedule=LOOSE, stop_tol=stop_tol)
    return OptSession(p.domain, p.settings, ev, QUICK)


def _finish(session):
    while not session.converged and session.iteration < 100:
        session.step()
    return session


def test_a_loose_step_never_satisfies_the_stop_rule():
    """With `stop_tol`, the rule firing on loose solves only switches to tight ones; the run stops
    when the rule is met again counting those alone."""
    fired = _finish(_stop_tol_session(None)).converged_at
    s = _finish(_stop_tol_session(1e-5))
    assert s.converged and s.converged_by == "objective"
    tols = [r["info"]["tol"] for r in s.history]
    assert tols[: fired + 1] == [1e-2] * (fired + 1) and set(tols[fired + 1 :]) == {1e-5}
    assert s.converged_at - fired >= QUICK.obj_window + 1  # a whole window of tight steps
    assert not any(r["converged"] for r in s.history[:-1])
    assert all(r["info"]["rel_res_max"] <= 1e-5 for r in s.history[fired + 1 :])


def test_a_stop_tol_run_restores_while_confirming(tmp_path):
    """A session saved after the rule fired goes on with tight solves, not loose ones; new
    conditions start loose again."""
    fired = _finish(_stop_tol_session(None)).converged_at
    a = _stop_tol_session(1e-5)
    for _ in range(fired + 1):
        a.step()
    torch.save(a.state(), tmp_path / "s.pt")
    b = _stop_tol_session(1e-5)
    b.restore(torch.load(tmp_path / "s.pt", weights_only=True))
    assert b.step()["info"]["tol"] == 1e-5
    assert _finish(b).converged_at - fired >= QUICK.obj_window + 1
    b.update_conditions(b.settings, b.evaluator)
    assert b.step()["info"]["tol"] == 1e-2


def test_the_relaxed_schedule_tightens_in_the_final_beta_stage():
    last = OptConfig().beta_schedule[-1][0]
    assert TOL_SCHEDULES["default"].stop_tol is None
    r = TOL_SCHEDULES["relaxed"]
    assert r.steps == ((0, 1e-2), (last, 1e-3)) and r.stop_tol == 1e-5


def test_multigrid_evaluator_runs_and_records_it(small):
    spec, domain, basis, cases = small
    ev = FemEvaluator(domain, basis, cases, spec, tol_schedule=LOOSE)  # default precond: "mg"
    assert ev.precond == "mg"
    s = OptSession(domain, spec, ev)
    rows = [s.step() for _ in range(2)]
    assert all(r["info"]["preconditioner"] == "mg" for r in rows)
    assert rows[1]["J"] < rows[0]["J"]


# ---------------------------------------------------------------- real FEM loop, slow


@pytest.fixture(scope="module")
def run30():
    return run_fem(OptConfig(max_iter=30))


@pytest.mark.slow
def test_objective_decreases_and_volume_holds(run30, frame):
    spec, domain, _ = frame
    J = [r["J"] for r in run30.history]
    assert len(J) == 30
    assert J[-1] < 0.5 * J[0]
    assert abs(float(volume_fraction(run30.rho, domain)) - spec.volume_fraction) < 1e-3
    assert run30.history[0]["info"]["tol"] == 1e-2 and run30.history[25]["info"]["tol"] == 1e-5
    assert set(run30.history[0]["penalties"]) == {"aero"}


CONVERGING = OptConfig(max_iter=200, beta_schedule=((0, 1.0),), change_tol=0.03)
CANTILEVER = DEFAULT.parent / "cantilever.yaml"


def run_cantilever(cfg, x_init=None, **changes):
    p = load_problem(CANTILEVER, **changes)
    ev = FemEvaluator(p.domain, p.basis, p.cases, p.settings)
    return optimize(p.domain, p.settings, ev, cfg, x_init, penalties=p.penalties)


def test_warm_start_from_a_neighbour_converges_sooner():
    """Constant beta 1 and change_tol 0.03, not the default schedule and rules; on the cantilever
    (h 2.5, about 6 s on one thread), the generic optimiser property.

    The drone h = 6 version of this test (A at sigma 30, then warm and cold at sigma 35) took
    about 1600 s (local CPU, 4 threads), past the Modal runner's per-case limit, so the slow suite
    could not be split into cases that finish. Measured here (local CPU, 4 threads): A stops at
    step 39, B warm at 2 and B cold at 31; f 0.21785 vs 0.21938, volume 0.29999 vs 0.29998 at
    vf 0.3. Earlier drone measurements (problem v1: A 75, warm 18, cold 108; without the void
    ground springs: A 85, warm 10, cold 119, warm J 4.3 % lower) are in the git history.

    Quality is one-sided: the warm start must not end worse than the cold one (objective f, the
    quantity the optimiser minimises, within 1 %) at the same volume. Whether a cold start from
    the uniform design reaches the same basin is not part of the claim.
    """
    vf = load_problem(CANTILEVER).settings.volume_fraction
    a = run_cantilever(CONVERGING, direction_sigma_deg=30.0)
    assert a.converged
    warm = run_cantilever(CONVERGING, x_init=a.x, direction_sigma_deg=35.0)
    cold = run_cantilever(CONVERGING, direction_sigma_deg=35.0)
    assert warm.converged and cold.converged
    assert warm.converged_at < cold.converged_at
    w, c = warm.history[-1], cold.history[-1]
    for row in (w, c):  # a lower objective may not come from extra material
        assert abs(row["volume"] - vf) < 1e-3
    # no worse quality: the warm start's final objective is at most 1 % above the cold one's
    assert w["f"] <= c["f"] * 1.01


@pytest.mark.slow
def test_conditions_can_change_mid_run():
    p0, ev0 = fem(direction_sigma_deg=0.0)
    session = OptSession(p0.domain, p0.settings, ev0, penalties=p0.penalties)
    uniform = session.x.clone()
    for _ in range(15):
        session.step()
    before = session.x.clone()

    p45, ev45 = fem(direction_sigma_deg=45.0)
    session.update_conditions(p45.settings, ev45)
    assert torch.equal(session.x, before)  # the update itself does not move x
    assert not torch.equal(session.x, uniform)

    rows = [session.step() for _ in range(15)]
    first = rows[0]
    assert first["iteration"] == 15 and first["schedule_step"] == 0
    # J0 is recomputed: the uniform design under the new conditions, solved cold, i.e. exactly the
    # first J of a fresh session on them (measured: 369 against J = 494 for x, which was tuned for
    # sigma 0)
    assert first["J0_evaluated"]
    fresh = OptSession(p45.domain, p45.settings, fem(direction_sigma_deg=45.0)[1],
                       penalties=p45.penalties).step()  # fmt: skip
    assert first["J0"] == fresh["J"]
    assert first["beta"] == OptConfig().beta_schedule[0][1]
    assert first["info"]["warm_start"]  # the new evaluator starts from the old one's u
    assert rows[-1]["J"] < first["J"]
    assert len(session.history) == 30


# ---------------------------------------------------------------- loop logic (fake evaluators)


class Fake:
    """Compliance-like J = sum c / (1e-4 + rho^3) over design cells, with switchable faults."""

    def __init__(self, domain, fail_at=-1, nan_at=-1, scale=1.0, sleep=0.0, report=None):
        g = torch.Generator().manual_seed(1)
        self.c = scale * (torch.rand(domain.design.shape, generator=g, dtype=torch.float64) + 0.1)
        self.design = domain.design
        self.fail_at, self.nan_at, self.sleep, self.report = fail_at, nan_at, sleep, report

    def evaluate(self, rho, iteration):
        time.sleep(self.sleep)
        E = 1e-4 + rho**3
        J = (self.c / E)[self.design].sum()
        dJ = torch.where(self.design, -self.c * 3 * rho**2 / E**2, 0.0)
        if iteration == self.nan_at:
            J = J * math.nan
        seconds = self.report if self.report is not None else {"solve": 0.0, "sensitivity": 0.0}
        info = {"converged": iteration != self.fail_at, "seconds": dict(seconds)}
        return Evaluation(J=J, dJ_drho=dJ, G=torch.zeros(1, 1, dtype=rho.dtype), info=info)


def test_unconverged_solve_stops_the_run(frame):
    spec, domain, _ = frame
    session = OptSession(domain, spec, Fake(domain, fail_at=2))
    session.step()
    session.step()
    x = session.x.clone()
    with pytest.raises(RuntimeError, match="iteration 2"):
        session.step()
    assert torch.equal(session.x, x)  # nothing was applied from the bad evaluation
    with pytest.raises(RuntimeError, match="iteration 0"):
        optimize(domain, spec, Fake(domain, fail_at=0))


def test_non_finite_evaluation_stops_the_run(frame):
    spec, domain, _ = frame
    session = OptSession(domain, spec, Fake(domain, nan_at=1))
    session.step()
    with pytest.raises(RuntimeError, match="iteration 1.*not finite"):
        session.step()


def test_non_positive_J0_is_rejected(frame):
    spec, domain, _ = frame
    with pytest.raises(RuntimeError, match="J0"):
        OptSession(domain, spec, Fake(domain, scale=-1.0)).step()


def test_info_without_converged_flag_is_rejected(frame):
    spec, domain, _ = frame

    class NoFlag:
        def evaluate(self, rho, iteration):
            return Evaluation(rho.sum(), torch.ones_like(rho), torch.zeros(1, 1), {"seconds": {}})

    with pytest.raises(ValueError, match="converged"):
        OptSession(domain, spec, NoFlag()).step()


def test_unreported_evaluator_time_is_booked_as_solve(frame):
    spec, domain, _ = frame
    row = OptSession(domain, spec, Fake(domain, sleep=0.05)).step()
    assert row["seconds"]["solve"] >= 0.05 and row["seconds_unattributed"] >= 0.05
    over = Fake(domain, report={"solve": 10.0, "sensitivity": 0.0})
    with pytest.raises(ValueError, match="evaluate"):
        OptSession(domain, spec, over).step()


def test_evaluator_stage_names_are_checked(frame):
    spec, domain, _ = frame
    s = OptSession(domain, spec, Fake(domain, report={"solve": 0.0, "density": 0.0}))
    x = s.x.clone()
    with pytest.raises(ValueError, match="density"):
        s.step()
    assert torch.equal(s.x, x)


def test_convergence_waits_for_the_final_beta_and_records_converged_at(frame):
    spec, domain, _ = frame
    cfg = OptConfig(max_iter=200, beta_schedule=((0, 1.0), (60, 2.0)), obj_tol=0.0)
    r = optimize(domain, spec, Fake(domain), cfg)
    assert r.converged and r.converged_by == "change"
    at = r.converged_at
    assert at == len(r.history) - 1 >= 60 + 2
    assert r.history[at]["beta"] == 2.0 and r.history[at]["converged_at"] == at
    assert all(row["converged_at"] is None for row in r.history[:at])
    # the rule: three steps in a row below change_tol, all at the final beta
    assert all(row["change"] < cfg.change_tol for row in r.history[at - 2 : at + 1])


def test_objective_rule_fires_when_the_change_rule_does_not(frame):
    spec, domain, _ = frame
    cfg = OptConfig(max_iter=300, beta_schedule=((0, 1.0), (30, 2.0)), change_tol=0.0)
    r = optimize(domain, spec, Fake(domain), cfg)
    assert r.converged and r.converged_by == "objective"
    at, w = r.converged_at, cfg.obj_window
    assert at == len(r.history) - 1 >= 30 + w
    f = [row["f"] for row in r.history]
    assert abs(f[at] - f[at - w]) < cfg.obj_tol * abs(f[at])
    assert r.history[at - w]["beta"] == 2.0  # both ends of the window at the final beta
    assert r.history[at]["change"] < cfg.obj_change_cap
    assert all(row["converged_by"] is None for row in r.history[:at])
    assert r.history[at]["converged_by"] == "objective"
    # with a change cap no step can meet, the objective rule never fires
    capped = replace(cfg, max_iter=at + 20, obj_change_cap=0.0)
    assert not optimize(domain, spec, Fake(domain), capped).converged


def test_beta_start_keeps_a_projected_design(problem):
    # with the drone's penalty, so J0 also sets the balance of the objective
    spec, domain, pen = problem.settings, problem.domain, problem.penalties
    cfg8 = OptConfig(beta_schedule=((0, 8.0),), obj_tol=0.0)
    a = optimize(domain, spec, Fake(domain), cfg8, penalties=pen)
    assert a.converged and a.converged_by == "change" and a.J0 is not None
    before = physical_density(a.x, domain, 2 * H, 8.0)

    def first_step_move(**kw):
        s = OptSession(domain, spec, Fake(domain), x_init=a.x, penalties=pen, **kw)
        row = s.step()
        return row, float((physical_density(s.x, domain, s.radius_mm, 8.0) - before).abs().max())

    # projection kept at beta 8, and the default J0 is the uniform design's at beta 8, i.e. the
    # J0 of the run that made x_init: the same objective, so the design stays put
    row, kept = first_step_move(beta_start=8.0)
    assert row["beta"] == 8.0 and row["schedule_step"] == OptConfig().beta_schedule[-1][0]
    assert row["J0_evaluated"] and row["J0"] == a.J0
    assert kept < 0.05
    # the default restarts at beta 1 and undoes the projected design
    row, move = first_step_move()
    assert row["beta"] == 1.0 and move > 0.05
    # an explicit J0 overrides: a 10x smaller J0 weights J 10x more against the penalty, a
    # different objective, and the design moves
    row, move = first_step_move(beta_start=8.0, J0=0.1 * a.J0)
    assert not row["J0_evaluated"] and row["J0"] == 0.1 * a.J0
    assert move > 2.0 * kept  # measured 0.034 against 0.004
    with pytest.raises(ValueError, match="beta_start"):
        OptSession(domain, spec, Fake(domain), beta_start=16.0, penalties=pen)


class Recorder(Fake):
    """A Fake that keeps a warm-start guess `u` like FemEvaluator and records the guess and the
    density of every call."""

    def __init__(self, domain, **kw):
        super().__init__(domain, **kw)
        self.u, self.seen = None, []

    def evaluate(self, rho, iteration):
        self.seen.append((self.u, rho.clone()))
        self.u = rho.clone()
        return super().evaluate(rho, iteration)


def test_J0_is_the_uniform_design(frame):
    spec, domain, _ = frame
    cold = OptSession(domain, spec, Recorder(domain))
    uniform_rho = cold.rho
    row = cold.step()
    assert not row["J0_evaluated"] and row["J0"] == row["J"]  # no extra evaluation
    assert len(cold.evaluator.seen) == 1
    for _ in range(3):
        cold.step()

    ev = Recorder(domain)
    ev.u = "guess"
    warm = OptSession(domain, spec, ev, x_init=cold.x)
    row = warm.step()
    assert row["J0_evaluated"] and row["J0"] == cold.history[0]["J"]
    # (no J < J0 claim: this Fake's J at volume fraction 0.095 rises over the first steps, so the
    # uniform design is not the worst one; FEM runs show J < J0)
    (g_aside, rho_aside), (g_main, _) = ev.seen
    assert torch.equal(rho_aside, uniform_rho)
    # the aside evaluation starts cold and does not replace the guess the design's own
    # evaluation starts from
    assert g_aside is None and g_main == "guess"
    assert not warm.step()["J0_evaluated"]  # once per start
    assert len(ev.seen) == 3
    # a float32 x_init gets the same (float64) uniform design, so the same J0
    row = OptSession(domain, spec, Recorder(domain), x_init=cold.x.float()).step()
    assert row["J0"] == cold.history[0]["J"]


def test_J0_is_recomputed_on_update_conditions(frame):
    spec, domain, _ = frame
    s = OptSession(domain, spec, Fake(domain))
    J0 = s.step()["J0"]
    s.step()
    s.update_conditions(spec, Fake(domain, scale=2.0))  # J is linear in the scale
    row = s.step()
    assert row["J0_evaluated"] and row["J0"] == pytest.approx(2.0 * J0, rel=1e-12)
    # before any step x is still uniform: no extra evaluation needed
    s = OptSession(domain, spec, Fake(domain), J0=5.0)
    s.update_conditions(spec, Fake(domain, scale=2.0))
    row = s.step()
    assert not row["J0_evaluated"] and row["J0"] == row["J"] == pytest.approx(2.0 * J0)


def test_explicit_J0_overrides(frame):
    spec, domain, _ = frame
    row = OptSession(domain, spec, Fake(domain), x_init=torch.where(domain.design, 0.9, 0.0),
                     J0=5.0).step()  # fmt: skip
    assert row["J0"] == 5.0 and not row["J0_evaluated"]
    with pytest.raises(ValueError, match="J0"):
        OptSession(domain, spec, Fake(domain), J0=0.0)


def test_J0_evaluation_is_booked_in_the_step(frame):
    spec, domain, _ = frame
    x = torch.where(domain.design, 0.4, 0.0).double()
    row = OptSession(domain, spec, Fake(domain, sleep=0.05), x_init=x).step()
    assert row["J0_evaluated"]
    assert row["seconds_evaluate"] >= 0.1 and row["seconds"]["solve"] >= 0.1
    assert sum(row["seconds"].values()) == pytest.approx(row["seconds_total"], abs=1e-3)
    with pytest.raises(RuntimeError, match="uniform design"):
        OptSession(domain, spec, Fake(domain, fail_at=0), x_init=x).step()


def test_penalties_enter_the_objective_by_name(frame):
    spec, domain, _ = frame
    mean = Penalty("mean", lambda rho: rho[domain.design].mean())
    zero = Penalty("zero", lambda rho: (rho * 0.0).sum())
    weighted = replace(spec, penalties={"mean": 0.5, "zero": 0.0})
    s = OptSession(domain, weighted, Fake(domain), penalties=(mean, zero))
    row = s.step()
    assert set(row["penalties"]) == {"mean", "zero"}  # also evaluated at weight 0
    assert row["f"] == row["J"] / row["J0"] + 0.5 * row["penalties"]["mean"]
    assert row["penalties"]["mean"] == pytest.approx(spec.volume_fraction, rel=0.2)
    with pytest.raises(ValueError, match="penalties"):
        OptSession(domain, weighted, Fake(domain), penalties=(mean,))
    with pytest.raises(ValueError, match="penalties"):
        OptSession(domain, weighted, Fake(domain), penalties=(mean, mean, zero))
    with pytest.raises(ValueError, match="penalties"):
        s.update_conditions(spec, Fake(domain))  # weights gone, penalties kept
    s.update_conditions(spec, Fake(domain), penalties=())
    assert s.step()["penalties"] == {}


def test_the_drone_penalty_is_recorded(problem):
    s = OptSession(problem.domain, problem.settings, Fake(problem.domain),
                   penalties=problem.penalties)  # fmt: skip
    row = s.step()
    w = problem.settings.penalties["aero"]
    assert set(row["penalties"]) == {"aero"} and row["penalties"]["aero"] > 0.0
    assert row["f"] == row["J"] / row["J0"] + w * row["penalties"]["aero"]
    with pytest.raises(ValueError, match="penalties"):
        OptSession(problem.domain, problem.settings, Fake(problem.domain))


def test_set_evaluator_keeps_or_resets_convergence(frame):
    spec, domain, _ = frame
    cfg = OptConfig(beta_schedule=((0, 1.0),), obj_tol=0.0)
    s = OptSession(domain, spec, Fake(domain), cfg)
    while not s.converged:
        s.step()
    at, streak = s.converged_at, s._streak
    s.set_evaluator(Fake(domain))
    assert s.converged and s.converged_at == at and s._streak == streak
    assert s.converged_by == "change"
    s.set_evaluator(Fake(domain), reset_convergence=True)
    assert not s.converged and s.converged_at is None and s._streak == 0
    assert s.converged_by is None


def test_update_conditions_restarts_the_objective_window(frame):
    spec, domain, _ = frame
    cfg = OptConfig(beta_schedule=((0, 1.0),), change_tol=0.0)
    s = OptSession(domain, spec, Fake(domain), cfg)
    while not s.converged:
        s.step()
    s.update_conditions(spec, Fake(domain))
    assert not s.converged
    rows = [s.step() for _ in range(cfg.obj_window)]
    # f under the old conditions is not compared: no stop within one window after the change
    assert not any(r["converged"] for r in rows)


def test_set_evaluator_restarts_the_objective_window(frame):
    spec, domain, _ = frame
    cfg = OptConfig(beta_schedule=((0, 1.0),), change_tol=0.0)
    s = OptSession(domain, spec, Fake(domain), cfg)
    while not s.converged:
        s.step()
    s.set_evaluator(Fake(domain), reset_convergence=True)
    rows = [s.step() for _ in range(cfg.obj_window)]
    # f from the old evaluator is not compared: no stop within one window after the swap
    assert not any(r["converged"] for r in rows)
    while not s.converged and s.iteration < 300:
        s.step()
    assert s.converged_by == "objective"  # and the rule still works on the new window


def test_set_evaluator_keeps_the_state(frame):
    spec, domain, _ = frame
    cfg = OptConfig(beta_schedule=((0, 1.0), (2, 4.0)))
    s = OptSession(domain, spec, Fake(domain), cfg)
    for _ in range(3):
        s.step()
    J0, mma = s.history[-1]["J0"], s._mma
    s.set_evaluator(Fake(domain, scale=2.0))
    row = s.step()
    assert row["J0"] == J0 and row["beta"] == 4.0 and row["schedule_step"] == 3
    assert s._mma.iteration == mma.iteration + 1  # MMA history continued, not restarted


def test_update_conditions_needs_a_matching_evaluator(frame):
    spec, domain, basis = frame
    ev = FemEvaluator(domain, basis, [], spec)
    s = OptSession(domain, spec, ev)
    other = replace(spec, direction_sigma_deg=45.0)
    with pytest.raises(ValueError, match="different RunSettings"):
        s.update_conditions(other, ev)  # the old evaluator still carries the old cases and k
    with pytest.raises(ValueError, match="different RunSettings"):
        s.set_evaluator(FemEvaluator(domain, basis, [], other))
    with pytest.raises(ValueError, match="different RunSettings"):
        OptSession(domain, other, ev)


def test_rho_after_update_conditions_uses_the_first_beta(frame):
    spec, domain, _ = frame
    cfg = OptConfig(beta_schedule=((0, 1.0), (1, 8.0)))
    s = OptSession(domain, spec, Fake(domain), cfg)
    s.step()
    s.step()
    assert torch.equal(s.rho, physical_density(s.x, domain, s.radius_mm, 8.0))
    s.update_conditions(spec, Fake(domain))
    assert torch.equal(s.rho, physical_density(s.x, domain, s.radius_mm, 1.0))


def test_radius_is_at_least_two_cells(frame):
    spec, domain, _ = frame
    session = OptSession(domain, spec, Fake(domain), OptConfig(radius_mm=3.0))
    assert session.radius_mm == 2 * H
    assert torch.equal(session.rho, physical_density(session.x, domain, 2 * H, 1.0))


def test_x_init_restarts_the_beta_schedule(frame):
    spec, domain, _ = frame
    cfg = OptConfig(beta_schedule=((0, 1.0), (2, 4.0)))
    s = OptSession(domain, spec, Fake(domain), cfg)
    betas = [s.step()["beta"] for _ in range(3)]
    assert betas == [1.0, 1.0, 4.0]
    s2 = OptSession(domain, spec, Fake(domain), cfg, x_init=s.x)
    assert s2.step()["beta"] == 1.0


# ---------------------------------------------------------------- designs


def test_binarize_hits_the_volume(frame):
    _, domain, _ = frame
    g = torch.Generator().manual_seed(0)
    rho = torch.rand(domain.design.shape, generator=g, dtype=torch.float64)
    for vf in (0.1, 0.3, 0.55):
        b = binarize(rho, domain, vf)
        assert b.dtype == torch.bool
        n = int(domain.design.sum())
        assert abs(int(b[domain.design].sum()) - vf * n) <= 1.0
        assert bool(b[domain.solid].all()) and not bool(b[domain.void].any())
        # the chosen cells are the densest ones
        assert float(rho[b & domain.design].min()) >= float(rho[~b & domain.design].max())


def test_binarize_breaks_ties_by_flat_index(frame):
    _, domain, _ = frame
    rho = torch.full(domain.design.shape, 0.5, dtype=torch.float64)
    b = binarize(rho, domain, 0.3)
    k = int(b[domain.design].sum())
    chosen = b[domain.design]
    assert bool(chosen[:k].all()) and not bool(chosen[k:].any())


def test_prolong_design_keeps_the_volume(frame):
    _, coarse, _ = frame
    fine = load_problem(DEFAULT, h_mm=3.0).domain
    nx, ny, nz = coarse.design.shape
    i, j, k = torch.meshgrid(
        *(torch.arange(n, dtype=torch.float64) for n in (nx, ny, nz)), indexing="ij"
    )
    x = 0.5 + 0.4 * torch.sin(i / 3.0) * torch.cos(j / 4.0) * torch.cos(k / 2.0)
    x = torch.where(coarse.design, x, 0.0)
    xf = prolong_design(x, coarse, fine)
    assert xf.shape == fine.design.shape
    src, dst = float(x[coarse.design].mean()), float(xf[fine.design].mean())
    assert abs(dst - src) < 0.01 * src
    assert float(xf[~fine.design].abs().max()) == 0.0
    assert 0.0 <= float(xf.min()) and float(xf.max()) <= 1.0


def test_prolong_design_needs_the_same_box(frame):
    _, coarse, _ = frame
    other = build_frame(replace(FrameParams(), slab_xy_mm=204.0), 6.0).domain
    x = torch.where(coarse.design, 0.3, 0.0).double()
    with pytest.raises(ValueError, match="extent"):
        prolong_design(x, coarse, other)


# ---------------------------------------------------------------- evaluate_binary


@pytest.fixture(scope="module")
def full_result(small):
    spec, domain, basis, cases = small
    return evaluate_binary(domain.design, domain, basis, cases, spec)


def test_evaluate_binary_reports_cases(small, full_result):
    out = full_result
    assert set(out["cases"]) == {"lift", "crash"}
    assert out["solver"]["tol"] == 1e-8 and out["solver"]["rel_res_max"] <= 1e-8
    assert out["volume_fraction"] == 1.0
    assert out["connectivity"] == {"components": 1, "connected": True, "reason": ""}
    assert out["void"] == "removed"
    assert out["floating_components_removed"] == 0 and out["floating_cells_removed"] == 0
    assert out["volume_fraction_before_removal"] == out["volume_fraction"]
    assert out["solved_loads"] == list(out["names"])  # both cases use all four loads
    o, cs = out["overall"], out["cases"].values()
    assert {n: c["scale"] for n, c in out["cases"].items()} == out["scales"]
    assert o["mean"] == pytest.approx(sum(c["weight"] * c["mean"] / c["scale"] for c in cs))
    assert o["std"] == pytest.approx(sum(c["weight"] * c["std"] / c["scale"] for c in cs))
    assert o["J"] == pytest.approx(o["mean"] + out["k"] * o["std"])
    assert out["cases"]["lift"]["std"] == 0.0 and out["cases"]["crash"]["std"] > 0.0


def test_evaluate_binary_feeds_compare_to_reference(small, full_result):
    spec, domain, basis, cases = small
    top = domain.design & (torch.arange(domain.design.shape[2]) == domain.design.shape[2] - 1)
    thinner = domain.design & ~top  # the top design layer removed: connected, less stiff
    out = evaluate_binary(thinner, domain, basis, cases, spec)
    cmp = compare_to_reference(out, full_result, allow_mass_mismatch=True)
    assert set(cmp["cases"]) == {"lift", "crash"}
    assert cmp["overall"]["gain"] < 0.0  # the full design is stiffer than the thinner one
    assert cmp["volume_fraction"]["reference"] == 1.0
    assert cmp["volume_fraction"]["optimised"] == pytest.approx(out["volume_fraction"])


def test_evaluate_binary_rejects_a_disconnected_design(small):
    spec, domain, basis, cases = small
    empty = torch.zeros_like(domain.design)  # only the solid anchors remain: islands
    with pytest.raises(ValueError, match="not connected.*different components"):
        evaluate_binary(empty, domain, basis, cases, spec)
    used = list(range(len(basis.names)))
    conn = connectivity(empty | domain.solid, basis, used)
    assert not conn["connected"] and conn["components"] > 1
    assert "different components" in conn["reason"]
    # a load whose nodes touch no material at all is named
    nothing = connectivity(torch.zeros_like(empty), basis, [basis.names.index("crash_0_x")])
    assert not nothing["connected"] and "crash_0_x" in nothing["reason"]


def test_evaluate_binary_raises_on_an_unconverged_solve(small, monkeypatch):
    spec, domain, basis, cases = small

    real = robust.solve

    def unconverged(*a, **kw):
        # a real result (every SolveResult field filled by the solver), one iteration long and
        # marked unconverged
        return replace(real(*a, **{**kw, "max_iter": 1}), converged=False)

    monkeypatch.setattr(robust, "solve", unconverged)
    with pytest.raises(RuntimeError, match="did not reach tol"):
        evaluate_binary(
            domain.design, domain, basis, cases, spec, scales=[1.0, 1.0], precond="jacobi"
        )


# a 1 x 1 cell bar along x, clamped at x = 0 and loaded in -z at its free end, on a 12 x 9 x 9 grid
BAR_SHAPE = (12, 9, 9)
BAR_SETTINGS = RunSettings(
    h_mm=1.0,
    volume_fraction=0.3,
    k=0.0,
    direction_sigma_deg=0.0,
    material=Material(E0=1900.0, nu=0.35),
    penalties={},
)


def bar_problem(region: torch.Tensor):
    """(bar cells, domain whose design region is `region`, basis, cases)."""
    nx, ny, nz = BAR_SHAPE
    bar = torch.zeros(BAR_SHAPE, dtype=torch.bool)
    bar[:, 4, 4] = True
    region = region | bar
    nothing = torch.zeros_like(bar)
    domain = Domain(design=region, solid=nothing, void=~region, h_mm=1.0, origin_mm=(0.0, 0.0, 0.0))
    fixed = torch.zeros(nx + 1, ny + 1, nz + 1, dtype=torch.bool)
    fixed[0] = True
    F = torch.zeros(1, 3, nx + 1, ny + 1, nz + 1, dtype=torch.float64)
    F[0, 2, nx, 4:6, 4:6] = -0.25  # 1 N over the four tip nodes
    basis = LoadBasis(F=F, names=("tip",), fixed=fixed)
    one = torch.ones(1, dtype=torch.float64)
    return bar, domain, basis, [Case("tip", one, torch.zeros(1, 1, dtype=torch.float64), 1.0)]


def test_evaluate_binary_removes_the_void():
    """The same bar inside a near-void slab (every other cell an empty design cell) and alone
    (every other cell void) has the same compliance once the void is removed; with Emin on the
    empty cells the slab carries part of the load."""
    bar, slab, basis, cases = bar_problem(torch.ones(BAR_SHAPE, dtype=torch.bool))
    _, alone, _, _ = bar_problem(torch.zeros(BAR_SHAPE, dtype=torch.bool))
    # fixed scales: the default ones come from each domain's own uniform design
    in_slab = evaluate_binary(bar, slab, basis, cases, BAR_SETTINGS, scales=[1.0])
    by_itself = evaluate_binary(bar, alone, basis, cases, BAR_SETTINGS, scales=[1.0])
    assert in_slab["void"] == by_itself["void"] == "removed"
    assert in_slab["overall"]["J"] == pytest.approx(by_itself["overall"]["J"], rel=1e-6)
    # control: the optimiser's Emin on the empty slab cells makes the bar look stiffer
    m = BAR_SETTINGS.material
    E = torch.where(bar, m.E0, m.Emin).to(torch.float64)
    r = solve(E, basis.F, basis.fixed, hex8_ke(m.nu), 1.0, tol=1e-8, max_iter=50000,
              precond="mg", active=slab.active)  # fmt: skip
    assert r.converged
    with_emin = float((basis.F * r.u).sum())
    assert with_emin < 0.9 * in_slab["overall"]["J"]


def test_evaluate_binary_removes_floating_design_cells():
    bar, slab, basis, cases = bar_problem(torch.ones(BAR_SHAPE, dtype=torch.bool))
    island = torch.zeros_like(bar)
    island[3:6, 7, 1:3] = True  # 6 cells, touching neither the bar nor the supports
    speck = torch.zeros_like(bar)
    speck[8:10, 1, 7] = True  # 2 more cells, a second component
    base = evaluate_binary(bar, slab, basis, cases, BAR_SETTINGS)
    out = evaluate_binary(bar | island | speck, slab, basis, cases, BAR_SETTINGS)
    n = slab.design.numel()  # every cell is a design cell here
    assert base["volume_fraction_before_removal"] == base["volume_fraction"] == 12 / n
    assert out["volume_fraction"] == 12 / n  # the delivered part: the bar
    assert out["volume_fraction_before_removal"] == 20 / n  # what was binarized
    assert out["floating_components_removed"] == 2 and out["floating_cells_removed"] == 8
    assert out["overall"]["J"] == pytest.approx(base["overall"]["J"], rel=1e-9)
    # solid cells are part of every design: a floating solid island is refused, not dropped
    solid_island = Domain(design=slab.design & ~island, solid=island, void=slab.void, h_mm=1.0,
                          origin_mm=(0.0, 0.0, 0.0))  # fmt: skip
    with pytest.raises(ValueError, match="solid cells float"):
        evaluate_binary(bar, solid_island, basis, cases, BAR_SETTINGS)


def test_evaluate_binary_reports_the_shared_void_removed_gram():
    """One solve path: evaluate_binary's G is `void_removed_gram`'s on a connected design."""
    bar, slab, basis, cases = bar_problem(torch.ones(BAR_SHAPE, dtype=torch.bool))
    out = evaluate_binary(bar, slab, basis, cases, BAR_SETTINGS, scales=[1.0])
    G = void_removed_gram(bar, slab, basis, BAR_SETTINGS.material, tol=1e-8)
    assert torch.equal(torch.tensor(out["gram"], dtype=torch.float64), G)
    assert out["overall"]["J"] == float(G[0, 0])  # one deterministic unit-scale case


def test_refusals_raise_design_refused_and_bad_arguments_do_not(small):
    spec, domain, basis, cases = small
    with pytest.raises(DesignRefused, match="not connected"):
        evaluate_binary(torch.zeros_like(domain.design), domain, basis, cases, spec)
    bar, slab, bbasis, bcases = bar_problem(torch.ones(BAR_SHAPE, dtype=torch.bool))
    island = torch.zeros_like(bar)
    island[3:6, 7, 1:3] = True
    solid_island = Domain(design=slab.design & ~island, solid=island, void=slab.void, h_mm=1.0,
                          origin_mm=(0.0, 0.0, 0.0))  # fmt: skip
    with pytest.raises(DesignRefused, match="solid cells float"):
        evaluate_binary(bar, solid_island, bbasis, bcases, BAR_SETTINGS, scales=[1.0])
    assert issubclass(DesignRefused, ValueError)  # callers catching ValueError still work
    bad_calls = [
        lambda: evaluate_binary(bar[:-1], slab, bbasis, bcases, BAR_SETTINGS, scales=[1.0]),
        lambda: evaluate_binary(bar, slab, bbasis, bcases, BAR_SETTINGS, scales=[1.0, 1.0]),
        lambda: evaluate_binary(bar, slab, bbasis, bcases, BAR_SETTINGS, scales={"x": 1.0}),
    ]
    for call in bad_calls:
        with pytest.raises(ValueError) as err:
            call()
        assert not isinstance(err.value, DesignRefused), err.value


# ---------------------------------------------------------------- per-case scales


def test_fem_evaluator_scales_are_the_uniform_designs(small):
    spec, domain, basis, cases = small
    ev = small_fem(small)
    r = optimize(domain, spec, ev, OptConfig(max_iter=2))
    want = uniform_case_scales(domain, basis, cases, spec, spec.volume_fraction)
    by_name = {c.name: float(v) for c, v in zip(cases, want, strict=True)}
    assert all(row["scales"] == by_name for row in r.history) and r.scales == by_name
    assert "scales" not in r.history[0]["info"]
    # the reported J uses the run's scales: pass them on
    design = domain.design  # connected (a binarized 2-step design leaves solid cells afloat)
    out = evaluate_binary(design, domain, basis, cases, spec, scales=r.scales)
    assert out["scales"] == r.scales
    half = evaluate_binary(design, domain, basis, cases, spec,
                           scales={n: 2.0 * v for n, v in r.scales.items()})  # fmt: skip
    assert half["overall"]["J"] == pytest.approx(0.5 * out["overall"]["J"], rel=1e-12)
    # explicit scales replace the uniform solve; a wrong count is refused
    fixed = small_fem(small, scales=[1.0, 2.0])
    assert OptSession(domain, spec, fixed).step()["scales"] == {"lift": 1.0, "crash": 2.0}
    with pytest.raises(ValueError, match="scales"):
        small_fem(small, scales=[1.0])


def test_scales_belong_to_the_conditions(small):
    spec, domain, basis, cases = small
    ev = small_fem(small)
    s = OptSession(domain, spec, ev)
    first = s.step()["scales"]
    # same conditions: a new evaluator takes the scales over, no new uniform solve
    same = small_fem(small)
    s.set_evaluator(same)
    assert same._scales is ev._scales
    # new conditions (heavier lift): recomputed by the new evaluator
    heavier = [replace(cases[0], mean=2.0 * cases[0].mean), cases[1]]
    new = FemEvaluator(domain, basis, heavier, spec, tol_schedule=LOOSE)
    s.update_conditions(spec, new)
    row = s.step()
    assert row["scales"]["lift"] == pytest.approx(4.0 * first["lift"], rel=1e-6)
    assert row["scales"]["crash"] == first["crash"]


def test_scales_follow_the_basis(small):
    """New loads or supports with the same cases are new conditions: the scales are recomputed,
    not taken over from the old evaluator."""
    spec, domain, basis, cases = small
    ev = small_fem(small)
    s = OptSession(domain, spec, ev)
    first = s.step()["scales"]
    doubled = LoadBasis(F=2.0 * basis.F, names=basis.names, fixed=basis.fixed)
    new = FemEvaluator(domain, doubled, cases, spec, tol_schedule=LOOSE)  # same cases object
    s.set_evaluator(new)
    assert new._scales is None  # not taken over
    row = s.step()
    for name in first:  # compliance is quadratic in the load
        assert row["scales"][name] == pytest.approx(4.0 * first[name], rel=1e-6)
