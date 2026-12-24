"""Spend: de-duplicated by out_dir, phases from line/rule/none, ledger header as the record."""

import json

import pytest

from dashboard.config import PhaseRule
from dashboard.files import Root
from dashboard.spend import collect_spend, ledger_header, unlisted_batches

CAPS = {"P0": 1.25, "P1": 5.0, "P2": 3.0, "reserve": 0.75}


def test_dedup_phases_and_totals(roots, guard):
    rules = [PhaseRule("wt-a/*", "P0")]
    out = collect_spend(roots, guard, 10.0, CAPS, rules, [])
    by = {e["out_dir"]: e for e in out["entries"]}
    assert len(by) == 4  # 3 + 2 good lines, one duplicate
    assert out["total"]["duplicates_dropped"] == 1
    # the billed line from wt-b replaces wt-a's estimate of the same run
    assert by["t8-slow-20261220T140836Z"]["usd"] == 0.0250
    assert by["t8-slow-20261220T140836Z"]["estimate"] is False
    assert by["p1-train-20261221T010000Z"]["phase"] == "P1"
    assert by["p1-train-20261221T010000Z"]["phase_from"] == "line"
    assert by["t8r5-drone-h6-gpu-20261220T150126Z"]["phase_from"] == "rule wt-a/*"
    seeded = by["smoke + h3 (seeded from the Modal billing report)"]
    assert seeded["phase"] is None  # wt-b matches no rule: unassigned, not guessed

    total = 0.0250 + 0.0504 + 0.10 + 0.0261
    assert out["total"]["spent_usd"] == pytest.approx(total)
    assert out["total"]["remaining_usd"] == pytest.approx(10.0 - total)
    assert out["total"]["estimate"] is True
    phases = {p["phase"]: p for p in out["phases"]}
    assert list(phases) == ["P0", "P1", "P2", "reserve"]
    assert phases["P0"]["spent_usd"] == pytest.approx(0.0250 + 0.0504)
    assert phases["P0"]["remaining_usd"] == pytest.approx(1.25 - 0.0754)
    assert phases["P2"] == {"phase": "P2", "spent_usd": 0, "cap_usd": 3.0,
                            "remaining_usd": 3.0, "estimate": False, "runs": 0,
                            "ledger_usd": None, "ledger_cap_usd": None}  # fmt: skip
    assert out["unassigned"]["spent_usd"] == pytest.approx(0.0261)
    assert out["unassigned"]["estimate"] is False
    assert len(out["errors"]) == 2  # "not json" and the negative usd
    assert any("negative" in e for e in out["errors"])


def test_no_spend_files_means_null_not_zero(tmp_path, guard):
    from dashboard.files import Root

    out = collect_spend([Root("x", tmp_path)], guard, 10.0, CAPS, [], [])
    assert out["total"]["spent_usd"] is None and out["total"]["remaining_usd"] is None
    assert out["ledger"]["usd"] is None and out["ledger"]["error"]


def test_ledger_header_newest_file(roots, guard):
    files = [r.path / "docs/ledger.md" for r in roots]
    h = ledger_header(files, guard)
    assert h["source"].endswith("wt-a/docs/ledger.md")
    assert (h["usd"], h["cap_usd"], h["p0_usd"], h["p0_cap_usd"]) == (0.1373, 10.0, 0.1373, 1.0)
    h = ledger_header(files[1:], guard)
    assert (h["usd"], h["cap_usd"], h["p0_usd"]) == (0.03, 10.0, None)


def test_ledger_without_header(tmp_path, guard):
    p = tmp_path / "ledger.md"
    p.write_text("# Ledger\n")
    h = ledger_header([p], guard)
    assert h["usd"] is None and "no 'Modal spend so far'" in h["error"]


def test_an_approximate_cap_keeps_its_number(tmp_path, guard):
    """An approximate cap ("~3.30") keeps its number, and other phases may follow P0."""
    p = tmp_path / "ledger.md"
    p.write_text(
        "# Ledger\n\nModal spend so far: 4.1228 USD of 10.00 (P0: 3.2375 of ~3.30; P1: 0.8527 of"
        " 5.00; P2: 0.0326 of 3.00), as of 2026-12-22 ~02:15 KST.\n"
    )
    h = ledger_header([p], guard)
    assert (h["usd"], h["cap_usd"], h["p0_usd"], h["p0_cap_usd"]) == (4.1228, 10.0, 3.2375, 3.3)
    assert h["error"] is None
    p.write_text("# Ledger\n\nModal spend so far: 1.00 USD of ~10.00 (P0: 0.50 of ~1.00)\n")
    assert ledger_header([p], guard)["cap_usd"] == 10.0
    assert ledger_header([p], guard)["p0_cap_usd"] == 1.0


def test_a_ledger_that_vanished_after_the_glob_is_skipped(tree, guard):
    real = tree / "roots/wt-a/docs/ledger.md"
    out = ledger_header([tree / "roots/wt-a/docs/gone.md", real], guard)
    assert out["source"] == str(real) and out["usd"] == 0.1373
    assert ledger_header([tree / "gone.md"], guard)["error"] == "no ledger file found"


def test_editor_runs_count_to_the_editor_phase(tmp_path, guard):
    """The editor rule comes before the user's rules, so a catch-all cannot take editor runs."""
    import json

    from dashboard.config import DEFAULT_PHASES, parse
    from dashboard.files import Root

    (tmp_path / "build" / "modal").mkdir(parents=True)
    lines = [{"out_dir": "editor-0001-20261222T010203Z", "usd": 0.04},
             {"out_dir": "t8-slow-20261220T140836Z", "usd": 0.02}]  # fmt: skip
    (tmp_path / "build/modal/spend.jsonl").write_text("\n".join(map(json.dumps, lines)))
    c = parse({"spend": {"phase_rule": [{"match": "*", "phase": "P0"}]}})
    out = collect_spend([Root("wt", tmp_path)], guard, 10.0, DEFAULT_PHASES, c.phase_rules, [])
    by = {e["out_dir"]: e for e in out["entries"]}
    assert by["editor-0001-20261222T010203Z"]["phase"] == "editor"
    assert by["t8-slow-20261220T140836Z"]["phase"] == "P0"
    editor = next(p for p in out["phases"] if p["phase"] == "editor")
    assert editor["spent_usd"] == pytest.approx(0.04) and editor["cap_usd"] == 0.50


CURRENT = (
    "# Ledger\n\nDone criteria first.\nModal spend so far: 4.4012 USD of 10.00 (P0: 3.2375 of"
    " ~3.30; P1: 1.1311 of 5.00; P2: 0.0326 of 3.00), as of 2026-12-22 ~02:15 KST; lanes add"
    " their lines (editor E4); P0 cap history: 1.00 (spec) -> 1.25 -> ~3.30.\n"
)


def test_the_current_header_names_every_phase(tmp_path, guard):
    """The header as docs/ledger.md writes it today: every `Pn: x of y`, not only P0."""
    p = tmp_path / "ledger.md"
    p.write_text(CURRENT)
    h = ledger_header([p], guard)
    assert (h["usd"], h["cap_usd"], h["p0_usd"], h["p0_cap_usd"]) == (4.4012, 10.0, 3.2375, 3.3)
    assert h["phases"] == {"P0": {"usd": 3.2375, "cap_usd": 3.3},
                           "P1": {"usd": 1.1311, "cap_usd": 5.0},
                           "P2": {"usd": 0.0326, "cap_usd": 3.0}}  # fmt: skip
    p.write_text("# Ledger\n\nModal spend so far: 0.03 USD of 10.00.\n")
    assert ledger_header([p], guard)["phases"] == {}


def test_a_phase_without_records_carries_the_ledger_figure(tmp_path, guard):
    """A phase whose runs are in removed worktrees has no records; its row still carries the
    ledger's figure (the page shows it with its source), and a phase only the ledger names is
    listed too."""
    from dashboard.files import Root

    p = tmp_path / "ledger.md"
    p.write_text(CURRENT.replace("P2: 0.0326 of 3.00", "P2: 0.0326 of 3.00; P3: 0.01 of 1.00"))
    out = collect_spend([Root("x", tmp_path)], guard, 10.0, CAPS, [], [p])
    phases = {r["phase"]: r for r in out["phases"]}
    assert list(phases) == ["P0", "P1", "P2", "reserve", "P3"]
    assert phases["P1"]["spent_usd"] == 0 and phases["P1"]["runs"] == 0
    assert (phases["P1"]["ledger_usd"], phases["P1"]["ledger_cap_usd"]) == (1.1311, 5.0)
    assert phases["reserve"]["ledger_usd"] is None
    assert phases["P3"]["cap_usd"] is None and phases["P3"]["ledger_cap_usd"] == 1.0


@pytest.mark.parametrize(
    "phases, expected, warned",
    [
        # a remark in parentheses inside the phase list: later phases are still read
        ("(P0: 3.2 of ~3.3 (raised 12-21); P1: 1.0 of 5.00)",
         {"P0": (3.2, 3.3), "P1": (1.0, 5.0)}, None),
        # a part that is not `name: x of y` is named, never dropped in silence
        ("(P0: 3.2 of 3.3; P1 about 1.0; P2: 0.1 of 3.00)",
         {"P0": (3.2, 3.3), "P2": (0.1, 3.0)}, "P1 about 1.0"),
        # an unclosed parenthesis: no phase is trusted, and the page says why
        ("(P0: 3.2 of 3.3; P1: 1.0 of 5.00", {}, "unclosed"),
    ],
)  # fmt: skip
def test_a_header_part_that_cannot_be_read_is_a_warning(tmp_path, guard, phases, expected, warned):
    p = tmp_path / "ledger.md"
    p.write_text(f"# Ledger\n\nModal spend so far: 4.40 USD of 10.00 {phases}, as of today.\n")
    h = ledger_header([p], guard)
    assert h["error"] is None and h["usd"] == 4.40  # the total still counts (the budget's floor)
    assert {k: (v["usd"], v["cap_usd"]) for k, v in h["phases"].items()} == expected
    if warned is None:
        assert h["warnings"] == []
    else:
        assert len(h["warnings"]) == 1 and warned in h["warnings"][0]


def test_the_floor_adds_editor_spend_the_ledger_does_not_list_yet(tmp_path, guard):
    """The headline is the editor budget's floor (before its job estimates): the larger of the
    ledger header plus the editor lines its body does not name yet, and the spend files."""
    import json

    from dashboard.files import Root

    (tmp_path / "build" / "modal").mkdir(parents=True)
    lines = [{"out_dir": "editor-0001-20261222T010203Z", "usd": 0.0044},
             {"out_dir": "t8-slow-20261220T140836Z", "usd": 1.2}]  # fmt: skip
    (tmp_path / "build/modal/spend.jsonl").write_text("\n".join(map(json.dumps, lines)))
    p = tmp_path / "ledger.md"
    p.write_text(CURRENT)
    out = collect_spend([Root("wt", tmp_path)], guard, 10.0, CAPS, [], [p])
    f = out["floor"]
    assert f["usd"] == pytest.approx(4.4056) and f["from"] == "ledger"
    assert f["ledger_usd"] == pytest.approx(4.4056) and f["error"] is None
    assert f["unrecorded"] == [{"out_dir": "editor-0001-20261222T010203Z", "usd": 0.0044}]
    p.write_text(CURRENT + "\n| editor | editor-0001-20261222T010203Z | 0.0044 |\n")
    f = collect_spend([Root("wt", tmp_path)], guard, 10.0, CAPS, [], [p])["floor"]
    assert f["usd"] == pytest.approx(4.4012) and f["unrecorded"] == []
    p.write_text(CURRENT.replace("4.4012", "1.00"))  # the files lead a lagging ledger
    f = collect_spend([Root("wt", tmp_path)], guard, 10.0, CAPS, [], [p])["floor"]
    assert f["usd"] == pytest.approx(1.2044) and f["from"] == "records"
    f = collect_spend([Root("wt", tmp_path)], guard, 10.0, CAPS, [], [])["floor"]
    assert f["usd"] == pytest.approx(1.2044) and f["from"] == "records" and f["ledger_usd"] is None


def test_a_batch_without_a_spend_line_is_named_once_and_in_no_total(tmp_path, guard):
    """Two worktrees hold copies of one batch and one of them a batch with a spend line: the first
    is listed once, the second not at all, and the totals and the floor stay those of the lines."""
    roots = [Root("wt-a", tmp_path / "a"), Root("wt-b", tmp_path / "b")]
    batches = {
        ("a", "run-20261220T100000Z"): {"gpu": "T4", "usd_estimate": 0.25, "cases": 6},
        ("b", "run-20261220T100000Z"): {"gpu": "T4", "usd_estimate": 0.25, "cases": 6},
        ("a", "paid-20261221T100000Z"): {"gpu": "T4", "usd_estimate": 0.5},
        ("b", "p1-new-20261222T100000Z"): {"gpu": "none", "cpu_cores": 8.0, "usd_estimate": 0.1},
        ("b", "free-20261222T110000Z"): {"gpu": "none"},
        ("b", "odd-20261222T120000Z"): {"usd_estimate": -1},
    }
    for (root, name), doc in batches.items():
        path = tmp_path / root / "build/modal" / name / "summary.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(doc))
    line = {"out_dir": "paid-20261221T100000Z", "usd": 0.4, "estimate": False}
    (tmp_path / "a/build/modal/spend.jsonl").write_text(json.dumps(line) + "\n")
    rules = [PhaseRule("*/p1-*", "P1")]
    out = collect_spend(roots, guard, 10.0, CAPS, rules, [])
    assert out["total"]["spent_usd"] == out["floor"]["usd"] == 0.4
    got = unlisted_batches(roots, guard, rules, {e["out_dir"] for e in out["entries"]})
    rows = [(r["out_dir"][:6], r["root"], r["usd"], r["phase"]) for r in got["unlisted"]]
    assert rows == [("p1-new", "wt-b", 0.1, "P1"), ("run-20", "wt-a", 0.25, None)]
    assert all(r["estimate"] is True and r["date"] for r in got["unlisted"])
    (error,) = got["unlisted_errors"]
    assert "odd-" in error and "-1" in error
