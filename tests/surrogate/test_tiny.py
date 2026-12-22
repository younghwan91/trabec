"""The tiny CPU ensemble, its training data and the learning curve (P0.5 plan, Task 9).

Pipeline smoke only: four short cantilever trajectories (8 steps each), no real experiment."""

import copy
import json
import math
from pathlib import Path

import pytest
import torch
import yaml

from trabec.cli import main
from trabec.examples import load_problem
from trabec.hybrid.verdict import Variant, load_prereg
from trabec.problem.spec import SettingsRefused
from trabec.surrogate.data import (
    FINGERPRINT_COS,
    IN_CHANNELS,
    MANIFEST,
    STATIC_CHANNELS,
    check_disjoint,
    fingerprint,
    fingerprint_cos,
    input_fields,
    load_manifest,
    load_training_list,
    load_trajectory,
    model_input,
    record_trajectories,
    sha256,
    variant_identity,
)
from trabec.surrogate.tiny import (
    TinyEnsemble,
    build_member,
    fit_learning_curve,
    load_ensemble,
    spec_stop_check,
    split_validation,
    train_tiny,
    trajectories_needed,
)
from trabec.topopt.optimize import FemEvaluator, OptConfig, OptSession

ROOT = Path(__file__).resolve().parents[2]
CANTILEVER = Path("problems/cantilever.yaml")
PREREG = ROOT / "experiments" / "p05" / "prereg.yaml"
STEPS = 8


def _variants():
    out = []
    for i, (vf, sigma) in enumerate([(0.25, 10.0), (0.3, 20.0), (0.35, 5.0), (0.28, 25.0)]):
        ov = {"volume_fraction": vf, "direction_sigma_deg": sigma}
        out.append(Variant(f"cantilever/train{i}", CANTILEVER, ov, "training"))
    return out


@pytest.fixture(scope="module")
def data(tmp_path_factory):
    out = tmp_path_factory.mktemp("traj")
    record_trajectories(_variants(), out, every=1, load=load_problem, root=ROOT, max_iter=STEPS)
    return out


@pytest.fixture(scope="module")
def problem():
    return load_problem(ROOT / CANTILEVER)


def _rho(problem, seed=0):
    g = torch.Generator().manual_seed(seed)
    d = problem.domain
    r = 0.2 + 0.6 * torch.rand(d.design.shape, generator=g, dtype=torch.float64)
    return torch.where(d.solid, 1.0, torch.where(d.void, 0.0, r)).double()


def _fem(problem):
    p = problem
    return FemEvaluator(p.domain, p.basis, p.cases, p.settings, precond="jacobi",
                        tol_schedule=((0, 1e-8),))  # fmt: skip


# --- learning curve --------------------------------------------------------------------------


def test_learning_curve_recovers_a_power_law():
    a, alpha = fit_learning_curve([12, 25, 50], [0.2 * n**-0.5 for n in (12, 25, 50)])
    assert a == pytest.approx(0.2) and alpha == pytest.approx(0.5)
    assert trajectories_needed(a, alpha, 0.95) == pytest.approx((0.2 / 0.05) ** 2)


def test_learning_curve_rejects_bad_input_and_flat_curves_need_infinity():
    with pytest.raises(ValueError):
        fit_learning_curve([12], [0.1])
    with pytest.raises(ValueError):
        fit_learning_curve([12, 25], [0.1, 0.0])
    assert trajectories_needed(0.1, 0.0, 0.95) == math.inf
    with pytest.raises(ValueError):
        trajectories_needed(0.1, 0.5, 1.0)


# --- data ------------------------------------------------------------------------------------


def test_input_fields_are_bounded_and_mark_supports_and_loads(problem):
    f = input_fields(problem)
    assert f.shape == (len(STATIC_CHANNELS), *problem.domain.design.shape)
    assert f.dtype == torch.float32 and float(f.min()) >= 0.0 and float(f.max()) <= 1.0
    dist_fixed = f[STATIC_CHANNELS.index("dist_fixed")]
    dist_load = f[STATIC_CHANNELS.index("dist_load")]
    assert float(dist_fixed[0].max()) == 0.0  # the beam is fixed at x = 0
    assert float(dist_load[-1].min()) == 0.0 and float(dist_load[0].min()) > 0.5  # tip load
    vf = f[STATIC_CHANNELS.index("volume_fraction")]
    assert torch.all(vf == problem.settings.volume_fraction)


def test_record_writes_trajectories_and_a_manifest(data, problem):
    m = load_manifest(data)
    assert [e["key"] for e in m["trajectories"]] == [v.key for v in _variants()]
    tr = load_trajectory(data, m["trajectories"][0])
    n = problem.domain.design.shape
    assert tr["rho"].shape == (STEPS, *n) and tr["rho"].dtype == torch.float16
    assert tr["target"].shape == (STEPS, *n) and tr["static"].shape[0] == len(STATIC_CHANNELS)
    assert tr["iteration"].tolist() == list(range(STEPS))
    assert "threads" in tr["runtime"] and tr["seconds_cpu"] > 0.0
    # the target is dJ/drho / |J| (compliance: <= 0 on the design cells)
    assert float(tr["target"][:, tr["design"]].max()) <= 0.0
    assert tr["variant"]["overrides"]["volume_fraction"] == 0.25


def test_record_resumes_without_rerunning(data):
    before = {p.name: p.stat().st_mtime_ns for p in data.glob("*.pt")}

    record_trajectories(_variants(), data, every=1, load=load_problem, root=ROOT,
                        max_iter=STEPS)  # fmt: skip
    assert {p.name: p.stat().st_mtime_ns for p in data.glob("*.pt")} == before
    assert (data / MANIFEST).exists()


def test_corrupted_trajectory_is_refused(data, tmp_path):
    m = load_manifest(data)
    entry = dict(m["trajectories"][0], sha256="0" * 64)
    with pytest.raises(ValueError, match="sha256"):
        load_trajectory(data, entry)


def test_training_variants_must_be_disjoint_from_the_prereg():
    held = load_prereg(PREREG, frozen=False).variants
    drone = held[0]
    same = Variant("drone/train0", drone.problem, dict(drone.overrides), "training")
    with pytest.raises(ValueError, match="held-out"):
        check_disjoint([same], held, ROOT, load_problem)
    renamed = Variant(drone.key, drone.problem, {"h_mm": 6.0}, "training")
    with pytest.raises(ValueError, match="held-out"):
        check_disjoint([renamed], held, ROOT, load_problem)
    other = Variant("drone/train1", drone.problem, {**drone.overrides, "volume_fraction": 0.1},
                    "training")  # fmt: skip
    check_disjoint([other], held, ROOT, load_problem)
    # within NEAR of a held-out variant counts as that variant
    near = Variant("drone/train2", drone.problem, {**drone.overrides, "volume_fraction": 0.0805},
                   "training")  # fmt: skip
    with pytest.raises(ValueError, match="held-out"):
        check_disjoint([near], held, ROOT, load_problem)
    # the prereg's cantilever variants are still TBD: no cantilever training variant can be shown
    # to be disjoint yet
    with pytest.raises(ValueError, match="TBD"):
        check_disjoint(_variants()[:1], held, ROOT, load_problem)
    with pytest.raises(ValueError, match="repeat"):
        check_disjoint([other, other], (), ROOT, load_problem)


def test_disjointness_compares_resolved_values_not_spellings(tmp_path):
    """The reviewer's three bypasses, and a copy of the problem file under another name."""
    held = load_prereg(PREREG, frozen=False).variants
    drone = next(v for v in held if v.key == "drone_frame/h6/sigma0/vf0.08")
    sigma30 = next(v for v in held if v.key == "drone_frame/h6/sigma30/vf0.08")
    assert sigma30.overrides["direction_sigma_deg"] == 30.0  # the drone file's default sigma
    ints = Variant("t/int", drone.problem, {"h_mm": 6, "direction_sigma_deg": 0,
                                            "volume_fraction": 0.08}, "training")  # fmt: skip
    omitted = Variant("t/omit", drone.problem, {"h_mm": 6.0, "volume_fraction": 0.08}, "training")
    absolute = Variant("t/abs", (ROOT / drone.problem).resolve(), dict(drone.overrides),
                       "training")  # fmt: skip
    import shutil

    shutil.copytree(ROOT / "problems" / "reference", tmp_path / "reference")
    copy_path = tmp_path / "copy.yaml"
    copy_path.write_text((ROOT / drone.problem).read_text())
    copied = Variant("t/copy", copy_path, dict(drone.overrides), "training")
    for v in (ints, omitted, absolute, copied):
        with pytest.raises(ValueError, match="held-out"):
            # root "." on purpose: paths must resolve
            check_disjoint([v], held, Path("."), load_problem)
    # the resolved identity is spelling-free
    a = variant_identity(ints, ROOT, load_problem)
    b = variant_identity(Variant("x", drone.problem, drone.overrides, "training"), ROOT,
                         load_problem)  # fmt: skip
    assert a == b and a.digest == b.digest


DRONE = ROOT / "problems" / "drone_frame.yaml"
OUTLINE = "reference_outline: reference/x_frame_outline.json"


def _drone_copy(tmp_path, name: str, edit) -> Path:
    """A copy of the drone problem file in tmp_path (with its reference folder), edited."""
    import shutil

    if not (tmp_path / "reference").exists():
        shutil.copytree(ROOT / "problems" / "reference", tmp_path / "reference")
    text = DRONE.read_text()
    new = edit(text)
    assert new != text
    path = tmp_path / name
    path.write_text(new)
    return path


def test_copies_that_differ_only_in_spelling_or_provenance_are_refused(tmp_path):
    """R1: the problem is identified by what it builds, not by how its file is written."""
    held = load_prereg(PREREG, frozen=False).variants
    drone = next(v for v in held if v.key == "drone_frame/h6/sigma0/vf0.08")
    assert OUTLINE in DRONE.read_text() and "physics:" not in DRONE.read_text()
    source = next(ln for ln in DRONE.read_text().splitlines() if ln.strip().startswith("source:"))
    copies = {
        "physics": _drone_copy(tmp_path, "physics.yaml", lambda t: "physics: elasticity\n" + t),
        "dot_path": _drone_copy(tmp_path, "dot.yaml", lambda t: t.replace(
            OUTLINE, "reference_outline: ./reference/x_frame_outline.json")),
        "abs_path": _drone_copy(tmp_path, "abs.yaml", lambda t: t.replace(
            OUTLINE, f"reference_outline: {ROOT / 'problems/reference/x_frame_outline.json'}")),
        "source": _drone_copy(tmp_path, "source.yaml", lambda t: t.replace(
            source, '  source: "a different provenance string"')),
    }  # fmt: skip
    for name, path in copies.items():
        v = Variant(f"t/{name}", path, dict(drone.overrides), "training")
        with pytest.raises(ValueError, match="held-out"):
            check_disjoint([v], held, ROOT, load_problem)
    # N1: float noise on h is the same grid
    noisy = Variant("t/h", drone.problem, {**drone.overrides, "h_mm": 6.000000000001}, "training")
    with pytest.raises(ValueError, match="held-out"):
        check_disjoint([noisy], held, ROOT, load_problem)
    # a real change of the problem is not refused (here a different volume fraction)
    ok = Variant("t/ok", copies["physics"], {**drone.overrides, "volume_fraction": 0.1},
                 "training")  # fmt: skip
    check_disjoint([ok], held, ROOT, load_problem)


def test_tbd_block_catches_a_respelled_copy(tmp_path):
    """A cantilever copy with the default physics written out is still a cantilever whose
    held-out variants are TBD."""
    held = load_prereg(PREREG, frozen=False).variants
    text = (ROOT / CANTILEVER).read_text()
    path = tmp_path / "cant.yaml"
    path.write_text("physics: elasticity\n" + text.replace("box_mm: [60.0, 20.0, 20.0]",
                                                            "box_mm: [60, 20, 20]"))  # fmt: skip
    v = Variant("t/cant", path, {"volume_fraction": 0.25, "direction_sigma_deg": 10.0}, "training")
    with pytest.raises(ValueError, match="TBD"):
        check_disjoint([v], held, ROOT, load_problem)


CANT_HELD = Variant("cantilever/h2.5/sigma30/vf0.3", CANTILEVER,
                    {"h_mm": 2.5, "direction_sigma_deg": 30.0, "volume_fraction": 0.3},
                    "evaluation")  # fmt: skip


def _cant_copy(tmp_path, name: str, *edits: tuple[str, str]) -> Path:
    text = (ROOT / CANTILEVER).read_text()
    for old, new in edits:
        assert old in text
        text = text.replace(old, new)
    path = tmp_path / name
    path.write_text(text)
    return path


def _scaled_cantilevers(tmp_path) -> dict[str, Path]:
    """R2: copies the objective's scale invariances map onto the same trajectory."""
    return {
        "E0": _cant_copy(tmp_path, "e0.yaml", ("E0: 1900.0", "E0: 3800.0")),
        "load": _cant_copy(tmp_path, "load.yaml", ("load_N: 100.0", "load_N: 200.0")),
        "weights": _cant_copy(tmp_path, "w.yaml", ("down: 1.0", "down: 2.0"),
                              ("swing: 1.0", "swing: 2.0")),
    }  # fmt: skip


def test_scaled_copies_of_a_held_out_variant_are_refused_by_behaviour(tmp_path):
    """R2: E0 x2, load x2 and every case weight x2 build another problem digest but the same
    trajectory; the fingerprint refuses them. Genuinely different variants pass."""
    held = [CANT_HELD]
    for name, path in _scaled_cantilevers(tmp_path).items():
        v = Variant(f"t/{name}", path, dict(CANT_HELD.overrides), "training")
        held_ident = variant_identity(CANT_HELD, ROOT, load_problem)
        assert variant_identity(v, ROOT, load_problem) != held_ident
        with pytest.raises(ValueError, match="behaves like") as err:
            check_disjoint([v], held, ROOT, load_problem)
        cos = float(str(err.value).split("cosine ")[1].split()[0])
        assert cos > 1.0 - 1e-8, (name, cos)
    # another volume fraction or sigma, or another weighting of the cases at the same settings
    ov = CANT_HELD.overrides
    other = [
        Variant("t/vf", CANTILEVER, {**ov, "volume_fraction": 0.35}, "training"),
        Variant("t/sigma", CANTILEVER, {**ov, "direction_sigma_deg": 25.0}, "training"),
        Variant("t/swing", _cant_copy(tmp_path, "swing.yaml", ("swing: 1.0", "swing: 3.0")),
                dict(ov), "training"),
    ]  # fmt: skip
    check_disjoint(other, held, ROOT, load_problem)
    a, b = (fingerprint(load_problem(ROOT / v.problem, **v.overrides))
            for v in (CANT_HELD, other[2]))  # fmt: skip
    assert fingerprint_cos(a, b) < FINGERPRINT_COS


def test_geometrically_scaled_copies_are_refused_by_behaviour(tmp_path):
    """R3: every length and h times 2 is the same grid, masks and trajectory (J scales by 1/2
    for every case; the filter stays 2 cells); h is not in the fingerprint gate. Times 1.2 moves
    the filter to 2 cells from 2.4: a different trajectory, which passes."""
    held = Variant("cantilever/h5/sigma30/vf0.3", CANTILEVER,
                   {"h_mm": 5.0, "direction_sigma_deg": 30.0, "volume_fraction": 0.3},
                   "evaluation")  # fmt: skip

    def scaled(s: float) -> Path:
        return _cant_copy(tmp_path, f"x{s}.yaml",
                          ("box_mm: [60.0, 20.0, 20.0]",
                           f"box_mm: [{60.0 * s}, {20.0 * s}, {20.0 * s}]"),
                          ("tip_pad_mm: 5.0", f"tip_pad_mm: {5.0 * s}"))  # fmt: skip

    double = Variant("t/x2", scaled(2.0), {**held.overrides, "h_mm": 10.0}, "training")
    with pytest.raises(ValueError, match="behaves like") as err:
        check_disjoint([double], [held], ROOT, load_problem)
    assert float(str(err.value).split("cosine ")[1].split()[0]) > 1.0 - 1e-8
    # x1.2 on a grid of the same shape: h 3 against 2.5
    held25 = Variant("cantilever/h2.5/sigma30/vf0.3", CANTILEVER, {**held.overrides, "h_mm": 2.5},
                     "evaluation")  # fmt: skip
    wider = Variant("t/x1.2", scaled(1.2), {**held.overrides, "h_mm": 3.0}, "training")
    check_disjoint([wider], [held25], ROOT, load_problem)
    a, b = (fingerprint(load_problem(ROOT / v.problem, **v.overrides))
            for v in (held25, wider))  # fmt: skip
    assert a.shape == b.shape and fingerprint_cos(a, b) < FINGERPRINT_COS


def test_tbd_block_refuses_scaled_copies(tmp_path):
    """R2: load x2 and case weights x2 got past the TBD block by digest."""
    held = load_prereg(PREREG, frozen=False).variants
    for name, path in _scaled_cantilevers(tmp_path).items():
        v = Variant(f"t/{name}", path, {"volume_fraction": 0.25, "direction_sigma_deg": 10.0},
                    "training")  # fmt: skip
        with pytest.raises(ValueError, match="TBD"):
            check_disjoint([v], held, ROOT, load_problem)


def test_fingerprint_is_scale_free_and_sees_the_loads():
    f = fingerprint(load_problem(ROOT / CANTILEVER, **CANT_HELD.overrides))
    assert f.shape == (24, 8, 8) and f.dtype == torch.float64 and bool((f <= 0).all())
    assert fingerprint_cos(f, 2.0 * f) == pytest.approx(1.0)
    assert fingerprint_cos(f, -f) == pytest.approx(-1.0)
    assert fingerprint_cos(torch.zeros(3), torch.zeros(3)) == 1.0
    assert fingerprint_cos(torch.zeros(3), torch.ones(3)) == 0.0
    assert 0.99 < FINGERPRINT_COS < 1.0


@pytest.mark.parametrize("error", [TypeError, ValueError])
def test_an_error_during_the_check_refuses(error):
    """N6: only the loader's `SettingsRefused` means "not this problem"; any other error while
    checking, a plain ValueError from a bug included, refuses instead of passing."""

    def buggy(path, **ov):
        if "material" in ov:  # the check's own builds at another variant's settings
            raise error("a bug in an example")
        return load_problem(path, **ov)

    near = Variant("t/near", CANTILEVER, {**CANT_HELD.overrides, "direction_sigma_deg": 30.2},
                   "training")  # fmt: skip
    with pytest.raises(ValueError, match=f"check failed.*{error.__name__}"):
        check_disjoint([near], [CANT_HELD], ROOT, buggy)
    with pytest.raises(ValueError, match="held-out"):  # the same variant, checked properly
        check_disjoint([near], [CANT_HELD], ROOT, load_problem)
    # the TBD branch builds the held-out file at the training settings; the cantilever at the
    # drone's settings is refused by the loader with SettingsRefused (penalty weights), which
    # is "not this problem"
    held = load_prereg(PREREG, frozen=False).variants
    drone = Variant("t/drone", Path("problems/drone_frame.yaml"),
                    {"h_mm": 6.0, "direction_sigma_deg": 5.0, "volume_fraction": 0.1},
                    "training")  # fmt: skip
    with pytest.raises(ValueError, match=f"check failed.*{error.__name__}"):
        check_disjoint([drone], held, ROOT, buggy)
    check_disjoint([drone], held, ROOT, load_problem)


def test_settings_the_loader_cannot_build_raise_settings_refused():
    drone = load_problem(ROOT / "problems/drone_frame.yaml")
    cant = load_problem(ROOT / CANTILEVER)
    with pytest.raises(SettingsRefused, match="penalties"):  # weights for a missing penalty
        load_problem(ROOT / CANTILEVER, penalties=dict(drone.settings.penalties))
    with pytest.raises(SettingsRefused, match="does not divide"):
        load_problem(ROOT / "problems/drone_frame.yaml", h_mm=2.5)
    with pytest.raises(SettingsRefused, match="conduction"):
        load_problem(ROOT / "problems/heat_sink.yaml", material=cant.settings.material)


@pytest.mark.slow
def test_drone_scaled_and_noisy_copies_are_refused(tmp_path):
    """R2 and N5 on the evaluation variant drone_frame/h6/sigma0/vf0.08 (about 2 min per drone
    fingerprint on the shared host): E0 3800, float noise in a load and in a penalty weight."""
    held = load_prereg(PREREG, frozen=False).variants
    drone = next(v for v in held if v.key == "drone_frame/h6/sigma0/vf0.08")
    copies = {
        "E0": _drone_copy(tmp_path, "e0.yaml", lambda t: t.replace("E0: 1900.0", "E0: 3800.0")),
        "crash": _drone_copy(tmp_path, "crash.yaml", lambda t: t.replace(
            "crash: 300 ", "crash: 300.0000001 ")),
        "aero": _drone_copy(tmp_path, "aero.yaml", lambda t: t.replace(
            "aero: 0.1 ", "aero: 0.1000001 ")),
    }  # fmt: skip
    for name, path in copies.items():
        v = Variant(f"t/{name}", path, dict(drone.overrides), "training")
        with pytest.raises(ValueError, match="behaves like"):
            check_disjoint([v], held, ROOT, load_problem)


def test_resume_refuses_a_file_recorded_differently(data, tmp_path):
    import shutil

    work = tmp_path / "traj"
    shutil.copytree(data, work)
    v0 = _variants()[0]
    refuse = load_problem  # each call refuses before anything runs

    changed = [Variant(v0.key, v0.problem, {**v0.overrides, "volume_fraction": 0.31},
                       "training")]  # fmt: skip
    with pytest.raises(ValueError, match="identity|variant"):
        record_trajectories(changed, work, every=1, load=refuse, root=ROOT, max_iter=STEPS)
    with pytest.raises(ValueError, match="recording"):
        record_trajectories([v0], work, every=2, load=refuse, root=ROOT, max_iter=STEPS)
    with pytest.raises(ValueError, match="recording"):  # a smoke file is not certified later
        record_trajectories([v0], work, every=1, load=refuse, root=ROOT, max_iter=STEPS,
                            meta={"smoke": False, "prereg_sha256": "abc"})  # fmt: skip


def test_training_list_is_read_strictly(tmp_path):
    p = tmp_path / "train.yaml"
    row = {"key": "a", "problem": str(CANTILEVER), "overrides": {"volume_fraction": 0.3}}
    p.write_text(yaml.safe_dump({"variants": [row]}))
    (v,) = load_training_list(p)
    assert v.split == "training" and v.overrides == {"volume_fraction": 0.3}
    p.write_text(yaml.safe_dump({"variants": [
        {"key": "a", "problem": str(CANTILEVER), "overrides": {"nope": 1.0}}]}))  # fmt: skip
    with pytest.raises(ValueError, match="RunSettings"):
        load_training_list(p)


# --- ensemble --------------------------------------------------------------------------------


@pytest.mark.parametrize("arch", ["patch_cnn", "fno_lite"])
def test_members_run_on_any_grid(arch):
    m = build_member(arch, 0)
    for shape in [(24, 8, 8), (13, 7, 5)]:
        x = torch.rand(2, IN_CHANNELS, *shape)
        assert m(x).shape == (2, 1, *shape)


def test_ensemble_is_an_evaluator_and_reports_disagreement(problem):
    members = [build_member("patch_cnn", s) for s in (0, 1)]
    ens = TinyEnsemble(members, problem)
    rho = _rho(problem)
    ev = ens.evaluate(rho, 0)
    assert ev.dJ_drho.shape == rho.shape and ev.dJ_drho.dtype == rho.dtype
    assert ev.J.ndim == 0 and ev.G.shape == (problem.basis.F.shape[0],) * 2
    assert bool(torch.isnan(ev.G).all())
    assert 0.0 <= ev.info["disagreement"] <= 2.0 and ev.info["disagreement"] > 0.0
    assert ev.info["charge"] == "surrogate" and ev.info["converged"]
    assert ev.info["verified"] is False
    assert set(ev.info["seconds"]) == {"solve", "sensitivity"}
    assert float(ev.dJ_drho[~problem.domain.design].abs().max()) == 0.0
    # it drives the optimiser like any evaluator
    session = OptSession(problem.domain, problem.settings, ens, OptConfig(max_iter=2),
                         penalties=problem.penalties)  # fmt: skip
    session.step()
    session.step()
    assert session.iteration == 2


def test_identical_members_have_zero_disagreement(problem):
    m = build_member("fno_lite", 3)
    ens = TinyEnsemble([m, copy.deepcopy(m), copy.deepcopy(m)], problem)
    assert ens.evaluate(_rho(problem), 0).info["disagreement"] == pytest.approx(0.0, abs=1e-12)
    assert TinyEnsemble([m], problem).evaluate(_rho(problem), 0).info["disagreement"] == 0.0


def test_unbound_ensemble_refuses_to_evaluate(problem):
    with pytest.raises(RuntimeError, match="bind"):
        TinyEnsemble([build_member("patch_cnn", 0)], None).evaluate(_rho(problem), 0)


def test_truth_gives_cos_true_and_finetune_anchors_and_improves(problem):
    truth = _fem(problem)
    rho = _rho(problem, seed=1)
    fem = _fem(problem).evaluate(rho, 0)
    target = (fem.dJ_drho / fem.J.abs())[problem.domain.design]
    t_scale = float(target.pow(2).mean().sqrt())  # as train_tiny sets it
    members = [build_member("patch_cnn", s) for s in (0, 1)]
    ens = TinyEnsemble(members, problem, truth, t_scale=t_scale)
    ev0 = ens.evaluate(rho, 0)
    assert -1.0 <= ev0.info["cos_true"] <= 1.0 and ev0.info["truth_seconds"] > 0.0
    # the constant-field floor and the centred cosine travel with every cos_true
    g = fem.dJ_drho[problem.domain.design]
    floor = float(-g.sum() / (g.norm() * g.numel() ** 0.5))
    assert ev0.info["cos_constant"] == pytest.approx(floor) and floor > 0.5
    assert -1.0 <= ev0.info["cos_centred"] <= 1.0
    assert not ev0.info["anchored"] and float(ev0.J) == 1.0
    ens.finetune(rho, fem, steps=40)
    ev1 = ens.evaluate(rho, 0)
    assert ev1.info["anchored"] and ev1.info["n_anchor"] == 1
    assert ev1.info["cos_true"] > ev0.info["cos_true"] + 0.05
    assert float(ev1.J) == pytest.approx(float(fem.J))  # at the anchor J is the FEM's J
    # the scale follows |J| of the anchor: magnitude within a factor 3 of the FEM's
    ratio = float(ev1.dJ_drho.norm() / fem.dJ_drho.norm())
    assert 1 / 3 < ratio < 3


def test_bind_copies_members(problem):
    base = TinyEnsemble([build_member("patch_cnn", 0)], None)
    a, b = base.bind(problem), base.bind(problem)
    rho = _rho(problem)
    a.finetune(rho, _fem(problem).evaluate(rho, 0), steps=5)
    pa = next(a.members[0].parameters())
    pb = next(b.members[0].parameters())
    p0 = next(base.members[0].parameters())
    assert not torch.equal(pa, pb) and torch.equal(pb, p0)


# --- training --------------------------------------------------------------------------------


def test_training_lowers_the_error_on_a_toy_set(data, problem, tmp_path):
    # 24 steps of batch 2 = 2 epochs of the 3 training trajectories (8 states each)
    ens = train_tiny(data, n_traj=3, arch="patch_cnn", members=2, seed=0, steps=24, val_traj=1,
                     batch=2)  # fmt: skip
    start = ens.history[0]["one_minus_cos_median"]
    assert [h["step"] for h in ens.history] == [0, 24]
    assert ens.meta["val_one_minus_cos"] < start
    assert ens.meta["val"] == ens.history[-1] and ens.meta["stopped_by"] == "steps"
    assert ens.meta["val"]["cos_constant_median"] > 0.5  # the floor is reported with it
    assert set(ens.meta["train_keys"]).isdisjoint(ens.meta["val_keys"])
    assert "threads" in ens.meta["runtime"]
    # save, load, bind: the same predictions
    ens.save(tmp_path / "e.pt")
    back = load_ensemble(tmp_path / "e.pt", problem)
    rho = _rho(problem)
    assert torch.equal(ens.bind(problem).evaluate(rho, 0).dJ_drho, back.evaluate(rho, 0).dJ_drho)


def test_validation_selects_nothing(data):
    """The returned members depend only on the step budget, not on how often validation runs,
    and the reported score is that of the returned members."""
    kw = dict(n_traj=2, arch="patch_cnn", members=1, seed=1, steps=6, val_traj=1, batch=2)
    a, b = train_tiny(data, **kw), train_tiny(data, eval_every=1, **kw)
    assert len(b.history) == 7
    for pa, pb in zip(a.members[0].parameters(), b.members[0].parameters(), strict=True):
        assert torch.equal(pa, pb)
    assert a.meta["val_one_minus_cos"] == b.meta["val_one_minus_cos"]


def test_validation_split_ignores_list_order(data):
    entries = load_manifest(data)["trajectories"]
    _, v1 = split_validation(entries, 2)
    _, v2 = split_validation(list(reversed(entries)), 2)
    assert {e["key"] for e in v1} == {e["key"] for e in v2}


def test_time_guard_flags_the_run(data):
    ens = train_tiny(data, n_traj=1, arch="patch_cnn", members=1, steps=50, eval_every=1,
                     val_traj=1, max_minutes=0.0)  # fmt: skip
    assert ens.meta["stopped_by"] == "max_minutes" and ens.meta["steps"] is None


def test_undefined_spearman_counts_as_stop(data):
    ens = train_tiny(data, n_traj=1, arch="patch_cnn", members=1, steps=1, val_traj=1)
    val = ens.meta["val"]
    assert val["spearman"] is None and val["spearman_status"].startswith("undefined")
    check = spec_stop_check(0.99, 0.95, val["spearman"])
    assert check["stop"] and check["spearman"] == "undefined"
    assert spec_stop_check(0.99, 0.95, math.nan)["stop"]
    assert not spec_stop_check(0.99, 0.95, 0.6)["stop"]
    assert spec_stop_check(0.94, 0.95, 0.6)["stop"]


def test_oracle_reports_the_floor_next_to_cos_true(problem):
    from trabec.surrogate.oracle import ErrorModel, OracleSurrogate

    ev = OracleSurrogate(_fem(problem), ErrorModel(white=0.3), problem.domain,
                         seed=0).evaluate(_rho(problem), 0)  # fmt: skip
    assert 0.5 < ev.info["cos_constant"] < 1.0 and -1.0 <= ev.info["cos_centred"] <= 1.0


def test_training_needs_enough_trajectories(data):
    with pytest.raises(ValueError, match="n_traj"):
        train_tiny(data, n_traj=4, arch="patch_cnn", val_traj=1, steps=1)


def test_model_input_stacks_rho_first(problem):
    x = model_input(_rho(problem), input_fields(problem))
    assert x.shape == (1, IN_CHANNELS, *problem.domain.design.shape)


# --- CLI -------------------------------------------------------------------------------------


def _prereg_without_cantilever(tmp_path) -> Path:
    raw = yaml.safe_load(PREREG.read_text())
    raw["variants"] = [v for v in raw["variants"] if "cantilever" not in v["problem"]]
    p = tmp_path / "prereg.yaml"
    p.write_text(yaml.safe_dump(raw, sort_keys=False))
    return p


def test_cli_record_and_learn_smoke(tmp_path, capsys):
    train = tmp_path / "train.yaml"
    rows = [{"key": v.key, "problem": str(v.problem), "overrides": v.overrides}
            for v in _variants()[:3]]  # fmt: skip
    train.write_text(yaml.safe_dump({"variants": rows}))
    prereg = _prereg_without_cantilever(tmp_path)
    base = ["p05", "record", str(train), "--out", str(tmp_path / "rec"), "--prereg", str(prereg),
            "--root", str(ROOT), "--every", "2", "--max-iter", "6", "--threads", "1"]  # fmt: skip
    assert main(base) == 2  # not committed: refused
    assert "commit" in capsys.readouterr().err
    assert main([*base, "--allow-uncommitted"]) == 0
    m = load_manifest(tmp_path / "rec")
    assert m["meta"]["smoke"] is True and len(m["trajectories"]) == 3
    # N7: the problem files the list points at are hashed into the manifest
    assert m["meta"]["problem_files_sha256"] == {str(CANTILEVER): sha256(ROOT / CANTILEVER)}
    assert m["trajectories"][0]["n_kept"] == 3
    capsys.readouterr()
    rc = main(["p05", "learn", str(tmp_path / "rec"), "--out", str(tmp_path / "learn"),
               "--n-traj", "1", "2", "--val-traj", "1", "--members", "2", "--steps", "2",
               "--cos-required", "0.95", "--threads", "1"])  # fmt: skip
    assert rc == 0
    out = json.loads((tmp_path / "learn" / "learn.json").read_text())
    assert {r["n_traj"] for r in out["runs"]} == {1, 2}
    assert "a" in out["fit"] and out["needed"]["cpu_seconds_per_trajectory"] > 0.0
    assert "not hybrid-driven" in out["scope"] and "threads" in out["runtime"]
    assert (tmp_path / "learn" / "patch_cnn_n2_s0.pt").exists()
    assert out["smoke"] is True and '"smoke": true' in capsys.readouterr().out
    assert all(c["n_traj"] == 2 for c in out["stop_check_on_validation"])
    # a point cut by the time guard never enters a fit
    rc = main(["p05", "learn", str(tmp_path / "rec"), "--out", str(tmp_path / "learn2"),
               "--n-traj", "1", "2", "--val-traj", "1", "--members", "1", "--steps", "3",
               "--max-minutes", "0", "--threads", "1"])  # fmt: skip
    assert rc == 0
    out = json.loads((tmp_path / "learn2" / "learn.json").read_text())
    assert "refused" in out["fit"] and "needed" not in out
    rc = main(["p05", "learn", str(tmp_path / "rec"), "--out", str(tmp_path / "learn3"),
               "--cos-required", "1.0"])  # fmt: skip
    assert rc == 2


def test_cli_record_refuses_a_missing_problem_file(tmp_path, capsys):
    train = tmp_path / "train.yaml"
    train.write_text(yaml.safe_dump({"variants": [
        {"key": "x", "problem": "problems/nope.yaml", "overrides": {}}]}))  # fmt: skip
    rc = main(["p05", "record", str(train), "--out", str(tmp_path / "rec"), "--prereg",
               str(PREREG), "--root", str(ROOT), "--allow-uncommitted"])  # fmt: skip
    assert rc == 2 and "problems/nope.yaml" in capsys.readouterr().err


def test_cli_record_refuses_a_held_out_variant(tmp_path, capsys):
    raw = yaml.safe_load(PREREG.read_text())
    v = raw["variants"][0]
    train = tmp_path / "train.yaml"
    train.write_text(yaml.safe_dump({"variants": [
        {"key": "x", "problem": v["problem"], "overrides": v["overrides"]}]}))  # fmt: skip
    rc = main(["p05", "record", str(train), "--out", str(tmp_path / "rec"), "--prereg",
               str(PREREG), "--root", str(ROOT), "--allow-uncommitted"])  # fmt: skip
    assert rc == 2 and "held-out" in capsys.readouterr().err
    assert not (tmp_path / "rec" / MANIFEST).exists()
