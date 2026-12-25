// trabec research dashboard: one picture or video of the gallery at full size, or two pictures side
// by side. media.js draws the library and hands over entries ({m, r, v}: a file, its run, its state).
// A classic script of the page, loaded in index.html's order; it shares app.js's and ui.js's helpers.
"use strict";

// ---- pure helpers (tests/dashboard/test_gallery_js.py runs them under node) ----------------------
const LB_MAX = 16;  // times the fitted size
// The view {s, x, y}: scale and offset (px) of a picture fitted into the middle of its pane. Zooms
// by k and keeps the point (px, py), measured from the pane's middle, under the pointer.
function lbZoom(v, k, px, py) {
  const s = Math.min(LB_MAX, Math.max(1, v.s * k)), r = s / v.s;
  return { s, x: px - (px - v.x) * r, y: py - (py - v.y) * r };
}
// Keeps the picture (w x h when fitted) covering its pane (pw x ph), or centred where it is smaller.
function lbClamp(v, w, h, pw, ph) {
  const mx = Math.max(0, (w * v.s - pw) / 2), my = Math.max(0, (h * v.s - ph) / 2);
  return { s: v.s, x: Math.min(mx, Math.max(-mx, v.x)), y: Math.min(my, Math.max(-my, v.y)) };
}
// "#/gallery/<id>" opens a picture, "#/gallery/<id>~<id>" two side by side; else null.
function lbIds(hash) {
  const m = /^#\/gallery\/([0-9a-f]{8,128})(?:~([0-9a-f]{8,128}))?$/.exec(hash);
  return m ? [m[1], m[2]].filter(Boolean) : null;
}

// Whether a swipe that starts at y may turn the page: not on the strip along a film's lower edge (box:
// its top and bottom), where the browser draws the film's own controls and a finger seeks.
const LB_SEEK = 72;
const lbSwipes = (film, y, box) => !film || y < box.bottom - LB_SEEK;

// Upright, a phone has the tools at its foot; on its side they stand between the picture and its controls.
const LB_SMALL = matchMedia("(max-width: 900px), (max-height: 500px)"), LB_SIDE = matchMedia("(max-height: 500px) and (orientation: landscape)");
// A desk at 400 % zoom: the picture has the whole width, and every control but 닫기 is behind 더보기.
const LB_TINY = matchMedia("(max-width: 560px) and (max-height: 500px) and (orientation: landscape)");
const LB = { list: [], on: [], at: 0, view: { s: 1, x: 0, y: 0 }, layer: null, strip: null, raw: false };
// LB.on: the entries on the stage (one, or two when comparing); LB.at: which one the arrows change

// ---- open, move, compare, close --------------------------------------------------------------------
// options: other (an entry to compare with), play (start the video)
function openLb(entry, list, { other = null, play = false } = {}) {
  LB.list = list;
  LB.on = other ? [entry, other] : [entry];
  LB.at = other ? 1 : 0;
  LB.infoTwo = false;
  const lb = $("lb"), fresh = !lb.open, from = HIST.adopt ? null : entry.m.id;  // null: from a link, no tile was pressed
  const l = LB.layer = layer({ dialog: lb, address: lbAddress(), again: () => lbFromAddress(l.hash), onclose: () => lbClosed(from) });
  lbStage(play);
  if (fresh) $("lb-media").focus({ preventScroll: true });
  lbFollow();  // the tile pressed may have been about to change
}
const lbAddress = () => "#/gallery/" + LB.on.map(e => e.m.id).join("~");
function lbClosed(from) {
  const seen = LB.on[LB.at].m.id;
  fill($("lb-media"));  // a video stops with its element
  if (seen === from) return;  // back where the reader pressed: nothing to find again
  // The gallery stands at the last picture seen. The browser's step back restores its older scroll, so
  // it is looked up once more after that.
  const reveal = () => { if (!$("lb").open && VIEW === "gallery") galleryReveal(seen); }, late = () => requestAnimationFrame(reveal);
  reveal();
  addEventListener("popstate", late, { once: true });
  setTimeout(() => removeEventListener("popstate", late), 500);
}
const lbIndex = e => LB.list.findIndex(x => galleryKey(x.m) === galleryKey(e.m));
function lbShow(entry) {  // in the active place; the other picture of a comparison stays
  if (LB.on.length > 1 && (entry.m.media !== "image" || LB.on[1 - LB.at].m.id === entry.m.id)) return;
  LB.on[LB.at] = entry;
  lbStage();
  said(galleryName(entry));
}
function lbStep(d) {
  const n = LB.list.length, two = LB.on.length > 1;
  let i = lbIndex(LB.on[LB.at]);
  if (i < 0) i = d > 0 ? -1 : n;  // an older version is not in the list: enter it from its end
  for (let k = 0; k < n; k++) {
    i = (i + d + n) % n;
    const e = LB.list[i];
    if (!two || (e.m.media === "image" && e.m.id !== LB.on[1 - LB.at].m.id)) return lbShow(e);
  }
}
function lbEnd(d) {  // d 1: the first picture of the list, -1: the last
  const e = (d > 0 ? LB.list : [...LB.list].reverse()).find(x => LB.on.length < 2 || (x.m.media === "image" && x.m.id !== LB.on[1 - LB.at].m.id));
  if (e && e.m.id !== LB.on[LB.at].m.id) lbShow(e);
}
function lbCompare(other = null) {  // on: with `other` or the likeliest partner; off: the active one stays
  if (LB.on.length > 1 && !other) { LB.on = [LB.on[LB.at]]; LB.at = 0; return lbStage(); }
  const e = LB.on[LB.at], i = lbIndex(e), older = galleryOlder(e);
  const o = other || (i < 0 ? LB.list.find(x => x.m.media === "image") : galleryPartner(LB.list, i, older));
  if (!o) return;
  LB.on = [e, o];
  LB.at = 1;
  LB.infoTwo = false;
  lbStage();
}
function lbFromAddress(hash) {  // for ui.js layerAddress: null while the library is still loading
  if (!D.media) return null;
  const ids = lbIds(hash) || [], a = ids[0] ? galleryFind(ids[0], true) : null, b = ids[1] ? galleryFind(ids[1]) : null;
  if (!a) {
    toast("이 주소의 그림을 찾지 못했습니다. 지워졌거나 옮겨졌을 수 있습니다.");
    return false;
  }
  openLb(a.entry, a.list, { other: b && b.entry });
}

// ---- the stage -----------------------------------------------------------------------------------------
const LB_FROM = { path: "폴더나 파일 이름", recording: "영상의 기록 파일", provenance: "영상의 출처 파일" };  // else the record's own file name
// A picture is named by its run (problem and h), then the run's folder, then which figure it is.
const lbTitle = e => { const w = galleryWhat(e); return e.run ? `${runTitle(e.run)} ${w.figure}` : w.figure; };
// `draw()` with the keyboard's place kept: what is gone leaves the focus to the picture.
const lbKeep = draw => keepFocus($("lb"), draw, () => $("lb-media"));
function lbWho(e) {
  const w = galleryWhat(e);
  const dir = w.label.querySelector && w.label.querySelector(".dir");  // with the mark, so that a narrow head has two lines, not three
  if (dir) dir.title = dir.textContent;
  return [w.label, " ", h("span", { class: "lb-sub" }, dir, " ", e.run ? h("span", { class: "muted lb-fig" }, w.figure) : null, " ", trabecVer.chipFor(e.m))];
}
// The files on the stage and in the strip, after an answer of the server: one that was written again is shown in the
// place of the old one, with its new words, as soon as it is here. Zoom, place in the list and a film's time stay.
addEventListener("fileschanged", lbFollow);
const lbAlike = (a, b) => a === b || JSON.stringify(a) === JSON.stringify(b);
const lbSame = (a, b) => a.v === b.v && a.t === b.t && lbAlike(a.m, b.m) && lbAlike(a.run, b.run);
function lbFollow() {
  if (!$("lb").open || !D.media) return;
  const seen = new Map(), now = e => { const k = galleryKey(e.m); if (!seen.has(k)) { const n = galleryNow(e); seen.set(k, lbSame(e, n) ? e : n); } return seen.get(k); };
  const list = LB.list.map(now);
  if (list.some((e, i) => e !== LB.list[i])) {
    const cells = LB.strip === LB.list ? [...$("lb-strip").children] : [], old = LB.list;
    LB.list = list;
    if (cells.length) {
      LB.strip = list;
      list.forEach((e, i) => { if (e !== old[i]) gallerySwap(cells[i], lbCell(e, i), lbStripAt); });
    }
  }
  LB.on.forEach((e, i) => {
    const next = now(e);
    if (next === e) return;
    const pane = $("lb-media").children[i];
    if (next.m.url === e.m.url && LB.on.length < 2) {  // the same file with other words
      const el = pane.querySelector("img, video");
      LB.on[i] = next;
      if (el) el.setAttribute(el.localName === "img" ? "alt" : "aria-label", galleryName(next));
      lbKeep(() => lbWords(true));
      return;
    }
    const fresh = lbPane(next, i, LB.on.length > 1, false), film = pane.querySelector("video"), v = fresh.querySelector("video");
    gallerySwap(pane, fresh, () => {
      if (!fresh.isConnected) return;  // another picture was chosen meanwhile
      LB.on[i] = next;
      if (film && v) {
        v.currentTime = Math.min(film.currentTime, Number.isFinite(v.duration) ? v.duration : film.currentTime);
        Object.assign(v, { muted: film.muted, volume: film.volume });
        if (!film.paused) v.play().catch(() => { /* the controls stay */ });
      }
      lbLooks();
      lbApply();
      lbKeep(() => lbWords(true));
      lbFollow();  // and once more meanwhile
    });
  });
}
function lbPane(e, i, two, play) {
  const url = mediaUrl(e.m.url), box = h("div", { class: "lb-view pic full" }), again = true;
  if (url && e.m.media === "video") {
    const rate = () => { v.playbackRate = Number(pref("gallery.rate", 1)) || 1; };
    const v = galleryPlate(e.m, { again, onload: rate, attrs: { "aria-label": galleryName(e), tabindex: null, controls: true, loop: true, preload: "metadata" } });
    const start = () => { if (v.currentTime <= 0.6) v.currentTime = 0; v.play().catch(() => { /* the controls stay */ }); };
    const big = h("button", { type: "button", class: "lb-play", "aria-label": "재생", onclick: start }, glyph("play"));
    v.addEventListener("play", () => { rate(); if (document.activeElement === big) v.focus({ preventScroll: true }); big.remove(); });
    add(box, [v, big]);
    v.src = url + "#t=0.5";
    if (play) start();
  } else {
    const img = galleryPlate(e.m, { again, eager: true, onload: () => { lbApply(); lbInfo(); }, onlost: () => { if (img.isConnected) lbLooks(); }, attrs: { alt: galleryName(e) } });
    box.append(img);
    if (url) galleryLook(img, e.m, () => { if (img.isConnected) lbLooks(); });
  }
  return h("div", { class: "lb-pane" }, two ? h("button", { type: "button", class: "lb-who", "data-f": "who" + i, "aria-pressed": String(i === LB.at), "aria-label": galleryName(e),
    title: "목록과 화살표로 이쪽 그림을 바꿉니다", onclick: () => lbActive(i) }, lbWho(e)) : null, box);
}
function lbStage(play = false) {
  const walking = $("lb-strip").contains(document.activeElement);  // the arrows take the focus along the strip
  lbKeep(() => lbDraw(play));
  const at = walking && $("lb-strip").querySelector("[aria-current]");
  if (at) at.focus({ preventScroll: true });
}
function lbDraw(play) {
  const two = LB.on.length > 1, stage = $("lb-media");
  LB.view = { s: 1, x: 0, y: 0 };
  stage.dataset.two = String(two);
  fill(stage, LB.on.map((x, k) => lbPane(x, k, two, play)));
  lbLooks();
  lbWords();
}
function lbWords(still = false) {  // all that stands around the stage; still: the strip is not scrolled
  const two = LB.on.length > 1, e = LB.on[LB.at], stage = $("lb-media"), video = !two && e.m.media === "video";
  stage.setAttribute("aria-label", (two ? "두 그림 비교: " : "") + LB.on.map(galleryName).join(" / "));
  fill($("lb-cap"), two ? h("b", { class: "lb-two" }, "두 그림 비교") : lbWho(e));
  const t = LB.tools;
  t.compare.hidden = video || LB.list.filter(x => x.m.media === "image").length + galleryOlder(e).length < 2;
  t.compare.setAttribute("aria-pressed", String(two));
  lbRunTools();
  const url = mediaUrl(e.m.url);
  t.download.hidden = two || !url;
  if (url) { t.download.href = url; t.download.download = `${galleryRunName(e.r.folder).name}-${galleryBase(e.m.path)}`; }
  if (LB.zoom.dataset.film !== String(video)) fill(LB.zoom, video
    ? segmented("재생 속도", [0.25, 0.5, 1, 2, 4].map(x => [x, x + "×"]), pref("gallery.rate", 1), x => { setPref("gallery.rate", Number(x)); for (const v of stage.querySelectorAll("video")) v.playbackRate = Number(x); })
    : [btn("축소 (−)", () => lbZoomBy(1 / 1.5), { quiet: true, class: "icon", title: "축소 (−)", "aria-label": "축소" }), LB.scale, btn("확대 (+)", () => lbZoomBy(1.5), { quiet: true, class: "icon", title: "확대 (+)", "aria-label": "확대" }), LB.fit]);
  if (!video && LB.zoom.dataset.film !== "false") { const b = LB.zoom.querySelectorAll(".icon"); fill(b[0], "−"); fill(b[1], "+"); }
  LB.zoom.dataset.film = String(video);
  lbApply();
  lbInfo();
  lbStrip(still);
  LB.layer.address(lbAddress());
}
// In the dark a line plot is turned over (media.js galleryLook, css/parts.css), and [원본 색] shows the file as it
// is for as long as this tab lives. Two pictures side by side are treated alike: both turned, or none.
const lbDark = () => (document.documentElement.dataset.theme || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light")) === "dark";
function lbLooks() {
  const imgs = [...$("lb-media").querySelectorAll(".lb-view img")], b = LB.tools.raw;
  if (imgs.length && imgs.every(i => i.dataset.look) && !imgs.every(i => i.dataset.look === "paper")) for (const i of imgs) i.dataset.look = "own";
  const turns = lbDark() && imgs.length > 0 && imgs.every(i => i.dataset.look === "paper");
  if (!turns && b === document.activeElement) $("lb-media").focus({ preventScroll: true });
  b.hidden = !turns;
  b.setAttribute("aria-pressed", String(LB.raw));
  $("lb-media").dataset.raw = String(turns && LB.raw);
}
function lbRaw() {
  LB.raw = !LB.raw;
  try { sessionStorage.setItem("trabec-raw", LB.raw ? "1" : ""); } catch (e) { /* private mode */ }
  lbLooks();
}
// The picture's run: its shape in 3D and its numbers, one press away. The dialog stays under both.
function lbRunTools() {
  const run = LB.on[LB.at].run, d = run && run.design;
  LB.tools.d3.hidden = !d || !mediaUrl(d.url) || !!d.too_large;
  LB.tools.run.hidden = !run;
}
function lbActive(i) {
  if (LB.at === i) return;
  LB.at = i;
  lbRunTools();
  $("lb-media").querySelectorAll(".lb-who").forEach((b, k) => b.setAttribute("aria-pressed", String(k === i)));
  lbStrip();
}

// ---- zoom and pan: one view for every picture on the stage ---------------------------------------------
function lbFitted() {  // the pane's size and the largest fitted picture in it
  const out = { w: 0, h: 0, pw: 1, ph: 1, nat: 1 };
  for (const img of $("lb-media").querySelectorAll(".lb-view img")) {
    const pw = img.parentElement.clientWidth, ph = img.parentElement.clientHeight;
    if (!img.naturalWidth || !pw) continue;
    const f = Math.min(pw / img.naturalWidth, ph / img.naturalHeight);
    Object.assign(out, { pw, ph, w: Math.max(out.w, img.naturalWidth * f), h: Math.max(out.h, img.naturalHeight * f), nat: Math.max(out.nat, 1 / f) });
  }
  return out;
}
function lbApply() {
  const f = lbFitted();
  LB.view = lbClamp(LB.view, f.w, f.h, f.pw, f.ph);
  const { s, x, y } = LB.view;
  for (const img of $("lb-media").querySelectorAll(".lb-view img")) img.style.transform = s === 1 ? "" : `translate(${x}px, ${y}px) scale(${s})`;
  $("lb-media").dataset.zoomed = String(s > 1);
  fill(LB.scale, s.toFixed(1) + "×");
  LB.fit.setAttribute("aria-disabled", String(s === 1));  // it keeps the focus of the press that fitted the picture
}
function lbZoomTo(view) {  // the reader's own change: the only one that is said
  const was = LB.view.s;
  LB.view = view;
  lbApply();
  if (LB.view.s !== was) said(`${LB.view.s.toFixed(1)}배`);
}
const lbZoomBy = (k, x = 0, y = 0) => lbZoomTo(lbZoom(LB.view, k, x, y));
const lbReset = () => lbZoomTo({ s: 1, x: 0, y: 0 });
function setupZoom(stage) {
  const down = new Map();  // pointer id -> last {x, y}
  let start = null, tap = null, pinched = false;
  const view = e => e.target.closest && e.target.closest(".lb-view");
  const from = (el, x, y) => { const r = el.getBoundingClientRect(); return [x - r.left - r.width / 2, y - r.top - r.height / 2]; };
  const picture = el => el && el.querySelector("img:not([data-lost])");
  stage.addEventListener("wheel", e => {
    const el = view(e);
    if (!picture(el)) return;
    e.preventDefault();
    const px = e.deltaY * (e.deltaMode === 1 ? 33 : e.deltaMode === 2 ? 400 : 1);
    lbZoomBy(Math.exp(-Math.max(-240, Math.min(240, px)) * (e.ctrlKey ? 0.01 : 0.0022)), ...from(el, e.clientX, e.clientY));
  }, { passive: false });
  stage.addEventListener("pointerdown", e => {
    const el = view(e), pic = picture(el);
    if (!el || e.button > 0) return;
    // a film or a lost file only takes the swipe; its taps are the browser's controls'
    if (!pic && (e.pointerType === "mouse" || !lbSwipes(el.querySelector("video"), e.clientY, el.getBoundingClientRect()))) return;
    if (e.isPrimary) down.clear();
    if (!down.size) { start = { el, x: e.clientX, y: e.clientY, t: e.timeStamp }; pinched = false; }
    else pinched = true;
    down.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (pic) try { stage.setPointerCapture(e.pointerId); } catch (err) { /* already gone */ }
  });
  stage.addEventListener("pointermove", e => {
    const was = down.get(e.pointerId);
    if (!was) return;
    const now = { x: e.clientX, y: e.clientY };
    if (!start || !picture(start.el)) { /* nothing to zoom or move */ } else if (down.size === 2) {
      const o = [...down].find(([id]) => id !== e.pointerId)[1];
      const k = Math.hypot(now.x - o.x, now.y - o.y) / Math.max(1, Math.hypot(was.x - o.x, was.y - o.y));
      LB.view = lbZoom(LB.view, k, ...from(start.el, (now.x + o.x) / 2, (now.y + o.y) / 2));
      LB.view.x += (now.x - was.x) / 2; LB.view.y += (now.y - was.y) / 2;
      lbApply();
    } else if (LB.view.s > 1) {
      LB.view.x += now.x - was.x; LB.view.y += now.y - was.y;
      lbApply();
    }
    down.set(e.pointerId, now);
  });
  const up = e => {
    if (!down.delete(e.pointerId) || down.size || !start) return;
    const dx = e.clientX - start.x, dy = e.clientY - start.y, s = start;
    start = null;
    if (pinched || e.type === "pointercancel") return;
    if (Math.hypot(dx, dy) < 8) {
      if (!picture(s.el)) return;
      if (LB.on.length > 1) lbActive([...stage.querySelectorAll(".lb-view")].indexOf(s.el));
      if (tap && e.timeStamp - tap.t < 350 && Math.hypot(e.clientX - tap.x, e.clientY - tap.y) < 30) {  // twice: real pixels, or back
        tap = null;
        if (LB.view.s > 1) lbReset(); else lbZoomBy(Math.max(2, lbFitted().nat), ...from(s.el, e.clientX, e.clientY));
      } else tap = { t: e.timeStamp, x: e.clientX, y: e.clientY };
    } else if (LB.view.s === 1 && e.pointerType !== "mouse" && Math.abs(dx) > 50 && Math.abs(dx) > 1.5 * Math.abs(dy)) lbStep(dx < 0 ? 1 : -1);
  };
  stage.addEventListener("pointerup", up);
  stage.addEventListener("pointercancel", up);
  addEventListener("resize", () => { if ($("lb").open) lbApply(); });
}

// ---- details and the filmstrip ----------------------------------------------------------------------------
function lbDetails(e) {
  const m = e.m, img = [...$("lb-media").querySelectorAll(".lb-view")][LB.on.indexOf(e)];
  const pic = img && img.querySelector("img"), px = pic && pic.naturalWidth ? `${pic.naturalWidth} × ${pic.naturalHeight}` : null;
  const row = (k, v) => v ? [h("dt", null, k), h("dd", null, v)] : null;
  const older = m.media === "image" ? galleryOlder(e) : [];
  return h("div", { class: "lb-one" },
    LB.on.length > 1 ? h("h3", null, lbTitle(e), " ", h("span", { class: "muted" }, galleryWhat(e).rest)) : null,
    // the scope of the label as text: a phone has no hover for the chip's tooltip
    trabecVer.chipFor(m), h("p", null, trabecVer.tipFor(m)),
    h("dl", null,
      // the run's number, and whether it is a result: the picture alone does not say
      e.run && jWords(e.run) ? row("이 실행의 J/J0", [h("span", { class: "num" }, [jWords(e.run), runVolumeTold(e.run)].filter(Boolean).join(" · ")), runVerdict(e.run) === "result" ? null : h("span", { class: "muted" }, " · 결과 아님")]) : null,
      m.given ? null : row("확인 근거", LB_FROM[m.verification_from] || m.verification_from), m.given ? null : row("종류", galleryWhat(e).kind),
      row("저장", Number.isNaN(Date.parse(m.file_mtime)) ? null : [fullTime(m.file_mtime), " · ", when(m.file_mtime)]),
      row("크기", [px, isNum(m.bytes) ? (m.bytes / 1e6).toFixed(2) + " MB" : null].filter(Boolean).join(" · ")),
      row("파일", h("span", { class: "mono" }, `${m.root}/${m.path}`)),
      m.places > 1 ? row("같은 파일", (m.copies || []).map(c => h("div", { class: "mono" }, `${c.root}/${c.path}`))) : null),
    older.length && LB.on.length < 2 ? h("div", { class: "lb-old" }, h("h3", null, "이전 판"), older.map(o =>
      btn("비교: " + galleryBase(o.m.path), () => lbCompare(o), { "data-f": "old|" + o.m.id }))) : null);
}
function lbFold() {  // the panel opened or closed by the reader
  if (LB.on.length > 1) LB.infoTwo = !LB.infoTwo;
  else { LB.info = !LB.info; setPref("gallery.info", LB.info); }
  // closed by its own X: back to the button that opens it, on a phone 더보기
  keepFocus($("lb"), () => { lbInfo(); lbApply(); }, () => stopsIn($("lb-tools")).find(b => b === LB.tools.info) || $("lb-tools").querySelector(".lb-more"));
  if (LB_TINY.matches && !$("lb-info").hidden) $("lb-info").scrollIntoView({ block: "start" });  // it lies under the picture
}
function lbInfo() {
  const open = LB.on.length > 1 ? LB.infoTwo : LB.info;  // two pictures need the width: folded at first
  $("lb-info").hidden = !open;
  LB.tools.info.setAttribute("aria-expanded", String(open));
  if (open) fill($("lb-info"), closeButton(() => LB.tools.info.click(), { class: "lb-hide", title: "자세히 닫기", "aria-label": "자세히 닫기", "data-f": "hide" }), LB.on.map(lbDetails));
}
const lbCell = (e, i) => h("button", { type: "button", class: "lb-th pic" + (i && LB.list[i - 1].r.run_id !== e.r.run_id ? " cut" : ""), "data-id": e.m.id,
  title: `${lbTitle(e)} · ${galleryWhat(e).rest} · ${trabecVer.word(trabecVer.of(e.m))}`,
  "aria-label": galleryName(e), onclick: () => lbShow(e) },
  galleryThumb(e), h("i", { class: "lb-dot " + trabecVer.of(e.m) }));
function lbStrip(still = false) {
  const strip = $("lb-strip"), at = lbIndex(LB.on[LB.at]);
  LB.walk.hidden = LB.list.length < 2;
  fill(LB.count, at < 0 ? "이전 판" : `${at + 1} / ${LB.list.length}`);
  strip.hidden = LB.list.length < 2;
  if (LB.strip !== LB.list) {
    LB.strip = LB.list;
    fill(strip, LB.list.map(lbCell));
  }
  const active = lbStripAt();
  if (active && !still) strip.scrollLeft = active.offsetLeft - (strip.clientWidth - active.offsetWidth) / 2;
}
function lbStripAt() {  // which of the strip is shown
  const strip = $("lb-strip");
  const two = LB.on.length > 1;
  let active = null;
  for (const [i, b] of [...strip.children].entries()) {
    const k = LB.on.findIndex(e => galleryKey(e.m) === galleryKey(LB.list[i].m));
    b.disabled = two && LB.list[i].m.media !== "image";
    b.classList.toggle("on", k >= 0);
    b.tabIndex = -1;
    if (k === LB.at) { b.setAttribute("aria-current", "true"); active = b; } else b.removeAttribute("aria-current");
  }
  // one stop of the keyboard: the shown picture
  const stop = active || strip.firstElementChild;
  if (stop) stop.tabIndex = 0;
  return active;
}
async function lbCopy(b = null) {  // b: the desk's button, which answers in place
  const text = location.href;
  let ok = false;
  try { if (navigator.clipboard) { await navigator.clipboard.writeText(text); ok = true; } } catch (e) { /* below */ }
  if (!ok) {  // an http page has no clipboard: the old way, inside the dialog so that it can take the focus
    const t = h("textarea", { "aria-hidden": "true", class: "lb-paste" });
    t.value = text;
    $("lb").append(t);
    t.select();
    try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
    t.remove();
    if (b) b.focus();
  }
  if (!b) { toast(ok ? "링크를 복사했습니다" : "복사하지 못했습니다. 주소창의 주소를 쓰세요."); return; }
  fill(b, glyph(ok ? "check" : "link"), h("span", { class: "lab" }, ok ? "복사했습니다" : "주소창에서 복사하세요"));
  setTimeout(() => fill(b, glyph("link"), h("span", { class: "lab" }, "링크")), 2200);
}

// A phone's 더보기: the tools it seldom needs, as words. items [[icon, word, act, pressed?]]; foot: what stands below.
function toolSheet(items, foot = null) {
  const d = $("tools"), shut = () => layerShut(d);
  fill($("tools-body"), h("div", { class: "lb-more-head" }, secTitle("더보기"), closeButton(shut)),
    h("div", { class: "lb-more-list" }, items.filter(Boolean).map(([icon, word, act, pressed = null]) =>
      h("button", { type: "button", "aria-pressed": pressed, onclick: () => { shut(); act(); } }, glyph(icon), word))), foot);
  layer({ dialog: d });
  d.focus();
}
function lbMore() {
  const t = LB.tools, two = LB.on.length > 1, open = !$("lb-info").hidden;
  const walk = LB_TINY.matches && !LB.walk.hidden, zoom = LB_TINY.matches && LB.zoom.dataset.film !== "true";
  toolSheet([
    LB_TINY.matches && !t.d3.hidden ? ["cube", "3D 보기", () => t.d3.click()] : null,
    LB_TINY.matches && !t.run.hidden ? ["runs", "실행 기록", () => t.run.click()] : null,
    walk ? ["left", "이전 그림", () => lbStep(-1)] : null,
    walk ? ["right", "다음 그림", () => lbStep(1)] : null,
    zoom ? ["search", "확대", () => lbZoomBy(1.5)] : null,
    zoom && LB.view.s > 1 ? ["expand", "화면에 맞춤", lbReset] : null,
    t.compare.hidden ? null : ["compare", two ? "비교 끝내기" : "다른 그림과 비교", () => lbCompare()],
    t.raw.hidden ? null : ["auto", "원본 색", lbRaw, String(LB.raw)],
    ["link", "링크 복사", () => lbCopy()],
    t.download.hidden ? null : ["download", "파일 내려받기", () => t.download.click()],
    ["info", open ? "자세히 닫기" : "자세히", () => t.info.click()],
  ]);
}

// The Tab key walks what is seen: the tools stand in the document where the layout shows them.
function lbOrder() {
  const tools = $("lb-tools"), before = !LB_SMALL.matches || LB_TINY.matches ? $("lb-cap") : LB_SIDE.matches ? $("lb").querySelector(".lb-mid") : $("lb-strip");
  if (before.nextElementSibling === tools) return;
  const at = tools.contains(document.activeElement) ? document.activeElement : null;
  before.after(tools);
  if (at) at.focus({ preventScroll: true });
}
function setupLightbox() {
  const lb = $("lb"), stage = $("lb-media");
  const tool = (icon, label, title, fn, attrs = {}) => {
    const b = btn("", fn, { quiet: true, title, "aria-label": title.replace(/ \(.\)$/, ""), ...attrs });
    return fill(b, glyph(icon), h("span", { class: "lab" }, label));
  };
  LB.info = pref("gallery.info", innerWidth >= 1024);
  try { LB.raw = !!sessionStorage.getItem("trabec-raw"); } catch (e) { /* private mode */ }
  LB.scale = h("span", { class: "num lb-scale" });
  LB.fit = btn("맞춤", lbReset, { quiet: true, class: "lb-fit", title: "화면에 맞춤 (0)" });
  LB.tools = {
    d3: tool("cube", "3D", "이 설계를 3D로 보기", () => open3d(LB.on[LB.at].run)),
    run: tool("runs", "실행 기록", "이 실행의 수치와 기록", () => openRun(LB.on[LB.at].run), { "aria-label": "실행 기록" }),
    compare: tool("compare", "비교", "다른 그림과 나란히 비교 (C)", () => lbCompare()),
    raw: tool("auto", "원본 색", "원본 색", lbRaw),
    link: tool("link", "링크", "이 화면의 링크 복사", e => lbCopy(e.currentTarget)),
    download: fill(h("a", { class: "btn quiet-btn", title: "파일 내려받기", "aria-label": "파일 내려받기" }), glyph("download"), h("span", { class: "lab" }, "내려받기")),
    info: tool("info", "자세히", "자세히 (I)", lbFold, { "aria-controls": "lb-info" }),
  };
  const { d3, run, ...rest } = LB.tools;
  fill($("lb-tools"), d3, run, h("div", { class: "lb-rest" }, Object.values(rest)),
    btn("더보기", lbMore, { quiet: true, class: "lb-more", "aria-haspopup": "dialog" }));
  $("lb-tools").after(closeButton(() => LB.layer.close(), { class: "lb-close" }));
  $("tools").addEventListener("click", e => { if (e.target === $("tools")) layerShut($("tools")); });
  LB.count = h("span", { class: "num lb-count" });
  LB.walk = h("div", { class: "lb-walk" }, btn("이전 그림", () => lbStep(-1), { icon: "left", iconOnly: true, title: "이전 (←)" }), LB.count, btn("다음 그림", () => lbStep(1), { icon: "right", iconOnly: true, title: "다음 (→)" }));
  LB.zoom = h("div", { class: "lb-zoom" });
  fill($("lb-ctl"), LB.walk, LB.zoom);
  setupZoom(stage);
  lb.addEventListener("keydown", e => { if (e.key === "=" && !e.ctrlKey && !e.metaKey && !e.altKey) { e.preventDefault(); zoom("+"); } });  // + without Shift
  lbOrder();
  for (const m of [LB_SMALL, LB_SIDE, LB_TINY]) m.addEventListener("change", lbOrder);
  const key = (id, label, key, run) => command({ id: "lb." + id, label, layer: "lb", key, run });
  const zoom = k => { if (LB.zoom.dataset.film !== "true") lbZoomBy(k === "+" ? 1.5 : 1 / 1.5); };
  key("step", "이전, 다음 그림", ["ArrowLeft", "ArrowRight"], k => lbStep(k === "ArrowLeft" ? -1 : 1));
  key("ends", "처음, 마지막 그림", ["Home", "End"], k => lbEnd(k === "Home" ? 1 : -1));
  key("film", "영상을 누른 뒤 앞뒤로 감기", ["ArrowLeft", "ArrowRight"]);
  key("zoom", "확대, 축소", ["+", "-"], zoom);
  key("fit", "화면에 맞춤", "0", lbReset);
  $("theme").addEventListener("click", lbLooks);  // every change of the theme goes through it (shell.js)
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", lbLooks);
  key("compare", "다른 그림과 나란히 비교", "c", () => { if (!LB.tools.compare.hidden) lbCompare(); });
  key("info", "자세히", "i", lbFold);
  layerAddress(/^#\/gallery\/./, lbFromAddress);
  command({ id: "gallery.search", label: "그림 찾기", view: "gallery", key: "/", run: () => gallerySearch() });
}
