"""Internal, read-only research dashboard for trabec (outside the engine package).

The collectors (`state`, `runs`, `spend`, `verdicts`, `media`, `prs`) are pure functions over
files and use only the standard library, so they are tested in the default CI job. The web app
(`dashboard.app`) needs the optional `dashboard` extra (Starlette, uvicorn):

    uv run --extra dashboard python -m dashboard --config dashboard/config.example.toml --port 8770

Values with no source are null, never an invented number; estimates carry `estimate: true`.
"""
