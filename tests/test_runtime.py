import os

import pytest
import torch

from trabec import runtime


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
    yield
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
    assert set(rec) == {"threads", "deterministic", "torch", "python", "device"}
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
    assert set(before) == {"threads", "deterministic", "torch", "python", "device"}


def test_every_test_process_is_pinned_to_trabec_threads():
    # tests/conftest.py, in the main process and in every xdist worker: N workers use N cores
    from tests.conftest import BLAS_THREAD_ENV_VARS

    threads = os.environ.get("TRABEC_THREADS", "1")
    assert torch.get_num_threads() == int(threads)
    for var in runtime.THREAD_ENV_VARS:
        assert os.environ[var] == threads
    for var in BLAS_THREAD_ENV_VARS:
        assert os.environ[var]  # TRABEC_THREADS unless set explicitly before the run
