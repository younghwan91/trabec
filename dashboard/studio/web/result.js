// The result of a run that converged and whose shape the engine accepted: its numbers, what they mean and
// what they do not, and the file. run.js calls this for no other run.

import { ask } from "./api.js";
import { fill, h } from "./dom.js";
import { rounded, spread } from "./progress.js";
import { number, say, t } from "./words.js";

const UNIT = { conduction: "W·K" }, unitOf = physics => UNIT[physics] ?? "N·mm";
const figure = v => v == null ? "–" : number(rounded(v, 4));

// One row a load case: its mean and its spread.
function table(id, unit, cases, of) {
  const rows = Object.entries(cases).map(([name, c]) => {
    const { mean, std } = of(c) ?? {}, varies = spread(mean, std);
    return h("tr", {}, h("th", { scope: "row" }, name), h("td", { class: "num" }, () => figure(mean)), h("td", { class: "num" }, () => varies === 0 ? t("result.noSpread") : figure(varies)));
  });
  return h("table", { "aria-labelledby": `${id}-title` }, h("thead", {}, h("tr", {}, h("th", { scope: "col" }, () => t("result.case")),
    h("th", { scope: "col" }, () => `${t("result.mean")} (${unit})`), h("th", { scope: "col" }, () => `${t("result.spread")} (${unit})`))), h("tbody", {}, rows));
}
const part = (id, title, ...inside) => h("section", { class: "group", id, "aria-labelledby": `${id}-title` }, h("h3", { id: `${id}-title` }, () => t(title)), ...inside);

// The way to a printer: the installed slicers, as far as there are any, and the file for all others.
function printing(url, signal) {
  const ways = h("div", { class: "adds" }, h("a", { class: "btn", id: "download-3mf", href: `${url}/3mf`, download: "" }, () => t("print.file")));
  const state = h("p", { class: "muted", role: "status" }), wrong = h("p", { class: "ferr", role: "alert", hidden: true });
  const open = ({ id, name }) => {
    const b = h("button", { class: "btn", type: "button", "data-slicer": id, onclick: async () => {
      b.disabled = wrong.hidden = true;
      fill(state, () => t("print.opening"));
      const got = await ask(`${url}/open`, { slicer: id }, { limit: 130000 });
      b.disabled = false;
      fill(state, () => got.ok ? t("print.opened", { name }) : "");
      if (!got.ok) { wrong.hidden = false; fill(wrong, () => say(got.error)); }
    } }, () => t("print.open", { name }));
    return b;
  };
  ask("/api/slicers", undefined, { signal }).then(got => { if (got.ok && !signal.aborted) ways.prepend(...got.body.slicers.map(open)); });
  return part("print", "print.title", ways, state, wrong, h("p", { class: "help" }, () => t("print.why")), h("p", { class: "help" }, () => t("print.care")));
}

export function result({ physics, result: r }, { url, signal, swings }, ...ways) {
  const s = r.stress, own = s && [s.measure, s.caveat, s.strength_note].filter(Boolean), href = r.stl_url && `${r.stl_url}${r.stl_url.includes("?") ? "&" : "?"}download=1`;
  return [
    h("section", { class: "group" },
      h("p", {}, h("b", {}, () => t("result.proof"))),
      href ? null : h("p", {}, () => t("result.noFile")),
      h("div", { class: "adds" }, href ? h("a", { class: "btn primary large", id: "download", href, download: "" }, () => t("result.download")) : null, ...ways),
      r.stl_raw ? h("p", { class: "help" }, h("span", {}, () => t(r.stl_note ? "result.raw" : "result.rawNoReason")), " ", r.stl_note ? h("span", { class: "engine", lang: "en" }, r.stl_note) : null) : null),
    href && !r.stl_raw ? printing(url, signal) : null,
    part("compliance", "result.compliance", h("p", {}, () => t(physics === "conduction" ? "result.cooler" : "result.stiffer")),
      table("compliance", unitOf(physics), r.cases, c => c), h("p", { class: "help" }, () => t("result.spreadHelp"))),
    s?.computed && s.cases ? part("stress", "result.stress", h("p", {}, () => t("result.stressIs")), table("stress", s.unit, s.cases, c => c.sampled_peak),
      own.length ? h("div", { class: "why" }, h("p", { class: "help" }, () => t("run.engine")), h("ul", { class: "engine", lang: "en" }, own.map(x => h("li", {}, x)))) : null) : null,
    swings,
    part("limits", "result.limits", h("ul", { class: "points" }, ["result.assumed", ...(physics === "conduction" ? [] : ["result.stronger"]), "result.noFlow"].map(k => h("li", {}, () => t(k))))),
  ];
}
