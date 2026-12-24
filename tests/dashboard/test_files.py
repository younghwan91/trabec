"""Security: secrets are never read; served files stay inside their root (traversal refused)."""

import os

import pytest

from dashboard.files import Refused, Root, expand_roots, file_url, resolve_served, version


@pytest.mark.parametrize("name", [".modal.toml", ".env", "other.toml"])
def test_secrets_under_home_are_refused(tree, guard, name):
    with pytest.raises(Refused):
        guard.read_text(tree / "home" / name)


def test_env_variants_anywhere_are_refused(tmp_path, guard):
    for name in (".env", ".env.local", "prod.env", "id_ed25519", "server.pem"):
        p = tmp_path / name
        p.write_text("x")
        assert guard.is_secret(p), name


def test_dashboard_config_is_the_one_toml_allowed(tree, guard):
    cfg = tree / "home" / "dashboard.toml"
    cfg.write_text("[server]\n")
    assert guard.read_text(cfg) == "[server]\n"


def test_symlink_to_a_secret_is_refused(tree, guard):
    link = tree / "roots" / "wt-a" / "innocent.json"
    os.symlink(tree / "home" / ".modal.toml", link)
    with pytest.raises(Refused):
        guard.read_text(link)


def test_serves_media_under_root(roots, guard):
    p = resolve_served(roots, "wt-a", "build/video/demo.webm", guard)
    assert p == roots[0].path / "build/video/demo.webm"


@pytest.mark.parametrize(
    "root_id, rel",
    [
        ("wt-a", "../../outside/secret.png"),
        ("wt-a", "build/../../../outside/secret.png"),
        ("wt-a", "/etc/passwd"),
        ("wt-a", "%2e%2e/outside/secret.png"),
        ("wt-a", "build/notes.txt"),  # not a media type
        ("wt-a", "build/modal/spend.jsonl"),
        ("wt-a", "build/missing.png"),
        ("wt-a", "build/video"),
        ("wt-a", ""),
        ("nope", "build/video/demo.webm"),
        ("wt-a", "build/video/demo.webm\x00.png"),
    ],
)
def test_traversal_and_non_media_refused(roots, guard, root_id, rel):
    with pytest.raises(Refused):
        resolve_served(roots, root_id, rel, guard)


def test_symlink_escape_refused(tree, roots, guard):
    os.symlink(tree / "outside" / "secret.png", roots[0].path / "build" / "leak.png")
    with pytest.raises(Refused, match="escapes"):
        resolve_served(roots, "wt-a", "build/leak.png", guard)


def test_sibling_prefix_is_not_inside(tmp_path, guard):
    (tmp_path / "wt").mkdir()
    (tmp_path / "wt-evil").mkdir()
    (tmp_path / "wt-evil" / "x.png").write_text("x")
    roots = [Root("wt", (tmp_path / "wt").resolve())]
    with pytest.raises(Refused):
        resolve_served(roots, "wt", "../wt-evil/x.png", guard)


def test_expand_roots_globs_dedups_and_names(tmp_path):
    for name in ("a", "b"):
        (tmp_path / "ws" / name).mkdir(parents=True)
    (tmp_path / "ws" / "file").write_text("x")
    (tmp_path / "git" / "a").mkdir(parents=True)
    roots = expand_roots(["~/ws/*", "~/ws/a", "~/git/a", "~/missing"], home=tmp_path)
    assert [r.id for r in roots] == ["a", "b", "a-2"]
    assert roots[2].path == (tmp_path / "git" / "a").resolve()


def test_a_version_notices_a_file_replaced_within_the_same_second(tmp_path):
    p = tmp_path / "a.png"
    p.write_bytes(b"old")
    os.utime(p, ns=(10**18, 10**18))
    first = p.stat()
    assert version(p.stat()) == version(first) and len(version(first)) <= 16
    seen = {version(first)}
    new = tmp_path / "b.png"  # same size, same time in ns: another inode
    new.write_bytes(b"new")
    os.utime(new, ns=(10**18, 10**18))
    os.replace(new, p)
    seen.add(version(p.stat()))
    os.utime(p, ns=(10**18 + 1, 10**18 + 1))  # one nanosecond later
    seen.add(version(p.stat()))
    p.write_bytes(b"longer")
    os.utime(p, ns=(10**18, 10**18))
    seen.add(version(p.stat()))
    assert len(seen) == 4


def test_a_file_url_carries_the_version_and_no_url_is_made_of_undecodable_names(tmp_path):
    p = tmp_path / "a.png"
    p.write_bytes(b"x")
    st = p.stat()
    assert file_url("wt a", "build/그림 #1?.png", st) == (
        "/files/wt%20a/build/%EA%B7%B8%EB%A6%BC%20%231%3F.png?v=" + version(st)
    )
    euc = os.fsdecode("그림.png".encode("euc-kr"))
    assert file_url("wt-a", f"build/{euc}", st) is None
    assert file_url(euc, "build/a.png", st) is None
