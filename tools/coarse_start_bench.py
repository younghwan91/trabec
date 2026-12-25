"""Does a coarse-to-fine start save solver work without a worse design? Cold vs coarse, paired.

    uv run python tools/coarse_start_bench.py --out build/coarse_start --jobs 3

Both sides are the default optimisation (`OptConfig()`, default `FemEvaluator`, float64); the
coarse side does `COARSE_STEPS` steps at twice the voxel edge first, carries its design variables
over (`prolong_design`) and enters the fine run at the beta stage it reached (beta 4), with the
cold run's J0 and case scales, as the "coarse-to-fine" entry of `trabec.hybrid.baselines` does.
Pair r starts both sides from independent random design variables
U(0, 2 vf) clipped to 1, seed 1000 + r (q4's independent starts); the coarse side draws its own on
the coarse grid. One more pair per problem starts from the uniform design, as `p0 run` does; it is
reported next to the verdict, never in it.

CRITERION, fixed before any evaluation run (committed with this script), per problem over the
random pairs:

* cost: the median over pairs of work(coarse) / work(cold) is at most 0.7;
* quality: mean J(coarse) - mean J(cold) is at most the sample standard deviation of J(cold);
* validity: every coarse run converges and its 0/1 design is accepted wherever the cold run's is,
  and at least 3 pairs have both sides valid.

A coarse start is worth recommending only if every problem meets all three. Nothing (steps, stage,
tolerances) is changed after seeing these numbers.

work: PCG iterations summed over right-hand sides, times dofs per node, times grid cells, counted
at the solver over the whole optimisation: the case scales solve and the J0 evaluation of either
grid included, the final check excluded. It does not depend on the machine's load. J: the robust
objective of the 0/1 design with the void removed, solved again in float64 at tol 1e-8 with the
fine grid's case scales (`evaluate_binary`). Seconds are secondary: other jobs share the machine,
so each pair runs back to back in one single-threaded process, the first side alternating with r;
CPU seconds are recorded next to wall seconds.

Finished pairs are kept in --out and not run again.
"""

from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import statistics
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# (problem, h in mm, random pairs): fixed before any run, more where a run is cheap
PROBLEMS = (("cantilever", 2.5, 5), ("wall_bracket", 2.5, 3), ("heated_bracket", 1.5, 3))
COARSE_STEPS = 80
MAX_COST_RATIO = 0.7
MIN_PAIRS = 3
SEED0 = 1000


def verdict(pairs: list[dict]) -> dict:
    """The criterion on one problem's random pairs ({"cold": side, "coarse": side}, a side holding
    "work", "J" (None if refused) and "converged")."""

    def valid(side: dict) -> bool:
        return side["converged"] and side["J"] is not None

    both = [p for p in pairs if valid(p["cold"]) and valid(p["coarse"])]
    lost = sum(valid(p["cold"]) and not valid(p["coarse"]) for p in pairs)
    out = {"pairs": len(pairs), "valid_pairs": len(both), "coarse_only_failures": lost}
    if len(both) < MIN_PAIRS:
        return {**out, "pass": False, "reason": f"fewer than {MIN_PAIRS} valid pairs"}
    ratios = [p["coarse"]["work"] / p["cold"]["work"] for p in both]
    cold, coarse = ([p[side]["J"] for p in both] for side in ("cold", "coarse"))
    mean, spread = statistics.mean(cold), statistics.stdev(cold)
    worse = statistics.mean(coarse) - mean
    out |= {
        "cost_ratio_median": statistics.median(ratios),
        "cost_ratio_range": [min(ratios), max(ratios)],
        "J_cold_mean": mean,
        "J_cold_stdev": spread,
        "J_coarse_mean": statistics.mean(coarse),
        "J_coarse_stdev": statistics.stdev(coarse),
        "J_change": worse / mean,
        "J_spread_allowed": spread / mean,
        "cost_ok": statistics.median(ratios) <= MAX_COST_RATIO,
        "quality_ok": worse <= spread,
        "valid_ok": lost == 0,
    }
    return {**out, "pass": out["cost_ok"] and out["quality_ok"] and out["valid_ok"]}


def _count_solves() -> dict:
    """Wrap `solve` where the optimiser, the scales and the coupled physics call it."""
    import trabec.physics.thermoelastic as coupled
    import trabec.topopt.optimize as opt
    import trabec.topopt.robust as robust

    total, real = {"work": 0.0}, opt.solve

    def counted(E, F, *args, **kwargs):
        r = real(E, F, *args, **kwargs)
        total["work"] += float(r.iters.sum()) * F.shape[1] * E.numel()
        return r

    for module in (opt, robust, coupled):
        if module.solve is not real:
            raise RuntimeError(f"{module.__name__} solves through another function")
        module.solve = counted
    return total


def run_pair(name: str, h: float, seed: int | None, out: str) -> str:
    """One pair (seed None: the uniform start), written to <out>/<key>.json; its key."""
    import torch

    from trabec import runtime
    from trabec.examples import load_problem
    from trabec.topopt.optimize import (
        DesignRefused,
        FemEvaluator,
        OptConfig,
        OptSession,
        binarize,
        evaluate_binary,
        prolong_design,
    )

    key = f"{name}_{'uniform' if seed is None else seed}"
    path = Path(out) / f"{key}.json"
    if path.is_file():
        return key
    record = runtime.configure(threads=1)
    total = _count_solves()
    opt = OptConfig()

    def problem_at(h_mm):
        return load_problem(ROOT / "problems" / f"{name}.yaml", h_mm=h_mm)

    def evaluator(p):
        return FemEvaluator(p.domain, p.basis, p.cases, p.settings)

    def start(p):
        if seed is None:
            return None
        gen = torch.Generator().manual_seed(seed)
        x = torch.rand(p.domain.design.shape, generator=gen, dtype=torch.float64)
        x = (2.0 * p.settings.volume_fraction * x).clamp(max=1.0)
        return torch.where(p.domain.design, x, 0.0)

    fine, coarse = problem_at(h), problem_at(2.0 * h)
    order = ["cold", "coarse"] if seed is None or seed % 2 == 0 else ["coarse", "cold"]
    pair: dict = {"problem": name, "h_mm": h, "seed": seed, "order": order, "runtime": record,
                  "grid": list(fine.domain.design.shape)}  # fmt: skip
    designs = {}
    for side in order:
        total["work"] = 0.0
        wall, cpu = time.perf_counter(), time.process_time()
        ev, extra = evaluator(fine), {}
        args = {"x_init": start(fine)}
        if side == "coarse":
            first = OptSession(coarse.domain, coarse.settings, evaluator(coarse), opt,
                               start(coarse), penalties=coarse.penalties)  # fmt: skip
            while first.iteration < COARSE_STEPS and not first.converged:
                first.step()
            extra = {
                "coarse_steps": first.iteration,
                "coarse_work": total["work"],
                "coarse_wall_s": time.perf_counter() - wall,
            }
            args = {
                "x_init": prolong_design(first.x, coarse.domain, fine.domain),
                "beta_start": [b for at, b in opt.beta_schedule if at <= first.iteration][-1],
                "J0": _cold_J0(fine, ev, opt),
            }
        s = OptSession(fine.domain, fine.settings, ev, opt, penalties=fine.penalties, **args)
        while s.iteration < opt.max_iter and not s.converged:
            s.step()
        row = {
            "work": total["work"],
            "wall_s": time.perf_counter() - wall,
            "cpu_s": time.process_time() - cpu,
            "fine_steps": s.iteration,
            "converged": s.converged,
            "converged_by": s.converged_by,
            "J0": s.history[0]["J0"],
            "J_opt_last": s.history[-1]["J"],
            **extra,
        }
        designs[side] = binarize(s.rho, fine.domain, fine.settings.volume_fraction)
        try:
            final = evaluate_binary(designs[side], fine.domain, fine.basis, fine.cases,
                                    fine.settings, scales=ev.scales)  # fmt: skip
            row["J"], row["volume_fraction"] = final["overall"]["J"], final["volume_fraction"]
        except (DesignRefused, RuntimeError) as err:
            row["J"], row["refused"] = None, f"{type(err).__name__}: {err}"
        pair[side] = row
        print(key, side, json.dumps(row), flush=True)
    torch.save(designs, path.with_suffix(".pt"))
    pair["iou"] = _iou(designs["cold"], designs["coarse"], fine.domain.design)
    path.write_text(json.dumps(pair, indent=1) + "\n")
    return key


def _cold_J0(p, ev, opt) -> float:
    """A cold run's J0: the uniform design at the first beta and schedule step 0. The warm-start
    guesses are cleared afterwards, so the first step solves cold."""
    import torch

    from trabec.topopt.density import physical_density

    uniform = torch.where(p.domain.design, p.settings.volume_fraction, 0.0).to(torch.float64)
    radius = max(opt.radius_mm, 2.0 * p.domain.h_mm)  # as OptSession
    with torch.no_grad():
        rho = physical_density(uniform, p.domain, radius, opt.beta_schedule[0][1])
    J0 = float(ev.evaluate(rho, 0).J)
    ev.u = ev.theta = ev.lam = None
    return J0


def _iou(a, b, design) -> float:
    a, b = a[design], b[design]
    return float((a & b).sum()) / float((a | b).sum())


def summarise(out: Path) -> dict:
    """The verdicts of every problem, the pairs, and the IoU between cold runs of different seeds
    (how far apart two cold starts already are)."""
    import torch

    from trabec.examples import load_problem

    problems = {}
    for name, h, n in PROBLEMS:
        seeds = [SEED0 + r for r in range(n)]
        pairs = [json.loads((out / f"{name}_{s}.json").read_text()) for s in seeds]
        colds = [torch.load(out / f"{name}_{s}.pt")["cold"] for s in seeds]
        design = load_problem(ROOT / "problems" / f"{name}.yaml", h_mm=h).domain.design
        between = [_iou(a, b, design) for i, a in enumerate(colds) for b in colds[:i]]
        problems[name] = {
            "h_mm": h,
            "verdict": verdict(pairs),
            "iou_median": statistics.median(p["iou"] for p in pairs),
            "iou_between_cold_starts_median": statistics.median(between),
            "wall_ratio_median": _ratio(pairs, "wall_s"),
            "cpu_ratio_median": _ratio(pairs, "cpu_s"),
            "pairs": pairs,
            "uniform_start": json.loads((out / f"{name}_uniform.json").read_text()),
        }
    return {
        "criterion": {"max_cost_ratio": MAX_COST_RATIO, "min_pairs": MIN_PAIRS,
                      "text": __doc__.split("CRITERION")[1].split("work: PCG")[0].strip()},
        "recommend": all(p["verdict"]["pass"] for p in problems.values()),
        "problems": problems,
    }  # fmt: skip


def _ratio(pairs: list[dict], key: str) -> float:
    return statistics.median(p["coarse"][key] / p["cold"][key] for p in pairs)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--jobs", type=int, default=1, help="one-thread processes")
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    rounds = range(max(n for _, _, n in PROBLEMS))
    jobs = [(p, h, SEED0 + r, str(a.out)) for r in rounds for p, h, n in PROBLEMS if r < n]
    jobs += [(p, h, None, str(a.out)) for p, h, _ in PROBLEMS]
    # one pair per process: the solve wrapper and the allocator start fresh
    spawn = mp.get_context("spawn")
    with ProcessPoolExecutor(a.jobs, mp_context=spawn, max_tasks_per_child=1) as pool:
        for done in [pool.submit(run_pair, *j) for j in jobs]:
            print("done", done.result(), flush=True)
    result = summarise(a.out)
    (a.out / "coarse_start.json").write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps({n: p["verdict"] for n, p in result["problems"].items()}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
