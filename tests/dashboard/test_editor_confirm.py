"""The confirmation API (`dashboard/editor/confirm.py`): a passkey challenge on a previewed draft
revision, then `POST jobs`, which freezes a confirmed copy and queues it. The software
authenticator (softauthn.py) stands in for Windows Hello and the job queue has the fake `modal`
and is never started, so nothing runs and nothing is spent."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml

pytest.importorskip("webauthn")
pytest.importorskip("starlette")

from starlette.applications import Starlette  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402

from dashboard.config import parse  # noqa: E402
from dashboard.editor import confirm as cf  # noqa: E402
from dashboard.editor import passkey as pk  # noqa: E402
from dashboard.editor.budget import Budget, NoJobs  # noqa: E402
from dashboard.editor.cost import timeout_for_cap, worst_case_usd  # noqa: E402
from dashboard.editor.drafts import DraftStore  # noqa: E402
from dashboard.editor.jobs import QUEUE_MAX, Jobs  # noqa: E402
from dashboard.editor.preview import Previewer, file_sha256  # noqa: E402
from dashboard.editor.routes import editor_routes  # noqa: E402
from dashboard.prs import PrCache  # noqa: E402
from dashboard.scenes import conditions_digest  # noqa: E402
from dashboard.service import Service  # noqa: E402
from trabec.problem import scene_confirm as sc  # noqa: E402
from trabec.problem.scene import read_yaml  # noqa: E402

from .client import client_of  # noqa: E402
from .softauthn import SoftAuthenticator, b64url  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
SCENES = REPO / "problems" / "scenes"
FAKE_MODAL = (sys.executable, str(Path(__file__).with_name("fake_modal.py")))
REAL_PREVIEW = (sys.executable, "-m", "trabec.cli", "scene", "preview", "--json")
ORIGIN = "https://trabec.tail1234.ts.net"
RP_ID = "trabec.tail1234.ts.net"
LOGIN = "owner@github"
OTHER = "friend@github"
DEVICE = "Windows PC"
RUN = {"h_mm": 2.5, "max_iter": 80, "max_usd": 0.05}


def headers(login: str = LOGIN) -> dict:
    return {"content-type": "application/json", "origin": ORIGIN, "sec-fetch-site": "same-origin",
            "tailscale-user-login": login}  # fmt: skip


@pytest.fixture(scope="session")
def engine_preview(tmp_path_factory) -> dict:
    """The engine's preview of a cantilever r1 at h 2.5, run once: every r1 of the cantilever
    has the same conditions (only its header comment differs), so tests seed their own cache
    with it instead of running the engine again."""
    repo = tmp_path_factory.mktemp("pv") / "wt"
    shutil.copytree(SCENES, repo / "problems" / "scenes")
    store = DraftStore(repo)
    d = store.create("cantilever", LOGIN)
    import asyncio

    doc = asyncio.run(Previewer(repo, command=REAL_PREVIEW).preview(
        store.revision_path(d["id"], 1), 2.5))  # fmt: skip
    assert doc["ok"], doc
    return {k: v for k, v in doc.items() if k not in ("label", "is_result", "scene_url")}


class Ctx:
    def __init__(self, tmp_path: Path, monkeypatch, engine_preview: dict, ledger_usd: float = 1.0):
        self.monkeypatch = monkeypatch
        self.repo = (tmp_path / "roots" / "wt-ed").resolve()
        shutil.copytree(SCENES, self.repo / "problems" / "scenes")
        (self.repo / "docs").mkdir()
        self.ledger = self.repo / "docs" / "ledger.md"
        self.ledger.write_text(f"# Ledger\n\nModal spend so far: {ledger_usd:.4f} USD of 10.00.\n")
        self.keys = tmp_path / "keys"
        data = {
            "paths": {"roots": [str(self.repo)], "state": str(tmp_path / "none.json"),
                      "ledger": [str(self.ledger)]},
            "editor": {"enabled": True, "origin": ORIGIN, "allowed_logins": [LOGIN, OTHER],
                       "repo": str(self.repo), "passkey_dir": str(self.keys)},
        }  # fmt: skip
        self.service = Service(parse(data), prs=PrCache(None, runner=lambda a: "[]"))
        cfg = self.service.config.editor
        self.jobs = Jobs(self.repo, Budget(self.service, cfg, NoJobs()), modal_command=FAKE_MODAL)
        self.store = DraftStore(self.repo)
        self.previewer = Previewer(self.repo, command=REAL_PREVIEW)
        routes = editor_routes(self.service, jobs=self.jobs, store=self.store,
                               previewer=self.previewer)  # fmt: skip
        self.client = TestClient(Starlette(routes=routes))  # no lifespan: the queue never starts
        d = self.store.create("cantilever", LOGIN)
        self.draft, self.rev = d["id"], 1
        self.rev_path = self.store.revision_path(self.draft, 1)
        self.sha = file_sha256(self.rev_path)
        self.digest = conditions_digest(read_yaml(self.rev_path), self.rev_path.parent, self.repo,
                                        self.service.guard)  # fmt: skip
        self.engine_preview = engine_preview

    def post(self, url: str, body, login: str = LOGIN):
        return self.client.post(f"/api/editor/{url}", content=json.dumps(body),
                                headers=headers(login))  # fmt: skip

    def seed_preview(self, h: float = 2.5, ok: bool = True, path: Path | None = None) -> None:
        """A passing (or failing) preview of the revision at `h` in the previewer's cache."""
        path = path or self.rev_path
        key = f"{file_sha256(path)}-h{h:g}"
        doc = dict(self.engine_preview) if ok else {
            "ok": False, "schema": "trabec.scene-preview/1",
            "error": {"field": "loads.tip", "message": "no"}}  # fmt: skip
        if ok:
            out = self.repo / "build/editor/previews" / key
            out.mkdir(parents=True, exist_ok=True)
            (out / "scene.json").write_text("{}")
        self.previewer._write_cache(key, doc)

    def enrol(self, soft: SoftAuthenticator, name: str = DEVICE) -> dict:
        code = pk.make_enroll_code(self.keys, datetime.now(UTC))
        r = self.post("passkey/enroll/begin", {"code": code, "name": name})
        assert r.status_code == 200, r.text
        cred = soft.register(r.json()["publicKey"])
        r = self.post("passkey/enroll/finish", {"code": code, "credential": cred})
        assert r.status_code == 201, r.text
        return cred

    def challenge(self, run: dict | None = None, rev: int | None = None, login: str = LOGIN):
        url = f"drafts/{self.draft}/revisions/{rev or self.rev}/challenge"
        return self.post(url, {"run": run or RUN}, login=login)

    def body(self, soft, opened: dict, *, typed=None, assertion="sign", tamper=False, uv=None,
             **over) -> dict:  # fmt: skip
        if assertion == "sign":
            assertion = soft.assert_(opened["publicKey"], uv=uv, tamper=tamper)
        body = {"draft": self.draft, "rev": self.rev, "file_sha256": opened["file_sha256"],
                "digest": opened["digest"], "typed": typed or opened["digest"][7:15],
                "run": opened["run"], "assertion": assertion}  # fmt: skip
        return {**body, **over}

    def post_jobs(self, soft, *, expired: bool = False, login: str = LOGIN, **change):
        r = self.challenge()
        assert r.status_code == 200, r.text
        opened = r.json()
        body = self.body(soft, opened, **change)
        if expired:
            later = datetime.now(UTC) + timedelta(minutes=2, seconds=5)
            self.monkeypatch.setattr(cf, "utcnow", lambda: later)
        return self.post("jobs", body, login=login)

    def post_jobs_twice_at_once(self, soft):
        opened = self.challenge().json()
        body = self.body(soft, opened)
        gate = threading.Barrier(2)

        def go(_):
            gate.wait()
            return self.post("jobs", body)

        with ThreadPoolExecutor(2) as pool:
            return list(pool.map(go, range(2)))

    def job_dirs(self) -> list[str]:
        d = self.repo / "build/editor/jobs"
        return sorted(p.name for p in d.iterdir()) if d.is_dir() else []

    def record_lines(self) -> list[str]:
        p = self.repo / "build/editor/jobs.jsonl"
        return p.read_text().splitlines() if p.exists() else []

    def frozen(self, job_id: str) -> Path:
        return self.repo / "build/editor/jobs" / job_id / "scene.yaml"


@pytest.fixture
def ctx(tmp_path, monkeypatch, engine_preview) -> Ctx:
    c = Ctx(tmp_path, monkeypatch, engine_preview)
    c.seed_preview(2.5)
    return c


@pytest.fixture
def soft(ctx) -> SoftAuthenticator:
    s = SoftAuthenticator(RP_ID, ORIGIN)
    ctx.enrol(s)
    return s


# --- the happy path ----------------------------------------------------------------------------


def test_happy_path_writes_the_block_only_in_the_frozen_copy(ctx, soft):
    r = ctx.post_jobs(soft, typed=ctx.digest[7:15])
    assert r.status_code == 201, r.text
    job = r.json()["job"]
    assert job["state"] == "queued" and job["run"] == RUN
    frozen = ctx.repo / "build/editor/jobs" / job["id"] / "scene.yaml"
    assert sc.confirmation_state(read_yaml(frozen), frozen.parent) == "confirmed"
    assert "confirmation" not in read_yaml(ctx.rev_path)
    assert file_sha256(ctx.rev_path) == ctx.sha  # the draft revision is untouched
    rec = json.loads(ctx.record_lines()[-1])
    assert rec["state"] == "queued" and rec["digest"] == ctx.digest
    assert rec["file_sha256"] == ctx.sha and rec["credential"] == b64url(soft.cred_id)[:16]
    assert rec["timeout_s"] == timeout_for_cap(0.05)
    assert rec["worst_usd"] == pytest.approx(worst_case_usd(rec["timeout_s"]))


def test_a_real_preview_through_the_routes_opens_the_window(tmp_path, monkeypatch, engine_preview):
    c = Ctx(tmp_path, monkeypatch, engine_preview)  # nothing seeded: the engine runs once
    s = SoftAuthenticator(RP_ID, ORIGIN)
    c.enrol(s)
    assert c.challenge().status_code == 409
    url = f"drafts/{c.draft}/revisions/1/preview"
    assert c.post(url, {"h_mm": 2.5}).json()["ok"] is True
    r = c.challenge()
    assert r.status_code == 200, r.text
    opened = r.json()
    assert set(opened) == {"publicKey", "summary", "digest", "file_sha256", "changes", "run",
                           "worst_usd", "timeout_s"}  # fmt: skip
    assert opened["digest"] == c.digest and opened["file_sha256"] == c.sha
    assert opened["summary"].startswith("scene cantilever") and c.digest in opened["summary"]
    assert opened["changes"] == [] and opened["run"] == RUN
    assert opened["timeout_s"] == timeout_for_cap(0.05)
    assert opened["worst_usd"] == pytest.approx(worst_case_usd(opened["timeout_s"]))
    pub = opened["publicKey"]
    assert pub["rpId"] == RP_ID and pub["userVerification"] == "required"
    assert [d["id"] for d in pub["allowCredentials"]] == [pk.PasskeyStore(c.keys).list()[0]["id"]]
    r = c.post("jobs", c.body(s, opened))
    assert r.status_code == 201, r.text


def test_the_words_of_the_changes_are_shown_and_never_signed(ctx, soft, monkeypatch):
    """The window shows the changes; what is signed, asked for and queued is the same whatever they
    say, and a draft with the words of an older page opens with them as they were."""
    t = datetime(2026, 12, 22, 12, 0, 0, tzinfo=UTC)
    monkeypatch.setattr(cf, "utcnow", lambda: t)
    monkeypatch.setattr(cf, "_nonce", lambda: b"\x07" * 32)
    before = ctx.challenge().json()
    old = [{"field": "loads.tip.force_N", "what": "[0.0, 0.0, -100.0] → [0.0, 0.0, -150.0]"}]
    side = ctx.rev_path.with_suffix(".json")
    kept = json.loads(side.read_text())
    side.chmod(0o644)
    side.write_text(json.dumps({**kept, "changes": old}))
    after = ctx.challenge().json()
    assert before.pop("changes") == [] and after.pop("changes") == old
    assert after == before  # the request, the digest, the file, the run and the costs
    assert set(cf.SUBMIT_KEYS) == {"draft", "rev", "file_sha256", "digest", "typed", "run",
                                   "assertion"}  # fmt: skip


def test_the_challenge_binds_file_digest_run_nonce_and_expiry(ctx, soft, monkeypatch):
    t = datetime(2026, 12, 22, 12, 0, 0, tzinfo=UTC)
    monkeypatch.setattr(cf, "utcnow", lambda: t)
    monkeypatch.setattr(cf, "_nonce", lambda: b"\x07" * 32)
    opened = ctx.challenge().json()
    expires = int((t + timedelta(minutes=2)).timestamp())
    canonical = json.dumps(RUN, sort_keys=True, separators=(",", ":")).encode()
    want = hashlib.sha256(b"\x00".join([ctx.sha.encode(), ctx.digest.encode(), canonical,
                                        b"\x07" * 32, str(expires).encode()])).digest()  # fmt: skip
    assert pk.base64url_to_bytes(opened["publicKey"]["challenge"]) == want


def test_by_comes_from_the_header_and_device(ctx, soft):
    cred = pk.PasskeyStore(ctx.keys).list()[0]
    assert ctx.post_jobs(soft, by="someone else").status_code == 422  # not a field of the body
    r = ctx.post_jobs(soft)
    assert r.status_code == 201, r.text
    block = read_yaml(ctx.frozen(r.json()["job"]["id"]))["confirmation"]
    assert block["by"] == f"{LOGIN} ({DEVICE})"
    assert block["via"] == "dashboard-passkey" and block["credential"] == cred["id"][:16]
    assert block["digest"] == ctx.digest
    assert datetime.fromisoformat(block["at"]).utcoffset() == timedelta(0)
    assert len(block["at"]) == len("2026-12-22T12:00:00+00:00")  # seconds, no fraction


def test_the_frozen_copy_is_the_engines_text_format(ctx, soft):
    r = ctx.post_jobs(soft)
    frozen = ctx.frozen(r.json()["job"]["id"])
    block = read_yaml(frozen)["confirmation"]
    assert frozen.read_text() == sc._with_block(ctx.rev_path.read_text(), block)
    assert cf.MARKER == sc.MARKER and cf.BLOCK_KEYS == sc.BLOCK_KEYS


def test_engine_accepts_the_frozen_copy(ctx, soft):
    from trabec.examples import load_problem
    from trabec.problem.scene_confirm import SceneUnconfirmed

    with pytest.raises(SceneUnconfirmed):
        load_problem(ctx.rev_path)  # the draft itself stays unconfirmed
    r = ctx.post_jobs(soft)
    problem = load_problem(ctx.frozen(r.json()["job"]["id"]))
    assert tuple(problem.domain.design.shape) == (24, 8, 8)


# --- refusals ----------------------------------------------------------------------------------


@pytest.mark.parametrize("change, status", [
    (dict(typed="00000000"), 403), (dict(assertion=None), 403), (dict(tamper=True), 403),
    (dict(uv=False), 403), (dict(expired=True), 403), (dict(digest="sha256:" + "0" * 64), 409),
    (dict(file_sha256="0" * 64), 409), (dict(login=OTHER), 403), (dict(rev=2), 403),
])  # fmt: skip
def test_refusals_write_nothing(ctx, soft, change, status):
    r = ctx.post_jobs(soft, **change)
    assert r.status_code == status, r.text
    assert isinstance(r.json()["error"], str) and "field" in r.json()
    assert ctx.job_dirs() == [] and ctx.record_lines() == []
    assert "confirmation" not in read_yaml(ctx.rev_path)


@pytest.mark.parametrize("owner", [OTHER, "former@github"])
def test_a_passkey_of_another_login_is_refused(ctx, soft, owner):
    """The passkey must be the asking login's own, and that login allowed (a
    passkey enrolled by a login since removed from allowed_logins confirms nothing)."""
    opened = ctx.challenge()
    assert opened.status_code == 200, opened.text
    path = ctx.keys / "passkeys.json"  # re-enrolled by another login after the window opened
    entries = json.loads(path.read_text())
    for e in entries:
        e["login"] = owner
    path.write_text(json.dumps(entries))
    r = ctx.post("jobs", ctx.body(soft, opened.json()))
    assert r.status_code == 403 and r.json()["field"] == "assertion", r.text
    assert "다른 로그인" in r.json()["error"]
    assert ctx.job_dirs() == [] and ctx.record_lines() == []
    assert [e["sign_count"] for e in json.loads(path.read_text())] == [0]  # not even counted


def test_the_challenge_offers_only_the_asking_logins_passkeys(ctx, soft):
    """allowCredentials lists the asking login's own passkeys only; a
    login with none gets 409 and no challenge."""
    path = ctx.keys / "passkeys.json"
    (mine,) = json.loads(path.read_text())
    theirs = {**mine, "id": "QUJDREVGR0hJSktM", "login": OTHER, "name": "friend PC"}
    path.write_text(json.dumps([mine, theirs]))
    r = ctx.challenge()
    assert r.status_code == 200, r.text
    assert [c["id"] for c in r.json()["publicKey"]["allowCredentials"]] == [mine["id"]]
    r = ctx.challenge(login=OTHER)
    assert [c["id"] for c in r.json()["publicKey"]["allowCredentials"]] == [theirs["id"]]
    path.write_text(json.dumps([mine]))
    r = ctx.challenge(login=OTHER)
    assert r.status_code == 409 and "이 로그인" in r.json()["error"], r.text


def test_a_refused_attempt_spends_its_challenge(ctx, soft):
    opened = ctx.challenge().json()
    assertion = soft.assert_(opened["publicKey"])
    bad = ctx.body(soft, opened, assertion=assertion, typed="00000000")
    assert ctx.post("jobs", bad).status_code == 403
    good = ctx.body(soft, opened, assertion=assertion)
    assert ctx.post("jobs", good).status_code == 403  # the same challenge never comes back
    assert ctx.job_dirs() == []


def test_revision_changed_since_challenge_is_409(ctx, soft):
    opened = ctx.challenge().json()
    body = ctx.body(soft, opened)
    ctx.rev_path.chmod(0o644)
    text = ctx.rev_path.read_text().replace("-100.0", "-120.0")
    assert text != ctx.rev_path.read_text()
    ctx.rev_path.write_text(text)  # rewritten under the same rev
    r = ctx.post("jobs", body)
    assert r.status_code == 409 and r.json()["field"] == "digest"
    assert ctx.job_dirs() == [] and ctx.record_lines() == []


def test_a_challenge_is_used_once_even_concurrently(ctx, soft):
    a, b = ctx.post_jobs_twice_at_once(soft)
    assert sorted([a.status_code, b.status_code]) == [201, 403]
    assert len(ctx.job_dirs()) == 1 and len(ctx.record_lines()) == 1


def test_challenge_needs_a_passing_preview_at_that_h(ctx, soft):
    r = ctx.challenge(run={**RUN, "h_mm": 5.0})  # preview at 2.5 passed, run h 5.0
    assert r.status_code == 409 and r.json()["field"] == "h_mm"
    ctx.seed_preview(5.0, ok=False)
    assert ctx.challenge(run={**RUN, "h_mm": 5.0}).status_code == 409  # a failed one does not do
    assert ctx.challenge().status_code == 200


def test_run_settings_are_bound(ctx, soft):
    opened = ctx.challenge().json()
    for run in ({**RUN, "max_usd": 0.06}, {**RUN, "max_iter": 81}):
        body = ctx.body(soft, opened, run=run)  # same challenge, another run
        assert ctx.post("jobs", body).status_code == 403
        opened = ctx.challenge().json()
    assert ctx.job_dirs() == []


def test_challenge_needs_an_enrolled_passkey(ctx):
    r = ctx.challenge()
    assert r.status_code == 409 and r.json() == {
        "error": "등록된 패스키가 없습니다.",
        "field": "passkey",
    }


def test_bodies_are_checked(ctx, soft):
    url = f"drafts/{ctx.draft}/revisions/1/challenge"
    assert ctx.post(url, {"run": RUN, "path": "/etc"}).status_code == 422
    assert ctx.post(url, {}).json()["field"] == "run"
    assert ctx.post(url, {"run": {**RUN, "h_mm": 2.6}}).json()["field"] == "h_mm"
    assert ctx.post(url, {"run": {**RUN, "max_usd": 0.01}}).json()["field"] == "max_usd"
    assert ctx.post(url, {"run": {**RUN, "max_usd": 0.3}}).json()["field"] == "max_usd"
    assert ctx.post(url, {"run": {**RUN, "yaml": "x"}}).status_code == 422
    assert ctx.post(f"drafts/{ctx.draft}/revisions/2/challenge", {"run": RUN}).status_code == 404
    assert ctx.post("drafts/../revisions/1/challenge", {"run": RUN}).status_code == 404
    opened = ctx.challenge().json()
    body = ctx.body(soft, opened)
    for key in ("draft", "typed", "run"):
        r = ctx.post("jobs", {k: v for k, v in body.items() if k != key})
        assert r.status_code == 422 and r.json()["field"] == key
    assert ctx.post("jobs", {**body, "rev": True}).json()["field"] == "rev"
    assert ctx.post("jobs", {**body, "scene": "schema: x"}).json()["field"] == "scene"
    assert ctx.post("jobs", body).status_code == 201  # none of those spent the challenge


def test_posts_pass_the_guard_first(ctx, soft):
    url = f"/api/editor/drafts/{ctx.draft}/revisions/1/challenge"
    bad = {**headers(), "origin": "https://evil.example"}
    assert ctx.client.post(url, content=json.dumps({"run": RUN}), headers=bad).status_code == 403
    assert ctx.client.post("/api/editor/jobs", content="{}", headers=bad).status_code == 403
    nobody = {**headers(), "tailscale-user-login": "stranger@github"}
    assert ctx.client.post("/api/editor/jobs", content="{}", headers=nobody).status_code == 403


def test_budget_is_checked_at_both_steps(ctx, soft):
    ctx.ledger.write_text("# Ledger\n\nModal spend so far: 9.9900 USD of 10.00.\n")
    r = ctx.challenge()
    assert r.status_code == 409 and "총 정지선" in r.json()["error"]
    ctx.ledger.write_text("# Ledger\n\nModal spend so far: 1.0000 USD of 10.00.\n")
    opened = ctx.challenge().json()
    body = ctx.body(soft, opened)
    ctx.ledger.write_text("# Ledger\n\nModal spend so far: 9.9900 USD of 10.00.\n")
    r = ctx.post("jobs", body)
    assert r.status_code == 409 and "총 정지선" in r.json()["error"]
    assert ctx.job_dirs() == [] and ctx.record_lines() == []


def test_a_full_queue_is_409(ctx, soft):
    for _ in range(QUEUE_MAX):
        assert ctx.post_jobs(soft).status_code == 201
    r = ctx.challenge()
    assert r.status_code == 409 and "대기열" in r.json()["error"]


def test_a_frozen_copy_that_does_not_check_out_is_removed(ctx, soft, monkeypatch):
    real = cf.confirmation_text
    monkeypatch.setattr(
        cf, "confirmation_text", lambda text, block: real(text.replace("-100.0", "-90.0"), block)
    )
    r = ctx.post_jobs(soft)
    assert r.status_code == 500, r.text
    assert ctx.job_dirs() == [] and ctx.record_lines() == []


def test_the_challenge_table_refuses_a_flood_and_keeps_the_live(ctx, soft):
    opened = ctx.challenge().json()
    for _ in range(pk.Challenges.MAX - 1):
        assert ctx.challenge().status_code == 200
    assert ctx.challenge().status_code == 429
    assert ctx.post("jobs", ctx.body(soft, opened)).status_code == 201


def test_the_app_serves_the_confirmation_routes(tree, tmp_path):
    from dashboard.app import build

    data = {
        "paths": {"roots": [str(tree / "roots" / "*")], "state": str(tree / "none.json")},
        "editor": {"enabled": True, "origin": ORIGIN, "allowed_logins": [LOGIN],
                   "repo": str(tree / "roots" / "wt-a"), "passkey_dir": str(tmp_path / "k")},
    }  # fmt: skip
    c = client_of(build(Service(parse(data), prs=PrCache(None, runner=lambda a: "[]"))))
    r = c.post("/api/editor/jobs", content=json.dumps({}), headers=headers())
    assert r.status_code == 422 and r.json()["field"] == "draft"  # a handler, not the 404
    r = c.post("/api/editor/drafts/d20261222T120000-abcdef/revisions/1/challenge",
               content=json.dumps({"run": RUN}), headers=headers())  # fmt: skip
    assert r.status_code == 404 and "초안" in r.json()["error"]


def test_the_frozen_copy_has_no_yaml_from_the_client(ctx, soft):
    r = ctx.post_jobs(soft)
    frozen = read_yaml(ctx.frozen(r.json()["job"]["id"]))
    assert {k: v for k, v in frozen.items() if k != "confirmation"} == yaml.safe_load(
        ctx.rev_path.read_text())  # fmt: skip


@pytest.mark.parametrize("error", [OSError("disk full"), RuntimeError("wrong thread")])
def test_a_queue_that_cannot_take_the_job_answers_korean_json_and_leaves_no_folder(
    ctx, soft, monkeypatch, error
):
    """`Jobs.enqueue` failing after the frozen copy was written (a full disk under the record, a
    call off the loop's thread) is a Korean JSON 500 with no field, and the confirmed folder is
    removed: no job folder is left without a record."""

    def broken(frozen):
        raise error

    monkeypatch.setattr(ctx.jobs, "enqueue", broken)
    r = ctx.post_jobs(soft)
    assert r.status_code == 500, r.text
    body = r.json()
    assert body["field"] is None and "작업" in body["error"]
    assert re.search("[가-힣]", body["error"]) and str(error) in body["error"]
    assert ctx.job_dirs() == [] and ctx.record_lines() == []


def test_a_job_recorded_before_its_view_failed_keeps_its_folder(ctx, soft, monkeypatch):
    """`enqueue` records the job and then fails building its view (the final `get`): the job is
    in the queue, so its frozen copy stays, and the 500 says it was queued, not that it failed."""
    real_get = ctx.jobs.get
    calls = {"n": 0}

    def get_fails(jid):
        calls["n"] += 1
        raise OSError("log unreadable")

    monkeypatch.setattr(ctx.jobs, "get", get_fails)
    r = ctx.post_jobs(soft)
    assert r.status_code == 500, r.text
    body = r.json()
    assert body["field"] is None and "대기열에 들어갔" in body["error"], body
    (jid,) = ctx.job_dirs()
    assert ctx.frozen(jid).is_file() and calls["n"] >= 1
    assert json.loads(ctx.record_lines()[-1])["state"] == "queued"
    monkeypatch.setattr(ctx.jobs, "get", real_get)
    assert ctx.jobs.get(jid)["state"] == "queued"
