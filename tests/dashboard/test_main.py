"""`python -m dashboard`: a taken port is a clear error, and no URL is printed before the bind."""

import socket

import pytest

pytest.importorskip("uvicorn")

from dashboard.__main__ import bind, main  # noqa: E402
from dashboard.config import HOST  # noqa: E402


def test_taken_port_is_a_clear_error_without_a_url(capsys, tmp_path):
    taken = socket.socket()
    taken.bind((HOST, 0))
    taken.listen(1)
    port = taken.getsockname()[1]
    try:
        config = tmp_path / "dashboard.toml"
        config.write_text(f'[paths]\nstate = "{tmp_path}/state.json"\n')
        assert main(["--config", str(config), "--port", str(port)]) == 1
    finally:
        taken.close()
    out = capsys.readouterr()
    assert "http://" not in out.out
    assert f"{HOST}:{port}" in out.err and "포트를 열 수 없습니다" in out.err


def test_bind_holds_a_free_port_on_loopback_only():
    sock = bind(0)
    try:
        assert sock.getsockname()[0] == HOST
    finally:
        sock.close()
