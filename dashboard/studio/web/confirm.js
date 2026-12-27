// The window before a run: what the engine says the conditions are, a name, and [Confirm and run]. It asks
// the server once each time it is opened; the token it gets stands for these very conditions and settings,
// and whatever has changed since then starts nothing. Only a person confirms, so nothing here fills in or
// presses anything by itself, except for the name typed before in this browser.
//   data-state   asking, ready, starting; stale: changed or too old; failed; unknown: no answer came back

import { ask } from "./api.js";
import { fill, h } from "./dom.js";
import { number, say, t } from "./words.js";

const NAME = "trabec-studio-name", MAX_NAME = 80;  // confirm.py MAX_NAME
const SUMMARY_MS = 90000;  // the server gives the engine 60 s
const nameBefore = () => { try { return localStorage.getItem(NAME) || ""; } catch (e) { return ""; } };
const keepName = v => { try { localStorage.setItem(NAME, v); } catch (e) { /* for this page only */ } };

// `ready`: { draft (its id), rev, h_mm, max_iter, preview }: conditions that are saved and have passed.
export function reviewAndRun(ready, app) {
  const { signal } = app;
  let name = nameBefore();
  const title = h("h2", { id: "confirm-title", tabindex: "-1" }), body = h("div", { class: "confirm-body" });
  const d = h("dialog", { id: "confirm", "aria-labelledby": "confirm-title", onclose: () => { signal.removeEventListener("abort", close); d.remove(); } }, title, body);
  const close = () => d.close();
  const cancel = () => h("button", { class: "btn", type: "button", onclick: close }, () => t("page.close"));
  function show(state, says, ...inside) {
    const held = d.contains(document.activeElement);
    d.dataset.state = state;
    fill(title, () => t(says));
    fill(body, ...inside);
    if (held) title.focus();
  }
  // What went wrong, what it means for a run, and what can be done.
  const problem = (state, says, error, after, ...ways) => show(state, says,
    h("p", { role: "alert" }, error ? h("span", {}, () => say(error)) : null, " ", h("b", {}, () => t(after))), h("div", { class: "adds" }, ...ways, cancel()));

  async function question() {
    show("asking", "confirm.title", h("p", { class: "muted", role: "status" }, () => t("confirm.asking")), h("div", { class: "adds" }, cancel()));
    const got = await ask(`/api/drafts/${encodeURIComponent(ready.draft)}/revisions/${ready.rev}/confirm`, { run: { h_mm: ready.h_mm, max_iter: ready.max_iter } }, { signal, limit: SUMMARY_MS });
    if (signal.aborted || !d.open) return;
    if (got.ok) form(got.body);
    else if (got.status === 409) stale(got.error);
    else problem("failed", "confirm.noSummary", got.error, "confirm.nothing", h("button", { class: "btn primary", type: "button", onclick: question }, () => t("page.again")));
  }
  // Too old a window is asked for again here; changed conditions are first seen in the form.
  function stale(error) {
    const old = error.field === "token";
    problem("stale", old ? "confirm.old" : "confirm.changed", error, "confirm.nothing",
      h("button", { class: "btn primary", type: "button", onclick: old ? question : () => { close(); app.show("draft", { id: ready.draft }); } }, () => t("confirm.look")));
  }

  function form({ token, summary, run }) {
    const wrong = h("p", { class: "ferr", id: "by-wrong", role: "alert", hidden: true });
    const by = h("input", { type: "text", id: "by", maxlength: MAX_NAME, autocomplete: "off", spellcheck: "false", required: true, "aria-describedby": "by-wrong", oninput: () => {
      name = by.value;
      go.disabled = !name.trim();
      wrong.hidden = true;
      by.removeAttribute("aria-invalid");
    } });
    by.value = name;
    const go = h("button", { class: "btn primary large go", type: "submit" }, () => t("confirm.go")), state = h("p", { class: "muted", role: "status" });
    go.disabled = !name.trim();
    async function start(e) {
      e.preventDefault();
      if (go.disabled) return;
      title.focus();  // a button that is off keeps no focus
      go.disabled = by.disabled = true;
      d.dataset.state = "starting";
      fill(state, () => t("confirm.starting"));
      const got = await ask("/api/runs", { token, by: name });
      if (got.ok) keepName(name.trim());
      if (signal.aborted) return;
      if (got.ok) { close(); return app.show("run", { id: got.body.id }); }
      if (!d.open) return;
      if (got.status === 422 && got.error.field === "by") {  // the confirmation still stands
        d.dataset.state = "ready";
        fill(state);
        go.disabled = by.disabled = wrong.hidden = false;
        fill(wrong, () => say(got.error));
        by.setAttribute("aria-invalid", "true");
        return by.focus();
      }
      if (got.status === 409) return stale(got.error);
      if (got.status) return problem("failed", "confirm.notStarted", got.error, "confirm.nothing", h("button", { class: "btn primary", type: "button", onclick: question }, () => t("confirm.look")));
      problem("unknown", "confirm.unknown", got.error, "confirm.maybe", h("a", { class: "btn primary", href: "#/" }, () => t("confirm.runs")));
    }
    const { cells } = ready.preview.grid;
    show("ready", "confirm.title",
      h("p", { class: "help", id: "engine-words" }, () => t("confirm.engine")),
      h("pre", { lang: "en", tabindex: "0", "aria-describedby": "engine-words", "aria-label": () => t("confirm.summary") }, summary),
      h("p", {}, () => t("confirm.settings", { h: number(run.h_mm), cells: number(cells), steps: number(run.max_iter) })),
      h("form", { class: "confirm-form", novalidate: true, onsubmit: start },
        h("p", {}, () => t("confirm.means")),
        h("div", { class: "fld" }, h("label", { class: "lab", for: "by" }, () => t("confirm.name")), h("div", { class: "ctl" }, by), wrong),
        h("div", { class: "adds" }, go, cancel(), state)));
  }

  signal.addEventListener("abort", close);
  document.body.append(d);
  d.showModal();
  title.focus();
  question();
}
