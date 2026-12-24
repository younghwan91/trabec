"""The gallery's pure helpers (dashboard/web/media.js and lightbox.js) run under node: a run's short
name, the filters, which picture a comparison starts with, the zoom and the address of a picture.
Skipped without node."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from dashboard.media import _version_key

WEB = Path(__file__).resolve().parents[2] / "dashboard" / "web"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="needs node")


def _js(expr: str):
    """`expr` evaluated beside every top-level gallery*/lb* function of the two scripts."""
    src = (WEB / "media.js").read_text() + (WEB / "lightbox.js").read_text()
    decls = re.findall(
        r"^function (?:gallery|plateWords|lb(?:Zoom|Clamp|Ids)\().*?^\}$", src, re.M | re.S
    )
    consts = r"galleryBase|plateWhy|LB_MAX|LB_SEEK|lbSwipes|GALLERY_\w+"
    decls += re.findall(rf"^const (?:{consts}) = .*?;(?= *//|$)", src, re.M)
    code = "\n".join(decls) + f"\nconsole.log(JSON.stringify({expr}));"
    out = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def entry(path: str, run: str = "a", state: str = "unknown", kind: str = "design") -> dict:
    media = "image" if path.endswith(".png") else "video"
    return {"m": {"id": f"{run}/{path}", "root": "lab", "path": f"build/{run}/{path}",
                  "kind": kind, "media": media},
            "r": {"worktree": "lab", "folder": f"build/{run}"}, "v": state, "k": kind}  # fmt: skip


def test_a_picture_of_conditions_or_without_a_run_is_no_design():
    """The API calls every plain picture a design; the page tells the sketches of conditions and the
    pictures nobody's run wrote apart, by the file's name, its folder and its run."""
    files = [
        ("build/edits/batch2/e_truck.edit.png", "design", False, "cond"),
        ("build/modal/x/case-00/run/part.edit.png", "design", True, "cond"),  # wherever it lies
        ("build/photo/wrench/outline.png", "design", False, "cond"),
        ("build/scene-confirm/hot1/view.png", "design", False, "cond"),
        ("build/modal/x/case-00/run/design.png", "design", True, "design"),
        ("build/modal/x/case-00/run/comparison.png", "design", True, "design"),
        ("build/local/design.png", "design", False, "design"),  # the run list may be missing
        ("build/dashboard/enroll.png", "design", False, "other"),
        ("build/modal/x/loss.png", "graph", True, "graph"),
    ]
    got = _js(
        f"{json.dumps(files)}.map(([path, kind, run]) => "
        "galleryClass({ path, kind, media: 'image', project_from: 'none' }, run))"
    )
    assert got == [f[3] for f in files]
    movie = "{ path: 'build/edits/a.mp4', kind: 'video', media: 'video' }"
    assert _js(f"galleryClass({movie}, false)") == "video"
    named = "{ path: 'build/x/y.png', kind: 'design', media: 'image', project_from: 'name' }"
    assert _js(f"galleryClass({named}, false)") == "design"


def test_only_the_runs_own_figures_are_cut_to_the_part():
    """R10-01: design.png and reference.png show one shape from two sides, comparison.png the
    reference and the design. Films, conditions, graphs and pictures of unknown make stay whole."""
    files = [("run/design.png", "design"), ("run/reference.png", "design"),
             ("run/comparison.png", "design"), ("run/design.png", "cond"),
             ("a/stress.png", "design"),
             ("print/my_comparison.png", "other"), ("run/comparison.png", "graph")]  # fmt: skip
    ask = "([p, k]) => galleryPlots({ path: p, media: 'image' }, k)"
    got = _js(f"{json.dumps(files)}.map({ask})")
    assert got == ["part", "part", "pair", None, None, None, None]
    film = "galleryPlots({ path: 'run/design.png', media: 'video' }, 'design')"
    assert _js(film) is None


def test_the_words_on_the_halves_stand_only_on_a_cut_pair():
    """Where the cut found nothing the figure's own titles are there; a lost picture has no halves.
    The full-size view and the comparison never cut (they take galleryPlate, not partPicture)."""
    css = (WEB / "css" / "gallery.css").read_text()
    rule = next(r for r in css.splitlines() if ".g-halves { display: none; }" in r)
    assert ":not(:has(> .part-pic.cut > .part-two))" in rule and "[data-lost]" in rule
    assert "partPicture" not in (WEB / "lightbox.js").read_text()
    cut = (WEB / "media.js").read_text()
    assert cut.count("partPicture(") == 1 and "verChipFor(m, saidAbove(e))" in cut  # never dropped


def test_verified_designs_come_first_and_conditions_after_every_run():
    groups = [
        [entry("a.png", kind="design"), entry("design.png", state="fem", kind="design")],
        [entry("design.png", state="unconverged")],
        [entry("m.mp4", kind="video")],
        [entry("m.mp4", kind="video", state="fem_final")],  # a video is no verified design
        [entry("x.edit.png", kind="cond")],
        [entry("y.png", kind="other")],
        [entry("loss.png", kind="graph")],
    ]
    got = _js(f"{json.dumps(groups)}.map(galleryPart)")
    assert got == ["fem", "design", "video", "video", "cond", "other", "design"]


def test_a_run_is_named_by_the_segment_that_tells_it_apart():
    folders = {
        "build/modal/drone-h3-20261222T082504Z/case-00/run": ["drone-h3", "modal · case-00/run"],
        "build/modal/t10-h6-20261220T140636Z/case-00/drone_h6": [
            "t10-h6",
            "modal · case-00/drone_h6",
        ],
        "build/edits/batch2": ["batch2", "edits"],
        "build/photo/wrench/run1_refused": ["run1_refused", "photo/wrench"],
        "build": ["build", ""],
    }
    got = _js(f"{json.dumps(list(folders))}.map(f => Object.values(galleryRunName(f)))")
    assert got == list(folders.values())


def test_older_versions_are_matched_as_the_server_groups_them():
    """galleryFigure mirrors media.py's _version_key: the page offers a comparison with an older
    version only of the same figure."""
    names = ["design.png", "design_v2.png", "design (1).png", "design-20261220T1500.png",
             "a_old_v3.png", "design.webm", "v2.png", "reference.png", "x.prev.png"]  # fmt: skip
    got = _js(f"{json.dumps(names)}.map(n => galleryFigure('build/r/' + n))")
    assert got == [_version_key("build/r/" + n)[1] for n in names]


def test_filters_narrow_by_kind_state_folder_and_every_word():
    items = [entry("design.png", "modal/x", "fem"), entry("loss.png", "modal/x", kind="graph"),
             entry("design.png", "edits/y", "unconverged")]  # fmt: skip
    base = {"kind": "all", "ver": "all", "place": "all", "q": ""}
    cases = [{}, {"kind": "graph"}, {"ver": "fem"}, {"place": "lab|edits"}, {"q": "Design x"},
             {"q": "design z"}]  # fmt: skip
    got = _js(f"{json.dumps([base | c for c in cases])}.map(f => {json.dumps(items)}"
              ".map((e, i) => galleryPass(e, f) ? i : -1).filter(i => i >= 0))")  # fmt: skip
    assert got == [[0, 1, 2], [1], [0], [2], [0], []]


def test_a_comparison_starts_with_the_likeliest_partner():
    """The older version, else the same figure of the next run, then of a run above, else the
    nearest picture; never a video or the picture itself."""
    expr = """(() => {
      const a = {}, b = {}, c = {}, media = n => n.endsWith(".png") ? "image" : "video";
      const e = (r, n) => ({ r, m: { id: Math.random(), path: "build/r/" + n, media: media(n) } });
      const L = [e(a, "design.png"), e(a, "reference.png"), e(b, "run.mp4"),
        e(b, "design_v2.png"), e(c, "loss.png")];
      const old = e(a, "design_v1.png");
      const at = (i, o) => {
        const p = galleryPartner(L, i, o);
        return p === old ? "old" : L.indexOf(p);
      };
      return [at(0, [old]), at(0, []), at(3, []), at(4, []), galleryPartner([L[0], L[2]], 0, [])];
    })()"""
    assert _js(expr) == ["old", 3, 0, 3, None]


def test_zoom_keeps_the_point_under_the_pointer_and_the_picture_in_sight():
    v = _js("lbZoom({ s: 1, x: 0, y: 0 }, 2, 100, -50)")
    assert v == {"s": 2, "x": -100, "y": 50}  # the point 100, -50 has not moved
    assert _js("lbZoom({ s: 2, x: 0, y: 0 }, 0.1, 0, 0).s") == 1  # never smaller than fitted
    assert _js("lbZoom({ s: 10, x: 0, y: 0 }, 9, 0, 0).s") == 16
    # 800 x 400 fitted into 800 x 600, at 2x: 400 px to spare sideways, 100 px up and down
    assert _js("lbClamp({ s: 2, x: 999, y: -999 }, 800, 400, 800, 600)") == {
        "s": 2,
        "x": 400,
        "y": -100,
    }
    assert _js("lbClamp({ s: 1, x: 5, y: 5 }, 800, 400, 800, 600)") == {"s": 1, "x": 0, "y": 0}


def test_an_address_names_one_picture_or_two():
    a, b = "0123456789abcdef", "f" * 32
    hashes = [f"#/gallery/{a}", f"#/gallery/{a}~{b}", "#/gallery", "#/gallery/../x", f"#/runs/{a}"]
    assert _js(f"{json.dumps(hashes)}.map(lbIds)") == [[a], [a, b], None, None, None]


def test_a_swipe_turns_the_page_over_a_film_too():
    """R3-08: the swipe died at the first video. Only the strip where the film's own controls lie
    keeps it: there a finger seeks."""
    box = "{ top: 100, bottom: 600 }"
    assert _js(f"[120, 500, 540].map(y => lbSwipes(true, y, {box}))") == [True, True, False]
    assert _js(f"lbSwipes(false, 590, {box})") is True  # a picture has no such strip


def test_a_picture_has_one_name_with_its_run_folder_and_state():
    """R4-24: pictures of two runs of one problem differ by the folder, and no result is one in the
    name. The tile, the strip, the film, the picture and what is said all take the one name."""
    media, box = ((WEB / n).read_text() for n in ("media.js", "lightbox.js"))
    name = re.search(r"window\.galleryName = .*?\n  \};", media, re.S).group(0)
    assert "runName(e.run)" in name and "VER[verOf(e.m)]" in name
    assert media.count('"aria-label": galleryName(') == 2  # the picture and its [비교]
    for use in ('attrs: { "aria-label": galleryName(e)', "alt: galleryName(e)",
                "said(galleryName(entry))", "LB.on.map(galleryName)"):  # fmt: skip
        assert use in box, use


def test_a_picture_is_called_deleted_only_after_a_404():
    """R8-08: an error of the server or no answer leaves the file unknown and is tried again; only
    a file that came and is no picture is called broken."""
    got = _js("[[404], [500], [0], [200], [200, true], [500, true]].map(a => plateWhy(...a))")
    assert got == ["gone", "down", "down", "down", "bad", "down"]
    words = _js("['gone', 'down', 'bad'].map(w => plateWords(w, false).join(' '))")
    assert [("지워" in w, "다시 시도" in w) for w in words] == [
        (True, False), (False, True), (False, False)]  # fmt: skip
    assert _js("plateWords('gone', true)")[0].startswith("영상")


def test_a_run_folder_names_a_picture_without_the_run_list():
    """R8-24: two parts tell the runs apart, without the case and the time stamp."""
    folders = {"build/photo/wrench/run": "wrench/run", "build/dronev3-h3": "dronev3-h3",
               "build/modal/drone-h3-20261222T082504Z/case-00/run": "drone-h3",
               "build": "build", "": "build"}  # fmt: skip
    assert _js(f"{json.dumps(list(folders))}.map(galleryDir)") == list(folders.values())


def test_a_files_mark_and_sentence_say_what_its_records_hold():
    """R7-23: a reference shape is 참조 whatever became of the run; 미상 stays and says which
    kind of nothing it is; a state of the run's own is never replaced."""
    src = (WEB / "media.js").read_text()
    parts = [re.search(rf"^  const {n} = .*?(?:^  \}}|;)(?=;?$)", src, re.M | re.S).group(0)
             for n in ("VER", "VER_TIP", "GAP", "verOf", "verTipOf")]  # fmt: skip
    files = [{"verification": "unconverged", "given": True}, {"verification": "unconverged"},
             {"verification": "unknown"}, {"verification": "unknown", "gap": "folder"},
             {"verification": "unknown", "gap": "unreadable"}, {"verification": "new"}]  # fmt: skip
    code = (
        ";\n".join(parts)
        + f""";
      console.log(JSON.stringify({json.dumps(files)}.map(m => [VER[verOf(m)], verTipOf(m)])));"""
    )
    run = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr
    got = json.loads(run.stdout)
    assert [w for w, _ in got] == ["참조", "미수렴 — 결과 아님", "미상", "미상", "미상", "미상"]
    assert "결과" not in got[0][1] and got[2][1].startswith("확인 기록이 없습니다.")
    assert "볼 수 없" in got[3][1] and "읽지 못했습니다" in got[4][1]
    assert not any("기록이 없습니다" in got[k][1] for k in (3, 4)) and got[5] == got[2]
    # every view asks for a file's mark with the file, never with its bare state
    for page in ("media.js", "lightbox.js", "overview.js"):
        assert not re.search(r"(?:chip|tip|word|verChip)\((?:\w+\.)?m\.verification",
                             (WEB / page).read_text()), page  # fmt: skip


def test_letters_are_read_by_key_in_the_lightbox():
    """R4-14: no handler of its own that reads a letter from e.key; the shared one reads the key."""
    box = (WEB / "lightbox.js").read_text()
    assert re.findall(r"e\.key === (\S+)", box) == ['"="']
    for k in ('"c"', '"i"', '["ArrowLeft", "ArrowRight"]', '["Home", "End"]'):
        assert re.search(r'\bkey\("\w+", "[^"]+", ' + re.escape(k), box), k


# ---- which pictures the dark theme turns over ----------------------------------------------------


def _picture(paint: str, ground: str = "[255, 255, 255, 255]") -> str:
    """JS: the RGBA bytes of a 60 x 40 picture on `ground`; `paint(x, y)` gives a pixel or null."""
    return (
        f"(() => {{ const px = [], paint = {paint}; for (let y = 0; y < 40; y++) "
        f"for (let x = 0; x < 60; x++) px.push(...(paint(x, y) || {ground})); return px; }})()"
    )


def _paper(paint: str, ground: str = "[255, 255, 255, 255]") -> bool:
    return _js(f"galleryPaper({_picture(paint, ground)}, 60, 40)")


INSIDE = "x > 5 && x < 55 && y > 5 && y < 35"


def test_a_line_plot_on_white_paper_is_turned_in_the_dark():
    part = "x > 20 && x < 30 && y > 10 && y < 20"
    assert _paper(f"(x, y) => {part} ? [56, 120, 184, 255] : null")  # the engine's part
    assert _paper(
        "(x, y) => x === 8 && y > 5 && y < 35 ? [0, 0, 0, 255] : null"
    )  # black axes alone
    curves = "y === 20 && x > 5 && x < 50 ? [31, 119, 180, 255] : y === 25 && x > 5 && x < 50 ? "
    assert _paper(f"(x, y) => {curves}[255, 127, 14, 255] : null")  # two plain curves


def test_a_picture_whose_colours_mean_something_is_never_turned():
    """A colour scale turned over reads as another value; a render has no paper. What is not surely
    a line plot stays as it is."""
    small = "x > 20 && x < 40 && y > 10 && y < 26"
    rainbow = f"(x, y) => {small} ? [[68,1,84,255],[59,82,139,255],[33,145,140,255],[94,201,98,255],[253,231,37,255]][Math.floor((x - 21) / 4)] : null"  # noqa: E501
    assert not _paper(rainbow), "viridis"
    warm = f"(x, y) => {small} ? [255, Math.round(255 * (x - 21) / 19), 0, 255] : null"
    assert not _paper(warm), "red to yellow"
    blues = f"(x, y) => {small} ? [200 - 9 * (x - 21), 220 - 6 * (x - 21), 250, 255] : null"
    assert not _paper(blues), "one hue that fades into the paper"
    greys = f"(x, y) => {INSIDE} ? [90, 90, 90, 255] : null"
    assert not _paper(greys), "a grey map"
    assert not _paper("(x, y) => null", "[228, 233, 240, 255]"), "a render's grey ground"
    assert not _paper("(x, y) => null", "[245, 244, 241, 255]"), "a page's screenshot"
    assert not _paper("(x, y) => null", "[0, 0, 0, 0]"), "no paper of its own"


def test_every_view_gives_a_library_picture_its_look():
    """Only a picture in a .pic frame with a data-look follows the theme (css/parts.css)."""
    media, lightbox = (WEB / "media.js").read_text(), (WEB / "lightbox.js").read_text()
    for cls, src in (("g-pic pic", media), ("g-cover pic", media), ("lb-view pic full", lightbox)):
        assert f'"{cls}"' in src, cls
    assert "galleryLook(img" in media and "galleryLook(img" in lightbox
    parts = (WEB / "css" / "parts.css").read_text()
    night = parts[parts.index("@container style(--night: black)") :]
    assert parts.count("invert(1)") == night.count("invert(1)") == 1, "turned in the dark alone"
    assert re.search(r"--night:\s*light-dark\(white, black\)", parts)
