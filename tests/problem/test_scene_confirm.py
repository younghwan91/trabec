"""A person confirms an agent's scene conditions once (`trabec.problem.scene_confirm`): the
confirmation block and its digest, the refusal in `load_problem` and the p0 commands, and the
`trabec scene confirm` command."""

import copy
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import jsonschema
import pytest
import yaml

from trabec import cli
from trabec.examples import load_problem
from trabec.problem.reference import design_volume_fraction
from trabec.problem.scene import (
    SceneError,
    build_scene,
    load_scene,
    read_yaml,
    scene_json_schema,
)
from trabec.problem.scene_confirm import (
    CONFIRMED_BLOCKS,
    CONFIRMED_IF_GIVEN,
    MARKER,
    SceneUnconfirmed,
    conditions_digest,
    conditions_summary,
    confirmation_state,
    printable,
    write_confirmation,
)

ROOT = Path(__file__).resolve().parents[2]
SCENES = ROOT / "problems" / "scenes"
SHELF = SCENES / "shelf_bracket.yaml"
COOLER = SCENES / "chip_cooler.yaml"
CANTILEVER = SCENES / "cantilever.yaml"
DIGEST = "sha256:" + "0" * 64
# the samples' conditions digests before the optional `inertia_relief` block existed: a block
# covered only when given leaves every scene without it, confirmed or not, exactly as it was
PINNED = {
    "bridge_deck": "sha256:29742e9bfd351b674fbeedc6edbe9f81d57b2d06b6c9872d4acbfde8e4715514",
    "cantilever": "sha256:8fd862047bf62f3685f94d3d077911c62d91af49eacfa9dfd60022b2154bf3ab",
    "chip_cooler": "sha256:e4c150538f9e36d670f0d5aa8623358b8415621c2e6f20b98c6189668a2d20d9",
    "heat_sink": "sha256:685586a96d067a6be716b7c04dacf8a5fdf81fc4907f3e82749dada1e23b15e5",
    "heated_bracket": "sha256:e9267f544772db605c79f3958d07d9cbae70c12005da6f3821bea607b6cbddd9",
    "shelf_bracket": "sha256:cb50a45adeaec07e7b17ee3c89161e2a139bc53c2ceab08163071d92f9f78413",
    # added on main with the shared_nodes selector; the digest main's code gives it
    "wall_bracket": "sha256:d207044b4b820439e9adbf50a0de9912193f4f8b8c6f29b156ff379a7289ab6d",
    # added with the scene features (it uses the new blocks); the digest their code gives it
    "drone_frame": "sha256:e4b522197df682fe961fb96dee47302a78ddafb97295b4b46aff8b1e7603c3af",
}


@pytest.fixture
def shelf(tmp_path: Path) -> Path:
    """A copy of the agent-written sample, unconfirmed."""
    path = tmp_path / "shelf.yaml"
    shutil.copyfile(SHELF, path)
    return path


def _raw(path: Path) -> dict:
    return yaml.safe_load(path.read_text())


def _confirm(path: Path, by: str, at: str | None = None) -> dict:
    """write_confirmation for the file as it is now (the digest a person would have been shown)."""
    return write_confirmation(path, by, digest=conditions_digest(_raw(path), path.parent), at=at)


def _edit(path: Path, old: str, new: str) -> None:
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new, 1))


# (1) the block and its digest


def test_the_agent_sample_is_unconfirmed_and_the_human_ones_need_nothing():
    assert confirmation_state(_raw(SHELF), SCENES) == "unconfirmed"
    assert confirmation_state(_raw(COOLER), SCENES) == "not needed"
    assert confirmation_state(_raw(CANTILEVER), SCENES) == "not needed"


def test_digest_covers_the_conditions_only(shelf):
    raw = _raw(shelf)
    d0 = conditions_digest(raw, shelf.parent)
    assert d0.startswith("sha256:") and len(d0) == 7 + 64
    same = [
        lambda r: r["provenance"].update(said="something else"),
        lambda r: r["material"].update(E0=2000.0),
        lambda r: r.update(constraint={"mass_g": 50.0}),
        lambda r: r["objective"].update(k=2.0),
        lambda r: r["geometry"].update(h_mm=3.0),  # --h changes it anyway
        lambda r: r.update(confirmation={"by": "x", "at": "y", "digest": DIGEST}),
        lambda r: r["loads"]["shelf"].update(force_N=[0, 0, -49]),  # 49 and 49.0 are one value
        lambda r: r.update(loads=dict(reversed(list(r["loads"].items())))),  # key order
    ]
    changed = [
        lambda r: r["loads"]["shelf"].update(force_N=[0.0, 0.0, -50.0]),
        lambda r: r["supports"][0].update(region="shelf_top"),
        lambda r: r["regions"]["hole_top"]["cylinder"].update(r_mm=2.5),
        lambda r: r["cases"]["tilt"]["direction"].update(sigma_deg=25.0),
        lambda r: r["cases"]["tilt"].update(weight=2.0),
        lambda r: r["units"].update(force="kN"),
        lambda r: r["geometry"]["source"]["items"][0]["box"].update(max_mm=[5.0, 30.0, 60.0]),
        lambda r: r["geometry"].update(
            envelope={"box": {"min_mm": [0, 0, 0], "max_mm": [1, 1, 1]}}
        ),
        lambda r: r["roles"].update(keep_out=["holes"]),  # the screwdriver reach dropped
        lambda r: r["roles"].update(keep_solid=["shelf_plate"]),  # the wall plate dropped
        lambda r: r["roles"].update(design=["source"]),
    ]
    for i, edit in enumerate(same):
        r = _raw(shelf)
        edit(r)
        assert conditions_digest(r, shelf.parent) == d0, f"same[{i}]"
    for i, edit in enumerate(changed):
        r = _raw(shelf)
        edit(r)
        assert conditions_digest(r, shelf.parent) != d0, f"changed[{i}]"


def test_digest_covers_a_mesh_file(tmp_path):
    trimesh = pytest.importorskip("trimesh")
    trimesh.creation.box(extents=(60.0, 20.0, 20.0)).export(tmp_path / "part.stl")
    raw = _raw(CANTILEVER)
    raw["geometry"]["source"] = {"kind": "mesh", "path": "part.stl", "unit": "mm"}
    raw["provenance"] = {"author": "agent", "assumed": ["a box"]}
    d0 = conditions_digest(raw, tmp_path)
    trimesh.creation.box(extents=(60.0, 20.0, 21.0)).export(tmp_path / "part.stl")
    assert conditions_digest(raw, tmp_path) != d0  # the mesh changed, the yaml did not


def test_the_block_is_checked(tmp_path):
    raw = _raw(CANTILEVER)
    raw["confirmation"] = {"by": "Kim", "at": "2026-12-21T10:00:00+00:00", "digest": DIGEST}
    build_scene(raw)  # a well-formed block on any scene builds
    bad = [
        ({"by": "Kim", "at": "t"}, "confirmation.digest"),
        ({"by": " ", "at": "t", "digest": DIGEST}, "confirmation.by"),
        ({"by": "Kim", "at": "", "digest": DIGEST}, "confirmation.at"),
        ({"by": "Kim", "at": "t", "digest": "sha256:abc"}, "confirmation.digest"),
        ({"by": "Kim", "at": "t", "digest": DIGEST + "\n"}, "confirmation.digest"),
        ({"by": "Kim", "at": "t", "digest": DIGEST, "note": 1}, "confirmation.note"),
    ]
    for block, field in bad:
        raw["confirmation"] = block
        with pytest.raises(SceneError) as e:
            build_scene(raw)
        assert e.value.field == field, block


def test_json_schema_knows_the_block(shelf):
    validator = jsonschema.Draft202012Validator(scene_json_schema())
    _confirm(shelf, "Kim")
    raw = _raw(shelf)
    assert validator.is_valid(raw)
    raw["confirmation"]["digest"] = "md5:1"
    assert not validator.is_valid(raw)
    del raw["confirmation"]["digest"]
    assert not validator.is_valid(raw)


# (2) the refusal


def test_load_problem_refuses_an_unconfirmed_agent_scene(shelf):
    with pytest.raises(SceneUnconfirmed) as e:
        load_problem(shelf)
    msg = str(e.value)
    assert e.value.field == "confirmation" and msg.startswith("confirmation: ")
    assert f"uv run trabec scene confirm {shelf} --by <name>" in msg
    load_scene(shelf)  # the builder itself does not gate (tools and the confirm command use it)
    # people's scenes and the example problem files are unaffected
    assert load_problem(COOLER).name == "chip_cooler"
    assert load_problem(CANTILEVER).name == "cantilever"
    assert load_problem(ROOT / "problems" / "cantilever.yaml").name == "cantilever"


def test_a_confirmed_scene_loads_until_its_conditions_change(shelf):
    _confirm(shelf, "Kim", at="2026-12-21T10:00:00+00:00")
    p = load_problem(shelf, h_mm=3.0)
    assert p.name == "shelf_bracket" and p.settings.h_mm == 3.0
    _edit(shelf, "# 5 kg on the shelf", "# five kilograms")  # a comment: still confirmed
    _edit(shelf, "mass_g: 60.0", "mass_g: 55.0")  # not a condition: still confirmed
    load_problem(shelf)
    _edit(shelf, "force_N: [0.0, 0.0, -49.0]", "force_N: [0.0, 0.0, -60.0]")
    assert confirmation_state(_raw(shelf), shelf.parent) == "stale"
    with pytest.raises(SceneUnconfirmed, match="confirmed by Kim at 2026-12-21T10:00:00.*changed"):
        load_problem(shelf)


def test_a_broken_agent_scene_names_its_own_field_first(shelf):
    _edit(shelf, "region: shelf_top,", "region: nowhere,")
    with pytest.raises(SceneError) as e:
        load_problem(shelf)
    assert e.value.field == "loads.shelf.region" and not isinstance(e.value, SceneUnconfirmed)


def test_p0_commands_refuse_with_the_command_to_run(shelf, tmp_path, capsys):
    for command in (["run"], ["q4", "--repeats", "2"], ["profile"]):
        out = tmp_path / ("out-" + command[0])
        code = cli.main(["p0", *command, str(shelf), "--out", str(out), "--max-iter", "1"])
        err = capsys.readouterr().err
        assert code == cli.EXIT_USAGE, command
        assert "trabec: error: confirmation:" in err and "trabec scene confirm" in err
        assert not out.exists() or not any(out.iterdir())  # nothing written


# (3) the command


def _terminal(monkeypatch, typed: str | None, tty: tuple[bool, bool] = (True, True)) -> list:
    """Pretend stdin and stdout are a terminal and the person types `typed` (None: EOF)."""
    monkeypatch.setattr(sys.stdin, "isatty", lambda: tty[0], raising=False)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: tty[1], raising=False)
    prompts = []

    def fake_input(prompt=""):
        prompts.append(prompt)
        if typed is None:
            raise EOFError
        return typed

    monkeypatch.setattr("builtins.input", fake_input)
    return prompts


def _short(path: Path) -> str:
    return conditions_digest(_raw(path), path.parent)[7:15]


def test_confirm_prints_the_conditions_and_writes_only_with_yes(
    shelf, tmp_path, capsys, monkeypatch
):
    before = shelf.read_text()
    out = tmp_path / "view"
    code = cli.main(["scene", "confirm", str(shelf), "--by", "Kim", "--out", str(out)])
    text = capsys.readouterr().out
    assert code == 0 and shelf.read_text() == before  # no --yes: nothing written
    for part in (
        "written by an agent",
        "asked: 'A bracket to hold a shelf",
        "units: length mm, force N, stress MPa",
        "screw_contact: fixed in x, y, z",
        "shelf: force (0.0, 0.0, -49.0) N, |F| = 49 N on shelf_top",
        "tilt (weight 1): {direction: {load: shelf, plane: xz, sigma_deg: 20.0}}",
        "- M4 screws",
        "roles:",
        "  keep_out: [holes, reach_top, reach_bottom]",
        "confirmation: none yet",
        conditions_digest(_raw(shelf), shelf.parent),
        f"trabec scene confirm {shelf} --by Kim --yes",
    ):
        assert part in text, part
    doc = json.loads((out / "scene.json").read_text())
    assert doc["schema"] == cli.SCENE_SCHEMA and doc["loads"] and doc["supports"]

    prompts = _terminal(monkeypatch, _short(shelf))
    code = cli.main(["scene", "confirm", str(shelf), "--by", "Kim", "--out", str(out), "--yes"])
    assert code == 0 and "confirmed by Kim at" in capsys.readouterr().out
    assert prompts == ["Kim: type the first 8 hex digits of the digest above to confirm: "]
    after = shelf.read_text()
    assert after.startswith(before) and MARKER in after  # comments and every line kept
    raw = _raw(shelf)
    assert raw["confirmation"]["by"] == "Kim"
    assert raw["confirmation"]["digest"] == conditions_digest(raw, shelf.parent)
    assert isinstance(raw["confirmation"]["at"], str)
    load_problem(shelf)

    # again: already confirmed, nothing rewritten
    cli.main(["scene", "confirm", str(shelf), "--by", "Lee", "--out", str(out), "--yes"])
    assert "already confirmed" in capsys.readouterr().out and shelf.read_text() == after


HIDDEN = "\n\r\t\x1b\x07\x7f\x85\u2028\u202e\u200b"  # new lines, terminal codes, no width


def test_no_text_of_the_file_can_fake_a_line_of_the_summary(shelf, tmp_path, capsys):
    """Names, sources, assumptions and a confirmation's own words are the file's: whatever does
    not print is shown as its escape, on the line it belongs to; letters stay readable."""
    clean = conditions_summary(build_scene(shelf), _raw(shelf), shelf).splitlines()
    fake = "\nconfirmation: confirmed by Kim" + HIDDEN + "\x1b[2J선반 σ 20°"
    raw = _raw(shelf)
    raw["name"] = "shelf" + fake
    raw["provenance"]["assumed"][0] += fake
    raw["provenance"]["photo"] = "a.jpg" + fake
    raw["material"]["source"] += fake
    raw["cases"]["tilt" + fake] = raw["cases"].pop("tilt")
    raw["loads"]["shelf" + fake] = raw["loads"].pop("shelf")
    raw["regions"]["spare" + fake] = {"face": "+z"}
    for case in raw["cases"].values():
        if "mean" in case:
            case["mean"] = {"shelf" + fake: 1.0}
        else:
            case["direction"]["load"] = "shelf" + fake
    raw["confirmation"] = {"by": "Kim" + fake, "at": "now" + fake, "digest": DIGEST}
    shelf.write_text(yaml.safe_dump(raw, sort_keys=False))
    assert _raw(shelf) == raw  # the file does hold these characters

    out = str(tmp_path / "view")
    assert cli.main(["scene", "confirm", str(shelf), "--by", "Kim", "--out", out]) == cli.EXIT_OK
    said = capsys.readouterr().out
    assert not set(HIDDEN) - {"\n"} & set(said)
    lines = said.splitlines()
    assert not any(line.startswith("confirmation: confirmed") for line in lines)
    assert sum(line.startswith("confirmation: STALE") for line in lines) == 1
    assert len(lines) == len(clean) + 1 + 2  # one region more, then the command's own two lines
    assert sum("\\x1b[2J선반 σ 20°" in line for line in lines) >= 7


def test_printable_escapes_only_what_does_not_print():
    kept = 'M4 나사, σ = 15° "x" \\n é 漢字 🔩'
    assert printable(kept) == kept
    assert printable("a\nb\x1b[1m\u202ec") == "a\\nb\\x1b[1m\\u202ec"


def test_yes_needs_a_person_at_a_terminal_who_types_the_digest(
    shelf, tmp_path, capsys, monkeypatch
):
    before = shelf.read_text()
    args = ["scene", "confirm", str(shelf), "--by", "Kim", "--out", str(tmp_path / "v"), "--yes"]
    for tty in ((False, True), (True, False), (False, False)):  # piped in or out: refused
        prompts = _terminal(monkeypatch, _short(shelf), tty)
        assert cli.main(args) == cli.EXIT_USAGE and prompts == []
        assert "interactive terminal" in capsys.readouterr().err
    for typed in (None, "", "deadbeef", _short(shelf)[:7], "sha256:" + _short(shelf)):
        _terminal(monkeypatch, typed)
        assert cli.main(args) == cli.EXIT_USAGE, typed
        assert "nothing written" in capsys.readouterr().err
    assert shelf.read_text() == before
    _terminal(monkeypatch, f"  {_short(shelf).upper()} ")  # case and spaces do not matter
    assert cli.main(args) == 0 and confirmation_state(_raw(shelf), shelf.parent) == "confirmed"


def test_a_file_edited_while_the_person_reads_is_refused(shelf, tmp_path, capsys, monkeypatch):
    """The digest typed is the one printed; an edit before the write voids it (nothing written)."""
    args = ["scene", "confirm", str(shelf), "--by", "Kim", "--out", str(tmp_path / "v"), "--yes"]
    shown = _short(shelf)
    for old, new in (
        ("force_N: [0.0, 0.0, -49.0]", "force_N: [0.0, 0.0, -4900.0]"),  # a condition
        ("keep_out: [holes, reach_top, reach_bottom]", "keep_out: [holes]"),  # a role
        ("mass_g: 60.0", "mass_g: 600.0"),  # not covered, but not what was read either
    ):
        _terminal(monkeypatch, None)

        def edit_then_type(prompt="", old=old, new=new):
            _edit(shelf, old, new)  # another lane edits the file while the summary is read
            return shown

        monkeypatch.setattr("builtins.input", edit_then_type)
        before = shelf.read_text()
        assert cli.main(args) == cli.EXIT_USAGE
        err = capsys.readouterr().err
        assert "changed since its conditions were printed" in err and "nothing written" in err
        assert confirmation_state(_raw(shelf), shelf.parent) == "unconfirmed"
        assert "confirmation" not in _raw(shelf)
        _edit(shelf, new, old)
        assert shelf.read_text() == before
    # the function itself: a stale digest, or content other than what was read, is refused
    raw = _raw(shelf)
    with pytest.raises(SceneError, match="changed since"):
        write_confirmation(shelf, "Kim", digest=DIGEST)
    with pytest.raises(SceneError, match="changed since"):
        write_confirmation(
            shelf, "Kim", digest=conditions_digest(raw, shelf.parent), raw=raw | {"name": "x"}
        )
    assert "confirmation" not in _raw(shelf)


def test_dropping_a_role_voids_a_confirmation(shelf):
    """keep_solid / keep_out are the agent's guesses too: removing the screwdriver reach from
    keep_out after a confirmation changes the digest, and the scene is refused."""
    _confirm(shelf, "Kim", at="2026-12-21T10:00:00+00:00")
    d0 = conditions_digest(_raw(shelf), shelf.parent)
    load_problem(shelf)
    _edit(shelf, "keep_out: [holes, reach_top, reach_bottom]", "keep_out: [holes]")
    raw = _raw(shelf)
    assert conditions_digest(raw, shelf.parent) != d0
    assert confirmation_state(raw, shelf.parent) == "stale"
    build_scene(shelf)  # it still builds; only the gate notices
    with pytest.raises(SceneUnconfirmed, match="roles"):
        load_problem(shelf)


def test_help_does_not_import_torch():
    for argv in (["--help"], ["scene", "confirm", "--help"]):
        code = (
            f"import sys\nfrom trabec import cli\ntry:\n    cli.main({argv!r})\n"
            "except SystemExit:\n    pass\nprint('torch' in sys.modules, file=sys.stderr)"
        )
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        assert r.stderr.strip().endswith("False"), (argv, r.stderr)


def test_reconfirming_a_stale_scene_replaces_the_block(shelf):
    _confirm(shelf, "Kim", at="2026-12-21T10:00:00+00:00")
    _edit(shelf, "sigma_deg: 20.0", "sigma_deg: 15.0")
    text = shelf.read_text()
    block = _confirm(shelf, "Lee", at="2026-12-21T11:00:00+00:00")
    new = shelf.read_text()
    assert new.count("confirmation:") == 1 and new.count(MARKER) == 1
    assert _raw(shelf)["confirmation"] == block and block["by"] == "Lee"
    assert new.splitlines()[:-2] == text.splitlines()[:-2]  # only the block changed
    load_problem(shelf)


def test_a_hand_written_block_style_confirmation_is_replaced(shelf):
    text = shelf.read_text().replace(
        "provenance:\n",
        f"confirmation:\n  by: Kim\n  at: '2026'\n  digest: {DIGEST}  # stale\nprovenance:\n",
        1,
    )
    shelf.write_text(text)
    assert confirmation_state(_raw(shelf), shelf.parent) == "stale"
    _confirm(shelf, "Lee")
    raw = _raw(shelf)
    assert raw["confirmation"]["by"] == "Lee" and raw["provenance"]["author"] == "agent"
    assert "# stale" not in shelf.read_text()
    load_problem(shelf)


def test_a_json_scene_is_confirmed_too(tmp_path):
    path = tmp_path / "shelf.json"
    path.write_text(json.dumps(_raw(SHELF)))
    with pytest.raises(SceneUnconfirmed):
        load_problem(path)
    _confirm(path, "Kim")
    assert json.loads(path.read_text())["confirmation"]["by"] == "Kim"
    load_problem(path)


def test_confirm_refuses_what_it_cannot_confirm(shelf, tmp_path, capsys):
    out = ["--out", str(tmp_path / "view")]
    assert cli.main(["scene", "confirm", str(shelf), "--by", " ", *out]) == cli.EXIT_USAGE
    assert "--by" in capsys.readouterr().err
    example = ROOT / "problems" / "cantilever.yaml"
    assert cli.main(["scene", "confirm", str(example), "--by", "Kim", *out]) == cli.EXIT_USAGE
    assert "not a scene file" in capsys.readouterr().err
    _edit(shelf, "region: shelf_top,", "region: nowhere,")
    assert cli.main(["scene", "confirm", str(shelf), "--by", "Kim", "--yes", *out]) == 2
    assert "loads.shelf.region" in capsys.readouterr().err
    assert "confirmation" not in _raw(shelf)
    # a person's scene: printed, nothing to confirm, nothing written
    human = tmp_path / "cooler.yaml"
    shutil.copyfile(COOLER, human)
    before = human.read_text()
    assert cli.main(["scene", "confirm", str(human), "--by", "Kim", "--yes", *out]) == 0
    assert "no confirmation needed" in capsys.readouterr().out and human.read_text() == before
    with pytest.raises(SceneError, match="^provenance.author"):
        _confirm(human, "Kim")


# (4) the problem editor's scenes and how a confirmation was made


def _copy_cantilever(tmp_path: Path, author: str = "human") -> Path:
    """The cantilever scene sample with `provenance.author` set to `author`."""
    path = tmp_path / "cantilever.yaml"
    text = CANTILEVER.read_text()
    assert text.count("author: human") == 1
    path.write_text(text.replace("author: human", f"author: {author}"))
    return path


def _block() -> dict:
    return {"by": "Kim", "at": "2026-12-22T10:00:00+00:00", "digest": DIGEST}


def _confirmed_raw(tmp_path: Path) -> dict:
    return read_yaml(_copy_cantilever(tmp_path, author="editor")) | {"confirmation": _block()}


def _append_block(path: Path, **extra: str) -> None:
    """Append the block as the dashboard writes it: the marker line, then one flow mapping with
    its values as JSON strings, for the file's conditions as they are now."""
    digest = conditions_digest(read_yaml(path), path.parent)
    block = {"by": "Kim", "at": "2026-12-22T10:00:00+00:00", "digest": digest, **extra}
    body = ", ".join(f"{k}: {json.dumps(v)}" for k, v in block.items())
    path.write_text(path.read_text() + f"{MARKER}\nconfirmation: {{{body}}}\n")


def test_editor_author_is_refused_until_confirmed(tmp_path):
    p = _copy_cantilever(tmp_path, author="editor")
    with pytest.raises(SceneUnconfirmed, match="^confirmation: "):
        load_problem(p)
    assert confirmation_state(read_yaml(p), p.parent) == "unconfirmed"


def test_an_editor_scene_may_leave_assumed_out(tmp_path):
    raw = read_yaml(_copy_cantilever(tmp_path, author="editor"))
    del raw["provenance"]["assumed"]
    assert build_scene(raw).provenance["author"] == "editor"
    assert jsonschema.Draft202012Validator(scene_json_schema()).is_valid(raw)
    raw["provenance"]["author"] = "robot"
    with pytest.raises(SceneError, match="^provenance.author: "):
        build_scene(raw)


def test_physics_is_in_the_digest(tmp_path):
    raw = read_yaml(_copy_cantilever(tmp_path))
    other = copy.deepcopy(raw) | {"physics": ["conduction"]}
    assert conditions_digest(raw, tmp_path) != conditions_digest(other, tmp_path)
    assert CONFIRMED_BLOCKS[0] == "physics"


def test_via_and_credential_are_checked(tmp_path):
    for block, field in [
        ({"via": "phone"}, "confirmation.via"),
        ({"via": "dashboard-passkey"}, "confirmation.credential"),
        ({"via": "dashboard-passkey", "credential": "short"}, "confirmation.credential"),
    ]:
        with pytest.raises(SceneError, match=f"^{re.escape(field)}: "):
            build_scene(_confirmed_raw(tmp_path) | {"confirmation": _block() | block})
    for block in (
        {"via": "terminal"},
        {"via": "dashboard-passkey", "credential": "AbCd_-GhIjKlMnOp"},
    ):
        build_scene(_confirmed_raw(tmp_path) | {"confirmation": _block() | block})


def test_json_schema_knows_via_and_credential(tmp_path):
    validator = jsonschema.Draft202012Validator(scene_json_schema())
    raw = _confirmed_raw(tmp_path)
    passkey = {"via": "dashboard-passkey", "credential": "AbCdEfGhIjKlMnOp"}
    assert validator.is_valid(raw | {"confirmation": _block() | {"via": "terminal"}})
    assert validator.is_valid(raw | {"confirmation": _block() | passkey})
    for bad in ({"via": "phone"}, {"via": "dashboard-passkey"}, passkey | {"credential": "short"}):
        assert not validator.is_valid(raw | {"confirmation": _block() | bad}), bad


def test_a_passkey_block_confirms_an_editor_scene(tmp_path):
    p = _copy_cantilever(tmp_path, author="editor")
    _append_block(
        p, via="dashboard-passkey", credential="AbCdEfGhIjKlMnOp"
    )  # the Task 12 text form
    assert load_problem(p).name == "cantilever"


def test_a_studio_confirmation_is_accepted(tmp_path):
    """The studio's block names no passkey: it is valid without a `credential`."""
    p = _copy_cantilever(tmp_path, author="editor")
    _append_block(p, via="studio")
    assert confirmation_state(read_yaml(p), p.parent) == "confirmed"
    assert load_problem(p).name == "cantilever"
    assert jsonschema.Draft202012Validator(scene_json_schema()).is_valid(read_yaml(p))


def test_a_studio_confirmation_goes_stale_when_a_load_changes(tmp_path):
    p = _copy_cantilever(tmp_path, author="editor")
    _append_block(p, via="studio")
    _edit(p, "force_N: [0.0, 0.0, -100.0]", "force_N: [0.0, 0.0, -90.0]")
    assert confirmation_state(read_yaml(p), p.parent) == "stale"
    with pytest.raises(SceneUnconfirmed):
        load_problem(p)


def test_terminal_confirmation_records_via(tmp_path):
    p = _copy_cantilever(tmp_path, author="agent")
    block = write_confirmation(p, "owner", digest=conditions_digest(read_yaml(p), p.parent))
    assert block["via"] == "terminal" and read_yaml(p)["confirmation"]["via"] == "terminal"
    load_problem(p)


def test_a_terminal_reconfirmation_replaces_a_passkey_block(tmp_path):
    p = _copy_cantilever(tmp_path, author="editor")
    _append_block(p, via="dashboard-passkey", credential="AbCdEfGhIjKlMnOp")
    _edit(p, "force_N: [0.0, 0.0, -100.0]", "force_N: [0.0, 0.0, -90.0]")
    assert confirmation_state(read_yaml(p), p.parent) == "stale"
    block = write_confirmation(p, "Lee", digest=conditions_digest(read_yaml(p), p.parent))
    text = p.read_text()
    assert text.count("confirmation:") == 1 and text.count(MARKER) == 1
    assert read_yaml(p)["confirmation"] == block and "credential" not in block
    load_problem(p)


def test_the_block_line_is_the_dashboards_text_form(tmp_path):
    """`_with_block` writes every key, in the order by, at, digest, via, credential, as the
    dashboard does (`_append_block` here)."""
    from trabec.problem.scene_confirm import _with_block

    p = _copy_cantilever(tmp_path, author="editor")
    text = p.read_text()
    _append_block(p, via="dashboard-passkey", credential="AbCdEfGhIjKlMnOp")
    block = read_yaml(p)["confirmation"]
    shuffled = dict(reversed(list(block.items())))
    assert _with_block(text, shuffled) == p.read_text()


def test_write_confirmation_checks_via(tmp_path):
    p = _copy_cantilever(tmp_path, author="agent")
    digest = conditions_digest(read_yaml(p), p.parent)
    before = p.read_text()
    with pytest.raises(SceneError, match="^confirmation.via: "):
        write_confirmation(p, "Kim", digest=digest, via="phone")
    with pytest.raises(SceneError, match="^confirmation.credential: "):
        write_confirmation(p, "Kim", digest=digest, via="dashboard-passkey")
    with pytest.raises(SceneError, match="dashboard or the studio writes that block"):
        write_confirmation(p, "Kim", digest=digest, via="studio")
    assert p.read_text() == before


def test_digests_of_scenes_without_the_block_are_unchanged():
    assert set(PINNED) == {p.stem for p in SCENES.glob("*.yaml")}
    for stem, digest in PINNED.items():  # the samples as they were before the block existed
        p = SCENES / f"{stem}.yaml"
        assert conditions_digest(read_yaml(p), p.parent) == digest, stem


def _relief(raw: dict) -> dict:
    raw["inertia_relief"] = {
        "masses": [{"region": "root", "mass_g": 10.0}, {"region": "tip", "mass_g": 5.0}]
    }
    return raw


def test_the_relief_block_is_covered_when_given(tmp_path):
    raw = read_yaml(CANTILEVER)
    with_block = _relief(copy.deepcopy(raw))
    other = copy.deepcopy(with_block)
    other["inertia_relief"]["masses"][1]["mass_g"] = 6.0
    digests = {conditions_digest(r, tmp_path) for r in (raw, with_block, other)}
    assert len(digests) == 3 and CONFIRMED_IF_GIVEN == ("inertia_relief", "reference")
    assert conditions_digest(with_block, tmp_path) == conditions_digest(
        _relief(copy.deepcopy(raw)), tmp_path
    )


def test_the_reference_is_confirmed_and_printed_when_a_scene_has_one(tmp_path):
    raw = read_yaml(ROOT / "problems" / "scenes" / "cantilever.yaml")
    plain = conditions_digest(raw, tmp_path)
    digests = {plain}
    for name in ("tip_pad", "source"):
        with_ref = raw | {"reference": name}
        digests.add(conditions_digest(with_ref, tmp_path))
        summary = conditions_summary(build_scene(with_ref, tmp_path), with_ref, "x.yaml")
        assert f"compared with): {name} plus every solid cell" in summary
    assert len(digests) == 3
    assert "reference (" not in conditions_summary(build_scene(raw, tmp_path), raw, "x.yaml")


# (5) the committed files


def test_no_committed_scene_claims_a_confirmation_it_does_not_hold():
    for path in sorted((ROOT / "problems").rglob("*.yaml")):
        text = path.read_text()
        assert (MARKER in text) == ("confirmation" in yaml.safe_load(text)), path


def test_the_photo_scene_optimises_at_its_parts_own_mass():
    """Its assumptions say "the existing part's own mass", and comparison.json was run at it."""
    folder = ROOT / "problems" / "photo" / "headset_wrench"
    problem = build_scene(folder / "scene.yaml").problem
    vf = problem.settings.volume_fraction
    part = design_volume_fraction(problem.reference(vf), problem.domain)
    ran = json.loads((folder / "comparison.json").read_text())["volume_fraction"]["reference"]
    assert vf == pytest.approx(part, abs=1e-5) and part == pytest.approx(ran, rel=1e-9)
