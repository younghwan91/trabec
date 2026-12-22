"""No Monte Carlo in the loop (owner goal 4): load uncertainty enters an optimisation through exact
moments, never through sampled loads.

`no_random_numbers` catches random numbers by mechanism, not by a list of function names: every
torch op tagged `nondeterministic_seeded` raises when dispatched, building a numpy bit generator,
Generator, RandomState or a Sobol engine raises (under any alias a loaded module holds), and the
global numpy and `random` states must be the same at the end. ALLOWED names the only code that may
draw, none of it loads."""

import contextlib
import random
import sys
from pathlib import Path

import numpy as np
import pytest
import scipy.stats
import torch
import trimesh  # noqa: F401  (makes a generator when imported, so import it before any guard)
from torch.utils._python_dispatch import TorchDispatchMode

from tests.hybrid.fakes import WORK
from trabec import cli
from trabec.examples import load_problem
from trabec.hybrid.loop import HybridConfig, run_hybrid
from trabec.surrogate.oracle import ErrorModel, OracleSignal, OracleSurrogate, truth_evaluator
from trabec.surrogate.tiny import TinyEnsemble, build_member
from trabec.topopt import robust
from trabec.topopt.optimize import FemEvaluator, OptConfig

ROOT = Path(__file__).resolve().parents[2]
CANTILEVER = ROOT / "problems" / "cantilever.yaml"
ALLOWED = {
    # the smoother's eigenvalue estimate: a fixed-seed start vector for a power iteration
    ("trabec/fem/multigrid.py", "_smoother"),
    # the noisy oracle's error field and signal noise: a stand-in for a surrogate's error
    ("trabec/surrogate/oracle.py", "__init__"),
    ("trabec/surrogate/oracle.py", "evaluate"),
}
NUMPY_SOURCES = ("default_rng", "Generator", "RandomState", "PCG64", "PCG64DXSM", "MT19937",
                 "Philox", "SFC64")  # fmt: skip


class MonteCarloCalled(AssertionError):
    pass


def _refuse(what: str) -> None:
    """Raise unless the nearest caller in the package is an ALLOWED function (only the nearest:
    a solve that the oracle asks for may not draw)."""
    f = sys._getframe(1)
    while f is not None:
        name = f.f_code.co_filename.replace("\\", "/")
        if "/src/trabec/" in name:
            if any(name.endswith(p) and f.f_code.co_name == fn for p, fn in ALLOWED):
                return
            break
        f = f.f_back
    raise MonteCarloCalled(f"{what} during an optimisation")


class _NoRandomOps(TorchDispatchMode):
    def __torch_dispatch__(self, func, types, args=(), kwargs=None):
        if torch.Tag.nondeterministic_seeded in func.tags:
            _refuse(f"torch op {func}")
        return func(*args, **(kwargs or {}))


def _guarded(real, name: str):
    """`real` that refuses to be called; a class stays a class (isinstance and `|` still work)."""
    if not isinstance(real, type):

        def call(*args, **kwargs):
            _refuse(name)
            return real(*args, **kwargs)

        return call

    class Guard(type):
        def __call__(cls, *args, **kwargs):
            _refuse(name)
            return real(*args, **kwargs)

        def __instancecheck__(cls, obj):
            return isinstance(obj, real)

        def __subclasscheck__(cls, sub):
            return sub is cls or issubclass(sub, real)

    return Guard(real.__name__, (), {})


def _patch_everywhere(mp, real, name: str) -> None:
    call = _guarded(real, name)
    for mod_name, mod in list(sys.modules.items()):
        # numpy's own internals keep the real types (they use them in isinstance checks)
        if mod is None or mod_name.startswith("numpy.random."):
            continue
        for attr, value in list(getattr(mod, "__dict__", {}).items()):
            if value is real:
                mp.setattr(mod, attr, call)


@contextlib.contextmanager
def no_random_numbers():
    np_state, py_state = np.random.get_state(legacy=False), random.getstate()
    sobol_init = torch.quasirandom.SobolEngine.__init__

    def sobol(self, *args, **kwargs):
        _refuse("SobolEngine")
        sobol_init(self, *args, **kwargs)

    with pytest.MonkeyPatch.context() as mp:
        for name in NUMPY_SOURCES:
            _patch_everywhere(mp, getattr(np.random, name), f"numpy.random.{name}")
        mp.setattr(torch.quasirandom.SobolEngine, "__init__", sobol)
        with _NoRandomOps():
            yield
    after = np.random.get_state(legacy=False)
    same = after["state"]["pos"] == np_state["state"]["pos"] and np.array_equal(
        after["state"]["key"], np_state["state"]["key"]
    )
    if not (same and after["has_gauss"] == np_state["has_gauss"]):
        raise MonteCarloCalled("the global numpy random state was used during an optimisation")
    if random.getstate() != py_state:
        raise MonteCarloCalled("the global `random` state was used during an optimisation")


SAMPLERS = {
    "torch.randn": lambda: torch.randn(3),
    "torch.randperm": lambda: torch.randperm(3),
    "torch.exponential_": lambda: torch.empty(3).exponential_(),
    "torch.normal_": lambda: torch.empty(3).normal_(),
    "torch.multinomial": lambda: torch.multinomial(torch.ones(3), 2),
    "torch own generator": lambda: torch.rand(3, generator=torch.Generator().manual_seed(0)),
    "distributions.Normal": lambda: torch.distributions.Normal(0.0, 1.0).sample((3,)),
    "SobolEngine": lambda: torch.quasirandom.SobolEngine(2).draw(3),
    "numpy standard_normal": lambda: np.random.standard_normal(3),
    "numpy default_rng": lambda: np.random.default_rng(0),
    "numpy RandomState": lambda: np.random.RandomState(0).normal(),
    "numpy Generator(PCG64)": lambda: np.random.Generator(np.random.PCG64(0)).normal(),
    "random.gauss": lambda: random.gauss(0.0, 1.0),
    "scipy rvs": lambda: scipy.stats.norm.rvs(size=3),
    "scipy qmc.Sobol": lambda: scipy.stats.qmc.Sobol(2).random(4),
}


@pytest.mark.parametrize("name", SAMPLERS)
def test_every_random_source_is_caught(name):
    with pytest.raises(MonteCarloCalled), no_random_numbers():
        SAMPLERS[name]()


def test_the_guard_catches_a_sampled_objective(monkeypatch, tmp_path):
    real = robust.robust_objective

    def sampled(*args, **kwargs):
        torch.randn(4)  # what a Monte Carlo objective would do
        return real(*args, **kwargs)

    monkeypatch.setattr(robust, "robust_objective", sampled)
    with pytest.raises(MonteCarloCalled, match="randn"), no_random_numbers():
        cli.main(["p0", "run", str(CANTILEVER), "--out", str(tmp_path), "--max-iter", "1",
                  "--h", "5"])  # fmt: skip


def test_optimisation_never_samples_loads(tmp_path, capsys):
    with no_random_numbers():
        code = cli.main(["p0", "run", str(CANTILEVER), "--out", str(tmp_path), "--max-iter", "3",
                         "--h", "5"])  # fmt: skip
    assert code in (cli.EXIT_OK, cli.EXIT_REFUSED)  # a 3-step design may be refused, never sampled
    assert (tmp_path / "final.json").is_file()


@pytest.mark.parametrize("kind", ["oracle", "ensemble"])
def test_hybrid_loop_never_samples_loads(kind):
    members = [build_member("patch_cnn", i).eval() for i in range(2)]  # random weights, made before
    with no_random_numbers():
        p = load_problem(CANTILEVER, h_mm=5.0)
        assert any(c.direction is not None for c in p.cases)  # the uncertainty is really there
        fem = FemEvaluator(p.domain, p.basis, p.cases, p.settings, precond="mg")
        signal = None
        if kind == "oracle":
            error = ErrorModel(white=0.2, smooth=0.2, bias=0.1, drift=0.5)
            surrogate = OracleSurrogate(truth_evaluator(p, "mg"), error, p.domain, seed=0)
            signal = OracleSignal(0.0, 0)
        else:
            surrogate = TinyEnsemble(members, p)
        cfg = HybridConfig(warmup_fem=2, cadence=2, cos_min=-1.0, max_steps=8)
        r = run_hybrid(p, fem, surrogate, cfg, OptConfig(), WORK, signal)
    assert len(r.rows) == 8 and 0 < r.cost.n_fem < 8  # both FEM and surrogate steps ran
