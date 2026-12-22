"""Run the test suite (or any pytest arguments) on a Modal CPU container with `-n auto`.

    uv run --extra cloud python tools/test_remote.py                 # the fast suite
    uv run --extra cloud python tools/test_remote.py -- -m slow -rfE # any pytest arguments
    uv run --extra cloud python tools/test_remote.py -- tests/fem -q

The current worktree (src/trabec, problems, tools, tests, cloud, dashboard, pyproject.toml) is
uploaded, pytest runs in one container of `--cpu` physical cores (default 8) with `-n auto` = one
xdist worker per physical core (one thread each; on a 16-thread host 16 workers ran slower than 8,
the FEM tests are memory-bound), and its output streams back line by line. The script
exits with pytest's return code (124 when the run hits `--timeout`).

Spend: before starting, the worst case (the container running into `--timeout`, plus an image
build) must fit `--max-usd` (this call, default 0.10) and recorded spend plus it must fit
`--budget-usd` (cumulative, default 10.00, the total Modal cap). Recorded spend is the largest
of `--spent-usd`, the "Modal spend so far" header of docs/ledger.md and this worktree's
build/modal/spend.jsonl. Every call, finished or not, appends one line to that spend file and
one to the "Remote test runs" section of docs/ledger.md (`--no-ledger` skips the latter), adding
its cost to the header's total and `--phase` figure in the same write (a header that does not
parse stops the call before it starts), and keeps the log and a summary in
build/modal/pytest-<UTC time>/.
"""

from __future__ import annotations

import argparse
import shlex
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def parse(argv: list[str]) -> tuple[argparse.Namespace, str]:
    """(options, pytest arguments as one string): pytest's come after `--`, else the fast
    suite."""
    from modal_p0 import DEFAULT_MAX_USD, DEFAULT_TEST_ARGS, TEST_BUDGET_USD, TEST_TIMEOUT_S

    ours, rest = argv, None
    if "--" in argv:
        ours, rest = argv[: argv.index("--")], argv[argv.index("--") + 1 :]
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--cpu", type=float, default=8.0, help="physical cores (2 vCPUs each)")
    p.add_argument("--memory-gib", type=float, default=16.0)
    p.add_argument("--workers", type=int, default=0, help="xdist workers (0: one per core)")
    p.add_argument("--timeout", type=int, default=TEST_TIMEOUT_S, help="seconds")
    p.add_argument("--max-usd", type=float, default=DEFAULT_MAX_USD)
    p.add_argument("--budget-usd", type=float, default=TEST_BUDGET_USD)
    p.add_argument("--spent-usd", type=float, default=None, help="floor; default: the ledger's")
    p.add_argument("--phase", default="P1", help="phase the spend is charged to")
    p.add_argument("--no-ledger", action="store_true", help="no line in docs/ledger.md")
    args = p.parse_args(ours)
    return args, DEFAULT_TEST_ARGS if rest is None else shlex.join(rest)


def main(argv: list[str]) -> int:
    sys.path.insert(0, str(ROOT / "cloud"))
    import modal_p0 as runner

    args, pytest_args = parse(argv)
    if runner.modal is None:
        print("modal is not installed: run with `uv run --extra cloud python ...`", file=sys.stderr)
        return 2
    import modal

    try:
        if not 20 < args.timeout <= runner.MAX_TIMEOUT_S:
            raise ValueError(f"--timeout must be in (20, {runner.MAX_TIMEOUT_S}] s")
        cores, gib = runner.resources(runner.CPU_ONLY, args.cpu, args.memory_gib)
        workers = args.workers or max(1, int(cores))
        runner.pytest_env({}, runner.REMOTE_ROOT, workers)  # validates workers
        for value, what in ((args.max_usd, "--max-usd"), (args.budget_usd, "--budget-usd")):
            runner.nonnegative_usd(value, what)
        if not args.no_ledger:
            runner.check_ledger(args.phase)  # its line and header bump must land after the run
        floors = [v for v in (args.spent_usd, runner.ledger_spent()) if v is not None]
        spent = runner.recorded_spend(runner.SPEND_FILE, max(floors) if floors else None)
    except ValueError as exc:
        print(f"{exc}; not started", file=sys.stderr)
        return 2
    rate = runner.usd_per_second(runner.CPU_ONLY, cores, gib)
    worst = runner.worst_case_usd(1, args.timeout, rate, runner.TEST_STDOUT_BYTES)
    argv_remote = runner.pytest_argv(pytest_args)
    print(
        f"python {shlex.join(argv_remote)} on {cores:g} cores, {gib:g} GiB, {workers} workers, "
        f"{rate * 3600:.4f} USD/h; worst case {worst:.4f} USD; recorded spend {spent} USD, "
        f"budget {args.budget_usd} USD"
    )
    if (refusal := runner.check_budget(worst, args.max_usd, spent, args.budget_usd)) is not None:
        print(f"{refusal}; not started", file=sys.stderr)
        return 2
    # Request = limit for CPU and memory: Modal bills the larger of request and use. pytest
    # stops 20 s before Modal's timeout, so its output and the final record come back.
    fn = runner.run_tests.with_options(
        cpu=(cores, cores), memory=(int(gib * 1024), int(gib * 1024)), timeout=args.timeout
    )
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out_dir = runner.SPEND_FILE.parent / f"pytest-{stamp}"
    with modal.enable_output(), runner.app.run():
        final, record = runner.stream_and_record(
            fn.remote_gen(argv_remote, args.timeout - 20, workers),
            rate, worst, out_dir, runner.SPEND_FILE, stamp,
            ledger=None if args.no_ledger else runner.LEDGER, phase=args.phase,
            args=argv_remote, cpu=cores, memory_gib=gib, workers=workers,
        )  # fmt: skip
    print(f"{record['usd']:.4f} USD (estimate) -> {out_dir}")
    if final is None:
        return 1
    code = runner.TIMEOUT_EXIT if final["returncode"] is None else final["returncode"]
    return code or (1 if "ledger_error" in record else 0)  # the line printed above, by hand


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
