<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/media/logo-dark.svg">
  <img alt="trabec" src="docs/media/logo.svg" height="64">
</picture>

# trabec

**Grow 3D parts and 2.5D liquid cold plates for uncertain loads, vibration, and heat — from your browser or plain words.**

A matrix-free voxel topology-optimization engine in PyTorch with closed-form load uncertainty, surface convection (Robin BC), 2.5D laminar Stokes–Brinkman CHT, and a verified physics agent. Named after *trabecula*, the lattice inside bone that grows along the loads it carries.

[![Release](https://img.shields.io/github/v/release/younghwan91/trabec)](https://github.com/younghwan91/trabec/releases)
[![CI](https://github.com/younghwan91/trabec/actions/workflows/ci.yml/badge.svg)](https://github.com/younghwan91/trabec/actions/workflows/ci.yml)
[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/younghwan91/trabec/blob/main/notebooks/trabec_quickstart.ipynb)
[![Python](https://img.shields.io/badge/python-3.12+-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

[Try in Colab (T4)](https://colab.research.google.com/github/younghwan91/trabec/blob/main/notebooks/trabec_quickstart.ipynb) · [Showcases](#showcases) · [Studio](#run-your-own-part-in-the-browser) · [Guide](docs/guide.md) · [Results](docs/results/README.md) · [한국어](README.ko.md)

</div>

<p align="center">
  <img alt="Nine load cases act one after another on the block a drone frame is cut from; then the flat reference frame turns into the optimized one over 315 steps, coloured by von Mises stress" src="docs/media/drone-loads-to-shape.gif" width="760">
</p>

<p align="center"><sub>A real run of 315 FEM steps: starts from a flat 6 mm frame and grows into the full 24 mm block. Colour is peak von Mises stress across nine load cases.<br>
Reference outline derived from JeNo 5.1 by nochamo and Jéjé FPV (WE are FPV), CC BY 4.0, modified (rescaled, extruded). Surfaces smoothed for display.</sub></p>

<p align="center">
  <b>−62 %</b> worst-case compliance (<code>wall_bracket</code>, σ=30°) · <b>27 → 73 Hz</b> drone mode 1 (equal mass, mostly depth) · <b>−44 %</b> chip ΔT vs straight fins (2.5D cold plate, laminar) · <b>STL / 3MF</b> ready
</p>

## Quick start

| Local Studio (UI) | Google Colab (no install) | Command line |
|---|---|---|
| `git clone https://github.com/younghwan91/trabec && cd trabec`<br>`uv run --extra studio trabec studio` | [![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/younghwan91/trabec/blob/main/notebooks/trabec_quickstart.ipynb)<br>Free T4 GPU, exports STL/3MF | `uv run trabec p0 run problems/cantilever.yaml --out build/run`<br>~40 s on desktop CPU |

Requires [uv](https://docs.astral.sh/uv/) for local runs (Linux or Apple silicon macOS 14+). The studio opens locally with no account and no cloud bill; the CLI writes `design.stl`, `design.png`, and `final.json`.

## Showcases

### 2.5D CFD &amp; conjugate heat transfer (laminar)

<table>
<tr>
<td width="50%" valign="top"><img alt="Split animation of a 96x96 2.5D liquid cold plate (120 W, 4 asymmetric chips): left shows water velocity and streamlines weaving around organic aluminium pin-fins; right shows baseplate temperature ΔT dropping from 64.5 K open to 26.3 K on the final 0/1 cut" src="docs/media/coldplate-cht.gif" width="100%"><br><sub><b>Liquid cold plate (Stokes–Brinkman CHT).</b> 96×96 cells (60×60×3.5 mm, 120 W across 4 chips, Re ≈ 320 laminar). Left: coolant speed &amp; streamlines. Right: baseplate ΔT on a shared 0–74 K scale. 0/1 cut: 26.3 K mean (<b>−59 %</b> vs open 64.5 K, <b>−44 %</b> vs best straight fins 47.1 K) at Δp 11.5 Pa.</sub></td>
<td width="50%" valign="top"><img alt="Rotating 3D isometric view of the watertight extruded liquid cold plate STL (41,956 triangles, 60x60x3.5 mm) coloured by steady-state baseplate temperature rise above inlet coolant" src="docs/media/coldplate-3d.gif" width="100%"><br><sub><b>Watertight 3D extruded STL.</b> Direct extrusion of the 2.5D solid mask onto a 1.5 mm baseplate (41,956 tris, <code>watertight=True</code>, 9,002 mm³). Coloured by baseplate ΔT; z shown 2.6× for readability. Assumed laminar h_floor (Nu = 5.385); not turbulent RANS or 3D Navier–Stokes.</sub></td>
</tr>
</table>

<p align="center">
  <img alt="Three-panel shared-scale baseplate temperature comparison at 120 W: open cavity (64.5 K, 4.3 Pa), best thin straight parallel fins n=11 (47.1 K, 6.9 Pa), and 2.5D vascular topology-optimized cold plate (26.3 K, 11.5 Pa)" src="docs/media/coldplate-compare.png" width="760">
</p>

<p align="center"><sub>Same flow rate, channel height (2.0 mm), and 120 W chip layout on a shared 0–74 K scale. Run it locally: <code>uv run python -m trabec.examples.cold_plate --nx 96 --ny 96 --steps 110 --out build/coldplate</code></sub></p>

### Thermal conduction &amp; convection

<table>
<tr>
<td width="50%" valign="top"><img alt="An air-cooled heat sink (55,296 cells of 1.0 mm) turning in 3D, coloured by steady-state temperature rise above ambient air from cool cobalt radial lobes (1.7 K) to a hot orange-red chip core (4.6 K)" src="docs/media/fin-heatmap.gif" width="100%"><br><sub><b>Air-cooled crown (Robin BC).</b> 55,296-cell heat sink (1.0 mm, 242 steps converged on a free Colab T4). No fixed T = 0 wall: heat leaves exposed solid-void faces via an assumed constant h_conv = 500 W/(m²·K) (not CFD). Colour is ΔT above ambient air at 10 W (1.7–4.6 K).</sub></td>
<td width="50%" valign="top"><img alt="Animated cross-section heatmap sweeping across the 55,296-cell air-cooled heat sink (1.0 mm), revealing the fiery orange-red chip core rising through the concave funnel into cool cobalt radial lobes" src="docs/media/fin-cutaway.gif" width="100%"><br><sub><b>Inside the thermal core.</b> Moving x–z temperature slice across the same 55,296-cell heat sink (1.0 mm), from the hot chip core (4.5 K) to the cooled outer wings (1.8 K). Red line marks the cut plane.</sub></td>
</tr>
</table>

### Elasticity

<table>
<tr>
<td width="50%" valign="top"><img alt="The optimized drone frame turning; the arms are green to red, the motor mounts blue" src="docs/media/stress-turntable.gif" width="100%"><br><sub><b>Stress.</b> Peak von Mises stress over nine load cases on the optimized drone frame, from 0 (blue) to 6 MPa+ (red).</sub></td>
<td width="50%" valign="top"><img alt="Two drone frames bending in their first vibration mode; the flat one moves slowly, the optimized one much faster" src="docs/media/vibration.gif" width="100%"><br><sub><b>Vibration.</b> First natural frequency at equal mass, flying free: 27 Hz flat vs 73 Hz optimized (<a href="docs/results/README.md#how-much-is-depth">mostly depth</a>; ribbed reaches 63 Hz at ~2× the bend). Slowed 21×. <a href="docs/results/README.md#natural-frequencies">Numbers</a></sub></td>
</tr>
<tr>
<td width="50%" valign="top"><img alt="Two 73,728-cell wall brackets (1.25 mm) at 20% volume side by side: deterministic (sigma = 0 degrees, slate) with thin open arms and robust (sigma = 30 degrees, cobalt) with a wider upper arm and lower arch" src="docs/media/bracket-pair.gif" width="100%"><br><sub><b>Same material, two answers.</b> 73,728-cell wall brackets (1.25 mm, 20 % volume). Left: load straight down (σ = 0°). Right: load that swings (σ = 30°).</sub></td>
<td width="50%" valign="top"><img alt="Animated cross-section cutaway sweeping across the 73,728-cell wall bracket (1.25 mm), with coral cut faces revealing the hollow arch, bolt holes, and pin bore" src="docs/media/beam-section.gif" width="100%"><br><sub><b>Inside the structure.</b> Moving cutaway across the 73,728-cell wall bracket (1.25 mm). Coral marks the cut face through the bolt holes, pin bore, and hollow arch.</sub></td>
</tr>
</table>

<sub>Flat frame: Reference outline derived from JeNo 5.1 by nochamo and Jéjé FPV (WE are FPV), CC BY 4.0, modified (rescaled, extruded).</sub>

## Run your own part in the browser

<table>
<tr>
<td width="50%" valign="top"><img alt="The run page of trabec studio: a bridge deck (9,216 cells of 2.5 mm) forms an arch under three vehicle loads and a side wind while the step count rises and the objective curve falls to 5.7%" src="docs/media/studio-run.gif" width="100%"><br><sub><b>Watch it grow.</b> 9,216-cell bridge deck (2.5 mm, 196 steps on a free Colab T4) under three vehicle stations and side wind. Unfinished frames are marked not a result.</sub></td>
<td width="50%" valign="top"><img alt="The result page of trabec studio: a high-resolution wall bracket (73,728 cells of 1.25 mm) turns in 3D, then the side panel scrolls to Vibration and plays the 1,633 Hz first mode with a slate-cyan-amber-coral displacement ramp and load arrows hidden" src="docs/media/studio-result.gif" width="100%"><br><sub><b>Inspect &amp; vibrate.</b> 73,728-cell wall bracket (1.25 mm, free Colab T4) turned in 3D, then playing its 1,633 Hz first mode with clean displacement colouring and hidden arrows.</sub></td>
</tr>
</table>

- **Local-first, zero lock-in.** No account or cloud service needed; runs on CPU or [NVIDIA GPU](docs/guide.md#use-a-gpu) in English or Korean.
- **Start from a box or STL.** Place forces, supports, heat, solid, and void regions directly on the part, or pick from eight built-in studio examples.
- **Plain-language form edits.** With `ANTHROPIC_API_KEY` (`uv sync --extra agent`) or Claude Code, describe changes in words with consent, diff highlights, and one-click **Undo**.
- **Safe by design &amp; slicer-ready.** Unconverged or refused runs emit no numbers and no STL. Finished parts open straight in Bambu Studio, OrcaSlicer, PrusaSlicer, or UltiMaker Cura (or export as 3MF).

<sub>Walkthrough GIFs for setting conditions, conduction heat sinks, and the research dashboard are in the <a href="docs/guide.md#run-a-part-in-the-studio">guide</a>.</sub>

## What it buys

Worst-5 % load-direction compliance change versus a design optimized for the expected direction only (lower is stiffer):

| Part | Swing σ = 15° | Swing σ = 30° |
|---|---|---|
| Cantilever | −23 % [−29, −17] | −51 % [−62, −40] |
| Wall bracket | −38 % [−40, −37] | −62 % [−64, −60] |

9 random starts, 95 % intervals, 2.5 mm grids (`24 × 8 × 8` and `24 × 16 × 24`). The σ = 30° gains hold when [re-solved on 4× finer cells](docs/results/README.md#do-the-numbers-hold-on-a-finer-mesh) (−49 % and −62 %). **Most of this comes from planning for a sideways load at all**; whether knowing the exact spread σ adds more is [still undecided](docs/results/ablation/README.md#does-knowing-σ-help).

## Change a part by asking

```bash
uv run trabec edit problems/scenes/wall_bracket.yaml "Move the bolt holes down 5 mm" --out build/bracket.yaml
```

<p align="center">
  <img alt="Before and after pictures of a wall bracket scene: the four bolt pads and their tool clearance sit 5 mm lower, with grey outlines where they were" src="docs/media/agent-edit.png" width="640">
</p>

<p align="center"><sub>Before (left) and after (right). Grey outlines mark the old bolt pads; orange is tool clearance. The agent also grew the block 5 mm downward so the pads still fit.</sub></p>

**The agent proposes; the engine verifies; a person confirms.**

- Lists every exact change and renders before/after previews.
- Refuses unbuildable scenes, warns on detached loads/supports, and rejects unphysical heat.
- Uses the Claude API (`ANTHROPIC_API_KEY`) or Claude Code CLI ([setup](docs/guide.md#use-the-agent)).

## What it does

- **Closed-form load uncertainty.** Basis-load Gram matrix yields mean + k·std compliance with zero Monte Carlo sampling.
- **Four physics modes.** 3D elasticity, steady heat conduction (with optional design-dependent surface convection, Robin BC), one-way thermo-elasticity, and 2.5D laminar Stokes–Brinkman + two-layer CHT (`extrude_plate_mesh` outputs watertight 3D STL).
- **Matrix-free PyTorch FEM.** Multigrid-preconditioned CG on CPU or CUDA ([setup](docs/guide.md#use-a-gpu)), with `torch.matmul` element ops (`wall_bracket` 2.14× faster: 15.63 s → 7.29 s) and a sparse-tap self-adjoint 3D density filter (12.4× faster at `r = 3 h`: 79.6 ms → 6.4 ms, max diff 3.1 × 10⁻¹⁵).
- **Free-body &amp; modal analysis.** Inertia relief for airborne parts (drones) and natural frequencies on the same element matrix.
- **Post-cut stress &amp; printable mesh.** Reports von Mises stress on the cut 0/1 design per load case; `trabec export` writes smooth STL or 3MF.

Built on known methods: SIMP with density filter and projection, [MMA](https://doi.org/10.1002/nme.1620240207), and analytic compliance moments ([Guest and Igusa, 2008](https://doi.org/10.1016/j.cma.2008.04.009); [Dunning and Kim, 2013](https://doi.org/10.2514/1.J052183)).

## Examples

**Elasticity**

| Example | Boundary / Setup | What is uncertain |
|---|---|---|
| [Cantilever](problems/cantilever.yaml) | fixed wall | direction of the tip load |
| [Wall bracket](problems/wall_bracket.yaml) | four bolt pads | swing of the hanging load |
| [Bridge deck](problems/bridge_deck.yaml) | two end supports | side wind; vehicle at three stations |
| [Drone frame](problems/drone_frame.yaml) | free body (inertia relief) | crash direction; which foot lands first |

**Thermal conduction &amp; convection**

| Example | Boundary / Setup | What is uncertain |
|---|---|---|
| [Fin sink](problems/fin_sink.yaml) | conduction + surface convection (Robin BC, no T = 0 wall) | where the hot spot is |
| [Heat sink](problems/heat_sink.yaml) | pure conduction to T = 0 cold bars | where the hot spot is |

**2.5D CFD &amp; CHT (extruded to watertight 3D STL)**

| Example | Boundary / Setup | What is compared |
|---|---|---|
| [Cold plate](src/trabec/examples/cold_plate.py) | laminar Stokes–Brinkman + two-layer baseplate CHT (`Re ≈ 320`) | open cavity and best thin straight parallel fins (`n = 11`) |

**Thermo-elasticity (one-way coupled)**

| Example | Boundary / Setup | What is uncertain |
|---|---|---|
| [Heated bracket](problems/heated_bracket.yaml) | thermal strain + weight | heating power |

Any part made of boxes, cylinders, spheres, or a closed mesh needs no code: write a [scene file](problems/scenes/).

## Before you trust a result

- **Proof of concept.** Nothing here has been checked against a physical test.
- **Assumed values.** Most loads and material numbers are marked `assumed` in each file.
- **Stiffer does not mean stronger.** The objective is stiffness. Reported voxel stress depends on mesh size and assumed loads — it is not a strength check ([drone frame](docs/results/README.md#drone-frame-at-equal-mass)).
- **Not every case passes.** The bridge deck failed our own test for a benefit from uncertainty ([results](docs/results/README.md)).
- **No turbulent CFD, full 3D Navier–Stokes, plasticity, contact, or fatigue.** Surface convection (`fin_sink`) uses an assumed constant `h_conv` (not CFD). The 2.5D liquid cold plate (`cold_plate`) solves steady, laminar, constant-property Stokes–Brinkman flow with Hele-Shaw friction and an assumed laminar floor `h_floor` (`Nu = 5.385`) — no turbulence, inertia, buoyancy, or boiling.

## Documentation

| Document | Contents |
|---|---|
| [Guide](docs/guide.md) | studio walkthrough, research dashboard, Google Colab, CLI, scene files, agent, Modal, videos |
| [Colab notebook](notebooks/trabec_quickstart.ipynb) | run any example on a free T4 GPU or CPU and export STL/3MF |
| [Results](docs/results/README.md) | what was measured, how, and what failed |
| [Reference outline](problems/reference/README.md) | source and license of the drone comparison shape (Korean) |

## Contributing

Open an issue or PR into `develop`. Run `uv run ruff check .` and `uv run pytest -n auto -m "not fem and not gpu and not slow"` first.

## License

MIT — see [LICENSE](LICENSE). The drone reference outline is CC BY 4.0 ([credit](problems/reference/README.md)).
