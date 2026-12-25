"""Does the gain from designing for uncertainty survive a finer mesh? (experiments/mesh_error)

    uv run python tools/mesh_error_study.py run --designs <ablation out>/designs --out <dir>
    uv run python tools/mesh_error_study.py judge --out <dir> --results docs/results/mesh_error

`run` takes the finished 0/1 designs of `tools/variance_ablation.py run` (made again from their
seeds by that command), checks each against its committed Gram matrix and solves it at h, h/2 and
h/4 (`trabec.topopt.mesh_error`) in processes of one thread. A design already in <dir> is kept, so
a stopped run continues. It refuses a pre-registration that is not committed. `judge` only reads.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import sys
import time
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import variance_ablation as va  # noqa: E402

from trabec import cli, runtime  # noqa: E402

PREREG = va.ROOT / "experiments" / "mesh_error" / "prereg.yaml"
RECORDED = va.ROOT / "docs" / "results" / "ablation" / "ablation.json"
GRAM_TOLERANCE = 1e-6
MIN_SEEDS, CLOCK_S = 3, 3 * 3600
SIGMA = 30.0
SPLITS = (1, 2, 4)


def key_of(problem: str, arm: str, sigma: float, seed: int) -> str:
    return f"{problem}_{arm}_s{sigma:g}_r{seed}"


def solve_one(key: str, problem: str, designs: Path, out: Path, max_seconds: float) -> dict:
    """mesh_error of one recorded design, saved as <out>/<key>.json."""
    import torch

    from trabec.topopt.mesh_error import mesh_error

    path = out / f"{key}.json"
    if path.is_file():
        return json.loads(path.read_text())
    runtime.configure(threads=1)
    recorded = {r["key"]: r for r in json.loads(RECORDED.read_text())["runs"]}[key]
    want = torch.tensor(recorded["gram"], dtype=torch.float64)

    def same_design(got: dict) -> None:
        off = float((torch.tensor(got["gram"], dtype=torch.float64) - want).abs().max())
        if not off <= GRAM_TOLERANCE * float(want.abs().max()):
            raise ValueError(f"{key}: not the recorded design (Gram matrix off by {off:.2g})")

    held = cli._held(va._args(va.load_prereg()["problems"][problem]), SIGMA)
    p = cli._load(va._args(va.load_prereg()["problems"][problem]), direction_sigma_deg=SIGMA)
    design = torch.load(designs / f"{key}.pt", weights_only=True).bool()
    doc = mesh_error(design, p.domain, p.basis, held.cases, p.settings, scales=held.scales,
                     max_seconds=max_seconds, check=same_design)  # fmt: skip
    filled = design | p.domain.solid
    padded = torch.nn.functional.pad(filled, (1,) * 6)
    faces = sum(int((padded.narrow(a, 1, n) ^ padded.narrow(a, 0, n)).sum())
                for a, n in ((a, padded.shape[a] - 1) for a in range(3)))  # fmt: skip
    doc = {"key": key, **doc, "scales": held.scales, "cells": int(filled.sum()),
           "faces_per_cell": faces / int(filled.sum())}  # fmt: skip
    cli._write(path, doc)
    return doc


def cmd_run(a) -> int:
    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor

    pre = yaml.safe_load(PREREG.read_text())
    a.out.mkdir(parents=True, exist_ok=True)
    record = {"prereg_commit": va.committed(PREREG), "code": cli.code_version(), "jobs": a.jobs}
    d, t0, seeds = pre["designs"], time.time(), []
    ctx = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(a.jobs, mp_context=ctx) as pool:
        for i in range(0, len(d["seeds"]), MIN_SEEDS):  # whole blocks of seeds, one at a time
            if i and time.time() - t0 > CLOCK_S:
                break
            block = d["seeds"][i : i + MIN_SEEDS]
            jobs = [(key_of(p, arm, s, seed), p) for p in reversed(d["problems"])
                    for seed in block for arm, s in d["arms"].items()]  # fmt: skip
            futures = [pool.submit(solve_one, k, p, a.designs, a.out, a.max_seconds)
                       for k, p in jobs]  # fmt: skip
            for f in futures:
                r = f.result()
                took = [m.get("skipped") or round(m["seconds"]) for m in r["meshes"]]
                cli._say(f"[{time.time() - t0:.0f} s] {r['key']}: {took}")
            seeds += block
    cli._write(a.out / "run.json", {**record, "seeds": seeds, "seconds": time.time() - t0,
                                    "torch": runtime.record()["torch"]})  # fmt: skip
    return 0


# judging (no solve)


def within_group_spearman(groups: list[list[tuple[float, float]]], n: int = 10000) -> dict:
    """Spearman's rho of the ranks taken within each group and pooled, with a two-sided p from `n`
    permutations within the groups (seed 0)."""
    import numpy as np
    from scipy.stats import rankdata

    def centred(v):
        r = rankdata(v)
        return r - r.mean()

    pairs = [(centred([x for x, _ in g]), centred([y for _, y in g])) for g in groups]
    norm = float(np.sqrt(sum(x @ x for x, _ in pairs) * sum(y @ y for _, y in pairs)))
    if norm == 0:
        return {"rho": None, "p": None, "designs": sum(map(len, groups))}
    rho = sum(x @ y for x, y in pairs) / norm
    rng = np.random.default_rng(0)
    null = sum(rng.permuted(np.tile(x, (n, 1)), axis=1) @ y for x, y in pairs) / norm
    hits = int((np.abs(null) >= abs(rho) - 1e-12).sum())
    return {"rho": float(rho), "p": (hits + 1) / (n + 1), "designs": sum(map(len, groups))}


def judge(pre: dict, docs: dict[str, dict], seeds: list[int], cases: dict[str, list]) -> dict:
    """Advantages per mesh, convergence counts and the contact test from the solved designs."""
    import torch

    ev = va.load_prereg()["evaluation"]
    gen = torch.Generator().manual_seed(ev["held_out_seed"])
    z = torch.randn(ev["samples"], generator=gen, dtype=torch.float64)
    arms, designs, parts = pre["designs"]["arms"], [], {}
    for problem in pre["designs"]["problems"]:
        value: dict = {}  # split -> arm -> seed -> cvar95
        for arm, s in arms.items():
            for seed in seeds:
                doc = docs[key_of(problem, arm, s, seed)]
                m = {}
                for mesh in doc["meshes"]:
                    if "skipped" in mesh:
                        continue
                    G = torch.tensor(mesh["gram"], dtype=torch.float64)
                    m[mesh["split"]] = va.metrics_of(G, cases[problem], doc["scales"], z)
                    value.setdefault(mesh["split"], {}).setdefault(arm, {})[seed] = m[
                        mesh["split"]
                    ]["cvar95"]
                from trabec.topopt.mesh_error import judge as judged

                last = max(m)
                designs.append(
                    {"key": doc["key"], "problem": problem, "arm": arm, "seed": seed,
                     "metrics": {str(k): v for k, v in m.items()},
                     "convergence": {q: judged([m[k][q] for k in sorted(m)], m[1]["mean"])
                                     for q in ("mean", "std", "cvar95")},
                     "rise": m[last]["mean"] / m[1]["mean"] - 1, "rise_to_split": last,
                     "contacts": doc["contacts"], "cells": doc["cells"],
                     "faces_per_cell": doc["faces_per_cell"]}
                )  # fmt: skip
        part: dict = {"advantage": {}, "change": {}, "cvar95": {}, "convergence": {}}
        for k in value:
            part["cvar95"][str(k)] = {
                arm: {"mean": statistics.fmean(v.values()), "sd": statistics.stdev(v.values())}
                for arm, v in value[k].items()
            }
        for name, (arm, base) in {"k1 - deterministic": ("k1", "deterministic"),
                                  "k1 - k0": ("k1", "k0")}.items():  # fmt: skip
            part["advantage"][name] = {str(k): va.paired(v[arm], v[base]) for k, v in value.items()}
            at_h = part["advantage"][name]["1"]["diffs"]
            zero = dict.fromkeys(seeds, 0.0)
            part["change"][name] = {}
            for k in value:
                if k == 1 or len(value[k][arm]) < len(seeds):
                    continue
                d = part["advantage"][name][str(k)]["diffs"]
                moved = {s: b - a for s, a, b in zip(seeds, at_h, d, strict=True)}
                part["change"][name][str(k)] = va.paired(
                    {s: 1 + v for s, v in moved.items()}, {s: 1 + v for s, v in zero.items()}
                )
        adv = part["advantage"]["k1 - deterministic"]
        part["survives"] = all(adv.get(str(k), {}).get("ci95", [0, 1])[1] < 0 for k in SPLITS) and (
            adv["4"]["diff"] <= 0.5 * adv["1"]["diff"]
        )
        for arm in arms:
            mine = [d for d in designs if (d["problem"], d["arm"]) == (problem, arm)]
            part["convergence"][arm] = {
                q: {"not_converged": sum(d["convergence"][q]["status"] == "not mesh-converged"
                                         for d in mine), "of": len(mine),
                    "ratios": [d["convergence"][q]["ratio"] for d in mine]}
                for q in ("mean", "std", "cvar95")
            }  # fmt: skip
        parts[problem] = part

    def groups(f, only=None):
        return [[(f(d), d["rise"]) for d in designs if (d["problem"], d["arm"]) == (p, arm)]
                for p in parts for arm in arms if only in (None, p)]  # fmt: skip

    def touching(d):
        return d["contacts"]["edge"] + d["contacts"]["corner"]

    test = {
        name: {"both parts": within_group_spearman(groups(f)),
               **{p: within_group_spearman(groups(f, p)) for p in parts}}
        for name, f in (("contacts", touching), ("faces_per_cell", lambda d: d["faces_per_cell"]))
    }  # fmt: skip
    c = test["contacts"]["both parts"]
    return {
        "survives_on_both_parts": all(p["survives"] for p in parts.values()),
        "contacts_go_with_the_rise": bool(c["rho"] and c["rho"] > 0 and c["p"] < 0.05),
        "parts": parts,
        "association": test,
        "designs": designs,
    }


def cmd_judge(a) -> int:
    pre = yaml.safe_load(PREREG.read_text())
    run = json.loads((a.out / "run.json").read_text())
    docs = {p.stem: json.loads(p.read_text()) for p in a.out.glob("*_r*.json")}
    problems = va.load_prereg()["problems"]
    cases = {p: cli._load(va._args(problems[p]), direction_sigma_deg=SIGMA).cases
             for p in pre["designs"]["problems"]}  # fmt: skip
    doc = {
        "prereg": str(PREREG.relative_to(va.ROOT)),
        "prereg_sha256": hashlib.sha256(PREREG.read_bytes()).hexdigest(),
        "run": run,
        **judge(pre, docs, run["seeds"], cases),
        "solves": [{"key": k, "meshes": d["meshes"]} for k, d in sorted(docs.items())],
    }
    a.results.mkdir(parents=True, exist_ok=True)
    cli._write(a.results / "mesh_error.json", doc)
    keep = ("survives_on_both_parts", "contacts_go_with_the_rise", "association")
    print(json.dumps({k: doc[k] for k in keep}, indent=1))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run")
    run.set_defaults(fn=cmd_run)
    run.add_argument("--designs", type=Path, required=True, help="folder of the <key>.pt designs")
    run.add_argument("--jobs", type=int, default=4, help="processes of one thread each")
    run.add_argument("--max-seconds", type=float, default=7200.0, help="limit per solve")
    judge_ = sub.add_parser("judge")
    judge_.set_defaults(fn=cmd_judge)
    judge_.add_argument("--results", type=Path, required=True, help="folder of mesh_error.json")
    for p in (run, judge_):
        p.add_argument("--out", type=Path, required=True, help="folder of the solved designs")
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
