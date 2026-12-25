# trabec guide

New here? Start with the [README](../README.md). [한국어](guide.ko.md)

- [Install and test](#install-and-test)
- [Command line](#command-line)
- [Bring your own part](#bring-your-own-part)
- [Use the agent](#use-the-agent)
- [Run on Modal](#run-on-modal)
- [Make a video](#make-a-video)

## Install and test

[uv](https://docs.astral.sh/uv/) sets up Python 3.12. Tests use one thread; `TRABEC_THREADS=<n>` changes that.

```bash
uv sync --extra dashboard --extra cloud --extra agent --group viz
uv run --extra dashboard --extra cloud --extra agent --group viz pytest -m "not fem and not gpu and not slow"
```

`fem` tests compare against CalculiX (`tools/install_calculix.sh`), `gpu` tests need CUDA, and `slow` tests take minutes each.

## Command line

```bash
uv run trabec p0 run problems/cantilever.yaml --out build/run      # one design: design.stl, design.png, check.json, final.json
uv run trabec export build/run                                     # smooth STL for printing (or --format 3mf)
uv run trabec p0 q4 problems/cantilever.yaml --out build/q4        # is the uncertainty-aware design different and better?
uv run trabec p0 profile problems/cantilever.yaml --out build/prof # time per phase
```

`--h` (cell size in mm), `--device`, `--precond`, `--threads` and `--max-iter` change the run.

Cut a long run into parts with `--max-seconds`, then call it again with the same arguments and `--resume`. It continues from `session.pt`, and refuses if the code or the conditions changed. `--max-iter` may change between parts.

**Coarse start (opt-in).** `--coarse-start` does the first 80 steps at twice the cell size, then continues from that design at the size you asked for. `--coarse-start 40` sets another number of steps.

- The objective, volume fraction and filter radius of the fine run are those of a normal run. The coarse steps and their time are recorded under `coarse_start` in `history.json` and `runtime.json`.
- It refuses, with the reason, when the grid has an odd number of cells along an edge, or when a load, support, solid part or keep-out is lost at twice the cell size.
- `--resume` works; `--init` cannot be combined with it.
- It is **not recommended**: in our test it missed the cost target on all three problems, and the designs were worse than the allowed spread on two ([results](results/README.md#does-a-coarse-start-save-work)).

A run that stops before it converges says so in its status: do not read its numbers as a result.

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

## Run on Modal

`cloud/modal_p0.py` runs the same commands on [Modal](https://modal.com) CPUs or GPUs (`cloud` extra).

```bash
modal run cloud/modal_p0.py --entry "-m trabec.cli" --common "p0 run problems/cantilever.yaml --out out/run" \
    --gpu none --spent-usd <total so far>
```

It works out the worst-case cost first and does not start if that passes `--max-usd` or `--budget-usd`. Results come back to `build/modal/`. [`ledger.md`](ledger.md) keeps the running total.

## Make a video

`trabec p0 run --record` stores the densities of a run, and `trabec.viz.video.render_video` turns them into MP4 or WebM.

```bash
uv run --group viz python tools/demo_video.py   # a 5-second clip from a synthetic record
```

Synthetic records are marked SYNTHETIC on every frame, and shapes that only a surrogate has seen are marked UNVERIFIED.
