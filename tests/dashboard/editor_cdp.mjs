// Drives the 문제 편집 tab in headless Chromium over the DevTools protocol (Node's own WebSocket,
// no packages) for tests/dashboard/test_editor_browser.py, and prints one JSON object of what it
// saw. usage: node editor_cdp.mjs <chromium> <url> [loop | run-field | switch | refused-start |
// confirm | e2e | layers | ux | enroll-first | enroll-second | enroll-broken] [shots dir]
// Ends by CDP_STARTUP_MS + CDP_DEADLINE_MS at the latest (see `abort`); run it through
// tests/dashboard/cdp_run.py.
// "Offline" is every /api/editor/ request failing at the network level (Fetch.failRequest, as
// when the dashboard restarts or the tailnet drops); "back" lets them through again.
//   loop (default):
//     1. the start's preview is drawn (ready, r1)
//     2. two quick edits of the tip force (azimuth 90, elevation 0): updating, then one revision
//        (r2) and its preview, the arrow along +y
//     3. offline, an edit ends in state error with the message shown
//     4. back: the screen retries by itself and reaches ready again (r3)
//   run-field: offline, a force edit fails; then the job cap (a field that writes no revision)
//     is edited; back: the retry still runs and reaches ready (r2)
//   switch: offline, a force edit fails; the start is switched to another template (fails too)
//     and the reader edits whatever form is on screen; back: the new start's draft comes up by
//     itself (r1), the left draft gets nothing, and an edit then writes r2 to the new one
//   refused-start: switching the start is refused by the dashboard (a 500, not the network): the
//     form says so and offers [다시 시도], the view and summary are marked stale meanwhile; the
//     retry brings the new start up
//   confirm: the run path with a software passkey (CDP_PASSKEY: {key: PKCS#8 base64, id:
//     base64url, origin}, a stand-in for navigator.credentials.get that signs in the page with
//     WebCrypto; tests only). [확인하고 실행] opens the window locked; paste and drop are refused;
//     read to its end it unlocks; the typed digits and the passkey queue job 1, shown running
//     (live frames in the 3D view), then stopped; job 2 runs to its end and its result is shown.
//     Screenshots of the window and of the job list go to [shots dir] when given.
//   e2e: the whole editor on Chrome's own WebAuthn stack, a CDP virtual authenticator (ctap2,
//     internal, resident key, user verification; tests only) in place of Windows Hello. The url
//     must be http://localhost:<port>/... (rp id localhost). First, on a page of that origin,
//     the enrolment routes with CDP_ENROLL ({code, name}: a code the test made):
//     enroll/begin -> navigator.credentials.create -> enroll/finish. Then the editor: the start's
//     preview; the tip force's elevation -90 -> -45 (and its swing plane yz -> xz, where the
//     tilted force lies) turns the arrow; [확인하고 실행], the window
//     (the engine's summary, the digest) read to its end, the digest's 8 digits typed, [패스키로
//     실행] (navigator.credentials.get answered by the authenticator); the job running in the
//     3D view (live), then done with its result; the research run list and the 주의 rows; the
//     authenticator's credential. [shots dir]/editor.png: the whole editor at the end, in a
//     window 1400 px wide and as tall as the editor (the confirm window is never resized).
//   enroll-first, enroll-second, enroll-broken: the enrolment page (url .../editor/enroll at
//     http://localhost:<port>) on a CDP virtual authenticator as in e2e, with CDP_ENROLL ({code,
//     name, carry?}). first: no passkey yet; a malformed code is refused on the page (no
//     request); the code and name register one; reloaded, "등록된 패스키로 먼저 확인" comes first,
//     the confirmation (get()) is answered, and the same code again is refused beside the code
//     field; the authenticator's credentials are printed (with their private keys: test keys
//     only) for the next run. second: the first run's credentials carried into this browser's
//     authenticator (a passkey the new device can use), a registration posted without a
//     confirmation is refused, the page's confirmation answered by it, then that authenticator
//     replaced by a fresh one (the new device) which registers; [shots dir]/enroll.png at the
//     end. broken: only the page as it opened (a store the test corrupted).
//   dom: the page once it is there: every source answered and drawn, and the 3D view settled (ready, refused,
//     failed, or live with a frame). steps.dom is its html, also when that never came (steps.settled false).
//   hang (tests only): a page call that never returns, to check that the deadline or the caller's
//     kill leaves no Chromium and no profile behind (any url, about:blank will do).
//   ux: the editor's usability and accessibility checks (docs in test_editor_browser.py's
//     test_editor_usability_and_access): the draft reopened by a bare #editor, ...
//   layers: the run list's 3D view (#3d=... in the url, editor off): the void toggle clicked on
//     and off; data-layers, the legend's 비움 row and the address after each click.
import { spawn } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync, writeSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const [chrome, url, scenario = "loop", shots = null] = process.argv.slice(2);
// The software passkey: navigator.credentials.get answered by an ES256 key the test enrolled,
// signed in the page (WebCrypto), shaped as a browser's PublicKeyCredential without toJSON.
const PASSKEY = process.env.CDP_PASSKEY ? JSON.parse(process.env.CDP_PASSKEY) : null;
const passkeyStub = pk => `(() => {
  const KEY = ${JSON.stringify(pk.key)}, ID = ${JSON.stringify(pk.id)}, ORIGIN = ${JSON.stringify(pk.origin)};
  const bin = s => Uint8Array.from(atob(s), c => c.charCodeAt(0));
  const unurl = s => bin(s.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - s.length % 4) % 4));
  const u8 = b => b instanceof ArrayBuffer ? new Uint8Array(b) : new Uint8Array(b.buffer, b.byteOffset, b.byteLength);
  const url = b => btoa(String.fromCharCode(...u8(b))).replace(/\\+/g, "-").replace(/\\//g, "_").replace(/=+$/, "");
  const int = b => { let i = 0; while (i < b.length - 1 && b[i] === 0) i++; b = b.slice(i); if (b[0] & 0x80) b = Uint8Array.of(0, ...b); return Uint8Array.of(2, b.length, ...b); };
  const der = sig => { const r = int(sig.slice(0, 32)), s = int(sig.slice(32)); return Uint8Array.of(0x30, r.length + s.length, ...r, ...s); };
  window.__pk = { calls: 0, options: null };
  const get = async ({ publicKey }) => {
    window.__pk.calls++;
    window.__pk.options = { rpId: publicKey.rpId, uv: publicKey.userVerification, allow: (publicKey.allowCredentials || []).map(c => url(c.id)) };
    const client = new TextEncoder().encode(JSON.stringify({ type: "webauthn.get", challenge: url(publicKey.challenge), origin: ORIGIN, crossOrigin: false }));
    const rp = new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(publicKey.rpId)));
    const auth = Uint8Array.of(...rp, 0x05, 0, 0, 0, 0);  // user present and verified, count 0
    const key = await crypto.subtle.importKey("pkcs8", bin(KEY), { name: "ECDSA", namedCurve: "P-256" }, false, ["sign"]);
    const hash = new Uint8Array(await crypto.subtle.digest("SHA-256", client));
    const sig = new Uint8Array(await crypto.subtle.sign({ name: "ECDSA", hash: "SHA-256" }, key, Uint8Array.of(...auth, ...hash)));
    return { id: ID, rawId: unurl(ID).buffer, type: "public-key", authenticatorAttachment: "platform",
      response: { clientDataJSON: client.buffer, authenticatorData: auth.buffer, signature: der(sig).buffer, userHandle: null },
      getClientExtensionResults: () => ({}) };
  };
  Object.defineProperty(navigator, "credentials", { value: { get }, configurable: true });
})();`;
// The e2e scenario's enrolment ({code, name}) and its authenticator: a platform passkey with
// user verification, as Windows Hello is (WebAuthn.addVirtualAuthenticator; tests only).
const ENROLL = process.env.CDP_ENROLL ? JSON.parse(process.env.CDP_ENROLL) : null;
const VIRTUAL_AUTHENTICATOR = { protocol: "ctap2", transport: "internal", hasResidentKey: true,
  hasUserVerification: true, isUserVerified: true };
// The browser's profile: CDP_PROFILE (the caller's, which it removes too) or a new temporary one.
const profile = process.env.CDP_PROFILE || mkdtempSync(join(tmpdir(), "trabec-cdp-"));
const args = ["--no-sandbox", `--user-data-dir=${profile}`, "--use-angle=swiftshader", "--enable-unsafe-swiftshader",
  "--window-size=1400,1000", "--remote-debugging-port=0", "about:blank"];
if (!chrome.includes("headless-shell")) args.unshift("--headless=new");
// Chromium stays in this process's group (no `detached`), so a caller that started the driver in
// its own session can kill both with one killpg (tests/dashboard/cdp_run.py does). Its stderr
// is kept (the last CHROME_LOG_MAX characters) for the report: why it did not start, if it did not.
const CHROME_LOG_MAX = 4000;
const proc = spawn(chrome, args, { stdio: ["ignore", "ignore", "pipe"] });
const sleep = ms => new Promise(r => setTimeout(r, ms));
const T0 = Date.now();
const out = { steps: {}, phase: "launch", times: {}, chromeLog: "" };
const phase = name => { out.phase = name; out.times[name] = Date.now() - T0; };  // ms since launch
// The whole browser is gone: "exit" is the first process alone, "close" comes when nobody holds its stderr any more, and
// every child inherits that. The children live a moment longer and write to the profile: removed after "exit", it was
// left behind (ENOTEMPTY).
const closed = new Promise(r => proc.once("close", r));
const gone = ms => Promise.race([closed, sleep(ms)]);
const removeProfile = () => {
  try { rmSync(profile, { recursive: true, force: true }); } catch (e) { console.error(`the profile is left: ${e.message}`); }
};
proc.stderr.setEncoding("utf8");
proc.stderr.on("data", d => { out.chromeLog = (out.chromeLog + d).slice(-CHROME_LOG_MAX); });
// Two clocks. Start-up (CDP_STARTUP_MS, default 60 s): from launch until the page is open at
// `url` (Page.navigate answered; e2e enrols before that); a browser that is not ready by then, or exits first, ends the run with
// exit code 4 ("Chromium did not start", the phase it stopped in, and its stderr). The deadline
// (CDP_DEADLINE_MS, default 180 s) starts only once the page is ready, so a slow cold start
// (fonts, a loaded runner) does not eat the scenario's time; every wait is cut to what is left of
// it minus RESERVE_MS (the end: screenshot, closing), and a run still going at the deadline (a
// call on a hung page never returns) is ended by the watchdog: Chromium killed, the profile
// removed, what was seen printed, exit code 3. SIGTERM and SIGINT end it the same way. The
// caller's timeout must exceed the two together (cdp_run.py sets both).
const STARTUP_MS = Number(process.env.CDP_STARTUP_MS) || 60000;
const DEADLINE_MS = Number(process.env.CDP_DEADLINE_MS) || 180000;
const RESERVE_MS = Math.min(10000, DEADLINE_MS / 4);
let T_END = Date.now() + STARTUP_MS + DEADLINE_MS;  // set again once the page is ready
const cap = ms => Math.max(0, Math.min(ms, T_END - RESERVE_MS - Date.now()));
let ending = false, printed = false;
const report = () => {  // what was seen, once, whichever way the run ends
  if (printed) return;
  printed = true;
  try { writeSync(1, JSON.stringify(out) + "\n"); } catch (e) { /* the reader is gone */ }
};
const abort = async (why, code) => {
  if (ending) return;
  ending = true;
  out.error = why;
  proc.kill("SIGKILL");  // nothing to a browser that has exited
  await gone(3000);
  report();
  removeProfile();
  process.exit(code);
};
const notStarted = why => abort(`Chromium did not start: ${why} (phase ${out.phase})`, 4);
const startup = setTimeout(() => notStarted(`not ready within ${STARTUP_MS} ms`), STARTUP_MS);
startup.unref();
proc.once("exit", (code, signal) => { if (out.phase !== "ready") notStarted(`it exited (code ${code}, signal ${signal})`); });
proc.once("error", e => notStarted(String(e)));
const ready = () => {  // the page is open: the deadline's clock starts now
  clearTimeout(startup);
  phase("ready");
  T_END = Date.now() + DEADLINE_MS;
  setTimeout(() => abort(`the driver's deadline (${DEADLINE_MS} ms after ready) passed`, 3), DEADLINE_MS).unref();
};
process.on("SIGTERM", () => abort("stopped (SIGTERM)", 143));
process.on("SIGINT", () => abort("stopped (SIGINT)", 130));
try {
  phase("port");
  let port = null;
  while (!port) {  // bounded by the start-up clock
    await sleep(50);
    const f = join(profile, "DevToolsActivePort");
    if (existsSync(f)) port = readFileSync(f, "utf8").split("\n")[0] || null;
  }
  phase("target");
  if (typeof WebSocket === "undefined") throw new Error(`node ${process.version} has no global WebSocket (needs 22 or later)`);
  const page = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).find(t => t.type === "page");
  if (!page) throw new Error("Chromium lists no page target");
  const ws = new WebSocket(page.webSocketDebuggerUrl);
  phase("socket");
  await new Promise((ok, bad) => { ws.onopen = ok; ws.onerror = bad; });
  phase("page");
  let id = 0;
  const pending = new Map();
  let failing = false, refusing = false;
  ws.onmessage = e => {
    const m = JSON.parse(e.data);
    if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); }
    if (m.method === "Fetch.requestPaused") {  // only while failing or refusing: Fetch is disabled otherwise
      const p = m.params;
      if (refusing) {  // the dashboard answers, with a refusal (not a network failure)
        const body = Buffer.from(JSON.stringify({ error: "초안을 만들지 못했습니다(시험의 거절)", field: null })).toString("base64");
        send("Fetch.fulfillRequest", { requestId: p.requestId, responseCode: 500,
          responseHeaders: [{ name: "content-type", value: "application/json" }], body });
      } else send(failing ? "Fetch.failRequest" : "Fetch.continueRequest",
        failing ? { requestId: p.requestId, errorReason: "ConnectionRefused" } : { requestId: p.requestId });
    }
  };
  const send = (method, params = {}) => new Promise(r => { const i = ++id; pending.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
  const evaluate = async expr => {
    const r = await send("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true });
    const x = r.result.exceptionDetails;
    if (x) throw new Error(`${(x.exception || {}).description || x.text}, in: ${expr.slice(0, 200)}`);  // which one, and what it said
    return r.result.result.value;
  };
  const must = async (method, params = {}) => {  // a command whose failure ends the run
    const r = await send(method, params);
    if (r.error) throw new Error(`${method}: ${JSON.stringify(r.error)}`);
    return r.result;
  };
  const loaded = async (href, ms = 20000) => {
    ms = cap(ms);
    const t0 = Date.now();
    while (Date.now() - t0 < ms) {
      const ok = await evaluate(`location.href === ${JSON.stringify(href)} && document.readyState === "complete"`).catch(() => false);
      if (ok) return true;
      await sleep(50);
    }
    throw new Error("the page did not load: " + href);
  };
  // Enrolment by the routes alone, the calls the enrolment page (/editor/enroll, its own
  // enroll-* scenarios) makes, on a page of the editor's origin: the code and name to
  // enroll/begin, its options to navigator.credentials.create (the virtual authenticator
  // answers), the credential's toJSON() and the code to enroll/finish.
  const enrol = async href => {
    await send("Page.navigate", { url: href });
    await loaded(href);
    return evaluate(`(async () => {
      const code = ${JSON.stringify(ENROLL.code)}, name = ${JSON.stringify(ENROLL.name)};
      const post = async (path, body) => {
        const r = await fetch(path, { method: "POST", credentials: "same-origin",
          headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
        return { status: r.status, body: await r.json() };
      };
      const begin = await post("/api/editor/passkey/enroll/begin", { code, name });
      if (begin.status !== 200) return { begin };
      if (typeof PublicKeyCredential.parseCreationOptionsFromJSON !== "function") return { error: "no parseCreationOptionsFromJSON" };
      const options = begin.body.publicKey;
      const cred = await navigator.credentials.create({ publicKey: PublicKeyCredential.parseCreationOptionsFromJSON(options) });
      const json = cred.toJSON();
      const finish = await post("/api/editor/passkey/enroll/finish", { code, credential: json });
      return { begin: { status: begin.status, rpId: options.rp.id, uv: options.authenticatorSelection.userVerification,
          attachment: options.authenticatorSelection.authenticatorAttachment },
        credential: { id: json.id, attachment: cred.authenticatorAttachment, transports: json.response.transports || [] },
        finish, origin: location.origin, secure: window.isSecureContext };
    })()`);
  };
  const snap = () => evaluate(`(() => {
    const ed = document.getElementById("editor"), t = id => { const e = document.getElementById(id); return e ? e.textContent : null; };
    if (!ed) return { state: null };  // the page is still loading
    return { state: ed.dataset.state, rev: ed.dataset.rev || null, arrow: ed.dataset.arrow || null, head: t("ed-changes"),
      revText: t("ed-rev"), hash: location.hash, template: document.getElementById("f-template")?.value || null,
      // what is said, without the words of the buttons in it ([다시 시도])
      errors: [...document.querySelectorAll(".ferr:not([hidden])")].map(e => [...e.childNodes].filter(n => n.nodeName !== "BUTTON").map(n => n.textContent).join("").trim()),
      rejections: window.__rejections || 0 };
  })()`);
  const until = async (pred, ms = 40000) => {
    ms = cap(ms);
    const t0 = Date.now();
    let s = null;
    while (Date.now() - t0 < ms) { s = await snap(); if (pred(s)) return s; await sleep(100); }
    return { ...s, timedOut: true };
  };
  const poll = async (probe, pred, ms = 40000, gap = 150) => {
    ms = cap(ms);
    const t0 = Date.now();
    let v = null;
    while (Date.now() - t0 < ms) { v = await probe(); if (pred(v)) return v; await sleep(gap); }
    return v && typeof v === "object" ? { ...v, timedOut: true } : { value: v, timedOut: true };
  };
  const type = (field, value, event = "input") => evaluate(`(() => { const e = document.getElementById(${JSON.stringify(field)});
    e.value = ${JSON.stringify(value)}; e.dispatchEvent(new Event(${JSON.stringify(event)}, { bubbles: true })); return true; })()`);
  const offline = async () => { failing = true; await send("Fetch.enable", { patterns: [{ urlPattern: "*/api/editor/*" }] }); };
  const back = async () => { failing = false; await send("Fetch.disable"); };
  // The fake job runs until this file is there (fake_modal.py): it ends once it was seen running, however long a
  // slow page took to look.
  const endJob = () => writeFileSync(process.env.FAKE_MODAL_UNTIL, "");
  // Before a real key, wheel or finger: the page as it is now is on screen. The browser scrolls the page last shown, so
  // an input that comes earlier is lost, and it is sent only once.
  const drawn = () => send("Page.captureScreenshot", { format: "jpeg", quality: 1, optimizeForSpeed: true });
  const failedOnce = s => s.state === "error" && s.errors.some(e => e.includes("서버가 응답하지 않습니다"));

  // ---- the run path's probes (confirm, e2e) ----
  const shot = async name => {
    if (!shots) return;
    const r = await send("Page.captureScreenshot", { format: "png", captureBeyondViewport: false });
    writeFileSync(join(shots, name), Buffer.from(r.result.data, "base64"));
  };
  const dialog = () => evaluate(`(() => {
    const d = document.getElementById("confirm"), t = id => document.getElementById(id).textContent;
    return { open: d.open, state: d.dataset.state, unlocked: d.dataset.unlocked, msg: t("cf-msg"), summary: t("cf-summary"),
      digest: t("cf-digest"), run: t("cf-run"), changes: t("cf-changes"), sum: t("cf-sum"), what: t("cf-what"), typedDisabled: document.getElementById("cf-typed").disabled,
      goDisabled: document.getElementById("cf-go").disabled, canvas: !!document.querySelector("#cf-stage canvas"),
      scrollable: (b => b.scrollHeight > b.clientHeight + 2)(document.getElementById("cf-scroll")) };
  })()`);
  const rows = () => evaluate(`[...document.querySelectorAll("#ed-job-list .job")].map(r => ({ id: r.dataset.job,
    state: r.dataset.state, label: r.dataset.label, text: r.querySelector(".job-status").textContent,
    title: r.querySelector(".job-when").textContent + r.querySelector(".job-title").textContent, buttons: [...r.querySelectorAll(".job-actions button")].map(b => b.textContent) }))`);
  const untilRows = async (pred, ms = 40000) => {
    ms = cap(ms);
    const t0 = Date.now();
    let r = null;
    while (Date.now() - t0 < ms) { r = await rows(); if (pred(r)) return r; await sleep(200); }
    return { rows: r, timedOut: true };
  };
  const untilDialog = async (pred, ms = 30000) => {
    ms = cap(ms);
    const t0 = Date.now();
    let d = null;
    while (Date.now() - t0 < ms) { d = await dialog(); if (pred(d)) return d; await sleep(100); }
    return { ...d, timedOut: true };
  };
  const view = () => evaluate(`(() => { const ed = document.getElementById("editor");
    return { view: ed.dataset.view || null, mode: ed.dataset.mode || null, step: ed.dataset.step || null, label: document.getElementById("ed-label").textContent,
      labelClass: document.getElementById("ed-label").className,
      title: document.getElementById("ed-job-title").textContent, back: !document.getElementById("ed-back").hidden,
      curve: document.getElementById("ed-curve").hidden ? null : document.getElementById("ed-curve").textContent,
      note: document.getElementById("ed-note").textContent, passkey: document.getElementById("ed-passkey").textContent,
      layers: document.getElementById("ed-stage").dataset.layers || "",
      run: document.getElementById("ed-run").disabled, stop: document.getElementById("ed-stop").textContent,
      thr: !!document.getElementById("ed-thr") && !document.getElementById("ed-thr-box").hidden,
      foot: document.getElementById("ed-view-foot").textContent,
      canvas: (document.querySelector("#ed-stage canvas") || { getAttribute: () => "" }).getAttribute("aria-label") || "",
      msg: (document.querySelector("#ed-stage .v3d-msg") || {}).textContent || "" }; })()`);
  const untilView = async (pred, ms = 40000) => {
    ms = cap(ms);
    const t0 = Date.now();
    let v = null;
    while (Date.now() - t0 < ms) { v = await view(); if (pred(v)) return v; await sleep(150); }
    return { ...v, timedOut: true };
  };

  await send("Page.enable");
  await send("Page.addScriptToEvaluateOnNewDocument", { source:
    "window.__rejections = 0; addEventListener('unhandledrejection', () => { window.__rejections++; });" });
  if (scenario === "confirm") {
    if (!PASSKEY) throw new Error("the confirm scenario needs CDP_PASSKEY");
    await send("Page.addScriptToEvaluateOnNewDocument", { source: passkeyStub(PASSKEY) });
  }
  const enrolling = scenario.startsWith("enroll-");
  if (enrolling) {
    if (!ENROLL) throw new Error("the enroll scenarios need CDP_ENROLL");
    if (new URL(url).hostname !== "localhost") throw new Error("the enroll scenarios need a http://localhost url");
    await send("Page.addScriptToEvaluateOnNewDocument", { source:
      "window.__posts = 0; { const f = window.fetch; window.fetch = (u, i) => { if (i && i.method === 'POST') window.__posts++; return f(u, i); }; }" });
    await must("WebAuthn.enable", { enableUI: false });
    out.steps.authenticator = (await must("WebAuthn.addVirtualAuthenticator", { options: VIRTUAL_AUTHENTICATOR })).authenticatorId;
    for (const c of ENROLL.carry || []) {
      await must("WebAuthn.addCredential", { authenticatorId: out.steps.authenticator, credential: {
        credentialId: c.credentialId, isResidentCredential: c.isResidentCredential, rpId: c.rpId,
        privateKey: c.privateKey, userHandle: c.userHandle, signCount: c.signCount } });
    }
  }
  if (scenario === "e2e") {
    if (!ENROLL) throw new Error("the e2e scenario needs CDP_ENROLL");
    if (new URL(url).hostname !== "localhost") throw new Error("the e2e scenario needs a http://localhost url");
    await must("WebAuthn.enable", { enableUI: false });
    out.steps.authenticator = (await must("WebAuthn.addVirtualAuthenticator", { options: VIRTUAL_AUTHENTICATOR })).authenticatorId;
    out.steps.enrolled = await enrol(new URL("/api/editor/passkey", url).href);
  }
  phase("navigate");
  await send("Page.navigate", { url });
  ready();
  if (!["layers", "dom", "hang"].includes(scenario) && !enrolling) out.steps.start = await until(s => s && s.state === "ready");

  if (scenario === "loop") {
    await type("f-load-tip-az", "90");
    await sleep(100);
    await type("f-load-tip-el", "0");
    out.steps.typed = await snap();
    out.steps.edited = await until(s => s.state === "ready" && s.rev === "2");
    await offline();
    await type("f-load-tip-mag", "120");
    out.steps.offline = await until(s => s.state === "error");
    await back();
    out.steps.recovered = await until(s => s.state === "ready" && s.rev === "3");
  } else if (scenario === "run-field") {
    await offline();
    await type("f-load-tip-mag", "120");
    out.steps.offline = await until(failedOnce);
    await type("f-usd", "0.06");  // money only: no revision of its own
    await sleep(200);
    out.steps.runEdited = await snap();
    await back();
    out.steps.recovered = await until(s => s.state === "ready" && s.rev === "2");
  } else if (scenario === "switch") {
    out.steps.startHash = (await snap()).hash;
    await offline();
    await type("f-load-tip-mag", "120");
    out.steps.offline = await until(failedOnce);
    await type("f-template", "heated_bracket", "change");
    out.steps.switching = await until(s => failedOnce(s) && s.template === "heated_bracket");
    out.steps.formGone = await evaluate(`!document.getElementById("f-load-tip-mag") && !!document.getElementById("ed-switching")`);
    // no draft on screen: the form's text never reads "null" and nothing can be listed or reverted
    out.steps.leftHead = await evaluate(`({ form: document.getElementById("ed-form").textContent,
      revert: document.getElementById("ed-revert").disabled, show: document.getElementById("ed-show-changes").disabled })`);
    // the reader edits what is on screen: had the left draft's form stayed, this edit would go
    // to that draft (and cancel the new start's retry)
    if (!out.steps.formGone && await evaluate(`!!document.getElementById("f-load-tip-mag")`)) await type("f-load-tip-mag", "130");
    await sleep(3500);  // a retry of the left draft's commit, had it survived, would fire here
    await back();
    out.steps.newStart = await until(s => s.state === "ready" && s.rev === "1" && s.hash !== out.steps.startHash);
    if (!out.steps.newStart.timedOut) {
      await type("f-load-weight-mag", "400");
      out.steps.edited = await until(s => s.state === "ready" && s.rev === "2");
    }
  } else if (scenario === "refused-start") {
    refusing = true;
    await send("Fetch.enable", { patterns: [{ urlPattern: "*/api/editor/drafts" }] });
    await type("f-template", "heated_bracket", "change");
    out.steps.refused = await until(s => s.state === "error" && s.template === "heated_bracket");
    out.steps.refusedPage = await evaluate(`(() => ({ stale: document.getElementById("editor").dataset.stale || null,
      note: document.getElementById("ed-switching")?.textContent || null, again: !!document.getElementById("ed-start-again"),
      view: (document.querySelector("#ed-stage .v3d-msg") || {}).textContent || "" }))()`);
    await sleep(3500);  // a start the server answered with an error is asked for again seldom (30 s)
    out.steps.stillRefused = await snap();
    refusing = false;
    await send("Fetch.disable");
    await evaluate(`document.getElementById("ed-start-again").click()`);
    out.steps.started = await until(s => s.state === "ready" && s.rev === "1" && s.template === "heated_bracket" && s.hash !== out.steps.start.hash);
    out.steps.startedPage = await evaluate(`({ stale: document.getElementById("editor").dataset.stale || null,
      switching: !!document.getElementById("ed-switching") })`);
  } else if (scenario === "confirm") {
    // the window's content taller than its box at any layout, so the lock is always exercised
    await evaluate(`document.getElementById("cf-scroll").style.maxHeight = "180px"`);
    const runOnce = async (key, typedDigits) => {
      await evaluate(`document.getElementById("ed-run").click()`);
      const opened = await untilDialog(d => d.state === "ready");
      // a paste and a drop into the typing box are refused (their default prevented)
      const blocked = await evaluate(`(() => { const t = document.getElementById("cf-typed"), was = t.disabled;
        t.disabled = false;  // even were it open
        const p = new Event("paste", { cancelable: true, bubbles: true }), d = new Event("drop", { cancelable: true, bubbles: true });
        t.dispatchEvent(p); t.dispatchEvent(d); t.disabled = was;
        return { paste: p.defaultPrevented, drop: d.defaultPrevented, value: t.value, msg: document.getElementById("cf-msg").textContent }; })()`);
      await evaluate(`(() => { const b = document.getElementById("cf-scroll"); b.scrollTop = b.scrollHeight; b.dispatchEvent(new Event("scroll")); })()`);
      const unlocked = await untilDialog(d => d.unlocked === "true");
      await type("cf-typed", "00000000");
      const wrong = await dialog();
      await type("cf-typed", typedDigits(opened.digest));
      const typed = await dialog();
      if (key === "first") await shot("confirm.png");
      await evaluate(`document.getElementById("cf-go").click()`);
      const closed = await untilDialog(d => !d.open || d.state === "error");
      return { opened, blocked, unlocked, wrong, typed, closed, pk: await evaluate("window.__pk") };
    };
    out.steps.first = await runOnce("first", d => d.slice(7, 15).toUpperCase());
    out.steps.running = await untilRows(r => r.some(x => x.state === "running" && x.text.includes("J/J0")));
    await evaluate(`document.querySelector('#ed-job-list .job[data-state="running"] [data-act="show"]').click()`);
    out.steps.live = await untilView(v => v.view === "job" && v.step !== null && v.curve && v.curve.includes("J/J0"));
    await type("ed-thr", "0.3");  // UX-21: the live density threshold, as 실시간 has
    out.steps.thrMoved = await view();
    await evaluate(`document.getElementById("ed-jobs").scrollIntoView({ block: "end" })`);
    await sleep(300);
    await shot("jobs-running.png");
    const firstId = (out.steps.running.find ? out.steps.running : []).find(x => x.state === "running")?.id;
    // [중지] twice at once: one request (the second click lands while the first is in flight)
    await evaluate(`(() => { window.__cancels = 0; const f = window.fetch;
      window.fetch = (u, i) => { if (String(u).endsWith("/cancel")) window.__cancels++; return f(u, i); };
      const b = [...document.querySelectorAll('#ed-job-list .job[data-job="${firstId}"] .job-actions button')].find(b => b.textContent === "중지");
      b.click(); b.click(); return true; })()`);
    out.steps.stopped = await untilRows(r => r.some(x => x.id === firstId && x.state === "stopped"));
    out.steps.cancels = await evaluate("window.__cancels");
    out.steps.afterStop = await untilView(v => v.label !== "진행 중 — 결과 아님", 8000);
    // back on the draft: the run button follows the draft again (it is off while a job is shown)
    await evaluate(`document.getElementById("ed-back").click()`);
    out.steps.draftAgain = await untilView(v => v.view === "draft" && !v.run, 8000);
    out.steps.second = await runOnce("second", d => d.slice(7, 15));
    // the slider (moved to 0.3 on the first job) holds for the next live view too: the viewer
    // starts every live view at 0.5, the page applies the slider's value
    out.steps.running2 = await untilRows(r => r.some(x => x.id !== firstId && x.state === "running"));
    await evaluate(`document.querySelector('#ed-job-list .job[data-state="running"] [data-act="show"]').click()`);
    out.steps.live2 = await untilView(v => v.view === "job" && v.mode === "live" && v.step !== null && v.canvas.includes("실시간 밀도"));
    endJob();
    out.steps.done = await untilRows(r => r.some(x => x.id !== firstId && x.state === "done"));
    const secondId = (out.steps.done.find ? out.steps.done : []).find(x => x.state === "done")?.id;
    await evaluate(`[...document.querySelectorAll('#ed-job-list .job[data-job="${secondId}"] .job-actions button')].find(b => b.textContent === "3D").click()`);
    out.steps.result = await untilView(v => v.view === "job" && v.title.includes(String(Number(secondId)))
      && v.label !== "진행 중 — 결과 아님" && !v.msg.includes("불러오는 중"));
    await evaluate(`document.getElementById("ed-jobs").scrollIntoView({ block: "end" })`);
    await sleep(300);
    await shot("jobs-done.png");
    await evaluate(`document.getElementById("ed-back").click()`);
    out.steps.back = await untilView(v => v.view === "draft");
    // a start switch the dashboard refuses, then a detour through a job: back on the draft, the
    // left start's conditions are never redrawn and the view stays marked stale
    refusing = true;
    await send("Fetch.enable", { patterns: [{ urlPattern: "*/api/editor/drafts" }] });
    await type("f-template", "heated_bracket", "change");
    out.steps.switchRefused = await until(s => s.state === "error" && s.template === "heated_bracket");
    await evaluate(`[...document.querySelectorAll('#ed-job-list .job[data-job="${secondId}"] .job-actions button')].find(b => b.textContent === "3D").click()`);
    out.steps.detour = await untilView(v => v.view === "job" && !v.msg.includes("불러오는 중"));
    await evaluate(`document.getElementById("ed-back").click()`);
    out.steps.detourBack = await untilView(v => v.view === "draft");
    out.steps.detourBack.stale = await evaluate(`document.getElementById("editor").dataset.stale || null`);
    refusing = false;
    await send("Fetch.disable");
    out.steps.rejections = await evaluate("window.__rejections || 0");
  } else if (scenario === "e2e") {
    const st = out.steps, $ = id => `document.getElementById(${JSON.stringify(id)})`;
    st.startForce = await evaluate(`({ az: ${$("f-load-tip-az")}.value, el: ${$("f-load-tip-el")}.value })`);
    st.head = await poll(() => evaluate(`({ passkey: ${$("ed-passkey")}.textContent, banner: ${$("ed-banner")}.hidden ? null : ${$("ed-banner")}.textContent })`),
      h => !h.passkey.includes("확인 중"), 10000);
    // tilted into the x-z plane: its swing (cantilever's case "swing", plane yz) follows it there,
    // or the engine refuses a force outside its swing plane; both edits are one revision
    st.startForce.plane = await evaluate(`${$("f-load-tip-plane")}.value`);
    await type("f-load-tip-plane", "xz", "change");
    await type("f-load-tip-el", "-45");
    st.edited = await until(s => s.state === "ready" && s.rev === "2");
    st.edited.changes = await evaluate(`[...document.querySelectorAll("#ed-change-list li")].map(li => li.textContent)`);
    st.runOn = await poll(() => evaluate(`!${$("ed-run")}.disabled`), on => on, 15000);
    await evaluate(`${$("ed-run")}.click()`);
    const opened = st.opened = await untilDialog(d => d.state === "ready");
    st.opened.preview = await evaluate(`(document.querySelector("#ed-summary pre") || {}).textContent || null`);
    st.opened.digestShown = await evaluate(`(e => e.checkVisibility() && e.getBoundingClientRect().height > 0)(${$("cf-digest")})`);
    await evaluate(`(() => { const b = ${$("cf-scroll")}; b.scrollTop = b.scrollHeight; b.dispatchEvent(new Event("scroll")); })()`);
    st.unlocked = await untilDialog(d => d.unlocked === "true" && !d.typedDisabled, 10000);
    await type("cf-typed", opened.digest.slice(7, 15));
    st.typed = await dialog();
    await evaluate(`${$("cf-go")}.click()`);
    st.closed = await untilDialog(d => !d.open || d.state === "error", 20000);
    st.running = await untilRows(r => r.some(x => x.state === "running"), 30000);
    await evaluate(`document.querySelector('#ed-job-list .job[data-state="running"] [data-act="show"]').click()`);
    st.live = await untilView(v => v.view === "job" && v.mode === "live" && v.step !== null, 20000);
    endJob();
    st.done = await untilRows(r => r.some(x => x.state === "done"), 40000);
    // the shown job turns into its result by itself once it is done
    st.result = await untilView(v => v.mode === "result" && v.layers.includes("loads") && !v.msg.includes("불러오는 중"), 20000);
    st.runList = await evaluate(`(() => {
      const ids = el => [...el.querySelectorAll("tr[data-id]")].map(r => r.dataset.id);
      const group = document.querySelector('#runs [data-group="editor"]'), editor = group ? ids(group) : [];
      return { editor, research: ids(document.getElementById("runs")).filter(i => !editor.includes(i)),
        groupHead: group ? group.querySelector("h3").textContent : null,
        health: document.querySelector("#health h2").textContent,
        warnings: [...document.querySelectorAll("#health .plist li")].map(li => li.textContent) };
    })()`);
    st.credentials = (await must("WebAuthn.getCredentials", { authenticatorId: st.authenticator })).credentials
      .map(c => ({ id: c.credentialId, rpId: c.rpId, resident: c.isResidentCredential, signCount: c.signCount }));
    st.rejections = await evaluate("window.__rejections || 0");
    // the whole editor (form, 3D view, job list) in one window: as wide as every other shot,
    // as tall as the editor (a window, not a stitched capture: fixed bars stay where they are)
    await evaluate(`window.scrollTo(0, 0)`);
    const bottom = await evaluate(`Math.ceil(${$("editor")}.getBoundingClientRect().bottom + scrollY + 24)`);
    st.shot = { width: 1400, height: Math.min(Math.max(1000, bottom), 2400) };
    await must("Emulation.setDeviceMetricsOverride", { ...st.shot, deviceScaleFactor: 1, mobile: false });
    await sleep(800);  // the 3D view redraws at its new size
    await shot("editor.png");
  } else if (enrolling) {
    const st = out.steps, $ = id => `document.getElementById(${JSON.stringify(id)})`;
    const en = () => evaluate(`(() => {
      const m = document.getElementById("enroll"), t = id => { const e = document.getElementById(id); return e ? e.textContent : null; };
      if (!m) return { state: null };
      const err = id => { const e = document.getElementById(id); return e && !e.hidden ? e.textContent : null; };
      return { state: m.dataset.state, msg: t("en-msg"), msgKind: document.getElementById("en-msg").className,
        devices: [...document.querySelectorAll("#en-devices li")].map(li => li.textContent),
        banner: document.getElementById("en-banner").hidden ? null : t("en-banner"),
        confirmHidden: document.getElementById("en-step-confirm").hidden, confirmText: t("en-step-confirm"),
        confirmMsg: t("en-confirm-msg"), goDisabled: document.getElementById("en-go").disabled,
        codeErr: err("en-code-err"), nameErr: err("en-name-err"), code: document.getElementById("en-code").value,
        intro: t("en-intro"), origin: location.origin, secure: window.isSecureContext,
        posts: window.__posts || 0, rejections: window.__rejections || 0 };
    })()`).catch(() => ({ state: null }));  // the page between documents (navigate, reload)
    const settled = s => s.state && !["loading", "confirming", "registering"].includes(s.state);
    const untilEn = (pred, ms = 30000) => poll(en, s => s.state && pred(s), ms, 100);
    const creds = async id => (await must("WebAuthn.getCredentials", { authenticatorId: id })).credentials;
    const fill = async (code, name) => { await type("en-code", code); await type("en-name", name); };
    st.opened = await untilEn(settled);
    if (scenario === "enroll-first") {
      await fill("ABCD-EF", ENROLL.name);
      await evaluate(`${$("en-go")}.click()`);
      st.malformed = await en();
      st.malformed.requests = st.malformed.posts;
      await fill(ENROLL.code.toLowerCase().replace("-", " "), ENROLL.name);  // read as the server reads it
      await evaluate(`${$("en-go")}.click()`);
      st.enrolled = await untilEn(s => s.state === "done" || (settled(s) && s.msgKind.includes("err")));
      st.credentials = await creds(st.authenticator);
      await send("Page.reload");
      await sleep(300);
      st.again = await untilEn(settled);
      await shot("enroll-confirm.png");
      await evaluate(`${$("en-confirm")}.click()`);
      st.confirmed = await untilEn(s => s.state === "confirmed" || (settled(s) && s.confirmMsg.includes("못했")));
      await fill(ENROLL.code, "같은 코드");
      await evaluate(`${$("en-go")}.click()`);
      st.reused = await untilEn(s => settled(s) && (s.codeErr || s.msgKind.includes("err")));
      st.rejections = (await en()).rejections;
    } else if (scenario === "enroll-second") {
      // a registration without the confirmation, straight to the server from this page's origin
      st.direct = await evaluate(`(async () => {
        const r = await fetch("/api/editor/passkey/enroll/begin", { method: "POST", credentials: "same-origin",
          headers: { "content-type": "application/json" }, body: JSON.stringify({ code: ${JSON.stringify(ENROLL.code)}, name: "x" }) });
        return { status: r.status, error: (await r.json()).error };
      })()`);
      await fill(ENROLL.code, ENROLL.name);
      await evaluate(`${$("en-go")}.click()`);  // off: nothing is sent
      st.opened.postsAfterClick = (await en()).posts;
      await evaluate(`${$("en-confirm")}.click()`);
      st.confirmed = await untilEn(s => s.state === "confirmed" || (settled(s) && s.confirmMsg.includes("못했")));
      // the new device: its own authenticator, without the carried passkey
      await must("WebAuthn.removeVirtualAuthenticator", { authenticatorId: st.authenticator });
      const fresh = (await must("WebAuthn.addVirtualAuthenticator", { options: VIRTUAL_AUTHENTICATOR })).authenticatorId;
      await evaluate(`${$("en-go")}.click()`);
      st.enrolled = await untilEn(s => s.state === "done" || (settled(s) && s.msgKind.includes("err")));
      st.newCredentials = (await creds(fresh)).map(c => ({ credentialId: c.credentialId, rpId: c.rpId }));
      st.rejections = (await en()).rejections;
      await shot("enroll.png");
    } else st.rejections = st.opened.rejections;
  } else if (scenario === "ux") {
    // UX-09: the tab opened again (a bare #editor, a fresh page load) reopens the draft shown
    // last, never a new one
    out.steps.firstHash = (await snap()).hash;
    const again = new URL(url);
    again.search = "?again=1";
    again.hash = "#editor";
    await send("Page.navigate", { url: again.href });
    out.steps.reopened = await until(s => s.state === "ready" && s.hash.startsWith("#editor="));
    // UX-08: the cost line and the run button are in sight with the form at its top (desktop),
    // and on a phone they come after the preview
    const inSight = id => evaluate(`(() => { const b = document.getElementById(${JSON.stringify(id)}), r = b.getBoundingClientRect();
      const x = r.x + r.width / 2, y = r.y + r.height / 2;
      return { top: r.top, bottom: r.bottom, vh: innerHeight, hit: y > 0 && y < innerHeight && document.elementFromPoint(x, y) === b }; })()`);
    await evaluate(`scrollTo(0, 0)`);
    await sleep(200);
    out.steps.desk = { run: await inSight("ed-run"), cost: await inSight("ed-cost") };
    // UX-23: on the editor tab the research header is one line and the work area starts high
    const head = () => evaluate(`({ header: document.querySelector("header").offsetHeight, tab: document.getElementById("tab-research").offsetHeight,
      banner: document.getElementById("ed-banner").hidden ? 0 : document.getElementById("ed-banner").offsetHeight,
      form: Math.round(document.getElementById("ed-form").getBoundingClientRect().top + scrollY) })`);
    out.steps.deskHead = await head();
    await evaluate(`scrollTo(0, document.getElementById("ed-form").getBoundingClientRect().top + scrollY + 400)`);
    await sleep(200);
    out.steps.deskScrolled = { run: await inSight("ed-run") };
    // the view, with the engine's summary open in a 900 px window: wheeling over it reaches its
    // last line (the disclaimer), which is never clipped out of reach
    await send("Emulation.setDeviceMetricsOverride", { width: 1400, height: 900, deviceScaleFactor: 1, mobile: false });
    await evaluate(`(() => { const d = document.querySelector("#ed-summary details"); if (d) d.open = true;
      scrollTo(0, document.querySelector(".ed-body").getBoundingClientRect().top + scrollY - 8); return !!d; })()`);
    await sleep(300);
    // over the view's head (the 3D stage takes the wheel for its own zoom)
    const viewBox = await evaluate(`(() => { const r = document.querySelector(".ed-view-head").getBoundingClientRect(); return { x: r.x + 40, y: r.y + r.height / 2 }; })()`);
    await drawn();
    for (let i = 0; i < 12; i++) {
      await send("Input.dispatchMouseEvent", { type: "mouseWheel", x: viewBox.x, y: viewBox.y, deltaX: 0, deltaY: 300 });
      await sleep(60);
    }
    await sleep(300);
    out.steps.viewEnd = await poll(() => evaluate(`(() => { const f = document.getElementById("ed-view-foot"), r = f.getBoundingClientRect();
      const x = r.x + 20, y = r.y + r.height / 2, hit = document.elementFromPoint(x, y);
      return { text: f.textContent, hit: y > 0 && y < innerHeight && !!hit && (hit === f || f.contains(hit)),
        overflow: getComputedStyle(document.querySelector(".ed-view")).overflowY, open: !!document.querySelector("#ed-summary details[open]"),
        debug: (v => ({ foot: [Math.round(r.top), Math.round(r.bottom)], view: [Math.round(v.getBoundingClientRect().top), Math.round(v.getBoundingClientRect().bottom)],
          st: v.scrollTop, sh: v.scrollHeight, ch: v.clientHeight, vh: innerHeight, sy: scrollY, hitTag: hit && (hit.id || hit.className) }))(document.querySelector(".ed-view")) }; })()`), v => v.hit, 10000);
    await send("Emulation.clearDeviceMetricsOverride");
    await sleep(300);
    // every control of the form by its key and its name, all folds open; then the desk's page order
    out.steps.formStops = await evaluate(`(() => { const f = document.getElementById("ed-form"), folds = [...f.querySelectorAll("details")].map(d => [d, d.open]);
      folds.forEach(([d]) => { d.open = true; });
      const all = [...f.querySelectorAll("a[href], button, input, select, summary")], key = e => e.dataset.f || e.id || "";
      const name = e => (e.getAttribute("aria-label") || (e.labels && e.labels[0] ? e.labels[0] : e).textContent).trim();
      const got = { keys: all.map(key), names: all.filter(e => e.getClientRects().length).map(name) };
      folds.forEach(([d, o]) => { d.open = o; });
      return got; })()`);
    out.steps.deskOrder = await evaluate(`["ed-form", "ed-run", "ed-stage"].map(id => document.getElementById(id))
      .every((e, i, a) => !i || !!(a[i - 1].compareDocumentPosition(e) & Node.DOCUMENT_POSITION_FOLLOWING))`);
    await send("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 1, mobile: true });
    await sleep(400);
    out.steps.phoneHead = await head();
    out.steps.phoneOrder = await evaluate(`(() => { const y = id => document.getElementById(id).getBoundingClientRect().top + scrollY;
      const before = (a, b) => !!(document.getElementById(a).compareDocumentPosition(document.getElementById(b)) & Node.DOCUMENT_POSITION_FOLLOWING);
      return { form: y("ed-form"), stage: y("ed-stage"), run: y("ed-run"), domOrder: before("ed-stage", "ed-form") && before("ed-form", "ed-run") }; })()`);
    // a page scroll that begins on a dial, a slider or the preview changes no value and moves the page
    await must("Emulation.setTouchEmulationEnabled", { enabled: true, maxTouchPoints: 5 });
    const folds = await evaluate(`[...document.querySelectorAll("#ed-form details")].map(d => d.open)`);
    const values = () => evaluate(`JSON.stringify([...document.querySelectorAll("#ed-form input, #ed-form select")].map(e => [e.id, e.type === "checkbox" ? e.checked : e.value]))`);
    await evaluate(`document.querySelectorAll("#ed-form details").forEach(d => { d.open = true; })`);
    out.steps.swipes = [];
    for (let i = 0; ; i++) {
      const at = await evaluate(`(() => { const e = [document.getElementById("ed-stage"), ...document.querySelectorAll("#ed-form .dial, #ed-form input[type=range]")][${i}];
        if (!e) return null; e.scrollIntoView({ block: "center" }); if (e.id !== "ed-stage") scrollBy(0, -60);
        const b = e.getBoundingClientRect(); return { what: e.id || e.getAttribute("aria-label") || "dial", x: b.x + b.width / 2, y: b.y + b.height / 2, top: scrollY }; })()`);
      if (!at) break;
      const was = await values();
      await drawn();
      await send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [{ x: at.x, y: at.y }] });
      for (let k = 1; k <= 10; k++) { await sleep(16); await send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: [{ x: at.x + k / 2, y: at.y - 18 * k }] }); }
      await send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
      await sleep(250);
      // the page follows the finger with its next frame, however late that is
      await poll(() => evaluate("scrollY"), y => Math.abs(y - at.top) > 60, 10000);
      out.steps.swipes.push({ what: at.what, moved: (await evaluate("scrollY")) - at.top, same: was === await values() });
    }
    await evaluate(`(o => document.querySelectorAll("#ed-form details").forEach((d, i) => { d.open = o[i]; }))(${JSON.stringify(folds)}); scrollTo(0, 0)`);
    await must("Emulation.setTouchEmulationEnabled", { enabled: false });
    await send("Emulation.clearDeviceMetricsOverride");
    await sleep(300);
    // UX-19 and UX-20: an agent's start says so; the number fields carry the server's bounds
    out.steps.fields = await evaluate(`(() => {
      const opt = [...document.querySelectorAll("#f-template option")].map(o => [o.value, o.textContent]);
      const at = id => { const e = document.getElementById(id); return e ? { min: e.min, max: e.max, unit: e.parentElement.querySelector(".unit")?.textContent || "" } : null; };
      return { options: Object.fromEntries(opt), vf: at("f-vf"), iter: at("f-iter"), sigma: at("f-sigma") }; })()`);
    await type("f-vf", "0.9");
    out.steps.vfOut = await until(s => s.errors.length > 0, 3000);
    await type("f-vf", "0.3");
    out.steps.vfBack = await until(s => s.state === "ready" && s.errors.length === 0);
    // UX-18 (3D): the canvas takes the focus, says in words what it draws, and the keyboard
    // turns the view (the force labels move with it)
    const canvasInfo = () => evaluate(`(() => { const c = document.querySelector("#ed-stage canvas");
      return { tabIndex: c.tabIndex, role: c.getAttribute("role"), label: c.getAttribute("aria-label"),
        focused: document.activeElement === c,
        labels: [...document.querySelectorAll("#ed-stage .v3d-label")].map(e => e.style.transform) }; })()`);
    await evaluate(`document.querySelector("#ed-stage canvas").focus()`);
    out.steps.canvas = await canvasInfo();
    for (const key of ["ArrowLeft", "ArrowLeft", "ArrowUp"])
      await send("Input.dispatchKeyEvent", { type: "keyDown", key, code: key, windowsVirtualKeyCode: { ArrowLeft: 37, ArrowUp: 38 }[key] });
    // the view draws only when it changed, late on a slow runner: wait for the labels to move
    const before = JSON.stringify(out.steps.canvas.labels);
    out.steps.turned = await poll(canvasInfo, v => JSON.stringify(v.labels) !== before, 10000);
    // UX-14: a start with many arrows (drone_frame) shows no two force labels on top of each
    // other, and on a phone the legend folds into its button
    await type("f-template", "drone_frame", "change");
    out.steps.drone = await until(s => s.state === "ready" && s.template === "drone_frame", 90000);
    const labelBoxes = () => evaluate(`(() => {
      const r = [...document.querySelectorAll("#ed-stage .v3d-label")].filter(e => e.style.display !== "none").map(e => e.getBoundingClientRect());
      let overlaps = 0;
      for (let i = 0; i < r.length; i++) for (let j = i + 1; j < r.length; j++)
        if (r[i].left < r[j].right && r[j].left < r[i].right && r[i].top < r[j].bottom && r[j].top < r[i].bottom) overlaps++;
      const note = document.querySelector("#ed-stage .v3d-label-note");
      return { shown: r.length, overlaps, total: document.querySelectorAll("#ed-stage .v3d-label").length, data: document.getElementById("ed-stage").dataset.labels,
        note: note && !note.hidden ? note.textContent : null }; })()`);
    // "ready" comes before the frame that places the labels, late on a slow runner: until then they all
    // lie at one spot and data-labels still counts the scene before. The frame counts these; overlaps
    // are not waited for, so labels it leaves on top of each other still fail.
    out.steps.droneLabels = await poll(labelBoxes, v => v.total > 0 && (v.data || "").split("/")[1] === String(v.total), 10000);
    await send("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 1, mobile: true });
    const legend = () => evaluate(`(() => { const l = document.querySelector("#ed-stage .v3d-legend"), b = l.querySelector(".v3d-legend-body"),
      t = l.querySelector(".v3d-legend-tog"), stage = document.getElementById("ed-stage").getBoundingClientRect();
      return { body: b.getClientRects().length > 0, tog: t.getClientRects().length > 0, expanded: t.getAttribute("aria-expanded"),
        share: l.getBoundingClientRect().height / stage.height }; })()`);
    // the stylesheet folds it at once, the viewer says so and draws again when it has heard of its new size
    // (in one go, so once it says so the labels are placed for that size too)
    out.steps.phoneLegend = await poll(legend, v => !v.body && v.expanded === "false");
    await evaluate("new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => r())))");
    out.steps.phoneLabels = await labelBoxes();
    await evaluate(`document.querySelector("#ed-stage .v3d-legend-tog").click()`);
    out.steps.phoneLegendOpen = await legend();
    await send("Emulation.clearDeviceMetricsOverride");
    await sleep(300);
    // UX-18: arrow keys move the focus along the views, Enter opens one; in the media library's project
    // tabs, which name their panel, they choose
    const key = async k => { await drawn(); await send("Input.dispatchKeyEvent", { type: "keyDown", key: k, code: k, windowsVirtualKeyCode: { ArrowLeft: 37, ArrowRight: 39, Enter: 13 }[k], text: k === "Enter" ? "\r" : undefined }); await sleep(300); };
    const tabState = () => evaluate(`(() => ({ focus: document.activeElement && document.activeElement.id,
      research: document.getElementById("tab-research").getAttribute("aria-current"), editorHidden: document.getElementById("editor").hidden,
      tabIndex: [document.getElementById("tab-research").tabIndex, document.getElementById("tab-editor").tabIndex] }))()`);
    await evaluate(`document.getElementById("tab-editor").focus()`);
    await key("ArrowLeft");
    out.steps.navMoved = await tabState();
    await key("Enter");
    out.steps.tabLeft = await tabState();
    // UX-22: an agent scene's confirm command has a [복사] button (the clipboard stubbed here)
    out.steps.copy = await poll(() => evaluate(`(async () => {
      const b = document.querySelector("#decide .copy");
      if (!b) return { button: false };
      window.__copied = null;
      Object.defineProperty(navigator, "clipboard", { value: { writeText: async t => { window.__copied = t; } }, configurable: true });
      b.click();
      await new Promise(r => setTimeout(r, 100));
      return { button: true, copied: window.__copied, code: b.parentElement.querySelector("code").textContent, text: b.textContent };
    })()`), c => c.button, 20000);
    const mediaTabs = () => evaluate(`(() => { const t = [...document.querySelectorAll("#media .ptab")];
      const panel = document.getElementById("media-panel");
      return { n: t.length, controls: t.map(x => x.getAttribute("aria-controls")), panelRole: panel && panel.getAttribute("role"),
        labelledBy: panel && panel.getAttribute("aria-labelledby"), selected: (t.find(x => x.getAttribute("aria-selected") === "true") || {}).id || null,
        focus: document.activeElement && document.activeElement.id }; })()`);
    out.steps.media = await poll(mediaTabs, m => m.n > 0, 20000);
    if (out.steps.media.n > 1) {
      // the library is a view of its own: a tab in a hidden view cannot take the focus
      await evaluate(`document.getElementById("tab-gallery").click()`);
      await evaluate(`document.querySelector('#media .ptab[aria-selected="true"]').focus()`);
      out.steps.mediaFocused = await mediaTabs();
      await key("ArrowRight");
      out.steps.mediaMoved = await mediaTabs();
    }
    await evaluate(`document.getElementById("tab-research").focus()`);
    await key("ArrowRight");
    await key("Enter");
    out.steps.tabRight = await tabState();
  } else if (scenario === "layers") {
    const v3d = () => evaluate(`(() => { const d = document.getElementById("v3d"), b = document.getElementById("v3d-void"), st = document.getElementById("v3d-stage");
      if (!d || !b || !st) return { state: null };  // the page is still loading
      return { state: d.dataset.state || null, scene: d.dataset.scene || null, layers: d.dataset.layers || "",
        stage: st.dataset.layers || "", hash: location.hash,
        legend: [...document.querySelectorAll("#v3d .v3d-legend .row")].map(r => r.textContent),
        pressed: b.getAttribute("aria-pressed"), disabled: b.disabled }; })()`);
    out.steps.opened = await poll(v3d, v => v.state === "ready" && v.scene === "drawn");
    await evaluate(`document.getElementById("v3d-void").click()`);
    out.steps.on = await poll(v3d, v => v.layers.split(",").includes("void"), 10000);
    await evaluate(`document.getElementById("v3d-void").click()`);
    out.steps.off = await poll(v3d, v => !v.layers.split(",").includes("void"), 10000);
  } else if (scenario === "dom") {
    // By the page's own words and the real clock. Chromium's --virtual-time-budget does not count a body still being
    // read: on a busy machine its 6 s passed in a moment, and the page was dumped while it loaded.
    const there = await poll(() => evaluate(`(() => {
      if (document.readyState !== "complete" || !ENDPOINTS.every(k => D[k] || FAILED[k]) || drawTimer) return false;
      const { state, step } = document.getElementById("v3d").dataset;
      return ["ready", "refused", "error"].includes(state) || (state === "live" && step !== undefined);
    })()`).catch(() => false), v => v === true, 60000);
    out.steps.settled = there === true;
    await evaluate("new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => r(0))))");
    out.steps.dom = await evaluate("document.documentElement.outerHTML");
  } else if (scenario === "hang") {
    out.steps.hanging = true;
    await evaluate("new Promise(() => {})");  // never answers: only the deadline or a kill ends this
  } else throw new Error("unknown scenario " + scenario);
  ws.close();
} catch (e) {
  out.error = String((e && e.stack) || e);
} finally {
  if (!ending) {
    ending = true;
    proc.kill();
    await gone(2000);
    removeProfile();
  }
}
report();
