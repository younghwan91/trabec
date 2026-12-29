"""`trabec studio` hands over to the studio's server and does nothing else itself."""

import importlib.util
import os
import platform
import sys
from pathlib import Path

import pytest

from trabec import cli, runtime

ROOT = Path(__file__).resolve().parents[1]


class Replaced(Exception):
    pass


@pytest.fixture
def calls(monkeypatch):
    """What `os.execv` was called with; the runtime must not be set up before."""
    calls = []
    monkeypatch.setattr(sys, "platform", "linux")

    def execv(path, argv):
        calls.append((path, argv, os.getcwd()))
        raise Replaced

    monkeypatch.setattr(os, "execv", execv)
    monkeypatch.setattr(runtime, "configure", lambda **_: pytest.fail("the runtime was set up"))
    monkeypatch.chdir(ROOT / "tests")
    return calls


@pytest.mark.parametrize(
    "argv, passed",
    [([], ["--port", "8780"]),
     (["--port", "9000", "--no-browser"], ["--port", "9000", "--no-browser"])],
)  # fmt: skip
def test_it_becomes_the_server_in_the_checkout(calls, argv, passed):
    with pytest.raises(Replaced):
        cli.main(["studio", *argv])
    command = [sys.executable, "-m", "dashboard.studio", *passed]
    assert calls == [(sys.executable, command, str(ROOT))]


def test_on_windows_it_names_wsl_before_anything_else(calls, monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(cli, "__file__", str(tmp_path / "lib/site/trabec/cli.py"))
    assert cli.main(["studio"]) == 2
    err = capsys.readouterr().err
    assert "runs on Linux and macOS" in err and "WSL" in err
    assert "git clone" not in err and not calls


def _mac(monkeypatch, version, machine):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(platform, "mac_ver", lambda: (version, ("", "", ""), machine))
    monkeypatch.setattr(platform, "machine", lambda: machine)


@pytest.mark.parametrize("version", ["14.0", "15.7.2", "26.1", ""])
def test_on_a_mac_with_apple_silicon_it_becomes_the_server(calls, monkeypatch, version):
    _mac(monkeypatch, version, "arm64")
    with pytest.raises(Replaced):
        cli.main(["studio"])
    assert calls


@pytest.mark.parametrize("version, machine", [("13.7", "arm64"), ("15.1", "x86_64")])
def test_on_another_mac_it_says_what_is_supported(calls, monkeypatch, capsys, version, machine):
    _mac(monkeypatch, version, machine)
    assert cli.main(["studio"]) == 2
    err = capsys.readouterr().err
    assert "Apple silicon" in err and "macOS 14 or later" in err
    assert f"macOS {version}" in err and machine in err and not calls


def test_outside_a_checkout_it_says_to_clone(calls, monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(cli, "__file__", str(tmp_path / "lib/site/trabec/cli.py"))
    assert cli.main(["studio"]) == 2
    err = capsys.readouterr().err
    assert "git clone https://github.com/younghwan91/trabec" in err and not calls


@pytest.mark.parametrize("missing", ["starlette", "uvicorn"])
def test_without_the_extra_it_says_how_to_get_it(calls, monkeypatch, capsys, missing):
    found = importlib.util.find_spec
    monkeypatch.setattr(
        importlib.util, "find_spec", lambda name, *a: None if name == missing else found(name, *a)
    )
    assert cli.main(["studio"]) == 2
    assert "uv run --extra studio trabec studio" in capsys.readouterr().err and not calls


@pytest.mark.parametrize("port", ["-1", "65536", "x"])
def test_a_port_that_is_none_is_refused(calls, port):
    with pytest.raises(SystemExit) as e:
        cli.main(["studio", "--port", port])
    assert e.value.code == 2 and not calls
