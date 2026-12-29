# The studio, laid out like a CAD program

Approved by the user on 2026-12-30 from a clickable mock-up (`2026-12-30-studio-cad-mockup.html`,
sample numbers). They asked for a page that is understood at a glance, benchmarked on CAD programs.

**Done when** the conditions, the run and the result each fill the window with the 3D view, a tool
and a press on the part place every kind of condition, only the chosen item's fields are shown, and
all older behaviour (saving, checking, refusals at their field, confirming, running) still passes
its tests. Goes into 0.3.0.

| Taken from | What |
|---|---|
| Fusion Generative Design | grouped tools on top; green stays solid, red stays empty |
| SolidWorks Simulation | a tree of the conditions on the left, their symbols on the model |
| SimScale | a mark at what is missing; it runs only when all is set |
| Ansys Discovery | the size of a force is typed on the model |

- `bench.js` holds the frame: tools, tree, views, tags on the model. `conditions.js` keeps the form,
  saving and checking. Every field stays in the page; the card shows those of the chosen item.
- A tool, then a press: a support takes the whole side of a box, a drag takes a patch.
- On a narrow window the view stands on top and the panels follow under it.
- The confirm window is unchanged: a person reads the conditions and gives a name.
- Left out: a line to type requests to an agent. It comes with the agent itself, not as a dummy.
