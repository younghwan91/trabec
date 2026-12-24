// trabec research dashboard: 3D 보기: the dialog around viewer3d.js.
// A classic script of the page, loaded in index.html's order; it shares app.js's helpers and state.
"use strict";

// ---- 3D 보기: a run's design.stl with its scene.json (viewer3d.js, loaded on first use) ---------
const LAYERS = ["loads", "supports", "uncertainty", "solid", "void", "heat"];  // viewer3d.js LAYERS
const V3D_VIEWS = [["iso", "등각"], ["front", "앞"], ["side", "옆"], ["top", "위"]];  // keys 1 to 4
let VIEWER = null, V3D_RUN = null, V3D_LAYER = null;
// The widths css/view3d.css has its phone layout for, and a phone on its side among them.
const V3D_SMALL = matchMedia("(max-width: 900px), (max-height: 500px)"), V3D_SIDE = matchMedia("(max-height: 500px) and (orientation: landscape)");
function v3dState(state) { $("v3d").dataset.state = state; }
// The layers on and drawn, on the dialog (data-layers, read by the tests) like on the stage.
function v3dLayers() {
  $("v3d").dataset.layers = VIEWER ? VIEWER.shown().join(",") : "";
  const n = VIEWER ? LAYERS.filter(k => VIEWER.has[k]).length : 0, on = VIEWER ? VIEWER.shown().length : 0, b = $("v3d-show");
  b.hidden = !n;
  fill(b, "표시 ", h("span", { class: "num" }, `${on}/${n}`));
  b.setAttribute("aria-label", `표시: ${n}개 가운데 ${on}개 켜짐`);
}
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
// Over whatever the reader came from: Back and X both lead there (ui.js layer()).
function v3dShow(address, again) {
  const dlg = $("v3d");
  V3D_LAYER = layer({ dialog: dlg, address, again, onclose: v3dClosed });
  dlg.focus();  // the window itself takes the focus: the arrow keys turn the part at once
}
function v3dClosed() {
  stopLive();
  V3D_RUN = null;
  if (document.fullscreenElement) document.exitFullscreen();
  if (VIEWER) VIEWER.release();
}
function v3dError(text) {
  if (VIEWER) VIEWER.message(text, "err");
  else $("v3d-stage").replaceChildren(h("div", { class: "v3d-msg err" }, text));
  v3dState("error");
}
async function ensureViewer() {
  if (VIEWER) return VIEWER;
  const mod = await import("./viewer3d.js");
  try { VIEWER = new mod.Viewer($("v3d-stage"), { hud: true, insets: v3dInsets, covers: v3dCovers, narrow: () => V3D_SMALL.matches, onview: v3dView, onspin: v3dSpin }); }
  catch (e) { throw new Error("3D 화면을 만들지 못했습니다. 이 브라우저에서 WebGL 을 쓸 수 없습니다."); }
  return VIEWER;
}
// The px each side's panels cover, for the viewer to fit the part into the rest.
function v3dInsets() {
  const f = $("v3d-frame").getBoundingClientRect(), box = id => $(id).getBoundingClientRect(), gap = 12;
  const side = box("v3d-side"), bottom = f.bottom - box("v3d-bottom").top + gap;
  if (V3D_SIDE.matches) return { top: gap, bottom, left: side.right - f.left + gap };
  if (V3D_SMALL.matches) return { top: box("v3d-head").bottom - f.top + gap, bottom };
  const lg = $("v3d-stage").querySelector(".v3d-legend"), l = lg ? lg.getBoundingClientRect() : { width: 0, height: 0 };
  return { top: 56, bottom, left: side.right - f.left + gap, right: l.height > 60 ? f.right - l.left + gap : 0 };
}
// What lies over the stage: no force label is drawn under these.
const v3dCovers = () => ["v3d-side", "v3d-head", "v3d-layers", "v3d-top", "v3d-cut-box", "v3d-bar"].map($).concat($("v3d-bottom").lastElementChild);
function v3dView(name) {  // the preset shown, or none once the reader turned the view
  const seg = $("v3d-presets").firstChild;
  if (seg) for (const b of seg.children) b.setAttribute("aria-checked", String(b.dataset.v === name));
}
function v3dSpin(on) {
  const b = $("v3d-spin");
  b.setAttribute("aria-pressed", String(on));
  fill(b, glyph(on ? "pause" : "play"));
}
// ---- the phone's layout ----
// The shape's facts in one line; the desk has them as v3d-run and v3d-more.
function v3dLine() {
  const r = LIVE_RUN ? null : V3D_RUN, j = r && jWords(r);
  $("v3d-line").textContent = [r && runName(r), j && "J/J0 " + j, $("v3d-size").textContent].filter(Boolean).map(t => t.replace(/ /g, "\u00a0")).join(" · ");
}
// [표시]: the layers folded into one button that says how many of them are drawn.
function v3dShowLayers(open) {
  $("v3d-frame").dataset.show = String(open);
  $("v3d-show").setAttribute("aria-expanded", String(open));
}
// What stands at the foot (the views, the cut) sets how high the legend, the scale and the layers lie.
function v3dFoot() {
  const f = $("v3d-frame"), top = $("v3d-bottom").getBoundingClientRect().top;
  if (!f.clientHeight) return;
  f.style.setProperty("--v3d-foot", Math.round(f.getBoundingClientRect().bottom - top + 8) + "px");
  if (V3D_SMALL.matches && VIEWER && VIEWER.home && !VIEWER.moved) VIEWER.resize();
}
function v3dMore() {
  const drawn = !$("v3d-reset").disabled, facts = [...$("v3d-foot").children].map(e => {
    const c = e.cloneNode(true);
    for (const x of c.querySelectorAll("[id]")) x.removeAttribute("id");
    return c;
  });
  toolSheet([
    drawn ? VIEWER.spinning ? ["pause", "그만 돌리기", () => VIEWER.spin(false)] : ["play", "천천히 돌리기", () => VIEWER.spin(true)] : null,
    drawn ? ["reset", "처음 시점으로, 단면 없이", () => $("v3d-reset").click()] : null,
    ["link", "이 시점의 링크 복사", v3dCopyLink],
    drawn ? ["camera", "그림으로 저장", v3dSave] : null,
  ], h("dl", { class: "v3d-facts" }, facts));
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
  $("v3d-more").open = false;
  $("v3d-run").hidden = $("v3d-go").hidden = $("v3d-show").hidden = true;
  v3dShowLayers(false);
  v3dLine();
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
  $("v3d-run").hidden = $("v3d-go").hidden = false;
  v3dLine();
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
  v3dShow("#3d=" + encodeURIComponent(r.id) + (layers ? "&layers=" + layers.join(",") : ""), () => open3d(r));
  let info;
  try {
    await ensureViewer();
    if (V3D_RUN !== r) return;  // closed, or another run opened, while the viewer loaded
    if (layers) VIEWER.setLayers(layers);
    // the address names the layers the viewer now shows (an earlier run's choice, or the link's)
    V3D_LAYER.address(viewHash(r));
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
    v3dLine();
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
// The section one cell further (d: +1 | -1), on the cells' own faces, counted from the part's edge lo.
// Without a known cell size a step is a hundredth of the part.
function v3dCutStep(at, lo, hi, cell, d) {
  const step = cell > 0 ? cell : (hi - lo) / 100, n = (at - lo) / step;
  return Math.min(hi, Math.max(lo, lo + step * (d > 0 ? Math.floor(n + 1e-6) + 1 : Math.ceil(n - 1e-6) - 1)));
}
const v3dCell = () => { const g = VIEWER.live && VIEWER.live.grid; return g ? g.h_mm : V3D_RUN && V3D_RUN.h_mm || 0; };
function v3dCutBy(d) {
  const cut = VIEWER.cut, box = VIEWER.partBox();
  if (cut) v3dCutSet({ ...cut, at: v3dCutStep(cut.at, box.min.getComponent(cut.axis), box.max.getComponent(cut.axis), v3dCell(), d) });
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
  const cell = v3dCell(), far = cell ? `한 칸(${v3dMm(cell)} mm)` : "조금";
  for (const [id, word, end] of [["v3d-cut-less", "앞으로", lo], ["v3d-cut-more", "뒤로", hi]]) {
    $(id).title = `${far} ${word}`;
    $(id).setAttribute("aria-label", `단면을 ${far} ${word}`);
    $(id).setAttribute("aria-disabled", String(Math.abs(cut.at - end) < 1e-6));
  }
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
    if (!blob) { toast("그림을 만들지 못했습니다. 다시 눌러 주세요."); return; }
    const url = URL.createObjectURL(blob), a = h("a", { href: url, download: name });
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
    toast("그림을 저장했습니다");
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
  }
  toast(ok ? "링크를 복사했습니다" : "복사하지 못했습니다. 주소창의 주소를 쓰세요.");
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

// "#3d=<run id>", for ui.js layerAddress: null while the run list is still loading. A link opens the
// run's drawer first, so closing the shape leads to its run; Forward and a reload have their own drawer.
function v3dFromAddress(hash) {
  if (!D.runs || !Array.isArray(D.runs.runs)) return null;
  const v = parseViewHash(hash), r = v && D.runs.runs.find(x => runIds(x).includes(v.id));
  if (!r) { v3dGone(v ? v.id : null); return false; }
  if (r.design) {
    if (!(HIST.adopt && HIST.adopt.k)) openRun(r);
    open3d(r, v.layers, v);
    return true;
  }
  openRun(r);
  $("drawer-body").prepend(h("p", { class: "v3d-none", role: "status" }, "이 실행은 3D로 볼 형상을 남기지 않았습니다."));
  return true;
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
      if (V3D_RUN && !LIVE_RUN) V3D_LAYER.address(viewHash(V3D_RUN));
    });
  }
  $("v3d-presets").append(segmented("시점", V3D_VIEWS, "iso", v => VIEWER && VIEWER.fit(v)));
  [...$("v3d-presets").firstChild.children].forEach((b, i) => { b.title = `${b.textContent} (${i + 1})`; });
  $("v3d-cut-axis").append(segmented("자르는 방향", [["0", "x"], ["1", "y"], ["2", "z"]], "0", v => v3dCutOn(Number(v))));
  $("v3d-cut").addEventListener("click", () => {
    const folded = $("v3d-frame").dataset.show === "true";  // the layers lie over the section's slider: back to it first
    v3dShowLayers(false);
    if (!VIEWER.cut) v3dCutOn(); else if (!folded) v3dCutSet(null);
  });
  $("v3d-cut-less").addEventListener("click", () => v3dCutBy(-1));
  $("v3d-cut-more").addEventListener("click", () => v3dCutBy(1));
  $("v3d-cut-at").addEventListener("input", e => { if (VIEWER.cut) v3dCutSet({ ...VIEWER.cut, at: Number(e.target.value) }); });
  $("v3d-cut-flip").addEventListener("click", () => { if (VIEWER.cut) v3dCutSet({ ...VIEWER.cut, keep: -VIEWER.cut.keep }); });
  v3dSpin(false);
  $("v3d-spin").addEventListener("click", () => VIEWER && VIEWER.spin(!VIEWER.spinning));
  $("v3d-reset").addEventListener("click", () => { if (VIEWER) { VIEWER.reset(); v3dCutShow(null); } });
  // the frame, not the dialog: a <dialog> element itself may not go full screen
  $("v3d-full").hidden = !document.fullscreenEnabled;
  $("v3d-full").addEventListener("click", () => {
    if (document.fullscreenElement) document.exitFullscreen(); else $("v3d-frame").requestFullscreen().catch(() => toast("전체 화면으로 바꾸지 못했습니다"));
  });
  document.addEventListener("fullscreenchange", () => {
    const on = !!document.fullscreenElement, b = $("v3d-full");
    b.setAttribute("aria-label", on ? "전체 화면 끝내기" : "전체 화면");
    b.title = b.getAttribute("aria-label");
  });
  for (const id of ["v3d-run", "v3d-go"]) $(id).addEventListener("click", () => { if (V3D_RUN) openRun(V3D_RUN); });
  $("v3d-show").addEventListener("click", () => v3dShowLayers($("v3d-frame").dataset.show !== "true"));
  $("v3d-etc").addEventListener("click", v3dMore);
  V3D_SIDE.addEventListener("change", () => v3dShowLayers(false));
  const foot = new ResizeObserver(v3dFoot);
  for (const id of ["v3d-bottom", "v3d-head"]) foot.observe($(id));
  $("v3d-png").addEventListener("click", v3dSave);
  $("v3d-link").addEventListener("click", v3dCopyLink);
  $("v3d-close").addEventListener("click", () => V3D_LAYER.close());
  dlg.addEventListener("keydown", v3dKeys);
  $("v3d-thr").addEventListener("input", () => {
    const t = threshold();
    $("v3d-thr-v").textContent = t.toFixed(2);
    if (VIEWER && LIVE_RUN) { VIEWER.setThreshold(t); if (LIVE_LAST) showLive(LIVE_LAST); }
  });
  layerAddress(/^#3d=/, v3dFromAddress);
  layerAddress(/^#live=/, liveFromAddress);
  addEventListener("viewentry", () => { if ($("v3d-gone")) $("v3d-gone").remove(); });
  const retheme = () => { if (VIEWER) VIEWER.theme(); };
  $("theme").addEventListener("click", retheme);
  if (window.matchMedia) window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", retheme);
}
