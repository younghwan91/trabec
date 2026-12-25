"""What a row of /api/runs says of its own records: refusal, stop reason and device of a local run
as of a Modal one, a run still going or dead by the gallery's rule, a record that is missing or
cannot be read, times, continued runs, copies and what kind of run it was (dashboard/runs.py)."""

import json
import os
import time

import pytest

from dashboard import media
from dashboard.runs import collect_runs
from tests.dashboard.test_media_run_state import CHECK, COMPARISON, CONVERGED, FINAL, REFUSED

REASON = "evaluate_binary: solid cells float, unattached to the supported component"
STATUS = (
    "300 steps, not converged (stopped by max_iter); 0/1 cut refused (solid cells float, "
    "unattached to the supported component) - not a result"
)


def steps(n=3, t=1.5):
    return [
        {"iteration": i, "J": 8.0 / (i + 1), "J0": 8.0, "seconds_total": t + i / 7}
        for i in range(n)
    ]


def hist(rows=None, converged=True, stopped_by="rule", **options):
    return {"command": "run", "options": {"name": "cantilever", "h_mm": 2.0, **options},
            "runtime": {"device": "cpu", "threads": 4},
            "result": {"iterations": 3, "converged": converged, "stopped_by": stopped_by,
                       "converged_by": "objective" if converged else None},
            "rows": steps() if rows is None else rows}  # fmt: skip


def runtime(status=CONVERGED, device="cpu", total=873.6, **options):
    return {"runtime": {"device": device, "threads": 4}, "options": options,
            "seconds": {"optimize": 870.0, "total": total}, "status": status}  # fmt: skip


def finished(**over):
    docs = {"history.json": hist(), "final.json": FINAL, "check.json": CHECK,
            "runtime.json": runtime()}  # fmt: skip
    docs.update({k.replace("_json", ".json"): v for k, v in over.items()})
    return {k: v for k, v in docs.items() if v is not None}


def refused():
    check = {"ok": False, "components": 2, "refused": {**REFUSED, "reason": REASON}}
    return {"history.json": hist(converged=False, stopped_by="max_iter"),
            "final.json": {**REFUSED, "reason": REASON}, "check.json": check,
            "runtime.json": runtime(STATUS, total=1256.0)}  # fmt: skip


@pytest.fixture
def lab(roots, guard):
    """local(folder, docs) and modal(batch, docs, case=..): lay a run out; rows() and row(id)."""

    class Lab:
        root = roots[0].path

        def write(self, d, docs):
            d.mkdir(parents=True, exist_ok=True)
            for name, doc in docs.items():
                (d / name).write_text(doc if isinstance(doc, str) else json.dumps(doc))

        def local(self, folder, docs):
            self.write(self.root / "build" / folder, docs)
            return f"wt-a/build/{folder}/history.json"

        def modal(self, batch, docs=None, cases=1, usd=0.1, args=None, **case):
            d = self.root / "build/modal" / batch
            self.write(d / "case-00/run", docs or {})
            args = args or ["-m", "trabec.cli", "p0", "run", "problems/cantilever.yaml"]
            case = {"args": args, "returncode": 0, "outputs": {f"run/{n}": 1 for n in docs or {}},
                    **case}  # fmt: skip
            self.write(d, {"summary.json": {"cases": cases, "usd_estimate": usd},
                           "case-00.json": case})  # fmt: skip
            return f"wt-a/{batch}/case-00"

        def collect(self):
            return collect_runs(roots, guard)

        def row(self, rid):
            return {r["id"]: r for r in self.collect()["runs"]}[rid]

        def age(self, folder, seconds):
            t = time.time() - seconds
            for p in (self.root / "build" / folder).iterdir():
                os.utime(p, (t, t))

    return Lab()


# ---- a local run's refusal, stop reason, device and time -----------------------------------------
def test_a_refused_local_run_says_all_its_problems(lab):
    r = lab.row(lab.local("photo/run1", refused()))
    assert r["refused"] == REASON and r["components"] == 2
    assert r["stopped_by"] == "max_iter" and r["converged"] is False
    assert r["verification"] == "refused"  # the refusal first, as everywhere
    assert r["status"] == "ok"  # it ran to its end; nothing broke


def test_the_refusal_is_read_from_the_status_when_no_record_has_it(lab):
    docs = {k: v for k, v in refused().items() if k in ("history.json", "runtime.json")}
    r = lab.row(lab.local("photo/run1", docs))
    assert r["refused"] == "solid cells float, unattached to the supported component"


def test_a_local_run_names_the_device_and_the_time_its_records_name(lab):
    rec = runtime(device="cuda (Tesla T4)", total=687.6)
    r = lab.row(lab.local("print/a", finished(runtime_json=rec)))
    assert r["device"] == "cuda (Tesla T4)" and r["threads"] == 4
    assert r["seconds"] == 687.6 and r["seconds_from"] == "run"
    bare = lab.row(lab.local("print/b", {"history.json": steps()}))
    assert bare["device"] is None and bare["seconds"] is None and bare["seconds_from"] is None


# ---- going on, or silent ---------------------------------------------------------------------
def test_a_run_still_going_has_not_ended(lab):
    """Records of an earlier run in the same folder say nothing about the one that writes."""
    docs = {**refused(), "history.json": hist(converged=False, stopped_by="running")}
    rid = lab.local("print/going", docs)
    r = lab.row(rid)
    assert r["verification"] == "running" and r["status"] == "unknown"
    keys = ("converged", "stopped_by", "refused", "components", "seconds", "ended_at")
    assert all(r[k] is None for k in keys)
    assert r["written_at"]
    lab.age("print/going", media.ABORTED_AFTER_S + 60)
    r = lab.row(rid)
    assert r["verification"] == "aborted" and r["status"] == "unknown" and r["ended_at"] is None


@pytest.mark.parametrize("code, label", [(0, "unknown"), (1, "aborted"), (None, "aborted")])
def test_a_case_on_record_is_never_still_going(lab, code, label):
    """The runner writes the case when the process is over: a missing final.json beside it is a
    lost record after exit 0, and a run cut short otherwise, however young the files are."""
    docs = finished(final_json=None, runtime_json=None)
    r = lab.row(lab.modal("cut-20261222T010000Z", docs, returncode=code))
    assert r["verification"] == label
    folder = "build/modal/cut-20261222T010000Z/case-00/run"
    from dashboard.files import Guard, Root

    assert media.folder_label(Root("wt-a", lab.root), Guard(), folder)[0] == label


# ---- no record, or a record that cannot be read ------------------------------------------------
@pytest.mark.parametrize("final, says", [(FINAL, "read"), (None, "missing"),
                                         ('{"J": 0.31', "unreadable")])  # fmt: skip
def test_a_row_says_whether_its_confirmation_could_be_read(lab, final, says):
    docs = finished(final_json=final)
    line, other = {"J0": 8.0, "J_final": 0.32}, {"history.json": hist(steps(t=9.0))}
    ids = [
        lab.local("print/x", docs),
        lab.modal("x-20261222T010000Z", {**docs, **other}, json=line),
    ]
    out = lab.collect()
    rows = {r["id"]: r for r in out["runs"]}
    for rid in ids:
        r = rows[rid]
        assert r["fem_record"] == says
        assert r["unreadable"] == (["final.json"] if says == "unreadable" else [])
        assert r["verification"] == ("fem" if says == "read" else "unknown")
    named = [e for e in out["errors"] if "final.json" in e]
    assert len(named) == (2 if says == "unreadable" else 0)


def test_a_local_run_with_a_broken_history_is_still_a_row(lab):
    rid = lab.local("print/cut", finished(history_json='{"rows": ['))
    out = lab.collect()
    r = next(r for r in out["runs"] if r["id"] == rid)
    assert r["ended_at"] is None and r["written_at"]  # how it ended is not known
    assert r["unreadable"] == ["history.json"] and r["curve"] == [] and r["status"] == "unknown"
    assert [e for e in out["errors"] if "print/cut/history.json" in e]


# ---- times -----------------------------------------------------------------------------------
def test_only_a_stamp_is_a_start(lab):
    r = lab.row(lab.local("print/plain", finished()))
    assert r["started_at"] is None and r["ended_at"] == r["written_at"] is not None
    r = lab.row(lab.local("print/a-20261221T000000Z/run", finished()))
    assert r["started_at"] == "2026-12-21T00:00:00+00:00"
    r = lab.row(lab.modal("m-20261222T010000Z", finished()))
    assert r["started_at"] == "2026-12-22T01:00:00+00:00"
    assert (
        r["ended_at"] is None and r["written_at"] is None
    )  # its files were written by the download


def test_a_run_without_a_start_is_ordered_by_its_end(lab):
    lab.modal("old-20261222T010000Z", finished())
    rid = lab.local("print/now", finished(history_json=hist(steps(t=9.0))))
    assert lab.collect()["runs"][0]["id"] == rid


# ---- a run continued from another ---------------------------------------------------------------
def _chain(lab, first_usd=0.162):
    run = ["-m", "trabec.cli", "p0", "run", "problems/cantilever.yaml"]
    on = [*run, "--resume", "build/modal/c1-20261222T010000Z/case-00/run/session.pt"]
    a = lab.modal("c1-20261222T010000Z", finished(), usd=first_usd,
                  json={"iterations": 167, "seconds": {"total": 797.0}})  # fmt: skip
    b = lab.modal("c2-20261222T020000Z", finished(), usd=0.141, args=on,
                  json={"iterations": 315, "seconds": {"total": 688.0}})  # fmt: skip
    return a, b


def test_a_continued_run_knows_the_whole_and_keeps_its_own_cost(lab):
    a, b = _chain(lab)
    r = lab.row(b)
    assert r["resumes"] == a and r["batch_usd"] == 0.141 and r["seconds"] == 688.0
    assert r["chain"] == {"parts": 2, "iterations": 315, "seconds": 1485.0,
                          "usd": pytest.approx(0.303), "usd_estimate": True}  # fmt: skip
    first = lab.row(a)
    assert first["resumes"] is None and first["chain"] is None


def test_a_chain_with_an_unknown_part_does_not_pretend_to_a_sum(lab):
    _, b = _chain(lab, first_usd=None)
    assert lab.row(b)["chain"]["usd"] is None and lab.row(b)["chain"]["seconds"] == 1485.0
    gone = runtime(resumed_from="build/gone/session.pt")
    docs = finished(history_json=hist(steps(t=9.0)), runtime_json=gone)
    r = lab.row(lab.local("print/orphan", docs))
    assert r["resumes"] is None
    assert r["chain"] == {
        "parts": None,
        "iterations": 3,
        "seconds": None,
        "usd": None,
        "usd_estimate": False,
    }


def test_a_local_run_continues_a_local_one(lab):
    first = lab.local("print/one", finished())
    docs = finished(runtime_json=runtime(resumed_from="build/print/one/session.pt", total=100.0))
    r = lab.row(lab.local("print/two", docs))
    assert r["resumes"] == first and r["chain"]["seconds"] == pytest.approx(973.6)


def test_runs_that_name_each_other_do_not_hang(lab):
    a = finished(runtime_json=runtime(resumed_from="build/print/two/session.pt"))
    b = finished(runtime_json=runtime(resumed_from="build/print/one/session.pt"))
    r = lab.row(lab.local("print/one", a))
    lab.local("print/two", b)
    assert lab.row(r["id"])["chain"]["parts"] is None


# ---- copies ----------------------------------------------------------------------------------
def test_a_local_copy_of_a_modal_run_is_that_run(lab):
    kept = lab.modal("rec-20261222T010000Z", finished())
    copy = lab.local("print/drone-run", finished())
    out = lab.collect()
    rows = {r["id"]: r for r in out["runs"]}
    assert copy not in rows and rows[kept]["copies"] == [copy]
    assert out["duplicates_dropped"] == 1


def test_a_repeat_with_other_times_stays_a_run_of_its_own(lab):
    """The same values and other times per step: the same optimisation, run twice."""
    kept = lab.modal("rec-20261222T010000Z", finished())
    again = lab.local("print/again", finished(history_json=hist(steps(t=2.5))))
    no_times = [{k: v for k, v in s.items() if k != "seconds_total"} for s in steps()]
    lab.modal("bare-20261222T020000Z", finished(history_json=hist(no_times)))
    bare = lab.local("print/bare", finished(history_json=hist(no_times)))
    rows = {r["id"]: r for r in lab.collect()["runs"]}
    assert rows[kept]["copies"] == [] and again in rows
    assert bare in rows  # equal values alone do not prove a copy


# ---- volume and gain ----------------------------------------------------------------------------
def test_the_volume_a_run_was_allowed(lab):
    docs = finished(history_json=hist(volume_fraction=0.0873))
    assert lab.row(lab.local("p/a", docs))["volume_fraction"] == 0.0873
    old = {**hist(), "settings": {"volume_fraction": 0.3}}  # an older run: the problem's own
    assert lab.row(lab.local("p/b", finished(history_json=old)))["volume_fraction"] == 0.3
    assert lab.row(lab.local("p/c", finished()))["volume_fraction"] is None


@pytest.mark.parametrize(
    "over, gain",
    [
        ({"comparison_json": COMPARISON}, 0.5),
        ({"comparison_json": {**COMPARISON, "equal_mass": False}}, None),
        ({"comparison_json": COMPARISON, "check_json": None}, None),  # not confirmed
        ({"comparison_json": COMPARISON, "final_json": {**FINAL, "supplementary": True}}, None),
        ({}, None),
    ],
)
def test_a_gain_belongs_to_a_confirmed_plain_design(lab, over, gain):
    docs = finished(**over)
    if "comparison.json" in docs:
        docs["reference.json"] = FINAL
    assert lab.row(lab.local("p/a", docs))["gain"] == gain


# ---- exit code 3, and what kind of run it was ----------------------------------------
def test_exit_code_three_is_a_refusal_not_a_crash(lab):
    r = lab.row(lab.modal("a-20261222T010000Z", refused(), returncode=3, json={"refused": REASON}))
    assert r["status"] == "ok" and r["refused"] == REASON and r["error_tail"] is None
    # broke after the refusal was written: both are said
    r = lab.row(lab.modal("b-20261222T010000Z", refused(), returncode=1, stderr_tail="E: x"))
    assert r["status"] == "failed" and r["refused"] == REASON and r["error_tail"] == "E: x"
    # exit code 3 without any refusal on record, or of another program, is a failure
    assert lab.row(lab.modal("c-20261222T010000Z", returncode=3))["status"] == "failed"
    tests = lab.modal("d-20261222T010000Z", returncode=3, args=["-m", "pytest"])
    assert lab.row(tests)["status"] == "failed"


def test_a_study_whose_every_design_was_refused_is_refused(lab):
    q4 = ["-m", "trabec.cli", "p0", "q4", "problems/cantilever.yaml"]
    bad = {"pass": False, "invalid": {**REFUSED, "reason": REASON}}
    line = {"sigmas": {"15": bad, "30": bad}, "invalid_sigmas": ["15", "30"]}
    r = lab.row(lab.modal("q-20261222T010000Z", returncode=3, args=q4, json=line))
    assert r["status"] == "ok" and r["refused"] == REASON and r["refused_sigmas"] == ["15", "30"]
    assert r["sigmas"] == ["15", "30"]
    line = {"sigmas": {"15": {"pass": True}, "30": bad}, "invalid_sigmas": ["30"]}
    r = lab.row(lab.modal("r-20261222T010000Z", returncode=3, args=q4, json=line))
    assert r["status"] == "ok" and r["refused"] is None and r["refused_sigmas"] == ["30"]


@pytest.mark.parametrize(
    "args, task",
    [
        (["-m", "trabec.cli", "p0", "run", "x.yaml"], "optimisation"),
        (["-m", "regrow.cli", "p0", "run", "x.yaml"], "optimisation"),  # the package's old name
        (["tools/opt_run.py", "x.yaml"], "optimisation"),
        (["-m", "trabec.cli", "p0", "q4", "x.yaml"], "study"),
        (["-m", "trabec.cli", "p0", "profile", "x.yaml"], "measurement"),
        (["tools/bench_solve.py", "x.yaml"], "measurement"),
        (["tools/stagnation_ab.py"], "measurement"),
        (["-m", "pytest", "-q"], "tests"),
        (["tools/other.py"], None),
    ],
)
def test_the_kind_of_a_run_comes_from_its_arguments(lab, args, task):
    rid = lab.modal("k-20261222T010000Z", args=args, json={"converged": False})
    r = lab.row(rid)
    assert r["task"] == task
    kind = "tests" if task == "tests" else "cli" if args[0] == "-m" else "script"
    assert r["kind"] == kind  # the CLI under its old name is the CLI too
    # `converged` is the optimisation's; a linear solver's own is told apart
    assert r["converged"] is (None if task in ("measurement", "tests", "study") else False)
    assert r["solver_converged"] is (False if task == "measurement" else None)


def test_a_local_history_is_an_optimisation(lab):
    assert lab.row(lab.local("p/a", finished()))["task"] == "optimisation"


def test_the_runs_a_broken_record_hides_are_named(tmp_path, guard):
    """R8-03: once per run, and not when another copy still shows it."""
    from dashboard.files import Root

    a, b = (tmp_path / n / "build" / "modal" for n in "ab")
    for base, name, summary, case in [
        (a, "cut-20261220T000000Z", "{", None),
        (a, "half-20261220T000001Z", "{}", "[]"),
        (b, "half-20261220T000001Z", "{}", "{"),
        (a, "copied-20261220T000002Z", "{}", ""),
        (b, "copied-20261220T000002Z", "{}", '{"returncode": 0}'),
    ]:
        (base / name).mkdir(parents=True)
        (base / name / "summary.json").write_text(summary)
        if case is not None:
            (base / name / "case-00.json").write_text(case)
    out = collect_runs([Root("a", tmp_path / "a"), Root("b", tmp_path / "b")], guard)
    assert [r["out_dir"] for r in out["runs"]] == ["copied-20261220T000002Z"]
    assert [(e["file"].split("/", 1)[1], bool(e["why"])) for e in out["left_out"]] == [
        ("cut-20261220T000000Z/summary.json", True),
        ("half-20261220T000001Z/case-00.json", True),
    ]
    assert len(out["errors"]) == 4
