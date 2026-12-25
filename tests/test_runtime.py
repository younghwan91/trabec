import json
import os
import subprocess
import sys

import pytest
import torch
from threadpoolctl import threadpool_info, threadpool_limits

from trabec import runtime

RECORD_KEYS = {"threads", "pools", "deterministic", "torch", "python", "device"}

# A child whose pools start with two threads whatever this test run is set to: the state of any
# process that imports scipy before `configure` on a multi-core machine.
TWO = {**os.environ, **dict.fromkeys(
    ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"), "2")}  # fmt: skip

# With an argument, `configure` runs in a spawned worker whose parent never called it.
SCIPY_FIRST = """
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context

import scipy.optimize
from threadpoolctl import threadpool_info

from trabec import runtime

def sizes():
    return [p["num_threads"] for p in threadpool_info() if p["user_api"] == "blas"]

def work(threads):
    before = sizes()
    record = runtime.configure(threads=threads)
    return {"before": before, "after": sizes(), "record": record}

if __name__ == "__main__":
    if "spawn" in sys.argv:
        with ProcessPoolExecutor(1, mp_context=get_context("spawn")) as pool:
            got = pool.submit(work, 1).result()
    else:
        got = work(None if "as-is" in sys.argv else 1)
    print(json.dumps(got))
"""


def _scipy_first(tmp_path, *argv: str) -> dict:
    script = tmp_path / "scipy_first.py"
    script.write_text(SCIPY_FIRST)
    p = subprocess.run([sys.executable, str(script), *argv], env=TWO, capture_output=True,
                       text=True)  # fmt: skip
    assert p.returncode == 0, p.stderr
    got = json.loads(p.stdout.splitlines()[-1])
    if set(got["before"]) != {2}:
        pytest.skip(f"needs BLAS pools that start with two threads, got {got['before']}")
    return got


@pytest.mark.parametrize("where", ["subprocess", "spawn"])
def test_the_limit_holds_when_scipy_was_imported_first(tmp_path, where):
    got = _scipy_first(tmp_path, where)
    assert set(got["after"]) == {1}
    assert got["record"]["threads"] == 1
    assert set(got["record"]["pools"].values()) == {1}


def test_no_request_leaves_the_pools_and_reports_them(tmp_path):
    got = _scipy_first(tmp_path, "as-is")
    assert got["after"] == got["before"]
    assert set(got["record"]["pools"].values()) == {2}


def test_the_record_states_each_pool_not_the_request(restore_runtime):
    runtime.configure(threads=1)
    with threadpool_limits(limits=2, user_api="blas"):  # resized behind configure's back
        sizes = [p["num_threads"] for p in threadpool_info() if p["user_api"] == "blas"]
        pools = runtime.record()["pools"]
    blas = [n for k, n in pools.items() if k.startswith(("numpy ", "scipy "))]
    assert blas and max(blas) == max(sizes)
    assert pools["torch"] == 1


@pytest.fixture
def restore_runtime(monkeypatch):
    # monkeypatch restores the thread env vars that configure() writes
    for var in runtime.THREAD_ENV_VARS:
        monkeypatch.setenv(var, os.environ.get(var, ""))
    # configure(deterministic=True) sets it; restored after the test, so it does not leak into
    # the rest of the session or its subprocesses
    monkeypatch.delenv("CUBLAS_WORKSPACE_CONFIG", raising=False)
    threads = torch.get_num_threads()
    deterministic = torch.are_deterministic_algorithms_enabled()
    pools = [p["num_threads"] for p in threadpool_info()]
    yield
    threadpool_limits(limits=max(pools, default=threads))
    torch.set_num_threads(threads)
    torch.use_deterministic_algorithms(deterministic)


def test_sets_torch_threads_and_env(restore_runtime):
    rec = runtime.configure(threads=2)
    assert torch.get_num_threads() == 2
    assert rec["threads"] == 2
    for var in runtime.THREAD_ENV_VARS:
        assert os.environ[var] == "2"


def test_none_leaves_threads_and_reports_them(restore_runtime):
    torch.set_num_threads(3)
    assert runtime.configure()["threads"] == 3
    assert torch.get_num_threads() == 3


def test_deterministic_mode_is_switched_and_recorded(restore_runtime):
    assert runtime.configure(deterministic=True)["deterministic"] is True
    assert os.environ["CUBLAS_WORKSPACE_CONFIG"] == ":4096:8"
    assert torch.are_deterministic_algorithms_enabled()
    assert runtime.configure(deterministic=False)["deterministic"] is False
    assert not torch.are_deterministic_algorithms_enabled()


def test_record_names_the_versions_and_device(restore_runtime):
    rec = runtime.configure(threads=1)
    assert set(rec) == RECORD_KEYS
    assert rec["torch"] == torch.__version__
    assert rec["python"].count(".") == 2
    if torch.cuda.is_available():
        assert rec["device"].startswith("cuda (")
    else:
        assert rec["device"] == "cpu"


@pytest.mark.parametrize("bad", [0, -1, 1.5, True])
def test_rejects_bad_thread_counts(bad, restore_runtime):
    with pytest.raises(ValueError, match="threads"):
        runtime.configure(threads=bad)


def test_record_reads_without_reconfiguring():
    import torch

    from trabec import runtime

    before = runtime.record()
    torch.use_deterministic_algorithms(True)
    try:
        assert runtime.record()["deterministic"] is True  # left as it is
    finally:
        torch.use_deterministic_algorithms(False)
    assert set(before) == RECORD_KEYS


def test_every_test_process_is_pinned_to_trabec_threads():
    # tests/conftest.py, in the main process and in every xdist worker: N workers use N cores
    from tests.conftest import BLAS_THREAD_ENV_VARS

    threads = os.environ.get("TRABEC_THREADS", "1")
    assert torch.get_num_threads() == int(threads)
    for var in runtime.THREAD_ENV_VARS:
        assert os.environ[var] == threads
    for var in BLAS_THREAD_ENV_VARS:
        assert os.environ[var]  # TRABEC_THREADS unless set explicitly before the run
