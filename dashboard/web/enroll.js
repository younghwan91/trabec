// The passkey enrolment page, /editor/enroll (spec "확인" 6). The owner runs `uv run --extra
// dashboard python -m dashboard enroll` at a terminal, types the 10-minute single-use code it
// prints and a device name here, and the button ([Windows Hello로 등록], or by what else unlocks the
// device in the reader's hand: F.thisDevice) registers a platform passkey with
// user verification: POST passkey/enroll/begin {code, name} -> navigator.credentials.create ->
// POST passkey/enroll/finish {code, credential}. Once any passkey is enrolled, a new device
// first confirms with an existing one (POST passkey/enroll/challenge -> navigator.credentials.get)
// and begin carries that assertion; the button stays off until then. The WebAuthn
// JSON and the request helper are editor-form.js's, shared with the editor. Every text reaches
// the page as textContent; nothing is parsed as HTML.
// <main id="enroll" data-state>: loading | off (the editor is off) | broken (GET passkey refused,
// e.g. a hand-corrupted store) | error (unreachable; retried) | unsupported (no WebAuthn here) |
// nolock (the browser says this device has nothing to confirm with) |
// first (no passkey yet) | confirm (a passkey exists: confirm first) | confirming | confirmed |
// registering | done. Read by tests/dashboard/test_editor_browser.py.
import * as F from "./editor-form.js";

const API = "/api/editor/passkey";
const NAME_MAX = 64;  // passkey.NAME_MAX
// passkey.CHALLENGE_TTL, less a margin: the server's clock starts when it answers the challenge
const CONFIRM_MS = 120000 - 10000;

const $ = id => document.getElementById(id);
const S = { devices: [], assertion: null, busy: false, pressed: "" };
const DEVICE = F.thisDevice(navigator.userAgent, navigator.maxTouchPoints);
const UNLOCK = DEVICE.windows ? DEVICE.unlock : "잠금 해제";  // beside words that already say "이 기기"

const TITLES = { done: "등록했습니다", off: "편집기가 꺼져 있습니다", broken: "등록된 패스키를 읽지 못했습니다",
  error: "서버가 응답하지 않습니다", unsupported: "이 주소에서는 등록할 수 없습니다", nolock: "이 기기는 등록할 수 없습니다" };
// The buttons go off while the device or the server answers. The keyboard waits on the step's own box and
// comes back to the button, or goes on to what the new state asks for.
const NEXT = { confirmed: ["en-code", "en-name", "en-go"], done: ["en-done"], confirm: ["en-confirm"], off: ["en-retry"], broken: ["en-retry"],
  error: ["en-retry"], unsupported: ["en-retry"], nolock: ["en-retry"] };
const usable = el => !!el && !el.disabled && el.getClientRects().length > 0;
const BUSY = ["loading", "confirming", "registering"];
function keepKeys(state, at) {
  const waited = at && at.classList.contains("en-step") && !BUSY.includes(state);
  if (!at || (usable(at) && !waited)) return;
  const steps = (NEXT[state] || []).map($).filter(usable), empty = steps.find(el => el.tagName !== "INPUT" || !el.value);
  const to = usable($(S.pressed)) ? $(S.pressed) : empty || steps[0] || [at.closest(".en-step"), $("en-form")].find(usable);
  if (to) to.focus({ preventScroll: true });
}
function setState(state) {
  const el = document.activeElement, at = el && el !== document.body && $("enroll").contains(el) ? el : null;
  if (at && !at.classList.contains("en-step")) S.pressed = at.id;
  $("enroll").dataset.state = state;
  const confirming = state === "confirm" || state === "confirming" || state === "confirmed";
  $("en-step-confirm").hidden = !confirming;
  $("en-confirm").disabled = state !== "confirm";
  $("en-go").disabled = !(state === "first" || state === "confirmed");
  for (const id of ["en-code", "en-name"]) $(id).disabled = !["first", "confirm", "confirming", "confirmed"].includes(state);
  $("en-form-title").textContent = TITLES[state] || "이 기기 등록";
  keepKeys(state, at);
}
// The state to come back to: what the enrolled devices and a held confirmation allow.
const resting = () => S.devices.length ? (S.assertion ? "confirmed" : "confirm") : "first";

function say(id, text, kind) {
  const m = $(id);
  m.textContent = text || "";
  m.className = "cf-msg" + (kind ? " " + kind : "");
}
const msg = (text, kind) => say("en-msg", text, kind);
const confirmMsg = (text, kind) => say("en-confirm-msg", text, kind);

function clearErrors() {
  for (const f of ["code", "name"]) {
    $(`en-${f}-err`).textContent = "";
    $(`en-${f}-err`).hidden = true;
    $(`en-${f}`).removeAttribute("aria-invalid");
  }
}
// A refusal beside its field (code, name), else in the form's message line.
function errorAt(field, text) {
  const box = field && $(`en-${field}-err`);
  if (!box) { msg(text, "err"); return; }
  box.textContent = text;
  box.hidden = false;
  $(`en-${field}`).setAttribute("aria-invalid", "true");
  msg("");
}

function dropAssertion() {
  if (S.assertion) clearTimeout(S.assertion.timer);
  S.assertion = null;
}

// ---- the enrolled devices -----------------------------------------------------------------------
function showDevices(devices, banner) {
  S.devices = devices;
  $("en-devices").replaceChildren(...devices.map(d => {
    const li = document.createElement("li");
    const name = document.createElement("b"), at = document.createElement("span");
    name.textContent = d.name;
    at.textContent = `${F.localTime(d.created_at)} 등록`;
    li.append(name, " — ", at);
    return li;
  }));
  $("en-devices-note").textContent = devices.length ? "" : "아직 등록된 패스키가 없습니다. 첫 기기는 등록 코드만으로 등록합니다.";
  const band = F.newDeviceBand(devices, banner);
  $("en-banner").hidden = !band;
  $("en-banner").textContent = band || "";
}

// GET passkey: true when the list was read (the caller sets the state), false when the page
// cannot go on (off, broken, unreachable: that state and its message are set here).
async function loadDevices() {
  const res = await F.getJson(API);
  if (res.ok && res.body && Array.isArray(res.body.devices)) {
    showDevices(res.body.devices, res.body.banner);
    return true;
  }
  $("en-devices-note").textContent = "목록을 불러오지 못했습니다.";
  if (res.status === 404) {
    setState("off");
    msg("설정 파일의 [editor]에 enabled = true와 origin을 적고 대시보드를 다시 시작하세요.", "err");
  } else if (res.offline) {
    setState("error");
    msg(F.everyText(F.RETRY_MS), "err");  // the heading says what failed
    setTimeout(() => start().catch(fatal), F.RETRY_MS);
  } else {
    setState("broken");  // e.g. 500: a passkey store that cannot be read is never "no passkey yet"
    msg(F.refusal(res), "err");
  }
  return false;
}

function supported() {
  return window.isSecureContext && !!window.PublicKeyCredential && !!(navigator.credentials && navigator.credentials.create);
}

// Only the browser's plain "no" counts: one that cannot say may still be able to.
async function canUnlock() {
  try { return (await PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable()) !== false; } catch (e) { return true; }
}

async function start() {
  if (!(await loadDevices())) return;
  if (!supported()) {
    setState("unsupported");
    msg("패스키는 HTTPS 주소에서만 쓸 수 있습니다. tailscale serve의 주소(설정의 editor.origin)로 여세요.", "err");
    return;
  }
  if (!(await canUnlock())) {
    setState("nolock");
    msg("이 브라우저에서는 이 기기의 " + (DEVICE.windows ? "Windows Hello를" : "잠금 해제(지문·얼굴·PIN)를")
      + " 쓸 수 없습니다. 기기 설정에서 켠 뒤 다시 시도하거나 다른 기기에서 이 화면을 여세요.", "err");
    return;
  }
  setState(resting());
  if (S.devices.length) msg("먼저 위에서 등록된 패스키로 확인하세요.");
}

// ---- 1. confirm with an existing passkey ---------------------------------------------------------
function getError(e) {
  if (e && e.name === "NotAllowedError") return "패스키 확인이 취소되었거나 시간이 지났습니다. 다시 누르면 다시 묻습니다.";
  return `등록된 패스키로 확인하지 못했습니다: ${(e && e.message) || e}`;
}

async function confirmExisting() {
  if (S.busy) return;
  S.busy = true;
  try {
    setState("confirming");
    confirmMsg("등록된 패스키로 확인해 주세요(지문·얼굴·PIN)…");
    const t0 = Date.now();
    const c = await F.postJson(`${API}/enroll/challenge`, {});
    if (!(c.status === 200 && c.body && c.body.publicKey)) {
      if (c.status === 409) await loadDevices();  // nothing enrolled after all
      setState(resting());
      confirmMsg(F.refusal(c), "err");
      return;
    }
    let cred;
    try {
      const pk = typeof PublicKeyCredential.parseRequestOptionsFromJSON === "function"
        ? PublicKeyCredential.parseRequestOptionsFromJSON(c.body.publicKey) : F.requestOptions(c.body.publicKey);
      cred = await navigator.credentials.get({ publicKey: pk });
      if (!cred) throw new Error("패스키가 응답하지 않았습니다.");
    } catch (e) {
      setState(resting());
      confirmMsg(getError(e), "err");
      return;
    }
    dropAssertion();
    const left = Math.max(0, CONFIRM_MS - (Date.now() - t0));
    S.assertion = {
      json: F.credentialToJSON(cred),
      timer: setTimeout(() => {
        S.assertion = null;
        if ($("enroll").dataset.state === "confirmed") {
          setState("confirm");
          confirmMsg("확인이 2분을 넘겨 만료되었습니다. 다시 확인하세요.", "warn");
        }
      }, left),
    };
    setState("confirmed");
    confirmMsg("확인했습니다. 2분 안에 아래에서 이 기기를 등록하세요.", "ok");
    msg("");
  } finally {
    S.busy = false;
  }
}

// ---- 2. register this device ---------------------------------------------------------------------
function createError(e) {
  if (e && e.name === "NotAllowedError") return "패스키 만들기가 취소되었거나 시간이 지났습니다. 다시 누르면 다시 묻습니다.";
  if (e && e.name === "InvalidStateError") return "이 기기는 이미 등록되어 있습니다. [등록된 기기]를 확인하세요.";
  if (e && e.name === "SecurityError") return "이 주소에서는 패스키를 만들 수 없습니다. 설정의 editor.origin 주소로 여세요.";
  return `패스키를 만들지 못했습니다: ${(e && e.message) || e}`;
}

async function register() {
  if (S.busy) return;
  clearErrors();
  const code = F.enrollCode($("en-code").value);
  const name = $("en-name").value.trim();
  if (!code) { errorAt("code", "등록 코드는 터미널에 나온 8자(XXXX-XXXX)입니다. 다시 확인하세요."); return; }
  if (!name || [...name].length > NAME_MAX) { errorAt("name", `기기 이름은 1~${NAME_MAX}자로 적어 주세요.`); return; }
  const second = S.devices.length > 0;
  if (second && !S.assertion) { setState("confirm"); confirmMsg("등록된 패스키로 먼저 확인하세요.", "err"); return; }
  S.busy = true;
  try {
    setState("registering");
    msg("등록을 준비하는 중입니다…");
    const body = second ? { code, name, assertion: S.assertion.json } : { code, name };
    const begin = await F.postJson(`${API}/enroll/begin`, body);
    if (!(begin.status === 200 && begin.body && begin.body.publicKey)) {
      const field = begin.body && begin.body.field;
      // the server spent the confirmation unless it refused before looking at it: the body
      // (422), the code (403 field code), or the request never reached it
      if (second && !(begin.offline || begin.status === 422 || (begin.status === 403 && field === "code"))) dropAssertion();
      if (field === "assertion") await loadDevices();  // someone enrolled meanwhile
      setState(resting());
      errorAt(field, F.refusal(begin));
      if (second && !S.assertion) confirmMsg("등록된 패스키로 다시 확인하세요.", "warn");
      return;
    }
    dropAssertion();  // spent by the server from here on
    msg(`${UNLOCK}로 새 패스키를 만들어 주세요(지문·얼굴·PIN)…`);
    let cred;
    try {
      const pk = typeof PublicKeyCredential.parseCreationOptionsFromJSON === "function"
        ? PublicKeyCredential.parseCreationOptionsFromJSON(begin.body.publicKey) : F.creationOptions(begin.body.publicKey);
      cred = await navigator.credentials.create({ publicKey: pk });
      if (!cred) throw new Error("패스키가 만들어지지 않았습니다.");
    } catch (e) {
      setState(resting());
      msg(createError(e), "err");
      if (second) confirmMsg("다시 하려면 등록된 패스키로 다시 확인하세요.", "warn");
      return;
    }
    msg("등록을 확인하는 중입니다…");
    const fin = await F.postJson(`${API}/enroll/finish`, { code, credential: F.credentialToJSON(cred) });
    if (fin.status === 201 && fin.body && fin.body.device) {
      $("en-code").value = "";
      await loadDevices();
      setState("done");
      confirmMsg("");
      msg(`이제 편집기에서 ${fin.body.device.name}의 패스키로 실행을 확인할 수 있습니다.`, "ok");
      return;
    }
    if (fin.offline) {
      await loadDevices();
      setState(resting());
      msg("서버가 응답하지 않아 등록되었는지 알 수 없습니다. [등록된 기기]에 없으면 처음부터 다시 하세요.", "err");
      return;
    }
    setState(resting());
    errorAt(fin.body && fin.body.field, F.refusal(fin));
  } finally {
    S.busy = false;
  }
}

function fatal(e) {
  setState("error");
  $("en-form-title").textContent = "화면에 오류가 났습니다";
  msg(String((e && e.message) || e), "err");
}

$("en-form").addEventListener("submit", e => { e.preventDefault(); register().catch(fatal); });
$("en-retry").addEventListener("click", () => { setState("loading"); msg(""); start().catch(fatal); });
$("en-copy").addEventListener("click", async () => {
  const b = $("en-copy");
  try { await navigator.clipboard.writeText($("en-cmd").textContent); b.textContent = "복사했습니다"; }
  catch (e) { getSelection().selectAllChildren($("en-cmd")); b.textContent = "Ctrl+C로 복사하세요"; }  // no clipboard here: selected for the keyboard
  setTimeout(() => { b.textContent = "복사"; }, 2600);
});
$("en-confirm").addEventListener("click", () => { confirmExisting().catch(fatal); });
$("en-lead").textContent = `편집기에서 실행을 확인할 때 ${DEVICE.windows ? "이 기기의 Windows Hello를" : DEVICE.unlock + "를"} 씁니다.`;
$("en-go").textContent = DEVICE.windows ? "Windows Hello로 등록" : "이 기기의 잠금 해제로 등록";
$("en-name").placeholder = `예: ${DEVICE.name}`;
setState("loading");
start().catch(fatal);
