"""What a run's folder may show: numbers and an STL only for a converged, accepted design."""

import json

import pytest

from dashboard.studio import results
from dashboard.studio.runner import STATES

CASES = {"down": {"mean": 5.0, "std": 0.5, "weight": 1.0, "scale": 1.0}}
STRESS = {"computed": True, "unit": "MPa"}
FINAL = {"converged": True, "status": "ok", "cases": CASES, "stress": STRESS}


def _folder(tmp_path, state, export=None, final=FINAL, reason=None):
    run = tmp_path / "run"
    run.mkdir()
    (tmp_path / "run.json").write_text(
        json.dumps({"state": state, "reason": reason, "export": export})
    )
    (run / "design.stl").write_text("solid")
    (run / "design_smooth.stl").write_text("solid")
    if final is not None:
        (run / "final.json").write_text(final if isinstance(final, str) else json.dumps(final))
    return tmp_path


def test_a_done_run_shows_its_numbers_and_the_smooth_stl(tmp_path):
    folder = _folder(tmp_path, "done", {"ok": True, "reason": None})
    assert results.read(folder) == {
        "state": "done", "reason": None, "is_result": True, "cases": CASES, "stress": STRESS,
        "stl": "design_smooth.stl", "stl_note": None,
    }  # fmt: skip


@pytest.mark.parametrize("state", [s for s in STATES if s != "done"])
def test_no_other_state_shows_a_number_or_an_stl(tmp_path, state):
    """Even with a good final.json and both STL files in the folder."""
    folder = _folder(tmp_path, state, {"ok": True, "reason": None}, reason="why")
    assert results.read(folder) == {
        "state": state, "reason": "why", "is_result": False, "cases": None, "stress": None,
        "stl": None, "stl_note": None,
    }  # fmt: skip


@pytest.mark.parametrize("export", [{"ok": False, "reason": "not closed"}, None])
def test_without_a_smooth_surface_the_design_itself_is_offered(tmp_path, export):
    read = results.read(_folder(tmp_path, "done", export))
    assert read["is_result"] and read["cases"] == CASES
    assert read["stl"] == "design.stl"
    assert read["stl_note"] == (export["reason"] if export else None)


@pytest.mark.parametrize(
    "final",
    [
        None,
        "{",
        "[]",
        FINAL | {"converged": False},
        FINAL | {"refused": True},
        FINAL | {"cases": 1},
    ],
)
def test_a_done_record_without_an_accepted_design_is_no_result(tmp_path, final):
    read = results.read(_folder(tmp_path, "done", {"ok": True, "reason": None}, final))
    assert not read["is_result"]
    assert read["cases"] is read["stress"] is read["stl"] is read["stl_note"] is None


def test_a_damaged_export_record_offers_the_design_itself(tmp_path):
    assert results.read(_folder(tmp_path, "done", "yes"))["stl"] == "design.stl"


def test_a_folder_without_a_record_is_no_result(tmp_path):
    read = results.read(tmp_path)
    assert read["state"] is None and not read["is_result"]
