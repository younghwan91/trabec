import os
import sys

import numpy as np
import pytest
import torch
import trimesh

from trabec.problem.voxelise import inside_mesh, read_triangles

_OPENED: list[str] | None = None  # set while a test watches file opens


def _audit(event, args):
    if _OPENED is not None and event == "open" and isinstance(args[0], str | bytes | os.PathLike):
        _OPENED.append(os.fsdecode(args[0]))


sys.addaudithook(_audit)  # audit hooks cannot be removed; it records only while _OPENED is set

CUBE = """mtllib ../outside/evil.mtl
v 0 0 0
v 1 0 0
v 1 1 0
v 0 1 0
v 0 0 1
v 1 0 1
v 1 1 1
v 0 1 1
f 1 3 2
f 1 4 3
f 5 6 7
f 5 7 8
f 1 2 6
f 1 6 5
f 2 3 7
f 2 7 6
f 3 4 8
f 3 8 7
f 4 1 5
f 4 5 8
"""


def test_an_obj_side_file_outside_its_folder_is_never_read(tmp_path):
    """The mesh path is confined by its caller; a side file the OBJ names (`mtllib`) must stay
    in the mesh's folder too. trimesh's file resolver refuses names that escape its root (5.2.5);
    this pins it, so a trimesh upgrade that followed `../` would fail here."""
    global _OPENED
    (tmp_path / "outside").mkdir()
    evil = tmp_path / "outside" / "evil.mtl"
    evil.write_text("newmtl x\nKd 1 0 0\n")
    (tmp_path / "base").mkdir()
    obj = tmp_path / "base" / "part.obj"
    obj.write_text(CUBE)
    _OPENED = []
    try:
        tri = read_triangles(obj)
    finally:
        opened, _OPENED = _OPENED, None
    assert tri.shape == (12, 3, 3) and np.isclose(np.abs(tri).max(), 1.0)
    assert not any("evil.mtl" in p for p in opened)
    assert any(p.endswith("part.obj") for p in opened)  # the hook does see trimesh's opens


def _box(lo, hi, inward: bool = False) -> trimesh.Trimesh:
    lo, hi = np.array(lo, dtype=float), np.array(hi, dtype=float)
    mesh = trimesh.creation.box(extents=hi - lo)
    mesh.apply_translation((lo + hi) / 2)
    if inward:
        mesh.invert()
    return mesh


def _cells(mesh: trimesh.Trimesh, folder, stray: tuple[int, ...] = ()) -> torch.Tensor:
    """The mesh's cells on a 10 x 10 x 10 grid of 1 mm, read back from an STL file; the triangles
    `stray` are written facing the wrong way."""
    faces = np.array(mesh.faces)
    faces[list(stray)] = faces[list(stray)][:, ::-1]
    path = folder / "part.stl"
    trimesh.Trimesh(mesh.vertices, faces, process=False).export(path)
    return inside_mesh(read_triangles(path), (10, 10, 10), 1.0, (0.0, 0.0, 0.0))


def _filled(*boxes) -> torch.Tensor:
    out = torch.zeros(10, 10, 10, dtype=torch.bool)
    for lo, hi in boxes:
        out[tuple(slice(a, b) for a, b in zip(lo, hi, strict=True))] = True
    return out


A, B = ((1, 1, 1), (6, 6, 6)), ((4, 4, 4), (9, 9, 9))  # they share 2 x 2 x 2 cells


# the second and the third box have triangles 12-23 and 24-35 of the joined mesh
@pytest.mark.parametrize("stray", [(), (0, 5), (13,)])
def test_overlapping_shells_are_joined_not_cut_out_of_each_other(tmp_path, stray):
    mesh = trimesh.util.concatenate([_box(*A), _box(*B)])
    assert torch.equal(_cells(mesh, tmp_path, stray), _filled(A, B))


@pytest.mark.parametrize("stray", [(), (2, 14)])
def test_an_inward_facing_shell_stays_a_cavity(tmp_path, stray):
    hole = ((2, 2, 2), (4, 4, 4))
    mesh = trimesh.util.concatenate([_box(*A), _box(*hole, inward=True), _box(*B)])
    want = _filled(A, B)
    want[2:4, 2:4, 2:4] = False
    assert torch.equal(_cells(mesh, tmp_path, stray), want)


@pytest.mark.parametrize("stray", [(), (1,), (0, 3, 7), tuple(range(12))])
def test_one_shell_is_filled_whichever_way_its_triangles_face(tmp_path, stray):
    assert torch.equal(_cells(_box(*A), tmp_path, stray), _filled(A))
