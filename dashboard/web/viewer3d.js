// The dashboard's 3D view of a run's design: its design.stl with the conditions of its scene.json
// (loads, supports, uncertainty) drawn in the visual language of the videos (scene-geom.js ports
// src/trabec/viz/overlays.py). Loaded on demand by app.js; three.js 0.187.0 is vendored under
// vendor/three (MIT, see vendor/three/LICENSE) and found through the import map in index.html,
// so the page needs no network beyond the dashboard itself. Every text reaches the page as
// textContent; nothing is parsed as HTML. Renders on demand (orbit, zoom, resize), not in a loop.
// Layers: loads, supports, uncertainty (as in the videos) and the viewer's own heat (heat input
// boxes, cooled pads), solid (keep-in cells) and void (keep-out cells); the masks are drawn as one
// InstancedMesh each, and a mask over MAX_MASK_CELLS cells is not drawn at all (its layer stays
// off and the legend says so). The stage's data-layers names the layers on and drawn.
// Live mode (loadLive / updateLive): a running optimisation's latest density as instanced voxels
// (the surface cells at or above a threshold, live-geom.js), updated in place on each frame.
// Access: the canvas takes the keyboard focus (arrows orbit, + and - zoom, 0 or Home goes back to
// the first view) and its aria-label says in words what is drawn (the legend's rows); force
// labels that would overlap on screen are left out (G.declutter, the stage's data-labels says
// "shown/all"); on a narrow stage the legend folds into a [범례] button.

import * as THREE from "three";
import { STLLoader } from "./vendor/three/addons/STLLoader.js";
import { OrbitControls } from "./vendor/three/addons/OrbitControls.js";
import * as G from "./scene-geom.js";
import * as L from "./live-geom.js";

export const MAX_STL_BYTES = 50 * 1024 * 1024;  // dashboard/files.py MAX_STL_BYTES
const FOV = 28, AZIMUTH = -60, ELEVATION = 28, MARGIN = 1.06;  // render.Camera defaults (z up)
const UP = new THREE.Vector3(0, 1, 0);
export const LAYERS = ["loads", "supports", "uncertainty", "solid", "void", "heat"];
export const MAX_MASK_CELLS = 50000;
const MASK_SIZE = 0.98, SOLID_OPACITY = 0.35;  // a mask cube's side, as a share of h
const MASK_NAMES = { solid: "고체(유지)", void: "비움" };
const KEY_STEP = Math.PI / 24, KEY_ZOOM = 1.15;  // one key press: 7.5 degrees, or 15 % closer
const KEYS_HINT = "화살표 키로 돌리고 +와 -로 확대·축소하며 0으로 처음 시점으로 돌아갑니다.";
const NONE = () => Object.fromEntries(LAYERS.map(k => [k, false]));

const LIVE_LOW = [0.86, 0.87, 0.9];  // colour of a cell at the threshold; full density is G.MATERIAL
const V = a => a && a.isVector3 ? a.clone() : new THREE.Vector3(a[0], a[1], a[2]);  // array or Vector3
const rgb = c => new THREE.Color().setRGB(c[0], c[1], c[2], THREE.SRGBColorSpace);
function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}

// ---- meshes for the overlay items -------------------------------------------------------------
function solid(colour, opacity = 1) {
  return new THREE.MeshStandardMaterial({ color: rgb(colour), roughness: 0.55, metalness: 0,
    transparent: opacity < 1, opacity, depthWrite: opacity >= 1 });
}
function flat(colour, opacity) {
  return new THREE.MeshBasicMaterial({ color: rgb(colour), transparent: true, opacity, side: THREE.DoubleSide, depthWrite: false });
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
function boxMesh(b) {
  const size = b.hi.map((h, i) => h - b.lo[i]), mid = b.hi.map((h, i) => (h + b.lo[i]) / 2);
  const mat = new THREE.MeshStandardMaterial({ color: rgb(b.colour), map: hatch(), roughness: 0.8, metalness: 0 });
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
    ? new THREE.MeshBasicMaterial({ color: rgb(G.KEEP_OUT), wireframe: true })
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
  const s = svg("svg", { width: 30, height: 14, viewBox: "0 0 30 14", "aria-hidden": "true" }), c = css(colour);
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
    new THREE.LineBasicMaterial({ color: rgb(G.SUPPORT), transparent: true, opacity: 0.45 }));
  edges.position.copy(V(lo).add(V(hi)).multiplyScalar(0.5));
  const grp = new THREE.Group();
  grp.add(edges);
  return grp;
}

// ---- the viewer -------------------------------------------------------------------------------
export class Viewer {
  constructor(stage) {
    this.stage = stage;
    this.renderer = new THREE.WebGLRenderer({ antialias: true });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    const canvas = this.renderer.domElement;
    canvas.className = "v3d-canvas";
    canvas.tabIndex = 0;
    // it takes the focus and its own keys: an application region, labelled in words (describe)
    canvas.setAttribute("role", "application");
    canvas.setAttribute("aria-roledescription", "3D 보기");
    canvas.addEventListener("keydown", e => this.key3d(e));
    this.labels = el("div", "v3d-labels");
    this.legendEl = el("div", "v3d-legend");
    this.credits = el("div", "v3d-credits");
    this.msg = el("div", "v3d-msg");
    stage.append(this.renderer.domElement, this.labels, this.legendEl, this.credits, this.msg);
    this.scene = new THREE.Scene();
    this.camera = new THREE.PerspectiveCamera(FOV, 1, 0.1, 1e6);
    this.camera.up.set(0, 0, 1);
    this.scene.add(new THREE.HemisphereLight(0xffffff, 0x7d8494, 1.9));
    this.key = new THREE.DirectionalLight(0xffffff, 1.9);
    this.scene.add(this.key, this.key.target);
    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.addEventListener("change", () => this.render());
    this.controls.addEventListener("start", () => { this.moved = true; });
    this.layers = { loads: true, supports: true, uncertainty: true, solid: false, void: false, heat: true };
    this.has = NONE();
    this.refused = {};  // layer -> its mask's cell count, for a mask over MAX_MASK_CELLS
    this.groups = {};
    this.items = null;
    this.sceneDoc = null;
    new ResizeObserver(() => this.resize()).observe(stage);
    this.theme();
    this.describe();
  }

  // The keyboard's orbit: arrows turn the view about the target, + and - zoom, 0 or Home resets.
  key3d(e) {
    if (e.altKey || e.ctrlKey || e.metaKey) return;
    const c = this.controls, k = e.key;
    if (k === "ArrowLeft") c.rotateLeft(KEY_STEP);
    else if (k === "ArrowRight") c.rotateLeft(-KEY_STEP);
    else if (k === "ArrowUp") c.rotateUp(KEY_STEP);
    else if (k === "ArrowDown") c.rotateUp(-KEY_STEP);
    else if (k === "+" || k === "=") c.dollyIn(KEY_ZOOM);
    else if (k === "-" || k === "_") c.dollyOut(KEY_ZOOM);
    else if (k === "0" || k === "Home") { this.reset(); e.preventDefault(); return; }
    else return;
    e.preventDefault();  // the page does not scroll under the view
    this.moved = true;
  }

  // The canvas's text alternative: what is drawn, in the legend's words, and how to turn it.
  describe() {
    const parts = [];
    if (this.groups.shape) parts.push("설계 형상");
    if (this.live) parts.push(`실시간 밀도(기준 ${this.live.threshold.toFixed(2)} 이상)`);
    if (this.sceneDoc) {
      const visible = Object.fromEntries(LAYERS.map(k => [k, this.drawn(k)]));
      const { rows } = G.legend(this.sceneDoc, visible, this.has);
      parts.push(rows.length ? "조건: " + rows.map(r => r.text.replace(/\s+/g, " ")).join(", ") : "조건");
    }
    this.renderer.domElement.setAttribute("aria-label",
      `3D 보기${parts.length ? " — " + parts.join(". ") : " — 아직 그린 것이 없습니다"}. ${KEYS_HINT}`);
  }

  message(text, kind) {
    this.msg.textContent = text || "";
    this.msg.className = "v3d-msg" + (kind ? " " + kind : "") + (text ? "" : " hidden");
  }

  drop(key) {  // remove a group and free its GPU buffers (the shared shape and voxel materials stay)
    const g = this.groups[key];
    if (!g) return;
    this.scene.remove(g);
    g.traverse(o => {
      if (o.isInstancedMesh) o.dispose();
      if (o.geometry) o.geometry.dispose();
      if (o.material && o.material !== this.shapeMat && o.material !== this.liveMat) o.material.dispose();
    });
    delete this.groups[key];
  }

  clear() {
    for (const k of Object.keys(this.groups)) this.drop(k);
    this.live = null;
    this.items = null;
    this.sceneDoc = null;
    this.labels.replaceChildren();
    this.labelPts = [];
    this.legendEl.replaceChildren();
    this.legendEl.classList.add("hidden");
    this.credits.replaceChildren();
    this.has = NONE();
    this.refused = {};
    this.stage.dataset.layers = "";
    this.stage.dataset.labels = "";
    this.describe();
  }

  // Returns {stl: {bytes, triangles, seconds}, scene: doc | null, sceneError: text | null, has},
  // or null when another load started meanwhile (that one owns the view).
  async load(run) {
    const token = this.token = (this.token || 0) + 1;
    const stale = () => token !== this.token;
    this.clear();
    const info = { stl: null, scene: null, sceneError: null, has: NONE(), refused: {} };
    const design = run.design;
    if (design.too_large || design.bytes > MAX_STL_BYTES) {
      this.message(`STL 파일이 ${(design.bytes / 1e6).toFixed(1)} MB로 상한 50 MB를 넘어 보여 드리지 않습니다.`, "err");
      return info;
    }
    this.message("설계 형상을 불러오는 중입니다…");
    const t0 = performance.now();
    const r = await fetch(design.url);
    if (!r.ok) throw new Error(r.status === 413 ? await r.text() : `설계 파일을 받지 못했습니다 (HTTP ${r.status}).`);
    const buf = await r.arrayBuffer();
    if (stale()) return null;
    if (buf.byteLength > MAX_STL_BYTES) throw new Error("STL 파일이 상한 50 MB를 넘어 보여 드리지 않습니다.");
    let geo;
    try { geo = new STLLoader().parse(buf); } catch (e) { throw new Error("STL 파일을 읽지 못했습니다 (" + (e && e.message || e) + ")."); }
    const n = geo.getAttribute("normal");
    if (!n || (n.count && n.getX(0) === 0 && n.getY(0) === 0 && n.getZ(0) === 0)) geo.computeVertexNormals();  // once
    geo.computeBoundingBox();
    if (!geo.getAttribute("position") || !geo.getAttribute("position").count) throw new Error("STL 파일에 삼각형이 없습니다.");
    this.shapeMat = this.shapeMat || new THREE.MeshStandardMaterial({ color: rgb(G.MATERIAL), roughness: 0.5, metalness: 0.05, side: THREE.DoubleSide });
    const shape = new THREE.Group();
    shape.add(new THREE.Mesh(geo, this.shapeMat));
    this.groups.shape = shape;
    this.scene.add(shape);
    info.stl = { bytes: buf.byteLength, triangles: geo.getAttribute("position").count / 3, seconds: (performance.now() - t0) / 1000 };

    if (!await this.loadScene(run, info, stale)) return null;
    this.fit();
    this.message(info.sceneError ? "조건을 그리지 못했습니다: " + info.sceneError : run.scene ? "" : "조건 기록 없음",
      info.sceneError ? "err" : run.scene ? null : "note");
    this.render();
    return info;
  }

  // The run's scene.json into `info` ({scene, sceneError, has}); false when a newer load started.
  async loadScene(run, info, stale) {
    if (!run.scene) return true;
    try {
      const sr = await fetch(run.scene.url);
      let body = null;
      try { body = await sr.json(); } catch (e) { throw new Error("scene.json이 올바른 JSON이 아닙니다."); }
      if (stale()) return false;
      if (!sr.ok) throw new Error((body && body.error) || `scene.json을 받지 못했습니다 (HTTP ${sr.status}).`);
      this.drawScene(G.validateScene(body));
      info.scene = body;
      info.has = this.has;
      info.refused = this.refused;
    } catch (e) {
      if (stale()) return false;  // a newer load owns the view: leave its overlays alone
      this.clearScene();
      info.sceneError = (e && e.message) || String(e);
    }
    return true;
  }

  // ---- live mode -------------------------------------------------------------------------------
  // Clears the view and draws the run's conditions (live/scene.json) when it has them; the shape
  // comes with updateLive. Returns {scene, sceneError, has}, or null when another load started.
  async loadLive(run) {
    const token = this.token = (this.token || 0) + 1;
    const stale = () => token !== this.token;
    const threshold = this.live ? this.live.threshold : 0.5;
    this.clear();
    this.live = { threshold, grid: null, rho: null, key: null, shown: 0 };
    const info = { scene: null, sceneError: null, has: NONE(), refused: {} };
    this.message("첫 프레임을 기다리는 중입니다…");
    if (!await this.loadScene(run, info, stale)) return null;
    if (info.scene) this.fit();
    this.render();
    return info;
  }

  // One frame: `frame.grid` places the cells, `rho` (Uint8Array, one per cell) is the density.
  // The voxel mesh is reused (grown only when a frame shows more cells than it holds); the camera
  // is fitted on the first frame (or a new grid) only, so the reader's orbit stays.
  updateLive(frame, rho) {
    if (!this.live) throw new Error("실시간 보기가 열려 있지 않습니다.");
    const g = frame.grid, key = JSON.stringify(g);
    const n = g.shape[0] * g.shape[1] * g.shape[2];
    if (rho.length !== n) throw new Error(`밀도 칸 수(${rho.length})가 격자 ${g.shape.join("×")}의 칸 수(${n})와 맞지 않습니다.`);
    const newGrid = key !== this.live.key;
    if (newGrid && this.groups.live) this.drop("live");
    this.live.grid = g; this.live.rho = rho; this.live.key = key;
    this.drawLive();
    if (newGrid) this.fit();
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
    const lv = this.live, g = lv.grid, cells = L.surfaceCells(lv.rho, g.shape, lv.threshold);
    let mesh = this.groups.live && this.groups.live.children[0];
    if (!mesh || mesh.instanceMatrix.count < cells.length) {
      const cap = Math.max(cells.length, mesh ? 2 * mesh.instanceMatrix.count : 1024);
      if (this.groups.live) this.drop("live");
      const geo = new THREE.BoxGeometry(g.h_mm, g.h_mm, g.h_mm);
      this.liveMat = this.liveMat || new THREE.MeshStandardMaterial({ roughness: 0.6, metalness: 0.02 });
      mesh = new THREE.InstancedMesh(geo, this.liveMat, cap);
      mesh.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
      mesh.frustumCulled = false;  // the bounds change every frame
      const grp = new THREE.Group();
      grp.add(mesh);
      this.groups.live = grp;
      this.scene.add(grp);
    }
    const m = new THREE.Matrix4(), c = new THREE.Color(), lo = rgb(LIVE_LOW), hi = rgb(G.MATERIAL);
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
    this.describe();
    this.message(cells.length ? "" : "기준 밀도 이상인 칸이 없습니다. 기준을 낮춰 보세요.", cells.length ? null : "note");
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
    for (const a of items.arrows) groups[a.layer].add(arrowMesh(a));
    for (const g of items.rings) groups[g.layer].add(ringMesh(g));
    for (const f of items.fans) groups[f.layer].add(fanMesh(f));
    for (const c of items.cones) groups[c.layer].add(coneMesh(c));
    for (const l of items.lines) groups[l.layer].add(rod(l.a, l.b, l.radius, flat(l.colour, l.opacity)));
    for (const b of items.boxes) groups[b.layer].add(boxMesh(b));
    for (const b of items.heat) groups.heat.add(heatMesh(b));
    for (const b of items.cooled) groups.heat.add(boxMesh(b));
    this.has = G.hasLayers(doc);
    this.refused = {};
    for (const k of ["solid", "void"]) {
      if (!this.has[k]) continue;
      const n = G.maskCount(doc, k);  // counted first: an over-cap mask is never decoded into cells
      if (n > MAX_MASK_CELLS) this.refused[k] = n;
      else groups[k].add(maskMesh(G.maskCells(doc, k), doc.grid, k));
    }
    for (const [k, g] of Object.entries(groups)) { this.groups[k] = g; this.scene.add(g); }
    this.items = items;
    this.sceneDoc = doc;
    // N labels at the free end of each arrow (away from the body), moment labels at rings
    this.labelPts = [];
    for (const a of items.arrows) {
      const at = a.push ? a.start : a.end;  // a push arrow's free end is its tail
      this.labelPts.push({ p: V(at), text: `${G.g3(a.force)} N`, colour: a.colour, layer: a.layer });
    }
    for (const g of items.rings) this.labelPts.push({ p: V(g.centre), text: `${G.g3(g.moment)} N·mm`, colour: g.colour, layer: g.layer });
    // labels at (almost) one point, e.g. side-by-side arrows of several cases, stack downwards
    const near = 3 * items.sizes.tipR;
    this.labelPts.forEach((l, i) => {
      l.dy = 18 * this.labelPts.slice(0, i).filter(o => o.layer === l.layer && o.p.distanceTo(l.p) < near).length;
    });
    this.labels.replaceChildren(...this.labelPts.map(l => { const e = el("span", "v3d-label", l.text); e.style.borderColor = css(l.colour); l.el = e; return e; }));
    this.credits.replaceChildren(...(doc.credits || []).map(c => el("div", null, c)));
    this.applyLayers();
  }

  // The problem editor's condition preview: a scene.json with no shape. Replaces the conditions
  // drawn before; the camera keeps the reader's orbit unless `refit` (a new start) or nothing has
  // been fitted yet. Returns {scene, sceneError, has, refused} like load().
  showScene(doc, refit = false) {
    this.token = (this.token || 0) + 1;  // a load still in flight gives way
    G.validateScene(doc);
    this.clearScene();
    this.drop("frame");
    this.drawScene(doc);
    this.groups.frame = gridFrame(doc);  // with no shape, the grid's outline places the conditions
    this.scene.add(this.groups.frame);
    if (refit || !this.home) this.fit();
    this.message("");
    this.render();
    return { scene: doc, sceneError: null, has: this.has, refused: this.refused };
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
    if (!this.sceneDoc) { this.legendEl.classList.add("hidden"); return; }
    const visible = Object.fromEntries(LAYERS.map(k => [k, this.drawn(k)]));
    const { rows, notes } = G.legend(this.sceneDoc, visible, this.has);  // masks decoded once, in drawScene
    for (const [k, n] of Object.entries(this.refused))
      notes.push(`${MASK_NAMES[k]}: ${n.toLocaleString("ko-KR")}칸 — 셀이 많아 그리지 않았습니다 (상한 ${MAX_MASK_CELLS.toLocaleString("ko-KR")}칸)`);
    this.legendEl.classList.toggle("hidden", !rows.length && !notes.length);
    // on a narrow stage (CSS container query) only the button shows until it is pressed
    const tog = el("button", "v3d-legend-tog", "범례");
    tog.type = "button";
    tog.setAttribute("aria-expanded", String(this.legendEl.classList.contains("open")));
    tog.addEventListener("click", () => {
      const open = this.legendEl.classList.toggle("open");
      tog.setAttribute("aria-expanded", String(open));
    });
    const body = el("div", "v3d-legend-body");
    this.labelNote = el("div", "note v3d-label-note");  // force labels left out (render fills it)
    this.labelNote.hidden = true;
    body.append(...rows.map(r => { const d = el("div", "row"); d.append(icon(r.kind, r.colour), el("span", null, r.text)); return d; }),
      ...notes.map(t => el("div", "note", t)), this.labelNote);
    this.legendEl.replaceChildren(tog, body);
    this.describe();
  }

  // The camera of the videos: azimuth -60, elevation 28 (z up), distance fitting the box of the
  // shape, the grid and every overlay.
  fit() {
    const box = new THREE.Box3();
    if (this.groups.shape) box.expandByObject(this.groups.shape);
    if (this.live && this.live.grid) {
      const [lo, hi] = L.gridBox(this.live.grid);
      box.expandByPoint(V(lo)).expandByPoint(V(hi));
    }
    if (this.sceneDoc) {
      const [lo, hi] = G.extent(this.sceneDoc);
      box.expandByPoint(V(lo)).expandByPoint(V(hi));
      for (const k of ["loads", "supports", "uncertainty", "heat"]) if (this.groups[k]) box.expandByObject(this.groups[k]);
    }
    if (box.isEmpty()) return;
    const sphere = box.getBoundingSphere(new THREE.Sphere());
    const az = AZIMUTH * Math.PI / 180, el_ = ELEVATION * Math.PI / 180;
    const dir = new THREE.Vector3(Math.cos(el_) * Math.cos(az), Math.cos(el_) * Math.sin(az), Math.sin(el_));
    const fovMin = Math.min(FOV, FOV * Math.max(this.camera.aspect, 1e-3)) * Math.PI / 180;  // narrower of the two
    const dist = MARGIN * sphere.radius / Math.sin(fovMin / 2);
    this.home = { target: sphere.center.clone(), position: sphere.center.clone().addScaledVector(dir, dist) };
    this.camera.near = Math.max(dist / 1000, 0.01);
    this.camera.far = dist * 100;
    this.reset();
  }

  reset() {
    if (!this.home) return;
    this.moved = false;
    this.camera.position.copy(this.home.position);
    this.controls.target.copy(this.home.target);
    this.camera.updateProjectionMatrix();
    this.controls.update();
    this.render();
  }

  theme() {
    const cs = getComputedStyle(this.stage);
    const bg = cs.getPropertyValue("--v3d-bg").trim() || "#ececea";
    this.renderer.setClearColor(new THREE.Color(bg));
    this.render();
  }

  resize() {
    const w = this.stage.clientWidth, h = this.stage.clientHeight;
    if (!w || !h) return;
    this.renderer.setSize(w, h, false);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    if (this.home && !this.moved) this.fit();
    this.render();
  }

  render() {
    if (!this.stage.clientWidth) return;
    this.key.position.copy(this.camera.position);
    this.key.target.position.copy(this.controls.target);
    this.renderer.render(this.scene, this.camera);
    const w = this.stage.clientWidth, h = this.stage.clientHeight, pts = this.labelPts || [];
    const boxes = pts.map(l => {
      const v = l.p.clone().project(this.camera);
      if (!(this.layers[l.layer] && v.z < 1 && Math.abs(v.x) < 1.05 && Math.abs(v.y) < 1.05)) return null;
      if (!l.w) { l.el.style.display = ""; l.w = l.el.offsetWidth; l.h = l.el.offsetHeight; }  // measured once
      return { x: (v.x + 1) / 2 * w, y: (1 - v.y) / 2 * h + (l.dy || 0), w: l.w || 40, h: l.h || 16 };
    });
    const keep = G.declutter(boxes);
    pts.forEach((l, i) => {
      l.el.style.display = keep[i] ? "" : "none";
      if (keep[i]) l.el.style.transform = `translate(${boxes[i].x.toFixed(1)}px, ${boxes[i].y.toFixed(1)}px) translate(-50%, -50%)`;
    });
    const shown = keep.filter(Boolean).length, hidden = boxes.filter(Boolean).length - shown;
    this.stage.dataset.labels = pts.length ? `${shown}/${pts.length}` : "";
    if (this.labelNote) {  // said on screen, not only in the data attribute
      this.labelNote.hidden = !hidden;
      this.labelNote.textContent = hidden ? `겹치는 힘 숫자 ${hidden}개는 숨겼습니다 (돌리거나 확대하면 보입니다)` : "";
    }
  }
}
