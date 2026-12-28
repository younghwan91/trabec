"""The studio on a free port of 127.0.0.1 in a thread, for the tests that open its page."""

from __future__ import annotations

import contextlib
import shutil
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def checkout(folder: Path) -> Path:
    """A scratch checkout: the example scenes and nothing else."""
    repo = (folder / "checkout").resolve()
    shutil.copytree(ROOT / "problems/scenes", repo / "problems/scenes")
    return repo


def _chosen(app, lang: str):
    """`app` with a page that already holds the choice of a language."""
    from starlette.responses import HTMLResponse

    kept = f'<script>localStorage.setItem("trabec-studio-language", "{lang}")</script>'

    async def with_choice(scope, receive, send):
        if scope["type"] == "http" and scope["path"] == "/":
            page = (ROOT / "dashboard/studio/web/index.html").read_text(encoding="utf-8")
            answer = HTMLResponse(page.replace("<head>", "<head>" + kept, 1))
            return await answer(scope, receive, send)
        return await app(scope, receive, send)

    return with_choice


@contextlib.contextmanager
def serve(repo: Path, engine: tuple[str, ...], lang: str = "en", port: int = 0,
          around=None):  # fmt: skip
    """The address of the studio of `repo`, its page as a reader of `lang` finds it on a later
    visit; its engine processes end with it. `around`: given the app, answers for it (an app)."""
    import uvicorn

    from dashboard.__main__ import bind
    from dashboard.studio.app import create_app

    sock = bind(port)
    app = create_app(repo, engine)
    if around is not None:
        app = around(app)
    config = uvicorn.Config(app if lang == "en" else _chosen(app, lang), log_level="warning",
                            proxy_headers=False, timeout_graceful_shutdown=2)  # fmt: skip
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    end = time.monotonic() + 30
    while not server.started and thread.is_alive() and time.monotonic() < end:
        time.sleep(0.02)
    assert server.started
    try:
        yield f"http://127.0.0.1:{sock.getsockname()[1]}"
    finally:
        server.should_exit = True
        thread.join(20)
        sock.close()
        assert not thread.is_alive()
