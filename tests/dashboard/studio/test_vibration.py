"""The vibrations of a result (`dashboard/studio/vibration.py`): one run of the real engine on a
small box, whose folder is put into the studio as a finished run. Nobody confirms anything here: the
engine runs a scene of a human author from `problems/`."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

pytest.importorskip("httpx2")

from dashboard.studio.app import create_app
from dashboard.studio.vibration import offered
from tests.dashboard.client import client_of
from tests.dashboard.studio import test_page_browser as page
from tests.dashboard.studio.test_app import REAL, ROOT, Studio

ID = "r20261230T000000Zabcdef"
pytestmark = pytest.mark.xdist_group("vibration")  # one run of the engine serves them all


@pytest.fixture(scope="module")
def done(tmp_path_factory) -> Path:
    """A folder as the studio keeps it, of the example cantilever."""
    folder = tmp_path_factory.mktemp("run") / ID
    folder.mkdir()
    scene = ROOT / "problems/scenes/cantilever.yaml"
    shutil.copy(scene, folder / "scene.yaml")
    got = subprocess.run([*REAL, "p0", "run", str(folder / "scene.yaml"), "--out",
                          str(folder / "run"), "--h", "2.5", "--threads", "4"], capture_output=True, text=True)  # fmt: skip  # noqa: E501
    assert got.returncode == 0, got.stderr[-800:]
    record = {"id": ID, "title": "cantilever", "digest": "sha256:0", "by": "x", "resume": False,
              "run": {"h_mm": 2.5, "max_iter": 300}, "state": "done", "reason": None,
              "held": False, "created_at": 1.0, "started_at": 1.0, "ended_at": 2.0,
              "export": {"ok": False, "reason": None}, "process": None}  # fmt: skip
    (folder / "run.json").write_text(json.dumps(record))
    return folder


@pytest.fixture
def studio(tmp_path, done):
    repo = (tmp_path / "checkout").resolve()
    shutil.copytree(ROOT / "problems/scenes", repo / "problems/scenes")
    shutil.copytree(done, repo / "build/studio/runs" / ID)
    with client_of(create_app(repo, REAL)) as client:
        yield Studio(repo, client)


def test_a_result_tells_its_frequencies_and_a_weight_lowers_them(studio):
    before = studio.get(f"/api/runs/{ID}").json()["result"]
    assert before["modes"] is None
    assert before["vibrates"] == {"places": ["tip"], "density_g_cm3": None, "E0": 1900.0}
    alone = studio.post(f"/api/runs/{ID}/modes", {"density_g_cm3": 1.27, "masses": {}})
    laden = studio.post(f"/api/runs/{ID}/modes", {"density_g_cm3": 1.27, "masses": {"tip": 100}})
    assert alone["held"] and len(alone["hz"]) == len(alone["hz_half_cells"]) == 6
    assert laden["hz"][0] < 0.5 * alone["hz"][0] and laden["added_g"] == 100
    assert studio.get(f"/api/runs/{ID}").json()["result"]["modes"] == laden  # kept
    shape = studio.get(f"/api/runs/{ID}/modes/shape").content
    assert len(shape) == 12 * laden["vertices"] * (1 + laden["modes"]) + 16 * laden["quads"]


@pytest.mark.parametrize(
    "body, field",
    [
        ({"density_g_cm3": 0, "masses": {}}, "density_g_cm3"),
        ({"density_g_cm3": None, "masses": {}}, "density_g_cm3"),
        ({"density_g_cm3": 1.2, "masses": []}, "masses"),
        ({"density_g_cm3": 1.2, "masses": {"root": 5}}, "masses"),
        ({"density_g_cm3": 1.2, "masses": {"tip": -5}}, "masses.tip"),
        ({"density_g_cm3": 1.2}, "masses"),
    ],
)
def test_what_is_no_weight_is_refused(studio, body, field):
    studio.error(studio.post(f"/api/runs/{ID}/modes", body, 422), field)


def test_only_a_result_has_vibrations(studio):
    studio.get(f"/api/runs/{ID}/modes/shape", 404)
    final = studio.folder(ID) / "run/final.json"
    final.write_text(json.dumps({**json.loads(final.read_text()), "converged": False}))
    body = {"density_g_cm3": 1.27, "masses": {}}
    studio.error(studio.post(f"/api/runs/{ID}/modes", body, 409), None)
    assert "vibrates" not in studio.get(f"/api/runs/{ID}").json()["result"]


def test_heat_alone_does_not_vibrate():
    raw = yaml.safe_load((ROOT / "problems/scenes/heat_sink.yaml").read_text())
    assert offered(raw) is None


def test_the_command_says_what_is_missing(done):
    def said(*args):
        got = subprocess.run([sys.executable, "-m", "trabec.cli", "modes", str(done / "run"),
                              "--problem", str(done / "scene.yaml"), *args],
                             capture_output=True, text=True)  # fmt: skip
        assert got.returncode == 2
        return got.stderr

    assert "--density" in said()
    assert "no region 'nose'" in said("--density", "1", "--mass", "nose=3")
    assert "<region>=<grams>" in said("--density", "1", "--mass", "tip")


@pytest.mark.skipif(
    page.CHROME is None or shutil.which("node") is None, reason="needs Chromium and Node"
)  # noqa: E501
def test_the_page_computes_and_shows_a_mode(tmp_path, done, monkeypatch):
    """The part really moves: two pictures, taken as they are drawn, differ while a mode is shown
    and are the same once it stops."""
    monkeypatch.setenv("TRABEC_CHROMIUM", page.CHROME)
    repo = page.checkout(tmp_path)
    shutil.copytree(done, repo / "build/studio/runs" / ID)
    look = """window.matchMedia = () => ({ matches: false, addEventListener() {} });
      window.shot = () => new Promise(ok => requestAnimationFrame(() => requestAnimationFrame(() => ok(q('#stage canvas').toDataURL()))));
      window.moves = async () => { window.moved = null; const a = await shot(); await new Promise(ok => setTimeout(ok, 300)); window.moved = a !== await shot(); };"""  # noqa: E501
    first = "q('#vibration tbody tr td').innerText"
    steps = [
        *page.OPEN,
        ["the result", look, "q('#modes-go') && q('#download')"],
        ["its density is known", "", "q('#density').value === '1.27'"],
        ["computed", "q('#rides-0').value = '50'; q('#modes-go').click()",
         "q('#vibration table') && q('#vibration').innerText.includes('50 g ride on it')"],
        ["with its unit", "", f"/^[0-9.]+ Hz$/.test({first})"],
        ["shown", "q('[data-mode=\"0\"]').click()", "q('[data-mode=\"0\"]').ariaPressed === 'true'"],  # noqa: E501
        ["it moves", "moves()", "window.moved === true"],
        ["another one", "q('[data-mode=\"2\"]').click()",
         "q('[data-mode=\"2\"]').ariaPressed === 'true' && q('[data-mode=\"0\"]').ariaPressed === 'false'"],  # noqa: E501
        ["stopped", "q('[data-mode=\"2\"]').click()", "!q('#vibration [aria-pressed=true]')"],
        ["Korean", "q('[lang=ko]').click()", "q('#vibration').innerText.includes('고유 진동수')"],
    ]  # fmt: skip
    with page.serve(repo, REAL) as base:
        page.walk(base, steps, hash=f"#/run/{ID}", allow=set())
