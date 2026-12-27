// trabec research dashboard: 3D 보기: the dialog around viewer3d.js.
// A classic script of the page, loaded in index.html's order; it shares app.js's helpers and state.
"use strict";

// ---- 3D 보기: a run's design.stl with its scene.json (viewer3d.js, loaded on first use) ---------
const LAYERS = ["loads", "supports", "uncertainty", "solid", "void", "heat"];  // viewer3d.js LAYERS
const V3D_VIEWS = [["iso", "등각"], ["front", "앞"], ["side", "옆"], ["top", "위"]];  // keys 1 to 4
let VIEWER = null, V3D_RUN = null, V3D_LAYER = null;
// The widths css/view3d.css has its phone layout for, and a phone on its side among them.
// V3D_TINY is a desk at 400 % zoom: the picture keeps the upper half and the rest scrolls under it.
const V3D_SMALL = matchMedia("(max-width: 900px), (max-height: 500px)"), V3D_SIDE = matchMedia("(min-width: 561px) and (max-height: 500px) and (orientation: landscape)");
const V3D_TINY = matchMedia("(max-width: 560px) and (max-height: 500px) and (orientation: landscape)");
function v3dState(state) { $("v3d").dataset.state = state; }
// Whose shape this is and what it is worth: title (problem and h), dir (the run's folder) and marks (the
// badges). The heading, the saved picture and the names of the dialog and the canvas all have their words
// from here, so a shape that is no result is one for the ear, too.
let V3D_WHO = { title: "", dir: "", marks: [] }, V3D_WORDS = "";  // V3D_WORDS: what is drawn (viewer3d.js describe)
function v3dName(who, words = "") {
  const name = [who.title, who.dir, ...who.marks.map(m => m.textContent)].filter(Boolean).join(", ").replace(/\u00a0/g, " ");
  return [name, words].filter(Boolean).join(". ");
}
function v3dWho(title, dir, marks) {
  V3D_WHO = { title, dir, marks };
  const head = $("v3d-title");
  fill(head, v3dBits(title.split(" ·\u00a0")));
  head.title = title;  // in one piece, with the dot that a new line leaves out
  $("v3d-badges").replaceChildren(...marks);
  v3dLine();
  if (VIEWER) VIEWER.called(v3dName(V3D_WHO));
  v3dNamed();
}
function v3dNamed(words = V3D_WORDS) {
  V3D_WORDS = words;
  $("v3d").setAttribute("aria-label", v3dName(V3D_WHO, words) || "3D 보기");
}
// The layers on and drawn, on the dialog (data-layers, read by the tests) like on the stage.
function v3dLayers() {
  $("v3d").dataset.layers = VIEWER ? VIEWER.shown().join(",") : "";
  const n = VIEWER ? LAYERS.filter(k => VIEWER.has[k]).length : 0, on = VIEWER ? VIEWER.shown().length : 0, b = $("v3d-show");
  b.hidden = !n;
  fill(b, "표시 ", h("span", { class: "num" }, `${on}/${n}`));
  b.setAttribute("aria-label", `표시: ${n}개 가운데 ${on}개 켜짐`);
}
// The reader's own choice of layers, kept like the theme: {layer: on} for those they switched. A link that names
// layers shows its own and leaves the choice as it is.
const V3D_FIRST = { loads: true, supports: true, uncertainty: true, solid: false, void: false, heat: true };
function v3dChosen(kept) {
  const own = kept && typeof kept === "object" ? kept : {};
  return LAYERS.filter(k => typeof own[k] === "boolean" ? own[k] : V3D_FIRST[k]);
}
let V3D_NAMED = { layers: null };  // the layers a link named for the open view, as the reader has them now
const v3dChoose = () => VIEWER.setLayers(v3dChosen(pref("v3d.layers", {})));
// "#3d=<run id>&layers=<a,b>&cam=<azimuth>,<elevation>,<zoom>[,<x>,<y>]&cut=<x|y|z><+|-><mm>": the run id
// (encoded, so a "&" in it is %26); what the address does not name is null. The page's own address
// carries the layers; [링크 복사] adds the camera (viewer3d.js pose) and the section.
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
  return { id, layers, cam: more.cam && [3, 5].includes(cam.length) && cam.every(Number.isFinite) && cam[2] > 0 ? cam : null,
    cut: cut ? { axis: "xyz".indexOf(cut[1]), keep: cut[2] === "+" ? 1 : -1, at: Number(cut[3]) } : null };
}
function viewHash(r) {
  return "#3d=" + encodeURIComponent(r.id) + (VIEWER ? "&layers=" + LAYERS.filter(k => VIEWER.layers[k]).join(",") : "");
}
function v3dShareHash(base, pose, cut) {
  const slid = pose.slice(3).map(v => Number(v.toFixed(3)));  // from where the first view has the part
  return base + "&cam=" + [pose[0].toFixed(1), pose[1].toFixed(1), pose[2].toFixed(3), ...(slid.some(Boolean) ? slid : [])].join(",")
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
  v3dFine();
  stopLive();
  V3D_RUN = V3D_INFO = V3D_MISSED = null;
  if (document.fullscreenElement) document.exitFullscreen();
  if (VIEWER) { VIEWER.release(); v3dChoose(); }  // a link's layers go with it
}
// ---- when the shape does not come ----
// V3D_FAIL: what could not be shown, while the view is open: {e: a Trouble (viewer3d.js), again(): once more, shape:
// whether the shape itself is missing, timer}. What the server may still give is asked for again every 30 s and when
// it is back; the reader may ask at any time. A picture of the run stands in for its shape.
let V3D_FAIL = null;
onServerBack(() => { if (V3D_FAIL && V3D_FAIL.e.why === "down") V3D_FAIL.again(); });
function v3dFine() {  // nothing is missing (any more)
  if (V3D_FAIL) clearTimeout(V3D_FAIL.timer);
  V3D_FAIL = null;
  const pic = $("v3d-instead");
  if (pic) pic.remove();
}
function v3dSays(text, acts, raw) {  // the stage's one message, also before there is a viewer
  if (VIEWER) VIEWER.message(text, "err", acts, raw);
  else {
    $("v3d-stage").querySelectorAll(".v3d-msg").forEach(m => m.remove());
    $("v3d-stage").append(h("div", { class: "v3d-msg err", title: raw || null }, text, acts));
  }
}
function v3dFailed(e, again, { shape = true, lead = "" } = {}) {
  const first = !V3D_FAIL, had = V3D_FAIL && V3D_FAIL.shape === shape;
  if (V3D_FAIL) clearTimeout(V3D_FAIL.timer);
  const text = lead + ((e && e.message) || String(e)), auto = e.why === "down", run = V3D_RUN;
  const once = () => { if (V3D_FAIL && V3D_RUN === run) again(); };
  V3D_FAIL = { e, again: once, shape, timer: auto ? setTimeout(once, REFRESH_MS) : 0 };
  const more = shape && v3dHasPicture() ? "" : e.why === "gl" ? "브라우저 설정에서 하드웨어 가속을 켠 뒤 다시 여세요." : "";
  const act = ["gl", "size"].includes(e.why) ? [] : [btn("다시 시도", () => { $("v3d").focus({ preventScroll: true }); saidForget(); once(); }, { "data-f": "again" })];
  keepFocus($("v3d"), () => v3dSays([text, auto ? RETRY_KO : more].filter(Boolean).join(" "), act, e.raw), () => $("v3d"));
  if (shape) { v3dState("error"); v3dInstead(); }
  if (first || !had) said(text);
}
const v3dHasPicture = () => !!(V3D_RUN && !LIVE_RUN && galleryOfRun(V3D_RUN));
// The run's own picture on the stage, with its own mark, in the room the panels leave.
function v3dInstead() {
  if (!V3D_FAIL || !V3D_FAIL.shape || !v3dHasPicture()) return;
  const e = galleryOfRun(V3D_RUN), old = $("v3d-instead");
  if (old && old.dataset.id === e.m.url) return;
  if (old) old.remove();  // the picture was written again
  $("v3d-stage").prepend(h("div", { id: "v3d-instead", class: "v3d-instead", "data-id": e.m.url },
    h("div", { class: "pic full" }, galleryPlate(e.m, { eager: true, attrs: { alt: galleryName(e) } })),
    h("p", null, "3D 대신 보여 주는 이 실행의 그림입니다. ", trabecVer.chipFor(e.m))));
  v3dInsteadFit();
}
function v3dInsteadFit() {
  const pic = $("v3d-instead"), msg = $("v3d-stage").querySelector(".v3d-msg");
  if (!pic) return;
  const { top = 12, right = 12, bottom = 12, left = 12 } = v3dInsets(), f = $("v3d-stage").getBoundingClientRect(), m = msg && msg.getBoundingClientRect();
  Object.assign(pic.style, { top: top + "px", left: left + "px", right: Math.max(12, right) + "px", bottom: Math.max(bottom, m && m.height ? f.bottom - m.top + 12 : 0) + "px" });
}
addEventListener("medialist", v3dInstead);  // a link may open the shape before the library is here
// The run's files changed on the disk, or its record: what is open follows (media.js tells it with each answer).
addEventListener("fileschanged", () => { v3dFollow(); });
// The library in one go: the browser would find each file only in the one before it. Nothing of it is asked for
// before a press asks for 3D.
const V3D_PARTS = ["viewer3d.js", "scene-geom.js", "live-geom.js", "viewer-words.js", "vendor/three/three.module.js", "vendor/three/three.core.js", "vendor/three/addons/STLLoader.js", "vendor/three/addons/OrbitControls.js"];
function v3dLibrary() {
  if (VIEWER || document.querySelector("link[data-v3d]")) return;
  document.head.append(...V3D_PARTS.map(href => h("link", { rel: "modulepreload", href, "data-v3d": "" })));
}
async function ensureViewer() {
  if (VIEWER) return VIEWER;
  v3dLibrary();
  let mod;
  try { mod = await import("./viewer3d.js"); }
  catch (e) {  // the browser does not say why: the server does
    const status = await fetch("./viewer3d.js", { method: "HEAD", cache: "no-store", signal: AbortSignal.timeout(10000) }).then(r => r.status, () => 0);
    const why = !status || status === 502 || status === 504 ? "서버가 응답하지 않습니다." : status >= 400 ? `서버가 오류로 답했습니다(HTTP ${status}).` : "";
    throw Object.assign(new Error(["3D 화면을 불러오지 못했습니다.", why].filter(Boolean).join(" ")), { why: "down", raw: (e && e.message) || String(e) });
  }
  if (VIEWER) return VIEWER;  // opened twice while it loaded
  const viewer = new mod.Viewer($("v3d-stage"), { hud: true, brief: true, insets: v3dInsets, covers: v3dCovers, narrow: () => V3D_SMALL.matches, onview: v3dView, onspin: v3dSpin, onwords: v3dNamed, onlost: v3dLost,
    oninks: inks => { for (const [k, c] of Object.entries(inks)) $("v3d-" + k).style.setProperty("--k", c); } });
  $("v3d-stage").querySelectorAll(".v3d-msg").forEach(m => { if (m !== viewer.msg) m.remove(); });  // what was said before there was one
  VIEWER = viewer;
  v3dChoose();
  VIEWER.called(v3dName(V3D_WHO));
  v3dOrder();
  return VIEWER;
}
// The graphics were lost under the shape, or are back: the tools go and come with it.
function v3dLost(on) {
  if (!$("v3d").open || !VIEWER || !VIEWER.home) return;
  $("v3d").dataset.graphics = on ? "lost" : "";
  v3dTools(!on && !!(VIEWER.groups.shape || VIEWER.groups.live));
  if (on) said("3D 그래픽이 끊겼습니다."); else said("형상을 다시 그렸습니다.");
}
// The px each side's panels cover, for the viewer to fit the part into the rest. The legend has its column while a
// shape has conditions, whatever is switched on, so no layer moves the part; folded by hand it gives the room back,
// except to a link (plain), which opens with the legend open.
function v3dInsets(plain = false) {
  const f = $("v3d-frame").getBoundingClientRect(), box = id => $(id).getBoundingClientRect(), gap = 12;
  if (V3D_TINY.matches) return { top: gap, bottom: gap };  // nothing lies over the picture
  const side = box("v3d-side"), bottom = f.bottom - box("v3d-bottom").top + gap;
  if (V3D_SIDE.matches) return { top: gap, bottom, left: side.right - f.left + gap };
  if (V3D_SMALL.matches) return { top: box("v3d-head").bottom - f.top + gap, bottom };
  const key = VIEWER && VIEWER.sceneDoc && (plain || !VIEWER.legendEl.classList.contains("shut"));
  return { top: 56, bottom, left: side.right - f.left + gap, right: key ? V3D_KEY + gap : 0 };
}
const V3D_KEY = 280;  // css/view3d.css: the legend's width and its distance from the edge
// What lies over the stage: no force label is drawn under these.
const v3dCovers = () => V3D_TINY.matches ? ["v3d-top", "v3d-badges", "v3d-live-badge"].map($) : ["v3d-side", "v3d-head", "v3d-layers", "v3d-top", "v3d-cut-box", "v3d-bar"].map($).concat($("v3d-bottom").firstElementChild);
function v3dView(name) {  // the preset shown, or none once the reader turned the view
  if (VIEWER && !VIEWER.cut && !$("v3d-cut-box").hidden) v3dCutShow(null);  // 0 on the picture took the section away
  const seg = $("v3d-presets").firstChild;
  if (!seg) return;
  for (const b of seg.children) {
    b.setAttribute("aria-checked", String(b.dataset.v === name));
    if (name) b.tabIndex = b.dataset.v === name ? 0 : -1;
  }
}
function v3dSpin(on) {
  const b = $("v3d-spin");
  b.setAttribute("aria-pressed", String(on));
  fill(b, glyph(on ? "pause" : "play"));
}
// ---- the phone's layout ----
// Words in a row with a dot between two, and none where a line begins (css/view3d.css .bit).
const v3dBits = words => words.map((w, i) => h("span", { class: "bit" }, i ? h("span", { class: "dot" }, " · ") : null, w));
// The shape's facts: its run's folder (at the desk a line of its own), J/J0 with the volume it was reached with, its size.
function v3dLine() {
  const r = LIVE_RUN ? null : V3D_RUN, j = r && jWords(r), size = $("v3d-size").textContent;
  const who = [r && V3D_WHO.dir, j && h("span", { class: "j" }, "J/J0\u00a0" + j), j && runVolumeTold(r)].filter(Boolean);
  fill($("v3d-who"), v3dBits(who));
  $("v3d-size").parentElement.hidden = !size;
  $("v3d-line").hidden = !who.length && !size;
}
function v3dSized(text) {
  $("v3d-size").textContent = text.replace(/ /g, "\u00a0");
  $("v3d-line").title = text ? "가로(x) × 세로(y) × 높이(z)" : "";
  v3dLine();
}
// The Tab key walks what stands on the page: where a layout puts the legend or the layers elsewhere, they
// move in the document, too. A desk: views, section, layers, legend. A phone: the legend lies on the
// picture, and the layers unfold from [표시].
function v3dOrder() {
  const small = V3D_SMALL.matches && !V3D_TINY.matches, live = $("v3d").dataset.mode === "live";
  v3dPut($("v3d-layers"), small && (live || !V3D_SIDE.matches) ? $("v3d-show") : $("v3d-head"));
  if (VIEWER) v3dPut(VIEWER.legendEl, small ? VIEWER.renderer.domElement : $("v3d-layers"));
}
function v3dPut(el, before) {  // right after `before`; the focus stays where it is
  if (before.nextElementSibling === el) return;
  const at = el.contains(document.activeElement) ? document.activeElement : null;
  before.after(el);
  if (at) at.focus({ preventScroll: true });
}
// [표시]: the layers folded into one button that says how many of them are drawn.
function v3dShowLayers(open) {
  $("v3d-frame").dataset.show = String(open);
  $("v3d-show").setAttribute("aria-expanded", String(open));
  v3dCutSays();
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
    b.title = refused ? `셀이 ${refused.toLocaleString("ko-KR")}개로 너무 많아 그리지 않았습니다.` : "";
  }
  v3dLayers();
}
// The dialog's parts that belong to one run, before that run is read.
function v3dBlank(title, dir, marks) {
  const dlg = $("v3d");
  v3dFine();
  v3dState("loading");
  dlg.dataset.scene = "";
  dlg.dataset.layers = "";
  V3D_WORDS = "";
  v3dWho(title, dir, marks);
  v3dSized("");
  $("v3d-more").open = false;
  $("v3d-run").hidden = $("v3d-go").hidden = $("v3d-show").hidden = true;
  v3dShowLayers(false);
  v3dOrder();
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
// The mark of a run's own state (key: a key of media.js VER). A failed or refused run left no status about its
// shape, so its tooltip is the drawer's sentence (run-detail.js runSay), not the gallery's for a written one.
function verChipOf(r, key, small) {
  const chip = verChip(key, small);
  if (["failed", "refused"].includes(runVerdict(r))) chip.title = runSay(r);
  return chip;
}
// The run as the newest answer has it: a button may have been drawn from an older one.
const v3dNow = r => (D.runs && D.runs.runs || []).find(x => runIds(x).includes(r.id)) || r;
// What the run's records say about the shape, good or bad (notResult: null for a result or a flagged run).
function v3dMarks(r) {
  const nr = notResult(r), flags = flagBadges(r);
  return [nr ? verChipOf(r, nr) : flags.length ? null : verChip("fem"), ...runOthers(r), ...flags].filter(Boolean);
}
const v3dFile = r => [["형상", h("span", { class: "mono" }, `${r.root}/${r.design.path}`)], ["크기", isNum(r.design.bytes) ? (r.design.bytes / 1e6).toFixed(2) + " MB" : "—"]];
async function open3d(run, layers = null, at = null) {  // layers: the ones to switch on (from the address), else the reader's own; at: its {cam, cut}
  stopLive();
  if (VIEWER && !layers) v3dChoose();
  const named = V3D_NAMED = { layers };
  const r = V3D_RUN = { ...v3dNow(run) };  // its own copy: v3dFollow brings it up to date, and only this opening has it
  v3dBlank(runTitle(r), runName(r), v3dMarks(r));
  $("v3d-run").hidden = $("v3d-go").hidden = false;  // the run's numbers, over the view
  v3dFacts(v3dFile(r));
  v3dShow("#3d=" + encodeURIComponent(r.id) + (layers ? "&layers=" + layers.join(",") : ""), () => open3d(r, named.layers));
  await v3dRead(r, layers, at);
}
// The first opening: the library, the shape and the conditions are asked for at once, so the request is made here,
// not in the library (viewer3d.js ask).
function v3dAsk(url) {
  const stop = new AbortController(), answer = fetch(url, { signal: stop.signal });
  answer.catch(() => { /* whoever reads it hears of it */ });
  return { answer, stop };
}
function v3dWaits(words) {  // before there is a viewer to say it
  $("v3d-stage").querySelectorAll(".v3d-msg").forEach(m => m.remove());
  $("v3d-stage").append(h("div", { class: "v3d-msg" }, words));
}
let V3D_READING = null;  // the run whose files are being read
async function v3dRead(r, layers, at) {
  const mine = () => V3D_RUN === r && !LIVE_RUN, failing = !!V3D_FAIL;
  V3D_READING = r;
  try { await v3dReads(r, layers, at, mine, failing); } finally { if (V3D_READING === r) V3D_READING = null; }
  if (mine()) v3dFollow();  // written again while it was read
}
// What is known of the files on the stage: the last info of the viewer (viewer3d.js load, addScene, follow).
let V3D_INFO = null;
const v3dCounted = info => [info.stl ? ["삼각형", h("span", { class: "num" }, `${info.stl.triangles.toLocaleString("ko-KR")}개`)] : null,
  ["조건", info.scene ? "scene.json" : info.sceneError ? "읽지 못함" : "기록 없음"],
  info.scene && (info.scene.credits || []).length ? ["출처", info.scene.credits.join(" · ")] : null];  // a phone has no room for it on the stage
function v3dScened(r, info) {  // the conditions came or did not: with a shape that is drawn either way
  V3D_INFO = info;
  setLayerButtons(info);
  v3dFacts([...v3dFile(r), ...v3dCounted(info)]);
  $("v3d").dataset.scene = info.scene ? "drawn" : info.sceneError ? "error" : "none";
  v3dFine();
  if (!info.sceneError) return;
  v3dFailed({ message: info.sceneError, why: info.sceneWhy, raw: info.sceneRaw }, async () => {
    const again = await VIEWER.addScene(r);
    if (V3D_RUN === r && !LIVE_RUN && again) v3dScened(r, { ...V3D_INFO, ...again });
  }, { shape: false, lead: "조건을 그리지 못했습니다: " });
}
async function v3dReads(r, layers, at, mine, failing) {
  let info, asked = {}, slow = 0;
  if (failing) v3dSays("설계 형상을 다시 불러오는 중입니다.", []);
  try {
    if (!VIEWER) {
      if (!r.design.too_large) asked = { design: v3dAsk(r.design.url), scene: r.scene ? v3dAsk(r.scene.url) : null };
      if (!failing) {
        v3dWaits("설계 형상을 불러오는 중입니다…");
        slow = setTimeout(() => { if (mine() && !VIEWER) v3dWaits("3D 화면과 설계 형상을 불러오는 중입니다. 평소보다 오래 걸립니다."); }, WAIT_LONG_MS);
      }
    }
    try { await ensureViewer(); if (!mine()) throw null; }  // null: closed, or another run opened, while the viewer loaded
    catch (e) { for (const a of Object.values(asked)) if (a) a.stop.abort(); if (!e) return; throw e; } finally { clearTimeout(slow); }
    if (layers) VIEWER.setLayers(layers);
    // the address names the layers the viewer now shows (an earlier run's choice, or the link's)
    V3D_LAYER.address(viewHash(r));
    info = await VIEWER.load(r, asked);
  } catch (e) {
    if (mine()) v3dFailed(e, () => v3dRead(r, layers, at));
    return;
  }
  if (!mine() || !info) return;  // another run was opened meanwhile
  v3dScened(r, info);
  if (info.stl) {
    v3dSized(v3dSize(info.stl.size));
    v3dTools(true);
    VIEWER.resize();  // the panels have their words now: fit the part into the room they leave
    if (at && at.cut) v3dCutSet(v3dCutIn(at.cut));
    if (at && at.cam) VIEWER.setPose(at.cam);
    if (failing) said("설계 형상을 그렸습니다.");
    if (document.activeElement === document.body) $("v3d").focus({ preventScroll: true });  // [다시 시도] went away under it
  } else {  // too large for the page: the viewer has said so
    V3D_FAIL = { e: { why: "size" }, again: () => {}, shape: true, timer: 0 };
    v3dInstead();
  }
  v3dState(info.stl ? "ready" : "refused");
}
// The open view after an answer of the server: the shape, the conditions and the words are those of the run as it is
// recorded now. A file written again takes the place of the old one when it is here, together with its words; until
// then both are the old ones. The camera, the section, the layers and the focus stay. `again`: a new try of what failed.
const v3dUrls = r => [r.design.url, r.scene ? r.scene.url : null].join(" ");
let V3D_MISSED = null;  // the files (v3dUrls) that did not come in the place of the old ones
async function v3dFollow(again = false) {
  const r = V3D_RUN;
  if (!r || LIVE_RUN || !D.runs || V3D_READING) return;
  const now = v3dNow(r), mine = () => V3D_RUN === r && !LIVE_RUN;
  if (now === r || !now.design || JSON.stringify(now) === JSON.stringify(r)) return;
  const words = () => {
    for (const k of Object.keys(r)) delete r[k];
    Object.assign(r, now);
    const name = [runTitle(r), runName(r)], marks = v3dMarks(r), had = V3D_WHO;
    if (name.join() !== [had.title, had.dir].join() || marks.length !== had.marks.length || marks.some((m, i) => !m.isEqualNode(had.marks[i]))) v3dWho(...name, marks); else v3dLine();
  };
  if (v3dUrls(now) === v3dUrls(r)) { words(); return; }
  if (VIEWER && VIEWER.lost) return;  // nothing stands there now: with the next answer
  if (!VIEWER || !VIEWER.groups.shape || now.design.too_large) {  // no old shape to keep: read as at the first opening
    words();
    v3dState("loading");
    await v3dRead(r, null, null);
    return;
  }
  if (!again && V3D_MISSED === v3dUrls(now)) return;  // its own timer asks for it
  V3D_READING = r;
  let info;
  try { info = await VIEWER.follow(now); }
  catch (e) {
    if (!mine()) return;
    V3D_MISSED = v3dUrls(now);
    v3dFailed(e, () => v3dFollow(true), { shape: false, lead: "설계 파일이 새로 쓰였습니다. 지금 보이는 것은 그 전의 형상입니다. " });
    return;
  } finally { if (V3D_READING === r) V3D_READING = null; }
  if (!mine() || !info) return;
  V3D_MISSED = null;
  words();
  if (info.shape) v3dSized(v3dSize(info.stl.size));
  if (VIEWER.cut) v3dCutShow(VIEWER.cut);
  const { stl, shape, conditions, ...scene } = info, what = shape ? "설계 파일이 새로 쓰여 형상을 바꿔 그렸습니다." : "조건 기록이 새로 쓰여 다시 그렸습니다.";
  v3dScened(r, { ...V3D_INFO, ...(shape ? { stl } : null), ...(conditions ? scene : null) });
  if (!V3D_FAIL) VIEWER.message(what, "note");
  if (document.activeElement === document.body) $("v3d").focus({ preventScroll: true });  // a row of the old legend, or [다시 시도]
  said(what);
  v3dFollow();  // and once more meanwhile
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
// The button says whether the section's own controls stand open; [표시] on a phone lies over them.
function v3dCutSays() { $("v3d-cut").setAttribute("aria-expanded", String(!$("v3d-cut-box").hidden && $("v3d-frame").dataset.show !== "true")); }
function v3dCutShow(cut) {
  $("v3d-cut-box").hidden = !cut;
  v3dCutSays();
  if (!cut) return;
  const seg = $("v3d-cut-axis").firstChild, at = $("v3d-cut-at"), box = VIEWER.partBox();
  for (const b of seg.children) { const on = b.dataset.v === String(cut.axis); b.setAttribute("aria-checked", String(on)); b.tabIndex = on ? 0 : -1; }
  const lo = box.min.getComponent(cut.axis), hi = box.max.getComponent(cut.axis);
  at.min = "0"; at.max = String(hi - lo); at.step = String((hi - lo) / 200);  // mm from the part's own edge, as the words beside it
  slideTo(at, cut.at - lo);
  const cell = v3dCell(), far = cell ? `한 셀(${v3dMm(cell)} mm)` : "조금";
  for (const [id, word, end] of [["v3d-cut-less", "앞으로", lo], ["v3d-cut-more", "뒤로", hi]]) {
    $(id).title = `${far} ${word}`;
    $(id).setAttribute("aria-label", `단면을 ${far} ${word}`);
    $(id).setAttribute("aria-disabled", String(Math.abs(cut.at - end) < 1e-6));
  }
  $("v3d-cut-v").textContent = v3dMm(cut.at - lo) + "\u00a0mm";  // from the part's own edge
  at.setAttribute("aria-valuetext", `${"xyz"[cut.axis]} 방향 ${v3dMm(cut.at - lo)} mm, 전체 ${v3dMm(hi - lo)} mm`);
}

// ---- what leaves the page: a picture, a link --------------------------------------------------------
// The view as a PNG with the same words as on the page (V3D_WHO), every badge among them: a shape that is
// no result says so in the picture too, wherever the picture goes.
function v3dPicture() {
  const ratio = 2, c = VIEWER.picture(ratio), x = c.getContext("2d"), cs = getComputedStyle($("v3d")), w = c.width / ratio;
  x.textBaseline = "alphabetic";
  x.fillStyle = cs.color;
  x.font = `${getComputedStyle($("v3d-head").querySelector("b")).fontWeight} 20px ${cs.fontFamily}`;
  x.fillText(V3D_WHO.title, 20, 36, w - 40);
  let left = 20;
  for (const b of V3D_WHO.marks) {
    const s = getComputedStyle(b), text = b.textContent;
    x.font = `${s.fontWeight} 13px ${cs.fontFamily}`;
    const bw = x.measureText(text).width + 16;
    x.fillStyle = s.backgroundColor; x.fillRect(left, 48, bw, 24);
    x.strokeStyle = s.borderTopWidth === "0px" ? s.backgroundColor : s.borderTopColor; x.lineWidth = 1; x.strokeRect(left + 0.5, 48.5, bw - 1, 23);
    x.fillStyle = s.color; x.fillText(text, left + 8, 65);
    left += bw + 8;
  }
  x.fillStyle = getComputedStyle($("v3d-line")).color;
  x.font = `400 13px ${cs.fontFamily}`;
  if (left > 20) left += 4;
  x.fillText([V3D_WHO.dir, $("v3d-size").textContent].filter(Boolean).join(" · "), left, 65, w - left - 20);
  return c;
}
function v3dSave() {
  const name = ([V3D_WHO.title, V3D_WHO.dir].filter(Boolean).join(" ").replace(/[^\p{L}\p{N}._-]+/gu, "-").replace(/^-+|-+$/g, "") || "trabec") + ".png";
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
// The keys work wherever the focus is in the view; a slider and a choice keep their own arrows (palette.js).
const V3D_TURN = ["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"];
const v3dPress = key => { if (VIEWER && !$("v3d-reset").disabled) VIEWER.press(key); };
command({ id: "v3d.turn", label: "돌리기", layer: "v3d", key: V3D_TURN, run: v3dPress });
command({ id: "v3d.zoom", label: "확대, 축소", layer: "v3d", key: ["+", "-"], run: v3dPress });
command({ id: "v3d.views", label: V3D_VIEWS.map(v => v[1]).join(", "), layer: "v3d", key: V3D_VIEWS.map((_, i) => String(i + 1)),
  run: key => { if (!$("v3d-reset").disabled) VIEWER.fit(V3D_VIEWS[key - 1][0]); } });
command({ id: "v3d.reset", label: "처음 시점으로, 단면 없이", layer: "v3d", key: "0", run: v3dPress });
command({ id: "v3d.legend", label: "범례 항목 옮겨 가기", layer: "v3d", key: ["ArrowUp", "ArrowDown", "Home", "End"] });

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
  const old = $("v3d-gone"), line = h("div", { id: "v3d-gone", class: "v3d-gone" },
    h("p", null, id ? [h("b", null, id), " 실행을 찾지 못했습니다. 지워졌거나 옮겨졌을 수 있습니다."] : "링크의 주소를 읽지 못했습니다. 링크를 다시 복사해 주세요."),
    closeButton(() => {
      line.remove();
      const box = $("view-runs").querySelector(".search input");  // the list this note stood over
      if (box) box.focus({ preventScroll: true });
    }, { title: "닫기" }));
  if (old) old.remove();
  $("view-runs").prepend(line);
  said(line.querySelector("p").textContent);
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
      setPref("v3d.layers", { ...pref("v3d.layers", {}), [k]: on });
      if (V3D_NAMED.layers) V3D_NAMED.layers = LAYERS.filter(x => VIEWER.layers[x]);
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
  $("v3d-cut-at").addEventListener("input", e => { if (VIEWER.cut) v3dCutSet({ ...VIEWER.cut, at: VIEWER.partBox().min.getComponent(VIEWER.cut.axis) + Number(e.target.value) }); });
  $("v3d-cut-flip").addEventListener("click", () => { if (VIEWER.cut) v3dCutSet({ ...VIEWER.cut, keep: -VIEWER.cut.keep }); });
  fill($("v3d-run"), "실행 기록", chevron());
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
  for (const m of [V3D_SMALL, V3D_SIDE, V3D_TINY]) m.addEventListener("change", () => { v3dShowLayers(false); v3dOrder(); });
  const foot = new ResizeObserver(() => { v3dFoot(); v3dInsteadFit(); });
  for (const id of ["v3d-bottom", "v3d-head"]) foot.observe($(id));
  $("v3d-png").addEventListener("click", v3dSave);
  $("v3d-link").addEventListener("click", v3dCopyLink);
  $("v3d-close").addEventListener("click", () => V3D_LAYER.close());
  $("v3d-thr").addEventListener("input", () => {
    const t = threshold();
    $("v3d-thr-v").textContent = t.toFixed(2);
    if (VIEWER && LIVE_RUN) { VIEWER.setThreshold(t); if (LIVE_LAST) showLive(LIVE_LAST); }
  });
  addEventListener("resize", v3dInsteadFit);
  layerAddress(/^#3d=/, v3dFromAddress);
  layerAddress(/^#live=/, liveFromAddress);
  addEventListener("viewentry", () => { if ($("v3d-gone")) $("v3d-gone").remove(); });
  const retheme = () => { if (VIEWER) VIEWER.theme(); };
  $("theme").addEventListener("click", retheme);
  if (window.matchMedia) window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", retheme);
}
