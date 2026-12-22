"""A software WebAuthn authenticator, for tests only (never for a real enrolment).

It plays a platform authenticator like Windows Hello: an EC P-256 key per credential, `none`
attestation, and a sign count that stays 0 unless `counting` is on. `register` takes the
`publicKey` options the server sends (their JSON form) and answers what a browser would return
from `navigator.credentials.create`; `assert_` does the same for `navigator.credentials.get`.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os

import cbor2
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

UP, UV, AT = 0x01, 0x04, 0x40


def b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def unb64url(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class SoftAuthenticator:
    def __init__(self, rp_id: str, origin: str, uv: bool = True, counting: bool = False):
        self.rp_id = rp_id
        self.origin = origin
        self.uv = uv
        self.counting = counting
        self.sign_count = 0
        self.cred_id: bytes | None = None
        self.user_id: bytes | None = None
        self._key = ec.generate_private_key(ec.SECP256R1())

    def _flags(self, uv: bool, extra: int = 0) -> int:
        return UP | (UV if uv else 0) | extra

    def _client_data(self, kind: str, challenge: str) -> bytes:
        return json.dumps(
            {"type": kind, "challenge": challenge, "origin": self.origin, "crossOrigin": False}
        ).encode()

    def _cose_key(self) -> bytes:
        nums = self._key.public_key().public_numbers()
        return cbor2.dumps(
            {1: 2, 3: -7, -1: 1, -2: nums.x.to_bytes(32, "big"), -3: nums.y.to_bytes(32, "big")}
        )

    def register(self, options: dict) -> dict:
        excluded = {d["id"] for d in options.get("excludeCredentials", [])}
        if self.cred_id is not None and b64url(self.cred_id) in excluded:
            raise ValueError("this authenticator holds an excluded credential")
        if not any(p["alg"] == -7 for p in options["pubKeyCredParams"]):
            raise ValueError("ES256 not offered")
        self.cred_id = os.urandom(32)
        self.user_id = unb64url(options["user"]["id"])
        auth_data = (
            hashlib.sha256(self.rp_id.encode()).digest()
            + bytes([self._flags(self.uv, AT)])
            + self.sign_count.to_bytes(4, "big")
            + bytes(16)  # aaguid
            + len(self.cred_id).to_bytes(2, "big")
            + self.cred_id
            + self._cose_key()
        )
        client_data = self._client_data("webauthn.create", options["challenge"])
        att = cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": auth_data})
        cid = b64url(self.cred_id)
        return {
            "id": cid,
            "rawId": cid,
            "type": "public-key",
            "response": {"clientDataJSON": b64url(client_data), "attestationObject": b64url(att)},
            "clientExtensionResults": {},
        }

    def assert_(self, options: dict, *, uv: bool | None = None, tamper: bool = False) -> dict:
        if self.cred_id is None:
            raise ValueError("nothing registered")
        allowed = [d["id"] for d in options.get("allowCredentials", [])]
        if allowed and b64url(self.cred_id) not in allowed:
            raise ValueError("this authenticator holds none of the allowed credentials")
        if self.counting:
            self.sign_count += 1
        auth_data = (
            hashlib.sha256(self.rp_id.encode()).digest()
            + bytes([self._flags(self.uv if uv is None else uv)])
            + self.sign_count.to_bytes(4, "big")
        )
        client_data = self._client_data("webauthn.get", options["challenge"])
        sig = self._key.sign(
            auth_data + hashlib.sha256(client_data).digest(), ec.ECDSA(hashes.SHA256())
        )
        if tamper:  # the signature no longer covers what is sent
            auth_data = auth_data[:-1] + bytes([auth_data[-1] ^ 1])
        cid = b64url(self.cred_id)
        return {
            "id": cid,
            "rawId": cid,
            "type": "public-key",
            "response": {
                "authenticatorData": b64url(auth_data),
                "clientDataJSON": b64url(client_data),
                "signature": b64url(sig),
                "userHandle": b64url(self.user_id or b""),
            },
            "clientExtensionResults": {},
        }
