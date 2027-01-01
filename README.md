<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/media/logo-dark.svg">
  <img alt="trabec" src="docs/media/logo.svg" height="64">
</picture>

# trabec

**Grow 3D parts and 2.5D liquid cold plates for uncertain loads, vibration, and heat.**

Open-source PyTorch topology optimization that runs in your browser, on Colab, or from plain words — named after *trabecula*, the bone lattice that grows along real loads.

[![Release](https://img.shields.io/github/v/release/younghwan91/trabec)](https://github.com/younghwan91/trabec/releases)
[![Stars](https://img.shields.io/github/stars/younghwan91/trabec?style=flat)](https://github.com/younghwan91/trabec/stargazers)
[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/younghwan91/trabec/blob/main/notebooks/trabec_quickstart.ipynb)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

[Quick start](#quick-start) · [Showcases](#four-physics-one-engine) · [Studio](#use-it-in-your-browser) · [Results](#measured-results) · [Guide](docs/guide.md) · [한국어](README.ko.md)

</div>

<p align="center">
  <img alt="Nine load cases act one after another on the block a drone frame is cut from; then the flat reference frame turns into the optimized one over 315 steps, coloured by von Mises stress" src="docs/media/drone-loads-to-shape.gif" width="760">
</p>

<p align="center"><sub>315 FEM steps from a flat 6 mm frame to a full 24 mm block, coloured by peak von Mises stress across nine load cases. Reference outline derived from JeNo 5.1 (CC BY 4.0, modified).</sub></p>

<p align="center">
  <b>−62 %</b> worst-case swing compliance · <b>27 → 73 Hz</b> drone mode 1 · <b>−44 %</b> chip ΔT vs straight fins (laminar 2.5D) · <b>STL / 3MF</b> ready
</p>

## Quick start

```bash
git clone https://github.com/younghwan91/trabec && cd trabec
uv run --extra studio trabec studio                                     # browser UI (no account, CPU or GPU)
uv run trabec p0 run problems/cantilever.yaml --out build/run           # 3D CLI (~40 s on desktop CPU)
uv run python -m trabec.examples.cold_plate --nx 96 --ny 96 --steps 110 # 2.5D cold plate + watertight STL (~4.6 min on T4)
```

- **No local setup?** [![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/younghwan91/trabec/blob/main/notebooks/trabec_quickstart.ipynb) — runs on a free T4 GPU and exports STL / 3MF.
- **What you need:** [uv](https://docs.astral.sh/uv/) on Linux or Apple silicon macOS 14+. CLI outputs `design.stl`, `design.png`, and `final.json`.

## Four physics, one engine

<table>
<tr>
<td width="50%" valign="top"><img alt="Split animation of a 96x96 2.5D liquid cold plate (120 W, 4 asymmetric chips): left shows water velocity and streamlines weaving around organic aluminium pin-fins; right shows baseplate temperature ΔT dropping from 64.5 K open to 26.3 K on the final 0/1 cut" src="docs/media/coldplate-cht.gif" width="100%"><br><sub><b>2.5D liquid cold plate (laminar CHT).</b> 96×96, 120 W across 4 chips (Re ≈ 320). <b>26.3 K</b> mean: −59 % vs open (64.5 K), −44 % vs best straight fins (47.1 K), Δp 11.5 Pa.</sub></td>
<td width="50%" valign="top"><img alt="An air-cooled heat sink (55,296 cells of 1.0 mm) turning in 3D, coloured by steady-state temperature rise above ambient air from cool cobalt radial lobes (1.7 K) to a hot orange-red chip core (4.6 K)" src="docs/media/fin-heatmap.gif" width="100%"><br><sub><b>3D air-cooled crown (Robin BC).</b> 55,296 cells (1.0 mm, free Colab T4). No fixed T = 0 wall; assumed constant h_conv = 500 W/(m²·K) (not CFD). ΔT 1.7–4.6 K at 10 W.</sub></td>
</tr>
<tr>
<td width="50%" valign="top"><img alt="Two drone frames bending in their first vibration mode; the flat one moves slowly, the optimized one much faster" src="docs/media/vibration.gif" width="100%"><br><sub><b>Vibration (free-body modal).</b> Equal mass, flying free: 27 Hz flat vs 73 Hz optimized (<a href="docs/results/README.md#how-much-is-depth">mostly depth</a>; ribbed hits 63 Hz at ~2× the bend). Slowed 21×.</sub></td>
<td width="50%" valign="top"><img alt="Two 73,728-cell wall brackets (1.25 mm) at 20% volume side by side: deterministic (sigma = 0 degrees, slate) with thin open arms and robust (sigma = 30 degrees, cobalt) with a wider upper arm and lower arch" src="docs/media/bracket-pair.gif" width="100%"><br><sub><b>Robust elasticity (σ = 0° vs 30°).</b> 73,728-cell wall brackets (1.25 mm, 20 % volume). Same mass; right side expects a swinging load.</sub></td>
</tr>
</table>

<p align="center">
  <img alt="Three-panel shared-scale baseplate temperature comparison at 120 W: open cavity (64.5 K, 4.3 Pa), best thin straight parallel fins n=11 (47.1 K, 6.9 Pa), and 2.5D vascular topology-optimized cold plate (26.3 K, 11.5 Pa)" src="docs/media/coldplate-compare.png" width="760">
</p>

<p align="center"><sub>Same flow rate, 2.0 mm channel height, and 120 W chip layout on a shared 0–74 K scale.</sub></p>

<details>
<summary><b>More visuals</b> — watertight 3D cold-plate STL, thermal cutaway, bracket cutaway, stress turntable</summary>

<table>
<tr>
<td width="50%" valign="top"><img alt="Rotating 3D isometric view of the watertight extruded liquid cold plate STL (41,956 triangles, 60x60x3.5 mm) coloured by steady-state baseplate temperature rise above inlet coolant" src="docs/media/coldplate-3d.gif" width="100%"><br><sub><b>Watertight 3D cold-plate STL.</b> 41,956 tris, <code>watertight=True</code>, 9,002 mm³ (z shown 2.6×).</sub></td>
<td width="50%" valign="top"><img alt="Animated cross-section heatmap sweeping across the 55,296-cell air-cooled heat sink (1.0 mm), revealing the fiery orange-red chip core rising through the concave funnel into cool cobalt radial lobes" src="docs/media/fin-cutaway.gif" width="100%"><br><sub><b>Air-cooled core cutaway.</b> x–z temperature slice from 4.5 K core to 1.8 K wing tips.</sub></td>
</tr>
<tr>
<td width="50%" valign="top"><img alt="Animated cross-section cutaway sweeping across the 73,728-cell wall bracket (1.25 mm), with coral cut faces revealing the hollow arch, bolt holes, and pin bore" src="docs/media/beam-section.gif" width="100%"><br><sub><b>Wall-bracket cutaway.</b> Hollow arch, bolt holes, and pin bore (73,728 cells, 1.25 mm).</sub></td>
<td width="50%" valign="top"><img alt="The optimized drone frame turning; the arms are green to red, the motor mounts blue" src="docs/media/stress-turntable.gif" width="100%"><br><sub><b>Drone stress turntable.</b> Peak von Mises stress across nine load cases (0–6 MPa+).</sub></td>
</tr>
</table>

<sub>Flat frame: Reference outline derived from JeNo 5.1 by nochamo and Jéjé FPV (WE are FPV), CC BY 4.0, modified (rescaled, extruded).</sub>

</details>

## Use it in your browser

<table>
<tr>
<td width="50%" valign="top"><img alt="The run page of trabec studio: a bridge deck (9,216 cells of 2.5 mm) forms an arch under three vehicle loads and a side wind while the step count rises and the objective curve falls to 5.7%" src="docs/media/studio-run.gif" width="100%"><br><sub><b>Watch it grow.</b> 9,216-cell bridge deck (196 steps on a free Colab T4). Unfinished frames are marked not a result.</sub></td>
<td width="50%" valign="top"><img alt="The result page of trabec studio: a high-resolution wall bracket (73,728 cells of 1.25 mm) turns in 3D, then the side panel scrolls to Vibration and plays the 1,633 Hz first mode with a slate-cyan-amber-coral displacement ramp and load arrows hidden" src="docs/media/studio-result.gif" width="100%"><br><sub><b>Inspect &amp; vibrate.</b> 73,728-cell wall bracket turned in 3D, then playing its 1,633 Hz first mode.</sub></td>
</tr>
</table>

- **Local-first, bilingual.** Runs offline on CPU or [NVIDIA GPU](docs/guide.md#use-a-gpu) in English and Korean — no account, no cloud bill.
- **Box, STL, or 8 built-in examples.** Place forces, supports, heat, solid, and void regions directly on the part.
- **Safety gate &amp; slicer-ready.** Unconverged runs emit no numbers and no STL. Finished meshes open straight in Bambu Studio, OrcaSlicer, PrusaSlicer, or UltiMaker Cura (STL / 3MF).

## Edit parts in plain words

```bash
uv run trabec edit problems/scenes/wall_bracket.yaml "Move the bolt holes down 5 mm" --out build/bracket.yaml
```

<p align="center">
  <img alt="Before and after pictures of a wall bracket scene: the four bolt pads and their tool clearance sit 5 mm lower, with grey outlines where they were" src="docs/media/agent-edit.png" width="600">
</p>

**The agent proposes; the engine verifies; a person confirms.** Lists every exact diff with before/after previews, rejects unbuildable scenes, and works with `ANTHROPIC_API_KEY` (`uv sync --extra agent`) or Claude Code CLI ([setup](docs/guide.md#use-the-agent)).

## Measured results

| Benchmark | Baseline | Optimized | Caveat |
|---|---|---|---|
| **Cantilever** (worst-5 % compliance) | expected direction only | **−23 %** (σ=15°) · **−51 %** (σ=30°) | 9 seeds, 2.5 mm; 4× finer holds (−49 %) |
| **Wall bracket** (worst-5 % compliance) | expected direction only | **−38 %** (σ=15°) · **−62 %** (σ=30°) | 9 seeds, 2.5 mm; 4× finer holds (−62 %) |
| **Drone frame** (mode 1, equal mass) | 27 Hz flat frame | **73 Hz** (ribbed: 63 Hz) | [mostly depth](docs/results/README.md#how-much-is-depth); ~2× stiffer bend |
| **2.5D cold plate** (120 W, 4 chips) | 64.5 K open · 47.1 K fins (`n=11`) | **26.3 K** mean · **35.0 K** peak | Δp 11.5 Pa vs 4.3 / 6.9 Pa; laminar |

Most of the σ = 30° gain comes from planning for a sideways load at all; whether knowing the exact spread σ adds more is [still undecided](docs/results/ablation/README.md#does-knowing-σ-help). Full methodology, spreads, and failed cases live in [Results](docs/results/README.md).

## Examples

| Physics | Example | Setup | Uncertainty / baseline |
|---|---|---|---|
| Elasticity | [Cantilever](problems/cantilever.yaml) | fixed wall | tip load direction |
| Elasticity | [Wall bracket](problems/wall_bracket.yaml) | four bolt pads | swinging load |
| Elasticity | [Bridge deck](problems/bridge_deck.yaml) | two end supports | side wind; 3 vehicle stations |
| Elasticity | [Drone frame](problems/drone_frame.yaml) | free body (inertia relief) | crash direction; landing foot |
| Thermal + Robin | [Fin sink](problems/fin_sink.yaml) | surface convection (no T = 0 wall) | hot-spot location |
| Thermal | [Heat sink](problems/heat_sink.yaml) | conduction to T = 0 cold bars | hot-spot location |
| 2.5D CHT | [Cold plate](src/trabec/examples/cold_plate.py) | laminar Stokes–Brinkman + STL | open cavity &amp; straight fins (`n=11`) |
| Thermo-elastic | [Heated bracket](problems/heated_bracket.yaml) | thermal strain + weight | heating power |

Need a custom shape made of boxes, cylinders, spheres, or a closed mesh? Write a [scene file](problems/scenes/) with no code.

## Before you trust a result

- **Proof of concept.** Nothing here has been checked against a physical test, and most loads/materials are marked `assumed`.
- **Stiffer does not mean stronger.** The objective is stiffness. Reported voxel stress depends on mesh size — not a strength check ([drone frame](docs/results/README.md#drone-frame-at-equal-mass)).
- **Not every case passes.** The bridge deck failed our own test for a benefit from uncertainty ([results](docs/results/README.md)).
- **No turbulent CFD or 3D Navier–Stokes.** `fin_sink` uses an assumed constant `h_conv`; `cold_plate` is steady, laminar, constant-property Stokes–Brinkman with assumed `h_floor` (`Nu = 5.385`) — no turbulence, inertia, buoyancy, or boiling.

<details>
<summary><b>How it works</b> — solver speed &amp; references</summary>

- **Closed-form load uncertainty.** Basis-load Gram matrix yields mean + k·std compliance with zero Monte Carlo sampling.
- **Matrix-free PyTorch FEM.** Multigrid-preconditioned CG on CPU/CUDA ([setup](docs/guide.md#use-a-gpu)), `torch.matmul` element ops (`wall_bracket` 2.14× faster: 15.63 s → 7.29 s), and a sparse-tap self-adjoint 3D density filter (12.4× faster at `r = 3 h`: 79.6 ms → 6.4 ms, max diff 3.1 × 10⁻¹⁵).
- **Known methods.** SIMP with density filter and projection, [MMA](https://doi.org/10.1002/nme.1620240207), analytic compliance moments ([Guest &amp; Igusa, 2008](https://doi.org/10.1016/j.cma.2008.04.009); [Dunning &amp; Kim, 2013](https://doi.org/10.2514/1.J052183)), and regularized Borrvall–Petersson Stokes–Brinkman flow.

</details>

## Documentation

| Document | Contents |
|---|---|
| [Guide](docs/guide.md) | studio walkthrough, research dashboard, Colab, CLI, scenes, agent, Modal, videos |
| [Colab notebook](notebooks/trabec_quickstart.ipynb) | run any 3D example on a free T4 GPU or CPU and export STL / 3MF |
| [Results](docs/results/README.md) | what was measured, how, and what failed |
| [Reference outline](problems/reference/README.md) | source and license of the drone comparison shape (Korean) |

## Contributing

If `trabec` helps your research or hardware project, star the repo or share what you grew in [Issues](https://github.com/younghwan91/trabec/issues). PRs target `develop` — run `uv run ruff check .` and `uv run pytest -n auto -m "not fem and not gpu and not slow"` first.

## License

MIT — see [LICENSE](LICENSE). The drone reference outline is CC BY 4.0 ([credit](problems/reference/README.md)).
