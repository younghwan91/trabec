"""The checks every editor POST passes before its handler runs (spec "보안").

In this order, the first failure answering: Content-Type not `application/json` (parameters such
as `charset` allowed) 415; body over `MAX_BODY` 413 (by Content-Length, and by counting the stream
when there is none or it lies); `Origin` not exactly `editor.origin` 403; `Sec-Fetch-Site` present
and not `same-origin` 403; `Tailscale-User-Login` not in `editor.allowed_logins` 403; a body that
is not UTF-8 JSON, not an object, or holds NaN / Infinity (also by overflow, `1e999`) 422. The
answer is `{"error": <Korean>, "field": null}`, never with CORS headers.

The login header is only an identity record: a process on this machine can send it straight to
127.0.0.1. Money and confirmations are guarded by the passkey, not by this header.
"""

from __future__ import annotations

import json
import math

from starlette.requests import Request
from starlette.responses import JSONResponse

from ..config import EditorConfig

MAX_BODY = 64 * 1024


class Denied(Exception):
    """A refused request: `status` and the Korean `message` the reader sees."""

    def __init__(self, status: int, message: str):
        super().__init__(f"{status}: {message}")
        self.status = status
        self.message = message

    def response(self) -> JSONResponse:
        return JSONResponse({"error": self.message, "field": None}, status_code=self.status)


def _no_constant(name: str):
    raise ValueError(f"{name} is not finite")


def _finite_float(text: str) -> float:
    """A JSON number with a fraction or exponent; `1e999` would otherwise overflow to inf."""
    v = float(text)
    if not math.isfinite(v):
        raise ValueError(f"{text} is not finite")
    return v


def _is_json(content_type: str) -> bool:
    return content_type.split(";", 1)[0].strip().lower() == "application/json"


async def _read(request: Request) -> bytes:
    """The body, refused (413) past MAX_BODY without reading further."""
    too_big = Denied(413, f"요청 본문이 상한 {MAX_BODY // 1024} KB를 넘습니다.")
    length = request.headers.get("content-length")
    if length is not None:
        if not (length.isascii() and length.isdecimal()):  # `²` is a digit to isdigit()
            raise Denied(413, "요청 본문의 크기를 알 수 없습니다.")
        if int(length) > MAX_BODY:
            raise too_big
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY:
            raise too_big
    return bytes(body)


async def checked_post(request: Request, cfg: EditorConfig) -> tuple[str, dict]:
    """`(login, body)` of a POST that passes every check; `Denied` with the first failure."""
    if not _is_json(request.headers.get("content-type", "")):
        raise Denied(415, "요청 형식은 application/json이어야 합니다.")
    raw = await _read(request)
    h = request.headers
    if cfg.origin is None or h.get("origin") != cfg.origin:
        raise Denied(403, "요청의 출처(Origin)가 편집기 주소와 다릅니다.")
    site = h.get("sec-fetch-site")
    if site is not None and site != "same-origin":
        raise Denied(403, "다른 사이트에서 온 요청은 받지 않습니다.")
    login = h.get("tailscale-user-login")
    if login is None or login not in cfg.allowed_logins:
        raise Denied(403, "편집기를 쓸 수 있는 사용자가 아닙니다.")
    try:
        body = json.loads(
            raw.decode("utf-8"), parse_constant=_no_constant, parse_float=_finite_float
        )
    except (ValueError, RecursionError):  # not UTF-8, not JSON, non-finite, too deep
        raise Denied(422, "요청 본문이 올바른 JSON이 아닙니다.") from None
    if not isinstance(body, dict):
        raise Denied(422, "요청 본문은 JSON 객체여야 합니다.")
    return login, body
