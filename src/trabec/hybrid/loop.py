"""The hybrid loop: a surrogate drives the optimiser, FEM checks it and finishes the run.

`HybridEvaluator` is one `Evaluator` to `OptSession`, so the session, its density pipeline, MMA
and schedules are exactly the baseline's. At every step it asks the surrogate first (always: its
trust signal decides, and at FEM steps its gradient is checked), then FEM when one of these holds,
in this order of the recorded `trigger`:

* "warmup": the first `warmup_fem` steps (they also set J0, the session's objective scale);
* "finish": finishing has been entered (below); from then on every step is FEM until
  `FemFinish` stops the run;
* "fem_mode": the surrogate missed `miss_limit` checks in a row; FEM every step until `reentry`
  good checks in a row bring the surrogate back;
* "cadence": `cadence` surrogate-only steps since the last FEM call (0: never);
* "signal": the surrogate's trust signal is above `signal_threshold` (larger = less trusted).

A check is the cosine between the surrogate's and the FEM's dJ/drho on the design cells, at the
same density; below `cos_min` it is a miss. When FEM ran, the session receives the FEM evaluation
(J, dJ/drho, G and its info) and the surrogate gets `on_fem(rho, J)` if it has one (new anchor,
one fine-tuning step); otherwise it receives the surrogate's.

Stop: `trabec.hybrid.finish.FemFinish`, the baseline's change and objective rules with the
baseline's constants (`CONVERGED_STREAK`, pinned), judged on FEM-evaluated steps at the final
beta only. The run never ends on a surrogate step and never on `session.converged` alone (that
flag also fires on surrogate steps).

Finishing entry, whichever comes first (recorded as `finishing_from`, the step after which every
step is FEM, and `finishing_by`):

* "session": `session.converged` turned True. Its objective rule reads f over FEM and surrogate
  steps, i.e. also the surrogate's J, so on its own it may fire late or never;
* "fem_flat": the baseline's objective rule on the FEM-evaluated steps only: this step is FEM
  at the final beta with `change < obj_change_cap`, and its f differs by less than
  `obj_tol |f|` from the f of the latest earlier FEM step at the final beta that lies at least
  `obj_window` steps back (with cadence 8 that is 18 steps back: a longer window than the
  baseline's, so no laxer). It reads FEM J only, never the surrogate's, so a run whose surrogate
  J keeps the session's f from looking flat still enters finishing. It needs FEM steps between
  entry checks (cadence or signal calls); with cadence 0 and no signal only "session" can fire.
  (A J-free "obj_window steps with change < obj_change_cap" entry was tried and rejected: on the
  cantilever with a perfect oracle it fired at step 134, against 192 for the session's rule, and
  more than doubled the FEM calls, 36 -> 80, a bias toward STOP.)

Entry only decides when FEM takes over; the stop is still `FemFinish` on FEM f, so an early entry
costs FEM calls and never verifies anything. A run that ends at `max_steps` unfinished records
why (`unfinished_reason`): "never_entered_finishing" or "finish_not_met" (preview:
"preview_stop_not_met"). It counts as speed 0, as does a run that raises (Task 7 must write those
as unfinished, never drop them).

Preview (`preview=True`): never calls FEM; its design is a surrogate-only shape and
`HybridResult.verified` is False for it. It stops by the baseline's change and objective rules
(the same `FemFinish`, applied to every step, since every step is the surrogate's), with f taken
from a J that is not extrapolated:

* `preview_stop="truth"` (default): f with the surrogate's `info["J_true"]` in place of its J
  (the oracle reports the truth's J there, uncharged). The plan's preview stops "on the session's
  own convergence" with an oracle whose J is the truth's; the oracle's own J is a first-order
  extrapolation from the first density in a preview (no FEM ever re-anchors it) and stopped
  cantilever previews ~30 % early (review C1). With a perfect oracle this rule stops where the
  FEM baseline does. A trained surrogate (P1) has no `J_true`: ValueError, P1 must state its own;
* `preview_stop="change"`: the change rule only (J-free, conservative: at beta 8 the projection
  keeps cells moving, so it may never fire).

Charged time: `RunCost` counts the steps, the FEM calls (priced by `fem_seconds` of the FEM info
through the work model), the surrogate calls (one per step, FEM steps included) and the
fine-tuning steps (one per FEM call). `q` and the fine-tuning price enter only
`trabec.hybrid.cost.price`, after the run: no decision here depends on time, so the trajectory is
the same for every q.

Truth isolation (P0.5 review focus 1): the charged FEM evaluator must not be an attribute of the
surrogate (an oracle's truth is its own instance), and `HybridEvaluator` exposes no state field
`u` and no `warm_start_from`, so neither the session nor anything else can warm-start the charged
FEM from the truth's displacements. The guard looks at the surrogate's own attributes only: a
surrogate that wraps oracles (an ensemble of them) must be checked by its builder (P1). The
charged FEM must report per-case scales at every FEM step and they must match the surrogate's
when it reports any (an oracle reports its truth's; a network surrogate may report none, then the
row's `scales_checked` is False).
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, replace

import torch

from trabec.hybrid.cost import RunCost, WorkModel, fem_seconds
from trabec.hybrid.finish import FemFinish
from trabec.problem.problem import Problem
from trabec.surrogate.oracle import NoSignal
from trabec.topopt.optimize import CONVERGED_STREAK, Evaluation, Evaluator, OptConfig, OptSession

SCALES_RTOL = 1e-6  # charged FEM vs surrogate per-case scales (both tol-1e-8 uniform solves)
TRIGGERS = ("warmup", "finish", "fem_mode", "cadence", "signal")
PREVIEW_STOPS = ("truth", "change")


@dataclass(frozen=True)
class HybridConfig:
    warmup_fem: int = 5
    cadence: int = 8  # surrogate-only steps between FEM calls; 0 = no cadence calls
    cos_min: float = 0.9  # FEM-vs-surrogate cosine at FEM steps (design cells)
    miss_limit: int = 2  # consecutive checks below cos_min -> FEM mode
    reentry: int = 2  # consecutive FEM-mode checks >= cos_min -> surrogate mode
    finish_streak: int = CONVERGED_STREAK  # FemFinish change-rule streak: the baseline's, pinned
    signal_threshold: float = math.inf
    max_steps: int = 400
    preview: bool = False  # never call FEM; stop by `preview_stop` (module docstring)
    preview_stop: str = "truth"

    def __post_init__(self) -> None:
        for name in ("warmup_fem", "cadence"):
            if getattr(self, name) < 0:
                raise ValueError(f"HybridConfig.{name} must be >= 0, got {getattr(self, name)}")
        for name in ("miss_limit", "reentry", "max_steps"):
            if getattr(self, name) < 1:
                raise ValueError(f"HybridConfig.{name} must be >= 1, got {getattr(self, name)}")
        if not -1.0 <= self.cos_min <= 1.0:
            raise ValueError(f"HybridConfig.cos_min must be in [-1, 1], got {self.cos_min}")
        if math.isnan(self.signal_threshold):
            raise ValueError("HybridConfig.signal_threshold must not be NaN")
        if self.finish_streak != CONVERGED_STREAK:
            raise ValueError(
                f"HybridConfig.finish_streak must be the baseline's CONVERGED_STREAK "
                f"({CONVERGED_STREAK}), got {self.finish_streak}: the finish is the baseline's rule"
            )
        if self.preview and self.warmup_fem:
            raise ValueError("a preview never calls FEM: give warmup_fem=0")
        if not self.preview and self.warmup_fem < 1:
            raise ValueError(
                "a verified run needs warmup_fem >= 1: the warm-up FEM sets J0 and the first "
                "FEM-checked anchor"
            )
        if self.preview_stop not in PREVIEW_STOPS:
            raise ValueError(f"preview_stop must be in {PREVIEW_STOPS}, got {self.preview_stop!r}")


def design_cosine(a: torch.Tensor, b: torch.Tensor, design: torch.Tensor) -> float:
    """cos(a, b) over the design cells, in float64 (1 if both are zero there, 0 if one is)."""
    m = design.to(a.device)
    u, v = a.detach()[m].double(), b.detach().to(a.device)[m].double()
    nu, nv = float(u.norm()), float(v.norm())
    if nu == 0.0 or nv == 0.0:
        return 1.0 if nu == nv else 0.0
    return float(u @ v) / (nu * nv)


def _same_scales(a: dict, b: dict) -> bool:
    if set(a) != set(b):
        return False
    return all(math.isclose(a[k], b[k], rel_tol=SCALES_RTOL) for k in a)


class HybridEvaluator:
    """Evaluator that decides per step whether FEM runs (module docstring); `observe` after each
    session step drives the finish."""

    def __init__(
        self,
        fem: Evaluator,
        surrogate: Evaluator,
        cfg: HybridConfig,
        signal: Callable[[Evaluation], float] | None = None,
        *,
        design: torch.Tensor,
        opt: OptConfig,
    ):
        if fem is surrogate or any(v is fem for v in getattr(surrogate, "__dict__", {}).values()):
            raise ValueError(
                "the charged FEM evaluator must be its own instance, not the surrogate or an "
                "evaluator the surrogate holds (an oracle's truth is never charged)"
            )
        fs, ss = getattr(fem, "settings", None), getattr(surrogate, "settings", None)
        if fs is not None and ss is not None and fs != ss:
            raise ValueError("the FEM and the surrogate evaluators have different settings")
        self.fem, self.surrogate, self.cfg = fem, surrogate, cfg
        self.signal = NoSignal() if signal is None else signal
        self.settings = ss if ss is not None else fs
        self.design = design.detach().cpu()
        self.opt = opt
        if cfg.preview and cfg.preview_stop == "change":
            self.finish = FemFinish(replace(opt, obj_tol=0.0))  # objective rule can never fire
        else:
            self.finish = FemFinish(opt, streak=cfg.finish_streak)
        self.mode = "surrogate"  # or "fem"
        self.finishing = False
        self.finishing_from: int | None = None  # step after which every step is FEM
        self.finishing_by: str | None = None  # "session" or "fem_flat"
        self._fem_final: list[tuple[int, float]] = []  # (step, f) of FEM steps at the final beta
        self.calls = 0  # evaluate() calls = session steps (run_hybrid checks it)
        self.n_fem = 0
        self._misses = 0
        self._goods = 0
        self._since_fem = 0

    @property
    def done(self) -> bool:
        return self.finish.done

    def _trigger(self, step: int, signal: float) -> str | None:
        c = self.cfg
        if c.preview:
            return None
        if step < c.warmup_fem:
            return "warmup"
        if self.finishing:
            return "finish"
        if self.mode == "fem":
            return "fem_mode"
        if c.cadence and self._since_fem >= c.cadence:
            return "cadence"
        if signal > c.signal_threshold:
            return "signal"
        return None

    def _check(self, cos: float) -> None:
        good = cos >= self.cfg.cos_min
        if self.mode == "surrogate":
            self._misses = 0 if good else self._misses + 1
            if self._misses >= self.cfg.miss_limit:
                self.mode, self._goods = "fem", 0
        else:
            self._goods = self._goods + 1 if good else 0
            if self._goods >= self.cfg.reentry:
                self.mode, self._misses = "surrogate", 0

    def evaluate(self, rho: torch.Tensor, iteration: int) -> Evaluation:
        step = self.calls
        self.calls += 1
        sur = self.surrogate.evaluate(rho, iteration)
        signal = float(self.signal(sur))
        trigger = self._trigger(step, signal)
        mode = "finish" if self.finishing else self.mode
        if trigger is None:
            self._since_fem += 1
            info = {**sur.info, "mode": mode, "fem_called": False, "trigger": None,
                    "cos_check": None, "signal": signal}  # fmt: skip
            return Evaluation(J=sur.J, dJ_drho=sur.dJ_drho, G=sur.G, info=info)
        fem = self.fem.evaluate(rho, iteration)
        if fem.info.get("scales") is None:
            raise ValueError(f"step {step}: the charged FEM reports no per-case scales")
        scales_checked = sur.info.get("scales") is not None
        if scales_checked and not _same_scales(fem.info["scales"], sur.info["scales"]):
            raise ValueError(
                f"step {step}: the charged FEM's per-case scales {fem.info.get('scales')} differ "
                f"from the surrogate's {sur.info.get('scales')}: they must be built for the same "
                "conditions"
            )
        cos = design_cosine(sur.dJ_drho, fem.dJ_drho, self.design)
        self._check(cos)
        self._since_fem = 0
        self.n_fem += 1
        on_fem = getattr(self.surrogate, "on_fem", None)
        if callable(on_fem):
            on_fem(rho, fem.J)
        sur_info = {k: v for k, v in sur.info.items() if k not in ("seconds", "scales")}
        info = {
            **fem.info,
            # the step is trusted only if both evaluations are (the check reads the surrogate's)
            "converged": bool(fem.info["converged"]) and bool(sur.info["converged"]),
            "mode": mode,
            "fem_called": True,
            "trigger": trigger,
            "cos_check": cos,
            "signal": signal,
            "scales_checked": scales_checked,
            "surrogate_info": sur_info,
        }
        return Evaluation(J=fem.J, dJ_drho=fem.dJ_drho, G=fem.G, info=info)

    def observe(self, row: dict, session: OptSession) -> None:
        """Take the session's row of the step just made: feed the stop rule, and enter finishing
        (module docstring; then every later step is FEM)."""
        if row["iteration"] + 1 != self.calls:
            raise RuntimeError(
                f"row {row['iteration']} after {self.calls} evaluations: the session evaluated "
                "aside from its steps (an x_init without J0?), so steps and calls do not match"
            )
        if self.cfg.preview:
            self._observe_preview(row)
            return
        self.finish.observe(row, fem_evaluated=bool(row["info"]["fem_called"]))
        if not self.finishing:
            by = "session" if session.converged else None
            if by is None and self._fem_flat(row):
                by = "fem_flat"
            if by is not None:
                self.finishing, self.finishing_by = True, by
                self.finishing_from = row["iteration"]

    def _fem_flat(self, row: dict) -> bool:
        o = self.opt
        if not row["info"]["fem_called"] or row["beta"] != o.beta_schedule[-1][1]:
            return False
        k, f = row["iteration"], float(row["f"])
        back = [fj for j, fj in self._fem_final if k - j >= o.obj_window]
        self._fem_final.append((k, f))
        if not back or row["change"] >= o.obj_change_cap:
            return False
        return abs(f - back[-1]) < o.obj_tol * abs(f)

    def _observe_preview(self, row: dict) -> None:
        stop_row = {k: row[k] for k in ("iteration", "beta", "change", "f")}
        if self.cfg.preview_stop == "truth":
            J_true = row["info"].get("J_true")
            if J_true is None:
                raise ValueError(
                    "preview_stop='truth' needs the surrogate's info['J_true'] (an oracle "
                    "reports it); a trained surrogate must state its own preview stop"
                )
            # f with the truth's J in place of the surrogate's; the penalty terms are unchanged
            stop_row["f"] = row["f"] + (float(J_true) - row["J"]) / row["J0"]
        self.finish.observe(stop_row, fem_evaluated=True)


@dataclass
class HybridResult:
    x: torch.Tensor
    rho: torch.Tensor
    rows: list[dict]
    cost: RunCost
    finished: bool  # stop rule met within max_steps (module docstring)
    preview: bool
    finished_at: int | None  # step that met the rule
    finished_by: str | None  # "change" or "objective"
    finishing_from: int | None  # last step before FEM took over every step (None: never; preview)
    finishing_by: str | None  # "session" or "fem_flat"
    unfinished_reason: str | None  # None if finished, else why (module docstring)
    cos_true: list[float]  # per surrogate-evaluated step (oracle only)
    triggers: dict[str, int]  # FEM calls per trigger

    @property
    def verified(self) -> bool:
        """The design was stopped by FEM-evaluated steps (never true for a preview)."""
        return self.finished and not self.preview


def make_session(
    problem: Problem, evaluator: Evaluator, cfg: OptConfig, x_init: torch.Tensor | None = None
) -> OptSession:
    """The baseline's session for `problem` (its domain, settings and penalties)."""
    p = problem
    return OptSession(p.domain, p.settings, evaluator, cfg, x_init, penalties=p.penalties)


def run_cost(rows: list[dict], work: WorkModel, n_surrogate: int) -> RunCost:
    """Counts and charged FEM seconds of a hybrid run from its session rows."""
    fem_rows = [r for r in rows if r["info"].get("fem_called")]
    return RunCost(
        n_steps=len(rows),
        n_fem=len(fem_rows),
        n_surrogate=n_surrogate,
        n_finetune=len(fem_rows),
        fem_seconds=float(sum(fem_seconds(r["info"], work) for r in fem_rows)),
        overhead_seconds=len(rows) * work.overhead_s,
    )


def run_hybrid(
    problem: Problem,
    fem: Evaluator,
    surrogate: Evaluator,
    cfg: HybridConfig,
    opt: OptConfig,
    work: WorkModel,
    signal: Callable[[Evaluation], float] | None = None,
    callback: Callable[[OptSession, dict], None] | None = None,
) -> HybridResult:
    """One hybrid (or preview) run from the uniform design, at most `cfg.max_steps` steps;
    callback(session, row) after each step."""
    hyb = HybridEvaluator(fem, surrogate, cfg, signal, design=problem.domain.design, opt=opt)
    session = make_session(problem, hyb, opt)
    finished = False
    while session.iteration < cfg.max_steps:
        row = session.step()
        hyb.observe(row, session)
        if callback is not None:
            callback(session, row)
        finished = hyb.done
        if finished:
            break
    rows = list(session.history)
    reason = None
    if not finished:
        if cfg.preview:
            reason = "preview_stop_not_met"
        else:
            reason = "finish_not_met" if hyb.finishing else "never_entered_finishing"
    triggers = {t: 0 for t in TRIGGERS}
    for r in rows:
        if r["info"]["fem_called"]:
            triggers[r["info"]["trigger"]] += 1
    cos_true = [float(r["info"]["cos_true"]) for r in rows
                if not r["info"]["fem_called"] and "cos_true" in r["info"]]  # fmt: skip
    return HybridResult(
        x=session.x.clone(),
        rho=session.rho,
        rows=rows,
        cost=run_cost(rows, work, hyb.calls),
        finished=finished,
        preview=cfg.preview,
        finished_at=hyb.finish.done_at,
        finished_by=hyb.finish.done_by,
        finishing_from=hyb.finishing_from,
        finishing_by=hyb.finishing_by,
        unfinished_reason=reason,
        cos_true=cos_true,
        triggers=triggers,
    )
