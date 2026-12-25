"""Paired runs of a looser solver schedule against the default, judged by a committed rule.

    python tools/looser_solves.py run <rule.yaml> --out <dir>       # resumable: one JSON per pair
    python tools/looser_solves.py summary <rule.yaml> --out <dir> --json <result.json>

The rule file (experiments/looser_solves/rule.yaml) fixes the problems, starts, metrics and
thresholds and says what each means. `run --only-time` runs one pair from a start outside the grid
and prints its wall seconds only, to size the grid without seeing a result.
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from itertools import combinations
from multiprocessing import get_context
from pathlib import Path

import torch
import yaml
from scipy import stats

from trabec import runtime
from trabec.cli import code_version
from trabec.examples import load_problem
from trabec.surrogate.data import sha256
from trabec.topopt.optimize import (
    TOL_SCHEDULES,
    DesignRefused,
    FemEvaluator,
    OptConfig,
    OptSession,
    binarize,
    evaluate_binary,
)

ROOT = Path(__file__).resolve().parents[1]
UNIFORM = "uniform"
TIMING_SEED = 9001  # outside every grid


def solve_work(info: dict, cells: int, dofs: int) -> int:
    """PCG iterations x cells x dofs per node of one evaluation; the thermal and adjoint solves of
    a coupled physics have one dof per node."""
    solves = info.get("coupled") or {"elastic": info}
    return cells * sum(
        s["iters_sum"] * (dofs if name == "elastic" else 1) for name, s in solves.items()
    )


class CountedFem(FemEvaluator):
    """Adds up the work of every evaluation, the uniform design's (J0) included."""

    work = 0
    evaluations = 0

    def evaluate(self, rho, iteration):
        ev = super().evaluate(rho, iteration)
        self.work += solve_work(ev.info, int(self.active.sum()), self.F.shape[1])
        self.evaluations += 1
        return ev


def start(problem, seed: int | str) -> torch.Tensor | None:
    if seed == UNIFORM:
        return None
    gen = torch.Generator().manual_seed(seed)
    design = problem.domain.design
    x = torch.rand(design.shape, generator=gen, dtype=torch.float64)
    x = (2.0 * problem.settings.volume_fraction * x).clamp(0.0, 1.0)
    return torch.where(design, x, torch.zeros_like(x))


def one_run(problem, schedule: str, seed: int | str) -> tuple[dict, torch.Tensor]:
    p, tol = problem, TOL_SCHEDULES[schedule]
    ev = CountedFem(p.domain, p.basis, p.cases, p.settings, tol_schedule=tol.steps,
                    stop_tol=tol.stop_tol)  # fmt: skip
    scales = ev.scales  # solved outside the timed loop, alike for both schedules
    s = OptSession(p.domain, p.settings, ev, OptConfig(), start(p, seed), penalties=p.penalties)
    t0 = time.perf_counter()
    while s.iteration < s.cfg.max_iter and not s.converged:
        s.step()
    wall = time.perf_counter() - t0
    design = binarize(s.rho, p.domain, p.settings.volume_fraction)
    J, failure = None, None if s.converged else "unconverged: max_iter reached"
    if s.converged:
        try:
            final = evaluate_binary(design, p.domain, p.basis, p.cases, p.settings, scales=scales)
            J = float(final["overall"]["J"])
        except (DesignRefused, RuntimeError) as err:
            failure = f"{type(err).__name__}: {err}"
    tols = [r["info"]["tol"] for r in s.history]
    return {"J": J, "failure": failure, "work": ev.work, "evaluations": ev.evaluations,
            "steps": s.iteration, "converged_by": s.converged_by, "wall_s": wall,
            "steps_per_tol": {f"{t:g}": tols.count(t) for t in sorted(set(tols), reverse=True)},
            "J_grey_last": s.history[-1]["J"]}, design  # fmt: skip


def key(problem: dict, seed: int | str) -> str:
    return f"{Path(problem['file']).stem}_h{problem['h_mm']:g}_{seed}"


def pair(problem: dict, seed: int | str, arms: tuple[str, str], sha: str, out: Path) -> dict:
    record = runtime.configure(threads=1)
    p = load_problem(ROOT / problem["file"], h_mm=float(problem["h_mm"]))
    order = arms if seed == UNIFORM or seed % 2 else arms[::-1]
    doc = {"key": key(problem, seed), "problem": problem, "seed": seed, "order": list(order),
           "cells": int(p.domain.active.sum()), "rule_sha256": sha, "runtime": record,
           "code": code_version(), "runs": {}}  # fmt: skip
    cells = p.domain.design
    for arm in order:
        run, design = one_run(p, arm, seed)
        kept = design[cells].nonzero().flatten().tolist()  # the cut, for the IoUs
        doc["runs"][arm] = {**run, "kept": kept}
    path = out / f"{doc['key']}.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc))
    tmp.replace(path)
    return doc


def iou(a: list[int], b: list[int]) -> float:
    a, b = set(a), set(b)
    return len(a & b) / len(a | b)


def judge(docs: list[dict], base: str, cand: str, rule: dict) -> dict:
    """One problem's numbers and verdict from its random-start pairs."""
    pairs = [(d["runs"][base], d["runs"][cand]) for d in docs]
    ratios = [c["work"] / b["work"] for b, c in pairs]
    change = [c["J"] / b["J"] - 1 for b, c in pairs if b["J"] is not None and c["J"] is not None]
    mean = low = high = None
    if len(change) >= 2:
        mean = statistics.fmean(change)
        half = float(stats.t.ppf(0.975, len(change) - 1)) * statistics.stdev(change)
        low, high = (mean + s * half / math.sqrt(len(change)) for s in (-1, 1))
    failed = {a: sum(d["runs"][a]["J"] is None for d in docs) for a in (base, cand)}
    J0 = [b["J"] for b, _ in pairs if b["J"] is not None]
    sd = statistics.stdev(J0) / statistics.fmean(J0) if len(J0) > 1 else None
    if rule["max_J_change_upper"] != "start_sd":
        raise ValueError("the quality bound is the default runs' start-to-start sd")
    others = [iou(a["kept"], b["kept"]) for a, b in combinations([b for b, _ in pairs], 2)]
    option = bool(
        len(change) >= rule["min_pairs"]
        and statistics.median(ratios) <= rule["max_median_work_ratio"]
        and high <= sd
    )
    return {
        "starts": len(docs), "pairs_with_J": len(change),
        "work_ratio_median": statistics.median(ratios),
        "work_ratio_range": [min(ratios), max(ratios)],
        "wall_ratio_median": statistics.median(c["wall_s"] / b["wall_s"] for b, c in pairs),
        "J_change_mean": mean, "J_change_95": [low, high],
        "J_change_range": [min(change), max(change)] if change else None,
        "J_baseline_mean": statistics.fmean(J0) if J0 else None,
        "J_start_sd": sd,
        "upper_below_1_percent": None if high is None else high <= 0.01,
        "basin_changes": None if sd is None else sum(abs(c) > sd for c in change),
        "indicative_only": len(change) < rule["full_pairs"],
        "steps_median": {a: statistics.median(d["runs"][a]["steps"] for d in docs)
                         for a in (base, cand)},
        "failures": failed,
        "iou_median": statistics.median(iou(b["kept"], c["kept"]) for b, c in pairs),
        "iou_min": min(iou(b["kept"], c["kept"]) for b, c in pairs),
        "iou_between_baseline_starts": statistics.fmean(others) if others else None,
        "passes_option": option,
        "passes_default": option and failed[cand] - failed[base] <= rule["max_extra_failures"],
    }  # fmt: skip


def summarise(cfg: dict, docs: list[dict], sha: str) -> dict:
    """Every problem's verdict; refuses pairs of another rule file and an incomplete grid."""
    if any(d["rule_sha256"] != sha for d in docs):
        raise SystemExit("some pairs were run under another rule file")
    by = {d["key"]: d for d in docs}
    want = [key(p, s) for p in cfg["problems"] for s in [UNIFORM, *cfg["seeds"]]]
    missing = [k for k in want if k not in by]
    if missing:
        raise SystemExit(f"not run yet: {missing}")
    base, cand = cfg["baseline"], cfg["candidate"]
    drop = ("kept",)
    problems = {}
    for p in cfg["problems"]:
        random = [by[key(p, s)] for s in cfg["seeds"]]
        rows = {str(s): by[key(p, s)]["runs"] for s in [UNIFORM, *cfg["seeds"]]}
        u = rows[UNIFORM]
        problems[key(p, "")[:-1]] = {
            **judge(random, base, cand, cfg["rule"]),
            "uniform_start": {
                "work_ratio": u[cand]["work"] / u[base]["work"],
                "J_change": None if None in (u[cand]["J"], u[base]["J"])
                else u[cand]["J"] / u[base]["J"] - 1,
                "iou": iou(u[base]["kept"], u[cand]["kept"]),
            },
            "runs": {s: {a: {k: v for k, v in r.items() if k not in drop} for a, r in runs.items()}
                     for s, runs in rows.items()},
        }  # fmt: skip
    return {
        "rule_sha256": sha,
        "schedules": {a: {"steps": TOL_SCHEDULES[a].steps, "stop_tol": TOL_SCHEDULES[a].stop_tol}
                      for a in (base, cand)},
        "code": docs[0]["code"], "runtime": docs[0]["runtime"],
        "offer_as_option": all(p["passes_option"] for p in problems.values()),
        "recommend_as_default": all(p["passes_default"] for p in problems.values()),
        "problems": problems,
    }  # fmt: skip


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("stage", choices=("run", "summary"))
    ap.add_argument("rule", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--json", type=Path)
    ap.add_argument("--only-time", action="store_true")
    a = ap.parse_args()
    cfg, sha = yaml.safe_load(a.rule.read_text()), sha256(a.rule)
    arms = (cfg["baseline"], cfg["candidate"])
    a.out.mkdir(parents=True, exist_ok=True)
    if a.stage == "summary":
        doc = summarise(cfg, [json.loads(f.read_text()) for f in sorted(a.out.glob("*.json"))], sha)
        text = json.dumps(doc, indent=1)
        a.json.write_text(text + "\n") if a.json else print(text)
        return
    seeds = [TIMING_SEED] if a.only_time else [UNIFORM, *cfg["seeds"]]
    todo = [(p, s) for s in seeds for p in cfg["problems"]
            if not (a.out / f"{key(p, s)}.json").exists()]  # fmt: skip
    # before the workers start: they import scipy, whose OpenBLAS pool takes its size from the
    # environment then, so `configure` inside a worker is too late for it
    runtime.configure(threads=cfg["threads"])
    with ProcessPoolExecutor(cfg["jobs"], mp_context=get_context("spawn")) as pool:
        jobs = {pool.submit(pair, p, s, arms, sha, a.out): key(p, s) for p, s in todo}
        for job in as_completed(jobs):
            wall = sum(r["wall_s"] for r in job.result()["runs"].values())
            print(f"{jobs[job]} {wall:.0f} s", flush=True)


if __name__ == "__main__":
    main()
