// The frame round the picture of the conditions, as CAD programs have it: tools on top, the tree of what is
// set on the left, the directions to look from, and tags on the part itself. It knows nothing of the form:
// conditions.js says what stands in the tree and what a tool does.

import { fill, h } from "./dom.js";
import { t } from "./words.js";

const PATHS = {
  size: "M4 8l9-4 9 4v10l-9 4-9-4z M4 8l9 4 9-4 M13 12v10", support: "M5 4v18 M5 8h12v10H5 M1 8l4-3 M1 13l4-3 M1 18l4-3 M1 23l4-3",
  force: "M13 3v14 M8 12l5 6 5-6 M4 22h18", heat: "M8 4c-4 5 4 6 0 11 M14 4c-4 5 4 6 0 11 M20 4c-4 5 4 6 0 11 M4 21h18",
  solid: "M4 4h18v18H4z M4 12l8-8 M4 20l16-16 M12 22l10-10", empty: "M4 4h18v18H4z M9 9l8 8 M17 9l-8 8",
  material: "M13 4a9 9 0 1 0 0 18 9 9 0 0 0 0-18 M5 10c6 3 10 3 16 0 M5 17c6-3 10-3 16 0", amounts: "M4 4h18v18H4z M10 4v18 M16 4v18 M4 10h18 M4 16h18",
};
function icon(name) {
  const NS = "http://www.w3.org/2000/svg", s = document.createElementNS(NS, "svg"), p = document.createElementNS(NS, "path");
  s.setAttribute("viewBox", "0 0 26 26");
  s.setAttribute("aria-hidden", "true");
  p.setAttribute("d", PATHS[name]);
  s.append(p);
  return s;
}

// The tools: [[a word for the group, [names]]]. `use(name)` on a press; `last` stands at the end.
export function ribbon(groups, use, last) {
  const all = new Map();
  const nav = h("nav", { class: "ribbon", "aria-label": () => t("bench.tools") }, groups.map(([word, names]) => h("div", { class: "kit", role: "group", "aria-label": () => t(word) },
    h("div", { class: "kit-tools" }, names.map(n => {
      const b = h("button", { type: "button", class: "tool", "data-tool": n, "aria-pressed": "false", onclick: () => use(n) }, icon(n), h("span", {}, () => t(`tool.${n}`)));
      all.set(n, b);
      return b;
    })), h("small", { "aria-hidden": "true" }, () => t(word)))), last);
  return { box: nav, set(on, off = []) { for (const [n, b] of all) { b.setAttribute("aria-pressed", String(n === on)); b.disabled = off.includes(n); } } };
}

// The tree. draw(nodes, at): a node is {key, name, value, tone, under, bad}; `at` is the key of the chosen one.
export function tree(choose) {
  const list = h("ul", { class: "nodes", "aria-label": () => t("bench.tree") });
  return { box: list, draw(nodes, at) {
    const held = list.contains(document.activeElement) ? document.activeElement.dataset.key : null;
    fill(list, ...nodes.map(n => h("li", {}, h("button", { type: "button", class: `node${n.under ? " kid" : ""}${n.touched ? " touched" : ""}`, "data-key": n.key, "aria-current": n.key === at ? "true" : null, onclick: () => choose(n.key) },
      n.under ? h("i", { class: `chip ${n.tone}` }) : h("i", { class: n.bad ? "need" : "ok", role: "img", "aria-label": () => t(n.bad ? "bench.need" : "bench.ok") }, n.bad ? "!" : "✓"),
      h("span", { class: "name" }, n.name), n.under && n.bad ? h("i", { class: "need", role: "img", "aria-label": () => t("bench.need") }, "!") : null,
      n.touched ? h("i", { class: "chg", role: "img", "aria-label": () => t("ask.changed") }, "●") : null, h("span", { class: "sum" }, n.value ?? "")))));
    if (held) [...list.querySelectorAll("button")].find(b => b.dataset.key === held)?.focus();
  } };
}

export function views(look) {
  return h("div", { class: "views panel", role: "group", "aria-label": () => t("bench.views") }, ["top", "front", "side", "iso"].map(v => h("button", { type: "button", "data-view": v, onclick: () => look(v) }, () => t(`view.${v}`))));
}

// Tags on the part: {key, at: () => [x, y, z] in mm or null, tone, value, unit, name, put}. With `put` the value is
// typed there, otherwise the tag only names what it stands on. They follow the view.
export function tags(choose) {
  const box = h("div", { class: "tags" });
  let all = [];
  return { box, draw(items, at) {
    const typing = box.contains(document.activeElement);
    if (typing && items.map(i => i.key).join() === all.map(i => i.key).join()) { all = items.map((x, i) => ({ ...x, e: all[i].e })); return; }  // not under the reader's hands
    all = items.map(x => {
      const e = x.put ? h("label", { class: `tag ${x.tone}`, "data-tag": x.key }, h("input", { type: "number", step: "any", min: 0, "aria-label": x.name, autocomplete: "off", onfocus: () => choose(x.key, false),
        oninput: i => x.put(i.target.value === "" ? null : i.target.valueAsNumber), onwheel: i => i.target.blur() }), x.unit)
        : h("button", { type: "button", class: `tag ${x.tone}`, "data-tag": x.key, tabindex: "-1", onclick: () => choose(x.key) }, x.name);
      if (x.put) e.querySelector("input").value = x.value ?? "";
      if (x.key === at) e.dataset.on = "";
      if (x.touched) e.dataset.changed = "";
      return { ...x, e };
    });
    box.replaceChildren(...all.map(x => x.e));
  }, place(spot) {
    const taken = [];
    for (const { at, e } of all) {
      const p = at(), s = p && spot(p);
      e.hidden = !s;
      while (s && taken.some(o => Math.abs(o.x - s.x) < 70 && Math.abs(o.y - s.y) < 30)) s.y -= 32;  // one over the other
      if (s) taken.push(s);
      if (s) e.style.transform = `translate(${s.x.toFixed(1)}px, ${s.y.toFixed(1)}px) translate(-50%, -100%)`;
    }
  }, value(key, v) {
    const e = all.find(x => x.key === key)?.e.querySelector("input");
    if (e && e !== document.activeElement) e.value = v ?? "";
  } };
}

// The px that panels cover on each side of `place`. A panel that spans most of it, as under a narrow window's
// view, covers nothing, nor does a mere row of buttons.
export function covered(place, panels) {
  const at = place.getBoundingClientRect(), out = { left: 0, right: 0 };
  for (const e of panels) {
    const r = e.getBoundingClientRect();
    if (!r.width || r.top >= at.bottom || r.bottom <= at.top || r.width > 0.6 * at.width || r.height < 64) continue;
    if (r.left - at.left < at.right - r.right) out.left = Math.max(out.left, r.right - at.left + 8); else out.right = Math.max(out.right, at.right - r.left + 8);
  }
  return out;
}
