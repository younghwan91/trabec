# trabec studio: run your own part in the browser

Status: approved on 2026-12-28.

## Why

People who find the repository through a post want to try it on a part of their own. Today they can
run a command and look at files. The research dashboard has the pieces they need (editor, 3D
condition preview, live view, result viewer), but it is built for the author. In a fresh clone with
an empty home folder (2026-12-27) it listed no runs and no scenes, because it reads `~/git/trabec`;
the editor was off, needs a Tailscale origin and a passkey, and starts runs only on paid Modal.

**Done when** someone who has never seen the project clones it anywhere on Linux or on a Mac with
Apple silicon, runs one command, changes a load on an example, sees the shape grow, and downloads
an STL, without editing a config file and without an account.

## Goals

- One command opens the browser: `uv run --extra studio trabec studio`.
- Four steps: pick a part, set the conditions, run, look at the result.
- Runs on the visitor's own machine. It costs neither the visitor nor the author anything.
- English by default, Korean by a switch.

## Not in the first version

- The agent (`trabec draft`, `trabec edit`), Modal, a hosted site, accounts.
- STL upload as a design space, and drawing or resizing geometry in the browser. A visitor's own
  part comes in as a scene file; the form edits its conditions, not its shape.
- Windows (the command names WSL, which is untested), Intel Macs and macOS before 14: the locked
  PyTorch has no build for such Macs.

## It has failed if

- the first screen is empty or asks for configuration;
- an unconverged or refused shape looks like a result;
- the research dashboard changes behaviour;
- a click in the studio can spend money.

## Approaches

| | Approach | Trade-off |
|---|---|---|
| A | A visitor mode inside the research dashboard | Least new UI, but its job queue is tied to Modal, budgets and passkeys, so visitor changes put the research tool at risk |
| **B (chosen)** | A separate small app that reuses the form, drafts, preview, live and 3D modules | One more front end to maintain; the research dashboard stays as it is |

Also dropped: a new app from scratch (rewrites working, tested parts) and a hosted site (the author
would pay for every run).

## What the visitor sees

```text
1 Pick a part        cards for the examples, with physics, size and expected time; "Open a scene file"
2 Set conditions     3D preview on the left; loads, supports, swing, material amount, cell size on the
                     right; an engine refusal is shown at the field it names
  Confirm            a plain summary of the conditions and assumptions, a name, [Confirm and run]
3 Run                the shape as it grows, step count, objective curve, elapsed time, [Stop]
4 Result             3D shape, compliance mean and spread per load case, von Mises stress for elastic
                     parts, the limits from the README, [Download STL], [Change and run again]
```

Past runs stay listed on the first screen.

## Parts

**Command.** `trabec studio [--port N] [--no-browser]` in `cli.py` finds the checkout and starts
`python -m dashboard.studio` with the same interpreter. The engine does not import the dashboard.
Outside a checkout it says that the studio needs the cloned repository. A new `studio` extra holds
only `starlette` and `uvicorn`. A taken port moves on to the next free one.

**Server.** `dashboard/studio/`, its own Starlette app. All paths come from the checkout it was
started from; data goes to `build/studio/`. It reuses `files.py`, `live.py`, `editor/drafts.py`,
`editor/form.py` and `editor/preview.py`. Drafts and previews have fixed `build/editor/` paths, a
draft can start only from `problems/scenes/`, and `files.py` serves only `build/`; these become
parameters whose defaults keep today's behaviour. It never imports `editor/jobs.py`, `confirm.py`,
`passkey.py` or `budget.py`; a test checks this. As for the whole dashboard, it never imports
trabec, torch, numpy or scipy: the engine runs as a subprocess of the same interpreter, not
through `uv run`, which could replace a CUDA build of PyTorch.

**Page.** `dashboard/studio/web/`, plain ES modules like the current front end. It reuses
`viewer3d.js`, `scene-geom.js`, `live-geom.js` and `cut.js`. `editor.js` (2,641 lines, tied to
passkeys and spending) is not reused.

**Words.** Form errors, the change list, locked conditions, preview and draft messages, and the
viewer's labels and legend are Korean strings today. The Python side gains stable codes with their
values, and the viewer takes a word table. `viewer3d.js` also decides on a note by matching Korean
legend words; that becomes a key. Defaults keep the research dashboard's text
exactly as it is. The studio has one English and one Korean table; a test checks that both have the
same keys.

**Scene files.** An opened file is copied into `build/studio/`, with any confirmation removed and
`provenance.author` set to `editor`. A mesh scene is refused with the reason. The file's own cell
size and finer ones are allowed within the cell limit, not only the form's list of 1 to 10 mm.

**Runner.** One run at a time; more wait in a queue. Each is `trabec p0 run ... --live` in its own
process group. Stop sends SIGINT, then SIGTERM. States: queued, running, done, not converged,
refused, failed, cancelled, interrupted. After a restart, a run whose process is gone is
interrupted. Closing the studio stops the current run, so nothing keeps using the CPU unseen; queued
runs wait for a click after a restart. The STL comes from `trabec export` once a run is done.
Processes are looked up in /proc on Linux, and on macOS with `ps` and the kernel's own list of
arguments.

**Step limit.** A run stops at 300 steps by default. One that has not converged by then offers
[Continue], which resumes the same confirmed copy with a higher limit (`--resume`). So does one whose
unfinished design does not connect loads and supports yet: only a converged design is refused. A
continuation that was stopped or interrupted goes on from its last saved step, to the same limit.

**Results.** Numbers and the STL appear only for a converged run whose cut was accepted. Any other
end shows its state and reason, and a picture marked "not a result". If `trabec export` refuses the
smoothed surface of a good run, the numbers stay and the unsmoothed `design.stl` is offered, with
the reason.

**Research dashboard.** It scans all of `build/`, so it gets one change: it skips `build/studio/`,
as it already skips `build/editor/`.

## Confirmation

The engine accepts two ways to confirm a scene, `terminal` and `dashboard-passkey`. This adds a
third, `studio`:

- The server gives the confirm window a single-use token bound to the file's sha256, the conditions
  digest and the run settings. If any of them changed, nothing is written and nothing runs.
- The run uses a frozen copy with `confirmation: {by, at, digest, via: studio}`. The name is typed by
  the person and stays in local files.
- The window shows the engine's own summary, which is English only. The Korean page puts Korean
  headings around it and does not translate it, so no condition can get lost.
- This is weaker than a passkey: a local program could send the same request. It is accepted because
  the server is local and a run spends no money. `via` keeps it distinguishable.
- `CLAUDE.md` gains the rule that agents never confirm through the studio.

## Safety

The server binds 127.0.0.1. It answers only its own Host, and a POST needs its own Origin and JSON,
so another website cannot start a run. Uploaded YAML is loaded safely, with a size limit. Files are
served only from inside `build/studio/` and the example folder.

## Time and size

Measured on 2026-12-27 on Modal, 4 CPU cores and 4 threads, one run each (0.054 USD in all,
estimated). A visitor's machine will differ.

| Example | Cell size | Time | Outcome |
|---|---|---|---|
| Cantilever | 2.5 mm | 44 s | converged |
| Heat sink | 2 mm | 41 s | converged |
| Chip cooler | 2 mm | 40 s | converged |
| Heated bracket | 3 mm | 45 s | converged |
| Bridge deck | 5 mm | 53 s | converged |
| Wall bracket | 5 mm (its default) | 37 s | **refused**: the cut shape falls into separate pieces |
| Wall bracket | 4 mm | 39 s | converged |
| Wall bracket | 2.5 mm | over 280 s | not finished |

The wall bracket was timed from `problems/wall_bracket.yaml`. Its scene file, the shelf bracket and
the drone frame were not run: an agent wrote them, so a person has to confirm them first.

- A card shows its measured time with "on a 4-core cloud CPU". An example without one says "not
  timed yet".
- The studio starts the wall bracket at 4 mm, once its scene file is checked at that size. No card
  may start at a setting known to be refused.
- A refused run says why in plain words and offers a finer cell size.
- A busy computer is much slower: with other jobs at a load of 121 on 16 cores, the cantilever did
  not finish in 170 s.
- The first card is the cantilever. Examples too slow for a first try are marked "long run".
- While running, the page shows elapsed time and the pace of recent steps, not a promised end time.
- The form refuses more than 200,000 cells, the editor's present limit, and suggests a cell size
  that fits.

In the studio every run goes through the confirm window, so the agent-written examples work like
the others.

## Checks

- Unit tests for the token, the frozen copy, the queue, stop and restart.
- The research dashboard's existing tests pass unchanged.
- A browser test of all four steps on the cantilever, in English and Korean.
- The studio's tests and a real run to its STL on GitHub's macOS runner (Apple silicon).
- A fresh-clone test with an empty home folder, in a path other than `~/git/trabec`.

## Delivery

1. The `studio` confirmation, the word tables and the server with its runner.
2. The page and the browser tests.
3. README Quick start, guide and a screen-recording GIF for the follow-up post.

Each is one pull request into `develop`.

## Left to the builder

Visual details within the current dashboard's style, file names, API shapes and polling intervals.
