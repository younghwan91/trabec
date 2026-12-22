import numpy as np
import pytest
import torch
from scipy import ndimage

from trabec.viz.record import (
    CONDITIONS,
    EVALUATOR,
    VERIFIED,
    Event,
    GridMeta,
    Recording,
    RunRecorder,
    block_mean,
    fem_evidence,
    load,
)


class _Domain:
    h_mm = 3.0
    origin_mm = (0.0, 0.0, -18.0)


class _Session:
    """Duck-typed stand-in for an optimiser session: `rho` and `domain` only."""

    def __init__(self, rho):
        self.rho = rho
        self.domain = _Domain()


def _row(k):
    return {
        "iteration": k,
        "J": 2.0 - k * 0.1,
        "J0": torch.tensor(2.0),  # tensors and numpy scalars must survive JSON
        "volume": np.float32(0.3),
        "seconds": {"solve": 0.01},
        "info": {"iters": [3, 4], "converged": True},
    }


FEM = {"J": 1.0, "std": 0.1, "evaluator": "fem", "volume": 0.25}


def test_round_trip(tmp_path):
    rng = np.random.default_rng(0)
    rec = RunRecorder(GridMeta((6, 5, 4), 3.0, (0.0, 0.0, -18.0)), evaluator="surrogate")
    rec.meta["title"] = "t"
    fields = [rng.random((6, 5, 4)) for _ in range(3)]
    rec.record(torch.from_numpy(fields[0]), _row(0))
    rec.mark(CONDITIONS, "load turned")
    rec.record(torch.from_numpy(fields[1]), _row(1))
    rec.mark(EVALUATOR, "fem")
    rec.record(fields[2], _row(2))
    rec.mark(VERIFIED, "final", rho=(fields[2] > 0.5), evidence=FEM, step=2)
    path = rec.save(tmp_path / "run.npz")

    back = load(path)
    assert back.grid == GridMeta((6, 5, 4), 3.0, (0.0, 0.0, -18.0), "mm")
    assert back.synthetic is False
    assert back.steps == 4  # the verified design is one more step
    assert back.densities.dtype == np.float16
    for k in range(3):
        np.testing.assert_allclose(back.density(k), fields[k], atol=1e-3)
    np.testing.assert_array_equal(back.density(3), (fields[2] > 0.5).astype(np.float32))
    assert back.rows[0]["J0"] == 2.0 and back.rows[0]["info"]["iters"] == [3, 4]
    # the verified step carries its own numbers, not the previous row's
    assert back.rows[3] == {
        "verified": True,
        "marked": VERIFIED,
        "verified_step": 2,
        "iteration": 2,
        "volume": 0.25,
    }
    assert [(e.at, e.kind, e.label) for e in back.events] == [
        (1, CONDITIONS, "load turned"),
        (2, EVALUATOR, "fem"),
        (4, VERIFIED, "final"),
    ]
    assert back.events[2].data == {"evidence": FEM, "step": 2}
    assert back.meta["title"] == "t"
    assert [back.evaluator_at(k) for k in range(4)] == ["surrogate", "surrogate", "fem", "fem"]
    assert back.verification_of(3).label == "final"
    assert back.verification_of(2) is None


def test_synthetic_recording_is_never_verified(tmp_path):
    rec = RunRecorder(GridMeta((4, 4, 4)), synthetic=True)
    rec.record(np.ones((4, 4, 4)), {"iteration": 0})
    rec.mark(VERIFIED, "x", rho=np.ones((4, 4, 4)), evidence=FEM, step=0)
    back = load(rec.save(tmp_path / "s"))
    assert back.synthetic is True
    assert all(back.verification_of(i) is None for i in range(back.steps))


def test_verified_needs_evidence():
    rec = RunRecorder(GridMeta((4, 4, 4)))
    rho = np.ones((4, 4, 4))
    with pytest.raises(ValueError, match="before anything"):
        rec.mark(VERIFIED, "x", rho=rho, evidence=FEM, step=0)
    rec.record(rho, {"iteration": 0})
    with pytest.raises(ValueError, match="needs rho"):
        rec.mark(VERIFIED, "x")
    with pytest.raises(ValueError, match="'fem'"):
        rec.mark(VERIFIED, "x", rho=rho, evidence={**FEM, "evaluator": "surrogate"}, step=0)
    with pytest.raises(ValueError, match="finite 'std'"):
        rec.mark(VERIFIED, "x", rho=rho, evidence={"J": 1.0, "evaluator": "fem"}, step=0)
    with pytest.raises(ValueError, match="not a recorded step"):
        rec.mark(VERIFIED, "x", rho=rho, evidence=FEM, step=5)
    with pytest.raises(ValueError, match="'verified' mark only"):
        rec.mark(CONDITIONS, "x", rho=rho)
    assert rec.events == [] and len(rec.frames) == 1


def test_disconnected_or_malformed_evidence_is_refused():
    with pytest.raises(ValueError, match="not connected"):
        fem_evidence(
            {
                "overall": {"mean": 2.0, "std": 0.5, "J": 3.0},
                "connectivity": {"connected": False, "reason": "load case 2 detached"},
            }
        )
    with pytest.raises(ValueError, match="not connected"):
        fem_evidence({**FEM, "connected": False})
    with pytest.raises(ValueError, match="volume"):
        fem_evidence({**FEM, "volume": "lots"})
    with pytest.raises(ValueError, match="volume"):
        fem_evidence({**FEM, "volume": 1.5})


def test_malformed_event_data_is_not_evidence():
    rec = RunRecorder(GridMeta((2, 2, 2)))
    rec.record(np.zeros((2, 2, 2)), {})
    out = rec.recording()
    for data in (None, [], {"evidence": None}, {"evidence": {**FEM, "J": "x"}}):
        bad = Recording(out.grid, out.densities, out.rows, [Event(1, VERIFIED, "x", data)],
                        synthetic=False)  # fmt: skip
        assert bad.verification_of(0) is None


def test_synthetic_flag_must_be_bool():
    with pytest.raises(ValueError, match="bool"):
        Recording(GridMeta((1, 1, 1)), np.zeros((1, 1, 1, 1)), [{}], [], synthetic=None)


def test_fem_evidence_from_evaluate_binary():
    result = {
        "overall": {"mean": 2.0, "std": 0.5, "J": 3.0},
        "volume_fraction": 0.3,
        "k": 2,
        "connectivity": {"components": 1, "connected": True, "reason": ""},
    }
    assert fem_evidence(result) == {
        "J": 2.0,
        "std": 0.5,
        "evaluator": "fem",
        "J_robust": 3.0,
        "volume": 0.3,
    }


def test_callback_pairs_each_row_with_the_density_it_evaluated():
    """An optimiser row is computed on the density the step started from; `session.rho` in the
    callback is the one after the update."""
    states = [np.full((2, 2, 2), v) for v in (0.1, 0.2, 0.3, 0.4)]
    sess = _Session(torch.from_numpy(states[0]))
    rec = RunRecorder()
    rec.start(sess)
    for k in range(3):
        sess.rho = torch.from_numpy(states[k + 1])  # the step updates the design
        rec(sess, {"iteration": k, "evaluated_on": float(states[k][0, 0, 0])})
    out = rec.recording()
    assert out.grid.h == 3.0  # read from session.domain
    for k in range(3):
        assert out.density(k)[0, 0, 0] == pytest.approx(out.rows[k]["evaluated_on"], abs=1e-3)
    # the density after the last step is kept, without numbers
    assert out.steps == 4 and out.rows[3] == {"after_last_step": True, "iteration": 3}
    assert out.density(3)[0, 0, 0] == pytest.approx(0.4, abs=1e-3)


def test_load_requires_the_synthetic_flag(tmp_path):
    import json

    rec = RunRecorder(GridMeta((2, 2, 2)))
    rec.record(np.zeros((2, 2, 2)), {})
    path = rec.save(tmp_path / "r.npz")
    with np.load(path) as z:
        meta = json.loads(str(z["meta"]))
        dens = z["densities"]
    del meta["synthetic"]
    np.savez_compressed(path, densities=dens, meta=np.array(json.dumps(meta)))
    with pytest.raises(ValueError, match="synthetic"):
        load(path)


def test_quantised_and_downsampled(tmp_path):
    rec = RunRecorder(GridMeta((8, 8, 3), 2.0), downsample=2, quantize=True)
    rho = np.linspace(0, 1, 8 * 8 * 3).reshape(8, 8, 3)
    rec.record(rho, {"iteration": 0})
    back = load(rec.save(tmp_path / "q"))
    assert back.densities.dtype == np.uint8
    assert back.grid.shape == (4, 4, 2) and back.grid.h == 4.0
    np.testing.assert_allclose(back.density(0), block_mean(rho, 2), atol=1 / 255)


def test_block_mean_partial_blocks():
    a = np.ones((5, 4, 3))
    a[4] = 3.0
    b = block_mean(a, 2)
    assert b.shape == (3, 2, 2)
    assert np.allclose(b[:2], 1.0) and np.allclose(b[2], 3.0)


def test_shape_mismatch_raises():
    rec = RunRecorder(GridMeta((4, 4, 4)))
    with pytest.raises(ValueError, match="does not match"):
        rec.record(np.zeros((4, 4, 5)), {})


def _drone_sized_run(steps):
    rng = np.random.default_rng(1)
    shape = (66, 66, 14)
    a = ndimage.gaussian_filter(rng.standard_normal(shape), 2.0)
    b = ndimage.gaussian_filter(rng.standard_normal(shape), 2.0)
    rec = RunRecorder(GridMeta(shape, 3.0))
    for k in range(steps):
        t = k / max(steps - 1, 1)
        phi = (1 - t) * a + t * b
        rec.record(1 / (1 + np.exp(-(1 + 20 * t) * phi)), {"iteration": k})
    return rec


def test_drone_sized_steps_stay_small(tmp_path):
    """Per-step size of a 66x66x14 run, scaled to 300 steps, stays well under 100 MB."""
    size = _drone_sized_run(30).save(tmp_path / "r.npz").stat().st_size
    assert size * 10 < 40e6, size


@pytest.mark.slow
def test_300_steps_of_66x66x14_stay_small(tmp_path):
    size = _drone_sized_run(300).save(tmp_path / "big.npz").stat().st_size
    assert size < 40e6, size


def _scene(shape, h=3.0, force=(0.0, 0.0, -5.0)):
    from trabec.viz.scene import LoadGroup, SceneSpec, SupportPatch

    solid = np.zeros(shape, dtype=bool)
    solid[0] = True
    void = np.zeros(shape, dtype=bool)
    void[-1, -1] = True
    return SceneSpec(
        grid=GridMeta(shape, h, (0.0, 0.0, -18.0)),
        loads=(LoadGroup("c", 0, (h * shape[0], 1.0, 2.0), force, 4),),
        supports=(SupportPatch((0.0, 1.0, 2.0), (0.0, 0.0, 0.0), (0.0, 2.0, 4.0), 0, -1, 9),),
        solid=solid,
        void=void,
        k=1.0,
    )


def test_scenes_and_fields_round_trip(tmp_path):
    shape = (6, 5, 4)
    rec = RunRecorder(GridMeta(shape, 3.0, (0.0, 0.0, -18.0)), field_label="energy")
    first, second = _scene(shape), _scene(shape, force=(0.0, 5.0, 0.0))
    rec.set_scene(first)
    rec.record(np.zeros(shape), {"iteration": 0}, field=np.full(shape, 2.0))
    rec.record(np.zeros(shape), {"iteration": 1})  # no field for this step
    rec.mark(CONDITIONS, "turned", scene=second)
    rec.record(np.ones(shape), {"iteration": 2}, field=np.full(shape, 3.0))
    back = load(rec.save(tmp_path / "s.npz"))
    assert [at for at, _ in back.scenes] == [0, 2]
    assert back.scene_at(0).loads == first.loads and back.scene_at(1).loads == first.loads
    assert back.scene_at(2).loads == second.loads
    np.testing.assert_array_equal(back.scene_at(2).solid, second.solid)
    np.testing.assert_array_equal(back.scene_at(2).void, second.void)
    assert back.events[0].data == {}  # the scene is stored once, not in the event data
    assert back.meta["field_label"] == "energy"
    np.testing.assert_allclose(back.field(0), 2.0)
    assert back.field(1) is None
    np.testing.assert_allclose(back.field(2), 3.0)


def test_scene_only_with_a_conditions_mark():
    rec = RunRecorder(GridMeta((4, 4, 4)))
    with pytest.raises(ValueError, match="conditions"):
        rec.mark(EVALUATOR, "fem", scene=_scene((4, 4, 4)))


def test_version_2_recordings_still_load(tmp_path):
    """A file written before scenes existed (format 2) loads, with no overlays and no fields."""
    import json

    dens = np.zeros((2, 3, 3, 3), dtype=np.float16)
    meta = {
        "format": "trabec.viz.recording/2",
        "synthetic": True,
        "grid": GridMeta((3, 3, 3)).to_json(),
        "rows": [{"iteration": 0}, {"iteration": 1}],
        "events": [{"at": 1, "kind": CONDITIONS, "label": "x", "data": {}}],
        "initial_evaluator": "unknown",
        "meta": {},
    }
    path = tmp_path / "v2.npz"
    np.savez_compressed(path, densities=dens, meta=np.array(json.dumps(meta)))
    back = load(path)
    assert back.steps == 2 and back.scenes == [] and back.scene_at(1) is None
    assert back.field(0) is None


def test_fields_keep_values_below_float16_range(tmp_path):
    """A strain-energy density of PETG at small strain (~1e-6 N/mm^2) must survive storage."""
    shape = (4, 3, 2)
    rec = RunRecorder(GridMeta(shape))
    small = np.geomspace(1e-9, 1e-3, int(np.prod(shape))).reshape(shape)
    rec.record(np.zeros(shape), {}, field=small)
    back = load(rec.save(tmp_path / "f.npz"))
    assert back.fields.dtype == np.float32
    np.testing.assert_allclose(back.field(0), small, rtol=1e-6)


class _CountingSession(_Session):
    """Counts how often the density is read (each read re-runs the filter in a real session)."""

    def __init__(self, rho):
        self._rho, self.reads = rho, 0
        self.domain = _Domain()

    @property
    def rho(self):
        self.reads += 1
        return self._rho

    @rho.setter
    def rho(self, value):
        self._rho = value


def _states(n):
    return [np.full((2, 2, 2), 0.1 * (v + 1), dtype=np.float32) for v in range(n + 1)]


def _drive(rec, states, sess=None, first=0):
    """Steps first..len(states)-2 of a fake run: each step's row says which density it read."""
    sess = sess or _Session(torch.from_numpy(states[first]))
    rec.start(sess)
    for k in range(first, len(states) - 1):
        sess.rho = torch.from_numpy(states[k + 1])
        rec(sess, {"iteration": k, "evaluated_on": float(states[k][0, 0, 0])})
    return sess


def test_every_keeps_each_kept_row_with_its_own_density():
    states = _states(5)
    sess = _CountingSession(torch.from_numpy(states[0]))
    rec = RunRecorder(every=2)
    _drive(rec, states, sess)
    out = rec.recording()
    assert [r.get("iteration") for r in out.rows] == [0, 2, 4, 5]
    assert out.rows[-1] == {"after_last_step": True, "iteration": 5}
    for i, r in enumerate(out.rows[:-1]):
        assert out.density(i)[0, 0, 0] == pytest.approx(r["evaluated_on"], abs=1e-3)
    assert out.density(3)[0, 0, 0] == pytest.approx(states[5][0, 0, 0], abs=1e-3)
    # start + the densities kept steps 2 and 4 read + flush's read: not one per step
    assert sess.reads == 4
    with pytest.raises(ValueError, match="every"):
        RunRecorder(every=0)


def test_snapshot_does_not_end_the_pairing():
    states = _states(4)
    whole = RunRecorder()
    _drive(whole, states)
    rec = RunRecorder()
    sess = _Session(torch.from_numpy(states[0]))
    rec.start(sess)
    for k in range(4):
        sess.rho = torch.from_numpy(states[k + 1])
        rec(sess, {"iteration": k, "evaluated_on": float(states[k][0, 0, 0])})
        snap = rec.snapshot()  # a checkpoint after each step
        assert snap.steps == k + 2 and snap.rows[-1] == {
            "after_last_step": True,
            "iteration": k + 1,
        }
    a, b = rec.recording(), whole.recording()
    assert a.rows == b.rows
    np.testing.assert_array_equal(a.densities, b.densities)


@pytest.mark.parametrize("every", [1, 2])
def test_continuing_a_saved_recording_equals_one_whole_run(tmp_path, every):
    """A run cut after step 2, saved (with its after-last density, an end event and a verified
    design) and continued at step 3, records what one uninterrupted run records."""
    states = _states(6)
    whole = RunRecorder(every=every, evaluator="fem", meta={"title": "t"})
    _drive(whole, states)
    first = RunRecorder(every=every, evaluator="fem", meta={"title": "t"})
    first.set_scene(_scene((2, 2, 2)))
    whole.set_scene(_scene((2, 2, 2)))
    _drive(first, states[:4])
    first.mark("status", "stopped by the wall-time bound")
    first.mark(VERIFIED, rho=states[3] > 0.2, evidence=FEM, step=len(first.frames) - 1)
    saved = load(first.save(tmp_path / "first.npz"))
    rec = RunRecorder.continuing(saved, 3, every=every)
    assert [e.kind for e in rec.events] == []  # the end-of-call events are not the run's
    assert len(rec.scenes) == 1 and rec.initial_evaluator == "fem"
    _drive(rec, states, first=3)
    a, b = rec.recording(), whole.recording()
    assert a.rows == b.rows and a.meta == b.meta and not a.synthetic
    np.testing.assert_array_equal(a.densities, b.densities)
