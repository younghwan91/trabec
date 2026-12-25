"""cloud/modal_p0.py must import without Modal (CI has neither the package nor credentials)."""

import importlib.util
import json
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

PATH = Path(__file__).resolve().parents[1] / "cloud" / "modal_p0.py"


@pytest.fixture
def runner(monkeypatch):
    monkeypatch.setitem(sys.modules, "modal", None)  # `import modal` now raises ImportError
    spec = importlib.util.spec_from_file_location("modal_p0", PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_imports_without_modal(runner):
    assert runner.modal is None
    assert not hasattr(runner, "app") and not hasattr(runner, "run")


def test_cases_become_argv(runner):
    cases = runner.split_cases("--h 6 --tol 1e-5; --h 3 ;")
    assert cases == ["--h 6 --tol 1e-5", "--h 3"]
    assert runner.split_cases("") == [""]
    argv = runner.case_argv("tools/x.py", "p.yaml --device cuda", cases[1])
    assert argv == ["tools/x.py", "p.yaml", "--device", "cuda", "--h", "3"]


def test_last_json_line_is_parsed(runner):
    assert runner.last_json('noise\n{"a": 1}\n\n') == {"a": 1}
    assert runner.last_json("no json here\n") is None
    assert runner.last_json("") is None


def test_cost_estimate(runner):
    rate = runner.usd_per_second("T4", 2.0, 8.0)
    per_h = runner.GPU_USD_PER_H["T4"] + 2.0 * runner.CPU_USD_PER_CORE_H
    per_h += 8.0 * runner.MEMORY_USD_PER_GIB_H
    assert rate * 3600 == pytest.approx(per_h)
    with pytest.raises(ValueError):
        runner.usd_per_second("no-such-gpu", 2.0, 8.0)
    results = [
        {"task_id": "ta", "container_seconds": 10.0},
        {"task_id": "ta", "container_seconds": 30.0},
        {"task_id": "tb", "container_seconds": 5.0},
    ]
    extra = runner.SCALEDOWN_S + runner.BOOT_ALLOWANCE_S
    assert runner.billed_seconds(results) == pytest.approx(30.0 + 5.0 + 2 * extra)


def test_cpu_mode_pricing(runner):
    """--gpu none: cores x core price + GiB x memory price, no GPU term (prices of 2026-12-20)."""
    assert runner.CPU_USD_PER_CORE_H == 0.0473 and runner.MEMORY_USD_PER_GIB_H == 0.008
    rate = runner.usd_per_second("none", 8.0, 16.0)
    assert rate * 3600 == pytest.approx(8 * 0.0473 + 16 * 0.008)  # 0.5064 USD/h
    assert runner.usd_per_second("none", 4.0, 16.0) < rate
    assert runner.resources("none", 0, 0) == (8.0, 16.0)  # the CPU-mode defaults
    assert runner.resources("T4", 0, 0) == (2.0, 8.0)  # a GPU keeps the old reservation
    assert runner.resources("none", 4, 6) == (4.0, 6.0)
    for bad in ((0.1, 16), (8, 0.05), (float("nan"), 16), (8, float("inf")), (-1, 16)):
        with pytest.raises(ValueError):
            runner.resources("none", *bad)


def test_cpu_mode_worst_case_and_guard(runner):
    """The smoke run of task 16 (8 cores, 16 GiB, 540 s) fits 0.10 USD; 600 s does not once
    the 200 MB output egress is counted; and the cumulative guard refuses as for a GPU."""
    rate = runner.usd_per_second("none", 8.0, 16.0)
    egress = runner.MAX_OUT_BYTES / 2**30 * runner.EGRESS_USD_PER_GIB
    worst = runner.worst_case_usd(1, 540, rate)
    per_case = (540 + runner.SCALEDOWN_S + runner.BOOT_ALLOWANCE_S) * rate + egress
    assert worst == pytest.approx(per_case + runner.IMAGE_BUILD_ALLOWANCE_USD)
    assert runner.check_budget(worst, 0.10, 0.09, 1.0) is None
    assert "--max-usd" in runner.check_budget(runner.worst_case_usd(1, 600, rate), 0.10, 0.09, 1.0)
    assert "--max-usd" in runner.check_budget(runner.worst_case_usd(3, 540, rate), 0.10, 0.09, 1.0)
    assert "--budget-usd" in runner.check_budget(worst, 0.10, 0.95, 1.0)


FAKE_PRICES = {"FAKE": 3.6}  # 0.001 USD/s of GPU, plus 2 cores and 8 GiB


def _fake_rate(runner):
    return runner.usd_per_second("FAKE", 2.0, 8.0, FAKE_PRICES)


def test_worst_case_uses_the_given_price_table(runner):
    rate = runner.usd_per_second("FAKE", 2.0, 8.0, FAKE_PRICES)
    assert rate > 0.001
    worst = runner.worst_case_usd(3, 100, rate, out_bytes=0)
    per_case = (100 + runner.SCALEDOWN_S + runner.BOOT_ALLOWANCE_S) * rate
    assert worst == pytest.approx(3 * per_case + runner.IMAGE_BUILD_ALLOWANCE_USD)
    with pytest.raises(ValueError):
        runner.usd_per_second("T4", 2.0, 8.0, FAKE_PRICES)  # not in the fake table


def test_guard_refuses_over_the_invocation_cap(runner):
    worst = runner.worst_case_usd(2, 300, _fake_rate(runner))  # ~0.66 USD
    refusal = runner.check_budget(worst, max_usd=0.5, spent=0.0, budget_usd=10.0)
    assert refusal is not None and "--max-usd" in refusal
    assert runner.check_budget(worst, max_usd=1.0, spent=0.0, budget_usd=10.0) is None


def test_guard_refuses_over_the_cumulative_budget(runner):
    worst = runner.worst_case_usd(1, 100, _fake_rate(runner))  # ~0.14 USD
    refusal = runner.check_budget(worst, max_usd=1.0, spent=0.9, budget_usd=1.0)
    assert refusal is not None and "--budget-usd" in refusal
    assert runner.check_budget(worst, max_usd=1.0, spent=0.5, budget_usd=1.0) is None


def test_guard_refuses_without_a_spend_record(runner, tmp_path):
    spent = runner.recorded_spend(tmp_path / "spend.jsonl", None)
    assert spent is None
    refusal = runner.check_budget(0.01, max_usd=1.0, spent=spent, budget_usd=1.0)
    assert refusal is not None and "--spent-usd" in refusal


def test_spend_file_accumulates_and_spent_usd_is_a_floor(runner, tmp_path):
    path = tmp_path / "modal" / "spend.jsonl"
    assert runner.recorded_spend(path, 0.03) == 0.03  # no file: the floor alone
    runner.append_spend(path, {"usd": 0.25, "complete": True})
    runner.append_spend(path, {"usd": 0.5, "complete": False})
    assert runner.recorded_spend(path, None) == pytest.approx(0.75)
    assert runner.recorded_spend(path, 0.03) == pytest.approx(0.75)  # a stale value cannot lower it
    assert runner.recorded_spend(path, 0.9) == 0.9


def test_repeating_a_command_with_the_same_spent_usd_hits_the_budget(runner, tmp_path):
    path = tmp_path / "spend.jsonl"
    worst = 0.37
    for _ in range(2):  # two runs pass and record their worst case (failed midway)
        spent = runner.recorded_spend(path, 0.03)
        assert runner.check_budget(worst, 0.4, spent, 1.0) is None
        runner.append_spend(path, {"usd": worst})
    spent = runner.recorded_spend(path, 0.03)
    assert "--budget-usd" in runner.check_budget(worst, 0.4, spent, 1.0)


@pytest.mark.parametrize("bad", ["NaN", "-0.5", "Infinity"])
def test_bad_spend_entries_are_refused(runner, tmp_path, bad):
    path = tmp_path / "spend.jsonl"
    path.write_text('{"usd": 0.1}\n{"usd": ' + bad + "}\n")
    with pytest.raises(ValueError, match="line 2"):
        runner.recorded_spend(path, None)


@pytest.mark.parametrize("bad", [float("nan"), -0.01, float("inf")])
def test_bad_spent_usd_is_refused(runner, tmp_path, bad):
    with pytest.raises(ValueError, match="--spent-usd"):
        runner.recorded_spend(tmp_path / "none.jsonl", bad)


def test_nan_limits_refuse(runner):
    nan = float("nan")
    assert runner.check_budget(0.1, nan, 0.0, 1.0) is not None
    assert runner.check_budget(0.1, 1.0, 0.0, nan) is not None
    assert runner.check_budget(nan, 1.0, 0.0, 1.0) is not None
    with pytest.raises(ValueError):
        runner.nonnegative_usd(nan, "--max-usd")


def _result(i):
    return {
        "args": ["x.py", str(i)], "returncode": 0, "wall_seconds": 1.0, "gpu_name": "fake",
        "json": {"i": i}, "stderr_tail": "", "task_id": "ta", "container_seconds": 10.0 + i,
    }  # fmt: skip


def test_a_failing_run_records_its_worst_case(runner, tmp_path):
    def failing_starmap(inputs):
        yield _result(0)
        raise RuntimeError("workspace is disabled")

    spend = tmp_path / "spend.jsonl"
    argvs = [["x.py", "0"], ["x.py", "1"]]
    with pytest.raises(RuntimeError):
        runner.run_and_record(failing_starmap, argvs, "T4", 1e-3, 0.25, tmp_path / "o", spend, "s")
    assert (tmp_path / "o" / "case-00.json").exists()
    (line,) = spend.read_text().splitlines()
    record = json.loads(line)
    assert record["complete"] is False and record["cases"] == 1
    assert record["usd"] == 0.25
    assert runner.recorded_spend(spend, None) == 0.25


def test_a_complete_run_records_its_billed_estimate(runner, tmp_path):
    spend = tmp_path / "spend.jsonl"
    argvs = [["x.py", "0"], ["x.py", "1"]]

    def starmap(inputs):
        assert inputs == [(a, "T4") for a in argvs]
        return [_result(0), _result(1)]

    results = runner.run_and_record(starmap, argvs, "T4", 1e-3, 0.25, tmp_path / "o", spend, "s")
    assert len(results) == 2
    record = json.loads(spend.read_text())
    assert record["complete"] is True
    assert record["usd"] == pytest.approx(runner.billed_seconds(results) * 1e-3)


def test_default_tag(runner):
    assert runner.default_tag(["-m", "trabec.cli", "p0", "run"]) == "trabec.cli"
    assert runner.default_tag(["-mtrabec.cli"]) == "trabec.cli"
    assert runner.default_tag(["tools/bench_solve.py", "--h", "3"]) == "bench_solve"


def test_requirements_are_pinned_to_the_lock(runner):
    exported = (
        "numpy==2.4.6 ; python_full_version < '3.12'\n"
        "numpy==2.5.5 ; python_full_version >= '3.12'\n"
        "# comment\n"
        "torch==2.16.0 ; sys_platform == 'darwin'\n"
        "torch==2.16.0+cpu ; sys_platform != 'darwin'\n"
        "pyyaml==6.0.5\n"
    )
    reqs, torch = runner.pinned_requirements(exported)
    assert torch == "torch==2.16.0"
    assert reqs == [
        "numpy==2.4.6 ; python_full_version < '3.12'",
        "numpy==2.5.5 ; python_full_version >= '3.12'",
        "pyyaml==6.0.5",
    ]
    with pytest.raises(ValueError):
        runner.pinned_requirements("torch==2.15.0\ntorch==2.16.0+cpu\n")


def test_a_spend_entry_without_usd_is_refused(runner, tmp_path):
    path = tmp_path / "spend.jsonl"
    path.write_text('{"usd": 0.1}\n{"gpu": "T4"}\n')
    with pytest.raises(ValueError, match="line 2.*'usd' key"):
        runner.recorded_spend(path, None)


def test_a_null_usd_is_refused(runner, tmp_path):
    path = tmp_path / "spend.jsonl"
    path.write_text('{"usd": null}\n')
    with pytest.raises(ValueError, match="line 1 usd"):
        runner.recorded_spend(path, None)


def test_the_runner_can_run_the_cli_profile(runner, tmp_path, capsys):
    from trabec import cli

    common = f"p0 profile problems/cantilever.yaml --out {tmp_path / 'p'} --device cpu"
    argv = runner.case_argv("-m trabec.cli", common, "--h 5 --max-iter 2")
    assert argv[:2] == ["-m", "trabec.cli"] and runner.default_tag(argv) == "trabec.cli"
    args = cli.build_parser().parse_args(argv[2:])
    assert (args.command, args.h, args.max_iter) == ("profile", 5.0, 2)
    # the case runs in the repository root, like /root/repo in the container
    with pytest.MonkeyPatch.context() as mp:
        mp.chdir(runner.ROOT)
        assert cli.main(argv[2:]) == 0
    result = runner.last_json(capsys.readouterr().out)  # what the runner keeps from stdout
    assert result["command"] == "profile" and 0.0 < result["solve_share"] < 1.0


def test_pytest_and_cli_entries_become_commands(runner):
    argv = runner.case_argv("-m pytest", "-m slow -rfE", "")
    assert argv == ["-m", "pytest", "-m", "slow", "-rfE"]
    assert runner.case_command(argv, python="py") == ["py", "-m", "pytest", "-m", "slow", "-rfE"]
    assert runner.default_tag(argv) == "pytest"
    argv = runner.case_argv(
        "-m trabec.cli", "p0 run problems/cantilever.yaml --out out/cant", "--h 6"
    )
    assert argv[:6] == ["-m", "trabec.cli", "p0", "run", "problems/cantilever.yaml", "--out"]
    assert argv[6:] == ["out/cant", "--h", "6"]
    cmds = [
        runner.case_command(runner.case_argv("-m trabec.cli", "p0 run p.yaml", c), python="py")
        for c in runner.split_cases("--h 6; --h 3")
    ]
    assert cmds == [
        ["py", "-m", "trabec.cli", "p0", "run", "p.yaml", "--h", "6"],
        ["py", "-m", "trabec.cli", "p0", "run", "p.yaml", "--h", "3"],
    ]


def test_case_env_passes_threads_and_src(runner):
    env = runner.case_env({"PATH": "/bin", "OMP_NUM_THREADS": "99"}, "/r", threads=8)
    assert env["OMP_NUM_THREADS"] == env["MKL_NUM_THREADS"] == env["TRABEC_THREADS"] == "8"
    assert env["OPENBLAS_NUM_THREADS"] == "8"
    assert env["PYTHONPATH"] == "/r/src" and env["PATH"] == "/bin"
    with pytest.raises(ValueError):
        runner.case_env({}, "/r", threads=0)


def test_outputs_are_collected_under_the_cap(runner, tmp_path):
    out = tmp_path / "out"
    (out / "sub").mkdir(parents=True)
    (out / "a.json").write_bytes(b"x" * 10)
    (out / "sub" / "b.pt").write_bytes(b"y" * 20)
    (out / "z.stl").write_bytes(b"z" * 30)
    files, skipped = runner.collect_outputs(out, max_bytes=35)
    assert files == {"a.json": b"x" * 10, "sub/b.pt": b"y" * 20}
    assert skipped == {"z.stl": 30}
    assert runner.collect_outputs(tmp_path / "missing", 100) == ({}, {})


def test_outputs_are_written_back_and_never_outside(runner, tmp_path):
    dest = tmp_path / "case-00"
    runner.write_outputs({"r.json": b"{}", "mesh/x.stl": b"solid"}, dest)
    assert (dest / "r.json").read_bytes() == b"{}"
    assert (dest / "mesh" / "x.stl").read_bytes() == b"solid"
    for bad in ("../evil", "/etc/evil", "a/../../evil", ""):
        with pytest.raises(ValueError):
            runner.write_outputs({bad: b"!"}, dest)
    assert not (tmp_path / "evil").exists()


def test_run_and_record_copies_outputs_back(runner, tmp_path):
    def starmap(inputs):
        r0 = {**_result(0), "outputs": {"res.json": b'{"c": 1}', "m/x.png": b"png"}}
        r1 = {**_result(1), "outputs": {}}
        return [r0, r1]

    out, spend = tmp_path / "o", tmp_path / "spend.jsonl"
    argvs = [["x.py", "0"], ["x.py", "1"]]
    results = runner.run_and_record(starmap, argvs, "none", 1e-3, 0.25, out, spend, "s")
    assert (out / "case-00" / "res.json").read_bytes() == b'{"c": 1}'
    assert (out / "case-00" / "m" / "x.png").read_bytes() == b"png"
    assert not (out / "case-01").exists()
    saved = json.loads((out / "case-00.json").read_text())  # sizes only, no bytes in the JSON
    assert saved["outputs"] == {"res.json": 8, "m/x.png": 3}
    assert results[0]["outputs"] == {"res.json": 8, "m/x.png": 3}
    record = json.loads(spend.read_text())
    egress = 11 / 2**30 * runner.EGRESS_USD_PER_GIB
    assert record["usd"] == pytest.approx(runner.billed_seconds(results) * 1e-3 + egress)


SCRIPT = """\
import json, os, pathlib, sys
pathlib.Path("out/sub").mkdir(parents=True, exist_ok=True)
pathlib.Path("out/sub/r.json").write_text(json.dumps(sys.argv[1:]))
print(json.dumps({"omp": os.environ["OMP_NUM_THREADS"], "rt": os.environ["TRABEC_THREADS"]}))
"""


def test_execute_runs_a_script_with_threads_record_and_outputs(runner, tmp_path):
    """The container-side function, run here: a fresh out/, thread env, the runtime record."""
    root = tmp_path / "repo"
    (root / "tools").mkdir(parents=True)
    (root / "src").symlink_to(PATH.parents[1] / "src")
    (root / "tools" / "w.py").write_text(SCRIPT)
    (root / "out").mkdir()
    (root / "out" / "stale.txt").write_text("from an earlier case")
    r = runner.execute(["tools/w.py", "--h", "6"], "none", 60, threads=3, root=root)
    assert r["returncode"] == 0, r["stderr_tail"]
    assert r["json"] == {"omp": "3", "rt": "3"}
    assert r["outputs"] == {"sub/r.json": b'["--h", "6"]'}  # stale.txt was cleared first
    assert r["runtime"]["threads"] == 3 and r["runtime"]["device"] == "cpu"
    assert {"torch", "python"} <= set(r["runtime"]) and r["gpu_name"] == "none"
    assert r["threads"] == 3 and r["outputs_skipped"] == {}


def test_tag_must_be_a_plain_name(runner):
    for ok in ("smoke-slow", "rerun-h1.5", "trabec.cli", "pytest"):
        assert runner.plain_tag(ok) == ok
    for bad in ("", "../x", "a/b", "/abs", "a\\b", "..", "x..y", ".hidden", "."):
        with pytest.raises(ValueError, match="--tag"):
            runner.plain_tag(bad)


Q4_COMMON = "p0 q4 problems/cantilever.yaml --out out/q4 --sigmas 15 30 --repeats 2"


def test_the_runner_builds_a_cli_q4_case(runner):
    from trabec import cli

    argv = runner.case_argv("-m trabec.cli", Q4_COMMON, "--h 5 --max-iter 2 --controls")
    cmd = runner.case_command(argv, python="py")
    assert cmd[:5] == ["py", "-m", "trabec.cli", "p0", "q4"]
    assert runner.default_tag(argv) == "trabec.cli"
    args = cli.build_parser().parse_args(argv[2:])
    assert args.command == "q4" and args.problem == Path("problems/cantilever.yaml")
    assert args.out == Path("out/q4")  # under out/, which the runner copies back
    assert (args.sigmas, args.repeats, args.h, args.max_iter) == ([15.0, 30.0], 2, 5.0, 2)
    assert args.controls and args.samples == 2000


@pytest.mark.slow
def test_execute_runs_a_cli_q4_case_and_returns_its_outputs(runner, tmp_path):
    """The container-side function on a real `-m trabec.cli p0 q4` case, here."""
    root = tmp_path / "repo"
    root.mkdir()
    for name in ("src", "problems"):
        (root / name).symlink_to(PATH.parents[1] / name)
    argv = runner.case_argv("-m trabec.cli", Q4_COMMON, "--h 5 --max-iter 2 --samples 50")
    r = runner.execute(argv, "none", 600, threads=2, root=root)
    assert r["returncode"] in (0, 3), r["stderr_tail"]  # 3: a coarse design was refused
    q4 = json.loads(r["outputs"]["q4/q4.json"])
    assert set(q4["sigmas"]) == {"15", "30"} and q4["runtime"]["threads"] == 2
    assert r["json"]["command"] == "q4" and r["json"]["runtime"] == q4["runtime"]


def test_upload_dirs_stay_inside_the_repository(runner, tmp_path):
    (tmp_path / "build" / "a").mkdir(parents=True)
    (tmp_path / "f.txt").write_text("x")
    assert runner.upload_dirs(None, tmp_path) == []
    assert runner.upload_dirs(" build/a , ", tmp_path) == ["build/a"]
    for bad in ("/etc", "../x", "build/../../x", "missing", "f.txt"):
        with pytest.raises(ValueError):
            runner.upload_dirs(bad, tmp_path)


def test_ledger_total_is_read_from_the_header(runner, tmp_path):
    path = tmp_path / "ledger.md"
    assert runner.ledger_spent(path) is None
    path.write_text("# Ledger\n\nModal spend so far: 3.2285 USD of 10.00 (P0: 3.2285 of 5)\n")
    assert runner.ledger_spent(path) == 3.2285
    path.write_text("# Ledger\n\nno total here\n")
    assert runner.ledger_spent(path) is None


def test_the_bump_and_the_budget_read_the_same_header_line(runner, tmp_path):
    # the first "Modal spend so far:" line is the header; one that does not parse is refused
    # by both, never skipped for a later line that does
    later = "Modal spend so far: 1.0000 USD of 10.00 (P1: 1.0000 of 5.00)\n"
    path = _ledger(tmp_path, header="Modal spend so far: 4.1228 USD of 10.00, reworded\n",
                   body=later)  # fmt: skip
    with pytest.raises(ValueError, match="ledger header"):
        runner.ledger_spent(path)
    with pytest.raises(ValueError, match="ledger header"):
        runner.append_ledger("- run", 0.01, "P1", path)
    assert path.read_text().endswith(later)
    # the phase list stays on the header's own line
    path = _ledger(tmp_path, header="Modal spend so far: 1.0000 USD of 10.00 (P1: 1.0000 of 5.00\n",
                   body="next line)\n")  # fmt: skip
    with pytest.raises(ValueError, match="ledger header"):
        runner.check_ledger("P1", path)
    assert runner.ledger_spent(runner.LEDGER) is not None  # the repository's own header parses


HEADER = (
    "Modal spend so far: 4.1228 USD of 10.00 (P0: 3.2375 of ~3.30; P1: 0.8527 of 5.00; P2: "
    "0.0326 of 3.00), as of 2026-12-22 ~02:15 KST; source: runner estimates at 2026-12-21 ~02:50"
    " UTC.\n"
)
NOW = datetime(2026, 12, 22, 3, 40, tzinfo=UTC)  # 12:40 KST


def _ledger(tmp_path, header=HEADER, body="| a | b |\n"):
    path = tmp_path / "ledger.md"
    path.write_text(f"# Ledger\n\nDone criteria first.\n{header}{body}")
    return path


def test_ledger_lines_go_to_the_end_of_their_section(runner, tmp_path):
    path = _ledger(tmp_path)
    runner.append_ledger("- one", 0.0, "P1", path)
    runner.append_ledger("- two", 0.0, "P1", path)
    text = path.read_text()
    assert text.split("\n", 4)[4].startswith("| a | b |\n\n## Remote test runs\n")
    assert text.endswith("PR.\n\n- one\n- two\n") and text.count("## Remote test runs") == 1
    path.write_text(text + "\n## Later\n\nkept\n")  # a section added after it
    runner.append_ledger("- three", 0.0, "P1", path)
    assert path.read_text().endswith("- one\n- two\n- three\n\n## Later\n\nkept\n")


def test_a_spend_line_bumps_the_header_total_and_its_phase(runner, tmp_path):
    path = _ledger(tmp_path)
    before = path.read_text()
    runner.append_ledger("- run", 0.01236, "P1", path, now=NOW)  # rounds to 0.0124
    after = path.read_text()
    header = (
        "Modal spend so far: 4.1352 USD of 10.00 (P0: 3.2375 of ~3.30; P1: 0.8651 of 5.00; P2: "
        "0.0326 of 3.00), as of 2026-12-22 ~12:40 KST; source: runner estimates at 2026-12-21 "
        "~02:50 UTC.\n"
    )
    assert after.startswith(before.replace(HEADER, header).rstrip("\n"))  # nothing else moved
    assert after.endswith("\n- run\n")
    assert runner.ledger_spent(path) == 4.1352
    h = runner.ledger_header(after)
    assert h["phases"] == {"P0": 3.2375, "P1": 0.8651, "P2": 0.0326}
    runner.append_ledger("- p2 run", 0.0003, "P2", path, now=NOW)
    assert runner.ledger_header(path.read_text())["phases"]["P2"] == 0.0329
    assert runner.ledger_spent(path) == 4.1355


def test_a_header_without_a_stamp_keeps_its_wording(runner, tmp_path):
    path = _ledger(
        tmp_path, header="Modal spend so far: 1.0000 USD of 10.00 (P1: 1.0000 of 5.00).\n"
    )
    runner.append_ledger("- run", 0.5, "P1", path, now=NOW)
    assert "Modal spend so far: 1.5000 USD of 10.00 (P1: 1.5000 of 5.00).\n" in path.read_text()


@pytest.mark.parametrize(
    "header, phase",
    [
        ("no total here\n", "P1"),  # no header line
        ("Modal spend so far: 4.1228 USD of 10.00, as of today\n", "P1"),  # no phase figures
        (HEADER, "P9"),  # the phase is not in the header
        (HEADER.replace("P1: 0.8527", "P1: lots"), "P1"),  # a figure that is not a number
        (HEADER.replace("as of 2026-12-22 ~02:15 KST", "as of 2026-12-22"), "P1"),  # no time
        (HEADER.replace("02:15 KST", "02:15 PST"), "P1"),  # a zone it cannot convert
    ],
)
def test_an_unparsable_header_writes_nothing(runner, tmp_path, header, phase):
    path = _ledger(tmp_path, header=header)
    before = path.read_text()
    with pytest.raises(ValueError, match="ledger header"):
        runner.append_ledger("- run", 0.01, phase, path, now=NOW)
    with pytest.raises(ValueError, match="ledger header"):
        runner.check_ledger(phase, path)  # what tools/test_remote.py asks before it starts
    assert path.read_text() == before
    with pytest.raises(ValueError, match="ledger"):
        runner.append_ledger("- run", 0.01, "P1", tmp_path / "missing.md", now=NOW)


def test_the_ledger_is_replaced_in_one_write(runner, tmp_path, monkeypatch):
    path = _ledger(tmp_path)
    before = path.read_text()
    calls = []

    def fail(src, dst):
        calls.append((Path(src), Path(dst)))
        raise OSError("disk full")

    monkeypatch.setattr(runner.os, "replace", fail)
    with pytest.raises(OSError):
        runner.append_ledger("- run", 0.01, "P1", path, now=NOW)
    ((src, dst),) = calls
    assert dst == path and src.parent == path.parent and src != path
    assert path.read_text() == before  # no temp left, only the lock file
    assert sorted(p.name for p in tmp_path.iterdir()) == [".ledger.md.lock", "ledger.md"]


def test_the_temp_file_reaches_the_disk_before_the_rename(runner, tmp_path, monkeypatch):
    path = _ledger(tmp_path)
    order = []
    fsync, replace = runner.os.fsync, runner.os.replace

    def synced(fd):
        order.append(("fsync", Path(f"/proc/self/fd/{fd}").resolve().name))
        fsync(fd)

    def renamed(src, dst):
        order.append(("replace", Path(src).name))
        replace(src, dst)

    monkeypatch.setattr(runner.os, "fsync", synced)
    monkeypatch.setattr(runner.os, "replace", renamed)
    runner.append_ledger("- run", 0.01, "P1", path, now=NOW)
    ((_, tmp),) = [o for o in order if o[0] == "replace"]
    assert order == [("fsync", tmp), ("replace", tmp)] and path.read_text().endswith("- run\n")


def test_concurrent_appends_both_land(runner, tmp_path, monkeypatch):
    # two runs in one worktree: without the lock both read the old ledger and the second
    # replace drops the first run's line and bump
    path = _ledger(tmp_path)
    slow = runner.with_test_line

    def with_test_line(text, line):
        time.sleep(0.3)  # widen the read-modify-replace window
        return slow(text, line)

    monkeypatch.setattr(runner, "with_test_line", with_test_line)
    runs = [
        threading.Thread(target=runner.append_ledger, args=(f"- run {k}", 0.01, "P1", path))
        for k in range(2)
    ]
    for t in runs:
        t.start()
    for t in runs:
        t.join()
    text = path.read_text()
    assert "- run 0\n" in text and "- run 1\n" in text
    assert runner.ledger_spent(path) == 4.1428
    assert runner.ledger_header(text)["phases"]["P1"] == 0.8727
    assert sorted(p.name for p in tmp_path.iterdir()) == [".ledger.md.lock", "ledger.md"]


def test_the_repository_ledger_header_adds_up(runner):
    # the guard: the header's phase figures sum to its total (not the itemised lines, which
    # trail the header by a documented 0.2201 USD)
    h = runner.ledger_header(runner.LEDGER.read_text())
    assert set(h["phases"]) >= {"P0", "P1", "P2"}
    assert sum(h["phases"].values()) == pytest.approx(h["usd"], abs=1e-6)  # under 1 unit at 4 dp
    runner.check_ledger("P1", runner.LEDGER)  # the default --phase can be charged


def test_remote_pytest_runs_in_parallel_unless_told_otherwise(runner):
    assert runner.pytest_argv('-q -m "not slow"') == ["-m", "pytest", "-n", "auto", "-q", "-m",
                                                      "not slow"]  # fmt: skip
    assert runner.pytest_argv("-n 4 tests/fem") == ["-m", "pytest", "-n", "4", "tests/fem"]
    assert runner.pytest_argv("-n0") == ["-m", "pytest", "-n0"]
    assert runner.pytest_argv("--numprocesses=2") == ["-m", "pytest", "--numprocesses=2"]


def test_pytest_env_sets_the_worker_count_and_one_thread(runner):
    env = runner.pytest_env({"A": "1"}, "/r", 16)
    assert env["PYTEST_XDIST_AUTO_NUM_WORKERS"] == "16" and env["A"] == "1"
    assert env["OMP_NUM_THREADS"] == env["TRABEC_THREADS"] == "1"
    for bad in (0, -1, True, 1.5):
        with pytest.raises(ValueError, match="workers"):
            runner.pytest_env({}, "/r", bad)


def test_pytest_summary_is_the_last_rule_line(runner):
    lines = [
        "=== 3 failed in 1.0s ===\n",
        "....\n",
        "== 1031 passed, 8 skipped in 95.31s (0:01:35) ==\n",
    ]
    assert runner.pytest_summary(lines) == "1031 passed, 8 skipped in 95.31s (0:01:35)"
    assert runner.pytest_summary(["no summary\n"]) is None
    quiet = ["10 failed, 1095 passed, 43 skipped in 391.22s (0:06:31)\n", "Stopping app\n"]
    assert runner.pytest_summary(quiet) == "10 failed, 1095 passed, 43 skipped in 391.22s (0:06:31)"
    assert runner.pytest_summary(["1 passed in 0.10s\n", "1 passed in 2s\n"]) == "1 passed in 2s"


def test_stream_command_yields_lines_then_a_record(runner, tmp_path):
    code = "import sys; print('a', flush=True); print('b', file=sys.stderr); sys.exit(3)"
    items = list(runner.stream_command([sys.executable, "-c", code], 60, {}, tmp_path))
    assert items[:-1] == ["a\n", "b\n"]
    final = items[-1]
    assert final["returncode"] == 3 and final["wall_seconds"] > 0 and final["args"][0] == "-c"


def test_stream_command_kills_a_run_at_its_timeout(runner, tmp_path):
    code = "import time; print('started', flush=True); time.sleep(60)"
    items = list(runner.stream_command([sys.executable, "-c", code], 0.5, {}, tmp_path))
    assert items[0] == "started\n" and items[-2].startswith("timed out")
    assert items[-1]["returncode"] is None and items[-1]["wall_seconds"] < 30


def _stream_and_record(runner, tmp_path, stream, header=HEADER):
    _ledger(tmp_path, header=header)
    echoed = []
    out = runner.stream_and_record(
        stream, 0.0002, 0.08, tmp_path / "out", tmp_path / "spend.jsonl", "20261222T000000Z",
        ledger=tmp_path / "ledger.md", phase="P1", echo=echoed.append,
        args=["-m", "pytest", "-n", "auto"], cpu=8.0, memory_gib=16.0, workers=16,
    )  # fmt: skip
    return out, echoed


def test_a_streamed_run_records_its_spend_log_and_ledger_line(runner, tmp_path):
    final = {"returncode": 0, "wall_seconds": 90.0, "container_seconds": 100.0, "task_id": "t"}
    stream = iter(["..\n", "== 2 passed in 90.00s ==\n", final])
    (got, record), echoed = _stream_and_record(runner, tmp_path, stream)
    assert got == final and echoed == ["..\n", "== 2 passed in 90.00s ==\n"]
    billed = 100.0 + runner.SCALEDOWN_S + runner.BOOT_ALLOWANCE_S
    assert record["complete"] and record["usd"] == pytest.approx(billed * 0.0002)
    assert json.loads((tmp_path / "spend.jsonl").read_text())["usd"] == record["usd"]
    assert (tmp_path / "out" / "stdout.txt").read_text().endswith("2 passed in 90.00s ==\n")
    summary = json.loads((tmp_path / "out" / "summary.json").read_text())
    assert summary["pytest_summary"] == "2 passed in 90.00s" and summary["phase"] == "P1"
    line = (tmp_path / "ledger.md").read_text().splitlines()[-1]
    assert line.startswith("- 20261222T000000Z, P1, remote tests `-m pytest -n auto` on 8 cores")
    assert "rc 0" in line and "2 passed in 90.00s" in line and f"{record['usd']:.4f} USD" in line
    assert runner.ledger_spent(tmp_path / "ledger.md") == round(4.1228 + record["usd"], 4)


def test_a_broken_stream_records_its_worst_case(runner, tmp_path):
    def stream():
        yield "..\n"
        raise ConnectionError("lost")

    with pytest.raises(ConnectionError):
        _stream_and_record(runner, tmp_path, stream())
    record = json.loads((tmp_path / "spend.jsonl").read_text())
    assert record["usd"] == 0.08 and record["complete"] is False
    assert "did not finish" in (tmp_path / "ledger.md").read_text()
    assert runner.ledger_spent(tmp_path / "ledger.md") == pytest.approx(4.1228 + 0.08)


def test_a_ledger_refused_after_the_run_prints_the_line_to_add(runner, tmp_path, capsys):
    # the ledger was edited between check_ledger and the end of a paid run
    final = {"returncode": 0, "wall_seconds": 9.0, "container_seconds": 10.0, "task_id": "t"}
    (got, record), _ = _stream_and_record(runner, tmp_path, iter([final]), header="reworded\n")
    err = capsys.readouterr().err
    assert got == final and "ledger header" in record["ledger_error"]
    assert "by hand" in err and f"{record['usd']:.4f} USD" in err and "- 20261222T000000Z" in err
    assert json.loads((tmp_path / "spend.jsonl").read_text())["usd"] == record["usd"]

    def stream():
        yield "..\n"
        raise ConnectionError("lost")

    with pytest.raises(ConnectionError):  # the run's own error is not hidden
        _stream_and_record(runner, tmp_path, stream(), header="reworded\n")
    assert "by hand" in capsys.readouterr().err


def test_the_container_gets_what_the_tests_read(runner):
    # the suite reads these at test time (experiments/p05/prereg.yaml, the ledger's header,
    # docs/results, dashboard/ for tests/dashboard); a missing one fails only on Modal
    for name in runner.REPO_DIRS:
        assert (runner.ROOT / name).is_dir(), name
    for name in runner.REPO_FILES:
        assert (runner.ROOT / name).is_file(), name
    assert {"dashboard", "docs", "experiments", "tests"} <= set(runner.REPO_DIRS)
