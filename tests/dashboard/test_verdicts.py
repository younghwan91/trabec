"""Verdicts: only from q<N>.json files; a question without one is "none"."""

from dashboard.verdicts import collect_verdicts, verdict_from


def test_q4_from_files_newest_first_others_none(roots, guard):
    out = collect_verdicts(roots, guard)
    assert out["errors"] == []
    by = {v["question"]: v for v in out["verdicts"]}
    assert [by[q]["status"] for q in ("Q1", "Q2", "Q3")] == ["none"] * 3
    q4 = by["Q4"]
    assert [r["root"] for r in q4["results"]] == ["wt-b", "wt-a"]  # mtime T0+200 then T0+100
    assert q4["status"] == "incomplete"
    passing = q4["results"][1]
    assert passing["status"] == "pass" and passing["example"] == "cantilever"
    assert passing["sigmas"]["30"] == {"iou": 0.81, "gain": 0.12, "scatter": 0.03, "pass": True}
    assert "J_mean" not in passing["sigmas"]["15"]
    assert passing["path"] == "build/examples/cantilever/q4.json"


def test_file_without_flag_is_unknown():
    assert verdict_from({"sigmas": {}}, "Q4")["status"] == "unknown"
    assert verdict_from({"q4_pass": False}, "Q4")["status"] == "fail"
    assert verdict_from({"q1_pass": True, "complete": True}, "Q1")["status"] == "pass"


def _q4(path, doc: dict, mtime: int) -> None:
    import json
    import os

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc))
    os.utime(path, (mtime, mtime))


PLAIN_FAIL = {"options": {"name": "wall_bracket", "h_mm": 5.0, "cut": "plain"},
              "q4_pass": False, "complete": True}  # fmt: skip


def test_a_repaired_cut_never_sets_the_headline(roots, guard):
    """A legacy raw q4.json with `options.cut: "connected"` and no label, and a labelled
    `--cut connect` one, are both newer than the plain fail: they are listed with the badge, and
    the headline stays the newest plain file's."""
    from tests.dashboard.conftest import T0

    a = roots[0].path / "build"
    _q4(a / "wb5/plain/q4.json", PLAIN_FAIL, T0 + 300)
    legacy = {"options": {"name": "wall_bracket", "h_mm": 5.0, "cut": "connected"},
              "q4_pass": True, "complete": True}  # fmt: skip
    _q4(a / "wb5/legacy/q4.json", legacy, T0 + 400)
    labelled = {**legacy, "options": {**legacy["options"], "cut": "connect"},
                "supplementary": True, "repaired_designs": 42,
                "status": "보조 결과(연결 보정): 42 of 42 designs"}  # fmt: skip
    _q4(a / "wb5/labelled/q4.json", labelled, T0 + 500)
    q4 = {v["question"]: v for v in collect_verdicts(roots, guard)["verdicts"]}["Q4"]
    paths = [r["path"] for r in q4["results"]]
    assert paths[:3] == ["build/wb5/labelled/q4.json", "build/wb5/legacy/q4.json",
                         "build/wb5/plain/q4.json"]  # fmt: skip
    assert q4["status"] == "fail" and q4["headline"] == 2 and q4["supplementary_results"] == 2
    lab, leg, plain = q4["results"][:3]
    assert leg["supplementary"] is True and leg["badge"] == "보조 결과(연결 보정)"
    assert leg["status"] == "pass" and leg["repaired_designs"] is None  # numbers kept, labelled
    assert lab["supplementary"] is True and lab["repaired_designs"] == 42 and lab["label"]
    assert plain["supplementary"] is False and plain["badge"] is None


def test_only_supplementary_files_leave_the_question_without_a_verdict(tmp_path, guard):
    from dashboard.files import Root

    root = tmp_path / "r"
    _q4(root / "build/q4.json", {"supplementary": True, "q4_pass": True, "complete": True}, 1)
    q4 = collect_verdicts([Root("r", root.resolve())], guard)["verdicts"][3]
    assert q4["status"] == "none" and q4["headline"] is None
    assert q4["results"][0]["status"] == "pass" and q4["results"][0]["supplementary"] is True


def test_is_supplementary_rule():
    from dashboard.verdicts import is_supplementary

    assert not is_supplementary({}) and not is_supplementary({"options": {"cut": "plain"}})
    assert not is_supplementary({"cut": {"cut": "plain"}}) and not is_supplementary(None)
    assert is_supplementary({"supplementary": True})
    assert is_supplementary({"options": {"cut": "connected"}})  # legacy, no label
    assert is_supplementary({"options": {"cut": "connect"}})
    assert is_supplementary({"cut": {"cut": "connect", "refused": None}})
    assert not is_supplementary({"supplementary": False, "options": {"cut": "plain"}})
