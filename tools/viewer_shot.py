"""Headless check and screenshot of the dashboard's 3D view (dashboard/web/viewer3d.js).

    uv run --extra dashboard python tools/viewer_shot.py [--out build/dashboard/viewer.png]

Runs `trabec p0 run` on the cantilever into build/dashboard/cantilever-run (unless that run is
already there; about 6 s on a CPU), serves the dashboard with this checkout as its only root on a
free 127.0.0.1 port (never the live 8770), opens `/#3d=<run id>` in headless Chromium with
SwiftShader WebGL, writes the screenshot and prints the viewer's state from the DOM
(`data-state`, `data-scene` on <dialog id="v3d">). Chromium: $TRABEC_CHROMIUM, a chromium or
chrome on PATH, Playwright's download in ~/.cache/ms-playwright (the headless shell first), or on a
Mac the one in /Applications.
tests/dashboard/test_viewer_browser.py uses the same helpers.
"""

from __future__ import annotations

import argparse
import contextlib
import glob
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
RUN = Path("build/dashboard/cantilever-run")
PLAYWRIGHT = (
    "~/.cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux64/"
    "chrome-headless-shell",
    "~/.cache/ms-playwright/chromium-*/chrome-linux64/chrome",
)

MAC = (  # GitHub's macOS image has the first
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
)


def find_chrome() -> str | None:
    env = os.environ.get("TRABEC_CHROMIUM")
    if env:
        return env
    for name in ("chromium", "chromium-browser", "google-chrome", "chrome"):
        if shutil.which(name):
            return shutil.which(name)
    for pattern in PLAYWRIGHT:
        hits = sorted(glob.glob(os.path.expanduser(pattern)))
        if hits:
            return hits[-1]
    return next((path for path in MAC if os.path.isfile(path)), None)


@contextlib.contextmanager
def serve(roots: list[str], state: Path | None = None):
    """The dashboard on a free 127.0.0.1 port in a thread; yields the base URL."""
    import uvicorn

    sys.path.insert(0, str(ROOT))
    from dashboard.__main__ import bind
    from dashboard.app import build
    from dashboard.config import parse
    from dashboard.prs import PrCache
    from dashboard.service import Service

    state = state or ROOT / "dashboard" / "state.example.json"
    config = parse({"paths": {"roots": roots, "state": str(state), "ledger": []}})
    app = build(Service(config, prs=PrCache(None, runner=lambda a: "[]")))
    sock = bind(0)
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", proxy_headers=False))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.02)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(10)
        sock.close()


def chrome(chrome_path: str, url: str, *args: str, budget_ms: int = 6000, timeout: float = 120):
    """Run headless Chromium on `url` with a throwaway profile; returns stdout."""
    with tempfile.TemporaryDirectory(prefix="trabec-chrome-") as profile:
        cmd = [chrome_path, "--no-sandbox", f"--user-data-dir={profile}", "--use-angle=swiftshader",
               "--enable-unsafe-swiftshader", "--hide-scrollbars", "--window-size=1400,1000",
               f"--virtual-time-budget={budget_ms}", *args, url]  # fmt: skip
        if "headless-shell" not in Path(chrome_path).name:
            cmd.insert(1, "--headless=new")
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return out.stdout


def viewer_state(dom: str) -> dict:
    """data-state / data-scene of the viewer dialog in a dumped DOM ({} if it is not there)."""
    m = re.search(r'<dialog id="v3d"[^>]*>', dom)
    return dict(re.findall(r'data-(state|scene)="([^"]*)"', m.group(0))) if m else {}


def view_url(base: str, run_id: str) -> str:
    return f"{base}/#3d={quote(run_id, safe='')}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=ROOT / "build" / "dashboard" / "viewer.png")
    args = ap.parse_args(argv)
    path = find_chrome()
    if path is None:
        print("viewer_shot: no Chromium found (set TRABEC_CHROMIUM)", file=sys.stderr)
        return 2
    run = ROOT / RUN
    if not (run / "design.stl").is_file() or not (run / "scene.json").is_file():
        cmd = [sys.executable, "-m", "trabec.cli", "p0", "run", "problems/cantilever.yaml",
               "--out", str(RUN), "--max-iter", "80", "--threads", "2"]  # fmt: skip
        subprocess.run(cmd, cwd=ROOT, check=True, stdout=subprocess.DEVNULL)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with serve([str(ROOT)]) as base:
        url = view_url(base, f"{ROOT.name}/{RUN.as_posix()}/history.json")
        t0 = time.perf_counter()
        chrome(path, url, f"--screenshot={args.out.resolve()}")
        state = viewer_state(chrome(path, url, "--dump-dom"))
    print(f"viewer_shot: {args.out} ({time.perf_counter() - t0:.1f} s) viewer {state}")
    return 0 if state == {"state": "ready", "scene": "drawn"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
