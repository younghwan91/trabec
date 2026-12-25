import os
import subprocess
import sys

import numpy as np
import pytest
import torch
import trimesh

from trabec.examples.drone_frame.geometry import FrameParams, build_frame, frame_anchors
from trabec.problem.domain import Domain
from trabec.report.export import PrintCheck, check_printable, render, to_mesh

H = 3.0


@pytest.fixture(scope="module")
def frame():
    return build_frame(FrameParams(), H)


@pytest.fixture(scope="module")
def domain(frame):
    return frame.domain


@pytest.fixture(scope="module")
def anchors(frame):
    return frame_anchors(frame)


@pytest.fixture(scope="module")
def full_mesh(domain):
    return to_mesh(domain.active.double(), domain)


def test_full_frame_passes(domain, anchors, full_mesh):
    pc = check_printable(domain.active, anchors, full_mesh)
    assert isinstance(pc, PrintCheck)
    assert pc.components == 1
    assert pc.enclosed_voids == 0
    assert pc.watertight
    assert pc.detached_anchors == []
    assert pc.ok


def test_floating_island_fails(domain, anchors):
    design = domain.active.clone()
    # the grid corner below the slab is empty (legs sit under the motors only)
    island = (slice(0, 3), slice(0, 3), slice(0, 3))
    assert domain.h_mm == H
    assert not domain.active[island].any()
    design[island] = True
    pc = check_printable(design, anchors, to_mesh(design.double(), domain))
    assert pc.components == 2
    assert not pc.ok


def test_enclosed_void_is_counted(domain, anchors):
    design = domain.active.clone()
    cavity = (slice(10, 13), slice(30, 33), slice(8, 11))  # slab interior, clear of bay and posts
    assert domain.h_mm == H
    assert domain.design[cavity].all()
    design[cavity] = False
    pc = check_printable(design, anchors, to_mesh(design.double(), domain))
    assert pc.enclosed_voids == 1
    assert pc.components == 1
    assert not pc.ok


def test_a_cavity_is_a_void_in_the_written_stl(tmp_path):
    solid = torch.ones((14, 12, 12), dtype=torch.bool)
    solid[4:9, 3:8, 3:8] = False
    origin = (5.0, -3.0, 2.0)
    domain = Domain(torch.ones_like(solid), ~solid & False, ~solid & False, 2.0, origin)
    to_mesh(solid.double(), domain).export(tmp_path / "design.stl")
    mesh = trimesh.load(tmp_path / "design.stl", force="mesh")
    assert mesh.is_watertight and mesh.is_winding_consistent
    # marching cubes bevels the edges by under 2 %; a cavity added as a solid is 14 % too much
    assert mesh.volume == pytest.approx(float(solid.sum()) * 8.0, rel=0.02)
    faces, normals = mesh.triangles_center, mesh.face_normals
    cavity = np.asarray(origin) + 2.0 * np.array([6.5, 5.5, 5.5])
    inner = (np.abs(faces - cavity) < 6.0).all(axis=1)  # its walls are 5 mm from its middle
    assert inner.any() and not inner.all()
    assert (np.einsum("ij,ij->i", normals[inner], cavity - faces[inner]) > 0).all()
    block = np.asarray(origin) + np.asarray(solid.shape)
    assert (np.einsum("ij,ij->i", normals[~inner], faces[~inner] - block) > 0).all()


def test_detached_anchor_is_named(domain, anchors, full_mesh):
    design = domain.active.clone()
    pad = anchors["pad_2"]
    ring = _dilate(pad) & ~pad
    design[ring] = False
    pc = check_printable(design, anchors, full_mesh)
    assert "pad_2" in pc.detached_anchors
    assert "pad_1" not in pc.detached_anchors
    assert not pc.ok


def test_mesh_is_in_millimetres(domain, full_mesh):
    lo, hi = full_mesh.bounds
    size = hi - lo
    for got, want in zip(size, (198.0, 198.0, 42.0), strict=True):
        assert got == pytest.approx(want, abs=1e-6)
    assert lo == pytest.approx([0.0, 0.0, -18.0], abs=1e-6)
    assert full_mesh.is_watertight


def test_render_writes_png(full_mesh, tmp_path):
    path = tmp_path / "frame.png"
    render(full_mesh, path, title="frame")
    assert path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_post_detached_and_reported_at_h6():
    f = build_frame(FrameParams(), 6.0)
    d, anchors = f.domain, frame_anchors(f)
    post = anchors["post_3"]
    design = d.active.clone()
    design[_dilate(post) & ~post] = False
    pc = check_printable(design, anchors, to_mesh(design.double(), d))
    assert "post_3" in pc.detached_anchors
    assert not pc.ok


def test_everything_attached_at_h6():
    f = build_frame(FrameParams(), 6.0)
    d = f.domain
    pc = check_printable(d.active, frame_anchors(f), to_mesh(d.active.double(), d))
    assert pc.detached_anchors == []
    assert pc.ok


def test_empty_anchor_raises(domain, anchors, full_mesh):
    bad = {**anchors, "pad_0": torch.zeros_like(anchors["pad_0"])}
    with pytest.raises(ValueError, match="pad_0"):
        check_printable(domain.active, bad, full_mesh)


def test_import_leaves_the_matplotlib_backend_alone():
    # a fresh interpreter, so no other test has imported pyplot or picked a backend yet
    code = (
        "import sys, matplotlib, trabec.report.export; "
        "print(matplotlib.get_backend(), 'matplotlib.pyplot' in sys.modules)"
    )
    env = {**os.environ, "MPLBACKEND": "svg"}
    out = subprocess.run(
        [sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True
    )
    assert out.stdout.split() == ["svg", "False"]


def _dilate(m):
    out = m.clone()
    for ax in range(3):
        for s in (1, -1):
            out |= torch.roll(m, s, ax)
    return out
