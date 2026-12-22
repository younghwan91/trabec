import importlib.util
from pathlib import Path

import numpy as np
import pytest
import torch
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("render_scene", ROOT / "tools" / "render_scene.py")
render_scene = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(render_scene)

CANTILEVER = ROOT / "problems" / "cantilever.yaml"
SHAPE = (24, 8, 8)  # the cantilever at h = 2.5


@pytest.mark.parametrize("fmt", ["npy", "npz", "pt", "pt-dict"])
def test_design_formats_load(tmp_path, fmt):
    rho = np.random.default_rng(0).random(SHAPE).astype(np.float32)
    path = tmp_path / f"d.{fmt.split('-')[0]}"
    if fmt == "npy":
        np.save(path, rho)
    elif fmt == "npz":
        np.savez(path, design=rho, other=np.zeros(3))
    elif fmt == "pt":
        torch.save(torch.from_numpy(rho), path)
    else:
        torch.save({"x": torch.from_numpy(rho), "it": torch.tensor(3)}, path)
    np.testing.assert_array_equal(render_scene.load_design(path), rho)


def test_renders_a_design_with_its_problem(tmp_path, capsys):
    path = tmp_path / "d.npy"
    np.save(path, np.ones(SHAPE, np.float32))
    out = tmp_path / "fig.png"
    argv = [
        str(CANTILEVER),
        str(path),
        "--out",
        str(out),
        "--size",
        "320",
        "180",
        "--backend",
        "matplotlib",
    ]
    assert render_scene.main(argv) == 0
    assert Image.open(out).size == (640, 180)
    assert capsys.readouterr().out.strip() == str(out)


def test_wrong_shape_names_the_cell_size(tmp_path):
    path = tmp_path / "d.npy"
    np.save(path, np.ones((12, 4, 4), np.float32))
    with pytest.raises(SystemExit, match="--h"):
        render_scene.main([str(CANTILEVER), str(path), "--out", str(tmp_path / "f.png")])
