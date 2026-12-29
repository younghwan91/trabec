"""What every request to the studio passes before a route sees it, and how a refusal looks.

The server answers only under its own two names on this machine (a website can point its own name at
127.0.0.1, but the browser still sends that name as Host), and only its own page may make it do
something: whatever is not a GET or HEAD needs the Origin of the very address it was sent to and a
JSON body. A refusal is `{"error": {"field", "ko", "en"}}`.

Every answer carries a content security policy: the page runs its own files and nothing else.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
from pathlib import Path

from starlette.requests import Request
from starlette.responses import JSONResponse

from ..editor.form import FormError, _keys
from ..editor.guard import _finite_float, _is_json, _no_constant
from ..editor.words import Said, render, say
from .confirm import Refused

MAX_BODY = 512 * 1024
# the research dashboard's (dashboard/app.py, which the studio does not import; a test compares)
SECURITY_HEADERS = {
    b"x-content-type-options": b"nosniff",
    b"referrer-policy": b"no-referrer",
    b"x-frame-options": b"DENY",
}
INLINE = re.compile(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", re.S)
OWN_SITE_ONLY = (b"cross-origin-resource-policy", b"same-origin")

log = logging.getLogger(__name__)


def policy(page: str) -> str:
    """The content security policy for `page` (HTML): its own files, and its inline scripts by
    their hashes (the colours before the first paint, the import map)."""
    digests = [hashlib.sha256(s.encode()).digest() for s in INLINE.findall(page)]
    scripts = " ".join(["'self'", *(f"'sha256-{base64.b64encode(d).decode()}'" for d in digests)])
    none = ("object-src", "base-uri", "frame-ancestors", "form-action")
    return "; ".join(
        ["default-src 'self'", f"script-src {scripts}", *(f"{n} 'none'" for n in none)]
    )


def both(text: str) -> dict:
    return {"ko": render(text, "ko"), "en": render(text, "en")}


def refusal(status: int, field: str | None, message: Said, **more) -> JSONResponse:
    error = {"field": field or None, **both(message), **more}
    return JSONResponse({"error": error}, status_code=status)


def _one(scope, name: bytes) -> str:
    """The value of a header that came exactly once, else ""."""
    named = [v for k, v in scope["headers"] if k == name]
    return named[0].decode("latin-1") if len(named) == 1 else ""


def _refused(scope) -> JSONResponse | None:
    host, port = _one(scope, b"host").lower(), scope["server"][1]
    if host not in [n if port == 80 else f"{n}:{port}" for n in ("127.0.0.1", "localhost")]:
        return refusal(403, None, say("wrong_host", address=f"http://127.0.0.1:{port}/"))
    if scope["method"] in ("GET", "HEAD"):
        return None
    site = _one(scope, b"sec-fetch-site")
    if _one(scope, b"origin") != f"http://{host}" or site not in ("", "same-origin"):
        return refusal(403, None, say("wrong_origin"))
    if not _is_json(_one(scope, b"content-type")):
        return refusal(415, None, say("not_json_type"))
    return None


class Gate:
    """The checks above, the security headers on every answer, and a plain 500 for a bug (its
    traceback goes to the log)."""

    def __init__(self, app, page: Path):
        self.app = app
        self.policy = policy(page.read_text(encoding="utf-8")).encode()

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        data = scope["path"].startswith(("/api/", "/files/"))
        started = False

        async def wrapped(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                headers = list(message.get("headers", []))
                headers += SECURITY_HEADERS.items()
                headers.append((b"content-security-policy", self.policy))
                headers.append((b"cache-control", b"no-store" if data else b"no-cache"))
                if data:
                    headers.append(OWN_SITE_ONLY)
                message = {**message, "headers": headers}
            await send(message)

        try:
            await (_refused(scope) or self.app)(scope, receive, wrapped)
        except Exception:
            log.exception("%s %s", scope["method"], scope["path"])
            if started:
                raise
            await refusal(500, None, say("server_failed"))(scope, receive, wrapped)


async def _read(request: Request, limit: int) -> bytes:
    """The body, refused past `limit` without reading further."""
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > limit:
            raise Refused(413, "", say("body_too_big", kb=limit // 1024))
    return bytes(body)


async def read_body(request: Request, limit: int = MAX_BODY) -> dict:
    """The JSON object of a POST: finite numbers and whole characters only."""
    raw = await _read(request, limit)
    try:
        body = json.loads(raw, parse_constant=_no_constant, parse_float=_finite_float)
        json.dumps(body, ensure_ascii=False).encode()  # refuses half a character ("\ud800")
    except (ValueError, RecursionError):
        raise Refused(422, "", say("body_not_json")) from None
    if not isinstance(body, dict):
        raise Refused(422, "", say("body_not_json"))
    return body


def exactly(body: dict, *keys: str) -> dict:
    """`body`, refused unless it has these keys and no other."""
    return _keys(body, "", keys)


async def body_of(request: Request, *keys: str, limit: int = MAX_BODY) -> dict:
    return exactly(await read_body(request, limit), *keys)


def text_of(body: dict, key: str) -> str:
    if not isinstance(body[key], str):
        raise FormError(key, say("not_text"))
    return body[key]
