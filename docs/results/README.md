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

## Drone frame at equal mass

Started from a reference frame, h = 3 mm, 141 g of PETG, one converged run. The design is one connected body.

| | Reference | Optimized |
|---|---|---|
| Mean compliance over the load cases (each divided by its uniform-design value), ± spread over the load samples | 1.87 ± 0.48 | 0.25 ± 0.06 |

That is about 1/7.4 of the reference. It was a single run, so the run-to-run spread is unknown. In a separate stress evaluation the peak von Mises stress rose, from about 8 to 15 MPa: the objective is stiffness, not strength.

![Drone frame: the reference and the design optimized from it at equal mass](p0/drone_h3_v3/comparison.png)

<sub>Reference outline derived from JeNo 5.1 by nochamo and Jéjé FPV (WE are FPV), CC BY 4.0, modified (rescaled, extruded)</sub>

Raw records are the JSON files in [`p0/`](p0/). Runs made before a solver bug was fixed are kept, marked as such, in [`p0/superseded/`](p0/superseded/).
