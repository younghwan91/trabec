"""Golden digests of the drone-frame example, captured on main 5a39110 before the generic refactor
and re-captured for problem v2 and for problem v3 (deliberate changes of the problem,
docs/ledger.md).

Refactors that touch problem code must keep these unchanged. Exact sha256 for everything whose
value is exact on any platform (bool masks, the supports, the 1/n basis loads, deterministic case
moments, mask counts). Values that pass through SIMD reductions, conv3d or BLAS (yaw loads,
filtered density, aero penalty, robust objective) can differ in the last bits between CPUs, so they
are pinned by fingerprints at rtol 1e-12 (float64) or 1e-6 (float32); on one machine they are
bit-identical before and after the refactor (checked by a capture script, see the task report).
The applied loads (before inertia relief) are exact; the balanced basis loads pass through a 6 x 6
solve and BLAS sums, so they are pinned by a fingerprint at rtol 1e-12.
Direction cases: the integers, magnitude, sigma and which moment entries are nonzero are exact;
theta0 and the moment values go through libm atan2/cos/exp and are allowed 1 ulp.
"""

import hashlib
import math
from pathlib import Path

import pytest
import torch

from trabec.examples import load_problem
from trabec.examples.drone_frame.aero import _disc_columns
from trabec.examples.drone_frame.cases import parse_params
from trabec.examples.drone_frame.geometry import build_frame
from trabec.examples.drone_frame.loads import applied_loads, load_basis
from trabec.fem.element import hex8_ke
from trabec.problem.reference import design_volume_fraction
from trabec.problem.spec import load_run
from trabec.report.export import check_printable, to_mesh
from trabec.topopt.density import physical_density
from trabec.topopt.robust import objective_and_sensitivity

ROOT = Path(__file__).resolve().parents[3]
YAML = ROOT / "problems" / "drone_frame.yaml"


def build(h_mm: float) -> dict:
    """The example's objects at h_mm through the public API (the only part that changes when
    the API moves; the digests below must not)."""
    p = load_problem(YAML, h_mm=h_mm)
    d = p.domain
    (aero,) = p.penalties
    frame = build_frame(parse_params(load_run(YAML)[1], YAML.parent).frame, h_mm)
    assert torch.equal(frame.domain.design, d.design)
    assert torch.equal(load_basis(frame).F, p.basis.F)
    return {
        "domain": d,
        "anchors": p.anchors,
        "basis": p.basis,
        "applied": applied_loads(frame),
        "cases": p.cases,
        "cases_s0": load_problem(YAML, h_mm=h_mm, direction_sigma_deg=0.0).cases,
        "k": p.settings.k,
        "volume_fraction": p.settings.volume_fraction,
        "disc": lambda like: _disc_columns(frame, like),
        "aero": aero.fn,
        "reference": p.reference,
        "check": lambda design: check_printable(design, p.anchors, to_mesh(design.double(), d)),
        "vf": lambda design: design_volume_fraction(design, d),
    }


def sha(*tensors: torch.Tensor) -> str:
    m = hashlib.sha256()
    for t in tensors:
        t = t.detach().cpu().contiguous()
        m.update(f"{t.dtype}{tuple(t.shape)}".encode())
        m.update(t.numpy().tobytes())
    return m.hexdigest()[:16]


def fingerprint(t: torch.Tensor) -> tuple[float, float, float]:
    """Sum of squares, absolute sum and a position-weighted sum (catches permutations), in
    float64. The weighted sum can cancel to near zero (the balanced loads have zero resultant),
    so `fingerprint_close` bounds its error by the absolute sum, not by its own size."""
    t = t.detach().cpu().double().flatten()
    w = torch.arange(1, t.numel() + 1, dtype=torch.float64) / t.numel()
    return float((t * t).sum()), float(t.abs().sum()), float((t * w).sum())


def digests(h_mm: float) -> dict:
    p = build(h_mm)
    d, basis, cases = p["domain"], p["basis"], p["cases"]
    yaw = basis.names.index("yaw")
    exact_rows = [i for i in range(len(basis.names)) if i != yaw]
    out = {
        "design": sha(d.design),
        "solid": sha(d.solid),
        "void": sha(d.void),
        "active": sha(d.active),
        "origin": tuple(d.origin_mm),
        "anchors": {k: sha(m) for k, m in p["anchors"].items()},
        "names": tuple(basis.names),
        "fixed": sha(basis.fixed),
        "F_exact_rows": sha(p["applied"][exact_rows]),
        "F_yaw": fingerprint(p["applied"][yaw]),
        "F_balanced": fingerprint(basis.F),
        "case_names": tuple(c.name for c in cases),
        "case_weights": tuple(c.weight for c in cases),
        "gaussian_cases": sha(
            *(
                t
                for c in cases
                if c.direction is None and c.scenarios is None
                for t in (c.mean, c.cov)
            )
        ),  # fmt: skip
        "scenario_cases": sha(
            *(
                t
                for c in cases
                if c.scenarios is not None
                for t in (c.mean, c.cov, c.scenarios.probs, c.scenarios.coeffs)
            )
        ),  # fmt: skip
        "s0_cases": sha(*(t for c in p["cases_s0"] for t in (c.mean, c.cov))),
        "directions": tuple(
            (
                c.name,
                c.direction.ix,
                c.direction.iy,
                c.direction.magnitude,
                c.direction.theta0,
                c.direction.sigma,
                tuple(c.mean[c.mean != 0].tolist()),
                tuple(c.cov[c.cov != 0].tolist()),
            )
            for c in cases
            if c.direction is not None
        ),  # fmt: skip
        "direction_support": sha(
            *(t != 0 for c in cases if c.direction is not None for t in (c.mean, c.cov))
        ),
        "disc64": sha(p["disc"](torch.zeros(1, dtype=torch.float64))),
        "disc32": sha(p["disc"](torch.zeros(1, dtype=torch.float32))),
    }
    ref = p["reference"](p["volume_fraction"])
    pc = p["check"](ref)
    out["reference"] = sha(ref)
    out["reference_vf"] = p["vf"](ref)
    out["reference_check"] = (pc.components, pc.watertight, pc.enclosed_voids, pc.detached_anchors)

    g = torch.Generator().manual_seed(123)
    x = torch.rand(d.design.shape, generator=g, dtype=torch.float64)
    rho = physical_density(x, d, 1.5 * h_mm, 4.0)
    rho32 = physical_density(x.float(), d, 1.5 * h_mm, 4.0)
    out["rho"] = fingerprint(rho)
    out["rho_beta0"] = fingerprint(physical_density(x, d, 7.0, 0.0))
    out["rho32"] = fingerprint(rho32)
    for name, r in (("aero", rho), ("aero32", rho32)):
        r = r.clone().requires_grad_(True)
        a = p["aero"](r)
        (grad,) = torch.autograd.grad(a, r)
        out[name] = (float(a.detach()), fingerprint(grad))

    # robust objective and sensitivity of the example's cases on seeded basis displacements: the
    # FEM solve is generic and untouched, so G = U U^T stands in for gram(F, K^-1 F)
    U = torch.randn(len(basis.names), 3, *basis.fixed.shape, generator=g, dtype=torch.float64)
    G = U.flatten(1) @ U.flatten(1).T / U[0].numel()
    dE = 3.0 * rho**2 * 1900.0
    J, dJ = objective_and_sensitivity(G, U, cases, p["k"], dE, hex8_ke(0.35), h_mm)
    out["J"], out["dJ"] = float(J), fingerprint(dJ)
    return out


FLOAT64 = {"F_yaw", "F_balanced", "rho", "rho_beta0", "J", "dJ"}
FLOAT32 = {"rho32"}

# re-captured for problem v3 (docs/ledger.md, row "Problem v3 (drone)"): inertia relief on every
# basis load (motors 4 x 32 g, payload 382 g), a three-node clamp on post 0 instead of four
# clamped post tops, solid motor bosses and bumper struts (design, solid, anchors boss_/strut_,
# reference, aero, rho change; the applied loads, F_exact_rows and F_yaw, the void, the cases and
# the old anchors are unchanged), volume fraction 0.082; CPU float64/float32, threads=1.
# Before: problem v2 on main 30152dc (v2 itself replaced main 5a39110's digests).
GOLDEN: dict[float, dict] = {
    6.0: {
        "design": "d488627eadee9199",
        "solid": "daee6b793c2f9b3d",
        "void": "b1089fc4435c68a7",
        "active": "5465c64e79e12492",
        "origin": (0.0, 0.0, -18.0),
        "anchors": {
            "pad_0": "6ef801fc0c8a45c6",
            "foot_0": "3db4f326a2b545a0",
            "pad_1": "6befcd4e2a7ae222",
            "foot_1": "f2951647b91dac7b",
            "pad_2": "bcfcaf8612e03fd6",
            "foot_2": "2efa405846f3bed8",
            "pad_3": "bc8c3d644bdc3261",
            "foot_3": "1669c996cf6855e1",
            "post_0": "23d2bae3cd9c4b15",
            "post_1": "9f52b1ede7ed6426",
            "post_2": "072045a5b631ae65",
            "post_3": "1f8afd0cf8675737",
            "bumper_0": "b5c365331cdb13b4",
            "boss_0": "85cd250cef3d2597",
            "strut_0": "bd34ef841a4ff726",
            "bumper_1": "6621becaa5b23066",
            "boss_1": "4675c33e71c21898",
            "strut_1": "81735bf93a7a3882",
            "bumper_2": "84ceb1b0b13b7252",
            "boss_2": "2b2a4dac95576a92",
            "strut_2": "5f77a88c216bf603",
            "bumper_3": "1f78f3ea0e3dcee1",
            "boss_3": "226ef01550ed41f5",
            "strut_3": "1c8e86f6676a01f5",
        },
        "names": (
            "thrust_0",
            "thrust_1",
            "thrust_2",
            "thrust_3",
            "foot_0",
            "foot_1",
            "foot_2",
            "foot_3",
            "yaw",
            "crash_0_x",
            "crash_0_y",
            "crash_1_x",
            "crash_1_y",
            "crash_2_x",
            "crash_2_y",
            "crash_3_x",
            "crash_3_y",
        ),
        "fixed": "6379b186aa144e4e",
        "F_exact_rows": "a894bebf1769bc26",
        "F_yaw": (0.0007761614294084277, 0.41194650920340764, 0.0031718569780853486),
        "F_balanced": (1.6976391633301717, 47.64974383390773, -0.0012160213639800244),
        "case_names": (
            "hover",
            "roll",
            "pitch",
            "yaw",
            "landing",
            "crash_0",
            "crash_1",
            "crash_2",
            "crash_3",
        ),
        "case_weights": (1.0, 1.0, 1.0, 1.0, 1.0, 0.25, 0.25, 0.25, 0.25),
        "gaussian_cases": "7487ca6bd719e817",
        "scenario_cases": "a23cc3974334a406",
        "s0_cases": "0e0862d2f9d1bef5",
        "directions": (
            (
                "crash_0",
                9,
                10,
                300.0,
                0.7853981633974483,
                0.5235987755982988,
                (184.95842044616165, 184.95842044616163),
                (10790.382706060891, -8202.996951766287, -8202.996951766287, 10790.3827060609),
            ),
            (
                "crash_1",
                11,
                12,
                300.0,
                -0.7853981633974483,
                0.5235987755982988,
                (184.95842044616165, -184.95842044616163),
                (10790.382706060891, 8202.996951766287, 8202.996951766287, 10790.3827060609),
            ),
            (
                "crash_2",
                13,
                14,
                300.0,
                2.356194490192345,
                0.5235987755982988,
                (-184.95842044616163, 184.95842044616165),
                (10790.382706060896, 8202.996951766287, 8202.996951766287, 10790.382706060891),
            ),
            (
                "crash_3",
                15,
                16,
                300.0,
                -2.356194490192345,
                0.5235987755982988,
                (-184.95842044616163, -184.95842044616165),
                (10790.382706060896, -8202.996951766287, -8202.996951766287, 10790.382706060891),
            ),
        ),
        "direction_support": "968ff2eb09d792e1",
        "disc64": "247964dd78d6d517",
        "disc32": "247964dd78d6d517",
        "reference": "5d2eb649edd18e88",
        "reference_vf": 0.08369512783405693,
        "reference_check": (1, True, 0, []),
        "rho": (1445.1954469958537, 2315.9797263797864, 1158.2724774885971),
        "rho_beta0": (1356.9915378294663, 2273.5934133165, 1137.0288008981972),
        "rho32": (1445.1956229600655, 2315.9799180552363, 1158.272573572583),
        "aero": (
            0.9182539909341955,
            (0.0003780325747999938, 0.7882515534155475, 0.39555239600200565),
        ),
        "aero32": (
            0.918254017829895,
            (0.0003780324674263748, 0.7882513739509704, 0.3955523030299649),
        ),
        "J": 114757.94952676872,
        "dJ": (4.5565468332909815e23, 35100948478003.766, -17568014792279.715),
    },
    3.0: {
        "design": "11827e684d142c38",
        "solid": "cc7f365265ab6833",
        "void": "6e508eedf82be60c",
        "active": "f461d4e353654900",
        "origin": (0.0, 0.0, -18.0),
        "anchors": {
            "pad_0": "5c83e9d74a9fcc3f",
            "foot_0": "ac2ffa3cdbea649a",
            "pad_1": "90089ad97d48559c",
            "foot_1": "03d2a6e91b28933e",
            "pad_2": "b5705503f3148040",
            "foot_2": "b2c3194ff45b3d18",
            "pad_3": "4ce215e1e2042ef1",
            "foot_3": "3f19e96629fcc37a",
            "post_0": "31416cb4dd9cb0cd",
            "post_1": "768b484860472923",
            "post_2": "e4e57a602743c414",
            "post_3": "de637bc16eb8014d",
            "bumper_0": "8b4baec7faf2ca9c",
            "boss_0": "8ce50db6e00ac7e9",
            "strut_0": "5526883abd994105",
            "bumper_1": "f8fca7209445e1ef",
            "boss_1": "e4ec1cf6df3ff475",
            "strut_1": "65336ebc19f76530",
            "bumper_2": "f297bf4f80d0faca",
            "boss_2": "604d2e11d34669a4",
            "strut_2": "e986cc66aef04cd9",
            "bumper_3": "6d3687e266c536bf",
            "boss_3": "f0385f5f35de286e",
            "strut_3": "05f4395d1eca31fa",
        },
        "names": (
            "thrust_0",
            "thrust_1",
            "thrust_2",
            "thrust_3",
            "foot_0",
            "foot_1",
            "foot_2",
            "foot_3",
            "yaw",
            "crash_0_x",
            "crash_0_y",
            "crash_1_x",
            "crash_1_y",
            "crash_2_x",
            "crash_2_y",
            "crash_3_x",
            "crash_3_y",
        ),
        "fixed": "9823079dc2239820",
        "F_exact_rows": "ccf683d7a7cda834",
        "F_yaw": (0.0005205428046596666, 0.5053713247959374, 0.0032672458602509835),
        "F_balanced": (0.5767690041039136, 48.08475746933312, -0.0011860066760502087),
        "case_names": (
            "hover",
            "roll",
            "pitch",
            "yaw",
            "landing",
            "crash_0",
            "crash_1",
            "crash_2",
            "crash_3",
        ),
        "case_weights": (1.0, 1.0, 1.0, 1.0, 1.0, 0.25, 0.25, 0.25, 0.25),
        "gaussian_cases": "7487ca6bd719e817",
        "scenario_cases": "a23cc3974334a406",
        "s0_cases": "0e0862d2f9d1bef5",
        "directions": (
            (
                "crash_0",
                9,
                10,
                300.0,
                0.7853981633974483,
                0.5235987755982988,
                (184.95842044616165, 184.95842044616163),
                (10790.382706060891, -8202.996951766287, -8202.996951766287, 10790.3827060609),
            ),
            (
                "crash_1",
                11,
                12,
                300.0,
                -0.7853981633974483,
                0.5235987755982988,
                (184.95842044616165, -184.95842044616163),
                (10790.382706060891, 8202.996951766287, 8202.996951766287, 10790.3827060609),
            ),
            (
                "crash_2",
                13,
                14,
                300.0,
                2.356194490192345,
                0.5235987755982988,
                (-184.95842044616163, 184.95842044616165),
                (10790.382706060896, 8202.996951766287, 8202.996951766287, 10790.382706060891),
            ),
            (
                "crash_3",
                15,
                16,
                300.0,
                -2.356194490192345,
                0.5235987755982988,
                (-184.95842044616163, -184.95842044616165),
                (10790.382706060896, -8202.996951766287, -8202.996951766287, 10790.382706060891),
            ),
        ),
        "direction_support": "968ff2eb09d792e1",
        "disc64": "57dce1b6dffca183",
        "disc32": "57dce1b6dffca183",
        "reference": "be1238851e2942c1",
        "reference_vf": 0.08176714669270198,
        "reference_check": (1, True, 0, []),
        "rho": (11200.350312240309, 18139.90089577538, 9074.6503676615),
        "rho_beta0": (10016.025127614346, 18084.69002670525, 9045.25776440435),
        "rho32": (11200.352327289045, 18139.90302462876, 9074.65143487227),
        "aero": (
            0.977781893277924,
            (8.991834358095384e-05, 0.3423649513310216, 0.17138205687603117),
        ),
        "aero32": (
            0.9777817726135254,
            (8.991834125934349e-05, 0.34236486748186634, 0.17138201501623956),
        ),
        "J": 114334.13341268817,
        "dJ": (8.806727988330186e23, 137009567035347.55, -68642102648652.91),
    },
}


def close(got, want, rtol) -> bool:
    if isinstance(want, tuple):
        return len(got) == len(want) and all(
            close(a, b, rtol) for a, b in zip(got, want, strict=True)
        )
    return math.isclose(got, want, rel_tol=rtol, abs_tol=1e-300)


def fingerprint_close(got, want, rtol) -> bool:
    """Sum of squares and absolute sum to `rtol` relative; the weighted sum to `rtol` times the
    absolute sum, which bounds its rounding error however much it cancels (weights are <= 1)."""
    return (
        close(got[:2], want[:2], rtol)
        and math.isfinite(got[2])
        and abs(got[2] - want[2]) <= rtol * want[1]
    )


def ulp_equal(got, want) -> bool:
    if isinstance(want, tuple):
        return len(got) == len(want) and all(
            ulp_equal(a, b) for a, b in zip(got, want, strict=True)
        )
    if isinstance(want, float):
        return abs(got - want) <= math.ulp(want)
    return got == want


def directions_equal(got, want) -> bool:
    """Exact for what is exact on any platform: name, basis indices, magnitude, sigma (radians()
    is plain IEEE multiplication, no libm) and the number of nonzero moment entries; 1 ulp for
    theta0 (atan2) and the moment values (cos, exp)."""
    if len(got) != len(want):
        return False
    for g, w in zip(got, want, strict=True):
        exact = (g[:4], g[5], len(g[6]), len(g[7])) == (w[:4], w[5], len(w[6]), len(w[7]))
        if not (exact and ulp_equal((g[4], g[6], g[7]), (w[4], w[6], w[7]))):
            return False
    return True


@pytest.fixture(scope="module", params=[6.0, 3.0], ids=["h6", "h3"])
def got(request):
    return request.param, digests(request.param)


def test_golden(got):
    h, out = got
    want = GOLDEN[h]
    assert out.keys() == want.keys()
    bad = []
    for key, w in want.items():
        g = out[key]
        if key in FLOAT64 | FLOAT32:
            rtol = 1e-12 if key in FLOAT64 else 1e-6
            ok = fingerprint_close(g, w, rtol) if isinstance(w, tuple) else close(g, w, rtol)
        elif key in ("aero", "aero32"):
            rtol = 1e-12 if key == "aero" else 1e-6
            ok = close(g[0], w[0], rtol) and close(g[1], w[1], rtol)
        elif key == "directions":
            ok = directions_equal(g, w)
        else:
            ok = g == w
        if not ok:
            bad.append(f"{key}: got {g!r}, want {w!r}")
    assert not bad, "\n".join(bad)
