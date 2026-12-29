// The first screen: the examples as cards, a scene file of the reader's own, and the past runs.

import { ask } from "./api.js";
import { starting, unclear } from "./confirm.js";
import { fill, h } from "./dom.js";
import { percent } from "./fields.js";
import { EN, nameOf, number, say, t, when } from "./words.js";

const MAX_FILE_KB = 256;  // drafts.py MAX_TEMPLATE_BYTES
const MAX_STL_MB = 24;  // stl.py MAX_BYTES
const RUNS_MS = 3000;  // how often a list with a run under way is asked for again
const ACTIVE = new Set(["queued", "running"]);
export const TONE = { done: "good", running: "on", queued: "on", not_converged: "warn", interrupted: "warn", cancelled: "", refused: "bad", failed: "bad" };

// What tells two runs of one part apart: the cell size and the material they may use.
function settings({ h_mm: size, material: m }) {
  const amount = !m ? null : "mass_g" in m ? t("run.mass", { g: number(m.mass_g) }) : t("run.share", { part: number(percent(m.volume_fraction)) });
  return [t("run.size", { h: number(size) }), amount].filter(Boolean).join(", ");
}

export async function pick(root, _, app) {
  fill(root, h("p", { class: "muted" }, () => t("page.loading")));
  const begun = starting();  // left while a run was being started: not yet in the list, perhaps
  const { signal } = app, read = url => ask(url, undefined, { signal });
  const [examples, runs] = await Promise.all([read("/api/examples"), read("/api/runs")]);
  if (signal.aborted) return null;
  if (!examples.ok) return app.failed(root, examples);
  let busy = false, timer = null, shown = "";
  const wrong = h("p", { class: "ferr", role: "alert", hidden: true });

  // makes the draft and goes to its conditions; `at`: the button that was pressed, `text`: its words
  async function start(body, at, to = "/api/drafts") {
    if (busy) return;
    busy = true;
    wrong.hidden = true;
    const words = at.querySelector(".go") || at, before = words.words.text;
    at.setAttribute("aria-busy", "true");
    fill(words, () => t("pick.opening"));
    const got = await ask(to, body);
    busy = false;
    if (signal.aborted) return;
    if (got.ok) return app.show("draft", { id: got.body.id });
    at.removeAttribute("aria-busy");
    fill(words, before);
    refuse(() => say(got.error));
  }
  function refuse(words) {
    wrong.hidden = false;
    fill(wrong, words);
    wrong.scrollIntoView({ block: "nearest" });
  }

  const card = c => {
    const b = h("button", { class: "part", type: "button", "data-example": c.id, onclick: () => start({ example: c.id }, b) },
      h("span", { class: "top" }, h("b", {}, () => nameOf(c.id)), c.long_run ? h("span", { class: "mark warn" }, () => t("card.long")) : null),
      Object.hasOwn(EN, `about.${c.id}`) ? h("span", { class: "about" }, () => t(`about.${c.id}`)) : null,
      h("span", { class: "facts" }, h("span", {}, () => t(`physics.${c.physics}`)), h("span", {}, () => t("card.cells", { cells: number(c.cells), h: number(c.h_mm) }))),
      h("span", { class: "go" }, () => c.seconds == null ? t("card.noTime") : t("card.time", { s: c.seconds })));
    return h("li", {}, b);
  };

  const file = h("input", { type: "file", accept: ".yaml,.yml", hidden: true, id: "scene-file", onchange: async () => {
    const [f] = file.files;
    file.value = "";  // the same file may be chosen again
    if (!f) return;
    if (f.size > 1024 * MAX_FILE_KB) return refuse(() => t("error.bigFile", { kb: MAX_FILE_KB }));
    let text;
    try { text = new TextDecoder("utf-8", { fatal: true }).decode(await f.arrayBuffer()); }
    catch (e) { return refuse(() => t("error.notText")); }
    if (!signal.aborted) start({ name: f.name, text }, choose);
  } });
  const stl = h("input", { type: "file", accept: ".stl", hidden: true, id: "stl-file", onchange: () => {
    const [f] = stl.files;
    stl.value = "";
    if (!f) return;
    if (f.size > MAX_STL_MB * 2 ** 20) return refuse(() => t("error.bigStl", { mb: MAX_STL_MB }));
    const read = new FileReader();
    read.onload = () => { if (!signal.aborted) start({ name: f.name, stl: read.result.replace(/^[^,]*,?/, "") }, open, "/api/stl"); };
    read.onerror = () => refuse(() => t("error.unreadable"));
    read.readAsDataURL(f);
  } });
  const open = h("button", { class: "btn", type: "button", id: "open-stl", onclick: () => stl.click() }, () => t("pick.openStl"));
  const sides = ["x", "y", "z"].map((x, k) => h("label", { class: "side" }, h("span", {}, () => t(`size.${x}`)),
    h("input", { type: "number", step: "any", min: 0, value: [100, 40, 40][k], id: `box-${x}`, autocomplete: "off", required: true })));
  const make = h("button", { class: "btn primary", type: "submit", id: "new-box" }, () => t("pick.newBox"));
  const blank = h("form", { class: "blank", novalidate: true, onsubmit: e => {
    e.preventDefault();
    const size = sides.map(s => s.querySelector("input").valueAsNumber);
    if (!size.every(v => v > 0)) return refuse(() => t("pick.sizeNeeded"));
    start({ size_mm: size }, make);
  } }, ...sides, h("span", { class: "unit" }, "mm"), make);
  const choose = h("button", { class: "btn", type: "button", id: "open-file", onclick: () => file.click() }, () => t("pick.open"));

  // The past runs. An answer that did not come is said, above the list as it last was, and asked for again.
  const past = h("section", { id: "past", "aria-labelledby": "runs-title", hidden: true });
  let all = [];
  const reload = async () => list(await read("/api/runs"));
  function list(got) {
    if (signal.aborted) return;
    if (got.ok) all = got.body.runs;
    const text = JSON.stringify([all, got.error]);
    clearTimeout(timer);
    if (!got.ok || unclear() || all.some(r => ACTIVE.has(r.state) && !r.held)) timer = setTimeout(reload, RUNS_MS);
    if (text === shown) return;
    shown = text;
    const held = past.contains(document.activeElement);
    past.hidden = got.ok && !all.length;
    fill(past, h("h2", { id: "runs-title" }, () => t("pick.runs")),
      got.ok ? null : h("div", { class: "own" }, h("p", { class: "ferr", role: "alert" }, () => `${t("pick.runsFailed")} ${say(got.error)}`),
        h("button", { class: "btn", type: "button", onclick: reload }, () => t("page.again"))),
      all.length ? h("ul", { class: "runs card" }, all.map(r => h("li", {},
      h("a", { href: `#/run/${encodeURIComponent(r.id)}` }, h("b", {}, () => nameOf(r.title)), h("span", { class: "settings num" }, () => settings(r)),
        h("span", { class: `mark ${TONE[r.state] ?? ""}` }, () => t(`state.${r.held ? "held" : r.state}`)),
        h("time", { class: "muted", datetime: new Date(1000 * r.created_at).toISOString() }, () => when(r.created_at)))))) : null);
    if (held) past.querySelector("button, a")?.focus();
  }

  fill(root, h("div", { id: "pick", class: "view", "data-state": "ready" },
    h("div", { class: "lead" }, h("h1", { tabindex: "-1" }, () => t("pick.title")), h("p", {}, () => t("pick.lead"))),
    wrong,
    h("section", { "aria-labelledby": "examples-title" }, h("h2", { id: "examples-title" }, () => t("pick.examples")),
      h("ul", { class: "parts" }, examples.body.examples.map(card)), h("p", { class: "muted small" }, () => t("pick.times"))),
    h("section", { "aria-labelledby": "own-title" }, h("h2", { id: "own-title" }, () => t("pick.own")),
      h("div", { class: "ways card" },
        h("div", { class: "way" }, h("b", {}, () => t("pick.box")), h("p", { class: "muted small" }, () => t("pick.boxHelp")), blank),
        h("div", { class: "way" }, h("b", {}, () => t("pick.stl")), h("p", { class: "muted small" }, () => t("pick.stlHelp")), h("div", {}, open, stl)),
        h("div", { class: "way" }, h("b", {}, () => t("pick.file")), h("p", { class: "muted small" }, () => t("pick.ownHelp")), h("div", {}, choose, file)))),
    past));
  list(runs);
  begun?.then(reload);
  return {
    leave() { clearTimeout(timer); },
    back: reload,
  };
}
