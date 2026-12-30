// How a result vibrates: its natural frequencies, computed when the reader asks, and the part shown swinging in
// one of them. What rides on the part (a motor, a battery) is given in grams at the places of its loads.

import { ask } from "./api.js";
import { fill, h } from "./dom.js";
import { MATERIALS } from "./fields.js";
import { rounded } from "./progress.js";
import { number, regionOf, say, t } from "./words.js";

const LIMIT_MS = 270000;  // vibration.py LIMIT_S and some
const hz = v => `${number(rounded(v, 4))} Hz`;
const still = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

// modes.bin: vertices, then the shape of each mode, then the quads (src/trabec/report/modes.py).
export function unpack(bytes, { vertices: n, modes: m, quads: q }) {
  const data = bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength), size = 12 * n;
  if (data.byteLength !== size * (1 + m) + 16 * q) throw new Error("modes.bin has another size than its record says");
  return { position: new Float32Array(data, 0, 3 * n), shapes: Array.from({ length: m }, (_, i) => new Float32Array(data, size * (1 + i), 3 * n)), quads: new Uint32Array(data, size * (1 + m), 4 * q) };
}

export function vibration({ url, vibrates, modes: before, signal, view }) {
  let doc = before, shown = null, parts = null;
  const wrong = h("p", { class: "ferr", role: "alert", hidden: true }), found = h("div", { class: "rows" });
  const input = (id, words, value, unit) => {
    const e = h("input", { type: "number", step: "any", min: 0, id, value, autocomplete: "off", onwheel: x => x.target.blur() });
    return [h("div", { class: "fld" }, h("label", { class: "lab", for: id }, words), h("div", { class: "ctl" }, e, h("span", { class: "unit" }, unit))), e];
  };
  // the density of the scene, else of the material that its stiffness is that of
  const known = Object.values(MATERIALS).find(m => m.E0 === vibrates.E0)?.density_g_cm3;
  const [density, rho] = input("density", () => t("stuff.density_g_cm3"), doc?.density_g_cm3 ?? vibrates.density_g_cm3 ?? known ?? "", "g/cm³");
  const riding = vibrates.places.map((region, i) => [region, ...input(`rides-${i}`, () => t("modes.rides", { place: regionOf(region) }), doc?.riding?.find(m => m.region === region)?.g ?? "", "g")]);
  const go = h("button", { class: "btn", type: "button", id: "modes-go", onclick: compute }, () => t(doc ? "modes.again" : "modes.go"));
  const state = h("p", { class: "muted", role: "status" });

  async function compute() {
    wrong.hidden = true;
    if (!(rho.valueAsNumber > 0)) { wrong.hidden = false; fill(wrong, () => t("modes.density")); return rho.focus(); }
    go.disabled = true;
    fill(state, () => t("modes.wait"));
    const masses = Object.fromEntries(riding.filter(([, , e]) => e.valueAsNumber > 0).map(([region, , e]) => [region, e.valueAsNumber]));
    const got = await ask(`${url}/modes`, { density_g_cm3: rho.valueAsNumber, masses }, { signal, limit: LIMIT_MS });
    if (signal.aborted) return;
    go.disabled = false;
    fill(state);
    if (!got.ok) { wrong.hidden = false; return fill(wrong, () => say(got.error)); }
    [doc, parts] = [got.body, null];
    fill(go, () => t("modes.again"));
    await stop();
    table();
  }
  async function stop() { if (shown != null) { shown = null; (await view())?.stopMode(); } }
  async function show(i) {
    const same = shown === i;
    await stop();
    wrong.hidden = true;
    if (!same) {
      const scene = await view(), lost = () => { if (!signal.aborted) { wrong.hidden = false; fill(wrong, () => t("modes.noView")); } };
      if (!scene || signal.aborted) return lost();
      if (!parts) {
        const got = await ask(`${url}/modes/shape`, undefined, { signal, bytes: true });
        if (signal.aborted || !got.ok) return lost();
        parts = unpack(got.body, doc);
      }
      scene.showMode({ position: parts.position, quads: parts.quads, shape: parts.shapes[i] }, still() ? 0 : 1.6);
      shown = i;
    }
    table();
  }
  function table() {
    const half = doc.hz_half_cells;
    fill(found, h("p", { class: "big num" }, () => hz((half ?? doc.hz)[0])), h("p", {}, () => t("modes.first")),
      h("table", { "aria-label": () => t("modes.title") }, h("thead", {}, h("tr", {}, h("th", { scope: "col" }, () => t("modes.mode")), h("th", { scope: "col" }, () => t("modes.here")), half ? h("th", { scope: "col" }, () => t("modes.half")) : null, h("th", { scope: "col" }, h("span", { class: "sr" }, () => t("modes.show"))))),
        h("tbody", {}, doc.hz.map((f, i) => h("tr", {}, h("th", { scope: "row" }, String(i + 1)), h("td", { class: "num" }, () => hz(f)), half ? h("td", { class: "num" }, () => hz(half[i])) : null,
          h("td", {}, h("button", { class: "btn small", type: "button", "data-mode": i, "aria-pressed": String(shown === i), "aria-label": () => t(shown === i ? "modes.stopNamed" : "modes.showNamed", { n: i + 1 }), onclick: () => show(i) }, () => t(shown === i ? "modes.stop" : "modes.show"))))))),
      h("p", { class: "help" }, () => t(half ? "modes.halfWhy" : "modes.noHalf")),
      h("p", { class: "help" }, () => [t("modes.weight", { g: number(rounded(doc.design_g, 3)) }), doc.masses?.length ? t("modes.own", { g: number(rounded(doc.masses.reduce((a, m) => a + m.g, 0), 3)) }) : null, doc.riding?.length ? t("modes.added", { g: number(rounded(doc.riding.reduce((a, m) => a + m.g, 0), 3)) }) : null, t(doc.held ? "modes.held" : "modes.free")].filter(Boolean).join(" ")),
      shown == null ? null : h("p", { class: "help" }, () => t("modes.scaled")));
    if (shown != null) found.querySelector(`[data-mode="${shown}"]`)?.focus({ preventScroll: true });
  }
  if (doc) table();
  return h("section", { class: "group", id: "vibration", "aria-labelledby": "vibration-title" }, h("h3", { id: "vibration-title" }, () => t("modes.title")), h("p", {}, () => t("modes.what")),
    density, ...riding.map(r => r[1]), wrong, h("div", { class: "adds" }, go), state, found);
}
