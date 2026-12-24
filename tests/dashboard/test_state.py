"""state.json: the committed example validates; a bad item is dropped with a warning, and only an
unreadable document is rejected whole."""

import copy
import json

import pytest

from dashboard.state import LANE_STATUSES, collect_state, load_example, validate


def test_example_is_valid_and_matches_the_brief():
    data, errors, _ = validate(load_example())
    assert errors == []
    assert data["overall"] == {
        "percent": 35,
        "estimate": True,
        "note": "컨트롤러 판단(단계별 진행률의 가중 평균이 아님)",
    }
    assert {p["id"]: p["percent"] for p in data["phases"]} == {
        "P0": 80, "P0.5": 25, "P1": 5, "P2": 35,
    }  # fmt: skip
    assert all(p["estimate"] for p in data["phases"])
    assert [ln["id"] for ln in data["lanes"]] == ["T8", "T10", "T17", "T19", "P0.5", "spec"]
    assert data["decisions_pending"] == []


def test_missing_percent_stays_null_and_is_not_an_estimate():
    doc = load_example()
    doc["overall"] = {}
    doc["phases"][0].pop("percent")
    data, errors, _ = validate(doc)
    assert errors == []
    assert data["overall"] == {"percent": None, "estimate": False}
    assert data["phases"][0]["percent"] is None


def _broken(mutate):
    doc = copy.deepcopy(load_example())
    mutate(doc)
    return validate(doc)


@pytest.mark.parametrize(
    "mutate, needle",
    [
        (lambda d: d.update(schema="v0"), "schema"),
        (lambda d: d.pop("decisions_pending"), "decisions_pending"),
        (lambda d: d.update(lanes={}), "lanes must be a list"),
        (lambda d: d.update(phases=None), "phases must be a list"),
    ],
)
def test_unreadable_documents_are_rejected_whole(mutate, needle):
    data, errors, _ = _broken(mutate)
    assert data is None
    assert any(needle in e for e in errors), errors


@pytest.mark.parametrize(
    "mutate, section, needle",
    [
        (lambda d: d["phases"][0].update(percent=120), "phases", "phases[0].percent"),
        (lambda d: d["phases"][0].update(percent=True), "phases", "phases[0].percent"),
        (lambda d: d["phases"][1].update(id="P0"), "phases", "repeated"),
        (lambda d: d["lanes"][0].update(status="stuck"), "lanes", "lanes[0].status"),
        (lambda d: d["lanes"][0].pop("next"), "lanes", "lanes[0].next"),
        (lambda d: d["lanes"][0].update(updated_at=None), "lanes", "lanes[0].updated_at"),
        (lambda d: d["lanes"][0].update(pr="17"), "lanes", "lanes[0].pr"),
        (
            lambda d: d["lanes"][0].update(updated_at="2026-12-21T01:00:00"),  # naive
            "lanes",
            "lanes[0].updated_at",
        ),
        (
            lambda d: d["lanes"][0].update(updated_at="20261221T010000Z"),  # basic format
            "lanes",
            "lanes[0].updated_at",
        ),
        (lambda d: d["lanes"][0].update(updated_at="2026-12-21"), "lanes", "lanes[0].updated_at"),
    ],
)
def test_a_bad_item_is_dropped_and_the_rest_kept(mutate, section, needle):
    good = len(validate(load_example())[0][section])
    data, errors, warnings = _broken(mutate)
    assert errors == [] and data is not None
    assert len(data[section]) == good - 1
    assert any(needle in w and "dropped" in w for w in warnings), warnings
    assert data["overall"]["percent"] == 35 and data["phases"]  # the rest is still there


def test_bad_overall_and_updated_at_become_null_with_a_warning():
    def mutate(d):
        d["overall"]["percent"] = 140
        d["updated_at"] = "yesterday"

    data, errors, warnings = _broken(mutate)
    assert errors == []
    assert data["overall"] == {"percent": None, "estimate": False}
    assert data["updated_at"] is None
    assert any("overall.percent" in w for w in warnings)
    assert any("updated_at" in w for w in warnings)


def test_live_style_state_with_a_queued_lane(tmp_path, guard):
    """The controller's live file: a queued lane, an unknown status and a decision with a link.
    The queued lane is kept, the unknown one is dropped with a warning, the decision survives."""
    doc = load_example()
    doc["lanes"][1]["status"] = "queued"
    doc["lanes"][2]["status"] = "parked"
    doc["decisions_pending"] = [
        {"id": "d1", "title": "q?", "options": ["A", "B"], "link": "https://example.org/pr/1"}
    ]
    path = tmp_path / "state.json"
    path.write_text(json.dumps(doc))
    out = collect_state(path, guard)
    assert out["ok"] is True and out["errors"] == []
    lanes = {ln["id"]: ln["status"] for ln in out["data"]["lanes"]}
    assert lanes["T10"] == "queued" and "T17" not in lanes
    assert len(out["warnings"]) == 1 and "lanes[2]" in out["warnings"][0]
    assert out["data"]["decisions_pending"][0]["link"] == "https://example.org/pr/1"
    assert out["data"]["overall"]["percent"] == 35


def test_decision_keeps_its_link_and_absent_link_is_null():
    def add(d):
        d["decisions_pending"] += [
            {
                "id": "a",
                "title": "t",
                "options": ["x", "y"],
                "link": "https://github.com/o/r/pull/1",
            },
            {"id": "b", "title": "u"},
        ]

    data, errors, _ = _broken(add)
    assert errors == []
    assert [d["link"] for d in data["decisions_pending"]] == ["https://github.com/o/r/pull/1", None]


def test_a_waiting_question_is_kept_with_what_it_has():
    """A question that is badly written still waits for the owner: a bad field is null and named,
    an unsafe link never leaves the server, and only what is no object at all is dropped."""

    def add(d):
        d["decisions_pending"] += [
            {"id": "a", "title": "", "detail": "why", "options": ["x"]},
            {"id": "b", "title": "t", "link": "javascript:alert(1)", "since": "yesterday"},
            {"title": "no id", "options": "x"},
            {"id": "b", "title": "same id"},
            "just words",
        ]

    data, errors, warnings = _broken(add)
    assert errors == []
    got = data["decisions_pending"]
    assert [(d["id"], d["title"]) for d in got] == [
        ("a", None),
        ("b", "t"),
        ("#3", "no id"),
        ("b #4", "same id"),
    ]
    assert (got[0]["detail"], got[0]["options"]) == ("why", ["x"])
    assert (got[1]["link"], got[1]["since"], got[2]["options"]) == (None, None, [])
    assert ["dropped" in w for w in warnings] == [False] * 4 + [True]
    assert "decisions_pending[0].title" in warnings[0] and "decisions_pending[4]" in warnings[-1]


def test_all_statuses_accepted():
    for status in LANE_STATUSES:
        data, errors, _ = _broken(lambda d, s=status: d["lanes"][0].update(status=s))
        assert errors == [] and data["lanes"][0]["status"] == status


def test_collect_reports_missing_bad_and_good_files(tmp_path, guard):
    missing = collect_state(tmp_path / "state.json", guard)
    assert missing["ok"] is False and missing["data"] is None
    assert "not found" in missing["errors"][0] and missing["missing"] is True

    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    out = collect_state(bad, guard)
    assert out["ok"] is False and "unreadable" in out["errors"][0] and out["missing"] is False

    good = tmp_path / "good.json"
    good.write_text(json.dumps(load_example()))
    out = collect_state(good, guard)
    assert out["ok"] is True and out["errors"] == [] and out["file_mtime"]
    assert out["data"]["lanes"][0]["id"] == "T8"
    good.unlink()  # it was there: a loss, not a first day
    out = collect_state(good, guard)
    assert (out["ok"], out["missing"], out["data"]) == (False, False, None)
