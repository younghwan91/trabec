"""Frames of two designs vibrating in one of their natural modes, side by side.

    uv run --group viz python tools/mode_video.py <modes dir> <frames dir> [--mode 0] \
        [--slow 40] [--seconds 12] [--fps 30]

Reads reference.npz, design.npz and modes.json of tools/drone_modes.py. `--mode 0` is the first
elastic mode (the six rigid motions are skipped). Both move at 1/`--slow` of their own computed
frequency, so their speeds compare; the largest displacement is drawn the same for both and
exaggerated, because a mode has a shape and a frequency but no size of its own. Colour is the
displacement relative to that largest one. Writes frame_00000.png ... for an encoder.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import numpy as np
import vtk
from PIL import Image, ImageDraw
from vtk.util.numpy_support import numpy_to_vtk, numpy_to_vtkIdTypeArray, vtk_to_numpy

from trabec.viz.render import _font

FACES = {  # axis, side -> the four corner offsets, counter-clockwise seen from outside
    (0, 0): ((0, 0, 0), (0, 0, 1), (0, 1, 1), (0, 1, 0)),
    (0, 1): ((1, 0, 0), (1, 1, 0), (1, 1, 1), (1, 0, 1)),
    (1, 0): ((0, 0, 0), (1, 0, 0), (1, 0, 1), (0, 0, 1)),
    (1, 1): ((0, 1, 0), (0, 1, 1), (1, 1, 1), (1, 1, 0)),
    (2, 0): ((0, 0, 0), (0, 1, 0), (1, 1, 0), (1, 0, 0)),
    (2, 1): ((0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)),
}


def skin(material: np.ndarray, h: float) -> tuple[vtk.vtkPolyData, np.ndarray]:
    """(smoothed outer surface in mm, node index of each of its points)."""
    shape = tuple(n + 1 for n in material.shape)
    padded = np.pad(material, 1)
    quads = []
    for (axis, side), corners in FACES.items():
        beside = np.roll(padded, -1 if side else 1, axis)[1:-1, 1:-1, 1:-1]
        cells = np.argwhere(material & ~beside)
        quads.append(np.stack([np.ravel_multi_index((cells + c).T, shape) for c in corners], 1))
    used, local = np.unique(np.concatenate(quads), return_inverse=True)
    local = local.reshape(-1, 4)
    poly, points, cells = vtk.vtkPolyData(), vtk.vtkPoints(), vtk.vtkCellArray()
    xyz = np.stack(np.unravel_index(used, shape), 1) * h
    points.SetData(numpy_to_vtk(xyz.astype(np.float64), deep=1))
    ids = np.concatenate([np.full((len(local), 1), 4), local], 1).astype(np.int64)
    cells.ImportLegacyFormat(numpy_to_vtkIdTypeArray(ids.ravel(), deep=1))
    poly.SetPoints(points)
    poly.SetPolys(cells)
    sinc = vtk.vtkWindowedSincPolyDataFilter()  # rounds the voxel steps, keeps the volume
    sinc.SetInputData(poly)
    sinc.SetNumberOfIterations(30)
    sinc.SetPassBand(0.03)
    sinc.NonManifoldSmoothingOn()
    sinc.NormalizeCoordinatesOn()
    sinc.Update()
    out = vtk.vtkPolyData()
    out.DeepCopy(sinc.GetOutput())
    return out, used


class Panel:
    def __init__(self, path: Path, h: float, mode: int, amplitude: float, x: tuple[float, float]):
        d = np.load(path)
        self.hz = float(d["hz"][6 + mode])
        self.poly, used = skin(d["material"], h)
        u = d["shapes"][6 + mode].reshape(3, -1)[:, used].T
        size = np.linalg.norm(u, axis=1)
        self.u = u / size.max() * amplitude
        self.rest = vtk_to_numpy(self.poly.GetPoints().GetData()).copy()
        self.poly.GetPointData().SetScalars(numpy_to_vtk((size / size.max()).copy(), deep=1))
        lut = vtk.vtkLookupTable()
        import matplotlib

        for i, c in enumerate(matplotlib.colormaps["turbo"](np.linspace(0.08, 0.92, 256))):
            if i == 0:
                lut.SetNumberOfTableValues(256)
            lut.SetTableValue(i, *c)
        normals = vtk.vtkPolyDataNormals()
        normals.SetInputData(self.poly)
        normals.SplittingOff()
        normals.ConsistencyOff()  # faces are ordered already; reordering flips some of them
        mapper = vtk.vtkPolyDataMapper()
        mapper.SetInputConnection(normals.GetOutputPort())
        mapper.SetLookupTable(lut)
        mapper.SetScalarRange(0, 1)
        actor = vtk.vtkActor()
        actor.SetMapper(mapper)
        actor.GetProperty().SetSpecular(0.2)
        self.ren = vtk.vtkRenderer()
        self.ren.SetViewport(x[0], 0.0, x[1], 1.0)
        self.ren.SetBackground(0.86, 0.89, 0.93)
        self.ren.SetBackground2(0.98, 0.98, 1.0)
        self.ren.GradientBackgroundOn()
        self.ren.AddActor(actor)
        cam = self.ren.GetActiveCamera()
        c = (self.rest.min(0) + self.rest.max(0)) / 2
        az, el = math.radians(-65), math.radians(16)
        way = np.array([math.cos(el) * math.cos(az), math.cos(el) * math.sin(az), math.sin(el)])
        cam.SetFocalPoint(*c)
        cam.SetPosition(*(c + 690 * way))
        cam.SetViewUp(0, 0, 1)
        cam.SetViewAngle(28)
        self.ren.ResetCameraClippingRange()

    def move(self, t: float, slow: float) -> None:
        pts = self.rest + self.u * math.sin(2 * math.pi * self.hz / slow * t)
        self.poly.GetPoints().SetData(numpy_to_vtk(pts, deep=1))
        self.poly.Modified()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("modes", type=Path)
    ap.add_argument("frames", type=Path)
    ap.add_argument("--mode", type=int, default=0)
    ap.add_argument("--slow", type=float, default=40.0)
    ap.add_argument("--seconds", type=float, default=12.0)
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--amplitude", type=float, default=14.0, help="mm drawn at the largest point")
    ap.add_argument("--credit", default="")
    args = ap.parse_args(argv)
    doc = json.loads((args.modes / "modes.json").read_text())
    size = (1280, 720)
    panels = [
        Panel(args.modes / f"{n}.npz", doc["h_mm"], args.mode, args.amplitude, x)
        for n, x in (("reference", (0.0, 0.5)), ("design", (0.5, 1.0)))
    ]
    win = vtk.vtkRenderWindow()
    win.SetOffScreenRendering(1)
    win.SetMultiSamples(4)
    win.SetSize(*size)
    for p in panels:
        win.AddRenderer(p.ren)
    args.frames.mkdir(parents=True, exist_ok=True)
    big, mid, small = _font(30, bold=True), _font(18), _font(13)
    ink, grey = (30, 41, 59), (71, 85, 105)
    for i in range(round(args.seconds * args.fps)):
        for p in panels:
            p.move(i / args.fps, args.slow)
        win.Render()
        grab = vtk.vtkWindowToImageFilter()
        grab.SetInput(win)
        grab.ReadFrontBufferOff()
        grab.Update()
        out = grab.GetOutput()
        w, h, _ = out.GetDimensions()
        px = vtk_to_numpy(out.GetPointData().GetScalars()).reshape(h, w, -1)[::-1, :, :3]
        img = Image.fromarray(px.copy())
        d = ImageDraw.Draw(img)
        for x, title, p in ((40, "reference frame", panels[0]), (680, "optimised", panels[1])):
            d.text((x, 28), f"{p.hz:.0f} Hz", font=big, fill=ink)
            d.text((x, 66), f"{title}, {doc['design']['frame_g']:.0f} g", font=mid, fill=grey)
        d.line([(640, 0), (640, 640)], fill=(148, 163, 184), width=1)
        note = (
            f"Natural mode {args.mode + 1} (FEM), flying free with motors and payload.  "
            f"Slowed {args.slow:.0f}x, displacement exaggerated."
        )
        d.text((40, 646), note, font=mid, fill=ink)
        d.text((40, 680), args.credit, font=small, fill=grey)
        img.save(args.frames / f"frame_{i:05d}.png")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
