"""The pre-stated criterion of tools/coarse_start_bench.py."""

import importlib.util
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parents[1] / "tools" / "coarse_start_bench.py"
spec = importlib.util.spec_from_file_location("coarse_start_bench", TOOL)
bench = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bench)


def pairs(works, cold, coarse, converged=True):
    return [
        {"cold": {"work": 10.0, "J": a, "converged": True},
         "coarse": {"work": w, "J": b, "converged": converged}}
        for w, a, b in zip(works, cold, coarse, strict=True)
    ]  # fmt: skip


def test_the_criterion():
    cold = [1.0, 1.1, 1.2]  # stdev 0.1
    good = bench.verdict(pairs([5, 7, 9], cold, [1.1, 1.2, 1.29]))
    assert good["pass"] and good["cost_ratio_median"] == pytest.approx(0.7)
    assert not bench.verdict(pairs([5, 7.1, 9], cold, cold))["cost_ok"]
    assert not bench.verdict(pairs([5, 5, 5], cold, [1.2, 1.2, 1.3]))["quality_ok"]


def test_a_failed_coarse_run_is_never_dropped_silently():
    p = pairs([5] * 4, [1.0, 1.1, 1.2, 1.3], [1.0, 1.1, 1.2, None])
    v = bench.verdict(p)
    assert v["cost_ok"] and v["quality_ok"] and not v["valid_ok"] and not v["pass"]
    assert not bench.verdict(pairs([5] * 3, [1.0] * 3, [1.0] * 3, converged=False))["pass"]
