"""Pin the runtime for every test run: one thread unless TRABEC_THREADS says otherwise.

Under pytest-xdist each worker is its own process and loads this file first, so every worker
runs single-threaded and `-n <N>` uses N cores, not N times the core count. The BLAS variables
are set here, at import, because numpy and scipy start their pools at their first import; an
explicit value in the environment wins. torch's pool is set by `runtime.configure`.
"""

import importlib.util
import itertools
import os

import pytest

_THREADS = os.environ.get("TRABEC_THREADS", "1")
BLAS_THREAD_ENV_VARS = ("OPENBLAS_NUM_THREADS", "VECLIB_MAXIMUM_THREADS", "NUMEXPR_NUM_THREADS")
for _var in BLAS_THREAD_ENV_VARS:
    os.environ.setdefault(_var, _THREADS)

from trabec import runtime  # noqa: E402  (after the thread variables)

_RECORD: dict = {}

# The dashboard (dashboard/, outside the engine) may be missing (cloud/modal_p0.py uploads it
# since REPO_DIRS); its tests are then left out instead of failing collection, and the header
# says so.
_NO_DASHBOARD = importlib.util.find_spec("dashboard") is None
collect_ignore = ["dashboard"] if _NO_DASHBOARD else []


def pytest_configure(config):
    try:
        threads = int(_THREADS)
    except ValueError:
        raise pytest.UsageError(
            f"TRABEC_THREADS must be a positive integer, got {_THREADS!r}"
        ) from None
    _RECORD.update(runtime.configure(threads=threads))


def pytest_report_header(config):
    lines = ["trabec runtime: " + ", ".join(f"{k}={v}" for k, v in _RECORD.items())]
    if _NO_DASHBOARD:
        lines.append("tests/dashboard: not collected (no dashboard package here)")
    return lines


@pytest.fixture(autouse=True)
def _no_real_agent(monkeypatch):
    """No test may reach a model because the shell that runs it has an API key set."""
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "TRABEC_AGENT_RUNNER",
                 "TRABEC_AGENT_MODEL"):  # fmt: skip
        monkeypatch.delenv(name, raising=False)


# Tests that take 20-190 s each alone (serial, 2026-12-22), longest first. In an xdist run each
# starts at the head of a different worker's first batch, so they run side by side from the start
# and the run does not end waiting for one that started last. Which tests run is unchanged, and
# a serial run keeps its order. A renamed test here only loses its head start.
LONG_TESTS = (
    "tests/topopt/test_optimize.py::test_tolerance_schedule_switches",
    "tests/topopt/test_optimize.py::test_a_restored_session_continues_as_one_run",
    "tests/test_bench_solve.py::test_bench_reports_a_converged_cpu_solve",
    "tests/topopt/test_optimize.py::test_run_is_deterministic",
    "tests/examples/drone_frame/test_reference.py::"
    "test_best_prismatic_plate_choice_ignores_a_near_void_slab",
    "tests/examples/drone_frame/test_free_body.py::test_reference_is_one_body_and_evaluates_finite",
    "tests/topopt/test_optimize.py::test_scales_belong_to_the_conditions",
    "tests/topopt/test_optimize.py::test_fem_evaluator_scales_are_the_uniform_designs",
    "tests/topopt/test_optimize.py::test_scales_follow_the_basis",
    "tests/fem/test_multigrid.py::test_mg_on_the_coarse_frame",
)


def pytest_collection_modifyitems(config, items):
    worker = getattr(config, "workerinput", None)
    if worker is None:  # not an xdist worker
        return
    rank = {name: k for k, name in enumerate(LONG_TESTS)}
    long = sorted(
        (it for it in items if it.nodeid.split("[")[0] in rank),
        key=lambda it: rank[it.nodeid.split("[")[0]],
    )
    if not long:
        return
    taken = {id(it) for it in long}
    rest = iter([it for it in items if id(it) not in taken])
    n = worker["workercount"]
    # xdist's `load` scheduler first sends each worker this many consecutive tests
    chunk = max(len(items) // n // 4, 2)
    order = []
    for w in range(n):
        heads = long[w::n]
        order += heads + list(itertools.islice(rest, max(chunk - len(heads), 0)))
    items[:] = order + list(rest)
