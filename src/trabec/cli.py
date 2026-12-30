"""Command line for P0: one design, the Q4 uncertainty check and the speedup ceiling.

    trabec p0 run <problem.yaml> --out <dir> [--h 3] [--init reference|<x.pt>] [--max-iter n]
    trabec p0 q4 <problem.yaml> --out <dir> [--sigmas 15 30 45] [--repeats 3] [--controls]
    trabec p0 profile <problem.yaml> --out <dir> [--max-iter n]
    trabec p05 record <training.yaml> --out <dir> [--prereg <prereg.yaml>] [--every 2] [--jobs n]
    trabec p05 learn <record dir> --out <dir> [--arch patch_cnn|fno_lite] [--n-traj 12 25 50]

p05 record runs tuned FEM optimisations on the training variants (refused if one is a held-out
prereg variant, or if the lists are not committed unless `--allow-uncommitted`, a smoke run
flagged in the manifest) and writes `trabec.surrogate.data` trajectories; p05 learn trains
`trabec.surrogate.tiny` ensembles per trajectory count and seed and writes learn.json (validation
1 - cos, disagreement-error Spearman, the learning-curve fit and, with `--cos-required`, the
trajectories and data CPU seconds needed).
    trabec scene confirm <scene.yaml> --by <name> [--yes] [--out <dir>]
    trabec draft "<description>" [--photo <image>] --out <scene.yaml>
    trabec edit <scene.yaml> "<instruction>" --out <new.yaml> [--run <run dir>] [--photo <image>]
    trabec from-photo <image> --known-mm <L> --thickness-mm <T> [--description "..."] --out <dir>
    trabec export <run dir> [--format stl|3mf] [--out <file>] [--min-wall-mm 0.8] [--smooth 100]
    trabec mesh-error <run dir> [--max-seconds 3600] [--max-gb <n>] [--out <file>]
    trabec modes <run dir> [--density <g/cm3>] [--mass <region>=<g> ...]
    trabec devices
    trabec studio [--port 8780] [--no-browser]

draft lets an agent pick the physics and write the scene (`trabec.agent.draft`), checked by the
loader; a person confirms it before it runs. The agent is the Claude API when `ANTHROPIC_API_KEY` is
set (extra `agent`: `uv sync --extra agent`), else the headless Claude Code;
`TRABEC_AGENT_RUNNER=api|claude-code` picks one, `TRABEC_AGENT_MODEL` its model.
edit lets the same agent change an existing scene (`trabec.agent.edit`): its shape, its boundary
conditions or its physics; `--run` shows it a finished run's numbers. It writes a new file, never
confirmed, and prints the field-by-field difference and the warnings the engine computed itself.
<out stem>.edit.png shows the conditions before (left) and after (right).
from-photo measures an existing flat part in a top-down photo (`trabec.photo`): it writes the
outline found (outline.png), the part extruded to its thickness (reference.stl) and scene.yaml,
whose loads and supports come from the same agent. Once a person has confirmed the scene, `p0 run
<dir>/scene.yaml --init reference` upgrades the part at its own mass and reports the gain.

export writes a finished run's 0/1 design as a smooth surface for 3D printing (default
<run dir>/design_smooth.<format>) with `<file>.print.json` (`trabec.report.printable`): only if the
surface is closed, manifold, one body, within 2 % of the design's volume, in mm and no member lost
over 30 % of its cross-section, else nothing is written, this run's own earlier export at that path
is removed and the exit code is 3. A file this command did not write is never replaced or removed.
Prescribed solid cells and holes in the void cells stay in place.
Thin walls only warn. The output says whether the run is a checked result;
the smooth shape itself was not solved by FEM.

mesh-error solves a finished run's 0/1 design again with every cell split 2 x 2 x 2 and 4 x 4 x 4
(`trabec.topopt.mesh_error`; no optimisation, loads and supports keep their extent) and writes
<run dir>/mesh_error.json: per load case the mean and std on each mesh, the increments, their ratio
and, only if they shrink enough, an estimate of the error. Never part of a run.

Every p0 command takes `--h`, `--device`, `--dtype` (default float64 on the CPU, float32 on CUDA),
`--precond {mg,jacobi}`, `--threads`, `--max-iter` (default: `OptConfig`'s) and `--cut`, and
records them with the record `trabec.runtime.configure(threads=...)` returns. Any problem file
works: the problem is built by the registry (`load_problem` from `trabec.examples`). Progress goes
to stderr; the last stdout line is one JSON summary (what `cloud/modal_p0.py` keeps from a case).

run writes x.pt, rho.pt (design variables and physical density), history.json (settings, options,
runtime and one row per step), design.stl and design.png (the 0/1 design: the `round(vf * n)`
densest design cells plus the solid cells: the plain cut, the default; `--cut connect` (opt-in)
joins it into one body with `trabec.topopt.cut.connect_cut` where it falls apart, at the same
design-cell count and within its caps, else refused with "by": "cut"; every added and dropped cell
is recorded under "cut" in check.json, and every output of such a run is supplementary:
"supplementary": true and "repaired_designs" (0 or 1) at the top level of final.json,
comparison.json and the summary, and the status line says "보조 결과(연결 보정)"), scene.json (the
conditions drawn next to the design: `SceneSpec.to_json()` of `scene_from_problem(problem)`, the
schema tag `trabec-scene-view/1` and the units, in the STL's coordinates; written last and never
fatal: on any error it is skipped with a warning and the summary's `scene` says "unavailable:
<reason>"), check.json (printability, `ok`), final.json (`evaluate_binary` of the 0/1 design, with
its von Mises stress under "stress": `trabec.topopt.stress`, a report, no strength check; for a
refused design too, `converged` and the `status` that runtime.json has) and runtime.json (runtime
record, options, wall seconds per phase, the status and, for a resumed run, this call's steps and
seconds per step next to the run's totals over every call). The figures are drawn after the
evaluation and carry the run's status (`_run_status`): steps, converged or not, any
refusal, and "not a result" for a design that did not converge or was refused. `evaluate_binary`
solves the material alone (void removed) and refuses (by exception type, `DesignRefused`) a design
it cannot evaluate (loads and supports not connected, solid cells floating): the structured reason
({"refused", "by", "reason", "design"}) goes to final.json and check.json and the exit code is 3;
any other error propagates. `--init reference` starts from the problem's reference design
(`reference_x_init`) and optimises at the reference's achieved volume fraction (equal mass); a
problem without one exits with code 2. It also writes reference.json (`evaluate_binary` of the
reference at the run's scales), comparison.json (`compare_to_reference`, plus both sides' material
volume, with `--density-g-cm3` mass, and the optimised side's optimisation-time vs void-removed J; a
delivered-mass mismatch above 1 % is written as a refusal without any gain and exits 3),
reference.stl, reference.png and comparison.png (side by side). Every figure of a problem with
credits carries them. `--checkpoint-every n` rewrites x.pt and history.json every n steps;
`--max-seconds` ends the optimisation after the first step past it.
`--live` also writes live/ while it optimises (`trabec.viz.live`: the latest physical density as
uint8, at most 4 frames/s and always the last step, every step's scalars in live/steps.jsonl and the
conditions in live/scene.json), which the dashboard shows as an unfinished shape, never a result.
`--record [PATH]` keeps every step's physical density (float16, `--record-uint8` for uint8;
`--record-every n` keeps every n-th step; no per-cell field, the session does not expose its
energies) with its history row, the conditions
(`scene_from_problem`) and events (beta changes; at the end either the FEM evaluation of the 0/1
design as a "verified" mark, only for a converged run whose design was evaluated and is not
supplementary, or a status mark saying why it is not verified) in one `trabec.viz.record`
recording (default <out>/recording.npz, saved at each checkpoint, after the optimisation and at
the end), marked as a real run (never synthetic) with the run's out dir and code version, for
`tools/run_video.py`. Recording only reads `session.rho`, so the design is the same bit for bit
with or without it. With `--resume` it goes on from the earlier call's recording (beside the
session file, else at PATH): refused when there is none, when it belongs to another run (a run
id, made by a fresh call and kept in session.pt and the recording; a session or recording without
one is an unknown run), was made under other conditions, `--record-every` or `--record-uint8`, or
does not end at the saved step, so a recording always covers its own run from step 0.
A fresh (non-resumed) call, once its arguments are accepted, first removes from <out> what an
earlier run left there, by name (`_remove_earlier_run`): the files above, the recording (also the
`--record` PATH when inside <out>), mesh_error.json and the files `export` wrote. Every other file
stays, and so does a file the call itself reads.
session.pt (`OptSession.state()`, the per-case scales, the optimisation seconds so far and the run's
conditions; tensors and plain values, loaded with `weights_only=True`) is written with each
checkpoint and after the optimisation; `--resume [SESSION]` continues it (<out>/session.pt, or a
given file or folder, e.g. an earlier call's returned outputs) with the same arguments, refused when
the conditions (code included) differ, so a run cut off by a call's time limit goes on in the next.
Only `--max-iter` may change on resume (a bound only, to no fewer steps than were saved); the
options record every change as max_iter_changes ({at_iteration, from, to}).

A scene not written by a human (`provenance.author: agent` or `editor`) is refused by every p0
command (exit 2, naming the command below) until a person has confirmed its conditions.
`scene confirm` prints them in plain text and writes scene.json for the viewer (`--out`, default
build/scene-confirm/<stem>); only with `--yes`, at an interactive terminal (stdin and stdout; no
flag bypasses this) and after the person types the digest's first 8 hex digits, does it write
`confirmation: {by, at, digest, via: terminal}` into the file (`trabec.problem.scene_confirm`).
Editing the conditions afterwards voids it.

q4 (the spec's Q4, rule fixed before any result): for each sigma, `--repeats` deterministic
designs (direction sigma 0) and robust designs (direction sigma = sigma), run r starting from the
uniform design plus N(0, `--noise`) noise drawn from seed r. Each design is cut to 0/1 (`--cut`, as
for run, plain by default; the record under runs[*].cut and designs/<key>.json; with `--cut
connect` q4.json and the summary carry "supplementary": true, "repaired_designs" (how many
designs the cut joined) and "status") and solved
once by FEM (`evaluate_binary` under the cases at the largest sigma, so every direction case's
basis loads are solved; it also returns their Gram matrix); a 0/1 design's compliance under any
load of those basis loads is then exact. Per sigma:

* iou: mean over runs of the design-cell IoU of deterministic run r and robust run r;
* J: `sum_c w_c (mean_c + k std_c)` with the mean and std of every direction-uncertain case taken
  over `--samples` held-out directions theta ~ N(theta0, sigma) (no optimisation used them; the
  same angles for every design) and the other cases' exact moments;
* gain = 1 - mean_r J_robust / mean_r J_deterministic;
* scatter = max(stdev_r J_deterministic, stdev_r J_robust) / mean_r J_deterministic, the run-to-run
  spread on the same scale as the gain;
* pass = iou < 0.9 and gain > 2 * scatter. Q4 passes if any sigma passes.

Each sigma is judged in its own error scope: if `evaluate_binary` refuses one of its designs,
that sigma gets "invalid" (the reason) and pass false (an unevaluable design cannot pass), the
other sigmas still run, q4.json is still written and the exit code is 3.

`--controls` adds supplementary designs and evaluations under "controls" (they never replace the
verdict): a k = 0 design, a deterministic three-direction design {theta0 - sigma, theta0,
theta0 + sigma} at a third of the case weight each, every design evaluated also on distributions
neither objective integrates (uniform over +-2 sigma, the worst direction over +-2 sigma, normal
shifted by +sigma), and the scatter from independent random starts (design variables
U(0, 2 vf) clipped to 1, seeds 1000 + r) instead of noise around the uniform design, shown next
to the noise-start scatter with the verdict recomputed from it (labelled supplementary). The
controls run only after every main sigma is judged and q4.json is written, and q4.json is
rewritten after each sigma's controls. Each control has its own error scope: a refused control
design is recorded there as "invalid" and changes nothing; any other exception in a control is
recorded as "error" (type, message, traceback) and makes the exit code 4, the verdict standing.
Exit code 3 takes precedence over 4: when a main sigma is invalid and a control also raised, the
exit code is 3 and the control errors show only in q4.json (`control_errors`). An exception
outside every control's scope is written to q4.json as `error` (complete false) and propagates.
q4 can report `q4_pass: true` with exit code 3 when one sigma passes and another is invalid.
`unconverged_runs` counts the optimisations that stopped before a convergence rule was met, and a
warning says so; the pass rule does not look at it.

q4 saves every design as designs/<key>.pt with designs/<key>.json (run record, conditions),
and, last, scene.json of the problem as run does (the designs share its domain and anchors).
`--jobs n` optimises all of them first in n one-thread processes, then judges as above;
`--design-cache DIR...` loads designs from earlier q4 outputs made under the same conditions
(problem file, resolved problem, config, code; otherwise not reused, with a line saying why), so
a call cut off by a timeout can be continued. Every run records its last optimisation-time J
(Emin void) next to the void-removed J of its 0/1 design under the same cases and scales.

profile runs the optimisation and writes profile.json: mean seconds per step of each stage the
history records, `solve_share = solve / total` (total = sum of the stages),
`ceiling(r) = 1 / (1 - solve_share * (1 - r))` for r = 0, 0.2 and 0.25 (r = share of steps that
still need FEM), the stop rule (ceiling(0.2) < 2), per-step solver counters and the stage
convention. The stdout summary of every command carries the runtime record and the options.
"""

from __future__ import annotations

import argparse
import contextlib
import functools
import importlib.util
import json
import math
import os
import platform
import statistics
import sys
import time
import traceback
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path

from trabec import runtime

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_REFUSED = 3  # evaluate_binary refused a design the verdict needs
EXIT_CONTROL_ERROR = 4  # a q4 control raised (not a refusal); the verdict in q4.json stands
CEILING_RATIOS = (("0", 0.0), ("0.2", 0.2), ("0.25", 0.25))
STOP_RATIO = "0.2"  # the ceiling the stop rule reads
STOP_BELOW = 2.0
COUNTER_WORDS = ("iters", "evals", "work")  # info keys reported as per-step solver counters
PROFILE_CONVENTION = (
    "stages as the optimiser books them: solve includes the evaluator's unattributed time and any "
    "J0 evaluation of the uniform design (only with a start design), sensitivity is separate; "
    "solve_share = solve / (sum of the stages)"
)
IOU_LIMIT = 0.9
GAIN_OVER_SCATTER = 2.0
HELD_OUT_SEED = 20261220
INDEPENDENT_SEED = 1000
WORST_POINTS = 401  # angles on the band for the worst case
STUDIO_PORT = 8780


class UsageError(Exception):
    """A request the problem cannot serve (exit code 2)."""


# pure parts (tested without FEM)


def _ceiling(share: float, r: float) -> float | None:
    """1 / (1 - share (1 - r)); None when unbounded (share 1, r 0)."""
    den = 1.0 - share * (1.0 - r)
    return 1.0 / den if den > 0.0 else None


def profile_from_history(rows: list[dict]) -> dict:
    """Mean stage seconds per step, the solve share and the speedup ceilings of history rows.

    Stages are the keys of the rows' "seconds" (the optimiser's solve, sensitivity, density,
    update); total = their sum. Numeric "info" entries whose name contains iters, evals or work
    are averaged as per-step counters.
    """
    if not rows:
        raise ValueError("profile_from_history: no history rows")
    n = len(rows)
    stages: dict[str, float] = {}
    for row in rows:
        for k, v in row["seconds"].items():
            stages[k] = stages.get(k, 0.0) + float(v)
    per_step = {k: v / n for k, v in stages.items()}
    total = sum(per_step.values())
    if not total > 0.0:
        raise ValueError(f"profile_from_history: stage seconds sum to {total}")
    share = per_step.get("solve", 0.0) / total
    sums: dict[str, list[float]] = {}
    for row in rows:
        for k, v in row.get("info", {}).items():
            numeric = isinstance(v, int | float) and not isinstance(v, bool)
            if numeric and any(w in k for w in COUNTER_WORDS):
                sums.setdefault(k, []).append(float(v))
    return {
        "steps": n,
        "seconds_per_step": per_step,
        "seconds_per_step_total": total,
        "stage_share": {k: v / total for k, v in per_step.items()},
        "solve_share": share,
        "ceiling": {label: _ceiling(share, r) for label, r in CEILING_RATIOS},
        "counters_per_step": {k: sum(v) / len(v) for k, v in sums.items()},
        "convention": PROFILE_CONVENTION,
    }


def q4_verdict(iou: float, gain: float, scatter: float | None) -> bool:
    """The spec's Q4 rule for one sigma: the designs differ (IoU < 0.9) and the robust design is
    better by more than twice the run-to-run scatter."""
    if scatter is None:
        return False
    return bool(iou < IOU_LIMIT and gain > GAIN_OVER_SCATTER * scatter)


def iou(a, b, design) -> float:
    """Intersection over union of two 0/1 designs on the design cells (1 if both are empty)."""
    inter = int((a & b & design).sum())
    union = int(((a | b) & design).sum())
    return 1.0 if union == 0 else inter / union


@dataclass(frozen=True)
class Distribution:
    """Directions of every direction-uncertain case, in units of the case's sigma.

    normal: theta0 + sigma z; uniform: theta0 + scale sigma U(-1, 1); shifted: theta0 + scale
    sigma + sigma z; worst: the largest compliance on WORST_POINTS angles over theta0 +- scale
    sigma (no sampling).
    """

    kind: str  # "normal", "uniform", "shifted" or "worst"
    scale: float = 1.0


DISTRIBUTIONS = {
    "normal": Distribution("normal"),
    "uniform_2sigma": Distribution("uniform", 2.0),
    "worst_2sigma": Distribution("worst", 2.0),
    "shifted_sigma": Distribution("shifted", 1.0),
}


def _angles(direction, dist: Distribution, n: int, gen):
    import torch

    t0, s = direction.theta0, direction.sigma
    if dist.kind == "worst":
        return torch.linspace(t0 - dist.scale * s, t0 + dist.scale * s, WORST_POINTS).double()
    if dist.kind == "uniform":
        u = torch.rand(n, generator=gen, dtype=torch.float64)
        return t0 + dist.scale * s * (2.0 * u - 1.0)
    z = torch.randn(n, generator=gen, dtype=torch.float64)
    if dist.kind == "normal":
        return t0 + s * z
    if dist.kind == "shifted":
        return t0 + dist.scale * s + s * z
    raise ValueError(f"unknown distribution {dist.kind!r}")


def objective_under(
    G, cases, k: float, dist: Distribution, n: int, seed: int, scales=None
) -> float:
    """sum_c w_c (mean_c + k std_c) / scale_c of a design with Gram matrix G, with every
    direction-uncertain case's compliance taken over the angles of `dist` (n samples from `seed`,
    the same angles for every G) and the other cases' exact moments. With dist "worst" a direction
    case contributes its largest compliance on the band instead of mean + k std. `scales` (one
    per case, as `robust_objective` takes them) default to 1."""
    import torch

    from trabec.topopt.robust import case_moments

    if not any(c.direction is not None for c in cases):
        raise ValueError("objective_under: the cases have no direction-uncertain case")
    gen = torch.Generator().manual_seed(seed)
    G = G.to(torch.float64)
    scales = [1.0] * len(cases) if scales is None else [float(v) for v in scales]
    if len(scales) != len(cases) or not all(v > 0 and math.isfinite(v) for v in scales):
        raise ValueError(f"objective_under: need one positive scale per case, got {scales}")
    J = 0.0
    for case, scale in zip(cases, scales, strict=True):
        d = case.direction
        if d is None:
            mean, var = case_moments(G, case)
            J += case.weight * (float(mean) + k * float(var.clamp(min=0.0).sqrt())) / scale
            continue
        if not (G[d.ix, d.ix] > 0 and G[d.iy, d.iy] > 0):
            raise ValueError(
                f"objective_under: case {case.name!r} needs basis loads {d.ix} and {d.iy}, but "
                "the Gram matrix has no solution for them (evaluate with cases that use them)"
            )
        t = _angles(d, dist, n, gen)
        c, s = torch.cos(t), torch.sin(t)
        g12 = 0.5 * (G[d.ix, d.iy] + G[d.iy, d.ix])
        comp = d.magnitude**2 * (G[d.ix, d.ix] * c * c + 2 * g12 * c * s + G[d.iy, d.iy] * s * s)
        if dist.kind == "worst":
            J += case.weight * float(comp.max()) / scale
        else:
            J += case.weight * (float(comp.mean()) + k * float(comp.std(correction=0))) / scale
    return J


def three_direction_cases(cases):
    """Each direction-uncertain case replaced by three deterministic cases at theta0 - sigma,
    theta0 and theta0 + sigma with a third of its weight each; other cases unchanged."""
    import torch

    from trabec.problem.spec import Case

    out = []
    for case in cases:
        d = case.direction
        if d is None:
            out.append(case)
            continue
        R = case.mean.shape[0]
        for label, t in (("-1s", d.theta0 - d.sigma), ("0", d.theta0), ("+1s", d.theta0 + d.sigma)):
            mean = torch.zeros(R, dtype=torch.float64)
            mean[d.ix], mean[d.iy] = d.magnitude * math.cos(t), d.magnitude * math.sin(t)
            cov = torch.zeros(R, R, dtype=torch.float64)
            out.append(Case(f"{case.name}@{label}", mean, cov, case.weight / 3.0))
    return out


# command plumbing


def _dtype_name(args) -> str:
    return args.dtype or ("float64" if args.device == "cpu" else "float32")


def _load(args, **overrides):
    """The problem of `args` with `overrides`; UsageError, on one line, for a file that cannot be
    read or that does not describe a problem at this cell size."""
    import yaml

    from trabec.examples import load_problem
    from trabec.problem.scene_confirm import SceneUnconfirmed

    if args.h is not None:
        if not (math.isfinite(args.h) and args.h > 0):
            raise UsageError(f"--h must be positive and finite, got {args.h:g}")
        overrides["h_mm"] = args.h
    try:
        return load_problem(args.problem, **overrides)
    except SceneUnconfirmed:  # `main` prints it: it already says what to do
        raise
    except (OSError, ValueError, yaml.YAMLError) as err:  # a SceneError names the field
        raise UsageError(f"{args.problem}: {' '.join(str(err).split())}") from err


def _check_device(name: str) -> None:
    import torch

    if name.startswith("cuda") and not torch.cuda.is_available():
        raise UsageError(f"--device {name}: torch {torch.__version__} finds no CUDA device here")


def _config(args):
    from trabec.topopt.optimize import OptConfig

    return OptConfig() if args.max_iter is None else OptConfig(max_iter=args.max_iter)


def _tolerances(args) -> tuple:
    """(name, `TolSchedule`) of --tol-schedule; q4 has no such option and runs the default."""
    from trabec.topopt.optimize import TOL_SCHEDULES

    name = getattr(args, "tol_schedule", "default")
    return name, TOL_SCHEDULES[name]


def _options(args, problem, record: dict) -> dict:
    tol_name, tol = _tolerances(args)
    return {
        "problem": str(args.problem),
        "name": problem.name,
        "h_mm": problem.settings.h_mm,
        "device": args.device,
        "dtype": _dtype_name(args),
        "precond": args.precond,
        "threads": record["threads"],
        "threads_requested": args.threads,
        "max_iter": _config(args).max_iter,
        "tol_schedule": {"name": tol_name, **asdict(tol)},
        "cut": args.cut,
    }


def _write(path: Path, data) -> None:
    path.write_text(json.dumps(data, indent=1) + "\n")


SCENE_SCHEMA = "trabec-scene-view/1"
SCENE_UNITS = {"length": "mm", "force": "N"}
PREVIEW_SCHEMA = "trabec.scene-preview/1"  # the last stdout line of `scene preview --json`
LOAD_KIND_NAMES = {
    "force_N": "force",
    "power_W": "power",
    "delta_T_K": "uniform",
    "moment_Nmm": "moment",
}


def _scene_doc(problem) -> dict:
    from trabec.viz.scene import scene_from_problem

    return {"schema": SCENE_SCHEMA, "units": SCENE_UNITS,
            **scene_from_problem(problem).to_json()}  # fmt: skip


def _live_writer(out: Path, problem):
    """The `--live` frame writer of a run (trabec.viz.live), with the conditions overlay written
    first; a scene error only warns (the frames still come)."""
    from trabec.viz.live import LiveWriter

    live = LiveWriter(out, f"{problem.name} h {problem.settings.h_mm:g} mm", _grid(problem))
    try:
        live.scene(_scene_doc(problem))
    except Exception as err:  # noqa: BLE001 - view-only, like scene.json
        _say(f"trabec: live scene.json skipped ({type(err).__name__}: {err})")
    return live


def _write_scene(path: Path, problem) -> str:
    """scene.json next to a design: the problem's loads, supports and regions as
    `SceneSpec.to_json()` (`trabec.viz.scene.scene_from_problem`), tagged with its schema and
    units, so a viewer can draw them on design.stl (same mm coordinates).

    A view-only side file: it never fails the run. Any error (a problem the scene code does not
    handle, a NaN, a full disk) leaves no scene.json (an older one in `path` is removed first, so
    it cannot describe another run), warns on stderr and returns "unavailable: <reason>";
    success returns "written"."""
    try:
        path.unlink(missing_ok=True)
        text = json.dumps(_scene_doc(problem), allow_nan=False) + "\n"
        path.write_text(text)
        return "written"
    except Exception as err:  # noqa: BLE001 - the run's own outputs must survive any scene error
        with contextlib.suppress(OSError):
            path.unlink(missing_ok=True)  # no half-written file
        reason = f"{type(err).__name__}: {err}"
        _say(f"trabec: scene.json skipped ({reason})")
        return f"unavailable: {reason}"


RECORDING = "recording.npz"


def _grid(problem):
    """The `trabec.viz` grid of a problem's design cells."""
    from trabec.viz.grid import GridMeta

    d = problem.domain
    return GridMeta(tuple(int(n) for n in d.design.shape), float(d.h_mm),
                    tuple(float(o) for o in d.origin_mm))  # fmt: skip


def _record_key(conditions: dict) -> str:
    """Digest of a run's conditions without the fields a resumed call may change: the calls of
    one run share it, so a recording only continues its own run."""
    import hashlib

    doc = json.loads(json.dumps(conditions, default=str))
    for name in RESUME_MAY_CHANGE:
        head, key = name.split(".")
        doc.get(head, {}).pop(key, None)
    return hashlib.sha256(json.dumps(doc, sort_keys=True).encode()).hexdigest()


def _recorder(args, problem, out: Path, path: Path, conditions: dict, saved, source, run_id):
    """The `--record` recorder of a run: a new one, or on `--resume` the earlier call's
    recording continued at the saved step (UsageError when there is none that continues it:
    another run id, a recording or session without one, other conditions, another stride or
    storage, or one that does not end at the saved step)."""
    from trabec.viz.record import RunRecorder, load

    key = _record_key(conditions)
    call = {"out": str(out), "code": code_version()}
    if saved is None:
        meta = {
            "provenance": {
                "kind": "real run",
                "command": "trabec p0 run",
                "problem": problem.name,
                "problem_file": str(args.problem),
                "h_mm": problem.settings.h_mm,
                "evaluator": "FEM at every step",
                "device": args.device,
                "dtype": _dtype_name(args),
            },
            "run_id": run_id,
            "conditions_sha256": key,
            "every": args.record_every,
            "calls": [call],
        }
        rec = RunRecorder(_grid(problem), quantize=args.record_uint8, evaluator="fem",
                          synthetic=False, meta=meta, every=args.record_every)  # fmt: skip
        try:
            from trabec.viz.scene import scene_from_problem

            rec.set_scene(scene_from_problem(problem))
        except Exception as err:  # noqa: BLE001 - view-only, like scene.json
            _say(f"trabec: recording without conditions ({type(err).__name__}: {err})")
        return rec
    at = saved["state"]["iteration"]
    candidates = list(dict.fromkeys([source.parent / path.name, path]))
    found = next((c for c in candidates if c.is_file()), None)
    if found is None:
        names = ", ".join(str(c) for c in candidates)
        raise UsageError(f"--record: no earlier recording of this run ({names}); a recording "
                         "covers its run from step 0: start it again with --record, or resume "
                         "without --record")  # fmt: skip
    try:
        earlier = load(found)
    except Exception as err:  # noqa: BLE001 - not a recording this code reads
        raise UsageError(f"--record: {found} is not a recording this code reads ({err})") from err
    meta = earlier.meta
    if earlier.synthetic or meta.get("provenance", {}).get("kind") != "real run":
        raise UsageError(f"--record: {found} is not the recording of a real run")
    if meta.get("run_id") is None or run_id is None:
        raise UsageError(f"--record: {found} or the session has no run id (written before run "
                         "ids): an unknown run is not continued")  # fmt: skip
    if meta["run_id"] != run_id:
        raise UsageError(f"--record: {found} is the recording of another run "
                         f"({meta['run_id'][:8]}, the session's {run_id[:8]})")  # fmt: skip
    if meta.get("conditions_sha256") != key:
        raise UsageError(f"--record: {found} was recorded under other conditions")
    stored_uint8 = str(earlier.densities.dtype) == "uint8"
    if stored_uint8 != args.record_uint8:
        given = "with" if args.record_uint8 else "without"
        raise UsageError(f"--record: {found} stores {earlier.densities.dtype} densities; resume "
                         f"it {'with' if stored_uint8 else 'without'} --record-uint8, not "
                         f"{given}")  # fmt: skip
    if meta.get("every") != args.record_every:
        raise UsageError(f"--record: {found} keeps every {meta.get('every')} steps, "
                         f"not --record-every {args.record_every}")  # fmt: skip
    if meta.get("session_iteration") != at:
        raise UsageError(f"--record: {found} ends at step {meta.get('session_iteration')}, the "
                         f"session at step {at}")  # fmt: skip
    rec = RunRecorder.continuing(earlier, at, every=args.record_every)
    rec.meta["calls"] = [*meta.get("calls", []), {**call, "resumed_at": at, "from": str(found)}]
    for k in ("run", "title", "subtitle"):  # the earlier call's ending is not this run's
        rec.meta.pop(k, None)
    _say(f"trabec: recording goes on from {found} at step {at}")
    return rec


def _record_step(rec, session, row) -> None:
    """The recorder's part of a run's per-step callback; a change of beta is marked."""
    if row is None:
        rec.start(session)
        return
    before = next((r.get("beta") for r in reversed(rec.rows) if "beta" in r), None)
    beta = row.get("beta")
    if before is not None and beta is not None and beta != before:
        rec.mark("projection", f"projection sharpens: beta {before:g} \u2192 {beta:g}")
    rec(session, row)


def _save_recording(rec, path: Path, session, final: bool = False) -> str:
    """Save the recording (a snapshot while the run goes on, the whole one with `final`),
    beside the target first and then renamed over it; never fatal: on any error it warns and
    returns "unavailable: <reason>"."""
    import os

    from trabec.viz.record import save

    partial = path.with_name(path.stem + ".partial.npz")
    try:
        rec.meta["session_iteration"] = int(session.iteration)
        save(rec.recording() if final else rec.snapshot(), partial)
        os.replace(partial, path)
        return "written"
    except Exception as err:  # noqa: BLE001 - the run's own outputs must survive it
        with contextlib.suppress(OSError):
            partial.unlink(missing_ok=True)
        reason = f"{type(err).__name__}: {err}"
        _say(f"trabec: recording not saved ({reason})")
        return f"unavailable: {reason}"


def _end_recording(rec, problem, res, status: str, design, final: dict, code: int) -> bool:
    """The end of a recorded run: the FEM evaluation of the 0/1 design as a "verified" mark when
    the run is a result (converged, nothing refused, not supplementary), else a status mark
    saying why it is not verified; the run's numbers, its status (`_run_status`, and a short form
    that fits a video line) and a title go to the meta. True when marked verified."""
    from trabec.viz.record import VERIFIED

    shown = status.replace(SUPPLEMENTARY, SUPPLEMENTARY_FIGURE)  # the fonts have no Hangul
    result = res.converged and not status.endswith("not a result") and SUPPLEMENTARY not in status
    verified = False
    rec.flush()
    if result and not final.get("refused"):
        try:
            rec.mark(VERIFIED, rho=design.double(), evidence=final, step=len(rec.frames) - 1)
            verified = True
        except ValueError as err:
            _say(f"trabec: recording has no verified mark ({err})")
    n = len(res.history)
    short = f"{n} steps, {'converged' if res.converged else 'not converged'}"
    if SUPPLEMENTARY in status:
        short += f" - {SUPPLEMENTARY_FIGURE}"
    if status.endswith("not a result"):
        short += " - not a result"
    if not verified:
        short += " - not verified"
        why = "not converged" if not res.converged else "not a result"
        if SUPPLEMENTARY in status and res.converged:
            why = "supplementary"
        rec.mark("status", f"{why} - not verified")
    rec.meta["run"] = {
        "steps": n,
        "converged": bool(res.converged),
        "converged_by": res.converged_by,
        "status": shown,
        "short": short,
        "result": bool(result),
        "verified": verified,
        "exit": code,
        "J_final": final.get("overall", {}).get("J"),
    }
    h = problem.settings.h_mm
    rec.meta["title"] = f"{problem.name}  h {h:g} mm  \u00b7  real run (FEM at every step)"
    rec.meta["subtitle"] = short
    return verified


def _say(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def _optimize(
    problem,
    args,
    x_init=None,
    cases=None,
    label: str = "",
    every: int = 1,
    on_step=None,
    max_seconds: float | None = None,
    state: dict | None = None,
    scales=None,
):
    """(OptResult, stopped_by) of the default optimisation: `optimize`'s loop, plus
    `on_step(session, row)` before the first step (row None) and after each, a wall-time bound
    (`max_seconds`: stop after the first step that ends past it) and a continuation (`state`:
    `OptSession.state()` of an earlier call under the same conditions, with `scales`, that call's
    per-case scales, so they are not solved again). stopped_by is "rule", "max_iter" or
    "max_seconds"."""
    import torch

    from trabec.topopt.optimize import FemEvaluator, OptSession

    _, tol = _tolerances(args)
    ev = FemEvaluator(
        problem.domain,
        problem.basis,
        problem.cases if cases is None else cases,
        problem.settings,
        precond=args.precond,
        tol_schedule=tol.steps,
        stop_tol=tol.stop_tol,
        device=args.device,
        dtype=getattr(torch, _dtype_name(args)),
        scales=scales,
    )

    def progress(session, row):
        if every and (row["iteration"] % every == 0 or session.converged):
            _say(
                f"{label}step {row['iteration']}: J {row['J']:.6g} f {row['f']:.6g} "
                f"change {row['change']:.4f} beta {row['beta']:g} {row['seconds_total']:.2f} s"
            )

    session = OptSession(
        problem.domain, problem.settings, ev, _config(args), x_init, penalties=problem.penalties
    )
    if state is not None:
        session.restore(state)
    if on_step is not None:
        on_step(session, None)  # the start (or the restored state), before any step
    t0 = time.perf_counter()
    while session.iteration < session.cfg.max_iter and not session.converged:
        row = session.step()
        progress(session, row)
        if on_step is not None:
            on_step(session, row)
        if max_seconds is not None and time.perf_counter() - t0 > max_seconds:
            if not session.converged:
                return session.result(), "max_seconds"
            break
    res = session.result()
    return res, "rule" if res.converged else "max_iter"


def _result_meta(res) -> dict:
    return {
        "iterations": len(res.history),
        "converged": res.converged,
        "converged_at": res.converged_at,
        "converged_by": res.converged_by,
        "J0": res.J0,
    }


def _initial_design(problem, init: str | None):
    """(x_init or None, label, reference layout or None) for --init."""
    import torch

    from trabec.problem.reference import reference_x_init

    if init is None:
        return None, "uniform", None
    if init == "reference":
        if problem.reference is None:
            raise UsageError(
                f"problem {problem.name!r} has no reference design, so --init reference cannot "
                "be used; start from the uniform design (no --init) or from a saved x.pt"
            )
        design = problem.reference(problem.settings.volume_fraction)
        return reference_x_init(design, problem.domain), "reference", design
    path = Path(init)
    if not path.is_file():
        raise UsageError(f"--init {init}: no such file (expected 'reference' or an x.pt)")
    x = torch.load(path, weights_only=True)
    want = tuple(problem.domain.design.shape)
    if not isinstance(x, torch.Tensor) or tuple(x.shape) != want:
        got = tuple(x.shape) if isinstance(x, torch.Tensor) else type(x).__name__
        raise UsageError(f"--init {init}: expected design variables of shape {want}, got {got}")
    return x.to(torch.float64), str(path), None


class Refused(Exception):
    """`evaluate_binary` refused the 0/1 design (loads and supports not connected, or solid cells
    floating). `record` is the structured reason written to the outputs."""

    def __init__(self, reason: str, what: str = "", by: str = "evaluate_binary"):
        super().__init__(reason)
        self.record = {"refused": True, "by": by, "reason": reason, "design": what}


REMOVAL_KEYS = (
    "volume_fraction_before_removal",
    "floating_components_removed",
    "floating_cells_removed",
)


def _removal(final: dict) -> dict:
    """What `evaluate_binary` removed from the 0/1 design (floating material) before solving."""
    return {key: final[key] for key in REMOVAL_KEYS}


def _evaluate_binary(design, problem, args, cases=None, what: str = "", scales=None) -> dict:
    """`evaluate_binary` of a 0/1 design under `cases` (default the problem's) at per-case
    `scales` (default: evaluate_binary's own, the uniform design's); Refused if it refuses the
    design (`DesignRefused`). Every other error propagates."""
    from trabec.topopt import optimize as opt

    try:
        return opt.evaluate_binary(
            design,
            problem.domain,
            problem.basis,
            problem.cases if cases is None else cases,
            problem.settings,
            scales=scales,
            precond=args.precond,
            device=args.device,
        )
    except opt.DesignRefused as err:
        raise Refused(str(err), what) from err


# the status-line label of every output made with the joined cut (user-facing text is Korean)
SUPPLEMENTARY = "보조 결과(연결 보정)"
SUPPLEMENTARY_FIGURE = "supplementary (0/1 cut joined)"  # the figures' fonts have no Hangul


def _cut(problem, args, rho, vf: float, cases=None):
    """(0/1 design, cut record) of density `rho` at volume fraction `vf`: `binarize`, then with
    `--cut connect` `connect_cut` (requiring the loads `cases` use, default the problem's; the
    per-join cap from the optimiser's filter radius). A refused join keeps the plain cut and the
    record's "refused" says why; `_cut_refusal` turns it into a `Refused`."""
    from trabec.topopt import cut
    from trabec.topopt import optimize as opt

    design = opt.binarize(rho, problem.domain, vf)
    if args.cut == "plain":
        return design, {"cut": "plain"}
    used = opt.used_loads(problem.basis, problem.cases if cases is None else cases)
    cap = cut.join_cap(_config(args).radius_mm, problem.settings.h_mm)
    return cut.connect_cut(design, rho, problem.domain, problem.basis, used, max_join_cells=cap)


def _cut_refusal(record: dict, what: str) -> None:
    """Raise `Refused` (by "cut") if `connect_cut` refused the join."""
    if record.get("refused"):
        raise Refused(record["refused"], what, by="cut")


def _repaired(record: dict | None) -> bool:
    """Whether the cut changed the plain cut (a joined design; a refused join keeps the plain)."""
    return (
        bool(record)
        and record.get("cut") == "connect"
        and not record.get("plain_connected")
        and not record.get("refused")
    )


def _supplementary(args, repaired: int, total: int) -> dict:
    """The top-level label of an output made with `--cut connect` ({} for the plain cut)."""
    if args.cut == "plain":
        return {}
    return {
        "supplementary": True,
        "repaired_designs": repaired,
        "status": f"{SUPPLEMENTARY}: {repaired} of {total} designs joined by connect_cut",
    }


def _cut_brief(record: dict) -> dict:
    """The cut record without its per-cell lists (for summaries and q4 run rows)."""
    return {k: v for k, v in record.items() if k not in ("added", "dropped")}


# commands


def _history(problem, args, options, record, res, stopped_by) -> dict:
    return {
        "command": "run",
        "settings": asdict(problem.settings),
        "options": options,
        "config": asdict(_config(args)),
        "runtime": record,
        "result": {**_result_meta(res), "stopped_by": stopped_by},
        "rows": res.history,
    }


def _material_volume(final: dict, domain) -> float:
    """mm^3 of the delivered part of an `evaluate_binary` result: kept design cells plus every
    solid cell (solid cells are never removed), times h^3."""
    n_design, n_solid = int(domain.design.sum()), int(domain.solid.sum())
    return (final["volume_fraction"] * n_design + n_solid) * domain.h_mm**3


MASS_TOLERANCE = 0.01  # R5: the equal-mass comparison keeps compare_to_reference's 1 % guard


def _comparison(
    final: dict, ref_final: dict, problem, density_g_cm3: float | None, opt_vs_void: dict
) -> dict:
    """`compare_to_reference` of the two evaluations plus both sides' material volume (and mass
    when a density is given) and the optimised side's optimisation-time vs void-removed J
    (`opt_vs_void`). A delivered-mass mismatch above 1 % (floating material removed after the
    cut) is a refusal: {"refused": True, "by": "equal_mass", ...} with no gain at all."""
    from trabec.problem.reference import compare_to_reference

    vol = {
        "optimised": _material_volume(final, problem.domain),
        "reference": _material_volume(ref_final, problem.domain),
    }
    vo, vr = float(final["volume_fraction"]), float(ref_final["volume_fraction"])
    mismatch = abs(vo - vr) / vr
    if mismatch > MASS_TOLERANCE:
        return {
            "refused": True,
            "by": "equal_mass",
            "reason": f"delivered mass differs by {mismatch:.2%} > {MASS_TOLERANCE:.0%} "
            "(e.g. floating material removed after the cut); no gain is reported",
            "mass_mismatch": mismatch,
            "volume_fraction": {"optimised": vo, "reference": vr},
            "material_volume_mm3": vol,
            "credits": list(problem.credits),
        }
    cmp = compare_to_reference(final, ref_final)
    cmp["material_volume_mm3"] = vol
    if density_g_cm3 is not None:
        cmp["density_g_cm3"] = density_g_cm3
        cmp["mass_g"] = {side: v * density_g_cm3 * 1e-3 for side, v in vol.items()}
    cmp["optimised_J_opt_vs_void_removed"] = opt_vs_void
    cmp["credits"] = list(problem.credits)
    return cmp


SESSION_FILE = "session.pt"
# what `p0 run` and, by default, `mesh-error` write in a run folder, besides the recording and live/
RUN_FILES = (
    "x.pt", "rho.pt", SESSION_FILE, "history.json", "design.stl", "design.png", "scene.json",
    "check.json", "final.json", "runtime.json", "reference.json", "reference.stl",
    "reference.png", "comparison.json", "comparison.png", "mesh_error.json",
)  # fmt: skip
# condition fields a resumed call may change: max_iter only bounds the loop (no step, schedule,
# rule or move limit depends on it), so continuing under another bound is still the same run
RESUME_MAY_CHANGE = ("config.max_iter", "options.max_iter")


def _resume_state(path: Path, conditions: dict) -> dict:
    """What an earlier run under the same `conditions` (problem, settings, config, solver options,
    code, torch and the start) saved in `path`: {"state": `OptSession.state()`, "scales": its
    per-case scales, "optimize_seconds": optimisation wall seconds of all its calls, and
    "max_iter_changes" when a call changed max_iter}. UsageError when there is none or the
    conditions differ, so a run is only ever continued as itself; only max_iter
    (`RESUME_MAY_CHANGE`) may differ, to no fewer steps than were saved.
    Loaded with `weights_only=True` (tensors and plain values only), never unpickled."""
    import torch

    if not path.is_file():
        raise UsageError(f"--resume: no {path} to continue from")
    try:
        saved = torch.load(path, weights_only=True)
    except Exception as err:  # noqa: BLE001 - an older or foreign file: refuse, do not unpickle
        raise UsageError(f"--resume: {path} is not a session file this code reads ({err})") from err
    diff = _differences(saved["conditions"], conditions)
    if not set(diff) <= set(RESUME_MAY_CHANGE):
        raise UsageError(f"--resume: {path} was made under other conditions ({', '.join(diff)})")
    at, bound = saved["state"]["iteration"], conditions["config"]["max_iter"]
    if bound < at:
        raise UsageError(f"--resume: --max-iter {bound} is below {path} (saved at step {at})")
    return saved


def _short_reason(reason: str) -> str:
    """The last clause of a refusal reason ("evaluate_binary: design is not connected: loads and
    supports lie in 6 different components" -> "loads and supports lie in 6 different
    components")."""
    return reason.rsplit(": ", 1)[-1]


def _run_status(
    res,
    stopped_by: str,
    final: dict,
    comparison: dict | None = None,
    reference: dict | None = None,
    cut: dict | None = None,
) -> str:
    """What a run's figures say about the design they show: steps, converged or not (and what
    stopped it), and any refusal. A design that did not converge, or whose 0/1 cut, reference
    evaluation or equal-mass comparison was refused, is marked "not a result", so no figure
    presents it as one."""
    n = len(res.history)
    if res.converged:
        text = f"{n} steps, converged ({res.converged_by} rule)"
    else:
        text = f"{n} steps, not converged (stopped by {stopped_by})"
    caveats = []
    if final.get("refused"):
        caveats.append(f"0/1 cut refused ({_short_reason(final['reason'])})")
    if reference is not None and reference.get("refused"):
        caveats.append(f"reference refused ({_short_reason(reference['reason'])}), no comparison")
    if comparison is not None and comparison.get("refused"):
        caveats.append(f"equal-mass comparison refused ({_short_reason(comparison['reason'])})")
    if caveats:
        text += "; " + "; ".join(caveats)
    if caveats or not res.converged:
        text += " - not a result"
    if cut is not None and cut.get("cut") == "connect":  # any output of the joined cut
        if _repaired(cut):
            how = (
                f"0/1 cut joined (+{cut['added_cells']}/-{cut['dropped_cells']} cells, connect_cut)"
            )
        elif cut.get("refused"):
            how = "0/1 cut join refused"
        else:
            how = "0/1 cut needed no join"
        text += f" - {SUPPLEMENTARY}: {how}"
    return text


def _render_run(problem, vf: float, mesh, ref_mesh, status: str, out: Path, footer: str) -> None:
    """design.png and, from a reference, reference.png and comparison.png. The design's figures
    carry `status` (`_run_status`), so an unconverged or refused design is labelled as such."""
    import textwrap

    from trabec.report.export import render, render_side_by_side

    head = f"{problem.name}  h = {problem.settings.h_mm:g} mm"
    status = status.replace(SUPPLEMENTARY, SUPPLEMENTARY_FIGURE)
    line = textwrap.fill(status, 100)  # both figures are two panels wide
    render(mesh, out / "design.png", title=f"{head}  vf = {vf:.4g} (0/1)\n{line}", footer=footer)
    if ref_mesh is None:
        return
    render(ref_mesh, out / "reference.png", title=f"{head} reference  vf = {vf:.4g}", footer=footer)
    shown = "not a result" if status.endswith("not a result") else "optimised from it"
    render_side_by_side(
        ref_mesh,
        mesh,
        out / "comparison.png",
        labels=("reference", f"run from it ({shown})"),
        title=f"{head}  equal volume fraction {vf:.4g} (0/1)\n{line}",
        footer=footer,
    )


def _run_inputs(args) -> set[Path]:
    """The files this run reads, resolved: the problem file, a scene's mesh and `--init`."""
    from trabec.agent.draft import geometry_source
    from trabec.problem.scene import is_scene, read_yaml

    problem = Path(args.problem)
    files = [problem]
    raw = read_yaml(problem)
    source = geometry_source(raw) if is_scene(raw) else {}
    if source.get("kind") == "mesh":
        files.append(problem.parent / source["path"])
    if args.init not in (None, "reference"):
        files.append(Path(args.init))
    return {f.resolve() for f in files}


def _remove_earlier_run(args, out: Path, record_path: Path | None) -> None:
    """Remove what an earlier `p0 run` in `out`, and a `mesh-error` or `export` of it, left there,
    so a fresh run never mixes with them: `RUN_FILES`, the live frames, a recording at this run's
    `--record` path inside `out`, and the files `export` knows as its own. Every other file stays,
    and so does one this run reads (`_run_inputs`)."""
    from trabec.report.printable import exports_of
    from trabec.viz.live import remove_live

    olds = [out / name for name in RUN_FILES] + exports_of(out)
    recordings = [out / RECORDING]
    if record_path is not None and record_path.resolve().is_relative_to(out.resolve()):
        recordings.append(record_path)
    for path in recordings:
        olds += [path, path.with_name(path.stem + ".partial.npz")]
    inputs = _run_inputs(args)
    for old in olds:
        if (old.is_file() or old.is_symlink()) and old.resolve() not in inputs:
            old.unlink()
    remove_live(out)


def cmd_run(args, record: dict) -> int:
    import torch

    from trabec.problem.reference import design_volume_fraction
    from trabec.report.export import check_printable, to_mesh
    from trabec.topopt.stress import headline

    if args.checkpoint_every < 0:
        raise UsageError(f"--checkpoint-every must be >= 0, got {args.checkpoint_every}")
    if args.max_seconds is not None and not args.max_seconds > 0:
        raise UsageError(f"--max-seconds must be positive, got {args.max_seconds}")
    t0 = time.perf_counter()
    problem = _load(args)
    x_init, init_label, reference = _initial_design(problem, args.init)
    vf_file = problem.settings.volume_fraction
    if reference is not None:
        # equal mass: the reference's layer count sets its achieved fraction, so the run
        # optimises (and cuts to 0/1) at that fraction, not the problem file's
        problem = _load(args, volume_fraction=design_volume_fraction(reference, problem.domain))
    out = Path(args.out)
    vf = problem.settings.volume_fraction
    options = {
        **_options(args, problem, record),
        "init": init_label,
        "volume_fraction": vf,
        "volume_fraction_file": vf_file,
        "checkpoint_every": args.checkpoint_every,
        "max_seconds": args.max_seconds,
        "live": args.live,
        "record": None,
    }
    if args.record_every < 1:
        raise UsageError(f"--record-every must be >= 1, got {args.record_every}")
    record_path = None
    if args.record is not None:
        record_path = Path(args.record) if args.record else out / RECORDING
        if record_path.suffix != ".npz":
            raise UsageError(f"--record: {record_path} must end in .npz")
        options["record"] = {"path": str(record_path), "every": args.record_every,
                             "uint8": args.record_uint8}  # fmt: skip
    footer = "  ".join(problem.credits)  # every figure of a problem with credits carries them

    conditions = {**_conditions(args, problem), "init": init_label}
    saved = None
    if args.resume is not None:
        source = Path(args.resume) if args.resume else out
        if source.is_dir():
            source = source / SESSION_FILE
        saved = _resume_state(source, conditions)
        options["resumed_from"] = str(source)
        options["resumed_at_iteration"] = saved["state"]["iteration"]
        changes = list(saved.get("max_iter_changes", []))  # every call's, not only this one's
        before = saved["conditions"]["config"]["max_iter"]
        if before != conditions["config"]["max_iter"]:
            changes.append({"at_iteration": saved["state"]["iteration"], "from": before,
                            "to": conditions["config"]["max_iter"]})  # fmt: skip
        if changes:
            options["max_iter_changes"] = changes
        _say(f"trabec: resuming {source} at step {saved['state']['iteration']}")
    else:
        source = None
    # one id per run, kept in session.pt across its calls and in its recording
    run_id = saved.get("run_id") if saved else uuid.uuid4().hex
    recorder = None
    if record_path is not None:  # before any step: a refusal costs nothing
        recorder = _recorder(args, problem, out, record_path, conditions, saved, source, run_id)
    # nothing is refused from here on, so an earlier run's outputs may go
    out.mkdir(parents=True, exist_ok=True)
    if saved is None:
        _remove_earlier_run(args, out, record_path)
    else:
        (out / "scene.json").unlink(missing_ok=True)  # written last: not there until this call ends
    first_step = saved["state"]["iteration"] if saved else 0
    earlier_seconds = saved["optimize_seconds"] if saved else 0.0  # the earlier calls'
    last: dict = {}

    def save_session(session) -> None:
        doc = {
            "conditions": conditions,
            "state": session.state(),
            "scales": session.evaluator.scales.detach().cpu(),
            "optimize_seconds": earlier_seconds + (time.perf_counter() - t0),
        }
        if run_id is not None:
            doc["run_id"] = run_id
        if "max_iter_changes" in options:
            doc["max_iter_changes"] = options["max_iter_changes"]
        torch.save(doc, out / SESSION_FILE)

    live = _live_writer(out, problem) if args.live else None

    def checkpoint(session, row):
        last["session"] = session
        if recorder is not None:
            _record_step(recorder, session, row)  # reads session.rho only
        if row is None:
            return
        if live is not None:
            live.step(row, lambda: session.rho)
        if args.checkpoint_every and session.iteration % args.checkpoint_every == 0:
            r = session.result()
            torch.save(r.x, out / "x.pt")
            save_session(session)
            _write(out / "history.json", _history(problem, args, options, record, r, "running"))
            if recorder is not None:
                _save_recording(recorder, record_path, session)

    res, stopped_by = _optimize(
        problem,
        args,
        x_init,
        on_step=checkpoint,
        max_seconds=args.max_seconds,
        state=saved["state"] if saved else None,
        scales=saved["scales"] if saved else None,
    )
    if live is not None:
        live.close(lambda: last["session"].rho)  # always the last step
    ended = last["session"]
    save_session(ended)  # the next call can continue from here (--resume)
    if recorder is not None:  # as far as the session, should the evaluation fail
        _save_recording(recorder, record_path, ended)
    t_opt = time.perf_counter()
    torch.save(res.x, out / "x.pt")
    torch.save(res.rho, out / "rho.pt")
    _write(out / "history.json", _history(problem, args, options, record, res, stopped_by))

    design, cut = _cut(problem, args, res.rho, vf)
    mesh = to_mesh(design.double(), problem.domain)
    mesh.export(out / "design.stl")
    n = len(res.history)
    check = check_printable(design, problem.anchors, mesh)
    check_out = {"ok": check.ok, **asdict(check), "cut": cut}
    ref_mesh = None
    if reference is not None:
        ref_mesh = to_mesh(reference.double(), problem.domain)
        ref_mesh.export(out / "reference.stl")
    t_export = time.perf_counter()

    code = EXIT_OK
    label = _supplementary(args, int(_repaired(cut)), 1)
    try:
        _cut_refusal(cut, "design")
        final = _evaluate_binary(design, problem, args, what="design", scales=res.scales)
        check_out["connectivity"] = final["connectivity"]
        check_out["removed"] = _removal(final)
        unfinished = "" if res.converged else " (the run did not converge: not a result)"
        _say(f"trabec: {headline(final['stress'])}{unfinished}")
    except Refused as err:
        final = err.record
        check_out["refused"] = err.record
        code = EXIT_REFUSED
        _say(f"trabec: {err.record['by']} refused the design: {err}")
    status = _run_status(res, stopped_by, final, cut=cut)
    final = {**label, **final, "converged": bool(res.converged), "status": status}
    _write(out / "final.json", final)
    _write(out / "check.json", check_out)
    comparison = ref_final = None
    if reference is not None:
        try:  # the same per-case scales on both sides
            ref_final = _evaluate_binary(
                reference, problem, args, what="reference", scales=res.scales
            )
        except Refused as err:
            ref_final = err.record
            code = EXIT_REFUSED
            _say(f"trabec: evaluate_binary refused the reference: {err}")
        _write(out / "reference.json", ref_final)
        if not final.get("refused") and not ref_final.get("refused"):
            last = res.history[-1] if res.history else {}
            opt_vs_void = {
                "J_opt_last": last.get("J"),
                "f_opt_last": last.get("f"),
                "emin_ratio": problem.settings.material.emin_ratio,
                "J_void_removed": final["overall"]["J"],
            }
            comparison = _comparison(final, ref_final, problem, args.density_g_cm3, opt_vs_void)
            comparison = {**label, **comparison}
            _write(out / "comparison.json", comparison)
            if comparison.get("refused"):
                code = EXIT_REFUSED
                _say(f"trabec: no equal-mass comparison: {comparison['reason']}")
    t_eval = time.perf_counter()
    # the figures come last, so they can say what the evaluation found
    status = _run_status(res, stopped_by, final, comparison, ref_final, cut)
    if status != final["status"]:  # the reference or the comparison was refused since
        final["status"] = status
        _write(out / "final.json", final)
    _render_run(problem, vf, mesh, ref_mesh, status, out, footer)
    t_end = time.perf_counter()
    seconds = {
        "optimize": t_opt - t0,
        "export": (t_export - t_opt) + (t_end - t_eval),
        "evaluate_binary": t_eval - t_export,
        "total": t_end - t0,
    }
    steps_now = n - first_step  # the steps this call made (a resumed run's history has all)
    optimize_total = earlier_seconds + seconds["optimize"]
    _write(
        out / "runtime.json",
        {
            "runtime": record,
            "options": options,
            "seconds": seconds,
            "iterations": n,
            "iterations_this_call": steps_now,
            "seconds_per_step": seconds["optimize"] / max(steps_now, 1),  # this call only
            "optimize_seconds_total": optimize_total,  # every call of the run
            "seconds_per_step_total": optimize_total / max(n, 1),
            "status": status,
            "code": code_version(),
        },
    )
    recording = None
    if recorder is not None:
        _end_recording(recorder, problem, res, status, design, final, code)
        recording = {"path": str(record_path),
                     "state": _save_recording(recorder, record_path, ended, final=True),
                     "steps": len(recorder.frames)}  # fmt: skip
        if recording["state"] == "written":
            recording["bytes"] = record_path.stat().st_size
    scene = _write_scene(out / "scene.json", problem)  # last: never costs the outputs above
    summary = {
        "command": "run",
        "problem": problem.name,
        "out": str(out),
        **_result_meta(res),
        "stopped_by": stopped_by,
        "J_final": final.get("overall", {}).get("J"),
        "J_opt_last": res.history[-1]["J"] if res.history else None,
        "check_ok": check.ok,
        **{k: v for k, v in label.items() if k != "status"},
        "cut": _cut_brief(cut),
        "refused": final.get("reason") if final.get("refused") else None,
        "status": status,
        "scene": scene,
        "recording": recording,
        "seconds": seconds,
        "exit": code,
        "options": options,
        "runtime": record,
    }
    if comparison is not None and comparison.get("refused"):
        summary["comparison_refused"] = comparison["reason"]
    elif comparison is not None:
        summary["gain_overall"] = comparison["overall"]["gain"]
        summary["equal_mass"] = comparison["equal_mass"]
    print(json.dumps(summary))
    return code


def cmd_profile(args, record: dict) -> int:
    problem = _load(args)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    res, _ = _optimize(problem, args)
    prof = profile_from_history(res.history)
    ceiling = prof["ceiling"][STOP_RATIO]
    prof = {
        "command": "profile",
        **prof,
        "stop": {
            "r": float(STOP_RATIO),
            "ceiling": ceiling,
            "below_2": ceiling is not None and ceiling < STOP_BELOW,
            "measured_on": f"{args.device} ({record['device']}), {record['threads']} threads",
        },
        "result": _result_meta(res),
        "seconds_wall": time.perf_counter() - t0,
        "settings": asdict(problem.settings),
        "options": _options(args, problem, record),
        "config": asdict(_config(args)),
        "runtime": record,
    }
    _write(out / "profile.json", prof)
    print(json.dumps(prof))
    return EXIT_OK


@dataclass(frozen=True)
class _Held:
    """The held-out conditions of one sigma: its cases and the per-case scales every design is
    judged with (the uniform design's, as the robust run's own objective uses them)."""

    sigma: float
    cases: list
    scales: list[float]


def _held(args, sigma: float, grams: dict | None = None) -> _Held:
    """`grams` caches the uniform design's Gram matrix across sigmas: it depends on the domain,
    basis, material and volume fraction only, so the sigmas of one q4 share one solve."""
    from trabec.topopt.robust import case_scales, uniform_gram

    p = _load(args, direction_sigma_deg=sigma)
    vf = p.settings.volume_fraction
    key = _digest((p.domain, p.basis, p.settings.material, vf))
    grams = {} if grams is None else grams
    if key not in grams:
        grams[key] = uniform_gram(p.domain, p.basis, p.settings, vf, precond=args.precond)
    return _Held(sigma, p.cases, [float(v) for v in case_scales(grams[key], p.cases)])


RUN_META_KEYS = ("iterations", "converged", "converged_at", "converged_by", "J0")
# options that may differ between a design's run and the q4 that reuses it (they do not change it)
UNCHANGED_BY = ("problem", "threads", "threads_requested")
# optimisation-time J of the last step (Emin void, the run's own cases and scales) next to the
# void-removed J of the same 0/1 design under the same cases and scales: their ratio shows how
# much the Emin void carried
OPT_J_KEYS = ("J_opt_last", "f_opt_last", "emin_ratio", "J_void_removed_own", "own_refused")


def _digest(obj, h=None):
    """sha256 hex digest of nested dataclasses, mappings, sequences, tensors and scalars (tensors
    by dtype, shape and bytes), so two resolved problems compare by content."""
    import dataclasses
    import hashlib

    import torch

    top = h is None
    h = hashlib.sha256() if top else h
    if isinstance(obj, torch.Tensor):
        t = obj.detach().cpu().contiguous()
        h.update(f"T{t.dtype}{tuple(t.shape)}".encode())
        h.update(t.numpy().tobytes())
    elif dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        h.update(f"D{type(obj).__name__}".encode())
        for f in dataclasses.fields(obj):
            h.update(f.name.encode())
            _digest(getattr(obj, f.name), h)
    elif isinstance(obj, dict):
        h.update(b"M")
        for k in sorted(obj, key=str):
            h.update(repr(k).encode())
            _digest(obj[k], h)
    elif isinstance(obj, list | tuple):
        h.update(f"L{len(obj)}".encode())
        for v in obj:
            _digest(v, h)
    else:
        h.update(repr(obj).encode())
    return h.hexdigest() if top else None


def _package_dir() -> Path:
    import trabec

    return Path(trabec.__file__).resolve().parent


@functools.cache
def source_digest() -> str:
    """sha256 of every .py file of the trabec package (path and bytes): the code version design
    reuse compares (a cloud container has the source but no .git)."""
    import hashlib

    pkg = _package_dir()
    h = hashlib.sha256()
    for f in sorted(pkg.rglob("*.py")):
        h.update(f.relative_to(pkg).as_posix().encode())
        h.update(f.read_bytes())
    return h.hexdigest()


def code_version() -> dict:
    """{"source_sha256": `source_digest()`, "git": HEAD sha or None, "git_dirty": uncommitted
    changes under src/ or None (None where there is no .git, e.g. a cloud container)}."""
    import subprocess

    out = {"source_sha256": source_digest(), "git": None, "git_dirty": None}
    try:
        root = _package_dir().parents[1]
        sha = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True,
                             text=True, timeout=10)  # fmt: skip
        if sha.returncode == 0:
            dirty = subprocess.run(["git", "-C", str(root), "status", "--porcelain", "--", "src"],
                                   capture_output=True, text=True, timeout=10)  # fmt: skip
            out.update(git=sha.stdout.strip(), git_dirty=bool(dirty.stdout.strip()))
    except (OSError, subprocess.SubprocessError):
        pass
    return out


def _source_file(path: Path) -> dict:
    """The problem file's own part of `_conditions`, as written (the run's h is in the options and
    the resolved settings): {"problem_file": {name, params, settings}} of a problem file, or
    {"scene_file": {name, schema, content_sha256, conditions_digest}} of a scene file
    (`trabec.problem.scene_confirm.content_digest`: every block but the confirmation, so a new
    confirmation of the same scene is the same run, any other change is not)."""
    from trabec.problem.scene import is_scene, read_yaml
    from trabec.problem.scene_confirm import conditions_digest, content_digest
    from trabec.problem.spec import load_run

    raw = read_yaml(path)
    if is_scene(raw):
        scene = {
            "name": raw.get("name") or path.stem,
            "schema": raw["schema"],
            "content_sha256": content_digest(raw, path.parent),
            "conditions_digest": conditions_digest(raw, path.parent),
        }
        return {"scene_file": scene}
    name, params, file_settings = load_run(path)
    return {"problem_file": {"name": name, "params": params, "settings": asdict(file_settings)}}


def _conditions(args, problem, cases=None) -> dict:
    """What fixes a run's session or a q4 design besides its key: the problem file's own part
    (`_source_file`: a problem file's params and settings, or a scene file's content digest), a
    digest of the resolved problem the variant optimises (domain, basis, its cases, settings),
    the optimiser config, the start noise, the solver options, the source digest of the code and
    the torch version (JSON-normalised, so it compares with a stored copy)."""
    import torch

    options = _options(args, problem, {"threads": None})
    for key in UNCHANGED_BY:
        options.pop(key)
    resolved = (problem.domain, problem.basis, problem.cases if cases is None else cases)
    record = {
        **_source_file(Path(args.problem)),
        "problem_sha256": _digest((*resolved, problem.settings)),
        "settings": asdict(problem.settings),
        "config": asdict(_config(args)),
        "noise": getattr(args, "noise", None),  # q4's start noise; run has none
        "options": options,
        "code": source_digest(),
        "torch": torch.__version__,
    }
    return json.loads(json.dumps(record, default=str))


def _differences(stored: dict, now: dict, prefix: str = "") -> list[str]:
    """Dotted names of the condition fields that differ."""
    out = []
    for k in sorted(set(stored) | set(now)):
        a, b = stored.get(k), now.get(k)
        if isinstance(a, dict) and isinstance(b, dict):
            out += _differences(a, b, f"{prefix}{k}.")
        elif a != b:
            out.append(f"{prefix}{k}")
    return out


def _find_design(dirs, key: str, conditions: dict, shape: tuple):
    """(design, run record, path) of q4 design `key` from the first of `dirs` whose designs/
    holds it with a run record (designs/<key>.json) made under the same `conditions` and of
    `shape`, or None. A candidate that does not qualify is not reused, and one stderr line says
    why (older outputs without the record are never reused)."""
    import torch

    for d in dirs:
        pt = Path(d) / "designs" / f"{key}.pt"
        if not pt.is_file():
            continue
        meta_path = pt.with_suffix(".json")
        if not meta_path.is_file():
            _say(f"q4 {key}: not reusing {pt}: no run record {meta_path.name} beside it")
            continue
        meta = json.loads(meta_path.read_text())
        diff = _differences(meta.get("conditions", {}), conditions)
        if diff:
            _say(f"q4 {key}: not reusing {pt}: conditions differ in {', '.join(diff)}")
            continue
        design = torch.load(pt, weights_only=True)
        if tuple(design.shape) != tuple(shape):
            _say(f"q4 {key}: not reusing {pt}: shape {tuple(design.shape)} != {tuple(shape)}")
            continue
        return design, meta, pt
    return None


def _q4_key(variant: str, sigma: float, start: str, seed: int) -> tuple[str, float]:
    sigma = 0.0 if variant == "deterministic" else sigma
    return f"{variant}_s{sigma:g}_{start}{seed}", sigma


def _q4_problem(args, variant: str, sigma: float):
    """(problem, cases or None) of a q4 variant at direction sigma `sigma`."""
    overrides = {"direction_sigma_deg": sigma}
    if variant == "k0":
        overrides["k"] = 0.0
    problem = _load(args, **overrides)
    cases = three_direction_cases(problem.cases) if variant == "three_directions" else None
    return problem, cases


def _opt_vs_void(res, problem, cases, args, design, what: str) -> dict:
    """The last step's optimisation J and f (Emin void) and the void-removed J of the 0/1
    `design` under the same cases and per-case scales (`OPT_J_KEYS`)."""
    last = res.history[-1] if res.history else {}
    out = {
        "J_opt_last": last.get("J"),
        "f_opt_last": last.get("f"),
        "emin_ratio": problem.settings.material.emin_ratio,
        "J_void_removed_own": None,
        "own_refused": None,
    }
    try:
        own = _evaluate_binary(design, problem, args, cases=cases, what=what, scales=res.scales)
        out["J_void_removed_own"] = own["overall"]["J"]
    except Refused as err:
        out["own_refused"] = err.record["reason"]
    return out


def _q4_optimise(args, variant: str, sigma: float, start: str, seed: int, out: Path):
    """Optimise one q4 design from its start, cut it to 0/1 and save designs/<key>.pt and
    designs/<key>.json (run record, `OPT_J_KEYS`, optimisation seconds, the runtime record,
    `_conditions`). Returns (design, record)."""
    import torch

    key, sigma = _q4_key(variant, sigma, start, seed)
    problem, cases = _q4_problem(args, variant, sigma)
    domain, vf = problem.domain, problem.settings.volume_fraction
    gen = torch.Generator().manual_seed(seed)
    shape = domain.design.shape
    if start == "noise":
        x = vf + args.noise * torch.randn(shape, generator=gen, dtype=torch.float64)
    else:
        x = 2.0 * vf * torch.rand(shape, generator=gen, dtype=torch.float64)
    x = torch.where(domain.design, x.clamp(0.0, 1.0), torch.zeros_like(x))
    t0 = time.perf_counter()
    res, _ = _optimize(problem, args, x, cases=cases, label=f"{key} ", every=0)
    # the cut requires the loads the judging evaluation does (the cases at the largest sigma)
    judged = _load(args, direction_sigma_deg=max(args.sigmas)).cases
    design, cut = _cut(problem, args, res.rho, vf, cases=judged)
    meta = {"key": key, "variant": variant, "sigma": sigma, "start": start, "seed": seed}
    meta["cut"] = cut
    meta.update(_result_meta(res))
    seconds = time.perf_counter() - t0
    meta.update(_opt_vs_void(res, problem, cases or problem.cases, args, design, key))
    record = runtime.record()  # this process's threads and mode, read without reconfiguring
    meta.update(
        seconds_optimize=seconds,
        threads=record["threads"],
        runtime=record,
        code=code_version(),
        conditions=_conditions(args, problem, cases),
    )
    (out / "designs").mkdir(parents=True, exist_ok=True)
    torch.save(design, out / "designs" / f"{key}.pt")
    _write(out / "designs" / f"{key}.json", meta)
    return design, meta


def _q4_jobs(args) -> list[tuple[str, float, str, int]]:
    """Every (variant, sigma, start, seed) design a q4 with these arguments optimises, once."""
    seeds = list(range(args.repeats))
    independent = [INDEPENDENT_SEED + s for s in seeds]
    jobs = [("deterministic", 0.0, "noise", s) for s in seeds]
    jobs += [("robust", sg, "noise", s) for sg in args.sigmas for s in seeds]
    if args.controls:
        for variant in ("k0", "three_directions"):
            jobs += [(variant, sg, "noise", s) for sg in args.sigmas for s in seeds]
        jobs += [("deterministic", 0.0, "independent", s) for s in independent]
        jobs += [("robust", sg, "independent", s) for sg in args.sigmas for s in independent]
    unique: dict[str, tuple] = {}
    for variant, sg, start, seed in jobs:
        key, sg = _q4_key(variant, sg, start, seed)
        unique.setdefault(key, (variant, sg, start, seed))
    return list(unique.values())


def _q4_worker(args, job: tuple, out: Path) -> str:
    """One pool job of `--jobs`: on one thread, optimise the design unless a design cache (or
    `out` itself) already holds it under the same conditions. Returns its key."""
    runtime.configure(threads=1)
    variant, sigma, start, seed = job
    key, sigma = _q4_key(variant, sigma, start, seed)
    problem, cases = _q4_problem(args, variant, sigma)
    dirs = [out, *(args.design_cache or ())]
    shape = problem.domain.design.shape
    if _find_design(dirs, key, _conditions(args, problem, cases), shape) is None:
        _q4_optimise(args, variant, sigma, start, seed, out)
    return key


def _q4_pool(args, out: Path) -> None:
    """Optimise every design of this q4 in `args.jobs` processes of one thread each (spawned,
    so no thread pool is forked); the judging pass then loads them from `out`."""
    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor

    jobs = _q4_jobs(args)
    ctx = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(max_workers=args.jobs, mp_context=ctx) as pool:
        for key in pool.map(_q4_worker, [args] * len(jobs), jobs, [out] * len(jobs)):
            _say(f"q4 pool: {key} ready")


class _Q4Designs:
    """The q4 designs, each optimised, cut to 0/1 and solved by FEM once (cached by key, a
    refusal too). Every design is evaluated under `eval` (the conditions at the largest sigma, so
    every direction case's basis loads are solved); the Gram matrix then serves every sigma.

    Each optimised design is saved as designs/<key>.pt with designs/<key>.json (its run record,
    optimisation and void-removed J, seconds, runtime record and `_conditions`). A design already
    in `out`/designs under the same conditions (made by `--jobs`) is loaded. With
    `--design-cache DIR...` a design found in DIR/designs/ under the same key, the same
    conditions (problem file params and settings, resolved-problem digest, config, noise, solver
    options, source digest) and the same shape is loaded instead of optimised and copied to
    `out`; it is still cut, evaluated and judged here, and its run is marked "reused_from".
    Anything else is not reused, with one stderr line saying why."""

    def __init__(self, args, base, eval: _Held, out: Path):
        self.args, self.base, self.eval, self.out = args, base, eval, out
        self.runs: list[dict] = []
        self._cache: dict[str, tuple | Refused] = {}
        (out / "designs").mkdir(parents=True, exist_ok=True)

    def get(self, variant: str, sigma: float, start: str, seed: int):
        """(0/1 design, Gram matrix) of one run; start "noise" or "independent". Refused if
        `evaluate_binary` refuses the design."""
        import torch

        key, sigma = _q4_key(variant, sigma, start, seed)
        hit = self._cache.get(key)
        if isinstance(hit, Refused):
            raise hit
        if hit is not None:
            return hit
        a = self.args
        t0 = time.perf_counter()
        run = {"key": key, "variant": variant, "sigma": sigma, "start": start, "seed": seed}
        problem, cases = _q4_problem(a, variant, sigma)
        conditions = _conditions(a, problem, cases)
        shape = problem.domain.design.shape
        found = _find_design([self.out, *(a.design_cache or ())], key, conditions, shape)
        if found is None:
            design, meta = _q4_optimise(a, variant, sigma, start, seed, self.out)
        else:
            design, meta, path = found
            if path.parent.parent != self.out:
                run["reused_from"] = str(path)
                torch.save(design, self.out / "designs" / f"{key}.pt")
                _write(self.out / "designs" / f"{key}.json", {**meta, "conditions": conditions,
                       "reused_from": str(path)})  # fmt: skip
        run.update({k: meta[k] for k in RUN_META_KEYS})
        run.update({k: meta.get(k) for k in OPT_J_KEYS})
        run.update(seconds_optimize=meta.get("seconds_optimize"), threads=meta.get("threads"))
        run["cut"] = _cut_brief(meta["cut"]) if "cut" in meta else None
        try:
            _cut_refusal(meta.get("cut") or {}, key)
            final = _evaluate_binary(
                design, self.base, a, cases=self.eval.cases, what=key, scales=self.eval.scales
            )
        except Refused as err:
            run.update(refused=err.record["reason"], refused_by=err.record["by"],
                       seconds=time.perf_counter() - t0)  # fmt: skip
            self.runs.append(run)
            self._cache[key] = err
            _say(f"q4 {key}: refused by {err.record['by']}: {err}")
            raise
        run.update(
            J_binary_at_eval_sigma=final["overall"]["J"],
            volume_fraction=final["volume_fraction"],
            removed=_removal(final),
            seconds=time.perf_counter() - t0,
        )
        self.runs.append(run)
        _say(f"q4 {key}: {run['iterations']} steps, {run['seconds']:.1f} s")
        G = torch.tensor(final["gram"], dtype=torch.float64)
        self._cache[key] = (design, G)
        return design, G


def q4_gain_and_scatter(J_det: list[float], J_rob: list[float]) -> dict:
    """gain = 1 - mean J_rob / mean J_det; scatter = max(stdev J_det, stdev J_rob) / mean J_det
    (the run-to-run spread on the gain's scale; the larger of the two, so the conservative one)."""
    mean_det = statistics.fmean(J_det)
    scatter = max(statistics.stdev(J_det), statistics.stdev(J_rob)) / mean_det
    return {"gain": 1.0 - statistics.fmean(J_rob) / mean_det, "scatter": scatter}


def _q4_sigma(designs: _Q4Designs, held: _Held, k: float, seeds, start: str) -> dict:
    """iou, gain, scatter and pass of deterministic vs robust designs; Refused passes through."""
    design_cells = designs.base.domain.design
    sigma, cases, scales = held.sigma, held.cases, held.scales
    det = [designs.get("deterministic", sigma, start, s) for s in seeds]
    rob = [designs.get("robust", sigma, start, s) for s in seeds]
    held_out = DISTRIBUTIONS["normal"]
    n = designs.args.samples

    def J(G):
        return objective_under(G, cases, k, held_out, n, HELD_OUT_SEED, scales)

    J_det = [J(G) for _, G in det]
    J_rob = [J(G) for _, G in rob]
    ious = [iou(a, b, design_cells) for (a, _), (b, _) in zip(det, rob, strict=True)]
    s = {"iou": statistics.fmean(ious), **q4_gain_and_scatter(J_det, J_rob)}
    s["pass"] = q4_verdict(s["iou"], s["gain"], s["scatter"])
    out = {**s, "iou_runs": ious, "J_deterministic": J_det, "J_robust": J_rob}
    return {**out, "scales": {c.name: v for c, v in zip(cases, scales, strict=True)}}


def _scoped(fn, errors: list | None = None) -> dict:
    """fn() in its own error scope: a refused design becomes {"invalid": reason record}. With
    `errors` (controls only) any other exception becomes {"error": ...} and is appended to
    `errors`, so it is reported and sets the exit code; without it, it propagates."""
    try:
        return fn()
    except Refused as err:
        return {"invalid": err.record}
    except Exception as err:
        if errors is None:
            raise
        record = {
            "type": type(err).__name__,
            "message": str(err),
            "traceback": traceback.format_exc()[-4000:],
        }
        errors.append(record)
        _say(f"trabec: a q4 control raised {record['type']}: {err}")
        return {"error": record}


def _q4_controls(
    designs: _Q4Designs, held: _Held, k: float, seeds, main: dict, errors: list
) -> dict:
    """The supplementary controls of one sigma, each in its own error scope (see `_scoped`);
    never read by the verdict."""
    design_cells = designs.base.domain.design
    n = designs.args.samples
    sigma, cases, scales = held.sigma, held.cases, held.scales

    def evaluate(runs) -> dict[str, list[float]]:
        return {
            name: [
                objective_under(G, cases, k, dist, n, HELD_OUT_SEED + i, scales) for _, G in runs
            ]
            for i, (name, dist) in enumerate(DISTRIBUTIONS.items())
        }

    def baseline():
        det = [designs.get("deterministic", sigma, "noise", s) for s in seeds]
        return {"runs": det, "J": evaluate(det)}

    base = _scoped(baseline, errors)

    def variant_control(variant: str) -> dict:
        if "invalid" in base or "error" in base:
            return {"no_baseline": base}  # no deterministic baseline to compare with
        runs = [designs.get(variant, sigma, "noise", s) for s in seeds]
        J_runs = evaluate(runs)
        pairs = zip(base["runs"], runs, strict=True)
        return {
            "J": {name: statistics.fmean(v) for name, v in J_runs.items()},
            "J_runs": J_runs,
            "gain_vs_deterministic": {
                name: 1.0 - statistics.fmean(v) / statistics.fmean(base["J"][name])
                for name, v in J_runs.items()
            },
            "iou_vs_deterministic": statistics.fmean(
                iou(a, b, design_cells) for (a, _), (b, _) in pairs
            ),
        }

    out = {
        v: _scoped(lambda v=v: variant_control(v), errors)
        for v in ("deterministic", "robust", "k0", "three_directions")
    }
    seeds_ind = [INDEPENDENT_SEED + s for s in seeds]
    ind = _scoped(lambda: _q4_sigma(designs, held, k, seeds_ind, "independent"), errors)
    ind = {**ind, "seeds": seeds_ind}
    both = all(key not in d for key in ("invalid", "error") for d in (main, ind))
    scatters = {
        "label": "supplementary: the verdict always uses the noise-start scatter",
        "noise_starts": main.get("scatter"),
        "independent_starts": ind.get("scatter"),
        "verdict_with_independent_scatter": (
            q4_verdict(main["iou"], main["gain"], ind["scatter"]) if both else None
        ),
    }
    return {"designs": out, "independent_starts": ind, "scatter_comparison": scatters}


def cmd_q4(args, record: dict) -> int:
    if args.repeats < 2:
        raise UsageError(f"--repeats must be at least 2 for a scatter, got {args.repeats}")
    if args.samples < 2:
        raise UsageError(f"--samples must be at least 2, got {args.samples}")
    if not all(math.isfinite(s) and s > 0 for s in args.sigmas):
        raise UsageError(f"--sigmas must be positive and finite, got {args.sigmas}")
    t0 = time.perf_counter()
    base = _load(args)
    names = [c.name for c in base.cases if c.direction is not None]
    if not names:
        raise UsageError(f"problem {base.name!r} has no direction-uncertain case for q4")
    if args.jobs < 1:
        raise UsageError(f"--jobs must be at least 1, got {args.jobs}")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "scene.json").unlink(missing_ok=True)  # an older run's: never next to this run's files
    if args.jobs > 1:
        _q4_pool(args, out)
    eval_sigma = max(args.sigmas)
    seeds = list(range(args.repeats))
    k = base.settings.k
    options = _options(args, base, record)
    report = {
        "command": "q4",
        "rule": f"per sigma: iou < {IOU_LIMIT} and gain > {GAIN_OVER_SCATTER:g} x scatter; "
        "Q4 passes if any sigma passes; a sigma whose designs evaluate_binary refuses is "
        "invalid and does not pass",
        "direction_cases": names,
        "samples": args.samples,
        "noise": args.noise,
        "repeats": args.repeats,
        "jobs": args.jobs,
        "code": code_version(),
        "held_out_seed": HELD_OUT_SEED,
        "evaluated_at_sigma": eval_sigma,
        "scales": "each sigma judges every design with the per-case scales of the uniform design "
        "at that sigma (sigmas[*].scales), as the robust objective does",
        "iou_on": "the 0/1 designs as cut (options.cut; what the cut added and dropped per run "
        "under runs[*].cut), before evaluate_binary removes floating material (counts per run "
        "under runs[*].removed)",
        "settings": asdict(base.settings),
        "options": options,
        "config": asdict(_config(args)),
        "runtime": record,
    }
    sigmas: dict[str, dict] = {}
    report["sigmas"] = sigmas  # filled as the sigmas are judged
    held: dict[float, _Held] = {}
    designs: _Q4Designs | None = None

    def cut_label() -> dict:
        runs = designs.runs if designs is not None else []
        return _supplementary(args, sum(_repaired(r.get("cut")) for r in runs), len(runs))

    def unconverged() -> int:
        return sum(not r["converged"] for r in (designs.runs if designs is not None else []))

    def save(**fields) -> None:
        runs = designs.runs if designs is not None else []
        report.update(runs=runs, unconverged_runs=unconverged(), seconds=time.perf_counter() - t0,
                      **cut_label(), **fields)  # fmt: skip
        _write(out / "q4.json", report)

    # 1. every main sigma (the verdict), written before any control runs
    grams: dict = {}
    try:
        for sigma in sorted(set(args.sigmas)):
            held[sigma] = _held(args, sigma, grams)
        designs = _Q4Designs(args, base, held[eval_sigma], out)
        for sigma in args.sigmas:
            main = _scoped(lambda h=held[sigma]: _q4_sigma(designs, h, k, seeds, "noise"))
            if "invalid" in main:
                main["pass"] = False
            sigmas[f"{sigma:g}"] = main
    except BaseException as err:
        save(error=f"{type(err).__name__}: {err}", complete=False)  # the sigmas judged so far
        raise
    passed = [s for s, v in sigmas.items() if v["pass"]]
    invalid = [s for s, v in sigmas.items() if "invalid" in v]
    report.update(passed_sigmas=passed, invalid_sigmas=invalid, q4_pass=bool(passed))
    save(complete=not args.controls)

    # 2. the controls (supplementary), each in its own scope; q4.json rewritten after each sigma
    errors: list[dict] = []
    if args.controls:
        controls: dict = {"distributions": {n: asdict(d) for n, d in DISTRIBUTIONS.items()}}
        report["controls"] = controls
        try:
            for sigma in args.sigmas:
                label = f"{sigma:g}"
                controls[label] = _q4_controls(
                    designs, held[sigma], k, seeds, sigmas[label], errors
                )
                save()
        except BaseException as err:  # outside every control's own scope: recorded, then raised
            save(error=f"{type(err).__name__}: {err}", complete=False)  # the verdict stands
            raise
        report["control_errors"] = len(errors)
        save(complete=True)

    scene = _write_scene(out / "scene.json", base)  # last: never costs the outputs above
    keep = ("iou", "gain", "scatter", "pass", "invalid")
    summary = {
        "command": "q4",
        "sigmas": {s: {key: v[key] for key in keep if key in v} for s, v in sigmas.items()},
        "q4_pass": bool(passed),
        **cut_label(),
        "invalid_sigmas": invalid,
        "control_errors": len(errors),
        "unconverged_runs": unconverged(),
        "runs": designs.runs,
        "scene": scene,
        "seconds": report["seconds"],
        "options": options,
        "runtime": record,
    }
    if n := unconverged():
        _say(f"trabec: warning: {n} of {len(designs.runs)} q4 runs did not converge (converged "
             "false under runs in q4.json); the pass rule does not look at this")  # fmt: skip
    print(json.dumps(summary))
    if invalid:
        _say(f"trabec: q4 sigmas {invalid} are invalid (a design was refused); see q4.json")
        return EXIT_REFUSED
    if errors:
        _say(f"trabec: {len(errors)} q4 control(s) raised; the verdict stands, see q4.json")
        return EXIT_CONTROL_ERROR
    return EXIT_OK


# --- P0.5 Task 9: the tiny CPU ensemble (trabec p05 record | learn) ---------------------------


def _committed(path: Path) -> bool:
    """True if `path` is tracked by git and has no uncommitted change against HEAD."""
    import subprocess

    path = path.resolve()
    where = ["git", "-C", str(path.parent)]
    try:
        tracked = subprocess.run([*where, "ls-files", "--error-unmatch", path.name],
                                 capture_output=True, timeout=10)  # fmt: skip
        clean = subprocess.run([*where, "diff", "--quiet", "HEAD", "--", path.name],
                               capture_output=True, timeout=10)  # fmt: skip
    except (OSError, subprocess.SubprocessError):
        return False
    return tracked.returncode == 0 and clean.returncode == 0


def cmd_p05_record(args, record: dict) -> int:
    from trabec.examples import load_problem
    from trabec.hybrid.verdict import load_prereg
    from trabec.surrogate.data import load_training_list, record_trajectories, sha256

    variants = load_training_list(args.variants)
    prereg = load_prereg(args.prereg, frozen=False)  # only its held-out variants are read
    committed = {str(p): _committed(p) for p in (args.variants, args.prereg)}
    if not all(committed.values()) and not args.allow_uncommitted:
        raise UsageError(
            f"commit the training list and the prereg before recording ({committed}); "
            "--allow-uncommitted records a smoke run, flagged in the manifest"
        )
    missing = sorted({str(v.problem) for v in variants if not (args.root / v.problem).is_file()})
    if missing:
        raise UsageError(f"problem files of the training list not found under {args.root}: "
                         f"{missing}")  # fmt: skip
    meta = {
        "training_list": str(args.variants), "training_list_sha256": sha256(args.variants),
        "prereg": str(args.prereg), "prereg_sha256": sha256(args.prereg),
        "problem_files_sha256": {str(v.problem): sha256(args.root / v.problem)
                                 for v in variants},
        "committed": committed, "smoke": not all(committed.values()),
        "code": code_version(), "runtime": record,
    }  # fmt: skip
    t0 = time.perf_counter()
    try:
        record_trajectories(variants, args.out, every=args.every, jobs=args.jobs,
                            load=load_problem, held_out=prereg.variants, root=args.root,
                            max_iter=args.max_iter, precond=args.precond, meta=meta)  # fmt: skip
    except ValueError as err:
        raise UsageError(str(err)) from err
    summary = {"command": "p05 record", "out": str(args.out), "variants": len(variants),
               "seconds": time.perf_counter() - t0, "smoke": meta["smoke"],
               "runtime": record}  # fmt: skip
    print(json.dumps(summary))
    return EXIT_OK


def _mean_sd(values: list[float]) -> dict:
    sd = statistics.stdev(values) if len(values) > 1 else None
    return {"mean": statistics.fmean(values), "sd": sd, "values": values}


def cmd_p05_learn(args, record: dict) -> int:
    from trabec.surrogate.data import load_manifest
    from trabec.surrogate.tiny import (
        fit_learning_curve,
        spec_stop_check,
        train_tiny,
        trajectories_needed,
    )

    if args.cos_required is not None and not -1.0 < args.cos_required < 1.0:
        raise UsageError(f"--cos-required must be in (-1, 1), got {args.cos_required}")
    manifest = load_manifest(args.data)
    smoke = manifest["meta"].get("smoke", True) is not False
    args.out.mkdir(parents=True, exist_ok=True)
    runs, fits, timed_out = [], [], []
    for seed in args.seeds:
        curve = []
        for n in args.n_traj:
            ens = train_tiny(args.data, n_traj=n, arch=args.arch, members=args.members, seed=seed,
                             max_minutes=args.max_minutes, steps=args.steps,
                             val_traj=args.val_traj)  # fmt: skip
            name = f"{args.arch}_n{n}_s{seed}.pt"
            ens.save(args.out / name)
            val = ens.meta["val"]  # the saved members' score after the fixed budget
            runs.append({"seed": seed, "n_traj": n, "file": name, "val": val, "meta": ens.meta})
            if ens.meta["stopped_by"] != "steps":
                timed_out.append(name)
            curve.append(val["one_minus_cos_median"])
            _say(f"trabec: {args.arch} n={n} seed={seed}: val 1 - cos {curve[-1]:.4f} "
                 f"(constant-field floor cos {val['cos_constant_median']:.3f})")  # fmt: skip
        if len(set(args.n_traj)) > 1:
            fits.append(fit_learning_curve(args.n_traj, curve))
    out = {
        "command": "p05 learn", "arch": args.arch, "data": str(args.data), "smoke": smoke,
        "data_meta": manifest["meta"],
        "scope": "validation states of recorded FEM trajectories (not hybrid-driven states)",
        "budget": {"steps": args.steps, "max_minutes_guard": args.max_minutes},
        "runs": runs, "runtime": record, "code": code_version(),
    }  # fmt: skip
    if timed_out:
        out["fit"] = {"refused": f"stopped by the time guard, not the step budget: {timed_out}"}
    elif fits:
        out["fit"] = {"a": _mean_sd([a for a, _ in fits]),
                      "alpha": _mean_sd([al for _, al in fits])}  # fmt: skip
        if args.cos_required is not None:
            a, alpha = out["fit"]["a"]["mean"], out["fit"]["alpha"]["mean"]
            n_star = trajectories_needed(a, alpha, args.cos_required)
            cpu = statistics.fmean(e["seconds_cpu"] for e in manifest["trajectories"])
            out["needed"] = {"cos_required": args.cos_required,
                             "cos_required_source": "command line (not yet Task 8's verdict)",
                             "n_star": n_star if math.isfinite(n_star) else None,
                             "n_star_finite": math.isfinite(n_star),
                             "cpu_seconds_per_trajectory": cpu,
                             "cpu_seconds": n_star * cpu if math.isfinite(n_star) else None,
                             }  # fmt: skip
    if args.cos_required is not None:
        largest = [r for r in runs if r["n_traj"] == max(args.n_traj)]
        out["stop_check_on_validation"] = [
            {"seed": r["seed"], "n_traj": r["n_traj"],
             **spec_stop_check(r["val"]["cos_median"], args.cos_required, r["val"]["spearman"])}
            for r in largest
        ]  # fmt: skip
    _write(args.out / "learn.json", out)
    summary = {k: out.get(k) for k in ("command", "arch", "smoke", "scope", "fit", "needed")}
    print(json.dumps(summary))
    return EXIT_OK


def _add_p05_tiny(commands) -> None:
    rec = commands.add_parser("record", help="P0.5 Task 9: FEM trajectories of training variants")
    rec.add_argument("variants", type=Path, help="training list yaml (variants: [...])")
    rec.add_argument("--out", type=Path, required=True)
    rec.add_argument("--prereg", type=Path, default=Path("experiments/p05/prereg.yaml"),
                     help="held-out variants the training list must not touch")  # fmt: skip
    rec.add_argument("--root", type=Path, default=Path("."), help="problem paths' base folder")
    rec.add_argument("--every", type=int, default=2, help="keep every n-th step")
    rec.add_argument("--jobs", type=int, default=1, help="one-thread processes")
    rec.add_argument("--max-iter", type=int, default=None)
    rec.add_argument("--precond", choices=("mg", "jacobi"), default="mg")
    rec.add_argument("--threads", type=int, default=None)
    rec.add_argument("--allow-uncommitted", action="store_true",
                     help="smoke runs only: record with uncommitted lists")  # fmt: skip
    learn = commands.add_parser("learn", help="P0.5 Task 9: tiny ensembles and learning curve")
    learn.add_argument("data", type=Path, help="folder written by p05 record")
    learn.add_argument("--out", type=Path, required=True)
    learn.add_argument("--arch", choices=("patch_cnn", "fno_lite"), default="patch_cnn")
    learn.add_argument("--n-traj", type=int, nargs="+", default=[12, 25, 50])
    learn.add_argument("--val-traj", type=int, default=4)
    learn.add_argument("--members", type=int, default=3)
    learn.add_argument("--seeds", type=int, nargs="+", default=[0])
    learn.add_argument("--steps", type=int, default=2000, help="gradient steps per member")
    learn.add_argument("--max-minutes", type=float, default=30.0, help="runaway guard only")
    learn.add_argument("--cos-required", type=float, default=None, help="cos* for N*")
    learn.add_argument("--threads", type=int, default=None)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="trabec", description=__doc__.splitlines()[0])
    groups = parser.add_subparsers(dest="group", required=True)
    p0 = groups.add_parser("p0", help="P0: FEM baseline runs")
    commands = p0.add_subparsers(dest="command", required=True)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("problem", type=Path, help="problem yaml (problems/*.yaml)")
    common.add_argument("--out", type=Path, required=True, help="output directory")
    common.add_argument("--h", type=float, default=None, help="voxel edge in mm (default: yaml)")
    common.add_argument("--device", default="cpu", help="cpu, cuda or cuda:<n>")
    common.add_argument("--dtype", choices=("float32", "float64"), default=None)
    common.add_argument("--precond", choices=("mg", "jacobi"), default="mg")
    common.add_argument("--threads", type=int, default=None, help="torch threads")
    common.add_argument("--max-iter", type=int, default=None, help="optimisation steps")
    common.add_argument(
        "--cut",
        choices=("plain", "connect"),
        default="plain",
        help="0/1 cut: the densest cells (plain, the default) or, opt-in and supplementary, "
        "those joined into one body at the same count within connect_cut's caps (connect)",
    )
    run = commands.add_parser("run", parents=[common], help="one design")
    run.add_argument("--init", default=None, help="'reference' or an x.pt (default: uniform)")
    run.add_argument(
        "--tol-schedule",
        choices=("default", "relaxed"),
        default="default",
        help="solver tolerance while optimising: default (1e-2, then 1e-5 from step 20) or relaxed "
        "(1e-2, 1e-3 from step 120, 1e-5 to confirm the stop); final.json is always solved at 1e-8",
    )
    run.add_argument(
        "--checkpoint-every",
        type=int,
        default=25,
        help="write x.pt and history.json every this many steps (0: off)",
    )
    run.add_argument(
        "--max-seconds",
        type=float,
        default=None,
        help="stop the optimisation after the first step past this wall time",
    )
    run.add_argument(
        "--live",
        action="store_true",
        help="write the latest density and every step's scalars to <out>/live/ while it runs "
        "(at most 4 frames/s; the dashboard lists live runs whose --out is under build/)",
    )
    run.add_argument(
        "--density-g-cm3",
        type=float,
        default=None,
        help="material density for the mass in comparison.json (--init reference)",
    )
    run.add_argument(
        "--resume",
        nargs="?",
        const="",
        default=None,
        metavar="SESSION",
        help="continue the optimisation saved by an earlier call with the same arguments: "
        "<out>/session.pt, or the given session.pt or folder holding one; only --max-iter may "
        "differ (not below the saved step)",
    )
    run.add_argument(
        "--record",
        nargs="?",
        const="",
        default=None,
        metavar="PATH",
        help="record every step's density, row, conditions and events for a video "
        "(tools/run_video.py; default <out>/recording.npz); with --resume it goes on from the "
        "earlier call's recording",
    )
    run.add_argument("--record-every", type=int, default=1, help="keep every n-th step")
    run.add_argument("--record-uint8", action="store_true", help="store densities as uint8")
    q4 = commands.add_parser("q4", parents=[common], help="Q4: does uncertainty pay")
    q4.add_argument("--sigmas", type=float, nargs="+", default=[15.0, 30.0, 45.0])
    q4.add_argument("--repeats", type=int, default=3)
    q4.add_argument("--samples", type=int, default=2000, help="held-out directions")
    q4.add_argument("--noise", type=float, default=0.01, help="std of the start noise")
    q4.add_argument("--controls", action="store_true", help="also the supplementary controls")
    q4.add_argument(
        "--design-cache",
        type=Path,
        nargs="+",
        default=None,
        help="earlier q4 output folders whose designs/ are reused when they match",
    )
    q4.add_argument(
        "--jobs",
        type=int,
        default=1,
        help="optimise the designs first in this many one-thread processes",
    )
    commands.add_parser("profile", parents=[common], help="stage times and speedup ceiling")
    p05 = groups.add_parser("p05", help="P0.5: free CPU pre-tests")
    _add_p05_tiny(p05.add_subparsers(dest="command", required=True))
    scene = groups.add_parser("scene", help="scene files")
    scene_commands = scene.add_subparsers(dest="command", required=True)
    confirm = scene_commands.add_parser(
        "confirm", help="print a scene's conditions; with --yes, record that you confirm them"
    )
    confirm.add_argument("scene", type=Path, help="scene file (schema: trabec.scene/1)")
    confirm.add_argument("--by", required=True, help="the person confirming")
    confirm.add_argument("--yes", action="store_true", help="write the confirmation")
    confirm.add_argument(
        "--out", type=Path, default=None, help="scene.json folder (build/scene-confirm/<stem>)"
    )
    preview = scene_commands.add_parser(
        "preview", help="check a draft scene and write scene.json, without optimising"
    )
    preview.add_argument("scene", type=Path, help="scene file (schema: trabec.scene/1)")
    preview.add_argument("--out", type=Path, required=True, help="scene.json folder")
    preview.add_argument("--h", type=float, default=None, help="voxel edge in mm (default: file)")
    preview.add_argument(
        "--json", action="store_true", help=f"end with one JSON line ({PREVIEW_SCHEMA})"
    )
    draft = groups.add_parser("draft", help="an agent picks the physics and drafts a scene file")
    draft.add_argument("description", help="the part, its loads and its place, in your words")
    draft.add_argument("--photo", type=Path, default=None, help="a photo of the part or its place")
    draft.add_argument("--out", type=Path, required=True, help="the scene file to write (new)")
    edit = groups.add_parser("edit", help="an agent changes a scene file as you say, to a new file")
    edit.add_argument("scene", type=Path, help="scene file (schema: trabec.scene/1); only read")
    edit.add_argument("instruction", help="what to change, in your words, in any language")
    edit.add_argument("--out", type=Path, required=True, help="the scene file to write (new)")
    edit.add_argument(
        "--run", type=Path, default=None, metavar="RUN_DIR", help="a finished p0 run to learn from"
    )
    edit.add_argument("--photo", type=Path, default=None, help="a photo that shows what you mean")
    bench = groups.add_parser("agent-bench", help="does the agent set up the physics it was asked?")
    bench.add_argument("--repeats", type=int, default=3, help="answers per item (default 3)")
    bench.add_argument("--item", action="append", default=[], metavar="ID", help="only this item")
    bench.add_argument("--out", type=Path, default=None, help="JSON lines file to write (new)")
    bench.add_argument("--live", action="store_true", help="ask the agent (costs money or usage)")
    photo = groups.add_parser("from-photo", help="measure a flat part in a photo, to upgrade it")
    photo.add_argument("photo", type=Path, help="a top-down photo of the part, plain background")
    photo.add_argument(
        "--known-mm",
        type=float,
        required=True,
        help="real length of the part's longest side, or of --known-px",
    )
    photo.add_argument(
        "--known-px",
        type=float,
        nargs=4,
        default=None,
        metavar=("X1", "Y1", "X2", "Y2"),
        help="two pixels of the photo that are --known-mm apart",
    )
    photo.add_argument(
        "--thickness-mm",
        type=float,
        default=None,
        help=f"the part's thickness (default {DEFAULT_THICKNESS_MM:g}, recorded as assumed)",
    )
    photo.add_argument("--description", default="", help="what the part does, in your words")
    photo.add_argument("--h", type=float, default=None, help="voxel edge in mm, about")
    photo.add_argument(
        "--margin-mm", type=float, default=None, help="room around the part (default: a tenth)"
    )
    photo.add_argument("--out", type=Path, required=True, help="folder for the scene (new)")
    export = groups.add_parser("export", help="a run's design as a smooth, printable STL or 3MF")
    export.add_argument("run", type=Path, metavar="RUN_DIR", help="output folder of p0 run")
    export.add_argument("--format", choices=("stl", "3mf"), default="stl")
    export.add_argument(
        "--out", type=Path, default=None, help="file (RUN_DIR/design_smooth.<format>)"
    )
    export.add_argument("--min-wall-mm", type=float, default=0.8, help="warn below this wall")
    export.add_argument("--smooth", type=int, default=100, metavar="N", help="Taubin passes")
    mesh = groups.add_parser(
        "mesh-error", help="solve a finished run's design again on finer cells, without optimising"
    )
    mesh.add_argument("run", type=Path, metavar="RUN_DIR", help="output folder of p0 run")
    mesh.add_argument(
        "--problem", type=Path, default=None, help="the run's problem file, if it has moved"
    )
    mesh.add_argument("--out", type=Path, default=None, help="file (RUN_DIR/mesh_error.json)")
    mesh.add_argument("--threads", type=int, default=None, help="torch threads")
    mesh.add_argument(
        "--max-seconds", type=float, default=3600.0, help="skip a mesh expected to take longer"
    )
    mesh.add_argument(
        "--max-gb", type=float, default=None,
        help="skip a mesh expected to need more memory (default: 80 %% of what is free)",
    )  # fmt: skip
    modes = groups.add_parser("modes", help="how a finished run's design vibrates")
    modes.add_argument("run", type=Path, metavar="RUN_DIR", help="output folder of p0 run")
    modes.add_argument("--problem", type=Path, default=None, help="the run's scene, if it moved")
    modes.add_argument("--density", type=float, default=None, help="g/cm3 (default: the scene's)")
    modes.add_argument("--mass", action="append", default=[], metavar="REGION=G",
                       help="something of G grams that rides on a region; repeatable")  # fmt: skip
    devices = groups.add_parser("devices", help="list what --device may name on this computer")
    devices.add_argument("--json", action="store_true", help="one JSON line")
    studio = groups.add_parser("studio", help="set up and run a part of your own in the browser")
    studio.add_argument(
        "--port", type=_port, default=STUDIO_PORT, help="port, or the next free one (%(default)s)"
    )
    studio.add_argument("--no-browser", action="store_true", help="do not open a browser")
    return parser


def _port(text: str) -> int:
    port = int(text)
    if not 0 <= port <= 65535:
        raise ValueError(text)
    return port


def _masses(texts: list[str]) -> list[tuple[str, float]]:
    out = []
    for text in texts:
        name, _, g = text.rpartition("=")
        try:
            grams = float(g)
        except ValueError:
            grams = math.nan
        if not name or not (math.isfinite(grams) and grams > 0):
            raise UsageError(f"--mass: {text!r} is not <region>=<grams>")
        out.append((name, grams))
    return out


def cmd_modes(args) -> int:
    """modes.json and modes.bin: how a finished run's design vibrates (`report.modes`)."""
    from trabec.problem.scene import build_scene, is_scene, read_yaml
    from trabec.report import modes

    problem, design, _ = _finished_design(args.run, args.problem)
    material = problem.settings.material
    if not all(hasattr(material, k) for k in ("E0", "nu")):
        raise UsageError(f"{args.run}: only a design that carries forces vibrates")
    options = json.loads((args.run / "runtime.json").read_text())["options"]
    path = args.problem or Path(options["problem"])
    raw = read_yaml(path)
    if not is_scene(raw):
        raise UsageError(f"{path} is not a scene file; modes works on runs of scenes")
    build = build_scene({"name": path.stem} | raw, path.parent, h_mm=problem.settings.h_mm)
    density = args.density if args.density is not None else build.density_g_cm3
    if density is None or not (math.isfinite(density) and 0 < density <= 50):
        raise UsageError("give the material's --density in g/cm3 (the scene has none)")
    free = raw.get("inertia_relief")
    masses = [(m["region"], float(m["mass_g"])) for m in free["masses"]] if free else []
    riding = _masses(args.mass)
    for name, _ in riding:
        if name not in build.regions:
            raise UsageError(f"--mass: the scene has no region {name!r}")
    fixed = None if free else problem.basis.fixed.numpy()
    cells = (design > 0.5).numpy()
    try:
        doc, shapes = modes.design_modes(
            cells, problem.settings.h_mm, material, density, fixed=fixed,
            masses=[(build.regions[n].nodes.numpy(), g) for n, g in [*masses, *riding]],
        )  # fmt: skip
    except ValueError as err:
        raise UsageError(str(err)) from None
    # the free body's own lumped masses, and apart from them what --mass put on the part
    doc["masses"] = [{"region": n, "g": g} for n, g in masses]
    doc["riding"] = [{"region": n, "g": g} for n, g in riding]
    parts = modes.surface(cells, problem.settings.h_mm, problem.domain.origin_mm, shapes)
    doc = modes.write(args.run, doc, *parts)
    for i, f in enumerate(doc["hz"]):
        half = doc["hz_half_cells"]
        _say(f"trabec: mode {i + 1}: {f:.4g} Hz" + (f" ({half[i]:.4g} at h/2)" if half else ""))
    print(json.dumps({"command": "modes", "out": str(args.run / modes.JSON), **doc, "exit": 0}))
    return EXIT_OK


def cmd_devices(args) -> int:
    """What `--device` may name here: the CPU, and every GPU that this PyTorch can use."""
    import torch

    n = torch.cuda.device_count() if torch.cuda.is_available() else 0
    gpus = [{"id": f"cuda:{i}", "name": torch.cuda.get_device_name(i)} for i in range(n)]
    if args.json:
        print(json.dumps({"torch": torch.__version__, "gpus": gpus}))
        return EXIT_OK
    print(f"cpu (PyTorch {torch.__version__})")
    for g in gpus:
        print(f"{g['id']}  {g['name']}")
    return EXIT_OK


def cmd_studio(args) -> int:
    """Become the studio's server (dashboard/studio, outside the package), in the checkout this
    package lies in. Returns only when it cannot."""
    if sys.platform not in ("linux", "darwin"):  # it needs flock and process groups
        raise UsageError("the studio runs on Linux and macOS; on Windows, run it inside WSL")
    if sys.platform == "darwin":  # the locked PyTorch has no build for any other Mac
        version, machine = platform.mac_ver()[0], platform.machine()
        if machine != "arm64" or (version and int(version.split(".")[0]) < 14):
            raise UsageError(
                "on a Mac the studio needs Apple silicon, macOS 14 or later and an arm64 Python "
                f"(this is macOS {version}, {machine})"
            )
    root = Path(__file__).resolve().parents[2]  # <root>/src/trabec/cli.py
    if not (root / "dashboard" / "studio" / "__main__.py").is_file():
        raise UsageError(
            "the studio needs the cloned repository: "
            "git clone https://github.com/younghwan91/trabec && cd trabec"
        )
    if any(importlib.util.find_spec(name) is None for name in ("starlette", "uvicorn")):
        raise UsageError("the studio needs its extra packages: uv run --extra studio trabec studio")
    command = [sys.executable, "-m", "dashboard.studio", "--port", str(args.port)]
    if args.no_browser:
        command.append("--no-browser")
    os.chdir(root)
    os.execv(sys.executable, command)


DEFAULT_THICKNESS_MM = 5.0


def cmd_from_photo(args) -> int:
    """Photo -> outline.png, reference.stl and an unconfirmed scene.yaml in a new folder."""
    from trabec.agent.draft import DraftError
    from trabec.photo.outline import PhotoError, draw_outline, outline_from_photo
    from trabec.photo.scene import part_layout, scene_from_photo
    from trabec.problem import scene_confirm as sc
    from trabec.problem.scene import SceneError, build_scene, parse_yaml

    out = Path(args.out)
    if (out / "scene.yaml").exists():
        raise UsageError(f"{out / 'scene.yaml'} exists; choose a new folder")
    pair = None if args.known_px is None else (tuple(args.known_px[:2]), tuple(args.known_px[2:]))
    if pair is None:
        known = f"the part's longest side is {args.known_mm:g} mm"
    else:
        known = f"photo pixels {pair[0]} and {pair[1]} are {args.known_mm:g} mm apart"
    thickness, assumed = args.thickness_mm, []
    if thickness is None:
        thickness = DEFAULT_THICKNESS_MM
        assumed.append(f"thickness {thickness:g} mm: not given, a default")
    try:
        outline = outline_from_photo(args.photo, args.known_mm, known_px=pair)
        layout = part_layout(outline, thickness, args.h, args.margin_mm)
        out.mkdir(parents=True, exist_ok=True)
        draw_outline(args.photo, outline, out / "outline.png")
        w, d = outline.size_mm
        _say(f"trabec: part {w:.1f} x {d:.1f} mm, {len(outline.polygon.interiors)} hole(s); "
             "the agent is drafting its loads and supports")  # fmt: skip
        path, got = scene_from_photo(args.photo, layout, out, description=args.description,
                                     known=known, assumed=assumed)  # fmt: skip
    except (PhotoError, DraftError, SceneError) as err:
        raise UsageError(str(err)) from None
    raw = parse_yaml(path.read_text())
    build = build_scene({"name": path.stem} | raw, path.parent)
    print(f"physics: {got.physics}")
    print(f"reason: {got.reason}")
    print("assumed:")
    for item in raw["provenance"]["assumed"]:
        print(f"  - {sc.printable(item)}")
    print()
    print(sc.conditions_summary(build, raw, path))
    print(f"check {out / 'outline.png'}. If the outline and the conditions are right:")
    print(f"  {sc.confirm_command(path)} --yes")
    print(f"  uv run trabec p0 run {path} --init reference --out {out / 'run'}")
    return EXIT_OK


def cmd_draft(args) -> int:
    """Write the agent's scene to a new file; print the physics, the reason and the conditions."""
    from trabec.agent.draft import DraftError, draft_scene
    from trabec.problem import scene_confirm as sc
    from trabec.problem.scene import build_scene, parse_yaml

    path = Path(args.out)
    if path.exists():
        raise UsageError(f"{path} exists; a draft is written to a new file")
    _say("trabec: the agent is drafting (usually under a minute)")
    try:
        got = draft_scene(args.description, args.photo)
    except DraftError as err:
        raise UsageError(str(err)) from None
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as f:
        f.write(got.yaml_text)
    raw = parse_yaml(got.yaml_text)
    build = build_scene({"name": path.stem} | raw, path.parent)
    print(f"physics: {got.physics}")
    print(f"reason: {got.reason}")
    print(f"attempts: {got.attempts}")
    print("assumed:")
    for item in got.assumed:
        print(f"  - {sc.printable(item)}")
    print()
    print(sc.conditions_summary(build, raw, path))
    print(f"written to {path}; if the conditions are right: {sc.confirm_command(path)} --yes")
    return EXIT_OK


def _edit_picture(path: Path, got, scene: Path, out: Path) -> str:
    """The before/after picture of an edit; like scene.json it is view-only and never fatal."""
    from trabec.problem.scene import parse_yaml, read_yaml
    from trabec.viz.overlays import render_before_after_png
    from trabec.viz.scene import scene_from_problem

    def note(build, raw: dict) -> str:
        d = build.problem.domain
        grid = " x ".join(str(n) for n in d.design.shape)
        text = f"{build.physics}, {grid} cells, h {d.h_mm:g} mm"
        warm = [float(load["delta_T_K"]) for load in raw["loads"].values() if "delta_T_K" in load]
        return text + "".join(f"; whole body {t:+g} K (not drawn)" for t in warm)

    try:
        notes = (note(got.before, read_yaml(scene)), note(got.after, parse_yaml(got.yaml_text)))
        render_before_after_png(
            scene_from_problem(got.before.problem), scene_from_problem(got.after.problem), path,
            titles=(f"before: {scene.name}", f"after: {out.name}"), notes=notes,
        )  # fmt: skip
        return f"before/after picture: {path}"
    except Exception as err:  # noqa: BLE001 - the edited scene is already written
        return f"no before/after picture ({type(err).__name__}: {err})"


def cmd_edit(args) -> int:
    """Write the agent's edit of a scene to a new file; print what the engine finds changed."""
    from trabec.agent.draft import DraftError
    from trabec.agent.edit import edit_scene
    from trabec.agent.run_summary import summarise_run
    from trabec.problem import scene_confirm as sc
    from trabec.problem.scene import build_scene, parse_yaml

    scene, path = Path(args.scene), Path(args.out)
    picture = path.with_name(f"{path.stem}.edit.png")
    for new in (path, picture):
        if new.exists():
            raise UsageError(f"{new} exists; an edit is written to new files")

    def ready() -> None:
        _say("trabec: the agent is editing (a large scene takes a few minutes)")

    try:
        _require_mesh_reachable(scene, path)
        run = None if args.run is None else summarise_run(args.run)
        got = edit_scene(scene, args.instruction, args.photo, run, on_ready=ready)
    except DraftError as err:
        raise UsageError(str(err)) from None
    if not got.diff:
        print(f"nothing changed, nothing written. The agent's reason: {got.reason}")
        return EXIT_OK
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as f:
        f.write(got.yaml_text)
    print(f"changes from {scene} (computed by the engine):")
    for line in got.diff:
        print(f"  {line}")
    print()
    print(f"physics: {got.physics}")
    print(f"reason (the agent's): {got.reason}")
    print(f"attempts: {got.attempts}")
    for text in got.warnings:
        print(f"WARNING: {text}")
    print(_edit_picture(picture, got, scene, path))
    print()
    raw = parse_yaml(got.yaml_text)
    build = build_scene({"name": path.stem} | raw, path.parent)  # name: as for the file
    print(sc.conditions_summary(build, raw, path))
    print(f"written to {path}; if the conditions are right: {sc.confirm_command(path)} --yes")
    return EXIT_OK


def cmd_agent_bench(args) -> int:
    """Print how many agent calls the benchmark needs; with --live make them and report."""
    from trabec.agent.bench import bench_command

    try:
        print(bench_command(args.repeats, args.item, args.out, args.live))
    except ValueError as err:
        raise UsageError(str(err)) from None
    return EXIT_OK


def _require_mesh_reachable(scene: Path, out: Path) -> None:
    """UsageError when `scene` reads a mesh that `out`, which keeps its relative path, would not
    find. A scene that cannot be read is left to the edit itself, which names the field."""
    import yaml

    from trabec.agent.draft import geometry_source
    from trabec.problem.scene import is_scene, read_yaml

    try:
        raw = read_yaml(scene)
    except (ValueError, OSError, yaml.YAMLError):
        return
    source = geometry_source(raw) if is_scene(raw) else {}
    if source.get("kind") != "mesh":
        return
    mesh = str(source.get("path"))
    if (scene.parent / mesh).resolve() != (out.parent / mesh).resolve():
        raise UsageError(
            f"{scene} reads the mesh {mesh} next to it; write --out in the same folder "
            f"({scene.parent})"
        )


def cmd_export(args) -> int:
    from trabec.report.printable import NotPrintable, export_print

    if args.smooth < 0:
        raise UsageError(f"--smooth must be >= 0, got {args.smooth}")
    if not (math.isfinite(args.min_wall_mm) and args.min_wall_mm > 0):
        raise UsageError(f"--min-wall-mm must be positive, got {args.min_wall_mm}")
    if not (args.run / "design.stl").is_file():
        raise UsageError(f"{args.run} has no design.stl: not the folder of a finished p0 run")
    out = args.out or args.run / f"design_smooth.{args.format}"
    if out.suffix.lower() != f".{args.format}":
        raise UsageError(f"--out: {out} must end in .{args.format}")
    if out.resolve() in {(args.run / n).resolve() for n in ("design.stl", "reference.stl")}:
        raise UsageError(f"--out: {out} is the run's own file")
    try:
        doc = export_print(args.run, out, args.format, args.min_wall_mm, args.smooth)
    except NotPrintable as err:
        _say(f"trabec: not exported, nothing written: {err}")
        print(json.dumps({"command": "export", "written": False, "reason": str(err),
                          "checks": err.checks, "exit": EXIT_REFUSED}))  # fmt: skip
        return EXIT_REFUSED
    except ValueError as err:  # design.stl or the run's records cannot be read
        raise UsageError(str(err)) from err
    _say(f"trabec: wrote {out} (mm); {doc['source']['label']}")
    _say(f"trabec: {doc['surface']}")
    for note in doc["warnings"]:
        _say(f"trabec: warning: {note}")
    print(json.dumps({"command": "export", "written": True, "out": str(out), **doc, "exit": 0}))
    return EXIT_OK


RECORD_TOLERANCE = 1e-5  # relative: how closely a rebuilt design must repeat its final.json


def _finished_design(run: Path, problem_file: Path | None):
    """(problem, 0/1 design, final.json) of a finished `p0 run` folder, rebuilt from rho.pt as the
    run cut it. UsageError if files are missing, the run did not converge or was refused."""
    import torch

    try:
        final, history, runtime_doc = (
            json.loads((run / n).read_text())
            for n in ("final.json", "history.json", "runtime.json")
        )
        rho = torch.load(run / "rho.pt", map_location="cpu", weights_only=True)
    except (OSError, ValueError) as err:
        raise UsageError(f"{run} is not the folder of a finished p0 run: {err}") from err
    if final.get("refused") or not history["result"]["converged"]:
        raise UsageError(f"{run} holds no result to check: {runtime_doc['status']}")
    options = runtime_doc["options"]
    args = argparse.Namespace(
        problem=problem_file or Path(options["problem"]), h=options["h_mm"],
        max_iter=options["max_iter"], cut=options["cut"],
    )  # fmt: skip
    if not args.problem.is_file():
        raise UsageError(f"no problem file {args.problem}; give it with --problem")
    problem = _load(args)
    if rho.shape != problem.domain.design.shape:
        raise UsageError(f"{args.problem} does not have the grid of {run}")
    design, cut = _cut(problem, args, rho, final["volume_fraction_before_removal"])
    _cut_refusal(cut, "design")
    return problem, design, final


def cmd_mesh_error(args, record: dict) -> int:
    """mesh_error.json: a finished run's design solved at h, h/2 and h/4 (`topopt.mesh_error`)."""
    from trabec.topopt.mesh_error import headline, mesh_error

    problem, design, final = _finished_design(args.run, args.problem)

    def same_run(got: dict) -> None:
        off = max(
            abs(got["cases"][name][key] - c[key]) / c["mean"]
            for name, c in final["cases"].items()
            for key in ("mean", "std")
        )
        if not off <= RECORD_TOLERANCE:
            raise UsageError(
                f"the design solved again misses {args.run / 'final.json'} by {off:.2g} "
                "(relative): the problem file is not the one of this run"
            )

    if {c.name for c in problem.cases} != set(final["scales"]):
        raise UsageError(f"{args.run}: the problem file now has other load cases")
    doc = mesh_error(
        design, problem.domain, problem.basis, problem.cases, problem.settings,
        scales=final["scales"], max_seconds=args.max_seconds, max_gb=args.max_gb, check=same_run,
    )  # fmt: skip
    out = args.out or args.run / "mesh_error.json"
    _write(out, {**doc, "problem": problem.name, "runtime": record, "code": code_version(),
                 "credits": list(problem.credits)})  # fmt: skip
    for line in headline(doc):
        _say(f"trabec: {line}")
    print(json.dumps({"command": "mesh-error", "out": str(out), "cases": doc["cases"], "exit": 0}))
    return EXIT_OK


def cmd_scene_confirm(args) -> int:
    """Print the scene's conditions, write scene.json, and with --yes the confirmation."""
    import yaml

    from trabec.problem import scene_confirm as sc
    from trabec.problem.scene import build_scene, is_scene, parse_yaml

    path, by = Path(args.scene), args.by.strip()
    if not by or "\n" in by:
        raise UsageError(f"--by must name the person confirming, got {args.by!r}")
    try:  # one read: the summary, the digest shown and the block written all come from it
        raw = parse_yaml(path.read_text())
        if not is_scene(raw):
            raise UsageError(
                f"{path} is not a scene file (no schema: key); it needs no confirmation"
            )
        digest = sc.conditions_digest(raw, path.parent)
        build = build_scene({"name": path.stem} | raw, path.parent)  # name: as for the file
    except (ValueError, OSError, yaml.YAMLError) as err:  # SceneError names the field
        raise UsageError(f"{path}: {err}") from None
    print(sc.conditions_summary(build, raw, path, digest))
    out = Path(args.out) if args.out is not None else Path("build") / "scene-confirm" / path.stem
    out.mkdir(parents=True, exist_ok=True)
    written = _write_scene(out / "scene.json", build.problem)
    print(f"scene.json for the viewer: {out / 'scene.json'} ({written})")
    state = sc.confirmation_state(raw, path.parent, digest)
    if state == "not needed":
        print("written by a person: no confirmation needed")
        return EXIT_OK
    if state == "confirmed":
        print("already confirmed; nothing written")
        return EXIT_OK
    if not args.yes:
        print(f"not confirmed. If these conditions are right: {sc.confirm_command(path, by)} --yes")
        return EXIT_OK
    if not (sys.stdin.isatty() and sys.stdout.isatty()):  # no flag bypasses this
        raise UsageError(
            "--yes needs a person at an interactive terminal (stdin and stdout); nothing written"
        )
    short = digest.removeprefix("sha256:")[:8]
    try:
        typed = input(f"{by}: type the first 8 hex digits of the digest above to confirm: ")
    except EOFError:
        typed = ""
    if typed.strip().lower() != short:
        raise UsageError(f"typed {typed.strip()!r}, not the digest's {short!r}; nothing written")
    try:  # refused if the file (or its mesh) changed since it was printed
        block = sc.write_confirmation(path, by, digest=digest, raw=raw, via="terminal")
    except (ValueError, OSError) as err:  # the file is left as it was
        raise UsageError(f"{path}: {err}") from None
    print(f"confirmed by {block['by']} at {block['at']} ({block['digest']}), written to {path}")
    return EXIT_OK


def _preview_doc(build, raw: dict, digest: str, state: str) -> dict:
    """What `scene preview --json` reports besides the summary: the grid, every region's cells and
    nodes, each load's nodes (and a face power load's area), each support's nodes and a free
    body's lumped masses."""
    d, h = build.problem.domain, float(build.problem.settings.h_mm)
    shape = [int(n) for n in d.design.shape]
    origin = [float(o) for o in d.origin_mm]
    loads = {}
    for name, spec in raw["loads"].items():
        key = next(k for k in LOAD_KIND_NAMES if k in spec)
        region = spec.get("region")
        r = build.regions[region] if region is not None else None
        face_power = key == "power_W" and r is not None and r.face is not None
        loads[str(name)] = {
            "kind": LOAD_KIND_NAMES[key],
            "region": region,
            "nodes": build.load_nodes.get(str(name), 0),
            "area_mm2": int(r.cells.sum()) * h * h if face_power else None,
        }
        if key == "moment_Nmm":  # a couple sits on its parts' regions, not on one region
            loads[str(name)]["parts"] = [part["region"] for part in spec["parts"]]
    supports = [
        {
            "region": spec["region"],
            "nodes": build.support_nodes[i],  # the nodes it fixes or holds, a clamp's own
            "fix": list(spec["fix"]) if "fix" in spec else None,
            "temperature_K": float(spec["temperature_K"]) if "temperature_K" in spec else None,
        }
        for i, spec in enumerate(raw["supports"])
    ]
    return {
        "physics": build.physics,
        "author": build.provenance["author"],
        "digest": digest,
        "confirmation": state,
        "grid": {
            "shape": shape,
            "h_mm": h,
            "cells": math.prod(shape),
            "origin_mm": origin,
            "bounds_mm": [
                origin,
                [round(o + n * h, 9) for o, n in zip(origin, shape, strict=True)],
            ],
        },
        "regions": {
            name: {"cells": int(r.cells.sum()), "nodes": int(r.nodes.sum())}
            for name, r in build.regions.items()
        },
        "loads": loads,
        "supports": supports,
        "inertia_relief": _preview_relief(build, raw),
    }


def _preview_relief(build, raw: dict) -> dict | None:
    """A free body's lumped masses (region, grams, nodes) and their total, or None."""
    if "inertia_relief" not in raw:
        return None
    masses = [
        {
            "region": m["region"],
            "mass_g": float(m["mass_g"]),
            "nodes": int(build.regions[m["region"]].nodes.sum()),
        }
        for m in raw["inertia_relief"]["masses"]
    ]
    return {"masses": masses, "total_g": sum(m["mass_g"] for m in masses)}


def cmd_scene_preview(args) -> int:
    """Check a draft scene and write its scene.json, without optimising and without ever writing a
    confirmation: the conditions summary for a person, then with --json one JSON line
    (PREVIEW_SCHEMA) a program reads. A scene error exits 2, named by its field."""
    import yaml

    from trabec.problem import scene_confirm as sc
    from trabec.problem.scene import SceneError, build_scene, is_scene, parse_yaml

    path = Path(args.scene)
    try:  # one read, as in cmd_scene_confirm: the summary and the digest come from the same bytes
        raw = parse_yaml(path.read_text())
        if not is_scene(raw):
            raise ValueError(f"{path} is not a scene file (no schema: key)")
        overrides = {} if args.h is None else {"h_mm": args.h}
        build = build_scene({"name": path.stem} | raw, path.parent, **overrides)
        digest = sc.conditions_digest(raw, path.parent)
        state = sc.confirmation_state(raw, path.parent, digest)
    except (ValueError, OSError, yaml.YAMLError) as err:  # SceneError names the field
        with contextlib.suppress(OSError):  # an earlier revision's view must not outlive it
            (Path(args.out) / "scene.json").unlink(missing_ok=True)
        if not args.json:
            raise UsageError(f"{path}: {err}") from None
        field = err.field if isinstance(err, SceneError) else None
        error = {"field": field, "message": str(err)}
        print(json.dumps({"ok": False, "schema": PREVIEW_SCHEMA, "error": error}))
        return EXIT_USAGE
    summary = sc.conditions_summary(build, raw, path, digest)
    print(summary)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    written = _write_scene(out / "scene.json", build.problem)
    print(f"scene.json for the viewer: {out / 'scene.json'} ({written})")
    if args.json:
        doc = {"ok": True, "schema": PREVIEW_SCHEMA, "summary": summary,
               **_preview_doc(build, raw, digest, state),
               "scene_json": str(out / "scene.json"), "scene_json_status": written}  # fmt: skip
        print(json.dumps(doc, allow_nan=False))
    return EXIT_OK


SCENE_COMMANDS = {"confirm": cmd_scene_confirm, "preview": cmd_scene_preview}

COMMANDS = {
    ("p0", "run"): cmd_run,
    ("p0", "q4"): cmd_q4,
    ("p0", "profile"): cmd_profile,
    ("p05", "record"): cmd_p05_record,
    ("p05", "learn"): cmd_p05_learn,
}


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.group == "draft":
            return cmd_draft(args)
        if args.group == "edit":
            return cmd_edit(args)
        if args.group == "agent-bench":
            return cmd_agent_bench(args)
        if args.group == "from-photo":
            return cmd_from_photo(args)
        if args.group == "scene":
            return SCENE_COMMANDS[args.command](args)
        if args.group == "export":
            return cmd_export(args)
        if args.group == "studio":
            return cmd_studio(args)
        if args.group == "devices":
            return cmd_devices(args)
        if args.group == "modes":
            return cmd_modes(args)
        if args.threads is not None and args.threads < 1:
            raise UsageError(f"--threads must be at least 1, got {args.threads}")
        record = runtime.configure(threads=args.threads)
        if args.group == "p0":
            _check_device(args.device)
        if args.group == "mesh-error":
            return cmd_mesh_error(args, record)
        return COMMANDS[(args.group, args.command)](args, record)
    except UsageError as err:
        print(f"trabec: error: {err}", file=sys.stderr)
        return EXIT_USAGE
    except ValueError as err:  # a scene no person has confirmed: exit 2, say how
        from trabec.problem.scene_confirm import SceneUnconfirmed  # lazy: --help stays light

        if not isinstance(err, SceneUnconfirmed):
            raise
        print(f"trabec: error: {err}", file=sys.stderr)
        return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())
