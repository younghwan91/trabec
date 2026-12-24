"""`python -m dashboard --config <path> --port 8770`: serve the dashboard on 127.0.0.1 only.

`python -m dashboard enroll [--config <path>]` prints a single-use passkey enrolment code (10
minutes) for the editor, only at an interactive terminal; agents never run it.
"""

from __future__ import annotations

import argparse
import socket
import sys
from pathlib import Path

from .config import DEFAULT_PORT, HOST, ConfigError, load


def bind(port: int) -> socket.socket:
    """A listening socket on 127.0.0.1:`port`; OSError when the port cannot be held."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # restart after TIME_WAIT
        sock.bind((HOST, port))
        sock.listen(128)
    except OSError:
        sock.close()
        raise
    sock.set_inheritable(True)
    return sock


def enroll(argv: list[str]) -> int:
    """Print a new enrolment code; exit 2, writing nothing, unless stdin and stdout are a TTY."""
    ap = argparse.ArgumentParser(prog="python -m dashboard enroll", description=enroll.__doc__)
    ap.add_argument("--config", type=Path, default=None, help="TOML config (default: built-in)")
    args = ap.parse_args(argv)
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print("dashboard enroll: 대화형 터미널에서만 등록 코드를 만듭니다.", file=sys.stderr)
        return 2
    try:
        config = load(args.config)
    except (OSError, ConfigError) as err:
        print(f"dashboard: {err}", file=sys.stderr)
        return 2
    try:
        from datetime import UTC, datetime

        from .editor.passkey import CODE_TTL, PasskeyStore, StoreError, make_enroll_code
    except ImportError as err:
        print(f"dashboard: {err}; run with the extra: uv run --extra dashboard python -m "
              "dashboard enroll", file=sys.stderr)  # fmt: skip
        return 2
    store = PasskeyStore(Path(config.editor.passkey_dir))
    try:
        n = len(store.list())
    except StoreError as err:
        print(f"dashboard enroll: {err}", file=sys.stderr)
        return 1
    code = make_enroll_code(store.dir, datetime.now(UTC))
    minutes = int(CODE_TTL.total_seconds() // 60)
    print(f"등록 코드: {code}  ({minutes}분 동안 한 번만 쓸 수 있습니다)")
    print("편집기의 /editor/enroll에서 이 코드를 넣고 Windows Hello로 등록하세요.")
    if n:
        print(f"이미 등록된 패스키가 {n}개 있습니다. "
              "새 기기를 등록하려면 그 패스키로 먼저 확인해야 합니다.")  # fmt: skip
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["enroll"]:
        return enroll(argv[1:])
    ap = argparse.ArgumentParser(prog="python -m dashboard", description=__doc__)
    ap.add_argument("--config", type=Path, default=None, help="TOML config (default: built-in)")
    ap.add_argument(
        "--port", type=int, default=None, help=f"port (default: config, else {DEFAULT_PORT})"
    )
    args = ap.parse_args(argv)
    try:
        config = load(args.config)
    except (OSError, ConfigError) as err:
        print(f"dashboard: {err}", file=sys.stderr)
        return 2
    try:
        import uvicorn

        from .app import build
        from .service import Service
    except ImportError as err:
        print(
            f"dashboard: {err}; run with the extra: uv run --extra dashboard python -m dashboard",
            file=sys.stderr,
        )
        return 2
    port = args.port if args.port is not None else config.port
    # Bind first, so a taken port is reported as such and no URL is printed for a server that
    # never started.
    try:
        sock = bind(port)
    except OSError as err:
        print(
            f"dashboard: {HOST}:{port} 포트를 열 수 없습니다 ({err.strerror or err}). "
            f"다른 프로그램이 쓰고 있을 수 있습니다. --port로 다른 포트를 고르세요.",
            file=sys.stderr,
        )
        return 1
    app = build(Service(config))
    server = uvicorn.Server(
        uvicorn.Config(app, host=HOST, port=port, log_level="warning", proxy_headers=False)
    )
    print(f"dashboard: http://{HOST}:{port}/ (config {config.path or 'built-in defaults'})")
    sys.stdout.flush()
    server.run(sockets=[sock])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
