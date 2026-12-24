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
  ["runs", "최근 실행", renderRuns, ["runs", "spend"]],
  ["verdicts", "판정 Q1–Q4", renderVerdicts, ["verdicts", "runs"]],
  ["media", "그림·영상", renderMedia, ["media", "runs"]],
];
let drawnLost = "", held = true;
function render(changed = null) {  // changed: the sources that answered, a Set; null: draw everything
  const lost = JSON.stringify(serverLost());
  if (lost !== drawnLost) changed = null;  // every part without data says it another way
  drawnLost = lost;
  for (const [id, title, draw, sources] of PARTS) {
    // what stands under the headline of 개요 comes with it, unless its height is known (keepPlaces)
    if (id !== "health" && held) {
      held = !OV_DRAWN.health && Date.now() - SHELL_T0 < OV_FIRST_MS && !PLACED["#health@" + innerWidth];
      if (!held) changed = null;
    }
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
function keepPlaces() {
  let news = false;
  for (const [sel, sources] of Object.entries(PLACES)) {
    const el = document.querySelector(sel);
    if (!el) continue;
    const key = sel + "@" + innerWidth;
    if (sources.some(k => !D[k] && !FAILED[k])) { if (PLACED[key]) el.style.minHeight = PLACED[key] + "px"; continue; }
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
onServerBack(loadLive);
onServerBack(() => { galleryAgain(true); });
load();
keepPlaces();
setTimeout(() => { if (held || ENDPOINTS.some(k => !D[k])) drawNow(true); }, OV_FIRST_MS);  // the headline waits that long for the rest
setInterval(load, REFRESH_MS);
loadLive();
setInterval(loadLive, LIVE_LIST_MS);
setInterval(() => { renderFresh(); tickAges(); tickWaits(); }, 1000);
