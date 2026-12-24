"""The media library's one labelling rule (`dashboard.media.run_label`): what a CLI run folder's
records (history.json, runtime.json, final.json, check.json, reference.json, comparison.json, as
`trabec p0 run` writes them) say about its pictures. "fem" (FEM 확인) only for a converged run
whose 0/1 design was evaluated, connected, passed its check, and, from a reference, kept equal
mass with a reference that was not refused; every other state has its own honest label."""

import json
import os
import re
import shutil
import time
from pathlib import Path

import pytest

from dashboard import media, verdicts
from dashboard.files import Guard, Root
from dashboard.media import collect_media, run_label
from dashboard.runs import collect_runs
from tests.dashboard.page_src import page_js

ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / "docs" / "results" / "p0"
MEDIA_JS = ROOT / "dashboard" / "web" / "media.js"

CONNECTED = {"components": 1, "connected": True, "reason": ""}
FINAL = {"cases": {"hover": {"mean": 1.0, "std": 0.0}},
         "overall": {"mean": 2.0, "std": 0.5, "J": 2.5}, "connectivity": CONNECTED}  # fmt: skip
CHECK = {"ok": True, "components": 1, "connectivity": CONNECTED}
COMPARISON = {"overall": {"gain": 0.5}, "equal_mass": True, "mass_mismatch": 0.0}
REFUSED = {"refused": True, "by": "evaluate_binary", "design": "design",
           "reason": "evaluate_binary: design is not connected: loads and supports lie in 2 "
                     "different components"}  # fmt: skip
REF_REFUSED = {**REFUSED, "design": "reference"}
MASS_REFUSED = {"refused": True, "by": "equal_mass", "mass_mismatch": 0.03,
                "reason": "delivered mass differs by 3.00% > 1% (e.g. floating material removed "
                          "after the cut); no gain is reported"}  # fmt: skip
CONVERGED = "120 steps, converged (objective rule)"
UNCONVERGED = "164 steps, not converged (stopped by max_seconds) - not a result"


FEM_EVIDENCE = {"J": 1.0, "std": 0.1, "evaluator": "fem"}


def with_options(doc: dict, **options) -> dict:
    return {**doc, "options": {**doc.get("options", {}), **options}}


def history(converged=True, stopped_by="rule"):
    result = {"iterations": 120, "converged": converged, "stopped_by": stopped_by,
              "converged_by": "objective" if converged else None}  # fmt: skip
    return {"command": "run", "options": {"name": "cantilever"}, "result": result, "rows": []}


def runtime(status=CONVERGED):
    return {"options": {"name": "cantilever"}, "iterations": 120, "status": status}


def done(**over):
    """The records of a finished `trabec p0 run` (no reference) that converged; `over` replaces or
    (with None) removes records."""
    recs = {"history.json": history(), "final.json": FINAL, "check.json": CHECK,
            "runtime.json": runtime()}  # fmt: skip
    recs.update(over)
    return {k: v for k, v in recs.items() if v is not None}


def from_reference(**over):
    """A finished `trabec p0 run --init reference` that converged at equal mass."""
    return done(**{"reference.json": FINAL, "comparison.json": COMPARISON, **over})


PICTURES = ("design.png", "comparison.png", "reference.png", "loss_history.png")

# (records, label of design.png, label of every other picture of the run, source of the label)
STATES = {
    "converged": (done(), "fem", "unknown", "final.json"),
    "converged from a reference": (from_reference(), "fem", "unknown", "final.json"),
    "converged, history_slim.json": (
        done(**{"history.json": None, "history_slim.json": history()}), "fem", "unknown",
        "final.json"),
    "running (checkpoint)": (
        {"history.json": history(converged=False, stopped_by="running")}, "running", "running",
        "history.json"),
    "running (optimised, not yet evaluated)": (
        {"history.json": history()}, "running", "running", "history.json"),
    "unconverged (max_iter)": (
        done(**{"history.json": history(False, "max_iter"),
                "runtime.json": runtime("300 steps, not converged (stopped by max_iter) - not a "
                                        "result")}),
        "unconverged", "unconverged", "history.json"),
    "unconverged (max_seconds), from a reference": (
        from_reference(**{"history.json": history(False, "max_seconds"),
                          "runtime.json": runtime(UNCONVERGED)}),
        "unconverged", "unconverged", "history.json"),
    "unconverged, said only by runtime.json": (
        done(**{"history.json": None, "runtime.json": runtime(UNCONVERGED)}),
        "unconverged", "unconverged", "runtime.json"),
    "unconverged, said only by an old history (no status)": (
        done(**{"history.json": history(False, "max_seconds"), "runtime.json": {"iterations": 9}}),
        "unconverged", "unconverged", "history.json"),
    "0/1 cut refused": (
        done(**{"final.json": REFUSED, "check.json": {"ok": False, "refused": REFUSED},
                "runtime.json": runtime(CONVERGED + "; 0/1 cut refused (lie in 2 different "
                                        "components) - not a result")}),
        "refused", "refused", "final.json"),
    "0/1 cut refused and unconverged: the refusal first": (
        done(**{"history.json": history(False, "max_iter"), "final.json": REFUSED}),
        "refused", "refused", "final.json"),
    "0/1 cut refused, said only by the status": (
        done(**{"final.json": None, "check.json": None,
                "runtime.json": runtime(CONVERGED + "; 0/1 cut refused (it floats) - not a "
                                        "result")}),
        "refused", "refused", "runtime.json"),
    "the run ended, its final.json is gone": (
        done(**{"final.json": None}), "unknown", "unknown", None),
    "0/1 check failed": (
        done(**{"check.json": {**CHECK, "ok": False}}), "check_failed", "check_failed",
        "check.json"),
    "0/1 design not connected": (
        done(**{"check.json": {**CHECK, "connectivity": {"connected": False}}}),
        "check_failed", "check_failed", "check.json"),
    "reference refused": (
        from_reference(**{"reference.json": REF_REFUSED, "comparison.json": None}),
        "reference_refused", "reference_refused", "reference.json"),
    "equal-mass comparison refused": (
        from_reference(**{"comparison.json": MASS_REFUSED,
                          "runtime.json": runtime(CONVERGED + "; equal-mass comparison refused "
                                                  "(no gain is reported) - not a result")}),
        "mass_refused", "mass_refused", "comparison.json"),
    "comparison says not equal mass": (
        from_reference(**{"comparison.json": {**COMPARISON, "equal_mass": False}}),
        "mass_refused", "mass_refused", "comparison.json"),
    "status says not a result, for a reason this rule does not know": (
        done(**{"runtime.json": runtime(CONVERGED + "; something new - not a result")}),
        "not_a_result", "not_a_result", "runtime.json"),
    "no record of convergence": (done(**{"history.json": None, "runtime.json": None}),
                                 "unknown", "unknown", None),
    "reference evaluated but no comparison": (from_reference(**{"comparison.json": None}),
                                              "unknown", "unknown", None),
    "no check.json": (done(**{"check.json": None}), "unknown", "unknown", None),
    "final.json without connectivity": (
        done(**{"final.json": {k: v for k, v in FINAL.items() if k != "connectivity"}}),
        "unknown", "unknown", None),
    "synthetic wins": (done(**{"run.json": {"synthetic": True}}), "synthetic", "synthetic",
                       "run.json"),
    "another producer: verified, but its record says unconverged": (
        {"result.json": {"verified": True, "converged": False,
                         "evidence": {"J": 1.0, "std": 0.1, "evaluator": "fem"}}},
        "unconverged", "unconverged", "result.json"),
    "a profile of an unconverged run says nothing about the design": (
        done(**{"profile.json": {"result": {"converged": False}}}), "fem", "unknown",
        "final.json"),
    # review I3: a reference run is known by its options; its missing files fail closed
    "from a reference, reference.json and comparison.json both missing": (
        done(**{"history.json": with_options(history(), init="reference"),
                "runtime.json": with_options(runtime(), init="reference")}),
        "unknown", "unknown", None),
    "from a reference, only comparison.json": (
        from_reference(**{"reference.json": None}), "unknown", "unknown", None),
    "from an x.pt, no reference files": (
        done(**{"history.json": with_options(history(), init="build/x.pt")}), "fem", "unknown",
        "final.json"),
    # review I1: another producer needs a positive record that its run converged
    "another producer: verified with FEM evidence, no convergence record": (
        {"result.json": {"verified": True, "evidence": FEM_EVIDENCE}}, "unknown", "unknown", None),
    "another producer: verified, FEM evidence and converged": (
        {"result.json": {"verified": True, "evidence": FEM_EVIDENCE,
                         "history": [{"converged": True}]}}, "fem", "unknown", "result.json"),
    "another producer: converged, but loads and supports not connected": (
        {"result.json": {"verified": True, "evidence": FEM_EVIDENCE, "converged": True,
                         "connectivity": {"loads_and_supports_connected": False}}},
        "check_failed", "check_failed", "result.json"),
    # grey-cell review: a repaired cut is never the optimiser's result
    "supplementary (--cut connect)": (
        done(**{"final.json": {**FINAL, "supplementary": True, "repaired_designs": 1},
                "check.json": {**CHECK, "cut": {"cut": "connect", "added_cells": 3}},
                "runtime.json": runtime(CONVERGED + " - 보조 결과(연결 보정): 0/1 cut joined")}),
        "supplementary", "supplementary", "final.json"),
    "supplementary, legacy options.cut connected with no label": (
        done(**{"history.json": with_options(history(), cut="connected")}),
        "supplementary", "supplementary", "history.json"),
    "supplementary, only a cut record in check.json": (
        done(**{"check.json": {**CHECK, "cut": {"cut": "connect", "refused": None}}}),
        "supplementary", "supplementary", "check.json"),
    "plain cut": (
        done(**{"history.json": with_options(history(), cut="plain"),
                "check.json": {**CHECK, "cut": {"cut": "plain"}}}),
        "fem", "unknown", "final.json"),
    "supplementary and unconverged": (
        done(**{"history.json": with_options(history(False, "max_iter"), cut="connect"),
                "final.json": {**FINAL, "supplementary": True}}),
        "unconverged", "unconverged", "history.json"),
}  # fmt: skip


@pytest.fixture
def lib(tmp_path):
    a = tmp_path / "wt-a"
    (a / "problems").mkdir(parents=True)
    (a / "problems/cantilever.yaml").write_text("problem: cantilever\n")
    guard = Guard(config_path=tmp_path / "home" / "d.toml", home=tmp_path / "home")
    return a, [Root("wt-a", a.resolve())], guard


def lay_out(run: Path, records: dict, pictures=PICTURES) -> None:
    run.mkdir(parents=True, exist_ok=True)
    for name, doc in records.items():
        (run / name).write_text(json.dumps(doc))
    for name in pictures:
        (run / name).write_bytes(f"{run}/{name}".encode())


def labels(body) -> dict:
    return {i["path"]: i for p in body["projects"] for r in p["runs"] for i in r["items"]}


@pytest.mark.parametrize("state", list(STATES))
def test_every_run_state_gets_its_label(lib, state):
    a, roots, guard = lib
    records, design, others, source = STATES[state]
    run = a / "build/runs/cantilever_run"
    lay_out(run, records)
    got = labels(collect_media(roots, guard))
    base = "build/runs/cantilever_run/"
    assert got[base + "design.png"]["verification"] == design
    assert got[base + "design.png"]["verification_from"] == source
    for name in PICTURES[1:]:
        assert got[base + name]["verification"] == others, name
    card = next(r for p in collect_media(roots, guard)["projects"] for r in p["runs"])
    assert card["verification"] == (others if design == "fem" else design)


@pytest.mark.parametrize("state", list(STATES))
def test_the_rule_is_one_function(state):
    """collect_media's verdict for the design is run_label's for the folder's records."""
    records, design, _, source = STATES[state]
    got = run_label(records)
    assert (got or ("unknown", None)) == (design, source)


def test_only_fem_is_fem_and_every_not_a_result_state_ranks_below_unknown():
    not_results = set(media.NOT_A_RESULT)
    assert not_results == {"aborted", "running", "unconverged", "refused", "check_failed",
                           "reference_refused", "mass_refused", "not_a_result"}  # fmt: skip
    for s in not_results | {"supplementary"}:
        assert media.RANK[s] < media.RANK["unknown"] < media.RANK["fem"]


def test_a_still_of_an_unconverged_run_is_marked_too(lib):
    a, roots, guard = lib
    run = a / "build/runs/cantilever_run"
    lay_out(run, done(**{"history.json": history(False, "max_iter")}), pictures=("design.png",))
    (run / "stills").mkdir()
    (run / "stills/still_1.png").write_bytes(b"s")
    got = labels(collect_media(roots, guard))
    assert got["build/runs/cantilever_run/stills/still_1.png"]["verification"] == "unconverged"


# ---- the committed results ------------------------------------------------------------------
def _record_folders():
    out = {}
    for d in sorted({p.parent for p in RESULTS.rglob("*.json")}):
        docs = {}
        for p in d.glob("*.json"):
            if p.name in media.RECORDS or p.name.startswith("case-"):
                docs[p.name] = json.loads(p.read_text())
        if docs:
            out[d.relative_to(RESULTS).as_posix()] = docs
    return out


def test_committed_results_keep_their_labels():
    """docs/results/p0: the converged drone v3 run stays FEM 확인; the superseded drone runs (cut
    at max_seconds, 0/1 refused) are 0/1 거부 — 결과 아님, the refusal first, never FEM 확인."""
    got = {d: run_label(docs) for d, docs in _record_folders().items()}
    assert got["drone_h3_v3"] == ("fem", "final.json")
    superseded = {d: v for d, v in got.items() if d.startswith("superseded")}
    assert superseded == {
        "superseded/drone_h3": ("refused", "final.json"),
        "superseded/problem_v2/drone_h3": ("refused", "final.json"),
    }


def test_committed_results_through_the_media_library(lib):
    a, roots, guard = lib
    (a / "problems/drone_frame.yaml").write_text("problem: drone_frame\n")
    shutil.copytree(RESULTS, a / "build/results/p0")
    got = labels(collect_media(roots, guard))
    base = "build/results/p0/"
    assert got[base + "drone_h3_v3/design.png"]["verification"] == "fem"
    assert got[base + "drone_h3_v3/comparison.png"]["verification"] == "unknown"
    superseded = {p: i["verification"] for p, i in got.items() if "/superseded/" in p}
    assert superseded and "fem" not in superseded.values()
    assert sum(i["verification"] == "fem" for i in got.values()) == 1


# ---- the page shows every state ---------------------------------------------------------------
def _js_object(name: str) -> str:
    m = re.search(rf"const {name} = \{{(.*?)\}};", MEDIA_JS.read_text(), re.S)
    assert m, name
    return m.group(1)


def test_the_page_labels_and_ranks_every_state():
    js_ver = dict(re.findall(r"(\w+): \"([^\"]+)\"", _js_object("VER")))
    js_rank = {k: int(v) for k, v in re.findall(r"(\w+): (\d+)", _js_object("RANK"))}
    js_tip = set(re.findall(r"^\s*(\w+): \"", _js_object("VER_TIP"), re.M))
    assert set(js_rank) == set(media.RANK)
    # "given": a reference shape, which is no outcome of a run (the item's `given`)
    assert set(js_ver) == js_tip == {*media.RANK, "given"} and js_ver["given"] == "참조"
    assert js_rank == media.RANK
    assert js_ver["fem"] == "FEM 확인" and js_ver["running"] == "진행 중 — 결과 아님"
    assert js_ver["unconverged"] == "미수렴 — 결과 아님"
    assert js_ver["reference_refused"] == "참조 거부 — 결과 아님"
    assert js_ver["aborted"] == "중단됨 — 결과 아님"
    assert js_ver["supplementary"] == verdicts.SUPPLEMENTARY == "보조 결과(연결 보정)"
    for s in media.NOT_A_RESULT:
        assert s == "running" or js_ver[s].endswith("결과 아님"), s


# ---- a repaired cut: one rule (dashboard/verdicts.py) for the gallery, run list and 3D viewer ---
def test_is_supplementary_rule():
    from dashboard.verdicts import is_supplementary

    assert media.is_supplementary is is_supplementary  # the gallery keeps no copy of its own
    assert not is_supplementary({}) and not is_supplementary({"options": {"cut": "plain"}})
    assert not is_supplementary({"cut": {"cut": "plain"}}) and not is_supplementary(None)
    assert is_supplementary({"supplementary": True})
    assert is_supplementary({"options": {"cut": "connected"}})  # legacy, no label
    assert is_supplementary({"options": {"cut": "connect"}})
    assert is_supplementary({"cut": {"cut": "connect", "refused": None}})
    assert not is_supplementary({"supplementary": False, "options": {"cut": "plain"}})
    assert is_supplementary({"result": {"supplementary": True}})  # nested result / options
    assert is_supplementary({"options": {"supplementary": True}})
    assert is_supplementary({"args": ["p0", "run", "x.yaml", "--cut", "connect"]})
    assert is_supplementary({"args": ["p0", "run", "x.yaml", "--cut=connect"]})
    assert not is_supplementary({"args": ["p0", "run", "x.yaml", "--cut", "plain"]})


def _with_history(**over) -> dict:
    return done(**{"history.json": {**history(), **over}})


@pytest.mark.parametrize(
    "records, sup",
    [
        (done(), False),
        (_with_history(result={**history()["result"], "supplementary": True}), True),
        (_with_history(options={"name": "cantilever", "cut": "connect"}), True),
        (_with_history(args=["p0", "run", "x.yaml", "--cut", "connect"]), True),
        (_with_history(args=["p0", "run", "x.yaml", "--cut", "plain"]), False),
    ],
)  # fmt: skip
def test_a_folder_reads_the_same_in_gallery_run_list_and_viewer(lib, records, sup):
    """One rule (`verdicts.is_supplementary`) for every surface: the gallery's badge on the
    design picture, the run list's row and the 3D viewer, which badges that same row."""
    a, roots, guard = lib
    run = a / "build/runs/cantilever_run"
    lay_out(run, records, pictures=("design.png",))
    (run / "design.stl").write_bytes(b"solid t\nendsolid t\n")
    gallery = labels(collect_media(roots, guard))["build/runs/cantilever_run/design.png"]
    assert gallery["verification"] == ("supplementary" if sup else "fem")
    rows = {r["id"]: r for r in collect_runs(roots, guard)["runs"]}
    row = rows["wt-a/build/runs/cantilever_run/history.json"]
    assert row["supplementary"] is (True if sup else None)  # the run list's badge
    assert row["design"]["path"] == "build/runs/cantilever_run/design.stl"  # the viewer opens it
    open3d = page_js().split("async function open3d", 1)[1].split("\n}\n", 1)[0]
    marks = page_js().split("function v3dMarks", 1)[1].split("\n}\n", 1)[0]
    assert "v3dMarks(r)" in open3d and "flagBadges(r)" in marks  # ... and the same badges
    flag = page_js().split("function flagBadges", 1)[1].split("\n}\n", 1)[0]
    assert "r.supplementary ?" in flag


def test_a_runs_green_comes_from_its_own_folder_never_a_copy(lib):
    """Two folders hold byte-identical design files (the gallery lists them as one item, labelled
    from the oldest file's folder); one has the FEM records, the other converged without any FEM
    evaluation. Each run row's `verification` is its own folder's `run_label`: only the first is
    "fem". A design.stl linked to the checked folder's file keeps its own folder's path and
    label."""
    a, roots, guard = lib
    checked, rerun, linked = (a / f"build/runs/{n}" for n in ("checked", "rerun", "linked"))
    lay_out(checked, done(), pictures=())
    for run in (rerun, linked):
        lay_out(run, {"history.json": history(), "runtime.json": runtime()}, pictures=())
    for run in (checked, rerun):
        (run / "design.stl").write_bytes(b"solid t\nendsolid t\n")
        (run / "design.png").write_bytes(b"the same picture")
    os.utime(checked / "design.png", (1_700_000_000, 1_700_000_000))  # the oldest: labelled
    (linked / "design.stl").symlink_to(checked / "design.stl")
    pics = [i for i in labels(collect_media(roots, guard)).values() if i["path"].endswith(".png")]
    assert len(pics) == 1 and pics[0]["verification"] == "fem" and pics[0]["places"] == 2
    rows = {r["id"]: r for r in collect_runs(roots, guard)["runs"]}
    row = {n: rows[f"wt-a/build/runs/{n}/history.json"] for n in ("checked", "rerun", "linked")}
    assert row["checked"]["verification"] == "fem"
    own = media.folder_label(roots[0], guard, "build/runs/rerun")[0]
    assert row["rerun"]["verification"] == own != "fem" and row["rerun"]["linked"] is None
    # a linked design is not the shape its folder's records checked: unknown, flagged
    assert row["linked"]["verification"] == "unknown" and row["linked"]["linked"] is True
    assert row["linked"]["design"]["path"] == "build/runs/linked/design.stl"
    app = page_js()
    assert "femFolders" not in app and "copies" not in app.split("function runStates", 1)[1][:900]


def _modal_case(root: Path, batch: str, outputs=("run/history.json", "run/design.stl")) -> Path:
    """A Modal batch with one case JSON that names `outputs`; returns its case-00/ folder."""
    d = root / "build/modal" / batch
    d.mkdir(parents=True)
    (d / "summary.json").write_text(json.dumps({"cases": 1, "returncodes": [0]}))
    case = {
        "args": ["-m", "trabec.cli", "p0", "run", "problems/cantilever.yaml"],
        "returncode": 0,
        "json": {"converged": True, "stopped_by": "rule"},
        "outputs": dict.fromkeys(outputs, 1),
    }
    (d / "case-00.json").write_text(json.dumps(case))
    return d / "case-00"


def _checked(a: Path) -> Path:
    """A Modal case whose run folder holds a converged run's FEM records: its row reads "fem"."""
    run = _modal_case(a, "checked-20261222T000000Z") / "run"
    lay_out(run, done(), pictures=())
    (run / "design.stl").write_bytes(b"solid t\nendsolid t\n")
    return run


def _row(roots, guard, batch: str) -> dict:
    return next(r for r in collect_runs(roots, guard)["runs"] if r["out_dir"] == batch)


def test_an_output_key_never_reaches_another_batch(lib):
    """No link at all: a case JSON whose output keys climb (`../../<other batch>/...`) into a
    checked case under the same root names no outputs of its own: no history, no design, no
    "fem"; the keys are named in `warnings`."""
    a, roots, guard = lib
    _checked(a)
    up = "../../checked-20261222T000000Z/case-00/run/"
    _modal_case(a, "p4-20261222T030000Z", outputs=(up + "history.json", up + "design.stl"))
    out = collect_runs(roots, guard)
    row = next(r for r in out["runs"] if r["out_dir"] == "p4-20261222T030000Z")
    assert row["verification"] != "fem" and row["history"] is None and row["design"] is None
    assert any("p4-20261222T030000Z" in w and "../../" in w for w in out["warnings"])


def test_a_linked_history_lends_no_curve_or_badges(lib):
    """Case B: a history.json linked to a checked case is not read for the curve or the flags
    either, as it is not read for the label."""
    a, roots, guard = lib
    checked = _checked(a)
    hist = {**history(), "rows": [{"iteration": i, "J": 2.0 - i / 10} for i in range(5)],
            "result": {**history()["result"], "supplementary": True}}  # fmt: skip
    (checked / "history.json").write_text(json.dumps(hist))
    row = _row(roots, guard, _link_history(a, checked))
    assert row["curve"] == [] and row["supplementary"] is None and row["iterations"] is None


def _link_design_file(a: Path, run: Path) -> None:
    """The design file itself is a link to another batch's surrogate design."""
    sur = _modal_case(a, "sur-20261222T000000Z") / "run"
    sur.mkdir(parents=True)
    (sur / "history.json").write_text(json.dumps(history()))
    (sur / "design.stl").write_text("solid surrogate\nendsolid surrogate\n")
    (run / "design.stl").unlink()
    (run / "design.stl").symlink_to(sur / "design.stl")


def _link_design_folder(a: Path, run: Path) -> None:
    """The design sits in a sub-folder of the run folder that is a link elsewhere."""
    elsewhere = a / "build/elsewhere"
    elsewhere.mkdir(parents=True)
    (elsewhere / "design.stl").write_text("solid other\nendsolid other\n")
    (run / "design.stl").unlink()
    (run / "shape").symlink_to(elsewhere, target_is_directory=True)
    (run / "design.stl").symlink_to("shape/design.stl")


@pytest.mark.parametrize("make", [_link_design_file, _link_design_folder],
                         ids=["file-link", "folder-link"])  # fmt: skip
def test_a_fem_folder_with_a_linked_design_is_no_result(lib, make):
    """A folder whose own records say fem, but whose design.stl is reached through a link (the
    file, or a folder on its way): the shape the viewer opens is not the one its records
    checked, so the row reads "unknown" and carries the `linked` flag."""
    a, roots, guard = lib
    run = _checked(a)
    assert _row(roots, guard, "checked-20261222T000000Z")["linked"] is None
    make(a, run)
    row = _row(roots, guard, "checked-20261222T000000Z")
    assert row["verification"] == "unknown" and row["verification_from"] is None
    assert row["linked"] is True
    assert row["design"]["path"] == "build/modal/checked-20261222T000000Z/case-00/run/design.stl"


def test_a_local_run_with_a_linked_history_reads_nothing_from_it(lib):
    """A local run (not Modal) whose history.json links to another run's: no curve, no flags, no
    convergence or step count from it, and no "fem", as on the Modal path."""
    a, roots, guard = lib
    src = a / "build/runs/src"
    hist = {**history(), "rows": [{"iteration": i, "J": 2.0 - i / 10, "J0": 2.0} for i in range(5)],
            "result": {**history()["result"], "supplementary": True}}  # fmt: skip
    lay_out(src, {**done(), "history.json": hist}, pictures=())
    dst = a / "build/runs/dst"
    dst.mkdir(parents=True)
    (dst / "history.json").symlink_to(src / "history.json")
    rows = {r["out_dir"]: r for r in collect_runs(roots, guard)["runs"]}
    assert rows["build/runs/src"]["curve"] and rows["build/runs/src"]["supplementary"] is True
    r = rows["build/runs/dst"]
    assert r["verification"] != "fem" and r["curve"] == [] and r["supplementary"] is None
    assert r["iterations"] is None and r["converged"] is None


def _link_history(a: Path, checked: Path) -> str:
    """B: no design output; the run's history.json is a link to the checked case's."""
    run = _modal_case(a, "b-20261222T000001Z", outputs=("run/history.json",)) / "run"
    run.mkdir(parents=True)
    (run / "history.json").symlink_to(checked / "history.json")
    return "b-20261222T000001Z"


def _link_case_folder(a: Path, checked: Path) -> str:
    """C: the case folder itself is a link to the checked case's folder."""
    _modal_case(a, "c-20261222T000002Z").symlink_to(checked.parent, target_is_directory=True)
    return "c-20261222T000002Z"


def _link_fem_records(a: Path, checked: Path) -> str:
    """E: its own history and runtime, the FEM records linked in from the checked folder."""
    run = _modal_case(a, "e-20261222T000003Z") / "run"
    lay_out(run, {"history.json": history(), "runtime.json": runtime()}, pictures=())
    (run / "design.stl").write_bytes(b"solid e\nendsolid e\n")
    for name in ("final.json", "check.json"):
        (run / name).symlink_to(checked / name)
    return "e-20261222T000003Z"


@pytest.mark.parametrize("make", [_link_history, _link_case_folder, _link_fem_records],
                         ids=["B-history-link", "C-folder-link", "E-record-links"])  # fmt: skip
def test_links_never_lend_another_folders_fem_records(lib, make):
    """A run row's label never comes through a link to another folder: not a history.json that
    links to a checked case (B), not a case folder that is itself a link (C), not FEM records
    (final.json, check.json) linked in beside the run's own history (E). Each fails closed."""
    a, roots, guard = lib
    checked = _checked(a)
    assert _row(roots, guard, "checked-20261222T000000Z")["verification"] == "fem"
    row = _row(roots, guard, make(a, checked))
    assert row["verification"] != "fem", row
    assert row["history"] is None or "checked-" not in row["history"], row["history"]
    folder = row["history"].rsplit("/", 1)[0] if row["history"] else None
    if folder:  # the folder named is the run's own, and its own label is no "fem" either
        assert media.folder_label(roots[0], guard, folder)[0] != "fem"


# ---- review I2: a recording never verifies on its own ------------------------------------------
VERIFIED = {"kind": "verified", "data": {"evidence": FEM_EVIDENCE}}
VERIFIED_RECORDING = {"format": "trabec.viz.recording/3", "synthetic": False, "events": [VERIFIED]}


def npz(path: Path, meta: dict) -> None:
    np = pytest.importorskip("numpy")
    np.savez_compressed(path, densities=np.zeros((1, 2, 2, 2)), meta=np.array(json.dumps(meta)))


@pytest.mark.parametrize(
    "records, design, video",
    [
        ({}, "unknown", "unknown"),  # the recording alone
        (done(), "fem", "fem_final"),
        (done(**{"history.json": history(False, "max_seconds")}), "unconverged", "unconverged"),
        ({"result.json": {"verified": True, "evidence": FEM_EVIDENCE}}, "unknown", "unknown"),
        (done(**{"final.json": {**FINAL, "supplementary": True}}), "supplementary",
         "supplementary"),
    ],
)  # fmt: skip
def test_a_verified_recording_needs_a_result_run(lib, records, design, video):
    a, roots, guard = lib
    run = a / "build/runs/cantilever_run"
    lay_out(run, records, pictures=("design.png", "movie.webm"))
    npz(run / "design.npz", VERIFIED_RECORDING)  # beside the design picture (review I2)
    npz(run / "movie.npz", VERIFIED_RECORDING)
    got = labels(collect_media(roots, guard))
    assert got["build/runs/cantilever_run/design.png"]["verification"] == design
    assert got["build/runs/cantilever_run/movie.webm"]["verification"] == video


def test_a_recording_linked_in_from_another_folder_verifies_nothing(lib):
    """A run folder whose own records say fem, with its video's recording (.npz) a link to another
    folder's verified recording: the link is not this run's recording, so the video is no
    "fem_final" (the same recording copied in, as its own file, is)."""
    a, roots, guard = lib
    other = a / "build/runs/other"
    other.mkdir(parents=True)
    npz(other / "movie.npz", VERIFIED_RECORDING)
    run = a / "build/runs/host"
    lay_out(run, done(), pictures=("movie.webm",))
    (run / "movie.npz").symlink_to(other / "movie.npz")
    assert labels(collect_media(roots, guard))["build/runs/host/movie.webm"]["verification"] != (
        "fem_final"
    )
    (run / "movie.npz").unlink()
    shutil.copyfile(other / "movie.npz", run / "movie.npz")
    got = labels(collect_media(roots, guard))
    assert got["build/runs/host/movie.webm"]["verification"] == "fem_final"


# ---- review M2: a run that stopped without finishing reads 중단됨 --------------------------------
def _age(run: Path, seconds: float) -> None:
    t = time.time() - seconds
    for p in run.iterdir():
        os.utime(p, (t, t))


@pytest.mark.parametrize(
    "records",
    [
        {"history.json": history()},  # optimised, then final.json never came
        {"history.json": history(converged=False, stopped_by="running")},  # killed mid-run
        # a re-run checkpointing over an earlier, finished run's records
        done(**{"history.json": history(converged=False, stopped_by="running")}),
    ],
)
def test_an_unfinished_run_that_went_quiet_is_aborted(lib, records):
    a, roots, guard = lib
    run = a / "build/runs/cantilever_run"
    lay_out(run, records, pictures=("design.png",))
    _age(run, 60)
    got = labels(collect_media(roots, guard))
    assert got["build/runs/cantilever_run/design.png"]["verification"] == "running"
    _age(run, media.ABORTED_AFTER_S + 60)
    got = labels(collect_media(roots, guard))
    assert got["build/runs/cantilever_run/design.png"]["verification"] == "aborted"


def test_aborted_needs_every_record_quiet():
    """The newest record decides: a checkpoint written a minute ago is a live run."""
    recs = {"history.json": history(converged=False, stopped_by="running"), "final.json": FINAL}
    old = media.ABORTED_AFTER_S + 1
    assert run_label(recs, {"history.json": 60.0, "final.json": old}) == ("running", "history.json")
    assert run_label(recs, {"history.json": old, "final.json": old}) == ("aborted", "history.json")
    assert run_label(recs) == ("running", "history.json")  # no ages: never guessed as stopped


def test_a_finished_old_run_is_not_aborted(lib):
    a, roots, guard = lib
    run = a / "build/runs/cantilever_run"
    lay_out(run, done(), pictures=("design.png",))
    _age(run, 30 * 24 * 3600)
    got = labels(collect_media(roots, guard))
    assert got["build/runs/cantilever_run/design.png"]["verification"] == "fem"


# ---- review M1: a record that is there but cannot be read fails closed --------------------------
@pytest.mark.parametrize("name", ["history.json", "check.json", "comparison.json"])
def test_an_unreadable_record_fails_closed(lib, name):
    a, roots, guard = lib
    run = a / "build/runs/cantilever_run"
    lay_out(run, from_reference(), pictures=("design.png",))
    (run / name).write_text("{ not json")
    got = labels(collect_media(roots, guard))
    assert got["build/runs/cantilever_run/design.png"]["verification"] == "unknown"


def test_an_oversized_history_fails_closed(lib, monkeypatch):
    a, roots, guard = lib
    run = a / "build/runs/cantilever_run"
    lay_out(run, done(), pictures=("design.png",))
    monkeypatch.setattr(media, "RECORD_MAX_BYTES", (run / "history.json").stat().st_size - 1)
    got = labels(collect_media(roots, guard))
    assert got["build/runs/cantilever_run/design.png"]["verification"] == "unknown"
