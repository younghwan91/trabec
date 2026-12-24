"""A small lab in which everything that can be wrong with a record is wrong at once. Every source
answers with strict JSON, says what it lacks, and still has every good record: no view is lost to
one bad value or name (budget 16 of round nine). A second refresh opens no file (budget 4).
Needs the `dashboard` extra."""

import contextlib
import hashlib
import json
import os
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

pytest.importorskip("starlette")

from starlette.testclient import TestClient  # noqa: E402

from dashboard.app import build  # noqa: E402
from dashboard.config import parse  # noqa: E402
from dashboard.files import MAX_READ_BYTES, MAX_YAML_BYTES  # noqa: E402
from dashboard.prs import PrCache  # noqa: E402
from dashboard.service import SOURCES, Service  # noqa: E402
from dashboard.state import load_example  # noqa: E402

from .conftest import LIVE_NOW, write_live  # noqa: E402
from .lab_files import opened, settle  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
SCENE = (REPO / "problems" / "scenes" / "cantilever.yaml").read_text()
EUC_KR = os.fsdecode("설계".encode("euc-kr"))
SHOWN = "\ufffd"  # what stands for a byte that is no text
DEEP = "[" * 100_000
NAMES = ["a b.png", "q\"uo'te.png", "100%.png", "%2e%2e.png", "hash#1.png", "q?x=1.png",
         "한글 이름.png", "x" * 250 + ".png", "new\nline.png", "semi;colon&amp.png", "<b>.png",
         "back\\slash.png"]  # fmt: skip


def service(root: Path, **more) -> Service:
    config = parse(
        {
            "paths": {
                "roots": [str(root / "roots" / "*")],
                "ledger": [str(root / "roots/wt-a/docs/ledger.md")],
                "state": str(root / "state.json"),
            }
        }
    )
    config = type(config)(**{**vars(config), "scan_ttl_seconds": 0.0})
    return Service(config, prs=PrCache(None, runner=lambda a: "[]"), clock=lambda: LIVE_NOW, **more)


def no_constant(name):
    raise AssertionError(f"{name} is no JSON")


def ask(root: Path) -> dict[str, dict]:
    """Every source at once, as the page asks; each has to answer 200 with strict JSON."""
    with TestClient(build(service(root)), raise_server_exceptions=False) as client:
        with ThreadPoolExecutor(len(SOURCES)) as pool:
            got = dict(
                zip(SOURCES, pool.map(lambda k: client.get(f"/api/{k}"), SOURCES), strict=False)
            )
    assert {k: r.status_code for k, r in got.items()} == dict.fromkeys(SOURCES, 200)
    return {
        k: json.loads(r.content.decode("utf-8"), parse_constant=no_constant) for k, r in got.items()
    }


def put(path: Path, text: str | bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode() if isinstance(text, str) else text)
    return path


def scene(n: int) -> str:
    return SCENE.replace("name: ", f"name: s{n} ", 1) + f"\n# {n}\n"


@pytest.fixture
def lab(tree, lives):
    """The fixture tree with live runs, scenes and a state file: nothing is wrong with it."""
    a = tree / "roots" / "wt-a"
    put(a / "build/scenes/good.yaml", scene(0))
    put(tree / "state.json", json.dumps(load_example()))
    return tree


GOOD = "t8r5-drone-h6-gpu-20261220T150126Z"  # a batch of the fixture tree
SUMMARY = '{"cases": 1, "usd": 0.01}'


def damage(tree: Path) -> dict[str, list[str]]:
    """Fill a third root with all that is odd. Returns {source: what its lines have to name}."""
    c = tree / "roots" / "wt-c"
    good = tree / f"roots/wt-a/build/modal/{GOOD}"
    want: dict[str, list[str]] = {k: [] for k in SOURCES}

    def batch(name, summary=SUMMARY, case=None, history=None, final=None, **lacks):
        d = c / "build/modal" / f"{name}-20261224T000000Z"
        shutil.copytree(good, d)
        if summary != SUMMARY or case is not None:
            put(d / "summary.json", summary)
        if case is not None:
            put(d / "case-00.json", case)
        if history is not None:
            put(d / "case-00/run/history.json", history)
        if final is not None:
            put(d / "case-00/run/final.json", final)
        for source, file in lacks.items():
            want[source].append(f"{d.name}/{file}" if file else d.name)

    huge, odd = "1" * 400, '{"J": %s, "J0": 2.0, "iteration": %s}'
    case = (good / "case-00.json").read_text()
    for k, n in enumerate(["NaN", "Infinity", "1e999", huge]):
        batch(f"history{k}", history=f"[{odd % (1.0, 0)}, {odd % (n, 1)}]",
              runs="case-00.json, history.json")  # fmt: skip
        batch(f"iteration{k}", history=f"[{odd % (1.0, 0)}, {odd % (0.5, n)}]",
              runs="case-00.json, history.json")  # fmt: skip
        batch(f"final{k}", final=f'{{"overall": {{"J": {n}, "mean": {n}}}}}',
              runs="case-00.json, final.json")  # fmt: skip
        batch(f"case{k}", case=case.rstrip().rstrip("}") + f', "wall_seconds": {n}}}',
              runs="case-00.json")  # fmt: skip
        batch(f"usd{k}", summary=f'{{"cases": 1, "usd": {n}, "worst_case_usd": {n}}}',
              spend="summary.json")  # fmt: skip
    batch("half-summary", summary='{"cases": 1, "usd": 0.0', spend="summary.json",
          runs="summary.json")  # fmt: skip
    batch("half-case", case='{"args": ["p0", "ru', runs="case-00.json")
    batch("half-history", history='[{"J": 1.0, "J0"', runs="case-00.json, history.json")
    batch("deep-case", case=DEEP, runs="case-00.json")
    batch("deep-final", final=DEEP, runs="case-00.json, final.json")
    batch("deep-closed", final="[" * 150 + "]" * 150, runs="case-00.json, final.json")
    batch("deep-summary", summary=DEEP, spend="summary.json", runs="summary.json")
    batch("odd-text", case=case.rstrip().rstrip("}") + ', "note": "\\ud800"}')
    batch("odd-kinds", summary='{"cases": "x", "usd": 0.01, "gpu": [1], "started": 1e300}',
          history='{"rows": [1, null, {"J": "x"}]}', final="[]")  # fmt: skip
    batch("large", runs="case-00.json, history.json")
    with (c / "build/modal/large-20261224T000000Z/case-00/run/history.json").open("wb") as f:
        f.truncate(MAX_READ_BYTES + 1)
    shutil.copytree(good, c / "build/modal" / f"{EUC_KR}-20261224T000000Z")
    for source in ("runs", "spend"):
        want[source].append(f"wt-c/{SHOWN}")

    deep_line = '{"out_dir": "deep", "usd": ' + DEEP
    spend = [f'{{"out_dir": "n{k}", "usd": {n}}}' for k, n in enumerate(["NaN", "1e999", huge])]
    spend += [deep_line, '{"out_dir": "\\ud800", "usd": 0.01}', "[1]", "{half",
              '{"out_dir": "cpu", "usd": 0.01, "cpu": NaN, "date": 5, "gpu": {}}']  # fmt: skip
    put(c / "build/modal/spend.jsonl", "\n".join(spend) + "\n")
    want["spend"] += [f"spend.jsonl line {k}" for k in (1, 2, 3, 4, 6, 7, 8)]

    q4 = json.loads((tree / "roots/wt-a/build/examples/cantilever/q4.json").read_text())
    for name, text in {
        "nan": json.dumps({**q4, "options": {"h_mm": float("nan")}}),
        "deep": DEEP,
        "half": '{"rule": ',
        "list": "[1]",
    }.items():
        put(c / f"build/q-{name}/q4.json", text)
        want["verdicts"].append(f"q-{name}/q4.json")
    put(c / "build/q-kinds/q4.json", '{"rule": 5, "results": [1, {"sigmas": {"15": 3}}]}')
    put(c / f"build/{EUC_KR}/q4.json", json.dumps(q4))
    put(c / f"build/{EUC_KR}/s.yaml", scene(1))
    put(c / f"build/{EUC_KR}/그림.png", b"in a folder without a name")
    for source in ("verdicts", "scenes", "media"):
        want[source].append(f"wt-c/build/{SHOWN}")

    for name, text in {
        "broken": SCENE + "\na: [1, 2\n",
        "tab": SCENE + "\na:\n\tb: 1\n",
        "deep": SCENE + "\nnotes: " + "[" * 3000 + "]" * 3000 + "\n",
        "no-text": SCENE.encode() + b"\n\x07\n",
    }.items():
        put(c / f"build/scenes/{name}.yaml", text)
        want["scenes"].append(f"scenes/{name}.yaml")
    with put(c / "build/scenes/large.yaml", SCENE).open("ab") as f:
        f.truncate(MAX_YAML_BYTES + 1)
    want["scenes"].append("scenes/large.yaml")
    put(c / "build/scenes/values.yaml", scene(2) + 'x: .nan\ny: .inf\nz: "\\ud800"\n')
    with put(c / "build/scenes/no-scene.yaml", "a: 1\n").open("ab") as f:
        f.truncate(MAX_YAML_BYTES + 1)  # none of ours: no line

    for k, name in enumerate([*NAMES, f"{EUC_KR}.png"]):
        put(c / "build/odd" / name, f"picture {k}")
    want["media"].append(f"build/odd/{SHOWN}")
    os.utime(put(c / "build/late/late.png", b"late"), (9e15, 9e15))
    put(c / "build/clip/clip.webm", b"clip")
    put(c / "build/clip/clip.provenance.json", DEEP)
    put(c / "build/clip2/clip.webm", b"clip2")
    put(c / "build/clip2/clip.provenance.json", '{"problem": NaN, "run": {"path": 1e999}}')
    put(c / "build/rec/final.npz", b"no archive")
    put(c / "build/rec/final.png", b"rec")

    live = write_live(c / "build/live-deep", t=LIVE_NOW - 1)
    put(live / "frame.json", DEEP)
    want["live"].append("live-deep/live/frame.json")
    live = write_live(c / "build/live-nan", t=LIVE_NOW - 1)
    frame = json.loads((live / "frame.json").read_text())
    put(live / "frame.json", json.dumps({**frame, "step": float("nan"), "updated_at": 10**400}))
    want["live"].append("live-nan/live/frame.json")
    write_live(c / f"build/{EUC_KR}", t=LIVE_NOW - 1)
    want["live"].append(f"wt-c/build/{SHOWN}")
    for d in ("live-deep", "live-nan", EUC_KR):
        for p in (c / "build" / d / "live").iterdir():
            os.utime(p, (LIVE_NOW - 1, LIVE_NOW - 1))

    os.symlink("loop", c / "build/loop")
    os.symlink("/etc", c / "build/etc")
    os.symlink(c / "build", c / "build/again")
    os.symlink("/etc/passwd", c / "build/passwd.png")
    os.symlink("nowhere", c / "build/gone.yaml")
    return want


def lines_of(source: str, body: dict) -> list[str]:
    keys = ("errors", "warnings", "unlisted_errors")
    return [line for k in keys for line in body.get(k) or []]


def rows_of(source: str, body: dict) -> dict[str, dict]:
    """{name: row} of the records a source lists, without what one record says of the others."""
    if source == "runs":
        return {r["id"]: r for r in body["runs"]}
    if source == "spend":
        return {r["out_dir"]: r for r in [*body["entries"], *body["unlisted"]]}
    if source == "verdicts":
        rows = [r for v in body["verdicts"] for r in [v.get("latest"), *(v.get("results") or [])]]
        return {f"{r['root']}/{r['path']}": r for r in rows if r}
    if source == "media":
        runs = [r for p in body["projects"] for r in p["runs"]]
        return {i["url"]: i for r in runs for i in r["items"]}
    if source == "scenes":
        return {f"{s['root']}/{s['path']}": s for s in body["scenes"]}
    if source == "live":
        return {r["id"]: r for r in body["live"]}
    return {source: body.get("data")}


def test_every_source_answers_names_what_it_lacks_and_keeps_the_good_records(lab):
    before = ask(lab)
    assert not [e for k, b in before.items() for e in lines_of(k, b) if "wt-c" in e]
    want = damage(lab)
    after = ask(lab)
    for source in SOURCES:
        lines = lines_of(source, after[source])
        for name in want[source]:
            assert any(name in e.split(": ")[0] for e in lines), (source, name, lines)
        for line in lines:
            line.encode()
        kind = "파일" if source == "media" else "폴더"
        assert any(SHOWN in e and f"{kind} 이름" in e for e in lines) == bool(want[source]), source
        good, now = rows_of(source, before[source]), rows_of(source, after[source])
        assert good or source in ("prs",), source
        assert {k: now.get(k) for k in good} == good, source


def test_the_page_can_ask_for_every_picture_whatever_its_name(lab):
    damage(lab)
    with TestClient(build(service(lab)), raise_server_exceptions=False) as client:
        body = client.get("/api/media").json()
        urls = [u for u in rows_of("media", body) if "/build/odd/" in u]
        assert len(urls) == len(NAMES)
        for url in urls:
            # the route of /files/ takes no line break, and this client undoes %25 twice
            if "%0A" not in url and "%252e" not in url:
                assert client.get(url).status_code == 200, url


def test_a_run_with_a_number_that_is_none_is_listed_with_the_rest_of_its_record(lab):
    damage(lab)
    runs = rows_of("runs", ask(lab)["runs"])
    r = runs["wt-c/history0-20261224T000000Z/case-00"]
    assert r["curve"] and r["example"] == "drone_frame" and r["gpu"] == "T4"


@pytest.mark.parametrize("text", ["{half", DEEP, "[1]", "NaN", '{"schema": "x", "lanes": 1e999}'])
def test_a_state_file_that_cannot_be_read_says_so(lab, text):
    put(lab / "state.json", text)
    state = ask(lab)["state"]
    assert state["ok"] is False and state["data"] is None and state["errors"]


def test_one_bad_value_in_the_state_file_costs_that_value(lab):
    doc = load_example()
    good = ask(lab)["state"]["data"]
    doc["note"] = "a\ud800b"
    doc["lanes"] = [*doc["lanes"], {**doc["lanes"][0], "id": "odd", "updated_at": float("nan")}]
    put(lab / "state.json", json.dumps(doc))
    state = ask(lab)["state"]
    assert state["ok"] is True and state["warnings"]
    assert [x for x in state["data"]["lanes"] if x["id"] != "odd"] == good["lanes"]


# ---- folders that cannot be entered --------------------------------------------------------------
@contextlib.contextmanager
def closed(*folders: Path):
    for p in folders:
        p.chmod(0)
    try:
        yield
    finally:
        for p in folders:
            p.chmod(0o755)


@pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0, reason="root reads a chmod-0 folder anyway"
)
def test_a_folder_no_one_may_enter_is_one_line_in_each_list_that_lacks_it(lab):
    a = lab / "roots/wt-a/build"
    put(a / "shut/x.png", b"x")
    before = ask(lab)
    with closed(a / "shut"):
        after = ask(lab)
    for source in ("media", "scenes", "verdicts", "live", "runs"):
        lines = [e for e in lines_of(source, after[source]) if "build/shut" in e]
        assert len(lines) == 1 and "폴더를 열지 못했습니다" in lines[0], (source, lines)
        good = {k: v for k, v in rows_of(source, before[source]).items() if "/shut/" not in k}
        assert {k: rows_of(source, after[source]).get(k) for k in good} == good
    with closed(a / "modal"):
        after = ask(lab)
    for source in ("runs", "spend"):
        assert any("build/modal" in e for e in lines_of(source, after[source])), source
    assert "wt-a/build/local/run1/history.json" in rows_of("runs", after["runs"])


# ---- a second refresh ----------------------------------------------------------------------------
def scan_all(s: Service) -> dict:
    return {k: getattr(s, k)() for k in SOURCES if k != "prs"}


def test_a_refresh_opens_no_file_that_has_not_changed(lab):
    damage(lab)
    settle()
    s = service(lab)
    with opened(lab) as first:
        before = scan_all(s)
    assert first
    with opened(lab) as again:
        after = scan_all(s)
    assert again == [] and after == before


def test_a_refresh_opens_the_one_file_that_has_changed(lab):
    s = service(lab)
    settle()
    scan_all(s)
    history = (
        lab / "roots/wt-a/build/modal/t8r5-drone-h6-gpu-20261220T150126Z/case-00/run/history.json"
    )
    rows = json.loads(history.read_text())
    st = history.stat()
    text = json.dumps(rows[:-1] if isinstance(rows, list) else {**rows, "rows": rows["rows"][:-1]})
    history.write_text(text.ljust(st.st_size))  # as long as before, and with the same time
    os.utime(history, ns=(st.st_atime_ns, st.st_mtime_ns))
    settle()
    before = rows_of("runs", s.runs())
    with opened(lab) as seen:
        again = rows_of("runs", s.runs())
        s.media(), s.verdicts(), s.scenes(), s.spend()
    assert again == before and set(seen) <= {str(history)}


def test_scans_at_the_same_time_give_what_one_gives(lab):
    damage(lab)
    settle()
    alone = scan_all(service(lab))
    s = service(lab)
    names = [k for k in SOURCES if k != "prs"] * 4
    makes = {k: getattr(s, f"_make_{k}") for k in set(names) - {"media"}}
    names = [k for k in names if k != "media"]  # its hash cache is of one scan at a time
    with ThreadPoolExecutor(8) as pool:
        got = list(pool.map(lambda k: (k, makes[k]()), names))
    for k, body in got:
        assert body == alone[k], k


def digest(body) -> str:
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def test_nobody_changes_a_kept_value(lab):
    """What one scan has handed out stays as it was while the next ones work with it."""
    s = service(lab)
    settle()
    first = scan_all(s)
    was = {k: digest(v) for k, v in first.items()}
    for _ in range(3):
        scan_all(s)
    assert {k: digest(v) for k, v in first.items()} == was
