import os
import sys

import numpy as np

from trabec.problem.voxelise import read_triangles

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
