"""Run a repository script or module with arguments on Modal, one case per input, on a GPU or on
CPU only.

    modal run cloud/modal_p0.py --entry tools/bench_solve.py \
        --common "problems/<problem>.yaml --device cuda" \
        --cases "--h 6 --precond jacobi; --h 6 --precond mg" --gpu T4 --timeout 300 --max-usd 0.15
    modal run cloud/modal_p0.py --entry "-m pytest" --common "-m slow -rfE" --gpu none --cpu 8 \
        --timeout 540 --spent-usd <ledger total>
    modal run cloud/modal_p0.py --entry "-m trabec.cli" --common "p0 run ... --out out/run" \
        --gpu none --spent-usd <ledger total>

Each case runs `python <entry> <common> <case>` in /root/repo of the container (`src/` on
PYTHONPATH). `REPO_DIRS` (src/trabec, problems, tools, tests, cloud, dashboard, experiments, docs:
the suite reads the ledger and docs/results) and `REPO_FILES` (pyproject.toml, where pytest reads
its settings) are added at run time with
`add_local_dir`, so the image only holds dependencies. Results go to build/modal/<tag>-<UTC time>/
(one JSON per case plus summary.json): stdout, a stderr tail, the last stdout line parsed as JSON
when it is JSON, the in-container wall seconds, the GPU name, the CPU model and the record
`trabec.runtime.configure(threads=...)` returns in the case's environment.

Inputs beyond those: `TRABEC_MODAL_UPLOAD="<dir>[,<dir>...]"` in the environment of `modal run`
adds each repository-relative directory (e.g. an earlier run's outputs under build/modal/, for
`trabec p0 q4 --design-cache`) at the same relative path in /root/repo; a path outside the
repository, or not a directory, stops the run before it starts.

Outputs: each case starts with an empty `out/` in /root/repo; files it writes there (JSON, PT,
PNG, STL, ...) come back into build/modal/<tag>-<UTC time>/case-<i>/, at most MAX_OUT_BYTES
(200 MB) per case in path order. Files past the cap stay behind; their sizes are listed under
`outputs_skipped` in the case JSON.

Live relay, only when some case passes `--live` (`trabec p0 run ... --live`; `--no-live` turns it
off even then; without it nothing changes, every input stays (argv, gpu)): the entrypoint makes an
ephemeral `modal.Queue` and passes it with each case's index. While a case runs, a thread in its
container (`LiveRelay`) sends every `out/**/live/` folder the case writes (see `trabec.viz.live`)
through it, at most every 0.25 s, the density in parts under Modal's 1 MiB item cap (a failed
send is retried at the next poll; the thread ends with its case); a local thread (`LiveDrain`
into `LiveSink`) writes the same files under
build/modal/<tag>-<UTC time>/case-<i>/<same path>/live/ as they come, so the dashboard shows the
run while the call is still going. The relay changes nothing else: the cost guard, the spend
record and the returned outputs are the same (the returned live/ files replace the relayed ones).
Any relay failure (no queue, a full or gone queue, a bad message) is reported once on stderr and
frames are dropped; the case runs on unaffected.

Resources: `--gpu none` runs on a CPU-only container with `--cpu` physical cores (default 8) and
`--memory-gib` (default 16); with a GPU the defaults stay 2 cores and 8 GiB. Request and limit are
equal, so Modal cannot bill more CPU or memory than requested (it bills the larger of request and
use, and its default CPU limit is the request plus 16 cores). `--threads` (default: the cores)
sets OMP_NUM_THREADS, MKL_NUM_THREADS, OPENBLAS_NUM_THREADS and TRABEC_THREADS of every case
(tests/conftest.py reads the last). `--max-containers` (default 4) bounds how many containers run
at once.

Cost control: ephemeral `modal run` only (no deploy, no schedule, no keep-warm), a short
scaledown window and a per-input timeout (at most 15 min). Before starting, `check_budget` takes
the worst case (every case running into its timeout in its own container and returning the full
output cap, plus an image-build allowance) and refuses when it exceeds `--max-usd` (this
invocation) or when recorded spend plus it exceeds `--budget-usd` (cumulative; default 1.0 USD,
the P0 Modal budget).

Recorded spend: build/modal/spend.jsonl, one JSON object per line with a `usd` field; the runner
appends one line per invocation (when it fails midway, with `"complete": false` and the worst case
as `usd`, since the billed time is then unknown). Recorded spend is the larger of the file's
total and `--spent-usd`, a floor: pass the ledger's current "Modal spend so far" (the file is
local and git-ignored, so a fresh checkout has none). A stale or low `--spent-usd` therefore
never hides runs the file holds. With neither the file nor `--spent-usd` the runner refuses;
negative or non-finite amounts (file entries or arguments) are refused too. The file excludes
image-build CPU and is read before the run starts, so two invocations started at the same time
each pass on their own: single-operator use only. docs/ledger.md stays the record of spend.

The billed-time estimate printed at the end counts each container from its import to its last
result plus the scaledown window and a boot allowance, and the egress of the returned outputs; it
is an estimate, Modal's billing report is the record. An image build (first run, or after a
dependency change) is billed as CPU time (~0.004 USD on 2026-12-20); the worst case adds
`IMAGE_BUILD_ALLOWANCE_USD` for it, the estimate does not.

Container dependencies are pinned to uv.lock (`uv export`), the dev group (pytest) included;
torch at the lock's version, from the CUDA index on the GPU image and from the CPU index (the
lock's own build) on the CPU image. `modal run` builds both images, each once while the lock is
unchanged.

Test suites: `tools/test_remote.py` runs pytest (with `-n auto`) through `run_tests`, a generator
function on the CPU image that streams pytest's output line by line; see that script. `dashboard/`
is uploaded with the rest, so the dashboard tests run in the container too.

Importable without `modal` (CI has no Modal): the app is then not defined, the helpers are.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import math
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path, PurePosixPath

try:
    import modal
except ImportError:  # CI and plain test runs
    modal = None

APP_NAME = "trabec-p0"
ROOT = Path(__file__).resolve().parents[1]
REMOTE_ROOT = "/root/repo"
TORCH_INDEX = "https://download.pytorch.org/whl/cu132"  # sm_75 (T4) and newer
TORCH_INDEX_CPU = "https://download.pytorch.org/whl/cpu"  # the index uv.lock resolves torch from
CPU_ONLY = "none"  # --gpu value of a CPU-only container
DEFAULT_CPU_CORES = 8.0  # physical cores (2 vCPU each) with --gpu none
DEFAULT_CPU_MEMORY_GIB = 16.0
GPU_CPU_CORES = 2.0  # reserved next to a GPU
GPU_MEMORY_GIB = 8.0
MIN_CORES = 0.125  # Modal's per-container minimum
MIN_MEMORY_GIB = 0.125
MAX_OUT_BYTES = 200 * 10**6  # outputs copied back per case
MAX_TIMEOUT_S = 15 * 60
DEFAULT_TIMEOUT_S = 10 * 60
SCALEDOWN_S = 2  # idle containers are billed; release them at once
BOOT_ALLOWANCE_S = 15.0  # billed container time before this module is imported (estimate)
IMAGE_BUILD_ALLOWANCE_USD = 0.01  # CPU of one image build (0.004 USD measured on 2026-12-20)
DEFAULT_MAX_USD = 0.10  # per invocation
DEFAULT_BUDGET_USD = 1.0  # cumulative: the P0 Modal budget in CLAUDE.md
SPEND_FILE = ROOT / "build" / "modal" / "spend.jsonl"
# USD per hour from `modal billing rates` on 2026-12-20, matching https://modal.com/pricing that
# day (per second: CPU 0.0000131 per physical core, memory 0.00000222 per GiB, T4 0.000150);
# CPU and memory are billed on top of a GPU.
GPU_USD_PER_H = {
    "T4": 0.54,
    "L4": 0.74,
    "A10G": 0.99,
    "L40S": 1.99,
    "A100-40GB": 2.19,
    "A100-80GB": 2.69,
    "H100": 4.29,
}
CPU_USD_PER_CORE_H = 0.0473
MEMORY_USD_PER_GIB_H = 0.008
EGRESS_USD_PER_GIB = 0.04
_CONTAINER_T0 = time.time()  # in the container: when this module was imported


UPLOAD_ENV = "TRABEC_MODAL_UPLOAD"
# What every container gets of the repository: what the code and the test suite read. No .git:
# `trabec.cli.code_version` then reports git and git_dirty as None.
REPO_DIRS = (
    "src/trabec",
    "problems",
    "tools",
    "tests",
    "cloud",
    "dashboard",
    "experiments",
    "docs",
)
REPO_FILES = ("pyproject.toml",)


LEDGER = ROOT / "docs" / "ledger.md"
LEDGER_TEST_HEADING = "## Remote test runs"
LEDGER_TEST_NOTE = (
    "One line per `tools/test_remote.py` call (runner estimates). The script adds each line's\n"
    "cost to the header's total and phase figure in the same write; a spend line added by hand\n"
    "updates the header in the same PR."
)
_NUM = r"[0-9]+(?:\.[0-9]+)?"
# The header is the first line that starts with "Modal spend so far:"; the whole line must match
# LEDGER_HEADER_LINE, for the bump and for the budget read alike.
LEDGER_HEADER_START = re.compile(r"^Modal spend so far:.*$", re.M)
LEDGER_HEADER_LINE = re.compile(
    rf"(?P<lead>Modal spend so far: )(?P<usd>{_NUM})(?P<cap> USD of ~?{_NUM} )"
    r"\((?P<phases>[^)]*)\)(?P<rest>.*)"
)
LEDGER_PHASE = re.compile(rf"(?P<name>[A-Za-z0-9_-]+): (?P<usd>{_NUM})(?P<cap> of ~?{_NUM})")
LEDGER_STAMP_AT = re.compile(r"\bas of\b")  # the first one after the phases is the stamp
LEDGER_STAMP = re.compile(r"as of (\d{4}-\d{2}-\d{2}) (~?)(\d{1,2}:\d{2}) (KST|UTC)\b")
_ZONES = {"KST": timezone(timedelta(hours=9)), "UTC": UTC}
TEST_TIMEOUT_S = 9 * 60
TEST_BUDGET_USD = 10.0  # cumulative: the total Modal cap in CLAUDE.md
TEST_STDOUT_BYTES = 10**7  # egress allowance for a streamed pytest log in the worst case
DEFAULT_TEST_ARGS = '-q -m "not slow" -rfE --durations=10'
TIMEOUT_EXIT = 124  # exit code of a remote run that ran into its timeout (as timeout(1))


def ledger_spent(path: Path = LEDGER) -> float | None:
    """The ledger header's total (`ledger_header`), or None when the file or a "Modal spend so
    far:" line is missing; ValueError when that line does not parse."""
    if not path.exists():
        return None
    text = path.read_text()
    return ledger_header(text)["usd"] if LEDGER_HEADER_START.search(text) else None


def ledger_header(text: str) -> dict:
    """The ledger's "Modal spend so far: <x> USD of <cap> (P0: <a> of <cap>; ...)" line as
    {usd, phases: {name: usd}, match}; ValueError when it is missing or a figure does not parse."""
    shape = "'Modal spend so far: <x> USD of <cap> (<phase>: <y> of <cap>; ...)<rest>'"
    line = LEDGER_HEADER_START.search(text)
    if line is None:
        raise ValueError(f"ledger header: no line {shape}")
    m = LEDGER_HEADER_LINE.fullmatch(text, line.start(), line.end())
    if m is None:
        raise ValueError(f"ledger header: {line[0][:80]!r}... is not {shape}")
    parts = [p.strip() for p in m["phases"].split(";")]
    found = [LEDGER_PHASE.fullmatch(p) for p in parts]
    if any(f is None for f in found):
        bad = next(p for p, f in zip(parts, found, strict=True) if f is None)
        raise ValueError(f"ledger header: phase figure {bad!r} is not '<phase>: <usd> of <cap>'")
    return {"usd": float(m["usd"]), "phases": {f["name"]: float(f["usd"]) for f in found},
            "match": m}  # fmt: skip


def bump_ledger_header(text: str, usd: float, phase: str, now: datetime | None = None) -> str:
    """`text` with `usd` (rounded to 4 decimals) added to the header's total and to `phase`'s
    figure, and its "as of" stamp, if any, set to `now`; nothing else changes. ValueError when
    the header does not parse, does not name `phase`, or has an "as of" that is not
    "as of YYYY-MM-DD [~]HH:MM KST|UTC" (it would go stale while the figures move)."""
    h = ledger_header(text)
    if phase not in h["phases"]:
        raise ValueError(f"ledger header: no {phase} figure (has {', '.join(h['phases'])})")
    m, usd = h["match"], round(usd, 4)

    def bump(f: re.Match) -> str:
        if f["name"] != phase:
            return f[0]
        return f"{phase}: {round(float(f['usd']) + usd, 4):.4f}{f['cap']}"

    phases = LEDGER_PHASE.sub(bump, m["phases"])
    now = now or datetime.now(UTC)

    def stamp(s: re.Match) -> str:
        t = now.astimezone(_ZONES[s[4]])
        return f"as of {t:%Y-%m-%d} {s[2]}{t:%H:%M} {s[4]}"

    rest = m["rest"]
    if (at := LEDGER_STAMP_AT.search(rest)) is not None:
        if (s := LEDGER_STAMP.match(rest, at.start())) is None:
            raise ValueError(
                f"ledger header: stamp {rest[at.start() : at.start() + 30]!r} is not "
                "'as of YYYY-MM-DD [~]HH:MM KST|UTC'"
            )
        rest = rest[: s.start()] + stamp(s) + rest[s.end() :]
    line = f"{m['lead']}{round(h['usd'] + usd, 4):.4f}{m['cap']}({phases}){rest}"
    return text[: m.start()] + line + text[m.end() :]


def with_test_line(text: str, line: str) -> str:
    """`text` with `line` at the end of the LEDGER_TEST_HEADING section, the section created at
    the end when it is missing."""
    lines = text.splitlines()
    if LEDGER_TEST_HEADING not in lines:
        lines += ["", LEDGER_TEST_HEADING, "", *LEDGER_TEST_NOTE.splitlines(), ""]
    start = lines.index(LEDGER_TEST_HEADING)
    end = next((k for k in range(start + 1, len(lines)) if lines[k].startswith("#")), len(lines))
    body = lines[start + 1 : end]
    while body and not body[-1].strip():
        body.pop()
    if body and not body[-1].startswith("- "):
        body.append("")  # a blank line after the note, before the first entry
    tail = ["", *lines[end:]] if end < len(lines) else []
    return "\n".join([*lines[: start + 1], *body, line, *tail]) + "\n"


def _read_ledger(path: Path) -> str:
    try:
        return path.read_text()
    except OSError as exc:
        raise ValueError(f"ledger header: cannot read {path}: {exc}") from exc


def check_ledger(phase: str, path: Path = LEDGER) -> None:
    """ValueError unless a spend line charged to `phase` could be appended to `path` (checked
    before a paid run, so the run's line is not refused after the money is spent)."""
    bump_ledger_header(_read_ledger(path), 0.0, phase)


def append_ledger(
    line: str, usd: float, phase: str, path: Path = LEDGER, now: datetime | None = None
) -> None:
    """Append the spend `line` to the ledger's LEDGER_TEST_HEADING section and add its `usd` to
    the header's total and `phase` figure, in one write (a temp file, synced, then a rename),
    holding an exclusive lock on `.<name>.lock` next to the ledger from the read to the rename
    so two runs in one worktree cannot drop each other's line. The only way code adds a spend
    line: ValueError, and no write, when the header does not parse."""
    lock = path.with_name(f".{path.name}.lock")
    with lock.open("a") as held:
        fcntl.flock(held, fcntl.LOCK_EX)  # released when `held` closes
        text = bump_ledger_header(_read_ledger(path), usd, phase, now)
        text = with_test_line(text, line)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        try:
            with tmp.open("w") as f:
                f.write(text)
                f.flush()
                os.fsync(f.fileno())  # on disk before the rename, so a power loss cannot empty it
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def pytest_argv(args: str) -> list[str]:
    """argv after `python` for a remote pytest run: `-n auto` unless `args` sets -n itself."""
    extra = shlex.split(args)
    sets_n = any(a == "-n" or a.startswith(("-n", "--numprocesses")) for a in extra)
    return ["-m", "pytest", *([] if sets_n else ["-n", "auto"]), *extra]


_SUMMARY = re.compile(r"^(?:\d+ \w+|no tests ran)\b.* in [0-9.]+s\b")


def pytest_summary(lines: Iterable[str]) -> str | None:
    """pytest's last "N passed, ... in T s" line (without '=' rules, which -q leaves out), or
    None."""
    found = None
    for line in lines:
        text = line.strip().strip("=").strip()
        if _SUMMARY.match(text):
            found = text
    return found


def stream_command(
    cmd: list[str], timeout_s: float, env: Mapping[str, str], cwd: str | Path
) -> Iterator[str | dict]:
    """Run `cmd`, yield its merged stdout and stderr line by line, then one dict: returncode
    (None after `timeout_s`, when the process is killed), wall_seconds, container_seconds,
    task_id and cpu_model."""
    t = time.perf_counter()
    p = subprocess.Popen(
        cmd, cwd=cwd, env=dict(env), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, bufsize=1,
    )  # fmt: skip
    expired = threading.Event()

    def _kill():
        expired.set()
        p.kill()

    timer = threading.Timer(timeout_s, _kill)
    timer.start()
    try:
        yield from p.stdout
        code = p.wait()
    finally:
        timer.cancel()
        if p.poll() is None:
            p.kill()
            p.wait()
    if expired.is_set():
        yield f"timed out after {timeout_s} s\n"
    yield {
        "args": cmd[1:],
        "returncode": None if expired.is_set() else code,
        "wall_seconds": time.perf_counter() - t,
        "container_seconds": time.time() - _CONTAINER_T0,
        "task_id": os.environ.get("MODAL_TASK_ID"),
        "cpu_model": _cpu_model(),
    }


def pytest_env(base: Mapping[str, str], root: str | Path, workers: int) -> dict[str, str]:
    """Environment of a remote pytest run: one thread per process (tests/conftest.py pins each
    xdist worker) and `-n auto` = `workers`, since the container's CPU count is the host's."""
    if isinstance(workers, bool) or not isinstance(workers, int) or workers < 1:
        raise ValueError(f"workers must be a positive int, got {workers!r}")
    return {**case_env(base, root, 1), "PYTEST_XDIST_AUTO_NUM_WORKERS": str(workers)}


def stream_and_record(
    stream: Iterable[str | dict],
    rate: float,
    worst: float,
    out_dir: Path,
    spend_file: Path,
    stamp: str,
    ledger: Path | None,
    phase: str,
    echo: Callable[[str], object] = lambda s: print(s, end="", flush=True),
    **fields,
) -> tuple[dict | None, dict]:
    """Echo a `stream_command` stream, keep its log in out_dir/stdout.txt, and, whether or not
    the stream ends, append the spend record to `spend_file` and a line to `ledger` (None: no
    ledger line). Returns (the final dict or None, the spend record). A ledger that refuses the
    line does not raise: the record gets `ledger_error` and stderr the line to add by hand."""
    out_dir.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    final = None
    complete = False
    try:
        for item in stream:
            if isinstance(item, dict):
                final = item
            else:
                echo(item)
                lines.append(item)
        complete = final is not None
    finally:
        results = [final] if final is not None else []
        record = spend_record(
            results, complete, worst, rate, date=stamp, gpu=CPU_ONLY, out_dir=out_dir.name,
            phase=phase, **fields,
        )  # fmt: skip
        if complete:
            record["billed_seconds"] = billed_seconds(results)
        append_spend(spend_file, record)
        (out_dir / "stdout.txt").write_text("".join(lines))
        summary = pytest_summary(lines)
        (out_dir / "summary.json").write_text(
            json.dumps({**record, "final": final, "pytest_summary": summary}, indent=1)
        )
        if ledger is not None:
            line = ledger_test_line(record, final, summary)
            try:
                append_ledger(line, record["usd"], phase, ledger)
            except (ValueError, OSError) as exc:  # the money is spent: say what to write
                record["ledger_error"] = str(exc)
                print(
                    f'ledger line not written ({exc}). Add it to "{LEDGER_TEST_HEADING[3:]}" in '
                    f"{ledger} and add {record['usd']:.4f} USD to the header's total and {phase} "
                    f"figure by hand:\n{line}",
                    file=sys.stderr,
                )
    return final, record


def ledger_test_line(record: dict, final: dict | None, summary: str | None) -> str:
    """One ledger line for a remote test run."""
    if final is None:
        outcome = "did not finish, worst case recorded"
    else:
        rc = final["returncode"]
        outcome = (
            f"rc {'timeout' if rc is None else rc}, {final['wall_seconds']:.1f} s pytest wall, "
            f"{record.get('billed_seconds', 0.0):.0f} s billed"
        )
    args = shlex.join(record.get("args", []))
    return (
        f"- {record['date']}, {record['phase']}, remote tests `{args}` on {record['cpu']:g} "
        f"cores / {record['memory_gib']:g} GiB, {record['workers']} workers: {outcome}; "
        f"{summary or 'no pytest summary'}; {record['usd']:.4f} USD"
        f"{'' if record['complete'] else ' (worst case)'} (build/modal/{record['out_dir']})"
    )


def upload_dirs(value: str | None, root: Path = ROOT) -> list[str]:
    """Repository-relative directories named in `value` (comma-separated, see the module
    docstring), as POSIX paths; ValueError for one that is absolute, leaves `root` or is not a
    directory."""
    out = []
    for part in (value or "").split(","):
        part = part.strip()
        if not part:
            continue
        rel = PurePosixPath(part)
        resolved = (root / part).resolve()
        if rel.is_absolute() or ".." in rel.parts or not resolved.is_relative_to(root.resolve()):
            raise ValueError(f"{UPLOAD_ENV}: {part!r} is not a path inside the repository")
        if not resolved.is_dir():
            raise ValueError(f"{UPLOAD_ENV}: {part!r} is not a directory")
        out.append(rel.as_posix())
    return out


def resources(gpu: str, cpu: float, memory_gib: float) -> tuple[float, float]:
    """(physical cores, GiB) of one container; 0 picks the mode's default. ValueError below
    Modal's minimum (0.125 each) or for a non-finite value."""
    cores = cpu or (DEFAULT_CPU_CORES if gpu == CPU_ONLY else GPU_CPU_CORES)
    gib = memory_gib or (DEFAULT_CPU_MEMORY_GIB if gpu == CPU_ONLY else GPU_MEMORY_GIB)
    for value, least, what in ((cores, MIN_CORES, "--cpu"), (gib, MIN_MEMORY_GIB, "--memory-gib")):
        if not (math.isfinite(value) and value >= least):
            raise ValueError(f"{what} must be a finite number >= {least}, got {value!r}")
    return float(cores), float(gib)


def usd_per_second(
    gpu: str, cores: float, memory_gib: float, gpu_prices: dict[str, float] = GPU_USD_PER_H
) -> float:
    """Billed rate of one container of this app: GPU (none with `CPU_ONLY`) + cores + memory."""
    if gpu != CPU_ONLY and gpu not in gpu_prices:
        raise ValueError(f"no price for GPU {gpu!r}; known: {sorted(gpu_prices)} or {CPU_ONLY!r}")
    gpu_h = 0.0 if gpu == CPU_ONLY else gpu_prices[gpu]
    return (gpu_h + cores * CPU_USD_PER_CORE_H + memory_gib * MEMORY_USD_PER_GIB_H) / 3600


def egress_usd(n_bytes: float) -> float:
    return n_bytes / 2**30 * EGRESS_USD_PER_GIB


def worst_case_usd(
    n_cases: int, timeout_s: float, rate: float, out_bytes: float = MAX_OUT_BYTES
) -> float:
    """Cost if every case runs into its timeout, each in its own container, and returns
    `out_bytes` of outputs, plus an image build."""
    per_case = (timeout_s + SCALEDOWN_S + BOOT_ALLOWANCE_S) * rate + egress_usd(out_bytes)
    return n_cases * per_case + IMAGE_BUILD_ALLOWANCE_USD


def nonnegative_usd(value: object, what: str) -> float:
    """`value` as a float if it is a finite number >= 0; ValueError otherwise (NaN, None, a
    string or a bool included)."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"{what} must be a finite amount >= 0 USD, got {value!r}")
    v = float(value)
    if not (math.isfinite(v) and v >= 0):
        raise ValueError(f"{what} must be a finite amount >= 0 USD, got {value!r}")
    return v


def _entry_usd(line: str, where: str) -> float:
    """The `usd` of one spend-file line; ValueError for bad JSON, a missing key or a bad value."""
    entry = json.loads(line)  # JSONDecodeError is a ValueError
    if not isinstance(entry, dict) or "usd" not in entry:
        raise ValueError(f"{where}: expected an object with a 'usd' key, got {line!r}")
    return nonnegative_usd(entry["usd"], f"{where} usd")


def recorded_spend(spend_file: Path, spent_usd: float | None) -> float | None:
    """The larger of `spent_usd` and the spend file's total; None when neither exists.

    `spent_usd` is a floor (e.g. the ledger's total): it can raise the recorded spend, never
    lower it below what the file holds, so repeating a command with a stale value cannot hide
    runs recorded since. Every `usd` entry must be finite and >= 0 (ValueError otherwise).
    """
    floor = None if spent_usd is None else nonnegative_usd(spent_usd, "--spent-usd")
    total = None
    if spend_file.exists():
        lines = [line for line in spend_file.read_text().splitlines() if line.strip()]
        total = sum(
            _entry_usd(line, f"{spend_file.name} line {k + 1}") for k, line in enumerate(lines)
        )
    if floor is None:
        return total
    return floor if total is None else max(floor, total)


def check_budget(
    worst: float, max_usd: float, spent: float | None, budget_usd: float
) -> str | None:
    """Why the run must not start, or None when it may. Comparisons are written so that a NaN
    anywhere refuses."""
    if spent is None:
        return "no recorded spend: pass --spent-usd (the ledger's 'Modal spend so far')"
    if not (worst <= max_usd):
        return f"worst case {worst:.4f} USD exceeds --max-usd {max_usd}"
    if not (spent + worst <= budget_usd):
        return (
            f"recorded spend {spent:.4f} + worst case {worst:.4f} USD exceeds "
            f"--budget-usd {budget_usd}"
        )
    return None


def append_spend(spend_file: Path, record: dict) -> None:
    spend_file.parent.mkdir(parents=True, exist_ok=True)
    with spend_file.open("a") as f:
        f.write(json.dumps(record) + "\n")


def output_bytes(results: list[dict]) -> int:
    """Bytes of outputs the results brought back (`outputs` maps path to size after saving)."""
    return sum(sum(r.get("outputs", {}).values()) for r in results)


def spend_record(results: list[dict], complete: bool, worst: float, rate: float, **fields) -> dict:
    """Spend-file line of one invocation: the billed estimate (container time and output egress)
    of a complete run, the worst case of one that failed midway (its billed time is unknown)."""
    usd = billed_seconds(results) * rate + egress_usd(output_bytes(results)) if complete else worst
    return {**fields, "cases": len(results), "usd": usd, "complete": complete, "estimate": True}


def collect_outputs(out_dir: Path, max_bytes: int) -> tuple[dict[str, bytes], dict[str, int]]:
    """({relative path: bytes}, {relative path: size} of files past the cap) of the regular
    files under `out_dir`, taken in path order while their total stays within `max_bytes`."""
    files: dict[str, bytes] = {}
    skipped: dict[str, int] = {}
    if not out_dir.is_dir():
        return files, skipped
    total = 0
    for path in sorted(p for p in out_dir.rglob("*") if p.is_file() and not p.is_symlink()):
        rel = path.relative_to(out_dir).as_posix()
        size = path.stat().st_size
        if total + size <= max_bytes:
            files[rel] = path.read_bytes()
            total += size
        else:
            skipped[rel] = size
    return files, skipped


def write_outputs(files: Mapping[str, bytes], dest: Path) -> None:
    """Write returned outputs under `dest`; ValueError for a path that would leave it."""
    for rel in files:
        parts = PurePosixPath(rel).parts
        if not parts or PurePosixPath(rel).is_absolute() or ".." in parts:
            raise ValueError(f"output path {rel!r} is not inside the case folder")
    for rel, data in files.items():
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


def save_case(r: dict, i: int, out_dir: Path) -> None:
    """Write case `i`'s outputs into out_dir/case-<i>/ and its JSON (output sizes in place of
    the bytes) into out_dir/case-<i>.json; `r` keeps the sizes."""
    files = r.pop("outputs", None) or {}
    if files:
        write_outputs(files, out_dir / f"case-{i:02d}")
    r["outputs"] = {rel: len(data) for rel, data in files.items()}
    (out_dir / f"case-{i:02d}.json").write_text(json.dumps(r, indent=1))


def run_and_record(
    starmap: Callable[[list[tuple[list[str], str]]], Iterable[dict]],
    argvs: list[list[str]],
    gpu: str,
    rate: float,
    worst: float,
    out_dir: Path,
    spend_file: Path,
    stamp: str,
    live_queue=None,
    live_sink: LiveSink | None = None,
    **fields,
) -> list[dict]:
    """Run the cases through `starmap`, save each result and its outputs into `out_dir`, and
    append the invocation's spend record (with `fields`) to `spend_file` whether or not the run
    completes. With `live_queue` every input also carries the queue and its case index (the live
    relay); `live_sink` stops writing a case's relayed files before its outputs are saved."""
    out_dir.mkdir(parents=True, exist_ok=True)
    results: list[dict] = []
    complete = False
    inputs = [(a, gpu) if live_queue is None else (a, gpu, live_queue, i)
              for i, a in enumerate(argvs)]  # fmt: skip
    try:
        for i, r in enumerate(starmap(inputs)):
            if live_sink is not None:
                live_sink.close_case(i)
            save_case(r, i, out_dir)
            results.append(r)
            j = r["json"]
            head = json.dumps(j)[:300] if j is not None else r["stderr_tail"][-300:]
            print(f"== case {i} rc={r['returncode']} {r['wall_seconds']:.1f} s")
            print(f"   on {r['gpu_name']}: {shlex.join(r['args'])}\n   {head}")
            if r.get("outputs_skipped"):
                print(f"   outputs past the cap, not copied: {r['outputs_skipped']}")
        complete = True
    finally:
        record = spend_record(
            results, complete, worst, rate, date=stamp, gpu=gpu, out_dir=out_dir.name, **fields
        )
        append_spend(spend_file, record)
    return results


# ---- live relay (see the module docstring): stdlib only, the container imports this file --------
LIVE_POLL_S = 0.25  # the container looks for new live files this often (the writer's 4 frames/s)
LIVE_CHUNK_BYTES = 900_000  # one queue item; Modal caps an item at 1 MiB
LIVE_STEPS_MAX_BYTES = 8 * 2**20  # steps.jsonl bytes sent per poll at most (in parts)
LIVE_JOIN_S = 5.0  # longest wait for a relay thread at the end of a case
LIVE_KEEP_DENSITIES = 4  # as trabec.viz.live.KEEP_DENSITIES: a slow reader still finds its file
LIVE_DRAIN_S = 2.0  # the local drain reads on this long at most once the call ended
LIVE_NAMES = ("frame.json", "steps.jsonl", "scene.json")
_RHO_NAME = re.compile(r"^rho-\d+\.u8\.gz$")


def _stderr(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def live_path(rel: str) -> PurePosixPath:
    """`rel` if it names a live file (`<dir>/live/<frame.json|steps.jsonl|scene.json|rho-N.u8.gz>`)
    relative to a case's out/; ValueError otherwise (absolute, `..`, any other file)."""
    p = PurePosixPath(rel) if isinstance(rel, str) else None
    if p is None or p.is_absolute() or ".." in p.parts or "." in p.parts or len(p.parts) < 2:
        raise ValueError(f"live path {rel!r} is not inside the case folder")
    if p.parent.name != "live" or not (p.name in LIVE_NAMES or _RHO_NAME.match(p.name)):
        raise ValueError(f"live path {rel!r} is not a live file")
    return p


class LiveRelay:
    """Container side: mirrors every `live/` folder a case writes under `out` (trabec.viz.live)
    into messages for `put` (a `modal.Queue.put`). One message per new file, appended bytes or
    density part: {"v": 1, "case", "path" (relative to out/), "op" ("write" or "append"), "seq",
    "part", "parts", "data"}; a file over `chunk` bytes goes in parts of one seq, the density
    before the frame.json that names it. A file is marked sent only when its send succeeded, so
    a failed send (a full or gone queue) is retried at the next poll; failures are reported once
    through `warn` and never raise. After `cancel()` nothing more is sent."""

    def __init__(
        self,
        out: Path,
        case: int,
        put: Callable[[dict], None],
        chunk: int = LIVE_CHUNK_BYTES,
        warn: Callable[[str], None] = _stderr,
    ):
        self.out, self.case, self.put, self.chunk, self.warn = Path(out), case, put, chunk, warn
        self.seq = 0
        self.failed = 0
        self.cancelled = False
        self.seen: dict[str, tuple] = {}  # path -> (inode, mtime_ns, size) of the file sent
        # steps.jsonl path -> (bytes sent, blake2b of those bytes). Inode and size do not name
        # the file (a filesystem may give a new file the old inode, and a new writer's file may
        # be larger), so the sent prefix is re-read and compared at every poll.
        self.offset: dict[str, tuple[int, bytes]] = {}

    def cancel(self) -> None:
        """Send nothing more (the case is over; a late send would be another case's)."""
        self.cancelled = True

    def _send(self, rel: str, op: str, data: bytes) -> bool:
        if self.cancelled:
            return False
        self.seq += 1
        parts = [data[k : k + self.chunk] for k in range(0, len(data), self.chunk)] or [b""]
        for k, piece in enumerate(parts):
            msg = {"v": 1, "case": self.case, "path": rel, "op": op, "seq": self.seq, "part": k,
                   "parts": len(parts), "data": piece}  # fmt: skip
            try:
                self.put(msg)
            except Exception as err:  # noqa: BLE001 - the relay never stops the run
                self.failed += 1
                if self.failed == 1:
                    self.warn(f"live relay: dropping frames ({type(err).__name__}: {err})")
                return False
        return True

    @staticmethod
    def _key(path: Path) -> tuple | None:
        try:
            st = path.stat()
        except OSError:
            return None
        return (st.st_ino, st.st_mtime_ns, st.st_size)

    def _steps(self, path: Path, rel: str) -> int:
        """Append the whole lines past what was sent; if the bytes already sent are no longer
        the file's first bytes (a new writer started over), send the file whole instead."""
        done, digest = self.offset.get(rel, (0, b""))
        try:
            with path.open("rb") as f:
                head = f.read(done)
                h = hashlib.blake2b(head)
                op = "append"
                if rel not in self.offset or len(head) < done or h.digest() != digest:
                    done, op, h = 0, "write", hashlib.blake2b()
                    f.seek(0)
                data = f.read(LIVE_STEPS_MAX_BYTES)
        except OSError:
            return 0
        data = data[: data.rfind(b"\n") + 1]  # whole lines only
        if not data or not self._send(rel, op, data):
            return 0
        h.update(data)
        self.offset[rel] = (done + len(data), h.digest())
        return 1

    def _file(self, path: Path, rel: str) -> int:
        key = self._key(path)
        if key is None or self.seen.get(rel) == key:
            return 0
        try:
            data = path.read_bytes()
        except OSError:
            return 0
        if not self._send(rel, "write", data):
            return 0
        self.seen[rel] = key
        return 1

    def poll(self) -> int:
        """Send what changed since the last poll; the number of files sent."""
        sent = 0
        try:
            frames = sorted(self.out.rglob("live/frame.json"))
        except OSError:
            return 0
        for frame in frames:
            d = frame.parent
            base = d.relative_to(self.out).as_posix()
            if (d / "scene.json").is_file():
                sent += self._file(d / "scene.json", f"{base}/scene.json")
            sent += self._steps(d / "steps.jsonl", f"{base}/steps.jsonl")
            rel = f"{base}/frame.json"
            key = self._key(frame)
            if key is None or self.seen.get(rel) == key:
                continue
            try:
                text = frame.read_bytes()
                rho_name = json.loads(text)["rho"]["file"]
                live_path(f"{base}/{rho_name}")
                rho = (d / rho_name).read_bytes()
            except (OSError, ValueError, KeyError, TypeError):
                continue  # pruned or half-seen: try again on the next poll
            if self._send(f"{base}/{rho_name}", "write", rho) and self._send(rel, "write", text):
                self.seen[rel] = key
                sent += 2
        return sent

    def run(self, stop: threading.Event, every: float = LIVE_POLL_S) -> None:
        """Poll until `stop` is set, then once more (the last frame) unless cancelled."""
        while not stop.wait(every):
            self.poll()
        if not self.cancelled:
            self.poll()


class LiveSink:
    """Local side: writes relayed live files under `out_dir/case-<i>/<path>` once all parts of a
    message arrived (a whole file renamed into place, an append appended; a message with a lost
    part is dropped), keeps the latest LIVE_KEEP_DENSITIES densities of each live folder
    and ignores a case once its returned outputs are saved (`close_case`): those are the
    record. A message that is not a live file inside its case is a ValueError."""

    def __init__(self, out_dir: Path):
        self.out_dir = Path(out_dir)
        self.lock = threading.Lock()
        self.closed: set[int] = set()
        self.parts: dict[tuple[int, str], tuple[int, list[bytes]]] = {}
        self.densities: dict[Path, list[str]] = {}

    def close_case(self, case: int) -> None:
        with self.lock:
            self.closed.add(case)

    def apply(self, msg: dict) -> None:
        case = msg.get("case") if isinstance(msg, dict) else None
        if isinstance(case, bool) or not isinstance(case, int) or case < 0:
            raise ValueError(f"live message without a case index: {case!r}")
        rel = live_path(msg.get("path"))
        op, data = msg.get("op"), msg.get("data")
        if op not in ("write", "append") or not isinstance(data, bytes):
            raise ValueError(f"live message {rel}: bad op or data")
        with self.lock:
            if case in self.closed:
                return
            target = self.out_dir / f"case-{case:02d}" / rel
            key, seq, part, n = (case, str(rel)), msg.get("seq"), msg.get("part"), msg.get("parts")
            if part == 0 or key not in self.parts or self.parts[key][0] != seq:
                self.parts[key] = (seq, [])
            got = self.parts[key][1]
            if part != len(got):  # a part was lost: wait for the next seq
                self.parts.pop(key, None)
                return
            got.append(data)
            if len(got) < n:
                return
            self.parts.pop(key)
            target.parent.mkdir(parents=True, exist_ok=True)
            if op == "append":
                with target.open("ab") as f:
                    f.write(b"".join(got))
                return
            tmp = target.with_name(f".{target.name}.tmp")
            tmp.write_bytes(b"".join(got))
            os.replace(tmp, target)
            if _RHO_NAME.match(target.name):
                kept = self.densities.setdefault(target.parent, [])
                if target.name not in kept:
                    kept.append(target.name)
                while len(kept) > LIVE_KEEP_DENSITIES:
                    (target.parent / kept.pop(0)).unlink(missing_ok=True)


class LiveDrain:
    """Local side: a background thread that feeds `get_many()` (a few queue items, [] when none
    came within its timeout) into `sink` until `stop`, then drains what is left. A failing
    queue is reported once and ends the thread; a bad message is reported once and skipped.
    After `stop` it reads on until the queue is empty or LIVE_DRAIN_S passed."""

    def __init__(
        self,
        get_many: Callable[[], list],
        sink: LiveSink,
        warn: Callable[[str], None] = _stderr,
    ):
        self.get_many, self.sink, self.warn = get_many, sink, warn
        self.stopping = threading.Event()
        self.thread = threading.Thread(target=self._run, name="live-drain", daemon=True)
        self.bad = 0

    def start(self) -> LiveDrain:
        self.thread.start()
        return self

    def _run(self) -> None:
        deadline = None
        while True:
            stopping = self.stopping.is_set()
            if stopping and deadline is None:
                deadline = time.monotonic() + LIVE_DRAIN_S
            if deadline is not None and time.monotonic() > deadline:
                return  # still busy (e.g. Ctrl-C while containers send): stop anyway
            try:
                msgs = self.get_many()
            except Exception as err:  # noqa: BLE001 - the relay never stops the run
                self.warn(f"live relay: not receiving frames ({type(err).__name__}: {err})")
                return
            for m in msgs:
                try:
                    self.sink.apply(m)
                except Exception as err:  # noqa: BLE001
                    self.bad += 1
                    if self.bad == 1:
                        self.warn(f"live relay: skipped a message ({type(err).__name__}: {err})")
            if stopping and not msgs:
                return

    def stop(self, timeout: float = LIVE_JOIN_S) -> None:
        self.stopping.set()
        self.thread.join(timeout)


def wants_live(argvs: list[list[str]], allowed: bool = True) -> bool:
    """Whether the live relay runs: only when some case passes `--live` (and `--no-live` was not
    given); otherwise no queue is made and every input stays (argv, gpu) exactly as before."""
    return allowed and any("--live" in argv for argv in argvs)


def queue_getter(q, n: int = 64, wait_s: float = 1.0) -> Callable[[], list]:
    """`get_many` for LiveDrain over a `modal.Queue`: up to `n` items, [] after `wait_s`."""
    import queue as stdlib_queue

    def get() -> list:
        try:
            return q.get_many(n, block=True, timeout=wait_s)
        except stdlib_queue.Empty:
            return []

    return get


def default_tag(argv: list[str]) -> str:
    """Output-folder tag for a case argv: the module after -m, else the script's stem."""
    if argv and argv[0] == "-m" and len(argv) > 1:
        return argv[1]
    if argv and argv[0].startswith("-m") and len(argv[0]) > 2:  # "-mtrabec.cli"
        return argv[0][2:]
    return Path(argv[0]).stem if argv else "run"


def plain_tag(tag: str) -> str:
    """`tag` if it is a plain folder name (no path separator, no '..'), so results can only go to
    build/modal/<tag>-<UTC time>/; ValueError otherwise."""
    if not tag or "/" in tag or "\\" in tag or ".." in tag or tag.startswith("."):
        raise ValueError(f"--tag must be a plain name (no '/', '\\' or '..'), got {tag!r}")
    return tag


def case_argv(entry: str, common: str, case: str) -> list[str]:
    """argv after `python` for one case: entry, then the common args, then the case's own."""
    return [*shlex.split(entry), *shlex.split(common), *shlex.split(case)]


def case_command(argv: list[str], python: str = sys.executable) -> list[str]:
    return [python, *argv]


def split_cases(cases: str) -> list[str]:
    """';'-separated case strings; an empty string is one case with no extra args."""
    parts = [c.strip() for c in cases.split(";")]
    return [c for c in parts if c] or [""]


def case_env(base: Mapping[str, str], root: str | Path, threads: int) -> dict[str, str]:
    """Environment of one case: `base`, `src/` on PYTHONPATH, every thread variable = threads."""
    if isinstance(threads, bool) or not isinstance(threads, int) or threads < 1:
        raise ValueError(f"threads must be a positive int, got {threads!r}")
    t = str(threads)
    return {
        **base,
        "PYTHONPATH": f"{root}/src",
        "OMP_NUM_THREADS": t,
        "MKL_NUM_THREADS": t,
        "OPENBLAS_NUM_THREADS": t,
        "TRABEC_THREADS": t,
    }


def last_json(stdout: str) -> dict | list | None:
    """The last non-empty stdout line parsed as JSON, or None."""
    for line in reversed(stdout.strip().splitlines()):
        if line.strip():
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                return None
    return None


def billed_seconds(results: list[dict]) -> float:
    """Estimated billed container seconds: per container, its age at its last result plus the
    scaledown window and a boot allowance."""
    age: dict[str, float] = {}
    for i, r in enumerate(results):
        key = r.get("task_id") or f"unknown-{i}"
        age[key] = max(age.get(key, 0.0), float(r.get("container_seconds", 0.0)))
    return sum(a + SCALEDOWN_S + BOOT_ALLOWANCE_S for a in age.values())


def _gpu_name() -> str:
    try:
        p = subprocess.run(
            ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
            capture_output=True, text=True, timeout=30,
        )  # fmt: skip
        return p.stdout.strip() or f"nvidia-smi failed: {p.stderr.strip()[-200:]}"
    except (OSError, subprocess.SubprocessError) as exc:
        return f"no nvidia-smi: {exc}"


def _cpu_model() -> str:
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return "unknown"


_RECORD_SCRIPT = (
    "import json, os\n"
    "from trabec import runtime\n"
    "print(json.dumps(runtime.configure(threads=int(os.environ['TRABEC_THREADS']))))\n"
)


def runtime_record(env: Mapping[str, str], root: str | Path) -> dict:
    """`trabec.runtime.configure(threads=TRABEC_THREADS)` in a fresh process with the case's
    environment (`trabec.runtime.record`); {"error": ...} if it fails."""
    try:
        p = subprocess.run(
            [sys.executable, "-c", _RECORD_SCRIPT], cwd=root, env=dict(env),
            capture_output=True, text=True, timeout=120,
        )  # fmt: skip
    except (OSError, subprocess.SubprocessError) as exc:
        return {"error": str(exc)}
    record = last_json(p.stdout)
    return record if isinstance(record, dict) else {"error": p.stderr[-1000:]}


def execute(
    argv: list[str],
    gpu: str,
    timeout_s: float,
    threads: int,
    max_out_bytes: int = MAX_OUT_BYTES,
    root: str | Path = REMOTE_ROOT,
    live_put: Callable[[dict], None] | None = None,
    case: int = 0,
) -> dict:
    """Run `python *argv` in `root` of this machine with an empty `out/`; used inside the
    container. `outputs` holds the bytes of the files the case wrote under `out/`. With
    `live_put`, a `LiveRelay` thread sends the case's live/ files (as case `case`) while it
    runs; the relay never changes the case's result."""
    out = Path(root) / "out"
    shutil.rmtree(out, ignore_errors=True)  # cases sharing a container never see each other's
    out.mkdir(parents=True)
    env = case_env(os.environ, root, threads)
    record = runtime_record(env, root)
    stop, relay, thread = threading.Event(), None, None
    if live_put is not None:
        relay = LiveRelay(out, case, live_put)
        thread = threading.Thread(target=relay.run, args=(stop,), name="live-relay", daemon=True)
        thread.start()
    t = time.perf_counter()
    try:
        p = subprocess.run(
            case_command(argv), cwd=root, env=env,
            capture_output=True, text=True, timeout=timeout_s,
        )  # fmt: skip
        code, stdout, stderr = p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired as exc:
        code = None
        stdout = exc.stdout.decode() if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        stderr = f"timed out after {timeout_s} s"
    finally:  # the relay ends with its case, whatever ended the case
        if thread is not None:
            stop.set()
            thread.join(LIVE_JOIN_S)
            relay.cancel()  # a send stuck past the join never reaches the next case's out/
    wall = time.perf_counter() - t
    files, skipped = collect_outputs(out, max_out_bytes)
    return {
        "args": argv,
        "gpu_requested": gpu,
        "gpu_name": CPU_ONLY if gpu == CPU_ONLY else _gpu_name(),
        "cpu_model": _cpu_model(),
        "threads": threads,
        "runtime": record,
        "returncode": code,
        "stdout": stdout,
        "stderr_tail": stderr[-4000:],
        "json": last_json(stdout),
        "outputs": files,
        "outputs_skipped": skipped,
        "wall_seconds": wall,
        "container_seconds": time.time() - _CONTAINER_T0,
        "task_id": os.environ.get("MODAL_TASK_ID"),
    }


def pinned_requirements(exported: str) -> tuple[list[str], str]:
    """Split `uv export` output into (requirements without torch, "torch==<lock version>").

    The lock holds the CPU torch build ("2.16.0+cpu"); each image gets the same version from its
    own torch index, so the local tag is dropped.
    """
    reqs, torch_versions = [], set()
    for line in exported.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name = line.split("==")[0].strip().lower()
        if name == "torch":
            torch_versions.add(line.split("==")[1].split(";")[0].split("+")[0].strip())
        else:
            reqs.append(line)
    if len(torch_versions) != 1:
        raise ValueError(f"expected one torch version in the lock, got {sorted(torch_versions)}")
    return reqs, f"torch=={torch_versions.pop()}"


def _uv_export(*args: str) -> str:
    return subprocess.run(
        ["uv", "export", "--frozen", "--no-hashes", "--no-emit-project", "--no-header",
         "--no-annotate", *args],
        cwd=ROOT, capture_output=True, text=True, check=True,
    ).stdout  # fmt: skip


def _locked_requirements() -> tuple[list[str], str, list[str]]:
    """(runtime requirements without torch, torch pin, dev group), all pinned by uv.lock."""
    reqs, torch = pinned_requirements(_uv_export("--no-dev"))
    dev = [ln for ln in _uv_export("--only-group", "dev").splitlines() if ln.strip()]
    return reqs, torch, dev


if modal is not None:
    app = modal.App(APP_NAME)
    _ignore = ["**/__pycache__", "**/*.pyc"]
    gpu_image = cpu_image = modal.Image.debian_slim(python_version="3.12")
    if modal.is_local():  # the container never rebuilds an image, and has no uv.lock
        _reqs, _torch, _dev = _locked_requirements()
        _base = gpu_image.uv_pip_install(*_reqs)
        gpu_image = _base.uv_pip_install(_torch, index_url=TORCH_INDEX).uv_pip_install(*_dev)
        cpu_image = _base.uv_pip_install(_torch, index_url=TORCH_INDEX_CPU).uv_pip_install(*_dev)

    _uploads = upload_dirs(os.environ.get(UPLOAD_ENV)) if modal.is_local() else []

    def _with_repo(image):
        for name in REPO_DIRS + tuple(_uploads):
            image = image.add_local_dir(ROOT / name, f"{REMOTE_ROOT}/{name}", ignore=_ignore)
        for name in REPO_FILES:
            image = image.add_local_file(ROOT / name, f"{REMOTE_ROOT}/{name}")
        return image

    gpu_image, cpu_image = _with_repo(gpu_image), _with_repo(cpu_image)

    def _run_case(args: list[str], gpu: str, live=None, case: int = 0) -> dict:
        put = None if live is None else (lambda m: live.put(m, block=False))
        return execute(
            args,
            gpu,
            timeout_s=float(os.environ.get("CASE_TIMEOUT_S", DEFAULT_TIMEOUT_S - 20)),
            threads=int(os.environ.get("CASE_THREADS", "1")),
            max_out_bytes=int(os.environ.get("CASE_MAX_OUT_BYTES", MAX_OUT_BYTES)),
            live_put=put,
            case=case,
        )

    _common = dict(timeout=DEFAULT_TIMEOUT_S, scaledown_window=SCALEDOWN_S, max_containers=1)

    @app.function(image=gpu_image, gpu="T4", cpu=GPU_CPU_CORES, memory=8192, **_common)
    def run(args: list[str], gpu: str, live=None, case: int = 0) -> dict:
        """Run one case on a GPU; `gpu` must be the GPU this function was bound to (see `main`).
        `live`: the entrypoint's `modal.Queue` for the live relay (None: no relay)."""
        return _run_case(args, gpu, live, case)

    @app.function(image=cpu_image, cpu=DEFAULT_CPU_CORES, memory=16384, **_common)
    def run_cpu(args: list[str], gpu: str, live=None, case: int = 0) -> dict:
        """Run one case on a CPU-only container (`gpu` is CPU_ONLY)."""
        return _run_case(args, gpu, live, case)

    @contextlib.contextmanager
    def _live_relay(out_dir: Path, on: bool):
        """(queue, sink) of the live relay, or (None, None) when off or when the queue cannot be
        made (reported once; the run goes on without it). The drain thread stops on exit."""
        if not on:
            yield None, None
            return
        with contextlib.ExitStack() as stack:
            try:
                q = stack.enter_context(modal.Queue.ephemeral())
            except Exception as err:  # noqa: BLE001 - the relay never stops the run
                _stderr(f"live relay: off ({type(err).__name__}: {err})")
                yield None, None
                return
            sink = LiveSink(out_dir)
            drain = LiveDrain(queue_getter(q), sink).start()
            try:
                yield q, sink
            finally:
                drain.stop()

    @app.function(image=cpu_image, cpu=DEFAULT_CPU_CORES, memory=16384, **_common)
    def run_tests(argv: list[str], timeout_s: float, workers: int):
        """Run `python *argv` (pytest) in the repository and stream its output; see
        `stream_command` and tools/test_remote.py."""
        env = pytest_env(os.environ, REMOTE_ROOT, workers)
        yield from stream_command(case_command(argv), timeout_s, env, REMOTE_ROOT)

    @app.local_entrypoint()
    def main(
        entry: str,
        cases: str = "",
        common: str = "",
        gpu: str = "T4",
        cpu: float = 0.0,
        memory_gib: float = 0.0,
        threads: int = 0,
        timeout: int = DEFAULT_TIMEOUT_S,
        max_containers: int = 4,
        max_usd: float = DEFAULT_MAX_USD,
        budget_usd: float = DEFAULT_BUDGET_USD,
        spent_usd: float = -1.0,
        tag: str = "",
        live: bool = True,
    ):
        """Fan the cases out with `starmap` after `check_budget` (see the module docstring);
        `spent_usd` = -1 (the default) means "not given"; `cpu`, `memory_gib` and `threads` = 0
        mean the mode's default (threads: the cores). The live relay runs only when a case
        passes `--live` (`wants_live`); `--no-live` turns it off even then."""
        if not 0 < timeout <= MAX_TIMEOUT_S:
            raise SystemExit(f"--timeout must be in (0, {MAX_TIMEOUT_S}] s, got {timeout}")
        if max_containers < 1:
            raise SystemExit(f"--max-containers must be >= 1, got {max_containers}")
        try:
            cores, gib = resources(gpu, cpu, memory_gib)
            threads = threads or max(1, int(cores))
            case_env({}, REMOTE_ROOT, threads)  # validates threads
            rate = usd_per_second(gpu, cores, gib)
            for value, what in ((max_usd, "--max-usd"), (budget_usd, "--budget-usd")):
                nonnegative_usd(value, what)
            spent = recorded_spend(SPEND_FILE, None if spent_usd == -1.0 else spent_usd)
            argvs = [case_argv(entry, common, c) for c in split_cases(cases)]
            tag = plain_tag(tag or default_tag(argvs[0]))
        except ValueError as exc:
            raise SystemExit(f"{exc}; not started") from exc
        worst = worst_case_usd(len(argvs), timeout, rate)
        print(
            f"{len(argvs)} case(s) on {gpu}, {cores:g} cores, {gib:g} GiB, {threads} threads, "
            f"{rate * 3600:.4f} USD/h; worst case {worst:.4f} USD"
        )
        print(f"recorded spend {spent} USD, budget {budget_usd} USD")
        if (refusal := check_budget(worst, max_usd, spent, budget_usd)) is not None:
            raise SystemExit(f"{refusal}; not started")
        # The case's own subprocess stops 20 s before Modal's timeout, so its output comes back.
        # Request = limit for CPU and memory: Modal bills the larger of request and use.
        fn = (run_cpu if gpu == CPU_ONLY else run).with_options(
            gpu=None if gpu == CPU_ONLY else gpu,
            cpu=(cores, cores),
            memory=(int(gib * 1024), int(gib * 1024)),
            timeout=timeout,
            max_containers=max_containers,
            env={
                "CASE_TIMEOUT_S": str(max(timeout - 20, 1)),
                "CASE_THREADS": str(threads),
                "CASE_MAX_OUT_BYTES": str(MAX_OUT_BYTES),
            },
        )
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        out_dir = ROOT / "build" / "modal" / f"{tag}-{stamp}"
        t0 = time.perf_counter()
        out_dir.mkdir(parents=True, exist_ok=True)
        with _live_relay(out_dir, wants_live(argvs, live)) as (queue, sink):
            results = run_and_record(
                fn.starmap, argvs, gpu, rate, worst, out_dir, SPEND_FILE, stamp,
                live_queue=queue, live_sink=sink, cpu=cores, memory_gib=gib, threads=threads,
            )  # fmt: skip
        billed = billed_seconds(results)
        out_bytes = output_bytes(results)
        summary = {
            "gpu": gpu,
            "cpu_cores": cores,
            "memory_gib": gib,
            "threads": threads,
            "max_containers": max_containers,
            "usd_per_hour": rate * 3600,
            "cases": len(results),
            "containers": len({r.get("task_id") for r in results}),
            "returncodes": [r["returncode"] for r in results],
            "sum_case_wall_seconds": sum(r["wall_seconds"] for r in results),
            "end_to_end_seconds": time.perf_counter() - t0,
            "billed_seconds_estimate": billed,
            "output_bytes": out_bytes,
            "usd_estimate": billed * rate + egress_usd(out_bytes),
            "worst_case_usd": worst,
        }
        (out_dir / "summary.json").write_text(json.dumps(summary, indent=1))
        print(json.dumps(summary))
        print(f"-> {out_dir}")
