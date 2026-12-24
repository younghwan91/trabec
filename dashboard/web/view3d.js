// trabec research dashboard: 3D 보기: the dialog around viewer3d.js.
// A classic script of the page, loaded in index.html's order; it shares app.js's helpers and state.
"use strict";

// ---- 3D 보기: a run's design.stl with its scene.json (viewer3d.js, loaded on first use) ---------
const LAYERS = ["loads", "supports", "uncertainty", "solid", "void", "heat"];  // viewer3d.js LAYERS
const V3D_VIEWS = [["iso", "등각"], ["front", "앞"], ["side", "옆"], ["top", "위"]];  // keys 1 to 4
let VIEWER = null, V3D_RUN = null, hashDone = false;
function v3dState(state) { $("v3d").dataset.state = state; }
// The layers on and drawn, on the dialog (data-layers, read by the tests) like on the stage.
function v3dLayers() { $("v3d").dataset.layers = VIEWER ? VIEWER.shown().join(",") : ""; }
// "#3d=<run id>&layers=<a,b>&cam=<azimuth>,<elevation>,<zoom>&cut=<x|y|z><+|-><mm>": the run id
// (encoded, so a "&" in it is %26); what the address does not name is null. The page's own address
// carries the layers; [링크 복사] adds the camera and the section.
function parseViewHash(hash) {
  const m = /^#3d=([^&]+)((?:&[a-z]+=[^&]*)*)$/.exec(hash);
  if (!m) return null;
  let id, more;
  try {  // a messenger may have encoded the "+" and "," of a pasted link
    id = decodeURIComponent(m[1]);
    more = Object.fromEntries(m[2].split("&").filter(Boolean).map(p => { const i = p.indexOf("="); return [p.slice(0, i), decodeURIComponent(p.slice(i + 1))]; }));
  } catch (e) { return null; }
  const layers = more.layers == null ? null : more.layers.split(",").filter(k => LAYERS.includes(k));
  const cam = (more.cam || "").split(",").map(Number), cut = /^([xyz])([+-])(-?\d+(?:\.\d+)?)$/.exec(more.cut || "");
  return { id, layers, cam: more.cam && cam.length === 3 && cam.every(Number.isFinite) && cam[2] > 0 ? cam : null,
    cut: cut ? { axis: "xyz".indexOf(cut[1]), keep: cut[2] === "+" ? 1 : -1, at: Number(cut[3]) } : null };
}
function viewHash(r) {
  return "#3d=" + encodeURIComponent(r.id) + (VIEWER ? "&layers=" + LAYERS.filter(k => VIEWER.layers[k]).join(",") : "");
}
function v3dShareHash(base, pose, cut) {
  return base + "&cam=" + [pose[0].toFixed(1), pose[1].toFixed(1), pose[2].toFixed(2)].join(",")
    + (cut ? `&cut=${"xyz"[cut.axis]}${cut.keep > 0 ? "+" : "-"}${Number(cut.at.toFixed(2))}` : "");
}
const v3dMm = v => String(Number(v.toFixed(v >= 100 ? 0 : 1)));
const v3dSize = size => size.map(v3dMm).join(" × ") + " mm";
function v3dShow() {
  if ($("v3d").open) closeDrawer();  // the run's drawer lay over this view  // the window itself takes the focus: the arrow keys turn the part at once
  const dlg = $("v3d");
  if (!dlg.open) dlg.showModal();
  dlg.focus();
}
function v3dError(text) {
  if (VIEWER) VIEWER.message(text, "err");
  else $("v3d-stage").replaceChildren(h("div", { class: "v3d-msg err" }, text));
  v3dState("error");
}
async function ensureViewer() {
  if (VIEWER) return VIEWER;
  const mod = await import("./viewer3d.js");
  try { VIEWER = new mod.Viewer($("v3d-stage"), { hud: true, insets: v3dInsets, covers: v3dCovers, onview: v3dView, onspin: v3dSpin }); }
  catch (e) { throw new Error("3D 화면을 만들지 못했습니다. 이 브라우저에서 WebGL 을 쓸 수 없습니다."); }
  return VIEWER;
}
// The px each side's panels cover, for the viewer to fit the part into the rest.
function v3dInsets() {
  const f = $("v3d-frame").getBoundingClientRect(), box = id => $(id).getBoundingClientRect(), gap = 12;
  const side = box("v3d-side"), bottom = f.bottom - box("v3d-bottom").top + gap;
  if (f.width <= 760) return { top: side.bottom - f.top + gap, bottom };
  const lg = $("v3d-stage").querySelector(".v3d-legend"), l = lg ? lg.getBoundingClientRect() : { width: 0, height: 0 };
  return { top: 56, bottom, left: side.right - f.left + gap, right: l.height > 60 ? f.right - l.left + gap : 0 };
}
// What lies over the stage: no force label is drawn under these.
const v3dCovers = () => [...$("v3d-side").children, $("v3d-top"), ...$("v3d-bottom").children];
function v3dView(name) {  // the preset shown, or none once the reader turned the view
  const seg = $("v3d-presets").firstChild;
  if (seg) for (const b of seg.children) b.setAttribute("aria-checked", String(b.dataset.v === name));
}
function v3dSpin(on) {
  const b = $("v3d-spin");
  b.setAttribute("aria-pressed", String(on));
  fill(b, glyph(on ? "pause" : "play"));
}
let v3dSayT = null;
function v3dSay(text) {  // a word beside the button pressed: the page's toasts lie under a dialog
  clearTimeout(v3dSayT);
  $("v3d-say").textContent = text;
  v3dSayT = setTimeout(() => { $("v3d-say").textContent = ""; }, 2600);
}
function setLayerButtons(info) {
  for (const k of LAYERS) {
    const b = $("v3d-" + k);
    const refused = info.refused && info.refused[k];
    b.hidden = !info.has[k];  // a layer these conditions do not have is no choice
    b.disabled = !info.has[k] || !!refused;
    b.setAttribute("aria-pressed", String(VIEWER.drawn(k)));
    b.title = refused ? `셀이 ${refused.toLocaleString("ko-KR")}칸으로 많아 그리지 않았습니다.` : "";
  }
  v3dLayers();
}
// The dialog's parts that belong to one run, before that run is read.
function v3dBlank(title) {
  const dlg = $("v3d");
  v3dState("loading");
  dlg.dataset.scene = "";
  dlg.dataset.layers = "";
  $("v3d-title").textContent = title;
  $("v3d-size").textContent = "";
  $("v3d-say").textContent = "";
  $("v3d-more").open = false;
  $("v3d-run").hidden = true;
  for (const k of LAYERS) { $("v3d-" + k).disabled = true; $("v3d-" + k).hidden = true; }
  v3dTools(false);
  v3dCutShow(null);
}
function v3dTools(on) {  // what needs a drawn part
  for (const id of ["v3d-png", "v3d-cut", "v3d-spin", "v3d-reset"]) $(id).disabled = !on;
  const seg = $("v3d-presets").firstChild;
  if (seg) for (const b of seg.children) b.disabled = !on;
}
function v3dFacts(rows) {
  fill($("v3d-foot"), rows.filter(Boolean).map(([k, v]) => [h("dt", null, k), h("dd", null, v)]));
}
// Which run this shape is from and its J/J0; a press opens the run's numbers over the view.
function v3dRunLine(r) {
  const j = jWords(r);
  fill($("v3d-run"), h("span", { class: "v3d-run-name" }, runName(r)), j ? h("span", { class: "num" }, "J/J0 " + j) : null, glyph("right"));
  $("v3d-run").hidden = false;
}
async function open3d(r, layers = null, at = null) {  // layers: the ones to switch on (from the address); at: its {cam, cut}
  const dlg = $("v3d");
  stopLive();
  V3D_RUN = r;
  v3dBlank(runTitle(r));
  const nr = notResult(r);
  // what the run's records say about the shape, good or bad (notResult: null for a result or a flagged run)
  const flags = flagBadges(r);
  $("v3d-badges").replaceChildren(...[nr ? verChip(nr) : flags.length ? null : verChip("fem"), ...flags].filter(Boolean));
  v3dRunLine(r);
  const file = h("span", { class: "mono" }, `${r.root}/${r.design.path}`), mb = isNum(r.design.bytes) ? (r.design.bytes / 1e6).toFixed(2) + " MB" : "—";
  v3dFacts([["형상", file], ["크기", mb]]);
  v3dShow();
  try { history.replaceState(null, "", "#3d=" + encodeURIComponent(r.id) + (layers ? "&layers=" + layers.join(",") : "")); } catch (e) { /* file: or sandbox */ }
  let info;
  try {
    await ensureViewer();
    if (V3D_RUN !== r) return;  // closed, or another run opened, while the viewer loaded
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
  if (info.stl) {
    $("v3d-size").textContent = v3dSize(info.stl.size);
    $("v3d-size").title = "가로(x) × 세로(y) × 높이(z)";
    v3dTools(true);
    VIEWER.resize();  // the panels have their words now: fit the part into the room they leave
    if (at && at.cut) v3dCutSet(v3dCutIn(at.cut));
    if (at && at.cam) VIEWER.setPose(at.cam);
  }
  v3dFacts([["형상", file], ["크기", mb], info.stl ? ["삼각형", h("span", { class: "num" }, `${info.stl.triangles.toLocaleString("ko-KR")}개`)] : null,
    ["조건", info.scene ? "scene.json" : info.sceneError ? "읽지 못함" : "기록 없음"],
    info.scene && (info.scene.credits || []).length ? ["출처", info.scene.credits.join(" · ")] : null]);  // a phone has no room for it on the stage
  dlg.dataset.scene = info.scene ? "drawn" : info.sceneError ? "error" : "none";
  v3dState(info.stl ? "ready" : "refused");
}

// ---- the section: one axis, a slider in mm ----------------------------------------------------------
function v3dCutIn(cut) {  // a section inside the part, whatever the link says
  const box = VIEWER.partBox(), lo = box.min.getComponent(cut.axis), hi = box.max.getComponent(cut.axis);
  return { ...cut, at: Math.min(hi, Math.max(lo, cut.at)) };
}
function v3dCutOn(axis = null) {
  const box = VIEWER.partBox();
  if (box.isEmpty()) return;
  const lo = box.min.toArray(), hi = box.max.toArray(), size = hi.map((v, i) => v - lo[i]);
  const a = axis == null ? size.indexOf(Math.min(...size)) : axis;  // the thinnest side: the largest cut face
  v3dCutSet({ axis: a, at: (lo[a] + hi[a]) / 2, keep: VIEWER.facing(a) });
}
function v3dCutSet(cut) {
  VIEWER.setCut(cut);
  v3dCutShow(cut);
}
function v3dCutShow(cut) {
  $("v3d-cut-box").hidden = !cut;
  $("v3d-cut").setAttribute("aria-pressed", String(!!cut));
  if (!cut) return;
  const seg = $("v3d-cut-axis").firstChild, at = $("v3d-cut-at"), box = VIEWER.partBox();
  for (const b of seg.children) { const on = b.dataset.v === String(cut.axis); b.setAttribute("aria-checked", String(on)); b.tabIndex = on ? 0 : -1; }
  const lo = box.min.getComponent(cut.axis), hi = box.max.getComponent(cut.axis);
  at.min = String(lo); at.max = String(hi); at.step = String((hi - lo) / 200);
  at.value = String(cut.at);
  $("v3d-cut-v").textContent = v3dMm(cut.at - lo) + " mm";  // from the part's own edge
}

// ---- what leaves the page: a picture, a link --------------------------------------------------------
// The view as a PNG with its title and every badge the title carries: a shape that is no result says
// so in the picture too, wherever the picture goes.
function v3dPicture() {
  const ratio = 2, c = VIEWER.picture(ratio), x = c.getContext("2d"), cs = getComputedStyle($("v3d")), w = c.width / ratio;
  x.textBaseline = "alphabetic";
  x.fillStyle = cs.color;
  x.font = `650 20px ${cs.fontFamily}`;
  x.fillText($("v3d-title").textContent, 20, 36, w - 40);
  let left = 20;
  for (const b of $("v3d-badges").children) {
    const s = getComputedStyle(b), text = b.textContent;
    x.font = `700 13px ${cs.fontFamily}`;
    const bw = x.measureText(text).width + 16;
    x.fillStyle = s.backgroundColor; x.fillRect(left, 48, bw, 24);
    x.strokeStyle = s.borderTopWidth === "0px" ? s.backgroundColor : s.borderTopColor; x.lineWidth = 1; x.strokeRect(left + 0.5, 48.5, bw - 1, 23);
    x.fillStyle = s.color; x.fillText(text, left + 8, 65);
    left += bw + 8;
  }
  x.fillStyle = getComputedStyle($("v3d-size")).color;
  x.font = `400 13px ${cs.fontFamily}`;
  x.fillText($("v3d-size").textContent, left > 20 ? left + 4 : 20, 65);
  return c;
}
function v3dSave() {
  const name = ($("v3d-title").textContent.replace(/[^\p{L}\p{N}._-]+/gu, "-").replace(/^-+|-+$/g, "") || "trabec") + ".png";
  v3dPicture().toBlob(blob => {
    if (!blob) { v3dSay("그림을 만들지 못했습니다. 다시 눌러 주세요."); return; }
    const url = URL.createObjectURL(blob), a = h("a", { href: url, download: name });
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
    v3dSay("그림을 저장했습니다");
  }, "image/png");
}
async function v3dCopyLink() {
  if (!V3D_RUN) return;
  const hash = LIVE_RUN ? "#live=" + encodeURIComponent(LIVE_RUN.id) : VIEWER && VIEWER.home ? v3dShareHash(viewHash(V3D_RUN), VIEWER.pose(), VIEWER.cut) : viewHash(V3D_RUN);
  const url = location.origin + location.pathname + location.search + hash;
  let ok = false;
  try { await navigator.clipboard.writeText(url); ok = true; } catch (e) {  // plain http over the private network has no clipboard API
    const t = h("textarea", { readonly: true, style: "position:fixed;opacity:0" });
    t.value = url;
    $("v3d-frame").append(t);
    t.select();
    try { ok = document.execCommand("copy"); } catch (err) { ok = false; }
    t.remove();
    $("v3d-link").focus();
  }
  v3dSay(ok ? "링크를 복사했습니다" : "복사하지 못했습니다. 주소창의 주소를 쓰세요.");
}
function v3dKeys(e) {
  if (e.altKey || e.ctrlKey || e.metaKey || !VIEWER) return;
  const i = "1234".indexOf(e.key), busy = $("v3d-reset").disabled;
  if (e.key.length === 1 && i >= 0) { if (!busy) VIEWER.fit(V3D_VIEWS[i][0]); }
  else if (e.target === $("v3d")) { VIEWER.key3d(e); return; }  // nothing focused yet: the arrows turn the part
  else return;
  e.preventDefault();
  e.stopPropagation();
}

function openFromHash() {  // #3d=<run id>: open that run's view once, e.g. from a shared link
  if (hashDone || !D.runs || !Array.isArray(D.runs.runs)) return;
  hashDone = true;
  if (!/^#3d=/.test(location.hash)) return;
  const v = parseViewHash(location.hash), r = v && D.runs.runs.find(x => runIds(x).includes(v.id));
  if (r && r.design) { open3d(r, v.layers, v); return; }
  try { history.replaceState(null, "", viewUrl("runs")); } catch (e) { /* file: or sandbox */ }
  if (!r) { v3dGone(v ? v.id : null); return; }
  openRun(r);
  $("drawer-body").prepend(h("p", { class: "v3d-none", role: "status" }, "이 실행은 3D로 볼 형상을 남기지 않았습니다."));
}
// A link to a run that is not in the list: one sentence over 실행 that stays until the reader closes it.
function v3dGone(id) {
  const old = $("v3d-gone"), line = h("div", { id: "v3d-gone", class: "v3d-gone", role: "status" },
    h("p", null, id ? [h("b", null, id), " 실행을 찾지 못했습니다. 지워졌거나 옮겨졌을 수 있습니다."] : "링크의 주소를 읽지 못했습니다. 링크를 다시 복사해 주세요."),
    closeButton(() => line.remove(), { title: "닫기" }));
  if (old) old.remove();
  $("view-runs").prepend(line);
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
  $("v3d-presets").append(segmented("시점", V3D_VIEWS, "iso", v => VIEWER && VIEWER.fit(v)));
  [...$("v3d-presets").firstChild.children].forEach((b, i) => { b.title = `${b.textContent} (${i + 1})`; });
  $("v3d-cut-axis").append(segmented("자르는 방향", [["0", "x"], ["1", "y"], ["2", "z"]], "0", v => v3dCutOn(Number(v))));
  $("v3d-cut").addEventListener("click", () => { if (VIEWER.cut) v3dCutSet(null); else v3dCutOn(); });
  $("v3d-cut-at").addEventListener("input", e => { if (VIEWER.cut) v3dCutSet({ ...VIEWER.cut, at: Number(e.target.value) }); });
  $("v3d-cut-flip").addEventListener("click", () => { if (VIEWER.cut) v3dCutSet({ ...VIEWER.cut, keep: -VIEWER.cut.keep }); });
  v3dSpin(false);
  $("v3d-spin").addEventListener("click", () => VIEWER && VIEWER.spin(!VIEWER.spinning));
  $("v3d-reset").addEventListener("click", () => { if (VIEWER) { VIEWER.reset(); v3dCutShow(null); } });
  // the frame, not the dialog: a <dialog> element itself may not go full screen
  $("v3d-full").hidden = !document.fullscreenEnabled;
  $("v3d-full").addEventListener("click", () => {
    if (document.fullscreenElement) document.exitFullscreen(); else $("v3d-frame").requestFullscreen().catch(() => v3dSay("전체 화면으로 바꾸지 못했습니다"));
  });
  document.addEventListener("fullscreenchange", () => {
    const on = !!document.fullscreenElement, b = $("v3d-full");
    b.setAttribute("aria-label", on ? "전체 화면 끝내기" : "전체 화면");
    b.title = b.getAttribute("aria-label");
  });
  $("v3d-run").addEventListener("click", () => { if (V3D_RUN) openRun(V3D_RUN); });
  $("v3d-png").addEventListener("click", v3dSave);
  $("v3d-link").addEventListener("click", v3dCopyLink);
  $("v3d-close").addEventListener("click", () => dlg.close());
  dlg.addEventListener("keydown", v3dKeys);
  $("v3d-thr").addEventListener("input", () => {
    const t = threshold();
    $("v3d-thr-v").textContent = t.toFixed(2);
    if (VIEWER && LIVE_RUN) { VIEWER.setThreshold(t); if (LIVE_LAST) showLive(LIVE_LAST); }
  });
  dlg.addEventListener("close", () => {
    stopLive();
    V3D_RUN = null;
    if (document.fullscreenElement) document.exitFullscreen();
    if (VIEWER) VIEWER.release();
    try { history.replaceState(history.state, "", $("lb").open ? lbAddress() : viewUrl()); } catch (e) { /* ignore */ }
  });
  const retheme = () => { if (VIEWER) VIEWER.theme(); };
  $("theme").addEventListener("click", retheme);
  if (window.matchMedia) window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", retheme);
}
