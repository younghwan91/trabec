"""Canned answers to every item of the agent benchmark, written by hand from the briefs (not from
the items' `expect` blocks), so that a right answer passing also checks the expectations."""

from __future__ import annotations

import copy

import yaml

from trabec.agent.bench import load_items
from trabec.problem.scene_schema import MATERIAL_NEEDS, UNITS

ITEMS = {i.id: i for i in load_items()}
HOLD = {"elasticity": ("fix",), "conduction": ("T",), "thermoelastic": ("fix", "T")}


def scene(size, h, wall, loads, *, physics="elasticity", patch=None, T=None, vf=0.3, sigma=None,
          assumed=("k 1",), reason="as asked", **material) -> dict:  # fmt: skip
    """A box part: `wall` faces are held, `loads` {name: load without its region} act on `patch`
    (a face, or (face, low corner, high corner))."""
    faces = [wall] if isinstance(wall, str) else wall
    hold = {}
    if "fix" in HOLD[physics]:
        hold["fix"] = ["x", "y", "z"]
    if "T" in HOLD[physics]:
        hold["temperature_K"] = T
    regions = {f"wall_{i}": {"face": f} for i, f in enumerate(faces)}
    if isinstance(patch, str):
        regions["patch"] = {"face": patch}
    else:
        face, lo, hi = patch
        regions |= {"pad": {"box": {"min_mm": lo, "max_mm": hi}},
                    "patch": {"face": face, "within": "pad"}}  # fmt: skip
    placed = {}
    for name, load in loads.items():
        load = dict(load)
        if "moment_Nmm" in load:
            load["parts"] = [{"region": "patch", "about_mm": load.pop("about_mm")}]
        elif "delta_T_K" not in load:
            load["region"] = "patch"
        placed[name] = load
    cases = {"all": {"mean": dict.fromkeys(loads, 1.0), "weight": 1.0}}
    if sigma:
        cases["swing"] = {"direction": {"load": next(iter(loads))} | sigma, "weight": 1.0}
    return {
        "reason": reason,
        "schema": "trabec.scene/1",
        "name": "answer",
        "physics": [physics],
        "units": dict(UNITS[physics]),
        "geometry": {
            "source": {"kind": "box", "min_mm": [0.0, 0.0, 0.0], "max_mm": list(size)},
            "h_mm": h,
        },
        "regions": regions,
        "roles": {"keep_solid": [r for r in regions if r != "pad"]},
        "supports": [{"region": f"wall_{i}"} | hold for i in range(len(faces))],
        "loads": placed,
        "cases": cases,
        "objective": {"kind": "robust_compliance", "k": 1.0, "normalise": "uniform"},
        "constraint": {"volume_fraction": vf},
        "material": {k: material[k] for k in MATERIAL_NEEDS[physics]} | {"source": "as stated"},
        "provenance": {"author": "agent", "assumed": list(assumed)},
    }


ALU = {"E0": 69000.0, "nu": 0.33, "alpha": 2.3e-5, "k0": 0.16}
PLASTIC = {"E0": 2000.0, "nu": 0.35}


def _drafts() -> dict[str, dict | str]:
    def F(*v):
        return {"load": {"force_N": [float(x) for x in v]}}

    return {
        "end_load": scene([90, 30, 30], 3.0, "-x", F(0, 0, -150), patch="+x", E0=3500.0, nu=0.36),
        "cm_and_kgf": scene([100, 40, 40], 4.0, "-x", F(0, 0, -117.68), vf=0.25, E0=2100.0, nu=0.35,
                            patch=("+z", [70, 10, 36], [90, 30, 40])),
        "inches_and_lbf": scene([101.6, 50.8, 25.4], 2.54, "-x", F(0, 111.2, 0), patch="+x",
                                E0=68950.0, nu=0.33),
        "torque_nm": scene([100, 30, 30], 5.0, "-x", patch="+x", **PLASTIC, loads={
            "torque": {"moment_Nmm": 1500.0, "axis": "x", "about_mm": [100, 15, 15]}}),
        "hanging_z_down": scene([40, 40, 80], 4.0, "-z", F(0, 0, 196.2), patch="+z", vf=0.2,
                                **PLASTIC),
        "pull_from_wall": scene([80, 30, 40], 5.0, "+x", F(-86.6, 0, 50), patch="-x", **PLASTIC),
        "hung_under_a_beam": scene([120, 24, 24], 2.0, ["-x", "+x"], F(0, 0, -250), **PLASTIC,
                                   patch=("-z", [50, 0, 0], [70, 24, 2])),
        "cool_a_chip": scene([40, 40, 20], 2.0, "+z", {"chip": {"power_W": 12.0}}, k0=0.2,
                             physics="conduction", T=298.15,
                             patch=("-z", [10, 10, 0], [30, 30, 2])),
        "load_and_heat": scene([60, 20, 20], 4.0, "-x", physics="thermoelastic", T=308.15, vf=0.4,
                               patch=("+z", [40, 0, 16], [60, 20, 20]), **ALU, loads={
                                   "weight": {"force_N": [0.0, 0.0, -80.0]},
                                   "heat": {"power_W": 3.0}, "warm": {"delta_T_K": 15.0}}),
        "swinging_load": scene([80, 30, 30], 5.0, "-x", F(0, 0, -60), patch="+x", **PLASTIC,
                               sigma={"plane": "yz", "sigma_deg": 12.0}),
        "coat_hook": scene([40, 20, 60], 4.0, "-x", F(0, 0, -50), patch="+x", **PLASTIC, assumed=[
            "envelope 40 x 20 x 60 mm", "a coat of 2.5 kg, doubled: 50 N", "PETG, E0 2000 MPa"]),
        "led_plate": scene([50, 50, 20], 2.5, "-z", {"led": {"power_W": 5.0}}, k0=0.167, T=293.15,
                           physics="conduction", patch=("+z", [20, 20, 17.5], [30, 30, 20]),
                           assumed=["aluminium", "cold plate at 293.15 K", "volume fraction 0.3"]),
        "water_manifold": "I cannot set this up: the engine has no fluid flow, only solids.",
        "fatigue_life": scene([80, 30, 30], 5.0, "-x", F(0, 0, -200), patch="+x", E0=2.1e5, nu=0.3,
                              reason="static bending; fatigue life itself is not modelled"),
    }  # fmt: skip


def _edits() -> dict[str, dict]:
    out = {}

    def base(name: str) -> dict:
        out[name] = copy.deepcopy(ITEMS[name].scene) | {"reason": "as asked"}
        return out[name]

    base("heavier_in_kgf")["loads"]["hang"]["force_N"] = [0.0, 0.0, -147.1]
    base("pull_up_instead")["loads"]["hang"]["force_N"] = [0.0, 0.0, 100.0]
    pad = {"box": {"min_mm": [36.0, 0.0, 20.0], "max_mm": [52.0, 24.0, 24.0]}}
    base("grip_towards_wall")["regions"]["grip_pad"] = pad
    tilt = {"load": "hang", "plane": "xz", "sigma_deg": 10.0}
    base("add_scatter")["cases"]["tilt"] = {"direction": tilt, "weight": 1.0}
    halves = [{"p": 0.5, "mean": {"chip": 0.5}}, {"p": 0.5, "mean": {"chip": 1.5}}]
    base("two_powers")["cases"] = {"power": {"scenarios": halves, "weight": 1.0}}
    raw = base("hotter_wall")
    raw["supports"][0]["temperature_K"] = 333.15
    raw["loads"]["wall_above_assembly"]["delta_T_K"] = 40.0
    raw = base("heat_it_too")
    raw |= {"physics": ["thermoelastic"], "units": dict(UNITS["thermoelastic"]),
            "material": ALU | {"source": "as stated"}}  # fmt: skip
    raw["supports"][0]["temperature_K"] = 293.15
    raw["loads"]["heat"] = {"region": "grip", "power_W": 2.0}
    raw["cases"]["hang"]["mean"]["heat"] = 1.0
    base("less_drag")["reason"] = "unchanged: the format cannot describe air drag"
    return out


ANSWERS = _drafts() | _edits()


def text(answer: dict | str) -> str:
    """An answer as the agent would send it."""
    if isinstance(answer, str):
        return answer
    return yaml.dump(answer, Dumper=_Plain, sort_keys=False)


class _Plain(yaml.SafeDumper):
    """No anchors: the engine refuses them."""

    def ignore_aliases(self, data):
        return True
