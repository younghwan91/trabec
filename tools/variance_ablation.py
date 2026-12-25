"""Paired comparisons of objectives under an uncertain load direction, each pre-registered:
what the k * std term adds over k = 0 (experiments/ablation, the default) and whether knowing the
direction's spread beats two plain load cases (experiments/sigma_free).

    uv run python tools/variance_ablation.py pilot --out <dir>     # time only, excluded settings
    uv run python tools/variance_ablation.py run --out <dir>       # every design; resumable
    uv run python tools/variance_ablation.py judge --out <dir> --results docs/results/ablation
    uv run python tools/variance_ablation.py figure --results docs/results/ablation

    --prereg experiments/sigma_free/prereg.yaml   # the other study; its results: sigma_free.json
    uv run python tools/variance_ablation.py reuse --prereg <file> --out <dir> --recorded <dir>

`run` optimises every (problem, arm, sigma, seed) of the pre-registration in one
process of one thread per job, cuts it to 0/1, solves that design once in float64 with the void
removed and writes designs/<key>.json with its Gram matrix, from which the compliance under any
load direction is exact. A design already there under the same conditions is kept, so a stopped run
continues. `run` refuses a pre-registration that is not committed. `reuse`, before `run`, optimises
the check seeds of the pre-registration's `reuse` block again and takes the other recorded designs
only if every one of those comes out bit for bit as recorded.

`judge` reads those files and never optimises. Every arm sees the same held-out directions; seeds
pair the arms (the same random start field). A design that the evaluation refused, whose
optimisation hit the step bound or whose solve missed its tolerance is excluded with its pair and
counted per arm.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import statistics
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import yaml

from trabec import cli, runtime

ROOT = Path(__file__).resolve().parents[1]
PREREG = ROOT / "experiments" / "ablation" / "prereg.yaml"
METRICS = ("mean", "std", "J1", "J3", "cvar95")  # J<k> = mean + k std
STATUSES = ("ok", "refused", "unconverged", "solve_failed")
PREREG_KEYS = {
    "question", "disclosure", "problems", "arms", "seeds", "start", "optimiser",
    "evaluation", "metrics", "contrasts", "noise", "decision", "exclusions", "pilot", "cost",
}  # fmt: skip
OPTIONAL_KEYS = {"reuse"}
SIGMA_FREE = ("deterministic", "nominal_orthogonal", "nominal_orthogonal_shared")  # `cases` kinds


def load_prereg(path: Path = PREREG) -> dict:
    """The pre-registration, read strictly (ValueError on a missing or unknown top-level key)."""
    doc = yaml.safe_load(path.read_text())
    if set(doc) - OPTIONAL_KEYS != PREREG_KEYS:
        raise ValueError(f"{path}: keys differ: {sorted(set(doc) ^ PREREG_KEYS)}")
    return doc


def committed(path: Path) -> str:
    """The commit that last changed `path`; RuntimeError if it differs from what is committed."""

    def git(*a):
        return subprocess.run(
            ["git", "-C", str(path.parent), *a], capture_output=True, text=True, check=True
        ).stdout.strip()

    sha = git("log", "-1", "--format=%H", "--", path.name)
    if not sha or git("status", "--porcelain", "--", path.name):
        raise RuntimeError(f"{path} is not committed as it stands; commit it before running")
    return sha


def jobs_of(problems: dict, arms: dict, seeds) -> list[dict]:
    """Every design once, seed by seed (so a stopped run holds whole seeds). An arm that ignores
    sigma (`SIGMA_FREE`) is optimised once per seed; one with `problems` runs on those only."""
    out = []
    for seed in seeds:
        for problem, p in problems.items():
            for arm, spec in arms.items():
                if problem not in spec.get("problems", problems):
                    continue
                fixed = spec["cases"] in SIGMA_FREE
                for sigma in [0.0] if fixed else p["sigmas_deg"]:
                    key = f"{problem}_{arm}_s{sigma:g}_r{seed}"
                    out.append(
                        {"key": key, "problem": problem, "arm": arm, "sigma": float(sigma),
                         "seed": int(seed)}
                    )  # fmt: skip
    return out


def _args(spec: dict) -> SimpleNamespace:
    """The options the CLI's own helpers read."""
    return SimpleNamespace(
        problem=ROOT / spec["file"], h=spec["h_mm"], max_iter=None, device="cpu", dtype=None,
        precond="mg", threads=1, cut="plain", noise=None,
    )  # fmt: skip


def nominal_orthogonal_cases(cases, uniform=None):
    """Each direction-uncertain case replaced by two deterministic cases of half its weight: its
    nominal load, and a load of the same size at 90 degrees to it in the same plane. Sigma is not
    read. The optimiser divides every case by its own compliance on the uniform design; given that
    design's Gram matrix `uniform`, the weights undo this so that both loads are divided by the
    mean of their two compliances instead."""
    import torch

    from trabec.problem.spec import Case
    from trabec.topopt.robust import case_scales

    out = []
    for case in cases:
        d = case.direction
        if d is None:
            out.append(case)
            continue
        R = case.mean.shape[0]
        pair = []
        for label, t in (("nominal", d.theta0), ("orthogonal", d.theta0 + math.pi / 2)):
            mean = torch.zeros(R, dtype=torch.float64)
            mean[d.ix], mean[d.iy] = d.magnitude * math.cos(t), d.magnitude * math.sin(t)
            cov = torch.zeros(R, R, dtype=torch.float64)
            pair.append(Case(f"{case.name}@{label}", mean, cov, case.weight / 2.0))
        if uniform is not None:
            own = [float(v) for v in case_scales(uniform, pair)]
            shared = sum(own) / 2.0
            pair = [
                Case(c.name, c.mean, c.cov, c.weight * v / shared)
                for c, v in zip(pair, own, strict=True)
            ]
        out += pair
    return out


def _problem(args, arm: dict, sigma: float):
    """(problem, cases) that an arm optimises."""
    problem = cli._load(args, direction_sigma_deg=sigma, k=float(arm.get("k", 0.0)))
    cases = problem.cases
    if arm["cases"] == "three_directions":
        cases = cli.three_direction_cases(cases)
    elif arm["cases"] == "nominal_orthogonal":
        cases = nominal_orthogonal_cases(cases)
    elif arm["cases"] == "nominal_orthogonal_shared":
        from trabec.topopt.robust import uniform_gram

        s = problem.settings
        G = uniform_gram(problem.domain, problem.basis, s, s.volume_fraction)
        cases = nominal_orthogonal_cases(cases, G)
    return problem, cases


def optimise(job: dict, spec: dict, arm: dict, eval_sigma: float, out: Path) -> dict:
    """One design from its random start, saved as designs/<key>.pt and designs/<key>.json."""
    import torch

    from trabec.topopt.optimize import FemEvaluator

    runtime.configure(threads=1)
    args = _args(spec)
    problem, cases = _problem(args, arm, job["sigma"])
    conditions = {**cli._conditions(args, problem, cases), "eval_sigma": eval_sigma}
    path = out / "designs" / f"{job['key']}.json"
    if path.is_file():
        done = json.loads(path.read_text())
        if not cli._differences(done["conditions"], conditions):
            return done
        cli._say(f"{job['key']}: conditions changed, optimising again")

    domain, vf = problem.domain, problem.settings.volume_fraction
    gen = torch.Generator().manual_seed(job["seed"])
    # q4's independent start: U(0, 2 vf), clipped to 1; the same field for every arm of a seed
    x = 2.0 * vf * torch.rand(domain.design.shape, generator=gen, dtype=torch.float64)
    x = torch.where(domain.design, x.clamp(0.0, 1.0), torch.zeros_like(x))
    t0 = time.perf_counter()
    res, stopped_by = cli._optimize(problem, args, x, cases=cases, every=0)
    seconds = time.perf_counter() - t0
    judged = cli._load(args, direction_sigma_deg=eval_sigma)
    design, _ = cli._cut(problem, args, res.rho, vf, cases=judged.cases)
    # the last density with its Emin void: shows whether an effect was there before the 0/1 cut
    grey = FemEvaluator(
        problem.domain, problem.basis, judged.cases, judged.settings, warm_start=False,
        tol_schedule=((0, 1e-8),), scales=[1.0] * len(judged.cases),
    ).evaluate(res.rho, 0)  # fmt: skip
    record = {
        **job,
        **cli._result_meta(res),
        "stopped_by": stopped_by,
        "unconverged_steps": sum(not r["info"]["converged"] for r in res.history),
        "seconds_optimize": seconds,
        "gram_grey": grey.G.tolist() if grey.info["converged"] else None,
        "status": "ok" if res.converged else "unconverged",
        "reason": None if res.converged else f"no stop rule met in {len(res.history)} steps",
        "gram": None,
        "conditions": conditions,
    }
    try:
        final = cli._evaluate_binary(design, judged, args, what=job["key"])
        record.update(gram=final["gram"], volume_fraction=final["volume_fraction"],
                      removed=cli._removal(final), solver=final["solver"])  # fmt: skip
    except cli.Refused as err:
        record.update(status="refused", reason=str(err))
    except RuntimeError as err:  # the solve missed its tolerance: no number is reported
        record.update(status="solve_failed", reason=str(err))
    path.parent.mkdir(parents=True, exist_ok=True)
    torch.save(design, path.with_suffix(".pt"))
    cli._write(path, record)
    return record


def seeds_started(order: list[int], out: Path) -> list[int]:
    """The seeds of `order` that already have a design in `out`."""
    done = {int(p.stem.rsplit("_r", 1)[1]) for p in (out / "designs").glob("*.json")}
    return [s for s in order if s in done]


def admit(i: int, seed: int, plan: dict, started: list[int], elapsed: float) -> bool:
    """Whether the i-th seed of the plan runs: the minimum and a seed already begun always, a new
    one only while the clock allows."""
    return i < plan["minimum"] or seed in started or elapsed < plan["no_new_seed_after_s"]


def optimise_all(pre: dict, plan: dict, eval_sigmas: dict, out: Path, workers: int) -> list[dict]:
    """`optimise` of every job of the seeds `plan` admits, in `workers` spawned processes of one
    thread each. Jobs are handed out one at a time, so the clock is read when a seed's first job
    would really start. The clock counts from the first start, also over a stop and resume."""
    out.mkdir(parents=True, exist_ok=True)
    clock = out / "started_at.json"
    if not clock.is_file():
        cli._write(clock, {"unix": time.time()})
    t0 = json.loads(clock.read_text())["unix"]
    started, records = seeds_started(plan["order"], out), []

    def todo():
        for i, seed in enumerate(plan["order"]):
            if not admit(i, seed, plan, started, time.time() - t0):
                return
            yield from jobs_of(pre["problems"], pre["arms"], [seed])

    for r in _pooled(todo(), pre, eval_sigmas, out, workers):
        records.append(r)
        cli._say(
            f"[{len(records)}, {time.time() - t0:.0f} s] {r['key']}: {r['status']}, "
            f"{r['iterations']} steps, {r['seconds_optimize']:.0f} s"
        )
    return records


def _pooled(queue, pre: dict, eval_sigmas: dict, out: Path, workers: int):
    """Yields the `optimise` record of every job of the iterator `queue`, as each finishes."""
    import multiprocessing
    from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait

    running = set()
    ctx = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(max_workers=workers, mp_context=ctx) as pool:
        while True:
            while len(running) < workers and (j := next(queue, None)) is not None:
                p = j["problem"]
                args = (j, pre["problems"][p], pre["arms"][j["arm"]], eval_sigmas[p], out)
                running.add(pool.submit(optimise, *args))
            if not running:
                return
            finished, running = wait(running, return_when=FIRST_COMPLETED)
            for f in finished:
                yield f.result()


def same_design(a: Path, b: Path) -> bool:
    """Whether two saved designs (<key>.json beside <key>.pt) agree bit for bit: the 0/1 cells, the
    Gram matrices of the cut and the uncut density, the step count and the status."""
    import torch

    x, y = (json.loads(p.read_text()) for p in (a, b))
    fields = ("gram", "gram_grey", "iterations", "status")
    return all(x[f] == y[f] for f in fields) and torch.equal(
        torch.load(a.with_suffix(".pt")), torch.load(b.with_suffix(".pt"))
    )


def reuse(pre: dict, eval_sigmas: dict, out: Path, recorded: Path, workers: int) -> dict:
    """Optimise the check seeds of `pre["reuse"]` again and, only if every one equals its record
    under `recorded`, copy the arms' other recorded designs to `out`. A copy takes this code's
    conditions, which `optimise` compares, and names its origin in "reused_from". Any condition
    but the code digest and the evaluation sigma (the Gram matrix does not depend on it) must match,
    or ValueError."""
    import shutil

    rule = pre["reuse"]
    jobs = [
        j for j in jobs_of(pre["problems"], pre["arms"], pre["seeds"]["order"])
        if j["sigma"] in rule["arms"].get(j["arm"], ())
    ]  # fmt: skip
    old, new = recorded / "designs", out / "designs"
    check = [j for j in jobs if j["seed"] in rule["check_seeds"]]
    same = {
        r["key"]: same_design(old / f"{r['key']}.json", new / f"{r['key']}.json")
        for r in _pooled(iter(check), pre, eval_sigmas, out, workers)
    }
    result = {"checked": dict(sorted(same.items())), "reused": []}
    if all(same.values()):
        for j in jobs:
            if j in check:
                continue
            spec, name = pre["problems"][j["problem"]], f"{j['key']}.json"
            args = _args(spec)
            problem, cases = _problem(args, pre["arms"][j["arm"]], j["sigma"])
            now = {**cli._conditions(args, problem, cases), "eval_sigma": eval_sigmas[j["problem"]]}
            record = json.loads((old / name).read_text())
            differ = set(cli._differences(record["conditions"], now)) - {"code", "eval_sigma"}
            if differ:
                raise ValueError(f"{name}: recorded under other conditions: {sorted(differ)}")
            origin = {"code": record["conditions"]["code"], "key": j["key"]}
            shutil.copyfile((old / name).with_suffix(".pt"), (new / name).with_suffix(".pt"))
            cli._write(new / name, {**record, "conditions": now, "reused_from": origin})
            result["reused"].append(j["key"])
    cli._write(out / "reuse.json", result)
    return result


# judging (no optimisation)


def metrics_of(G, cases, scales, z) -> dict[str, float]:
    """Mean, population std, mean + k std (k = 1, 3) and CVaR95 (mean of the worst 5 %) of the
    whole objective's compliance sum_c w_c c_c / scale_c over the directions theta0 + sigma z,
    for a design with Gram matrix G. Only one case may be uncertain: with several, the std of
    their sum would not be the sum of stds that the optimiser uses."""
    import torch

    from trabec.topopt.robust import case_moments

    if sum(c.direction is not None for c in cases) != 1:
        raise ValueError("metrics_of needs exactly one direction-uncertain case")
    total = torch.zeros_like(z)
    for case, scale in zip(cases, scales, strict=True):
        d = case.direction
        if d is None:
            total += case.weight * float(case_moments(G, case)[0]) / scale
            continue
        t = d.theta0 + d.sigma * z
        c, s = torch.cos(t), torch.sin(t)
        quad = G[d.ix, d.ix] * c * c + 2 * G[d.ix, d.iy] * c * s + G[d.iy, d.iy] * s * s
        total += case.weight * d.magnitude**2 * quad / scale
    mean, std = float(total.mean()), float(total.std(correction=0))
    worst = torch.topk(total, max(1, round(0.05 * total.numel()))).values
    return {
        "mean": mean, "std": std, "J1": mean + std, "J3": mean + 3 * std,
        "cvar95": float(worst.mean()),
    }  # fmt: skip


def paired(arm: dict[int, float], base: dict[int, float], against: float = 0.0) -> dict:
    """Arm minus base over the seeds both have, in units of the base's mean: the mean difference,
    its 95 % paired t interval and two-sided p (of a mean difference of `against`), how many seeds
    went down, and the run-to-run spread (the larger stdev of the two arms, as in q4)."""
    from scipy import stats

    seeds = sorted(set(arm) & set(base))
    if len(seeds) < 3:
        return {"pairs": len(seeds)}
    b = statistics.fmean(base[s] for s in seeds)
    d = [(arm[s] - base[s]) / b for s in seeds]
    m, se = statistics.fmean(d), statistics.stdev(d) / math.sqrt(len(d))
    half = float(stats.t.ppf(0.975, len(d) - 1)) * se
    off = abs(m - against)
    p = float(2 * stats.t.sf(off / se, len(d) - 1)) if se > 0 else float(off == 0)
    spread = max(statistics.stdev([v[s] for s in seeds]) for v in (arm, base)) / b
    return {
        "pairs": len(d), "diff": m, "ci95": [m - half, m + half], "p": p,
        "seeds_lower": sum(v < 0 for v in d), "run_to_run": spread, "diffs": d,
    }  # fmt: skip


def holm(ps: list[float]) -> list[float]:
    """Holm-adjusted p values, in the order given."""
    order = sorted(range(len(ps)), key=ps.__getitem__)
    out, running = [0.0] * len(ps), 0.0
    for rank, i in enumerate(order):
        running = max(running, min(1.0, (len(ps) - rank) * ps[i]))
        out[i] = running
    return out


def cell_verdict(c: dict, margin: float, min_pairs: int, alpha: float = 0.05) -> str:
    """The pre-registered reading of one contrast on CVaR95 (a negative difference is better)."""
    if c["pairs"] < min_pairs:
        return "undecided"
    if c["p_holm"] < alpha:
        if c["diff"] > 0:
            return "worse"
        return "useful" if -c["diff"] >= margin else "small"
    return "null" if -c["ci95"][0] < margin else "undecided"


def arm_verdict(cells: list[str]) -> str:
    """The headline of one k over its (problem, sigma) cells."""
    n = len(cells)
    if 2 * cells.count("useful") >= n and "worse" not in cells:
        return "useful"
    if "useful" not in cells and 3 * (cells.count("null") + cells.count("worse")) >= 2 * n:
        return "nothing useful here"
    return "mixed"


def margin_verdict(cs: list[dict], margin: float, min_pairs: int, alpha: float = 0.05) -> str:
    """The reading of one condition from its contrasts, one per primary metric, when the question is
    whether the arm is worse than the base by more than `margin` (`p_holm`: against +margin)."""
    if any(c["pairs"] < min_pairs for c in cs):
        return "undecided"
    if all(c["ci95"][0] > margin and c["p_holm"] < alpha for c in cs):
        return "kept"
    if all(-margin < c["ci95"][0] and c["ci95"][1] < margin for c in cs):
        return "inside"
    return "undecided"


def margin_headline(cells: dict[str, str]) -> str:
    """The claim "the base is better" over all its conditions."""
    if all(v == "inside" for v in cells.values()):
        return "withdrawn"
    kept = [k for k, v in cells.items() if v == "kept"]
    return "kept for " + ", ".join(kept) if kept else "undecided"


def judge(pre: dict, records: dict[str, dict]) -> dict:
    """Counts, per-arm metrics, contrasts and verdicts of the finished designs."""
    import torch

    ev, arms, dec = pre["evaluation"], pre["arms"], pre["decision"]
    within = dec.get("kind") == "within_margin"
    against = dec["margin"] if within else 0.0
    seeds = sorted({r["seed"] for r in records.values()})
    gen = torch.Generator().manual_seed(ev["held_out_seed"])
    z = torch.randn(ev["samples"], generator=gen, dtype=torch.float64)
    counts, designs, cells = {}, [], {}
    for problem, spec in pre["problems"].items():
        args = _args(spec)
        grams: dict = {}
        counts[problem] = {}
        for arm in arms:
            mine = [r for r in records.values() if (r["problem"], r["arm"]) == (problem, arm)]
            counts[problem][arm] = {s: sum(r["status"] == s for r in mine) for s in STATUSES}
        for sigma in spec["sigmas_deg"]:
            held = cli._held(args, sigma, grams)
            values: dict[str, dict] = {"binary": {}, "grey": {}}
            for arm, a in arms.items():
                if problem not in a.get("problems", pre["problems"]):
                    continue
                own = 0.0 if a["cases"] in SIGMA_FREE else sigma
                for seed in seeds:
                    r = records[f"{problem}_{arm}_s{own:g}_r{seed}"]
                    if r["status"] != "ok":
                        continue
                    for kind, field in (("binary", "gram"), ("grey", "gram_grey")):
                        if r[field] is None:
                            continue
                        G = torch.tensor(r[field], dtype=torch.float64)
                        m = metrics_of(G, held.cases, held.scales, z)
                        values[kind].setdefault(arm, {})[seed] = m
                        if kind == "binary":
                            row = {"problem": problem, "sigma": sigma, "arm": arm, "seed": seed}
                            designs.append({**row, **m})

            def series(kind, arm, metric, values=values):
                return {s: m[metric] for s, m in values[kind].get(arm, {}).items()}

            cell = {
                "arms": {
                    arm: {
                        m: {"mean": statistics.fmean(v), "sd": statistics.stdev(v)}
                        for m in METRICS
                        if len(v := list(series("binary", arm, m).values())) > 1
                    }
                    for arm in arms
                },
            }
            for kind in ("binary", "grey"):
                cell["contrasts" if kind == "binary" else "contrasts_grey"] = {
                    f"{a} - {b}": {
                        m: paired(series(kind, a, m), series(kind, b, m), against) for m in METRICS
                    }
                    for a, b in pre["contrasts"]["primary"] + pre["contrasts"]["secondary"]
                }
            cells[f"{problem} s{sigma:g}"] = cell

    names = [f"{a} - {b}" for a, b in pre["contrasts"]["primary"]]
    for metric in METRICS:  # one Holm family per metric: every primary contrast of every cell
        family = [
            c["contrasts"][n][metric]
            for n in names
            for c in cells.values()
            if "p" in c["contrasts"][n][metric]
        ]
        for c, p in zip(family, holm([c["p"] for c in family]), strict=True):
            c["p_holm"] = p
    verdicts = {}
    for n in names:
        if within:
            by_cell = {
                label: margin_verdict(
                    [c["contrasts"][n][m] for m in pre["metrics"]["primary"]],
                    dec["margin"], dec["min_pairs"],
                )
                for label, c in cells.items()
            }  # fmt: skip
            verdicts[n] = {"cells": by_cell, "headline": margin_headline(by_cell)}
            continue
        by_cell = {
            label: cell_verdict(c["contrasts"][n]["cvar95"], dec["margin"], dec["min_pairs"])
            for label, c in cells.items()
        }
        verdicts[n] = {"cells": by_cell, "headline": arm_verdict(list(by_cell.values()))}
    out = {"counts": counts, "verdicts": verdicts, "cells": cells, "designs": designs}
    return {"p_against": against, **out} if within else out


# commands


def _results(a) -> Path:
    """The results file, named after the pre-registration's folder."""
    return a.results / f"{a.prereg.resolve().parent.name}.json"


def _eval_sigmas(pre: dict) -> dict:
    return {k: max(v["sigmas_deg"]) for k, v in pre["problems"].items()}


def cmd_reuse(a) -> int:
    pre = load_prereg(a.prereg)
    committed(a.prereg)
    result = reuse(pre, _eval_sigmas(pre), a.out, a.recorded, a.jobs)
    print(json.dumps(result))
    return 0


def cmd_pilot(a) -> int:
    pre = load_prereg(a.prereg)
    p = pre["pilot"]
    sigma = p["sigma_deg"]
    problems = {k: {**v, "sigmas_deg": [sigma]} for k, v in pre["problems"].items()}
    plan = {"order": p["seeds"], "minimum": len(p["seeds"]), "no_new_seed_after_s": 0}
    t0 = time.perf_counter()
    eval_sigmas = dict.fromkeys(problems, sigma)
    rs = optimise_all({**pre, "problems": problems}, plan, eval_sigmas, a.out, a.jobs)
    cost = {k: [r["seconds_optimize"] for r in rs if r["problem"] == k] for k in pre["problems"]}
    print(json.dumps({"seconds": time.perf_counter() - t0, "optimize": cost}))
    return 0


def cmd_run(a) -> int:
    pre = load_prereg(a.prereg)
    record = {"prereg_commit": committed(a.prereg), "code": cli.code_version(), "jobs": a.jobs}
    t0 = time.perf_counter()
    optimise_all(pre, pre["seeds"], _eval_sigmas(pre), a.out, a.jobs)
    record.update(seconds=time.perf_counter() - t0, runtime=runtime.record())
    cli._write(a.out / "run.json", record)
    return 0


def cmd_judge(a) -> int:
    pre = load_prereg(a.prereg)
    seeds = seeds_started(pre["seeds"]["order"], a.out)
    jobs = jobs_of(pre["problems"], pre["arms"], seeds)
    records = {
        j["key"]: json.loads((a.out / "designs" / f"{j['key']}.json").read_text()) for j in jobs
    }
    keep = ("key", "problem", "arm", "sigma", "seed", "status", "reason", "iterations",
            "converged_by", "unconverged_steps", "seconds_optimize", "volume_fraction", "removed",
            "gram", "gram_grey")  # fmt: skip
    checked = a.out / "reuse.json"
    doc = {
        "prereg": str(a.prereg.resolve().relative_to(ROOT)),
        "prereg_sha256": hashlib.sha256(a.prereg.read_bytes()).hexdigest(),
        "run": json.loads((a.out / "run.json").read_text()),
        "code": sorted({r["conditions"]["code"] for r in records.values()}),
        "seeds": seeds,
        **({"reuse": json.loads(checked.read_text())} if checked.is_file() else {}),
        **judge(pre, records),
        "runs": [{k: r.get(k) for k in keep} for r in records.values()],
    }
    cli._write(_results(a), doc)
    print(json.dumps({"counts": doc["counts"], "verdicts": doc["verdicts"]}, indent=1))
    return 0


FIGURE_ARMS = (  # contrast, label, colour (Okabe-Ito), marker
    ("k1 - k0", "k = 1", "#0072B2", "o"),
    ("k3 - k0", "k = 3", "#D55E00", "s"),
    ("three_directions - k0", "three fixed directions", "#7F7F7F", "D"),
)
FIGURE_METRICS = (
    ("mean", "Mean compliance"),
    ("std", "Std of compliance"),
    ("cvar95", "Mean of the worst 5 % (CVaR95)"),
)


def draw(doc: dict, margin: float, path: Path) -> None:
    """Change against k = 0 per cell, with 95 % paired intervals; mean, std and tail apart."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    cells = list(doc["cells"])
    fig, axes = plt.subplots(1, 3, figsize=(12, 5.2), sharey=True, layout="constrained")
    for ax, (metric, title) in zip(axes, FIGURE_METRICS, strict=True):
        ax.axvline(0, color="#333333", lw=1)
        if metric == "cvar95":
            ax.axvspan(-100 * margin, 0, color="#EEEEEE", zorder=0)
        for j, (name, label, colour, marker) in enumerate(FIGURE_ARMS):
            for i, cell in enumerate(cells):
                c = doc["cells"][cell]["contrasts"][name][metric]
                if "diff" not in c:
                    continue
                lo, hi = (100 * v for v in c["ci95"])
                y = i + (j - 1) * 0.24
                ax.plot([lo, hi], [y, y], color=colour, lw=2, solid_capstyle="round")
                ax.plot(100 * c["diff"], y, marker, color=colour, ms=7, mec="white",
                        label=label if i == 0 else None)  # fmt: skip
        ax.set_title(title, fontsize=11, loc="left")
        ax.set_xlabel("change against k = 0 (%), left is better")
        ax.grid(axis="x", color="#DDDDDD", lw=0.6)
        ax.set_axisbelow(True)
        ax.spines[["top", "right", "left"]].set_visible(False)
        ax.tick_params(axis="y", length=0)
    named = [c.replace("_", " ").replace(" s", "\nσ = ") + "°" for c in cells]
    axes[0].set_yticks(range(len(cells)), named)
    axes[0].invert_yaxis()
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="outside upper left", ncols=3, frameon=False)
    fig.savefig(path, dpi=130)
    plt.close(fig)


def cmd_figure(a) -> int:
    doc = json.loads((a.results / "ablation.json").read_text())
    draw(doc, load_prereg(PREREG)["decision"]["margin"], a.results / "ablation.png")
    return 0


COMMANDS = (
    ("pilot", cmd_pilot),
    ("reuse", cmd_reuse),
    ("run", cmd_run),
    ("judge", cmd_judge),
    ("figure", cmd_figure),
)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="command", required=True)
    for name, fn in COMMANDS:
        p = sub.add_parser(name)
        p.set_defaults(fn=fn)
        if name != "figure":  # the figure is the ablation's
            p.add_argument("--prereg", type=Path, default=PREREG, help="which study")
            p.add_argument("--out", type=Path, required=True, help="folder of the designs")
        if name in ("judge", "figure"):
            p.add_argument("--results", type=Path, required=True, help="folder of ablation.json")
        else:
            if name == "reuse":
                p.add_argument("--recorded", type=Path, required=True, help="an earlier --out")
            p.add_argument("--jobs", type=int, default=5, help="processes of one thread each")
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
