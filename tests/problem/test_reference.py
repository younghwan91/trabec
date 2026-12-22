import pytest
import torch

from trabec.problem.domain import Domain
from trabec.problem.reference import (
    anchors_attached,
    compare_to_reference,
    design_volume_fraction,
    reference_x_init,
)


def bar_domain():
    """6 x 1 x 1 bar: solid cells at both ends, design in between."""
    solid = torch.zeros(6, 1, 1, dtype=torch.bool)
    solid[0] = solid[5] = True
    return Domain(
        design=~solid,
        solid=solid,
        void=torch.zeros_like(solid),
        h_mm=1.0,
        origin_mm=(0.0, 0.0, 0.0),
    )


def test_design_volume_fraction_counts_design_cells_only():
    d = bar_domain()
    assert design_volume_fraction(d.design, d) == 1.0
    assert design_volume_fraction(d.solid, d) == 0.0
    half = d.solid.clone()
    half[1:3] = True
    assert design_volume_fraction(half, d) == 0.5


def test_anchors_attached_needs_every_anchor_in_the_main_body():
    d = bar_domain()
    anchors = {"left": d.solid & (torch.arange(6) == 0)[:, None, None], "right": d.solid.clone()}
    anchors["right"][0] = False
    assert anchors_attached(d.active, anchors)
    broken = d.active.clone()
    broken[4] = False  # the right end is cut off from the larger left part
    assert not anchors_attached(broken, anchors)
    assert anchors_attached(broken, {"left": anchors["left"]})
    assert not anchors_attached(torch.zeros_like(broken), anchors)


def test_x_init_keeps_only_design_cells():
    d = bar_domain()
    x = reference_x_init(d.active, d)
    assert x.dtype == torch.float64
    # 0.9 passes through float32 in torch.where (as on main): equal to 0.9 to float32 precision
    assert torch.allclose(x[d.design], torch.tensor(0.9, dtype=torch.float64), rtol=1e-7, atol=0)
    assert (x[~d.design] == 0).all()
    with pytest.raises(ValueError, match="shape"):
        reference_x_init(torch.zeros(3, 3, 3, dtype=torch.bool), d)


def _result(scale, std=0.1, vf=0.3):
    cases = {n: {"mean": scale * (i + 1.0), "std": std, "weight": 1.0} for i, n in enumerate("abc")}
    return {
        "cases": cases,
        "overall": {"mean": 3.0 * scale, "std": std, "J": 1.0},
        "volume_fraction": vf,
    }


def test_gain_is_zero_against_itself():
    r = _result(2.0)
    out = compare_to_reference(r, r)
    assert out["overall"]["gain"] == pytest.approx(0.0)
    assert all(c["gain"] == pytest.approx(0.0) for c in out["cases"].values())
    assert out["equal_mass"] is True and out["mass_mismatch"] == 0.0


def test_gain_is_reference_over_optimised_minus_one():
    out = compare_to_reference(_result(1.0, 0.05), _result(1.5, 0.2))
    assert out["overall"]["gain"] == pytest.approx(0.5)
    assert out["cases"]["b"]["gain"] == pytest.approx(0.5)
    assert out["overall"]["optimised"]["std"] == 0.05
    assert out["overall"]["reference"]["std"] == 0.2
    assert out["volume_fraction"] == {"optimised": 0.3, "reference": 0.3}


def test_mass_mismatch_raises_unless_allowed():
    opt, ref = _result(1.0, vf=0.30), _result(1.5, vf=0.31)
    with pytest.raises(ValueError, match="mass mismatch"):
        compare_to_reference(opt, ref)
    out = compare_to_reference(opt, ref, allow_mass_mismatch=True)
    assert out["equal_mass"] is False
    assert out["mass_mismatch"] == pytest.approx(0.01 / 0.31)
    assert out["overall"]["gain"] == pytest.approx(0.5)  # not corrected for mass
    assert compare_to_reference(_result(1.0, vf=0.3), _result(1.5, vf=0.3025))["equal_mass"]


def test_compare_rejects_bad_inputs():
    bad = _result(1.0)
    del bad["cases"]["c"]
    with pytest.raises(ValueError, match="load cases differ"):
        compare_to_reference(bad, _result(1.0))
    zero = _result(1.0)
    zero["overall"]["mean"] = 0.0
    with pytest.raises(ValueError, match="positive"):
        compare_to_reference(zero, _result(1.0))
    neg_std = _result(1.0)
    neg_std["cases"]["a"]["std"] = -0.1
    with pytest.raises(ValueError, match="std"):
        compare_to_reference(_result(1.0), neg_std)
    nan_std = _result(1.0)
    nan_std["overall"]["std"] = float("nan")
    with pytest.raises(ValueError, match="std"):
        compare_to_reference(nan_std, _result(1.0))
    none_mean = _result(1.0)
    none_mean["cases"]["b"]["mean"] = None
    with pytest.raises(ValueError, match="must be numbers"):
        compare_to_reference(none_mean, _result(1.0))
    no_vf = _result(1.0)
    del no_vf["volume_fraction"]
    with pytest.raises(ValueError, match="volume_fraction"):
        compare_to_reference(no_vf, _result(1.0))
    with pytest.raises(ValueError, match="lacks"):
        compare_to_reference({}, _result(1.0))


def _with_removal(res, before, components, cells):
    """An `evaluate_binary` result that records floating material removed before evaluation:
    `volume_fraction` is the delivered part, after removal."""
    return {
        **res,
        "volume_fraction_before_removal": before,
        "floating_components_removed": components,
        "floating_cells_removed": cells,
    }


def test_mass_is_compared_on_the_delivered_part_after_floating_removal():
    # before removal the optimised part is 3.3 % heavier; the delivered part matches
    opt = _with_removal(_result(1.0, vf=0.3), 0.31, 2, 7)
    ref = _with_removal(_result(1.5, vf=0.3), 0.3, 0, 0)
    out = compare_to_reference(opt, ref)
    assert out["equal_mass"] and out["mass_mismatch"] == 0.0
    assert out["volume_fraction"] == {"optimised": 0.3, "reference": 0.3}
    assert out["volume_fraction_before_removal"] == {"optimised": 0.31, "reference": 0.3}
    assert out["floating_cells_removed"] == {"optimised": 7, "reference": 0}
    assert out["floating_components_removed"] == {"optimised": 2, "reference": 0}
    assert out["floating_removal"] == {"optimised": "recorded", "reference": "recorded"}
    assert out["note"] == "floating material removed before comparison"
    # the delivered fractions still have to match
    with pytest.raises(ValueError, match="mass mismatch"):
        compare_to_reference(_with_removal(_result(1.0, vf=0.28), 0.3, 1, 9), ref)


def test_no_note_when_nothing_floated_away():
    r = _with_removal(_result(1.0), 0.3, 0, 0)
    out = compare_to_reference(r, r)
    assert "note" not in out
    assert out["floating_cells_removed"] == {"optimised": 0, "reference": 0}


def test_results_without_removal_keys_are_marked_absent():
    out = compare_to_reference(_result(1.0), _with_removal(_result(1.5), 0.3, 1, 4))
    assert out["floating_removal"] == {"optimised": "absent", "reference": "recorded"}
    assert out["floating_cells_removed"] == {"optimised": 0, "reference": 4}
    assert out["floating_components_removed"] == {"optimised": 0, "reference": 1}
    assert out["volume_fraction_before_removal"] == {"optimised": None, "reference": 0.3}
    assert out["note"] == "floating material removed before comparison"
    bare = compare_to_reference(_result(1.0), _result(1.5))
    assert bare["floating_removal"] == {"optimised": "absent", "reference": "absent"}
    assert "note" not in bare


@pytest.mark.parametrize("cells", [-1, 1.5, "3"])
def test_bad_removal_counts_are_rejected(cells):
    with pytest.raises(ValueError, match="floating_cells_removed"):
        compare_to_reference(_with_removal(_result(1.0), 0.3, 1, cells), _result(1.5))
