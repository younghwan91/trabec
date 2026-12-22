"""The worst-case Modal cost of one editor job: a twin of `cloud/modal_p0.py::worst_case_usd`.

The dashboard never imports `cloud/` (it would pull in the runner and Modal), so the formula and
its constants are copied here; tests/dashboard/test_editor_budget.py keeps the two equal. An
editor job is one case on a CPU-only container (`--gpu none --cpu 8`, the runner's default
16 GiB): if it runs into its timeout and returns the full output allowance, it costs

    W(T) = (T + SCALEDOWN_S + BOOT_ALLOWANCE_S) * rate + egress(MAX_OUT_BYTES)
           + IMAGE_BUILD_ALLOWANCE_USD

`timeout_for_cap` turns a job's cap into the longest timeout whose W stays inside it.
"""

from __future__ import annotations

import math

# Copied from cloud/modal_p0.py (rates of `modal billing rates`, 2026-12-20).
CPU_USD_PER_CORE_H = 0.0473
MEMORY_USD_PER_GIB_H = 0.008
EGRESS_USD_PER_GIB = 0.04
MAX_OUT_BYTES = 200 * 10**6
SCALEDOWN_S = 2
BOOT_ALLOWANCE_S = 15.0
IMAGE_BUILD_ALLOWANCE_USD = 0.01
# What the editor asks of the runner.
CORES = 8.0
MEMORY_GIB = 16.0
MAX_TIMEOUT_S = 540
MIN_TIMEOUT_S = 120

RATE_USD_PER_S = (CORES * CPU_USD_PER_CORE_H + MEMORY_GIB * MEMORY_USD_PER_GIB_H) / 3600


def worst_case_usd(timeout_s: float) -> float:
    """W of one case that runs `timeout_s` seconds (the runner's `worst_case_usd(1, T, rate)`)."""
    per_case = (timeout_s + SCALEDOWN_S + BOOT_ALLOWANCE_S) * RATE_USD_PER_S
    egress = MAX_OUT_BYTES / 2**30 * EGRESS_USD_PER_GIB
    return per_case + egress + IMAGE_BUILD_ALLOWANCE_USD


# The least cap that buys MIN_TIMEOUT_S, rounded up to 0.001 USD (0.037).
MIN_CAP_USD = math.ceil(worst_case_usd(MIN_TIMEOUT_S) * 1000) / 1000
TOO_SMALL = f"비용 상한이 너무 작습니다(최소 {MIN_CAP_USD:.3f} USD)"


def timeout_for_cap(max_usd: float) -> int:
    """The largest integer T <= MAX_TIMEOUT_S with W(T) <= `max_usd`.

    ValueError when that T is below MIN_TIMEOUT_S (its message is the editor's 422 text) or when
    `max_usd` is not a finite number > 0.
    """
    if isinstance(max_usd, bool) or not isinstance(max_usd, int | float):
        raise ValueError(f"비용 상한은 숫자여야 합니다: {max_usd!r}")
    if isinstance(max_usd, int) and max_usd > 10**6:  # float() of a huge JSON int overflows
        return MAX_TIMEOUT_S
    cap = float(max_usd)
    if not math.isfinite(cap) or cap <= 0:
        raise ValueError(f"비용 상한은 0보다 큰 유한한 수여야 합니다: {max_usd!r}")
    if worst_case_usd(MAX_TIMEOUT_S) <= cap:
        return MAX_TIMEOUT_S
    t = math.floor((cap - worst_case_usd(0)) / RATE_USD_PER_S)
    t = max(min(t, MAX_TIMEOUT_S), MIN_TIMEOUT_S - 1)
    while t >= MIN_TIMEOUT_S and worst_case_usd(t) > cap:  # rounding of the division
        t -= 1
    while t + 1 <= MAX_TIMEOUT_S and worst_case_usd(t + 1) <= cap:
        t += 1
    if t < MIN_TIMEOUT_S:
        raise ValueError(TOO_SMALL)
    return t
