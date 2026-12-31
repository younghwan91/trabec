# trabec guide

New here? Start with the [README](../README.md). [한국어](guide.ko.md)

- [Install and test](#install-and-test)
- [Run a part in the studio](#run-a-part-in-the-studio)
- [Research dashboard](#research-dashboard)
- [Use a GPU](#use-a-gpu)
- [Run in Google Colab](#run-in-google-colab)
- [Command line](#command-line)
- [Bring your own part](#bring-your-own-part)
- [Use the agent](#use-the-agent)
- [Run on Modal](#run-on-modal)
- [Make a video](#make-a-video)

## Install and test

Use trabec from a clone of the repository: the examples and sample scenes are not in the Python package, and it is not on PyPI. [uv](https://docs.astral.sh/uv/) sets up Python 3.12. The full test suite runs on Linux. The studio is also tested on macOS 15 with Apple silicon, and needs macOS 14 or later there; Intel Macs have no PyTorch build. On Windows, try WSL, which is untested. Tests use one thread; `TRABEC_THREADS=<n>` changes that.

```bash
uv sync --extra dashboard --extra cloud --extra agent --group viz
uv run --extra dashboard --extra cloud --extra agent --group viz pytest -m "not fem and not gpu and not slow"
```

`fem` tests compare against CalculiX (`tools/install_calculix.sh`, for Debian or Ubuntu on x86-64), `gpu` tests need CUDA, and `slow` tests take minutes each.

## Run a part in the studio

```bash
uv run --extra studio trabec studio
```

It opens `http://127.0.0.1:8780/`, or the next free port. `--port <n>` picks another one and `--no-browser` only prints the address. Ctrl+C ends the studio and the run that is under way.

- **Start from a box.** Enter its size on the first screen. You can change it later.
- **Open an STL.** The shape is the space the part may fill. It has to be one closed surface with at most 50,000 triangles. The studio reads it in millimetres; a scale of 25.4 turns inches into millimetres. STEP files are not read, so export an STL from your CAD program.
- **Place conditions.** Pick a tool on top (**Support**, **Force**, **Heat**, **Solid**, **Empty**), then press or drag on the part. A press with **Support** holds the whole side of a box. **Solid** and **Empty** go through the part. The list on the left shows what is set and what is missing; choose an item there, or on the part, to change it. Every place can also be typed in numbers.
- **Load cases and material.** Loads in one case act together, and the part is shaped for all cases. The materials in the list are typical handbook values.
- **Open a scene file.** The first screen also takes a [scene file](../problems/scenes/). The size of such a part stays as it is. A scene file that names a mesh is refused: open its STL instead, or use the [command line](#command-line).
- **Limit.** A run can have up to 200,000 cells.
- **Confirm.** The studio shows the engine's summary of the conditions, in English. The run uses a frozen copy of exactly those conditions. You can give the run a name to find it by; left empty, it is called like the part. This proves less than typing the digest at a terminal: another program on your computer could send the same request.
- **Stop and continue.** Closing the page leaves the run going. A run stops by itself after 300 steps. If it has not converged by then, **Continue** goes on from the last saved step, with a higher limit. A run you stop before that has to start again from the beginning; one you had already continued can go on.
- **Print it.** The result page opens the part in Bambu Studio, OrcaSlicer, PrusaSlicer or UltiMaker Cura if one is installed on the computer the studio runs on. The studio looks for them on the `PATH`, among Flatpaks, and in `/Applications` on a Mac. Everyone else downloads the 3MF, which carries its unit. Slicing and printing stay with the slicer.
- **Vibration.** The result of a part that carries forces can be asked for its natural frequencies. Give the density, and the weight of what rides on the part, such as a motor. The part is solved again with cells of half the size where that is possible; the closer the two numbers, the better they can be trusted. `trabec modes <run dir>` does the same from the command line. The optimization itself does not aim at a frequency.
- **Your files.** Everything is in `build/studio/`. Nothing there is cleaned up for you. Close the studio before you delete the folder; your past runs go with it.
- **Updates.** **Updates** at the top asks GitHub for the latest release, shows what is new and brings your clone to it. The studio starts again by itself, and your parts and results stay. It asks only when you press the button, or each time the page opens if you tick that. It does this only for an unchanged clone on `main`; otherwise it shows the commands. An update waits until no run is under way, and the new version may not be able to go on with a run that was stopped.
- **Plain-language conditions.** When your computer has `ANTHROPIC_API_KEY` (with `uv sync --extra agent`) or Claude Code (`claude` on `PATH`), a bar at the bottom of the conditions screen lets you describe a change in words. The first time you send one, it asks for consent because the request and current conditions are sent to Anthropic. Changed items are highlighted with what was assumed and a one-click **Undo**. You still review and start the run yourself.
- **Shared computers.** The studio answers only on `127.0.0.1`, but it has no login. Other accounts on the same computer can open it.

### Studio walkthrough

<table>
<tr>
<td width="50%" valign="top"><img alt="trabec studio: a box is made 120 mm long, the force tool places a second load on its top, its size is typed as 250 N at the arrow, and the empty tool cuts a hole through the part" src="media/studio-own.gif" width="100%"><br><sub><b>Make your own part.</b> Give a box its size, or open an STL, pick a tool, and press on it to place a force, a support, or a hole.</sub></td>
<td width="50%" valign="top"><img alt="trabec studio: the wall bracket is picked, its load goes from 100 N to 250 N and its swing from 30 to 50 degrees, the 3D preview follows, and the confirm window opens with the summary of the conditions" src="media/studio-conditions.gif" width="100%"><br><sub><b>Set the conditions.</b> Pick a part, adjust load magnitude and swing angle, and review the summary before confirming.</sub></td>
</tr>
<tr>
<td width="50%" valign="top"><img alt="The run page of trabec studio: branching fins grow between a heated base, a moving hot spot, and two cooled bars on a 16,384-cell heat sink (1.25 mm)" src="media/studio-heat.gif" width="100%"><br><sub><b>Conduction run.</b> A 16,384-cell heat sink (1.25 mm) growing between a chip and two T = 0 cold bars.</sub></td>
<td width="50%" valign="top"><img alt="A conduction heat sink (32,000 cells of 1.0 mm) coloured by steady-state temperature rise above two fixed T = 0 cold bars (0.0 to 5.5 K)" src="media/heat-sink-heatmap.gif" width="100%"><br><sub><b>Pure conduction heatmap.</b> 32,000-cell heat sink (1.0 mm, 191 steps) showing ΔT above the two cold bars at 10 W.</sub></td>
</tr>
</table>

## Research dashboard

A separate page for following many runs at once: lists, convergence curves, 3D shapes and spending. It was built for this project's own research, and its text is in Korean. Only Linux is tested.

<p align="center"><img alt="The research dashboard: a list of five example runs, the details of the bridge deck run with its falling objective curve, and its 3D shape turned with the pointer" src="media/dashboard.gif" width="520"></p>

```bash
mkdir -p build && cp dashboard/config.example.toml build/dashboard.toml
uv run --extra dashboard python -m dashboard --config build/dashboard.toml
```

Before the second command, set `roots` in `build/dashboard.toml` to the folder of your clone. The default is `~/git/trabec`. Then open `http://127.0.0.1:8770/`. It lists the runs under `build/`, except those of the studio.

## Use a GPU

`uv sync` installs the CPU build of PyTorch. For an NVIDIA GPU, replace it with the CUDA build, and keep uv from putting the CPU build back:

```bash
uv pip install --index-url https://download.pytorch.org/whl/cu132 "torch==2.16.0+cu132"
uv run --no-sync trabec p0 run problems/cantilever.yaml --out build/run --device cuda
```

This is the build the recorded GPU runs used (on Modal, Tesla T4). `trabec devices` lists the GPUs that PyTorch finds.

**In the studio.** Start it so that uv keeps the CUDA build, then choose the GPU under **Amount**, **Computes on**:

```bash
uv run --no-sync trabec studio
```

A GPU is not always faster. Seconds per optimization step of the cantilever, measured on 2026-12-30 (mean of the steps after the fifth):

| Cells | Desktop CPU (i5-13400, 4 threads) | Cloud CPU (4 cores) | Tesla T4 (2018), 2 cloud cores |
|---:|---:|---:|---:|
| 1,536 | 0.05 | 0.21 | 0.10 |
| 24,000 | 0.88 | 2.97 | 0.78 |
| 98,304 | 8.2 | not measured | 8.4 |

Newer GPUs were not measured.

AMD and Apple GPUs are not supported; the studio uses the CPU there.

## Run in Google Colab

Run any example without installing Python, `uv`, or CUDA locally using [notebooks/trabec_quickstart.ipynb](../notebooks/trabec_quickstart.ipynb) ([Open in Colab](https://colab.research.google.com/github/younghwan91/trabec/blob/main/notebooks/trabec_quickstart.ipynb)).

- **Runtime:** choose `Runtime → Change runtime type → T4 GPU` (free tier works; CPU also works).
- **Dependencies:** the notebook clones the repository and installs only the five lightweight packages Colab lacks (`trimesh`, `shapely`, `mapbox-earcut`, `rtree`, `threadpoolctl`), leaving Colab's preinstalled CUDA PyTorch (`2.14.1+cu130` at the time of testing) untouched.
- **Form controls:** pick an example (`cantilever`, `wall_bracket`, `fin_sink`, `heat_sink`, `heated_bracket`, `bridge_deck`, `drone_frame`), `h_mm`, `max_iter`, `tol_schedule`, `device` (`auto`/`cuda`/`cpu`), and export format (`stl`/`3mf`).
- **Safety gate:** metrics, `design.png`, and mesh export are shown only when both `converged` and `check_ok` are true, alongside the voxel stress caveat.
- **Measured on a free T4:** `cantilever.yaml` finished in ~51 s (188 steps, converged; `J: 2.0388 → 0.2006`) and exported `design_smooth.stl` (472.7 KiB).

To run headless from an SSH terminal or an agent, install [`google-colab-cli`](https://github.com/googlecolab/google-colab-cli) (`uv tool install google-colab-cli`) and run `colab new --gpu T4`, `colab upload`, `colab exec`, `colab download`, and `colab stop` — keeping Colab's preinstalled CUDA `torch` instead of running `uv sync`.

## Command line

```bash
uv run trabec p0 run problems/cantilever.yaml --out build/run      # one design: design.stl, design.png, check.json, final.json
uv run trabec export build/run                                     # smooth STL for printing (or --format 3mf)
uv run trabec mesh-error build/run                                 # optional: how much does the cell size change the numbers?
uv run trabec p0 q4 problems/cantilever.yaml --out build/q4        # is the uncertainty-aware design different and better?
uv run trabec p0 profile problems/cantilever.yaml --out build/prof # time per phase
uv run python -m trabec.examples.cold_plate --nx 96 --ny 96 --steps 110 --out build/coldplate # 2.5D laminar CHT + watertight STL
```

`--h` (cell size in mm), `--device`, `--precond`, `--threads` and `--max-iter` change the run.

`--tol-schedule relaxed` solves less accurately while optimizing. It needed 28 to 44 % of the solver iterations on five small problems, with [no measurable loss](results/README.md#can-the-solves-be-looser-while-optimizing). The reported numbers are still solved at 1e-8. Use the same option again with `--resume`.

Cut a long run into parts with `--max-seconds`, then call it again with the same arguments and `--resume`. It continues from `session.pt`, and refuses if the code or the conditions changed. `--max-iter` may change between parts.

A run that stops before it converges says so in its status: do not read its numbers as a result.

The run minimizes compliance, not stress, so it also reports the von Mises stress of the 0/1 design (`stress` in `final.json`). For each load case it gives:

- `peak` and `percentiles`: the root mean square over the uncertain load, `sqrt(E[vm²])`, in MPa. `peak` also says where it is and whether that cell touches a load or a support; `peak_away` leaves those cells out.
- `sampled_peak`: the spread of the peak over 1000 seeded loads. It is usually above `peak`, because the most stressed cell changes with the load.

These are cell-centre values on a voxel surface and do not converge with `h`: too high at loads, supports and inner corners, too low where a thin member bends. They are no strength check, and no safety factor is given. Heat conduction has no stress, and the file says so.

`mesh-error` takes a finished run and solves its 0/1 design again with every cell split into 2 × 2 × 2 and 4 × 4 × 4. It does not optimize again, and loads and supports keep their size in mm. `mesh_error.json` lists the mean and spread of each load case on the three meshes:

- If the second change is more than 0.7 of the first, the value is **not mesh-converged** and gets no error bar.
- Otherwise it gives an estimated error, assuming that further splits keep shrinking the change at the same rate. This is an estimate, not a bound. It covers the element size only, not the difference between stair-stepped cells and a smooth part.
- A mesh that would need too much memory or time (`--max-gb`, `--max-seconds`) is skipped, with the reason. The 4 × 4 × 4 mesh has 64 times the cells.

## Bring your own part

**Without code.** If boxes, cylinders, spheres, or a closed mesh describe the part, copy a [scene file](../problems/scenes/) and check it:

```bash
uv run python tools/scene_check.py my_part.yaml
```

**With code.** For anything else, such as a custom penalty or a reference design, add:

1. a module in `src/trabec/examples/` (domain, supports, load cases);
2. its entry in `EXAMPLES` in `src/trabec/examples/__init__.py`;
3. a yaml in `problems/` (cell size, volume fraction, σ, `k`, material).

The cantilever (`cantilever.py`, `cantilever.yaml`) is the smallest one to copy. Modules outside `examples/` stay generic, and `tests/test_boundaries.py` enforces it.

## Use the agent

```bash
uv run trabec draft "a wall shelf for 5 kg" --out build/shelf.yaml          # a first scene from words
uv run trabec edit problems/scenes/wall_bracket.yaml "double the load" --out build/heavier.yaml
uv run trabec scene confirm build/heavier.yaml --by <name> --yes            # a person reads and confirms
uv run trabec p0 run build/heavier.yaml --out build/heavier
```

- With `ANTHROPIC_API_KEY` set it uses the Claude API (`uv sync --extra agent`), otherwise the Claude Code command line. `TRABEC_AGENT_RUNNER=api|claude-code` and `TRABEC_AGENT_MODEL` override that.
- `scene confirm` prints every condition. At an interactive terminal you type the first 8 digits of the digest to record it. If a condition changes, the scene needs a new confirmation.
- Edits of an existing part work well. Drafts of new parts sometimes miss how the part is held or where a screw goes, so read the picture and the conditions.

**Does it set up what was asked?** The engine only proves that a scene builds. `trabec agent-bench` scores the physics:

```bash
uv run trabec agent-bench                                                  # only prints how many agent calls a run needs
uv run trabec agent-bench --live --repeats 3 --out build/agent-bench.jsonl # asks the agent: costs money or subscription usage
```

- The [items](../src/trabec/agent/bench_items.yaml) are 14 briefs and 8 edits: unit and direction traps, missing values, and requests outside the physics. An AI agent derived the expected values and no person has checked them; each item shows its derivation.
- An answer is judged by the problem it assembles (total load and where it acts, supports, material, uncertainty, and for edits everything that had to stay), not by its YAML. Whether it lists an assumption or refuses a request is found by keywords, the weakest check.
- The report gives a pass rate with a 95 % interval per category and keeps "does not build" apart from "builds but wrong". **No live run has been made yet, so there is no success rate to quote.**

## Run on Modal

`cloud/modal_p0.py` runs the same commands on [Modal](https://modal.com) CPUs or GPUs. It needs the `cloud` extra and a Modal login (`uv run --extra cloud modal setup`).

```bash
uv run --extra cloud modal run cloud/modal_p0.py --entry "-m trabec.cli" --common "p0 run problems/cantilever.yaml --out out/run" \
    --gpu none --timeout 540 --spent-usd <total so far>
```

It works out the worst-case cost and runs nothing if that passes `--max-usd` (default 0.10) or `--budget-usd`. With the default 10-minute timeout the worst case is just above 0.10, hence `--timeout 540`. Results and the running total (`spend.jsonl`) go to `build/modal/`. Note the total in [`ledger.md`](ledger.md) yourself: only `tools/test_remote.py` writes there.

## Make a video

`trabec p0 run --record` stores the densities of a run, and `trabec.viz.video.render_video` turns them into MP4 or WebM.

```bash
uv run --group viz python tools/demo_video.py   # two 8-second clips from synthetic records: build/video/scene_demo_*.webm
```

Synthetic records are marked SYNTHETIC on every frame, and shapes that only a surrogate has seen are marked UNVERIFIED.
