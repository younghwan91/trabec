# Results

Every number is a FEM solve of the 0/1 design with the void cells removed, in float64. Loads, masses and most material values are assumptions, so the numbers hold only under them. Nothing was compared with a physical test.

## Does designing for uncertainty help?

The question was fixed before the runs: is the design that knows about the load's direction spread different from the deterministic one (IoU < 0.9), and better on direction samples it never saw, by more than twice the run-to-run spread? The spread was measured two ways: over three starts that differ by small noise (the rule set in advance), and over three independent random starts (a check added later). It was tested at σ = 15, 30 and 45 degrees. The rule and its results were published together, so the public history cannot show which came first.

The grids are small: 24 × 8 × 8 cells for the cantilever (volume fraction 0.3) and 24 × 16 × 24 for the wall bracket (0.2), both with a 6 mm filter radius.

| Example | h (mm) | Rule set in advance | Same gain against the independent-start spread, σ 15 / 30 / 45 | Gain at σ = 30° (2× noise / 2× independent spread) |
|---|---|---|---|---|
| Cantilever | 2.5 | pass at all σ | fail / pass / pass | 31.9 % (0.85 % / 7.3 %) |
| Wall bracket | 2.5 | pass at all σ | pass / pass / pass | 48.4 % (0.04 % / 4.7 %) |
| Bridge deck | 5 | **fail at all σ** | fail / fail / fail | 1.1 % (9.7 % / 4.2 %) |

- The runs from the independent starts also have a gain of their own. It is more than twice their spread on the cantilever and the bracket at all σ, and on the bridge deck at 30° only (4.5 % against 4.2 %).
- Most of the gain at σ = 30° comes from designing for a sideways load at all, not demonstrably from knowing its distribution. A [test fixed in advance](ablation/README.md#does-knowing-σ-help) compared k = 1 with a design that never sees σ (half the load nominal, half orthogonal) from 9 random starts, and is **undecided** at σ = 15° and 30° on both parts. On the mean of the worst 5 % of directions the sigma-free design differs from k = 1 by −0.6 % [−6.0, +4.8] and +3.0 % [−2.3, +8.4] (cantilever), and −3.6 % [−5.1, −2.1] and +4.3 % [+2.4, +6.1] (bracket); positive means worse. On mean + 1 std it is +7.1 % [+2.9, +11.3], +3.1 % [−1.3, +7.6], −0.9 % [−2.2, +0.4] and +2.2 % [+0.1, +4.2].
- A [separate test](ablation/), fixed in advance and run from the same 9 starts, measured what the variance term (k·σ) adds over k = 0. With k = 1 at σ = 30° it cuts the std by 48 % (cantilever) and 31 % (bracket) at no resolved cost in the mean, and the mean of the worst 5 % of directions by 8.2 % [6.6, 9.8] and 7.2 % [6.3, 8.1]. On the cantilever at σ = 45° it brings no gain in that tail, and k = 3 pays for its lower std with a 7 to 14 % higher mean.
- At h = 5 mm the bracket's 0/1 design falls into separate pieces and the engine refuses to evaluate it.
- The bridge deck is one cell thick at h = 5 mm, so that test has little power.

![Cantilever: deterministic and uncertainty-aware designs](p0/cantilever_q4_s30.png)

## Do the numbers hold on a finer mesh?

Every design above was judged on the cells it was optimized on. Here the finished cantilever and wall bracket designs (h = 2.5 mm, σ = 30°, the same 9 random starts as the [variance test](ablation/)) were solved again with every cell split into 2 × 2 × 2 and 4 × 4 × 4. Nothing was optimized again, and loads and supports kept their size in mm. The question and the rules were [fixed before the runs](../../experiments/mesh_error/prereg.yaml): does the uncertainty-aware design (k = 1) keep its advantage over the deterministic one on the mean of the worst 5 % of load directions (CVaR95)?

**Yes, on both parts, but the compliances themselves are too low.**

| Change in CVaR95, mean [95 % interval] over 9 starts | h = 2.5 mm | h/2 | h/4 | Shift from h to h/4, percentage points |
|---|---|---|---|---|
| Cantilever, k = 1 against deterministic | −51.1 % [−62.0, −40.1] | −50.0 % [−60.7, −39.4] | −48.8 % [−59.3, −38.3] | +2.3 [+1.4, +3.1] |
| Wall bracket, k = 1 against deterministic | −61.7 % [−63.6, −59.8] | −61.6 % [−63.5, −59.8] | −61.6 % [−63.4, −59.8] | +0.14 [+0.01, +0.27] |
| Cantilever, k = 1 against k = 0 | −8.2 % [−9.8, −6.6] | −7.9 % [−9.7, −6.2] | −7.3 % [−9.4, −5.2] | +0.9 [−0.2, +2.0] |
| Wall bracket, k = 1 against k = 0 | −7.2 % [−8.1, −6.3] | −6.5 % [−7.3, −5.6] | −6.0 % [−6.9, −5.2] | +1.2 [+1.0, +1.4] |

The mean compliance (summed over the load cases, each divided by its uniform-design value) rises on finer cells, and more for the uncertainty-aware designs:

| Mean compliance, 9 starts | Rise from h to h/4, mean ± sd | Second change / first, range | Estimated error at h, range |
|---|---|---|---|
| Cantilever: deterministic | 8.8 ± 1.4 % | 0.40 to 0.50 | −9 to −14 % |
| Cantilever: k = 0 | 12.7 ± 0.8 % | 0.51 to 0.58 | −14 to −18 % |
| Cantilever: k = 1 | 15.0 ± 1.4 % | 0.54 to 0.64 | −16 to −22 % |
| Wall bracket: deterministic | 10.6 ± 0.2 % | 0.48 to 0.49 | −12 % |
| Wall bracket: k = 0 | 11.2 ± 0.4 % | 0.50 | −13 to −14 % |
| Wall bracket: k = 1 | 13.0 ± 0.3 % | 0.50 to 0.51 | −14 to −15 % |

- The std changes too, and on the cantilever more than the mean: from h to h/4 it rises by 30 % (k = 0) and 34 % (k = 1), on the bracket by 7 % and 4 %. The cut in std that k = 1 brings over k = 0 stays: −48 % at h and −47 % at h/4 on the cantilever, −31 % and −32 % on the bracket.
- The estimated error assumes that each further split shrinks the change by the same ratio. It is an estimate, not a bound. It covers the cell size only: the split shape keeps its stair steps, so the difference from a smooth part is not in it.
- A value whose second change is more than 0.7 of its first counts as not mesh-converged and gets no error estimate. None of these 54 designs is above that limit.
- **That does not hold for every design.** Three cantilever designs from the uniform start, which `p0 run` uses, were added later as a check. The k = 0 one is not mesh-converged under the straight-down load (ratio 0.79); the other two are below the limit. One start each, so there is no spread ([`uniform_start.json`](mesh_error/uniform_start.json)).
- **Cells that touch only along an edge or at a corner do not explain the rise.** Within each part and arm, their count does not go with it (rank correlation 0.12, p = 0.41, 54 designs). Most designs have few such contacts (0.4 to 7.3 on average per arm), so a weak link could be missed. The surface per cell, a measure of thin or rough shapes, does go with the rise (0.51, p < 0.001), but only on the bracket (0.86; cantilever 0.16, p = 0.46). These are associations, not causes.
- Not tested: other parts, other cell sizes to start from, and whether optimizing on finer cells would give other designs.

Check your own run with `trabec mesh-error <run folder>`. Every solve is in [`mesh_error.json`](mesh_error/mesh_error.json), made by `tools/mesh_error_study.py`.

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

Started from a flat reference frame, h = 3 mm, 141 g of PETG, one converged run of 318 steps. The design is one connected body. **The reference is a 6 mm flat plate that was not designed for these loads, while the optimizer may use 24 mm of height**, so part of the gain may simply be depth. The best flat plate of the same mass was not compared; simple ribbed frames were, see [how much is depth](#how-much-is-depth).

| | Reference | Optimized |
|---|---|---|
| Weighted sum of the mean compliances (each divided by its uniform-design value; weight 1 per case, 1/4 per crash case), ± the summed standard deviations | 1.87 ± 0.48 | 0.25 ± 0.06 |

That is about 1/7.4 of the reference. The result does not rest on the crash loads: over the other five cases alone (hover, roll, pitch, yaw, landing; same scales, equal weights) the sum falls from 1.22 to 0.17, about 1/7.1. A repeat from the same start, made to record every step, took 315 steps and gave the same ratio ([`recorded_repeat.json`](p0/drone_h3_v3/recorded_repeat.json)); the README's pictures show it. Other starts are not reported, so the run-to-run spread is unknown.

The objective is stiffness, not strength, so a drop in compliance says nothing by itself about stress. The von Mises stress of the same two 0/1 bodies (4112 cells each), in MPa, reference → optimized:

| Load case | Peak, mean ± spread over 1000 sampled loads | Peak away from loads and supports | 99 % of the material below | 99.9 % below |
|---|---|---|---|---|
| hover | 0.60 → 0.23 | 0.60 → 0.21 | 0.49 → 0.19 | 0.56 → 0.21 |
| roll | 3.37 → 1.18 | 3.37 → 1.18 | 2.51 → 0.88 | 2.98 → 1.11 |
| pitch | 3.29 → 1.24 | 3.29 → 1.11 | 2.52 → 0.92 | 2.96 → 1.14 |
| yaw | 0.90 → 0.27 | 0.90 → 0.27 | 0.80 → 0.21 | 0.88 → 0.24 |
| landing | 6.42 ± 0.39 → 2.38 ± 0.08 | 4.46 → 1.76 | 3.39 → 1.54 | 3.90 → 1.74 |
| crash_0 | 66.7 ± 28.3 → 15.6 ± 3.00 | 61.4 → 12.5 | 35.4 → 8.74 | 56.9 → 11.5 |
| crash_1 | 66.7 ± 28.3 → 15.7 ± 3.18 | 61.4 → 12.5 | 35.4 → 8.76 | 56.9 → 11.9 |
| crash_2 | 66.7 ± 28.3 → 15.4 ± 2.66 | 61.4 → 12.5 | 36.0 → 8.39 | 56.9 → 11.4 |
| crash_3 | 66.7 ± 28.3 → 16.0 ± 3.64 | 61.4 → 13.3 | 36.0 → 8.70 | 56.9 → 12.3 |

The last three columns are the root mean square over the case's loads, per cell. In this run the optimized body is lower in every case and column (0.20 to 0.46 of the reference). The crash gap depends on the direction: it is largest when the hit comes from the side, and at the 5th percentile of the sampled peaks, where the hits are close to head-on, it is about 27 → 13 MPa, half of the reference.

The values are not mesh-converged. With every cell of both bodies split 2 × 2 × 2 (h = 1.5 mm, same shapes and load patches, not re-optimized; two of the four crash cases only), the mean crash peaks rise from 67 to 92 MPa for the reference and from about 15.5 to 24 MPa for the optimized body. The ratio moves less, from 0.23 to 0.26.

This is not evidence that the frame is strong enough or safe: it is one run, the loads are assumed, the stress is read at the centres of stair-stepped voxels and does not converge with the mesh, and the material has no sourced strength to compare with.

**Correction:** an earlier version said the peak stress rose from about 8 to 15 MPa; that compared different masses (the grey first step at volume fraction 0.164 with the final design at 0.082), not the reference with the design.

Numbers: [`stress_comparison.json`](p0/drone_h3_v3/stress_comparison.json), written by `tools/drone_stress.py`, which refuses bodies whose masses differ by more than 1 %.

### Natural frequencies

The reference and the design of the recorded repeat, flying free, with the four motors and the payload as point masses that add inertia but no stiffness (141 g of frame, 651 g in all; E = 1900 MPa, 1.27 g/cm³). First elastic mode, after the six rigid-body ones:

| Cell size | Reference | Optimized |
|---|---|---|
| 3 mm | 28.2 Hz | 75.8 Hz |
| 1.5 mm (same shapes, every cell split 2 × 2 × 2) | 27.1 Hz | 72.8 Hz |

Splitting the cells lowers both by about 4 %, so the values are not mesh-converged; the ratio stays at 2.7. The optimizer did not aim at frequency: it follows from the higher stiffness at the same mass. Nothing here was measured on a real frame.

Numbers: [`modes.json`](p0/drone_h3_v3/modes.json) and [`modes_h1.5.json`](p0/drone_h3_v3/modes_h1.5.json), written by `tools/drone_modes.py`.

### How much is depth

The flat reference is 6 mm thick, so ribs alone could explain much of the gain. 27 simple frames of the same mass (within 0.1 %) were built by rule, not optimized: a rib along both diagonals on a 3 mm bottom plate, 12 to 24 mm high and about 6 or 11 mm wide, with or without a top flange and a rib around the electronics bay. They were ranked at h = 3 mm. The compliance column is the weighted sum of [the table above](#drone-frame-at-equal-mass), without its spread.

| Frame, 141 g | First elastic mode, h = 1.5 mm | Weighted mean compliance, h = 3 mm |
|---|---|---|
| Flat reference, 6 mm | 27.1 Hz | 1.87 |
| One rib per arm, 24 mm | 63.0 Hz | 0.52 |
| 15 mm rib, top flange, bay rib (highest frequency of the 27) | **80.7 Hz** | 0.45 |
| 18 mm rib, bay rib (lowest compliance of the 27) | 69.8 Hz (h = 3 mm only) | 0.40 |
| Optimized | 72.8 Hz | **0.25** |

- **Frequency is mostly depth.** The plain 24 mm rib gives 36 of the 46 Hz, and a top flange beats the optimized frame. The first mode is the same twist in all five: one diagonal pair of arms up, the other down.
- **The optimized frame leads on the loads it was designed for.** Its weighted compliance is about half that of the 24 mm rib and 0.63 of the best ribbed frame. The lead comes from the crash and yaw cases; for hover, roll, pitch and landing some ribbed frames are stiffer.

Numbers: [`ribbed_baseline.json`](p0/drone_h3_v3/ribbed_baseline.json), written by `tools/drone_ribbed.py`, which stops if the flat reference does not reproduce its published values.

### The two shapes

![Drone frame: the reference and the design optimized from it at equal mass](p0/drone_h3_v3/comparison.png)

<sub>Reference outline derived from JeNo 5.1 by nochamo and Jéjé FPV (WE are FPV), CC BY 4.0, modified (rescaled, extruded)</sub>

Raw records are the JSON files in [`p0/`](p0/). Runs made before a solver bug was fixed are kept, marked as such, in [`p0/superseded/`](p0/superseded/).

## 2.5D liquid cold plate (laminar CHT)

A single `96 × 96` run (60 × 60 mm plate, 1.5 mm base thickness, 2.0 mm channel height, 120 W total — four chips totaling 108 W plus a 12 W base load — center inlet/outlet, `u_avg = 0.08 m/s`, `Re ≈ 320`, 110 optimization steps, 276 s on a Colab T4 GPU). Every reported number is the final **binary 0/1 cut**, not the grey optimization iterate.

| Design | Fluid fraction | Baseplate mean ΔT (K) | Peak ΔT (K) | Δp (Pa) |
|---|---|---|---|---|
| Open cavity | 1.000 | 64.5 | 74.0 | 4.3 |
| Best straight parallel fins (`n = 11`, 3 cells wide) | 0.749 | 47.1 | 55.9 | 6.9 |
| Optimized 2.5D vascular cut (`0/1`) | 0.493 | **26.3** | **35.0** | 11.5 |

- **Caveats.** Steady, laminar, constant-property Stokes–Brinkman flow with Hele-Shaw friction and an assumed laminar floor convection coefficient (`h_floor = 807.75 W/(m²·K)`, `Nu = 5.385`). No turbulence, inertia, buoyancy, boiling, or thermal contact resistance. Nothing was compared with a physical test or a 3D CFD solver.
- **Unmatched volume and Δp.** The comparison matches flow rate, channel height, and chip heat layout — **not** solid fraction or pumping power. The optimized plate uses about twice the solid aluminium fraction of the straight-fin baseline (`1 − 0.493` vs `1 − 0.749`) and has higher pressure drop (`11.5` vs `6.9 Pa`).
- **Mesh export.** `coldplate_3d.stl` is watertight (`watertight=True`, `is_volume=True`), 41,956 triangles, 20,980 vertices, `9,001.6 mm³`, bounds `60 × 60 × 3.5 mm`.

Reproduce with `uv run python -m trabec.examples.cold_plate --nx 96 --ny 96 --steps 110`. Record: [`coldplate/gpu_hbm_ctr_96_summary.json`](coldplate/gpu_hbm_ctr_96_summary.json).
