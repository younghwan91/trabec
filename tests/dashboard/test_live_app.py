"""The live routes of the web app (`/api/live`, `/api/live/frame`, `/api/live/rho`) and a small
end-to-end `trabec p0 run --live` read back over HTTP. Needs the `dashboard` extra."""

import json
import time
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("starlette")

from starlette.testclient import TestClient  # noqa: E402

from dashboard.app import build  # noqa: E402
from dashboard.config import parse  # noqa: E402
from dashboard.prs import PrCache  # noqa: E402
from dashboard.service import Service  # noqa: E402
from tests.dashboard.client import client_of  # noqa: E402
from tests.dashboard.conftest import LIVE_NOW as NOW  # noqa: E402
from tests.dashboard.test_viewer import scene_doc  # noqa: E402


def make_client(root_glob: str, clock=time.time) -> TestClient:
    config = parse({"paths": {"roots": [root_glob], "ledger": []}})
    return client_of(build(Service(config, prs=PrCache(None, runner=lambda a: "[]"), clock=clock)))


def test_app_serves_live_list_frame_and_density(tree, lives):
    c = make_client(str(tree / "roots" / "*"), clock=lambda: NOW)
    body = c.get("/api/live").json()
    assert [r["id"] for r in body["live"]][0] == "wt-a/build/local/live-run/live"
    f = c.get(body["live"][0]["frame_url"])
    assert f.status_code == 200 and f.headers["cache-control"] == "no-store"
    frame = f.json()
    r = c.get(frame["rho_url"])
    assert r.status_code == 200 and r.headers["content-encoding"] == "gzip"
    assert r.headers["content-type"] == "application/octet-stream"
    assert r.content == bytes([round(0.5 * 255)]) * 24  # the client undoes the gzip
    assert c.get(frame["scene"]["url"]).json() == scene_doc()  # validated like any scene.json
    st = c.get(frame["steps_url"])
    assert st.status_code == 200 and st.headers["cache-control"] == "no-store"
    assert st.json()["steps"] == [[0, 2.0], [1, 1.0]] and st.json()["j0"] == 2.0
    assert st.json()["j_first"] == 2.0


@pytest.mark.parametrize(
    "url",
    ["/api/live/frame", "/api/live/frame?run=wt-a/../wt-b/build/old-run/live",
     "/api/live/rho?run=wt-a%2Fbuild%2Flocal%2Flive-run%2Flive&file=frame.json",
     "/api/live/rho?run=wt-a%2Fbuild%2Flocal%2Flive-run%2Flive",
     "/api/live/steps?run=wt-a/../wt-b/build/old-run/live", "/api/live/steps",
     "/files/wt-a/build/local/live-run/live/steps.jsonl",
     "/files/wt-a/build/local/live-run/live/frame.json",
     "/files/wt-a/build/local/live-run/live/rho-000001.u8.gz"],
)  # fmt: skip
def test_app_refuses_what_it_does_not_serve(tree, lives, url):
    c = make_client(str(tree / "roots" / "*"), clock=lambda: NOW)
    r = c.get(url)
    assert r.status_code == 404, url
    if url.startswith("/api/"):
        assert "error" in r.json()


def test_end_to_end_a_local_live_run_is_served(tmp_path):
    """`trabec p0 run problems/cantilever.yaml --h 5 --max-iter 5 --live` into a root's build/,
    then the dashboard lists it and serves its latest frame and density."""
    from trabec import cli

    root = tmp_path / "wt"
    out = root / "build" / "live-e2e"
    problem = Path(__file__).resolve().parents[2] / "problems" / "cantilever.yaml"
    code = cli.main(["p0", "run", str(problem), "--out", str(out), "--h", "5", "--max-iter", "5",
                     "--live", "--threads", "1"])  # fmt: skip
    assert code in (cli.EXIT_OK, cli.EXIT_REFUSED)  # a 5-step design may be refused: still served
    c = make_client(str(root))
    (run,) = c.get("/api/live").json()["live"]
    assert run["id"] == "wt/build/live-e2e/live" and run["final"] is True
    frame = c.get(run["frame_url"]).json()
    rows = json.loads((out / "history.json").read_text())["rows"]
    assert frame["step"] == rows[-1]["iteration"] and frame["J"] == rows[-1]["J"]
    assert frame["grid"]["shape"] == [12, 4, 4] and frame["live"] is True
    rho = np.frombuffer(c.get(frame["rho_url"]).content, np.uint8).reshape(12, 4, 4)
    import torch

    np.testing.assert_allclose(rho / 255, torch.load(out / "rho.pt").numpy(), atol=0.5 / 255 + 1e-9)
    assert c.get(frame["scene"]["url"]).status_code == 200
