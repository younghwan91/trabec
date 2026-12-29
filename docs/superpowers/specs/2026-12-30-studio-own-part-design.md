# The studio: a part of your own, without a file

Asked for by the user on 2026-12-30 after their first run: everything the page could not do
(size, STL, a load or support anywhere, load cases, material), then a release.

**Done when** a person can, on the page alone, give a box its size or open an STL, press or drag on
the part to place a load and a support, set load cases and material, run it and download the STL;
CI passes, and it is released from `main`.

- **Form.** `dashboard/editor/form.py` stays as it is (the research editor uses it).
  `dashboard/studio/parts.py` adds five keys to the form: `areas`, `cases`, `material`, `size_mm`
  (a plain box only) and `scale` (an STL only). It applies them to the start scene, then calls
  `apply_form` with the rest, so all older rules hold.
- **Areas.** `area<n>` is a box in mm. On a box part it can be a patch of one outer face; anywhere
  else it is the part's cells inside the box, so a load never adds material outside the part. Its
  helper region (`area<n>_box`) is never shown.
- **STL.** Read without the engine (bounds, triangles), moved to the origin and kept as binary
  `part.stl` beside the draft; the confirm copy and the run folder get the same bytes, and the
  digest covers them. STEP is out: it needs a new dependency.
- **Picking.** The preview's keep-out mask says which cells are the part. A ray walks the cells to
  the first one of the part (`picking.js`, no DOM); a drag spans cells of that layer.
- **Every number can be typed too**; the 3D view is never the only way.
- A person still confirms every run. Agents test with a stand-in engine or from the command line.
