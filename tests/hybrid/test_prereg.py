"""The committed pre-registration file and its strict loader."""

from pathlib import Path

import pytest
import yaml

from trabec.hybrid.verdict import Thresholds, load_prereg, tbd_paths

ROOT = Path(__file__).resolve().parents[2]
PREREG = ROOT / "experiments" / "p05" / "prereg.yaml"


def test_prereg_mirrors_the_spec_and_splits_are_disjoint():
    p = load_prereg(PREREG, frozen=False)
    t = p.thresholds
    assert (t.speedup, t.preview_ratio, t.quality_tol, t.quality_share) == (2.0, 0.1, 0.02, 0.8)
    assert t == Thresholds()  # the file proposes exactly the plan's values
    cal, ev = ({v.key for v in p.variants if v.split == s} for s in ("calibration", "evaluation"))
    assert not cal & ev and len(ev) >= 10
    assert {Path(v.problem).stem for v in p.variants} >= {"drone_frame", "cantilever"}
    for v in p.variants:
        assert (ROOT / v.problem).is_file(), v.problem


def test_prereg_holds_the_planned_grid():
    p = load_prereg(PREREG, frozen=False)
    assert p.status == "proposed" and p.frozen_by is None
    assert p.levels == (0.1, 0.2, 0.35, 0.5, 0.75, 1.0)
    assert p.cadences == (4, 8, 16) and p.cos_min_grid == (0.8, 0.9)
    assert p.seeds == (0, 1, 2) and p.rerun_seeds == (3, 4)
    assert p.q_grid == (0.01, 0.02, 0.05, 0.1, 0.2) and p.operating_point["q"] == 0.05
    assert set(p.presets) == {"white", "smooth", "realistic"}
    drone = [v for v in p.variants if Path(v.problem).stem == "drone_frame"]
    cant = [v for v in p.variants if Path(v.problem).stem == "cantilever"]
    assert len(drone) == 12 and sum(v.split == "calibration" for v in drone) == 4
    assert len(cant) == 8 and sum(v.split == "calibration" for v in cant) == 3
    assert {v.overrides["volume_fraction"] for v in drone} == {0.08, 0.095, 0.11}
    assert all(v.overrides["h_mm"] == "TBD_after_P0" for v in cant)
    assert all(v.overrides["volume_fraction"] == "TBD_after_P0" for v in cant)
    assert set(p.controller_ruling) == {
        "preview_fail_verified_pass",
        "transfer_not_measured",
        "rerun_half_width",
    }
    # one drone calibration variant per sigma
    sig = sorted(v.overrides["direction_sigma_deg"] for v in drone if v.split == "calibration")
    assert sig == [0.0, 15.0, 30.0, 45.0]


def _filled(raw: dict) -> dict:
    """A copy with every cantilever TBD filled (h 2.5, vf slots 0.2 / 0.3) and keys renamed."""
    for v in raw["variants"]:
        o = v["overrides"]
        if o.get("h_mm") == "TBD_after_P0":
            slot = v["key"].rsplit("/", 1)[1]
            o["h_mm"], o["volume_fraction"] = 2.5, {"vf_slot1": 0.2, "vf_slot2": 0.3}[slot]
            v["key"] = v["key"].replace("hTBD", "h2.5").replace(slot, f"vf{o['volume_fraction']}")
    return raw


def _write(tmp_path, raw) -> Path:
    path = tmp_path / "prereg.yaml"
    path.write_text(yaml.safe_dump(raw))
    return path


def test_a_run_refuses_an_unfrozen_prereg(tmp_path):
    raw = _filled(yaml.safe_load(PREREG.read_text()))
    raw["status"], raw["frozen_by"] = "proposed", None
    with pytest.raises(RuntimeError, match="frozen"):
        load_prereg(_write(tmp_path, raw))


def test_a_run_refuses_while_any_value_is_tbd(tmp_path):
    raw = yaml.safe_load(PREREG.read_text())
    assert "variants[12].overrides.h_mm" in tbd_paths(raw)
    with pytest.raises(RuntimeError, match="TBD"):
        load_prereg(PREREG)
    raw["status"], raw["frozen_by"] = "frozen", "owner 2026-12-21"
    with pytest.raises(ValueError, match=r"variants\[12\]\.overrides\.h_mm"):
        load_prereg(_write(tmp_path, raw))  # cannot be frozen with a TBD left
    with pytest.raises(ValueError, match="TBD"):
        load_prereg(_write(tmp_path, raw), frozen=False)


def test_a_frozen_copy_loads_for_a_run(tmp_path):
    raw = _filled(yaml.safe_load(PREREG.read_text()))
    raw["status"], raw["frozen_by"] = "frozen", "owner 2026-12-21"
    p = load_prereg(_write(tmp_path, raw))
    assert not tbd_paths(raw) and len(p.variants) == 20
    assert (p.status, p.frozen_by) == ("frozen", "owner 2026-12-21")


def test_unknown_key_is_rejected(tmp_path):
    raw = yaml.safe_load(PREREG.read_text())
    raw["surprise"] = 1
    with pytest.raises(ValueError, match="surprise"):
        load_prereg(_write(tmp_path, raw), frozen=False)


def test_missing_and_nested_bad_keys_are_rejected(tmp_path):
    raw = yaml.safe_load(PREREG.read_text())
    del raw["seeds"]
    with pytest.raises(ValueError, match="seeds"):
        load_prereg(_write(tmp_path, raw), frozen=False)
    raw = yaml.safe_load(PREREG.read_text())
    raw["thresholds"]["speedup_typo"] = 2.0
    with pytest.raises(ValueError, match="speedup_typo"):
        load_prereg(_write(tmp_path, raw), frozen=False)
    raw = yaml.safe_load(PREREG.read_text())
    raw["variants"][0]["overrides"]["h"] = 3.0  # not a RunSettings field
    with pytest.raises(ValueError, match="'h'"):
        load_prereg(_write(tmp_path, raw), frozen=False)


def test_bad_values_are_rejected(tmp_path):
    for edit, match in (
        (lambda r: r.update(status="final"), "status"),
        (lambda r: r.update(status="frozen", frozen_by=None), "frozen_by"),
        (lambda r: r.update(status="frozen", frozen_by=" "), "frozen_by"),
        (lambda r: r.update(status="proposed", frozen_by="owner"), "frozen_by"),
        (lambda r: r["variants"][0].update(split="train"), "split"),
        (lambda r: r["variants"][0]["overrides"].update(h_mm="six"), "number or TBD"),
        (lambda r: r.pop("controller_ruling"), "controller_ruling"),
        (lambda r: r["hybrid"].update(warmup_fen=5), "warmup_fen"),
        (lambda r: r["operating_point"].pop("q"), "'q'"),
        (lambda r: r["budget"].update(cpu_hour=1), "cpu_hour"),
        (lambda r: r["signals"].append({"kind": "oracle", "spearman": 0.5}), "spearman"),
        (lambda r: r["signals"].append({"kind": "magic"}), "kind"),
        (lambda r: r["presets"]["white"].update(whit=1.0), "whit"),
        (lambda r: r["operating_point"].update(preset="nope"), "nope"),
        (lambda r: r["variants"].append(dict(r["variants"][0])), "duplicate"),
        (lambda r: r["variants"][1].update(key=r["variants"][0]["key"]), "duplicate"),
    ):
        raw = yaml.safe_load(PREREG.read_text())
        edit(raw)
        with pytest.raises(ValueError, match=match):
            load_prereg(_write(tmp_path, raw), frozen=False)
