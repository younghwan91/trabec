"""One video frame of a voxel density field: shaded isosurface plus an overlay strip.

Any density on a regular grid works (`GridMeta`). The solid is the 0.5 isosurface (marching
cubes on a trilinearly upsampled field, normals from the field gradient); lower density levels
are drawn as faint translucent shells, so grey material looks like it condenses instead of
popping in. A soft shadow on the ground is the field projected along the up axis.

Backends: VTK offscreen (EGL or OSMesa, software rendering is fine; the `viz` dependency group)
and matplotlib 3-D as the fallback that always works. "auto" probes VTK once in a subprocess,
because a broken OpenGL stack can take the whole process down instead of raising.

With a `SceneFrame` (`viz.scene`) the frame also shows the conditions (loads, uncertainty bands,
supports, regions, legend); `viz.overlays` builds and draws them.
"""

from __future__ import annotations

import contextlib
import functools
import math
import os
import subprocess
import sys
import warnings
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from scipy import ndimage

from trabec.viz.grid import GridMeta

if TYPE_CHECKING:
    from trabec.viz.overlays import Items
    from trabec.viz.scene import SceneFrame

Color = tuple[float, float, float]


@dataclass(frozen=True)
class Camera:
    """Orbit camera around the grid centre. Angles in degrees; the camera sits in direction
    (cos el cos az, cos el sin az, sin el) from the centre, in (x, y, up) axes. The distance
    fits the whole grid box for every azimuth, so an orbit never zooms."""

    azimuth: float = -60.0
    elevation: float = 28.0
    fov: float = 28.0  # vertical, degrees
    up_axis: int = 2
    margin: float = 1.06  # > 1 leaves air around the grid


@dataclass(frozen=True)
class Style:
    iso: float = 0.5
    material: Color = (0.13, 0.42, 0.80)
    grey_levels: tuple[float, ...] = (0.15, 0.3, 0.42)  # translucent shells below iso
    grey_opacity: tuple[float, ...] = (0.10, 0.16, 0.22)
    background_top: Color = (0.97, 0.975, 0.985)
    background_bottom: Color = (0.80, 0.83, 0.87)
    shadow: bool = True
    ambient_occlusion: bool = True
    upsample: int = 2  # spline refinement before marching cubes
    # display-only Gaussian blur (sigma in cells) that rounds the voxel staircase of 0/1 designs;
    # the blurred field is rescaled to keep the solid volume (`smoothed`), so members one cell
    # thick stay drawn and joined
    smooth: float = 0.6
    backend: str = "auto"  # "auto" | "vtk" | "matplotlib"
    strip: float = 0.14  # overlay strip height as a fraction of the frame height


@dataclass(frozen=True)
class Overlay:
    """What the strip shows. `objective` is relative to the baseline `objective_baseline` names
    (1.0 = baseline); `history` holds the objective so far, for the sparkline, and `resets`
    the history indices where the baseline changed (drawn as ticks). Missing numbers show as
    a dash. `status`: "synthetic", "surrogate", "fem", "verified" or "unknown"; only
    "verified" claims a check by FEM, and "synthetic" says the data is made up."""

    iteration: int | None = None
    objective: float | None = None
    objective_baseline: str = "run start"  # shown under the number as "vs <baseline>"
    volume: float | None = None
    history: tuple[float, ...] = ()
    resets: tuple[int, ...] = ()
    status: str = "unknown"
    status_detail: str = ""
    caption: str = ""
    caption_alpha: float = 1.0
    title: str = ""
    subtitle: str = ""  # a smaller line under the title (e.g. where the data came from)


BADGES = {
    "surrogate": ("UNVERIFIED — surrogate preview", (245, 158, 11), (28, 25, 23)),
    "unknown": ("UNVERIFIED", (245, 158, 11), (28, 25, 23)),
    "fem": ("FEM evaluated", (71, 85, 105), (248, 250, 252)),
    "verified": ("✓ FEM verified", (22, 163, 74), (248, 250, 252)),
    "synthetic": ("SYNTHETIC — not an optimisation result", (124, 58, 237), (248, 250, 252)),
}


# ----------------------------------------------------------------------------- geometry


def _orient(rho: np.ndarray, grid: GridMeta, up_axis: int) -> tuple[np.ndarray, GridMeta]:
    """Cyclic axis permutation so that the up axis is last (keeps the handedness)."""
    if up_axis == 2:
        return rho, grid
    perm = {0: (1, 2, 0), 1: (2, 0, 1)}[up_axis]
    return np.transpose(rho, perm), GridMeta(
        shape=tuple(grid.shape[p] for p in perm),
        h=grid.h,
        origin=tuple(grid.origin[p] for p in perm),
        units=grid.units,
    )


def _upsample(rho: np.ndarray, u: int) -> np.ndarray:
    """Cubic-spline samples at the centres of cells u times finer. Cubic, because the gradient
    (the surface normal) of a trilinear field jumps at cell faces and shows as banding."""
    if u == 1:
        return rho
    return np.clip(ndimage.zoom(rho, u, order=3, mode="nearest", grid_mode=True), 0.0, 1.0)


@dataclass
class Surface:
    verts: np.ndarray  # (V, 3) world coordinates
    faces: np.ndarray  # (F, 3) int
    normals: np.ndarray  # (V, 3) unit, pointing out of the material


def smoothed(rho: np.ndarray, sigma: float, iso: float) -> np.ndarray:
    """`rho` blurred by `sigma` cells for display, with as many cells above `iso` as before.
    A blur alone lowers thin members below `iso`: they vanish and the design looks severed. The
    blurred values are mapped linearly on each side of the level that keeps the count, so 0, 1 and
    their order stay."""
    out = ndimage.gaussian_filter(rho, sigma, mode="nearest")
    n = int((rho > iso).sum())
    if not 0 < n < out.size:
        return out
    level = float(np.partition(out, out.size - n - 1, axis=None)[out.size - n - 1])
    level = min(max(level, 1e-3), 1.0 - 1e-3)
    low = out * (iso / level)
    high = iso + (out - level) * ((1.0 - iso) / (1.0 - level))
    return np.where(out <= level, low, high).astype(rho.dtype)


def isosurface(fine: np.ndarray, grid: GridMeta, level: float, u: int) -> Surface | None:
    """Marching cubes on a field sampled u times finer than `grid`; None if nothing crosses.
    Zero padding closes the surface where material touches the grid boundary."""
    from skimage import measure

    if not fine.max() > level:  # the zero padding is always below the level
        return None
    padded = np.pad(fine, 1, constant_values=0.0)
    with warnings.catch_warnings():
        # scikit-image 0.26 assigns ndarray.shape, deprecated since NumPy 2.5 (upstream noise)
        warnings.filterwarnings("ignore", category=DeprecationWarning, module=r"skimage\.")
        verts, faces, normals, _ = measure.marching_cubes(padded, level=level)
    hf = grid.h / u
    verts = np.asarray(grid.origin) + (verts - 1.0 + 0.5) * hf  # fine cell i centred at i + 1
    # scikit-image winds the triangles against its (outward, gradient-descent) normals; flip
    # them so front faces face out, which lighting and back-face culling rely on
    faces = faces[:, ::-1]
    return Surface(verts.astype(np.float32), faces.astype(np.int64), normals.astype(np.float32))


def _shadow_map(rho: np.ndarray, grid: GridMeta, pad: int) -> np.ndarray:
    """Shadow opacity on the ground below the grid: (nx + 2 pad, ny + 2 pad) in [0, 1]."""
    # material thickness above each ground cell; cubed so grey casts only a faint shadow
    column = (rho**3).sum(axis=2) * grid.h
    ref = max(grid.shape[2] * grid.h * 0.25, 1e-9)
    occ = 1.0 - np.exp(-column / ref)
    occ = np.pad(occ, pad)
    sigma = max(1.0, 0.03 * max(grid.shape[0], grid.shape[1]))
    return np.clip(ndimage.gaussian_filter(occ, sigma) * 0.55, 0.0, 1.0)


def _grey_tint(style: Style) -> Color:
    return tuple(0.7 * c + 0.3 * 0.85 for c in style.material)


# ----------------------------------------------------------------------------- camera


@dataclass(frozen=True)
class _View:
    position: np.ndarray
    focal: np.ndarray
    up: np.ndarray
    fov: float
    shift: float  # vertical window-centre shift (normalised device units)


def _basis(az: float, el: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    a, e = math.radians(az), math.radians(el)
    back = np.array([math.cos(e) * math.cos(a), math.cos(e) * math.sin(a), math.sin(e)])
    right = np.cross(np.array([0.0, 0.0, 1.0]), back)
    right /= np.linalg.norm(right)
    up = np.cross(back, right)
    return back, right, up


def view_for(
    grid: GridMeta, camera: Camera, aspect: float, strip: float, extent: np.ndarray | None = None
) -> _View:
    """The camera that fits `extent` ((2, 3) box, default the grid's) for every azimuth."""
    lo, hi = grid.extent if extent is None else np.asarray(extent, dtype=float)
    centre = (lo + hi) / 2
    corners = np.stack(np.meshgrid(*zip(lo, hi, strict=True), indexing="ij"), -1).reshape(-1, 3)
    corners = corners - centre
    tv = math.tan(math.radians(camera.fov) / 2)
    # the object lives in the part of the frame above the strip
    tv_avail = tv * (1.0 - strip)
    th = tv * aspect
    dist = 0.0
    for az in np.arange(0.0, 360.0, 7.5):
        back, right, up = _basis(az, camera.elevation)
        x, y, z = corners @ right, corners @ up, corners @ back
        need = np.maximum(np.abs(x) * camera.margin / th, np.abs(y) * camera.margin / tv_avail) + z
        dist = max(dist, float(need.max()))
    back, _, up = _basis(camera.azimuth, camera.elevation)
    return _View(centre + back * dist, centre, up, camera.fov, shift=-strip)


# ----------------------------------------------------------------------------- backends


def render_frame(
    rho,
    grid_meta: GridMeta,
    *,
    camera: Camera | None = None,
    style: Style | None = None,
    overlay: Overlay | None = None,
    size: tuple[int, int] = (1280, 720),
    scene: SceneFrame | None = None,
) -> np.ndarray:
    """(H, W, 3) uint8 image of the density `rho` (array or tensor of `grid_meta.shape`), with
    the conditions of `scene` drawn in when given."""
    camera = camera or Camera()
    style = style or Style()
    if hasattr(rho, "detach"):
        rho = rho.detach().cpu().numpy()
    rho = np.clip(np.asarray(rho, dtype=np.float32), 0.0, 1.0)
    if tuple(rho.shape) != tuple(grid_meta.shape):
        raise ValueError(f"density shape {rho.shape} does not match grid {grid_meta.shape}")
    w, h = size
    rho, grid = _orient(rho, grid_meta, camera.up_axis)
    fog = greyness(rho)
    style = replace(style, grey_opacity=tuple(a * fog for a in style.grey_opacity))
    if style.smooth > 0:
        rho = smoothed(rho, style.smooth, style.iso)
    strip = style.strip if overlay is not None else 0.0
    view, items = _view_and_items(grid, camera, size, strip, scene)
    backend = resolve_backend(style.backend)
    if backend == "vtk":
        img = _render_vtk(rho, grid, view, style, size, items)
    else:
        img = _render_mpl(rho, grid, camera, view, style, size, items)
    if scene is not None and scene.legend:
        from trabec.viz.overlays import draw_legend

        img = draw_legend(img, scene, style, strip)
    if overlay is not None:
        img = draw_overlay(img, overlay, style)
    return img


def frame_view(
    grid_meta: GridMeta,
    camera: Camera,
    size: tuple[int, int],
    *,
    strip: float,
    scene: SceneFrame | None = None,
) -> _View:
    """The camera `render_frame` uses for this grid, scene and strip (the strip is
    `style.strip` with an `Overlay`, else 0)."""
    _, grid = _orient(np.zeros(grid_meta.shape, np.float32), grid_meta, camera.up_axis)
    return _view_and_items(grid, camera, size, strip, scene)[0]


def _view_and_items(
    grid: GridMeta, camera: Camera, size: tuple[int, int], strip: float, scene
) -> tuple[_View, Items | None]:
    """Camera and overlay geometry for the oriented `grid`; the camera holds the overlays too."""
    w, h = size
    if scene is None:
        return view_for(grid, camera, w / h, strip), None
    # imported here: viz.overlays builds on this module (isosurface, fonts, the VTK scene)
    from trabec.viz.overlays import items_for

    items = items_for(scene, grid, camera.up_axis)
    return view_for(grid, camera, w / h, strip, items.extent), items


def project(view: _View, size: tuple[int, int], pts: np.ndarray) -> np.ndarray:
    """(N, 2) pixel coordinates (x right, y down) of world points `pts` (N, 3) in a frame of
    `size` drawn with `view` (in the oriented axes of `render_frame`, i.e. z up by default)."""
    w, h = size
    back = view.position - view.focal
    back = back / np.linalg.norm(back)
    up = view.up / np.linalg.norm(view.up)
    right = np.cross(up, back)
    d = np.asarray(pts, dtype=float) - view.position
    depth = -(d @ back)
    t = math.tan(math.radians(view.fov) / 2)
    xn = (d @ right) / (depth * t * (w / h))
    yn = (d @ up) / (depth * t) - view.shift
    return np.stack([(xn + 1) / 2 * w, h - (yn + 1) / 2 * h], axis=1)


def greyness(rho: np.ndarray) -> float:
    """How far the material is from 0/1, in [0, 1]: mean 4 rho (1 - rho) over cells with any
    material, saturating at 0.6 (uniform grey 0.3 gives 0.84). Scales the grey shells, so they
    fade as the design turns discrete and a final 0/1 design shows no fog."""
    m = rho > 0.02
    if not m.any():
        return 0.0
    r = rho[m]
    return float(min(1.0, np.mean(4.0 * r * (1.0 - r)) / 0.6))


def resolve_backend(name: str) -> str:
    if name in ("vtk", "matplotlib"):
        return name
    if name != "auto":
        raise ValueError(f"unknown backend {name!r}")
    forced = os.environ.get("TRABEC_VIZ_BACKEND")
    if forced in ("vtk", "matplotlib"):
        return forced
    return "vtk" if vtk_available() else "matplotlib"


@functools.cache
def vtk_available() -> bool:
    """True if VTK imports and renders a non-blank offscreen frame (tested in a subprocess)."""
    try:
        import vtk  # noqa: F401
    except ImportError:
        return False
    code = "from trabec.viz.render import _vtk_selftest; _vtk_selftest()"
    try:
        r = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, timeout=60, env=_quiet_env()
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return r.returncode == 0


def _quiet_env() -> dict:
    env = dict(os.environ)
    env.setdefault("EGL_LOG_LEVEL", "fatal")
    env.setdefault("MESA_LOG_LEVEL", "fatal")
    return env


def _vtk_selftest() -> None:
    yy, xx, zz = np.meshgrid(*[np.linspace(-1, 1, 12)] * 3, indexing="ij")
    rho = (xx**2 + yy**2 + zz**2 < 0.6).astype(np.float32)
    grid = GridMeta(shape=rho.shape)
    view = view_for(grid, Camera(), 1.0, 0.0)
    img = _render_vtk(rho, grid, view, Style(upsample=1), (64, 64))
    if img.shape != (64, 64, 3) or img.std() < 1.0:
        raise SystemExit(1)


# --- VTK


class _VtkScene:
    """One offscreen window per frame size, reused across frames (window setup is slow)."""

    def __init__(self, size: tuple[int, int], style: Style):
        import vtk

        self.vtk = vtk
        self.ren = vtk.vtkRenderer()
        self.ren.GradientBackgroundOn()
        self.ren.SetBackground(*style.background_bottom)
        self.ren.SetBackground2(*style.background_top)
        self.ren.SetUseDepthPeeling(1)
        self.ren.SetMaximumNumberOfPeels(8)
        self.ren.SetOcclusionRatio(0.0)
        self.ren.SetUseFXAA(True)
        self.win = vtk.vtkRenderWindow()
        self.win.SetOffScreenRendering(1)
        self.win.SetSize(*size)
        self.win.SetMultiSamples(0)  # depth peeling and FXAA instead
        self.win.SetAlphaBitPlanes(1)
        self.win.AddRenderer(self.ren)
        self.actors: list = []
        # camera-relative key, fill, head and back lights: they follow the orbit
        kit = vtk.vtkLightKit()
        kit.SetKeyLightIntensity(1.0)
        kit.SetKeyLightElevation(50)
        kit.SetKeyLightAzimuth(-15)
        kit.SetKeyToFillRatio(2.6)
        kit.SetKeyToHeadRatio(3.5)
        kit.SetKeyToBackRatio(3.0)
        kit.AddLightsToRenderer(self.ren)
        if style.ambient_occlusion:
            basic = vtk.vtkRenderStepsPass()
            ssao = vtk.vtkSSAOPass()
            ssao.SetDelegatePass(basic)
            ssao.SetBlur(True)
            ssao.SetKernelSize(64)
            self.ssao = ssao
            self.ren.SetPass(ssao)
        else:
            self.ssao = None

    def clear(self) -> None:
        for a in self.actors:
            self.ren.RemoveActor(a)
        self.actors = []

    def polydata(self, s: Surface):
        vtk = self.vtk
        from vtkmodules.util.numpy_support import numpy_to_vtk, numpy_to_vtkIdTypeArray

        pts = vtk.vtkPoints()
        pts.SetData(numpy_to_vtk(np.ascontiguousarray(s.verts), deep=True))
        f = len(s.faces)
        conn = numpy_to_vtkIdTypeArray(np.ascontiguousarray(s.faces.ravel()), deep=True)
        offsets = numpy_to_vtkIdTypeArray(np.arange(0, 3 * f + 1, 3, dtype=np.int64), deep=True)
        cells = vtk.vtkCellArray()
        cells.SetData(offsets, conn)
        pd = vtk.vtkPolyData()
        pd.SetPoints(pts)
        pd.SetPolys(cells)
        normals = numpy_to_vtk(np.ascontiguousarray(s.normals), deep=True)
        normals.SetName("Normals")
        pd.GetPointData().SetNormals(normals)
        return pd

    def add_surface(
        self,
        s: Surface,
        color: Color,
        opacity: float,
        specular: float,
        rgb: np.ndarray | None = None,
    ) -> None:
        """`rgb` (V, 3) uint8 per-vertex colours replace `color` (regions, field colouring)."""
        vtk = self.vtk
        mapper = vtk.vtkPolyDataMapper()
        pd = self.polydata(s)
        if rgb is not None:
            from vtkmodules.util.numpy_support import numpy_to_vtk

            arr = numpy_to_vtk(np.ascontiguousarray(rgb, dtype=np.uint8), deep=True)
            arr.SetName("colours")
            pd.GetPointData().SetScalars(arr)
            mapper.SetInputData(pd)
            mapper.ScalarVisibilityOn()
            mapper.SetScalarModeToUsePointData()
            mapper.SetColorModeToDirectScalars()
        else:
            mapper.SetInputData(pd)
            mapper.ScalarVisibilityOff()
        if opacity < 1.0:
            # a shell that lies on the solid (a sharp 0 -> 1 edge) must lose the depth test
            # there, or the two z-fight into stripes
            mapper.SetRelativeCoincidentTopologyPolygonOffsetParameters(4.0, 64.0)
        actor = vtk.vtkActor()
        actor.SetMapper(mapper)
        p = actor.GetProperty()
        p.SetColor(*color)
        p.SetOpacity(opacity)
        p.SetInterpolationToPhong()
        p.SetAmbient(0.10)
        p.SetDiffuse(0.80)
        p.SetSpecular(specular)
        p.SetSpecularPower(40.0)
        if opacity < 1.0:
            p.BackfaceCullingOn()
        self.ren.AddActor(actor)
        self.actors.append(actor)

    def add_source(
        self,
        output,
        color: Color,
        opacity: float = 1.0,
        *,
        lighting: bool = True,
        line_width: float | None = None,
        texture=None,
        wireframe: bool = False,
    ) -> None:
        """An actor for a vtkPolyData `output` (overlay geometry)."""
        vtk = self.vtk
        mapper = vtk.vtkPolyDataMapper()
        mapper.SetInputData(output)
        mapper.ScalarVisibilityOff()
        actor = vtk.vtkActor()
        actor.SetMapper(mapper)
        p = actor.GetProperty()
        p.SetColor(*color)
        p.SetOpacity(opacity)
        p.SetLighting(lighting)
        if lighting:
            p.SetInterpolationToPhong()
            p.SetAmbient(0.25)
            p.SetDiffuse(0.75)
            p.SetSpecular(0.3)
            p.SetSpecularPower(30.0)
        if line_width is not None:
            p.SetLineWidth(line_width)
        if wireframe:
            p.SetRepresentationToWireframe()
        if texture is not None:
            actor.SetTexture(texture)
        self.ren.AddActor(actor)
        self.actors.append(actor)

    def add_shadow(self, occ: np.ndarray, lo: np.ndarray, hi: np.ndarray, z: float) -> None:
        vtk = self.vtk
        from vtkmodules.util.numpy_support import numpy_to_vtk

        plane = vtk.vtkPlaneSource()
        plane.SetOrigin(lo[0], lo[1], z)
        plane.SetPoint1(hi[0], lo[1], z)
        plane.SetPoint2(lo[0], hi[1], z)
        nx, ny = occ.shape
        rgba = np.zeros((ny, nx, 4), dtype=np.uint8)  # VTK images are x-fastest
        rgba[..., :3] = (25, 30, 40)
        rgba[..., 3] = np.round(occ.T * 255).astype(np.uint8)
        img = vtk.vtkImageData()
        img.SetDimensions(nx, ny, 1)
        arr = numpy_to_vtk(rgba.reshape(-1, 4), deep=True)
        arr.SetNumberOfComponents(4)
        img.GetPointData().SetScalars(arr)
        tex = vtk.vtkTexture()
        tex.SetInputData(img)
        tex.InterpolateOn()
        mapper = vtk.vtkPolyDataMapper()
        mapper.SetInputConnection(plane.GetOutputPort())
        actor = vtk.vtkActor()
        actor.SetMapper(mapper)
        actor.SetTexture(tex)
        p = actor.GetProperty()
        p.SetLighting(False)
        p.SetOpacity(0.999)  # rendered in the translucent pass, blended by the texture alpha
        self.ren.AddActor(actor)
        self.actors.append(actor)

    def render(self, view: _View, radius: float) -> np.ndarray:
        vtk = self.vtk
        cam = self.ren.GetActiveCamera()
        cam.SetPosition(*view.position)
        cam.SetFocalPoint(*view.focal)
        cam.SetViewUp(*view.up)
        cam.SetViewAngle(view.fov)
        cam.SetWindowCenter(0.0, view.shift)
        dist = float(np.linalg.norm(view.position - view.focal))
        cam.SetClippingRange(max(dist - 3 * radius, 1e-3 * dist), dist + 3 * radius)
        if self.ssao is not None:
            self.ssao.SetRadius(0.1 * radius)
            self.ssao.SetBias(0.002 * radius)
        self.win.Render()
        from vtkmodules.util.numpy_support import vtk_to_numpy

        w, h = self.win.GetSize()
        buf = vtk.vtkUnsignedCharArray()
        self.win.GetPixelData(0, 0, w - 1, h - 1, 0, buf, 0)  # back buffer, RGB
        img = vtk_to_numpy(buf).reshape(h, w, 3)
        return np.ascontiguousarray(img[::-1])


_SCENES: dict = {}
_QUIET = {"EGL_LOG_LEVEL": "fatal", "MESA_LOG_LEVEL": "fatal"}


@contextlib.contextmanager
def _vtk_quiet():
    """Silence VTK warnings and Mesa's EGL probing messages for one render, then restore the
    process state (Mesa reads its log level when the context is created, inside this block)."""
    import vtk

    added = [k for k in _QUIET if k not in os.environ]
    for k in added:
        os.environ[k] = _QUIET[k]
    warn = vtk.vtkObject.GetGlobalWarningDisplay()
    vtk.vtkObject.GlobalWarningDisplayOff()
    try:
        yield
    finally:
        vtk.vtkObject.SetGlobalWarningDisplay(warn)
        for k in added:
            os.environ.pop(k, None)


def _render_vtk(rho, grid: GridMeta, view: _View, style: Style, size, items=None) -> np.ndarray:
    with _vtk_quiet():
        return _render_vtk_scene(rho, grid, view, style, size, items)


def _render_vtk_scene(
    rho, grid: GridMeta, view: _View, style: Style, size, items: Items | None
) -> np.ndarray:
    key = (tuple(size), style.ambient_occlusion, style.background_top, style.background_bottom)
    scene = _SCENES.get(key)
    if scene is None:
        scene = _SCENES[key] = _VtkScene(tuple(size), style)
    scene.clear()
    u = max(1, int(style.upsample))
    fine = _upsample(rho, u)
    lo, hi = grid.extent
    radius = float(np.linalg.norm(hi - lo) / 2)
    if style.shadow:
        pad = max(2, int(0.15 * max(grid.shape[:2])))
        occ = _shadow_map(rho, grid, pad)
        lo2 = lo[:2] - pad * grid.h
        hi2 = hi[:2] + pad * grid.h
        scene.add_shadow(occ, lo2, hi2, lo[2] - 0.02 * radius)
    solid = isosurface(fine, grid, style.iso, u)
    if solid is not None:
        rgb = items.colours(solid, style) if items is not None else None
        scene.add_surface(solid, style.material, 1.0, 0.25, rgb)
    tint = _grey_tint(style)
    for level, alpha in zip(style.grey_levels, style.grey_opacity, strict=True):
        if alpha < 0.005:
            continue
        shell = isosurface(fine, grid, level, u)
        if shell is not None:
            scene.add_surface(shell, tint, alpha, 0.1)
    if items is not None:
        items.add_vtk(scene)
        lo2, hi2 = items.extent
        radius = max(radius, float(np.linalg.norm(hi2 - lo2) / 2))
    return scene.render(view, radius)


# --- matplotlib


def _render_mpl(rho, grid: GridMeta, camera: Camera, view: _View, style: Style, size, items=None):
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection

    w, h = size
    dpi = 100
    fig = Figure(figsize=(w / dpi, h / dpi), dpi=dpi)  # no pyplot: no global backend or state
    canvas = FigureCanvasAgg(fig)
    top = np.array(style.background_top)
    bottom = np.array(style.background_bottom)
    grad = np.linspace(0, 1, 64)[:, None, None] * (bottom - top) + top
    bg = fig.add_axes((0, 0, 1, 1))
    bg.imshow(np.repeat(grad, 2, axis=1), aspect="auto", extent=(0, 1, 0, 1))
    bg.set_axis_off()
    strip = -view.shift
    ax = fig.add_axes((0, strip, 1, 1 - strip), projection="3d", computed_zorder=False)
    ax.set_axis_off()
    ax.patch.set_alpha(0.0)
    lo, hi = grid.extent
    back, _, _ = _basis(camera.azimuth, camera.elevation)
    light = back + np.array([0.3, -0.2, 0.9])
    light /= np.linalg.norm(light)
    fine = _upsample(rho, 1)
    layers = [(style.iso, style.material, 1.0)]
    tint = _grey_tint(style)
    layers += [
        (lv, tint, a)
        for lv, a in zip(style.grey_levels, style.grey_opacity, strict=True)
        if a >= 0.005
    ]
    for level, color, alpha in layers:
        s = isosurface(fine, grid, level, 1)
        if s is None:
            continue
        tris = s.verts[s.faces]
        n = s.normals[s.faces].mean(axis=1)
        n /= np.linalg.norm(n, axis=1, keepdims=True) + 1e-12
        shade = 0.35 + 0.65 * np.clip(n @ light, 0.0, 1.0)
        rgb = shade[:, None] * np.array(color)
        rgba = np.concatenate([rgb, np.full((len(shade), 1), alpha)], 1)
        ax.add_collection3d(Poly3DCollection(tris, facecolors=rgba, linewidths=0))
    if items is not None:
        items.add_mpl(ax)
        lo, hi = items.extent
    centre = (lo + hi) / 2
    r = float(np.linalg.norm(hi - lo) / 2) / camera.margin
    ax.set_xlim(centre[0] - r, centre[0] + r)
    ax.set_ylim(centre[1] - r, centre[1] + r)
    ax.set_zlim(centre[2] - r, centre[2] + r)
    ax.set_box_aspect((1, 1, 1), zoom=1.5)
    ax.view_init(elev=camera.elevation, azim=camera.azimuth)
    canvas.draw()
    img = np.asarray(canvas.buffer_rgba())[..., :3].copy()
    return img


# ----------------------------------------------------------------------------- overlay


@functools.cache
def _font(px: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    import matplotlib

    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    path = os.path.join(matplotlib.get_data_path(), "fonts", "ttf", name)
    return ImageFont.truetype(path, px)


@dataclass
class _Layout:
    w: int
    h: int
    s: float = field(init=False)

    def __post_init__(self):
        self.s = self.h / 720.0

    def px(self, v: float) -> int:
        return max(1, round(v * self.s))


def draw_overlay(img: np.ndarray, ov: Overlay, style: Style) -> np.ndarray:
    h, w = img.shape[:2]
    L = _Layout(w, h)
    base = Image.fromarray(img).convert("RGBA")
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    sh = round(style.strip * h)
    y0 = h - sh
    d.rectangle((0, y0, w, h), fill=(15, 23, 42, 215))
    pad = L.px(28)
    label_f, value_f, note_f = _font(L.px(17)), _font(L.px(30), bold=True), _font(max(L.px(13), 9))
    ty = y0 + (sh - L.px(17) - L.px(6) - L.px(30) - L.px(4) - L.px(13)) // 2

    x = pad
    dash = "\u2014"
    fields = [
        ("step", dash if ov.iteration is None else f"{ov.iteration}", ""),
        (
            "objective",
            dash if ov.objective is None else f"{ov.objective:.2f}\u00d7",
            f"vs {ov.objective_baseline}",
        ),
        ("volume", dash if ov.volume is None else f"{100 * ov.volume:.1f} %", ""),
    ]
    for label, value, note in fields:
        d.text((x, ty), label, font=label_f, fill=(148, 163, 184, 255))
        vy = ty + L.px(17) + L.px(6)
        d.text((x, vy), value, font=value_f, fill=(248, 250, 252, 255))
        if note:
            d.text((x, vy + L.px(30) + L.px(4)), note, font=note_f, fill=(148, 163, 184, 255))
        col = max(d.textlength(t, font=f) for t, f in ((label, label_f), (value, value_f),
                                                         (note, note_f)))  # fmt: skip
        x += int(col) + L.px(32)

    text, bg, fg = BADGES.get(ov.status, BADGES["unknown"])
    badge_f = _font(L.px(22), bold=True)
    bw = int(d.textlength(text, font=badge_f)) + 2 * L.px(18)
    bh = L.px(44)
    bx1 = w - pad
    bx0 = bx1 - bw
    detail_f = _font(L.px(16))
    has_detail = bool(ov.status_detail)
    by0 = y0 + (sh - bh - (L.px(22) if has_detail else 0)) // 2
    d.rounded_rectangle((bx0, by0, bx1, by0 + bh), radius=L.px(10), fill=bg + (255,))
    d.text(((bx0 + bx1) // 2, by0 + bh // 2), text, font=badge_f, fill=fg + (255,), anchor="mm")
    if has_detail:
        d.text(
            (bx1, by0 + bh + L.px(6)),
            ov.status_detail,
            font=detail_f,
            fill=(203, 213, 225, 255),
            anchor="ra",
        )

    # sparkline between the numbers and the badge (and its detail line)
    left = bx0
    if has_detail:
        left = min(left, bx1 - int(d.textlength(ov.status_detail, font=detail_f)))
    sx0 = x
    sx1 = min(left - L.px(32), sx0 + L.px(420))
    if len(ov.history) >= 2 and sx1 - sx0 > L.px(60):
        sy0, sy1 = y0 + L.px(18), h - L.px(18)
        muted = (148, 163, 184, 255)
        d.text((sx0, sy0 - L.px(2)), "convergence", font=_font(L.px(14)), fill=muted)
        sy0 += L.px(18)
        vals = np.asarray(ov.history, dtype=float)
        ok = np.isfinite(vals)
        if ok.sum() >= 2:
            lo_v, hi_v = float(vals[ok].min()), float(vals[ok].max())
            span = hi_v - lo_v if hi_v > lo_v else 1.0
            xs = np.linspace(sx0, sx1, len(vals))
            ys = sy1 - (np.where(ok, vals, lo_v) - lo_v) / span * (sy1 - sy0)
            # the baseline resets: a tick, and the line is not joined across it
            for i in ov.resets:
                if 0 < i < len(vals):
                    xt = (xs[i - 1] + xs[i]) / 2
                    d.line([(xt, sy0), (xt, sy1)], fill=(251, 191, 36, 255), width=L.px(2))
            cuts = sorted({0, len(vals), *(i for i in ov.resets if 0 < i < len(vals))})
            for a, b in zip(cuts[:-1], cuts[1:], strict=True):
                seg = [(xs[i], ys[i]) for i in range(a, b) if ok[i]]
                if len(seg) >= 2:
                    d.line(seg, fill=(56, 189, 248, 255), width=L.px(3))
            last = int(np.flatnonzero(ok)[-1])
            r = L.px(5)
            xe, ye = xs[last], ys[last]
            d.ellipse((xe - r, ye - r, xe + r, ye + r), fill=(248, 250, 252, 255))

    if ov.title:
        d.text((pad, L.px(22)), ov.title, font=_font(L.px(20), bold=True), fill=(30, 41, 59, 230))
    if ov.subtitle:
        d.text((pad, L.px(48)), ov.subtitle, font=_font(L.px(14)), fill=(51, 65, 85, 220))
    if ov.caption and ov.caption_alpha > 0:
        a = float(np.clip(ov.caption_alpha, 0.0, 1.0))
        cf = _font(L.px(28), bold=True)
        tw = d.textlength(ov.caption, font=cf)
        cx, cy = w // 2, L.px(92)
        px_, py_ = L.px(22), L.px(14)
        d.rounded_rectangle(
            (cx - tw / 2 - px_, cy - L.px(14) - py_, cx + tw / 2 + px_, cy + L.px(14) + py_),
            radius=L.px(14),
            fill=(15, 23, 42, round(215 * a)),
        )
        d.text((cx, cy), ov.caption, font=cf, fill=(248, 250, 252, round(255 * a)), anchor="mm")
    return np.asarray(Image.alpha_composite(base, layer).convert("RGB"))
