"""Passkeys for the editor (needs the `dashboard` extra): the store, enrolment codes, WebAuthn
checks and the `passkey` routes, against the software authenticator in softauthn.py."""

import json
import os
import pty
import re
import stat
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from subprocess import DEVNULL

import pytest

pytest.importorskip("webauthn")
pytest.importorskip("starlette")

from starlette.testclient import TestClient  # noqa: E402

from dashboard.app import build  # noqa: E402
from dashboard.config import parse  # noqa: E402
from dashboard.editor import passkey as pk  # noqa: E402
from dashboard.editor.passkey import (  # noqa: E402
    Challenges,
    PasskeyError,
    PasskeyStore,
    assertion_options,
    banner,
    check_enroll_code,
    make_enroll_code,
    registration_options,
    verify_assertion,
    verify_registration,
)
from dashboard.prs import PrCache  # noqa: E402
from dashboard.service import Service  # noqa: E402

from .client import client_of  # noqa: E402
from .softauthn import SoftAuthenticator  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
ORIGIN = "https://trabec.tail1234.ts.net"
RP_ID = "trabec.tail1234.ts.net"
LOGIN = "owner@github"
GOOD = {
    "content-type": "application/json",
    "origin": ORIGIN,
    "sec-fetch-site": "same-origin",
    "tailscale-user-login": LOGIN,
}
T = datetime(2026, 12, 22, 12, 0, 0, tzinfo=UTC)


@pytest.fixture
def keys(tmp_path) -> Path:
    return tmp_path / "keys"


@pytest.fixture
def client(tree, keys) -> TestClient:
    data = {
        "paths": {"roots": [str(tree / "roots" / "*")], "state": str(tree / "none.json")},
        "editor": {
            "enabled": True,
            "origin": ORIGIN,
            "allowed_logins": [LOGIN],
            "repo": str(tree / "roots" / "wt-a"),
            "passkey_dir": str(keys),
        },
    }
    return client_of(build(Service(parse(data), prs=PrCache(None, runner=lambda a: "[]"))))


@pytest.fixture
def soft() -> SoftAuthenticator:
    return SoftAuthenticator(RP_ID, ORIGIN)


@pytest.fixture
def soft2() -> SoftAuthenticator:
    return SoftAuthenticator(RP_ID, ORIGIN)


def _post(client, url, body):
    return client.post(f"/api/editor/{url}", content=json.dumps(body), headers=GOOD)


def _enrol(client, keys, soft, name="Windows PC", assertion=None):
    code = make_enroll_code(keys, datetime.now(UTC))
    body = {"code": code, "name": name}
    if assertion is not None:
        body["assertion"] = assertion
    r = _post(client, "passkey/enroll/begin", body)
    assert r.status_code == 200, r.text
    cred = soft.register(r.json()["publicKey"])
    return _post(client, "passkey/enroll/finish", {"code": code, "credential": cred}), code, cred


def _assertion_for_enrolment(client, soft):
    r = _post(client, "passkey/enroll/challenge", {})
    assert r.status_code == 200, r.text
    return soft.assert_(r.json()["publicKey"])


# --- enrolment codes ---------------------------------------------------------------------------


def test_enroll_code_is_single_use_and_expires(tmp_path):
    code = make_enroll_code(tmp_path, T)
    assert re.fullmatch(r"[A-HJ-NP-Z2-9]{4}-[A-HJ-NP-Z2-9]{4}", code)
    assert code not in (tmp_path / "enroll.json").read_text()  # only the hash is kept
    assert check_enroll_code(tmp_path, code, T, consume=False)
    assert check_enroll_code(tmp_path, code.lower().replace("-", ""), T, consume=False)
    assert check_enroll_code(tmp_path, code, T + timedelta(minutes=9), consume=True)
    assert not check_enroll_code(tmp_path, code, T, consume=False)  # consumed
    assert not (tmp_path / "enroll.json").exists()

    code = make_enroll_code(tmp_path, T)
    assert not check_enroll_code(tmp_path, code, T + timedelta(minutes=10, seconds=1), False)
    assert not check_enroll_code(tmp_path, code, T, consume=False)  # an expired code is gone


def test_five_wrong_codes_void_it(tmp_path):
    code = make_enroll_code(tmp_path, T)
    for i in range(4):
        assert not check_enroll_code(tmp_path, "AAAA-AAAA", T, consume=False)
        assert json.loads((tmp_path / "enroll.json").read_text())["attempts"] == i + 1
    assert check_enroll_code(tmp_path, code, T, consume=False)  # four wrong ones leave it
    assert not check_enroll_code(tmp_path, 12345678, T, consume=False)  # not a string: wrong
    assert not (tmp_path / "enroll.json").exists()
    assert not check_enroll_code(tmp_path, code, T, consume=False)


def test_a_new_code_replaces_the_old(tmp_path):
    old = make_enroll_code(tmp_path, T)
    new = make_enroll_code(tmp_path, T)
    assert old != new and not check_enroll_code(tmp_path, old, T, consume=False)
    assert check_enroll_code(tmp_path, new, T, consume=False)


# --- the enroll command ------------------------------------------------------------------------


def _config(tmp_path) -> Path:
    cfg = tmp_path / "dashboard.toml"
    cfg.write_text(
        f'[paths]\nstate = "{tmp_path}/state.json"\n[editor]\npasskey_dir = "{tmp_path}"\n'
    )
    return cfg


def test_enroll_cli_needs_a_terminal(tmp_path):
    r = subprocess.run(
        [sys.executable, "-m", "dashboard", "enroll", "--config", str(_config(tmp_path))],
        capture_output=True,
        stdin=DEVNULL,
        cwd=REPO,
    )
    assert r.returncode == 2 and not (tmp_path / "enroll.json").exists()
    assert r.stdout == b"" and "터미널" in r.stderr.decode()


def test_enroll_cli_prints_a_code_at_a_terminal(tmp_path):
    main, sub = pty.openpty()
    try:
        r = subprocess.run(
            [sys.executable, "-m", "dashboard", "enroll", "--config", str(_config(tmp_path))],
            stdin=sub,
            stdout=sub,
            stderr=subprocess.PIPE,
            cwd=REPO,
            timeout=60,
        )
        os.close(sub)
        out = b""
        while True:
            try:
                chunk = os.read(main, 4096)
            except OSError:  # EIO once the terminal has nothing more
                break
            if not chunk:
                break
            out += chunk
    finally:
        os.close(main)
    assert r.returncode == 0, r.stderr
    code = re.search(r"\b[A-HJ-NP-Z2-9]{4}-[A-HJ-NP-Z2-9]{4}\b", out.decode()).group(0)
    assert check_enroll_code(tmp_path, code, datetime.now(UTC), consume=False)


# --- the store ---------------------------------------------------------------------------------


def _entry(cred_id="AAAA", days_ago=0.0):
    return {
        "id": cred_id,
        "public_key": "pQECAyYgASFYIA",
        "sign_count": 0,
        "name": "PC",
        "login": LOGIN,
        "created_at": (T - timedelta(days=days_ago)).isoformat(timespec="seconds"),
    }


def test_store_files_are_private(tmp_path):
    d = tmp_path / "keys"
    store = PasskeyStore(d)
    assert store.list() == [] and store.get("AAAA") is None
    store.add(_entry())
    make_enroll_code(d, T)
    assert stat.S_IMODE(d.stat().st_mode) == 0o700
    for name in ("passkeys.json", "enroll.json"):
        assert stat.S_IMODE((d / name).stat().st_mode) == 0o600
    assert sorted(p.name for p in d.iterdir()) == ["enroll.json", "passkeys.json"]  # no temp
    store.set_sign_count("AAAA", 3)
    assert store.get("AAAA")["sign_count"] == 3
    with pytest.raises(PasskeyError):
        store.add(_entry())  # the same credential twice


def test_a_corrupt_store_is_an_error_not_empty(tmp_path, client, keys):
    keys.mkdir()
    (keys / "passkeys.json").write_text("{not json")
    with pytest.raises(PasskeyError):
        PasskeyStore(keys).list()
    code = make_enroll_code(keys, T)
    # an unreadable store must never pass for "no passkey yet" (that would skip the assertion)
    r = _post(client, "passkey/enroll/begin", {"code": code, "name": "PC"})
    assert r.status_code == 500
    assert client.get("/api/editor/passkey").status_code == 500


def test_banner_shows_for_seven_days_after_the_last_enrolment():
    assert not banner([], T)
    assert banner([_entry(days_ago=30), _entry(days_ago=6.9)], T)
    assert not banner([_entry(days_ago=7.1)], T)


# --- WebAuthn checks ---------------------------------------------------------------------------


def _registered(soft) -> dict:
    options, challenge = registration_options(RP_ID, LOGIN, exclude=[])
    return verify_registration(soft.register(options), challenge, RP_ID, ORIGIN)


def test_registration_options_ask_for_a_platform_key_with_user_verification():
    options, challenge = registration_options(RP_ID, LOGIN, exclude=["AAAA"])
    sel = options["authenticatorSelection"]
    assert sel["userVerification"] == "required"
    assert sel["authenticatorAttachment"] == "platform"
    assert sel["residentKey"] == "preferred"
    assert options["attestation"] == "none" and options["timeout"] == 120_000
    assert options["rp"]["id"] == RP_ID and options["excludeCredentials"][0]["id"] == "AAAA"
    assert len(challenge) >= 32
    a = assertion_options(RP_ID, b"x" * 32, allow=["AAAA"])
    assert a["userVerification"] == "required" and a["timeout"] == 120_000
    assert a["rpId"] == RP_ID and a["allowCredentials"][0]["id"] == "AAAA"


def test_assertion_without_uv_or_tampered_is_refused(soft):
    stored = _registered(soft)
    assert set(stored) >= {"id", "public_key", "sign_count"}
    challenge = os.urandom(32)
    options = assertion_options(RP_ID, challenge, allow=[stored["id"]])
    assert verify_assertion(soft.assert_(options), challenge, RP_ID, ORIGIN, stored) == 0
    for bad in (soft.assert_(options, uv=False), soft.assert_(options, tamper=True)):
        with pytest.raises(PasskeyError):
            verify_assertion(bad, challenge, RP_ID, ORIGIN, stored)
    with pytest.raises(PasskeyError):  # another challenge
        verify_assertion(soft.assert_(options), os.urandom(32), RP_ID, ORIGIN, stored)
    with pytest.raises(PasskeyError):  # another relying party
        verify_assertion(soft.assert_(options), challenge, "evil.ts.net", ORIGIN, stored)
    with pytest.raises(PasskeyError):  # another origin
        bad = _from_origin(soft, options, "https://evil.example")
        verify_assertion(bad, challenge, RP_ID, ORIGIN, stored)
    with pytest.raises(PasskeyError):  # a credential the stored entry is not
        other = SoftAuthenticator(RP_ID, ORIGIN)
        _registered(other)
        verify_assertion(other.assert_({"challenge": options["challenge"]}), challenge, RP_ID,
                         ORIGIN, stored)  # fmt: skip
    with pytest.raises(PasskeyError):  # garbage
        verify_assertion({"id": stored["id"]}, challenge, RP_ID, ORIGIN, stored)


def _from_origin(soft, options, origin):
    saved, soft.origin = soft.origin, origin
    try:
        return soft.assert_(options)
    finally:
        soft.origin = saved


def test_registration_without_uv_is_refused():
    soft = SoftAuthenticator(RP_ID, ORIGIN, uv=False)
    with pytest.raises(PasskeyError):
        _registered(soft)


def test_sign_count_may_stay_zero_or_only_grow():
    soft = SoftAuthenticator(RP_ID, ORIGIN, counting=True)
    stored = _registered(soft)
    challenge = os.urandom(32)
    options = assertion_options(RP_ID, challenge, allow=[stored["id"]])
    n = verify_assertion(soft.assert_(options), challenge, RP_ID, ORIGIN, stored)
    assert n == 1
    stored["sign_count"] = n
    soft.sign_count = 0  # a cloned key replaying an old count
    with pytest.raises(PasskeyError):
        verify_assertion(soft.assert_(options), challenge, RP_ID, ORIGIN, stored)


def test_challenges_are_single_use_bound_and_expire():
    c = Challenges()
    c.put(b"a" * 32, "register", RP_ID, ORIGIN, T, {"x": 1})
    assert c.take(b"a" * 32, "register", RP_ID, ORIGIN, T) == {"x": 1}
    assert c.take(b"a" * 32, "register", RP_ID, ORIGIN, T) is None  # used once
    c.put(b"b" * 32, "register", RP_ID, ORIGIN, T)
    assert c.take(b"b" * 32, "enroll-assert", RP_ID, ORIGIN, T) is None  # another purpose
    assert c.take(b"b" * 32, "register", RP_ID, ORIGIN, T) is None  # ...and it was spent
    c.put(b"c" * 32, "register", RP_ID, ORIGIN, T)
    assert c.take(b"c" * 32, "register", "evil.ts.net", ORIGIN, T) is None
    c.put(b"d" * 32, "register", RP_ID, ORIGIN, T)
    assert c.take(b"d" * 32, "register", RP_ID, "https://evil.example", T) is None
    c.put(b"e" * 32, "register", RP_ID, ORIGIN, T)
    assert c.take(b"e" * 32, "register", RP_ID, ORIGIN, T + timedelta(seconds=121)) is None


def test_a_full_challenge_table_refuses_new_ones_and_keeps_the_live():
    c = Challenges()
    c.put(b"live" * 8, "register", RP_ID, ORIGIN, T, {"mine": True})
    for i in range(Challenges.MAX - 1):
        c.put(i.to_bytes(32, "big"), "register", RP_ID, ORIGIN, T)
    with pytest.raises(pk.ChallengesFull):  # a flood never evicts a live challenge
        c.put(b"x" * 32, "register", RP_ID, ORIGIN, T)
    assert len(c) == Challenges.MAX
    assert c.take(b"live" * 8, "register", RP_ID, ORIGIN, T) == {"mine": True}
    later = T + timedelta(minutes=2)  # expired ones make room
    c.put(b"y" * 32, "register", RP_ID, ORIGIN, later)
    assert len(c) == 1


# --- routes ------------------------------------------------------------------------------------


def test_register_then_assert(client, keys, soft):
    assert client.get("/api/editor/passkey").json() == {"devices": [], "banner": False}
    r, code, cred = _enrol(client, keys, soft)
    assert r.status_code == 201, r.text
    got = client.get("/api/editor/passkey").json()
    assert [d["name"] for d in got["devices"]] == ["Windows PC"] and got["banner"] is True
    assert set(got["devices"][0]) == {"name", "created_at"}
    stored = PasskeyStore(keys).get(cred["id"])
    assert stored["login"] == LOGIN and stored["sign_count"] == 0
    challenge = os.urandom(32)
    options = assertion_options(RP_ID, challenge, allow=[stored["id"]])
    assert verify_assertion(soft.assert_(options), challenge, RP_ID, ORIGIN, stored) == 0
    # the code was consumed, and the registration challenge with it
    again = _post(client, "passkey/enroll/finish", {"code": code, "credential": cred})
    assert again.status_code == 403
    assert not (keys / "enroll.json").exists()


def test_second_device_needs_the_first(client, keys, soft, soft2):
    assert _enrol(client, keys, soft)[0].status_code == 201
    code = make_enroll_code(keys, datetime.now(UTC))
    r = _post(client, "passkey/enroll/begin", {"code": code, "name": "Laptop"})
    assert r.status_code == 403
    # an assertion by a key that is not enrolled, or one without user verification, is refused
    for kw in ({"uv": False}, {"tamper": True}):  # each on a fresh challenge
        options = _post(client, "passkey/enroll/challenge", {}).json()["publicKey"]
        body = {"code": code, "name": "Laptop", "assertion": soft.assert_(options, **kw)}
        assert _post(client, "passkey/enroll/begin", body).status_code == 403
    soft2.register(registration_options(RP_ID, LOGIN, exclude=[])[0])  # a key nobody enrolled
    options = _post(client, "passkey/enroll/challenge", {}).json()["publicKey"]
    options = {**options, "allowCredentials": []}
    body = {"code": code, "name": "Laptop", "assertion": soft2.assert_(options)}
    assert _post(client, "passkey/enroll/begin", body).status_code == 403
    a = _assertion_for_enrolment(client, soft)
    r = _post(client, "passkey/enroll/begin", {"code": code, "name": "Laptop", "assertion": a})
    assert r.status_code == 200, r.text
    # the same assertion does not open a second registration
    replay = _post(client, "passkey/enroll/begin", {"code": code, "name": "X", "assertion": a})
    assert replay.status_code == 403
    cred = soft2.register(r.json()["publicKey"])
    fin = _post(client, "passkey/enroll/finish", {"code": code, "credential": cred})
    assert fin.status_code == 201, fin.text
    names = [d["name"] for d in client.get("/api/editor/passkey").json()["devices"]]
    assert names == ["Windows PC", "Laptop"]


def _set_logins(keys, *logins):
    path = keys / "passkeys.json"
    entries = json.loads(path.read_text())
    for e, login in zip(entries, logins, strict=True):
        e["login"] = login
    path.write_text(json.dumps(entries))


def test_a_passkey_of_a_removed_login_vouches_for_no_second_device(client, keys, soft):
    """Its login left allowed_logins after the request was made: refused with its own reason, no
    registration opened, and the assertion not even counted."""
    assert _enrol(client, keys, soft)[0].status_code == 201
    a = _assertion_for_enrolment(client, soft)
    _set_logins(keys, "former@github")
    code = make_enroll_code(keys, datetime.now(UTC))
    r = _post(client, "passkey/enroll/begin", {"code": code, "name": "Laptop", "assertion": a})
    assert r.status_code == 403 and r.json()["field"] == "assertion", r.text
    assert "더 이상 허용되지 않습니다" in r.json()["error"]
    _set_logins(keys, LOGIN)  # allowed again: the refused assertion was spent all the same
    r = _post(client, "passkey/enroll/begin", {"code": code, "name": "Laptop", "assertion": a})
    assert r.status_code == 403
    a = _assertion_for_enrolment(client, soft)
    r = _post(client, "passkey/enroll/begin", {"code": code, "name": "Laptop", "assertion": a})
    assert r.status_code == 200, r.text


def test_the_enrolment_challenge_offers_only_allowed_logins_passkeys(client, keys, soft, soft2):
    assert _enrol(client, keys, soft)[0].status_code == 201
    a = _assertion_for_enrolment(client, soft)
    assert _enrol(client, keys, soft2, "Laptop", a)[0].status_code == 201
    first, second = (e["id"] for e in PasskeyStore(keys).list())
    _set_logins(keys, "former@github", LOGIN)
    r = _post(client, "passkey/enroll/challenge", {})
    assert [c["id"] for c in r.json()["publicKey"]["allowCredentials"]] == [second]
    _set_logins(keys, "former@github", "former@github")  # none left: the reason, no challenge
    r = _post(client, "passkey/enroll/challenge", {})
    assert r.status_code == 409 and "allowed_logins" in r.json()["error"], r.text


def test_enrolment_refuses_a_wrong_code_origin_or_rp(client, keys, soft):
    assert _post(client, "passkey/enroll/begin", {"code": "AAAA-AAAA", "name": "PC"}).status_code \
        == 403  # fmt: skip
    code = make_enroll_code(keys, datetime.now(UTC))
    r = _post(client, "passkey/enroll/begin", {"code": code, "name": "PC"})
    options = r.json()["publicKey"]
    wrong = SoftAuthenticator(RP_ID, "https://evil.example").register(options)
    assert _post(client, "passkey/enroll/finish", {"code": code, "credential": wrong}).status_code \
        == 403  # fmt: skip
    r = _post(client, "passkey/enroll/begin", {"code": code, "name": "PC"})
    wrong = SoftAuthenticator("evil.ts.net", ORIGIN).register(r.json()["publicKey"])
    assert _post(client, "passkey/enroll/finish", {"code": code, "credential": wrong}).status_code \
        == 403  # fmt: skip
    assert PasskeyStore(keys).list() == []
    # a finish with the right registration but a wrong code is refused and stores nothing
    r = _post(client, "passkey/enroll/begin", {"code": code, "name": "PC"})
    cred = soft.register(r.json()["publicKey"])
    body = {"code": "AAAA-AAAA", "credential": cred}
    assert _post(client, "passkey/enroll/finish", body).status_code == 403
    assert PasskeyStore(keys).list() == []


def test_enrolment_bodies_are_checked(client, keys):
    code = make_enroll_code(keys, datetime.now(UTC))
    for body, field in [
        ({"code": code, "name": "PC", "extra": 1}, "extra"),
        ({"code": 5, "name": "PC"}, "code"),
        ({"code": code, "name": "  "}, "name"),
        ({"code": code, "name": "x" * 65}, "name"),
        ({"code": code}, "name"),
    ]:
        r = _post(client, "passkey/enroll/begin", body)
        assert r.status_code == 422 and r.json()["field"] == field, (body, r.text)
    r = _post(client, "passkey/enroll/finish", {"code": code, "credential": "x"})
    assert r.status_code == 422 and r.json()["field"] == "credential"
    assert _post(client, "passkey/enroll/challenge", {"x": 1}).status_code == 422
    assert _post(client, "passkey/enroll/challenge", {}).status_code == 409  # nothing enrolled
    # the guard still comes first
    bad = client.post("/api/editor/passkey/enroll/begin", json={}, headers={**GOOD, "origin": "x"})
    assert bad.status_code == 403


def test_a_flood_of_enrolment_challenges_is_429_not_an_eviction(client, keys, soft):
    assert _enrol(client, keys, soft)[0].status_code == 201
    live = _post(client, "passkey/enroll/challenge", {}).json()["publicKey"]
    for _ in range(Challenges.MAX - 1):
        assert _post(client, "passkey/enroll/challenge", {}).status_code == 200
    r = _post(client, "passkey/enroll/challenge", {})
    assert r.status_code == 429 and "2분" in r.json()["error"]
    code = make_enroll_code(keys, datetime.now(UTC))  # the first challenge still answers
    body = {"code": code, "name": "Laptop", "assertion": soft.assert_(live)}
    assert _post(client, "passkey/enroll/begin", body).status_code == 200  # its slot is reused


def test_a_registration_challenge_expires(client, keys, soft, monkeypatch):
    code = make_enroll_code(keys, datetime.now(UTC))
    r = _post(client, "passkey/enroll/begin", {"code": code, "name": "PC"})
    cred = soft.register(r.json()["publicKey"])
    later = datetime.now(UTC) + timedelta(minutes=2, seconds=5)
    monkeypatch.setattr(pk, "utcnow", lambda: later)
    make_enroll_code(keys, later)  # a fresh code, so only the challenge is stale
    code = make_enroll_code(keys, later)
    assert _post(client, "passkey/enroll/finish", {"code": code, "credential": cred}).status_code \
        == 403  # fmt: skip


def test_the_dashboard_never_imports_the_engine():
    code = (
        "import sys, dashboard.__main__, dashboard.app, dashboard.editor.passkey, "
        "dashboard.editor.routes\n"
        "bad = [m for m in ('trabec', 'torch', 'numpy', 'scipy') if m in sys.modules]\n"
        "assert not bad, bad\n"
    )
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, cwd=REPO)
    assert r.returncode == 0, r.stderr.decode()


def test_a_first_enrolment_begun_before_another_finished_is_refused(client, keys, soft, soft2):
    code = make_enroll_code(keys, datetime.now(UTC))
    a = _post(client, "passkey/enroll/begin", {"code": code, "name": "A"}).json()["publicKey"]
    b = _post(client, "passkey/enroll/begin", {"code": code, "name": "B"}).json()["publicKey"]
    fin = _post(client, "passkey/enroll/finish", {"code": code, "credential": soft.register(a)})
    assert fin.status_code == 201
    code = make_enroll_code(keys, datetime.now(UTC))  # even with a fresh code
    late = _post(client, "passkey/enroll/finish", {"code": code, "credential": soft2.register(b)})
    assert late.status_code == 403
    assert len(PasskeyStore(keys).list()) == 1


def test_an_existing_open_folder_is_made_private(tmp_path):
    d = tmp_path / "keys"
    d.mkdir(mode=0o755)
    os.chmod(d, 0o755)
    make_enroll_code(d, T)
    assert stat.S_IMODE(d.stat().st_mode) == 0o700


@pytest.mark.parametrize(
    "bad",
    [
        {"created_at": "yesterday"},  # not ISO: banner() would raise ValueError
        {"created_at": "2026-12-22T12:00:00"},  # naive: comparing it would raise TypeError
        {"id": "a"},  # cannot be base64url (one more than a multiple of 4)
        {"id": "AA AA"},  # outside the alphabet (the decoder would silently drop the space)
        {"id": ""},
        {"public_key": "!!"},
        {"name": ""},
    ],
)
def test_hand_corrupted_store_values_answer_the_korean_store_error(client, keys, bad):
    """A store edited by hand into values of the right type but not the right form is the same
    StoreError as unreadable JSON: every route answers 500 with the Korean STORE_BROKEN, never
    Starlette's plain "Internal Server Error", and never "no passkey yet"."""
    keys.mkdir()
    (keys / "passkeys.json").write_text(json.dumps([{**_entry(), **bad}]))
    with pytest.raises(pk.StoreError):
        PasskeyStore(keys).list()
    code = make_enroll_code(keys, T)
    for r in (client.get("/api/editor/passkey"),
              _post(client, "passkey/enroll/challenge", {}),
              _post(client, "passkey/enroll/begin", {"code": code, "name": "PC"})):  # fmt: skip
        assert r.status_code == 500 and r.json() == {"error": pk.STORE_BROKEN, "field": None}


def test_a_refused_code_or_missing_assertion_names_its_field(client, keys, soft):
    """The page keeps a confirmation it got only while the server has not spent it: a wrong code
    is refused (field `code`) before the assertion is looked at; a missing or spent one is
    field `assertion`."""
    r = _post(client, "passkey/enroll/begin", {"code": "AAAA-AAAA", "name": "PC"})
    assert r.status_code == 403 and r.json() == {"error": pk.BAD_CODE, "field": "code"}
    assert _enrol(client, keys, soft)[0].status_code == 201
    a = _assertion_for_enrolment(client, soft)
    body = {"code": "AAAA-AAAA", "name": "Laptop", "assertion": a}
    assert _post(client, "passkey/enroll/begin", body).json()["field"] == "code"
    code = make_enroll_code(keys, datetime.now(UTC))
    r = _post(client, "passkey/enroll/begin", {"code": code, "name": "Laptop"})
    assert r.status_code == 403 and r.json() == {"error": pk.NEED_ASSERTION, "field": "assertion"}
    # the wrong code above left the confirmation unspent: it still opens the registration
    r = _post(client, "passkey/enroll/begin", {"code": code, "name": "Laptop", "assertion": a})
    assert r.status_code == 200, r.text


def test_every_write_syncs_the_folder_too(tmp_path, monkeypatch):
    """The rename is durable: after os.replace the folder itself is fsynced (a crash right after
    an enrolment cannot lose the new passkeys.json)."""
    synced = []
    real = os.fsync

    def fsync(fd):
        synced.append(stat.S_ISDIR(os.fstat(fd).st_mode))
        real(fd)

    monkeypatch.setattr(pk.os, "fsync", fsync)
    PasskeyStore(tmp_path / "keys").add(_entry())
    assert synced == [False, True]  # the file, then its folder


PORTED_RP = "host.tail1234.ts.net"
PORTED = f"https://{PORTED_RP}:8443"  # `tailscale serve --https=8443`; 443 serves another app
SAME_HOST_ELSEWHERE = [f"https://{PORTED_RP}", f"https://{PORTED_RP}:443",
                       f"https://{PORTED_RP}:8444"]  # fmt: skip


@pytest.mark.parametrize("signed_at", SAME_HOST_ELSEWHERE)
def test_a_passkey_signed_for_another_port_of_the_host_is_refused(signed_at):
    """Under `origin = https://<host>:8443` the rp id is the bare host, which another app on the
    same host (another port) shares: only the whole origin in clientDataJSON tells them apart.
    A registration or an assertion made there is refused; the same made at :8443 passes."""
    options, challenge = registration_options(PORTED_RP, LOGIN, exclude=[])
    elsewhere = SoftAuthenticator(PORTED_RP, signed_at)
    with pytest.raises(PasskeyError):
        verify_registration(elsewhere.register(options), challenge, PORTED_RP, PORTED)
    soft = SoftAuthenticator(PORTED_RP, PORTED)
    entry = verify_registration(soft.register(options), challenge, PORTED_RP, PORTED)
    stored = {**entry, "name": "PC", "login": LOGIN, "created_at": T.isoformat()}
    challenge = os.urandom(32)
    options = assertion_options(PORTED_RP, challenge, allow=[stored["id"]])
    with pytest.raises(PasskeyError):
        verify_assertion(_from_origin(soft, options, signed_at), challenge, PORTED_RP, PORTED,
                         stored)  # fmt: skip
    assert verify_assertion(soft.assert_(options), challenge, PORTED_RP, PORTED, stored) == 0


def test_the_routes_under_a_port_refuse_a_passkey_made_for_another(tree, keys):
    """The same through the enrolment routes of a dashboard configured at :8443: a registration
    whose clientData names the bare host is 403 and enrols nothing; one made at :8443 enrols."""
    data = {
        "paths": {"roots": [str(tree / "roots" / "*")], "state": str(tree / "none.json")},
        "editor": {"enabled": True, "origin": PORTED, "allowed_logins": [LOGIN],
                   "repo": str(tree / "roots" / "wt-a"), "passkey_dir": str(keys)},
    }  # fmt: skip
    c = client_of(build(Service(parse(data), prs=PrCache(None, runner=lambda a: "[]"))))
    headers = {**GOOD, "origin": PORTED}

    def post(url, body):
        return c.post(f"/api/editor/{url}", content=json.dumps(body), headers=headers)

    code = make_enroll_code(keys, datetime.now(UTC))
    for signed_at, status in [(SAME_HOST_ELSEWHERE[0], 403), (PORTED, 201)]:
        r = post("passkey/enroll/begin", {"code": code, "name": "PC"})
        assert r.status_code == 200, r.text
        assert r.json()["publicKey"]["rp"]["id"] == PORTED_RP  # the host alone
        cred = SoftAuthenticator(PORTED_RP, signed_at).register(r.json()["publicKey"])
        fin = post("passkey/enroll/finish", {"code": code, "credential": cred})
        assert fin.status_code == status, (signed_at, fin.text)
        assert len(PasskeyStore(keys).list()) == (status == 201)
