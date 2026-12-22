import functools
import json
from dataclasses import replace
from pathlib import Path

import pytest
import torch
from matplotlib.path import Path as MplPath

from trabec.examples import load_problem
from trabec.examples.drone_frame.geometry import (
    FrameParams,
    build_frame,
    frame_anchors,
    part_mass_g,
)
from trabec.examples.drone_frame.loads import load_basis
from trabec.examples.drone_frame.reference import (
    _plan_mask,
    best_prismatic_plate,
    load_outline,
    outline_credit,
    plate,
    reference_design,
)
from trabec.fem.element import hex8_ke
from trabec.fem.solve import solve
from trabec.problem.loads import LoadBasis, nodes_of
from trabec.problem.reference import anchors_attached, design_volume_fraction, reference_x_init
from trabec.problem.spec import load_run
from trabec.report.export import check_printable, to_mesh
from trabec.topopt.density import physical_density
from trabec.topopt.robust import gram, void_removed_gram

ROOT = Path(__file__).resolve().parents[3]
OUTLINE = ROOT / "problems" / "reference" / "x_frame_outline.json"
YAML = ROOT / "problems" / "drone_frame.yaml"
VF = load_run(YAML)[2].volume_fraction  # the default problem's
CREDIT = (
    "Reference outline derived from JeNo 5.1 by nochamo and Jéjé FPV (WE are FPV), CC BY 4.0, "
    "modified (rescaled, extruded)"
)


@functools.cache
def _frame(h_mm):
    """Each grid is built once per test session (the h = 3 mm frame takes a while)."""
    return build_frame(FrameParams(), h_mm)


@pytest.fixture(scope="module", params=[6.0, 3.0], ids=["h6", "h3"])
def frame(request):
    return _frame(request.param)


@pytest.fixture(scope="module")
def domain(frame):
    return frame.domain


@pytest.fixture(scope="module")
def anchors(frame):
    return frame_anchors(frame)


@pytest.fixture(scope="module")
def outline(frame):
    return load_outline(OUTLINE, frame)


@pytest.fixture(scope="module")
def reference(frame, outline, anchors):
    return reference_design(frame, outline, anchors, VF)


def _printable(design, frame):
    return check_printable(design, frame_anchors(frame), to_mesh(design.double(), frame.domain))


def _square(cx, cy, half):
    return [
        [cx - half, cy - half],
        [cx + half, cy - half],
        [cx + half, cy + half],
        [cx - half, cy + half],
    ]


@pytest.fixture(scope="module")
def wide_outline(tmp_path_factory):
    """Octagonal plate with four lightening holes: much more plan area than the X frame, so the
    extrusion is thinner than the slab. Written to JSON to exercise holes through load_outline."""
    octagon = [
        [88, 70],
        [70, 88],
        [-70, 88],
        [-88, 70],
        [-88, -70],
        [-70, -88],
        [70, -88],
        [88, -70],
    ]
    holes = [_square(a, b, 12) for a, b in ((50, 0), (-50, 0), (0, 50), (0, -50))]
    path = tmp_path_factory.mktemp("outline") / "wide.json"
    path.write_text(json.dumps({"polygons": [octagon, *holes]}))
    return path


def _extrusion_layers(design, domain):
    """Number of slab layers that hold material at the cell column (30, 30) mm from the centre."""
    i = int((99 + 30) / domain.h_mm)
    k0 = round(-domain.origin_mm[2] / domain.h_mm)
    return int(design[i, i, k0:].sum())


def test_reference_hits_the_volume(domain, reference):
    # a whole number of layers, so allow half a layer of cells (about 3.5 % of the design
    # volume at h = 6 mm, 2 % at h = 3 mm)
    tol = 0.035 if domain.h_mm > 4 else 0.02
    assert abs(design_volume_fraction(reference, domain) - VF) < tol


def test_reference_is_the_outline_at_6_mm_and_weighs_about_140_g(frame, domain, outline, reference):
    """Problem v2 (R5): JeNo's own arm thickness, 6 mm up from the slab bottom, lands in the
    120-150 g range a 5-inch frame weighs; the solid anchors alone are well below it (problem
    v3 made the motor bosses and bumper struts solid: 33-35 % of the reference, v2 under 30 %)."""
    assert torch.equal(reference, plate(frame, outline, 6.0))
    assert 120.0 <= part_mass_g(reference, domain) <= 150.0
    assert part_mass_g(domain.solid, domain) < 0.4 * part_mass_g(reference, domain)
    # nothing of the outline above the plate except the motor columns, links and solids
    k_plate = round((6.0 - domain.origin_mm[2]) / domain.h_mm)
    above = reference[:, :, k_plate:] & domain.design[:, :, k_plate:]
    assert above.sum() < 0.1 * (reference & domain.design).sum()


def test_design_volume_fraction_counts_design_cells_only(domain):
    assert design_volume_fraction(domain.design, domain) == 1.0
    assert design_volume_fraction(domain.solid, domain) == 0.0
    assert design_volume_fraction(domain.design | domain.solid, domain) == 1.0


def test_reference_is_printable(frame, reference):
    pc = _printable(reference, frame)
    assert pc.ok, pc


def test_reference_respects_masks(domain, reference):
    assert not (reference & domain.void).any()
    assert (reference & domain.solid).sum() == domain.solid.sum()


def test_reference_carries_every_load_on_its_own_material(frame, reference):
    """Every loaded node is touched by a filled cell, so no load of the reference is carried by
    Emin cells alone (review C1: 25-43 % of each crash load once was)."""
    loaded = load_basis(frame).F.abs().sum(dim=(0, 1)) > 0
    assert not (loaded & ~nodes_of(reference)).any()


def _binarize_to_volume(rho, domain, vf):
    """Threshold rho so the design-cell volume matches vf (a local stand-in for the optimiser's
    binarize, which this test does not depend on)."""
    vals = rho[domain.design]
    k = round(vf * vals.numel())
    thr = torch.sort(vals, descending=True).values[k - 1]
    return (rho >= thr) & ~domain.void


def test_x_init_reproduces_the_reference(domain, reference):
    x = reference_x_init(reference, domain)
    assert (x[~domain.design] == 0).all()
    rho = physical_density(x, domain, radius_mm=1.5 * domain.h_mm, beta=8.0)
    back = _binarize_to_volume(rho, domain, design_volume_fraction(reference, domain))
    diff = (back != reference)[domain.design].float().mean()
    assert diff < 0.03


def test_x_init_rejects_a_wrong_shape(domain):
    with pytest.raises(ValueError, match="shape"):
        reference_x_init(torch.zeros(3, 3, 3, dtype=torch.bool), domain)


# symmetries of the plan, as maps of an (nx, ny) array on a grid symmetric about the centre
SYMMETRIES = {
    "flip_x": lambda m: m.flip(0),
    "flip_y": lambda m: m.flip(1),
    "transpose": lambda m: m.transpose(0, 1),
    "anti_transpose": lambda m: m.flip(0).flip(1).transpose(0, 1),
    "rot90": lambda m: torch.rot90(m),
    "rot180": lambda m: m.flip(0).flip(1),
}


def outline_symmetries(outline):
    """Symmetries the outline itself has, found on a 1 mm raster of its own shape."""
    c = (torch.arange(200, dtype=torch.float64) + 0.5) - 100.0
    m = _plan_mask(outline, c, c, 1.0)
    return [name for name, f in SYMMETRIES.items() if torch.equal(f(m), m)]


def test_outline_is_inside_the_slab(frame):
    load_outline(OUTLINE, frame)  # raises when a vertex leaves the rounded-square slab


def _segment_distance(p, ring):
    """Distance from point p (2,) to the closed polygon ring (N, 2), all float64 mm."""
    a, b = ring, torch.roll(ring, -1, dims=0)
    ab = b - a
    t = (((p - a) * ab).sum(1) / (ab * ab).sum(1).clamp(min=1e-12)).clamp(0.0, 1.0)
    return float(torch.linalg.norm(a + t[:, None] * ab - p, dim=1).min())


def test_outline_covers_every_motor(frame, outline):
    """Each domain motor centre lies in the outline's material (inside the outer boundary,
    outside every hole) with a margin, so the reference can't drift off the motors again
    (a uniformly scaled wide X once left them 16 mm beside the arm tips)."""
    centre = frame.params.slab_xy_mm / 2
    for m in frame.motors_mm - centre:
        assert MplPath(outline[0].numpy()).contains_point(m.numpy()), m
        assert not any(MplPath(h.numpy()).contains_point(m.numpy()) for h in outline[1:]), m
        assert min(_segment_distance(m, ring) for ring in outline) > 5.0, m


def test_reference_has_every_symmetry_of_the_outline(domain, outline, reference):
    """Stands in for the plan's `test_outline_is_fourfold_symmetric_and_inside_the_slab`
    (inside the slab: test_outline_is_inside_the_slab). The traced JeNo 5.1 is a wide X whose
    body plates differ front to back, so the real frame has one mirror plane, left-right
    (slab y -> -y), not fourfold symmetry. Assert exactly that, then check the 3D reference
    keeps every symmetry the outline has."""
    syms = outline_symmetries(outline)
    assert syms == ["flip_y"]
    for name in syms:
        assert torch.equal(_apply(name, reference), reference), name


def _apply(name, design):
    return torch.stack([SYMMETRIES[name](design[:, :, k]) for k in range(design.shape[2])], dim=2)


def test_plan_mask_is_symmetric_when_cell_centres_sit_on_edges():
    # square of half 36 mm on a 6 mm grid: centres at +-33 and +-39, edges at +-36 are mid-cell,
    # and a square of half 33 puts centres exactly on the edge
    c = (torch.arange(-17, 17, dtype=torch.float64) + 0.5) * 6.0
    for half in (33.0, 36.0):
        m = _plan_mask([torch.tensor(_square(0, 0, half), dtype=torch.float64)], c, c, 6.0)
        assert torch.equal(m, m.flip(0)) and torch.equal(m, m.flip(1))


def test_thin_extrusion_is_close_and_printable(wide_outline):
    h = 6.0
    f = _frame(h)
    d = f.domain
    outline = load_outline(wide_outline, f)
    assert len(outline) == 5
    ref = reference_design(f, outline, frame_anchors(f), 0.5)
    slab_layers = round(f.params.slab_t_mm / h)
    layers = _extrusion_layers(ref, d)
    assert 0 < layers < slab_layers
    # the closest whole-layer depth
    miss = abs(design_volume_fraction(ref, d) - 0.5)
    for k in (layers - 1, layers + 1):
        assert miss <= abs(design_volume_fraction(plate(f, outline, k * h), d) - 0.5)
    pc = _printable(ref, f)
    assert pc.ok, pc
    # the plate grows up from the slab bottom, and the lightening holes stay empty through it
    k0 = round(-d.origin_mm[2] / h)
    assert ref[int((99 + 30) / h), int((99 + 30) / h), k0 : k0 + layers].all()
    i, j = int((99 + 50) / h), int(99 / h)
    assert not ref[i, j, k0 : k0 + layers].any()


@pytest.mark.parametrize(
    ("which", "target"),
    # at h = 3 the one-layer plate leaves the posts (6-12 mm) floating above it, so 2 layers
    # are the thinnest: 0.095 for the JeNo outline; both targets miss by over a layer
    [("wide", 0.05), ("jeno", 0.03)],
)
def test_unreachable_target_warns_and_returns_the_closest(wide_outline, which, target):
    f = _frame(3.0)
    outline = load_outline(wide_outline if which == "wide" else OUTLINE, f)
    assert not anchors_attached(plate(f, outline, 3.0), frame_anchors(f))
    with pytest.warns(UserWarning, match="more than one layer.*thinner depths detach an anchor"):
        ref = reference_design(f, outline, frame_anchors(f), target)
    assert torch.equal(ref, plate(f, outline, 6.0))
    assert design_volume_fraction(ref, f.domain) > target
    assert _printable(ref, f).ok


def test_target_above_the_full_slab_warns(frame, domain, anchors, outline):
    with pytest.warns(UserWarning, match="full slab thickness"):
        ref = reference_design(frame, outline, anchors, 0.9)
    # the rear body plate at (-40, 0) mm from the centre is filled through the slab
    i, j = int((99 - 40) / domain.h_mm), int(99 / domain.h_mm)
    k0 = round(-domain.origin_mm[2] / domain.h_mm)
    assert ref[i, j, k0:].all()


@pytest.mark.parametrize("vf", [0.0, 1.0])
def test_reference_design_rejects_a_bad_fraction(frame, anchors, outline, vf):
    with pytest.raises(ValueError, match="volume_fraction"):
        reference_design(frame, outline, anchors, vf)


def test_plate_offset_grows_and_shrinks_the_outline_in_plan(frame, domain, outline):
    base = plate(frame, outline, 6.0)
    thin, wide = plate(frame, outline, 6.0, -3.0), plate(frame, outline, 6.0, 3.0)
    assert not (thin & ~base).any() and not (base & ~wide).any()
    vfs = [design_volume_fraction(m, domain) for m in (thin, base, wide)]
    assert vfs[0] < vfs[1] < vfs[2]
    for m in (thin, wide):  # solids, motor columns and bumper links do not move
        assert (m & domain.solid).sum() == domain.solid.sum() and not (m & domain.void).any()


def test_plate_depth_must_be_whole_layers(outline):
    f = _frame(6.0)
    for depth in (9.0, 0.0, 30.0):
        with pytest.raises(ValueError, match="whole number"):
            plate(f, outline, depth)


def _upper_mass(material, domain):
    """Stub objective: filled cells above the slab mid-plane, so deeper plates score worse."""
    k = round((12.0 - domain.origin_mm[2]) / domain.h_mm)
    return float(material[:, :, k:].sum())


_PROPS = load_run(YAML)[2].material
_STUB_BASIS = None  # unused when `evaluate` is given


def _trace(G):
    return float(G.trace())


def _zero_gram(m):
    return torch.zeros(1, 1, dtype=torch.float64)


def test_best_prismatic_plate_compares_depths_at_equal_mass():
    f = _frame(3.0)
    d = f.domain
    outline = load_outline(OUTLINE, f)
    anchors = frame_anchors(f)
    target = design_volume_fraction(reference_design(f, outline, anchors, VF), d)
    seen = []

    def evaluate(m):  # stub Gram matrix: the sweep hands the objective G, not the material
        seen.append(m)
        return torch.tensor([[_upper_mass(m, d)]], dtype=torch.float64)

    sweep = best_prismatic_plate(
        f, outline, anchors, target, _STUB_BASIS, _PROPS, _trace, evaluate=evaluate
    )
    assert [q.depth_mm for q in sweep.plates] == [6.0, 9.0, 12.0, 18.0]
    candidates = [q for q in sweep.plates if not q.skipped]
    assert len(seen) == len(candidates) >= 2
    # at this mass a 12 mm plate needs the outline eroded by ~4.8 mm, which cuts the arm-tip
    # rings and leaves the motors detached
    assert [q.skipped for q in sweep.plates[2:]] == ["the equal-mass offset detaches an anchor"] * 2
    for q in candidates:
        assert abs(q.volume_fraction - target) <= 0.01 * target
        assert q.volume_fraction == design_volume_fraction(q.material, d)
        assert anchors_attached(q.material, anchors)
        assert torch.equal(q.material, plate(f, outline, q.depth_mm, q.offset_mm))
    for q in sweep.plates:
        assert (q.J is None) == bool(q.skipped)
    # the reference's own depth needs (almost) no offset; deeper plates are eroded in plan
    first = sweep.plates[0]
    assert abs(first.offset_mm) < d.h_mm and torch.equal(
        first.material, reference_design(f, outline, anchors, VF)
    )
    offsets = [q.offset_mm for q in candidates]
    assert offsets == sorted(offsets, reverse=True)
    assert sweep.best == min(candidates, key=lambda q: q.J)
    assert sweep.best.depth_mm == 6.0  # the stub prefers the thinnest plate


def test_best_prismatic_plate_skips_depths_off_the_grid():
    f = _frame(6.0)
    outline = load_outline(OUTLINE, f)
    sweep = best_prismatic_plate(
        f, outline, frame_anchors(f), 0.0837, _STUB_BASIS, _PROPS, _trace, (6.0, 9.0),
        evaluate=_zero_gram,
    )  # fmt: skip
    assert sweep.plates[0].skipped == "" and "whole number" in sweep.plates[1].skipped
    assert sweep.best is sweep.plates[0]


def test_best_prismatic_plate_needs_a_reachable_mass():
    f = _frame(6.0)
    outline = load_outline(OUTLINE, f)
    with pytest.raises(ValueError, match="no plate depth reaches the target mass"):
        best_prismatic_plate(
            f, outline, frame_anchors(f), 0.01, _STUB_BASIS, _PROPS, _trace, evaluate=_zero_gram
        )


def test_the_reference_credit_travels_with_the_problem():
    """Problem v2 (R6): CC BY 4.0 needs the designated authors wherever the outline is shown."""
    assert outline_credit(OUTLINE) == CREDIT
    assert load_problem(YAML, h_mm=6.0).credits == (CREDIT,)
    assert CREDIT in (ROOT / "problems" / "reference" / "README.md").read_text()
    meta = json.loads(OUTLINE.read_text())
    assert "nochamo" in meta["author"] and "Jéjé FPV" in meta["author"]


def test_outline_without_a_credit_is_rejected(tmp_path):
    p = tmp_path / "o.json"
    p.write_text(json.dumps({"polygons": [_square(0, 0, 10)]}))
    with pytest.raises(ValueError, match="credit"):
        outline_credit(p)


def test_load_outline_validates(tmp_path, frame):
    def write(polys):
        p = tmp_path / "o.json"
        p.write_text(json.dumps({"polygons": polys}))
        return p

    with pytest.raises(ValueError, match="at least 3"):
        load_outline(write([[[0, 0], [1, 1]]]))
    with pytest.raises(ValueError, match="no polygons"):
        load_outline(write([]))
    missing = tmp_path / "missing.json"
    missing.write_text(json.dumps({"outline": []}))
    with pytest.raises(ValueError, match="'polygons'"):
        load_outline(missing)
    p = tmp_path / "nan.json"
    p.write_text('{"polygons": [[[0, 0], [1, NaN], [1, 0]]]}')
    with pytest.raises(ValueError, match="non-finite"):
        load_outline(p)
    big = write([_square(0, 0, 120)])
    assert load_outline(big)  # fine without a domain
    with pytest.raises(ValueError, match="leaves the slab"):
        load_outline(big, frame)
    corner = write([_square(0, 0, 98)])  # inside the square but outside the rounded corner
    with pytest.raises(ValueError, match="leaves the slab"):
        load_outline(corner, frame)


def test_best_prismatic_plate_choice_ignores_a_near_void_slab():
    """The sweep evaluates each plate with the void removed: a stiff near-void filling around
    the plates (emin_ratio 0.1) changes neither any plate's objective nor the choice, while an
    evaluation that keeps that filling as Emin cells scores every plate visibly stiffer. h = 6
    and two basis loads keep the real solves short; the mass tolerance is widened so the
    deeper plates are candidates too; at the reference's own fraction (0.0837) they detach an
    anchor, so a heavier target (0.25) is used to get three candidates."""
    f = _frame(6.0)
    outline = load_outline(OUTLINE, f)
    anchors = frame_anchors(f)
    full = load_basis(f)
    keep = [full.names.index(n) for n in ("thrust_0", "crash_0_x")]
    basis = LoadBasis(full.F[keep], tuple(full.names[i] for i in keep), full.fixed)
    stiff = replace(_PROPS, emin_ratio=0.1)

    def sweep(props, evaluate=None):
        return best_prismatic_plate(f, outline, anchors, 0.25, basis, props, _trace,
                                    (6.0, 12.0, 18.0), 0.05, evaluate=evaluate)  # fmt: skip

    a, b = sweep(_PROPS), sweep(stiff)
    candidates = [q for q in a.plates if not q.skipped]
    assert len(candidates) == 3
    assert [q.J for q in a.plates] == [q.J for q in b.plates]
    assert a.best.depth_mm == b.best.depth_mm
    G = void_removed_gram(a.best.material, f.domain, basis, _PROPS)
    assert a.best.J == _trace(G)

    def with_emin_void(m):
        # Emin on the empty design cells (the filling), nothing on void (solve refuses that)
        E = torch.where(m, stiff.E0, stiff.Emin).to(torch.float64)
        E = torch.where(f.domain.active, E, 0.0)
        r = solve(E, basis.F.double(), basis.fixed, hex8_ke(stiff.nu), 6.0, tol=1e-8,
                  max_iter=20000, precond="mg", active=f.domain.active)  # fmt: skip
        return gram(basis.F.double(), r.u)

    c = sweep(stiff, with_emin_void)
    for q, r in zip(a.plates, c.plates, strict=True):
        if not q.skipped:
            assert r.J < 0.9 * q.J
