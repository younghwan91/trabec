"""Comparison against a reference design at equal mass, and the helpers an example's reference
design needs (examples build the reference itself). A "material" is a bool layout (nx, ny, nz)
of filled cells, as opposed to `Domain.design`, the cells an optimiser may change. Units mm;
compliance in N mm; array axes (x, y, z)."""

from __future__ import annotations

import math
from collections.abc import Mapping

import numpy as np
import torch
from scipy import ndimage

from trabec.problem.domain import Domain


def design_volume_fraction(material: torch.Tensor, domain: Domain) -> float:
    """Fraction of the domain's design cells that are filled in the bool material layout
    `material` (nx, ny, nz). Solid cells are excluded from numerator and denominator, the same
    count as the optimiser's volume constraint (mean density over design cells)."""
    return float((material & domain.design).sum()) / float(domain.design.sum())


def anchors_attached(material: torch.Tensor, anchors: Mapping[str, torch.Tensor]) -> bool:
    """Every anchor has a cell in the largest face-connected component of `material`."""
    arr = material.numpy()
    labels, n = ndimage.label(arr, structure=ndimage.generate_binary_structure(3, 1))
    if n == 0:
        return False
    main = int(np.argmax(ndimage.sum(arr, labels, index=np.arange(1, n + 1)))) + 1
    return all(bool((labels[m.numpy()] == main).any()) for m in anchors.values())


def reference_x_init(material: torch.Tensor, domain: Domain) -> torch.Tensor:
    """Design variables (nx, ny, nz) that reproduce the bool material layout `material` after
    filter and projection: 0.9 on filled design cells, 0.1 on empty ones. Solid and void cells
    are not variables and are set to 0."""
    if material.shape != domain.design.shape:
        raise ValueError(
            f"material shape {tuple(material.shape)} != domain {tuple(domain.design.shape)}"
        )
    x = torch.where(material, 0.9, 0.1).to(torch.float64)
    return torch.where(domain.design, x, torch.zeros_like(x))


def _check_results(optimised: dict, reference: dict) -> list[str]:
    names = []
    for label, res in (("optimised", optimised), ("reference", reference)):
        try:
            cases = res["cases"]
            for entry in (*cases.values(), res["overall"]):
                if not {"mean", "std"} <= entry.keys():
                    raise KeyError(f"mean/std missing in {sorted(entry)}")
            float(res["volume_fraction"])
        except (AttributeError, KeyError, TypeError) as e:
            raise ValueError(
                f"{label} result lacks 'cases', 'overall' mean/std or 'volume_fraction': {e!r}"
            ) from e
        names.append(sorted(cases))
    if names[0] != names[1]:
        raise ValueError(f"load cases differ: optimised {names[0]} vs reference {names[1]}")
    return names[0]


def _side(entry: dict, label: str, where: str) -> tuple[float, float]:
    try:
        mean, std = float(entry["mean"]), float(entry["std"])
    except (TypeError, ValueError) as e:
        raise ValueError(f"{where}: {label} mean and std must be numbers: {e}") from e
    if not (math.isfinite(mean) and mean > 0.0):
        raise ValueError(f"{where}: {label} mean compliance must be positive, got {mean}")
    if not (math.isfinite(std) and std >= 0.0):
        raise ValueError(f"{where}: {label} std must be finite and >= 0, got {std}")
    return mean, std


def _gain(opt: dict, ref: dict, where: str) -> dict:
    mo, so = _side(opt, "optimised", where)
    mr, sr = _side(ref, "reference", where)
    return {
        "gain": mr / mo - 1.0,
        "optimised": {"mean": mo, "std": so},
        "reference": {"mean": mr, "std": sr},
    }


_REMOVAL_KEYS = ("floating_components_removed", "floating_cells_removed")


def _removal(res: dict, label: str) -> dict:
    """Floating-material removal recorded by `evaluate_binary` (counts default to 0 and the
    record is marked "absent" when a result predates the removal keys)."""
    present = any(k in res for k in (*_REMOVAL_KEYS, "volume_fraction_before_removal"))
    out = {"status": "recorded" if present else "absent"}
    for key in _REMOVAL_KEYS:
        n = res.get(key, 0)
        if isinstance(n, bool) or not isinstance(n, int) or n < 0:
            raise ValueError(f"{label} {key} must be a nonnegative integer, got {n!r}")
        out[key] = n
    before = res.get("volume_fraction_before_removal")
    out["before"] = None if before is None else float(before)
    return out


def compare_to_reference(
    optimised: dict, reference: dict, allow_mass_mismatch: bool = False
) -> dict:
    """Stiffness gain of the optimised design over the reference at equal mass.

    Both inputs are `evaluate_binary` results with compliance c = f^T u, each also carrying
    the design-cell fraction from `design_volume_fraction`:
    {"cases": {name: {"mean": float, "std": float, "weight": float}},
     "overall": {"mean": float, "std": float, "J": float},
     "volume_fraction": float}
    and optionally the floating-material removal record: "volume_fraction_before_removal",
    "floating_components_removed", "floating_cells_removed" (then `volume_fraction` is the
    delivered part, after removal).
    Gain = reference mean / optimised mean - 1, per case and overall (0.25 = 25 % stiffer).
    Each entry carries both sides' mean and +-sigma. No sigma is derived for the gain: both
    sides' sigmas come from the same load scenarios, so they are correlated and cannot be
    combined as independent errors.

    The output also holds both volume fractions, `mass_mismatch` (|opt - ref| / ref) and
    `equal_mass`, on the delivered fractions. Next to them: both sides' fraction before
    removal (None if not recorded), `floating_cells_removed` and `floating_components_removed`
    (0 if not recorded) and `floating_removal` ("recorded" or "absent" per side); when any cells
    were removed the output carries "note": "floating material removed before comparison". A
    mismatch above 1 % raises ValueError unless `allow_mass_mismatch` is True, in which case
    `equal_mass` is False. The gain is never corrected for mass.
    """
    names = _check_results(optimised, reference)
    vo, vr = float(optimised["volume_fraction"]), float(reference["volume_fraction"])
    if not (math.isfinite(vo) and math.isfinite(vr) and vo > 0.0 and vr > 0.0):
        raise ValueError(f"volume fractions must be positive, got {vo} and {vr}")
    mismatch = abs(vo - vr) / vr
    ro, rr = _removal(optimised, "optimised"), _removal(reference, "reference")
    if mismatch > 0.01 and not allow_mass_mismatch:
        raise ValueError(
            f"mass mismatch {mismatch:.1%} (optimised {vo:.4f}, reference {vr:.4f}) exceeds 1 %; "
            "run the optimisation at design_volume_fraction(reference, domain) or pass "
            "allow_mass_mismatch=True"
        )
    out = {
        "cases": {
            n: _gain(optimised["cases"][n], reference["cases"][n], f"case {n}") for n in names
        },
        "overall": _gain(optimised["overall"], reference["overall"], "overall"),
        "volume_fraction": {"optimised": vo, "reference": vr},
        "mass_mismatch": mismatch,
        "equal_mass": mismatch <= 0.01,
        "volume_fraction_before_removal": {"optimised": ro["before"], "reference": rr["before"]},
    }
    for key in _REMOVAL_KEYS:
        out[key] = {"optimised": ro[key], "reference": rr[key]}
    out["floating_removal"] = {"optimised": ro["status"], "reference": rr["status"]}
    if ro["floating_cells_removed"] or rr["floating_cells_removed"]:
        out["note"] = "floating material removed before comparison"
    return out
