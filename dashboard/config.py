"""Dashboard configuration: one TOML file (see dashboard/config.example.toml).

Every key has a default, so an empty file works. The bind address is not configurable: the
server always binds 127.0.0.1 (tailnet access goes through `tailscale serve`, under a name that
`[editor] origin` or `[server] allowed_hosts` gives: `Config.hosts`). The problem editor
(`[editor]`, `EditorConfig`) is off by default; turning it on requires its tailnet origin, the
allowed logins and a repo that is one of the configured roots.
"""

from __future__ import annotations

import glob
import os
import re
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path
from urllib.parse import urlsplit

from .files import Guard, expand_roots

HOST = "127.0.0.1"
DEFAULT_PORT = 8770
DEFAULT_ROOTS = ["~/git/trabec"]
DEFAULT_STATE = "~/git/trabec/build/dashboard/state.json"
# The newest (by mtime) of these is read; worktrees carry copies of main's ledger.
DEFAULT_LEDGER = ["~/git/trabec/docs/ledger.md"]
# Pruned from build/ walks: virtualenvs, pytest temp dirs, and scratch copies of real outputs.
DEFAULT_EXCLUDE_DIRS = [".git", ".venv", "venv*", "site-packages", "node_modules", "__pycache__",
                        "pt", "pytest*", "test_*", "uv_cache", "scratch"]  # fmt: skip
DEFAULT_VERDICT_FILES = ["q1.json", "q2.json", "q3.json", "q4.json"]


@dataclass(frozen=True)
class PhaseRule:
    """Spend lines whose `<root id>/<out_dir>` matches `match` (fnmatch) count to `phase`."""

    match: str
    phase: str


# Problem-editor runs (`build/modal/editor-<job>-<stamp>`) count to their own phase, whatever the
# user's rules say: this rule always comes first.
EDITOR_PHASE_RULE = PhaseRule("*/editor-*", "editor")
# Used when the config (or no config) leaves them out: the caps of the design doc 2026-12-21 and
# the rules of config.example.toml, so a bare `python -m dashboard` shows P0-P2 caps.
DEFAULT_PHASES = {"P0": 3.3, "P1": 5.0, "P2": 3.0, "reserve": 0.75, "editor": 0.50}
DEFAULT_PHASE_RULES = [EDITOR_PHASE_RULE, PhaseRule("p1-*/*", "P1"), PhaseRule("p2-*/*", "P2"),
                       PhaseRule("*", "P0")]  # fmt: skip


# `https://<machine>.<tailnet>.ts.net[:<port>]` exactly: lower case, no path, query, fragment or
# user, and nothing but https on a ts.net host (spec "보안": the editor is reached only through
# `tailscale serve`). A port is allowed (`tailscale serve --https=8443` when 443 serves another
# app) in the browser's own form: 1-65535, no leading zero, never 443, which a browser leaves out
# of Origin. Browsers send Origin in this form, and the POST check compares it, port included, as
# a string; the WebAuthn relying-party id is the host alone (`EditorConfig.rp_id`).
ORIGIN_RE = re.compile(
    r"https://[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*\.ts\.net"
    r"(:(?P<port>[1-9][0-9]{0,4}))?"
)
HTTPS_PORT = 443


def _origin_ok(origin) -> bool:
    if not isinstance(origin, str) or not (m := ORIGIN_RE.fullmatch(origin)):
        return False
    port = m["port"]
    return port is None or 0 < int(port) <= 65535 and int(port) != HTTPS_PORT


def host_ok(host) -> bool:
    """Whether `host` is what a browser sends as Host for an origin `_origin_ok` takes."""
    return isinstance(host, str) and _origin_ok(f"https://{host}")


EDITOR_KEYS = {"enabled", "origin", "allowed_logins", "repo", "max_running", "budget_usd",
               "job_default_usd", "max_cells", "passkey_dir"}  # fmt: skip


@dataclass(frozen=True)
class EditorConfig:
    """The problem editor's settings (`[editor]`); off unless `enabled`."""

    enabled: bool = False
    origin: str | None = None  # the tailnet HTTPS origin every POST's Origin must equal
    allowed_logins: tuple[str, ...] = ()  # Tailscale-User-Login values allowed to POST
    repo: str | None = None  # the checkout drafts and jobs work in; one of paths.roots, resolved
    max_running: int = 2
    budget_usd: float = 0.50
    job_default_usd: float = 0.05
    max_cells: int = 200_000
    passkey_dir: str = "~/.config/trabec-dashboard"

    @property
    def rp_id(self) -> str | None:
        """The WebAuthn relying-party id: the host of `origin`, never its port."""
        return urlsplit(self.origin).hostname if self.origin else None


@dataclass(frozen=True)
class Config:
    path: Path | None = None
    port: int = DEFAULT_PORT
    roots: list[str] = field(default_factory=lambda: list(DEFAULT_ROOTS))
    state: str = DEFAULT_STATE
    ledger: list[str] = field(default_factory=lambda: list(DEFAULT_LEDGER))
    budget_total_usd: float | None = 10.0
    budget_phases: dict[str, float] = field(default_factory=lambda: dict(DEFAULT_PHASES))
    phase_rules: list[PhaseRule] = field(default_factory=lambda: list(DEFAULT_PHASE_RULES))
    media_max_items: int = 500
    exclude_dirs: list[str] = field(default_factory=lambda: list(DEFAULT_EXCLUDE_DIRS))
    verdict_files: list[str] = field(default_factory=lambda: list(DEFAULT_VERDICT_FILES))
    curve_max_points: int = 200
    scan_ttl_seconds: float = 10.0
    live_max_age_seconds: float = 60.0  # a live frame older than this is not listed
    prs_repo: str | None = None
    prs_limit: int = 30
    prs_ttl_seconds: float = 60.0
    web_dir: str | None = None  # default: dashboard/web next to this file
    allowed_hosts: tuple[str, ...] = ()  # more names the page is opened under (`hosts`)
    editor: EditorConfig = field(default_factory=EditorConfig)

    @property
    def hosts(self) -> frozenset[str]:
        """The Host values answered beside the server's own address, ports included: the editor
        origin's, whether or not the editor is on, and `server.allowed_hosts`."""
        origin = self.editor.origin
        return frozenset(self.allowed_hosts) | ({urlsplit(origin).netloc} if origin else set())

    @property
    def state_path(self) -> Path:
        return Path(self.state).expanduser()

    def ledger_paths(self) -> list[Path]:
        """Existing ledger files matching the `ledger` patterns."""
        out: list[Path] = []
        for pattern in self.ledger:
            out += [Path(p) for p in sorted(glob.glob(os.path.expanduser(pattern)))]
        return [p for p in out if p.is_file()]

    @property
    def web_path(self) -> Path:
        return Path(self.web_dir).expanduser() if self.web_dir else Path(__file__).parent / "web"


class ConfigError(ValueError):
    pass


def _num(v, key: str) -> float:
    if isinstance(v, bool) or not isinstance(v, int | float) or v < 0:
        raise ConfigError(f"{key} must be a non-negative number, got {v!r}")
    return float(v)


def _strings(v, key: str) -> list[str]:
    v = [v] if isinstance(v, str) else v
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        raise ConfigError(f"{key} must be a string or a list of strings")
    return v


def _usd(v, key: str, top: float) -> float:
    if isinstance(v, bool) or not isinstance(v, int | float) or not 0 < v <= top:
        raise ConfigError(f"{key} must be a number in (0, {top}], got {v!r}")
    return float(v)  # NaN fails the comparison above


def _int(v, key: str, lo: int, hi: int | None = None) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or v < lo or (hi is not None and v > hi):
        span = f"[{lo}, {hi}]" if hi is not None else f">= {lo}"
        raise ConfigError(f"{key} must be an integer {span}, got {v!r}")
    return v


def _editor(e, roots: list[str]) -> EditorConfig:
    """`[editor]`: value checks always; origin, logins and repo are required only when enabled."""
    if not isinstance(e, dict):
        raise ConfigError("editor must be a table")
    unknown = sorted(set(e) - EDITOR_KEYS)
    if unknown:  # a misspelt `enabled` must not leave the editor silently off
        raise ConfigError(f"editor.{unknown[0]} is not a known key")
    d = EditorConfig()
    enabled = e.get("enabled", d.enabled)
    if not isinstance(enabled, bool):
        raise ConfigError(f"editor.enabled must be true or false, got {enabled!r}")
    origin = e.get("origin", d.origin)
    logins = e.get("allowed_logins", list(d.allowed_logins))
    repo = e.get("repo", d.repo)
    passkey_dir = e.get("passkey_dir", d.passkey_dir)
    if origin is not None and not _origin_ok(origin):
        raise ConfigError(
            "editor.origin must be https://<host>.ts.net or https://<host>.ts.net:<port> exactly"
            f" (no path; port 1-65535, not 443), got {origin!r}"
        )
    if not isinstance(logins, list) or not all(isinstance(x, str) and x for x in logins):
        raise ConfigError("editor.allowed_logins must be a list of non-empty strings")
    if repo is not None and not isinstance(repo, str):
        raise ConfigError(f"editor.repo must be a path, got {repo!r}")
    if not isinstance(passkey_dir, str) or not passkey_dir:
        raise ConfigError(f"editor.passkey_dir must be a non-empty path, got {passkey_dir!r}")
    out = EditorConfig(
        enabled=enabled,
        origin=origin,
        allowed_logins=tuple(logins),
        repo=repo,
        max_running=_int(e.get("max_running", d.max_running), "editor.max_running", 1, 4),
        budget_usd=_usd(e.get("budget_usd", d.budget_usd), "editor.budget_usd", 10.0),
        job_default_usd=_usd(
            e.get("job_default_usd", d.job_default_usd), "editor.job_default_usd", 0.25
        ),
        max_cells=_int(e.get("max_cells", d.max_cells), "editor.max_cells", 1),
        passkey_dir=passkey_dir,
    )
    if enabled:
        if origin is None:
            raise ConfigError("editor.origin is required when the editor is enabled")
        if not logins:
            raise ConfigError("editor.allowed_logins must not be empty when the editor is enabled")
        if repo is None:
            raise ConfigError("editor.repo is required when the editor is enabled")
        r = Path(repo).expanduser()
        if not r.is_dir():
            raise ConfigError(f"editor.repo must be a directory, got {repo!r}")
        if r.resolve() not in {root.path for root in expand_roots(roots)}:
            raise ConfigError(f"editor.repo must be one of the expanded paths.roots, got {repo!r}")
        # stored resolved, so later code never re-expands `~` or follows a different symlink
        out = replace(out, repo=str(r.resolve()))
    return out


def parse(data: dict, path: Path | None = None) -> Config:
    """A Config from parsed TOML; ConfigError on a bad value or a host other than 127.0.0.1."""
    server = data.get("server", {})
    host = server.get("host", HOST)
    if host != HOST:
        raise ConfigError(f"server.host must be {HOST} (got {host!r}); use tailscale serve")
    allowed_hosts = server.get("allowed_hosts", [])
    if not isinstance(allowed_hosts, list) or not all(map(host_ok, allowed_hosts)):
        raise ConfigError(
            "server.allowed_hosts must be a list of <host>.ts.net or <host>.ts.net:<port> exactly"
            f" (no scheme or path; port 1-65535, not 443), got {allowed_hosts!r}"
        )
    paths = data.get("paths", {})
    budget = data.get("budget", {})
    spend = data.get("spend", {})
    media = data.get("media", {})
    runs = data.get("runs", {})
    prs = data.get("prs", {})
    verdicts = data.get("verdicts", {})
    live = data.get("live", {})
    total = budget.get("total_usd", 10.0)
    rules = [EDITOR_PHASE_RULE]
    if "phase_rule" not in spend:
        rules = list(DEFAULT_PHASE_RULES)
    for k, r in enumerate(spend.get("phase_rule", [])):
        if not isinstance(r, dict) or not {"match", "phase"} <= set(r):
            raise ConfigError(f"spend.phase_rule[{k}] needs match and phase")
        rules.append(PhaseRule(str(r["match"]), str(r["phase"])))
    roots = _strings(paths.get("roots", DEFAULT_ROOTS), "paths.roots")
    return Config(
        path=path,
        port=int(server.get("port", DEFAULT_PORT)),
        roots=roots,
        state=str(paths.get("state", DEFAULT_STATE)),
        ledger=_strings(paths.get("ledger", DEFAULT_LEDGER), "paths.ledger"),
        budget_total_usd=None if total is None else _num(total, "budget.total_usd"),
        budget_phases={
            str(k): _num(v, f"budget.phases.{k}")
            for k, v in budget.get("phases", DEFAULT_PHASES).items()
        },
        phase_rules=rules,
        media_max_items=int(media.get("max_items", 500)),
        exclude_dirs=list(media.get("exclude_dirs", DEFAULT_EXCLUDE_DIRS)),
        verdict_files=list(verdicts.get("files", DEFAULT_VERDICT_FILES)),
        curve_max_points=int(runs.get("curve_max_points", 200)),
        scan_ttl_seconds=_num(runs.get("scan_ttl_seconds", 10.0), "runs.scan_ttl_seconds"),
        live_max_age_seconds=_num(live.get("max_age_seconds", 60.0), "live.max_age_seconds"),
        prs_repo=prs.get("repo") or None,
        prs_limit=int(prs.get("limit", 30)),
        prs_ttl_seconds=_num(prs.get("ttl_seconds", 60.0), "prs.ttl_seconds"),
        web_dir=paths.get("web") or None,
        allowed_hosts=tuple(allowed_hosts),
        editor=_editor(data.get("editor", {}), roots),
    )


def load(path: Path | None) -> Config:
    """The config at `path` (read with tomllib), or the defaults when `path` is None."""
    if path is None:
        return Config()
    path = path.expanduser().resolve()
    if Guard(config_path=path).is_secret(path):
        raise ConfigError(f"refused to read {path.name} as the dashboard config (a secret file)")
    with path.open("rb") as f:
        return parse(tomllib.load(f), path)
