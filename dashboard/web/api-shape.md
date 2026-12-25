# Dashboard API shape

One section per `GET /api/<key>` endpoint; each body is its collector's return value (`dashboard/`).
Every `/api` answer carries `x-trabec-page`, the id of the server's page (a hash of `web/` at its
start): when it changes, the open page is an old one and says so.

## What is sent again, and what is kept

- **The seven sources and `/api/live`** carry an `ETag` of their content and `private, no-cache`: the
  browser asks each time whether it is still the same, and an unchanged source is a 304 without a
  body. `x-trabec-at` says when the server made the answer; it is no part of the content, and no
  body says when it was made (one time in it would make every answer a new one). `askServer(url,
  {have: tag})` says `same: true` for an answer the page holds already: it counts as answered now,
  nothing is parsed or drawn. What only time changes (진행 기록 that stands still) is looked at
  every 5 minutes (`CLOCK_MS` in `app.js`).
- **`/files/…?v=<version>`**: the version (`files.version`) is made of mtime and ctime in ns, size
  and inode. With the version the file has now it may be kept for good (`immutable`); without one,
  or with another, the answer is the file as it is now, with `no-cache`. `v` is only compared, never
  used to find a file. A refusal is `no-store`.
  The cut of a render to its part (`partPicture` in `cut.js`) is kept by that address too, and worked out
  once by a worker that reads the file from the browser's cache.
- **The page's own files** are asked for again at each load, except for a vendored release in a
  folder named after it (`/vendor/<name>/v<numbers>/`), which is kept for good.
- **Everything else** under `/api` (the editor, a live run's frame, density and curve) is `no-store`.
- **gzip** for JSON, the page's text files, `.stl` and `scene.json` from 1 kB on, each form with its own
  `ETag`; never for pictures, films or an answer to a `Range`. `Content-Length` is then the
  compressed size, not the file's.

One scan of a source serves all who ask while it runs, and no source waits for another's scan.

## What a source could not read

- An answer is strict JSON in UTF-8, whatever a record holds. A number that is none (`NaN`,
  `Infinity`, more digits than a float holds) is null; the rest of its record is there.
- Every loss is one line, `<root>/<path>: <why>`, in `errors` (`warnings` for state and scenes,
  `unlisted_errors` for a batch without a spend line). `path` is short for runs and batches:
  `<batch>/case-00.json, final.json`. The page words the reasons (`leftWhy` in `app.js`); one in
  Korean is shown as it is.
- A line stands for: a file that cannot be read, or is too large (32 MB for a record, 1 MB for a
  YAML file, whoever reads it), or nested deeper than 100 levels; the fields of a record that were
  made null; a folder that cannot be entered, once in each list that lacks its content; a name
  that is not UTF-8, once for the folder or file, whose content is left out. A file that is gone
  between two looks is no fault.
- `url` of a file (runs, media, scenes of live runs) ends in `?v=<version>`, see above.
- What was read from a file is kept by its version and read again only when that differs
  (`dashboard/records.py`); state, age and "still running" are worked out at each scan.

## Which part of the page waits for which source

Every source is asked at once and drawn when it answers; a part waits only for its own (`PARTS` in
`main.js` is the list the page runs on). Not here: `quiet(k)` stands in its place. Older data of a
source that failed stays, and the band over the view dates it.

| view | needs | also uses, and is complete without |
|---|---|---|
| 개요, headline | state, scenes, runs, spend, verdicts, media | prs (주의 only) |
| 개요, 새 설계 and 그 밖의 실행 | media; runs | runs for names and 3D |
| 개요, 진행 · 지출 · 판정 | state · spend · verdicts | |
| 내가 정할 것 | state (questions); scenes (conditions) | |
| 실행 | runs | |
| 그림·영상 | media | runs (names, 3D) |
| 지출 | spend | runs (names) |
| 연구 | verdicts (questions); state (lanes) | prs (the state of a lane's PR) |

A body counts as an answer only when it has what `SHAPE` in `app.js` asks for; anything else is a
failed source.

## `GET /api/state`

```jsonc
{
  "ok": true,                       // false: data is null, and errors explain why
  "missing": false,                 // true: no file has been there yet ("아직 없습니다", no fault)
  "source": "/…/state.json",
  "file_mtime": "2026-12-20T15:36:10Z",
  "errors": [],                    // the file cannot be read as the schema -> data is null
  "warnings": [],                  // "lanes[1] dropped: …"; a decision is "kept in part: …" with its bad fields null
  "data": {
    "updated_at": "2026-12-20T15:36:00Z",
    "overall": {"percent": 35, "estimate": true, "note": "…" },          // percent: 0-100 | null
    "phases": [{"id": "P0", "name": "FEM 강건 위상 최적화 기준선", "percent": 80, "estimate": true, "note": null}],
    "lanes": [{
      "id": "T8", "name": "최적화기", "summary": "one line",
      "status": "in_progress | review | fixing | waiting_merge | queued | done | blocked",
      "updated_at": "2026-12-20T15:30:00Z",
      "next": "next action, one line",
      "phase": "P0", "worktree": "p0-opt", "branch": "younghwan91/p0-opt",
      "pr": 19                       // int | null
    }],
    "decisions_pending": [{          // [] → the page shows a big "없음"
      "id": "d-connect", "title": "question for the owner",
      "detail": "context, one line" , "options": ["A", "B"], "since": "2026-12-20T13:10:00Z"
    }]
  }
}
```

The page sorts lanes by status (blocked, fixing, review, waiting_merge, in_progress, queued,
done), then by newest `updated_at`. Times must carry an explicit offset. Each `warnings` line is
shown as 주의; the rest of the state is still drawn.

## `GET /api/runs`

There is one row per case, newest first. The fields are those of `runs.collect_runs`.

```jsonc
{
  "runs": [{
    "id": "p0-opt/t8r5-drone-h6-gpu-20261220T150126Z/case-00",
    "source": "modal | local", "root": "p0-opt", "out_dir": "t8r5-drone-h6-gpu-20261220T150126Z", "case": "case-00",
    "editor": false,                 // true: a problem-editor run (a path segment starts `editor-`)
    "job": null,                     // the problem editor's job number (`editor-<job>-<stamp>`), else null; the page
                                     // says "작업 #1" where another run's folder stands
    "kind": "script | cli | tests | unknown",
    "example": "drone_frame", "h_mm": 6.0,
    "device": "cuda (Tesla T4)", "gpu": "T4 | none | null", "threads": 2,
    "iterations": 190,
    "stopped_by": "rule | max_iter | …", "converged": true,
    "converged_by": "objective | change | null",                         // NEW, see below
    "refused": "evaluate_binary: design is not connected: … | null",
    "returncode": 0,                 // int | null (null = no exit code, e.g. killed)
    "status": "ok | failed | unknown", // the process. Modal: ok with exit code 0, or 3 (the CLI's
                                     // "refused") with a refusal on record; local: never failed
                                     // unless its record says so, unknown while it writes
    "task": "optimisation | study | tests | measurement | null", // from the arguments, see below
    "refused": null, "components": 1, // why the FEM check refused the 0/1 design; pieces it is in
    "sigmas": null, "refused_sigmas": null, // a Q4 study: every sigma, those with a refused design
    "solver_converged": null,        // a measurement's linear solver (`converged` is an optimisation's)
    "volume_fraction": 0.0873,       // what the run was allowed | null
    "gain": 4.88,                    // mean compliance of the reference / of the design, minus 1, at equal mass; null unless
                                     // the design is confirmed ("fem") and plain (no flag below)
    "fem_record": "read | missing | unreadable | null", // the folder's final.json; null: no folder
    "unreadable": [],                // records of the folder that could not be read (also in `errors`)
    "resumed_from": null,            // the session it was continued from (--resume)
    "resumes": null, "chain": null,  // see "Continued runs"
    "error_tail": null,              // a failed Modal case: the last lines it printed, see below
    "seconds": 226.58,
    "J0": 5.4567, "J_final": 2.3135, "j_ratio": 0.424,
    "j_ratio_of": "design | step | null", // what J_final and j_ratio measure, see below
    "history": "build/…/history.json | null",
    "design": {"path": "build/…/design.stl", "url": "/files/<root>/build/…/design.stl?v=…",
               "bytes": 336084, "too_large": false} ,                    // null: no design.stl in the root
    "scene": {"path": "build/…/scene.json", "url": "/files/<root>/build/…/scene.json?v=…",
              "bytes": 5120},                                            // null: an old run, no scene.json
    "synthetic": null,               // true | null: a record says synthetic (null = no record says so)
    "unverified": null,              // true | null: a record says surrogate-only (never "verified")
    "supplementary": null,           // true | null: its 0/1 cut was repaired by connect_cut (badge "보조 결과(연결 보정)")
    "verification": "fem | unconverged | … | unknown | null", "verification_from": "final.json | null",
                                     // the run folder's own media.folder_label (null: no folder)
    "linked": null,                  // true: design.stl is reached through a link; verification is then "unknown"
    "curve": [{"iteration": 0, "j_ratio": 1.0}],                          // at most 200 points; [] if none
    "args": ["tools/opt_run.py", "problems/drone_frame.yaml", "--h", "6"],
    "started_at": "2026-12-20T15:01:26Z", // a stamp in a folder name, else null
    "ended_at": null, "written_at": null, // a local run: file time of its last record (ended_at null
                                     // while it is unfinished)
    "batch_cases": 1, "batch_usd": 0.0504, "batch_usd_estimate": true, "batch_worst_case_usd": 0.1954
  }],
  "errors": [],                      // a case that could not be read, or a value of it
  "left_out": [{"file": "wt/t8r5/case-00.json", "why": "Expecting value: …"}],  // the records whose runs are not in `runs`, in no other copy either
  "warnings": []                     // e.g. an output path outside the root, skipped unread
}
```

`j_ratio` is `J_final / J0`. `j_ratio_of: "design"`: `J_final` is the FEM evaluation of the finished
0/1 design (the CLI's own `J_final`, else `overall.J` of the run folder's final.json when it holds
FEM numbers and is neither refused, disconnected nor reached through a link; a run still writing has
none). `"step"`: no such value exists, so it is J of the last optimisation step, a grey density
(tools/opt_run.py's `J_run_last`, `J_opt_last` or the history's last row). `null`: no ratio. The page
shows a "design" value as the run's J/J0 and marks a "step" value "마지막 반복"; it never ranks one
against the other (best per problem, order, comparison). J/J0 compares only under one J0,
which goes with `volume_fraction`: the lowest J/J0 is of one problem, h and volume, its figure draws
the runs under its result's J0 and counts the others, and the volume stands with a run's name where
runs of that name differ in it. `curve` always holds the steps' own values, so its end differs from
a "design" value.

`task`: `p0 run` and tools/opt_run.py are an optimisation (a local history.json is one, too), `p0 q4`
a study, pytest tests; tools/bench_*, tools/stagnation_ab.py and `p0 profile` a measurement; anything
else null. Only an optimisation's design is unconverged, refused or the best of its problem.

**The state of a run.** `verification` "running" (its history says so, or final.json is still to
come) turns to "aborted" once no record was written for `media.ABORTED_AFTER_S`; a Modal case on
record is over, so it is never "running". Several problems hold together: `refused` (said first),
`status: "failed"` (the process broke) and `converged: false`. Until a local run ends, the other
records of its folder are an earlier run's: `refused`, `stopped_by`, `seconds`… are null.

**Continued runs.** `seconds`, `batch_usd` and `iterations` of a row: the first two are those of its
own part, so sums over rows stay right; the iterations count from the first part on. `chain`
{`parts`, `iterations`, `seconds`, `usd`, `usd_estimate`} gives all of them for the whole. A part that is not in the
list makes `parts` and both sums null; a part without a time or a price of its own that sum.

**Copies.** `copies` holds the ids of a Modal case's copies in other worktrees and of every local
folder whose history has the very same rows, their times included. A copy has no row of its own.

`error_tail` is the end of `stderr_tail`, else of `stdout`, of a Modal case that failed: at most 6
lines and 600 characters, null for any other run. Programs wrote it, so a line that looks like it
carries a secret (token, key, password, a URL with credentials, a long opaque string) is dropped
whole. The list shortens it to a reason ("제한 시간 520초 초과", "19 failed, 1054 passed").

`verification` is `media.folder_label` of the run's own folder: its records alone, never those
of a byte-identical copy elsewhere (the gallery labels a deduplicated file from its oldest copy's
folder). The page's green "FEM 확인" needs `verification: "fem"` and no flag below; every other
exit-0 run reads "실행 끝". A design reached through a link (the file or a folder on its way) is not
the shape the folder's records checked: `linked: true`, `verification: "unknown"`. A history
reached through a link is not read (no curve, flags, convergence or steps).
`design` and `scene` sit in the run's own directory (beside its history.json; for a Modal case,
the directory of its `design.stl` output, as the case names it: a linked file is not followed
to its target's folder) and are named only when they resolve inside the root.
`synthetic` comes from `synthetic: true` or `design_status: "synthetic"` in the case JSON, its
summary line or the history (top level, `result` or `options`), or a path naming SYNTHETIC;
`unverified` from `surrogate_only: true`, `verified: false` or `design_status: "surrogate"`, or
`info.charge == "surrogate"` on the history's last row. No writer sets these yet: a surrogate or
hybrid path that writes design.stl must write `surrogate_only: true` (or `design_status`) in its
history's `result`, or its design shows no UNVERIFIED badge.
`supplementary` follows `verdicts.is_supplementary`: `supplementary: true`, or a cut other than
"plain" in `options.cut` or the `cut` record (including the older "connected", which wrote no
label), or `--cut <not plain>` in a record's `args`, each checked at the record's top level and in
its nested `result` and `options`. The media gallery's `run_label` applies the same function.

`editor` is true for a run the problem editor started: a segment of its path starts with
`editor-` (`walk.is_editor_path`; the editor's runner writes `build/modal/editor-<job>-<stamp>/`).
The page marks such a row "편집기" (it is not evidence for a research verdict).

The page builds the run title from `example` and `h_mm`. If those are null, it uses `kind` and
`args`. The cost column shows `batch_usd`, and adds "N건 합계" when `batch_cases > 1`. A folded row
says "합계" only when its sum covers exactly its rows, else for how many runs it stands.

`batch_usd` is `usd_estimate` of the batch's summary.json, else its `usd` (`batch_usd_estimate` false
only when the summary says `estimate: false`): `spend.batch_cost`, which `/api/spend` uses too. A batch
with a summary and no case files is one row, its id `<root>/<out_dir>/summary` and its `case` null:
`final` (or `returncodes`) gives the exit code and `pytest_summary` the reason. `status` is "unknown"
when neither says how it ended.

## `GET /api/spend`

```jsonc
{
  "total": {"spent_usd": 0.5665, "cap_usd": 10.0, "remaining_usd": 9.4335, "estimate": true, "runs": 13, "duplicates_dropped": 2},
  // ledger_usd, ledger_cap_usd: the ledger header's own figures for the phase (null: not there)
  "phases": [{"phase": "P0 | P1 | P2 | reserve | editor", "spent_usd": 0.5665, "cap_usd": 1.25, "remaining_usd": 0.6835, "estimate": true, "runs": 13,
              "ledger_usd": 0.78, "ledger_cap_usd": 1.25}],
  // the spend so far by the rule the editor's budget uses: the larger of the ledger (plus editor
  // runs it does not list yet) and the run records
  "floor": {"usd": 0.78, "from": "ledger | records | null", "ledger_usd": 0.78, "unrecorded": [{"out_dir": "…", "usd": 0.0044}], "error": null},
  "unassigned": {"spent_usd": 0.0, "estimate": false, "runs": 0},
  // as_of: the header's "as of <date> ~<time> KST" (ISO, or a bare day), estimate: true when its
  // "source: …" names estimates; each null when the header does not say
  "ledger": {"usd": 0.78, "cap_usd": 10.0, "p0_usd": 0.78, "p0_cap_usd": 1.25, "as_of": "2026-12-23T03:02:00+09:00",
             "estimate": true, "source": "…/ledger.md", "file_mtime": "…",
             "missing": false,  // true: no ledger was ever there ("not yet"); one that is gone or unreadable has only `error`
             "error": null},
  "entries": [{"out_dir": "…", "root": "p0-opt", "date": "20261220T150126Z", "gpu": "T4 | none", "cpu": 2.0,
               "cases": 1, "usd": 0.0504, "estimate": true, "complete": true, "phase": "P0", "phase_from": "line | batch | rule *",
               "phase_assumed": true}],  // true: from a rule that fits everything; the page shows 미지정
  // Modal batches with a cost in their summary.json and no spend line: once per out_dir, the fields of
  // `entries`, `phase` the batch's own when it names one. In no total, phase or `floor` above.
  "unlisted": [{"out_dir": "…", "usd": 0.0805, "estimate": true, "phase": "P0", "…": "…"}],
  "unlisted_errors": [],             // a summary.json that could not be read, or a value of it
  "unpriced": [],                    // out_dirs of batches that ran and whose files hold no cost
  "errors": []
}
```

The headline is the larger of `ledger.usd` and `total.spent_usd`, which is the same rule the
runner's budget guard uses. The page names which one it used. For P0 it takes the larger of
`ledger.p0_usd` and the P0 row. The headline says as of when the ledger holds (`as_of`, else its file
time, called "원장 파일 시각") and 추정 when it is made of estimates. The line over time draws dated runs
only, from 0; what the ledger holds beyond the listed runs stands beside it as an amount. When the
ledger cannot be read, the headline and the phases are the sum of everything listed (`entries`,
`unlisted` and the editor's logged runs, once each) and the money left is an upper limit ("많아야"); the
editor's budget is not concerned, it refuses to run without the ledger. The list of runs shows `entries` and `unlisted` together (an `out_dir` is in one
of them only), says how many come from `unlisted`, and adds them to the headline only in that case.

## `GET /api/verdicts`

```jsonc
{
  "verdicts": [{
    "question": "Q1", "status": "none | pass | fail | refused | running | aborted | unknown | mixed",
    "examples": [{                   // one answer per example, by name; [] without a file that counts
      "example": "drone_frame", "status": "pass",
      "record": 0,                   // index in results of the record that answers; null: none does
      "records": [0]                 // all its records but the supplementary ones, newest first
    }],
    "supplementary_results": 0,      // files that never answer
    "unreadable": 0,                 // its files that are there and could not be read; alone they make it "unknown", never "none"
    "results": [{"status": "…", "pass": true, "complete": true, "example": "drone_frame", "h_mm": 6.0,
                 "supplementary": false, "badge": null,   // true: "보조 결과(연결 보정)"; repaired 0/1 cut
                 "repaired_designs": null, "label": null, // the file's own count and status text, if any
                 "rule": "…", "sigmas": {}, "passed_sigmas": [30], "invalid_sigmas": [], "error": null,
                 "root": "p0-cli", "path": "build/…/q4.json",
                 "at": "…", "at_from": "stamp | record | file", "file_mtime": "…"}]
  }],
  "errors": []
}
```

An example's answer is that of its newest record that finished, measured something and is not
supplementary, at whatever h. The question has the status all its examples share; when they differ
it is "mixed" (no rule that joins them is registered) and the page counts them, `통과 2 · 실패 1`.
"refused": every sigma was refused, so nothing was measured. A record without `complete: true` is
"running" while its run goes on, "aborted" once that is over (`dashboard/ended.py`).
`at` is the stamp of the record's folder, else a time in the record; the file's time is the last
resort, and the page then says `파일 시각`. `results` are newest first by `at`.

A file is supplementary when it says `supplementary: true` or names a 0/1 cut other than
"plain" (`options.cut`, e.g. "connect", or the older "connected" written before the label
existed). Its designs were joined by `connect_cut`, so it is listed with the badge and never
answers for its example.

Files under a problem-editor run (a path segment starting `editor-`) are never read: an editor
run is not evidence for a research question.

The question titles and pass criteria are fixed in the spec, so the page holds them as
constants. They are not part of the API.

## `GET /api/media`

The front end is `dashboard/web/media.js` (project covers, search, filters by kind, state and
folder, tiles by run) and `lightbox.js` (the full-size view, `#/gallery/<id>`, and two pictures
side by side, `#/gallery/<id>~<id>`). Rules are in the docstring of `dashboard/media.py`.

```jsonc
{
  "shape": 2,
  "projects": [{                     // the problems/*.yaml names under the roots, plus "other"
    "id": "drone_frame", "name": "drone_frame",   // "other" → name "기타" (only when non-empty)
                                     // "editor" → name "편집기": the problem editor's runs (only when non-empty)
    "count": 7,                      // files shown (newest version of each, deduplicated)
    "older": 0, "shown": 7, "capped": false,      // [media] max_items (500) caps the files per project
    "newest": "…",                   // null for an example with no media yet
    // projects also include names a run folder's own problem yaml declares (`problem: scan_part`)
    "runs": [{                       // one run folder in one worktree, newest first
      "run_id": "p0-cli/build/modal/t10-…/case-00/drone_h6", "worktree": "p0-cli",
      "folder": "build/modal/t10-…/case-00/drone_h6", "time": "…",
      "editor": false,               // true only in the "editor" project
      "verification": "fem | fem_final | synthetic | running | unconverged | … | unknown",  // least verified file
      "kinds": ["design", "graph", "still", "video"],
      "items": [{
        "id": "<blake2b-128 of the bytes>", "root": "p0-cli", "path": "build/…/design.png",
        "url": "/files/p0-cli/build/…/design.png?v=…",
        "media": "image | video", "kind": "design | video | still | graph",
        "media_type": "image/png", "bytes": 451635, "file_mtime": "…",
        "verification": "fem", "verification_from": "final.json | recording | provenance | path | … | null",
        "project_from": "record:runtime.json | provenance:<video>.provenance.json | scene:problem.yaml | name | path | none",  // path: editor
        "editor": false,             // a segment of its path starts `editor-`
        "given": false,              // true: the shape the run was given (`reference.*` beside its records), shown as
                                     // 참조 without the run's state; false when the reference was refused or is synthetic
        "gap": null,                 // only with "unknown": null no record; "unreadable" a record could not be read;
                                     // "folder" its provenance names a run folder not under this root; "recording" another recording
        "versions": 0,               // older versions of this file in the same folder
        "places": 1, "copies": [{"root": "…", "path": "…", "url": "…"}]   // same bytes elsewhere
      }],
      "older": 0, "older_items": []  // older versions, same item fields
    }]
  }],
  "hidden": {"count": 2208, "reasons": {"pytest_temp": 2208},
             // reasons: pytest_temp, partial, empty, thumbnail_cache, outside_root, link_in_root
             // (a dir link inside the root, not followed), secret, unreadable, truncated
             "excluded_dirs": 9, "excluded_names": {"__pycache__": 6, "scratch": 1}},  // not entered
  "total_found": 42, "unique": 42,
  "errors": []                       // see "What a source could not read"
}
```

`verification` is "fem" (FEM 확인) only with evidence about that very file: the final design
picture of a run whose records say it is a result (`run_label` in `dashboard/media.py`, the one
rule). From the CLI's records that is: final.json with FEM numbers and connected, history.json
(or docs/results' history_slim.json) `converged: true` with `stopped_by: "rule"` or a runtime.json
`status` that says converged, check.json `ok`, and, from a reference (`options.init:
"reference"`, or either file present), comparison.json at `equal_mass` with a reference.json
that was not refused. `result.json`/`run.json` count only with `verified: true`, FEM evidence
and a record that the run converged (`converged`, `result.converged` or the last `history` row's
`converged` true). A missing or unreadable record fails closed (미상). The final design
picture is a 설계 그림 that a FEM record names explicitly (`"design": "part"` → `part.png`) or that
is named exactly `design.png`, `design_final.png`, `final.png` or `final_design.png` (an
allow-list). Every other name is "unknown", whatever its stem (`x_final.png`,
`references_final.png`). A video whose own non-synthetic recording (`.npz` beside it) has a
"verified" event with FEM numbers is "fem_final", never a bare "fem", and only when `run_label`
says the run is a result; a recording alone verifies nothing. A video with no recording beside
it but a provenance file (`<video stem>.provenance.json`, `schema: trabec.run-video/1`, written by
tools/run_video.py) is labelled the same way from the run folder its `run_dir` names (relative to
the root, or absolute inside it), but only when that folder holds the recording named as its
`recording.path` ends with the `recording.sha256` it records, and, when it records
`video.sha256` (written since 2026-12-22; older files link on the recording alone), only while
the video has those bytes (`verification_from: "provenance"`). "fem_final" then needs the linked
run's own records to say it is a result; records beside the video do not count. Its project is
its `problem`. Folder gone, recording or video changed: "unknown". For every video, with a
recording beside it or not, a file that says `synthetic: true`, `run.converged: false` (or a "not
converged" `status`), `run.result: false` (or a "not a result" `status`) or `run.verified: false`
lowers its label to synthetic, unconverged, not_a_result or unverified; nothing it says raises one.
Frames, stills, inputs,
references, comparisons and graphs are "unknown"; they inherit only the less verified states.

A run that is not a result (or only a supplementary one) marks every file of its folder with the first state that applies:

| state | 표시 | when |
|---|---|---|
| `aborted` | 중단됨 — 결과 아님 | as `running`, but no record of the folder written for an hour, or its Modal case is on record with an exit code other than 0 and 3 (crashed, killed, timed out) |
| `running` | 진행 중 — 결과 아님 | history.json `stopped_by: "running"` (a checkpoint), or a history without final.json while no record says that the process ended |
| `refused` | 0/1 거부 — 결과 아님 | final.json or check.json `refused`, or a status "0/1 cut refused"; said before 미수렴 when both hold |
| `unconverged` | 미수렴 — 결과 아님 | history `converged: false` or `stopped_by` max_iter / max_seconds, or a status "not converged" |
| `check_failed` | 검사 실패 — 결과 아님 | check.json `ok: false`, or the 0/1 design not connected |
| `reference_refused` | 참조 거부 — 결과 아님 | reference.json `refused` (reference.png included) |
| `mass_refused` | 질량 불일치 — 결과 아님 | comparison.json `refused` or `equal_mass: false` |
| `not_a_result` | 결과 아님 | runtime.json `status` says "not a result" for another reason |
| `supplementary` | 보조 결과(연결 보정) | `verdicts.is_supplementary`, the rule the run list and 3D viewer use: a record with `supplementary: true`, or `options.cut` / top-level `cut` other than "plain" (`--cut connect`, the earlier "connected"), or `--cut <not plain>` in its `args`, at its top level or in its nested `result` / `options` |

Rank, least first: synthetic, aborted, running, refused, unconverged, check_failed,
reference_refused, mass_refused, not_a_result, supplementary, unverified, unknown, fem_final,
fem. The card chip on the page is
recomputed from the files the filters show.

The page shows fem as "FEM 확인", fem_final as "최종 FEM 확인" (with "영상 끝의 최종 설계만 FEM으로
확인했습니다. 중간 프레임은 확인 대상이 아닙니다." as tooltip and as lightbox caption text),
synthetic as "SYNTHETIC", unverified as "UNVERIFIED", unknown as "미상" and the states above as
in the table. Videos load nothing until they scroll into view; then the frame at 0.5 s is
their poster.

Files of the problem editor's runs (a path segment starting `editor-`, `walk.is_editor_path`)
form the project `"editor"` (편집기), listed after every example and before "other", whatever
their records name (`project_from: "path"`); their items and run cards say `editor: true`, and
their verification is `run_label`'s like every other run's.

`hidden.count` sums files, except two reasons that count roots: `outside_root` for a `build/` that
links outside its root (not walked), and `truncated` (the visit cap was hit). Dir links inside
pytest temp dirs (pytest's `<name>current`) are not counted.

## `GET /api/prs`

```jsonc
{"prs": [{"number": 19, "title": "…", "state": "open | draft | merged | closed",
  "head": "p0/task-spec-c", "base": "main", "url": "…", "updated_at": "…", "merged_at": null, "author": "…"}],
 "error": null}
```

A lane links to a PR when `lane.pr` matches a PR's `number`, or when `lane.branch` matches its
`head`.

## `GET /api/scenes`

Scene files (`schema: trabec.scene/1`) under each root's `problems/` and `build/`, listed once per
content (`also_in` names the other places). `state` is "not needed" (written by a human; an
agent's or the problem editor's scene needs a person's confirmation),
"confirmed", "stale" (confirmed, but the files no longer match the digest), "unconfirmed" or "unknown" (the
digest could not be computed here). `needs_confirmation` is true for the last three; those come
first and the page shows them under 내가 정할 것 with a "확인 필요" badge and `command`, the CLI
call that prints the conditions (confirming is `--yes` on it, never a page action).
`written_after` names what the digest covers and was written after the confirmation, by file times
(`kind`: "scene", "shape" or, with `at` null, a "missing" shape file); a run that writes its own
`reference.stl` over the scene's is such a case. `confirmation_says` is what the file says about
who confirmed it and when, whether or not it still holds; `confirmed_by` and `confirmed_at` are set
only while it does. `of_ended_run`: every copy lies in the folder of a run that is over. Such a
scene keeps its state and command, but it does not wait: `pending` leaves it out, and the page
lists it last, in a group of its own.
`said` is the request the scene was written from, whole: the reader checks the conditions against it.
Only one over 4000 characters (`scenes.MAX_SAID`) is cut there, and then `said_cut` is true.
`provenance.assumed` holds the lines of two writers, which are never mixed: `assumed` counts what the
agent assumed, `engine_notes` what the engine noted itself (`[engine] …`: grid, regions), of which
`engine_warnings` are warnings.
`assumed_lines` are the agent's, as they are written: the first 40 (`scenes.MAX_ASSUMED`), so there are
fewer than `assumed` when some are left out; `assumed_cut` of them were over 600 characters
(`scenes.MAX_ASSUMED_LINE`) and end in " …", between two words and never inside a number with its unit.

```jsonc
{
  "scenes": [
    {"name": "shelf_bracket", "root": "p0-baseline", "path": "problems/scenes/shelf_bracket.yaml",
     "also_in": [{"root": "p-confirm", "path": "problems/scenes/shelf_bracket.yaml"}],
     "author": "agent", "state": "unconfirmed", "needs_confirmation": true,
     "of_ended_run": false, "confirmed_by": null, "confirmed_at": null,
     "confirmation_says": null, "written_after": [], "said": "A bracket to hold a shelf ...",
     "said_cut": false,
     "assumed": 7, "assumed_lines": ["the board weighs 2 kg", "…"], "assumed_cut": 0,
     "engine_notes": 0, "engine_warnings": 0, "command": "uv run trabec scene confirm problems/scenes/shelf_bracket.yaml --by <이름>",
     "modified_at": "2026-12-20T16:00:00+00:00"}
  ],
  "pending": 1,
  "errors": [],
  "warnings": []
}
```

## `GET /files/<root>/<path>` for the 3D viewer

- `design.stl`: `model/stl`. Over 50 MB (`files.MAX_STL_BYTES`): 413 with a Korean message, and
  the runs row says `too_large: true`, so the page does not ask for it.
- `scene.json` (served by that exact name only; no other JSON is served): validated by
  `scene.validate_scene` and sent as `application/json`; a malformed file answers 422
  `{"error": "scene.json 형식이 맞지 않습니다: loads[0].force: 숫자 3개 목록이어야 합니다"}`.
  The schema is `SceneSpec.to_json()` (`trabec.viz.scene`) plus `"schema": "trabec-scene-view/1"`
  and `"units": {"length": "mm", "force": "N"}`; `trabec p0 run` writes it next to design.stl.
  A run from before the package was renamed wrote `regrow-scene-view/1`: the same format, sent with
  today's tag.

## Live runs (`trabec p0 run --live`), polled by the 실시간 view

A short poll, not a stream: the page asks `/api/live` every 5 s and, while a live view is open,
`/api/live/frame` every 0.5 s; it fetches the density only when the step changed. Every request
is an ordinary GET, so the app stays a plain read-only Starlette app behind `tailscale serve`.

- `GET /api/live`: `{"live": [...], "errors": [...]}`, every
  `<root>/build/**/live/frame.json` changed in the last `live.max_age_seconds` (60), newest
  first, rescanned at most every 2 s. A row is the frame below without `rho_url`. Only `build/`
  is searched, and folders matching `exclude_dirs` (`test_*`, `pt`, `scratch`, ...) are skipped,
  so give `--live` runs an `--out` under `build/`; any other live folder in a root still opens by
  `#live=<id>`. Liveness is the frame's mtime, which changes once per step: a run whose steps take
  longer than `max_age_seconds` drops out of the list between steps (raise the knob for those).
- `GET /api/live/frame?run=<id>`: the latest frame of one run, also when stale (`live: false`):

```json
{"id": "p-live/build/run/live", "root": "p-live", "path": "build/run/live", "editor": false,
 "run": "cantilever h 2.5 mm", "step": 41, "J": 0.0123, "f": 0.61, "beta": 4.0,
 "change": 0.031, "volume": 0.3, "seconds": 0.21, "t_wall": 1766300000.1, "final": false,
 "is_result": false, "grid": {"shape": [24, 8, 8], "h_mm": 2.5, "origin_mm": [0, 0, 0]},
 "rho_file": "rho-000041.u8.gz", "age_seconds": 0.4, "updated_at": 1766300000.1, "live": true,
 "scene": {"path": "build/run/live/scene.json", "url": "/files/p-live/build/run/live/scene.json?v=…"},
 "frame_url": "/api/live/frame?run=...", "steps_url": "/api/live/steps?run=...",
 "rho_url": "/api/live/rho?run=...&file=rho-000041.u8.gz"}
```

  `editor` is true for a problem-editor run (a segment of `path` starts `editor-`).
- `GET /api/live/rho?run=<id>&file=<rho_file>`: the density, `application/octet-stream` with
  `Content-Encoding: gzip` (the browser inflates it): one uint8 per grid cell, `round(255 rho)`, C
  order (x slowest); cell (i, j, k) is centred at `origin_mm + (i + 0.5, j + 0.5, k + 0.5) h_mm`.
  The last 4 frames' densities are kept; an older one answers 404 and the page waits for the next
  frame (it shows a frame's step, J and β only together with its own density).
- `GET /api/live/steps?run=<id>`: the run's convergence curve from `live/steps.jsonl`,
  `{"generated_at", "id", "rows": 41, "steps": [[0, 0.0198], [1, 0.0187], …], "j_first": 0.0198,
  "j0": 0.0198, "last_step": 40}`: [step, J] of every row with an integer step and a finite J (others are
  skipped), thinned evenly to at most 400 points (first and last kept); `j_first` is the first finite
  J. `j0` is J0, the J of the block evenly filled with the allowed volume, and null where the file
  does not hold it: a row's `f` is J/J0 plus the weighted penalties, so J / f is J0 only while it is the
  same in every row (at least two). The first J is no J0 for a run started from a reference or resumed.
  The page gives J/J0 where `j0` is known, and always the share of the first step. Every frame and list row carries its `steps_url`.
- Run ids resolve like `/files/` paths (inside the root after symlinks, never a secret, a folder
  named `live`); anything else is 404 `{"error": "..."}` in Korean. `is_result` is always false:
  the page labels a frame by its own flags, never as a result: "진행 중 — 결과 아님" while `live`,
  "최적화 끝 — 결과 아님" once `final` (then it stops reading frames), "멈춤 — 결과 아님" when
  neither (read again every 10 s).

## Problem editor (`/api/editor/*`)

Registered only with `[editor] enabled = true`; otherwise every path is 404. Every POST passes
`editor/guard.checked_post` first (JSON content type, 64 KB, Origin, Sec-Fetch-Site, the
Tailscale login; spec "보안"), so a refused request learns nothing about drafts. The Origin must
equal `[editor] origin` whole, port included: `https://<host>.ts.net` or, when `tailscale serve`
listens on another port, `https://<host>.ts.net:8443` (never `:443`, which browsers leave out;
no other host or scheme). The WebAuthn `rpId` is the host alone, never the port, and every
registration and assertion is verified against the whole origin too, so one signed for the same
host on another port is refused. A refusal is
`{"error": "<Korean>", "field": <the form's or the engine's field, or null>}` with 403, 404, 409,
413, 415, 422, 429 (too many pending passkey challenges) or 500. The client sends only template ids, form fields and `h_mm`: never a path, a CLI
argument or YAML. Draft ids match `^d\d{8}T\d{6}-[0-9a-f]{6}$`, revision numbers
`^[1-9]\d{0,3}$`; anything else is the same 404 as an unknown draft.

- `GET whoami`: `{"login", "allowed"}`. `GET budget`: `editor/budget.Budget.snapshot()`.
- `GET templates`: the starts in the repo's `problems/scenes/` (mesh scenes are not offered:
  a draft lives in another folder).
  `{"templates": [{"id": "cantilever", "name": "cantilever", "physics": "elasticity",
  "author": "human", "h_mm": 2.5, "cells": 1536}], "max_cells": 200000}`. `cells` comes from the
  template's cached preview; `null` until it has one, and the listing starts the missing previews
  after it answers. `max_cells` is `[editor] max_cells`: the screen offers only the h choices
  whose grid stays within it.
- `POST drafts {"template": "cantilever"}` → 201 with the draft as `GET drafts/{id}` gives it.
  Revision 1 is the start as the editor writes it (`provenance.author: editor`, no confirmation).
  At most 50 drafts: the 51st removes the oldest.
- `GET drafts/{id}`: `{"id", "template", "revisions": [{"rev", "sha256", "created_at"}],
  "form", "changes": [{"field", "what"}], "start_form", "design_list"}`, the form and changes of
  the latest revision (`editor/form.py` documents the form; changes are against the start),
  the start's own form (the screen's [되돌리기] posts it as a new revision) and whether the start
  lists its design regions (`roles.design`; only then may a region's role be `void`).
- `POST drafts/{id}/revisions {"base_rev": 1, "form": {...}}` → 201 `{"rev": 2, "sha256",
  "changes"}`. The form applies to the start, never on top of the last revision. `base_rev` not
  the latest: 409 `{"error", "field": "base_rev", "latest": n}`. A bad form: 422 naming the
  form's field. Revision files are written once and never changed.
- `POST drafts/{id}/revisions/{rev}/preview {"h_mm": 5}` (`h_mm` optional, one of the run's h
  choices; absent means the revision's own h): the last line of `trabec scene preview --json`
  (`trabec.scene-preview/1`) plus three fields, always 200 once the request passed its checks:

```json
{"ok": true, "schema": "trabec.scene-preview/1", "physics": "elasticity", "author": "editor",
 "summary": "...", "digest": "sha256:...", "confirmation": "unconfirmed",
 "grid": {"shape": [12, 4, 4], "h_mm": 5.0, "cells": 192, "origin_mm": [0, 0, 0],
          "bounds_mm": [[0, 0, 0], [60, 20, 20]]},
 "regions": {"root": {"cells": 16, "nodes": 25}}, "loads": {...}, "supports": [...],
 "scene_json": "build/editor/previews/<sha256>-h5/scene.json", "scene_json_status": "written",
 "label": "조건 미리보기 — 계산 전", "is_result": false,
 "scene_url": "/files/<root>/build/editor/previews/<sha256>-h5/scene.json"}
```

  The engine's refusal (a field the form cannot judge, e.g. a force off its swing plane) is
  `{"ok": false, "error": {"field": "cases.swing.direction.plane", "message": "..."}, "label",
  "is_result": false, "scene_url": null}`. `scene_url` is set only when `scene_json_status` is
  `"written"`. Paths are repo-relative. One preview per (revision sha256, h) ever runs (cached in
  `preview.json` beside it); at most 2 run at once; one over 60 s is killed and answers
  `{"ok": false, "error": {"field": null, "message": "미리보기가 60초 안에 끝나지 않았습니다"}}`
  (not cached). The page shows every preview as "조건 미리보기 — 계산 전", never as a result.
- `GET passkey` (not guarded, like `whoami`): `{"devices": [{"name", "created_at"}], "banner":
  true}`, the enrolled devices and whether the last enrolment is under 7 days old. A store that
  cannot be read (unreadable JSON, or values edited by hand into a wrong form) is 500 with the
  Korean `STORE_BROKEN`, never an empty list, here and on every enrolment route.
- Enrolment (`editor/passkey.py`; the page is `/editor/enroll`, web/enroll.js). Agents never
  call these routes and never make a code. The code comes from `uv run --extra dashboard python
  -m dashboard enroll` at a terminal (single use, 10 minutes, `XXXX-XXXX`; case, dashes and
  spaces ignored; the fifth wrong try voids it).
  - `POST passkey/enroll/challenge {}` (only once a passkey exists, else 409): `{"publicKey":
    <request options: challenge, rpId, allowCredentials = every enrolled id, userVerification
    "required", timeout 120000>}` for the confirmation by an existing passkey.
  - `POST passkey/enroll/begin {"code", "name", "assertion"?}` → `{"publicKey": <creation
    options: rp {id, name}, user {id, name: the login}, challenge, excludeCredentials,
    authenticatorSelection {authenticatorAttachment "platform", residentKey "preferred",
    userVerification "required"}, attestation "none", timeout 120000>}`. `name` 1-64 printable
    characters (422 field `name`). Checks in order: the code (403 field `code`; the assertion is
    then not looked at, so its challenge stays unspent), then, once any passkey exists, the
    `assertion` (`navigator.credentials.get` answering `enroll/challenge`, as JSON: the browser's
    `toJSON()` or editor-form.js `credentialToJSON`); a missing, spent or failing one is 403
    field `assertion`. From a passing `begin` on, the assertion is spent.
  - `POST passkey/enroll/finish {"code", "credential"}` (`credential` the registration as JSON)
    → 201 `{"device": {"name", "created_at"}}`; the code is consumed. A registration challenge
    expired, unknown or of another login 403; the code 403 field `code`; a passkey enrolled by
    someone else since `begin` 403 field `assertion`; user verification, RP ID, origin or
    signature failing 403; a credential already enrolled 409.
  - A table of 64 live challenges (any purpose) answers 429 and drops none.
- `POST drafts/{id}/revisions/{rev}/challenge {"run": {"h_mm": 2.5, "max_iter": 80,
  "max_usd": 0.05}}` (`editor/confirm.py`): the confirm window's WebAuthn request. Needs a
  passing preview of that revision at `run.h_mm` (409, field `h_mm`), an enrolled passkey (409, field `passkey`,
  "등록된 패스키가 없습니다."), a run `check_run` accepts (422 naming `h_mm`, `max_iter` or
  `max_usd`), room in the budget for the job's worst case (409 with `Budget.refusal`'s reason)
  and in the queue (409, field `queue`). Answers

```json
{"publicKey": {"challenge": "...", "rpId": "<host>.ts.net", "allowCredentials": [...],
               "userVerification": "required", "timeout": 120000},
 "summary": "<the engine's conditions summary, shown as is>", "digest": "sha256:...",
 "file_sha256": "<hex>", "changes": [{"field", "what"}],
 "run": {"h_mm": 2.5, "max_iter": 80, "max_usd": 0.05}, "worst_usd": 0.04994, "timeout_s": 214}
```

  The challenge is `sha256(file_sha256 ‖ 0x00 ‖ digest ‖ 0x00 ‖ canonical(run) ‖ 0x00 ‖ nonce ‖
  0x00 ‖ expires_epoch)`: single-use, 2 minutes, kept in memory (at most 64 pending; a full
  table answers 429 and never drops a live one).
- `POST jobs {"draft", "rev", "file_sha256", "digest", "typed", "run", "assertion"}` → 201
  `{"job": <as GET jobs/{id}>}`. Any other key is 422. The challenge the assertion answers is
  spent first, whatever follows. Then: the revision re-read and its sha256 or digest not the
  body's and the challenge's 409 (field `digest`); `typed` (case ignored) not the digest's first 8
  hex digits 403; a run other than the one signed 403 (field `run`; a different file or digest is
  always the 409 above, never a 403); an assertion that does not verify (user verification, RP
  ID, origin, signature) 403; the budget 409; a full queue 409. A queue that cannot record the
  job (a full disk, `OSError`/`RuntimeError`) is 500 `{"error": "작업을 대기열에 넣지 못했습니다:
  …", "field": null}` and the frozen copy's folder is removed again; a job the queue did record
  (only its view failed) keeps its folder and the 500 says it was queued. Only then the
  frozen copy `build/editor/jobs/<id>/scene.yaml`: the revision plus `confirmation: {by:
  "<login> (<device name>)", at, digest, via: dashboard-passkey, credential: <16 characters of the
  passkey id>}`, in the engine's text form; `by` comes from the Tailscale header and the enrolled
  device, never from the body. A refusal writes nothing; the draft revision never changes.
- No other collector reads `build/editor/` (scenes, runs, media, verdicts, live skip it).

## Problem-editor jobs: the label of a finished job

`GET /api/editor/jobs` and `GET /api/editor/jobs/<id>` (editor on only; `dashboard/editor/jobs.py`)
give each job `label` and `label_from`. A job that ended with a result folder
(`build/modal/editor-<job>-<stamp>/`) carries what `run_label` says about the records in its
`case-00/run/` (`media.folder_label`, read as the gallery reads them): one of the gallery's
`verification` values, `label_from` the record that decides it; `"unknown"` (미상) with
`label_from: null` when the records say nothing or cannot be read. A job that never made a
result folder (queued, cancelled, refused before starting) has `label: null`. The page shows the
label with media.js's words (p-badge), so "FEM 확인" appears only for `fem`. The test runner's
fake `modal` marks every record `synthetic`, so its runs read "SYNTHETIC".

`usd` of an ended job is one of three amounts, and `usd_from` says which: `"runner"` (its spend
line, the runner's own estimate; the head of the list says "비용은 추정" once), `"worst"` (no spend
line, so its worst case counts: "최대 비용") or `"bill"` (a line with `estimate: false`: "청구");
`null` when it spent nothing. `estimate` is true for the worst case alone (the budget reads it).

## How the page judges 고장 and 주의

The page computes this itself, so the API has no health endpoint.
- **고장**: a failed endpoint (other than `prs`), `state.ok == false`, a non-empty `errors` list
  in runs, spend or verdicts, total spend above `cap_usd`, or a phase above its cap. When no
  endpoint gives data, that is one 고장 (the server is silent, or answers with errors), dated from the last answer.
- **주의**: a run in the last 24 h with `status == "failed"` or a non-null `refused`, a
  `warnings` line from state or runs, a phase at 80-100 % of its cap, a `ledger.error`, or a `prs.error`.

## Asked of the backend

1. `runs[].converged_by`: copy it from the case JSON. Today `stopped_by` folds it into "rule".
2. `runs[].seconds`: use the run's own `run_seconds` when the case JSON has it, and fall back to
   the case wall time otherwise. For the drone h6 T4 run, that is 227 s, not 235 s.
3. Media: add `scratch` to the default `exclude_dirs`. Without it, `p2-scene/build/scratch/q*`
   puts three copies of every still and video ahead of the real ones.
