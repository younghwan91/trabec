// The 3D view of the studio's page: one viewer (the research dashboard's, /shared/viewer3d.js) that the
// screens take in turn, since a browser gives a page only so many graphics contexts. Loaded when a
// screen first asks for it; without WebGL there is none and the screen goes on without a picture.

import { h } from "./dom.js";
import { areaOf, hit, onLayer, patch } from "./picking.js";
import { lang, onLang, t } from "./words.js";

export const AREAS = ["solid", "void"];  // the layers with a switch of their own
let covered = () => null;  // what panels of the screen cover of the stage, px on each side
export const cover = f => { covered = f; };
let made = null, words = null, name = () => "";
export const box = h("div", { class: "v3d-stage", id: "stage" });

// The view's own words in the page's language, with plain ones where it speaks to engineers.
function speak() {
  const table = words[lang().toUpperCase()];
  words.setWords({ ...table, lengthForce: t("view.length"), lengthForceDashed: t("view.lengthDashed"),
    // one standard deviation in a plane is about two times out of three; anything else is said without odds
    solid: t("view.solid"), voids: t("view.void"), spreadNote: t("view.spread"),  // the words of the layers' switches
    swing: (deg, shape, k) => t(k === "1" && shape === table.fan ? "view.swing" : "view.swingUpTo", { deg }) });
}
async function make() {
  let Viewer;
  [{ Viewer }, words] = await Promise.all([import("/shared/viewer3d.js"), import("/shared/viewer-words.js")]);
  speak();
  return new Viewer(box, { insets: () => ({ top: 0, right: 0, bottom: 0, left: 0, ...covered() }) });  // throws without WebGL
}

// The viewer, or null when this browser cannot draw.
export function viewer() {
  return made ??= make().catch(e => { console.warn("no 3D view:", e); return null; });
}

// What the picture shows, in words: a function, asked again after a change of language.
export async function call(says) {
  name = says;
  (await viewer())?.called(name());
}

onLang(async () => {
  const v = await made;
  if (!v) return;
  speak();
  v.setLayer("loads", v.layers.loads);  // the legend, drawn again
  v.called(name());
});

// The colours of the page have changed.
export async function recolour() { (await made)?.theme(); }
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", recolour);

// What `view` still loads is dropped, with what it has drawn: nothing of it arrives later.
export function drop(view) {
  view.release();
  view.resize();  // release() leaves a canvas of one pixel
}

// A screen without the switches of the conditions takes `view`: the areas that they show are off.
export function bare(view) { for (const name of AREAS) view.setLayer(name, false); }

// Calls `f` whenever other layers are drawn, until `signal` is aborted; layers() names them.
export const layers = () => (box.dataset.layers || "").split(",");
export function onLayers(f, signal) {
  const seen = new MutationObserver(f);
  seen.observe(box, { attributes: true, attributeFilter: ["data-layers"] });
  signal.addEventListener("abort", () => seen.disconnect());
}

const DRAG_PX = 5;  // moved less than this, it was a press
// The reader marks an area of `body` on the view: a press, or a drag across one side. `done(area)` once, unless
// `signal` is aborted first. Beside the part the view turns as ever.
export function pickArea(view, body, { box: isBox, whole = false, through = false, done, signal }) {
  const canvas = view.renderer.domElement;
  let start = null;
  const sight = e => { const { from, dir } = view.ray(e.clientX, e.clientY); return [from, dir]; };
  const area = (s, a, b) => {
    const found = areaOf(body, s, a, b, body.bounds, isBox);
    return through ? { face: null, min_mm: found.min_mm.with(s.axis, body.bounds[0][s.axis]), max_mm: found.max_mm.with(s.axis, body.bounds[1][s.axis]) } : found;
  };
  // with `whole`, a press on an outer side of a box takes all of it: {side: "+z"}
  const pressed = s => {
    const found = area(s, ...patch(body, s));
    return whole && found.face ? { side: found.face, face: found.face, min_mm: [...body.bounds[0]], max_mm: [...body.bounds[1]] } : found;
  };
  const show = found => {  // a patch of an outer side is drawn one cell deep
    if (!found) return view.mark();
    const lo = [...found.min_mm], hi = [...found.max_mm], k = found.face ? "xyz".indexOf(found.face[1]) : -1;
    if (k >= 0) { if (found.face[0] === "+") lo[k] = hi[k] - body.h; else hi[k] = lo[k] + body.h; }
    view.mark(lo, hi);
  };
  const now = e => {
    if (!start.moved) return pressed(start);
    start.end = onLayer(body, start, ...sight(e)) || start.end;
    return area(start, start.cell, start.end);
  };
  const on = (what, name, f, more = {}) => what.addEventListener(name, f, { signal, ...more });
  on(box, "pointerdown", e => {
    if (e.target !== canvas || e.button !== 0 || !e.isPrimary) return;
    const met = hit(body, ...sight(e));
    if (!met) return;
    e.stopPropagation();  // the view does not turn
    start = { ...met, cell: [...met.cell], end: met.cell, x: e.clientX, y: e.clientY, moved: false, id: e.pointerId };
    show(now(e));
  }, { capture: true });
  on(window, "pointermove", e => {
    if (start && e.pointerId !== start.id) return;  // another finger
    if (!start) {
      if (e.target !== canvas || e.buttons) return;
      const met = hit(body, ...sight(e));
      return show(met && pressed(met));
    }
    start.moved ||= Math.hypot(e.clientX - start.x, e.clientY - start.y) >= DRAG_PX;
    show(now(e));
  });
  on(window, "pointerup", e => {
    if (!start || e.pointerId !== start.id) return;
    const found = now(e);
    start = null;
    done(found);
  });
  on(window, "pointercancel", e => { if (start && e.pointerId !== start.id) return; start = null; view.mark(); });
  signal.addEventListener("abort", () => { view.mark(); delete box.dataset.picking; });
  box.dataset.picking = "";
}

// Presses on the view that neither turn it nor mark an area: `f(from, dir)`, until `signal` is aborted.
export function onPress(view, f, signal) {
  const canvas = view.renderer.domElement;
  let at = null;
  box.addEventListener("pointerdown", e => { at = e.target === canvas && e.button === 0 && e.isPrimary && !("picking" in box.dataset) ? [e.clientX, e.clientY] : null; }, { signal });
  window.addEventListener("pointerup", e => {
    const from = at;
    at = null;
    if (!from || !e.isPrimary || Math.hypot(e.clientX - from[0], e.clientY - from[1]) >= DRAG_PX) return;
    const sight = view.ray(e.clientX, e.clientY);
    f(sight.from, sight.dir);
  }, { signal });
}

// The screen that has the view in `place` lets go of it: what it drew is gone. Nothing happens when another
// screen has it by now.
export async function release(place) {
  if (box.parentElement !== place) return;
  box.remove();
  const v = await made;
  if (v && !box.isConnected) v.release();
}
