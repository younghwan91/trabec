"""Headless smoke check of the 3D view in a real browser (Chromium with SwiftShader WebGL): a run
with design.stl and scene.json opens with its conditions drawn; one without scene.json shows the
shape and "조건 기록 없음"; a malformed scene.json is an error inside the view while the page keeps
working. Uses tools/viewer_shot.py and the CDP driver; skipped without Chromium, Node or the
`dashboard` extra."""

import importlib.util
import json
import re
import shutil
import struct
from pathlib import Path

import pytest

pytest.importorskip("starlette")
pytest.importorskip("uvicorn")

from tests.dashboard.cdp_run import run_driver  # noqa: E402
from tests.dashboard.test_viewer import scene_doc  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("viewer_shot", ROOT / "tools" / "viewer_shot.py")
shot = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(shot)
CHROME = shot.find_chrome()
pytestmark = [
    pytest.mark.skipif(CHROME is None, reason="needs Chromium (TRABEC_CHROMIUM)"),
    pytest.mark.skipif(shutil.which("node") is None, reason="needs node (drives Chromium)"),
]


def page_dom(url: str) -> str:
    """The page's html once its 3D view has settled (editor_cdp.mjs `dom`); one that never does
    comes back as it stands, still "loading", and fails the test that looks at it."""
    run = run_driver([CHROME, url, "dom"], timeout=180)
    assert run.returncode == 0, run.stderr or run.stdout[-2000:]
    seen = json.loads(run.stdout)
    assert "error" not in seen, seen["error"]
    return seen["steps"]["dom"]


def tetra_stl() -> bytes:
    """A binary STL: a tetrahedron spanning the fixture scene's 60 x 20 x 20 mm grid."""
    v = [(0, 0, 0), (60, 0, 0), (0, 20, 0), (0, 0, 20)]
    faces = [(0, 2, 1), (0, 1, 3), (0, 3, 2), (1, 2, 3)]
    out = b"\0" * 80 + struct.pack("<I", len(faces))
    for f in faces:
        out += struct.pack("<3f", 0, 0, 0) + b"".join(struct.pack("<3f", *v[i]) for i in f)
        out += b"\0\0"
    return out


@pytest.fixture
def site(tmp_path):
    root = tmp_path / "wt"
    for name, scene in (("drawn", scene_doc()), ("none", None), ("bad", '{"schema": 1')):
        run = root / "build" / name
        run.mkdir(parents=True)
        (run / "history.json").write_text('{"rows": []}')
        (run / "design.stl").write_bytes(tetra_stl())
        if scene is not None:
            text = scene if isinstance(scene, str) else json.dumps(scene)
            (run / "scene.json").write_text(text)
    with shot.serve([str(root)]) as base:
        yield base


@pytest.mark.parametrize(
    "run, scene, text",
    [("drawn", "drawn", "가장 긴 화살표 = 100 N"), ("none", "none", "조건 기록 없음"),
     ("bad", "error", "scene.json이 올바른 JSON이 아닙니다")],
)  # fmt: skip
def test_view_opens_in_a_browser(site, run, scene, text):
    dom = page_dom(shot.view_url(site, f"wt/build/{run}/history.json"))
    assert shot.viewer_state(dom) == {"state": "ready", "scene": scene}, dom[-2000:]
    assert text in dom
    assert 'class="v3d-canvas"' in dom  # WebGL came up and the canvas is in the page
    assert "최근 실행" in dom and "3D 보기" in dom  # the rest of the page still renders


def test_live_view_opens_in_a_browser(tmp_path):
    """A live folder written a moment ago: #live=<id> opens the 실시간 view, draws the latest
    frame as voxels with its conditions and labels it as not a result."""
    import time

    from tests.dashboard.conftest import write_live

    root = tmp_path / "wt"
    write_live(root / "build" / "live-run", steps=3, t=time.time())
    with shot.serve([str(root)]) as base:
        url = f"{base}/#live={shot.quote('wt/build/live-run/live', safe='')}"
        dom = page_dom(url)
    m = re.search(r'<dialog id="v3d"[^>]*>', dom)
    assert m, dom[-2000:]
    attrs = dict(re.findall(r'data-(state|scene|mode|step)="([^"]*)"', m.group(0)))
    assert attrs == {"state": "live", "scene": "drawn", "mode": "live", "step": "2"}, dom[-3000:]
    # its last frame is final: the badges in the title and the live bar say it ended, not 진행 중
    dialog = dom.split('<dialog id="v3d"', 1)[1].split("</dialog>", 1)[0]
    assert dialog.count("최적화 끝 — 결과 아님") >= 2 and "진행 중" not in dialog, dialog[:3000]
    assert "반복 2회" in dom


def test_an_unconverged_run_reads_as_no_result(tmp_path):
    """A run that stopped on its time limit (converged false) is "미수렴" in the run list, never
    "FEM 확인", and its 3D view carries the gallery's "미수렴 — 결과 아님"."""
    run = tmp_path / "wt" / "build" / "slow"
    run.mkdir(parents=True)
    history = {"command": "run", "result": {"converged": False, "stopped_by": "max_seconds"},
               "rows": [{"iteration": 0, "J": 2.0}, {"iteration": 1, "J": 1.5}]}  # fmt: skip
    (run / "history.json").write_text(json.dumps(history))
    (run / "final.json").write_text(json.dumps({"J": 1.5}))  # evaluated: the run has ended
    (run / "design.stl").write_bytes(tetra_stl())
    (run / "scene.json").write_text(json.dumps(scene_doc()))
    with shot.serve([str(tmp_path / "wt")]) as base:
        dom = page_dom(shot.view_url(base, "wt/build/slow/history.json"))
    assert shot.viewer_state(dom) == {"state": "ready", "scene": "drawn"}, dom[-2000:]
    title = re.search(r'<div class="v3d-title">.*?</div>', dom, re.S)
    assert title and "미수렴 — 결과 아님" in title.group(0), dom[-3000:]
    # a listener is told before the shape: the names of the dialog and of the canvas carry the mark
    for tag in (r'<dialog id="v3d"[^>]*>', r"<canvas[^>]*v3d-canvas[^>]*>"):
        name = re.search(r'aria-label="([^"]*)"', re.search(tag, dom).group(0)).group(1)
        assert re.search(r"slow.*미수렴 — 결과 아님\. 설계 형상", name), name
    runs = dom.split('id="runs"', 1)[1].split("</section>", 1)[0]
    assert "미수렴" in runs and "FEM 확인" not in runs, runs[:3000]


def _layers(dom: str) -> list[str] | None:
    """The layers the viewer dialog says are on (its data-layers), or None without the attribute."""
    m = re.search(r'<dialog id="v3d"[^>]*>', dom)
    found = re.search(r'data-layers="([^"]*)"', m.group(0)) if m else None
    return None if found is None else [x for x in found.group(1).split(",") if x]


@pytest.fixture
def thermal_site(tmp_path):
    """A heated_bracket run (its scene.json as `trabec p0 run` writes it) and a scene whose
    keep-in mask has more cells than the viewer draws."""
    import base64

    import numpy as np

    from trabec import cli
    from trabec.examples import load_problem

    root = tmp_path / "wt"
    bracket = cli._scene_doc(load_problem(ROOT / "problems" / "heated_bracket.yaml"))
    grid = {"shape": [40, 40, 40], "h": 1.5, "origin": [0.0, 0.0, 0.0], "units": "mm"}
    big = scene_doc(grid=grid)
    packed = base64.b64encode(np.packbits(np.ones(40**3, dtype=bool)).tobytes()).decode()
    big["masks"] = {"encoding": "packbits-base64", "solid": packed,
                    "void": base64.b64encode(bytes(40**3 // 8)).decode()}  # fmt: skip
    for name, doc in (("bracket", bracket), ("big", big)):
        run = root / "build" / name
        run.mkdir(parents=True)
        (run / "history.json").write_text('{"rows": []}')
        (run / "design.stl").write_bytes(tetra_stl())
        (run / "scene.json").write_text(json.dumps(doc))
    with shot.serve([str(root)]) as base:
        yield base


def test_heat_and_mask_layers_in_a_browser(thermal_site):
    """The heat layer is on by default with its legend rows; `&layers=solid` in the address opens
    the view with only the keep-in cells, and their legend row."""
    url = shot.view_url(thermal_site, "wt/build/bracket/history.json")
    dom = page_dom(url)
    assert shot.viewer_state(dom) == {"state": "ready", "scene": "drawn"}, dom[-2000:]
    assert _layers(dom) == ["loads", "supports", "heat"], dom[-2000:]
    assert "열원 2 W" in dom and "냉각면" in dom
    assert '<span class="nm">고체<' not in dom  # no legend row: keep-in is off by default
    assert 'data-layers="loads,supports,heat"' in dom.split('id="v3d-stage"', 1)[1][:400]

    dom = page_dom(url + "&layers=solid")
    assert shot.viewer_state(dom) == {"state": "ready", "scene": "drawn"}, dom[-2000:]
    assert _layers(dom) == ["solid"], dom[-2000:]
    assert '<span class="nm">고체<' in dom
    assert "열원 2 W" not in dom and "냉각면" not in dom
    button = re.search(r'<button[^>]*id="v3d-solid"[^>]*>', dom)
    assert button and 'aria-pressed="true"' in button.group(0)


def test_a_mask_with_too_many_cells_is_not_drawn(thermal_site):
    url = shot.view_url(thermal_site, "wt/build/big/history.json") + "&layers=solid,loads"
    dom = page_dom(url)
    assert shot.viewer_state(dom) == {"state": "ready", "scene": "drawn"}, dom[-2000:]
    assert _layers(dom) == ["loads"], dom[-2000:]  # the 64,000-cell keep-in layer is turned off
    assert "개를 넘어 그리지 않았습니다" in dom
    assert "고체: 셀 " in dom  # named in that note


def test_void_layer_toggle_in_a_browser(tmp_path):
    """A scene with a design list (`roles.design`: every cell outside it is void), its scene.json
    as `trabec p0 run` writes it: clicking the 비움 toggle draws the void cells, adds its legend
    row, and names it in data-layers and in the address (history.replaceState, so a link reopens
    the same view); a second click takes all three away again."""
    from trabec import cli
    from trabec.examples import load_problem

    text = (ROOT / "problems" / "scenes" / "cantilever.yaml").read_text()
    roles = "roles:\n  keep_solid: [root, tip]\n"
    assert roles in text  # the cantilever sample, with a design list added below
    src = tmp_path / "design_list.yaml"
    design = "  design: [tip_pad]  # only the pad's beam: every other cell is void\n"
    src.write_text(text.replace(roles, "roles:\n" + design + "  keep_solid: [root, tip]\n"))
    doc = cli._scene_doc(load_problem(src))
    root = tmp_path / "wt"
    run = root / "build" / "voids"
    run.mkdir(parents=True)
    (run / "history.json").write_text('{"rows": []}')
    (run / "design.stl").write_bytes(tetra_stl())
    (run / "scene.json").write_text(json.dumps(doc))
    with shot.serve([str(root)]) as base:
        url = shot.view_url(base, "wt/build/voids/history.json")
        out = run_driver([CHROME, url, "layers"], timeout=180)
    assert out.returncode == 0, out.stderr
    seen = json.loads(out.stdout)
    assert "error" not in seen, (seen.get("error"), seen["steps"])
    s = seen["steps"]
    for name, step in s.items():
        assert not step.get("timedOut"), (name, step)
    hash_layers = lambda h: re.fullmatch(r"#3d=[^&]+&layers=(.*)", h).group(1).split(",")  # noqa: E731

    opened = s["opened"]
    assert opened["layers"] == "loads,supports,uncertainty" and opened["disabled"] is False, opened
    assert opened["pressed"] == "false" and "비움" not in opened["legend"]
    # the address names the layers switched on (heat too: on by default, nothing to draw here)
    assert hash_layers(opened["hash"]) == ["loads", "supports", "uncertainty", "heat"], opened
    on = s["on"]
    assert on["layers"] == "loads,supports,uncertainty,void" and on["stage"] == on["layers"], on
    assert on["pressed"] == "true" and "비움" in on["legend"], on
    assert hash_layers(on["hash"]) == ["loads", "supports", "uncertainty", "void", "heat"], on
    off = s["off"]
    assert off["layers"] == opened["layers"] and off["pressed"] == "false", off
    assert "비움" not in off["legend"] and hash_layers(off["hash"]) == hash_layers(opened["hash"])
