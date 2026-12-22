"""Scripted evaluators for the hybrid-loop tests: cheap, deterministic, distinguishable.

`FakeFem` returns a fixed negative sensitivity field (more material, lower J) with solver
statistics a work model can price; `ScriptedSurrogate` returns that field times a per-call factor
(-1 to make a check miss), with a different J so a test can tell which evaluation the session
received; `ScriptedSignal` returns scripted values; `RaisingEvaluator` fails if called.
"""

from __future__ import annotations

import torch

from trabec.hybrid.cost import WorkModel
from trabec.topopt.optimize import Evaluation

FEM_J, SURROGATE_J = 1.0, 2.0
FEM_INFO = {"iters_max": 10, "iters_sum": 20, "true_res_evals_sum": 2}
SCALES = {"a": 1.0}
# fem_seconds(FEM_INFO, WORK) = 0.5 + 10 * 0.01 + 20 * 0.001 + 2 * 0.002 + 0.1 = 0.724
WORK = WorkModel("fake", "fake", 1, 0.5, 0.01, 0.001, 0.002, 0.1, 0.03, 0.0)
FEM_SECONDS = 0.724


def field(shape) -> torch.Tensor:
    """Smooth positive weights, larger towards x = 0 (where a cantilever is clamped)."""
    nx = shape[0]
    w = 1.0 + torch.linspace(1.0, 0.0, nx, dtype=torch.float64)
    return w[:, None, None].expand(*shape).clone()


def fem_gradient(rho: torch.Tensor) -> torch.Tensor:
    return -(0.1 + rho.detach().double()) * field(rho.shape)


class FakeFem:
    def __init__(self, settings=None):
        self.settings = settings
        self.calls: list[int] = []
        self.u = None  # a charged FEM's state field; the loop must never set it

    def evaluate(self, rho: torch.Tensor, iteration: int) -> Evaluation:
        self.calls.append(iteration)
        info = {"converged": True, "seconds": {"solve": 0.0, "sensitivity": 0.0},
                "source": "fem", "scales": SCALES, **FEM_INFO}  # fmt: skip
        return Evaluation(torch.tensor(FEM_J, dtype=torch.float64), fem_gradient(rho),
                          torch.eye(2, dtype=torch.float64), info)  # fmt: skip


class ScriptedSurrogate:
    """gradient = factor * FEM gradient, factor = script.get(call index, 1.0); J = J_of(call
    index) (default SURROGATE_J); info["J_true"] = FEM_J unless `report_truth` is False."""

    def __init__(self, settings=None, script: dict[int, float] | None = None, *, J_of=None,
                 scales=SCALES, report_truth: bool = True):  # fmt: skip
        self.settings = settings
        self.script = script or {}
        self.J_of = J_of or (lambda k: SURROGATE_J)
        self.scales, self.report_truth = scales, report_truth
        self.calls = 0
        self.anchors: list[tuple[int, float]] = []  # (call index at on_fem, J given)

    def evaluate(self, rho: torch.Tensor, iteration: int) -> Evaluation:
        k = self.calls
        self.calls += 1
        g = self.script.get(k, 1.0) * fem_gradient(rho)
        info = {"converged": True, "seconds": {"solve": 0.0, "sensitivity": 0.0},
                "charge": "surrogate", "source": "surrogate", "cos_true": 1.0}  # fmt: skip
        if self.scales is not None:
            info["scales"] = self.scales
        if self.report_truth:
            info["J_true"] = FEM_J
        return Evaluation(torch.tensor(self.J_of(k), dtype=torch.float64), g,
                          torch.full((2, 2), float("nan"), dtype=torch.float64), info)  # fmt: skip

    def on_fem(self, rho: torch.Tensor, J) -> None:
        self.anchors.append((self.calls - 1, float(J)))


class ScriptedSignal:
    def __init__(self, values: dict[int, float]):
        self.values, self.calls = values, 0

    def __call__(self, ev: Evaluation) -> float:
        k = self.calls
        self.calls += 1
        return self.values.get(k, 0.0)


class RaisingEvaluator:
    settings = None

    def evaluate(self, rho, iteration):
        raise AssertionError("FEM must not be called")
