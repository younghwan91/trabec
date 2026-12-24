// trabec research dashboard: draws the page and starts the timers. Loaded last.
// A classic script of the page, loaded in index.html's order; it shares app.js's helpers and state.
"use strict";

// ---- go ------------------------------------------------------------------------------------------
// The parts of the page: [id, title, draw, the sources it waits for or shows]. A part is drawn when one of its
// sources has answered; without all of them it shows what it has, and quiet(k) stands for the rest.
const PARTS = [
  ["health", "지금 상황", renderHealth, ENDPOINTS],
  ["progress", "", renderProgress, ["state"]],
  ["home", "", renderHome, ["media", "runs", "spend", "verdicts"]],  // and the figures of 지출 and 판정
  ["decide", "내가 정할 것", renderDecisions, ["state", "scenes", "runs"]],
  ["lanes", "작업 갈래", renderLanes, ["state", "prs", "runs"]],
  ["spend", "Modal 지출", renderSpend, ["spend", "runs"]],
  ["runs", "최근 실행", renderRuns, ["runs", "spend", "media"]],
  ["verdicts", "판정 Q1–Q4", renderVerdicts, ["verdicts", "runs"]],
  ["media", "그림·영상", renderMedia, ["media", "runs"]],
];
let drawnLost = "", held = true;
const holds = ms => !OV_DRAWN.health && ms < OV_FIRST_MS && !PLACED["#health@" + innerWidth];
function render(changed = null) {  // changed: the sources that answered, a Set; null: draw everything
  const lost = JSON.stringify(serverLost());
  if (lost !== drawnLost) changed = null;  // every part without data says it another way
  drawnLost = lost;
  const [[id, title, draw], ...rest] = PARTS;  // the headline: every source tells it something
  guarded(id, title, draw);
  // What stands under the headline of 개요 comes with it, unless its height is known (keepPlaces). Decided once
  // for the whole pass: a part left out while the time runs out would wait for the next refresh.
  if (held && !holds(Date.now() - SHELL_T0)) { held = false; changed = null; }
  for (const [id, title, draw, sources] of rest) {
    if (held && (id === "progress" || id === "home")) continue;
    if (!changed || sources.some(k => changed.has(k))) guarded(id, title, draw);
  }
  renderFresh();
  renderCounts();
  keepPlaces();
}
// ---- places kept while the page opens ----
// What comes late must not push down what is there already. The height of each part that has others under it is
// remembered per window width; on the next opening the part keeps it until its sources have answered.
const PLACES = { "#health": ENDPOINTS.filter(k => k !== "prs"), "#home": ["media", "runs"], ".inbox-asks": ["state"], "#verdicts": ["verdicts"] };
const PLACED = pref("shell.places", {});
// Before a first visit has measured it: one row of designs beside the runs, as most labs have it. Narrower, 개요 is one
// column and what stands under them is out of sight.
const placeOf = (sel, key) => PLACED[key] || (sel === "#home" && innerWidth > 1180 ? 320 : 0);
function keepPlaces() {
  let news = false;
  for (const [sel, sources] of Object.entries(PLACES)) {
    const el = document.querySelector(sel);
    if (!el) continue;
    const key = sel + "@" + innerWidth;
    if (sources.some(k => !D[k] && !FAILED[k])) { if (placeOf(sel, key)) el.style.minHeight = placeOf(sel, key) + "px"; continue; }
    el.style.minHeight = "";
    if (!sources.every(k => D[k] && !FAILED[k]) || el.dataset.placed) continue;
    const tall = Math.round(el.getBoundingClientRect().height);
    if (!tall) continue;  // in a view that is not shown
    el.dataset.placed = "";  // measured once: its lists are as they open
    if (PLACED[key] !== tall) { PLACED[key] = tall; news = true; }
  }
  if (!news) return;
  for (const k of Object.keys(PLACED).slice(0, -16)) delete PLACED[k];
  setPref("shell.places", PLACED);
}
setupTheme();
setupDrawer();
setupLightbox();
setup3d();
setupTabs();
onServerBack(() => Date.now() - LIVE_ASKED_AT < 1000 ? null : loadLive());  // the return to the page has asked already
onServerBack(() => { galleryAgain(true); });
load();
keepPlaces();
setTimeout(() => { if (held || ENDPOINTS.some(k => !D[k])) drawNow(true); }, OV_FIRST_MS);  // the headline waits that long for the rest
setInterval(quietTurn, REFRESH_MS);
loadLive();
setInterval(() => { if (!document.hidden) loadLive(); }, LIVE_LIST_MS);
setInterval(() => { renderFresh(); tickAges(); tickWaits(); }, 1000);
