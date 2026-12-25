"""Passkeys for the editor: the store, enrolment codes, WebAuthn checks and the `passkey` routes.

The owner enrols a Windows Hello passkey once: `python -m dashboard enroll`, at an
interactive terminal, prints a 10-minute single-use code; `/editor/enroll` sends it with the
registration (`POST passkey/enroll/begin`, then `finish`). A second device also needs an
assertion by a passkey already enrolled (`POST passkey/enroll/challenge` gives its request)
whose login is still in `editor.allowed_logins`: a removed login's passkey vouches for nothing.
Every later confirmation is an assertion with user verification (`assertion_options`,
`verify_assertion`, used by the confirmation routes).

Files live in `editor.passkey_dir`, outside the repository: the folder is 0700, each file 0600
and replaced atomically. `passkeys.json` holds public keys only; `enroll.json` holds the sha256
of the code, never the code. Challenges are kept in memory, are single-use and expire after 2
minutes, and are bound to the purpose, the relying-party id and the origin they were made for; a
table full of live ones refuses a new one (429) instead of evicting one.

Agents never call the enrolment routes and never make an enrolment code; the software
authenticator in tests/dashboard/softauthn.py is for tests only.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import tempfile
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route
from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url
from webauthn.helpers.structs import (
    AttestationConveyancePreference,
    AuthenticatorAttachment,
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from ..config import EditorConfig
from .guard import Denied, checked_post

PASSKEYS = "passkeys.json"
ENROLL = "enroll.json"
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no I, O, 0, 1
CODE_LEN = 8
CODE_TTL = timedelta(minutes=10)
CODE_ATTEMPTS = 5
CHALLENGE_TTL = timedelta(minutes=2)
BANNER_DAYS = 7
NAME_MAX = 64
RP_NAME = "trabec dashboard"

_LOCK = threading.RLock()  # every read-modify-write of the two files


class PasskeyError(Exception):
    """A registration or assertion that does not verify, or a store that cannot be used."""


class StoreError(PasskeyError):
    """The store file is unreadable or malformed: never taken for "no passkey yet"."""


def utcnow() -> datetime:
    return datetime.now(UTC)


def _iso(t: datetime) -> str:
    return t.astimezone(UTC).isoformat(timespec="seconds")


def _write_private(path: Path, data) -> None:
    """Write `data` as JSON to `path` atomically: folder 0700, file 0600, no temp file left; the
    file and then its folder are fsynced, so the rename survives a crash."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")  # 0600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1, sort_keys=True)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    folder = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(folder)
    finally:
        os.close(folder)


def _read_json(path: Path):
    """The parsed file, None when it does not exist; StoreError when it cannot be read."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as err:
        raise StoreError(f"{path}: {err}") from err
    try:
        return json.loads(text)
    except ValueError as err:
        raise StoreError(f"{path}: not JSON ({err})") from err


# --- the store ---------------------------------------------------------------------------------

_ENTRY_TYPES = {
    "id": str, "public_key": str, "sign_count": int, "name": str, "login": str, "created_at": str,
}  # fmt: skip
_B64URL = re.compile(r"[A-Za-z0-9_-]+")


def _entry_ok(e) -> bool:
    """The types, and the forms later code relies on: base64url id and key (the decoder would
    drop characters outside the alphabet), an aware ISO time, a name and login, a count >= 0."""
    if not isinstance(e, dict) or any(
        not isinstance(e.get(k), t) or isinstance(e.get(k), bool) for k, t in _ENTRY_TYPES.items()
    ):
        return False
    if not all(_B64URL.fullmatch(e[k]) and len(e[k]) % 4 != 1 for k in ("id", "public_key")):
        return False
    try:
        at = datetime.fromisoformat(e["created_at"])
    except ValueError:
        return False
    return at.tzinfo is not None and bool(e["name"]) and bool(e["login"]) and e["sign_count"] >= 0


class PasskeyStore:
    """`passkeys.json`: `[{id, public_key, sign_count, name, login, created_at}]`, public only."""

    def __init__(self, dir: Path):
        self.dir = Path(dir).expanduser()
        self.path = self.dir / PASSKEYS

    def list(self) -> list[dict]:
        data = _read_json(self.path)
        if data is None:
            return []
        if not isinstance(data, list):
            raise StoreError(f"{self.path}: not a list")
        for e in data:
            if not _entry_ok(e):
                raise StoreError(f"{self.path}: an entry is malformed")
        return data

    def get(self, cred_id: str) -> dict | None:
        return next((e for e in self.list() if e["id"] == cred_id), None)

    def add(self, entry: dict) -> None:
        entry = {k: entry[k] for k in _ENTRY_TYPES}  # nothing but the public fields
        with _LOCK:
            entries = self.list()
            if any(e["id"] == entry["id"] for e in entries):
                raise PasskeyError("this credential is already enrolled")
            _write_private(self.path, entries + [entry])

    def set_sign_count(self, cred_id: str, n: int) -> None:
        with _LOCK:
            entries = self.list()
            for e in entries:
                if e["id"] == cred_id:
                    e["sign_count"] = int(n)
                    _write_private(self.path, entries)
                    return
            raise PasskeyError("no such credential")


def banner(entries: list[dict], now: datetime) -> bool:
    """True when the last enrolment is less than BANNER_DAYS old."""
    if not entries:
        return False
    last = max(datetime.fromisoformat(e["created_at"]) for e in entries)
    return now - last < timedelta(days=BANNER_DAYS)


# --- enrolment codes ---------------------------------------------------------------------------


def _normal(code: str) -> str:
    return code.strip().upper().replace("-", "").replace(" ", "")


def _hash(code: str) -> str:
    return hashlib.sha256(_normal(code).encode("utf-8")).hexdigest()


def make_enroll_code(dir: Path, now: datetime) -> str:
    """A new single-use code `XXXX-XXXX`, valid CODE_TTL; it replaces any earlier one."""
    raw = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LEN))
    with _LOCK:
        _write_private(
            Path(dir).expanduser() / ENROLL,
            {"sha256": _hash(raw), "expires_at": _iso(now + CODE_TTL), "attempts": 0},
        )
    return f"{raw[:4]}-{raw[4:]}"


def check_enroll_code(dir: Path, code, now: datetime, consume: bool) -> bool:
    """Whether `code` is the live code (compared in constant time; dashes and case ignored).

    A wrong code counts an attempt, and the CODE_ATTEMPTS-th voids the code; an expired code is
    removed; a right one is removed when `consume`.
    """
    path = Path(dir).expanduser() / ENROLL
    with _LOCK:
        try:
            data = _read_json(path)
        except StoreError:
            path.unlink(missing_ok=True)  # an unreadable code is no code
            return False
        if data is None:
            return False
        try:
            expires = datetime.fromisoformat(data["expires_at"])
            want, attempts = str(data["sha256"]), int(data["attempts"])
        except (KeyError, TypeError, ValueError):
            path.unlink(missing_ok=True)
            return False
        if now >= expires:
            path.unlink(missing_ok=True)
            return False
        got = _hash(code) if isinstance(code, str) else ""
        if not hmac.compare_digest(got.encode(), want.encode()):
            if attempts + 1 >= CODE_ATTEMPTS:
                path.unlink(missing_ok=True)
            else:
                _write_private(path, {**data, "attempts": attempts + 1})
            return False
        if consume:
            path.unlink(missing_ok=True)
        return True


# --- challenges --------------------------------------------------------------------------------


class ChallengesFull(PasskeyError):
    """The table holds MAX live challenges: a new one is refused (429), none is evicted."""


class Challenges:
    """Pending challenges in memory: single-use, CHALLENGE_TTL, bound to (kind, rp_id, origin).

    At most MAX at once. When the table is full of live challenges a new one is refused
    (ChallengesFull) rather than the oldest evicted, so a flood of requests can delay a person
    by at most CHALLENGE_TTL but never cancel the challenge they are answering."""

    MAX = 64

    def __init__(self):
        self._pending: dict[bytes, tuple[str, str, str, datetime, dict]] = {}
        self._lock = threading.Lock()

    def __len__(self) -> int:
        return len(self._pending)

    def put(self, challenge: bytes, kind: str, rp_id: str, origin: str, now: datetime,
            data: dict | None = None) -> None:  # fmt: skip
        with self._lock:
            for k in [k for k, v in self._pending.items() if v[3] <= now]:
                del self._pending[k]
            if len(self._pending) >= self.MAX:
                raise ChallengesFull(f"{self.MAX} challenges are pending")
            self._pending[bytes(challenge)] = (kind, rp_id, origin, now + CHALLENGE_TTL, data or {})

    def take(self, challenge: bytes, kind: str, rp_id: str, origin: str,
             now: datetime) -> dict | None:  # fmt: skip
        """The challenge's data, removing it whatever the answer; None if it is not valid here."""
        with self._lock:
            got = self._pending.pop(bytes(challenge), None)
        if got is None:
            return None
        k, r, o, expires, data = got
        if (k, r, o) != (kind, rp_id, origin) or now >= expires:
            return None
        return data


def client_challenge(credential) -> bytes:
    """The challenge the browser signed, read from the credential's clientDataJSON."""
    try:
        client = json.loads(base64url_to_bytes(credential["response"]["clientDataJSON"]))
        return base64url_to_bytes(client["challenge"])
    except Exception as err:  # any malformed credential
        raise PasskeyError(f"unreadable clientDataJSON: {err}") from None


# --- WebAuthn ----------------------------------------------------------------------------------

_TIMEOUT_MS = int(CHALLENGE_TTL.total_seconds() * 1000)


def _descriptors(ids: list[str]) -> list[PublicKeyCredentialDescriptor]:
    return [PublicKeyCredentialDescriptor(id=base64url_to_bytes(i)) for i in ids]


def _as_dict(options) -> dict:
    return json.loads(options_to_json(options))


def registration_options(rp_id: str, user_name: str, exclude: list[str]) -> tuple[dict, bytes]:
    """`(publicKey options as JSON, challenge)` for a platform passkey with user verification."""
    options = generate_registration_options(
        rp_id=rp_id,
        rp_name=RP_NAME,
        user_name=user_name,
        user_id=hashlib.sha256(b"trabec-dashboard:" + user_name.encode("utf-8")).digest(),
        challenge=secrets.token_bytes(32),
        timeout=_TIMEOUT_MS,
        attestation=AttestationConveyancePreference.NONE,
        authenticator_selection=AuthenticatorSelectionCriteria(
            authenticator_attachment=AuthenticatorAttachment.PLATFORM,
            resident_key=ResidentKeyRequirement.PREFERRED,
            user_verification=UserVerificationRequirement.REQUIRED,
        ),
        exclude_credentials=_descriptors(exclude),
    )
    return _as_dict(options), options.challenge


def verify_registration(credential: dict, challenge: bytes, rp_id: str, origin: str) -> dict:
    """`{id, public_key, sign_count}` of a registration that verifies; PasskeyError otherwise."""
    try:
        v = verify_registration_response(
            credential=credential,
            expected_challenge=challenge,
            expected_rp_id=rp_id,
            expected_origin=origin,
            require_user_verification=True,
        )
    except Exception as err:  # the library's errors, and malformed input of any shape
        raise PasskeyError(f"registration refused: {err}") from None
    return {
        "id": bytes_to_base64url(v.credential_id),
        "public_key": bytes_to_base64url(v.credential_public_key),
        "sign_count": int(v.sign_count),
    }


def assertion_options(rp_id: str, challenge: bytes, allow: list[str]) -> dict:
    """`publicKey` request options (JSON) for an assertion with user verification."""
    return _as_dict(
        generate_authentication_options(
            rp_id=rp_id,
            challenge=challenge,
            timeout=_TIMEOUT_MS,
            allow_credentials=_descriptors(allow),
            user_verification=UserVerificationRequirement.REQUIRED,
        )
    )


def verify_assertion(credential: dict, challenge: bytes, rp_id: str, origin: str,
                     stored: dict) -> int:  # fmt: skip
    """The new sign count of an assertion by `stored` that verifies; PasskeyError otherwise.

    The count may stay 0 when it was 0 (Windows Hello keeps no counter); otherwise it must grow.
    """
    if (
        not isinstance(credential, dict)
        or credential.get("id") != stored["id"]
        or credential.get("rawId", stored["id"]) != stored["id"]
    ):
        raise PasskeyError("the assertion is not by this credential")
    try:
        v = verify_authentication_response(
            credential=credential,
            expected_challenge=challenge,
            expected_rp_id=rp_id,
            expected_origin=origin,
            credential_public_key=base64url_to_bytes(stored["public_key"]),
            credential_current_sign_count=int(stored["sign_count"]),
            require_user_verification=True,
        )
    except Exception as err:
        raise PasskeyError(f"assertion refused: {err}") from None
    n, old = int(v.new_sign_count), int(stored["sign_count"])
    if not (n == old == 0 or n > old):
        raise PasskeyError("the sign count did not grow")
    return n


def credential_id(credential) -> str | None:
    return credential.get("id") if isinstance(credential, dict) else None


# --- routes ------------------------------------------------------------------------------------


def _error(status: int, message: str, field: str | None = None) -> Response:
    return JSONResponse({"error": message, "field": field}, status_code=status)


def _unknown_key(body: dict, allowed: set[str]) -> Response | None:
    extra = sorted(set(body) - allowed)
    return _error(422, f"모르는 칸입니다: {extra[0]}", extra[0]) if extra else None


STORE_BROKEN = "패스키 저장 파일을 읽을 수 없습니다. 서버 로그를 확인하세요."
BAD_CODE = "등록 코드가 맞지 않거나 만료되었습니다. 터미널에서 새 코드를 만드세요."
NEED_ASSERTION = "등록된 패스키로 먼저 확인해야 새 기기를 등록할 수 있습니다."
NOT_ALLOWED = ("이 패스키를 등록한 로그인이 더 이상 허용되지 않습니다. "
               "허용된 로그인으로 등록한 패스키로 확인하세요.")  # fmt: skip
NONE_ALLOWED = ("등록된 패스키의 로그인 가운데 허용된 것이 없습니다. "
                "설정 [editor] allowed_logins를 확인하세요.")  # fmt: skip
STALE = "등록 요청이 만료되었거나 이미 쓰였습니다. 처음부터 다시 하세요."
TOO_MANY = "확인 요청이 너무 많이 쌓였습니다. 2분 뒤 다시 하세요."
NOT_VERIFIED = (
    "패스키 등록을 확인하지 못했습니다. 이 페이지의 주소가 맞는지 보고 처음부터 다시 하세요."
)


def passkey_routes(cfg: EditorConfig) -> list[Route]:
    """`GET passkey` and `POST passkey/enroll/{challenge,begin,finish}` under /api/editor/."""
    store = PasskeyStore(Path(cfg.passkey_dir))
    pending = Challenges()
    rp_id, origin = cfg.rp_id, cfg.origin

    def status(request: Request) -> Response:
        try:
            entries = store.list()
        except StoreError:
            return _error(500, STORE_BROKEN)
        devices = [{"name": e["name"], "created_at": e["created_at"]} for e in entries]
        return JSONResponse({"devices": devices, "banner": banner(entries, utcnow())})

    async def enroll_challenge(request: Request) -> Response:
        try:
            _, body = await checked_post(request, cfg)
        except Denied as err:
            return err.response()
        if (bad := _unknown_key(body, set())) is not None:
            return bad
        try:
            entries = store.list()
        except StoreError:
            return _error(500, STORE_BROKEN)
        if not entries:
            return _error(409, "등록된 패스키가 없습니다.")
        offered = [e["id"] for e in entries if e["login"] in cfg.allowed_logins]
        if not offered:
            return _error(409, NONE_ALLOWED)
        challenge = secrets.token_bytes(32)
        try:
            pending.put(challenge, "enroll-assert", rp_id, origin, utcnow())
        except ChallengesFull:
            return _error(429, TOO_MANY)
        return JSONResponse({"publicKey": assertion_options(rp_id, challenge, offered)})

    def _second_device_refusal(assertion, now: datetime) -> str | None:
        """Why `assertion` does not vouch for a second device (Korean), or None: it must answer an
        `enroll/challenge` request, by an enrolled passkey whose login is still allowed."""
        try:
            challenge = client_challenge(assertion)
            if pending.take(challenge, "enroll-assert", rp_id, origin, now) is None:
                return NEED_ASSERTION
            stored = store.get(credential_id(assertion))
            if stored is None:
                return NEED_ASSERTION
            if stored["login"] not in cfg.allowed_logins:
                return NOT_ALLOWED
            n = verify_assertion(assertion, challenge, rp_id, origin, stored)
            store.set_sign_count(stored["id"], n)
        except StoreError:
            raise
        except PasskeyError:
            return NEED_ASSERTION
        return None

    async def enroll_begin(request: Request) -> Response:
        try:
            login, body = await checked_post(request, cfg)
        except Denied as err:
            return err.response()
        if (bad := _unknown_key(body, {"code", "name", "assertion"})) is not None:
            return bad
        code, name = body.get("code"), body.get("name")
        if not isinstance(code, str):
            return _error(422, "등록 코드를 적어 주세요.", "code")
        name = name.strip() if isinstance(name, str) else ""
        if not (0 < len(name) <= NAME_MAX and name.isprintable()):
            return _error(422, f"기기 이름은 1~{NAME_MAX}자로 적어 주세요.", "name")
        now = utcnow()
        try:
            entries = store.list()
            # the code first: a wrong one leaves the assertion's challenge unspent
            if not check_enroll_code(store.dir, code, now, consume=False):
                return _error(403, BAD_CODE, "code")
            if entries and (why := _second_device_refusal(body.get("assertion"), now)):
                return _error(403, why, "assertion")
        except StoreError:
            return _error(500, STORE_BROKEN)
        options, challenge = registration_options(rp_id, login, [e["id"] for e in entries])
        data = {"name": name, "login": login, "after_assertion": bool(entries)}
        try:
            pending.put(challenge, "register", rp_id, origin, now, data)
        except ChallengesFull:
            return _error(429, TOO_MANY)
        return JSONResponse({"publicKey": options})

    async def enroll_finish(request: Request) -> Response:
        try:
            login, body = await checked_post(request, cfg)
        except Denied as err:
            return err.response()
        if (bad := _unknown_key(body, {"code", "credential"})) is not None:
            return bad
        code, cred = body.get("code"), body.get("credential")
        if not isinstance(code, str):
            return _error(422, "등록 코드를 적어 주세요.", "code")
        if not isinstance(cred, dict):
            return _error(422, "등록 응답이 없습니다.", "credential")
        now = utcnow()
        try:
            challenge = client_challenge(cred)
        except PasskeyError:
            return _error(403, STALE)
        got = pending.take(challenge, "register", rp_id, origin, now)  # spent from here on
        if got is None or got["login"] != login:
            return _error(403, STALE)
        try:
            if not check_enroll_code(store.dir, code, now, consume=False):
                return _error(403, BAD_CODE, "code")
            if store.list() and not got["after_assertion"]:
                return _error(403, NEED_ASSERTION, "assertion")  # someone enrolled since this began
            try:
                entry = verify_registration(cred, challenge, rp_id, origin)
            except PasskeyError:
                return _error(403, NOT_VERIFIED)
            if not check_enroll_code(store.dir, code, now, consume=True):
                return _error(403, BAD_CODE, "code")
            entry |= {"name": got["name"], "login": login, "created_at": _iso(now)}
            store.add(entry)
        except StoreError:
            return _error(500, STORE_BROKEN)
        except PasskeyError:
            return _error(409, "이 패스키는 이미 등록되어 있습니다.")
        return JSONResponse(
            {"device": {"name": entry["name"], "created_at": entry["created_at"]}},
            status_code=201,
        )

    return [
        Route("/api/editor/passkey", status, methods=["GET"]),
        Route("/api/editor/passkey/enroll/challenge", enroll_challenge, methods=["POST"]),
        Route("/api/editor/passkey/enroll/begin", enroll_begin, methods=["POST"]),
        Route("/api/editor/passkey/enroll/finish", enroll_finish, methods=["POST"]),
    ]


__all__ = [
    "Challenges", "ChallengesFull", "PasskeyError", "PasskeyStore", "StoreError",
    "assertion_options", "banner", "check_enroll_code", "client_challenge", "make_enroll_code",
    "passkey_routes",
    "registration_options", "verify_assertion", "verify_registration",
]  # fmt: skip
