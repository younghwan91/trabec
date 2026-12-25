# Results

Every number is a FEM solve of the 0/1 design with the void cells removed, in float64. Loads, masses and most material values are assumptions, so the numbers hold only under them. Nothing was compared with a physical test.

## Does designing for uncertainty help?

The question was fixed before the runs: is the design that knows about the load's direction spread different from the deterministic one (IoU < 0.9), and better on direction samples it never saw, by more than twice the run-to-run spread? The spread was measured two ways: over three starts that differ by small noise (the rule set in advance), and over three independent random starts (a check added later). It was tested at σ = 15, 30 and 45 degrees.

| Example | h (mm) | Rule set in advance | With independent starts, σ 15 / 30 / 45 | Gain at σ = 30° (2× noise / 2× independent spread) |
|---|---|---|---|---|
| Cantilever | 2.5 | pass at all σ | fail / pass / pass | 31.9 % (0.85 % / 7.3 %) |
| Wall bracket | 2.5 | pass at all σ | pass / pass / pass | 48.4 % (0.04 % / 4.7 %) |
| Bridge deck | 5 | **fail at all σ** | fail / fail / fail | 1.1 % (9.7 % / 4.2 %) |

- The gain comes from giving the optimizer the direction distribution. What the variance term (k·σ) adds on top has not been separated: designs with k = 0, or with three fixed directions, did about as well or better in all but one case.
- At h = 5 mm the bracket's 0/1 design falls into separate pieces and the engine refuses to evaluate it.
- The bridge deck is one cell thick at h = 5 mm, so that test has little power.

![Cantilever: deterministic and uncertainty-aware designs](p0/cantilever_q4_s30.png)

## Can the solves be looser while optimizing?

`p0 run --tol-schedule relaxed` solves at tolerance 1e-2 in steps 0 to 119 and 1e-3 from step 120 (the final β). When a stop rule fires it goes to 1e-5, and the run ends only when a rule is met again on those steps alone. The default is 1e-2 in steps 0 to 19, then 1e-5. The rule was [fixed before the runs](../../experiments/looser_solves/rule.yaml): 9 random starts per problem, each run with both schedules. It passes if the median work ratio is at most 0.7 and the upper end of the 95 % interval of the mean change in J is at most the default's own start-to-start spread. **It passes on all five problems.**

| Problem | Work ratio, median (range) | Change in J, % (95 % interval) | Start-to-start sd of J, % | Pairs that changed by more than the sd | Steps, median | IoU, median (lowest) | Uniform start: work ratio, change in J (%) |
|---|---|---|---|---|---|---|---|
| Cantilever, h 2.5 | 0.44 (0.40 to 0.72) | -2.11 (-4.60 to +0.39) | 4.17 | 3 | 193 → 215 | 0.986 (0.929) | 0.45, +0.00 |
| Wall bracket, h 2.5 | 0.35 (0.32 to 0.39) | -0.13 (-0.20 to -0.05) | 1.21 | 0 | 168 → 179 | 0.995 (0.982) | 0.35, -0.03 |
| Heat sink (conduction), h 2 | 0.34 (0.34 to 0.36) | -0.09 (-0.14 to -0.03) | 0.07 | 5 | 154 → 164 | 0.992 (0.987) | 0.33, -0.10 |
| Heated bracket (thermoelastic), h 3 | 0.28 (0.27 to 0.30) | -0.32 (-0.71 to +0.06) | 2.68 | 0 | 162 → 173 | 1.000 (0.979) | 0.28, +0.31 |
| Bridge deck, h 5 | 0.42 (0.39 to 0.59) | -0.29 (-0.96 to +0.38) | 3.33 | 0 | 225 → 235 | 0.990 (0.894) | 0.43, -0.61 |

- Work is PCG iterations × cells × unknowns per node over the whole run, so it does not depend on machine load. It leaves out multigrid setup, residual checks and everything that is not a solve, so the time saved is smaller: the median wall-time ratio was 0.54 to 0.79. Read that as indicative only, because the machine was busy and the workers used 2 to 3 cores instead of the one the rule asked for.
- J is the 0/1 design solved again at 1e-8. Negative is better. No run was refused or left unconverged under either schedule. The upper end of every interval is also below +1 %, which was not part of the rule.
- Relaxed runs take about 10 more steps, for the confirmation. Those steps may explain part of the small gains in J, so this does not show that looser solves give better designs.
- A single run can still end in a different design: on the cantilever 3 of 9 pairs moved by more than the start-to-start sd, all three to a better J. The heat sink's 5 are at most 0.2 %, because its sd is only 0.07 %.
- Not tested: larger grids, the drone frame, penalties, `--precond jacobi`, float32 and GPUs. The result does not carry over to 1e-2 all the way to the end.

By the rule `relaxed` may become the default. It is still an option for now, because the change would alter every design slightly and the drone frame has not been run with it. Record: [`p0/looser_solves.json`](p0/looser_solves.json).

## Does a coarse start save work?

**Not reliably: tested as an option, not added.** The idea is to do the first 80 steps at twice the cell size and continue from that design at full resolution. The rule was committed before the runs: per problem, the median work ratio is at most 0.7, and the mean J is worse by no more than the standard deviation of the normal runs. All three problems had to pass; none did.

| Example (h, random-start pairs) | Work, coarse / normal: median (range) | Fine steps, normal → coarse (median) | J normal, mean ± sd | J coarse start, mean ± sd | Change in J (allowed) | IoU of a pair (between normal runs) | Rule |
|---|---|---|---|---|---|---|---|
| Cantilever (2.5 mm, 5) | 0.75 (0.67–1.04) | 193 → 115 | 0.1804 ± 0.0067 | 0.1728 ± 0.0021 | −4.2 % (+3.7 %) | 0.69 (0.75) | fail: cost |
| Wall bracket (2.5 mm, 3) | 1.01 (0.83–1.03) | 166 → 116 | 0.0921 ± 0.0020 | 0.0944 ± 0.0006 | +2.5 % (+2.2 %) | 0.52 (0.61) | fail: cost, quality |
| Heated bracket (1.5 mm, 3) | 0.81 (0.45–1.44) | 162 → 97 | 0.1603 ± 0.0013 | 0.1620 ± 0.0023 | +1.0 % (+0.8 %) | 0.76 (0.76) | fail: cost, quality |

- Work is PCG iterations × unknowns per node × cells, coarse stage included; it does not depend on machine load. J is the robust objective of the 0/1 design (lower is better). Every run converged.
- The coarse stage itself is cheap (under 8 % of the run's work). There are fewer fine steps, but work falls less than the step count does.
- One extra pair per problem from the uniform start, which is what `p0 run` uses, was outside the rule. Its work ratios were 0.74, 0.63 and 0.60, and J changed by −14.6 %, +7.2 % and +0.5 %. One pair has no spread, so this is not evidence for or against.
- With three pairs the spread is itself uncertain, and both quality failures are narrow. The cost ratio also varies a lot between pairs.
- Wall time (median ratios 0.67, 0.86, 0.81) is secondary: other jobs shared the machine. Pairs ran back to back on one thread, in alternating order.

Reproduce with `tools/coarse_start_bench.py`; every pair is in [`coarse_start/coarse_start.json`](coarse_start/coarse_start.json).

## Drone frame at equal mass

Started from a reference frame, h = 3 mm, 141 g of PETG, one converged run. The design is one connected body.

| | Reference | Optimized |
|---|---|---|
| Mean compliance over the load cases (each divided by its uniform-design value), ± spread over the load samples | 1.87 ± 0.48 | 0.25 ± 0.06 |

That is about 1/7.4 of the reference. It was a single run, so the run-to-run spread is unknown. In a separate stress evaluation the peak von Mises stress rose, from about 8 to 15 MPa: the objective is stiffness, not strength.

![Drone frame: the reference and the design optimized from it at equal mass](p0/drone_h3_v3/comparison.png)

<sub>Reference outline derived from JeNo 5.1 by nochamo and Jéjé FPV (WE are FPV), CC BY 4.0, modified (rescaled, extruded)</sub>

Raw records are the JSON files in [`p0/`](p0/). Runs made before a solver bug was fixed are kept, marked as such, in [`p0/superseded/`](p0/superseded/).
