// The version in the header, and the window that looks for a newer one and brings it. GitHub is asked when
// the reader presses the button, or as the page opens for who has ticked that; never otherwise.

import { ask } from "./api.js";
import { fill, h, reword } from "./dom.js";
import { say, t } from "./words.js";

const AUTO = "trabec-studio-look-for-updates";
const BACK_MS = 90000, POLL_MS = 700;
const wanted = () => { try { return localStorage.getItem(AUTO) === "yes"; } catch (e) { return false; } };
const want = on => { try { on ? localStorage.setItem(AUTO, "yes") : localStorage.removeItem(AUTO); } catch (e) { /* for this page only */ } };
const wait = ms => new Promise(done => setTimeout(done, ms));

// How the update to `version` ends: null once the studio answers as that version, an error of the server, or
// "gone" when nobody has answered for a while. Asked past ask(), whose band would say that the studio has
// stopped. `starting` is called when it does not answer any more: it is starting again.
async function outcome(version, starting) {
  for (let heard = Date.now(); Date.now() < heard + BACK_MS; await wait(POLL_MS)) {
    try {
      const r = await fetch("/api/update", { cache: "no-store", signal: AbortSignal.timeout(10000) });
      const got = r.ok ? await r.json() : null;
      if (got?.version === version) return null;
      if (got?.error) return got.error;
      if (got?.working) heard = Date.now();
    } catch (e) { starting(); }
  }
  return "gone";
}

// The notes of a release as plain lines, bold where they are bold: without the commands (the button does
// that) and without the marks and addresses of Markdown. Text only, whatever they hold.
export function plain(notes) {
  return notes.replace(/\r/g, "").replace(/^```[^]*?^```$/gm, "").replace(/\[([^\]]+)\]\([^)]*\)/g, "$1").replace(/`/g, "")
    .replace(/^#+ +(.*)$/gm, "**$1**").replace(/^[-*] /gm, "• ").replace(/\n{3,}/g, "\n\n").trim()
    .split(/\*\*(.+?)\*\*/g).map((part, i) => i % 2 ? h("b", {}, part) : part);
}

// `command`: how the studio is started here, as the header's word that it has stopped gives it.
export function updates(command) {
  let version = "", latest = null;
  const name = h("span", {}, () => latest ? t("update.there", { version: latest }) : t("update.button"));
  const button = h("button", { class: "btn", id: "update", type: "button", hidden: true, "aria-label": () => latest ? t("update.there", { version: latest }) : t("update.label", { version }), onclick: () => open() }, h("span", { class: "ver" }), name);
  const mark = got => {
    latest = got.newer ? got.latest : null;
    button.classList.toggle("primary", !!latest);
    reword(button);
  };
  const look = () => ask("/api/update/check", {});

  async function open() {
    let busy = false;
    const body = h("div", { class: "news" }), state = h("p", { role: "status" }), wrong = h("p", { class: "ferr", role: "alert", hidden: true });
    const go = h("button", { class: "btn primary", type: "button", hidden: true }, () => t("update.go"));
    const close = h("button", { class: "btn", type: "button", onclick: () => d.close() }, () => t("update.close"));
    const auto = h("input", { type: "checkbox", onchange: e => want(e.target.checked) });
    auto.checked = wanted();
    const d = h("dialog", { id: "updates", "aria-labelledby": "updates-title", oncancel: e => { if (busy) e.preventDefault(); }, onclose: () => { d.remove(); button.focus(); } },
      h("h2", { id: "updates-title" }, () => t("update.title")), state, body, wrong, h("div", { class: "adds" }, go, close),
      h("label", {}, auto, " ", h("span", {}, () => t("update.auto"))), h("p", { class: "help" }, () => t("update.sends")));
    const fails = error => { wrong.hidden = false; fill(wrong, () => say(error)); };
    const byHand = commands => h("pre", {}, commands.join("\n"));
    document.body.append(d);
    d.showModal();
    fill(state, () => t("update.asking"));
    const got = await look();
    if (!d.isConnected) return;
    if (!got.ok) { fill(state); fails(got.error); return; }
    const u = got.body;
    mark(u);
    fill(state, () => u.newer ? t("update.newer", u) : t("update.latest", { version: u.current }));
    if (!u.newer) return;
    const hands = h("div", { class: "news", hidden: !u.why }, h("p", {}, () => t("update.byHand")), byHand(u.by_hand));
    fill(body, h("h3", {}, () => t("update.notes")), h("div", { class: "notes", tabindex: "0", role: "region", "aria-label": () => t("update.notes") }, plain(u.notes)),
      h("a", { href: u.url, target: "_blank", rel: "noreferrer" }, () => t("update.page")),
      u.why ? h("p", {}, () => say(u.why)) : h("p", {}, () => t("update.keeps")),
      hands,
      u.unfinished ? h("p", { class: "care" }, () => t("update.unfinished", { n: u.unfinished })) : null);
    go.hidden = !!u.why;
    go.onclick = async () => {
      busy = go.disabled = close.disabled = wrong.hidden = true;
      fill(state, () => t("update.working"));
      const begun = await ask("/api/update", { version: u.latest });
      const error = begun.ok ? await outcome(u.latest, () => fill(state, () => t("update.restarting"))) : begun.error;
      if (!error) return location.reload();
      if (error === "gone") {
        fill(state, () => t("update.notBack"));
        fill(body, byHand([command()]));
        go.hidden = true;
      } else {
        fill(state, () => t("update.newer", u));
        fails(error);
        hands.hidden = false;
      }
      busy = go.disabled = close.disabled = false;
    };
  }

  ask("/api/studio").then(async got => {
    if (!got.ok || !got.body.version) return;
    version = got.body.version;
    button.querySelector(".ver").textContent = version;
    button.hidden = false;
    mark({ newer: false });
    if (!wanted()) return;
    const u = await look();
    if (u.ok) mark(u.body);
  });
  return button;
}
