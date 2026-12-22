"""Direct measurement: FEM-only baseline against the hybrid loop with a trained surrogate.

Not the P0.5 falsifier and never its verdict: a wall-time comparison on a few held-out variants of
one problem, with every setting and the meaning of "faster" fixed in a committed yaml before the
timed runs (experiments/direct/*.yaml).

    python tools/direct_measure.py record <config.yaml> --out <dir> --jobs 8
    python tools/direct_measure.py train  <config.yaml> --data <dir> --out <dir>
    python tools/direct_measure.py calibrate <config.yaml> --model <pt> --out <dir> --jobs 8
    python tools/direct_measure.py time   <config.yaml> --model <pt> --out <dir> [--only <key>]
    python tools/direct_measure.py summary <config.yaml> --runs <dir>... --out <json>

record: tuned FEM trajectories of the training variants, refused unless they are disjoint from
the timed variants and from the P0.5 prereg's (`trabec.surrogate.data.check_disjoint`).
calibrate: the hybrid's warm-up and cadence, on training variants only (`choose`).
time: per timed variant, `repeats` rounds; each round runs the hybrid loop, then every baseline
family member of the config, one after the other in this process with the same thread count.

Wall time of a FEM-only run is the sum of its steps' wall seconds (coarse stage included). Wall
time of the hybrid is the whole call: every FEM solve, every ensemble call and the loop itself.
The per-case scales solve and the final quality check are outside both. Every design is judged by
the same FEM check: cut to 0/1, void removed, tol 1e-8, at the same per-case scales.
"""

from __future__ import annotations

import argparse
import json
import statistics
import time
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path

import yaml

from trabec import runtime
from trabec.examples import load_problem
from trabec.hybrid import baselines as bl
from trabec.hybrid.cost import WorkModel
from trabec.hybrid.loop import HybridConfig, run_hybrid
from trabec.hybrid.verdict import Variant, load_prereg
from trabec.surrogate.data import record_trajectories, sha256
from trabec.surrogate.tiny import load_ensemble, train_tiny
from trabec.topopt.optimize import FemEvaluator, OptConfig

ROOT = Path(__file__).resolve().parents[1]
FAMILY = {b.name: b for b in bl.BASELINE_FAMILY}


def variants(cfg: dict, name: str) -> list[Variant]:
    """cfg[name] is a list of [direction_sigma_deg, volume_fraction] pairs."""
    stem = Path(cfg["problem"]).stem
    return [
        Variant(f"{stem}/h{cfg['h_mm']:g}/sigma{s:g}/vf{vf:g}", Path(cfg["problem"]),
                {"h_mm": float(cfg["h_mm"]), "direction_sigma_deg": float(s),
                 "volume_fraction": float(vf)}, "training")
        for s, vf in cfg[name]
    ]  # fmt: skip


def free_model(threads: int) -> WorkModel:
    """Charges nothing: this tool measures wall time, but the baseline code wants a model."""
    return WorkModel("unpriced", "mg", threads, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)


def time_baseline(v: Variant, name: str, threads: int) -> dict:
    h, spec = v.overrides["h_mm"], FAMILY[name]
    work = {bl.work_key(spec.precond, x): free_model(threads) for x in (h, h * spec.coarse_factor)}

    def at(h_mm: float):
        return load_problem(ROOT / v.problem, **{**v.overrides, "h_mm": h_mm})

    try:  # no checkpoints: the quality check runs once, after the stop
        r = bl.run_baseline(at, h, spec, OptConfig(), work, checkpoint_every=10**9)
    except bl.BaselineInfeasible as err:
        return {"method": name, "infeasible": str(err)}
    rows = r.coarse_rows + r.rows
    return {"method": name, "wall_s": sum(x["seconds_total"] for x in rows), "steps": len(rows),
            "fem_solves": r.cost.n_fem, "converged": r.converged_at is not None,
            "J_fem_check": r.final_J_bin, "J_last": r.rows[-1]["J"],
            "solve_share": sum(x["seconds"]["solve"] for x in rows)
            / sum(x["seconds_total"] for x in rows)}  # fmt: skip


def time_hybrid(v: Variant, model: Path, cfg: dict, threads: int) -> dict:
    p = load_problem(ROOT / v.problem, **v.overrides)
    ens = load_ensemble(model).bind(p)
    fem = FemEvaluator(p.domain, p.basis, p.cases, p.settings, precond="mg",
                       tol_schedule=FAMILY[cfg["hybrid"]["fem"]].tol_schedule)  # fmt: skip
    scales = fem.scales
    loop = {k: x for k, x in cfg["hybrid"].items() if k != "fem"}
    t0 = time.perf_counter()
    r = run_hybrid(p, fem, ens, HybridConfig(**loop), OptConfig(), free_model(threads))
    wall = time.perf_counter() - t0
    _, J = bl._quality(r.rho, p, scales)
    checks = [x["info"]["cos_check"] for x in r.rows if x["info"]["fem_called"]]
    return {"method": "hybrid", "wall_s": wall, "steps": len(r.rows), "fem_solves": r.cost.n_fem,
            "converged": r.finished, "unfinished_reason": r.unfinished_reason,
            "J_fem_check": J, "J_last": r.rows[-1]["J"], "triggers": r.triggers,
            "finishing_from": r.finishing_from, "cos_check_median": statistics.median(checks),
            "cos_check_min": min(checks), "cos_checks": checks,
            "surrogate_s": sum(x["info"].get("inference_seconds", 0.0)
                               or x["info"].get("surrogate_info", {}).get("inference_seconds", 0.0)
                               for x in r.rows)}  # fmt: skip


def compare(runs: list[dict], tol: float) -> dict:
    """One variant's verdict from its timed runs (every repeat of every method).

    The baseline is the fastest (median wall) FEM-only member that converged with a checked J
    within `tol` of the best converged cold-start member; the hybrid is faster only if it finished,
    its checked J is at most (1 + tol) times that baseline's, and its median wall is lower."""
    by: dict[str, list[dict]] = {}
    for r in runs:
        if "infeasible" not in r:
            by.setdefault(r["method"], []).append(r)

    def wall(name: str) -> float:
        return statistics.median(r["wall_s"] for r in by[name])

    def ok(name: str) -> bool:
        return all(r["converged"] and r["J_fem_check"] is not None for r in by[name])

    fem = [n for n in by if n != "hybrid" and ok(n)]
    cold = [by[n][0]["J_fem_check"] for n in fem if FAMILY[n].coarse_factor == 1]
    if not cold:
        return {"valid": False, "reason": "no cold-start baseline converged with a valid design"}
    good = [n for n in fem if by[n][0]["J_fem_check"] <= (1 + tol) * min(cold)]
    base = min(good, key=wall)
    b, h = by[base][0], by["hybrid"][0]
    quality = ok("hybrid") and h["J_fem_check"] <= (1 + tol) * b["J_fem_check"]
    ratios = [x["wall_s"] / y["wall_s"] for x, y in zip(by[base], by["hybrid"], strict=False)]
    return {
        "valid": True, "baseline": base, "baseline_wall_s": wall(base),
        "hybrid_wall_s": wall("hybrid"), "ratio": wall(base) / wall("hybrid"),
        "ratio_per_repeat": ratios, "baseline_fem_solves": b["fem_solves"],
        "hybrid_fem_solves": h["fem_solves"], "baseline_J": b["J_fem_check"],
        "hybrid_J": h["J_fem_check"], "quality_ok": quality,
        "J_rel": None if h["J_fem_check"] is None else h["J_fem_check"] / b["J_fem_check"] - 1,
        "faster": bool(quality and wall("hybrid") < wall(base)),
        "all_methods": {n: {"wall_s": wall(n), "J": by[n][0]["J_fem_check"],
                            "fem_solves": by[n][0]["fem_solves"], "steps": by[n][0]["steps"],
                            "converged": by[n][0]["converged"]} for n in by},
    }  # fmt: skip


def _calibration_run(job: tuple) -> dict:
    v, model, cfg, loop = job
    runtime.configure(threads=1)
    if loop is None:
        return {"key": v.key, **time_baseline(v, cfg["hybrid"]["fem"], 1)}
    doc = time_hybrid(v, model, {**cfg, "hybrid": {**cfg["hybrid"], **loop}}, 1)
    return {"key": v.key, "loop": loop, **{k: x for k, x in doc.items() if k != "cos_checks"}}


def choose(runs: list[dict], tol: float) -> list[dict]:
    """The calibration grid ranked by the rule: most variants whose checked J is at most
    (1 + tol) times the baseline's, then the fewest FEM solves in total (wall seconds of parallel
    processes disturb each other, so they only inform)."""
    base = {r["key"]: r["J_fem_check"] for r in runs if "loop" not in r}
    rows: dict[str, dict] = {}
    for r in (r for r in runs if "loop" in r):
        row = rows.setdefault(json.dumps(r["loop"]), {"loop": r["loop"], "ok": 0, "fem_solves": 0,
                              "J_rel": [], "wall_s": []})  # fmt: skip
        J, J0 = r["J_fem_check"], base[r["key"]]
        rel = None if J is None or J0 is None else J / J0 - 1
        row["ok"] += bool(r["converged"] and rel is not None and rel <= tol)
        row["fem_solves"] += r["fem_solves"]
        row["J_rel"].append(rel)
        row["wall_s"].append(r["wall_s"])
    return sorted(rows.values(), key=lambda x: (-x["ok"], x["fem_solves"]))


def payback(training_s: float, results: list[dict]) -> float | None:
    """Runs until the saved wall time covers the training time (None if nothing is saved)."""
    saved = [r["baseline_wall_s"] - r["hybrid_wall_s"] for r in results if r["valid"]]
    mean = statistics.fmean(saved) if saved else 0.0
    return training_s / mean if mean > 0 and all(r.get("faster") for r in results) else None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("stage", choices=("record", "train", "calibrate", "time", "summary"))
    ap.add_argument("config", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--data", type=Path)
    ap.add_argument("--model", type=Path)
    ap.add_argument("--runs", type=Path, nargs="+")
    ap.add_argument("--jobs", type=int, default=1)
    ap.add_argument("--only", help="one timed variant's key")
    ap.add_argument("--smoke", action="store_true", help="one training variant, never a result")
    ap.add_argument("--methods", nargs="+", help="only these (adds to an earlier call's runs)")
    ap.add_argument("--repeats", type=int, help="override the config's repeats (smoke only)")
    a = ap.parse_args()
    cfg = yaml.safe_load(a.config.read_text())
    if a.stage != "summary":
        a.out.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    if a.stage == "record":
        record = runtime.configure(threads=1)
        prereg = load_prereg(ROOT / "experiments/p05/prereg.yaml", frozen=False)
        held = [*variants(cfg, "timed"), *prereg.variants]
        record_trajectories(variants(cfg, "training"), a.out, every=2, jobs=a.jobs,
                            load=load_problem, held_out=held, root=ROOT,
                            meta={"smoke": False, "config_sha256": sha256(a.config)})  # fmt: skip
        doc = {"stage": "record", "wall_s": time.perf_counter() - t0, "jobs": a.jobs}
        (a.out / "record.json").write_text(json.dumps({**doc, "runtime": record}))
    elif a.stage == "train":
        runtime.configure(threads=a.jobs)
        t = cfg["train"]
        ens = train_tiny(a.data, n_traj=t["n_traj"], val_traj=t["val_traj"], arch=t["arch"],
                         members=t["members"], steps=t["steps"], seed=0)  # fmt: skip
        ens.save(a.out / "ensemble.pt")
        val = {k: x for k, x in ens.meta["val"].items() if k != "history"}
        doc = {"stage": "train", "wall_s": time.perf_counter() - t0, "threads": a.jobs,
               "stopped_by": ens.meta["stopped_by"], "val": val}  # fmt: skip
        (a.out / "train.json").write_text(json.dumps(doc))
    elif a.stage == "calibrate":
        c = cfg["calibration"]
        grid = [{"warmup_fem": w, "cadence": n} for w in c["warmup_fem"] for n in c["cadence"]]
        todo = [(v, a.model, cfg, loop) for v in variants(cfg, "training")
                if [v.overrides["direction_sigma_deg"], v.overrides["volume_fraction"]]
                in c["variants"] for loop in [None, *grid]]  # fmt: skip
        with ProcessPoolExecutor(a.jobs, mp_context=get_context("spawn")) as pool:
            runs = list(pool.map(_calibration_run, todo))
        ranked = choose(runs, cfg["quality_tol"])
        doc = {"stage": "calibrate", "wall_s": time.perf_counter() - t0, "ranked": ranked}
        (a.out / "calibrate.json").write_text(json.dumps({**doc, "runs": runs}, indent=1))
    elif a.stage == "time":
        record = runtime.configure(threads=cfg["threads"])
        doc = {"stage": "time", "smoke": a.smoke, "variants": []}
        for v in variants(cfg, "training")[4:5] if a.smoke else variants(cfg, "timed"):
            if a.only and v.key != a.only:
                continue
            runs = []
            path = a.out / (v.key.replace("/", "__") + ".json")
            for k in range(a.repeats or cfg["repeats"]):
                for name in a.methods or ["hybrid", *cfg["baselines"]]:
                    if name == "hybrid":
                        r = time_hybrid(v, a.model, cfg, cfg["threads"])
                    else:
                        r = time_baseline(v, name, cfg["threads"])
                    runs.append({"repeat": k, **r})
                    # after every run: a call cut by its time limit keeps what it measured
                    path.write_text(json.dumps({"key": v.key, "runs": runs, "runtime": record,
                                                "config_sha256": sha256(a.config),
                                                "model_sha256": sha256(a.model)}))  # fmt: skip
            if not a.methods:
                doc["variants"].append({"key": v.key, **compare(runs, cfg["quality_tol"])})
    else:
        want, sha = [v.key for v in variants(cfg, "timed")], sha256(a.config)
        files = [json.loads(f.read_text()) for d in a.runs for f in sorted(d.rglob("*__*.json"))]
        res: dict[str, dict] = {}
        for f in (f for f in files if f["config_sha256"] == sha):  # calls on one variant add up
            res.setdefault(f["key"], {**f, "runs": []})["runs"] += f["runs"]
        doc = {"what": f"direct measurement on {len(res)} variants, not a P0.5 verdict",
               "missing": [k for k in want if k not in res],
               "variants": [{"key": k, "methods_run": [r["method"] for r in res[k]["runs"]],
                             **compare(res[k]["runs"], cfg["quality_tol"])}
                            for k in want if k in res]}  # fmt: skip
        times = {s: json.loads(next(p for d in a.runs for p in d.rglob(f"{s}.json")).read_text())
                 for s in ("record", "train")}  # fmt: skip
        doc["training"] = times
        total = sum(t["wall_s"] for t in times.values())
        doc["payback_runs"] = payback(total, doc["variants"])
        a.out.write_text(json.dumps(doc, indent=1) + "\n")
    print(json.dumps(doc))


if __name__ == "__main__":
    main()
