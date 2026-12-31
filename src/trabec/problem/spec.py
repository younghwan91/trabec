"""Run settings from a problem file, and load cases (mm, N, MPa; heat conduction: mm, W, K;
thermo-elasticity: both).

A problem file names its physics with the optional top-level key `physics` (default
"elasticity"); the material block's keys follow from it (`MATERIAL_KEYS`)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import torch
import yaml

from trabec.problem.loads import direction_moments


@dataclass(frozen=True)
class Direction:
    """A load of fixed magnitude whose direction in the plane of two basis loads is uncertain.

    The coefficients of basis loads `ix` and `iy` are magnitude * (cos t, sin t) with
    t ~ N(theta0, sigma^2) (radians); all other coefficients are zero.
    """

    ix: int
    iy: int
    magnitude: float
    theta0: float
    sigma: float


@dataclass(frozen=True)
class Scenarios:
    """A discrete distribution of basis coefficients: scenario s has probability probs[s] and
    coefficient vector coeffs[s] (e.g. "one of four supports takes the whole load")."""

    probs: torch.Tensor  # (S,) nonnegative, summing to 1
    coeffs: torch.Tensor  # (S, R)

    def __post_init__(self) -> None:
        p, a = self.probs, self.coeffs
        if p.ndim != 1 or a.ndim != 2 or a.shape[0] != p.shape[0] or p.numel() == 0:
            raise ValueError(
                f"scenarios need one row per scenario: probs {tuple(p.shape)}, coeffs "
                f"{tuple(a.shape)}"
            )
        if not (torch.isfinite(p).all() and torch.isfinite(a).all()):
            raise ValueError("scenario probabilities and coefficients must be finite")
        if (p < 0).any():
            raise ValueError(f"scenario probabilities must be nonnegative, got {p.tolist()}")
        if abs(float(p.sum()) - 1.0) > 1e-12:
            raise ValueError(f"scenario probabilities must sum to 1, got {float(p.sum())}")


@dataclass(frozen=True)
class Case:
    """A load case: basis coefficients a with mean `mean` and covariance `cov`.

    With neither `direction` nor `scenarios` set, a is Gaussian N(mean, cov) and the robust
    objective uses the Gaussian moment formulas. With one of them set, the case's exact
    distribution is that one; mean and cov then hold its moment-matched values for reference
    only, and the robust objective uses the exact moments and ignores cov.
    """

    name: str
    mean: torch.Tensor  # (R,) coefficients of the basis
    cov: torch.Tensor  # (R, R)
    weight: float
    direction: Direction | None = None  # a fixed-magnitude load of uncertain direction
    scenarios: Scenarios | None = None  # a discrete set of coefficient vectors

    def __post_init__(self) -> None:
        if self.direction is not None and self.scenarios is not None:
            raise ValueError(f"case {self.name!r} sets both a direction and scenarios")
        R = self.mean.shape[0]
        if self.scenarios is not None and self.scenarios.coeffs.shape[1] != R:
            raise ValueError(
                f"case {self.name!r}: scenario coefficients {tuple(self.scenarios.coeffs.shape)} "
                f"do not match R = {R} basis loads"
            )


def direction_case(
    name: str,
    R: int,
    ix: int,
    iy: int,
    magnitude: float,
    theta0: float,
    sigma: float,
    weight: float,
) -> Case:
    """Direction-uncertain case on basis loads (ix, iy), with its moment-matched Gaussian."""
    m2, c2 = direction_moments(theta0, sigma)
    sl = [ix, iy]
    mean = torch.zeros(R, dtype=torch.float64)
    mean[sl] = magnitude * m2
    cov = torch.zeros(R, R, dtype=torch.float64)
    cov[torch.tensor(sl)[:, None], torch.tensor(sl)[None, :]] = magnitude**2 * c2
    return Case(name, mean, cov, weight, Direction(ix, iy, magnitude, theta0, sigma))


def discrete_case(name: str, probs: torch.Tensor, coeffs: torch.Tensor, weight: float) -> Case:
    """Discrete-scenario case: coefficients coeffs[s] (S, R) with probability probs[s] (S,),
    with the distribution's mean and covariance stored as `Case.mean` and `Case.cov`."""
    s = Scenarios(probs.to(torch.float64), coeffs.to(torch.float64))
    mean = s.probs @ s.coeffs
    cov = s.coeffs.T @ (s.probs[:, None] * s.coeffs) - torch.outer(mean, mean)
    return Case(name, mean, 0.5 * (cov + cov.T), weight, scenarios=s)


@dataclass(frozen=True)
class Material:
    E0: float  # MPa
    nu: float
    source: str = ""
    # code defaults, not problem-file keys: the global constraints fix them
    emin_ratio: float = 1e-4
    penal: float = 3.0  # SIMP exponent p

    @property
    def Emin(self) -> float:
        return self.emin_ratio * self.E0


@dataclass(frozen=True)
class ThermalMaterial:
    """A heat conductor for steady conduction (`trabec.physics.Conduction`).

    With `h_conv > 0`, exposed solid-void faces lose heat to ambient air at T = 0 by a constant
    assumed surface convection coefficient `h_conv` (W / (mm^2 K)); `conv_exterior` controls
    whether the outer domain boundary faces also convect (default False).
    """

    k0: float  # W / (mm K)
    source: str = ""
    # code defaults, not problem-file keys: kmin = 1e-3 k0, the usual void conductivity in
    # conduction topology optimisation (assumed), and the same SIMP exponent as elasticity
    kmin_ratio: float = 1e-3
    penal: float = 3.0
    h_conv: float = 0.0  # W / (mm^2 K), 0 = insulated (pure conduction)
    conv_exterior: bool = False  # if True, outer domain boundary faces also convect

    @property
    def kmin(self) -> float:
        return self.kmin_ratio * self.k0


class SettingsRefused(ValueError):
    """A problem file that cannot be built with these run settings: a cell size that does not
    divide one of its lengths, penalty weights or a physics the problem does not have. Raised
    only where the settings, not the file or the code, are the reason, so a caller may read it as
    "this file is not a problem at these settings" (`trabec.surrogate.data.check_disjoint`);
    any other error is a real failure."""


@dataclass(frozen=True)
class ThermoElasticMaterial:
    """A solid for one-way thermo-elasticity (`trabec.physics.ThermoElastic`): steady conduction
    for the temperature, then elasticity with the thermal strain alpha (T - T_ref) as a load."""

    E0: float  # MPa
    nu: float
    alpha: float  # thermal expansion, 1 / K
    k0: float  # W / (mm K)
    source: str = ""
    # code defaults, not problem-file keys: the elastic and conduction ones, and the SIMP exponent
    # q of the thermal stress coefficient beta = E alpha (q = penal: alpha independent of rho)
    emin_ratio: float = 1e-4
    kmin_ratio: float = 1e-3
    penal: float = 3.0
    beta_penal: float = 3.0

    @property
    def Emin(self) -> float:
        return self.emin_ratio * self.E0

    @property
    def kmin(self) -> float:
        return self.kmin_ratio * self.k0

    @property
    def elastic(self) -> Material:
        return Material(self.E0, self.nu, self.source, self.emin_ratio, self.penal)

    @property
    def thermal(self) -> ThermalMaterial:
        return ThermalMaterial(self.k0, self.source, self.kmin_ratio, self.penal)


@dataclass(frozen=True)
class RunSettings:
    """The generic half of a problem file: plain values, compared with ==."""

    h_mm: float
    volume_fraction: float  # of the design region
    k: float  # weight of the std term
    direction_sigma_deg: float  # sigma of every direction-uncertain case; 0 = deterministic
    material: Material | ThermalMaterial | ThermoElasticMaterial  # selects the physics
    penalties: dict[str, float]  # weight per penalty name; must match the problem's penalties


_TOP_KEYS = {
    "problem",
    "h_mm",
    "volume_fraction",
    "k",
    "direction_sigma_deg",
    "material",
    "penalties",
    "params",
}
_OPTIONAL_TOP_KEYS = {"physics"}
MATERIAL_KEYS: dict[str, set[str]] = {
    "elasticity": {"E0", "nu", "source"},
    "conduction": {"k0", "source"},
    "thermoelastic": {"E0", "nu", "alpha", "k0", "source"},
}
OPTIONAL_MATERIAL_KEYS: dict[str, set[str]] = {
    "conduction": {"h_conv", "conv_exterior"},
}


def exact_keys(got: object, want: set[str], where: str) -> None:
    """ValueError unless `got` is a mapping with exactly the keys `want`."""
    if not isinstance(got, dict):
        raise ValueError(f"{where}: expected a mapping")
    missing, extra = want - got.keys(), got.keys() - want
    if missing or extra:
        raise ValueError(f"{where}: missing keys {sorted(missing)}, unknown keys {sorted(extra)}")


def load_run(path: Path) -> tuple[str, dict, RunSettings]:
    """(problem name, example params, settings) from a problem file; strict keys.

    `params` is returned unchecked: the example named by `problem` validates it. `physics`
    ("elasticity" if absent, "conduction" or "thermoelastic") selects the material keys and type.
    """
    raw = yaml.safe_load(Path(path).read_text())
    optional = _OPTIONAL_TOP_KEYS & set(raw) if isinstance(raw, dict) else set()
    exact_keys(raw, _TOP_KEYS | optional, "problem")
    physics = raw.get("physics", "elasticity")
    if physics not in MATERIAL_KEYS:
        raise ValueError(f"physics must be one of {sorted(MATERIAL_KEYS)}, got {physics!r}")
    opt_mat = OPTIONAL_MATERIAL_KEYS.get(physics, set()) & (
        set(raw["material"]) if isinstance(raw.get("material"), dict) else set()
    )
    exact_keys(raw["material"], MATERIAL_KEYS[physics] | opt_mat, "material")
    if not isinstance(raw["problem"], str):
        raise ValueError(f"problem must be an example name, got {raw['problem']!r}")
    if not isinstance(raw["params"], dict):
        raise ValueError("params: expected a mapping")
    if not isinstance(raw["penalties"], dict):
        raise ValueError("penalties: expected a mapping")
    if not float(raw["h_mm"]) > 0.0:
        raise ValueError(f"h_mm must be positive, got {raw['h_mm']}")
    if not 0.0 < float(raw["volume_fraction"]) < 1.0:
        raise ValueError(f"volume_fraction must be in (0, 1), got {raw['volume_fraction']}")
    for key in ("direction_sigma_deg", "k"):
        if float(raw[key]) < 0.0:
            raise ValueError(f"{key} must not be negative, got {raw[key]}")
    for key, v in raw["penalties"].items():
        if float(v) < 0.0:
            raise ValueError(f"penalties.{key} must not be negative, got {v}")
    m = raw["material"]
    if physics == "conduction":
        if not float(m["k0"]) > 0.0:
            raise ValueError(f"material.k0 must be positive, got {m['k0']}")
        h_conv = float(m.get("h_conv", 0.0))
        if not (h_conv >= 0.0):
            raise ValueError(f"material.h_conv must not be negative, got {h_conv}")
        conv_exterior = bool(m.get("conv_exterior", False))
        material = ThermalMaterial(
            k0=float(m["k0"]),
            source=str(m["source"]),
            h_conv=h_conv,
            conv_exterior=conv_exterior,
        )
    elif physics == "thermoelastic":
        for key in ("E0", "k0", "alpha"):
            if not float(m[key]) > 0.0:
                raise ValueError(f"material.{key} must be positive, got {m[key]}")
        material = ThermoElasticMaterial(
            E0=float(m["E0"]),
            nu=float(m["nu"]),
            alpha=float(m["alpha"]),
            k0=float(m["k0"]),
            source=str(m["source"]),
        )
    else:
        material = Material(E0=float(m["E0"]), nu=float(m["nu"]), source=str(m["source"]))
    settings = RunSettings(
        h_mm=float(raw["h_mm"]),
        volume_fraction=float(raw["volume_fraction"]),
        k=float(raw["k"]),
        direction_sigma_deg=float(raw["direction_sigma_deg"]),
        material=material,
        penalties={k: float(v) for k, v in raw["penalties"].items()},
    )
    return raw["problem"], raw["params"], settings
