// trabec research dashboard: draws the page and starts the timers. Loaded last.
// A classic script of the page, loaded in index.html's order; it shares app.js's helpers and state.
"use strict";

// ---- go ------------------------------------------------------------------------------------------
function render() {
  guarded("progress", "", renderProgress);
  renderFresh();
  guarded("home", "", renderHome);
  renderCounts();
  guarded("decide", "내가 정할 것", renderDecisions);
  guarded("health", "지금 상황", renderHealth);
  guarded("lanes", "작업 갈래", renderLanes);
  guarded("spend", "Modal 지출", renderSpend);
  guarded("runs", "최근 실행", renderRuns);
  guarded("verdicts", "판정 Q1–Q4", renderVerdicts);
  guarded("media", "그림·영상", renderMedia);
}
setupTheme();
setupDrawer();
setupLightbox();
setup3d();
setupTabs();
load();
setInterval(load, REFRESH_MS);
loadLive();
setInterval(loadLive, LIVE_LIST_MS);
setInterval(() => { renderFresh(); tickAges(); }, 1000);
