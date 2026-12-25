# Results

Every number is a FEM solve of the 0/1 design with the void cells removed, in float64. Loads, masses and most material values are assumptions, so the numbers hold only under them. Nothing was compared with a physical test.

## Does designing for uncertainty help?

The question was fixed before the runs: is the design that knows about the load's direction spread different from the deterministic one (IoU < 0.9), and better on direction samples it never saw, by more than twice the run-to-run spread? The spread was measured two ways: over three starts that differ by small noise (the rule set in advance), and over three independent random starts (a check added later). It was tested at σ = 15, 30 and 45 degrees.

| Example | h (mm) | Rule set in advance | With independent starts, σ 15 / 30 / 45 | Gain at σ = 30° (2× noise / 2× independent spread) |
|---|---|---|---|---|
| Cantilever | 2.5 | pass at all σ | fail / pass / pass | 31.9 % (0.85 % / 7.3 %) |
| Wall bracket | 2.5 | pass at all σ | pass / pass / pass | 48.4 % (0.04 % / 4.7 %) |
| Bridge deck | 5 | **fail at all σ** | fail / fail / fail | 1.1 % (9.7 % / 4.2 %) |

- Most of the gain comes from giving the optimizer the direction distribution. A [separate test](ablation/), fixed in advance and run from 9 random starts, measured what the variance term (k·σ) adds over k = 0. With k = 1 at σ = 30° it cuts the std by 48 % (cantilever) and 31 % (bracket) at no resolved cost in the mean, and the mean of the worst 5 % of directions by 8.2 % [6.6, 9.8] and 7.2 % [6.3, 8.1]. On the cantilever at σ = 45° it brings no gain in that tail, and k = 3 pays for its lower std with a 7 to 14 % higher mean.
- At h = 5 mm the bracket's 0/1 design falls into separate pieces and the engine refuses to evaluate it.
- The bridge deck is one cell thick at h = 5 mm, so that test has little power.

![Cantilever: deterministic and uncertainty-aware designs](p0/cantilever_q4_s30.png)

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

That is about 1/7.4 of the reference. The result does not rest on the crash loads: over the other five cases alone (hover, roll, pitch, yaw, landing; same scales, equal weights) the sum falls from 1.22 to 0.17, about 1/7.1. It was a single run, so the run-to-run spread is unknown.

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

![Drone frame: the reference and the design optimized from it at equal mass](p0/drone_h3_v3/comparison.png)

<sub>Reference outline derived from JeNo 5.1 by nochamo and Jéjé FPV (WE are FPV), CC BY 4.0, modified (rescaled, extruded)</sub>

Raw records are the JSON files in [`p0/`](p0/). Runs made before a solver bug was fixed are kept, marked as such, in [`p0/superseded/`](p0/superseded/).
