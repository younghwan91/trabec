"""What the studio's page needs of the server besides the routes' own work (test_app.py): the
factors of a scene's cases, the numbers of a refused cell size and the content security policy."""

from __future__ import annotations

import base64
import hashlib
import re
import sys

import pytest

pytest.importorskip("starlette")

from starlette.testclient import TestClient  # noqa: E402

from dashboard.studio.app import WEB, create_app  # noqa: E402
from dashboard.studio.scenes import case_factors  # noqa: E402
from tests.dashboard.studio.page_server import checkout  # noqa: E402

BASE = "http://127.0.0.1:4770"


@pytest.fixture
def client(tmp_path):
    app = create_app(checkout(tmp_path), (sys.executable, "-c", "raise SystemExit(9)"))
    with TestClient(app, base_url=BASE, headers={"origin": BASE}) as client:
        yield client


def new_draft(client, example: str) -> dict:
    r = client.post("/api/drafts", json={"example": example})
    assert r.status_code == 201
    return r.json()


# ---- the factors of the cases ----------------------------------------------------------------


def test_a_draft_names_the_factors_its_cases_use(client):
    factors = new_draft(client, "drone_frame")["factors"]
    assert factors["loads.thrust_0"] == [1.6, 15.0]
    assert factors["loads.thrust_3"] == [1.6]
    assert factors["loads.foot_2"] == [26.0]  # in a scenario
    assert factors["loads.yaw"] == [150.0]  # the couple, which the form only lists
    assert not [f for f in factors if "crash" in f]  # read at its own size


@pytest.mark.parametrize(
    ("example", "factors"),
    [("cantilever", {}), ("heat_sink", {}), ("heated_bracket", {"loads.heat": [0.5, 1.0, 2.0]})],
)
def test_a_load_used_as_it_is_has_no_factor(client, example, factors):
    assert new_draft(client, example)["factors"] == factors


def test_the_factors_are_those_of_the_newest_revision(client):
    draft = new_draft(client, "drone_frame")
    form = draft["form"]
    del form["loads"]["thrust_0"]
    url = f"/api/drafts/{draft['id']}"
    r = client.post(f"{url}/revisions", json={"base_rev": 1, "form": form})
    assert r.status_code == 201
    assert "loads.thrust_0" not in client.get(url).json()["factors"]


def test_factors_are_sorted_and_each_named_once():
    mean = [{"a": 3, "b": 1}, {"a": 0.5, "b": -1.0}, {"a": "3", "b": 0}]
    raw = {"cases": {"x": {"mean": mean[0]}, "y": {"scenarios": [{"mean": m} for m in mean[1:]]}}}
    assert case_factors(raw) == {"loads.a": [0.5, 3.0], "loads.b": [-1.0, 1.0]}


def test_a_direction_case_uses_its_load_as_it_is():
    swing = {"direction": {"load": "a", "plane": "xy", "sigma_deg": 30.0}}
    assert case_factors({"cases": {"swing": swing}}) == {}
    both = {"swing": swing, "push": {"mean": {"a": 2.0, "b": 1.0}}}
    assert case_factors({"cases": both}) == {"loads.a": [1.0, 2.0]}


def test_a_couple_comes_with_its_moment(client):
    assert new_draft(client, "drone_frame")["moments_Nmm"] == {"loads.yaw": 1.0}
    assert new_draft(client, "cantilever")["moments_Nmm"] == {}


@pytest.mark.parametrize("cases", [None, [], {"x": 1}, {"x": {"mean": {"a": "many"}}},
                                   {"x": {"scenarios": 3}}, {"x": {"scenarios": [None]}},
                                   {"x": {"direction": 3}}, {"x": {"direction": {"load": [1]}}}])  # fmt: skip  # noqa: E501
def test_cases_that_cannot_be_read_have_no_factors(cases):
    """The engine says what is wrong with them; the draft is still shown."""
    assert case_factors({"cases": cases}) == {}


# ---- a cell size over the limit --------------------------------------------------------------


def test_too_many_cells_come_with_their_numbers(client):
    id = new_draft(client, "cantilever")["id"]
    r = client.post(f"/api/drafts/{id}/revisions/1/preview", json={"h_mm": 0.1})
    error = r.json()["error"]
    assert r.status_code == 422 and error["field"] == "h_mm"
    assert (error["cells"], error["limit"], error["fits_mm"]) == (24_000_000, 200_000, 1.0)
    r = client.post(f"/api/drafts/{id}/revisions/1/preview", json={"h_mm": 2.7})
    error = r.json()["error"]
    assert "fits_mm" not in error
    assert error["en"].startswith("the cell size must") and error["ko"].startswith("셀 크기는")


# ---- the content security policy -------------------------------------------------------------


def policy(client, path: str) -> dict[str, set[str]]:
    said = client.get(path).headers["content-security-policy"]
    parts = [p.split() for p in said.split(";") if p.strip()]
    return {name: set(rest) for name, *rest in parts}


@pytest.mark.parametrize("path", ["/", "/main.js", "/api/studio", "/no-such"])
def test_every_answer_has_the_policy(client, path):
    got = policy(client, path)
    assert got["default-src"] == {"'self'"}
    for none in ("object-src", "base-uri", "frame-ancestors", "form-action"):
        assert got[none] == {"'none'"}
    every = set().union(*got.values())
    assert not {"'unsafe-eval'", "'unsafe-inline'", "*"} & every
    assert not [s for s in every if "//" in s or s.startswith(("http", "ws"))]


def test_only_the_pages_own_inline_scripts_are_allowed(client):
    page = (WEB / "index.html").read_text(encoding="utf-8")
    inline = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", page, re.S)
    assert len(inline) == 2
    hashes = {base64.b64encode(hashlib.sha256(s.encode()).digest()).decode() for s in inline}
    assert policy(client, "/")["script-src"] == {"'self'", *(f"'sha256-{h}'" for h in hashes)}
