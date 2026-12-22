"""Problem v3 (docs/ledger.md, row "Problem v3 (drone)"): the frame is a free body under inertia
relief, held by a three-node clamp, so a hub-less frame is a mechanism and no post is ground.
h = 6 keeps the solves short; scales are 1 per case (only ratios between solves are compared)."""

import pytest
import torch

from tests.examples.drone_frame.helpers import DEFAULT
from trabec.examples import load_problem
from trabec.examples.drone_frame.cases import parse_params
from trabec.examples.drone_frame.geometry import build_frame
from trabec.examples.drone_frame.loads import load_basis
from trabec.problem.domain import cell_centres
from trabec.problem.loads import LoadBasis
from trabec.problem.reference import anchors_attached, design_volume_fraction
from trabec.problem.spec import load_run
from trabec.report.export import check_printable, to_mesh
from trabec.topopt.optimize import DesignRefused, evaluate_binary
from trabec.topopt.robust import NotConverged, void_removed_gram, void_removed_solve

H = 6.0
# one load of each kind keeps the solves short (each needs inertia relief to balance)
SOME = ("thrust_0", "foot_1", "yaw", "crash_2_x", "crash_3_y")


def some(basis: LoadBasis) -> LoadBasis:
    keep = [basis.names.index(n) for n in SOME]
    return LoadBasis(F=basis.F[keep], names=SOME, fixed=basis.fixed)


@pytest.fixture(scope="module")
def v3():
    p = load_problem(DEFAULT, h_mm=H)
    ref = p.reference(p.settings.volume_fraction)
    p = load_problem(DEFAULT, h_mm=H, volume_fraction=design_volume_fraction(ref, p.domain))
    frame = build_frame(parse_params(load_run(DEFAULT)[1], DEFAULT.parent).frame, H)
    return p, ref, frame, [1.0] * len(p.cases)


def test_reference_is_one_body_and_evaluates_finite(v3):
    p, ref, _, scales = v3
    pc = check_printable(ref, p.anchors, to_mesh(ref.double(), p.domain))
    assert (pc.components, pc.detached_anchors) == (1, [])
    assert anchors_attached(ref, p.anchors)
    out = evaluate_binary(ref, p.domain, p.basis, p.cases, p.settings, scales=scales)
    assert torch.isfinite(torch.tensor(out["overall"]["J"])) and out["overall"]["J"] > 0
    assert out["floating_cells_removed"] == 0


def test_compliance_does_not_depend_on_the_clamped_post(v3):
    """The clamp carries next to no reaction (diagnosis: J 2.646289 vs 2.646209 on post 0 vs 2),
    so the Gram matrix of the balanced loads is the same whichever post holds it."""
    p, ref, frame, _ = v3
    G = [
        void_removed_gram(ref, p.domain, some(load_basis(frame, clamp_post=i)), p.settings.material)
        for i in (0, 3)
    ]
    a, b = G[0].diagonal(), G[1].diagonal()  # each load's compliance
    rel = ((b - a).abs() / a).max().item()
    assert rel < 1e-3, rel


def test_cutting_the_hub_leaves_a_mechanism(v3):
    """Under v2 (four clamped posts) cutting the reference in two along x cost 0.65 % of J; under
    v3 the half without the clamp is a free body under unbalanced load, so no solve converges."""
    p, ref, _, scales = v3
    d = p.domain
    X, _, _ = cell_centres(d.design.shape, d.h_mm, d.origin_mm)
    cut = ref & ~(((X - 99.0).abs() < 6.0) & d.design)
    with pytest.raises(DesignRefused, match="not connected"):
        evaluate_binary(cut, d, p.basis, p.cases, p.settings, scales=scales)
    # the same iteration budget solves the intact reference (about 70 iterations) ...
    void_removed_solve(ref, d, some(p.basis), p.settings.material, max_iter=300)
    # ... and not the cut one: its compliance is infinite
    with pytest.raises(NotConverged):
        void_removed_solve(cut, d, some(p.basis), p.settings.material, max_iter=300)
