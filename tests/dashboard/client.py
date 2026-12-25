"""The in-process client of the dashboard's tests. Starlette's own names itself `testserver`, a Host
the dashboard refuses as it refuses every name but its own (`app._Headers`)."""

from __future__ import annotations

BASE = "http://127.0.0.1:4770"  # nothing listens here: the client hands each request to the app


def client_of(app, **more):
    """A TestClient of `app` that opens it as a browser on this machine does."""
    from starlette.testclient import TestClient

    return TestClient(app, base_url=BASE, **more)
