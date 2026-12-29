// A run: how it stands, the shape as it grows, and what can be done. Numbers and a file only for a run that
// is done and is a result (result.js); every other shape is said not to be one.
//
// The run is asked for every RUN_MS while it waits or works, its latest frame every FRAME_MS while somebody
// looks at the page. Each of the two asks again only once it has its answer. Answers about the run are
// numbered (`asked`, `shown`), since one to a button may overtake one that was already on its way.
// What is written under the picture goes by what is drawn (`drawn`), not by the state: a new state does not
// change an old picture. Only the file of a result is ever called the result.
//   #run[data-state]   the run's state; data-lost while the studio does not answer

import { ask } from "./api.js";
import { keepSize } from "./conditions.js";
import { fill, h } from "./dom.js";
import { TONE } from "./pick.js";
import { curve, duration, Pace, rounded } from "./progress.js";
import { result } from "./result.js";
import { vibration } from "./vibration.js";
import * as bench from "./bench.js";
import * as stage from "./stage.js";
import { nameOf, number, say, t, when } from "./words.js";

const RUN_MS = 1000, FRAME_MS = 500, CURVE_MS = 2000, LOST_MS = 3000;
const STOP_MS = 60000;  // the server answers once the engine is gone (up to 30 s)

export async function run(root, { id }, app) {
  const { signal } = app, url = `/api/runs/${encodeURIComponent(id)}`;
  fill(root, h("p", { class: "muted" }, () => t("page.loading")));
  const first = await ask(url, undefined, { signal });
  if (signal.aborted) return null;
  if (first.status === 404) return app.nothing(root, "noRun");
  if (!first.ok) return app.failed(root, first);
  let R = first.body, asked = 0, shown = 0, lost = false;
  const name = () => nameOf(R.title);
  const working = () => R.state === "running", waiting = () => R.state === "queued", isResult = () => R.state === "done" && R.result.is_result;

  // ---- the page ----
  const mark = h("span", { class: "mark" }), said = h("h2", { tabindex: "-1" }), silent = h("p", { hidden: true }, () => t("run.lost"));
  const status = h("div", { class: "group", role: "status" }, h("div", { class: "head" }, said, mark), silent);
  const panel = h("div", { class: "groups" }), wrong = h("p", { class: "ferr", role: "alert", hidden: true });
  const strip = h("p", { class: "strip", hidden: true }), noView = h("p", { class: "noview", hidden: true }, () => t("run.noView"));
  const place = h("div", { class: "place" }, stage.box, strip), picture = h("section", { class: "picture", "aria-label": () => t("run.picture") }, place, noView);
  // as beside the conditions: a free body's arrows are its loads with its own inertia
  const balance = R.inertia_relief ? h("p", { id: "balance", class: "small", hidden: true }, () => t("stage.balance")) : null;
  const facts = h("p", { class: "muted small" });
  const left = h("aside", { class: "panel outline" }, h("a", { href: "#/" }, () => t("page.back")), h("h1", { tabindex: "-1" }, name), facts, balance);
  const right = h("section", { class: "panel state", "aria-label": () => t("run.label") }, status, wrong, panel);
  const looks = bench.views(async v => (await stage.viewer())?.fit(v));
  const screen = h("div", { id: "run", class: "bench" }, h("div", { class: "desk" }, picture, left, looks, right));
  stage.cover(() => bench.covered(place, [left, right, looks]));

  // ---- the answers ----
  function take(got, n) {
    if (n < shown) return;
    [shown, R] = [n, got];
    draw();
  }
  let looking = false, timer = null;
  async function look() {
    clearTimeout(timer);
    if (looking) return;  // the one under way asks again
    looking = true;
    const n = ++asked, got = await ask(url, undefined, { signal });
    looking = false;
    if (signal.aborted) return;
    if (got.status === 404) { stop(); return app.nothing(root, "noRun"); }
    hear(got);
    if (got.ok) take(got.body, n);
    if (lost || working() || waiting()) timer = setTimeout(look, lost ? LOST_MS : RUN_MS);
  }
  function hear(got) {
    lost = !got.ok;
    silent.hidden = !lost;
    if (!lost && unanswered) complain(null);
    if (lost) screen.dataset.lost = ""; else delete screen.dataset.lost;
  }
  // What a button asks for. Its answer is newer than any that was asked for before it came.
  // The complaint about it goes when the run has moved on or, about an answer that did not come, with the next one.
  let busy = false, unanswered = false;
  function complain(got) {
    unanswered = !!got && !got.status;
    wrong.hidden = !got;
    if (got) fill(wrong, () => say(got.error));
  }
  async function act(path, then, limit) {
    if (busy) return;
    busy = true;
    complain(null);
    panel.setAttribute("aria-busy", "true");
    const got = await ask(`${url}/${path}`, {}, { limit });
    busy = false;
    if (signal.aborted) return;
    panel.removeAttribute("aria-busy");
    if (got.ok) return then(got.body);
    complain(got);
    if (got.status) return look();
    clearTimeout(timer);
    timer = setTimeout(look, LOST_MS);  // time to read it
  }
  const go = path => act(path, got => { take(got, ++asked); look(); }, STOP_MS);
  const again = size => act("draft", got => { keepSize(got.id, size); app.show("draft", { id: got.id }); });

  // ---- what stands beside the picture ----
  const button = (words, does, cls = "") => h("button", { class: `btn ${cls}`, type: "button", onclick: does }, words);
  const change = (cls = "") => button(() => t("run.change"), () => again(R.h_mm), cls);
  const ways = (...all) => h("div", { class: "adds" }, ...all);
  const why = () => R.reason ? h("div", { class: "why" }, h("p", { class: "help" }, () => t(R.state === "failed" ? "run.reported" : "run.engine")), h("p", { class: "engine", lang: "en" }, R.reason)) : null;
  const text = key => h("p", {}, () => t(key));
  const group = (...inside) => h("section", { class: "group" }, ...inside);

  // The part's vibrations; the view shows the swinging design only while its own shape is there.
  const swings = () => vibration({ url, ...R.result, signal, view: () => drawn === "result" ? stage.viewer() : null });

  // [Stop] asks once, in its own place.
  function stopper() {
    const box = h("div", { id: "stop" });
    const offer = focus => { fill(box, ways(button(() => t("run.stop"), question))); if (focus) box.querySelector("button").focus(); };
    function question() {
      fill(box, h("p", { id: "stop-ask" }, () => t(waiting() ? "run.stopWaiting" : R.goes_on ? "run.stopKept" : "run.stopLost")),
        h("div", { class: "adds", role: "group", "aria-labelledby": "stop-ask", onkeydown: e => { if (e.key === "Escape") offer(true); } },
          button(() => t("run.stopNo"), () => offer(true)), button(() => t("run.stopYes"), () => go("stop"))));
      box.querySelector("button").focus();
    }
    offer(false);
    return box;
  }

  const step = h("dd", { class: "num", "data-fact": "step" }), elapsed = h("dd", { class: "num", "data-fact": "elapsed" }), speed = h("dd", { class: "num", "data-fact": "pace" });
  const plot = h("div", { class: "plot" }), read = h("p", { class: "small num" });
  const chart = h("section", { class: "group curve", hidden: true, "aria-labelledby": "curve-title" }, h("h3", { id: "curve-title" }, () => t("curve.title")),
    h("p", { class: "help" }, () => t(R.physics === "conduction" ? "curve.cooler" : "curve.stiffer")), plot, read);
  const ahead = h("p"), queue = () => put(ahead, () => R.ahead ? t("run.ahead", { n: number(R.ahead) }) : t("run.next"));
  const fact = (word, value) => h("div", {}, h("dt", {}, () => t(word)), value);

  function parts() {
    if (R.stopping) return [group(text("run.stoppingWhy"))];
    if (working()) return [group(h("dl", { class: "facts" }, fact("run.step", step), fact(R.continued ? "run.elapsedPart" : "run.elapsed", elapsed), fact("run.pace", speed))), chart, group(text("run.leave"), stopper())];
    if (waiting() && R.held) return [group(text("run.heldWhy"), text(R.goes_on ? "run.goesOn" : "run.startsOver"), ways(button(() => t("run.start"), () => go("requeue"), "primary")), stopper())];
    if (waiting()) return [group(ahead, text("run.leave"), stopper())];
    if (isResult()) return result(R, { url, signal, swings: R.result.vibrates ? swings() : null }, change("large"));
    const on = R.can_resume ? button(() => t("run.continue"), () => go("resume"), "primary") : null;
    switch (R.state) {
      case "not_converged": return [group(text("run.openWhy"), why(), ways(on, change()))];
      case "refused": return [group(text("run.refusedWhy"), why(), text(R.finer_h_mm ? "run.finer" : "run.noFiner"),
        ways(R.finer_h_mm ? button(() => t("run.useFiner", { size: number(R.finer_h_mm) }), () => again(R.finer_h_mm), "primary") : null, change(R.finer_h_mm ? "" : "primary")))];
      case "failed": return [group(text("run.failedWhy"), why(), text("run.failedDo"), ways(change("primary")))];
      case "cancelled": return [group(text(on ? "run.cancelledKept" : "run.cancelledWhy"), ways(on, change(on ? "" : "primary")))];
      case "interrupted": return [group(text("run.interruptedWhy"), text(R.goes_on ? "run.goesOn" : "run.startsOver"),
        ways(button(() => t(R.goes_on ? "run.goOn" : "run.startAgain"), () => go("requeue"), "primary"), change()))];
      default: return [group(text("run.unreadable"), ways(change("primary")))];  // done, but its record is damaged
    }
  }

  // Drawn anew only when something but the frame has changed, so that nothing moves under the reader.
  let told = null, before = null;
  const saysOf = () => R.stopping ? "run.stopping" : waiting() && R.held ? "run.held" : R.state === "done" && !isResult() ? "run.noRecord" : `run.${R.state}`;
  function draw() {
    const key = JSON.stringify([R.state, R.held, R.stopping, R.started_at, R.reason, R.can_resume, R.goes_on, R.ahead, { ...R.result, modes: null }]);  // the card of the vibrations keeps its own
    if (key === told) return;
    const held = panel.contains(document.activeElement), life = `${R.state} ${R.started_at}`, turned = life !== before;
    told = key;
    if (turned && before) complain(null);
    // a question the reader is about to answer stays when only the picture's address or the queue has moved
    if (turned && working()) begin();
    screen.dataset.state = R.state;
    const word = () => t(`state.${R.held ? "held" : R.state}`);
    const line = () => t(saysOf());
    if (said.textContent !== line()) fill(said, line);
    mark.className = `mark ${isResult() || R.state !== "done" ? TONE[R.state] ?? "" : "bad"}`;
    fill(mark, word);
    mark.hidden = word() === line();
    fill(facts, () => [t("card.cells", { cells: R.cells == null ? "?" : number(R.cells), h: number(R.h_mm) }), t("run.limit", { n: number(R.max_iter) }), R.device ? t("device.gpu") : null, t("run.by", { at: when(R.created_at) }),
      isResult() && R.ended_at && R.started_at ? t(R.continued ? "run.tookLast" : "run.took", { time: t(...duration(R.ended_at - R.started_at)) }) : null].filter(Boolean).join(" · "));
    const same = !turned && (working() || waiting()) && panel.dataset.for === panelKey();
    queue();
    if (!same) {
      fill(panel, ...parts());
      panel.dataset.for = panelKey();
      if (held) said.focus();
    }
    app.title(() => `${word()} · ${name()}`);
    app.step(isResult() ? "result" : "run");
    label();
    if (turned) { before = life; pictures(); }
    figures();
  }
  const panelKey = () => JSON.stringify([R.state, R.held, R.stopping, R.goes_on]);

  // ---- the run's own figures: written in place, never read out ----
  let F = null, pace = null, ticking = null;
  function begin() {  // a run that starts, or goes on
    F = null;
    pace = new Pace(R.started_at);
    chart.hidden = true;
    curveStep = null;
  }
  const put = (e, words) => { if (e.textContent !== words()) fill(e, words); };
  function figures() {
    if (!working() || lost) return;
    const mine = F && !(F.t_wall < R.started_at), each = pace.now() ?? (mine ? F.seconds : null);
    put(step, () => !mine ? t("run.preparing") : F.final ? t("run.finishing") : t("run.stepOf", { n: number(F.step), limit: number(R.max_iter) }));
    put(elapsed, () => t(...duration(Date.now() / 1000 - R.started_at)));
    put(speed, () => each > 0 ? t("run.each", { s: number(rounded(each, 2)) }) : t("run.notYet"));
  }

  // ---- the curve ----
  let curveStep = null, curveAt = 0;
  const line = (x, y) => `${(300 * x).toFixed(1)} ${(100 * y).toFixed(1)}`;
  const share = v => number(v >= 10 ? Math.round(v) : rounded(v, 2));
  function svg(tag, attrs, ...inside) {
    const e = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
    e.append(...inside);
    return e;
  }
  function drawCurve(c) {
    chart.hidden = !c;
    if (!c) return;
    const last = c.points.at(-1), dot = h("i", { class: "dot" });
    const at = p => { dot.style.left = `${100 * p.x}%`; dot.style.top = `${100 * p.y}%`; };
    const now = () => fill(read, () => t("curve.now", { now: share(c.now), from: number(c.from) }));
    const area = h("div", { class: "area", role: "img", "aria-label": () => t("curve.alt", { to: number(c.to), now: share(c.now), from: number(c.from) }),
      onpointermove: e => {
        const box = area.getBoundingClientRect(), x = (e.clientX - box.left) / box.width;
        const p = c.points.reduce((a, b) => Math.abs(b.x - x) < Math.abs(a.x - x) ? b : a);
        at(p);
        fill(read, () => t("curve.at", { step: number(p.step), part: share(p.part), from: number(c.from) }));
      }, onpointerleave: () => { at(last); now(); } },
    svg("svg", { viewBox: "0 0 300 100", preserveAspectRatio: "none", "aria-hidden": "true" }, svg("path", { d: "M" + c.points.map(p => line(p.x, p.y)).join("L") })), dot);
    at(last);
    now();
    fill(plot, h("span", { class: "top num" }, () => `${share(c.high)}%`), h("span", { class: "low num" }, () => `${share(c.low)}%`), area,
      h("span", { class: "from num" }, () => t("curve.step", { n: number(c.from) })), h("span", { class: "to num" }, () => t("curve.step", { n: number(c.to) })));
  }
  async function readCurve(f, mine) {
    if (f.step === curveStep || (!f.final && Date.now() - curveAt < CURVE_MS)) return;
    [curveStep, curveAt] = [f.step, Date.now()];
    const got = await ask(f.steps_url, undefined, { signal });
    if (!mine()) return;
    if (got.ok) drawCurve(curve(got.body.steps)); else curveStep = null;
  }

  // ---- the picture ----
  let turn = 0, rho = null, live = false;  // live: the view is ready for this turn's frames
  let drawn = null;  // null, "open" (no result) or "result"
  // The view while it loads for this turn. Its load draws the shape before it returns, so what is no result is
  // said to be none before the load begins, and a new turn drops a load that is still under way.
  let loading = null;
  function drew(what) { drawn = what; label(); }
  function label() {
    const words = drawn === "result" ? null : drawn ? (working() || isResult() ? "run.soFar" : "run.noResult") : working() || waiting() ? "run.noShapeYet" : null;
    strip.hidden = !words;
    if (words) fill(strip, () => t(words));
    stage.call(() => t(drawn === "result" ? "run.nameResult" : "run.nameOpen", { name: name() }));
  }
  function show(on) { picture.hidden = looks.hidden = !on; arrows(); }
  function arrows() { if (balance) balance.hidden = picture.hidden || !stage.layers().includes("loads"); }
  function pictures() {
    const mine = ++turn, now = () => !signal.aborted && mine === turn;
    [rho, live] = [null, false];
    if (loading) {
      stage.drop(loading);
      [loading, drawn] = [null, null];
    }
    clearTimeout(watcher);
    show(true);
    label();
    if (working()) { watching = false; watch(); } else if (!waiting()) end(now);
  }
  async function end(now) {
    const { stl_url: file, shape_url: open, scene_url: scene } = R.result, at = file || open, view = await stage.viewer();
    if (!now() || !view) return;
    if (!at) {  // no file: its last frame, if it had one; that of a result is not its shape
      const f = R.live && !isResult() ? await frame(now) : null;
      if (now() && !f) show(false);
      return;
    }
    loading = view;
    if (!isResult()) drew("open");
    try { await view.load({ design: { url: at }, scene: scene ? { url: scene } : null }); }
    catch (e) {
      if (!now()) return;
      loading = null;
      return view.message(e.message, "err");
    }
    if (!now()) return;
    loading = null;
    drew(isResult() ? "result" : "open");
  }
  // The latest frame, drawn; null when there is none.
  async function frame(now) {
    const got = await ask(`/api/live/frame?run=${encodeURIComponent(R.live)}`, undefined, { signal });
    if (!now() || !got.ok) return null;
    const f = got.body, view = await stage.viewer();
    if (!now()) return null;
    if (view && f.rho_file !== rho) {
      if (!live) {
        loading = view;
        const ready = await view.loadLive({ scene: f.scene });
        if (!now()) return null;
        loading = null;
        if (!ready) return null;
        live = true;
      }
      const cells = now() ? await ask(f.rho_url, undefined, { signal, bytes: true }) : null;
      if (!now() || !cells.ok) return null;  // replaced meanwhile: the next frame names its own
      try { view.updateLive(f, cells.body); } catch (e) { console.warn("the shape cannot be drawn:", e); return f; }
      rho = f.rho_file;
      if (drawn !== "open") drew("open");
    }
    return f;
  }
  let watching = false, watcher = null;
  async function watch() {
    clearTimeout(watcher);
    if (watching || document.hidden || !working() || !R.live) return;
    const mine = turn, now = () => !signal.aborted && mine === turn;
    watching = true;
    const f = await frame(now);
    if (!now()) return;
    if (f) {
      F = f;
      pace.saw(f);
      figures();
      if (!(f.t_wall < R.started_at)) await readCurve(f, now);
      if (!now()) return;
    }
    watching = false;
    watcher = setTimeout(watch, lost ? LOST_MS : FRAME_MS);
  }

  // ---- coming and going ----
  const seen = () => { if (!document.hidden) { watch(); look(); } };
  function stop() { clearTimeout(timer); clearTimeout(watcher); clearInterval(ticking); document.removeEventListener("visibilitychange", seen); }
  fill(root, screen);
  stage.onLayers(arrows, signal);
  stage.viewer().then(v => {
    if (signal.aborted) return;
    if (v) { v.resize(); stage.bare(v); } else { place.hidden = looks.hidden = true; noView.hidden = false; }
  });
  draw();
  ticking = setInterval(figures, 1000);
  document.addEventListener("visibilitychange", seen);
  if (working() || waiting()) timer = setTimeout(look, RUN_MS);
  return { back() { look(); watch(); }, leave() { stop(); stage.cover(() => null); stage.release(place); } };
}
