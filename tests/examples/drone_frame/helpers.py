from pathlib import Path

import torch

from trabec.examples.drone_frame.geometry import Frame

DEFAULT = Path(__file__).resolve().parents[3] / "problems" / "drone_frame.yaml"


def gen(seed: int) -> torch.Generator:
    return torch.Generator().manual_seed(seed)


def z_moment_about_centre(f: torch.Tensor, frame: Frame) -> float:
    """Sum of x*Fy - y*Fx over all nodes, about the slab centre (N mm)."""
    _, nx, ny, _ = f.shape
    d = frame.domain
    c = frame.params.slab_xy_mm / 2
    x = torch.arange(nx, dtype=f.dtype) * d.h_mm + d.origin_mm[0] - c
    y = torch.arange(ny, dtype=f.dtype) * d.h_mm + d.origin_mm[1] - c
    return float((x[:, None, None] * f[1] - y[None, :, None] * f[0]).sum())


def drone_params():
    """The default problem file's drone params, parsed."""
    from trabec.examples.drone_frame.cases import parse_params
    from trabec.problem.spec import load_run

    return parse_params(load_run(DEFAULT)[1], DEFAULT.parent)
