<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/media/logo-dark.svg">
  <img alt="trabec" src="docs/media/logo.svg" height="64">
</picture>

# trabec

**Grow 3D parts that stay stiff when the load does not come from where you expected.**

A voxel topology-optimization engine with load uncertainty built in, and an agent that sets up the physics from plain words.
Named after *trabecula*, the lattice inside bone that grows along the loads it carries.

[![Release](https://img.shields.io/github/v/release/younghwan91/trabec)](https://github.com/younghwan91/trabec/releases)
[![CI](https://github.com/younghwan91/trabec/actions/workflows/ci.yml/badge.svg)](https://github.com/younghwan91/trabec/actions/workflows/ci.yml)
[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/younghwan91/trabec/blob/main/notebooks/trabec_quickstart.ipynb)
[![Python](https://img.shields.io/badge/python-3.12+-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

[Studio](#run-your-own-part-in-the-browser) · [Colab](https://colab.research.google.com/github/younghwan91/trabec/blob/main/notebooks/trabec_quickstart.ipynb) · [Guide](docs/guide.md) · [Results](docs/results/README.md) · [한국어](README.ko.md)

</div>

<p align="center">
  <img alt="Nine load cases act one after another on the block a drone frame is cut from; then the flat reference frame turns into the optimized one over 315 steps, coloured by von Mises stress" src="docs/media/drone-loads-to-shape.gif" width="720">
</p>

<p align="center"><sub>A real run of 315 steps, FEM at every step. It starts from a flat 6 mm frame and may use the full 24 mm height of the block. Colour is the largest von Mises stress over the nine load cases, with each crash at its mean angle.<br>
Surfaces are smoothed for the pictures on this page.<br>
Reference outline derived from JeNo 5.1 by nochamo and Jéjé FPV (WE are FPV), CC BY 4.0, modified (rescaled, extruded)</sub></p>

## Quick start

```bash
git clone https://github.com/younghwan91/trabec && cd trabec
uv run --extra studio trabec studio
```

Your browser opens **trabec studio**: pick a part, change its loads, watch the shape grow, and download an STL. You need [uv](https://docs.astral.sh/uv/). It runs on Linux, and on Macs with Apple silicon (macOS 14 or later).

Prefer the command line? This optimizes a cantilever, cuts it to solid and void, and solves the cut shape again, in about 40 seconds on a desktop CPU:

```bash
uv run trabec p0 run problems/cantilever.yaml --out build/run
```

You get `design.stl`, `design.png`, and `final.json` with the re-solved numbers.

No local setup? Try it in Google Colab on a free T4 GPU: [Open in Colab](https://colab.research.google.com/github/younghwan91/trabec/blob/main/notebooks/trabec_quickstart.ipynb) ([notebook](notebooks/trabec_quickstart.ipynb)).

<p align="center">
  <img alt="Left: a box fixed to a wall with a load at its tip that may swing to either side. Right: the hollow beam the optimizer cuts from that box" src="docs/media/cantilever-fem-design.png" width="720">
</p>

<p align="center"><sub>Left: the block, the wall that holds it, and a tip load that may swing (σ = 30°). Right: the shape this command finds.</sub></p>

## Run your own part in the browser

<table>
<tr>
<td width="50%" valign="top"><img alt="trabec studio: a box is made 120 mm long, the force tool places a second load on its top, its size is typed as 250 N at the arrow, and the empty tool cuts a hole through the part" src="docs/media/studio-own.gif" width="100%"><br><sub><b>Make your own part.</b> Give a box its size, or open an STL, pick a tool, and press on it to place a force, a support or a hole. A force is typed at its arrow.</sub></td>
<td width="50%" valign="top"><img alt="trabec studio: the wall bracket is picked, its load goes from 100 N to 250 N and its swing from 30 to 50 degrees, the 3D preview follows, and the confirm window opens with the summary of the conditions" src="docs/media/studio-conditions.gif" width="100%"><br><sub><b>Set the conditions.</b> Pick a part, change a load and how far its direction swings, and read what the engine will work with before you confirm. Waiting times are cut.</sub></td>
</tr>
<tr>
<td width="50%" valign="top"><img alt="The run page of trabec studio: a bridge deck (9,216 cells of 2.5 mm) forms an arch under three vehicle loads and a side wind while the step count rises and the objective curve falls to 5.7%" src="docs/media/studio-run.gif" width="100%"><br><sub><b>Watch it grow.</b> A 9,216-cell bridge deck (2.5 mm, 196 steps on a free Colab T4) under three vehicle stations and side wind, shortened evenly. Until the end the page says that the shape is not a result.</sub></td>
<td width="50%" valign="top"><img alt="The result page of trabec studio: a high-resolution wall bracket (73,728 cells of 1.25 mm) turns in 3D, then the side panel scrolls to Vibration and plays the 1,633 Hz first mode with a slate-cyan-amber-coral displacement ramp and load arrows hidden" src="docs/media/studio-result.gif" width="100%"><br><sub><b>Look at the result.</b> A 73,728-cell wall bracket (1.25 mm, run on a free Colab T4) turned around in 3D, then playing its 1,633 Hz first vibration mode with clean displacement colouring and hidden arrows.</sub></td>
</tr>
<tr>
<td width="50%" valign="top"><img alt="The run page of trabec studio: branching fins grow between a heated base, a moving hot spot, and two cooled bars on a 16,384-cell heat sink (1.25 mm) until the objective curve falls to 4.8%" src="docs/media/studio-heat.gif" width="100%"><br><sub><b>Heat works the same way.</b> A 16,384-cell heat sink (1.25 mm, 186 steps on a free Colab T4) grows branching fins between a chip and two cold bars, shortened evenly.</sub></td>
<td width="50%" valign="top"><img alt="The research dashboard: a list of five example runs, the details of the bridge deck run with its falling objective curve, and its 3D shape turned with the pointer" src="docs/media/dashboard.gif" width="100%"><br><sub><b>Compare many runs.</b> The separate research dashboard, in Korean: a list of example runs, one run's convergence, and its shape with the loads. <a href="docs/guide.md#research-dashboard">How to start it</a></sub></td>
</tr>
</table>

<sub>The recorded bridge deck, wall bracket, and heat sink are real runs of the example files. They were started from the command line and are shown in the studio’s page.</sub>

- **It stays on your computer.** The studio needs no account and no cloud service, and a run costs nothing. It can use an [NVIDIA GPU](docs/guide.md#use-a-gpu). Only the optional update check and plain-language bar send anything, and only when you ask.
- **Bring your own part.** Start from a box of any size or an STL, then press or drag on it to say where it is held and loaded. Eight examples are there to begin with.
- **Fill conditions in plain words.** With your own `ANTHROPIC_API_KEY` (`uv sync --extra agent`) or Claude Code, a bar at the bottom updates the form after asking consent, highlights what changed, and offers one-click **Undo**.
- **You confirm before anything runs.** The studio shows every condition first, then the shape as it grows. A run that did not converge or was refused says so, and gives no numbers and no STL.
- **Send to your slicer or update in place.** Open a finished part in Bambu Studio, OrcaSlicer, PrusaSlicer, or UltiMaker Cura (or download a 3MF), and use **Updates** in the header to move an unchanged `main` clone to the latest release.

The page is in English, with a switch to Korean.

## What it does

- **Load uncertainty without sampling.** Loads are combinations of a few basis loads, so the mean and spread of compliance come out in closed form. The objective is mean + k·std for each load case.
- **Three kinds of physics.** Elasticity, steady heat conduction (with optional design-dependent surface convection, Robin BC), and one-way thermo-elasticity.
- **Matrix-free FEM.** Multigrid-preconditioned CG in PyTorch, on CPU or CUDA ([setup](docs/guide.md#use-a-gpu)). `torch.matmul` element ops cut `wall_bracket` optimize time 2.14× (15.63 s → 7.29 s) with identical objectives.
- **Free-body parts.** A drone in the air has no fixed wall: loads are balanced by the inertia of the masses you give.
- **Natural frequencies.** A modal solver built on the same element matrix.
- **Stress of the final shape.** Every elastic run reports the von Mises stress of the cut design for each load case.
- **Printable output.** `trabec export` writes a smooth STL or 3MF.

The building blocks are known methods: SIMP with a density filter and projection, the [method of moving asymptotes](https://doi.org/10.1002/nme.1620240207), and the mean and variance of compliance under uncertain loads ([Guest and Igusa, 2008](https://doi.org/10.1016/j.cma.2008.04.009); [Dunning and Kim, 2013](https://doi.org/10.2514/1.J052183)).

## What it buys

The same bracket, the same amount of material, two answers:

<p align="center">
  <img alt="Two wall bracket designs: the one optimized for a load that hangs straight down has thin arms with holes, the one optimized for a swinging load has a solid upper arm" src="docs/media/bracket-comparison.png" width="720">
</p>

<p align="center"><sub>Left: optimized for a load that hangs straight down. Right: for one that swings (σ = 30°). One start of each.</sub></p>

The table compares trabec with a design made for the expected direction only. It shows the change in mean compliance over the worst 5 % of load directions, so lower is stiffer.

| Part | Swing σ = 15° | Swing σ = 30° |
|---|---|---|
| Cantilever | −23 % [−29, −17] | −51 % [−62, −40] |
| Wall bracket | −38 % [−40, −37] | −62 % [−64, −60] |

These are FEM solves from 9 random starts, with 95 % intervals, on small grids of 2.5 mm cells (24 × 8 × 8 and 24 × 16 × 24). The σ = 30° gains hold when the same shapes are [solved again on four times finer cells](docs/results/README.md#do-the-numbers-hold-on-a-finer-mesh) (−49 % and −62 %). **Most of this comes from planning for a sideways load at all.** Two plain load cases, one straight and one sideways, get about as far, and whether knowing the exact spread adds more is [still undecided](docs/results/ablation/README.md#does-knowing-σ-help).

### Gallery

#### Elasticity

<table>
<tr>
<td width="50%" valign="top"><img alt="The optimized drone frame turning; the arms are green to red, the motor mounts blue" src="docs/media/stress-turntable.gif" width="100%"><br><sub><b>Stress.</b> The optimized drone frame. Colour is the largest von Mises stress over the nine load cases, from 0 (blue) to 6 MPa and above (red).</sub></td>
<td width="50%" valign="top"><img alt="Two drone frames bending in their first vibration mode; the flat one moves slowly, the optimized one much faster" src="docs/media/vibration.gif" width="100%"><br><sub><b>Vibration.</b> First natural frequency at the same mass, flying free with motors and payload: 27 Hz for a flat frame, 73 Hz optimized. <a href="docs/results/README.md#how-much-is-depth">Most of that is depth</a>: a simple ribbed frame reaches 63 Hz, but bends about twice as much under the design loads. Slowed 21 times, motion exaggerated. <a href="docs/results/README.md#natural-frequencies">Numbers</a></sub></td>
</tr>
<tr>
<td width="50%" valign="top"><img alt="Two 73,728-cell wall brackets (1.25 mm) at 20% volume side by side: deterministic (sigma = 0 degrees, slate) with thin open arms and robust (sigma = 30 degrees, cobalt) with a wider upper arm and lower arch" src="docs/media/bracket-pair.gif" width="100%"><br><sub><b>Same material, two answers.</b> High-resolution wall brackets (73,728 cells of 1.25 mm, 20 % volume). Left: load straight down (σ = 0°). Right: load that swings (σ = 30°).</sub></td>
<td width="50%" valign="top"><img alt="Animated cross-section cutaway sweeping across the 73,728-cell wall bracket (1.25 mm), with coral cut faces revealing the hollow arch, bolt holes, and pin bore" src="docs/media/beam-section.gif" width="100%"><br><sub><b>Inside.</b> A moving cutaway across the 73,728-cell wall bracket (1.25 mm). Coral marks the cut face, revealing the bolt holes, pin bore, and hollow arch.</sub></td>
</tr>
</table>

<sub>Flat frame: Reference outline derived from JeNo 5.1 by nochamo and Jéjé FPV (WE are FPV), CC BY 4.0, modified (rescaled, extruded)</sub>

#### Thermal conduction &amp; convection

<table>
<tr>
<td width="50%" valign="top"><img alt="An air-cooled heat sink (55,296 cells of 1.0 mm) turning in 3D, coloured by steady-state temperature rise above ambient air from cool cobalt radial lobes (1.7 K) to a hot orange-red chip core (4.6 K)" src="docs/media/fin-heatmap.gif" width="100%"><br><sub><b>Surface convection (Robin BC).</b> 55,296-cell air-cooled heat sink (1.0 mm, 242 steps converged on a free Colab T4). No fixed T = 0 wall: heat leaves exposed solid-void faces via an assumed constant h_conv = 500 W/(m²·K) (not CFD). Colour is ΔT above ambient air at 10 W (1.7–4.6 K).</sub></td>
<td width="50%" valign="top"><img alt="A conduction heat sink (32,000 cells of 1.0 mm) turning in 3D, coloured by steady-state temperature rise above two fixed T = 0 cold bars from blue bars (0.0 K) to a warm bottom chip plate (5.5 K)" src="docs/media/heat-sink-heatmap.gif" width="100%"><br><sub><b>Pure conduction.</b> 32,000-cell heat sink (1.0 mm, 191 steps converged on a free Colab T4) conducting heat to two fixed T = 0 cold bars with insulated sides. Colour is ΔT above the cold bars at 10 W (0.0–5.5 K).</sub></td>
</tr>
</table>

## Change a part by asking

```bash
uv run trabec edit problems/scenes/wall_bracket.yaml "Move the bolt holes down 5 mm" --out build/bracket.yaml
```

<p align="center">
  <img alt="Before and after pictures of a wall bracket scene: the four bolt pads and their tool clearance sit 5 mm lower, with grey outlines where they were" src="docs/media/agent-edit.png" width="720">
</p>

<p align="center"><sub>Left: before. Right: after, with grey outlines where the bolt pads were. Orange is space the part must leave free.<br>
The agent also grew the block by 5 mm at the bottom, so that the lower pads still fit.</sub></p>

The agent edits the scene: geometry, bolt holes, supports, loads, or the physics itself. The engine then does the checking:

- it lists exactly what changed and draws before and after;
- it refuses scenes that do not build, and warns when a load or support comes loose from the part;
- it estimates the temperature and sends unphysical heat back to the agent.

**A person confirms the conditions before an agent's scene can run.** The agent uses the Claude API when `ANTHROPIC_API_KEY` is set, and the Claude Code command line otherwise ([setup](docs/guide.md#use-the-agent)).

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
| [Heat sink](problems/heat_sink.yaml) | pure conduction to T = 0 cold bars | where the hot spot is |
| [Fin sink](problems/fin_sink.yaml) | conduction + surface convection (Robin BC, no T = 0 wall) | where the hot spot is |

**Thermo-elasticity (one-way coupled)**

| Example | Boundary / Setup | What is uncertain |
|---|---|---|
| [Heated bracket](problems/heated_bracket.yaml) | thermal strain + weight | heating power |

A part made of boxes, cylinders, spheres, or a closed mesh needs no code: write a [scene file](problems/scenes/).

## Before you trust a result

- **This is a proof of concept.** Nothing here has been checked against a physical test.
- **Most loads and material values are assumptions**, marked `assumed` in each file.
- **Stiffer does not mean stronger.** The objective is stiffness. The reported stress depends on the mesh and on assumed loads, so it is no strength check. The [drone frame](docs/results/README.md#drone-frame-at-equal-mass) shows both numbers at equal mass.
- **Not every case passes.** The bridge deck failed our own test for a benefit from uncertainty. See the [results](docs/results/README.md).
- **No fluid flow, plasticity, contact, or fatigue.** Surface convection (`fin_sink`) uses an assumed constant `h_conv` on exposed solid-void faces, not conjugate heat transfer (no airflow, buoyancy, pressure drop, or channel-spacing physics).

## Documentation

| Document | Contents |
|---|---|
| [Guide](docs/guide.md) | the studio, the research dashboard, Google Colab, commands, scene files, the agent, Modal, videos |
| [Colab notebook](notebooks/trabec_quickstart.ipynb) | run any example in Google Colab (T4 GPU or CPU) and export STL/3MF |
| [Results](docs/results/README.md) | what was measured, how, and what failed |
| [Reference outline](problems/reference/README.md) | source and license of the drone comparison shape (Korean) |

## Contributing

Open an issue or a pull request into `develop`. Run `uv run ruff check .` and `uv run pytest -n auto -m "not fem and not gpu and not slow"` first.

## License

MIT, see [LICENSE](LICENSE). The drone reference outline is CC BY 4.0 ([credit](problems/reference/README.md)).
