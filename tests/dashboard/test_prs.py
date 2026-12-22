"""PRs: gh output parsed, cached for the ttl, failures soft."""

import json

from dashboard.prs import PrCache, gh_args, parse

RAW = json.dumps([
    {"number": 19, "title": "docs(spec): x", "state": "OPEN", "isDraft": False,
     "headRefName": "p0/task-spec-c", "baseRefName": "main", "url": "https://x/19",
     "updatedAt": "2026-12-20T15:38:45Z", "mergedAt": None, "author": {"login": "someone"}},
    {"number": 18, "title": "feat: y", "state": "MERGED", "isDraft": False,
     "headRefName": "p0/task-18", "baseRefName": "main", "url": "https://x/18",
     "updatedAt": "2026-12-20T15:25:55Z", "mergedAt": "2026-12-20T15:25:55Z", "author": {}},
    {"number": 20, "title": "wip", "state": "OPEN", "isDraft": True},
])  # fmt: skip


def test_args_are_fixed_and_read_only():
    args = gh_args("owner/repo", 30)
    assert args[:3] == ["gh", "pr", "list"] and args[-2:] == ["--repo", "owner/repo"]


def test_parse():
    items = parse(RAW)
    assert [i["state"] for i in items] == ["open", "merged", "draft"]
    assert items[0]["author"] == "someone" and items[1]["author"] is None


def test_cache_and_ttl():
    calls, now = [], [1000.0]
    cache = PrCache("o/r", runner=lambda a: calls.append(a) or RAW, clock=lambda: now[0], ttl=60)
    first = cache.get()
    assert first["ok"] and not first["cached"] and len(first["prs"]) == 3
    now[0] += 30
    assert cache.get()["cached"] is True and len(calls) == 1
    now[0] += 31
    assert cache.get()["cached"] is False and len(calls) == 2


def test_failure_is_soft_and_not_served_stale():
    state = {"fail": False}

    def runner(args):
        if state["fail"]:
            raise RuntimeError("gh: not logged in")
        return RAW

    now = [0.0]
    cache = PrCache(None, runner=runner, clock=lambda: now[0], ttl=60)
    assert cache.get()["ok"]
    state["fail"], now[0] = True, 61.0
    out = cache.get()
    assert out["ok"] is False and out["prs"] is None and "not logged in" in out["error"]


def test_missing_gh_binary_is_soft():
    def runner(args):
        raise FileNotFoundError("gh")

    out = PrCache(None, runner=runner).get()
    assert out["ok"] is False and "FileNotFoundError" in out["error"]
