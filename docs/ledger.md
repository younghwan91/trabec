# Cloud spend ledger

`tools/test_remote.py` keeps the header below up to date. `cloud/modal_p0.py` logs its spend in
`build/modal/spend.jsonl` only: add it here by hand. Both refuse a run whose worst case would pass
the cap. Set the caps to your own budget.

Modal spend so far: 0.1152 USD of 10.00 (P0: 0.0595 of 3.00; P1: 0.0557 of 5.00; P2: 0.0000 of 2.00), as of 2026-12-28 01:14 KST

## Remote test runs
- 2026-12-28 studio flow (f83a375): cantilever at 2.5 mm from opening to the smooth STL, 4 cores, 1 run, converged in 51 s: 0.0052 USD (estimate)
- 2026-12-28 fast suite (f83a375), 8 cores: 3010 passed, 2 failed, 407 skipped in 371 s; both failures pass on a machine with git, which the image lacks: 0.0557 USD (estimate)
