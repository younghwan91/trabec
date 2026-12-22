"""The problem editor's server side.

Registered only when `[editor] enabled = true`; otherwise every `/api/editor/*` path is 404.
Every POST passes `guard.checked_post` first. Like the rest of the dashboard, it never imports
the engine: anything the engine does runs as a subprocess.
"""
