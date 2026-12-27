// The studio's page: its header, the address and the screen it names, and the word that the server is
// gone. A screen is a function (root, params, app) that fills `root` and may return {back(), leave()}:
// back() is called when a server that was gone answers again, leave() when another screen takes over,
// once app.signal is aborted. A screen left before it returned gets no leave().
//   #/            pick.js        pick a part, past runs
//   #/draft/<id>  conditions.js  set its conditions
//   #/run/<id>    a placeholder  the run and its result

import { ask, onLost } from "./api.js";
import { conditions } from "./conditions.js";
import { fill, h, reword } from "./dom.js";
import { pick } from "./pick.js";
import { recolour } from "./stage.js";
import { lang, nameOf, onLang, say, setLang, t } from "./words.js";

const COMMAND = "uv run --extra studio trabec studio", ASK_AGAIN_MS = 3000;
const SCREENS = { pick, draft: conditions, run };
const main = document.getElementById("main"), top = document.getElementById("top"), band = document.getElementById("lost");

// ---- the address ----
const addressOf = (step, { id } = {}) => step === "pick" ? "#/" : `#/${step}/${encodeURIComponent(id)}`;
function where() {
  const m = /^#\/(draft|run)\/([^/]+)$/.exec(location.hash);
  if (/^(#\/?)?$/.test(location.hash)) return { step: "pick", params: {} };
  try { return m ? { step: m[1], params: { id: decodeURIComponent(m[2]) } } : { step: null }; } catch (e) { return { step: null }; }
}
// Goes to a screen: show("pick"), show("draft", { id }), show("run", { id }).
export function show(step, params) {
  const to = addressOf(step, params);
  if (location.hash === to) open();
  else location.hash = to;
}

// ---- the screens ----
// Each screen has an `app` of its own. `app.signal` is aborted when the reader leaves the screen: after every
// wait the screen looks at it before it touches the title, the 3D view or the page, and requests that only
// read are given it. What it still says to `app` then is not heard.
let current = null, leaving = new AbortController(), title = () => t("page.title");
function retitle(says) { title = says ? () => `${says()} · ${t("page.title")}` : () => t("page.title"); document.title = title(); }
function appOf(signal) {
  const app = {
    signal,
    show(step, params) { if (!signal.aborted) show(step, params); },
    // the page's title: a function, asked again after a change of language
    title(says) { if (!signal.aborted) retitle(says); },
    // instead of a screen, a sentence and the way back; `kind`: "noDraft", "noRun" or "noPage"
    nothing(root, kind) {
      app.title(() => t(`page.${kind}`));
      fill(root, h("section", { class: "gone", "data-state": "ready" }, h("h1", { tabindex: "-1" }, () => t(`page.${kind}`)), h("p", {}, () => t(`page.${kind}Why`)),
        h("a", { class: "btn primary", href: "#/" }, () => t("page.back"))));
    },
    // a screen whose first answer did not come: why, and another try, by itself once the server is back
    failed(root, { error }) {
      const again = () => { if (!signal.aborted) open(); };
      fill(root, h("section", { class: "gone", "data-state": "error" }, h("p", { role: "alert" }, () => say(error)),
        h("button", { class: "btn", type: "button", onclick: again }, () => t("page.again"))));
      return { back: again };
    },
  };
  return app;
}
let opened = false;
async function open() {
  const { step, params } = where(), first = !opened;
  opened = true;
  leaving.abort();
  current?.leave?.();
  current = null;
  const { signal } = leaving = new AbortController(), app = appOf(signal);
  steps(step);
  retitle(null);
  scrollTo(0, 0);
  const root = h("div", { class: "screen" });
  main.replaceChildren(root);
  if (step) {
    const got = await SCREENS[step](root, params, app);
    if (signal.aborted) return;
    current = got;
  } else app.nothing(root, "noPage");
  if (!first) root.querySelector("h1")?.focus({ preventScroll: true });  // the reader is told where they are
}

// The page of a run, until there is one: how it stands.
async function run(root, { id }, app) {
  const got = await ask(`/api/runs/${encodeURIComponent(id)}`, undefined, { signal: app.signal });
  if (app.signal.aborted) return null;
  if (got.status === 404) return app.nothing(root, "noRun");
  if (!got.ok) return app.failed(root, got);
  const name = () => nameOf(got.body.title);
  app.title(name);
  fill(root, h("section", { class: "gone", "data-state": "ready" }, h("h1", { tabindex: "-1" }, name),
    h("p", {}, () => t(`state.${got.body.held ? "held" : got.body.state}`)), h("p", { class: "muted" }, () => t("soon.run")),
    h("a", { class: "btn", href: "#/" }, () => t("page.back"))));
  return null;
}

// ---- the header ----
const STEPS = ["pick", "draft", "run", "result"];
const list = h("ol", { class: "steps", "aria-label": () => t("step.label") });
function steps(at) {
  fill(list, ...STEPS.map((s, i) => h("li", { "aria-current": s === at ? "step" : null }, h("i", { class: "num" }, String(i + 1)), h("span", {}, () => t(`step.${s}`)))));
}
function header() {
  const language = [["en", "English"], ["ko", "한국어"]].map(([code, name]) =>
    h("button", { type: "button", lang: code, "aria-pressed": () => String(lang() === code), onclick: () => setLang(code) }, name));
  const colours = h("select", { "aria-label": () => t("page.theme"), onchange: e => theme(e.target.value) },
    ["auto", "light", "dark"].map(v => h("option", { value: v }, () => t(`theme.${v}`))));
  colours.value = document.documentElement.dataset.theme || "auto";
  fill(top, h("a", { class: "skip", href: "#main", onclick: e => { e.preventDefault(); main.focus(); } }, () => t("page.skip")),
    h("a", { class: "brand", href: "#/", "aria-label": () => t("page.home") }, h("img", { src: "icon.svg", alt: "", width: 22, height: 22 }), h("span", {}, h("b", {}, "trabec"), " studio")),
    list,
    h("div", { class: "tools" }, h("div", { class: "seg", role: "group", "aria-label": () => t("page.language") }, language), colours));
}
function theme(name) {
  if (name === "auto") delete document.documentElement.dataset.theme; else document.documentElement.dataset.theme = name;
  try { name === "auto" ? localStorage.removeItem("trabec-theme") : localStorage.setItem("trabec-theme", name); } catch (e) { /* for this page only */ }
  recolour();
}

// ---- the server is gone ----
let asking = null;
onLost(() => {
  if (asking) return;
  band.hidden = false;
  fill(band, h("b", {}, () => t("lost.title")), h("p", {}, () => t("lost.how")), h("code", {}, COMMAND));
  const again = async () => {
    const got = await ask("/api/studio");
    asking = got.ok ? null : setTimeout(again, ASK_AGAIN_MS);
    if (!got.ok) return;
    band.hidden = true;
    fill(band);
    current?.back?.();
  };
  asking = setTimeout(again, ASK_AGAIN_MS);
});

onLang(() => { document.documentElement.lang = lang(); document.title = title(); reword(); });
document.documentElement.lang = lang();
header();
addEventListener("hashchange", open);
open();
