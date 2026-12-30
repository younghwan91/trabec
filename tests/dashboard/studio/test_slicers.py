"""Opening a result in an installed slicer (`dashboard/studio/slicers.py`). A small script on the PATH
stands in for the slicer; the files are those of the stand-in engine or, once, the engine's own."""  # noqa: E501

import json
import re
import shutil
import sys
import time
import zipfile

import pytest

pytest.importorskip("httpx2")

from dashboard.studio import slicers
from tests.dashboard.studio import test_page_browser as page
from tests.dashboard.studio.test_app import repo, studio  # noqa: F401
from tests.dashboard.studio.test_run_browser import ENGINE, RESULT, finished, get, until
from tests.dashboard.studio.test_vibration import ID, done  # noqa: F401
from tests.dashboard.studio.test_vibration import studio as real_studio  # noqa: F401

pytestmark = pytest.mark.xdist_group("vibration")  # share test_vibration's engine run


@pytest.fixture
def orca(tmp_path, monkeypatch):
    """OrcaSlicer on the PATH of a computer with a desktop: it writes down what it was given."""
    folder, said = tmp_path / "bin", tmp_path / "given.json"
    folder.mkdir()
    script = folder / "orca-slicer"
    script.write_text(f"#!{sys.executable}\nimport json, sys\n"
                      f"json.dump(sys.argv[1:], open({str(said)!r}, 'w'))\n")  # fmt: skip
    script.chmod(0o755)
    monkeypatch.setattr(slicers, "PLATFORM", "linux")  # looked for on the PATH, on a Mac too
    monkeypatch.setenv("PATH", f"{folder}:/usr/bin:/bin")
    monkeypatch.setenv("DISPLAY", ":0")
    return said


def test_an_installed_slicer_gets_the_3mf(real_studio, orca):  # noqa: F811
    s = real_studio
    folder = s.folder(ID)
    record = json.loads((folder / "run.json").read_text())
    (folder / "run.json").write_text(json.dumps({**record, "export": {"ok": True, "reason": None}}))
    from dashboard.studio.app import create_app
    from tests.dashboard.client import client_of
    from tests.dashboard.studio.test_app import REAL, Studio

    shutil.copy(folder / "run/design.stl", folder / "run/design_smooth.stl")
    with client_of(create_app(s.repo, REAL)) as client:
        again = Studio(s.repo, client)
        assert again.get("/api/slicers").json() == {
            "slicers": [{"id": "orca", "name": "OrcaSlicer"}]
        }
        again.post(f"/api/runs/{ID}/open", {"slicer": "orca"})
        end = time.monotonic() + 20
        while not orca.exists() or not orca.read_text():
            assert time.monotonic() < end
            time.sleep(0.05)
        assert json.loads(orca.read_text()) == [str(folder / "run" / slicers.FILE)]
        got = again.get(f"/api/runs/{ID}/3mf")
        assert re.search(r"filename=.cantilever-.*\.3mf", got.headers["content-disposition"])
        for bad in ("prusa", "../sh", None, 3):
            again.error(again.post(f"/api/runs/{ID}/open", {"slicer": bad}, 422), "slicer")
    with zipfile.ZipFile(folder / "run" / slicers.FILE) as z:
        model = next(n for n in z.namelist() if n.endswith(".model"))
        assert b'unit="millimeter"' in z.read(model)[:2000]


def test_without_a_desktop_none_is_offered(orca, monkeypatch):
    monkeypatch.delenv("DISPLAY")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    assert slicers.installed() == {}


def test_a_flatpak_may_read_the_folder_of_the_file(monkeypatch):
    monkeypatch.setattr(slicers, "PLATFORM", "linux")
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setattr(slicers, "_flatpaks", lambda: {"com.prusa3d.PrusaSlicer"})
    monkeypatch.setattr(slicers.shutil, "which", lambda name: None)
    name, command = slicers.installed()["prusa"]
    assert name == "PrusaSlicer" and command[:2] == ["flatpak", "run"]
    assert "--filesystem={folder}:ro" in command


def test_on_a_mac_the_applications_are_looked_through(tmp_path, monkeypatch):
    monkeypatch.setattr(slicers, "PLATFORM", "darwin")
    monkeypatch.setattr(slicers, "MAC", tmp_path)
    (tmp_path / "BambuStudio.app").mkdir()
    assert slicers.installed() == {
        "bambu": ("Bambu Studio", ["open", "-a", str(tmp_path / "BambuStudio.app")])
    }


def test_only_a_smoothed_result_is_printed(studio):  # noqa: F811
    for plan in ({"converged": False}, {"export": "refuse"}):
        run = studio.ended(**plan)
        studio.get(f"/api/runs/{run['id']}/3mf", 409)
        studio.error(studio.post(f"/api/runs/{run['id']}/open", {"slicer": "orca"}, 409), None)


@pytest.mark.skipif(page.CHROME is None or shutil.which("node") is None, reason="needs Chromium")
def test_the_page_offers_the_slicer_and_the_file(tmp_path, orca, monkeypatch):
    found = slicers.installed()
    monkeypatch.undo()  # the browser that is driven needs the real PATH and no made-up desktop
    monkeypatch.setattr(slicers, "installed", lambda: found)
    monkeypatch.setenv("TRABEC_CHROMIUM", page.CHROME)
    repo = page.checkout(tmp_path)  # noqa: F811
    with page.serve(repo, ENGINE) as base:
        id = finished(base, repo, shape=True, steps=[3, 0.05], final_json=RESULT)
        until(lambda: get(base, f"/api/runs/{id}")["result"]["stl_url"])
        (repo / "build/studio/runs" / id / "run" / slicers.FILE).write_bytes(b"PK")
        steps = [
            *page.OPEN,
            ["offered", "", "q('[data-slicer=orca]')?.textContent === 'Open in OrcaSlicer'"],
            ["the file for others", "", "q('#download-3mf').href.endsWith('/3mf')"],
            ["opened", "q('[data-slicer=orca]').click()",
             "q('#print [role=status]').textContent.startsWith('OrcaSlicer was started')"],
            ["not checked", "", "q('#print').innerText.includes('strength is not checked')"],
        ]  # fmt: skip
        page.walk(base, steps, hash=f"#/run/{id}", allow=set())
    assert json.loads(orca.read_text())[0].endswith(slicers.FILE)
