"""Config: the example parses; the bind host cannot be changed."""

from pathlib import Path

import pytest

from dashboard.config import HOST, ConfigError, EditorConfig, load, parse

EXAMPLE = Path(__file__).parents[2] / "dashboard" / "config.example.toml"


def test_example_parses():
    c = load(EXAMPLE)
    assert c.roots == ["~/git/trabec"]
    assert c.state_path.name == "state.json" and "build/dashboard" in str(c.state_path)
    assert c.budget_total_usd == 10.0
    assert c.budget_phases == {"P0": 3.3, "P1": 5.0, "P2": 3.0, "reserve": 0.75, "editor": 0.5}
    assert [r.phase for r in c.phase_rules] == ["editor", "P1", "P2", "P0"]
    assert c.prs_ttl_seconds == 60 and c.port == 8770
    assert c.editor == EditorConfig() and not c.editor.enabled


def test_defaults_without_a_file():
    c = load(None)
    assert c.roots and c.budget_total_usd == 10.0 and c.port == 8770
    assert c.budget_phases == {"P0": 3.3, "P1": 5.0, "P2": 3.0, "reserve": 0.75, "editor": 0.5}
    assert [r.phase for r in c.phase_rules] == ["editor", "P1", "P2", "P0"]
    assert parse({}).budget_phases == c.budget_phases
    assert parse({}).phase_rules == c.phase_rules
    # an explicit empty list stays empty but for the editor rule, which always comes first
    assert [r.phase for r in parse({"spend": {"phase_rule": []}}).phase_rules] == ["editor"]


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "localhost", "192.168.0.5"])
def test_only_loopback(host):
    with pytest.raises(ConfigError, match=HOST):
        parse({"server": {"host": host}})


@pytest.mark.parametrize(
    "data",
    [
        {"budget": {"total_usd": -1}},
        {"budget": {"phases": {"P0": "1"}}},
        {"paths": {"roots": [1]}},
        {"spend": {"phase_rule": [{"match": "*"}]}},
    ],
)
def test_bad_values(data):
    with pytest.raises(ConfigError):
        parse(data)


@pytest.mark.parametrize("name", [".modal.toml", ".env"])
def test_a_secret_file_is_not_read_as_config(tmp_path, name):
    p = tmp_path / name
    p.write_text("[server]\n")
    with pytest.raises(ConfigError, match="secret"):
        load(p)


ORIGIN = "https://trabec.tail1234.ts.net"


def _on(**kw) -> dict:
    """An enabled [editor] table; `repo` defaults to a path no test root holds."""
    return {"enabled": True, "origin": ORIGIN, "allowed_logins": ["owner@github"],
            "repo": "/nonexistent/trabec", **kw}  # fmt: skip


def test_editor_is_off_by_default():
    e = parse({}).editor
    assert e == EditorConfig() and not e.enabled and e.origin is None
    assert (e.max_running, e.budget_usd, e.job_default_usd, e.max_cells) == (2, 0.5, 0.05, 200_000)
    assert e.passkey_dir == "~/.config/trabec-dashboard" and e.allowed_logins == ()


def test_an_enabled_editor_parses(tmp_path):
    (tmp_path / "a").mkdir()
    c = parse(
        {
            "paths": {"roots": [str(tmp_path / "*")]},
            "editor": _on(repo=str(tmp_path / "a" / ".." / "a"), max_running=4, budget_usd=10,
                          job_default_usd=0.25, max_cells=1000, passkey_dir=str(tmp_path / "k")),
        }
    )  # fmt: skip
    e = c.editor
    assert e.enabled and e.origin == ORIGIN and e.allowed_logins == ("owner@github",)
    assert e.repo == str((tmp_path / "a").resolve()) and e.rp_id == "trabec.tail1234.ts.net"
    assert (e.max_running, e.budget_usd, e.job_default_usd, e.max_cells) == (4, 10.0, 0.25, 1000)


def test_editor_repo_is_stored_resolved(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / "repo").mkdir(parents=True)
    (tmp_path / "link").symlink_to(home / "repo")
    monkeypatch.setenv("HOME", str(home))
    for given in ["~/repo", str(tmp_path / "link"), str(home / "repo") + "/"]:
        c = parse({"paths": {"roots": [str(home / "repo")]}, "editor": _on(repo=given)})
        assert c.editor.repo == str((home / "repo").resolve()), given
    # a disabled editor keeps what was written (nothing was checked)
    assert parse({"editor": {"repo": "~/repo"}}).editor.repo == "~/repo"


def test_editor_repo_must_be_a_root(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    with pytest.raises(ConfigError, match="editor.repo"):
        parse({"paths": {"roots": [str(tmp_path / "a")]}, "editor": _on(repo=str(tmp_path / "b"))})
    with pytest.raises(ConfigError, match="editor.repo"):  # not a directory
        parse({"paths": {"roots": [str(tmp_path / "a")]},
               "editor": _on(repo=str(tmp_path / "c"))})  # fmt: skip
    with pytest.raises(ConfigError, match="editor.repo"):  # missing
        parse({"paths": {"roots": [str(tmp_path / "a")]}, "editor": _on(repo=None)})
    with pytest.raises(ConfigError, match="editor.repo"):  # inside a root is not the root
        (tmp_path / "a" / "sub").mkdir()
        parse({"paths": {"roots": [str(tmp_path / "a")]},
               "editor": _on(repo=str(tmp_path / "a" / "sub"))})  # fmt: skip


def test_origin_must_be_https_ts_net():
    for bad in ["http://x.ts.net", "https://x.example.com", "https://x.ts.net/path",
                "https://x.ts.net/", "https://x.ts.net?q=1", "https://x.ts.net:8443/",
                "https://user@x.ts.net", "https://ts.net", "https://x.ts.net.evil.com",
                "https://X.TS.NET", "https://x.ts.net#f", "http://x.ts.net:8443",
                # a port: 1-65535 in the browser's own form (no leading zero, never the default
                # port, which the browser leaves out of Origin, so no POST would ever match)
                "https://x.ts.net:", "https://x.ts.net:0", "https://x.ts.net:65536",
                "https://x.ts.net:08443", "https://x.ts.net:443", "https://x.ts.net:+1",
                # no other host: localhost is the browser tests' own override, never a config
                "http://localhost:8770", "http://127.0.0.1:8770", "https://localhost",
                "http://localhost", "https://localhost:8443", "http://localhost:8770/",
                # a trailing dot, an IP literal, a Unicode host (browsers send its punycode)
                "https://x.ts.net.", "https://x.ts.net.:8443", "https://[::1]:8443",
                "https://100.64.0.1:8443", "https://bücher.tail1.ts.net",
                None, 1]:  # fmt: skip
        with pytest.raises(ConfigError, match="editor.origin"):
            parse({"editor": _on(origin=bad)})


def test_allowed_hosts_are_as_strict_as_the_origin():
    """Each is what stands after https:// in an origin: a name of the tailnet, with its port."""
    good = ["x.ts.net", "host.tail1234.ts.net:8443", "xn--bcher-kva.tail1.ts.net"]
    c = parse({"server": {"allowed_hosts": good}})
    assert c.allowed_hosts == tuple(good) and c.hosts == set(good)
    assert parse({}).hosts == load(EXAMPLE).hosts == set()
    both = parse({"server": {"allowed_hosts": good}, "editor": {"origin": "https://y.ts.net:1"}})
    assert both.hosts == {*good, "y.ts.net:1"}
    for bad in ["https://x.ts.net", "x.example.com", "*", "*.ts.net", ".ts.net", "ts.net", "",
                "x.ts.net/", "x.ts.net/path", "x.ts.net?q", "x.ts.net#f", "user@x.ts.net",
                "X.TS.NET", "x.ts.net.", "x.ts.net.evil.com", "x.ts.net\n", " x.ts.net",
                "x.ts.net:", "x.ts.net:0", "x.ts.net:443", "x.ts.net:08443", "x.ts.net:65536",
                "localhost", "localhost:8770", "127.0.0.1:8770", "100.64.0.1", "[::1]:8443",
                "bücher.tail1.ts.net", None, 1]:  # fmt: skip
        with pytest.raises(ConfigError, match="server.allowed_hosts"):
            parse({"server": {"allowed_hosts": ["x.ts.net", bad]}})
    for bad in ("x.ts.net", None, {"x.ts.net": 1}):  # a list, also for one name
        with pytest.raises(ConfigError, match="server.allowed_hosts"):
            parse({"server": {"allowed_hosts": bad}})


@pytest.mark.parametrize(
    "origin, rp_id",
    [
        # `tailscale serve --https=8443` when 443 serves another app (the owner's host)
        ("https://host.tail1234.ts.net:8443", "host.tail1234.ts.net"),
        ("https://host.tail1234.ts.net:1", "host.tail1234.ts.net"),
        ("https://host.tail1234.ts.net:65535", "host.tail1234.ts.net"),
        ("https://host.tail1234.ts.net:80", "host.tail1234.ts.net"),  # not https's own
        ("https://xn--bcher-kva.tail1.ts.net", "xn--bcher-kva.tail1.ts.net"),  # punycode
    ],
)
def test_origin_may_carry_a_port_and_the_rp_id_is_the_host_alone(tmp_path, origin, rp_id):
    """WebAuthn takes an origin with a port under the relying party of its bare host; the POST
    check still compares the whole origin, port included (test_editor_guard)."""
    (tmp_path / "a").mkdir()
    e = parse({"paths": {"roots": [str(tmp_path / "*")]},
               "editor": _on(origin=origin, repo=str(tmp_path / "a"))}).editor  # fmt: skip
    assert e.origin == origin and e.rp_id == rp_id


@pytest.mark.parametrize(
    "key, bad",
    [
        ("enabled", "yes"),
        ("allowed_logins", []),
        ("allowed_logins", "owner@github"),
        ("allowed_logins", [""]),
        ("allowed_logins", [1]),
        ("max_running", 0),
        ("max_running", 5),
        ("max_running", 2.5),
        ("max_running", True),
        ("budget_usd", 0),
        ("budget_usd", 10.01),
        ("budget_usd", "1"),
        ("budget_usd", True),
        ("budget_usd", float("nan")),
        ("job_default_usd", 0),
        ("job_default_usd", 0.26),
        ("job_default_usd", -0.01),
        ("max_cells", 0),
        ("max_cells", 1.5),
        ("passkey_dir", ""),
        ("passkey_dir", 3),
        ("enable", True),  # a misspelt key is an error, not a silently disabled editor
    ],
)
def test_bad_editor_values(key, bad):
    with pytest.raises(ConfigError, match=f"editor.{key}"):
        parse({"editor": _on(**{key: bad})})


def test_bad_values_of_a_disabled_editor_are_still_refused():
    with pytest.raises(ConfigError, match="editor.max_running"):
        parse({"editor": {"max_running": 9}})
    parse({"editor": {"enabled": False, "origin": None}})  # but nothing more is required
