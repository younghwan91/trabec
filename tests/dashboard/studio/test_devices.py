"""What a run can compute on (`dashboard/studio/devices.py`), and that the choice reaches the
engine. No GPU is needed: the stand-in engine names one."""

import json
import re
import sys
from pathlib import Path

import pytest

pytest.importorskip("httpx2")

from dashboard.studio import devices
from dashboard.studio.app import create_app
from tests.dashboard.client import client_of
from tests.dashboard.studio.test_app import ENGINE, RUN, Studio, repo, studio  # noqa: F401

ROOT = Path(__file__).resolve().parents[3]
GPU = {"id": "cuda:0", "name": "NVIDIA Test 9000"}


def test_a_gpu_is_offered_chosen_and_given_to_the_engine(studio):  # noqa: F811
    studio.plan(devices={"torch": "2.16.0+cu132", "gpus": [GPU]})
    assert studio.get("/api/devices").json() == {"gpus": [GPU], "install": None}
    d = studio.draft()["id"]
    studio.preview(d)
    run = {**RUN, "device": "cuda:0"}
    asked = studio.post(f"/api/drafts/{d}/revisions/1/confirm", {"run": run})
    assert asked["run"] == run
    made = studio.post("/api/runs", {"token": asked["token"], "title": None}, 201)
    assert made["device"] == "cuda:0"
    studio.until(made["id"], "done")
    rows = [json.loads(x) for x in (studio.repo / "events.jsonl").read_text().splitlines()]
    argv = next(r["argv"] for r in rows if r["what"] == "p0")
    assert argv[argv.index("--device") + 1] == "cuda:0"


@pytest.mark.parametrize("device", ["cuda:0", "cuda:1", "mps", "cpu; rm", 3, None])
def test_a_device_that_is_not_there_is_refused(studio, device):  # noqa: F811
    d = studio.draft()["id"]
    studio.preview(d)
    url = f"/api/drafts/{d}/revisions/1/confirm"
    studio.error(studio.post(url, {"run": {**RUN, "device": device}}, 422), "device")


def test_a_run_on_the_cpu_is_recorded_as_before(studio):  # noqa: F811
    d = studio.draft()["id"]
    studio.preview(d)
    asked = studio.post(f"/api/drafts/{d}/revisions/1/confirm", {"run": {**RUN, "device": "cpu"}})
    assert asked["run"] == RUN


def test_a_gpu_that_pytorch_cannot_use_yet_is_told_how(studio, monkeypatch):  # noqa: F811
    monkeypatch.setattr(devices, "nvidia_driver", lambda: True)
    got = studio.get("/api/devices").json()
    assert got["gpus"] == [] and '"torch==2.16.0+cu132"' in got["install"][0]
    guide = (ROOT / "docs/guide.md").read_text()
    assert devices.CUDA_INDEX in guide and got["install"][1] in guide


def test_an_engine_that_does_not_answer_leaves_the_cpu(repo):  # noqa: F811
    with client_of(create_app(repo, (sys.executable, "-c", "print('?')"))) as client:
        got = Studio(repo, client).get("/api/devices").json()
    assert got == {"gpus": [], "install": None}


def test_the_engine_itself_lists_its_devices():
    found = devices.Devices(ROOT, (sys.executable, "-m", "trabec.cli"))._ask()
    assert re.match(r"\d+\.\d+", found["torch"]) and isinstance(found["gpus"], list)
    assert ENGINE
