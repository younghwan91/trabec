// The plain-language bar at the foot of the conditions screen: hidden unless the server reports an
// available runner (API key + SDK, or Claude Code). Nothing is sent without explicit consent saved
// in localStorage, and every answer applies through the caller's `apply` with one-click Undo.

import { ask } from "./api.js";
import { fill, h } from "./dom.js";
import { say, t } from "./words.js";

const CONSENT = "trabec-studio-assistant-consent";
const ASK_LIMIT_MS = 135000;
const consented = () => { try { return localStorage.getItem(CONSENT) === "yes"; } catch (e) { return false; } };
const giveConsent = () => { try { localStorage.setItem(CONSENT, "yes"); } catch (e) { /* for this page only */ } };

// Matches whether a tree node or 3D tag key was touched by the assistant's last answer.
export function isChanged(changed, key) {
  if (!changed || !changed.size || !key) return false;
  if (changed.has(key)) return true;
  if (key === "supports" && [...changed].some(k => k.startsWith("supports["))) return true;
  if (key === "loads" && [...changed].some(k => k.startsWith("loads."))) return true;
  if (key === "areas" && [...changed].some(k => k.startsWith("areas."))) return true;
  if (key === "cases" && [...changed].some(k => k.startsWith("cases."))) return true;
  if (key === "roles" && [...changed].some(k => k.startsWith("roles."))) return true;
  return false;
}

function askConsent(runner) {
  return new Promise(resolve => {
    const agree = h("button", { class: "btn primary", type: "button" }, () => t("ask.consentAgree"));
    const cancel = h("button", { class: "btn", type: "button" }, () => t("ask.consentCancel"));
    const who = runner === "api" ? "ask.consentApi" : "ask.consentCli";
    const d = h("dialog", { id: "ask-consent", "aria-labelledby": "ask-consent-title", onclose: () => { d.remove(); resolve(d.returnValue === "yes"); } },
      h("h2", { id: "ask-consent-title" }, () => t("ask.consentTitle")),
      h("p", {}, () => t("ask.consentBody")),
      h("p", { class: "help" }, () => t(who)),
      h("div", { class: "adds" }, agree, cancel));
    agree.onclick = () => d.close("yes");
    cancel.onclick = () => d.close("no");
    document.body.append(d);
    d.showModal();
  });
}

// `url`: draft URL (`/api/drafts/<id>`). `getForm()`: current form. `apply(form, changed)`: writes
// the validated form and highlights `changed`. `undo()`: restores the snapshot before the last apply.
export function assistantBar({ url, getForm, apply, undo, clearMarks, signal }) {
  let runner = null, busy = false, hasUndo = false;
  const input = h("input", { type: "text", class: "ask-input", autocomplete: "off", maxLength: 2000,
    "aria-label": () => t("ask.label"), placeholder: () => t("ask.placeholder"), oninput: () => sync() });
  const send = h("button", { class: "btn primary small", type: "submit", disabled: true }, () => t(busy ? "ask.working" : "ask.send"));
  const note = h("div", { class: "ask-note", hidden: true });
  const err = h("p", { class: "ferr", role: "alert", hidden: true });
  const status = h("p", { class: "sr", role: "status" });

  const form = h("form", { class: "ask-row", onsubmit: e => { e.preventDefault(); submit(); } }, input, send);
  const box = h("section", { class: "askbar", id: "askbar", hidden: true, "aria-label": () => t("ask.label") }, note, err, form, status);

  function sync() {
    send.disabled = busy || !input.value.trim();
    input.disabled = busy;
  }

  function showNote(result) {
    hasUndo = true;
    const undoBtn = h("button", { class: "btn small", type: "button", onclick: () => {
      hasUndo = false;
      note.hidden = true;
      undo();
      input.focus();
    } }, () => t("ask.undo"));
    const dismiss = h("button", { class: "btn small", type: "button", "aria-label": () => t("page.close"), onclick: () => {
      hasUndo = false;
      note.hidden = true;
      clearMarks();
    } }, "×");
    const assumed = result.assumed?.length
      ? h("p", { class: "ask-assumed" }, h("b", {}, () => t("ask.assumed")), " ", result.assumed.join(" · "))
      : null;
    fill(note, h("div", { class: "ask-text" }, h("p", {}, result.summary), assumed),
      h("div", { class: "adds" }, undoBtn, dismiss));
    note.hidden = false;
  }

  async function submit() {
    const prompt = input.value.trim();
    if (!prompt || busy) return;
    if (!consented()) {
      const ok = await askConsent(runner);
      if (signal.aborted || !ok) return;
      giveConsent();
    }
    busy = true;
    err.hidden = true;
    fill(err);
    fill(status, () => t("ask.working"));
    sync();
    const got = await ask(`${url}/ask`, { prompt, form: getForm() }, { signal, limit: ASK_LIMIT_MS });
    busy = false;
    sync();
    if (signal.aborted) return;
    if (!got.ok) {
      err.hidden = false;
      fill(err, () => say(got.error));
      fill(status, () => say(got.error));
      return;
    }
    input.value = "";
    sync();
    apply(got.body.form, new Set(got.body.changed || []));
    showNote(got.body);
    fill(status, got.body.summary);
  }

  ask("/api/assistant", undefined, { signal }).then(got => {
    if (signal.aborted || !got.ok || !got.body.available) return;
    runner = got.body.runner;
    box.hidden = false;
    sync();
  });

  return {
    box,
    clear() {
      if (!hasUndo) return;
      hasUndo = false;
      note.hidden = true;
    },
  };
}
