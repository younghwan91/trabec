# Superseded P0 results (grounded void model)

These files were made before the void-grounding fix. During optimisation and in the uniform per-case scales, void cells
carried Emin, and the solver fixed every node that no design or solid cell touches. Each such
void cell was therefore a spring to ground. The designs were optimised on that model and their
J was scaled by the grounded scales. The 0/1 re-solve with the void removed was right, but it
was applied to designs that came from the wrong model.

- `wall_bracket_h5_q4_refused.json`, `wall_bracket_h2.5_q4.json`, `wall_bracket_q4_s30.png`:
  the wall_bracket Q4. At h 5 every sigma was refused (9 components); h 2.5 passed
  at 22.2 / 47.9 / 56.1 %.
- `drone_h3/`, `drone_h3_reference_vs_run.png`: the drone h 3 run from the reference (T4, cut at
  164 steps). Its 0/1 design was refused (2 components), so there is no equal-mass gain.

The results that replace them are one folder up. The files are kept as a record of the mistake.

## Problem v2 drone (after the void fix, superseded by Problem v3)

- `problem_v2/drone_h3/`, `problem_v2/drone_h3_reference_vs_run.png`: the drone h 3 re-run after
  the void fix under Problem v2 (four clamped post tops; T4, cut at 81 steps; 0/1 design refused,
  6 components). The diagnosis showed the clamped posts act as ground, so Problem v3 (inertia
  relief) replaced the problem. The v3 result is in
  `../drone_h3_v3/`.
