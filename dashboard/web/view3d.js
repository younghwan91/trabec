// trabec research dashboard: 3D 보기: the dialog around viewer3d.js.
// A classic script of the page, loaded in index.html's order; it shares app.js's helpers and state.
"use strict";

// ---- 3D 보기: a run's design.stl with its scene.json (viewer3d.js, loaded on first use) ---------
const LAYERS = ["loads", "supports", "uncertainty", "solid", "void", "heat"];  // viewer3d.js LAYERS
let VIEWER = null, V3D_RUN = null, hashDone = false;
function v3dState(state) { $("v3d").dataset.state = state; }
// The layers on and drawn, on the dialog (data-layers, read by the tests) like on the stage.
function v3dLayers() { $("v3d").dataset.layers = VIEWER ? VIEWER.shown().join(",") : ""; }
// "#3d=<run id>&layers=<a,b>": the run id (encoded, so a "&" in it is %26) and the layer list,
// null when the address names no layers.
function parseViewHash(hash) {
  const m = /^#3d=([^&]+)(?:&layers=([^&]*))?$/.exec(hash);
  if (!m) return null;
  let id;
  try { id = decodeURIComponent(m[1]); } catch (e) { return null; }
  const layers = m[2] == null ? null : m[2].split(",").filter(k => LAYERS.includes(k));
  return { id, layers };
}
function viewHash(r) {
  return "#3d=" + encodeURIComponent(r.id) + (VIEWER ? "&layers=" + LAYERS.filter(k => VIEWER.layers[k]).join(",") : "");
}
function v3dError(text) {
  if (VIEWER) VIEWER.message(text, "err");
  else $("v3d-stage").replaceChildren(h("div", { class: "v3d-msg err" }, text));
  v3dState("error");
}
async function ensureViewer() {
  if (VIEWER) return VIEWER;
  const mod = await import("./viewer3d.js");
  try { VIEWER = new mod.Viewer($("v3d-stage")); }
  catch (e) { throw new Error("3D 화면을 만들지 못했습니다. 이 브라우저에서 WebGL 을 쓸 수 없습니다."); }
  return VIEWER;
}
function setLayerButtons(info) {
  for (const k of LAYERS) {
    const b = $("v3d-" + k);
    const refused = info.refused && info.refused[k];
    b.disabled = !info.has[k] || !!refused;
    b.setAttribute("aria-pressed", String(VIEWER.drawn(k)));
    b.title = refused ? `셀이 ${refused.toLocaleString("ko-KR")}칸으로 많아 그리지 않았습니다.`
      : info.has[k] ? "" : info.scene ? "이 조건에는 없습니다." : "조건 기록 없음";
  }
  v3dLayers();
}
async function open3d(r, layers = null) {  // layers: the ones to switch on (from the address)
  const dlg = $("v3d");
  stopLive();
  V3D_RUN = r;
  v3dState("loading");
  dlg.dataset.scene = "";
  dlg.dataset.layers = "";
  $("v3d-title").textContent = runTitle(r);
  const nr = notResult(r);
  // never "verified": only what the run's records and the gallery's rule say
  $("v3d-badges").replaceChildren(...[nr ? verChip(nr) : null, ...flagBadges(r)].filter(Boolean));
  for (const k of LAYERS) $("v3d-" + k).disabled = true;
  const mb = isNum(r.design.bytes) ? (r.design.bytes / 1e6).toFixed(2) + " MB" : "—";
  $("v3d-foot").replaceChildren(h("span", { class: "mono" }, `${r.root}/${r.design.path}`), ` · ${mb}`);
  if (!dlg.open) dlg.showModal();
  try { history.replaceState(null, "", "#3d=" + encodeURIComponent(r.id) + (layers ? "&layers=" + layers.join(",") : "")); } catch (e) { /* file: or sandbox */ }
  let info;
  try {
    await ensureViewer();
    if (layers) VIEWER.setLayers(layers);
    // the address names the layers the viewer now shows (an earlier run's choice, or the link's)
    if (V3D_RUN === r) try { history.replaceState(null, "", viewHash(r)); } catch (e) { /* file: or sandbox */ }
    info = await VIEWER.load(r);
  } catch (e) {
    if (V3D_RUN === r) v3dError((e && e.message) || String(e));
    return;
  }
  if (V3D_RUN !== r || !info) return;  // another run was opened meanwhile
  setLayerButtons(info);
  const parts = [];
  if (info.stl) parts.push(`삼각형 ${info.stl.triangles.toLocaleString("ko-KR")}개`, `불러오기 ${info.stl.seconds.toFixed(2)}초`);
  parts.push(info.scene ? "조건: scene.json" : info.sceneError ? "조건 오류" : "조건 기록 없음");
  $("v3d-foot").append(" · " + parts.join(" · "));
  dlg.dataset.scene = info.scene ? "drawn" : info.sceneError ? "error" : "none";
  v3dState(info.stl ? "ready" : "refused");
}
function openFromHash() {  // #3d=<run id>: open that run's view once, e.g. from a shared link
  if (hashDone || !D.runs || !Array.isArray(D.runs.runs)) return;
  hashDone = true;
  const v = parseViewHash(location.hash);
  if (!v) return;
  const r = D.runs.runs.find(x => runIds(x).includes(v.id) && x.design);
  if (r) open3d(r, v.layers);
}
function setup3d() {
  const dlg = $("v3d");
  for (const k of LAYERS) {
    const b = $("v3d-" + k);
    b.addEventListener("click", () => {
      if (!VIEWER) return;
      const on = b.getAttribute("aria-pressed") !== "true";
      b.setAttribute("aria-pressed", String(on));
      VIEWER.setLayer(k, on);
      v3dLayers();
      if (V3D_RUN && !LIVE_RUN) try { history.replaceState(null, "", viewHash(V3D_RUN)); } catch (e) { /* ignore */ }
    });
  }
  $("v3d-reset").addEventListener("click", () => VIEWER && VIEWER.reset());
  $("v3d-close").addEventListener("click", () => dlg.close());
  $("v3d-thr").addEventListener("input", () => {
    const t = threshold();
    $("v3d-thr-v").textContent = t.toFixed(2);
    if (VIEWER && LIVE_RUN) { VIEWER.setThreshold(t); if (LIVE_LAST) showLive(LIVE_LAST); }
  });
  dlg.addEventListener("close", () => {
    stopLive();
    V3D_RUN = null;
    try { history.replaceState(null, "", viewUrl()); } catch (e) { /* ignore */ }
  });
  const retheme = () => { if (VIEWER) VIEWER.theme(); };
  $("theme").addEventListener("click", retheme);
  if (window.matchMedia) window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", retheme);
}
