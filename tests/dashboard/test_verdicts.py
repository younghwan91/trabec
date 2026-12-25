"""Verdicts: only from q<N>.json files; a question without one is "none"."""

from dashboard.verdicts import collect_verdicts, verdict_from


def test_q4_from_files_newest_first_others_none(roots, guard):
    out = collect_verdicts(roots, guard)
    assert out["errors"] == []
    by = {v["question"]: v for v in out["verdicts"]}
    assert [by[q]["status"] for q in ("Q1", "Q2", "Q3")] == ["none"] * 3
    q4 = by["Q4"]
    assert [r["root"] for r in q4["results"]] == ["wt-b", "wt-a"]  # mtime T0+200 then T0+100
    # wt-b's wall_bracket never finished and has been silent for long: it is no answer, and
    # cantilever's pass does not become the question's
    assert [r["status"] for r in q4["results"]] == ["aborted", "pass"]
    assert [(e["example"], e["status"]) for e in q4["examples"]] == [
        ("cantilever", "pass"),
        ("wall_bracket", "aborted"),
    ]
    assert q4["status"] == "mixed"
    passing = q4["results"][1]
    assert passing["status"] == "pass" and passing["example"] == "cantilever"
    assert passing["sigmas"]["30"] == {"iou": 0.81, "gain": 0.12, "scatter": 0.03, "pass": True}
    assert "J_mean" not in passing["sigmas"]["15"]
    assert passing["path"] == "build/examples/cantilever/q4.json"


def test_file_without_flag_is_unknown():
    assert verdict_from({"sigmas": {}}, "Q4")["status"] == "unknown"
    numbers = {"30": {"iou": 0.95, "gain": 0.01, "scatter": 0.02}}
    assert verdict_from({"q4_pass": False, "sigmas": numbers}, "Q4")["status"] == "fail"
    assert verdict_from({"q1_pass": True, "complete": True}, "Q1")["status"] == "pass"


def _q4(path, doc: dict, mtime: int) -> None:
    import json
    import os

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc))
    os.utime(path, (mtime, mtime))


PLAIN_FAIL = {"options": {"name": "wall_bracket", "h_mm": 5.0, "cut": "plain"},
              "sigmas": {"30": {"iou": 0.95, "gain": 0.01, "scatter": 0.02, "pass": False}},
              "q4_pass": False, "complete": True}  # fmt: skip


def test_a_repaired_cut_never_sets_the_headline(roots, guard):
    """A legacy raw q4.json with `options.cut: "connected"` and no label, and a labelled
    `--cut connect` one, are both newer than the plain fail: they are listed with the badge, and
    the answer stays the newest plain file's."""
    from tests.dashboard.conftest import T0

    a = roots[0].path / "build"
    _q4(a / "wb5/plain/q4.json", PLAIN_FAIL, T0 + 300)
    legacy = {**PLAIN_FAIL, "options": {"name": "wall_bracket", "h_mm": 5.0, "cut": "connected"},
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
    [wall] = [e for e in q4["examples"] if e["example"] == "wall_bracket"]
    assert (wall["status"], wall["record"], wall["records"][0]) == ("fail", 2, 2)
    assert q4["supplementary_results"] == 2
    lab, leg, plain = q4["results"][:3]
    assert leg["supplementary"] is True and leg["badge"] == "보조 결과(연결 보정)"
    assert leg["status"] == "pass" and leg["repaired_designs"] is None  # numbers kept, labelled
    assert lab["supplementary"] is True and lab["repaired_designs"] == 42 and lab["label"]
    assert plain["supplementary"] is False and plain["badge"] is None


def test_only_supplementary_files_leave_the_question_without_a_verdict(tmp_path, guard):
    from dashboard.files import Root

    root = tmp_path / "r"
    doc = {**PLAIN_FAIL, "supplementary": True, "q4_pass": True}
    _q4(root / "build/q4.json", doc, 1)
    q4 = collect_verdicts([Root("r", root.resolve())], guard)["verdicts"][3]
    assert q4["status"] == "none" and q4["examples"] == []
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


# ---- a question judged on several examples ------------------------------------------------------
GOOD = {"iou": 0.5, "gain": 0.2, "scatter": 0.01, "pass": True}
BAD = {"iou": 0.8, "gain": -0.05, "scatter": 0.04, "pass": False}
REFUSED = {"pass": False, "invalid": {"reason": "cut", "designs": 9}}


def _record(name, h, sigma, complete=True, **more) -> dict:
    return {"options": {"name": name, "h_mm": h}, "sigmas": {"15": sigma, "30": sigma},
            "passed_sigmas": ["15", "30"] if sigma is GOOD else [],
            "invalid_sigmas": ["15", "30"] if sigma is REFUSED else [],
            "q4_pass": sigma is GOOD, "complete": complete, **more}  # fmt: skip


def _collect(tmp_path, guard, files: dict[str, tuple[dict, int]]) -> dict:
    from dashboard.files import Root

    root = tmp_path / "r"
    for rel, (doc, mtime) in files.items():
        _q4(root / "build" / rel / "q4.json", doc, mtime)
    return collect_verdicts([Root("r", root.resolve())], guard)["verdicts"][3]


def _batch(tag: str, hour: int) -> str:
    return f"modal/q4-{tag}-20261220T{hour:02d}0000Z/case-00/q4"


ALIKE = {
    _batch("cantilever", 1): (_record("cantilever", 2.5, GOOD), 50),
    _batch("wall5", 2): (_record("wall_bracket", 5.0, REFUSED), 40),
    _batch("wall25", 3): (_record("wall_bracket", 2.5, GOOD), 30),
}


def test_each_example_answers_and_no_rule_joins_unlike_answers(tmp_path, guard):
    q4 = _collect(tmp_path, guard, ALIKE)
    assert q4["status"] == "pass"  # all alike: that word
    [cant, wall] = q4["examples"]
    assert (cant["example"], cant["status"]) == ("cantilever", "pass")
    assert (wall["example"], wall["status"]) == ("wall_bracket", "pass")
    assert q4["results"][wall["record"]]["h_mm"] == 2.5
    # the refused h stays in the example's records, newest first
    assert [q4["results"][i]["status"] for i in wall["records"]] == ["pass", "refused"]
    deck = {_batch("deck", 4): (_record("bridge_deck", 5.0, BAD), 1)}
    q4 = _collect(tmp_path, guard, deck)
    assert q4["status"] == "mixed"
    assert {e["example"]: e["status"] for e in q4["examples"]} == {
        "bridge_deck": "fail", "cantilever": "pass", "wall_bracket": "pass"}  # fmt: skip


def test_the_stamp_of_the_folder_decides_and_a_touched_file_changes_nothing(tmp_path, guard):
    """R7-01: a copied or touched file turned the verdict round."""
    old, new = _batch("old", 5), _batch("new", 6)
    files = {
        old: (_record("cantilever", 2.5, BAD), 900),
        new: (_record("cantilever", 2.5, GOOD), 1),
    }
    q4 = _collect(tmp_path, guard, files)
    assert q4["status"] == "pass"
    [first, second] = q4["results"]
    assert (first["at"], first["at_from"]) == ("2026-12-20T06:00:00+00:00", "stamp")
    assert second["at"] == "2026-12-20T05:00:00+00:00"


def test_a_time_in_the_record_comes_before_the_files(tmp_path, guard):
    said = _record("cantilever", 2.5, GOOD, finished_at="2026-12-20T09:00:00+09:00")
    naive = _record("bridge_deck", 5.0, BAD, finished_at="2026-12-20T09:00:00")
    files = {"local/a": (said, 1), "local/b": (naive, 2)}
    by = {r["example"]: r for r in _collect(tmp_path, guard, files)["results"]}
    assert (by["cantilever"]["at"], by["cantilever"]["at_from"]) == (
        "2026-12-20T00:00:00+00:00", "record")  # fmt: skip
    # a time without a zone is no time; the page says that this one is the file's
    assert (by["bridge_deck"]["at"], by["bridge_deck"]["at_from"]) == (
        "1970-01-01T00:00:02+00:00", "file")  # fmt: skip


def test_nothing_measured_is_neither_a_failure_nor_an_answer(tmp_path, guard):
    q4 = _collect(tmp_path, guard, {_batch("w", 1): (_record("wall_bracket", 5.0, REFUSED), 1)})
    assert q4["results"][0]["status"] == "refused" and q4["status"] == "refused"
    assert q4["examples"][0]["record"] is None
    # one sigma refused, one measured: that is a test
    doc = _record("wall_bracket", 5.0, BAD, invalid_sigmas=["30"])
    doc["sigmas"] = {"15": BAD, "30": REFUSED}
    assert verdict_from(doc, "Q4")["status"] == "fail"
    assert verdict_from({"q4_pass": True, "complete": True}, "Q4")["status"] == "unknown"


def test_an_unfinished_record_is_running_only_while_its_run_goes_on(tmp_path, guard):
    import time

    now = int(time.time())
    half = _record("cantilever", 2.5, GOOD, complete=False)
    assert _collect(tmp_path / "a", guard, {"local/x": (half, now)})["status"] == "running"
    assert _collect(tmp_path / "b", guard, {"local/x": (half, now - 7200)})["status"] == "aborted"
    # the runner has written the case's outcome: over, however young the files are
    case = _batch("c", 1)
    out = tmp_path / "c/r/build" / case
    out.mkdir(parents=True)
    (out.parent.parent / "case-00.json").write_text('{"returncode": null}')
    assert _collect(tmp_path / "c", guard, {case: (half, now)})["status"] == "aborted"
    # an unfinished record never answers for its example, however new
    done = {_batch("d", 1): (_record("cantilever", 2.5, BAD), 1), _batch("e", 2): (half, now)}
    q4 = _collect(tmp_path / "d", guard, done)
    assert q4["status"] == "fail" and [r["status"] for r in q4["results"]] == ["running", "fail"]


def test_a_record_that_cannot_be_read_is_not_no_record(tmp_path, guard):
    """Rule 49: a question whose only file is broken is unknown; another record still answers."""
    from dashboard.files import Root

    for n, text in (("a/q1.json", "{"), ("b/q4.json", "[]")):
        path = tmp_path / "build" / n
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    _q4(tmp_path / "build/c/q4.json",
        {"q4_pass": True, "sigmas": {"30": {"iou": 0.5, "gain": 0.3}}}, 1_766_000_000)  # fmt: skip
    out = collect_verdicts([Root("x", tmp_path)], guard)
    got = {v["question"]: (v["status"], v["unreadable"]) for v in out["verdicts"]}
    assert got == {"Q1": ("unknown", 1), "Q2": ("none", 0), "Q3": ("none", 0), "Q4": ("pass", 1)}
    assert len(out["errors"]) == 2
