# What the variance term adds

The objective is mean + k·std of the compliance under an uncertain load direction. This separates two things it does: know the direction distribution (k = 0 already does), and penalise the variance (k > 0). A second study asks whether [knowing the distribution is needed at all](#does-knowing-σ-help).

The arms, metrics, noise rule and what would count as "adds nothing useful" were [committed before the runs](../../../experiments/ablation/prereg.yaml), with the earlier results already seen and named there. Every number is a float64 FEM solve of the 0/1 design with the void removed, judged on 100,000 load directions that no optimisation used. Each arm ran from the same 9 random starts.

## Answer

**With k = 1 the term is useful at σ = 30° and buys nothing in the tail at σ = 45°.** At 30° it cuts the std by 31 to 48 % at no resolved cost in the mean, and the mean of the worst 5 % of directions (CVaR95) by 7 to 8 %. It is still the small part of the gain: at 30°, knowing the distribution gives 91 % (cantilever) and 95 % (bracket) of the way from the deterministic design to the k = 1 design on CVaR95. That share is not proof that σ is needed: two plain load cases that never see σ get about as far ([below](#does-knowing-σ-help)).

**k = 3 is mixed.** It cuts the std by 65 to 78 % but raises the mean by 7 to 14 %, and only on the bracket does the tail gain from that trade.

![Change of mean, std and CVaR95 against k = 0](ablation.png)

<sub>Paired by start, mean and 95 % interval over 9 starts. Shaded: a gain below the 5 % set in advance as useful.</sub>

| Change against k = 0, [95 % interval] | Mean | Std | CVaR95 | Run-to-run spread of CVaR95 | Reading set in advance |
|---|---|---|---|---|---|
| Cantilever, σ 30°, k = 1 | +0.1 % [−1.7, +1.8] | −48 % [−54, −43] | **−8.2 %** [−9.8, −6.6] | 2.7 % | useful |
| Cantilever, σ 45°, k = 1 | +4.8 % [+0.7, +8.9] | −25 % [−48, −3] | +1.5 % [−4.0, +7.0] | 5.4 % | null |
| Wall bracket, σ 30°, k = 1 | −1.5 % [−3.0, −0.0] | −31 % [−35, −26] | **−7.2 %** [−8.1, −6.3] | 1.0 % | useful |
| Cantilever, σ 30°, k = 3 | +13.5 % [+8.5, +18.5] | −76 % [−84, −67] | −2.1 % [−6.7, +2.5] | 4.9 % | undecided |
| Cantilever, σ 45°, k = 3 | +13.5 % [+8.4, +18.5] | −78 % [−99, −57] | +3.7 % [−2.0, +9.4] | 5.5 % | null |
| Wall bracket, σ 30°, k = 3 | +6.6 % [+5.0, +8.2] | −65 % [−69, −61] | **−7.5 %** [−8.4, −6.6] | 1.0 % | useful |

The values behind it (compliance over that of the uniform design, summed over the two load cases; mean ± stdev over 9 starts):

| Arm | Cantilever 30°: mean / std / CVaR95 | Cantilever 45° | Wall bracket 30° |
|---|---|---|---|
| Deterministic | 0.203 ± 0.011 / 0.068 ± 0.015 / 0.391 ± 0.053 | 0.245 ± 0.020 / 0.094 ± 0.021 / 0.430 ± 0.062 | 0.120 ± 0.002 / 0.052 ± 0.002 / 0.262 ± 0.007 |
| Three fixed directions | 0.172 ± 0.003 / 0.014 ± 0.002 / 0.212 ± 0.006 | 0.176 ± 0.003 / 0.011 ± 0.002 / 0.197 ± 0.005 | 0.087 ± 0.001 / 0.010 ± 0.001 / 0.115 ± 0.004 |
| k = 0 | 0.173 ± 0.002 / 0.013 ± 0.001 / 0.209 ± 0.006 | 0.177 ± 0.004 / 0.010 ± 0.001 / 0.197 ± 0.006 | 0.087 ± 0.001 / 0.008 ± 0.000 / 0.108 ± 0.001 |
| k = 1 | 0.173 ± 0.003 / 0.007 ± 0.001 / 0.191 ± 0.004 | 0.185 ± 0.008 / 0.008 ± 0.002 / 0.200 ± 0.011 | 0.085 ± 0.001 / 0.005 ± 0.000 / 0.100 ± 0.001 |
| k = 3 | 0.196 ± 0.011 / 0.003 ± 0.001 / 0.204 ± 0.010 | 0.201 ± 0.009 / 0.002 ± 0.002 / 0.204 ± 0.011 | 0.092 ± 0.002 / 0.003 ± 0.000 / 0.100 ± 0.001 |

- **Refused, unconverged or failed designs: 0 of 126**, in every arm.
- Three fixed directions are within 2 % of k = 0 on CVaR95 on the cantilever and 6.3 % [3.8, 8.8] worse on the bracket.
- On mean + 1·std, the score of the [earlier test](../README.md), k = 1 beats k = 0 by 3.3 % and 3.9 % at 30° and by nothing at 45°.

## Why the earlier test did not show it

It reported mean + 1·std only, which hides most of a change in the std, and compared the arms from three nearly identical starts (the uniform design plus 1 % noise). From those, k = 0 even looked 1.7 % better on the cantilever at 30°. That start is one point; from 9 random starts, k = 1 won on all 9.

## Limits

- Two small problems with assumed loads, one mesh size each, and an uncertain direction in one load case. The bracket was run at 30° only.
- Starts are random. From a near-uniform start, the usual one, the cantilever result above need not hold.
- The optimiser finds local optima, so a failure of k = 3 is not proof against the term. On the cantilever at 45°, before the 0/1 cut, the k = 3 designs score 7 % worse than the k = 0 designs on k = 3's own objective.
- The 5 % margin is a judgement: about the spread between two random starts.

## Deviations

- None in arms, seeds, metrics or rules. The clock rule ended the run at 9 of at most 12 starts (97 min).
- Added, and used in no verdict: the same metrics on the density before the 0/1 cut (`contrasts_grey`). There, k = 1 is 3.8 % better on CVaR95 on the cantilever at 45°, so the cut may be what loses that gain.

Raw records: [`ablation.json`](ablation.json). To repeat: `tools/variance_ablation.py run`, `judge`, `figure`.

## Does knowing σ help?

**Undecided, in all four conditions.** The k = 1 design was compared with a design that is never told σ: its swing load is two plain load cases, half on the nominal direction and half on the direction orthogonal to it, mean only. The question, margin and reading were [committed before the runs](../../../experiments/sigma_free/prereg.yaml) (commit [2e404e8](https://github.com/younghwan91/trabec/commit/2e404e8); the record names the local commit 673351e, which holds the same file). Same 9 starts, evaluation and exclusions as above.

The claim "knowing the distribution helps" would have been withdrawn if all eight intervals lay inside ±5 %, and kept for a condition if both of its intervals lay wholly above +5 %. Neither happened.

| Sigma-free against k = 1, [95 % interval]; positive: sigma-free is worse | CVaR95 | Mean + 1 std | Mean | Std | Run-to-run spread, CVaR95 / mean + 1 std | Reading set in advance |
|---|---|---|---|---|---|---|
| Cantilever, σ 15° | −0.6 % [−6.0, +4.8] | +7.1 % [+2.9, +11.3] | +11.3 % [+7.0, +15.6] | −70 % [−101, −39] | 5.9 % / 6.0 % | undecided |
| Cantilever, σ 30° | +3.0 % [−2.3, +8.4] | +3.1 % [−1.3, +7.6] | +3.2 % [−0.8, +7.2] | +1 % [−21, +24] | 7.1 % / 6.3 % | undecided |
| Wall bracket, σ 15° | −3.6 % [−5.1, −2.1] | −0.9 % [−2.2, +0.4] | +0.6 % [−0.8, +1.9] | −32 % [−40, −24] | 2.1 % / 2.0 % | undecided |
| Wall bracket, σ 30° | +4.3 % [+2.4, +6.1] | +2.2 % [+0.1, +4.2] | +0.8 % [−1.4, +2.9] | +25 % [+22, +27] | 2.5 % / 2.2 % | undecided |

- **σ 15° is the informative condition.** At 30° the k = 1 objective is itself close to a 55:45 mix of the same two loads. At 15° it is 85:15, so the sigma-free design spends too much on the sideways load: lower std, and on the cantilever a higher mean. That costs it mean + 1 std there, by an amount not resolved from 5 %, with no resolved cost in the tail. On the bracket its tail is better than that of k = 1, which minimises mean + 1 std and not the tail.
- **Either way, most of the gain over the nominal-direction design does not need σ.** This comparison decided nothing in advance. Change against that design, [95 % interval]:

| | CVaR95: sigma-free | CVaR95: k = 1 | Mean + 1 std: sigma-free | Mean + 1 std: k = 1 |
|---|---|---|---|---|
| Cantilever, σ 15° | −23 % [−32, −14] | −23 % [−29, −17] | −4 % [−11, +2] | −11 % [−15, −7] |
| Cantilever, σ 30° | −50 % [−62, −37] | −51 % [−62, −40] | −32 % [−42, −22] | −34 % [−42, −26] |
| Wall bracket, σ 15° | −41 % [−41, −40] | −38 % [−40, −37] | −22 % [−22, −22] | −21 % [−22, −21] |
| Wall bracket, σ 30° | −60 % [−61, −59] | −62 % [−64, −60] | −46 % [−47, −45] | −47 % [−49, −45] |

  The exception is the cantilever at 15° on mean + 1 std, where the sigma-free gain is not resolved.
- **The bracket at 30° depends on how the two loads are scaled.** trabec divides each case by its own compliance on the uniform design, which weighs the bracket's raw compliances 67:33. With one shared scale (a true 50:50) the sigma-free design is within 0.4 % of k = 1 there on both metrics: +0.2 % [−0.0, +0.4] on CVaR95 and +0.1 % [−0.0, +0.2] on mean + 1 std. At 15° it is −5.0 % [−7.2, −2.9] and −1.2 % [−3.1, +0.6]. This arm was planned as a check that decides nothing.
- **Refused, unconverged or failed designs: 0 of 81.**

**Limits.** Nine starts are too few for the cantilever, whose intervals are up to ±5.4 % wide against a ±5 % margin. Two small problems with assumed loads, one mesh size each, one swing case with a symmetric normal distribution in a plane. Half and half was one guess; no other split was tried. The k = 1 design is a local optimum of mean + 1 std, so this does not show what the best use of σ could give.

**Multiple comparisons.** Holm over the four conditions for each metric, on the test against +5 %, applied to "kept" only. "Withdrawn" needs all eight intervals inside at once, so it needs no correction. No condition reached the point where Holm mattered.

**Deviations.** None in arms, starts, metrics or rules. The recorded k = 1 (σ 30°) and nominal-direction designs were reused for 7 of the 9 starts, after 8 of 8 check designs came out bit for bit as recorded.

Raw records: [`sigma_free.json`](sigma_free.json) (its `p` values are against +5 %, not 0). To repeat: `tools/variance_ablation.py run` and `judge` with `--prereg experiments/sigma_free/prereg.yaml`.
