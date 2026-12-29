# trabec

Voxel topology optimization with load uncertainty, and an agent that writes the problem. Code,
comments and commit messages are in English.

## Rules
- No GPL code or dependencies.
- Every module outside `src/trabec/examples/` is generic: it never imports an example or names its
  parts (`tests/test_boundaries.py`). A new problem is a module there, its entry in `EXAMPLES` and
  a yaml in `problems/`, or a scene file with no code.
- Never present an unconverged or surrogate-only shape as a result. Every reported number has a
  spread or a stated baseline.
- Agents never write or edit a `confirmation:` block, never run `scene confirm --yes`, and never set
  `provenance.author` to `human` or `editor`: a person confirms the conditions.
- Agents never confirm through the studio, neither on its page nor by a request to it.
- Refactors that touch problem code keep the golden digests (`tests/examples/`) unchanged.
- The dashboard never imports trabec, torch, numpy or scipy.

## Checks
- `uv run ruff check . && uv run ruff format --check .`
- `uv run pytest <files you touched> -q`; the full fast suite runs in CI.

## Branches (git flow)
- Work PRs (`feat/`, `fix/`, `docs/`, `chore/`) target `develop` and squash-merge.
- `main` takes only `release/x.y.z` (merge commit, then tag `vx.y.z`) and `hotfix/` (then merge
  `main` back into `develop`).
