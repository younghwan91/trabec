// The 3D view of the studio's page: one viewer (the research dashboard's, /shared/viewer3d.js) that the
// screens take in turn, since a browser gives a page only so many graphics contexts. Loaded when a
// screen first asks for it; without WebGL there is none and the screen goes on without a picture.

import { h } from "./dom.js";
import { lang, onLang, t } from "./words.js";

export const AREAS = ["solid", "void"];  // the layers with a switch of their own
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
  return new Viewer(box);  // throws without WebGL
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

// The screen that has the view in `place` lets go of it: what it drew is gone. Nothing happens when another
// screen has it by now.
export async function release(place) {
  if (box.parentElement !== place) return;
  box.remove();
  const v = await made;
  if (v && !box.isConnected) v.release();
}
