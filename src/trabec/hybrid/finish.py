"""When a hybrid run may stop: the baseline's convergence rules, on FEM-evaluated steps only.

`OptSession` applies its change and objective rules to every step, whichever evaluator made it,
so in a hybrid run `session.converged` can turn True on a surrogate step: the change rule reads
only the design update, and the objective rule reads f = J / J0 from the surrogate's own J. A run
that stopped there would report a design no FEM evaluation confirmed. The hybrid driver therefore
never stops on `session.converged` (and never calls `optimize`); it steps the session itself and
stops when `FemFinish` says so.

`FemFinish` applies the same rules with the same constants as the baseline (`OptSession`), but
only to steps evaluated by FEM at the final beta of `OptConfig.beta_schedule`:

* change: `row["change"] < cfg.change_tol` on `streak` consecutive such steps
  (`CONVERGED_STREAK`, 3, as the baseline);
* objective: |f_k - f_{k-w}| < cfg.obj_tol |f_k| with w = cfg.obj_window, both from the run of
  consecutive such steps, and `row["change"] < cfg.obj_change_cap`.

A surrogate step, or a step before the final beta, restarts both: the rules only ever compare
FEM-evaluated f with FEM-evaluated f, step after step, as the baseline does. The stop is
recorded on the step that met a rule, always a FEM step. Physics-agnostic: it reads only the
session's history row (beta, change, f) and the caller's statement of which evaluator made it.
"""

from __future__ import annotations

from trabec.topopt.optimize import CONVERGED_STREAK, OptConfig


class FemFinish:
    def __init__(self, cfg: OptConfig, streak: int = CONVERGED_STREAK):
        if streak < 1:
            raise ValueError(f"streak must be >= 1, got {streak}")
        self.cfg, self.streak = cfg, int(streak)
        self.final_beta = cfg.beta_schedule[-1][1]
        self.done = False
        self.done_at: int | None = None
        self.done_by: str | None = None
        self._streak = 0
        self._f: list[float] = []

    def _restart(self) -> None:
        self._streak = 0
        self._f = []

    def observe(self, row: dict, *, fem_evaluated: bool) -> bool:
        """Take one session history row; True once a rule has been met on a FEM step.

        `fem_evaluated` says whether the step's evaluation came from FEM (the hybrid driver knows;
        a row whose info is marked as a surrogate charge cannot be FEM: ValueError)."""
        if fem_evaluated and row.get("info", {}).get("charge") == "surrogate":
            raise ValueError(
                f"row {row.get('iteration')} is marked as a surrogate evaluation, not FEM"
            )
        if self.done:
            return True
        if not fem_evaluated or row["beta"] != self.final_beta:
            self._restart()
            return False
        cfg, change = self.cfg, float(row["change"])
        self._streak = self._streak + 1 if change < cfg.change_tol else 0
        f = float(row["f"])
        self._f.append(f)
        w = cfg.obj_window
        flat = (
            len(self._f) > w
            and abs(f - self._f[-1 - w]) < cfg.obj_tol * abs(f)
            and change < cfg.obj_change_cap
        )
        if self._streak >= self.streak or flat:
            self.done, self.done_at = True, row["iteration"]
            self.done_by = "change" if self._streak >= self.streak else "objective"
        return self.done
