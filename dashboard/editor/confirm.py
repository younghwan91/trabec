"""Confirming an editor run: a passkey challenge on a previewed revision, then `POST jobs`.

Spec "확인" 3-5. This is the money gate: no job is queued without a person's passkey assertion
(user verification required) over the exact file, conditions and run settings it will run.

`challenge(draft, rev, run, login)` needs a passing preview of that revision's file at the run's
`h` (`Previewer.ok_preview`; never runs one), a passkey enrolled by the asking login (the
request's allowCredentials lists that login's own only; none is 409), a run that `check_run` accepts
(the cell count from that preview's grid) and a budget that has room for the job's worst case
(`Budget.refusal`). It answers the WebAuthn request and everything the window shows; the
challenge is

    sha256(file_sha256 ‖ 0x00 ‖ digest ‖ 0x00 ‖ canonical(run) ‖ 0x00 ‖ nonce(32) ‖ 0x00 ‖
           expires_epoch)

(`canonical` = sorted-key compact JSON), so one assertion binds this file, these conditions,
these settings and this cap together. It is kept in a bounded in-memory table (passkey.Challenges:
single-use, 2 minutes, bound to the RP id and origin, a full table refuses rather than evicts)
with the draft, revision, run, nonce, expiry and the login that asked.

`submit(body, login)`, under one lock: the challenge is taken out of the table first (so it is
spent whatever happens next), then the revision file is read again and its sha256 and digest
must equal the body's and the challenge's (409), the typed 8 characters must be the digest's
(403), the challenge recomputed from the file, the digest and the body's run must be the one
signed (403), the passkey must be the asking login's own and that login allowed (403), the
assertion must verify (403), and the budget must still have room (409). Only
then is the frozen copy written: `build/editor/jobs/<id>/scene.yaml` = the revision's bytes plus
the confirmation block in the engine's text form (`trabec.problem.scene_confirm._with_block`),
`{by: "<login> (<device>)", at, digest, via: dashboard-passkey, credential: <16 chars>}`. It is
read back and must parse to the revision plus that block with the same digest, or its folder is
removed (500). The draft revision itself is never changed. Then `Jobs.enqueue`; a queue that
cannot take it (QueueFull 409, a bad field 422, OSError or RuntimeError 500) removes the folder
again, unless the queue holds a record of the job (`Jobs.recorded`: it was queued and only its
view failed), which keeps it and says so (500). Any refusal
writes no file in the repository (the passkey's sign count, outside it, is updated once an
assertion verified).

Agents never call these routes; a test's software authenticator stands in for Windows Hello.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import shutil
import threading
from datetime import UTC, datetime
from pathlib import Path

import yaml
from starlette.responses import JSONResponse, Response

from ..config import EditorConfig
from ..files import Guard
from ..scenes import conditions_digest
from .budget import Budget
from .cost import timeout_for_cap, worst_case_usd
from .drafts import DraftStore, NotFound
from .form import FormError, check_run
from .jobs import QUEUE_MAX, Jobs, QueueFull
from .passkey import (
    CHALLENGE_TTL,
    Challenges,
    ChallengesFull,
    PasskeyError,
    PasskeyStore,
    StoreError,
    assertion_options,
    client_challenge,
    credential_id,
    verify_assertion,
)
from .preview import Previewer

KIND = "confirm"  # the purpose a confirmation challenge is bound to
VIA = "dashboard-passkey"
CREDENTIAL_CHARS = 16
# = trabec.problem.scene_confirm.MARKER and BLOCK_KEYS (tests/dashboard/test_editor_confirm.py)
MARKER = "# confirmed by a person with `trabec scene confirm`; editing the conditions voids it"
BLOCK_KEYS = ("by", "at", "digest", "via", "credential")
SUBMIT_KEYS = ("draft", "rev", "file_sha256", "digest", "typed", "run", "assertion")
# check_run without the cell count: a zero box is one cell at every h
_NO_CELLS = [[0.0, 0.0, 0.0], [0.0, 0.0, 0.0]]

NO_PASSKEY = "등록된 패스키가 없습니다."
NO_PASSKEY_HERE = "이 로그인으로 등록한 패스키가 없습니다."
STALE = "확인 요청이 만료되었거나 이미 쓰였습니다."
NOT_THIS = "이 확인 요청은 다른 초안이나 판, 다른 로그인으로 받은 것입니다."
CHANGED = "판 파일이나 조건이 확인 창을 연 뒤 바뀌었습니다."
TYPED = "적은 8자가 digest의 큰 글자 8개와 다릅니다."
BOUND = "패스키로 확인한 파일, 조건, 설정, 상한이 지금 보낸 것과 다릅니다."
PASSKEY_FAILED = "패스키를 확인하지 못했습니다. 등록한 기기와 등록할 때의 주소가 맞는지 확인하세요."
NOT_YOURS = ("이 패스키는 다른 로그인이 등록했거나, 등록한 로그인이 더 이상 허용되지 않습니다. "
             "이 로그인으로 등록한 패스키로 확인하세요.")  # fmt: skip
STORE_BROKEN = "패스키 저장 파일을 읽을 수 없습니다. 서버 로그를 확인하세요."
TOO_MANY = "확인 요청이 너무 많이 쌓였습니다. 2분 뒤 다시 하세요."
FREEZE_FAILED = "실행할 사본을 쓰지 못했습니다"
ENQUEUE_FAILED = "작업을 대기열에 넣지 못했습니다"
QUEUED_NO_VIEW = (
    "작업({job})은 대기열에 들어갔지만 그 상태를 읽지 못했습니다. 작업 목록을 확인하세요"
)


class Refusal(Exception):
    """A refused challenge or submission: the HTTP status, the Korean message, the field."""

    def __init__(self, status: int, message: str, field: str | None = None):
        super().__init__(f"{status}: {message}")
        self.status, self.message, self.field = status, message, field

    def response(self) -> Response:
        return JSONResponse({"error": self.message, "field": self.field}, status_code=self.status)


def utcnow() -> datetime:
    return datetime.now(UTC)


def _nonce() -> bytes:
    return secrets.token_bytes(32)


def canonical(v) -> str:
    return json.dumps(v, sort_keys=True, separators=(",", ":"))


def challenge_bytes(file_sha256: str, digest: str, run: dict, nonce: bytes, expires: int) -> bytes:
    parts = [file_sha256.encode(), digest.encode(), canonical(run).encode(), nonce,
             str(int(expires)).encode()]  # fmt: skip
    return hashlib.sha256(b"\x00".join(parts)).digest()


def confirmation_text(text: str, block: dict) -> str:
    """`text` (a scene with no confirmation block) with `block` appended as the engine's
    `_with_block` writes it: the marker line, then one flow mapping of JSON strings."""
    if text and not text.endswith("\n"):
        text += "\n"
    flow = ", ".join(
        f"{key}: {json.dumps(block[key], ensure_ascii=False)}" for key in BLOCK_KEYS if key in block
    )
    return text + f"{MARKER}\nconfirmation: {{{flow}}}\n"


def _is_mesh(raw: dict) -> bool:
    geometry = raw.get("geometry")
    source = geometry.get("source") if isinstance(geometry, dict) else None
    return isinstance(source, dict) and source.get("kind") == "mesh"


def _run_shape(run) -> dict:
    """`run` checked for everything but its cell count (FormError naming the field)."""
    if not isinstance(run, dict):
        raise FormError("run", "실행 설정은 {h_mm, max_iter, max_usd} 객체여야 합니다")
    return check_run(run, _NO_CELLS, 1)


def _costs(run: dict) -> tuple[int, float]:
    try:
        t = timeout_for_cap(run["max_usd"])
    except ValueError as err:
        raise FormError("max_usd", str(err)) from None
    return t, worst_case_usd(t)


class Confirmations:
    def __init__(
        self,
        drafts: DraftStore,
        previewer: Previewer,
        passkeys: PasskeyStore,
        budget: Budget,
        jobs: Jobs,
        cfg: EditorConfig,
        *,
        guard: Guard | None = None,
    ):
        self.drafts, self.previewer, self.passkeys = drafts, previewer, passkeys
        self.budget, self.jobs, self.cfg = budget, jobs, cfg
        self.repo = drafts.repo
        self.guard = guard if guard is not None else budget.service.guard
        self.pending = Challenges()
        self._lock = threading.Lock()  # one submission at a time, whatever thread or loop

    # ---- shared checks -------------------------------------------------------------------------

    def _read(self, path: Path) -> tuple[bytes, str, dict, str]:
        """(bytes, sha256, parsed scene, digest) of a revision file, or a Refusal."""
        try:
            data = path.read_bytes()
            raw = yaml.safe_load(data.decode("utf-8"))
        except (OSError, UnicodeDecodeError, yaml.YAMLError):
            raise Refusal(409, "판 파일을 읽지 못했습니다.") from None
        if not isinstance(raw, dict):
            raise Refusal(409, "판 파일이 장면이 아닙니다.")
        if "confirmation" in raw:  # never the case for a draft: the editor writes none
            raise Refusal(409, "판 파일에 이미 확인 블록이 있습니다.", "confirmation")
        if _is_mesh(raw):
            raise Refusal(409, "메시 장면은 편집기에서 실행하지 않습니다.", "geometry.source")
        digest = conditions_digest(raw, path.parent, self.repo, self.guard)
        if digest is None:
            raise Refusal(409, "조건의 digest를 계산하지 못했습니다.", "digest")
        return data, hashlib.sha256(data).hexdigest(), raw, digest

    def _budget_ok(self, worst: float, max_usd: float) -> None:
        reason = self.budget.refusal(worst, max_usd)
        if reason is not None:
            raise Refusal(409, reason, "max_usd")

    def _queue_ok(self) -> None:
        if sum(1 for j in self.jobs.list() if j["state"] == "queued") >= QUEUE_MAX:
            raise Refusal(409, str(QueueFull()), "queue")

    def _entries(self) -> list[dict]:
        try:
            entries = self.passkeys.list()
        except StoreError:
            raise Refusal(500, STORE_BROKEN) from None
        if not entries:
            raise Refusal(409, NO_PASSKEY, "passkey")
        return entries

    # ---- the challenge -------------------------------------------------------------------------

    async def challenge(self, draft_id: str, rev: int, run, login: str) -> dict:
        """The WebAuthn request and what the window shows; NotFound, FormError or Refusal."""
        path = self.drafts.revision_path(draft_id, rev)
        run = _run_shape(run)
        _, sha, _, digest = self._read(path)
        preview = await self.previewer.ok_preview(path, run["h_mm"])
        if preview is None:
            josa = "은" if rev % 10 in (0, 1, 3, 6, 7, 8) else "는"  # as the number is read
            raise Refusal(409, f"판 r{rev}{josa} h {run['h_mm']:g} mm에서 통과한 미리보기가 "
                          "있어야 확인할 수 있습니다.", "h_mm")  # fmt: skip
        if preview.get("digest") != digest:  # the engine's digest and the dashboard's twin
            raise Refusal(409, "미리보기의 digest가 판 파일의 조건과 "
                          "다릅니다.", "digest")  # fmt: skip
        grid = preview.get("grid")
        bounds = grid.get("bounds_mm") if isinstance(grid, dict) else None
        if not (isinstance(bounds, list) and len(bounds) == 2):
            raise Refusal(409, "미리보기에 격자 범위가 없습니다.", "h_mm")
        run = check_run(run, bounds, self.cfg.max_cells)  # the engine's cells at this h
        entries = [e for e in self._entries() if e["login"] == login]  # this login's own only
        if not entries:
            raise Refusal(409, NO_PASSKEY_HERE, "passkey")
        timeout_s, worst = _costs(run)
        self._budget_ok(worst, run["max_usd"])
        self._queue_ok()
        now = utcnow()
        nonce, expires = _nonce(), int((now + CHALLENGE_TTL).timestamp())
        challenge = challenge_bytes(sha, digest, run, nonce, expires)
        data = {"draft": draft_id, "rev": rev, "run": run, "nonce": nonce, "expires": expires,
                "login": login, "file_sha256": sha, "digest": digest, "bounds": bounds}  # fmt: skip
        try:
            self.pending.put(challenge, KIND, self.cfg.rp_id, self.cfg.origin, now, data)
        except ChallengesFull:
            raise Refusal(429, TOO_MANY) from None
        return {
            "publicKey": assertion_options(self.cfg.rp_id, challenge, [e["id"] for e in entries]),
            "summary": preview.get("summary"),
            "digest": digest,
            "file_sha256": sha,
            "changes": self.drafts.changes(draft_id, rev),
            "run": run,
            "worst_usd": worst,
            "timeout_s": timeout_s,
        }

    # ---- the submission ------------------------------------------------------------------------

    async def submit(self, body, login: str) -> dict:
        """`{job}` of the queued job; FormError (422) or Refusal."""
        if not isinstance(body, dict):
            raise FormError("", "요청 본문은 객체여야 합니다")
        for key in body:
            if key not in SUBMIT_KEYS:
                raise FormError(str(key)[:40], "모르는 칸입니다")
        for key in SUBMIT_KEYS[:-1]:  # the assertion may be missing: that is a 403
            if key not in body:
                raise FormError(key, "빠진 칸입니다")
        for key in ("draft", "file_sha256", "digest", "typed"):
            if not isinstance(body[key], str):
                raise FormError(key, "문자열이어야 합니다")
        if isinstance(body["rev"], bool) or not isinstance(body["rev"], int):
            raise FormError("rev", "정수여야 합니다")
        run = _run_shape(body["run"])
        with self._lock:  # nothing here awaits: the whole check-then-write is one step
            return self._submit(body, run, login)

    def _submit(self, body: dict, run: dict, login: str) -> dict:
        cfg = self.cfg
        assertion = body.get("assertion")
        try:
            signed = client_challenge(assertion)
        except PasskeyError:
            raise Refusal(403, PASSKEY_FAILED, "assertion") from None
        got = self.pending.take(signed, KIND, cfg.rp_id, cfg.origin, utcnow())  # spent from here
        if got is None:
            raise Refusal(403, STALE, "assertion")
        if (got["login"], got["draft"], got["rev"]) != (login, body["draft"], body["rev"]):
            raise Refusal(403, NOT_THIS, "draft")
        run = check_run(run, got["bounds"], cfg.max_cells)
        try:
            path = self.drafts.revision_path(body["draft"], body["rev"])
        except NotFound:
            raise Refusal(409, CHANGED, "rev") from None
        data, sha, raw, digest = self._read(path)
        if not (sha == body["file_sha256"] == got["file_sha256"]
                and digest == body["digest"] == got["digest"]):  # fmt: skip
            raise Refusal(409, CHANGED, "digest")
        if body["typed"].lower() != digest[7:15]:
            raise Refusal(403, TYPED, "typed")
        want = challenge_bytes(sha, digest, run, got["nonce"], got["expires"])
        if not hmac.compare_digest(want, signed):
            raise Refusal(403, BOUND, "run")
        try:
            stored = self.passkeys.get(credential_id(assertion))
        except StoreError:
            raise Refusal(500, STORE_BROKEN) from None
        if stored is None:
            raise Refusal(403, PASSKEY_FAILED, "assertion")
        # the passkey must be the asking login's own, and that login still allowed
        if stored["login"] != login or stored["login"] not in cfg.allowed_logins:
            raise Refusal(403, NOT_YOURS, "assertion")
        try:
            count = verify_assertion(assertion, signed, cfg.rp_id, cfg.origin, stored)
        except PasskeyError:
            raise Refusal(403, PASSKEY_FAILED, "assertion") from None
        try:
            self.passkeys.set_sign_count(stored["id"], count)
        except PasskeyError:  # the store went bad, or the key was removed meanwhile
            raise Refusal(500, STORE_BROKEN) from None
        timeout_s, worst = _costs(run)
        self._budget_ok(worst, run["max_usd"])
        self._queue_ok()

        jid = self.jobs.new_id()
        credential = stored["id"][:CREDENTIAL_CHARS]
        block = {"by": f"{login} ({stored['name']})",
                 "at": utcnow().isoformat(timespec="seconds"), "digest": digest, "via": VIA,
                 "credential": credential}  # fmt: skip
        folder = self._freeze(jid, data, raw, digest, block)
        frozen = {"job": jid, "draft": body["draft"], "rev": body["rev"], "file_sha256": sha,
                  "digest": digest, "run": run, "worst_usd": worst, "timeout_s": timeout_s,
                  "login": login, "credential": credential}  # fmt: skip
        try:
            return {"job": self.jobs.enqueue(frozen)}
        except QueueFull as err:
            shutil.rmtree(folder, ignore_errors=True)
            raise Refusal(409, str(err), "queue") from None
        except ValueError as err:
            shutil.rmtree(folder, ignore_errors=True)
            raise Refusal(422, f"작업 설정이 올바르지 않습니다: {err}", "run") from None
        except (OSError, RuntimeError) as err:  # the record could not be written, a wrong thread
            why = f"{type(err).__name__}: {err}"
            if self.jobs.recorded(jid):  # queued after all (its view failed): the queue owns it
                raise Refusal(500, f"{QUEUED_NO_VIEW.format(job=jid)}: {why}") from None
            shutil.rmtree(folder, ignore_errors=True)  # no record names it: nothing will run it
            raise Refusal(500, f"{ENQUEUE_FAILED}: {why}") from None

    def _freeze(self, jid: str, data: bytes, raw: dict, digest: str, block: dict) -> Path:
        """Write the frozen copy into the job's folder and check it; the folder, or Refusal
        (500) with the folder removed."""
        folder = self.jobs.job_dir(jid)
        try:
            folder.mkdir(parents=True, exist_ok=False)
        except OSError as err:
            raise Refusal(500, f"{FREEZE_FAILED}: {err}") from None
        try:
            scene = folder / "scene.yaml"
            with scene.open("x", encoding="utf-8") as f:
                f.write(confirmation_text(data.decode("utf-8"), block))
            back = yaml.safe_load(scene.read_text(encoding="utf-8"))
            if not (
                isinstance(back, dict)
                and back.get("confirmation") == block
                and {k: v for k, v in back.items() if k != "confirmation"} == raw
                and conditions_digest(back, folder, self.repo, self.guard) == digest
            ):
                raise Refusal(500, f"{FREEZE_FAILED}: 다시 읽은 사본의 조건이 다릅니다")
            scene.chmod(0o444)
        except Refusal:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        except (OSError, UnicodeDecodeError, yaml.YAMLError) as err:
            shutil.rmtree(folder, ignore_errors=True)
            raise Refusal(500, f"{FREEZE_FAILED}: {err}") from None
        return folder
