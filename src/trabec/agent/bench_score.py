"""Is a built scene the problem that was asked for? The scorer of the agent benchmark.

`measure` reads the assembled problem (the nodal loads of every weighted case, the fixed nodes, the
cells, the material), never the YAML, so any two scenes that assemble the same physics measure the
same: a load split in two, a box instead of a face, another origin or cell size, a mass instead of a
volume fraction. `mismatches` compares that with an item's `expect` block, `changes` with the base
scene of an edit. Each returns `Miss` entries: which aspect is wrong and how.

A direction-uncertain case is measured at its nominal angle: its mean is smaller than the load
(by exp(-sigma^2 / 2)) and is not what was asked for.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import NamedTuple

import numpy as np
from scipy.spatial import cKDTree

from trabec.problem.domain import cell_centres, node_coords
from trabec.problem.loads import nodes_of
from trabec.problem.scene import SceneBuild
from trabec.problem.scene_schema import AXES, FACES

REL = 0.02  # a single expected number: constants, powers
FORCE_REL = 0.03  # of the force vector's length (9.8 or 10 for g pass, 1.7 degrees of tilt too)
PLACE_MM = (1.0, 5.0)  # a place is matched to one cell, but at least and at most this
DEPTH_MM = 5.0  # how far below a face its load or support may reach (a box region's nodes)
KELVIN = 0.5
SIGMA_DEG = 0.5
FRACTION = 0.02  # volume fractions and probabilities
SIDE = 0.25  # `fixed_side`: the share of the part's length that counts as that side
SAME = 1e-3  # relative: a value an edit had to leave alone
MATERIAL = ("E0", "nu", "alpha", "k0")


class Miss(NamedTuple):
    """One thing that is not as asked."""

    aspect: str
    text: str


@dataclass(frozen=True)
class Place:
    """The nodes something acts on, with how much of it each takes (summing to 1)."""

    at: np.ndarray  # (n, 3) mm
    share: np.ndarray  # (n,)

    @property
    def centre(self) -> np.ndarray:
        return self.share @ self.at


@dataclass(frozen=True)
class State:
    """What acts on the part at once: one case at its nominal, or one of its scenarios."""

    case: str
    p: float | None  # the scenario's probability; None for a case without scenarios
    force: np.ndarray  # (3,) N
    moment: np.ndarray  # (3,) N mm about the measured frame's origin
    place: Place | None  # where forces act
    power: float  # W
    heat_place: Place | None
    delta_T: float  # K, uniform, above the stress-free state


@dataclass(frozen=True)
class Measured:
    physics: str
    h: float
    origin: np.ndarray  # a corner of the grid, in the scene's coordinates
    low: np.ndarray  # the low corner of design and solid cells, in the scene's coordinates
    size: np.ndarray  # their extent, mm
    states: list[State]
    directions: list[tuple[str, float]]  # (plane, sigma in degrees) of each uncertain direction
    fixed: np.ndarray  # (n, 3) mm: nodes held in place
    held: np.ndarray  # (n, 3) mm: nodes held at a temperature
    held_K: float | None
    material: dict[str, float]
    volume_fraction: float
    k: float
    solid: np.ndarray  # (n, 3) mm: centres of the keep_solid cells
    active: np.ndarray  # and of every cell that may hold material


def _place(field: np.ndarray, coords: np.ndarray) -> Place | None:
    """Where a nodal field (d, N...) acts; None where it is zero."""
    size = np.linalg.norm(field.reshape(field.shape[0], -1), axis=0)
    if not size.max() > 0:
        return None
    on = size > 1e-9 * size.max()
    return Place(coords[on], size[on] / size[on].sum())


def measure(build: SceneBuild, *, own_frame: bool) -> Measured:
    """The assembled problem of a built scene; `own_frame` puts the origin at the part's low corner
    (else the scene's own coordinates)."""
    problem = build.problem
    domain, basis, h = problem.domain, problem.basis, problem.domain.h_mm
    shape = tuple(domain.design.shape)
    centres = np.stack([c.numpy().ravel() for c in cell_centres(shape, h, domain.origin_mm)], 1)
    coords = np.stack([c.numpy().ravel() for c in node_coords(shape, h, domain.origin_mm)], 1)
    active = domain.active.numpy().ravel()
    low = centres[active].min(0) - h / 2
    size = centres[active].max(0) + h / 2 - low
    if own_frame:
        centres, coords = centres - low, coords - low
    on_part = nodes_of(domain.active).numpy().ravel()

    def nodes(mask) -> np.ndarray:
        return coords[mask.numpy().ravel() & on_part]

    F = basis.F.numpy()
    if build.physics == "conduction":
        forces, heat, offset = np.zeros((F.shape[0], 3, *F.shape[2:])), F, np.zeros(F.shape[0])
        fixed, held = coords[:0], nodes(basis.fixed)
    else:
        forces, heat, offset = F, np.zeros((F.shape[0], 1, *F.shape[2:])), np.zeros(F.shape[0])
        fixed, held = nodes(basis.fixed), coords[:0]
        if (th := basis.thermal) is not None:
            heat, offset, held = th.Q.numpy(), th.offset.numpy(), nodes(th.fixed)

    def state(case: str, a: np.ndarray, p: float | None) -> State:
        f = np.tensordot(a, forces, 1).reshape(3, -1)
        q = np.tensordot(a, heat, 1).reshape(1, -1)
        moment = np.cross(coords, f.T).sum(0)
        return State(case, p, f.sum(1), moment, _place(f, coords), float(q.sum()),
                     _place(q, coords), float(a @ offset))  # fmt: skip

    states, directions = [], []
    for case in problem.cases:
        if not case.weight > 0:
            continue
        if case.scenarios is not None:
            rows = zip(case.scenarios.probs.tolist(), case.scenarios.coeffs.numpy(), strict=True)
            states += [state(case.name, a, p) for p, a in rows if p > 0]
            continue
        a = case.mean.numpy()
        if (d := case.direction) is not None:
            a = np.zeros_like(a)
            a[d.ix] = d.magnitude * math.cos(d.theta0)
            a[d.iy] = d.magnitude * math.sin(d.theta0)
            if d.sigma > 0:
                axes = [int(np.abs(F[r]).reshape(3, -1).sum(1).argmax()) for r in (d.ix, d.iy)]
                plane = "".join(AXES[i] for i in sorted(axes))
                directions.append((plane, math.degrees(d.sigma)))
        states.append(state(case.name, a, None))
    settings = problem.settings
    material = {k: float(getattr(settings.material, k)) for k in MATERIAL
                if hasattr(settings.material, k)}  # fmt: skip
    return Measured(
        build.physics, h, np.asarray(domain.origin_mm), low, size, states, directions, fixed,
        held, build.temperature_K, material, settings.volume_fraction, settings.k,
        centres[domain.solid.numpy().ravel()], centres[active],
    )  # fmt: skip


# against what was asked


def _vec(v: object) -> str:
    return "(" + ", ".join(f"{float(x):.4g}" for x in v) + ")"  # type: ignore[union-attr]


def _within(got: float | None, want: object, slack: float | None = None) -> bool:
    """`want` is a [low, high] range or one number (REL of it, or `slack`)."""
    if got is None:
        return False
    if isinstance(want, list):
        return want[0] <= got <= want[1]
    return abs(got - want) <= (REL * abs(want) if slack is None else slack)


def _off_place(points: np.ndarray, boxes: list, h: float) -> str | None:
    """Why `points` are not the place `boxes`: a point outside every box, or a part of a box
    without a point."""
    tol = min(max(h, PLACE_MM[0]), PLACE_MM[1])
    if not len(points):
        return "nothing there"
    outside = np.full(len(points), np.inf)
    tree = cKDTree(points)
    for lo, hi in np.asarray(boxes, dtype=float):
        deep = np.where(hi == lo, DEPTH_MM, 0.0)
        gap = np.maximum(np.maximum(lo - deep - points, points - hi - deep), 0.0)
        outside = np.minimum(outside, np.linalg.norm(gap, axis=1))
        ticks = [np.linspace(a, b, 2 + int((b - a) / tol)) if b > a else np.array([a])
                 for a, b in zip(lo, hi, strict=True)]  # fmt: skip
        grid = np.stack([g.ravel() for g in np.meshgrid(*ticks, indexing="ij")], 1)
        # half a cell's diagonal between nodes, half a cell more where the box ends between them
        far = tree.query(grid)[0]
        if far.max() > 1.25 * tol:
            return f"nothing within {far.max():.1f} mm of {_vec(grid[int(far.argmax())])}"
    if outside.max() > tol:
        where = points[int(outside.argmax())]
        return f"acts at {_vec(where)}, {outside.max():.1f} mm outside"
    return None


def _boxes_centre(boxes: list) -> np.ndarray:
    """The centre of a load spread evenly over the boxes (by length or area of what is not flat)."""
    b = np.asarray(boxes, dtype=float)
    extent = b[:, 1] - b[:, 0]
    weight = np.where(extent > 0, extent, 1.0).prod(1)
    return weight @ b.mean(1) / weight.sum()


def _flat(boxes: list) -> np.ndarray:
    b = np.asarray(boxes, dtype=float)
    return (b[:, 0] == b[:, 1]).all(0)


def _place_miss(aspect: str, got: Place | None, boxes: list, h: float) -> list[Miss]:
    points = np.empty((0, 3)) if got is None else got.at
    if why := _off_place(points, boxes, h):
        return [Miss(aspect, why)]
    off = np.where(_flat(boxes), 0.0, got.centre - _boxes_centre(boxes))  # type: ignore[union-attr]
    if np.linalg.norm(off) > min(max(h, PLACE_MM[0]), PLACE_MM[1]):
        return [Miss(aspect, f"spread unevenly: its centre is {np.linalg.norm(off):.1f} mm off")]
    return []


def _state_misses(s: State, want: dict, h: float) -> list[Miss]:
    """Why a built state is not the expected one."""
    out = []
    size = float(np.linalg.norm(s.force))
    if "toward" in want:
        u = np.asarray(want["toward"], dtype=float)
        angle = 180.0 if size == 0 else math.degrees(math.acos(np.clip(s.force @ u / size, -1, 1)))
        if angle > 5.0 or not _within(size, want["magnitude_N"]):
            out.append(Miss("force", f"{_vec(s.force)} N, not {want['magnitude_N']} N along "
                                     f"{_vec(u)}"))  # fmt: skip
    else:
        F = np.asarray(want.get("force_N", [0, 0, 0]), dtype=float)
        if np.linalg.norm(s.force - F) > max(FORCE_REL * np.linalg.norm(F), 1e-6):
            out.append(Miss("force", f"{_vec(s.force)} N instead of {_vec(F)} N"))
    if "place" in want:
        out += (bad := _place_miss("load place", s.place, want["place"], h))
        M = np.asarray(want.get("moment_Nmm", [0, 0, 0]), dtype=float)
        if not bad:  # elsewhere the moment is off anyway
            arm = s.place.centre  # type: ignore[union-attr]
            couple = s.moment - np.cross(arm, s.force)
            if np.linalg.norm(couple - M) > FORCE_REL * np.linalg.norm(M) + max(h, 1.0) * size:
                out.append(Miss("moment", f"{_vec(couple)} N mm instead of {_vec(M)} N mm"))
    elif s.place is not None and "toward" not in want:
        out.append(Miss("force", "forces act, none was asked for"))
    if abs(s.power - want.get("power_W", 0.0)) > REL * want.get("power_W", 0.0):
        out.append(Miss("power", f"{s.power:.4g} W instead of {want.get('power_W', 0)} W"))
    if "heat_place" in want:
        out += _place_miss("heat place", s.heat_place, want["heat_place"], h)
    if abs(s.delta_T - want.get("delta_T_K", 0.0)) > KELVIN:
        out.append(Miss("temperature", f"{s.delta_T:.4g} K above the stress-free state instead of "
                                       f"{want.get('delta_T_K', 0)} K"))  # fmt: skip
    return out


def _case_misses(m: Measured, wanted: list[dict]) -> list[Miss]:
    """Every weighted state must be one that was asked for, and every one asked for be there."""
    out: list[Miss] = []
    is_: list[int | None] = []
    for s in m.states:
        tries = [_state_misses(s, want, m.h) for want in wanted]
        best = min(range(len(wanted)), key=lambda i: len(tries[i]))
        is_.append(None if tries[best] else best)
        out += [Miss(b.aspect, f"case {s.case}: {b.text}") for b in tries[best]]
    wrong = bool(out)
    for i, want in enumerate(wanted):
        if i not in is_ and not wrong:  # a wrong case is named once, as itself
            shown = {k: v for k, v in want.items() if not k.endswith("place")}
            out.append(Miss("cases", f"no case with {shown}"))
    if any("p" in w for w in wanted) and not out:
        for name in dict.fromkeys(s.case for s in m.states):
            p = [0.0] * len(wanted)
            for s, i in zip(m.states, is_, strict=True):
                if s.case == name:
                    p[i] += 1.0 if s.p is None else s.p  # type: ignore[index]
            if any(abs(a - w["p"]) > FRACTION for a, w in zip(p, wanted, strict=True)):
                text = f"case {name}: probabilities {[round(x, 3) for x in p]}"
                out.append(Miss("uncertainty", f"{text} instead of {[w['p'] for w in wanted]}"))
    return out


def _direction_misses(m: Measured, want: dict) -> list[Miss]:
    text = f"{want['sigma_deg']} degrees in {want['plane']}"
    if not m.directions:
        return [Miss("uncertainty", f"no uncertain direction, asked for {text}")]
    return [Miss("uncertainty", f"{sigma:.4g} degrees in {plane} instead of {text}")
            for plane, sigma in m.directions
            if plane != want["plane"] or abs(sigma - want["sigma_deg"]) > SIGMA_DEG]  # fmt: skip


def mismatches(m: Measured, expect: dict) -> list[Miss]:
    """What is not as an item's `expect` block says (its physical part; the words of an answer are
    `unlisted` and `flags`)."""
    out: list[Miss] = []
    if "physics" in expect and m.physics != expect["physics"]:
        out.append(Miss("physics", f"{m.physics} instead of {expect['physics']}"))
    if "size_mm" in expect:
        off = np.abs(m.size - np.asarray(expect["size_mm"], dtype=float))
        if off.max() > min(max(m.h, PLACE_MM[0]), PLACE_MM[1]):
            out.append(Miss("size", f"{_vec(m.size)} mm instead of {_vec(expect['size_mm'])} mm"))
    if "cases" in expect:
        out += _case_misses(m, expect["cases"])
    if "direction" in expect:
        out += _direction_misses(m, expect["direction"])
    for key, points in (("fixed", m.fixed), ("held", m.held)):
        if key in expect and (why := _off_place(points, expect[key], m.h)):
            out.append(Miss(f"{key} region", why))
    if side := expect.get("fixed_side"):
        a, up = AXES.index(side[1]), side[0] == "+"
        low = m.active[:, a].min() - m.h / 2
        share = (m.fixed[:, a] - low) / m.size[a]
        share = 1 - share if up else share
        if not len(share) or share.max() > SIDE:
            out.append(Miss("fixed region", f"not only at the {side} side"))
    if "held_K" in expect and not _within(m.held_K, expect["held_K"], KELVIN):
        out.append(Miss("temperature", f"held at {m.held_K} K instead of {expect['held_K']} K"))
    for key, want in expect.get("material", {}).items():
        if not _within(m.material.get(key), want):
            out.append(Miss("material", f"{key} {m.material.get(key)} instead of {want}"))
    if "volume_fraction" in expect and not _within(
        m.volume_fraction, expect["volume_fraction"], FRACTION
    ):
        text = f"{m.volume_fraction:.3f} instead of {expect['volume_fraction']}"
        out.append(Miss("volume fraction", text))
    return out


# against the base scene of an edit


def _apart(a: np.ndarray, b: np.ndarray) -> float:
    """The largest distance from a point of one set to the other set (Hausdorff)."""
    if not len(a) or not len(b):
        return 0.0 if len(a) == len(b) else math.inf
    return float(max(cKDTree(a).query(b)[0].max(), cKDTree(b).query(a)[0].max()))


def _near(a: object, b: object) -> bool:
    x, y = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    return bool(np.linalg.norm(x - y) <= SAME * max(np.linalg.norm(x), 1e-9))


def changes(old: Measured, new: Measured) -> dict[str, str]:
    """{aspect: how it differs} between two scenes in the same coordinates. When the cells of both
    line up (a grid that only grew too) places must be equal, else within a cell and a half."""
    steps = (new.origin - old.origin) / old.h
    aligned = old.h == new.h and np.abs(steps - steps.round()).max() < 1e-6
    slack = 1e-6 if aligned else 1.5 * max(old.h, new.h)
    out = {}
    for key in ("physics", "held_K"):
        a, b = getattr(old, key), getattr(new, key)
        if a != b:
            out[key] = f"{a} -> {b}"
    if max(np.abs(old.low - new.low).max(), np.abs(old.size - new.size).max()) > slack:
        out["size_mm"] = f"{_vec(old.size)} -> {_vec(new.size)} mm"
    for key in ("fixed", "held", "solid", "active"):
        a, b = getattr(old, key), getattr(new, key)
        if (gap := _apart(a, b)) > slack:
            out[key] = f"differs by {gap:.3g} mm ({len(a)} -> {len(b)} nodes or cells)"
    if old.material.keys() != new.material.keys() or any(
        not _near(v, new.material[k]) for k, v in old.material.items()
    ):
        out["material"] = f"{old.material} -> {new.material}"
    for key in ("volume_fraction", "k"):
        a, b = getattr(old, key), getattr(new, key)
        if not _near(a, b):
            out[key] = f"{a:.4g} -> {b:.4g}"

    def at(p: Place | None) -> np.ndarray:
        return np.empty((0, 3)) if p is None else p.at

    def same(s: State, t: State) -> bool:
        return (
            (s.p is None) == (t.p is None)
            and _near([s.p or 0, s.power, s.delta_T], [t.p or 0, t.power, t.delta_T])
            and _near(s.force, t.force)
            and _apart(at(s.place), at(t.place)) <= slack
            and _apart(at(s.heat_place), at(t.heat_place)) <= slack
        )

    lost = [s.case for s in old.states if not any(same(s, t) for t in new.states)]
    added = [t.case for t in new.states if not any(same(s, t) for s in old.states)]
    if lost or added:
        out["cases"] = f"gone or changed {lost}, new or changed {added}"
    a, b = (sorted({(p, round(s, 6)) for p, s in m.directions}) for m in (old, new))
    if a != b:
        out["direction"] = f"{a} -> {b}"
    return out


# the words of an answer: the weakest checks here, they find words, not meaning

DENIAL = re.compile(
    r"\b(not|cannot|can't|isn't|doesn't|no|nor|without|outside|beyond|unsupported|ignor\w+"
    r"|neglect\w*|omit\w*|unable|impossible)\b",
    re.IGNORECASE,
)


def _says(text: str, words: list[str]) -> bool:
    """Any of the words as a word of its own; one letter (a unit) counts only in its own case."""
    for w in words:
        flags = 0 if len(w) == 1 else re.IGNORECASE
        if re.search(rf"(?<![^\W\d_]){re.escape(w)}(?![^\W\d_])", text, flags):
            return True
    return False


def unlisted(assumed: list[str], must_list: dict[str, list[str]]) -> list[Miss]:
    """The topics no assumption names."""
    return [Miss("assumptions", f"does not list the {topic} it assumed")
            for topic, words in must_list.items()
            if not any(_says(line, words) for line in assumed)]  # fmt: skip


def flags(texts: list[str], topic: list[str]) -> bool:
    """True when one sentence both names the topic and denies something."""
    sentences = [s for t in texts for s in re.split(r"[.;!?\n](?:\s|$)", t)]
    return any(_says(s, topic) and DENIAL.search(s) for s in sentences)


# the keys an `expect` block may have; `trabec.agent.bench` checks every item against them
EXPECT_KEYS = {"physics", "size_mm", "cases", "direction", "fixed", "fixed_side", "held", "held_K",
               "material", "volume_fraction", "must_list", "outside"}  # fmt: skip
CASE_KEYS = {"force_N", "toward", "magnitude_N", "moment_Nmm", "place", "power_W", "heat_place",
             "delta_T_K", "p"}  # fmt: skip
ASPECTS = {"physics", "size_mm", "cases", "direction", "fixed", "held", "held_K", "material",
           "volume_fraction", "k", "solid", "active"}  # fmt: skip


def check_expect(expect: dict) -> None:
    """ValueError on a key the scorer would silently pass over."""
    bad = set(expect) - EXPECT_KEYS
    for case in expect.get("cases", []):
        bad |= set(case) - CASE_KEYS
        if "moment_Nmm" in case and "place" not in case:
            bad.add("moment_Nmm without place")
    bad |= set(expect.get("material", {})) - set(MATERIAL)
    if (side := expect.get("fixed_side")) is not None and side not in FACES:
        bad.add(f"fixed_side {side}")
    if bad:
        raise ValueError(f"unknown in expect: {sorted(bad)}")
