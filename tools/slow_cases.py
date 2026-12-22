"""Print the slow tests as a `--cases` string for cloud/modal_p0.py: one case per test function.

A whole slow suite takes longer than one runner case may run (each case stops 20 s before the
`--timeout`, 600 s by default, at most 900 s), so it runs as one case per test function, each in
its own call (parameters of one function stay together; `-m slow` in `--common` still deselects
the fast ones). Every single slow test is kept under ~580 s on Modal CPU 8 cores; a test that
cannot be is shrunk or moved to a smaller problem rather than run as one long case.

    modal run cloud/modal_p0.py --entry="-m pytest" --common="-m slow -rfE" \
        --cases "$(uv run python tools/slow_cases.py)" --gpu none --cpu 8 --timeout 600 ...

Extra arguments are passed to `pytest --collect-only` (default `-m slow`).
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def collect(args: list[str]) -> list[str]:
    """Node ids that `pytest --collect-only -q <args>` selects in this repository."""
    out = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", *args],
        cwd=ROOT, capture_output=True, text=True, check=True,
    ).stdout  # fmt: skip
    return [line for line in out.splitlines() if "::" in line and not line.startswith(" ")]


def cases(node_ids: list[str]) -> list[str]:
    """One entry per test function, parameters stripped, in collection order."""
    seen: dict[str, None] = {}
    for nid in node_ids:
        seen.setdefault(nid.split("[", 1)[0], None)
    return list(seen)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    print("; ".join(cases(collect(args or ["-m", "slow"]))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
