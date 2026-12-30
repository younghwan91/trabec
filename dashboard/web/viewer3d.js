// The dashboard's 3D view of a run's design: its design.stl with the conditions of its scene.json
// (loads, supports, uncertainty) drawn in the visual language of the videos (scene-geom.js ports
// src/trabec/viz/overlays.py). Loaded on demand by app.js; three.js 0.187.0 is vendored under
// vendor/three (MIT, see vendor/three/LICENSE) and found through the import map in index.html,
// so the page needs no network beyond the dashboard itself. Every text reaches the page as
// textContent; nothing is parsed as HTML. Renders on demand (orbit, zoom, resize), one frame per
// screen refresh at most; only the turntable (spin) runs a loop. The shadow map is drawn again only
// when the shape or the section changes. Where frames take too long (live-geom.js Pace), shadow, smoothing
// and pixels go while the view is turned and are back when it stands still (dress). Colours come from the page's tokens (theme()).
// Layers: loads, supports, uncertainty (as in the videos) and the viewer's own heat (heat input
// boxes, cooled pads), solid (keep-in cells) and void (keep-out cells); the masks are drawn as one
// InstancedMesh each, and a mask over MAX_MASK_CELLS cells is not drawn at all (its layer stays
// off and the legend says so). The stage's data-layers names the layers on and drawn.
// Live mode (loadLive / updateLive): a running optimisation's latest density as instanced voxels
// (the surface cells at or above a threshold, live-geom.js), updated in place on each frame.
// Access: the canvas takes the keyboard focus (arrows orbit, + and - zoom, 0 or Home goes back to
// the first view) and its aria-label says in words what is drawn (the legend's rows); force
// labels that would overlap on screen are left out (G.declutter, the stage's data-labels says
// "shown/all"); on a narrow stage the legend folds into a [범례] button. The legend is one stop of the
// keyboard: arrows, Home and End walk its rows.

import * as THREE from "three";
import { STLLoader } from "./vendor/three/addons/STLLoader.js";
import { OrbitControls } from "./vendor/three/addons/OrbitControls.js";
import * as G from "./scene-geom.js";
import * as L from "./live-geom.js";
import { W } from "./viewer-words.js";

export const MAX_STL_BYTES = 50 * 1024 * 1024;  // dashboard/files.py MAX_STL_BYTES
const FOV = 28, MARGIN = 1.06;  // render.Camera defaults (z up); G.PRESETS.iso is its direction
const SHAPE_MARGIN = 1.18;  // round a design alone: its arrows reach into it
const MAX_EDGE_TRIANGLES = 200000;  // over this the edge lines cost seconds and read as noise
const NARROW = 560;  // px: css/view3d.css folds the legend at the same width
const LABEL_ROOM = 30;  // px beside the outermost arrow for its number
const LEGEND_GAP = 16;  // px between the legend and the part
const REST_MS = 250;  // not moved for this long, the view stands still
const LOST_MS = 3000;  // a lost graphics context is waited for this long
const UP = new THREE.Vector3(0, 1, 0);
export const LAYERS = ["loads", "supports", "uncertainty", "solid", "void", "heat"];
export const MAX_MASK_CELLS = 50000;
const MASK_SIZE = 0.98, SOLID_OPACITY = 0.35;  // a mask cube's side, as a share of h
const KEY_STEP = Math.PI / 24, KEY_ZOOM = 1.15;  // one key press: 7.5 degrees, or 15 % closer
const NONE = () => Object.fromEntries(LAYERS.map(k => [k, false]));

const V = a => a && a.isVector3 ? a.clone() : new THREE.Vector3(a[0], a[1], a[2]);  // array or Vector3
const rgb = c => new THREE.Color().setRGB(c[0], c[1], c[2], THREE.SRGBColorSpace);
function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}

// ---- files ------------------------------------------------------------------------------------------
// What went wrong with one thing, in the reader's words. `why`: "down" (no answer, or an error of the server:
// asking again may help), "gone" (the server said 404), "bad" (it came and cannot be read), "size" or "gl" (no
// WebGL here); `raw`: the browser's own words, for a tooltip.
export class Trouble extends Error {
  constructor(text, why, raw = "") { super(text); this.why = why; this.raw = raw; }
}
const SILENT_MS = 20000, SLOW_MS = 5000;  // no byte for this long: no answer; after this long the wait is said
const mb = n => (n / 1e6).toFixed(n < 995000 ? 2 : 1) + " MB";
// The words for a file on its way: how much of it came, or how large it is, if the server told it.
export function waitWords(what, got, size) {
  const know = Number.isFinite(size) && size > 0;
  if (got > 0 && know) return W.loadingGot(what, mb(size), mb(Math.min(got, size)));
  return W.loadingWait(what) + (know ? W.fileSize(mb(size)) : "");
}
// Why a file did not come, from the server's status (0: no answer). `what`, `file`: W.theShape and W.theShapeFile.
export function troubleOf(what, file, status, said = "") {
  if (status === 404) return new Trouble(W.deleted(file), "gone", "HTTP 404");
  if (status === 413 || status === 422) return new Trouble(said || W.notLoadedStatus(what, status), status === 413 ? "size" : "bad", `HTTP ${status}`);
  // 502 and 504 come from `tailscale serve` in front of a server that does not answer
  return new Trouble(`${W.notLoaded(what)} ${!status || status === 502 || status === 504 ? W.noAnswer : W.serverError(status)}`, "down", status ? `HTTP ${status}` : said);
}
// The bytes of `url`, or a Trouble. A slow file may take its time, a silent server SILENT_MS; `onwait(words)`
// from SLOW_MS on, each second. `asked`: the request, when it is under way already (ask).
export function ask(url) {
  const stop = new AbortController(), answer = fetch(url, { signal: stop.signal });
  answer.catch(() => { /* whoever reads it hears of it */ });
  return { answer, stop };
}
async function bytesOf(url, what, file, { size = 0, onwait = null, asked = null } = {}) {
  const { answer, stop } = asked || ask(url), t0 = performance.now();
  let heard = t0, got = 0;
  const timer = setInterval(() => {
    const now = performance.now();
    if (now - heard > SILENT_MS) stop.abort();
    else if (onwait && now - t0 > SLOW_MS) onwait(waitWords(what, got, size));
  }, 1000);
  try {
    const r = await answer;
    if (!r.ok) throw troubleOf(what, file, r.status, await r.text().then(t => { try { return JSON.parse(t).error || ""; } catch (e) { return r.status === 413 ? t : ""; } }));
    // the length of a compressed answer is not the file's
    size = size || (!r.headers.get("content-encoding") && Number(r.headers.get("content-length"))) || 0;
    const reader = r.body.getReader(), parts = [];
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      heard = performance.now();
      got += value.length;
      parts.push(value);
      if (got > MAX_STL_BYTES) { stop.abort(); throw new Trouble(W.stlTooLarge, "size"); }
    }
    return await new Blob(parts).arrayBuffer();
  } catch (e) {
    if (e instanceof Trouble) throw e;
    throw troubleOf(what, file, 0, (e && e.message) || String(e));
  } finally { clearInterval(timer); }
}

// ---- meshes for the overlay items -------------------------------------------------------------
// A material remembers its colour in the engine's palette; Viewer.tint gives it the theme's one.
const inked = (mat, colour) => { mat.color.copy(rgb(colour)); mat.userData.engine = colour; return mat; };
function solid(colour, opacity = 1) {
  return inked(new THREE.MeshStandardMaterial({ roughness: 0.55, metalness: 0, transparent: opacity < 1, opacity, depthWrite: opacity >= 1 }), colour);
}
function flat(colour, opacity) {
  return inked(new THREE.MeshBasicMaterial({ transparent: true, opacity, side: THREE.DoubleSide, depthWrite: false }), colour);
}
function along(mesh, from, dir, length, axisSign = 1) {  // a +Y primitive of height `length` from `from` along `dir`
  const d = V(dir).normalize();
  mesh.quaternion.setFromUnitVectors(axisSign > 0 ? UP : UP.clone().negate(), d);
  mesh.position.copy(V(from).addScaledVector(d, length / 2));
  return mesh;
}
function rod(a, b, r, mat) {
  const len = V(b).sub(V(a)).length();
  return along(new THREE.Mesh(new THREE.CylinderGeometry(r, r, len, 20), mat), a, V(b).sub(V(a)), len);
}
function cone(base, dir, len, r, mat) {  // base disc at `base`, tip at base + dir * len
  return along(new THREE.Mesh(new THREE.ConeGeometry(r, len, 32), mat), base, dir, len);
}
function arrowMesh(a) {
  const g = new THREE.Group(), mat = solid(a.colour), d = V(a.end).sub(V(a.start)), length = d.length();
  d.normalize();
  if (a.enlarged) {  // dashed shaft, a gap, a smaller detached head (overlays.dashed)
    const p = G.dashed(a);
    for (const [p0, p1] of p.dashes) g.add(rod(p0, p1, p.shaftR, mat));
    g.add(cone(p.base, d.toArray(), p.headLen, p.headR, mat));
    return g;
  }
  const tip = Math.min(a.tipLen / length, 0.9) * length;  // vtkArrowSource proportions
  const neck = V(a.start).addScaledVector(d, length - tip).toArray();
  g.add(rod(a.start, neck, a.shaftR, mat), cone(neck, d.toArray(), tip, a.tipR, mat));
  return g;
}
function fanMesh(f) {
  const pos = [];
  const rim = f.dirs.map(v => V(f.apex).addScaledVector(V(v), f.length));
  for (let i = 0; i < rim.length - 1; i++) pos.push(...f.apex, ...rim[i].toArray(), ...rim[i + 1].toArray());
  const geo = new THREE.BufferGeometry();
  geo.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
  return new THREE.Mesh(geo, flat(f.colour, f.opacity));
}
function coneMesh(c) {
  const r = c.height * Math.tan(Math.min(c.halfDeg, 80) * Math.PI / 180);
  const m = new THREE.Mesh(new THREE.ConeGeometry(r, c.height, 40, 1, true), flat(c.colour, c.opacity));
  return along(m, c.apex, c.opening, c.height, -1);  // apex at c.apex, opening towards the base
}
function ringMesh(g) {
  const u = V(G.perpendicular(g.axis)), v = V(g.axis).cross(u), pts = [];
  for (let k = 0; k <= 60; k++) {
    const t = (300 * k / 60) * Math.PI / 180;
    pts.push(V(g.centre).addScaledVector(u, g.radius * Math.cos(t)).addScaledVector(v, g.radius * Math.sin(t)));
  }
  const mat = solid(g.colour), grp = new THREE.Group();
  grp.add(new THREE.Mesh(new THREE.TubeGeometry(new THREE.CatmullRomCurve3(pts), 60, g.tubeR, 12), mat));
  const t = 300 * Math.PI / 180, tangent = u.clone().multiplyScalar(-Math.sin(t)).addScaledVector(v, Math.cos(t));
  grp.add(cone(pts[pts.length - 1].toArray(), tangent.toArray(), 3.2 * g.tubeR, 2 * g.tubeR, mat));
  return grp;
}
let HATCH = null;
function hatch() {  // overlays._hatch_texture: grey stripes on white, tinted by the pad colour
  if (HATCH) return HATCH;
  const c = document.createElement("canvas");
  c.width = c.height = 64;
  const x = c.getContext("2d"), img = x.createImageData(64, 64);
  for (let yy = 0; yy < 64; yy++) for (let xx = 0; xx < 64; xx++) {
    const v = (xx + yy) % 16 < 5 ? 120 : 255, i = 4 * (yy * 64 + xx);
    img.data[i] = img.data[i + 1] = img.data[i + 2] = v; img.data[i + 3] = 255;
  }
  x.putImageData(img, 0, 0);
  HATCH = new THREE.CanvasTexture(c);
  HATCH.colorSpace = THREE.SRGBColorSpace;
  HATCH.wrapS = HATCH.wrapT = THREE.RepeatWrapping;
  HATCH.repeat.set(2, 2);
  return HATCH;
}
// A cell's face with a darker rim, so neighbouring cubes of one colour stay countable.
let CELL = null;
function cellFace() {
  if (CELL) return CELL;
  const c = document.createElement("canvas");
  c.width = c.height = 64;
  const x = c.getContext("2d");
  x.fillStyle = "rgb(178,178,178)"; x.fillRect(0, 0, 64, 64);
  x.fillStyle = "rgb(255,255,255)"; x.fillRect(3, 3, 58, 58);
  CELL = new THREE.CanvasTexture(c);
  CELL.colorSpace = THREE.SRGBColorSpace;
  CELL.anisotropy = 4;
  return CELL;
}
function boxMesh(b) {
  const size = b.hi.map((h, i) => h - b.lo[i]), mid = b.hi.map((h, i) => (h + b.lo[i]) / 2);
  const mat = inked(new THREE.MeshStandardMaterial({ map: hatch(), roughness: 0.8, metalness: 0 }), b.colour);
  const m = new THREE.Mesh(new THREE.BoxGeometry(...size), mat);
  m.position.set(...mid);
  return m;
}

function heatMesh(b) {  // a heat input: a solid translucent box in the heat colour
  const size = b.hi.map((h, i) => h - b.lo[i]), mid = b.hi.map((h, i) => (h + b.lo[i]) / 2);
  const m = new THREE.Mesh(new THREE.BoxGeometry(...size), solid(b.colour, 0.7));
  m.position.set(...mid);
  return m;
}
// The 12 edges of a unit cube as degenerate triangles (a, b, b): drawn filled they cover nothing,
// drawn as a wireframe they are exactly the edges (no face diagonals), so one InstancedMesh with
// a wireframe material outlines every keep-out cell.
let EDGE_CUBE = null;
function edgeCube() {
  if (EDGE_CUBE) return EDGE_CUBE;
  const c = [];
  for (let i = 0; i < 8; i++) c.push((i & 1) - 0.5, ((i >> 1) & 1) - 0.5, ((i >> 2) & 1) - 0.5);
  const idx = [];
  for (let i = 0; i < 8; i++) for (const bit of [1, 2, 4]) if (!(i & bit)) idx.push(i, i | bit, i | bit);
  EDGE_CUBE = new THREE.BufferGeometry();
  EDGE_CUBE.setAttribute("position", new THREE.Float32BufferAttribute(c, 3));
  EDGE_CUBE.setIndex(idx);
  return EDGE_CUBE;
}
// One InstancedMesh of cubes (side MASK_SIZE h) at the cells' centres.
function maskMesh(cells, grid, kind) {
  const h = grid.h, s = MASK_SIZE * h, [, ny, nz] = grid.shape, o = grid.origin;
  const mat = kind === "void"
    ? inked(new THREE.MeshBasicMaterial({ wireframe: true }), G.KEEP_OUT)
    : solid(G.KEEP_IN, SOLID_OPACITY);
  const geo = kind === "void" ? edgeCube().clone() : new THREE.BoxGeometry(1, 1, 1);
  const mesh = new THREE.InstancedMesh(geo, mat, cells.length);
  const m = new THREE.Matrix4();
  for (let q = 0; q < cells.length; q++) {
    const idx = cells[q], i = Math.floor(idx / (ny * nz)), j = Math.floor(idx / nz) % ny, k = idx % nz;
    m.makeScale(s, s, s).setPosition(o[0] + (i + 0.5) * h, o[1] + (j + 0.5) * h, o[2] + (k + 0.5) * h);
    mesh.setMatrixAt(q, m);
  }
  mesh.instanceMatrix.needsUpdate = true;
  mesh.computeBoundingSphere();
  return mesh;
}

// ---- legend icons (small SVGs like the video legend's) ------------------------------------------
const SVG = "http://www.w3.org/2000/svg";
function svg(tag, attrs) {
  const e = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, String(v));
  return e;
}
const css = c => `rgb(${c.map(x => Math.round(255 * x)).join(",")})`;
function icon(kind, colour) {
  const s = svg("svg", { width: 30, height: 14, viewBox: "0 0 30 14", "aria-hidden": "true" }), c = colour;
  if (kind === "arrow") s.append(svg("line", { x1: 1, y1: 7, x2: 20, y2: 7, stroke: c, "stroke-width": 3 }),
    svg("polygon", { points: "28,7 19,2 19,12", fill: c }));
  else if (kind === "dashed") {  // DASHES pieces with equal gaps, a gap, a smaller head
    const unit = (22 - 5 - 1) / (2 * G.DASHES - 1);
    for (let k = 0; k < G.DASHES; k++) s.append(svg("line", { x1: 1 + 2 * k * unit, y1: 7, x2: 1 + (2 * k + 1) * unit, y2: 7, stroke: c, "stroke-width": 2 }));
    s.append(svg("polygon", { points: "28,7 22,3 22,11", fill: c }));
  } else if (kind === "solid") s.append(svg("rect", { x: 1, y: 2, width: 27, height: 10, fill: c, "fill-opacity": SOLID_OPACITY, stroke: c, "stroke-width": 1 }));
  else if (kind === "void") s.append(svg("rect", { x: 2, y: 2, width: 25, height: 10, fill: "none", stroke: c, "stroke-width": 1.5 }));
  else if (kind === "ring") s.append(svg("path", { d: "M 21 4 A 6 6 0 1 0 21 10", fill: "none", stroke: c, "stroke-width": 3 }));
  else if (kind === "band") s.append(svg("path", { d: "M 2 7 L 27 1 L 27 13 Z", fill: c, "fill-opacity": 0.35, stroke: c, "stroke-width": 1 }));
  else s.append(svg("rect", { x: 1, y: 3, width: 27, height: 8, fill: c }));
  return s;
}

// The design grid's box as thin edges (the editor's preview has no shape to place things by).
function gridFrame(doc) {
  const [lo, hi] = G.extent(doc), size = V(hi).sub(V(lo));
  const edges = new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.BoxGeometry(size.x, size.y, size.z)),
    new THREE.LineBasicMaterial({ color: rgb(G.SUPPORT), transparent: true, opacity: 0.6 }));
  edges.userData.support = true;
  edges.position.copy(V(lo).add(V(hi)).multiplyScalar(0.5));
  const grp = new THREE.Group();
  grp.add(edges);
  return grp;
}

// The 8 corners of a Box3 as arrays.
const corners = b => [0, 1, 2, 3, 4, 5, 6, 7].map(i => [i & 1 ? b.max.x : b.min.x, i & 2 ? b.max.y : b.min.y, i & 4 ? b.max.z : b.min.z]);

// ---- the viewer -------------------------------------------------------------------------------
export class Viewer {
  // hud: the scale mark and the axes (the full-window view); insets(): the px that panels cover on
  // each side, so the part is fitted into what is left; covers(): the elements over the stage besides
  // its own legend, which no force label may lie under; narrow(): whether the legend starts folded (by
  // default on a stage of NARROW px or less, like the css); onview(name | null): the preset shown, null
  // once the reader turned the view; onspin(on): the turntable started or stopped; onwords(text): what
  // is drawn, in words, changed; oninks({layer: css colour}): the colours of the layers in this theme;
  // onlost(on): the graphics context was lost, or is back; brief: the force labels say one number per load
  // case, its largest, until a case is chosen in the legend (a design is looked at; in the editor's
  // preview and the confirmation window every load is to be checked, and every number asks for its place).
  constructor(stage, { hud = false, brief = false, insets = null, covers = null, narrow = null, onview = null, onspin = null, onwords = null, oninks = null, onlost = null } = {}) {
    this.stage = stage;
    this.brief = brief;
    this.narrow = narrow || (() => stage.clientWidth <= NARROW);
    this.insets = insets; this.covers = covers; this.onview = onview; this.onspin = onspin; this.onwords = onwords; this.oninks = oninks; this.onlost = onlost;
    this.name = "";  // whose shape it is and what it is worth (called())
    this.makeRenderer();
    this.labels = el("div", "v3d-labels");
    this.legendEl = el("div", "v3d-legend");
    this.legendEl.setAttribute("role", "toolbar");
    this.legendEl.setAttribute("aria-orientation", "vertical");
    this.legendEl.addEventListener("keydown", e => this.legendKey(e));
    this.legendEl.addEventListener("focusin", e => this.legendStop(e.target));
    this.credits = el("div", "v3d-credits");
    this.msg = el("div", "v3d-msg");
    stage.append(this.renderer.domElement, this.labels, this.legendEl, this.credits, this.msg);
    this.legendEl.classList.add("hidden");  // nothing drawn yet: no empty boxes on the stage
    this.message("");
    if (hud) this.makeHud();
    this.scene = new THREE.Scene();
    this.camera = new THREE.PerspectiveCamera(FOV, 1, 0.1, 1e6);
    this.camera.up.set(0, 0, 1);
    // the sun stays where it is while the reader turns the part, so its three face directions keep
    // three brightnesses; the weak head light keeps the far side readable
    this.sky = new THREE.HemisphereLight(0xffffff, 0x8a93a3, 1.5);
    this.sun = new THREE.DirectionalLight(0xffffff, 2.3);
    this.sun.castShadow = true;
    this.sun.shadow.mapSize.set(2048, 2048);
    this.head = new THREE.DirectionalLight(0xffffff, 0.7);
    this.scene.add(this.sky, this.sun, this.sun.target, this.head, this.head.target);
    this.shapeMat = new THREE.MeshStandardMaterial({ roughness: 0.62, metalness: 0, side: THREE.DoubleSide,
      polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1, clipShadows: true });
    this.edgeMat = new THREE.LineBasicMaterial({ transparent: true, opacity: 0.5 });
    this.liveMat = new THREE.MeshStandardMaterial({ roughness: 0.7, metalness: 0, map: cellFace() });
    this.keep = new Set([this.shapeMat, this.edgeMat, this.liveMat]);  // shared: drop() leaves them
    this.pace = new L.Pace();
    this.dressed = 0;  // the level of this.pace that the renderer is set to
    this.held = this.turning = false;  // the reader has hold of the view; it moved within REST_MS
    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.autoRotateSpeed = 2;  // 30 s a turn
    this.controls.addEventListener("change", () => { if (this.held || this.spinning) this.turns(); this.render(); });
    this.controls.addEventListener("start", () => { this.held = true; this.spin(false); this.turned(); });
    this.controls.addEventListener("end", () => { this.held = false; });
    this.layers = { loads: true, supports: true, uncertainty: true, solid: false, void: false, heat: true };
    this.has = NONE();
    this.refused = {};  // layer -> its mask's cell count, for a mask over MAX_MASK_CELLS
    this.groups = {};
    this.items = null;
    this.sceneDoc = null;
    this.view = "iso";
    this.cut = null;  // {axis, at (mm), keep: +1 | -1}
    this.from = { design: null, scene: null };  // the addresses of what is drawn, with their versions
    this.sel = null;  // the legend entry lit up: {case} or {layer}
    new ResizeObserver(() => this.resize()).observe(stage);
    this.theme();
    this.describe();
  }

  // The canvas and its graphics context. The context may be lost under way (a driver reset, sleep, too many
  // tabs): then nothing of the drawing stands, labels and legend neither, and it is drawn again when the browser
  // gives the context back, or in a new one (renew) when it does not within LOST_MS.
  makeRenderer() {
    let r;
    try { r = new THREE.WebGLRenderer({ antialias: true, stencil: true }); }
    catch (e) { throw new Trouble(W.noWebgl, "gl", (e && e.message) || String(e)); }
    r.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    r.localClippingEnabled = true;
    r.shadowMap.enabled = true;
    r.shadowMap.type = THREE.PCFShadowMap;
    r.shadowMap.autoUpdate = false;
    const canvas = r.domElement;
    canvas.className = "v3d-canvas";
    canvas.tabIndex = 0;
    // it takes the focus and its own keys: an application region, labelled in words (describe)
    canvas.setAttribute("role", "application");
    canvas.setAttribute("aria-roledescription", W.view);
    canvas.addEventListener("keydown", e => this.key3d(e));
    canvas.addEventListener("webglcontextlost", () => { if (canvas === this.renderer.domElement) this.contextLost(); });
    canvas.addEventListener("webglcontextrestored", () => { if (canvas === this.renderer.domElement) this.contextBack(); });
    this.renderer = r;
    this.ratio = r.getPixelRatio();
    this.frames = [];  // drawn and not yet known to be done: {sync, t0, what}
    this.doneAt = 0;
  }
  contextLost() {
    if (this.lost) return;
    this.lost = { text: W.redrawing, kind: null, acts: [] };
    this.stage.dataset.lost = this.legendEl.dataset.lost = "";
    this.spin(false);
    this.showMessage();
    if (this.onlost) this.onlost(true);
    clearTimeout(this.lostTimer);
    // one that was lost again right after it was renewed is not renewed by itself: that would go on for ever
    const soon = this.renewedAt && performance.now() - this.renewedAt < 30000;
    this.lostTimer = setTimeout(() => { if (this.lost) { if (soon) this.lostFor(); else this.tryRenew(); } }, LOST_MS);
  }
  lostFor() {  // it does not come back by itself: the reader may ask for it
    const b = el("button", "btn", W.retry);
    b.type = "button";
    b.addEventListener("click", () => { this.stage.closest("[tabindex]")?.focus({ preventScroll: true }); this.tryRenew(); });
    this.lost = { text: W.lost, kind: "err", acts: [b] };
    this.showMessage();
  }
  tryRenew() { try { this.renew(); } catch (e) { this.lostFor(); } }
  contextBack() {  // three.js has set the context up again; what is drawn goes to it with the next frame
    clearTimeout(this.lostTimer);
    if (!this.lost) return;
    this.lost = null;
    delete this.stage.dataset.lost;
    delete this.legendEl.dataset.lost;
    this.frames = [];
    this.turning = false;
    this.dress(0);
    this.dropPlain();
    this.sun.shadow.dispose();
    this.sun.shadow.map = null;
    this.renderer.shadowMap.needsUpdate = true;
    this.showMessage();
    this.resize();
    if (this.onlost) this.onlost(false);
  }
  // A new canvas in the place of the lost one: the shape, the camera, the section and the layers stay as they are.
  renew() {
    const old = this.renderer, was = old.domElement, touch = was.style.touchAction, focused = document.activeElement === was;
    this.makeRenderer();  // throws without WebGL: the lost one stays, and its message
    const canvas = this.renderer.domElement;
    canvas.setAttribute("aria-label", was.getAttribute("aria-label") || "");
    was.replaceWith(canvas);
    this.controls.disconnect();
    this.controls.connect(canvas);
    canvas.style.touchAction = touch;
    this.renderer.setClearColor(this.colours.bg);
    old.dispose();
    this.renewedAt = performance.now();
    if (focused) canvas.focus({ preventScroll: true });
    this.contextBack();
  }

  makeHud() {
    this.hud = el("div", "v3d-hud");
    this.axes = svg("svg", { class: "v3d-axes", viewBox: "-32 -32 64 64", "aria-hidden": "true" });
    this.axisParts = ["x", "y", "z"].map(name => {
      const line = svg("line", { x1: 0, y1: 0 }), text = svg("text", { "text-anchor": "middle", "dominant-baseline": "central" });
      text.textContent = name;
      this.axes.append(line, text);
      return { line, text };
    });
    this.scaleEl = el("div", "v3d-scale");
    this.scaleBar = el("i");
    this.scaleText = el("span", "num");
    this.scaleEl.append(this.scaleBar, this.scaleText);
    this.hud.append(this.axes, this.scaleEl);
    this.stage.append(this.hud);
  }

  // The reader turned or moved the view: a resize no longer refits it, and no preset is shown.
  turned() {
    this.moved = true;
    if (this.view) { this.view = null; if (this.onview) this.onview(null); }
  }

  // The keyboard's orbit: arrows turn the view about the target, + and - zoom, 0 or Home resets.
  key3d(e) {
    if (e.altKey || e.ctrlKey || e.metaKey || !this.press(e.key)) return;
    e.preventDefault();  // the page does not scroll under the view
  }
  press(k) {  // whether the key is one of the view's
    const c = this.controls;
    this.held = true;  // for as long as this press: "change" comes at once
    try { return this.pressed(k, c); } finally { this.held = false; }
  }
  pressed(k, c) {
    if (k === "ArrowLeft") c.rotateLeft(KEY_STEP);
    else if (k === "ArrowRight") c.rotateLeft(-KEY_STEP);
    else if (k === "ArrowUp") c.rotateUp(KEY_STEP);
    else if (k === "ArrowDown") c.rotateUp(-KEY_STEP);
    else if (k === "+" || k === "=") c.dollyIn(KEY_ZOOM);
    else if (k === "-" || k === "_") c.dollyOut(KEY_ZOOM);
    else if (k === "0" || k === "Home") { this.reset(); return true; }
    else return false;
    this.spin(false);
    this.turned();
    return true;
  }

  // Whose shape this is and its mark ("… 미수렴 — 결과 아님"), said before what is drawn.
  called(name) {
    this.name = name;
    this.describe();
  }

  // The canvas's text alternative: what is drawn, in the legend's words, and how to turn it.
  describe() {
    // the words that are set once, again: the page may have changed its table (setWords)
    this.legendEl.setAttribute("aria-label", W.legend);
    this.renderer.domElement.setAttribute("aria-roledescription", W.view);
    if (this.scaleEl) this.scaleEl.title = W.scaleTitle;
    const parts = [];
    if (this.groups.shape) parts.push(W.designShape);
    if (this.live) parts.push(W.liveDensity(this.live.threshold.toFixed(2)));
    if (this.sceneDoc) {
      const visible = Object.fromEntries(LAYERS.map(k => [k, this.drawn(k)]));
      const { rows } = G.legend(this.sceneDoc, visible, this.has);
      parts.push(rows.length ? `${W.conditions}: ` + rows.map(r => r.text.replace(/\s+/g, " ")).join(", ") : W.conditions);
    }
    const words = parts.join(". ") || W.nothingDrawn, c = this.renderer.domElement;
    const label = `${this.name ? this.name + ". " : W.viewLead}${words}. ${W.keysHint}`;
    if (c.getAttribute("aria-label") === label) return;  // a running shape is drawn twice a second
    c.setAttribute("aria-label", label);
    if (this.onwords) this.onwords(words);
  }

  // The one message on the stage; it takes the place of the one before. `acts`: buttons under it, `raw`: the
  // tooltip. While the graphics are lost, that is what is said, and this message comes after it.
  message(text, kind, acts = [], raw = "") {
    this.note = { text: text || "", kind, acts, raw };
    this.showMessage();
  }
  showMessage() {
    const { text, kind, acts, raw } = this.lost || this.note;
    this.msg.replaceChildren(text, ...acts);
    this.msg.title = raw || "";
    this.msg.className = "v3d-msg" + (kind ? " " + kind : "") + (text ? "" : " hidden");
  }

  drop(key) {  // remove a group and free its GPU buffers (the shared shape and voxel materials stay)
    const g = this.groups[key];
    if (!g) return;
    this.scene.remove(g);
    g.traverse(o => {
      if (o.isInstancedMesh) o.dispose();
      if (o.geometry) o.geometry.dispose();
      if (o.material && !this.keep.has(o.material)) o.material.dispose();
    });
    delete this.groups[key];
  }

  clear() {
    for (const k of Object.keys(this.groups)) this.drop(k);
    this.spin(false);
    this.cut = null;
    this.sel = null;
    this.live = null;
    this.items = null;
    this.sceneDoc = null;
    this.from = { design: null, scene: null };
    this.labels.replaceChildren();
    this.labelPts = [];
    this.legendEl.replaceChildren();
    this.legendEl.classList.add("hidden");
    this.credits.replaceChildren();
    this.has = NONE();
    this.refused = {};
    this.stage.dataset.layers = "";
    this.stage.dataset.labels = "";
    if (this.hud) this.hud.hidden = true;  // no axes and no scale beside an empty stage
    this.describe();
  }

  // The view is closed: nothing drawn stays on the GPU, and a load still under way draws nothing. The one
  // context stays for the next run; resize() gives the canvas its size back when the stage shows again.
  release() {
    this.token = (this.token || 0) + 1;
    this.name = "";
    this.clear();
    this.message("");
    this.sun.shadow.dispose();
    this.sun.shadow.map = null;  // drawn anew at the next frame
    this.dropPlain();
    this.renderer.renderLists.dispose();
    this.renderer.setSize(1, 1, false);
  }

  // Returns {stl: {bytes, triangles, seconds}, scene: doc | null, sceneError: text | null, has},
  // or null when another load started meanwhile (that one owns the view). The shape and the conditions are asked
  // for side by side; `asked` {design, scene}: their requests (ask), when the caller has sent them already.
  async load(run, asked = {}) {
    const token = this.token = (this.token || 0) + 1;
    const stale = () => token !== this.token;
    if (this.lost) this.renew();
    this.clear();
    const info = { stl: null, scene: null, sceneError: null, has: NONE(), refused: {} };
    const design = run.design;
    if (design.too_large || design.bytes > MAX_STL_BYTES) {
      for (const a of Object.values(asked)) if (a) a.stop.abort();
      this.message(W.stlSizeTooLarge((design.bytes / 1e6).toFixed(1)), "err");
      return info;
    }
    this.message(W.loadingShape);
    const scene = asked.scene || (run.scene ? ask(run.scene.url) : null);
    let got;
    try { got = await this.readShape(design, asked.design, stale); }
    catch (e) { if (scene) scene.stop.abort(); throw e; }
    if (!got) { if (scene) scene.stop.abort(); return null; }
    this.putShape(got);
    info.stl = got.stl;
    if (run.scene) this.message(W.loadingRecord);
    if (!await this.loadScene(run, info, stale, scene)) return null;
    this.from = { design: design.url, scene: run.scene ? run.scene.url : null };
    this.fit();
    this.sceneMessage(run, info);
    this.render();
    return info;
  }
  // The files of `run` that were written again since they were drawn, in the place of the old ones and all at once:
  // the camera, the section and the layers stay as the reader has them. What did not change is not asked for.
  // Returns load()'s info with `shape` and `conditions`: which of the two is new; null when another load has started.
  // Throws as load() does; then what was drawn before still stands.
  async follow(run) {
    const token = this.token, stale = () => token !== this.token || !!this.lost;
    const info = { stl: null, scene: null, sceneError: null, has: this.has, refused: this.refused };
    info.shape = run.design.url !== this.from.design;
    info.conditions = (run.scene ? run.scene.url : null) !== this.from.scene;
    const scene = info.conditions && run.scene ? ask(run.scene.url) : null;
    let got = null, cond = null;
    try {
      if (info.shape && !(got = await this.readShape(run.design, null, stale, () => {}))) return null;
      if (scene) cond = await this.readScene(run, scene).catch(e => e);
    } catch (e) { if (scene) scene.stop.abort(); throw e; }
    if (stale()) return null;
    if (got) { this.drop("shape"); this.drop("cap"); this.putShape(got); info.stl = got.stl; }
    if (info.conditions) {
      this.clearScene();
      if (cond) this.takeScene(cond, info);
      if (!this.sceneDoc) { this.credits.replaceChildren(); this.applyLayers(); }
      info.has = this.has;
      info.refused = this.refused;
    }
    this.from = { design: run.design.url, scene: run.scene ? run.scene.url : null };
    this.refit();
    this.describe();
    this.render();
    return info;
  }
  // The camera's home for what is drawn now; the view itself moves only when the reader has not turned it.
  refit() {
    if (!this.moved) this.fit(this.view || "iso");
    else {
      const { onview, slide } = this, at = this.camera.position.clone(), to = this.controls.target.clone();
      this.onview = null;
      this.fit();
      this.onview = onview;
      this.slide = slide;
      const { w, h, dx, dy } = this.room();
      this.place(w, h, dx, dy);
      this.controls.target.copy(to);
      this.camera.position.copy(at);
      this.controls.update();
      this.moved = true;
      this.view = null;
    }
    if (!this.cut) return;
    const box = this.partBox(), a = this.cut.axis;
    this.setCut({ ...this.cut, at: Math.min(box.max.getComponent(a), Math.max(box.min.getComponent(a), this.cut.at)) });
  }
  // The design's file as {group, stl}, or null when it is not wanted any more.
  async readShape(design, asked, stale, onwait = words => this.message(words)) {
    const t0 = performance.now();
    const buf = await bytesOf(design.url, W.theShape, W.theShapeFile, { size: design.bytes, asked, onwait: words => { if (!stale()) onwait(words); } });
    if (stale()) return null;
    let geo;
    try {
      geo = new STLLoader().parse(buf);
      const n = geo.getAttribute("normal"), at = geo.getAttribute("position");
      if (!at || !at.count) throw new Error("no triangles");
      if (!n || (n.count && n.getX(0) === 0 && n.getY(0) === 0 && n.getZ(0) === 0)) geo.computeVertexNormals();  // once
      geo.computeBoundingBox();
      if (!geo.boundingBox.getSize(new THREE.Vector3()).toArray().every(Number.isFinite)) throw new Error("not a number");
    } catch (e) { throw new Trouble(W.badStl, "bad", (e && e.message) || String(e)); }
    const triangles = geo.getAttribute("position").count / 3, shape = new THREE.Group(), body = new THREE.Mesh(geo, this.shapeMat);
    body.castShadow = body.receiveShadow = true;
    shape.add(body);
    if (triangles <= MAX_EDGE_TRIANGLES) shape.add(new THREE.LineSegments(new THREE.EdgesGeometry(geo, 30), this.edgeMat));
    return { group: shape, stl: { bytes: buf.byteLength, triangles, seconds: (performance.now() - t0) / 1000, size: geo.boundingBox.getSize(new THREE.Vector3()).toArray() } };
  }
  putShape({ group }) {
    this.groups.shape = group;
    this.scene.add(group);
    this.renderer.shadowMap.needsUpdate = true;
  }
  sceneMessage(run, info) {
    this.message(info.sceneError ? W.notDrawn(info.sceneError) : run.scene ? "" : W.noRecord,
      info.sceneError ? "err" : run.scene ? null : "note", [], info.sceneRaw);
  }
  // The conditions once more, for a shape that is drawn without them; the camera stays if the reader turned it.
  async addScene(run) {
    const token = this.token, info = { scene: null, sceneError: null, has: NONE(), refused: {} };
    if (!await this.loadScene(run, info, () => token !== this.token)) return null;
    if (info.scene && !this.moved) this.fit(this.view || "iso");
    this.sceneMessage(run, info);
    this.render();
    return info;
  }

  // The run's scene.json into `info` ({scene, sceneError, has}); false when a newer load started.
  async loadScene(run, info, stale, asked = null) {
    if (!run.scene) return true;
    const got = await this.readScene(run, asked).catch(e => e);
    if (stale()) return false;  // a newer load owns the view: leave its overlays alone
    this.takeScene(got, info);
    return true;
  }
  async readScene(run, asked = null) {
    const buf = await bytesOf(run.scene.url, W.theRecord, W.theRecordFile, { asked });
    try { return JSON.parse(new TextDecoder().decode(buf)); } catch (e) { throw new Trouble(W.badRecord, "bad", e.message); }
  }
  // Draws what readScene gave, a document or the error it failed with, and says in `info` which.
  takeScene(body, info) {
    try {
      if (body instanceof Error) throw body;
      this.drawScene(G.validateScene(body));
      info.scene = body;
      info.has = this.has;
      info.refused = this.refused;
    } catch (e) {
      this.clearScene();
      info.sceneError = (e && e.message) || String(e);
      info.sceneWhy = (e && e.why) || "bad";
      info.sceneRaw = (e && e.raw) || "";
    }
  }

  // ---- live mode -------------------------------------------------------------------------------
  // Clears the view and draws the run's conditions (live/scene.json) when it has them; the shape
  // comes with updateLive. Returns {scene, sceneError, has}, or null when another load started.
  async loadLive(run) {
    const token = this.token = (this.token || 0) + 1;
    const stale = () => token !== this.token;
    const threshold = this.live ? this.live.threshold : 0.5;
    if (this.lost) this.renew();
    this.clear();
    this.live = { threshold, grid: null, rho: null, key: null, shown: 0 };
    const info = { scene: null, sceneError: null, has: NONE(), refused: {} };
    this.message(W.waitingFrame);
    if (!await this.loadScene(run, info, stale)) return null;
    if (info.scene) this.fit();
    this.render();
    return info;
  }

  // One frame: `frame.grid` places the cells, `rho` (Uint8Array, one per cell) is the density.
  // The voxel mesh is reused (grown only when a frame shows more cells than it holds); the camera
  // is fitted on the first frame (or a new grid) only, so the reader's orbit stays.
  updateLive(frame, rho) {
    if (!this.live) throw new Error(W.liveClosed);
    const g = frame.grid, key = JSON.stringify(g);
    const n = g.shape[0] * g.shape[1] * g.shape[2];
    if (rho.length !== n) throw new Error(W.gridMismatch(rho.length, g.shape.join("×"), n));
    const newGrid = key !== this.live.key;
    if (newGrid && this.groups.live) this.drop("live");
    this.live.grid = g; this.live.rho = rho; this.live.key = key;
    this.drawLive();
    if (newGrid) this.fit(this.view || "iso");
    this.render();
    return this.live.shown;
  }

  setThreshold(t) {
    if (!this.live) return 0;
    this.live.threshold = t;
    if (this.live.rho) { this.drawLive(); this.render(); }
    return this.live.shown;
  }

  drawLive() {
    const lv = this.live, g = lv.grid, cells = L.surfaceCells(lv.rho, g.shape, lv.threshold, this.liveCut());
    let mesh = this.groups.live && this.groups.live.children[0];
    if (!mesh || mesh.instanceMatrix.count < cells.length) {
      const cap = Math.max(cells.length, mesh ? 2 * mesh.instanceMatrix.count : 1024);
      if (this.groups.live) this.drop("live");
      const geo = new THREE.BoxGeometry(g.h_mm, g.h_mm, g.h_mm);
      mesh = new THREE.InstancedMesh(geo, this.liveMat, cap);
      mesh.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
      mesh.frustumCulled = false;  // the bounds change every frame
      mesh.castShadow = mesh.receiveShadow = true;
      const grp = new THREE.Group();
      grp.add(mesh);
      this.groups.live = grp;
      this.scene.add(grp);
    }
    const m = new THREE.Matrix4(), c = new THREE.Color(), lo = this.colours.low, hi = this.colours.part;
    const span = Math.max(1, 255 - lv.threshold * 255);
    for (let q = 0; q < cells.length; q++) {
      const [x, y, z] = L.cellCentre(cells[q], g);
      m.makeTranslation(x, y, z);
      mesh.setMatrixAt(q, m);
      c.copy(lo).lerp(hi, Math.min(1, Math.max(0, (lv.rho[cells[q]] - lv.threshold * 255) / span)));
      mesh.setColorAt(q, c);
    }
    mesh.count = cells.length;
    mesh.instanceMatrix.needsUpdate = true;
    if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true;
    lv.shown = L.countAbove(lv.rho, lv.threshold);
    this.renderer.shadowMap.needsUpdate = true;
    this.describe();
    this.message(cells.length ? "" : W.noCells, cells.length ? null : "note");
  }

  clearScene() {
    for (const k of LAYERS) this.drop(k);
    this.has = NONE();
    this.refused = {};
    this.labels.replaceChildren();
    this.labelPts = [];
    this.items = null;
    this.sceneDoc = null;
  }

  drawScene(doc) {
    const items = G.sceneItems(doc), groups = Object.fromEntries(LAYERS.map(k => [k, new THREE.Group()]));
    const put = (it, mesh, kind) => { mesh.userData.who = { case: it.case, layer: it.layer, kind }; groups[it.layer].add(mesh); };
    for (const a of items.arrows) put(a, arrowMesh(a));
    for (const g of items.rings) put(g, ringMesh(g));
    for (const f of items.fans) put(f, fanMesh(f));
    for (const c of items.cones) put(c, coneMesh(c));
    for (const l of items.lines) put(l, rod(l.a, l.b, l.radius, flat(l.colour, l.opacity)));
    for (const b of items.boxes) { const m = boxMesh(b); m.userData.support = true; put(b, m, "support"); }
    for (const b of items.heat) put(b, heatMesh(b), "heat");
    for (const b of items.cooled) put(b, boxMesh(b), "cooled");
    this.has = G.hasLayers(doc);
    this.refused = {};
    for (const k of ["solid", "void"]) {
      if (!this.has[k]) continue;
      const n = G.maskCount(doc, k);  // counted first: an over-cap mask is never decoded into cells
      if (n > MAX_MASK_CELLS) this.refused[k] = n;
      else put({ layer: k }, maskMesh(G.maskCells(doc, k), doc.grid, k), k);
    }
    for (const [k, g] of Object.entries(groups)) { this.groups[k] = g; this.scene.add(g); }
    this.items = items;
    this.sceneDoc = doc;
    // N labels at the free end of each arrow (away from the body), moment labels at rings
    this.labelPts = [];
    for (const a of items.arrows) {
      const at = a.push ? a.start : a.end;  // a push arrow's free end is its tail
      this.labelPts.push({ p: V(at), q: V(a.push ? a.end : a.start), text: `${G.g3(a.force)} N`, colour: a.colour, layer: a.layer, case: a.case, force: a.force, d: V(a.end).sub(V(a.start)).normalize() });
    }
    for (const g of items.rings) this.labelPts.push({ p: V(g.centre), text: `${G.g3(g.moment)} N·mm`, colour: g.colour, layer: g.layer, case: g.case, force: 0, moment: g.moment });
    this.labelPts.sort((a, b) => b.force - a.force);  // where numbers collide the largest force stays
    // labels at (almost) one point, e.g. side-by-side arrows of several cases, stack downwards
    const near = 3 * items.sizes.tipR;
    this.labelPts.forEach((l, i) => {
      l.dy = 18 * this.labelPts.slice(0, i).filter(o => o.layer === l.layer && o.p.distanceTo(l.p) < near).length;
    });
    this.labels.replaceChildren(...this.labelPts.map(l => { const e = el("span", "v3d-label", l.text); l.el = e; return e; }));
    this.credits.replaceChildren(...(doc.credits || []).map(c => el("div", null, c)));
    this.tint();
    this.applyLayers();
  }

  // The problem editor's condition preview: a scene.json with no shape. Replaces the conditions
  // drawn before; the camera keeps the reader's orbit unless `refit` (a new start) or nothing has
  // been fitted yet. Returns {scene, sceneError, has, refused} like load().
  showScene(doc, refit = false) {
    this.token = (this.token || 0) + 1;  // a load still in flight gives way
    G.validateScene(doc);
    if (this.lost) this.renew();
    this.clearScene();
    for (const k of ["frame", "body", "mark"]) this.drop(k);
    this.sel = null;
    this.drawScene(doc);
    this.groups.frame = gridFrame(doc);  // with no shape, the grid's outline places the conditions
    this.scene.add(this.groups.frame);
    this.tint();
    if (refit || !this.home) this.fit(); else this.setGround();
    this.message("");
    this.render();
    return { scene: doc, sceneError: null, has: this.has, refused: this.refused };
  }

  // The part itself behind a preview's conditions, seen through: its surface as triangles (`position` and
  // `normal`, 9 numbers each a triangle). It goes with the next scene.
  showBody({ position, normal }) {
    this.drop("body");
    const geo = new THREE.BufferGeometry();
    geo.setAttribute("position", new THREE.Float32BufferAttribute(position, 3));
    geo.setAttribute("normal", new THREE.Float32BufferAttribute(normal, 3));
    // drawn after all the rest, its depth first: what lies in it shows through, its own far sides do not
    const depth = new THREE.Mesh(geo, new THREE.MeshBasicMaterial({ colorWrite: false, transparent: true }));
    const mesh = new THREE.Mesh(geo, new THREE.MeshStandardMaterial({ color: this.colours.part, roughness: 0.8, metalness: 0, transparent: true, opacity: 0.32, depthWrite: false }));
    [depth.renderOrder, mesh.renderOrder] = [5, 6];
    this.groups.body = new THREE.Group().add(depth, mesh);
    this.scene.add(this.groups.body);
    this.render();
  }
  // A design as it swings in one of its modes, in the place of the shape: `position` (n * 3, mm), `shape` (n * 3, the
  // largest movement 1) and `quads` (q * 4). It moves by 4.5% of the part, far more than it really does, hides load
  // arrows so nothing floats behind it, and colours each vertex by its relative displacement. `slow`: seconds per
  // swing; 0 stands at its widest.
  showMode({ position, shape, quads }, slow = 1.6) {
    this.stopMode();
    const n = position.length / 3, index = new Uint32Array(quads.length / 4 * 6);
    for (let q = 0, i = 0; q < quads.length; q += 4) index.set([quads[q], quads[q + 1], quads[q + 2], quads[q], quads[q + 2], quads[q + 3]], (i += 6) - 6);
    const geo = new THREE.BufferGeometry(), now = new Float32Array(position), colour = new Float32Array(3 * n);
    const c0 = new THREE.Color("#334155"), c1 = new THREE.Color("#38bdf8"), c2 = new THREE.Color("#fbbf24"), c3 = new THREE.Color("#f87171"), mix = new THREE.Color();
    for (let i = 0; i < n; i++) {
      const s = Math.min(1, Math.hypot(shape[3 * i], shape[3 * i + 1], shape[3 * i + 2]));
      if (s < 0.4) mix.copy(c0).lerp(c1, s / 0.4);
      else if (s < 0.75) mix.copy(c1).lerp(c2, (s - 0.4) / 0.35);
      else mix.copy(c2).lerp(c3, (s - 0.75) / 0.25);
      mix.toArray(colour, 3 * i);
    }
    geo.setAttribute("position", new THREE.BufferAttribute(now, 3));
    geo.setAttribute("color", new THREE.BufferAttribute(colour, 3));
    geo.setIndex(new THREE.BufferAttribute(index, 1));
    const mesh = new THREE.Mesh(geo, new THREE.MeshStandardMaterial({ vertexColors: true, flatShading: true, roughness: 0.65, metalness: 0.04, side: THREE.DoubleSide }));
    mesh.frustumCulled = false;
    this.groups.mode = new THREE.Group().add(mesh);
    this.scene.add(this.groups.mode);
    if (this.groups.shape) this.groups.shape.visible = false;
    for (const k of ["loads", "uncertainty", "heat"]) if (this.groups[k]) this.groups[k].visible = false;
    if (this.labels) this.labels.hidden = true;
    const size = this.partBox().getSize(new THREE.Vector3()), reach = 0.045 * Math.max(size.x, size.y, size.z), at = geo.getAttribute("position");
    const draw = share => {
      for (let i = 0; i < now.length; i++) now[i] = position[i] + share * reach * shape[i];
      at.needsUpdate = true;
      this.renderNow();
    };
    const t0 = performance.now(), step = t => { if (!this.groups.mode) return; draw(Math.sin(2 * Math.PI * (t - t0) / (1000 * slow))); this.modeId = requestAnimationFrame(step); };
    if (slow) this.modeId = requestAnimationFrame(step); else draw(1);
  }
  stopMode() {
    cancelAnimationFrame(this.modeId);
    if (!this.groups.mode) return;
    this.drop("mode");
    if (this.groups.shape) this.groups.shape.visible = true;
    if (this.labels) this.labels.hidden = false;
    this.applyLayers();
    this.render();
  }
  // One box in the part's colour, `lo` to `hi` in mm: what the reader points at; null: none.
  mark(lo = null, hi = null) {
    this.drop("mark");
    if (lo) {
      const size = hi.map((v, i) => v - lo[i]), grow = 0.004 * Math.max(...this.partBox().getSize(new THREE.Vector3()).toArray());
      const mesh = new THREE.Mesh(new THREE.BoxGeometry(...size.map(v => v + 2 * grow)), new THREE.MeshBasicMaterial({ color: this.colours.part, transparent: true, opacity: 0.55, depthWrite: false }));
      mesh.renderOrder = 7;
      mesh.position.set(...lo.map((v, i) => v + size[i] / 2));
      this.groups.mark = new THREE.Group().add(mesh);
      this.scene.add(this.groups.mark);
    }
    this.render();
  }
  // The line of sight through a point of the window: {from, dir} in mm.
  ray(clientX, clientY) {
    const at = this.renderer.domElement.getBoundingClientRect(), caster = new THREE.Raycaster();
    caster.setFromCamera(new THREE.Vector2(2 * (clientX - at.left) / at.width - 1, 1 - 2 * (clientY - at.top) / at.height), this.camera);
    return { from: caster.ray.origin.toArray(), dir: caster.ray.direction.toArray() };
  }

  // Where a point of the part (mm) stands on the stage, in px; null behind the reader.
  spot(at) {
    const v = V(at).project(this.camera);
    return v.z < 1 ? { x: (v.x + 1) / 2 * this.stage.clientWidth, y: (1 - v.y) / 2 * this.stage.clientHeight } : null;
  }
  // The free end of the arrow that acts nearest to `at` (mm) along `dir`, null without arrows.
  tail(at, dir) {
    const p = V(at), d = V(dir).normalize(), arrows = (this.labelPts || []).filter(l => l.q), size = this.partBox().getSize(new THREE.Vector3()).length();
    const off = l => l.q.distanceTo(p) + size * (1 - l.d.dot(d));  // another direction counts more than another place
    return arrows.length ? arrows.reduce((a, b) => off(b) < off(a) ? b : a).p.toArray() : null;
  }

  setLayer(name, on) {
    this.layers[name] = on;
    this.applyLayers();
    this.render();
  }

  // Several layers at once, e.g. from the address (#3d=<run>&layers=solid): the named ones on,
  // every other off.
  setLayers(names) {
    for (const k of LAYERS) this.layers[k] = names.includes(k);
    this.applyLayers();
    this.render();
  }

  // Whether a layer is drawn: switched on and not refused (a refused mask keeps the reader's
  // choice in this.layers for the next run, but is not drawn here).
  drawn(k) { return !!this.layers[k] && !this.refused[k]; }

  // The layers on and drawn with something in them, in LAYERS order.
  shown() { return LAYERS.filter(k => this.has[k] && this.drawn(k)); }

  applyLayers() {
    for (const k of LAYERS) if (this.groups[k]) this.groups[k].visible = this.drawn(k);
    this.stage.dataset.layers = this.shown().join(",");
    this.legendEl.replaceChildren();
    this.pinned = null;
    this.light(null);
    if (!this.sceneDoc) { this.legendEl.classList.add("hidden"); return; }
    const visible = Object.fromEntries(LAYERS.map(k => [k, this.drawn(k)]));
    const { rows, notes } = G.legend(this.sceneDoc, visible, this.has);  // masks decoded once, in drawScene
    if (rows.some(r => r.band)) notes.unshift(W.spreadNote);
    for (const [k, n] of Object.entries(this.refused))
      notes.push(W.maskRefused(k === "void" ? W.voids : W.solid, n.toLocaleString(W.locale), MAX_MASK_CELLS.toLocaleString(W.locale)));
    this.legendEl.classList.toggle("hidden", !rows.length && !notes.length);
    // the heading folds the list; on a narrow stage (CSS container query) it starts folded
    this.legendTog = el("button", "v3d-legend-tog", W.legend);
    this.legendTog.type = "button";
    if (typeof chevron === "function") this.legendTog.append(chevron("down"));  // ui.js, a classic script of the page
    this.legendTog.addEventListener("click", () => {
      const open = !this.legendOpen();
      this.legendEl.classList.toggle("open", open);
      this.legendEl.classList.toggle("shut", !open);
      this.legendState();
      if (!this.moved) this.resize();  // the part takes the room the list gave back
      else this.render();  // the force labels keep clear of the list
    });
    const body = el("div", "v3d-legend-body");
    this.labelNote = el("div", "note v3d-label-note");  // force labels left out (render fills it)
    this.labelNote.hidden = true;
    body.append(...rows.map(r => this.legendRow(r)), ...notes.map(t => el("div", "note", t)), this.labelNote);
    this.legendEl.replaceChildren(this.legendTog, body);
    this.legendState();
    this.describe();
  }

  // Whether the legend's list shows: folded by hand, or by default on a narrow stage.
  legendOpen() {
    const c = this.legendEl.classList;
    return this.narrow() ? c.contains("open") : !c.contains("shut");
  }
  legendState() {
    if (!this.legendTog) return;
    this.legendTog.setAttribute("aria-expanded", String(this.legendOpen()));
    const stops = this.legendStops();
    this.legendStop(stops.find(b => b.tabIndex === 0) || stops[0]);
  }
  legendStops() { return [this.legendTog, ...(this.legendOpen() ? this.legendEl.querySelectorAll(".row") : [])]; }
  legendStop(at) {  // the one the Tab key comes to
    for (const b of this.legendEl.querySelectorAll("button")) b.tabIndex = b === at ? 0 : -1;
  }
  legendKey(e) {
    if (e.altKey || e.ctrlKey || e.metaKey) return;
    const stops = this.legendStops(), i = stops.indexOf(e.target), n = stops.length;
    const to = { ArrowDown: i + 1, ArrowRight: i + 1, ArrowUp: i - 1, ArrowLeft: i - 1, Home: 0, End: n - 1 }[e.key];
    if (i < 0 || to == null) return;
    e.preventDefault();
    stops[(to + n) % n].focus();
  }

  // One entry: its mark, the name, the amount and, on a second line, how sure the load is. Pointing
  // at it or focusing it lights up what it names; a press keeps it lit (touch has no hover).
  legendRow(r) {
    const [name, amount, ...rest] = r.text.split(/\s{2,}/), sel = r.case != null ? { case: r.case, kind: r.kind === "heat" ? "heat" : null } : { kind: r.kind };
    const b = el("button", "row"), colour = r.kind === "support" ? this.colours.support : css(this.ink(r.colour));
    b.type = "button";
    b.setAttribute("aria-pressed", "false");
    const words = el("span", "t");
    words.append(el("span", "nm", name));
    if (amount) words.append(" ", el("span", "am num", amount));
    const sure = rest.filter(t => t !== W.someDashed).join(" ");  // the dashed mark says it, the note explains it
    if (sure) words.append(" ", el("span", "sure", sure));
    b.append(icon(r.kind, colour), words);
    const lit = () => b.getAttribute("aria-pressed") === "true";
    b.addEventListener("pointerenter", e => { if (e.pointerType === "mouse") this.light(sel); });
    b.addEventListener("pointerleave", e => { if (e.pointerType === "mouse") this.light(this.pinned || null); });
    b.addEventListener("focus", () => { if (b.matches(":focus-visible")) this.light(sel); });
    b.addEventListener("blur", () => this.light(this.pinned || null));
    b.addEventListener("click", () => {
      const on = !lit();
      for (const o of b.parentElement.querySelectorAll(".row")) o.setAttribute("aria-pressed", "false");
      b.setAttribute("aria-pressed", String(on));
      this.pinned = on ? sel : null;
      this.light(this.pinned);
    });
    return b;
  }

  // Lights up what a legend entry names by fading every other arrow, pad and band; null: all as drawn.
  light(sel) {
    if (sel === null) { if (!this.sel) return; } else if (this.sel === sel) return;
    this.sel = sel;
    for (const k of LAYERS) for (const m of this.groups[k] ? this.groups[k].children : []) {
      const on = !sel || this.lit(m.userData.who || {});
      m.traverse(o => {
        if (!o.material) return;
        const base = o.userData.base = o.userData.base || { opacity: o.material.opacity, transparent: o.material.transparent, depthWrite: o.material.depthWrite };
        o.material.opacity = on ? base.opacity : base.opacity * 0.08;
        o.material.depthWrite = on && base.depthWrite;
        if (o.material.transparent !== (!on || base.transparent)) { o.material.transparent = !on || base.transparent; o.material.needsUpdate = true; }
      });
    }
    this.render();
  }
  lit(who) {
    const s = this.sel;
    if (!s) return true;
    return s.case != null ? who.case === s.case && (who.kind || null) === s.kind : who.kind === s.kind;
  }

  // ---- the camera ------------------------------------------------------------------------------
  // The part (or the live grid, or with no shape the design grid): what the ground, the section and
  // the turntable go by.
  partBox() {
    const box = new THREE.Box3();
    if (this.groups.shape) box.expandByObject(this.groups.shape);
    else if (this.live && this.live.grid) { const [lo, hi] = L.gridBox(this.live.grid); box.expandByPoint(V(lo)).expandByPoint(V(hi)); }
    else if (this.sceneDoc) { const [lo, hi] = G.extent(this.sceneDoc); box.expandByPoint(V(lo)).expandByPoint(V(hi)); }
    return box;
  }

  // What the frame goes by: the design alone, whatever is drawn at it, so that no layer changes its size and
  // place. Conditions without a design (the editor's preview, a run before its first shape): each arrow, pad and band, too.
  fitPoints(box) {
    const pts = corners(box), b = new THREE.Box3();
    if (this.groups.shape) return pts;
    for (const k of ["loads", "supports", "uncertainty", "heat"]) for (const m of this.groups[k] ? this.groups[k].children : [])
      pts.push(...corners(b.setFromObject(m)));
    return pts;
  }

  // The tangent of half the angle that the frame may fill, from its middle to its upper edge.
  reach() { return Math.tan(FOV * Math.PI / 360) / (this.groups.shape ? SHAPE_MARGIN : MARGIN); }

  // The window that no panel covers: its size, and where its centre lies from the window's. The
  // legend's button takes a strip off the `side` it costs least on (fit tries both). `plain`: as if the legend
  // stood open, which is what links go by.
  room(side = this.strip || "right", plain = false) {
    const w = this.stage.clientWidth || 1, h = this.stage.clientHeight || 1;
    const i = { top: 0, right: 0, bottom: 0, left: 0, ...(this.insets ? this.insets(plain) : null) };
    const key = this.legendEl.offsetWidth ? this.legendEl : null;  // 0 while hidden
    if (!this.insets && key) {
      if (this.legendOpen() && w > NARROW) i.right = key.offsetWidth + LEGEND_GAP;
      else if (!this.legendOpen()) i[side] = (side === "top" ? key.offsetHeight : key.offsetWidth) + LEGEND_GAP;  // its button
    }
    const pad = (this.labelPts || []).length ? 2 * LABEL_ROOM : 0;
    return { w, h, rw: Math.max(w - i.left - i.right - pad, w / 3), rh: Math.max(h - i.top - i.bottom, h / 3),
      dx: (i.left - i.right) / 2, dy: (i.top - i.bottom) / 2 };
  }

  // The camera at a preset (G.PRESETS), as near as the part and its conditions allow.
  fit(name = "iso") {
    const box = this.partBox();
    if (box.isEmpty()) return;
    const pts = this.fitPoints(box), target = box.getCenter(new THREE.Vector3()).toArray();
    const [az, elev] = G.PRESETS[name], dir = G.direction(az, elev), t = this.reach();
    let best = null;
    for (const side of this.insets ? ["right"] : ["right", "top"]) {
      const room = this.room(side), frame = G.fitFrame(pts, target, dir, t * room.rw / room.h, t * room.rh / room.h);
      if (!best || frame.dist < best.frame.dist) best = { side, room, frame };
    }
    this.strip = best.side;
    const { w, h, dx, dy } = best.room, { dist, x, y } = best.frame, px = h / (2 * Math.tan(FOV * Math.PI / 360));
    this.slide = [-x * px, y * px];
    this.place(w, h, dx, dy);
    this.home = { target: V(target), position: V(target).addScaledVector(V(dir), dist) };
    this.camera.near = Math.max(dist / 200, 0.01);
    this.camera.far = dist * 40;
    this.setGround();
    this.go(name);
  }

  // The picture slid by the panels' share (dx, dy) and by fitFrame's (this.slide), in px.
  place(w, h, dx, dy) {
    const [sx, sy] = this.slide || [0, 0];
    this.camera.setViewOffset(w, h, -dx - sx, -dy - sy, w, h);
  }

  go(name) {
    this.moved = false;
    this.camera.position.copy(this.home.position);
    this.controls.target.copy(this.home.target);
    this.camera.updateProjectionMatrix();
    this.controls.update();
    this.view = name;
    if (this.onview) this.onview(name);
    this.render();
  }

  // The first view again: the camera, no section, the turntable at rest.
  reset() {
    this.spin(false);
    if (this.cut) this.setCut(null);
    this.fit();
  }

  // The first view in the room beside an open legend: its distance and where the part's centre stands from the
  // window's (px). A link says its view against this one, so it opens alike whatever was folded or slid.
  plainFrame() {
    const { w, h, rw, rh, dx, dy } = this.room("right", true), box = this.partBox(), t = this.reach();
    const centre = box.getCenter(new THREE.Vector3()), f = G.fitFrame(this.fitPoints(box), centre.toArray(), G.direction(...G.PRESETS.iso), t * rw / h, t * rh / h);
    const px = h / (2 * Math.tan(FOV * Math.PI / 360));
    return { w, h, centre, dist: f.dist, x: dx - f.x * px, y: dy + f.y * px };
  }
  // The view in numbers for a link: azimuth and elevation (degrees), the part's distance over the first view's,
  // and how far its centre stands from there, as shares of the window's height.
  pose() {
    const d = this.camera.position.clone().sub(this.controls.target).normalize();
    const angles = [Math.atan2(d.y, d.x) * 180 / Math.PI, Math.asin(Math.min(1, Math.max(-1, d.z))) * 180 / Math.PI];
    if (this.partBox().isEmpty()) return [...angles, 1, 0, 0];
    const f = this.plainFrame(), { w, h, dx, dy } = this.room(), far = this.camera.position.clone().sub(f.centre).dot(d);
    this.place(w, h, dx, dy);  // a panel that has just opened has moved the room, not yet the picture
    this.camera.updateMatrixWorld();
    const at = f.centre.clone().project(this.camera);
    if (!(far > 0)) return [...angles, this.camera.position.distanceTo(this.controls.target) / f.dist, 0, 0];  // the reader stands inside the part
    const share = v => Math.round(v / f.h * 1e6) / 1e6 || 0;  // no -0 out of the rounding
    return [...angles, far / f.dist, share(at.x * f.w / 2 - f.x), share(-at.y * f.h / 2 - f.y)];
  }
  setPose([az, elev, zoom, x = 0, y = 0]) {
    if (!this.home) return;
    const f = this.plainFrame(), { w, h, dx, dy } = this.room();
    this.slide = [f.x + x * h - dx, f.y + y * h - dy];
    this.place(w, h, dx, dy);
    this.controls.target.copy(f.centre);
    this.camera.position.copy(f.centre).addScaledVector(V(G.direction(az, Math.min(89.99, Math.max(-89.99, elev)))), f.dist * Math.min(20, Math.max(0.05, zoom)));
    this.controls.update();
    this.turned();
    this.render();
  }

  // The turntable: one slow turn after another until the reader takes the view or stops it.
  spin(on) {
    if (on === !!this.spinning) return;
    this.spinning = on;
    this.controls.autoRotate = on;
    if (this.onspin) this.onspin(on);
    if (!on) { cancelAnimationFrame(this.spinId); return; }
    const box = this.partBox();
    if (!this.moved && !box.isEmpty()) {  // far enough that nothing leaves the window on the way round
      const { w, h, rw, rh, dx, dy } = this.room(), pts = this.fitPoints(box), t = this.reach(), [az, elev] = this.pose();
      let r = 0;
      for (let k = 0; k < 24; k++) r = Math.max(r, G.fitDistance(pts, this.controls.target.toArray(), G.direction(az + 15 * k, elev), t * rw / h, t * rh / h));
      const d = this.camera.position.clone().sub(this.controls.target);
      this.camera.position.copy(this.controls.target).add(d.setLength(r));
      this.slide = [0, 0];  // round the middle of the room
      this.place(w, h, dx, dy);
    }
    this.turned();
    let last = performance.now();
    const step = now => {
      if (!this.spinning) return;
      this.controls.update(Math.min(0.1, (now - last) / 1000));
      last = now;
      this.spinId = requestAnimationFrame(step);
    };
    this.spinId = requestAnimationFrame(step);
  }

  // ---- the section -------------------------------------------------------------------------------
  // {axis: 0 | 1 | 2, at: mm, keep: +1 | -1 (the side that stays)}, or null for the whole part.
  setCut(cut) {
    this.cut = cut;
    this.drop("cap");
    // a hair into the kept side: a plane lying exactly in the cells' faces would flicker with them
    const at = cut ? cut.at + cut.keep * 7e-4 * this.partBox().getSize(new THREE.Vector3()).length() : 0;
    const planes = cut ? [new THREE.Plane(new THREE.Vector3().setComponent(cut.axis, cut.keep), -cut.keep * at)] : null;
    for (const m of [this.shapeMat, this.edgeMat]) m.clippingPlanes = planes;
    for (const k of ["solid", "void"]) for (const m of this.groups[k] ? this.groups[k].children : []) m.material.clippingPlanes = planes;
    if (planes && this.groups.shape) this.drawCap(planes, at);
    if (this.live && this.live.rho) this.drawLive();
    this.renderer.shadowMap.needsUpdate = true;
    this.render();
  }

  // The side to leave so that the cut face looks at the reader.
  facing(axis) { return this.camera.position.getComponent(axis) >= this.controls.target.getComponent(axis) ? -1 : 1; }

  liveCut() {
    const c = this.cut, g = this.live && this.live.grid;
    if (!c || !g) return null;
    const [from, to] = G.cutCells(g.shape[c.axis], g.origin_mm[c.axis], g.h_mm, c.at, c.keep);
    return { axis: c.axis, from, to };
  }

  // The solid's cut face, hatched like a drawing's section. The stencil counts back faces up and
  // front faces down along each line of sight: what is left over 0 is inside the solid at the plane.
  drawCap(planes, at) {
    const cap = new THREE.Group(), geo = this.groups.shape.children[0].geometry, box = this.partBox();
    const count = (side, op) => {
      const m = new THREE.Mesh(geo.clone(), new THREE.MeshBasicMaterial({ side, clippingPlanes: planes, colorWrite: false, depthWrite: false, depthTest: false,
        stencilWrite: true, stencilFunc: THREE.AlwaysStencilFunc, stencilFail: op, stencilZFail: op, stencilZPass: op }));
      m.renderOrder = 1;
      return m;
    };
    cap.add(count(THREE.BackSide, THREE.IncrementWrapStencilOp), count(THREE.FrontSide, THREE.DecrementWrapStencilOp));
    const size = 1.1 * box.getSize(new THREE.Vector3()).length(), tex = this.capHatch();
    tex.repeat.set(24, 24);
    const face = new THREE.Mesh(new THREE.PlaneGeometry(size, size), new THREE.MeshBasicMaterial({ map: tex, side: THREE.DoubleSide,
      stencilWrite: true, stencilRef: 0, stencilFunc: THREE.NotEqualStencilFunc, stencilFail: THREE.ZeroStencilOp, stencilZFail: THREE.ZeroStencilOp, stencilZPass: THREE.ZeroStencilOp }));
    face.quaternion.setFromUnitVectors(new THREE.Vector3(0, 0, 1), planes[0].normal.clone().negate());
    face.position.copy(box.getCenter(new THREE.Vector3())).setComponent(this.cut.axis, at);
    face.renderOrder = 1.1;
    face.onAfterRender = r => r.clearStencil();
    cap.add(face);
    this.groups.cap = cap;
    this.scene.add(cap);
  }
  capHatch() {
    if (this.hatchTex) return this.hatchTex;
    const c = document.createElement("canvas"), n = 64;
    c.width = c.height = n;
    const x = c.getContext("2d");
    x.fillStyle = "#" + this.colours.cap.getHexString(); x.fillRect(0, 0, n, n);
    x.strokeStyle = "#" + this.colours.part.getHexString(); x.lineWidth = 5;
    for (const d of [-n, 0, n]) { x.beginPath(); x.moveTo(d - 8, n + 8); x.lineTo(d + n + 8, -8); x.stroke(); }
    const t = this.hatchTex = new THREE.CanvasTexture(c);
    t.colorSpace = THREE.SRGBColorSpace;
    t.wrapS = t.wrapT = THREE.RepeatWrapping;
    t.anisotropy = 4;
    return t;
  }

  // ---- ground, light and colours -------------------------------------------------------------------
  // A faint grid under the part that fades outwards, with the part's shadow on it.
  setGround() {
    this.drop("ground");
    const box = this.partBox();
    if (box.isEmpty()) return;
    const c = box.getCenter(new THREE.Vector3()), size = box.getSize(new THREE.Vector3()), r = Math.max(size.x, size.y, size.z);
    const z = box.min.z - 0.004 * r, R = 1.15 * r, pitch = G.niceLength(r / 7) || 1, grp = new THREE.Group();
    const pos = [], col = [], k = this.colours.line, ink = (x, y) => Math.max(0, 1 - Math.hypot(x - c.x, y - c.y) / R);
    const seg = (x0, y0, x1, y1) => {
      const a0 = ink(x0, y0), a1 = ink(x1, y1);
      if (a0 + a1 <= 0) return;
      pos.push(x0, y0, z, x1, y1, z);
      col.push(k.r, k.g, k.b, a0, k.r, k.g, k.b, a1);
    };
    const i0 = Math.ceil((c.x - R) / pitch), i1 = Math.floor((c.x + R) / pitch), j0 = Math.ceil((c.y - R) / pitch), j1 = Math.floor((c.y + R) / pitch);
    for (let i = i0; i <= i1; i++) for (let j = j0; j <= j1; j++) {
      if (j < j1) seg(i * pitch, j * pitch, i * pitch, (j + 1) * pitch);
      if (i < i1) seg(i * pitch, j * pitch, (i + 1) * pitch, j * pitch);
    }
    const lines = new THREE.BufferGeometry();
    lines.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
    lines.setAttribute("color", new THREE.Float32BufferAttribute(col, 4));
    grp.add(new THREE.LineSegments(lines, new THREE.LineBasicMaterial({ vertexColors: true, transparent: true, depthWrite: false })));
    const floor = new THREE.Mesh(new THREE.PlaneGeometry(8 * r, 8 * r), new THREE.ShadowMaterial({ opacity: this.dark ? 0.5 : 0.16, depthWrite: false }));
    floor.position.set(c.x, c.y, z);
    floor.receiveShadow = true;
    grp.add(floor);
    this.groups.ground = grp;
    this.scene.add(grp);
    // the sun, up on the left of the first view, and a shadow map just large enough for the part
    const rad = 0.75 * size.length(), cam = this.sun.shadow.camera;
    this.sun.target.position.copy(c);
    this.sun.position.copy(c).addScaledVector(V(G.direction(-118, 56)), 4 * rad);
    cam.left = cam.bottom = -rad; cam.right = cam.top = rad; cam.near = rad; cam.far = 8 * rad;
    cam.updateProjectionMatrix();
    this.sun.shadow.normalBias = 0.004 * r;
    this.renderer.shadowMap.needsUpdate = true;
  }

  theme() {
    const cs = getComputedStyle(this.stage), token = (name, or) => new THREE.Color(cs.getPropertyValue(name).trim() || or);
    const bg = token("--v3d-bg", "#eef1f3"), part = token("--part", "#2b4acb"), hsl = {};
    this.dark = bg.getHSL(hsl).l < 0.3;
    const white = new THREE.Color("#ffffff"), black = new THREE.Color("#000000");
    this.colours = { bg, part, line: token("--line-strong", "#a3b0b8"), support: cs.getPropertyValue("--muted").trim() || "#55636c",
      low: part.clone().lerp(white, this.dark ? 0.55 : 0.78), cap: part.clone().lerp(white, this.dark ? 0.45 : 0.62) };
    this.renderer.setClearColor(bg);
    this.shapeMat.color.copy(part);
    this.edgeMat.color.copy(part).lerp(black, 0.75);
    if (this.hatchTex) { this.hatchTex.dispose(); this.hatchTex = null; }
    this.tint();
    if (this.groups.ground) this.setGround();
    if (this.live && this.live.rho) this.drawLive();
    if (this.cut) this.setCut(this.cut);
    if (this.sceneDoc) this.applyLayers();
    this.render();
  }

  // The videos' palette on the page's ground: the pads' slate and the loads that would fade follow the theme.
  ink(colour) { return G.onTheme(colour, this.dark); }
  tint() {
    for (const g of Object.values(this.groups)) g.traverse(o => {
      if (o.userData.support) o.material.color.set(this.colours.support);
      else if (o.material && o.material.userData.engine) o.material.color.copy(rgb(this.ink(o.material.userData.engine)));
    });
    for (const l of this.labelPts || []) l.el.style.setProperty("--c", css(this.ink(l.colour)));
    // the keys of the layers' switches, for the caller's own buttons
    if (this.oninks) this.oninks({ loads: css(this.ink(G.CASE_COLOURS[0])), uncertainty: css(this.ink(G.CASE_COLOURS[0])), supports: this.colours.support,
      solid: css(this.ink(G.KEEP_IN)), void: css(this.ink(G.KEEP_OUT)), heat: css(this.ink(G.HEAT)) });
  }

  resize() {
    const w = this.stage.clientWidth, h = this.stage.clientHeight;
    if (!w || !h) return;
    this.renderer.setSize(w, h, false);
    this.camera.aspect = w / h;
    this.legendState();
    if (this.home && !this.moved) this.fit(this.view || "iso");
    else {
      const { dx, dy } = this.room();
      this.place(w, h, dx, dy);
    }
    this.renderNow();  // a resized canvas is blank until it is drawn again
  }

  // What the stage shows as a canvas, `ratio` px per CSS px: the 3D view with its force labels, scale
  // mark and credits. The caller writes the title and the badges on it.
  picture(ratio = 2) {
    this.stands();  // saved as it looks at rest
    this.dress(0);
    const w = this.stage.clientWidth, h = this.stage.clientHeight, was = this.renderer.getPixelRatio();
    const c = document.createElement("canvas"), x = c.getContext("2d"), cs = getComputedStyle(this.stage), at = this.stage.getBoundingClientRect();
    c.width = w * ratio; c.height = h * ratio;
    this.renderer.setPixelRatio(ratio);
    this.renderNow();
    x.drawImage(this.renderer.domElement, 0, 0, c.width, c.height);
    this.renderer.setPixelRatio(was);
    this.renderNow();
    x.scale(ratio, ratio);
    x.textBaseline = "middle";
    const token = n => cs.getPropertyValue(n).trim();
    for (const l of this.labelPts || []) {
      if (l.el.style.display === "none") continue;
      const r = l.el.getBoundingClientRect(), left = r.left - at.left, top = r.top - at.top;
      x.fillStyle = token("--card"); x.fillRect(left, top, r.width, r.height);
      x.fillStyle = css(this.ink(l.colour)); x.fillRect(left + 4, top + r.height / 2 - 3.5, 7, 7);
      x.fillStyle = token("--fg"); x.font = `600 12px ${cs.fontFamily}`; x.fillText(l.text, left + 15, top + r.height / 2 + 0.5);
    }
    x.fillStyle = token("--muted"); x.font = `400 12px ${cs.fontFamily}`;
    if (this.scaleMm) {
      const y = h - 24, len = this.scalePx;
      x.fillRect(20, y, len, 2); x.fillRect(20, y - 5, 2, 7); x.fillRect(18 + len, y - 5, 2, 7);
      x.fillText(this.scaleText.textContent, 28 + len, y - 1);
    }
    const credit = [...this.credits.children].map(e => e.textContent).join(" · ");
    if (credit) { x.textAlign = "right"; x.fillText(credit, w - 20, h - 24, w - 60 - (this.scalePx || 0) - 80); x.textAlign = "left"; }
    return c;
  }

  drawHud() {
    const m = this.camera.matrixWorldInverse.elements, R = 20;  // its columns are the world axes on screen
    this.axisParts.forEach(({ line, text }, i) => {
      const x = m[4 * i] * R, y = -m[4 * i + 1] * R, short = Math.hypot(x, y) < 5;
      line.setAttribute("x2", x.toFixed(1)); line.setAttribute("y2", y.toFixed(1));
      text.setAttribute("x", (x * 1.4).toFixed(1)); text.setAttribute("y", (y * 1.4).toFixed(1));
      text.style.display = short ? "none" : "";
    });
    const dist = this.camera.position.distanceTo(this.controls.target), px = this.stage.clientHeight / (2 * Math.tan(FOV * Math.PI / 360) * dist);
    const mm = this.home ? G.niceLength(120 / px) : 0;
    this.scaleMm = mm; this.scalePx = mm * px;
    this.scaleEl.hidden = !mm;
    this.scaleBar.style.width = this.scalePx.toFixed(1) + "px";
    this.scaleText.textContent = `${mm} mm`;
  }

  // ---- what a frame costs, and what goes while the view is turned ----
  // The view moved in the reader's hand or on the turntable.
  turns() {
    this.turning = true;
    clearTimeout(this.restTimer);
    this.restTimer = setTimeout(() => { this.stands(); if (this.dressed) this.render(); }, REST_MS);
  }
  stands() { clearTimeout(this.restTimer); this.turning = false; }
  // Sets the renderer to a level of this.pace. 0: as the view is at rest. Above: no shadow, half the pixels a side
  // (at 2 a quarter), and no smoothing, which a WebGL context has for good: the frame is drawn into a plain target of
  // the same context and laid over the canvas (drawPlain).
  dress(level) {
    if (level === this.dressed) return;
    this.dressed = level;
    this.sun.castShadow = !level;
    if (this.groups.ground) this.groups.ground.children[1].visible = !level;  // it shows the shadow only
    this.renderer.setPixelRatio(level ? Math.max(this.ratio / 2 ** level, Math.min(this.ratio, 1) / 4) : this.ratio);
    this.stage.dataset.level = String(level);
  }
  dropPlain() {
    if (!this.plain) return;
    const { target, quad } = this.plain;
    for (const x of [target, quad.geometry, quad.material]) x.dispose();
    this.plain = null;
  }
  drawPlain() {
    const r = this.renderer, size = r.getDrawingBufferSize(new THREE.Vector2());
    if (!this.plain) {
      const target = new THREE.WebGLRenderTarget(size.x, size.y, { samples: 0, stencilBuffer: true, generateMipmaps: false });
      target.texture.colorSpace = THREE.SRGBColorSpace;
      target.isXRRenderTarget = true;  // three.js: the colours and the blending of the canvas, so nothing changes its tone
      const quad = new THREE.Mesh(new THREE.PlaneGeometry(2, 2), new THREE.ShaderMaterial({ uniforms: { t: { value: target.texture } }, depthTest: false, depthWrite: false,
        vertexShader: "varying vec2 at; void main() { at = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }",
        fragmentShader: "uniform sampler2D t; varying vec2 at; void main() { gl_FragColor = vec4(texture2D(t, at).rgb, 1.0); }" }));
      quad.frustumCulled = false;
      this.plain = { target, quad, scene: new THREE.Scene().add(quad), camera: new THREE.Camera() };
    }
    const { target, scene, camera } = this.plain;
    if (target.width !== size.x || target.height !== size.y) target.setSize(size.x, size.y);
    r.setRenderTarget(target);
    r.render(this.scene, this.camera);
    r.setRenderTarget(null);
    r.render(scene, camera);
  }
  // What the frame just drawn costs is known once the graphics have finished it. A frame waits for the one before,
  // so its own time begins where that one ended.
  timed(t0, what) {
    const gl = this.renderer.getContext(), sync = gl.fenceSync && gl.fenceSync(gl.SYNC_GPU_COMMANDS_COMPLETE, 0);
    if (!sync) return;
    gl.flush();
    this.frames.push({ sync, t0, what, level: this.dressed });
    if (this.frames.length === 1) setTimeout(() => this.finished(gl), 4);
  }
  finished(gl) {
    if (gl !== this.renderer.getContext()) return;  // of a context that was given up
    while (this.frames.length) {
      const f = this.frames[0], now = performance.now();
      if (gl.getSyncParameter(f.sync, gl.SYNC_STATUS) !== gl.SIGNALED) {
        if (this.lost || now - f.t0 > LOST_MS) { this.frames = []; return; }
        break;
      }
      gl.deleteSync(f.sync);
      this.frames.shift();
      const ms = now - Math.max(f.t0, this.doneAt);
      this.doneAt = now;
      if (f.what === "turn" && f.level === this.pace.level) this.pace.turned(ms);
      else if (f.what === "rest") this.pace.rested(ms);
    }
    if (this.frames.length) setTimeout(() => this.finished(gl), 4);
  }

  render() {  // many changes in one turn draw one frame
    if (this.frameId) return;
    this.frameId = requestAnimationFrame(() => { this.frameId = 0; this.renderNow(); });
  }

  // Where the legend, the scale mark and the caller's tools lie, in the stage's px.
  coverRects() {
    const at = this.stage.getBoundingClientRect(), own = [this.legendEl, this.credits, this.msg, ...(this.hud ? [this.axes, this.scaleEl] : [])];
    return [...own, ...(this.covers ? this.covers() : [])].map(e => e.getBoundingClientRect()).filter(r => r.width && r.height)
      .map(r => ({ left: r.left - at.left, top: r.top - at.top, right: r.right - at.left, bottom: r.bottom - at.top }));
  }

  renderNow() {
    if (!this.stage.clientWidth || this.lost) return;
    this.head.position.copy(this.camera.position);
    this.head.target.position.copy(this.controls.target);
    // level with the ground its lines pile up into a bar, and from below they cross the part
    if (this.groups.ground) this.groups.ground.visible = this.camera.position.z - this.controls.target.z > 0.04 * this.camera.position.distanceTo(this.controls.target);
    const t0 = performance.now(), gave = this.dressed;
    this.dress(this.turning ? this.pace.level : 0);
    if (this.dressed) this.drawPlain(); else this.renderer.render(this.scene, this.camera);
    if (this.turning || gave) this.timed(t0, this.turning ? "turn" : "rest");
    if (this.hud) { this.hud.hidden = !(this.groups.shape || this.groups.live || this.sceneDoc); this.drawHud(); }
    const w = this.stage.clientWidth, h = this.stage.clientHeight, pts = this.labelPts || [];
    let boxes = pts.map(l => {
      if (!(this.layers[l.layer] && this.lit(l))) return null;
      const v = l.p.clone().project(this.camera), out = !(v.z < 1 && Math.abs(v.x) < 1.05 && Math.abs(v.y) < 1.05);
      if (out && !(this.brief && l.q)) return null;
      if (!l.w) { l.el.style.display = ""; l.w = l.el.offsetWidth; l.h = l.el.offsetHeight; }  // measured once
      return { x: (v.x + 1) / 2 * w, y: (1 - v.y) / 2 * h + (l.dy || 0), w: l.w || 40, h: l.h || 16, out };
    });
    const covers = boxes.some(Boolean) ? this.coverRects() : [];
    let wanted = boxes.filter(Boolean).length, keep;
    if (this.brief) {
      boxes = boxes.map((b, i) => b && this.onStage(pts[i], b, covers, w, h));
      const each = !(this.sel && this.sel.case != null), last = this.labelled || {};
      boxes = each ? G.onePerCase(pts, boxes, covers, w, h, last) : G.spread(boxes, covers, w, h);
      if (each) this.labelled = Object.fromEntries(pts.map((l, i) => [l.case, i]).filter(([, i]) => boxes[i]));
      keep = boxes.map(Boolean);
      if (each) wanted = 0;  // what the other numbers are is in the note
    } else {
      if (wanted) boxes = G.clearLabels(boxes, covers, w, h);
      keep = G.declutter(boxes, pts.length > 16 && !this.sel ? 14 : 4);
    }
    pts.forEach((l, i) => {
      l.el.style.display = keep[i] ? "" : "none";
      if (keep[i]) l.el.style.transform = `translate(${boxes[i].x.toFixed(1)}px, ${boxes[i].y.toFixed(1)}px) translate(-50%, -50%)`;
    });
    const shown = keep.filter(Boolean).length, hidden = Math.max(0, wanted - shown), many = this.brief && new Set(pts.map(l => l.case)).size < pts.length;
    this.stage.dataset.labels = pts.length ? `${shown}/${pts.length}` : "";
    if (this.labelNote) {  // said on screen, not only in the data attribute
      const said = [many && this.layers.loads ? W.labelsNote : "", hidden ? W.hiddenLabels(hidden) : ""].filter(Boolean).join(". ");
      this.labelNote.hidden = !said;
      if (this.labelNote.textContent !== said) this.labelNote.textContent = said;
    }
    if (this.onframe) this.onframe();
  }
  // Where a number stands at its arrow: at the free end, or, where that lies outside the window or under a panel
  // (the frame follows the part, not the arrows), at the first point of the arrow that is seen; null: none is.
  onStage(l, b, covers, w, h) {
    const seen = (x, y) => x > 0 && x < w && y > 0 && y < h && !covers.some(c => x > c.left && x < c.right && y > c.top && y < c.bottom);
    if (!b.out && (!l.q || seen(b.x, b.y))) return b;
    for (let k = 1; k < 10; k++) {
      const v = l.p.clone().lerp(l.q, k / 10).project(this.camera), x = (v.x + 1) / 2 * w, y = (1 - v.y) / 2 * h;
      if (v.z < 1 && seen(x, y)) return { ...b, x, y };
    }
    return b.out ? null : b;
  }
}
