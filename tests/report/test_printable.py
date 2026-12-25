import json

import numpy as np
import pytest
import torch
import trimesh

from trabec.cli import main
from trabec.problem.domain import Domain
from trabec.report.export import to_mesh
from trabec.report.printable import (
    NotPrintable,
    Voxels,
    check_surface,
    export_print,
    read_voxels,
    run_status,
    smooth_surface,
    wall_thickness,
)
from trabec.viz.scene import GridMeta, SceneSpec

ORIGIN = (5.0, -3.0, 2.0)


def _bracket() -> np.ndarray:
    """A plate with a one-cell-wide member and a loop, off the grid's corner."""
    cells = np.zeros((14, 10, 9), dtype=bool)
    cells[2:12, 2:8, 1:4] = True
    cells[5:8, 4:6, 1:4] = False  # a hole through the plate
    cells[3, 3, 4:8] = True
    cells[10, 3, 4:8] = True
    cells[3:11, 3, 7] = True
    return cells


def _run(path, cells, h=2.0, converged=True, status="9 steps, converged (rule)", final=None):
    path.mkdir(parents=True, exist_ok=True)
    everywhere = torch.ones(cells.shape, dtype=torch.bool)
    domain = Domain(everywhere, ~everywhere, ~everywhere, h, ORIGIN)
    to_mesh(torch.from_numpy(cells).double(), domain).export(path / "design.stl")
    docs = {
        "history": {"settings": {"h_mm": h}, "result": {"converged": converged, "iterations": 9}},
        "final": {"overall": {"J": 1.0}} if final is None else final,
        "runtime": {"status": status, "iterations": 9},
    }
    for name, doc in docs.items():
        (path / f"{name}.json").write_text(json.dumps(doc))
    return path


@pytest.mark.parametrize("seed", [None, 0, 1])
def test_voxels_come_back_exactly_from_the_blocky_stl(tmp_path, seed):
    cells = _bracket()
    if seed is not None:  # every ambiguous neighbourhood
        cells = np.random.default_rng(seed).random((9, 8, 7)) < 0.4
    voxels = read_voxels(_run(tmp_path / "run", cells) / "design.stl", 2.0)
    at = np.argwhere(cells)
    lo, hi = at.min(0), at.max(0) + 1
    assert np.array_equal(voxels.cells, cells[tuple(map(slice, lo, hi))])
    assert np.allclose(voxels.origin_mm, np.asarray(ORIGIN) + 2.0 * lo)


def test_a_surface_that_is_not_voxels_is_refused(tmp_path):
    trimesh.creation.icosphere(radius=7).export(tmp_path / "ball.stl")
    with pytest.raises(ValueError, match="not a 0/1 voxel surface"):
        read_voxels(tmp_path / "ball.stl", 2.0)


@pytest.mark.parametrize("fmt", ["stl", "3mf"])
def test_smooth_export_passes_every_check(tmp_path, fmt):
    cells = _bracket()
    out = tmp_path / f"part.{fmt}"
    doc = export_print(_run(tmp_path / "run", cells), out, fmt)
    assert all(c["ok"] for c in doc["checks"].values())
    mesh = trimesh.load(out, force="mesh")
    assert mesh.is_watertight and mesh.body_count == 1
    assert mesh.volume == pytest.approx(cells.sum() * 8.0, rel=0.02)
    assert mesh.euler_number == -2  # two loops: the hole and the handle
    assert json.loads((tmp_path / f"part.{fmt}.print.json").read_text()) == doc
    assert doc["bytes"] == out.stat().st_size
    assert doc["units"] == "mm"


def test_smoothing_flattens_the_steps():
    cells = np.zeros((24, 12, 20), dtype=bool)
    for i in range(24):
        cells[i, :, : i // 2 + 4] = True  # a staircase with a slope of 1/2
    everywhere = torch.ones(cells.shape, dtype=torch.bool)
    domain = Domain(everywhere, ~everywhere, ~everywhere, 1.0, (0.0, 0.0, 0.0))

    def step_height(mesh):
        """RMS distance in z of the ramp's middle from its best plane."""
        x, y, z = mesh.vertices.T
        ramp = (x > 5) & (x < 19) & (y > 3) & (y < 9) & (z > 2)
        base = np.stack([x[ramp], y[ramp], np.ones(ramp.sum())], axis=1)
        return float(np.sqrt(np.linalg.lstsq(base, z[ramp], rcond=None)[1][0] / ramp.sum()))

    blocky = step_height(to_mesh(torch.from_numpy(cells).double(), domain))
    smooth = step_height(smooth_surface(Voxels(cells, 1.0, (0.0, 0.0, 0.0))))
    assert smooth < 0.5 * blocky, (smooth, blocky)


def test_volume_outside_the_tolerance_fails():
    voxels = Voxels(np.ones((4, 4, 4), dtype=bool), 1.0, (0.0, 0.0, 0.0))
    box = trimesh.creation.box(bounds=[[0, 0, 0], [4, 4, 4]])
    assert all(c["ok"] for c in check_surface(box, voxels).values())
    box.apply_scale(1.01)  # 3 % more volume
    assert not check_surface(box, voxels)["volume"]["ok"]


def test_an_open_surface_fails():
    voxels = Voxels(np.ones((4, 4, 4), dtype=bool), 1.0, (0.0, 0.0, 0.0))
    box = trimesh.creation.box(bounds=[[0, 0, 0], [4, 4, 4]])
    box.update_faces(np.arange(len(box.faces)) > 0)
    checks = check_surface(box, voxels)
    assert not checks["watertight"]["ok"]
    assert not checks["manifold"]["ok"]


@pytest.mark.parametrize("gap", [0, 3])
def test_two_pieces_are_refused_and_nothing_is_written(tmp_path, gap):
    cells = np.zeros((12, 12, 4), dtype=bool)
    cells[:4, :4] = True
    cells[4 + gap : 8 + gap, 4 + gap : 8 + gap] = True  # gap 0: they touch along an edge only
    out = tmp_path / "part.stl"
    with pytest.raises(NotPrintable, match="not one connected body"):
        export_print(_run(tmp_path / "run", cells), out)
    assert [p.name for p in tmp_path.iterdir()] == ["run"]


def _block(*cavities, size=(20, 14, 14)) -> np.ndarray:
    """A solid block without the cells of `cavities`, each (first corner, edge) in cells."""
    cells = np.ones(size, dtype=bool)
    for corner, edge in cavities:
        cells[tuple(slice(c, c + edge) for c in corner)] = False
    return cells


@pytest.mark.parametrize("fmt", ["stl", "3mf"])
@pytest.mark.parametrize(
    ("cavities", "said"),
    [
        ([((4, 4, 4), 6)], "1 closed cavity inside"),
        ([((3, 4, 4), 5), ((12, 4, 4), 5)], "2 closed cavities inside"),
    ],
)
def test_closed_cavities_warn_and_export_as_voids(tmp_path, fmt, cavities, said):
    cells, out = _block(*cavities), tmp_path / f"part.{fmt}"
    doc = export_print(_run(tmp_path / "run", cells), out, fmt)
    assert all(c["ok"] for c in doc["checks"].values())
    assert doc["checks"]["one_body"]["bodies"] == 1
    assert doc["checks"]["one_body"]["closed_cavities"] == len(cavities)
    assert any(said in note for note in doc["warnings"])
    mesh = trimesh.load(out, force="mesh")
    assert mesh.volume == pytest.approx(cells.sum() * 8.0, rel=2e-3)  # not block plus cavities
    faces, normals = mesh.triangles_center, mesh.face_normals
    inner = np.zeros(len(faces), dtype=bool)
    for corner, edge in cavities:
        middle = np.asarray(ORIGIN) + 2.0 * (np.asarray(corner) + edge / 2)
        near = (np.abs(faces - middle) < edge + 1.0).all(axis=1)  # half the edge, in mm, and more
        assert near.any()
        # the outward side of the material is the void
        assert (np.einsum("ij,ij->i", normals[near], middle - faces[near]) > 0).all()
        inner |= near
    middle = np.asarray(ORIGIN) + np.asarray(cells.shape)
    assert (np.einsum("ij,ij->i", normals[~inner], faces[~inner] - middle) > 0).all()


@pytest.mark.parametrize("fmt", ["stl", "3mf"])
def test_a_loose_solid_inside_a_cavity_is_refused(tmp_path, fmt):
    cells = _block(((3, 3, 3), 8))
    cells[5:9, 5:9, 5:9] = True
    with pytest.raises(NotPrintable, match="not one connected body") as refused:
        export_print(_run(tmp_path / "run", cells), tmp_path / f"part.{fmt}", fmt)
    body = refused.value.checks["one_body"]
    assert (body["design_pieces"], body["bodies"], body["closed_cavities"]) == (2, 2, 1)
    assert [p.name for p in tmp_path.iterdir()] == ["run"]


def test_a_cavity_does_not_hide_a_second_solid(tmp_path):
    cells = np.zeros((20, 14, 14), dtype=bool)
    cells[:12] = _block(((3, 4, 4), 6), size=(12, 14, 14))
    cells[15:] = True
    with pytest.raises(NotPrintable, match="not one connected body") as refused:
        export_print(_run(tmp_path / "run", cells), tmp_path / "part.stl")
    body = refused.value.checks["one_body"]
    assert (body["design_pieces"], body["bodies"], body["closed_cavities"]) == (2, 2, 1)


def test_one_cell_members_keep_their_section(tmp_path):
    cells = _bracket()
    out = tmp_path / "part.stl"
    doc = export_print(_run(tmp_path / "run", cells), out)
    assert doc["checks"]["section"]["worst_loss"] <= 0.21
    mesh = trimesh.load(out)
    for x in (3, 10):  # the two posts, cut at mid height, against their 4 mm2 cell
        post = np.asarray(ORIGIN) + 2.0 * np.array([x + 0.5, 3.5, 5.5])
        cut = trimesh.intersections.mesh_plane(mesh, [0, 0, 1], post)
        cut = cut[np.linalg.norm(cut.mean(axis=1) - post, axis=1) < 2.5] - post
        area = np.abs(np.cross(cut[:, 0], cut[:, 1])[:, 2]).sum() / 2
        assert area > 0.78 * 4.0


def test_a_member_that_loses_its_section_is_refused(tmp_path):
    cells = np.zeros((6, 6, 12), dtype=bool)
    cells[1:5, 1:5, :3] = cells[1:5, 1:5, 9:] = True
    cells[2:4, 2:4, 3:9] = True
    voxels = Voxels(cells, 1.0, (0.0, 0.0, 0.0))
    mesh = smooth_surface(voxels)
    assert check_surface(mesh, voxels)["section"]["ok"]
    waist = np.abs(mesh.vertices[:, 2] - 6) < 1.5
    mesh.vertices[waist, :2] = 3 + (mesh.vertices[waist, :2] - 3) * 0.7  # half the area
    section = check_surface(mesh, voxels)["section"]
    assert not section["ok"]
    assert section["worst_loss"] == pytest.approx(0.5, abs=0.12)
    assert 4 < section["worst_at_mm"][2] < 8


@pytest.mark.parametrize("fmt", ["stl", "3mf"])
def test_a_refusal_removes_the_earlier_export_only(tmp_path, fmt):
    run = _run(tmp_path / "run", _bracket())
    out = run / f"design_smooth.{fmt}"
    export_print(run, out, fmt)
    cells = np.zeros((9, 3, 3), dtype=bool)
    cells[:3] = cells[6:] = True
    _run(run, cells)  # the run was made again, now in two pieces
    before = (run / "design.stl").read_bytes()
    with pytest.raises(NotPrintable):
        export_print(run, out, fmt)
    assert not out.exists()
    assert not out.with_name(out.name + ".print.json").exists()
    assert (run / "design.stl").read_bytes() == before


def _in_two_pieces(path):
    cells = np.zeros((9, 3, 3), dtype=bool)
    cells[:3] = cells[6:] = True
    return _run(path, cells)


def _files(folder):
    return {p.name: p.read_bytes() for p in folder.iterdir()}


@pytest.mark.parametrize("make", [_in_two_pieces, lambda path: _run(path, _bracket())])
def test_an_unrelated_file_is_never_removed_or_replaced(tmp_path, capsys, make):
    run, mine = make(tmp_path / "run"), tmp_path / "mine"
    mine.mkdir()
    (mine / "mine.stl").write_bytes(b"my own part")
    (mine / "mine.stl.print.json").write_text('{"notes": "mine"}')
    (mine / "lone.stl.print.json").write_text('{"notes": "mine too"}')
    before = _files(mine)
    for name in ("mine.stl", "lone.stl"):
        assert main(["export", str(run), "--out", str(mine / name)]) == 2
        said = capsys.readouterr().err
        assert "did not write it" in said and "kept" in said
    assert _files(mine) == before


def test_another_runs_files_are_kept(tmp_path, capsys):
    bad, other = _in_two_pieces(tmp_path / "bad"), _run(tmp_path / "other", _bracket())
    export_print(other, other / "design_smooth.stl")
    before = _files(other)
    assert main(["export", str(bad), "--out", str(other / "design.stl")]) == 2
    capsys.readouterr()
    assert main(["export", str(bad), "--out", str(other / "design_smooth.stl")]) == 3
    assert "is not this run's export and was kept" in capsys.readouterr().err
    assert _files(other) == before


def test_an_export_changed_since_is_kept(tmp_path):
    run = _run(tmp_path / "run", _bracket())
    out = tmp_path / "part.stl"
    export_print(run, out)
    export_print(run, out)  # its own output is replaced
    out.write_bytes(out.read_bytes() + b"edited")
    before = out.read_bytes()
    with pytest.raises(ValueError, match="did not write it"):
        export_print(run, out)
    assert out.read_bytes() == before


def test_an_unreadable_design_removes_the_runs_earlier_export(tmp_path):
    run = _run(tmp_path / "run", _bracket())
    out = tmp_path / "part.stl"
    export_print(run, out)
    trimesh.creation.icosphere(radius=7).export(run / "design.stl")
    with pytest.raises(ValueError, match="earlier export at .* was removed"):
        export_print(run, out)
    assert [p.name for p in tmp_path.iterdir()] == ["run"]


def test_prescribed_faces_and_holes_stay_in_place(tmp_path):
    cells = np.zeros((14, 14, 4), dtype=bool)
    cells[1:13, 1:13, 1:3] = True
    cells[5:8, 5:8] = False
    solid, void = np.zeros_like(cells), np.zeros_like(cells)
    solid[3:10, 3:10, 1:3] = True  # a pad around a square hole
    void[5:8, 5:8] = True
    solid &= ~void
    grid = GridMeta(cells.shape, 2.0, ORIGIN)
    scene = SceneSpec(grid=grid, loads=(), supports=(), solid=solid, void=void)
    run = _run(tmp_path / "run", cells)
    (run / "scene.json").write_text(json.dumps(scene.to_json()))
    doc = export_print(run, tmp_path / "part.stl")
    assert doc["smoothing"]["prescribed_surfaces_held"] is True
    at = (trimesh.load(tmp_path / "part.stl").vertices - np.asarray(ORIGIN)) / 2.0
    pad = (np.abs(at[:, :2] - 6.5) < 3.2).all(axis=1)
    hole = (np.abs(at[:, :2] - 6.5) < 1.8).all(axis=1)
    top = pad & ~hole & (at[:, 2] > 2.5)
    assert np.allclose(at[top, 2], 3.0, atol=1e-5)
    middle = hole & (np.abs(at[:, 2] - 2) < 0.6)
    assert middle.any()
    assert np.abs(at[middle, :2] - 6.5).max(axis=1).min() > 1.2


def test_a_slanted_exit_is_not_a_wall():
    wedge = trimesh.creation.extrude_triangulation(
        np.array([[0, 0], [10, 0], [0, 10.0]]), np.array([[0, 1, 2]]), 5.0
    )
    for _ in range(3):
        wedge = wedge.subdivide()
    wall = wall_thickness(wedge, 0.8)  # rays near its 45 degree edges leave after ~0.2 mm
    assert wall["ok"], wall
    assert wall["min_mm"] == pytest.approx(5.0, abs=1e-3)


def test_wall_thickness_of_a_plate():
    plate = trimesh.creation.box(extents=(20, 20, 0.5)).subdivide()
    wall = wall_thickness(plate, 0.8)
    assert wall["min_mm"] == pytest.approx(0.5, abs=1e-3)
    assert not wall["ok"]
    assert wall_thickness(plate, 0.4)["ok"]


def test_thin_wall_warns_and_still_exports(tmp_path):
    cells = np.zeros((12, 12, 3), dtype=bool)
    cells[:, :, 1] = True  # one 0.5 mm cell thick
    run = _run(tmp_path / "run", cells, h=0.5)
    doc = export_print(run, tmp_path / "part.stl", min_wall_mm=0.8)
    assert any("wall thickness" in w for w in doc["warnings"])
    assert (tmp_path / "part.stl").is_file()
    doc = export_print(run, tmp_path / "ok.stl", min_wall_mm=0.05)
    assert not any("wall thickness" in w for w in doc["warnings"])


def test_a_checked_run_is_labelled_so_but_not_its_smooth_shape(tmp_path):
    run = _run(tmp_path / "run", _bracket())
    (run / "scene.json").write_text(json.dumps({"credits": ["outline by someone, CC BY 4.0"]}))
    doc = export_print(run, tmp_path / "part.stl")
    assert doc["source"]["checked_result"] is True
    assert doc["credits"] == ["outline by someone, CC BY 4.0"]
    assert "FEM did not solve this smooth shape" in doc["surface"]


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ({"converged": False, "status": "9 steps, not converged - not a result"}, "converge"),
        ({"final": {"refused": True, "reason": "falls apart"}}, "falls apart"),
        ({"final": {}}, "no FEM evaluation"),
        ({"final": {"overall": {"J": 1.0}, "surrogate_only": True}}, "surrogate-only"),
        ({"final": {"overall": {"J": 1.0}, "supplementary": True}}, "supplementary"),
        ({"status": ""}, "did not finish"),
    ],
)
def test_an_unchecked_run_exports_with_a_plain_label(tmp_path, capsys, change, why):
    run = _run(tmp_path / "run", _bracket(), **change)
    assert main(["export", str(run)]) == 0
    doc = json.loads((run / "design_smooth.stl.print.json").read_text())
    assert doc["source"]["checked_result"] is False
    assert doc["source"]["label"].startswith("NOT A CHECKED RESULT")
    assert why in doc["source"]["label"]
    said = capsys.readouterr()
    assert "NOT A CHECKED RESULT" in said.err
    assert "verified" not in (said.err + said.out + json.dumps(doc)).lower()


def test_a_folder_without_records_is_not_checked(tmp_path):
    assert run_status(tmp_path)["checked_result"] is False


def test_cli_refuses_and_leaves_the_runs_own_files(tmp_path, capsys):
    cells = np.zeros((9, 3, 3), dtype=bool)
    cells[:3] = cells[6:] = True
    run = _run(tmp_path / "run", cells)
    before = (run / "design.stl").read_bytes()
    assert main(["export", str(run)]) == 3
    assert json.loads(capsys.readouterr().out.splitlines()[-1])["written"] is False
    assert not (run / "design_smooth.stl").exists()
    for bad in (["--out", str(run / "design.stl")], ["--out", str(run / "x.obj")],
                ["--smooth", "-1"], ["--min-wall-mm", "0"]):  # fmt: skip
        assert main(["export", str(run), *bad]) == 2
    assert main(["export", str(tmp_path)]) == 2
    assert (run / "design.stl").read_bytes() == before
