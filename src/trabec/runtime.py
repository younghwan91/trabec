"""One runtime setup for timings and tests: thread count, deterministic mode, and a record.

Float32 iteration counts, multigrid bits and every wall time depend on the thread count, so
benchmarks call `configure` once at start-up and store the returned record with each timing:

    from trabec import runtime

    record = runtime.configure(threads=1)  # before any timed work; import order does not matter
    history["runtime"] = record

`tests/conftest.py` calls it with threads=1 (override with TRABEC_THREADS=<n>).
"""

from __future__ import annotations

import os
import platform
import re
from pathlib import Path

# OpenBLAS (numpy, scipy) prefers its own variable over OMP_NUM_THREADS
THREAD_ENV_VARS = ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS")


def configure(threads: int | None = None, deterministic: bool = False) -> dict:
    """Set the size of every compute thread pool and deterministic mode; return what is in effect.

    threads: positive count, or None to leave the current counts. It reaches torch's intra-op and
    MKL pools and the OpenBLAS pools of numpy and scipy, whichever was imported first: those take
    their size from the environment when they load, so ones already loaded are resized in place.
    It is also exported as `THREAD_ENV_VARS`, for libraries loaded later and child processes. A
    spawned worker still calls `configure` itself: the parent may not have.
    deterministic: passed to `torch.use_deterministic_algorithms`. Turning it on also sets
    CUBLAS_WORKSPACE_CONFIG (unless set), which cuBLAS needs for reproducible results; it only
    takes effect before cuBLAS initialises, so call this before any CUDA work. Deterministic
    mode raises on ops without a deterministic implementation and fills uninitialised memory
    (`torch.empty`), which slows a run: do not compare timings across deterministic modes. The
    default (False) turns off a mode an earlier call enabled.

    Returns `record()`.
    """
    if threads is not None:
        if isinstance(threads, bool) or not isinstance(threads, int) or threads < 1:
            raise ValueError(f"configure: threads must be a positive int, got {threads!r}")
        for var in THREAD_ENV_VARS:
            os.environ[var] = str(threads)
    if deterministic:
        os.environ.setdefault("CUBLAS_WORKSPACE_CONFIG", ":4096:8")

    import torch  # after the env vars, so a first import starts its pools at that size
    from threadpoolctl import threadpool_limits

    if threads is not None:
        _load_blas()
        threadpool_limits(limits=threads)  # stays in force: nothing restores the old sizes
        torch.set_num_threads(threads)
    torch.use_deterministic_algorithms(deterministic)
    return record()


def _load_blas() -> None:
    """Load the BLAS of numpy and of scipy (each wheel brings its own), so that a limit and a
    record cover both even if the caller has not used them yet."""
    import numpy  # noqa: F401
    import scipy.linalg  # noqa: F401


def _pools() -> dict[str, int]:
    """Threads each loaded compute pool may use now, asked of the libraries themselves: "torch",
    "torch mkl" (when torch is built with MKL) and "<package> <library>" for the rest, e.g.
    "numpy openblas". Two pools of one name keep the larger count."""
    import torch
    from threadpoolctl import threadpool_info

    pools = {"torch": torch.get_num_threads()}
    # torch links MKL statically, where threadpoolctl cannot see it
    mkl = re.search(r"mkl_get_max_threads\(\) : (\d+)", torch.__config__.parallel_info())
    if mkl:
        pools["torch mkl"] = int(mkl[1])
    for lib in threadpool_info():
        folders = Path(lib["filepath"]).parts
        package = "system"  # else <site-packages>/<package>/... or <package>.libs/...
        if "site-packages" in folders:
            package = folders[folders.index("site-packages") + 1].removesuffix(".libs")
        api = lib["internal_api"]
        name = f"{package} {lib['prefix'] if api == 'openmp' else api}"
        pools[name] = max(pools.get(name, 0), lib["num_threads"])
    return pools


def record() -> dict:
    """What `configure` returns, read without changing anything: {threads, pools, deterministic,
    torch, python, device}.

    threads is torch's intra-op count. pools is the count of every loaded compute pool (`_pools`);
    a record without it predates the BLAS limit, and numpy's and scipy's pools may have been
    larger than its threads. device is "cpu", or "cuda (<name of GPU 0>)" when CUDA is available.
    """
    import torch

    _load_blas()
    device = "cpu"
    if torch.cuda.is_available():
        device = f"cuda ({torch.cuda.get_device_name(0)})"
    return {
        "threads": torch.get_num_threads(),
        "pools": _pools(),
        "deterministic": torch.are_deterministic_algorithms_enabled(),
        "torch": torch.__version__,
        "python": platform.python_version(),
        "device": device,
    }
