"""One runtime setup for timings and tests: thread count, deterministic mode, and a record.

Float32 iteration counts, multigrid bits and every wall time depend on the thread count, so
benchmarks call `configure` once at start-up and store the returned record with each timing:

    from trabec import runtime

    record = runtime.configure(threads=1)  # before any torch work
    history["runtime"] = record

`tests/conftest.py` calls it with threads=1 (override with TRABEC_THREADS=<n>).
"""

from __future__ import annotations

import os
import platform

THREAD_ENV_VARS = ("OMP_NUM_THREADS", "MKL_NUM_THREADS")


def configure(threads: int | None = None, deterministic: bool = False) -> dict:
    """Set torch's intra-op thread count and deterministic mode; return what is in effect.

    threads: positive count, or None to leave the current count. Also exported as
    OMP_NUM_THREADS / MKL_NUM_THREADS, which only reach thread pools that have not started yet:
    this process when torch is not imported before the call, and child processes either way.
    deterministic: passed to `torch.use_deterministic_algorithms`. Turning it on also sets
    CUBLAS_WORKSPACE_CONFIG (unless set), which cuBLAS needs for reproducible results; it only
    takes effect before cuBLAS initialises, so call this before any CUDA work. Deterministic
    mode raises on ops without a deterministic implementation and fills uninitialised memory
    (`torch.empty`), which slows a run: do not compare timings across deterministic modes. The
    default (False) turns off a mode an earlier call enabled.

    Returns {threads, deterministic, torch, python, device}; device is "cpu", or
    "cuda (<name of GPU 0>)" when CUDA is available.
    """
    if threads is not None:
        if isinstance(threads, bool) or not isinstance(threads, int) or threads < 1:
            raise ValueError(f"configure: threads must be a positive int, got {threads!r}")
        for var in THREAD_ENV_VARS:
            os.environ[var] = str(threads)
    if deterministic:
        os.environ.setdefault("CUBLAS_WORKSPACE_CONFIG", ":4096:8")

    import torch  # after the env vars, so a first import starts its pools at that size

    if threads is not None:
        torch.set_num_threads(threads)
    torch.use_deterministic_algorithms(deterministic)
    return record()


def record() -> dict:
    """What `configure` returns, read without changing anything: {threads, deterministic, torch,
    python, device}."""
    import torch

    device = "cpu"
    if torch.cuda.is_available():
        device = f"cuda ({torch.cuda.get_device_name(0)})"
    return {
        "threads": torch.get_num_threads(),
        "deterministic": torch.are_deterministic_algorithms_enabled(),
        "torch": torch.__version__,
        "python": platform.python_version(),
        "device": device,
    }
