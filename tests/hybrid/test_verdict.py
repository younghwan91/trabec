"""The pre-registered decision table (P0.5 plan, Task 1)."""

import pytest

from trabec.hybrid.verdict import (
    LevelSummary,
    PreviewSummary,
    Thresholds,
    decide,
    level_passes,
    required_cosine,
)


def lv(level, cos, s, q=None):
    return LevelSummary(level, cos, tuple(s), tuple(q if q is not None else [True] * len(s)))


GOOD_PREVIEW = PreviewSummary((0.05,) * 10, (True,) * 10, (0.9,) * 10)
BAD_PREVIEW = PreviewSummary((0.3,) * 10, (True,) * 10, (0.9,) * 10)
TH = Thresholds()


def tier(levels, perfect_s, preview, transfer=None, interval=(0.0, 0.1), rerun=False):
    return decide(levels, lv(0, 1.0, [perfect_s] * 10), preview, TH, transfer_speedup=transfer,
                  op_interval=interval, rerun_allowed=rerun)  # fmt: skip


def test_go_when_the_hybrid_tolerates_cosine_0_9():
    d = tier(
        [lv(0.2, 0.98, [3] * 10), lv(0.5, 0.90, [2.5] * 10), lv(1.0, 0.71, [1.2] * 10)],
        4,
        GOOD_PREVIEW,
        2.4,
    )
    assert d["tier"] == "GO" and d["cos_required"] == pytest.approx(0.90)
    assert d["verified_ok"] and d["preview_ok"] and d["perfect_speedup"] == pytest.approx(4.0)


def test_go_risk_between_0_95_and_0_97_and_on_a_failed_transfer():
    levels = [lv(0.1, 0.995, [2.4] * 10), lv(0.2, 0.96, [2.1] * 10), lv(0.5, 0.9, [1.6] * 10)]
    assert tier(levels, 3, GOOD_PREVIEW)["tier"] == "GO_RISK"
    assert tier([lv(0.5, 0.90, [2.5] * 10)], 3, GOOD_PREVIEW, transfer=1.7)["tier"] == "GO_RISK"


def test_go_needs_a_measured_transfer():
    d = tier([lv(0.5, 0.90, [2.5] * 10)], 3, GOOD_PREVIEW, transfer=None)
    assert d["tier"] == "GO_RISK" and any("transfer" in r for r in d["reasons"])


def test_preview_only_and_stop():
    levels = [lv(0.1, 0.995, [2.1] * 10), lv(0.2, 0.98, [1.9] * 10)]  # passes only above 0.97
    assert tier(levels, 2.2, GOOD_PREVIEW)["tier"] == "GO_PREVIEW_ONLY"
    d = tier(levels, 1.8, BAD_PREVIEW)
    assert d["tier"] == "STOP" and any("perfect" in r for r in d["reasons"])
    assert not d["verified_ok"] and not d["preview_ok"]


def test_no_passing_level_means_no_required_cosine():
    d = tier([lv(0.1, 0.995, [1.5] * 10)], 1.9, GOOD_PREVIEW)
    assert d["cos_required"] is None and d["tier"] == "GO_PREVIEW_ONLY"


def test_verified_pass_with_a_failed_preview_is_go_risk():
    # not a row of the plan's table: the verified speedup holds, the preview claim does not
    d = tier([lv(0.5, 0.90, [2.5] * 10)], 3, BAD_PREVIEW, transfer=2.4)
    assert d["tier"] == "GO_RISK" and any("preview" in r for r in d["reasons"])


def test_failed_runs_count_as_zero_and_quality_share_binds():
    assert not level_passes(lv(0.5, 0.9, [3, 3, 3, 0, 0, 0, 0]), TH)  # median 0
    assert not level_passes(lv(0.5, 0.9, [3] * 10, [True] * 7 + [False] * 3), TH)
    assert level_passes(lv(0.5, 0.9, [3] * 10, [True] * 8 + [False] * 2), TH)


def test_required_cosine_uses_the_monotone_envelope():
    levels = [lv(0.1, 0.99, [3] * 5), lv(0.35, 0.95, [1.5] * 5), lv(0.5, 0.90, [2.2] * 5)]
    assert required_cosine(levels, TH) == pytest.approx(0.99)  # 0.90 passes, 0.95 does not
    assert required_cosine(list(reversed(levels)), TH) == pytest.approx(0.99)  # order-free


def test_wide_interval_triggers_one_rerun_only():
    levels = [lv(0.5, 0.90, [2.0] * 10)]
    assert tier(levels, 3, GOOD_PREVIEW, interval=(1.4, 2.8), rerun=True)["tier"] == "RERUN_ONCE"
    assert tier(levels, 3, GOOD_PREVIEW, interval=(1.4, 2.8), rerun=False)["tier"] != "RERUN_ONCE"


def test_narrow_or_one_sided_interval_does_not_rerun():
    levels = [lv(0.5, 0.90, [2.5] * 10)]
    # contains 2.0 but narrow: half-width 0.2 of midpoint 2.1
    assert tier(levels, 3, GOOD_PREVIEW, 2.4, interval=(1.9, 2.3), rerun=True)["tier"] == "GO"
    # wide but entirely above 2.0
    assert tier(levels, 3, GOOD_PREVIEW, 2.4, interval=(2.1, 4.0), rerun=True)["tier"] == "GO"


def test_empty_summaries_are_refused():
    with pytest.raises(ValueError, match="no variants"):
        level_passes(lv(0.5, 0.9, []), TH)
    with pytest.raises(ValueError, match="same number"):
        level_passes(LevelSummary(0.5, 0.9, (3.0, 3.0), (True,)), TH)
