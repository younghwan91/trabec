// Drives one dashboard page for tests/dashboard/test_budgets.py and says what it counted in the page. What went
// over the line is counted by the test's server; a request to /__phase/<name> tells it what comes next.
// usage: node budgets_cdp.mjs <chromium> <wire|layers> <base url>; prints {error, ...counts}. Runs through
// tests/dashboard/cdp_run.py (CDP_PROFILE, CDP_STARTUP_MS, CDP_DEADLINE_MS as in views_cdp.mjs).
//
// Nothing here is measured in time. The pages of "wire" live by a clock of their own (CLOCK): it stands still until
// this script moves it, and it is moved only while no request is under way. So a slow machine takes longer to count
// and counts the same: no poll slips in between, no limit passes.
import { spawn } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";

const [chrome, what, base] = process.argv.slice(2);
const profile = process.env.CDP_PROFILE, out = { error: null };
const sleep = ms => new Promise(r => setTimeout(r, ms));
const args = ["--no-sandbox", `--user-data-dir=${profile}`, "--use-angle=swiftshader", "--enable-unsafe-swiftshader",
  "--hide-scrollbars", "--mute-audio", "--js-flags=--expose-gc", "--remote-debugging-port=0", "about:blank"];
if (!chrome.includes("headless-shell")) args.unshift("--headless=new");
const proc = spawn(chrome, args, { stdio: "ignore" });  // same process group
let ended = false;
function end(code, why = null) {
  if (ended) return;
  ended = true;
  if (why) out.error = why;
  proc.kill("SIGKILL");
  process.stdout.write(JSON.stringify(out) + "\n", () => process.exit(code));
}
const startup = setTimeout(() => end(4, "Chromium did not start"), Number(process.env.CDP_STARTUP_MS) || 60000);
proc.once("error", e => end(4, `Chromium did not start: ${e}`));
proc.once("exit", code => end(4, `Chromium exited (code ${code})`));

// ---- in the page -----------------------------------------------------------------------------------
// Date, performance.now and the timers by a clock that only __pass moves. __pass(ms) runs what is due, in order,
// and stops early once something was asked for; it answers with the ms that are left.
function CLOCK() {
  const Real = Date, wait = window.setTimeout.bind(window), start = Real.now(), due = new Map();
  let now = start, id = 0, asked = false;
  window.Date = class extends Real {
    constructor(...a) { if (a.length) super(...a); else super(now); }
    static now() { return now; }
  };
  performance.now = () => now - start;
  const add = (f, ms, a, every) => { due.set(++id, { at: now + Math.max(0, Number(ms) || 0), run: () => f(...a), every }); return id; };
  window.setTimeout = (f, ms, ...a) => add(f, ms, a, 0);
  window.setInterval = (f, ms, ...a) => add(f, ms, a, Math.max(1, Number(ms) || 0));
  window.clearTimeout = window.clearInterval = i => { due.delete(i); };
  const fetch = window.fetch.bind(window);
  window.fetch = (...a) => { asked = true; return fetch(...a); };
  window.__pass = async ms => {
    const until = now + ms;
    asked = false;
    for (;;) {
      let key = null;
      for (const [k, t] of due) if (t.at <= until && (key === null || t.at < due.get(key).at)) key = k;
      if (key === null) { now = until; return 0; }
      const t = due.get(key);
      now = Math.max(now, t.at);
      if (t.every) t.at = now + t.every; else due.delete(key);
      t.run();
      await new Promise(r => wait(r, 0));
      if (asked) return until - now;
    }
  };
  window.__used = () => now - start;
  let hidden = false;
  Object.defineProperty(document, "hidden", { get: () => hidden });
  Object.defineProperty(document, "visibilityState", { get: () => hidden ? "hidden" : "visible" });
  window.__hide = on => { hidden = on; document.dispatchEvent(new Event("visibilitychange")); };
}
// For "layers": the page's polls never come, and every graphics context is counted. The page is told all the while
// that it has just heard of the server: after 90 s without a poll it would say that the server is lost, and a slow
// machine takes longer than that (that band is 13 nodes and a button, counted as left by 3D in CI, 2026-12-25).
function COUNTERS() {
  const every = window.setInterval.bind(window), get = HTMLCanvasElement.prototype.getContext, had = new WeakSet();
  window.setInterval = (f, ms, ...a) => ms >= 3000 ? 0 : every(f, ms, ...a);
  every(() => { if (typeof lastOk !== "undefined") lastOk = Date.now(); }, 250);
  window.__gl = 0;
  HTMLCanvasElement.prototype.getContext = function (kind, ...a) {
    const c = get.call(this, kind, ...a);
    if (/webgl/.test(kind) && c && !had.has(c)) { had.add(c); window.__gl++; }
    return c;
  };
}
// Everything asked for is here and drawn. Bare names on purpose: one that is renamed ends the test with an error.
const DONE = `document.readyState === "complete" && loadRound > 0 && ENDPOINTS.every(k => LOADED[k] === loadRound) && !drawTimer
  && document.fonts.status === "loaded" && [...document.images].every(i => i.complete || i.loading === "lazy")
  && ![...document.querySelectorAll("[data-wait],.skel")].some(e => e.checkVisibility())
  && ![...PART_CUTS.values()].some(c => c instanceof Promise)`;

const WHY = `JSON.stringify({ at: location.hash, round: loadRound, answered: LOADED, drawing: !!drawTimer, fonts: document.fonts.status,
  waits: [...document.querySelectorAll("[data-wait],.skel")].filter(e => e.checkVisibility()).map(e => e.outerHTML.slice(0, 160)),
  pictures: [...document.images].filter(i => !i.complete && i.loading !== "lazy").map(i => i.src) })`;

// ---- the browser -----------------------------------------------------------------------------------
async function connect() {
  let port = null;
  while (!port) {
    await sleep(30);
    const f = join(profile, "DevToolsActivePort");
    if (existsSync(f)) port = readFileSync(f, "utf8").split("\n")[0] || null;
  }
  const ws = new WebSocket((await (await fetch(`http://127.0.0.1:${port}/json/version`)).json()).webSocketDebuggerUrl);
  await new Promise((ok, bad) => { ws.onopen = ok; ws.onerror = bad; });
  const pending = new Map(), listeners = new Map();
  let id = 0;
  ws.onmessage = e => {
    const m = JSON.parse(e.data);
    if (m.id) { const p = pending.get(m.id); pending.delete(m.id); if (m.error) p.bad(new Error(`${p.method}: ${m.error.message}`)); else p.ok(m.result); }
    else if (listeners.has(m.sessionId)) listeners.get(m.sessionId)(m.method, m.params);
  };
  const send = (method, params = {}, sessionId = undefined) => new Promise((ok, bad) => {
    pending.set(++id, { ok, bad, method });
    ws.send(JSON.stringify({ id, method, params, sessionId }));
  });
  return { send, listeners };
}

async function open(browser, browserContextId, { width, height, source }) {
  const { targetId } = await browser.send("Target.createTarget", { url: "about:blank", browserContextId });
  const { sessionId } = await browser.send("Target.attachToTarget", { targetId, flatten: true });
  const send = (m, p) => browser.send(m, p, sessionId), flying = new Set(), broken = [];
  browser.listeners.set(sessionId, (method, p) => {
    if (method === "Network.requestWillBeSent" && /^http/.test(p.request.url)) flying.add(p.requestId);
    if (method === "Network.loadingFinished" || method === "Network.loadingFailed") flying.delete(p.requestId);
    // the script of a worker (cut.js) ends in the worker's own session: its request has the worker's id
    if (method === "Target.attachedToTarget") flying.delete(p.targetInfo.targetId);
    if (method === "Runtime.exceptionThrown") broken.push((p.exceptionDetails.exception || {}).description || p.exceptionDetails.text);
  });
  const ev = async expression => {
    const r = await send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
    if (r.exceptionDetails) throw new Error(`${(r.exceptionDetails.exception || {}).description || r.exceptionDetails.text}, in: ${expression.slice(0, 200)}`);
    return r.result.value;
  };
  for (const m of ["Page.enable", "Runtime.enable", "Network.enable", "Performance.enable", "HeapProfiler.enable"]) await send(m);
  await send("Target.setAutoAttach", { autoAttach: true, waitForDebuggerOnStart: false, flatten: true });
  await send("Emulation.setFocusEmulationEnabled", { enabled: true });
  await send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: false });
  await send("Emulation.setEmulatedMedia", { features: [{ name: "prefers-color-scheme", value: "light" }, { name: "prefers-reduced-motion", value: "reduce" }] });
  await send("Page.addScriptToEvaluateOnNewDocument", { source: `(${source})()` });
  const frames = () => ev("new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => r(0))))");
  // no request under way, also not one that the last answer led to
  const idle = async () => { for (let still = 0; still < 2; still = flying.size ? 0 : still + 1) { while (flying.size) await sleep(5); await frames(); } };
  const pass = async ms => { for (let left = ms; left > 0;) { left = await ev(`__pass(${left})`); await idle(); } };
  // until `done` holds, moving the clock 50 ms at a time; then 300 ms more for what comes a moment after
  const settle = async (done = DONE, limit = 4000) => {
    for (let used = 0; ; used += 50) {
      await idle();
      if (await ev(`!!(${done})`)) break;
      if (used >= limit) throw new Error(`not so after ${limit} ms of the page's clock: ${done}; ${await ev(WHY)}; ${broken.join("; ") || "no exception"}`);
      await pass(50);
    }
    await pass(300);
  };
  return { send, ev, frames, idle, pass, settle, broken, go: hash => send("Page.navigate", { url: `${base}/${hash}` }), close: () => browser.send("Target.closeTarget", { targetId }) };
}
const phase = async name => { const r = await fetch(`${base}/__phase/${name}`); if (!r.ok) throw new Error(`phase ${name}: HTTP ${r.status}`); };

// ---- what goes over the line ------------------------------------------------------------------------
async function wire(browser) {
  const ctx = (await browser.send("Target.createBrowserContext")).browserContextId, page = () => open(browser, ctx, { width: 1440, height: 900, source: CLOCK });
  const ready = async p => { while (!await p.ev("document.readyState === 'complete' && typeof loadRound !== 'undefined'").catch(() => false)) await sleep(20); await p.settle(); };
  let p;
  for (const name of ["first", "second"]) {
    if (p) await p.close();
    p = await page();
    await phase(name);
    await p.go("");
    await ready(p);
  }
  await phase("same");  // one round of the page's own timers: 30 s
  await p.pass(30000);
  await p.settle();
  const steps = "D.runs.runs.reduce((n, r) => n + r.curve.length, 0)", had = await p.ev(steps);
  await phase("changed");  // the server's side rewrites one run
  await p.pass(30000);
  await p.settle();
  out.changed = await p.ev(steps) === had + 1;  // the page has it
  await phase("nodes");
  await p.ev(`window.__n = 0; new MutationObserver(l => { for (const m of l) __n += m.addedNodes.length + m.removedNodes.length + (m.type === "childList" ? 0 : 1); })
    .observe(document.body, { childList: true, subtree: true, attributes: true, characterData: true }); 0`);
  out.nodes = {};
  for (const v of ["overview", "inbox", "runs", "gallery", "spend", "research"]) {
    await p.ev(`goTo("${v}"); 0`);
    await p.settle();
    for (let i = 0; i < 2; i++) { await p.ev("__n = 0; load(); loadLive(); 0"); await p.settle(); }
    out.nodes[v] = await p.ev("__n");
  }
  await phase("hidden");
  await p.ev("__hide(true); 0");
  await p.pass(600000);
  await phase("back");
  await p.ev("__hide(false); 0");
  await p.settle();
  await p.ev("goTo('runs'); 0");
  await p.settle();
  await phase("shape");  // the first 3D view
  await p.ev("open3d(D.runs.runs.find(r => r.design && r.scene)); 0");
  await p.settle(`$("v3d").dataset.state === "ready"`, 15000);
  out.broken = p.broken;
}

// ---- what layers leave behind ------------------------------------------------------------------------
const CLOSE = `document.querySelector("dialog[open] [aria-label=닫기]").click()`;
const LAYERS = {
  run: ["runs", "openRun(D.runs.runs[i % D.runs.runs.length])"],
  comparison: ["runs", "openCompare()", "for (const r of D.runs.runs.slice(0, 2)) runsPick(r.id)"],
  picture: ["gallery", `{ const all = document.querySelectorAll("#media .g-pic"); all[i % all.length].click(); }`],
  "3d": ["runs", "{ const all = D.runs.runs.filter(r => r.design && r.scene); await open3d(all[i % all.length]); }"],
  palette: ["overview", `$("palette-open").click()`],
  shortcuts: ["overview", `$("keys-open").click()`],
  more: ["overview", "openMore()"],
};
async function layers(browser) {
  const p = await open(browser, undefined, { width: 800, height: 600, source: COUNTERS });
  const size = (width, height) => p.send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: false });
  const until = async (want, n = 3000) => { while (!await p.ev(`!!(${want})`).catch(e => { if (!n) throw e; })) { if (!n--) throw new Error(`never so: ${want}`); await sleep(20); } };
  await p.go("");
  await until(DONE);
  // collected until three looks in a row see the same: what is thrown away goes in several steps
  const count = async () => {
    let was = null, same = 0;
    for (let i = 0; i < 60 && same < 3; i++) {
      await p.frames();
      await p.send("HeapProfiler.collectGarbage");
      const m = Object.fromEntries((await p.send("Performance.getMetrics")).metrics.map(x => [x.name, x.value]));
      same = was && was.nodes === m.Nodes && was.listeners === m.JSEventListeners ? same + 1 : 0;
      was = { nodes: m.Nodes, listeners: m.JSEventListeners };
    }
    return was;
  };
  out.left = {};
  for (const [name, [view, act, before = ""]] of Object.entries(LAYERS)) {
    if (name === "3d") await size(480, 360);  // a CPU draws the shapes
    await p.ev(`goTo("${view}"); ${before}; 0`);
    await p.idle();
    // a layer keeps what it showed last: with 1, 2 or 4 things to show, both counts end on the same one
    let i = 0;
    const times = async n => {
      for (const to = i + n; i < to; i++) {
        await p.ev(`(async () => { const i = ${i}; ${act}; })()`);
        await until("document.querySelector('dialog[open]')");
        await p.frames();
        await p.ev(`${CLOSE}; 0`);
        await until("!document.querySelector('dialog[open]') && !HIST.moving");
      }
    };
    // What is made once and kept, by the page (each of the lab's 4 runs) and by the browser (some closed layers): as
    // much after 20 as after 40. A CPU draws 3D: 4 are enough there.
    await times(name === "3d" ? 4 : 20);
    const a = await count();
    await times(20);
    const b = await count();
    if (name === "3d") await size(800, 600);
    out.left[name] = { nodes: b.nodes - a.nodes, listeners: b.listeners - a.listeners };
  }
  out.contexts = await p.ev("__gl");
  out.broken = p.broken;
}

try {
  const browser = await connect();
  clearTimeout(startup);
  setTimeout(() => end(3, "the driver's deadline passed"), Number(process.env.CDP_DEADLINE_MS) || 180000).unref();
  await { wire, layers }[what](browser);
  end(0);
} catch (e) {
  end(1, String((e && e.stack) || e));
}
